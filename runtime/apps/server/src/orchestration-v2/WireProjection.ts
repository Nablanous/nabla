import {
  NABLA_ORG_NOTICES_ROW,
  type CheckpointId,
  MessageId,
  NodeId,
  OrchestrationV2Checkpoint,
  OrchestrationV2DomainEvent,
  OrchestrationV2ContextHandoff,
  OrchestrationV2ProviderFailure,
  OrchestrationV2ProviderSession,
  OrchestrationV2StoredEvent,
  OrchestrationV2Subagent,
  OrchestrationV2ThreadProjection,
  OrchestrationV2ThreadStreamItem,
  OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import {
  dedupeSubagentBodies,
  dedupeTurnItemBodies,
} from "@nabla-engine/shared/orchestrationV2DedupedBodies";
import {
  latestExecutedRun,
  latestRootProviderFailure,
  threadErrorSummary,
} from "@nabla-engine/shared/orchestrationV2ThreadError";
import {
  claudeMcpToolName,
  MCP_APP_OUTPUT_KEY,
  readMcpAppOutput,
} from "@nabla-engine/shared/mcpApp";
import {
  compactDynamicToolOutput,
  omitToolOutputImageData,
  toolOutputImages,
  toolOutputIndicatesFailure,
} from "@nabla-engine/shared/toolOutput";
import { containsSensitiveDiagnosticText } from "../nabla/diagnosticLog.ts";
import { nablaFileChangeStat } from "../nabla/nablaFileChangeStat.ts";
import { providerSafetyStop, SAFETY_STOP_MESSAGES } from "@nabla-engine/shared/nablaProviderSafety";
import { LOCAL_MODEL_REASONS } from "../provider/Drivers/LocalModelFailure.ts";

// A checkpoint over vendored or generated trees can list 15k+ files; the card needs a prefix.
const MAX_WIRE_CHECKPOINT_FILES = 200;
const MAX_DETAIL_STRING_BYTES = 32_768;
const MAX_DYNAMIC_VALUE_BYTES = 16_384;
const MAX_ON_DEMAND_BYTES = 256 * 1024;
const TRUNCATION_MARKER = "\n… output truncated for transport";
const TRUNCATION_MARKER_BYTES = Buffer.byteLength(TRUNCATION_MARKER, "utf8");

function truncateDetail(
  value: string | undefined,
  maxBytes = MAX_DETAIL_STRING_BYTES,
): string | undefined {
  if (
    value === undefined ||
    (value.length <= maxBytes && Buffer.byteLength(value, "utf8") <= maxBytes)
  ) {
    return value;
  }
  // The marker counts toward the cap, so projecting truncated text again leaves it unchanged.
  const budget = maxBytes - TRUNCATION_MARKER_BYTES;
  // UTF-8 needs at least one byte per UTF-16 unit; encode only a potentially fitting prefix.
  const prefix = Buffer.from(value.slice(0, budget), "utf8")
    .subarray(0, budget)
    .toString("utf8")
    .replace(/\uFFFD$/u, "");
  return `${prefix}${TRUNCATION_MARKER}`;
}

/** Bound stored diffs to the client wire limit to avoid retaining invisible data in SQLite and heap. */
export function boundFileChangeForStorage(item: OrchestrationV2TurnItem): OrchestrationV2TurnItem {
  if (item.type !== "file_change") return item;
  const { diffStr, oldStr, newStr } = item;
  const bounded = {
    ...item,
    ...(diffStr === undefined ? {} : { diffStr: truncateDetail(diffStr) }),
    ...(oldStr === undefined ? {} : { oldStr: truncateDetail(oldStr) }),
    ...(newStr === undefined ? {} : { newStr: truncateDetail(newStr) }),
  };
  return bounded.diffStr === diffStr && bounded.oldStr === oldStr && bounded.newStr === newStr
    ? item
    : bounded;
}

/** Keep the bounded notices payload (`notices` and `text`) intact for the chat row (Nabla D915). */
function boundOrgNoticesOutput(value: unknown): unknown {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return summarizeDynamicValue(value);
  }
  const record = value as Record<string, unknown>;
  const notices = Array.isArray(record.notices) ? record.notices.slice(0, 8) : [];
  const text =
    typeof record.text === "string"
      ? truncateDetail(record.text, MAX_DETAIL_STRING_BYTES)
      : undefined;
  return { notices, ...(text === undefined ? {} : { text }) };
}

function summarizeDynamicValue(value: unknown): unknown {
  let serialized: string;
  try {
    if (typeof value === "string" && value.length > MAX_DYNAMIC_VALUE_BYTES) {
      serialized = value;
    } else {
      const json = JSON.stringify(value) ?? String(value);
      if (Buffer.byteLength(json, "utf8") <= MAX_DYNAMIC_VALUE_BYTES) {
        return value;
      }
      serialized = typeof value === "string" ? value : json;
    }
  } catch {
    serialized = "Output unavailable.";
  }

  // Splitting and normalizing every line can allocate far more than the input.
  const start = /\S/u.exec(serialized)?.index;
  let firstLine = start === undefined ? "Large tool output" : "";
  let pendingSpace = false;
  for (let index = start ?? serialized.length; index < serialized.length; index += 1) {
    const character = serialized[index]!;
    if (character === "\n") break;
    if (/\s/u.test(character)) {
      pendingSpace = true;
      continue;
    }
    if (pendingSpace) firstLine += " ";
    firstLine += character;
    pendingSpace = false;
    if (firstLine.length > 160) break;
  }
  const last = firstLine.charCodeAt(158);
  const end = last >= 0xd800 && last <= 0xdbff ? 158 : 159;
  return {
    summary: firstLine.length <= 160 ? firstLine : `${firstLine.slice(0, end).trimEnd()}…`,
    truncated: true,
  };
}

type CheckpointFiles = Pick<OrchestrationV2Checkpoint, "files" | "filesTotal">;

// Same input, same output object: snapshot compaction relies on shared item identity.
const cappedCheckpointFiles = new WeakMap<object, object>();

function capCheckpointFiles<T extends CheckpointFiles>(value: T): T {
  if (value.files.length <= MAX_WIRE_CHECKPOINT_FILES || value.filesTotal !== undefined) {
    return value;
  }
  const cached = cappedCheckpointFiles.get(value);
  if (cached !== undefined) return cached as T;
  let additions = 0;
  let deletions = 0;
  for (const file of value.files) {
    additions += file.additions;
    deletions += file.deletions;
  }
  const capped = {
    ...value,
    files: value.files.slice(0, MAX_WIRE_CHECKPOINT_FILES),
    filesTotal: { count: value.files.length, additions, deletions },
  };
  cappedCheckpointFiles.set(value, capped);
  return capped;
}

/** Idempotent; bounded snapshots that skip `projectThreadProjectionForWire` still need it. */
export function capProjectionCheckpointFilesForWire(
  projection: OrchestrationV2ThreadProjection,
): OrchestrationV2ThreadProjection {
  const checkpoints = projection.checkpoints.map(capCheckpointFiles);
  const turnItems = projection.turnItems.map(capCheckpointItemFiles);
  const visibleTurnItems = projection.visibleTurnItems.map((row) => {
    const item = capCheckpointItemFiles(row.item);
    return item === row.item ? row : { ...row, item };
  });
  const unchanged = (next: ReadonlyArray<unknown>, previous: ReadonlyArray<unknown>) =>
    next.every((value, index) => value === previous[index]);
  return unchanged(checkpoints, projection.checkpoints) &&
    unchanged(turnItems, projection.turnItems) &&
    unchanged(visibleTurnItems, projection.visibleTurnItems)
    ? projection
    : { ...projection, checkpoints, turnItems, visibleTurnItems };
}

function capCheckpointItemFiles(item: OrchestrationV2TurnItem): OrchestrationV2TurnItem {
  return item.type === "checkpoint" ? capCheckpointFiles(item) : item;
}

const WIRE_TECHNICAL_ERROR_PATTERN =
  /(?:exited with (?:code |status )?\d+|exit code \d+|Traceback \(most recent call last\)|\bAPI Error\b|\([45]\d{2}\)|\bPID\s*[:=]?\s*\d+\b|\b(?:ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENOTFOUND|ENOENT|EACCES|EPERM|SIG(?:ABRT|ALRM|BUS|FPE|HUP|ILL|INT|KILL|PIPE|QUIT|SEGV|TERM))\b|\b(?:Type|Reference|Syntax|Range|URI|Eval|Aggregate|Assertion|Internal|Runtime|OS|Value|Key|Attribute)Error\b|\b[A-Z][A-Za-z0-9]*Exception\b|^\s*\{[^}]*"error"\s*:|\b(?:last )?status[: ]+[45]\d{2}\b|\bHTTP [45]\d{2}\b|(?:^|\n|\s)at\s+(?:async\s+)?(?:(?:new\s+)?\S+\s*\([^)]+\)|\S+:\d+:\d+\b|(?:file:\/\/|node:)\S+)|(?:^|[\s(['"])(?:[A-Za-z]:[\\/]|\\\\)[^\s)'"]+|(?:^|[\s(['"])\/+[^\s/)'",;:]+|['"]\/['"])/iu;

const WIRE_REQUEST_TOO_LARGE_REASON =
  /(?:^This thread's request is too large for the provider\b|\b(?:Request Entity|Payload|Content) Too Large\b)/iu;
const WIRE_LAST_HTTP_STATUS = /\blast\s+status[: ]+([45]\d{2})\b/giu;
const WIRE_TEXT_HTTP_STATUS =
  /(?:\b(?:unexpected\s+status|last\s+status|HTTP|API\s+Error|status)[: ]+([45]\d{2})\b|\((?:HTTP\s+)?([45]\d{2})\)|^\s*(?:(?:API Error|Error|HTTP|status)(?:\s*:)?\s*)?([45]\d{2})\b)/giu;
const WIRE_CODE_HTTP_STATUS = /^api_error_([45]\d{2})$/u;
const WIRE_USAGE_LIMIT_MESSAGE_PATTERN =
  /\b(?:usage[ _-]?limit|rate[ _-]?limit|too many requests|quota exceeded|insufficient[_ ]quota|plan limit reached)\b/iu;
/** What a model's server says of a request that its model cannot hold (llama.cpp, vLLM, OpenAI, Anthropic). */
const WIRE_CONTEXT_MESSAGE_PATTERN =
  /\bexceeds? the (?:available )?context (?:size|length|window)\b|\bmaximum context length\b|\bprompt is too long\b/iu;
const WIRE_AUTH_MESSAGE_PATTERN =
  /\b(?:unauthori[sz]ed|not authenticated|sign[- ]?in required|authentication required|invalid api key)\b/iu;
const WIRE_TRANSPORT_MESSAGE_PATTERN =
  /\b(?:ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENOTFOUND|connection (?:lost|failed|refused|reset|closed)|stream disconnected)\b/iu;

function lastMatchedWireStatus(pattern: RegExp, text: string): number | null {
  pattern.lastIndex = 0;
  let last: number | null = null;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    const raw = match[1] ?? match[2] ?? match[3];
    if (raw !== undefined) {
      const parsed = Number.parseInt(raw, 10);
      if (Number.isInteger(parsed)) last = parsed;
    }
  }
  return last;
}

function wireEffectiveHttpStatus(code: string | null | undefined, message: string): number | null {
  const explicitLast = lastMatchedWireStatus(WIRE_LAST_HTTP_STATUS, message);
  if (explicitLast !== null) return explicitLast;
  if (typeof code === "string") {
    const fromCode = WIRE_CODE_HTTP_STATUS.exec(code);
    if (fromCode?.[1] !== undefined) {
      const parsed = Number.parseInt(fromCode[1], 10);
      if (Number.isInteger(parsed)) return parsed;
    }
  }
  return lastMatchedWireStatus(WIRE_TEXT_HTTP_STATUS, message);
}

function isWireRequestTooLarge(code: string | null | undefined, message: string): boolean {
  const effectiveStatus = wireEffectiveHttpStatus(code, message);
  if (effectiveStatus !== null) {
    return effectiveStatus === 413;
  }
  return WIRE_REQUEST_TOO_LARGE_REASON.test(message);
}

const APPROVED_WIRE_FAILURE_MESSAGES: ReadonlySet<string> = new Set([
  ...Object.values(SAFETY_STOP_MESSAGES),
  "The agent stopped because its reply reached the output token limit.",
  "The agent stopped because it reached its request limit for this turn.",
  ...Object.values(LOCAL_MODEL_REASONS),
  "Request is too large. Start a new thread.",
  "Provider is busy. Retrying...",
  "Model is busy. Retrying...",
  "Connection lost. Reconnecting...",
  "Temporary error. Retrying...",
  "Usage limit reached. Try again later.",
  "Claude API rate limit reached. Try again later.",
  "Claude gave up after repeated API errors.",
  "Claude stopped: the prompt exceeds the model's context window. Run /compact or start a new thread.",
  "This provider does not support /compact. Start a new thread to continue with a fresh context.",
  "This provider cannot resume without a new message. Send a message to continue.",
  "Start a conversation before compacting this thread.",
  "The request leaves too little context for a provider handoff. Shorten the request or use a larger-context model; the current request has not been truncated.",
  "The target provider still has background work running. Wait for it to finish or stop it before retrying the handoff.",
  "Nabla could not confirm whether conversation history reached the provider. Retry the turn to recover the session.",
  "Claude is still running background agents or commands, and this model or setting change would end them. Wait for them to finish, or press Stop, then send the message again.",
  "Claude timed out while starting up. Retry the turn; if it keeps failing, check Claude and the server logs.",
  "Claude timed out while registering its MCP tools. Retry the turn; if it keeps failing, check Claude and the server logs.",
  "Conversation is too long. Start a new thread.",
  "This model's context window is too short for this chat. Choose a model with a longer one.",
  "Model is busy. Try again.",
  "Claude is busy. Try again.",
  "Sign in to Codex and try again.",
  "Sign in to the provider and try again.",
  "Sign in and try again.",
  "Model unavailable. Choose another model.",
  "Could not run that step. Try again.",
  "Request could not be sent. Try again.",
  "Request could not be sent.",
  "Wait for the current turn to finish.",
  "Something went wrong. Try again.",
  "Turn failed. Try again.",
  "Connection lost. Try again.",
  "Permission denied.",
  "MCP server failed to start.",
  "The tool call failed.",
  "Provider session stopped.",
  "This provider's sign-in is changing. Try again after it finishes.",
  "Could not start turn. Try again.",
  "Could not start the turn. Try again.",
  "Could not start the workspace. Try again.",
  "Project has no commits yet.",
  "Could not recreate workspace. Try again.",
  "Cannot resume this turn. Send a new message.",
  "Could not resume this thread. Start a new thread.",
  "Could not open session. Try again.",
  "Could not open the provider session. Try again.",
  "Setup failed. Try again.",
  "Setup script failed. Try again.",
  "Could not prepare workspace. Try again.",
  "Could not prepare the workspace. Try again.",
  "Could not create thread. Try again.",
  "Could not update workspace. Try again.",
  "Could not send message. Try again.",
  "Could not start thread. Try again.",
  "Plan limit reached.",
]);

const APPROVED_WIRE_FAILURE_PATTERNS: ReadonlyArray<RegExp> = [
  /^Sign in(?: to (?:Claude|Codex|Cursor|Gemini|OpenCode|the provider))? and try again\.$/u,
  /^(?:Claude|Codex|Cursor|Gemini|OpenCode|Provider|Model) is busy\. (?:Try again\.|Retrying\.\.\.)$/u,
  /^Codex [\w.-]{1,40} does not work with this Nabla release\. Update Codex to [\w.<>=^~ -]{1,60}, then retry\.$/u,
];

const GOAL_TOO_LONG = "This goal is too long. Shorten it and send it again.";
const CHAT_TOO_LONG_FOR_MODEL =
  "This chat is too long for this model. Start a new one or choose a model with a longer context.";
const CHECK_LAUNCH_ARGUMENTS =
  "Claude Code cannot read its launch arguments. Fix them and try again.";

/** How Claude says that the subscription itself is why it refuses, shared with NablaAccountRoom (D906). */
export const CLAUDE_PLAN_REFUSAL_PREFIXES = [
  "Claude Code can't use your Claude subscription",
  "Claude Code isn't included in your plan",
] as const;

/**
 * Reasons the engine writes out in full for the log, by how they start, in the words for the
 * screen: what is wrong and what to do (Nabla D864). Without this they read "Something went wrong.
 * Try again."
 */
const WIRE_KNOWN_REASONS: ReadonlyArray<readonly [start: string, words: string]> = [
  ["The provider needs you to sign in.", "Sign in to the provider and try again."],
  [
    "Claude Code could not find this conversation to resume.",
    "Cannot resume this turn. Send a new message.",
  ],
  ["Codex app-server did not answer ", "Connection lost. Try again."],
  ["Codex app-server was retired ", "Connection lost. Try again."],
  // The step a provider failed in, when nothing closer is known.
  ["The provider session could not be opened", "Could not open the provider session. Try again."],
  ["The provider could not start this turn", "Could not start the turn. Try again."],
  [
    "The provider conversation could not be resumed",
    "Cannot resume this turn. Send a new message.",
  ],
  ["The provider event stream closed unexpectedly", "Connection lost. Try again."],
  ["The provider process exited", "Provider session stopped."],
  // What trying again does not change: the person has to do something first.
  [
    "This conversation is open in another Codex client",
    "This chat is open in another Codex app. Close it there and try again.",
  ],
  ["The agent did not accept the model ", "Model unavailable. Choose another model."],
  // Claude billing and plan refusals: signing in again does not grant access.
  [
    CLAUDE_PLAN_REFUSAL_PREFIXES[0],
    "Your Claude plan may have ended, or a payment is past due. Check Billing on claude.ai, then try again.",
  ],
  [
    CLAUDE_PLAN_REFUSAL_PREFIXES[1],
    "Claude Code is not part of this account's plan. Upgrade the plan on claude.ai, or choose another account.",
  ],
  [
    "Credit balance is too low",
    "This account's credit balance is too low. Add credit, then try again.",
  ],
  ["The goal objective is ", GOAL_TOO_LONG],
  ["Codex rejected the goal: goal objective must be at most ", GOAL_TOO_LONG],
  [
    "Codex's managed requirements do not allow ",
    "Your organization does not allow this permission. Choose another one.",
  ],
  ["Claude could not read the --append-system-prompt-file launch argument", CHECK_LAUNCH_ARGUMENTS],
  ["Claude could not read the --settings launch argument", CHECK_LAUNCH_ARGUMENTS],
  ["The --append-system-prompt", CHECK_LAUNCH_ARGUMENTS],
  [
    "Claude Code exited before it started: --dangerously-skip-permissions cannot be used with root",
    "Claude Code does not run with Full access as root. Choose another permission.",
  ],
];

function knownWireReason(message: string): string | undefined {
  if (WIRE_CONTEXT_MESSAGE_PATTERN.test(message)) return CHAT_TOO_LONG_FOR_MODEL;
  return WIRE_KNOWN_REASONS.find(([start]) => message.startsWith(start))?.[1];
}

/** One line without anything that belongs in a log. */
function isPlainWireLine(message: string, maxLength: number): boolean {
  return (
    message.length > 0 &&
    message.length <= maxLength &&
    message.trim() === message &&
    !/[\r\n]/.test(message) &&
    !WIRE_TECHNICAL_ERROR_PATTERN.test(message) &&
    !containsSensitiveDiagnosticText(message)
  );
}

function isApprovedWireFailureMessage(message: string): boolean {
  return (
    APPROVED_WIRE_FAILURE_MESSAGES.has(message) ||
    (isPlainWireLine(message, 200) &&
      APPROVED_WIRE_FAILURE_PATTERNS.some((pattern) => pattern.test(message)))
  );
}

/** Nabla's reasons name agents, models and folders, so no list can hold them. */
const MAX_WIRE_NABLA_REASON = 500;

function wireFallbackFailureMessage(
  failure: OrchestrationV2ProviderFailure,
  effectiveStatus: number | null,
): string {
  if (effectiveStatus !== null) {
    if (effectiveStatus === 529 || effectiveStatus === 503) {
      return "Model is busy. Try again.";
    }
    if (effectiveStatus === 429) {
      return "Usage limit reached. Try again later.";
    }
    if (effectiveStatus === 413) {
      return "Request is too large. Start a new thread.";
    }
    if (effectiveStatus === 401 || effectiveStatus === 403) {
      return "Sign in and try again.";
    }
    if (effectiveStatus === 400 || effectiveStatus === 422) {
      return "Request could not be sent.";
    }
    // An explicit effective HTTP status (e.g. 502) supersedes any older structured error code.
    return failure.class === "transport_error"
      ? "Connection lost. Try again."
      : "Something went wrong. Try again.";
  }
  switch (failure.code) {
    case "api_error_529":
    case "api_error_503":
    case "serverOverloaded":
    // Google's name for a 503, as Antigravity reports it.
    case "UNAVAILABLE":
      return "Model is busy. Try again.";
    case "api_error_429":
      return "Usage limit reached. Try again later.";
    case "api_error_413":
      return "Request is too large. Start a new thread.";
    case "api_error_401":
    case "api_error_403":
    case "unauthorized":
    case "UNAUTHENTICATED":
      return "Sign in and try again.";
    case "contextWindowExceeded":
    case "prompt_too_long":
      return "Conversation is too long. Start a new thread.";
    case "ContextOverflowError":
      return CHAT_TOO_LONG_FOR_MODEL;
    case "modelNotFound":
      return "Model unavailable. Choose another model.";
    default:
      break;
  }
  switch (failure.class) {
    case "usage_limit":
      return "Usage limit reached. Try again later.";
    case "transport_error":
      return "Connection lost. Try again.";
    case "permission_error":
      return "Permission denied.";
    case "validation_error":
      return "Request could not be sent.";
    default:
      return "Something went wrong. Try again.";
  }
}

export function sanitizeWireErrorMessage(message: string | null): string | null {
  if (message === null) return null;
  if (isApprovedWireFailureMessage(message)) return message;
  const known = knownWireReason(message);
  if (known !== undefined) return known;
  const effectiveStatus = wireEffectiveHttpStatus(null, message);
  if (
    effectiveStatus === 413 ||
    (effectiveStatus === null && WIRE_REQUEST_TOO_LARGE_REASON.test(message))
  ) {
    return "Request is too large. Start a new thread.";
  }
  if (
    effectiveStatus === 429 ||
    (effectiveStatus === null && WIRE_USAGE_LIMIT_MESSAGE_PATTERN.test(message))
  ) {
    return "Usage limit reached. Try again later.";
  }
  if (
    effectiveStatus === 529 ||
    effectiveStatus === 503 ||
    (effectiveStatus === null && /\boverloaded\b/iu.test(message))
  ) {
    return "Model is busy. Try again.";
  }
  if (
    effectiveStatus === 401 ||
    effectiveStatus === 403 ||
    (effectiveStatus === null && WIRE_AUTH_MESSAGE_PATTERN.test(message))
  ) {
    return "Sign in and try again.";
  }
  if (
    effectiveStatus === null &&
    /\b(?:model[_\s-]*not[_\s-]*found|unknown model|model\b[^.\r\n]{0,40}\b(?:not found|does not exist|unavailable))\b/iu.test(
      message,
    )
  ) {
    return "Model unavailable. Choose another model.";
  }
  if (WIRE_TRANSPORT_MESSAGE_PATTERN.test(message)) {
    return "Connection lost. Try again.";
  }
  return "Something went wrong. Try again.";
}

export function sanitizeWireProviderFailure(
  failure: OrchestrationV2ProviderFailure,
): OrchestrationV2ProviderFailure {
  // Older records kept the native code but only a generic message.
  const stop = providerSafetyStop(failure.code, failure);
  if (stop !== undefined) {
    return failure.message === stop.message && failure.retryable === false ? failure : stop;
  }
  const effectiveStatus = wireEffectiveHttpStatus(failure.code, failure.message);
  if (isWireRequestTooLarge(failure.code, failure.message)) {
    return {
      ...failure,
      message: "Request is too large. Start a new thread.",
      retryable: false,
    };
  }
  if (isApprovedWireFailureMessage(failure.message)) return failure;
  if (failure.fromNabla === true && isPlainWireLine(failure.message, MAX_WIRE_NABLA_REASON)) {
    return failure;
  }
  return {
    ...failure,
    message:
      knownWireReason(failure.message) ?? wireFallbackFailureMessage(failure, effectiveStatus),
  };
}

function sanitizeWireErrorItem(
  item: Extract<OrchestrationV2TurnItem, { readonly type: "error" }>,
): Extract<OrchestrationV2TurnItem, { readonly type: "error" }> {
  const failure = sanitizeWireProviderFailure(item.failure);
  return failure === item.failure ? item : { ...item, failure };
}

export function sanitizeWireThreadErrorSummary(
  rawFailure: OrchestrationV2ProviderFailure | null,
  rawSessionError: string | null,
) {
  // Link session error to the root failure on raw text first, then sanitize display copy.
  const summary = threadErrorSummary(rawFailure, rawSessionError);
  if (summary.lastError === null) return summary;
  const linkedToFailure =
    rawFailure !== null && (rawSessionError === null || rawSessionError === rawFailure.message);
  return {
    ...summary,
    lastError: linkedToFailure
      ? sanitizeWireProviderFailure(rawFailure).message
      : sanitizeWireErrorMessage(summary.lastError),
  };
}

export function projectProviderSessionForWire(
  session: OrchestrationV2ProviderSession,
  matchedFailure?: OrchestrationV2ProviderFailure | null,
): OrchestrationV2ProviderSession {
  const lastError =
    session.lastError !== null &&
    matchedFailure != null &&
    session.lastError === matchedFailure.message
      ? sanitizeWireProviderFailure(matchedFailure).message
      : sanitizeWireErrorMessage(session.lastError);
  return lastError === session.lastError ? session : { ...session, lastError };
}

const MCP_APP_ALLOWED_FAILED_STATUSES: ReadonlySet<string> = new Set([
  "awaiting_user_submission",
  "form_required",
  "pending",
  "cancelled",
  "failed",
  "error",
]);
const MCP_APP_SAFE_IMAGE_MIME = /^image\/[a-z0-9.+-]+$/iu;
const MCP_APP_STRICT_BASE64 = /^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/u;
const MCP_APP_APPROVED_DEFERRED_NOTICE =
  /^An interactive form is being shown(?: to the user)?\.$/iu;

function isValidBase64(value: string): boolean {
  return value.length > 0 && value.length % 4 === 0 && MCP_APP_STRICT_BASE64.test(value);
}

function sanitizeFailedMcpAppContent(
  content: unknown,
  allowDeferredFormNotice: boolean,
): Array<unknown> | undefined {
  if (!Array.isArray(content)) return undefined;
  return content.map((block) => {
    if (typeof block !== "object" || block === null || Array.isArray(block)) {
      return { type: "text", text: "The tool call failed." };
    }
    const rec = block as Record<string, unknown>;
    if (rec.type === "text" && typeof rec.text === "string") {
      const trimmed = rec.text.trim();
      return {
        type: "text",
        text:
          allowDeferredFormNotice && MCP_APP_APPROVED_DEFERRED_NOTICE.test(trimmed)
            ? trimmed
            : "The tool call failed.",
      };
    }
    if (
      rec.type === "image" &&
      typeof rec.mimeType === "string" &&
      MCP_APP_SAFE_IMAGE_MIME.test(rec.mimeType)
    ) {
      return {
        type: "image",
        mimeType: rec.mimeType,
        ...(typeof rec.data === "string" && isValidBase64(rec.data) ? { data: rec.data } : {}),
      };
    }
    return { type: "text", text: "The tool call failed." };
  });
}

function sanitizeFailedStructuredContent(value: unknown): { readonly status: string } | undefined {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return undefined;
  }
  const status = (value as Record<string, unknown>).status;
  return typeof status === "string" && MCP_APP_ALLOWED_FAILED_STATUSES.has(status)
    ? { status }
    : undefined;
}

export function sanitizeFailedMcpAppResult(result: unknown): Record<string, unknown> {
  if (typeof result !== "object" || result === null || Array.isArray(result)) {
    return { isError: true };
  }
  const rec = result as Record<string, unknown>;
  const structuredContent = sanitizeFailedStructuredContent(rec.structuredContent);
  const content = sanitizeFailedMcpAppContent(
    rec.content,
    structuredContent?.status === "awaiting_user_submission",
  );
  return {
    ...(content !== undefined ? { content } : {}),
    ...(structuredContent !== undefined ? { structuredContent } : {}),
    isError: true,
  };
}

function sanitizeFailedDynamicToolOutput(
  output: unknown,
  toolName: string | null | undefined,
): unknown {
  if (output === undefined) return undefined;
  const app = readMcpAppOutput(output);
  if (
    app !== undefined &&
    (toolName === `${app.server}.${app.tool}` ||
      toolName === claudeMcpToolName(app.server, app.tool))
  ) {
    const record = output as Record<string, unknown>;
    return {
      [MCP_APP_OUTPUT_KEY]: app,
      ...(record.isError === true ? { isError: true } : {}),
      ...("result" in record ? { result: sanitizeFailedMcpAppResult(record.result) } : {}),
      ...("error" in record ? { error: "The tool call failed." } : {}),
    };
  }
  return { error: "The tool call failed." };
}

export function projectTurnItemForWire(item: OrchestrationV2TurnItem): OrchestrationV2TurnItem {
  switch (item.type) {
    case "error":
      return sanitizeWireErrorItem(item);
    case "checkpoint":
      return capCheckpointFiles(item);
    case "handoff": {
      const { summary: _summary, ...projected } = item;
      return projected;
    }
    case "command_execution": {
      const { output, ...projected } = item;
      // A successful search can print "ENOENT" or "exit code 2", so output text
      // decides only when the provider reported no exit code.
      const failed =
        item.exitCode === undefined
          ? item.outputIndicatesFailure === true ||
            (output !== undefined &&
              toolOutputIndicatesFailure(output.slice(0, MAX_DETAIL_STRING_BYTES)))
          : item.exitCode !== 0;
      return {
        ...projected,
        ...(failed ? { outputIndicatesFailure: true } : {}),
        ...(output?.trim() ? { outputOmitted: true } : {}),
      };
    }
    case "file_change": {
      const { diffStr, oldStr: _old, newStr: _new, ...projected } = item;
      return item.status === "failed" && diffStr?.trim()
        ? { ...projected, diffStr: truncateDetail(diffStr) }
        : { ...projected, ...nablaFileChangeStat(item, TRUNCATION_MARKER) };
    }
    case "subagent":
      return {
        ...item,
        prompt: truncateDetail(item.prompt) ?? "",
        progress: truncateDetail(item.progress),
        result: item.result === null ? null : (truncateDetail(item.result) ?? null),
      };
    case "dynamic_tool": {
      if (item.toolName === NABLA_ORG_NOTICES_ROW) {
        return {
          ...item,
          input: summarizeDynamicValue(item.input),
          ...(item.output === undefined ? {} : { output: boundOrgNoticesOutput(item.output) }),
        };
      }
      const { output: rawOutput, ...projected } = item;
      const compacted = compactDynamicToolOutput(rawOutput);
      const output =
        item.status === "failed"
          ? sanitizeFailedDynamicToolOutput(compacted, item.toolName)
          : compacted;
      return {
        ...projected,
        input: summarizeDynamicValue(item.input),
        ...(output === undefined ? {} : { output }),
        ...(hasDynamicValue(rawOutput) ? { outputOmitted: true } : {}),
      };
    }
    default:
      return item;
  }
}

function hasDynamicValue(value: unknown): boolean {
  if (value === undefined || value === null) return false;
  if (typeof value === "string") return value.trim().length > 0;
  if (Array.isArray(value)) return value.length > 0;
  return typeof value !== "object" || Object.keys(value).length > 0;
}

function boundDynamicValue(value: unknown): unknown {
  if (value === undefined) return value;
  if (typeof value === "string") return truncateDetail(value, MAX_ON_DEMAND_BYTES);
  let json: string;
  try {
    json = JSON.stringify(value) ?? String(value);
  } catch {
    return "Value unavailable.";
  }
  return Buffer.byteLength(json, "utf8") <= MAX_ON_DEMAND_BYTES
    ? value
    : truncateDetail(json, MAX_ON_DEMAND_BYTES);
}

/** Preserve ordered image markers in truncated output so clients can load images by index. */
function boundToolResult(output: unknown): unknown {
  const omitted = omitToolOutputImageData(output);
  const bounded = boundDynamicValue(omitted);
  if (typeof bounded !== "string" || typeof omitted === "string") return bounded;
  const images = toolOutputImages(omitted);
  return images.length === 0
    ? bounded
    : [
        { type: "text", text: bounded },
        ...images.map((image) => ({ type: "image", mimeType: image.mimeType })),
      ];
}

function boundToolOutput(output: unknown): unknown {
  if (typeof output !== "object" || output === null || !("result" in output)) {
    return boundToolResult(output);
  }
  const app = readMcpAppOutput(output);
  if (app === undefined) return boundToolResult(output);
  // The app receives this result, so its image data stays unless it is too large to send.
  const fits = boundDynamicValue(output.result) === output.result;
  return {
    [MCP_APP_OUTPUT_KEY]: app,
    result: fits ? output.result : boundToolResult(output.result),
  };
}

export function projectTurnItemForDetail(item: OrchestrationV2TurnItem): OrchestrationV2TurnItem {
  switch (item.type) {
    case "error":
      return sanitizeWireErrorItem(item);
    case "command_execution":
      return {
        ...item,
        input: truncateDetail(item.input, MAX_ON_DEMAND_BYTES) ?? "",
        output: truncateDetail(item.output, MAX_ON_DEMAND_BYTES),
      };
    case "dynamic_tool": {
      const bounded = boundToolOutput(item.output);
      return {
        ...item,
        input: boundDynamicValue(item.input),
        output:
          item.status === "failed"
            ? sanitizeFailedDynamicToolOutput(bounded, item.toolName)
            : bounded,
      };
    }
    case "subagent":
      return {
        ...item,
        prompt: truncateDetail(item.prompt, MAX_ON_DEMAND_BYTES) ?? "",
        progress: truncateDetail(item.progress, MAX_ON_DEMAND_BYTES),
        result:
          item.result === null ? null : (truncateDetail(item.result, MAX_ON_DEMAND_BYTES) ?? null),
      };
    case "file_change":
      return {
        ...projectTurnItemForWire(item),
        ...(item.diffStr === undefined
          ? {}
          : { diffStr: truncateDetail(item.diffStr, MAX_ON_DEMAND_BYTES) }),
        ...(!item.diffStr?.trim() && item.oldStr !== undefined
          ? { oldStr: truncateDetail(item.oldStr, MAX_ON_DEMAND_BYTES) }
          : {}),
        ...(!item.diffStr?.trim() && item.newStr !== undefined
          ? { newStr: truncateDetail(item.newStr, MAX_ON_DEMAND_BYTES) }
          : {}),
      };
    case "handoff":
      return projectTurnItemForWire(item);
    default:
      return item;
  }
}

export function projectContextHandoffForWire(
  handoff: OrchestrationV2ContextHandoff,
): OrchestrationV2ContextHandoff {
  const { history: _history, delivery: _delivery, ...projected } = handoff;
  return { ...projected, summaryText: "" };
}

const RECENT_THREAD_FAILURE_LIMIT = 256;
const recentThreadFailures = new Map<string, OrchestrationV2ProviderFailure>();

function threadFailureKey(threadId: string, runId: string | null, rawMessage: string): string {
  return `${threadId}\0${runId ?? ""}\0${rawMessage}`;
}

function rememberThreadFailure(
  threadId: string,
  runId: string | null,
  failure: OrchestrationV2ProviderFailure,
): void {
  const key = threadFailureKey(threadId, runId, failure.message);
  recentThreadFailures.delete(key);
  recentThreadFailures.set(key, failure);
  if (recentThreadFailures.size > RECENT_THREAD_FAILURE_LIMIT) {
    const oldest = recentThreadFailures.keys().next().value;
    if (oldest !== undefined) recentThreadFailures.delete(oldest);
  }
}

function lookupThreadFailure(
  threadId: string,
  runId: string | null,
  rawMessage: string | null,
): OrchestrationV2ProviderFailure | null {
  if (rawMessage === null) return null;
  return recentThreadFailures.get(threadFailureKey(threadId, runId, rawMessage)) ?? null;
}

export function projectThreadProjectionForWire(
  projection: OrchestrationV2ThreadProjection,
): OrchestrationV2ThreadProjection {
  const projectedById = new Map<string, OrchestrationV2TurnItem>();
  const project = (item: OrchestrationV2TurnItem) => {
    const key = `${item.threadId}:${item.id}`;
    const existing = projectedById.get(key);
    if (existing !== undefined) return existing;
    const projected = projectTurnItemForWire(item);
    projectedById.set(key, projected);
    return projected;
  };
  const runsByInstance = new Map<string, Array<OrchestrationV2ThreadProjection["runs"][number]>>();
  for (const run of projection.runs) {
    let list = runsByInstance.get(run.providerInstanceId);
    if (list === undefined) {
      list = [];
      runsByInstance.set(run.providerInstanceId, list);
    }
    list.push(run);
  }
  const latestRunFailureByKey = new Map<string, OrchestrationV2ProviderFailure>();
  const unrunFailureByMessage = new Map<string, OrchestrationV2ProviderFailure>();
  for (const item of projection.turnItems) {
    if (item.type === "error") {
      rememberThreadFailure(projection.thread.id, item.runId ?? null, item.failure);
      if (item.runId !== null) {
        latestRunFailureByKey.set(`${item.runId}\0${item.failure.message}`, item.failure);
      } else {
        unrunFailureByMessage.set(item.failure.message, item.failure);
      }
    }
  }
  return {
    ...projection,
    checkpoints: projection.checkpoints.map(capCheckpointFiles),
    contextHandoffs: projection.contextHandoffs.map(projectContextHandoffForWire),
    providerSessions: projection.providerSessions.map((session) => {
      if (session.lastError === null) {
        return projectProviderSessionForWire(session, null);
      }
      // Only link a session error when its run provenance matches the instance's latest executed failed run (or an unrun snapshot).
      const instanceRuns = runsByInstance.get(session.providerInstanceId) ?? [];
      const latestRun = latestExecutedRun(instanceRuns);
      let linkedFailure: OrchestrationV2ProviderFailure | null = null;
      if (latestRun !== null) {
        if (latestRun.status === "failed") {
          const rootFailure = latestRootProviderFailure(latestRun, projection.turnItems);
          linkedFailure =
            rootFailure !== null && rootFailure.message === session.lastError
              ? rootFailure
              : (latestRunFailureByKey.get(`${latestRun.id}\0${session.lastError}`) ?? null);
        }
      } else {
        linkedFailure = unrunFailureByMessage.get(session.lastError) ?? null;
      }
      return projectProviderSessionForWire(session, linkedFailure);
    }),
    turnItems: projection.turnItems.map(project),
    visibleTurnItems: projection.visibleTurnItems.map((row) => ({
      ...row,
      item: project(row.item),
    })),
  };
}

export function projectDomainEventForWire(
  event: OrchestrationV2DomainEvent,
  matchedFailure?: OrchestrationV2ProviderFailure | null,
): OrchestrationV2DomainEvent {
  if (event.type === "turn-item.updated") {
    if (event.payload.type === "error") {
      rememberThreadFailure(
        event.threadId,
        event.runId ?? event.payload.runId ?? null,
        event.payload.failure,
      );
    }
    return { ...event, payload: projectTurnItemForWire(event.payload) };
  }
  if (event.type === "context-handoff.updated") {
    return { ...event, payload: projectContextHandoffForWire(event.payload) };
  }
  if (event.type === "checkpoint.captured") {
    return { ...event, payload: capCheckpointFiles(event.payload) };
  }
  if (event.type === "provider-session.attached" || event.type === "provider-session.updated") {
    const linkedFailure =
      matchedFailure !== undefined
        ? matchedFailure
        : lookupThreadFailure(event.threadId, event.runId ?? null, event.payload.lastError);
    return {
      ...event,
      payload: projectProviderSessionForWire(event.payload, linkedFailure),
    };
  }
  return event;
}

export function projectDomainEventsForWire(
  events: ReadonlyArray<OrchestrationV2DomainEvent>,
): ReadonlyArray<OrchestrationV2DomainEvent> {
  // Match each session error event strictly by runId + order (never cross-contaminating turns).
  const errorEntries: Array<{
    readonly index: number;
    readonly threadId: string;
    readonly runId: string | null;
    readonly failure: OrchestrationV2ProviderFailure;
  }> = [];
  for (let i = 0; i < events.length; i += 1) {
    const event = events[i]!;
    if (event.type === "turn-item.updated" && event.payload.type === "error") {
      errorEntries.push({
        index: i,
        threadId: event.threadId,
        runId: event.runId ?? event.payload.runId ?? null,
        failure: event.payload.failure,
      });
    }
  }
  const pairedErrors = new Set<number>();
  const pickFailureForSession = (
    index: number,
    event: Extract<
      OrchestrationV2DomainEvent,
      { readonly type: "provider-session.attached" | "provider-session.updated" }
    >,
  ): OrchestrationV2ProviderFailure | null => {
    const rawError = event.payload.lastError;
    if (rawError === null) return null;
    const eventRunId = event.runId ?? null;
    const candidates = errorEntries.filter(
      (entry) =>
        entry.threadId === event.threadId &&
        entry.failure.message === rawError &&
        entry.runId === eventRunId,
    );
    if (candidates.length === 0) {
      return lookupThreadFailure(event.threadId, eventRunId, rawError);
    }
    const prevUnpaired = candidates.findLast(
      (entry) => entry.index <= index && !pairedErrors.has(entry.index),
    );
    if (prevUnpaired !== undefined) {
      pairedErrors.add(prevUnpaired.index);
      return prevUnpaired.failure;
    }
    const nextUnpaired = candidates.find(
      (entry) => entry.index > index && !pairedErrors.has(entry.index),
    );
    if (nextUnpaired !== undefined) {
      pairedErrors.add(nextUnpaired.index);
      return nextUnpaired.failure;
    }
    if (eventRunId !== null) {
      const prevSameRun = candidates.findLast((entry) => entry.index <= index);
      return prevSameRun?.failure ?? candidates[0]?.failure ?? null;
    }
    return null;
  };
  return events.map((event, index) => {
    if (event.type === "provider-session.attached" || event.type === "provider-session.updated") {
      return projectDomainEventForWire(event, pickFailureForSession(index, event));
    }
    return projectDomainEventForWire(event);
  });
}

// Keyed on the stored event PubSub hands every subscriber, so all of them share one projection
// and LiveStreamBudget sizes it once. Consumers must not mutate the shared result.
const projectedStoredEvents = new WeakMap<OrchestrationV2StoredEvent, OrchestrationV2StoredEvent>();

export function projectStoredEventForWire(
  stored: OrchestrationV2StoredEvent,
): OrchestrationV2StoredEvent {
  const cached = projectedStoredEvents.get(stored);
  if (cached !== undefined) return cached;
  const isUnlinkedSessionError =
    (stored.event.type === "provider-session.attached" ||
      stored.event.type === "provider-session.updated") &&
    stored.event.payload.lastError !== null &&
    lookupThreadFailure(
      stored.event.threadId,
      stored.event.runId ?? null,
      stored.event.payload.lastError,
    ) === null;
  const event = projectDomainEventForWire(stored.event);
  if (event === stored.event) return stored;
  const projected = { ...stored, event };
  // Never freeze a fallback for an unlinked session error before its structured failure arrives.
  if (!isUnlinkedSessionError) {
    projectedStoredEvents.set(stored, projected);
  }
  return projected;
}

type ThreadStreamEvent = Extract<OrchestrationV2ThreadStreamItem, { readonly kind: "event" }>;

const threadStreamEvents = new WeakMap<OrchestrationV2StoredEvent, ThreadStreamEvent>();

/** For an event already projected for the wire; subscribers share the item and its cached size. */
export function threadStreamEventItem(stored: OrchestrationV2StoredEvent): ThreadStreamEvent {
  const cached = threadStreamEvents.get(stored);
  if (cached !== undefined) return cached;
  const item = { kind: "event" as const, sequence: stored.sequence, event: stored.event };
  threadStreamEvents.set(stored, item);
  return item;
}

const LIVE_DEDUPE_MEMORY = 32;

function remember<K, V>(memory: Map<K, V>, key: K, value: V): void {
  memory.delete(key);
  memory.set(key, value);
  if (memory.size > LIVE_DEDUPE_MEMORY) memory.delete(memory.keys().next().value as K);
}

/**
 * One per subscription, after coalescing, so it remembers only records the client received. A
 * record event comes before the turn item that repeats its body, so the item (or a repeated
 * subagent record) ships blank and marked. The other order, or a forgotten record, only costs
 * bytes: the repeat ships whole.
 */
export function makeLiveBodyDeduper(): (
  item: OrchestrationV2ThreadStreamItem,
) => OrchestrationV2ThreadStreamItem {
  const messageText = new Map<MessageId, string>();
  const checkpointFiles = new Map<CheckpointId, OrchestrationV2Checkpoint["files"]>();
  const subagents = new Map<NodeId, Pick<OrchestrationV2Subagent, "prompt" | "result">>();
  const source = {
    messageText: (id: MessageId) => messageText.get(id),
    checkpointFiles: (id: CheckpointId) => checkpointFiles.get(id),
    subagent: (id: NodeId) => subagents.get(id),
  };
  const rememberSubagent = ({ id, prompt, result }: OrchestrationV2Subagent) =>
    remember(subagents, id, { prompt, result });
  return (item) => {
    if (item.kind === "snapshot") {
      // The client now holds exactly these records; their bodies are never blanked.
      const { messages, checkpoints, subagents: records } = item.projection;
      for (const message of messages) remember(messageText, message.id, message.text);
      for (const checkpoint of checkpoints)
        remember(checkpointFiles, checkpoint.id, checkpoint.files);
      for (const subagent of records) rememberSubagent(subagent);
      return item;
    }
    if (item.kind !== "event") return item;
    const { event } = item;
    switch (event.type) {
      case "message.updated":
        remember(messageText, event.payload.id, event.payload.text);
        return item;
      case "checkpoint.captured":
        remember(checkpointFiles, event.payload.id, event.payload.files);
        return item;
      case "subagent.updated": {
        const payload = dedupeSubagentBodies(event.payload, subagents.get(event.payload.id));
        rememberSubagent(event.payload);
        return payload === event.payload ? item : { ...item, event: { ...event, payload } };
      }
      case "turn-item.updated": {
        const payload = dedupeTurnItemBodies(event.payload, source);
        return payload === event.payload ? item : { ...item, event: { ...event, payload } };
      }
      default:
        return item;
    }
  };
}

import type {
  NablaLifecycleItemEvidence,
  ProviderAdapterV2Event,
} from "@nabla-engine/provider-core/server/ProviderAdapter";
import { NABLA_MEMORY_CHECKPOINT_REMINDER } from "@nabla-engine/provider-core/server/runtimeInstructions";
import {
  isCanonicalNablaMemoryWriteTool,
  resolveEngineMcpToolId,
} from "@nabla-engine/shared/engineMcpToolPresentation";

import { isSuccessfulMemoryWriteOutput } from "@nabla-engine/shared/toolOutput";
export { isSuccessfulMemoryWriteOutput } from "@nabla-engine/shared/toolOutput";

const PROJECT_KEY_RE = /^project:[0-9a-f]{16}$/;
const MAX_ACTIVE_TURNS = 512;
const MAX_ITEMS_PER_TURN = 512;

export const NABLA_MEMORY_CHECKPOINT_SIGNAL = "nabla-memory-checkpoint";
export { NABLA_MEMORY_CHECKPOINT_TITLE } from "@nabla-engine/contracts";

// Private runtime seal preventing raw booleans or spoofed objects from unlocking exact-workspace recall.
const EXACT_WORKSPACE_PROOF_SEAL = Symbol("nabla.exactWorkspaceProof");

/**
 * Sealed proof issued only by a trusted host workspace isolation verifier.
 * Current hosts cannot independently prove exact worktree or Pro workspace isolation
 * without auth, policy, or schema changes, so production hosts never issue one.
 */
export interface ExactWorkspaceProof {
  readonly [EXACT_WORKSPACE_PROOF_SEAL]: true;
  readonly workspaceKey: string;
  readonly issuer: string;
}

export function isValidExactWorkspaceProof(proof: unknown): proof is ExactWorkspaceProof {
  if (typeof proof !== "object" || proof === null) {
    return false;
  }
  const candidate = proof as Partial<ExactWorkspaceProof>;
  return (
    candidate[EXACT_WORKSPACE_PROOF_SEAL] === true &&
    typeof candidate.workspaceKey === "string" &&
    PROJECT_KEY_RE.test(candidate.workspaceKey) &&
    typeof candidate.issuer === "string" &&
    candidate.issuer.trim().length > 0
  );
}

/** Unit-test-only factory; never called from production host paths today. */
export function issueExactWorkspaceProofForTests(
  workspaceKey: string,
  issuer = "test",
): ExactWorkspaceProof {
  if (!PROJECT_KEY_RE.test(workspaceKey)) {
    throw new Error(`Invalid workspaceKey for ExactWorkspaceProof: ${workspaceKey}`);
  }
  if (issuer.trim().length === 0) {
    throw new Error("Invalid issuer for ExactWorkspaceProof");
  }
  return Object.freeze({
    [EXACT_WORKSPACE_PROOF_SEAL]: true as const,
    workspaceKey,
    issuer,
  });
}

export type PreTurnGuideMode = "none" | "read_only" | "writable";

export interface PreTurnLifecycleInput {
  readonly nablaLinked: boolean;
  readonly taskThread: boolean;
  readonly readOnly: boolean;
  readonly workspaceProof?: ExactWorkspaceProof | null;
}

export interface PreTurnLifecycleDecision {
  readonly mode: "prompt_only" | "workspace_pack_eligible" | "skip";
  readonly guideMode: PreTurnGuideMode;
  readonly reason:
    | "not_nabla_linked"
    | "task_thread_uses_team_runner"
    | "workspace_scope_unverified"
    | "verified_exact_workspace";
}

export interface BeginTurnLifecycleInput extends PreTurnLifecycleInput {
  readonly threadId: string;
  readonly runId?: string | null | undefined;
  readonly attemptId?: string | null | undefined;
  readonly providerSessionId?: string | null | undefined;
  readonly sessionInstance?: object | null | undefined;
  readonly providerThreadId?: string | null | undefined;
  readonly rootNodeId?: string | null | undefined;
}

export interface ActiveTurnToken {
  readonly threadId: string;
  readonly runId: string;
  readonly attemptId: string | null;
  readonly providerSessionId: string | null;
  readonly sessionInstance: object | null;
  readonly generation: number;
}

export interface BeginTurnLifecycleResult {
  readonly decision: PreTurnLifecycleDecision;
  readonly token: ActiveTurnToken | null;
}

export interface EndOfTurnCheckpointInput {
  readonly nablaLinked: boolean;
  readonly taskThread: boolean;
  readonly readOnly: boolean;
  readonly substantiveWork: boolean;
  readonly wroteMemoryThisTurn: boolean;
}

export interface EndOfTurnCheckpointDecision {
  readonly emitReminder: boolean;
  readonly reason:
    | "not_nabla_linked"
    | "task_thread_uses_team_runner"
    | "read_only_suppressed"
    | "no_substantive_work"
    | "already_saved"
    | "turn_not_completed"
    | "emit_checkpoint";
  readonly reminder: string | null;
}

export interface TurnSettlementPreview {
  readonly decision: EndOfTurnCheckpointDecision;
  readonly token: ActiveTurnToken;
}

export interface TurnSettlementOptions {
  readonly completed: boolean;
  readonly runId?: string | null | undefined;
  readonly attemptId?: string | null | undefined;
  readonly providerSessionId?: string | null | undefined;
  readonly providerTurnId?: string | null | undefined;
}

export interface ActiveTurnLifecycleState {
  readonly runId: string | null;
  readonly attemptId: string | null;
  readonly providerSessionId: string | null;
  readonly providerTurnId: string | null;
  readonly generation: number;
  readonly nablaLinked: boolean;
  readonly taskThread: boolean;
  readonly readOnly: boolean;
  readonly guideMode: PreTurnGuideMode;
  readonly substantiveWork: boolean;
  readonly wroteMemoryThisTurn: boolean;
}

export interface LifecycleCounterSnapshot {
  readonly preTurnEvaluated: number;
  readonly preTurnPromptOnly: number;
  readonly preTurnPackEligible: number;
  readonly preTurnSkippedTaskThread: number;
  readonly preTurnSkippedUnlinked: number;
  readonly checkpointEvaluated: number;
  readonly checkpointEmitted: number;
  readonly checkpointSuppressedReadOnly: number;
  readonly checkpointSuppressedTaskThread: number;
  readonly checkpointSuppressedAlreadySaved: number;
  readonly checkpointSuppressedNoWork: number;
}

export interface ObservedTurnItemSummary {
  readonly id?: string | null | undefined;
  readonly type: string;
  readonly runId?: string | null | undefined;
  readonly attemptId?: string | null | undefined;
  readonly providerSessionId?: string | null | undefined;
  readonly providerTurnId?: string | null | undefined;
  readonly toolName?: string | null | undefined;
  readonly status?: string | null | undefined;
  readonly output?: unknown;
  readonly sessionScoped?: boolean | undefined;
  readonly lifecycle?: NablaLifecycleItemEvidence | undefined;
}

export type TurnItemEvidenceVerdict =
  | "ignore"
  | "non_substantive"
  | "substantive"
  | "memory_write_succeeded";

const SUBSTANTIVE_TURN_ITEM_TYPES = new Set([
  "file_change",
  "command_execution",
  "file_search",
  "web_search",
  "subagent",
]);

const PLACEHOLDER_OR_GENERIC_TOOLS = new Set([
  "tool",
  "mcp_tool",
  "other",
  "unknown",
  "think",
  "action required",
]);

const NON_SUBSTANTIVE_DISCOVERY_OR_CONTROL_TOOLS = new Set([
  "toolsearch",
  "tool_search",
  "omp_schema_read",
  "askuserquestion",
  "exitplanmode",
  "enterplanmode",
  "todowrite",
]);

// Positive identifier shape: real tool names never contain whitespace or end on a namespace separator.
const VALID_TOOL_IDENTIFIER_RE = /^[a-z0-9][a-z0-9_.:/-]*[a-z0-9]$/i;
const SINGLE_CHAR_TOOL_RE = /^[a-z0-9]$/i;
const INCOMPLETE_QUALIFIER_RE = /(?:__|[.:/])$/;
const EMPTY_QUALIFIER_PREFIX_RE = /^(?:__|[.:/])/;

/**
 * Normalizes provider-qualified MCP/dynamic tool names consistently with engine tool presentation
 * (`mcp__nabla-engine__...`, `nabla-engine....`, `nabla-engine-direct....`, OpenCode/ACP forms),
 * returning `null` for blank, malformed, incomplete-namespace, or prose-title strings.
 */
export function normalizeDynamicToolIdentity(toolName: string | null | undefined): string | null {
  if (typeof toolName !== "string") {
    return null;
  }
  const trimmed = toolName.trim();
  if (trimmed.length === 0) {
    return null;
  }
  if (INCOMPLETE_QUALIFIER_RE.test(trimmed) || EMPTY_QUALIFIER_PREFIX_RE.test(trimmed)) {
    return null;
  }
  const engineToolId = resolveEngineMcpToolId(trimmed);
  if (engineToolId !== null) {
    return engineToolId.toLowerCase();
  }
  const mcpMatch = /^mcp__(?<server>[^_]+(?:_[^_]+)*)__(?<tool>.+)$/i.exec(trimmed);
  if (mcpMatch?.groups) {
    const tool = mcpMatch.groups.tool?.trim() ?? "";
    if (tool.length === 0 || INCOMPLETE_QUALIFIER_RE.test(tool) || /\s/u.test(tool)) {
      return null;
    }
    return tool.toLowerCase();
  }
  const qualifiedMatch = /^(?<server>[a-z0-9_-]+)[.:/](?<tool>.+)$/i.exec(trimmed);
  if (qualifiedMatch?.groups) {
    const tool = qualifiedMatch.groups.tool?.trim() ?? "";
    if (tool.length === 0 || INCOMPLETE_QUALIFIER_RE.test(tool) || /\s/u.test(tool)) {
      return null;
    }
    return tool.toLowerCase();
  }
  // Reject arbitrary UI prose titles (spaces or synthetic diagnostic labels) as tool identities.
  if (!VALID_TOOL_IDENTIFIER_RE.test(trimmed) && !SINGLE_CHAR_TOOL_RE.test(trimmed)) {
    return null;
  }
  return trimmed.toLowerCase();
}

export function isNonSubstantiveDynamicTool(toolName: string | null | undefined): boolean {
  if (typeof toolName === "string" && /^unsupported acp update/i.test(toolName.trim())) {
    return true;
  }
  const normalized = normalizeDynamicToolIdentity(toolName);
  if (normalized === null) {
    return true;
  }
  if (PLACEHOLDER_OR_GENERIC_TOOLS.has(normalized)) {
    return true;
  }
  if (NON_SUBSTANTIVE_DISCOVERY_OR_CONTROL_TOOLS.has(normalized)) {
    return true;
  }
  return normalized.startsWith("nabla_memory_");
}

/**
 * Classifies a single turn item using positive execution evidence rather than a negative blacklist.
 */
export function classifyTurnItemEvidence(item: ObservedTurnItemSummary): TurnItemEvidenceVerdict {
  if (item.sessionScoped === true || item.lifecycle?.unprovenOrigin === true) {
    return "ignore";
  }

  const explicit = item.lifecycle?.classification;
  const completed = item.status === "completed";
  const rawName = item.lifecycle?.rawToolName ?? item.toolName;

  if (explicit === "non_substantive" || explicit === "unknown") {
    return "non_substantive";
  }
  if (explicit === "memory_write_succeeded") {
    // Independently verify canonical identity, completion, execution, and affirmative save payload.
    return completed &&
      item.lifecycle?.executed !== false &&
      isCanonicalNablaMemoryWriteTool(rawName) &&
      isSuccessfulMemoryWriteOutput(item.output)
      ? "memory_write_succeeded"
      : "non_substantive";
  }
  if (explicit === "substantive") {
    if (!((completed || item.lifecycle?.executed === true) && item.lifecycle?.executed !== false)) {
      return "non_substantive";
    }
    // Even with explicit substantive classification, reject non-substantive dynamic tool identities.
    if (rawName !== undefined && rawName !== null && isNonSubstantiveDynamicTool(rawName)) {
      return "non_substantive";
    }
    return "substantive";
  }

  // Without explicit execution proof from the adapter, only completed items qualify.
  if (!completed || item.lifecycle?.executed === false) {
    return "non_substantive";
  }

  if (SUBSTANTIVE_TURN_ITEM_TYPES.has(item.type)) {
    return "substantive";
  }

  if (item.type === "dynamic_tool") {
    const normalized = normalizeDynamicToolIdentity(rawName);
    if (normalized === "nabla_memory_write" || isCanonicalNablaMemoryWriteTool(rawName)) {
      return isCanonicalNablaMemoryWriteTool(rawName) && isSuccessfulMemoryWriteOutput(item.output)
        ? "memory_write_succeeded"
        : "non_substantive";
    }
    return isNonSubstantiveDynamicTool(rawName) ? "non_substantive" : "substantive";
  }

  return "non_substantive";
}

export function isSubstantiveTurnItem(item: ObservedTurnItemSummary): boolean {
  return classifyTurnItemEvidence(item) === "substantive";
}

type StoredItemEvidence = "non_substantive" | "substantive" | "memory_write_succeeded";

interface MutableActiveTurn {
  runId: string | null;
  attemptId: string | null;
  providerSessionId: string | null;
  sessionInstance: object | null;
  providerTurnId: string | null;
  providerTurnIds: Set<string>;
  admittedProviderTurnIds: Set<string>;
  providerThreadId: string | null;
  rootNodeId: string | null;
  token: ActiveTurnToken | null;
  generation: number;
  nablaLinked: boolean;
  taskThread: boolean;
  readOnly: boolean;
  guideMode: PreTurnGuideMode;
  itemEvidence: Map<string, StoredItemEvidence>;
  trustedWriteRecorded: boolean;
}

function turnHasSubstantiveWork(active: MutableActiveTurn): boolean {
  for (const verdict of active.itemEvidence.values()) {
    if (verdict === "substantive") {
      return true;
    }
  }
  return false;
}

function turnHasSuccessfulMemoryWrite(active: MutableActiveTurn): boolean {
  if (active.trustedWriteRecorded) {
    return true;
  }
  for (const verdict of active.itemEvidence.values()) {
    if (verdict === "memory_write_succeeded") {
      return true;
    }
  }
  return false;
}

function matchesTurnOrigin(
  active: MutableActiveTurn,
  origin: {
    readonly runId?: string | null | undefined;
    readonly attemptId?: string | null | undefined;
    readonly providerSessionId?: string | null | undefined;
    readonly providerTurnId?: string | null | undefined;
  },
): boolean {
  if (
    active.runId === null ||
    origin.runId === undefined ||
    origin.runId === null ||
    active.runId !== origin.runId
  ) {
    return false;
  }
  if (active.providerSessionId !== null && active.providerSessionId !== origin.providerSessionId) {
    return false;
  }
  if (active.attemptId !== null && active.attemptId !== origin.attemptId) {
    return false;
  }
  return origin.providerTurnId != null && active.providerTurnIds.has(origin.providerTurnId);
}

/**
 * Shared host memory lifecycle tracker for engine sessions.
 * Keeps automatic recall fail-closed to `prompt_only` without a sealed proof and emits one
 * visible checkpoint reminder per completed writable substantive turn without a proven save.
 */
export class NablaMemoryLifecycleTracker {
  private readonly counts: Record<keyof LifecycleCounterSnapshot, number> = {
    preTurnEvaluated: 0,
    preTurnPromptOnly: 0,
    preTurnPackEligible: 0,
    preTurnSkippedTaskThread: 0,
    preTurnSkippedUnlinked: 0,
    checkpointEvaluated: 0,
    checkpointEmitted: 0,
    checkpointSuppressedReadOnly: 0,
    checkpointSuppressedTaskThread: 0,
    checkpointSuppressedAlreadySaved: 0,
    checkpointSuppressedNoWork: 0,
  };

  private readonly activeTurns = new Map<string, MutableActiveTurn>();
  private eventTokens = new WeakMap<ProviderAdapterV2Event, ActiveTurnToken | null>();
  private nextGeneration = 1;
  private anonymousItemSeq = 1;

  evaluatePreTurn(input: PreTurnLifecycleInput): PreTurnLifecycleDecision {
    this.counts.preTurnEvaluated += 1;
    if (!input.nablaLinked) {
      this.counts.preTurnSkippedUnlinked += 1;
      return { mode: "skip", guideMode: "none", reason: "not_nabla_linked" };
    }
    if (input.taskThread) {
      this.counts.preTurnSkippedTaskThread += 1;
      return { mode: "skip", guideMode: "none", reason: "task_thread_uses_team_runner" };
    }
    const guideMode: PreTurnGuideMode = input.readOnly ? "read_only" : "writable";
    if (!isValidExactWorkspaceProof(input.workspaceProof)) {
      this.counts.preTurnPromptOnly += 1;
      return { mode: "prompt_only", guideMode, reason: "workspace_scope_unverified" };
    }
    this.counts.preTurnPackEligible += 1;
    return { mode: "workspace_pack_eligible", guideMode, reason: "verified_exact_workspace" };
  }

  private decideEndOfTurnCheckpoint(
    input: EndOfTurnCheckpointInput,
    recordCounters: boolean,
  ): EndOfTurnCheckpointDecision {
    if (recordCounters) {
      this.counts.checkpointEvaluated += 1;
    }
    if (!input.nablaLinked) {
      return { emitReminder: false, reason: "not_nabla_linked", reminder: null };
    }
    if (input.taskThread) {
      if (recordCounters) this.counts.checkpointSuppressedTaskThread += 1;
      return { emitReminder: false, reason: "task_thread_uses_team_runner", reminder: null };
    }
    if (input.readOnly) {
      if (recordCounters) this.counts.checkpointSuppressedReadOnly += 1;
      return { emitReminder: false, reason: "read_only_suppressed", reminder: null };
    }
    if (input.wroteMemoryThisTurn) {
      if (recordCounters) this.counts.checkpointSuppressedAlreadySaved += 1;
      return { emitReminder: false, reason: "already_saved", reminder: null };
    }
    if (!input.substantiveWork) {
      if (recordCounters) this.counts.checkpointSuppressedNoWork += 1;
      return { emitReminder: false, reason: "no_substantive_work", reminder: null };
    }
    if (recordCounters) this.counts.checkpointEmitted += 1;
    return {
      emitReminder: true,
      reason: "emit_checkpoint",
      reminder: NABLA_MEMORY_CHECKPOINT_REMINDER,
    };
  }

  private recordDecisionCounters(decision: EndOfTurnCheckpointDecision): void {
    if (decision.reason === "turn_not_completed") {
      return;
    }
    this.counts.checkpointEvaluated += 1;
    switch (decision.reason) {
      case "emit_checkpoint":
        this.counts.checkpointEmitted += 1;
        break;
      case "read_only_suppressed":
        this.counts.checkpointSuppressedReadOnly += 1;
        break;
      case "task_thread_uses_team_runner":
        this.counts.checkpointSuppressedTaskThread += 1;
        break;
      case "already_saved":
        this.counts.checkpointSuppressedAlreadySaved += 1;
        break;
      case "no_substantive_work":
        this.counts.checkpointSuppressedNoWork += 1;
        break;
      case "not_nabla_linked":
        break;
    }
  }

  evaluateEndOfTurnCheckpoint(input: EndOfTurnCheckpointInput): EndOfTurnCheckpointDecision {
    return this.decideEndOfTurnCheckpoint(input, true);
  }

  beginTurn(input: BeginTurnLifecycleInput): BeginTurnLifecycleResult {
    try {
      const decision = this.evaluatePreTurn(input);
      if (this.activeTurns.size >= MAX_ACTIVE_TURNS && !this.activeTurns.has(input.threadId)) {
        const oldestKey = this.activeTurns.keys().next().value;
        if (oldestKey !== undefined) {
          this.activeTurns.delete(oldestKey);
        }
      }
      const generation = this.nextGeneration++;
      const runId = input.runId ?? null;
      const attemptId = input.attemptId ?? null;
      const providerSessionId = input.providerSessionId ?? null;
      const sessionInstance = input.sessionInstance ?? null;
      const token =
        runId === null
          ? null
          : Object.freeze({
              threadId: input.threadId,
              runId,
              attemptId,
              providerSessionId,
              sessionInstance,
              generation,
            });
      this.activeTurns.set(input.threadId, {
        token,
        runId,
        attemptId,
        providerSessionId,
        sessionInstance,
        providerTurnId: null,
        providerTurnIds: new Set(),
        admittedProviderTurnIds: new Set(),
        providerThreadId: input.providerThreadId ?? null,
        rootNodeId: input.rootNodeId ?? null,
        generation,
        nablaLinked: input.nablaLinked,
        taskThread: input.taskThread,
        readOnly: input.readOnly,
        guideMode: decision.guideMode,
        itemEvidence: new Map(),
        trustedWriteRecorded: false,
      });
      return { decision, token };
    } catch {
      return {
        decision: { mode: "skip", guideMode: "none", reason: "not_nabla_linked" },
        token: null,
      };
    }
  }

  /**
   * The session pump sees native events before subscriber routing or sink awaits.
   * Stamp only root starts with matching native attempt/thread/session, and subsequent
   * items/terminal events with that admitted native turn. The stamp is runtime-only.
   */
  admitProviderEvent(
    event: ProviderAdapterV2Event,
    providerSessionId: string,
    sessionInstance: object,
  ): void {
    if (
      event.type !== "provider_turn.updated" &&
      event.type !== "turn_item.updated" &&
      event.type !== "turn.terminal"
    )
      return;
    if (this.eventTokens.has(event)) return;
    this.eventTokens.set(event, null);
    // Item deltas are hot; the app thread is already explicit on their native payload.
    if (event.type === "turn_item.updated") {
      const item = event.turnItem;
      const active = this.activeTurns.get(item.threadId);
      if (
        active?.token != null &&
        active.providerSessionId === providerSessionId &&
        active.sessionInstance === sessionInstance &&
        !event.sessionScoped &&
        !event.lifecycle?.unprovenOrigin &&
        item.runId === active.runId &&
        item.providerThreadId === active.providerThreadId &&
        item.providerTurnId !== null &&
        active.admittedProviderTurnIds.has(item.providerTurnId)
      )
        this.eventTokens.set(event, active.token);
      return;
    }
    for (const [threadId, active] of this.activeTurns) {
      if (
        active.providerSessionId !== providerSessionId ||
        active.sessionInstance !== sessionInstance ||
        active.token === null
      )
        continue;
      if (event.type === "provider_turn.updated") {
        const turn = event.providerTurn;
        if (
          turn.status !== "running" ||
          turn.runAttemptId !== active.attemptId ||
          turn.providerThreadId !== active.providerThreadId ||
          turn.nodeId !== active.rootNodeId ||
          (event.threadId !== undefined && event.threadId !== threadId)
        )
          continue;
        active.admittedProviderTurnIds.add(turn.id);
      } else if (
        event.providerThreadId !== active.providerThreadId ||
        !active.admittedProviderTurnIds.has(event.providerTurnId)
      )
        continue;
      this.eventTokens.set(event, active.token);
      return;
    }
  }

  tokenForProviderEvent(event: ProviderAdapterV2Event): ActiveTurnToken | undefined {
    return this.eventTokens.get(event) ?? undefined;
  }

  /** Test fixtures deliver events directly to the ingestor, without a native session pump. */
  captureRunTurnForTests(
    threadId: string,
    runId: string,
    attemptId: string,
    providerSessionId: string,
  ): ActiveTurnToken | undefined {
    const active = this.activeTurns.get(threadId);
    return active?.runId === runId &&
      active.attemptId === attemptId &&
      active.providerSessionId === providerSessionId
      ? (active.token ?? undefined)
      : undefined;
  }

  /** Binds the native provider turn ID from an admitted running root `provider_turn.updated` event. */
  bindProviderTurn(
    threadId: string,
    origin: {
      readonly runId?: string | null | undefined;
      readonly attemptId?: string | null | undefined;
      readonly providerSessionId?: string | null | undefined;
      readonly providerTurnId: string;
    },
    token: ActiveTurnToken | null | undefined,
  ): boolean {
    try {
      const active = this.activeTurns.get(threadId);
      if (
        active === undefined ||
        active.runId === null ||
        token == null ||
        active.token !== token
      ) {
        return false;
      }
      if (
        origin.runId === undefined ||
        origin.runId === null ||
        active.runId !== origin.runId ||
        (active.providerSessionId !== null &&
          active.providerSessionId !== origin.providerSessionId) ||
        (active.attemptId !== null && active.attemptId !== origin.attemptId)
      ) {
        return false;
      }
      active.providerTurnIds.add(origin.providerTurnId);
      active.providerTurnId = origin.providerTurnId;
      return true;
    } catch {
      return false;
    }
  }

  observeTurnItem(
    threadId: string,
    item: ObservedTurnItemSummary,
    token: ActiveTurnToken | null | undefined,
  ): void {
    try {
      const active = this.activeTurns.get(threadId);
      if (active === undefined || token == null || active.token !== token) {
        return;
      }
      if (!matchesTurnOrigin(active, item)) {
        return;
      }
      const verdict = classifyTurnItemEvidence(item);
      if (verdict === "ignore") {
        return;
      }
      const itemKey =
        item.id !== undefined && item.id !== null && item.id.length > 0
          ? item.id
          : `anon:${this.anonymousItemSeq++}`;
      if (active.itemEvidence.size >= MAX_ITEMS_PER_TURN && !active.itemEvidence.has(itemKey)) {
        return;
      }
      active.itemEvidence.set(itemKey, verdict);
    } catch {
      // Fail-open: lifecycle tracking must never interrupt turn ingestion.
    }
  }

  /**
   * Records a successful memory write ONLY when the caller already holds a trusted ActiveTurnToken
   * issued at turn start (never guessed from session-only threadId).
   */
  recordMemoryWrite(token: ActiveTurnToken | null | undefined): boolean {
    try {
      if (token === undefined || token === null) {
        return false;
      }
      const active = this.activeTurns.get(token.threadId);
      if (active === undefined || active.token !== token) {
        return false;
      }
      active.trustedWriteRecorded = true;
      return true;
    } catch {
      return false;
    }
  }

  /** Pure read-only preview returning a generation-bound settlement snapshot before EventSink commit. */
  previewTurnSettlement(
    threadId: string,
    options: TurnSettlementOptions,
    token: ActiveTurnToken | null | undefined,
  ): TurnSettlementPreview | null {
    try {
      const active = this.activeTurns.get(threadId);
      if (
        active === undefined ||
        token == null ||
        active.token !== token ||
        !matchesTurnOrigin(active, options)
      ) {
        return null;
      }
      const decision: EndOfTurnCheckpointDecision = !options.completed
        ? { emitReminder: false, reason: "turn_not_completed", reminder: null }
        : this.decideEndOfTurnCheckpoint(
            {
              nablaLinked: active.nablaLinked,
              taskThread: active.taskThread,
              readOnly: active.readOnly,
              substantiveWork: turnHasSubstantiveWork(active),
              wroteMemoryThisTurn: turnHasSuccessfulMemoryWrite(active),
            },
            false,
          );
      return {
        decision,
        token,
      };
    } catch {
      return null;
    }
  }

  /** Commit only the decision actually previewed for this generation before persistence. */
  commitTurnSettlement(
    threadId: string,
    options: TurnSettlementOptions,
    preview: TurnSettlementPreview | null,
  ): EndOfTurnCheckpointDecision | null {
    try {
      const active = this.activeTurns.get(threadId);
      if (
        active === undefined ||
        preview == null ||
        active.token !== preview.token ||
        !matchesTurnOrigin(active, options)
      )
        return null;
      this.activeTurns.delete(threadId);
      this.recordDecisionCounters(preview.decision);
      return preview.decision;
    } catch {
      return null;
    }
  }

  completeTurn(
    threadId: string,
    options: TurnSettlementOptions,
    token: ActiveTurnToken | null | undefined,
  ): EndOfTurnCheckpointDecision | null {
    return this.commitTurnSettlement(
      threadId,
      options,
      this.previewTurnSettlement(threadId, options, token),
    );
  }

  /** Generation-bound cleanup: only clears if this exact turn token is still active. */
  clearTurn(token: ActiveTurnToken | null | undefined): void {
    try {
      if (token === undefined || token === null) {
        return;
      }
      const active = this.activeTurns.get(token.threadId);
      if (
        active !== undefined &&
        active.generation === token.generation &&
        active.runId === token.runId &&
        active.sessionInstance === token.sessionInstance
      ) {
        this.activeTurns.delete(token.threadId);
      }
    } catch {
      // Fail-open
    }
  }

  /** Session-instance-bound cleanup: prevents stale release from clearing a replacement session. */
  clearSession(providerSessionId: string, sessionInstance?: object | null): void {
    try {
      for (const [threadId, active] of this.activeTurns) {
        if (active.providerSessionId !== providerSessionId) {
          continue;
        }
        if (sessionInstance !== undefined && active.sessionInstance !== sessionInstance) {
          continue;
        }
        this.activeTurns.delete(threadId);
      }
    } catch {
      // Fail-open
    }
  }

  clearThread(threadId: string): void {
    try {
      this.activeTurns.delete(threadId);
    } catch {
      // Fail-open
    }
  }

  getTurnState(threadId: string): ActiveTurnLifecycleState | undefined {
    const active = this.activeTurns.get(threadId);
    if (active === undefined) {
      return undefined;
    }
    return {
      runId: active.runId,
      attemptId: active.attemptId,
      providerSessionId: active.providerSessionId,
      providerTurnId: active.providerTurnId,
      generation: active.generation,
      nablaLinked: active.nablaLinked,
      taskThread: active.taskThread,
      readOnly: active.readOnly,
      guideMode: active.guideMode,
      substantiveWork: turnHasSubstantiveWork(active),
      wroteMemoryThisTurn: turnHasSuccessfulMemoryWrite(active),
    };
  }

  snapshot(): LifecycleCounterSnapshot {
    return { ...this.counts };
  }

  reset(): void {
    for (const key of Object.keys(this.counts) as Array<keyof LifecycleCounterSnapshot>) {
      this.counts[key] = 0;
    }
    this.activeTurns.clear();
    this.eventTokens = new WeakMap();
    this.anonymousItemSeq = 1;
  }
}

export const defaultNablaMemoryLifecycle = new NablaMemoryLifecycleTracker();

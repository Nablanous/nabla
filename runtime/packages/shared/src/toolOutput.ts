import {
  isProviderSendTurnSupportedImageMimeType,
  PROVIDER_SEND_TURN_MAX_IMAGE_BYTES,
} from "@nabla-engine/contracts";
import * as Predicate from "effect/Predicate";

import {
  HTML_RENDER_TOOL_NAME,
  readHtmlRenderReference,
  type HtmlRenderReference,
} from "./htmlRender.ts";
import {
  claudeMcpToolName,
  MCP_APP_OUTPUT_KEY,
  readMcpAppOutput,
  type McpAppReference,
} from "./mcpApp.ts";
import { resolveEngineMcpToolId } from "./engineMcpToolPresentation.ts";

export const SEND_TO_USER_TOOL_NAME = "send_to_user";
// 4,000 UTF-16 units stay inside MAX_PARSED_BYTES even as 3-byte characters.
export const SEND_TO_USER_MAX_LENGTH = 4_000;

const MAX_PARSED_BYTES = 16_384;
const MAX_METADATA_BYTES = 8_192;
const MAX_ID_LENGTH = 256;
const MAX_THREADS = 100;
const MAX_CONTENT_BLOCKS = 32;
const MAX_ENVELOPE_DEPTH = 4;
const MAX_ENVELOPE_NODES = 128;
const encoder = new TextEncoder();

// Checkpoint evidence is advisory: an entry ID is necessary, and any contradictory
// native failure in the recognized result envelope takes precedence over it.
function memoryWriteResultEvidence(value: unknown) {
  let persisted = false;
  let failed = false;
  let remainingNodes = MAX_ENVELOPE_NODES;
  let remainingBytes = MAX_PARSED_BYTES;
  const visit = (part: unknown, depth: number): void => {
    if (depth > MAX_ENVELOPE_DEPTH + 2 || remainingNodes-- <= 0) {
      failed = true;
      return;
    }
    if (typeof part === "string") {
      const text = part.trim();
      if (
        /^(?:error|failure|failed|denied|forbidden|refused|declined|rejected|aborted|cancelled|canceled|interrupted)(?:\s*:|$)/i.test(
          text,
        )
      ) {
        failed = true;
      }
      if (!text.startsWith("{") && !text.startsWith("[")) return;
      remainingBytes -= encoder.encode(text).byteLength;
      if (remainingBytes < 0) {
        failed = true;
        return;
      }
      try {
        visit(JSON.parse(text), depth + 1);
      } catch {
        failed = true;
      }
      return;
    }
    if (Array.isArray(part)) {
      if (part.length > MAX_CONTENT_BLOCKS) {
        failed = true;
        return;
      }
      for (const block of part) visit(block, depth + 1);
      return;
    }
    if (!Predicate.isObject(part)) return;
    if (
      part.isError === true ||
      part.is_error === true ||
      part.ok === false ||
      part.success === false ||
      part.executed === false ||
      (part.error !== undefined && part.error !== null && part.error !== false) ||
      (typeof part._tag === "string" && /(?:error|failure)$/i.test(part._tag.trim())) ||
      (typeof part.status === "string" &&
        /^(?:error|failure|failed|denied|forbidden|refused|declined|rejected|aborted|cancelled|canceled|interrupted)$/i.test(
          part.status.trim(),
        ))
    ) {
      failed = true;
    }
    if (
      Predicate.isObject(part.entry) &&
      !Array.isArray(part.entry) &&
      typeof part.entry.id === "string" &&
      part.entry.id.trim().length > 0
    ) {
      persisted = true;
    }
    // Only recognized result envelopes and content blocks, not arbitrary nested payloads.
    for (const key of ["structuredContent", "result", "content", "text"] as const) {
      if (part[key] !== undefined) visit(part[key], depth + 1);
    }
  };
  visit(value, 0);
  return { persisted, failed };
}

/** Detects potential save results before provider projection can discard failure markers. */
export function isMemoryWriteResultTool(toolName: string | null | undefined): boolean {
  return (
    typeof toolName === "string" &&
    (resolveEngineMcpToolId(toolName) === "nabla_memory_write" ||
      /(?:^|[.:/_])nabla_memory_write$/i.test(toolName.trim()))
  );
}

export function hasMemoryWriteFailure(value: unknown): boolean {
  return memoryWriteResultEvidence(value).failed;
}

export function isSuccessfulMemoryWriteOutput(value: unknown): boolean {
  const { persisted, failed } = memoryWriteResultEvidence(value);
  return persisted && !failed;
}

interface ResultReadBudget {
  remainingBytes: number;
  remainingNodes: number;
  exceeded: boolean;
}

interface ResultEnvelope {
  data?: Record<PropertyKey, unknown>;
  failed: boolean;
}

interface NetworkMessageAnswer {
  to: string;
  /** What Nabla calls an assistant, whose address says less. */
  name?: string;
  state: "sent" | "refused";
  note?: string;
}

interface CompactToolOutput {
  isError?: true;
  threadId?: string;
  messageId?: string;
  taskId?: string;
  scheduledTaskId?: string;
  requestId?: string;
  studioTool?: string;
  status?: "rolled_back";
  htmlRender?: HtmlRenderReference;
  [MCP_APP_OUTPUT_KEY]?: McpAppReference;
  thread?: { threadId: string };
  /** The Routine a chat agent saved, which Nabla's card of it follows. */
  routine?: { id: string };
  report?: { id: string };
  /** A setup request is a reference only. Nabla reads the review from its own session. */
  request?: { id: string; routineId: string };
  threads?: Array<{ threadId?: string; status?: "rolled_back" }>;
  linkedCount?: number;
  unlinkedCount?: number;
  sentMessage?: string;
  /** What became of an organization message, which the sender's chat shows as a line of its own. */
  orgMessage?: {
    state: "delivered" | "held" | "waiting" | "refused";
    note?: string;
    deadlineAt?: string;
  };
  /** The same for a Nabla network message: one entry for each recipient, by its address. */
  networkMessages?: Array<NetworkMessageAnswer>;
}

function readResult(value: unknown, budget: ResultReadBudget, depth = 0): ResultEnvelope {
  if (depth > MAX_ENVELOPE_DEPTH || budget.remainingNodes-- <= 0) {
    budget.exceeded = true;
    return { failed: false };
  }
  if (typeof value === "string") {
    if (value.length > budget.remainingBytes) {
      budget.exceeded = true;
      return { failed: false };
    }
    const bytes = encoder.encode(value).byteLength;
    if (bytes > budget.remainingBytes) {
      budget.exceeded = true;
      return { failed: false };
    }
    budget.remainingBytes -= bytes;
    try {
      return readResult(JSON.parse(value), budget, depth + 1);
    } catch {
      return { failed: false };
    }
  }
  if (Array.isArray(value)) {
    if (value.length > MAX_CONTENT_BLOCKS) {
      budget.exceeded = true;
      return { failed: false };
    }
    let data: ResultEnvelope["data"];
    let failed = false;
    for (const block of value) {
      const text = Predicate.isObject(block) ? block.text : undefined;
      const result = readResult(
        Predicate.isObject(text) ? (text.text ?? text) : text,
        budget,
        depth + 1,
      );
      data ??= result.data;
      failed ||= result.failed;
      if (budget.exceeded) break;
    }
    return { ...(data === undefined ? {} : { data }), failed };
  }
  if (!Predicate.isObject(value)) return { failed: false };
  const failed =
    value.isError === true ||
    value.is_error === true ||
    value._tag === "OrchestratorMcpFailure" ||
    value.error != null;
  const content = value.structuredContent ?? value.content;
  if (content !== undefined) {
    const nested = readResult(content, budget, depth + 1);
    return { ...nested, failed: failed || nested.failed };
  }
  return { data: value, failed };
}

function boundedId(value: unknown): string | undefined {
  if (typeof value !== "string" || value.length > MAX_ID_LENGTH || value.trim() === "") {
    return undefined;
  }
  return Array.from(value).join("");
}

const MAX_ORG_NOTE_LENGTH = 400;

/**
 * The answer of `nabla_org_message_send`, `{ id, to, state, note }` or `{ state, code, note }`, or
 * what an earlier pass kept of it.
 */
function readOrgMessageAnswer(
  data: Record<PropertyKey, unknown>,
): CompactToolOutput["orgMessage"] | undefined {
  const kept = Predicate.isObject(data.orgMessage) ? data.orgMessage : undefined;
  const { state, note, deadlineAt } = kept ?? data;
  if (state !== "delivered" && state !== "held" && state !== "waiting" && state !== "refused") {
    return undefined;
  }
  const answers =
    state === "refused"
      ? typeof data.code === "string"
      : typeof data.id === "string" && data.id.startsWith("om_");
  if (kept === undefined && !answers) return undefined;
  const deadline =
    typeof deadlineAt === "string" && deadlineAt.trim().length > 0 && deadlineAt.length <= 64
      ? { deadlineAt: deadlineAt.trim() }
      : {};
  return { state, ...noteOf(note), ...deadline };
}

const noteOf = (note: unknown) => {
  const why = typeof note === "string" ? note.trim().slice(0, MAX_ORG_NOTE_LENGTH) : "";
  return why === "" ? {} : { note: why };
};

/** A message goes to at most eight recipients. */
const MAX_NETWORK_RECIPIENTS = 8;
const NETWORK_ADDRESS = /^(?:thread|pa|chat):\S/;

/**
 * The answer of `nabla_network_send`: `{ id: "nm_…", to, to_name?, state, … }` for a recipient that
 * has the message, `{ to, state: "refused", code, note }` for one that does not, and
 * `{ messages: […] }` with one of these for each of several; or what an earlier pass kept of it. Why
 * a message did not go is kept; the other notes tell the agent what to do next.
 */
function readNetworkMessages(
  data: Record<PropertyKey, unknown>,
): Array<NetworkMessageAnswer> | undefined {
  const kept = Array.isArray(data.networkMessages) ? data.networkMessages : undefined;
  const rows = kept ?? (Array.isArray(data.messages) ? data.messages : [data]);
  if (rows.length === 0 || rows.length > MAX_NETWORK_RECIPIENTS) return undefined;
  const messages: Array<NetworkMessageAnswer> = [];
  for (const row of rows) {
    if (!Predicate.isObject(row)) return undefined;
    const to = boundedId(row.to);
    const refused = row.state === "refused";
    const answers =
      kept !== undefined
        ? refused || row.state === "sent"
        : refused
          ? typeof row.code === "string"
          : typeof row.id === "string" && row.id.startsWith("nm_");
    if (to === undefined || !answers || !(refused || NETWORK_ADDRESS.test(to))) return undefined;
    const name = boundedId(kept === undefined ? row.to_name : row.name);
    messages.push({
      to,
      ...(name === undefined ? {} : { name }),
      ...(refused ? { state: "refused", ...noteOf(row.note) } : { state: "sent" }),
    });
  }
  return messages;
}

export function compactDynamicToolOutput(value: unknown): CompactToolOutput | undefined {
  const budget: ResultReadBudget = {
    remainingBytes: MAX_PARSED_BYTES,
    remainingNodes: MAX_ENVELOPE_NODES,
    exceeded: false,
  };
  const result = readResult(value, budget);
  const output: CompactToolOutput = result.failed ? { isError: true } : {};
  const data = budget.exceeded ? undefined : result.data;
  if (data !== undefined) {
    for (const key of [
      "threadId",
      "messageId",
      "taskId",
      "scheduledTaskId",
      "requestId",
      "studioTool",
    ] as const) {
      const id = boundedId(data[key]);
      if (id !== undefined) output[key] = id;
    }
    if (data.status === "rolled_back") output.status = "rolled_back";
    for (const key of ["linkedCount", "unlinkedCount"] as const) {
      const count = data[key];
      if (typeof count === "number" && Number.isSafeInteger(count)) output[key] = count;
    }
    if (
      typeof data.sentMessage === "string" &&
      data.sentMessage.trim() !== "" &&
      data.sentMessage.length <= SEND_TO_USER_MAX_LENGTH
    ) {
      output.sentMessage = data.sentMessage;
    }
    const htmlRender = readHtmlRenderReference(data.htmlRender);
    if (htmlRender !== undefined) output.htmlRender = htmlRender;
    const mcpApp = readMcpAppOutput(data);
    if (mcpApp !== undefined) output[MCP_APP_OUTPUT_KEY] = mcpApp;
    const nestedThreadId = Predicate.isObject(data.thread)
      ? boundedId(data.thread.threadId)
      : undefined;
    if (nestedThreadId !== undefined) output.thread = { threadId: nestedThreadId };
    const routineId = Predicate.isObject(data.routine) ? boundedId(data.routine.id) : undefined;
    if (routineId !== undefined) output.routine = { id: routineId };
    const reportId = Predicate.isObject(data.report) ? boundedId(data.report.id) : undefined;
    if (reportId !== undefined && /^rep_[0-7][0-9A-HJKMNP-TV-Z]{25}$/.test(reportId)) {
      output.report = { id: reportId };
    }
    if (Predicate.isObject(data.request)) {
      const id = boundedId(data.request.id);
      const target = boundedId(data.request.routineId);
      if (id !== undefined && target !== undefined) output.request = { id, routineId: target };
    }
    // The refusal of an organization message names no recipient.
    const networkMessages = readNetworkMessages(data);
    const orgMessage = networkMessages === undefined ? readOrgMessageAnswer(data) : undefined;
    if (networkMessages !== undefined) output.networkMessages = networkMessages;
    if (orgMessage !== undefined) output.orgMessage = orgMessage;

    if (Array.isArray(data.threads)) {
      let complete = data.threads.length <= MAX_THREADS;
      const threads: NonNullable<CompactToolOutput["threads"]> = [];
      if (complete) {
        for (const entry of data.threads) {
          if (!Predicate.isObject(entry)) {
            complete = false;
            break;
          }
          const threadId = boundedId(entry.threadId);
          const rolledBack = entry.status === "rolled_back";
          if (threadId === undefined && !rolledBack) {
            complete = false;
            break;
          }
          threads.push({
            ...(threadId === undefined ? {} : { threadId }),
            ...(rolledBack ? { status: "rolled_back" as const } : {}),
          });
        }
      }
      if (complete) output.threads = threads;
      else {
        // Partial batches or top-level ids make the summary parser report a false creation count.
        delete output.threadId;
        delete output.status;
      }
    }
  }
  const oversized = () => encoder.encode(JSON.stringify(output)).byteLength > MAX_METADATA_BYTES;
  if (oversized()) {
    delete output.threads;
    delete output.threadId;
    delete output.status;
  }
  const app = output[MCP_APP_OUTPUT_KEY];
  if (app?.csp !== undefined && oversized()) {
    const { csp: _csp, ...rest } = app;
    output[MCP_APP_OUTPUT_KEY] = rest;
  }
  if (oversized()) delete output[MCP_APP_OUTPUT_KEY];
  return Object.keys(output).length === 0 ? undefined : output;
}

// OpenCode 2 Code Mode reports a script's nested Nabla tool calls as one item with the script's result.
const OPENCODE_CODE_MODE_TOOL_NAME = "execute";

export function htmlRenderFromToolItem(item: {
  readonly toolName: string | null | undefined;
  readonly output?: unknown;
}): HtmlRenderReference | undefined {
  if (
    item.toolName !== OPENCODE_CODE_MODE_TOOL_NAME &&
    resolveEngineMcpToolId(item.toolName) !== HTML_RENDER_TOOL_NAME
  ) {
    return undefined;
  }
  const output = compactDynamicToolOutput(item.output);
  return output?.isError ? undefined : output?.htmlRender;
}

/** The text `send_to_user` showed the user, which clients render as the agent's own words. */
export function sentMessageFromToolItem(item: {
  readonly toolName: string | null | undefined;
  readonly output?: unknown;
}): string | undefined {
  if (
    item.toolName !== OPENCODE_CODE_MODE_TOOL_NAME &&
    resolveEngineMcpToolId(item.toolName) !== SEND_TO_USER_TOOL_NAME
  ) {
    return undefined;
  }
  const output = compactDynamicToolOutput(item.output);
  return output?.isError ? undefined : output?.sentMessage;
}

/** The thread-owned file `preview_recording_stop` stored for the agent. */
export function previewRecordingIdFromToolItem(item: {
  readonly toolName: string | null | undefined;
  readonly output?: unknown;
}): string | undefined {
  if (resolveEngineMcpToolId(item.toolName) !== "preview_recording_stop") return undefined;
  const budget: ResultReadBudget = {
    remainingBytes: MAX_PARSED_BYTES,
    remainingNodes: MAX_ENVELOPE_NODES,
    exceeded: false,
  };
  const result = readResult(item.output, budget);
  return result.failed || budget.exceeded ? undefined : boundedId(result.data?.id);
}

/** Accept app references only when server and tool match the item, so tools cannot impersonate another app source. */
export function mcpAppFromToolItem(item: {
  readonly toolName: string | null | undefined;
  readonly output?: unknown;
}): McpAppReference | undefined {
  const app = compactDynamicToolOutput(item.output)?.[MCP_APP_OUTPUT_KEY];
  return app !== undefined &&
    (item.toolName === `${app.server}.${app.tool}` ||
      item.toolName === claudeMcpToolName(app.server, app.tool))
    ? app
    : undefined;
}

// A superset of every needle below, so most outputs are rejected by this single scan.
const FAILURE_HINT =
  /enoent|no such|no files found|not found|commandnotfound|not recognized|cannot (?:find path|be found)|exit/i;

/** Some providers report completion even when command output describes a failure. */
export function toolOutputIndicatesFailure(text: string): boolean {
  return (
    FAILURE_HINT.test(text) &&
    (/file not found|no files found|enoent|no such file|commandnotfoundexception|command not found|is not recognized as the name of a cmdlet|a parameter cannot be found that matches parameter name/i.test(
      text,
    ) ||
      (/cannot find path/i.test(text) && /because it does not exist/i.test(text)) ||
      (/is not recognized/i.test(text) && /the term '/i.test(text)) ||
      /exit(?:ed)? with exit code\s+[1-9]\d*/i.test(text) ||
      /exit code(?:\s*:\s*|\s+)[1-9]\d*\b/i.test(text))
  );
}

export interface ToolOutputImage {
  readonly mimeType: string;
  readonly data?: string;
}

/** Raster types only, so agent SVG/HTML cannot be served inline. */
export function readToolOutputImage(block: unknown): ToolOutputImage | null {
  if (!Predicate.isObject(block) || block.type !== "image") return null;
  const source = Predicate.isObject(block.source) ? block.source : undefined;
  if (source !== undefined && source.type !== "base64") return null;
  const mimeType = source === undefined ? block.mimeType : source.media_type;
  const data = source === undefined ? block.data : source.data;
  if (typeof mimeType !== "string" || !isProviderSendTurnSupportedImageMimeType(mimeType)) {
    return null;
  }
  const image = { mimeType: mimeType.toLowerCase() };
  return typeof data === "string" ? { ...image, data } : image;
}

function outputBlocks(value: unknown): ReadonlyArray<unknown> {
  if (Array.isArray(value)) return value;
  if (Predicate.isObject(value) && Array.isArray(value.content)) return value.content;
  return [value];
}

export const MAX_TOOL_OUTPUT_IMAGES = 8;

export const MAX_TOOL_OUTPUT_IMAGE_BASE64_LENGTH =
  Math.ceil(PROVIDER_SEND_TURN_MAX_IMAGE_BYTES / 3) * 4;

export function toolOutputImageBlocks(value: unknown): ReadonlyArray<unknown> {
  const blocks: unknown[] = [];
  for (const block of outputBlocks(value)) {
    if (readToolOutputImage(block) === null) continue;
    blocks.push(block);
    if (blocks.length === MAX_TOOL_OUTPUT_IMAGES) break;
  }
  return blocks;
}

/** Order defines the shared tool-output-image asset index. */
export function toolOutputImages(value: unknown): ReadonlyArray<ToolOutputImage> {
  return toolOutputImageBlocks(value).flatMap((block) => readToolOutputImage(block) ?? []);
}

export function mcpToolResultOutput(result: {
  readonly content?: unknown;
  readonly structuredContent?: unknown;
}): unknown {
  const structuredContent =
    (Array.isArray(result.structuredContent) || Predicate.isObject(result.structuredContent)) &&
    Object.keys(result.structuredContent).length === 0
      ? undefined
      : result.structuredContent;
  if (structuredContent != null && toolOutputImages(result.content).length > 0) {
    return { content: result.content, structuredContent };
  }
  return structuredContent ?? result.content;
}

export function omitToolOutputImageData(value: unknown): unknown {
  const omit = (block: unknown) => {
    const image = readToolOutputImage(block);
    return image?.data === undefined ? block : { type: "image", mimeType: image.mimeType };
  };
  if (Array.isArray(value)) return value.map(omit);
  if (Predicate.isObject(value) && Array.isArray(value.content)) {
    return { ...value, content: value.content.map(omit) };
  }
  return omit(value);
}

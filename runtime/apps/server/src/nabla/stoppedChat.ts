import {
  isDelegatedAppThread,
  nablaOrgMessageFrame,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  type OrchestrationV2ThreadProjection,
} from "@nabla-engine/contracts";
import { latestExecutedRun, runRanAfter } from "@nabla-engine/shared/orchestrationV2ThreadError";
import { USER_STOP_REASON } from "../orchestration-v2/RunExecutionService.ts";

type Message = Pick<OrchestrationV2ConversationMessage, "createdBy" | "creationSource" | "text">;

/** The person's Stop: in Chat and the terminal chat, and in the Workspace (`project_sessions.py`). */
const PERSON_STOPS = [USER_STOP_REASON, "Stopped from Workspace"];

/**
 * Another agent's words: what `engine_thread_send` and the Nabla network stamp `(agent, mcp)`, and
 * an organization message that a session wrote, which arrives as the owner's own (interface 4.9).
 */
export const fromAnotherAgent = (message: Message) =>
  (message.createdBy === "agent" && message.creationSource === "mcp") ||
  (nablaOrgMessageFrame(message)?.from ?? null) !== null;

/** Work that runs past a Stop by itself, so it does not say that the person wants to go on. */
const runsByItself = (
  message: Pick<
    OrchestrationV2ConversationMessage,
    "createdBy" | "creationSource" | "scheduledTaskId"
  >,
) =>
  message.scheduledTaskId !== undefined ||
  message.creationSource === "provider" ||
  (message.createdBy !== "user" && message.creationSource === "server");

/**
 * What ran or waits to run since the person stopped the chat; undefined if nobody did. A delegated
 * chat stops with its parent and goes on when that one says so.
 */
export function runsSinceStop({
  thread,
  runs,
  turnItems,
}: Pick<OrchestrationV2ThreadProjection, "thread" | "runs" | "turnItems">) {
  if (isDelegatedAppThread(thread)) return;
  // A single Stop can also mark older runs waiting for a restart continuation.
  const requests = new Map(
    turnItems
      .filter((item) => item.type === "run_interrupt_request")
      .map((item) => [item.runId, item.message]),
  );
  if (requests.size === 0) return;
  const stopped = latestExecutedRun(runs.filter((run) => requests.has(run.id)));
  if (stopped === null || !PERSON_STOPS.includes(requests.get(stopped.id) ?? "")) return;
  return runs.filter((run) =>
    run.status === "queued"
      ? run.queueHeld !== true
      : !(run.status === "cancelled" && run.startedAt === null) && runRanAfter(run, stopped),
  );
}

export function stillStopped(
  later: ReadonlyArray<OrchestrationV2Run> | undefined,
  messages: ReadonlyArray<OrchestrationV2ConversationMessage>,
) {
  if (later === undefined) return false;
  if (later.length === 0) return true;
  const alone = new Set(messages.filter(runsByItself).map((message) => message.id));
  return later.every((run) => alone.has(run.userMessageId));
}

/** Where the person's next turn goes while the provider still stops: before what agents sent. */
export function beforeWaitingMessages(
  held: ReadonlyArray<OrchestrationV2Run>,
  messages: ReadonlyArray<OrchestrationV2ConversationMessage>,
) {
  const waiting = new Set(messages.filter(fromAnotherAgent).map((message) => message.id));
  let first: number | undefined;
  for (const run of held) {
    if (!waiting.has(run.userMessageId)) continue;
    const position = run.queuePosition ?? run.ordinal;
    if (first === undefined || position < first) first = position;
  }
  return first;
}

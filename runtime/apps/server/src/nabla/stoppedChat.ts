import {
  CommandId,
  isDelegatedAppThread,
  type OrchestrationV2Command,
  nablaOrgMessageFrame,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  type OrchestrationV2ThreadProjection,
  type OrchestrationV2TurnItem,
  type ProviderDriverKind,
  type RunId,
} from "@nabla-engine/contracts";
import { latestExecutedRun, runRanAfter } from "@nabla-engine/shared/orchestrationV2ThreadError";
import type { IdAllocatorV2Derive } from "@nabla-engine/provider-core/server/IdAllocator";
import { unreadSteerNotice } from "./claudeSteer.ts";
import { FORCE_STOP_REASON, USER_STOP_REASON } from "../orchestration-v2/RunExecutionService.ts";

type Message = Pick<OrchestrationV2ConversationMessage, "createdBy" | "creationSource" | "text">;
type MessageDispatch = Extract<OrchestrationV2Command, { type: "message.dispatch" }>;
/** The row of a message or notice that joined a running turn. */
export type Steer = Extract<OrchestrationV2TurnItem, { type: "user_message" | "notification" }>;

/** The person's Stop: in Chat and the terminal chat, and in the Workspace (`project_sessions.py`). */
const personStop = (reason: string | undefined) =>
  reason === USER_STOP_REASON ||
  reason === FORCE_STOP_REASON ||
  reason === "Stopped from Workspace";

/** The person's Stop replaces an agent's; nothing replaces the person's. */
export const stopRequestReason = (earlier: string | undefined, next: string | undefined) => {
  const incoming = next ?? USER_STOP_REASON;
  if (earlier === undefined) return incoming;
  if (personStop(earlier)) return earlier;
  return personStop(incoming) ? incoming : earlier;
};

/**
 * Another agent's words: what `engine_thread_send` and the Nabla network stamp `(agent, mcp)`, and
 * an organization message that a session wrote, which arrives as the owner's own (interface 4.9).
 */
export const fromAnotherAgent = (message: Message) =>
  (message.createdBy === "agent" && message.creationSource === "mcp") ||
  (nablaOrgMessageFrame(message)?.from ?? null) !== null;

// Only the worker and Stop recovery can mark a follow-up. JSON commands cannot carry a symbol.
const followUp = Symbol("nabla.internalSteerFollowUp");
export const internalSteerFollowUp = { [followUp]: true } as const;

/** Only the original message can vouch for the author of an internal retry. */
export const followUpGuest = (
  command: MessageDispatch,
  messages: ReadonlyArray<OrchestrationV2ConversationMessage>,
) =>
  followUp in command
    ? messages.find(
        (message) => message.threadId === command.threadId && message.id === command.messageId,
      )?.context?.guest
    : undefined;

const unreadAtRestart = Symbol("nabla.unreadAtRestart");

/** What a restart left unread goes back to its place in line and waits there, held. */
export const backAfterRestart = (
  run: OrchestrationV2Run,
  command: MessageDispatch,
): MessageDispatch =>
  Object.assign(command, internalSteerFollowUp, {
    [unreadAtRestart]: true,
    steerFollowUpOfRunId: run.id,
    steerFollowUpAfterRunOrdinal: run.ordinal,
  });

export const isBackAfterRestart = (command: MessageDispatch) => unreadAtRestart in command;

/** A retry from the sender can race the move or arrive after the new turn started. */
export function repeatsAgentMessage(
  {
    thread,
    messages,
    runs,
    turnItems,
  }: Pick<OrchestrationV2ThreadProjection, "thread" | "messages" | "runs" | "turnItems">,
  command: Extract<OrchestrationV2Command, { type: "message.dispatch" }>,
) {
  if (followUp in command || !fromAnotherAgent(command) || isDelegatedAppThread(thread))
    return false;
  const original = messages.find((message) => message.id === command.messageId);
  if (!original || !fromAnotherAgent(original)) return false;
  // A steer on an unstopped run can still need the worker's completion fallback.
  return (
    runs.some((run) => run.userMessageId === original.id) ||
    turnItems.some(
      (item) =>
        item.type === "run_interrupt_request" &&
        item.runId === original.runId &&
        personStop(item.message),
    )
  );
}

export const isUnreadAgentSteer = (
  item: OrchestrationV2TurnItem,
): item is Extract<OrchestrationV2TurnItem, { type: "user_message" }> =>
  item.type === "user_message" &&
  item.unreadAtStop === true &&
  item.status === "cancelled" &&
  fromAnotherAgent(item);

export function redeliversAgentSteers(
  { thread, turnItems }: Pick<OrchestrationV2ThreadProjection, "thread" | "turnItems">,
  runId: RunId,
) {
  return (
    !isDelegatedAppThread(thread) &&
    turnItems.some(
      (item) =>
        item.type === "run_interrupt_request" && item.runId === runId && personStop(item.message),
    )
  );
}

/** Cancellation alone is not evidence. Keep the proof tied to the actual interrupted run. */
export function unreadAgentSteers(
  { thread, turnItems }: Pick<OrchestrationV2ThreadProjection, "thread" | "turnItems">,
  run: OrchestrationV2Run,
) {
  if (run.status !== "interrupted") return [];
  const hold = redeliversAgentSteers({ thread, turnItems }, run.id);
  return turnItems.flatMap((item) =>
    item.runId === run.id && isUnreadAgentSteer(item)
      ? [
          {
            item,
            retry:
              hold &&
              (item.inputIntent === "steer" || item.inputIntent === "promoted_queued_to_steer"),
          },
        ]
      : [],
  );
}

export function steerNoticeEvent(
  derive: IdAllocatorV2Derive,
  item: Steer,
  runId: RunId,
  driver: ProviderDriverKind | undefined,
  occurredAt: OrchestrationV2TurnItem["updatedAt"],
  cutBy: "stop" | "restart" = "stop",
) {
  const provider =
    driver === "claudeAgent"
      ? "Claude"
      : driver === "opencode"
        ? "OpenCode"
        : driver === "codex"
          ? "Codex"
          : "The provider";
  const [signal, words] =
    item.type === "user_message"
      ? [`unconfirmed-steer:${item.messageId}`, item]
      : [
          `unconfirmed-notice:${item.id}`,
          {
            createdBy: "agent" as const,
            creationSource: "server" as const,
            text: item.detail ?? item.summary,
          },
        ];
  return {
    type: "turn-item.updated",
    threadId: item.threadId,
    runId,
    ...(item.nodeId === null ? {} : { nodeId: item.nodeId }),
    occurredAt,
    payload: {
      id: derive.runSignalTurnItem({ runId, signal }),
      threadId: item.threadId,
      runId,
      nodeId: item.nodeId,
      providerThreadId: item.providerThreadId,
      providerTurnId: item.providerTurnId,
      nativeItemRef: null,
      parentItemId: null,
      ordinal: 0,
      type: "system_notice",
      status: "completed",
      ...unreadSteerNotice(words, provider, cutBy),
      startedAt: occurredAt,
      completedAt: occurredAt,
      updatedAt: occurredAt,
    },
  } as const;
}

/** Forwarding a guest's words never makes them the owner's own steer. */
export const steerCreationSource = (
  message: Pick<OrchestrationV2ConversationMessage, "context" | "creationSource">,
) => message.context?.guest ? "server" : message.creationSource;

/** Reuse the declined-steer path so the original message, sender and receipt stay together. */
export function retryUnreadSteer(
  run: OrchestrationV2Run,
  message: OrchestrationV2ConversationMessage,
): Extract<OrchestrationV2Command, { type: "message.dispatch" }> {
  return {
    type: "message.dispatch",
    commandId: CommandId.make(`command:unread-steer:${run.id}:${message.id}`),
    ...internalSteerFollowUp,
    threadId: run.threadId,
    messageId: message.id,
    steerFollowUpOfRunId: run.id,
    steerFollowUpAfterRunOrdinal: run.ordinal,
    dispatchMode: { type: "queue_after_active" },
    text: message.text,
    attachments: message.attachments,
    ...(message.context ? { context: message.context } : {}),
    createdBy: message.createdBy,
    creationSource: steerCreationSource(message),
    ...(message.scheduledTaskId === undefined ? {} : { scheduledTaskId: message.scheduledTaskId }),
    ...(message.senderThreadId === undefined ? {} : { senderThreadId: message.senderThreadId }),
    ...(message.linkedSender === undefined ? {} : { linkedSender: message.linkedSender }),
  };
}

/**
 * A returning steer keeps its original place. At Stop the person's next turn goes first. After a
 * restart nobody has gone on yet, so it stands before all that was queued behind the cut run.
 */
export function steerFollowUpQueuePosition(
  {
    runs,
    messages,
    turnItems,
  }: Pick<OrchestrationV2ThreadProjection, "runs" | "messages" | "turnItems">,
  command: Extract<OrchestrationV2Command, { type: "message.dispatch" }>,
) {
  const after = command.steerFollowUpAfterRunOrdinal;
  if (command.steerFollowUpOfRunId === undefined || after === undefined) return;
  const behind = (isAhead: (run: OrchestrationV2Run) => boolean) =>
    runs.reduce(
      (position, run) =>
        run.status === "queued" && (run.ordinal <= after || isAhead(run))
          ? Math.max(position, (run.queuePosition ?? run.ordinal) + 1)
          : position,
      1,
    );
  if (isBackAfterRestart(command)) return behind((run) => run.restartUnreadOfRunId !== undefined);
  const steer = turnItems.find(
    (item) => item.type === "user_message" && item.messageId === command.messageId,
  );
  // Earlier steers get newer runs but keep their turn-item ordinals.
  const ahead = new Set(
    turnItems.flatMap((item) =>
      item.type === "user_message" && item.ordinal < (steer?.ordinal ?? -1) ? [item.messageId] : [],
    ),
  );
  if (steer?.type === "user_message" && steer.unreadAtStop) {
    const later = runs.filter(
      (run) => run.status === "queued" && run.ordinal > after && !ahead.has(run.userMessageId),
    );
    return beforeWaitingMessages(later, messages);
  }
  return behind((run) => ahead.has(run.userMessageId));
}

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
  if (stopped === null || !personStop(requests.get(stopped.id))) return;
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

/** Held messages a later completed turn releases on its own, without waiting for the person. */
export const releasesOnItsOwn = (
  message: Pick<
    OrchestrationV2ConversationMessage,
    "createdBy" | "creationSource" | "scheduledTaskId" | "text" | "notification"
  >,
  stopped: boolean,
): boolean => {
  // A held question or approval request still needs the person after a scheduled turn.
  if (
    stopped &&
    message.createdBy === "agent" &&
    message.creationSource === "server" &&
    message.notification?.source.kind === "delegated_task" &&
    message.notification.outcome === "updated"
  )
    return false;
  return fromAnotherAgent(message)
    ? !stopped
    : message.createdBy !== "user" || message.scheduledTaskId !== undefined;
};

/** Insert before the first waiting agent message, keeping the rest of the queue in order. */
export function beforeWaitingMessages(
  queued: ReadonlyArray<OrchestrationV2Run>,
  messages: ReadonlyArray<OrchestrationV2ConversationMessage>,
) {
  if (queued.length === 0) return;
  const waiting = new Set(messages.filter(fromAnotherAgent).map((message) => message.id));
  let first: number | undefined;
  for (const run of queued) {
    if (!waiting.has(run.userMessageId)) continue;
    const position = run.queuePosition ?? run.ordinal;
    if (first === undefined || position < first) first = position;
  }
  return first;
}

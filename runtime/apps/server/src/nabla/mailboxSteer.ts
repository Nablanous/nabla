import {
  CommandId,
  type OrchestrationV2Command,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2Run,
  type OrchestrationV2ServerCommand,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";

/**
 * What the engine tells an agent by itself while it works: a handed-over task's result, that
 * task's question, the end of a command. Claude keeps such a notice in line until its next step
 * and says when it was read, so only then does the notice count as delivered (D902).
 */
type Notice = Extract<OrchestrationV2TurnItem, { type: "notification" }>;
type MessageDispatch = Extract<OrchestrationV2Command, { type: "message.dispatch" }>;

export const isMailboxMessage = (
  message: Pick<
    OrchestrationV2ConversationMessage,
    "creationSource" | "delegatedCompletion" | "notification"
  >,
) =>
  message.creationSource === "server" &&
  (message.delegatedCompletion !== undefined || message.notification !== undefined);

/** Only a steered notice is ever pending: every other one is written once its turn has it. */
export const waitsForReading = (
  item: OrchestrationV2TurnItem | null,
): item is Notice & { readonly status: "pending" } =>
  item?.type === "notification" && item.status === "pending";

/** The provider said that the agent read a steered notice. The engine's own rows name no driver. */
export const isReadNotice = (event: OrchestrationV2DomainEvent) =>
  event.type === "turn-item.updated" &&
  event.driver !== undefined &&
  event.payload.type === "notification" &&
  event.payload.source.kind === "delegated_task" &&
  event.payload.status === "completed";

// Only the end of a run can send a notice back to the queue. JSON commands cannot carry a symbol.
const backInLine = Symbol("nabla.noticeBackInLine");

export const goesBackInLine = (command: MessageDispatch) => backInLine in command;

/** The same message once more, behind the run that ended without reading it. */
export function noticeBackInLine(
  run: OrchestrationV2Run,
  message: OrchestrationV2ConversationMessage,
): MessageDispatch {
  const command: MessageDispatch = {
    type: "message.dispatch",
    commandId: CommandId.make(`command:unread-notice:${run.id}:${message.id}`),
    threadId: run.threadId,
    messageId: message.id,
    dispatchMode: { type: "queue_after_active" },
    text: message.text,
    attachments: message.attachments,
    createdBy: message.createdBy,
    creationSource: message.creationSource,
    ...(message.delegatedCompletion === undefined
      ? {}
      : { delegatedCompletion: message.delegatedCompletion }),
    ...(message.notification === undefined ? {} : { notification: message.notification }),
  };
  return Object.assign(command, { [backInLine]: true });
}

/** What brings a notice again that a run ended without reading. Nothing when its result has moved on. */
export function repeatNotice(
  run: OrchestrationV2Run,
  message: OrchestrationV2ConversationMessage,
  parentRun: OrchestrationV2Run | undefined,
): OrchestrationV2ServerCommand | undefined {
  if (message.delegatedCompletion !== undefined) {
    const cohort = parentRun?.delegatedCompletion;
    if (cohort?.disposition !== "open" || cohort.delivery?.messageId !== message.id) return;
    // The agent read every result with task_status first; only the siblings still wait.
    if (cohort.delivery.taskIds.length === 0)
      return {
        type: "notification.delivery.accept",
        commandId: CommandId.make(`command:mailbox-settled:${run.id}:${message.id}`),
        threadId: run.threadId,
        messageId: message.id,
      };
  }
  return noticeBackInLine(run, message);
}

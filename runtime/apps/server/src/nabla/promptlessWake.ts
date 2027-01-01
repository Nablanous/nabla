import type {
  OrchestrationV2ConversationMessage,
  OrchestrationV2ProviderThread,
  OrchestrationV2Run,
  OrchestrationV2ThreadProjection,
  ProviderDriverKind,
} from "@nabla-engine/contracts";
import { runRanAfter } from "@nabla-engine/shared/orchestrationV2ThreadError";

// Buffered continuations drain output already produced by the provider. Codex prompts instead.
export function isPromptlessWake(
  message: Pick<OrchestrationV2ConversationMessage, "createdBy" | "creationSource">,
  driver: ProviderDriverKind | undefined,
): boolean {
  return (
    driver !== "codex" && message.createdBy === "agent" && message.creationSource === "provider"
  );
}

// A queued account switch can resume the same native conversation on a new row.
export function continuesWakeConversation(
  previous: OrchestrationV2ProviderThread | undefined,
  current: OrchestrationV2ProviderThread | undefined,
): boolean {
  const nativeId = previous?.nativeThreadRef?.nativeId;
  return (
    nativeId != null &&
    previous?.driver === current?.driver &&
    current?.nativeThreadRef?.nativeId === nativeId
  );
}

// Turn start reads earlier commands but omits wakes. Only undelivered handoffs and
// restart notes need to distinguish a previous wake from a real prompt.
export function missingWakeMessageIds(
  projection: Pick<OrchestrationV2ThreadProjection, "runs" | "messages" | "contextHandoffs">,
  run: OrchestrationV2Run,
) {
  const pending = new Set(
    projection.contextHandoffs.flatMap((handoff) =>
      handoff.status === "ready" && handoff.delivery === undefined ? [handoff.targetRunId] : [],
    ),
  );
  const lostWork = projection.runs.filter(
    (source) =>
      source.providerThreadId === run.providerThreadId &&
      source.restartCancelledBackgroundWork?.length,
  );
  if (pending.size === 0 && lostWork.length === 0) return [];
  const loaded = new Set(projection.messages.map((message) => message.id));
  return projection.runs.flatMap((source) =>
    !loaded.has(source.userMessageId) &&
    ((source.status === "completed" && pending.has(source.id)) ||
      (source.providerThreadId === run.providerThreadId &&
        lostWork.some((lost) => runRanAfter(source, lost))))
      ? [source.userMessageId]
      : [],
  );
}

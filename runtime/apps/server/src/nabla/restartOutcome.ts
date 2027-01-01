import {
  idleCompactionOf,
  isProviderNativeSubagentThread,
  type MessageId,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  type OrchestrationV2RuntimeRequest,
  type OrchestrationV2ThreadProjection,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import { derive } from "@nabla-engine/provider-core/server/IdAllocator";
import type * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";

import { isNativeMaintenanceCommand } from "../orchestration-v2/CommandPolicy.ts";
import { isBufferedProviderNotification } from "../orchestration-v2/NotificationMailbox.ts";
import type { ProjectionRuntimeRecoveryState } from "../orchestration-v2/ProjectionStore.ts";
import { neverStarted } from "../orchestration-v2/RestartBackgroundNote.ts";
import { restartContinuationRun } from "../orchestration-v2/RestartContinuation.ts";
import { waitsForReading } from "./mailboxSteer.ts";
import { releasesOnItsOwn, runsSinceStop, stillStopped } from "./stoppedChat.ts";

/**
 * Questions that stay open over a restart. The provider's callback is gone, but their words are
 * saved, so the person's next message answers them in any thread that takes messages.
 */
export const questionsKeptOpen = (
  projection: Pick<ProjectionRuntimeRecoveryState, "thread" | "runtimeRequests" | "turnItems">,
): ReadonlyArray<OrchestrationV2RuntimeRequest> =>
  projection.runtimeRequests.filter(
    (request) =>
      request.status === "pending" &&
      request.kind === "user_input" &&
      request.responseCapability.type === "live" &&
      projection.turnItems.some(
        (item) =>
          item.type === "user_input_request" &&
          item.requestId === request.id &&
          item.nodeId === request.nodeId &&
          item.questions.length > 0 &&
          item.questions.every((question) => question.question.trim().length > 0),
      ) &&
      !isProviderNativeSubagentThread(projection.thread),
  );

/**
 * Whether recovery sends this message again when the provider had not taken it. What a person
 * wrote waits for them in the held queue instead, and a provider's own notice is gone.
 */
const sentAgain = (message: OrchestrationV2ConversationMessage | undefined): boolean =>
  message !== undefined &&
  message.notification === undefined &&
  (message.scheduledTaskId !== undefined ||
    message.delegatedCompletion !== undefined ||
    (message.creationSource === "mcp" && message.createdBy !== "user"));

/**
 * Words sent into the turn that its agent has not read yet. Restart pause waits for these to be
 * read before resting the chat (`restartPause.ts`), while recovery still redelivers them on cut.
 */
export const hasUnreadWords = (
  { turnItems }: Pick<ProjectionRuntimeRecoveryState, "turnItems">,
  run: Pick<OrchestrationV2Run, "id" | "userMessageId">,
): boolean =>
  turnItems.some(
    (item) =>
      item.runId === run.id &&
      (waitsForReading(item)
        ? item.source.kind !== "delegated_task" || item.outcome === "updated"
        : item.type === "user_message" &&
          item.status === "pending" &&
          item.messageId !== run.userMessageId),
  );

/**
 * Whether the run's agent takes words into its turn without saying when it read them. Such a row
 * counts as done from the start, so nothing shows whether a restart would still drop its words.
 */
const readsWithoutSaying = (
  { providerThreads, providerSessions }: ProjectionRuntimeRecoveryState,
  run: Pick<OrchestrationV2Run, "providerThreadId">,
): boolean => {
  const thread = providerThreads.find(({ id }) => id === run.providerThreadId);
  const turns = providerSessions.find(({ id }) => id === thread?.providerSessionId)?.capabilities
    .turns;
  return turns?.supportsActiveSteering === true && turns.activeSteeringConfirmsRead !== true;
};

/**
 * Whether a restart leaves this thread's work whole (Nabla D903): its turn goes on by itself, or
 * it only waits for an answer the person can still give. It reads ahead of time what
 * `ProviderRuntimeRecoveryService` then does, so an update need not ask about such a thread.
 */
export const goesOnAfterRestart = Effect.fn("nabla.goesOnAfterRestart")(function* <E>(input: {
  /** With the runs the provider never took rewound (`rewindUnacceptedRuns`). */
  readonly projection: ProjectionRuntimeRecoveryState;
  readonly now: DateTime.Utc;
  /** The project's `continueThreadsAfterServerUpdate`. */
  readonly continues: boolean;
  readonly messageOf: (
    run: OrchestrationV2Run,
  ) => Effect.Effect<OrchestrationV2ConversationMessage | undefined, E>;
  /** The run's messages and notices, read ones too: the prompt it began with and what came later. */
  readonly wordsOf: (
    run: OrchestrationV2Run,
  ) => Effect.Effect<ReadonlyArray<Pick<OrchestrationV2TurnItem, "id">>, E>;
  /** All runs and stop requests, read only when a queued agent message needs `stillStopped`. */
  readonly stopsOf?: () => Effect.Effect<
    Pick<OrchestrationV2ThreadProjection, "runs" | "turnItems">,
    E
  >;
}) {
  const { projection } = input;
  const loaded = new Map<MessageId, OrchestrationV2ConversationMessage | undefined>();
  const readMessage = (target: OrchestrationV2Run) => {
    if (loaded.has(target.userMessageId)) return Effect.succeed(loaded.get(target.userMessageId));
    return input.messageOf(target).pipe(
      Effect.map((message) => {
        loaded.set(target.userMessageId, message);
        return message;
      }),
    );
  };
  const questions = questionsKeptOpen(projection);
  const lost = projection.runtimeRequests.some(
    (request) =>
      request.status === "pending" &&
      request.kind !== "dynamic_tool_call" &&
      request.kind !== "auth_refresh" &&
      request.responseCapability.type !== "message" &&
      !questions.includes(request),
  );
  // An approval ends with the process that asked for it, and its turn is not continued.
  if (lost) return false;
  const run = projection.runs.findLast(
    ({ status }) =>
      status === "preparing" ||
      status === "starting" ||
      status === "running" ||
      status === "waiting",
  );
  if (run !== undefined && readsWithoutSaying(projection, run)) {
    const prompt = derive.userTurnItem({ messageId: run.userMessageId });
    if ((yield* input.wordsOf(run)).some(({ id }) => id !== prompt)) return false;
  }
  const awaitsAnswer = questions.length > 0;
  // Recovery holds queued runs; only messages that release on their own go on after the turn.
  const waiting = projection.runs.filter(
    ({ status, queueHeld, restartUnreadOfRunId }) =>
      status === "queued" && queueHeld !== true && restartUnreadOfRunId === undefined,
  );
  if (waiting.length > 0) {
    if (!awaitsAnswer && (run === undefined || !input.continues || run.status === "preparing"))
      return false;
    const queued: Array<OrchestrationV2ConversationMessage> = [];
    for (const candidate of waiting) {
      const message = yield* readMessage(candidate);
      if (
        message === undefined ||
        isBufferedProviderNotification(message) ||
        !releasesOnItsOwn(message, false)
      )
        return false;
      queued.push(message);
    }
    // The person's answer starts a new turn even after a Stop or with continuation off.
    if (!awaitsAnswer && queued.some((message) => !releasesOnItsOwn(message, true))) {
      if (input.stopsOf === undefined) return false;
      const history = yield* input.stopsOf();
      // Recovery holds every queued run before a later turn checks whether the chat is stopped.
      const later = runsSinceStop({
        thread: projection.thread,
        runs: history.runs.map((candidate) =>
          candidate.status === "queued" ? { ...candidate, queueHeld: true } : candidate,
        ),
        turnItems: history.turnItems,
      });
      const laterMessages: Array<OrchestrationV2ConversationMessage> = [];
      for (const after of later ?? []) {
        const message = yield* readMessage(after);
        if (message !== undefined) laterMessages.push(message);
      }
      const stopped = stillStopped(later, laterMessages);
      if (!queued.every((message) => releasesOnItsOwn(message, stopped))) return false;
    }
  }
  if (awaitsAnswer || run === undefined) return true;
  // Recovery cancels a run whose workspace is still being prepared.
  if (!input.continues || run.status === "preparing") return false;
  if (run.status === "waiting") return true;
  const prompt = yield* readMessage(run);
  if (run.status === "starting" && neverStarted(run))
    return run.restartUnreadOfRunId !== undefined || sentAgain(prompt);
  // Nobody continues a `/compact` someone asked for. One Nabla sent on its own is no loss.
  if (
    prompt !== undefined &&
    isNativeMaintenanceCommand(prompt) &&
    idleCompactionOf(prompt) !== "beforeCacheExpires"
  )
    return false;
  return restartContinuationRun(projection, input.now) !== undefined;
});

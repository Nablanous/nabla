/**
 * Words and notices that joined a turn which a restart cut before its agent had read them. The
 * provider drops them with its process. Nabla puts each one back in line, held, and lets go of the
 * line in the turn that continues. A chat that does not continue says what may not have arrived.
 */
import {
  CommandId,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2Run,
  type OrchestrationV2ServerCommand,
  type OrchestrationV2TurnItem,
  type ProviderDriverKind,
  type RunId,
  type ThreadId,
} from "@nabla-engine/contracts";
import type { IdAllocatorV2Derive } from "@nabla-engine/provider-core/server/IdAllocator";
import { runRanAfter } from "@nabla-engine/shared/orchestrationV2ThreadError";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";

import { isActiveRun } from "../orchestration-v2/CommandPolicy.ts";
import type * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import { cancelledBeforeStart } from "../orchestration-v2/RestartBackgroundNote.ts";
import * as MailboxSteer from "./mailboxSteer.ts";
import * as StoppedChat from "./stoppedChat.ts";

/** The chat's latest turn. One that a restart cancelled before it started took over nothing. */
export const lastRun = (runs: ReadonlyArray<OrchestrationV2Run>): OrchestrationV2Run | undefined =>
  runs.reduce<OrchestrationV2Run | undefined>(
    (latest, run) =>
      run.status === "queued" ||
      cancelledBeforeStart(run) ||
      (latest !== undefined && !runRanAfter(run, latest))
        ? latest
        : run,
    undefined,
  );

/**
 * The cut turn that Nabla is still to continue. A wake before it would end that turn's work. Few
 * turns are ever cancelled, so asking stays cheap in a long chat.
 */
export const cutRunToContinue = Effect.fn("RestartUnread.cutRunToContinue")(function* <E>(
  chats: Pick<ProjectionStore.ProjectionStoreV2["Service"], "getThreadRecords">,
  awaitsContinuation: (run: OrchestrationV2Run) => Effect.Effect<boolean, E>,
  threadId: ThreadId,
) {
  const { runs } = yield* chats.getThreadRecords(threadId, ["runs"], {
    runStatuses: ["cancelled"],
  });
  const cut = lastRun(runs);
  return cut !== undefined && (yield* awaitsContinuation(cut)) ? cut : undefined;
});

/** What joined the run's turn and its agent has not read. Only a provider that says so leaves it. */
export const isUnread = (
  derive: IdAllocatorV2Derive,
  item: OrchestrationV2TurnItem,
  run: OrchestrationV2Run,
): item is StoppedChat.Steer =>
  item.status === "pending" &&
  (item.type === "notification" ||
    (item.type === "user_message" &&
      (item.inputIntent === "steer" || item.inputIntent === "promoted_queued_to_steer"))) &&
  item.id !== derive.userTurnItem({ messageId: run.userMessageId });

/** The chat's line for words that nobody brings again. A task's result has its own delivery. */
export const lostWords = (
  derive: IdAllocatorV2Derive,
  item: StoppedChat.Steer,
  run: OrchestrationV2Run,
  driver: ProviderDriverKind | undefined,
  occurredAt: DateTime.Utc,
) =>
  item.type === "notification" &&
  item.source.kind === "delegated_task" &&
  item.outcome !== "updated"
    ? undefined
    : {
        ...StoppedChat.steerNoticeEvent(derive, item, run.id, driver, occurredAt, "restart"),
        providerInstanceId: run.providerInstanceId,
      };

const wasUnread = (item: OrchestrationV2TurnItem): item is StoppedChat.Steer =>
  item.status === "cancelled" &&
  (item.type === "notification" || (item.type === "user_message" && item.unreadAtStop === true));

const isWords = (message: OrchestrationV2ConversationMessage) =>
  message.notification === undefined && message.delegatedCompletion === undefined;

export const make = <WriteError, SendError, StartError, ReadError>(engine: {
  readonly chats: Pick<
    ProjectionStore.ProjectionStoreV2["Service"],
    "getThreadRecords" | "getRun" | "getMessagesById" | "getTurnItem" | "hasRunInterruptRequest"
  >;
  readonly derive: IdAllocatorV2Derive;
  readonly withLock: <A, E, R>(
    threadId: ThreadId,
    effect: Effect.Effect<A, E, R>,
  ) => Effect.Effect<A, E, R>;
  readonly write: (
    events: ReadonlyArray<Omit<OrchestrationV2DomainEvent, "id">>,
  ) => Effect.Effect<void, WriteError>;
  readonly send: (command: OrchestrationV2ServerCommand) => Effect.Effect<unknown, SendError>;
  /** Starts the next one in line, under the chat's lock, unless a turn is at work. */
  readonly startNext: (threadId: ThreadId) => Effect.Effect<void, StartError>;
  /** Whether the run a restart cut is still to be continued. */
  readonly awaitsContinuation: (run: OrchestrationV2Run) => Effect.Effect<boolean, ReadError>;
}) => {
  const { chats, derive, withLock, write } = engine;

  const send = (command: OrchestrationV2ServerCommand, run: OrchestrationV2Run) =>
    engine.send(command).pipe(
      Effect.catchCause((cause) =>
        Effect.logWarning("Could not bring back what a restart left unread", {
          threadId: run.threadId,
          runId: run.id,
          commandId: command.commandId,
          cause,
        }),
      ),
    );

  const bringBack = Effect.fn("RestartUnread.bringBack")(function* (
    run: OrchestrationV2Run,
    message: OrchestrationV2ConversationMessage,
  ) {
    const parentRunId = message.delegatedCompletion?.parentRunId;
    const command = isWords(message)
      ? StoppedChat.retryUnreadSteer(run, message)
      : MailboxSteer.repeatNotice(
          run,
          message,
          parentRunId === undefined ? undefined : yield* chats.getRun(run.threadId, parentRunId),
        );
    if (command === undefined) return;
    yield* send(
      command.type === "message.dispatch" ? StoppedChat.backAfterRestart(run, command) : command,
      run,
    );
  });

  /** Each unread word of the cut run goes back in line, or the chat says that it was lost. */
  const settle = Effect.fn("RestartUnread.settle")(function* (
    run: OrchestrationV2Run,
    goesOn: boolean,
  ) {
    const { threadId } = run;
    const { thread, turnItems, messages, providerThreads } = yield* chats.getThreadRecords(
      threadId,
      ["turnItems", "messages", "providerThreads"],
      {
        turnItemTypes: ["user_message", "notification"],
        turnItemRunIds: [run.id],
        turnItemStatuses: ["cancelled"],
        messageRoles: ["user"],
        messageRunIds: [run.id],
        providerThreadIds: run.providerThreadId === null ? [] : [run.providerThreadId],
      },
    );
    const inUse = thread.archivedAt === null && thread.deletedAt === null;
    for (const item of turnItems
      .filter(wasUnread)
      .toSorted((left, right) => left.ordinal - right.ordinal)) {
      const message = messages.find(({ id }) => derive.userTurnItem({ messageId: id }) === item.id);
      if (message === undefined || message.id === run.userMessageId) continue;
      const line = lostWords(derive, item, run, providerThreads[0]?.driver, yield* DateTime.now);
      const told =
        line === undefined
          ? Effect.succeed(false)
          : chats
              .getTurnItem({ threadId, itemId: line.payload.id })
              .pipe(Effect.map((existing) => existing !== null));
      // The person has read that these words were lost, so they must not turn up after all.
      if (yield* told) continue;
      if (goesOn && inUse) yield* bringBack(run, message);
      if (line === undefined) continue;
      // The command can succeed without moving the message, or fail after it did.
      yield* withLock(
        threadId,
        Effect.gen(function* () {
          const current = (yield* chats.getMessagesById(threadId, [message.id])).get(message.id);
          if (current?.runId === run.id && !(yield* told)) yield* write([line]);
        }),
      );
    }
  });

  const stoppedByPerson = Effect.fn("RestartUnread.stoppedByPerson")(function* (
    threadId: ThreadId,
  ) {
    const later = StoppedChat.runsSinceStop(
      yield* chats.getThreadRecords(threadId, ["runs", "turnItems"], {
        turnItemTypes: ["run_interrupt_request", "user_message"],
      }),
    );
    if (later === undefined) return false;
    const { messages } = yield* chats.getThreadRecords(threadId, ["messages"], {
      messageIds: later.map((run) => run.userMessageId),
    });
    return StoppedChat.stillStopped(later, messages);
  });

  /** Words join the turn that goes on, as they had joined the cut one. Notices follow that turn. */
  const letGo = Effect.fn("RestartUnread.letGo")(function* (threadId: ThreadId) {
    const joining = yield* withLock(
      threadId,
      Effect.gen(function* () {
        const { runs } = yield* chats.getThreadRecords(threadId, ["runs"]);
        const turn = lastRun(runs);
        const waiting = runs
          .filter((run) => run.status === "queued" && run.restartUnreadOfRunId !== undefined)
          .toSorted(
            (left, right) =>
              (left.queuePosition ?? left.ordinal) - (right.queuePosition ?? right.ordinal),
          );
        // Without a turn that went on, the line stays held like the rest of the queue.
        if (
          waiting.length === 0 ||
          turn?.restartContinuationOfRunId === undefined ||
          !(isActiveRun(turn) || turn.status === "completed") ||
          (yield* chats.hasRunInterruptRequest(threadId, turn.id))
        )
          return;
        const { messages, providerTurns } = yield* chats.getThreadRecords(
          threadId,
          ["messages", "providerTurns"],
          {
            messageIds: waiting.map((run) => run.userMessageId),
            providerTurnAttemptIds: turn.activeAttemptId === null ? [] : [turn.activeAttemptId],
          },
        );
        const words = new Set(
          isActiveRun(turn) ? messages.filter(isWords).map((message) => message.id) : [],
        );
        // A message that only an agent sent in joins the turn, but must not start one in a chat that
        // the person stopped.
        const staysHeld =
          waiting.some((run) => run.promotedByAgent) && (yield* stoppedByPerson(threadId));
        const released = waiting.filter(
          (run) => !(staysHeld && run.promotedByAgent) || words.has(run.userMessageId),
        );
        const now = yield* DateTime.now;
        if (released.length === 0) return;
        yield* write(
          released.map((run) => ({
            type: "run.updated" as const,
            threadId,
            runId: run.id,
            providerInstanceId: run.providerInstanceId,
            occurredAt: now,
            payload: {
              ...run,
              queueHeld: staysHeld && run.promotedByAgent === true,
              ...(words.has(run.userMessageId) ? { steerWhenReadyRunId: turn.id } : {}),
            },
          })),
        );
        yield* engine.startNext(threadId);
        return providerTurns.some((candidate) => candidate.status === "running")
          ? { turn, words: waiting.filter((run) => words.has(run.userMessageId)) }
          : undefined;
      }),
    );
    if (joining === undefined) return;
    // The engine sends these itself once the turn starts. This one had started before they stood in
    // line. The same command id lets each word join once, whoever sends it.
    for (const run of joining.words) {
      yield* send(
        {
          type: "queued-message.promote-to-steer",
          commandId: CommandId.make(
            `command:deferred-steer:${run.id}:${joining.turn.id}:${joining.turn.activeAttemptId}`,
          ),
          threadId,
          queuedRunId: run.id,
          targetRunId: joining.turn.id,
          ...(run.promotedByAgent ? { promotedByAgent: true as const } : {}),
        },
        run,
      );
    }
  });

  return {
    /** After the cut turn was continued, or it was decided that it is not. */
    afterContinuation: Effect.fn("RestartUnread.afterContinuation")(function* (
      threadId: ThreadId,
      sourceRunId: RunId,
    ) {
      const { runs } = yield* chats.getThreadRecords(threadId, ["runs"]);
      const source = runs.find((run) => run.id === sourceRunId);
      if (source?.status === "cancelled")
        yield* settle(
          source,
          runs.some((run) => run.restartContinuationOfRunId === sourceRunId),
        );
      yield* letGo(threadId);
    }),
    /** A chat that waits for an answer goes on with that, and the unread words wait behind it. */
    besideQuestion: Effect.fn("RestartUnread.besideQuestion")(function* (threadId: ThreadId) {
      const { runs, runtimeRequests } = yield* chats.getThreadRecords(threadId, [
        "runs",
        "runtimeRequests",
      ]);
      const run = lastRun(runs);
      const asks = runtimeRequests.some(
        (request) =>
          request.status === "pending" &&
          request.kind === "user_input" &&
          request.responseCapability.type === "message",
      );
      if (!asks || run?.status !== "cancelled" || (yield* engine.awaitsContinuation(run))) return;
      yield* settle(run, !(yield* chats.hasRunInterruptRequest(threadId, run.id)));
    }),
  };
};

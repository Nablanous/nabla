import {
  NABLA_ACTIVE_THREADS_MAX,
  type NablaRestartPause,
  type OrchestrationV2TurnItem,
  type ProviderSessionId,
  type ThreadId,
} from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FiberHandle from "effect/FiberHandle";
import * as Layer from "effect/Layer";
import * as Schedule from "effect/Schedule";
import * as Semaphore from "effect/Semaphore";
import * as Stream from "effect/Stream";
import * as SubscriptionRef from "effect/SubscriptionRef";

import * as EffectOutbox from "../orchestration-v2/EffectOutbox.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ProviderRuntimeRecoveryService from "../orchestration-v2/ProviderRuntimeRecoveryService.ts";
import * as ProviderSessionManager from "../orchestration-v2/ProviderSessionManager.ts";
import { cancelledTurnItemWork } from "../orchestration-v2/RestartBackgroundNote.ts";
import { hasUnreadWords } from "./restartOutcome.ts";

const BETWEEN_LOOKS = Duration.millis(400);
/** The app that asked for the pause is gone when nobody restarts or ends it in this time. */
const FORGOTTEN_AFTER = Duration.minutes(2);

type Projection = ProjectionStore.ProjectionRuntimeRecoveryState;

/** A monitor or a chat of its own is no step: neither would ever let this one rest. */
const isStep = (item: OrchestrationV2TurnItem): boolean => {
  if (item.status !== "pending" && item.status !== "running" && item.status !== "waiting")
    return false;
  if (item.type === "subagent" && item.origin === "app_owned") return false;
  const work = cancelledTurnItemWork(item);
  if (work !== undefined) return work.kind !== "monitor";
  return (
    item.type === "file_change" ||
    item.type === "file_search" ||
    item.type === "web_search" ||
    item.type === "compaction"
  );
};

/**
 * Whether a restart would cut something of this chat's turn: a tool at work, a reply half
 * written, words nobody has read yet. What the agent only thinks, it thinks again.
 */
export const isInStep = (projection: Projection): boolean => {
  const run = projection.runs.findLast(
    ({ status }) => status === "starting" || status === "running",
  );
  if (run === undefined) return false;
  const asksPerson = projection.runtimeRequests.some(
    ({ status, kind, responseCapability }) =>
      status === "pending" &&
      kind !== "dynamic_tool_call" &&
      kind !== "auth_refresh" &&
      responseCapability.type !== "message",
  );
  if (asksPerson) return false;
  // Until the provider has the prompt, a restart would lose it or send it twice.
  const accepted = projection.providerTurns.some(
    ({ runAttemptId, status }) => runAttemptId === run.activeAttemptId && status === "running",
  );
  return (
    !accepted ||
    hasUnreadWords(projection, run) ||
    projection.messages.some(({ runId, streaming }) => runId === run.id && streaming) ||
    projection.turnItems.some((item) => item.runId === run.id && isStep(item))
  );
};

const sessionOf = ({ runs, providerThreads }: Projection): ProviderSessionId | null => {
  const run = runs.findLast(({ status }) => status === "running");
  return providerThreads.find(({ id }) => id === run?.providerThreadId)?.providerSessionId ?? null;
};

interface Pause extends Omit<NablaRestartPause, "until"> {
  readonly until: DateTime.Utc | null;
}

const OFF: Pause = { state: "off", waiting: 0, paused: 0, until: null };

const answerOf = ({ until, ...pause }: Pause): NablaRestartPause => ({
  ...pause,
  until: until === null ? null : DateTime.formatIso(until),
});

/**
 * Lets the chats rest between two steps before the app restarts (D903). No new turn starts, a
 * chat between two steps is cut at once and set up to go on, and one in a step gets a while to
 * finish it. When the restart follows, every rested chat goes on after it. When it does not,
 * ending the pause lets them go on right away.
 */
export class RestartPause extends Context.Service<
  RestartPause,
  {
    /** Starts the pause, or answers with the one that goes on already. */
    readonly begin: (limit: Duration.Duration) => Effect.Effect<NablaRestartPause>;
    readonly status: Effect.Effect<NablaRestartPause>;
    /** The pause as it is, and again after every look at the chats. */
    readonly changes: Stream.Stream<NablaRestartPause>;
    readonly end: Effect.Effect<NablaRestartPause>;
  }
>()("@nabla-engine/server/nabla/restartPause") {}

export const make = Effect.gen(function* () {
  const projections = yield* ProjectionStore.ProjectionStoreV2;
  const sessions = yield* ProviderSessionManager.ProviderSessionManagerV2;
  const recovery = yield* ProviderRuntimeRecoveryService.ProviderRuntimeRecoveryService;
  const outbox = yield* EffectOutbox.EffectOutboxV2;
  const pause = yield* SubscriptionRef.make(OFF);
  const oneAtATime = yield* Semaphore.make(1);
  const resting = yield* FiberHandle.make();

  const status = SubscriptionRef.get(pause).pipe(Effect.map(answerOf));

  /** The chats in a step, and by their agent's process those that could rest now. */
  const look = Effect.gen(function* () {
    const unstarted = yield* outbox.unstartedTurns;
    const statuses = yield* projections.getThreadStatuses({
      activeLimit: NABLA_ACTIVE_THREADS_MAX,
    });
    const working = [...statuses.values()].flatMap(({ threadId, status }) =>
      (status === "starting" || status === "running") && !unstarted.has(threadId) ? [threadId] : [],
    );
    const inStep = new Set<ThreadId>();
    const sessionByThread = new Map<ThreadId, ProviderSessionId>();
    yield* Effect.forEach(
      working,
      (threadId) =>
        projections.getRuntimeRecoveryProjection(threadId).pipe(
          Effect.map((projection) => {
            const session = sessionOf(projection);
            if (isInStep(projection)) inStep.add(threadId);
            else if (session !== null) sessionByThread.set(threadId, session);
          }),
        ),
      { concurrency: 2, discard: true },
    );
    const goingOn = yield* recovery.goingOnAfterRestart([...sessionByThread.keys()]);
    const ready = new Map<ProviderSessionId, Array<ThreadId>>();
    for (const [threadId, session] of sessionByThread) {
      if (goingOn.has(threadId)) ready.set(session, [...(ready.get(session) ?? []), threadId]);
    }
    return { inStep, ready };
  });

  /** Lets the chats of one process rest. Answers how many of them have to wait instead. */
  const rest = Effect.fnUntraced(function* (
    providerSessionId: ProviderSessionId,
    threadIds: ReadonlyArray<ThreadId>,
    inStep: ReadonlySet<ThreadId>,
  ) {
    const others = (yield* sessions.otherWorkingThreads({
      providerSessionId,
      threadId: threadIds[0]!,
    })).filter((threadId) => !threadIds.includes(threadId));
    // They would end with the process. Nobody waits for what one only runs in the background.
    if (others.length > 0)
      return others.some((threadId) => inStep.has(threadId)) ? threadIds.length : 0;
    const rested = yield* recovery.restartThreads({
      threadIds,
      ready: (projection) => !isInStep(projection),
      release: sessions
        .release({ providerSessionId, reason: "server_shutdown" })
        .pipe(Effect.ignoreCause({ log: true })),
    });
    if (!rested) return threadIds.length;
    yield* SubscriptionRef.update(pause, (current) => ({
      ...current,
      paused: current.paused + threadIds.length,
    }));
    return 0;
  });

  const round = Effect.gen(function* () {
    const { inStep, ready } = yield* look;
    const waiting = yield* Effect.forEach(
      ready,
      ([providerSessionId, threadIds]) => rest(providerSessionId, threadIds, inStep),
      { concurrency: 4 },
    );
    return waiting.reduce((sum, count) => sum + count, inStep.size);
  }).pipe(
    // A round that failed says nothing about the chats, so the next one looks again.
    Effect.catch((cause) =>
      Effect.logWarning("Failed to let the chats rest before a restart", { cause }).pipe(
        Effect.as(1),
      ),
    ),
    Effect.tap((waiting) => SubscriptionRef.update(pause, (current) => ({ ...current, waiting }))),
  );

  const letGoOn = SubscriptionRef.set(pause, OFF).pipe(
    Effect.andThen(outbox.holdTurnStarts(false)),
  );

  const restAll = (limit: Duration.Duration) =>
    round.pipe(
      Effect.repeat({
        until: (waiting) => waiting === 0,
        schedule: Schedule.spaced(BETWEEN_LOOKS),
      }),
      Effect.timeoutOption(limit),
      Effect.andThen(
        SubscriptionRef.update(pause, (current) => ({ ...current, state: "rested" as const })),
      ),
      Effect.andThen(Effect.sleep(FORGOTTEN_AFTER)),
      Effect.andThen(Effect.logWarning("Nobody restarted the app, so its chats go on.")),
      Effect.andThen(letGoOn),
    );

  return RestartPause.of({
    status,
    changes: SubscriptionRef.changes(pause).pipe(Stream.map(answerOf)),
    begin: Effect.fn("RestartPause.begin")(
      function* (limit) {
        if ((yield* SubscriptionRef.get(pause)).state !== "off") return yield* status;
        yield* outbox.holdTurnStarts(true);
        const { inStep } = yield* look.pipe(
          Effect.orElseSucceed(() => ({ inStep: new Set<ThreadId>() })),
        );
        yield* SubscriptionRef.set(pause, {
          state: "resting",
          waiting: inStep.size,
          paused: 0,
          until: DateTime.addDuration(yield* DateTime.now, limit),
        });
        yield* FiberHandle.run(resting, restAll(limit));
        return yield* status;
      },
      oneAtATime.withPermit,
      Effect.uninterruptible,
    ),
    end: FiberHandle.clear(resting).pipe(
      Effect.andThen(letGoOn),
      Effect.andThen(status),
      oneAtATime.withPermit,
      Effect.uninterruptible,
    ),
  });
});

export const layer = Layer.effect(RestartPause, make);

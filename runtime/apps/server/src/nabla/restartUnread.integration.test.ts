import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import {
  CommandId,
  EnvironmentId,
  EventId,
  MessageId,
  NodeId,
  type OrchestrationV2ProviderTurn,
  type OrchestrationV2ServerCommand,
  type OrchestrationV2ThreadProjection,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  ProviderTurnId,
  RunId,
  RuntimeRequestId,
  ScheduledTaskId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { checkpointWorkspace } from "@nabla-engine/provider-testing/replayWorkspace";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Queue from "effect/Queue";
import * as Scope from "effect/Scope";
import * as Stream from "effect/Stream";
import * as SqlClient from "effect/sql/SqlClient";

import { resolveUserMessagePresentation } from "../../../../packages/client-runtime/src/userMessage.ts";
import { ClaudeProviderCapabilitiesV2 } from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import { CodexProviderCapabilitiesV2 } from "../orchestration-v2/Adapters/CodexAdapterV2.ts";
import * as EffectOutbox from "../orchestration-v2/EffectOutbox.ts";
import * as EventSink from "../orchestration-v2/EventSink.ts";
import * as EventStore from "../orchestration-v2/EventStore.ts";
import * as Orchestrator from "../orchestration-v2/Orchestrator.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ProviderAdapterRegistry from "../orchestration-v2/ProviderAdapterRegistry.ts";
import * as ProviderRuntimeRecovery from "../orchestration-v2/ProviderRuntimeRecoveryService.ts";
import * as ProviderReplayHarness from "../orchestration-v2/testkit/ProviderReplayHarness.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ServerSettings from "../serverSettings.ts";
import { claudeSteerPriority } from "./claudeSteer.ts";
import { submitGuestMessage } from "./guestMessageTestkit.ts";
import { isInStep } from "./restartPause.ts";
import * as RestartUnread from "./restartUnread.ts";

interface Turn {
  readonly turn: ProviderAdapter.ProviderAdapterV2TurnInput;
  readonly providerTurn: OrchestrationV2ProviderTurn;
}
type Words = Partial<Extract<OrchestrationV2ServerCommand, { readonly type: "message.dispatch" }>>;

const threadId = ThreadId.make("thread:restart-unread");
const senderThreadId = ThreadId.make("thread:peer");
const review = NodeId.make("review");
const question = RuntimeRequestId.make("request:color");
const CONTINUED = "Continue where you left off";
const fromAgent = { createdBy: "agent", creationSource: "mcp", senderThreadId } satisfies Words;
/** A handed-over task asks something. */
const taskQuestion = {
  createdBy: "agent",
  creationSource: "server",
  notification: {
    source: { kind: "delegated_task", taskIds: [NodeId.make("task:q")] },
    outcome: "updated",
    summary: "Delegated task has a question",
  },
} satisfies Words;

const database = (file: string) =>
  SqlitePersistence.layerFromPath(file).pipe(
    Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
  );

const startEngine = Effect.fn("RestartUnread.startEngine")(function* (options: {
  readonly cwd: string;
  readonly file: string;
  readonly restarted?: boolean;
  readonly continueThreadsAfterServerUpdate?: boolean;
  readonly provider?: "claudeAgent" | "codex";
  readonly confirmsRead?: boolean;
  /** Whether it does the work that a restart left open, such as going on with a cut turn. */
  readonly works?: boolean;
  /** Holds a turn before its agent starts, and says whether it starts at all. */
  readonly starts?: (turn: ProviderAdapter.ProviderAdapterV2TurnInput) => Effect.Effect<boolean>;
}) {
  const provider = options.provider ?? "claudeAgent";
  const driver = ProviderDriverKind.make(provider);
  const instanceId = ProviderInstanceId.make(provider);
  const baseCaps =
    provider === "codex" ? CodexProviderCapabilitiesV2 : ClaudeProviderCapabilitiesV2;
  const capabilities =
    options.confirmsRead === undefined
      ? baseCaps
      : {
          ...baseCaps,
          turns: {
            ...baseCaps.turns,
            activeSteeringConfirmsRead: options.confirmsRead,
          },
        };
  const modelSelection = { instanceId, model: "test-model" };
  const events = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
  const turns = yield* Queue.unbounded<Turn>();
  const steers = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2SteerInput>();
  const adapter: ProviderAdapter.ProviderAdapterV2["Service"] = {
    instanceId,
    driver,
    getCapabilities: () => Effect.succeed(capabilities),
    planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
    openSession: (input) =>
      Effect.gen(function* () {
        const now = yield* DateTime.now;
        return {
          instanceId,
          driver,
          providerSessionId: input.providerSessionId,
          providerSession: {
            id: input.providerSessionId,
            driver,
            providerInstanceId: instanceId,
            status: "ready",
            cwd: options.cwd,
            model: modelSelection.model,
            capabilities,
            createdAt: now,
            updatedAt: now,
            lastError: null,
          },
          events: Stream.fromQueue(events),
          ensureThread: () =>
            Effect.succeed({
              id: ProviderThreadId.make("provider-thread:restart-unread"),
              driver,
              providerInstanceId: instanceId,
              providerSessionId: input.providerSessionId,
              appThreadId: threadId,
              ownerNodeId: null,
              nativeThreadRef: { driver, nativeId: "native:restart-unread", strength: "strong" },
              nativeConversationHeadRef: null,
              status: "idle",
              firstRunOrdinal: null,
              lastRunOrdinal: null,
              handoffIds: [],
              forkedFrom: null,
              createdAt: now,
              updatedAt: now,
            }),
          resumeThread: ({ providerThread }) => Effect.succeed(providerThread),
          startTurn: (turn) =>
            Effect.gen(function* () {
              const providerTurn: OrchestrationV2ProviderTurn = {
                id: ProviderTurnId.make(`provider-turn:${turn.attemptId}`),
                providerThreadId: turn.providerThread.id,
                nodeId: turn.rootNodeId,
                runAttemptId: turn.attemptId,
                nativeTurnRef: null,
                ordinal: turn.providerTurnOrdinal,
                status: "running",
                startedAt: now,
                completedAt: null,
              };
              if (options.starts === undefined || (yield* options.starts(turn)))
                yield* Queue.offer(events, { type: "provider_turn.updated", driver, providerTurn });
              yield* Queue.offer(turns, { turn, providerTurn });
            }),
          steerTurn: (steer) => Queue.offer(steers, steer).pipe(Effect.asVoid),
          interruptTurn: () => Effect.void,
          respondToRuntimeRequest: () => Effect.die("unused"),
          readThreadSnapshot: () => Effect.die("unused"),
          rollbackThread: () => Effect.die("unused"),
          forkThread: () => Effect.die("unused"),
        };
      }),
  };
  const continueAfterUpdate = options.continueThreadsAfterServerUpdate ?? true;
  const databaseLayer = database(options.file);
  const harness = ProviderReplayHarness.layerWithRegistry(
    { name: "restart-unread" },
    ProviderAdapterRegistry.layerSingle(adapter),
    {
      databaseLayer,
      runContinuationWorker: true,
      runEffectWorker: options.works !== false,
      recoverOnStartup: options.restarted === true,
      continueThreadsAfterServerUpdate: continueAfterUpdate,
    },
  );
  const layer = Layer.mergeAll(
    harness,
    databaseLayer,
    ProviderRuntimeRecovery.layer.pipe(
      Layer.provide(
        Layer.mergeAll(
          harness,
          ProjectionStore.layer.pipe(Layer.provide(databaseLayer)),
          IdAllocator.layer,
          ServerSettings.layerTest({ continueThreadsAfterServerUpdate: continueAfterUpdate }),
        ),
      ),
    ),
  );
  const context = yield* Layer.build(layer);
  const orchestrator = Context.get(context, Orchestrator.OrchestratorV2);
  const sink = Context.get(context, EventSink.EventSinkV2);
  const recovery = Context.get(context, ProviderRuntimeRecovery.ProviderRuntimeRecoveryService);
  const sql = Context.get(context, SqlClient.SqlClient);

  const read = orchestrator.getThreadProjection(threadId);
  const until = (test: (chat: OrchestrationV2ThreadProjection) => boolean) =>
    Effect.gen(function* () {
      const current = yield* read;
      if (test(current)) return current;
      return yield* sink.stream({ threadId, afterSequence: 0 }).pipe(
        Stream.mapEffect(() => read),
        Stream.filter(test),
        Stream.runHead,
        Effect.flatMap(Effect.fromOption),
        Effect.timeout("30 seconds"),
      );
    });
  const nextTurn = Queue.take(turns).pipe(Effect.timeout("30 seconds"));
  const nextSteer = Queue.take(steers).pipe(Effect.timeout("30 seconds"));

  const createAndStart = Effect.gen(function* () {
    yield* orchestrator.dispatch({
      type: "thread.create",
      commandId: CommandId.make("create"),
      threadId,
      projectId: ProjectId.make("project:restart-unread"),
      title: "Lead",
      modelSelection,
      runtimeMode: "full-access",
      interactionMode: "default",
      branch: null,
      worktreePath: options.cwd,
      createdBy: "user",
      creationSource: "web",
    });
    yield* orchestrator.dispatch({
      type: "message.dispatch",
      commandId: CommandId.make("ask"),
      threadId,
      messageId: MessageId.make("ask"),
      text: "Build it",
      attachments: [],
      dispatchMode: { type: "start_immediately" },
      deliveryIntent: "auto",
      createdBy: "user",
      creationSource: "web",
    });
    const started = yield* nextTurn;
    yield* until((chat) =>
      chat.providerTurns.some(
        (row) => row.runAttemptId === started.turn.attemptId && row.status === "running",
      ),
    );
    return started;
  });

  const finishTurn = Effect.fn("RestartUnread.finishTurn")(function* (
    { turn, providerTurn }: Turn,
    status: "completed" | "interrupted" = "completed",
  ) {
    const completedAt = yield* DateTime.now;
    yield* Queue.offer(events, {
      type: "provider_turn.updated",
      driver,
      providerTurn: { ...providerTurn, status, completedAt },
    });
    yield* Queue.offer(events, {
      type: "turn.terminal",
      driver,
      providerThreadId: providerTurn.providerThreadId,
      providerTurnId: providerTurn.id,
      runOrdinal: turn.runOrdinal,
      threadDisposition: "reusable",
      status,
      failure: null,
    });
    return yield* until((chat) =>
      chat.runs.some((run) => run.id === turn.runId && run.status === status),
    );
  });

  const reportSteer = (
    steer: ProviderAdapter.ProviderAdapterV2SteerInput,
    status: "pending" | "completed" | "cancelled",
  ) =>
    Queue.offer(events, {
      type: "steer.updated",
      driver,
      threadId,
      runId: steer.runId,
      messageId: steer.message.messageId,
      status,
    }).pipe(
      Effect.andThen(
        until((chat) =>
          chat.turnItems.some(
            (item) =>
              item.runId === steer.runId &&
              item.status === status &&
              ((item.type === "user_message" && item.messageId === steer.message.messageId) ||
                item.type === "notification"),
          ),
        ),
      ),
    );

  const say = (id: string, text: string, how: Words = {}) =>
    orchestrator.dispatch({
      type: "message.dispatch",
      commandId: CommandId.make(id),
      threadId,
      messageId: MessageId.make(id),
      text,
      attachments: [],
      dispatchMode: { type: "queue_after_active" },
      createdBy: "user",
      creationSource: "web",
      ...how,
    });
  /** The provider took these words into its turn, and its agent has not read them yet. */
  const sayUnread = Effect.fn("RestartUnread.sayUnread")(function* (
    { turn }: Turn,
    id: string,
    text: string,
    how: Words = {},
  ) {
    yield* say(id, text, {
      ...(how.notification === undefined
        ? {
            dispatchMode: { type: "steer_active", targetRunId: turn.runId },
            deliveryIntent: "steer",
          }
        : {}),
      ...how,
    });
    const steer = yield* nextSteer;
    yield* reportSteer(steer, "pending");
    return steer;
  });
  /** What the agent reads next inside its turn. */
  const readNext = Effect.gen(function* () {
    const steer = yield* nextSteer;
    yield* reportSteer(steer, "pending");
    yield* reportSteer(steer, "completed");
    return steer;
  });

  /** Hands over a review whose result comes from another computer. */
  const handOver = Effect.fn("RestartUnread.handOver")(function* ({ turn }: Turn) {
    const now = yield* DateTime.now;
    yield* sink.write({
      events: [
        {
          id: EventId.make("event:review"),
          type: "subagent.updated",
          threadId,
          runId: turn.runId,
          nodeId: review,
          occurredAt: now,
          payload: {
            id: review,
            threadId,
            runId: turn.runId,
            parentNodeId: turn.rootNodeId,
            origin: "app_owned",
            createdBy: "agent",
            driver,
            providerInstanceId: instanceId,
            providerThreadId: null,
            childThreadId: null,
            remoteChild: {
              environmentId: EnvironmentId.make("environment:box"),
              threadId: ThreadId.make("thread:review"),
              label: "box",
            },
            nativeTaskRef: null,
            prompt: "review",
            title: "review",
            model: null,
            completionWake: "always",
            completionDelivery: { state: "pending", observedByRunId: null },
            status: "running",
            result: null,
            startedAt: now,
            completedAt: null,
            updatedAt: now,
          },
        },
      ],
    });
  });
  const finishReview = (result: string) =>
    orchestrator.dispatch({
      type: "delegated_task.remote.complete",
      commandId: CommandId.make("finish:review"),
      parentThreadId: threadId,
      taskId: review,
      status: "completed",
      result,
      stoppedThere: "ran-out",
    });
  const resultUnread = Effect.fn("RestartUnread.resultUnread")(function* (result: string) {
    yield* finishReview(result);
    yield* reportSteer(yield* nextSteer, "pending");
  });

  /** The agent asks the person something and waits for the answer. */
  const askPerson = Effect.fn("RestartUnread.askPerson")(function* (
    { turn, providerTurn }: Turn,
    waits: "live" | "message" = "live",
  ) {
    const now = yield* DateTime.now;
    yield* sink.write({
      events: [
        {
          id: EventId.make("event:question-request"),
          type: "runtime-request.updated",
          threadId,
          runId: turn.runId,
          nodeId: turn.rootNodeId,
          occurredAt: now,
          payload: {
            id: question,
            nodeId: turn.rootNodeId,
            providerTurnId: providerTurn.id,
            nativeRequestRef: null,
            kind: "user_input",
            status: "pending",
            responseCapability:
              waits === "live"
                ? { type: "live", providerSessionId: turn.providerThread.providerSessionId! }
                : { type: "message" },
            createdAt: now,
            resolvedAt: null,
          },
        },
        {
          id: EventId.make("event:question-item"),
          type: "turn-item.updated",
          threadId,
          runId: turn.runId,
          nodeId: turn.rootNodeId,
          occurredAt: now,
          payload: {
            id: TurnItemId.make("item:question"),
            threadId,
            runId: turn.runId,
            nodeId: turn.rootNodeId,
            providerThreadId: turn.providerThread.id,
            providerTurnId: providerTurn.id,
            nativeItemRef: null,
            parentItemId: null,
            ordinal: 900,
            status: "waiting",
            title: null,
            startedAt: now,
            completedAt: null,
            updatedAt: now,
            type: "user_input_request",
            requestId: question,
            questions: [
              {
                id: "color",
                header: "Color",
                question: "Which color?",
                options: [{ label: "Blue", description: "Blue" }],
              },
            ],
          },
        },
      ],
    });
    yield* until((chat) => chat.runtimeRequests.some(({ id }) => id === question));
  });
  const answer = orchestrator.dispatch({
    type: "runtime-request.respond",
    commandId: CommandId.make("answer"),
    threadId,
    requestId: question,
    answers: { color: "Blue" },
  });
  const putAway = Effect.fn("RestartUnread.putAway")(function* (
    how: Partial<OrchestrationV2ThreadProjection["thread"]>,
  ) {
    const { thread } = yield* read;
    yield* sink.write({
      events: [
        {
          id: EventId.make("event:away"),
          type: "thread.metadata-updated",
          threadId,
          occurredAt: yield* DateTime.now,
          payload: { ...thread, ...how },
        },
      ],
    });
  });
  /** Runs once more what follows a turn that a restart cut. */
  const settleAgain = (runId: RunId) =>
    orchestrator.recoverDelegatedTask(threadId, { sourceRunId: runId });

  return {
    orchestrator,
    sink,
    recovery,
    turns,
    steers,
    read,
    until,
    nextTurn,
    nextSteer,
    createAndStart,
    finishTurn,
    reportSteer,
    say,
    sayUnread,
    readNext,
    handOver,
    finishReview,
    resultUnread,
    askPerson,
    answer,
    putAway,
    settleAgain,
    saveTo: (file: string) => sql`VACUUM INTO ${file}`,
  };
});

const orderlyShutdown = (file: string, continueThreadsAfterServerUpdate = true) => {
  const stores = Layer.mergeAll(
    ProjectionStore.layer,
    EffectOutbox.layer,
    EventSink.layer.pipe(Layer.provide(Layer.merge(EventStore.layer, ProjectionStore.layer))),
  ).pipe(Layer.provideMerge(database(file)));
  return ProviderRuntimeRecovery.ProviderRuntimeRecoveryService.use((recovery) =>
    recovery.prepareForShutdown.pipe(Effect.andThen(recovery.reconcile("shutdown"))),
  ).pipe(
    Effect.provide(
      ProviderRuntimeRecovery.layer.pipe(
        Layer.provide(
          Layer.mergeAll(
            stores,
            IdAllocator.layer,
            ServerSettings.layerTest({ continueThreadsAfterServerUpdate }),
          ),
        ),
      ),
    ),
  );
};

const files = Effect.gen(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const dir = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-restart-unread-" });
  return {
    cwd: yield* checkpointWorkspace("restart-unread"),
    first: path.join(dir, "first.sqlite"),
    saved: path.join(dir, "saved.sqlite"),
    savedAgain: path.join(dir, "saved-again.sqlite"),
    savedLast: path.join(dir, "saved-last.sqlite"),
  };
});

const tomorrow = Effect.map(DateTime.now, DateTime.addDuration(Duration.days(1)));

const held = (chat: OrchestrationV2ThreadProjection) =>
  chat.runs
    .filter((run) => run.status === "queued" && run.queueHeld === true)
    .map((run) => String(run.userMessageId));
/** The chat's own lines about words that may not have arrived. */
const linesAbout = (chat: OrchestrationV2ThreadProjection, words: string) =>
  chat.turnItems.filter((item) => item.type === "system_notice" && item.message.includes(words));

const live = <A, E>(
  name: string,
  test: () => Effect.Effect<A, E, FileSystem.FileSystem | Path.Path | Scope.Scope>,
) =>
  it.live(name, () =>
    test().pipe(
      Effect.scoped,
      Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
    ),
  );
const checkGuest = (chat: OrchestrationV2ThreadProjection) => {
  const message = chat.messages.find((row) => row.id === "guest");
  const item = chat.turnItems.find(
    (row) => row.type === "user_message" && row.messageId === "guest",
  );
  assert.ok(message && item?.type === "user_message");
  assert.equal(message.context?.guest?.name, "Sam");
  assert.deepEqual(item.context?.guest, message.context?.guest);
  const presentation = resolveUserMessagePresentation(message);
  assert.deepEqual(
    [presentation.attribution, presentation.guestName, presentation.text],
    ["guest", "Sam", "Open Paint"],
  );
};

const promoteGuest = Effect.fn("RestartUnread.promoteGuest")(function* (
  engine: Effect.Success<ReturnType<typeof startEngine>>,
  { turn }: Turn,
) {
  const guestMessageId = yield* submitGuestMessage(engine.orchestrator.dispatch, threadId);
  yield* engine.say("guest", "", { guestMessageId });
  const queued = (yield* engine.read).runs.find(
    (run) => run.status === "queued" && run.userMessageId === "guest",
  );
  assert.ok(queued);
  yield* engine.orchestrator.dispatch({
    type: "queued-message.promote-to-steer",
    threadId,
    commandId: CommandId.make("promote"),
    queuedRunId: queued.id,
    targetRunId: turn.runId,
  });
  const steer = yield* engine.nextSteer;
  yield* engine.reportSteer(steer, "pending");
  assert.include(steer.message.text, "Message from guest Sam");
  checkGuest(yield* engine.read);
  return steer;
});

live("keeps a guest's name on the original message when the person stops the turn", () =>
  Effect.gen(function* () {
    const { cwd, first } = yield* files;
    const engine = yield* startEngine({ cwd, file: first });
    const started = yield* engine.createAndStart;
    const steer = yield* promoteGuest(engine, started);
    yield* engine.orchestrator.dispatch({
      type: "thread.stop",
      commandId: CommandId.make("stop"),
      threadId,
    });
    yield* engine.reportSteer(steer, "cancelled");
    const chat = yield* engine.finishTurn(started, "interrupted");
    checkGuest(chat);
    assert.equal(
      chat.messages.find((message) => message.id === "guest")?.runId,
      started.turn.runId,
    );
    assert.deepEqual(held(chat), []);
  }),
);

live("keeps the guest's name and next priority when a restart returns an unread steer", () =>
  Effect.gen(function* () {
    const { cwd, first, saved } = yield* files;
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ cwd, file: first });
        yield* promoteGuest(engine, yield* engine.createAndStart);
        yield* engine.saveTo(saved);
      }),
    );
    const after = yield* startEngine({ cwd, file: saved, restarted: true });
    assert.include((yield* after.nextTurn).turn.message.text, CONTINUED);
    const { message } = yield* after.readNext;
    assert.include(message.text, "Message from guest Sam");
    assert.deepEqual([message.creationSource, claudeSteerPriority(message)], ["server", "next"]);
    checkGuest(yield* after.read);
  }),
);

const attachment = {
  type: "file" as const,
  id: "attachment-spec",
  name: "spec.txt",
  mimeType: "text/plain",
  sizeBytes: 12,
};

/** A cut turn with all that can wait in one for its agent: words, a question, a result. */
const cutWithAllKinds = Effect.gen(function* () {
  const { cwd, first, saved } = yield* files;
  const cut = yield* Effect.scoped(
    Effect.gen(function* () {
      const engine = yield* startEngine({ cwd, file: first });
      const started = yield* engine.createAndStart;
      yield* engine.handOver(started);
      yield* engine.sayUnread(started, "agent", "AGENT-FIRST", fromAgent);
      yield* engine.sayUnread(started, "question", "QUESTION-SECOND", taskQuestion);
      yield* engine.sayUnread(started, "person", "PERSON-THIRD", { attachments: [attachment] });
      yield* engine.resultUnread("RESULT-FOURTH");
      const read = yield* engine.sayUnread(started, "read", "ALREADY-READ");
      yield* engine.reportSteer(read, "completed");
      assert.isTrue((yield* engine.recovery.goingOnAfterRestart([threadId])).has(threadId));
      yield* engine.saveTo(saved);
      return started.turn.runId;
    }),
  );
  yield* orderlyShutdown(saved);
  return { boot: { cwd, file: saved, restarted: true }, cut };
});

/** All that waited in the cut turn stands in line, and the turn that goes on has let go of it. */
const allInLine = (chat: OrchestrationV2ThreadProjection) =>
  chat.runs.filter((run) => run.status === "queued" && run.queueHeld === false).length === 4;

live("the turn that goes on takes the words, and a question and a result follow it", () =>
  Effect.gen(function* () {
    const { boot, cut } = yield* cutWithAllKinds;
    const starts = yield* Deferred.make<boolean>();
    const engine = yield* startEngine({ ...boot, starts: () => Deferred.await(starts) });
    yield* engine.until(allInLine);
    yield* Deferred.succeed(starts, true);
    const goesOn = yield* engine.nextTurn;
    assert.include(goesOn.turn.message.text, CONTINUED);
    const agent = yield* engine.readNext;
    const person = yield* engine.readNext;
    assert.deepEqual(
      [agent, person].map(({ runId, message }) => [runId, message.text]),
      [
        [goesOn.turn.runId, "AGENT-FIRST"],
        [goesOn.turn.runId, "PERSON-THIRD"],
      ],
    );
    assert.equal(agent.message.senderThreadId, senderThreadId);
    assert.deepEqual(person.message.attachments, [attachment]);

    // Looking again while the turn runs, and after everything arrived, repeats nothing.
    yield* engine.settleAgain(cut);
    yield* engine.finishTurn(goesOn);
    const asked = yield* engine.nextTurn;
    assert.equal(asked.turn.message.text, "QUESTION-SECOND");
    yield* engine.finishTurn(asked);
    const result = yield* engine.nextTurn;
    assert.include(result.turn.message.text, "RESULT-FOURTH");
    yield* engine.finishTurn(result);
    yield* engine.settleAgain(cut);
    const chat = yield* engine.read;
    assert.equal(chat.subagents[0]?.completionDelivery?.state, "delivered");
    assert.isTrue(
      chat.runs.every(({ status }) => status === "completed" || status === "cancelled"),
    );
    assert.lengthOf(linesAbout(chat, "It may not have been delivered"), 0);
    assert.equal(yield* Queue.size(engine.steers), 0);
  }),
);

live("what finds no running turn to join follows in its old order", () =>
  Effect.gen(function* () {
    const { boot } = yield* cutWithAllKinds;
    const starts = yield* Deferred.make<boolean>();
    const engine = yield* startEngine({ ...boot, starts: () => Deferred.await(starts) });
    yield* engine.until(allInLine);
    yield* Deferred.succeed(starts, false);
    const texts: Array<string> = [];
    for (let left = 5; left > 0; left -= 1) {
      const next = yield* engine.nextTurn;
      texts.push(next.turn.message.text);
      yield* engine.finishTurn(next);
    }
    assert.include(texts[0], CONTINUED);
    assert.deepEqual(texts.slice(1, 4), ["AGENT-FIRST", "QUESTION-SECOND", "PERSON-THIRD"]);
    assert.include(texts[4], "RESULT-FOURTH");
  }),
);

live("what comes back after that turn has started joins it at once", () =>
  Effect.gen(function* () {
    const { cwd, first, saved } = yield* files;
    const { cut, late } = yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ cwd, file: first });
        const started = yield* engine.createAndStart;
        yield* engine.saveTo(saved);
        yield* engine.sayUnread(started, "words", "WORDS");
        yield* engine.sayUnread(started, "question", "QUESTION", taskQuestion);
        return { cut: started.turn.runId, late: yield* engine.read };
      }),
    );
    const engine = yield* startEngine({ cwd, file: saved, restarted: true });
    const goesOn = yield* engine.nextTurn;
    yield* engine.until((chat) =>
      chat.providerTurns.some(
        (row) => row.runAttemptId === goesOn.turn.attemptId && row.status === "running",
      ),
    );
    // As when a second restart came before the first cut turn had been looked through.
    const about = { threadId, runId: cut, occurredAt: yield* DateTime.now };
    yield* engine.sink.write({
      events: [
        ...late.messages
          .filter(({ id }) => id !== "ask")
          .map((message) => ({
            ...about,
            id: EventId.make(`event:late:${message.id}`),
            type: "message.updated" as const,
            payload: message,
          })),
        ...late.turnItems
          .filter(({ status }) => status === "pending")
          .map((item) => ({
            ...about,
            id: EventId.make(`event:late:${item.id}`),
            type: "turn-item.updated" as const,
            payload: {
              ...item,
              status: "cancelled" as const,
              ...(item.type === "user_message" ? { unreadAtStop: true as const } : {}),
            },
          })),
      ],
    });
    yield* engine.settleAgain(cut);
    const joined = [yield* engine.readNext, yield* engine.readNext];
    assert.sameDeepMembers(
      joined.map(({ runId, message }) => [runId, message.text]),
      [
        [goesOn.turn.runId, "WORDS"],
        [goesOn.turn.runId, "QUESTION"],
      ],
    );
    const chat = yield* engine.finishTurn(goesOn);
    assert.isFalse(chat.runs.some(({ status }) => status === "queued"));
    assert.lengthOf(linesAbout(chat, "It may not have been delivered"), 0);
  }),
);

live("restart after restart the words arrive once, and a queued message still waits", () =>
  Effect.gen(function* () {
    const { cwd, first, saved, savedAgain, savedLast } = yield* files;
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ cwd, file: first });
        const started = yield* engine.createAndStart;
        yield* engine.askPerson(started, "message");
        yield* engine.sayUnread(started, "unread", "UNREAD");
        yield* engine.say("queued", "QUEUED", {
          modelSelection: { ...started.turn.modelSelection, model: "other-model" },
        });
        yield* engine.saveTo(saved);
      }),
    );
    // The turn that goes on has not started yet when the second restart comes.
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({
          cwd,
          file: saved,
          restarted: true,
          starts: () => Effect.never,
        });
        yield* engine.until((chat) =>
          chat.runs.some((run) => run.steerWhenReadyRunId !== undefined),
        );
        yield* engine.saveTo(savedAgain);
      }),
    );
    // Its agent has the words but has not read them when the third one comes.
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ cwd, file: savedAgain, restarted: true });
        yield* engine.nextTurn;
        yield* engine.reportSteer(yield* engine.nextSteer, "pending");
        yield* engine.saveTo(savedLast);
      }),
    );
    const engine = yield* startEngine({ cwd, file: savedLast, restarted: true });
    const goesOn = yield* engine.nextTurn;
    assert.equal((yield* engine.readNext).message.text, "UNREAD");
    yield* engine.finishTurn(goesOn);
    yield* engine.settleAgain(goesOn.turn.runId);
    const chat = yield* engine.read;
    assert.deepEqual(held(chat), ["queued"]);
    assert.equal(chat.thread.modelSelection.model, "test-model");
    assert.lengthOf(linesAbout(chat, "UNREAD"), 0);

    yield* engine.orchestrator.dispatch({
      type: "queue.resume",
      commandId: CommandId.make("resume"),
      threadId,
    });
    const resumed = yield* engine.nextTurn;
    assert.equal(resumed.turn.message.text, "QUEUED");
    assert.equal(resumed.turn.modelSelection.model, "other-model");
    assert.equal(yield* Queue.size(engine.steers), 0);
  }),
);

live("a returned message is sent again when a restart cuts its own turn before it starts", () =>
  Effect.gen(function* () {
    const { cwd, first, saved, savedAgain } = yield* files;
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ cwd, file: first });
        const started = yield* engine.createAndStart;
        yield* engine.sayUnread(started, "beside", "BESIDE");
        yield* engine.askPerson(started);
        yield* engine.saveTo(saved);
      }),
    );
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({
          cwd,
          file: saved,
          restarted: true,
          starts: ({ message }) =>
            message.text === "BESIDE" ? Effect.never : Effect.succeed(true),
        });
        yield* engine.answer;
        yield* engine.finishTurn(yield* engine.nextTurn);
        yield* engine.until((chat) => {
          const run = chat.runs.find(({ userMessageId }) => userMessageId === "beside");
          return run?.status === "starting" || run?.status === "running";
        });
        yield* engine.saveTo(savedAgain);
      }),
    );
    const engine = yield* startEngine({ cwd, file: savedAgain, restarted: true });
    const beside = yield* engine.nextTurn;
    assert.equal(beside.turn.message.text, "BESIDE");
    const chat = yield* engine.finishTurn(beside);
    assert.isFalse(chat.runs.some(({ status }) => status === "queued"));
  }),
);

const eachLive = <T, E>(
  name: string,
  cases: ReadonlyArray<T>,
  test: (value: T) => Effect.Effect<void, E, FileSystem.FileSystem | Path.Path | Scope.Scope>,
) =>
  it.live.each(cases)(name, (value) =>
    test(value).pipe(
      Effect.scoped,
      Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
    ),
  );

for (const cutBy of ["restart", "pause"]) {
  eachLive(
    `queued behind a live question through ${cutBy} (%s)`,
    ["person", "agent", "both"],
    (sender) =>
      Effect.gen(function* () {
        const { cwd, first, saved } = yield* files;
        const before = yield* startEngine({ cwd, file: first });
        const started = yield* before.createAndStart;
        if (sender !== "agent") yield* before.say("person", "PERSON");
        if (sender !== "person") yield* before.say("agent", "AGENT", fromAgent);
        yield* before.askPerson(started);
        const original = yield* before.read;
        assert.lengthOf(
          original.runs.filter((run) => run.status === "queued"),
          sender === "both" ? 2 : 1,
        );
        assert.deepEqual(held(original), []);
        const resumes = (yield* before.recovery.goingOnAfterRestart([threadId])).has(threadId);
        // Exercise recovery even for threads RestartPause would exclude based on resumes.
        if (cutBy === "pause") {
          assert.isTrue(
            yield* before.recovery.restartThreads({
              threadIds: [threadId],
              ready: (projection) => !isInStep(projection),
              release: Effect.void,
            }),
          );
        }
        const atRestart = (yield* before.recovery.goingOnAfterRestart([threadId])).has(threadId);
        yield* before.saveTo(saved);
        yield* orderlyShutdown(saved);
        const after = yield* startEngine({ cwd, file: saved, restarted: true });
        const waiting = yield* after.read;
        assert.equal(waiting.runtimeRequests[0]?.responseCapability.type, "message");
        assert.lengthOf(held(waiting), sender === "both" ? 2 : 1);
        yield* after.answer;
        const answered = yield* after.nextTurn;
        assert.include(answered.turn.message.text, "Blue");
        yield* after.finishTurn(answered);
        if (sender !== "person") {
          const next = yield* after.nextTurn;
          assert.equal(next.turn.message.text, "AGENT");
          yield* after.finishTurn(next);
        }
        const remaining = held(yield* after.read);
        assert.deepEqual(remaining, sender === "agent" ? [] : ["person"]);
        assert.equal(resumes, remaining.length === 0);
        // A forced pause has already held the queue. A second check counts no new loss.
        assert.equal(atRestart, cutBy === "pause" || resumes);
      }),
  );
}

live("answering a question after a Stop releases a queued agent message", () =>
  Effect.gen(function* () {
    const { cwd, first, saved } = yield* files;
    const before = yield* startEngine({ cwd, file: first });
    const initial = yield* before.createAndStart;
    yield* before.orchestrator.dispatch({
      type: "thread.stop",
      commandId: CommandId.make("stop"),
      threadId,
      reason: "Stopped by user",
    });
    yield* before.finishTurn(initial, "interrupted");
    yield* before.say("routine", "ROUTINE", {
      creationSource: "server",
      scheduledTaskId: ScheduledTaskId.make("routine"),
    });
    const routine = yield* before.nextTurn;
    yield* before.say("agent", "AGENT", fromAgent);
    yield* before.askPerson(routine);
    const resumes = (yield* before.recovery.goingOnAfterRestart([threadId])).has(threadId);
    yield* before.saveTo(saved);
    yield* orderlyShutdown(saved);
    const after = yield* startEngine({ cwd, file: saved, restarted: true });
    assert.deepEqual(held(yield* after.read), ["agent"]);
    yield* after.answer;
    const answered = yield* after.nextTurn;
    assert.include(answered.turn.message.text, "Blue");
    yield* after.finishTurn(answered);
    const next = yield* after.nextTurn;
    assert.equal(next.turn.message.text, "AGENT");
    assert.deepEqual(held(yield* after.finishTurn(next)), []);
    assert.isTrue(resumes);
  }),
);

eachLive("beside a question the words wait for its answer (%s)", ["restart", "pause"], (cutBy) =>
  Effect.gen(function* () {
    const { cwd, first, saved } = yield* files;
    const before = yield* startEngine({ cwd, file: first });
    const started = yield* before.createAndStart;
    yield* before.sayUnread(started, "beside", "BESIDE");
    yield* before.askPerson(started);
    yield* before.putAway({ snoozedUntil: yield* tomorrow });
    assert.isTrue((yield* before.recovery.goingOnAfterRestart([threadId])).has(threadId));

    let engine = before;
    if (cutBy === "pause") {
      // An update that is called off has cut the chat while the engine went on running.
      yield* before.recovery.restartThreads({
        threadIds: [threadId],
        ready: () => true,
        release: Effect.void,
      });
      yield* before.until((chat) => held(chat).length > 0);
    } else {
      yield* before.saveTo(saved);
      yield* orderlyShutdown(saved);
      engine = yield* startEngine({ cwd, file: saved, restarted: true });
    }
    const waiting = yield* engine.read;
    assert.equal(waiting.runtimeRequests[0]?.responseCapability.type, "message");
    assert.deepEqual(held(waiting), ["beside"]);
    assert.isNotNull(waiting.thread.snoozedUntil);
    assert.equal(yield* Queue.size(engine.turns), 0);

    yield* engine.answer;
    const answered = yield* engine.nextTurn;
    assert.include(answered.turn.message.text, "Blue");
    yield* engine.finishTurn(answered);
    const beside = yield* engine.nextTurn;
    assert.equal(beside.turn.message.text, "BESIDE");
    const chat = yield* engine.finishTurn(beside);
    assert.lengthOf(linesAbout(chat, "BESIDE"), 0);
  }),
);

eachLive(
  "a chat that does not go on says once what may not have arrived (%s)",
  [
    "stopped",
    "opt-out",
    "orderly opt-out",
    "opt-out beside an older question",
    "archived",
    "snoozed",
    "too many restarts",
  ],
  (reason) =>
    Effect.gen(function* () {
      const { cwd, first, saved } = yield* files;
      const continueThreadsAfterServerUpdate = !reason.includes("opt-out");
      const cut = yield* Effect.scoped(
        Effect.gen(function* () {
          const engine = yield* startEngine({ cwd, file: first, continueThreadsAfterServerUpdate });
          const started = yield* engine.createAndStart;
          const { runId } = started.turn;
          yield* engine.sayUnread(started, "words", "WORDS");
          yield* engine.sayUnread(started, "question", "QUESTION", taskQuestion);
          if (reason === "stopped")
            yield* engine.orchestrator.dispatch({
              type: "thread.stop",
              commandId: CommandId.make("stop"),
              threadId,
              reason: "Stopped by user",
            });
          else if (reason === "archived")
            yield* engine.putAway({ archivedAt: yield* DateTime.now });
          else if (reason === "snoozed") yield* engine.putAway({ snoozedUntil: yield* tomorrow });
          else if (reason === "opt-out beside an older question")
            yield* engine.askPerson(started, "message");
          else if (reason === "too many restarts")
            yield* engine.sink.writeWithEffects({
              commandId: CommandId.make("too-many"),
              events: [],
              effects: [
                {
                  id: `effect:restart-continuation:${runId}`,
                  commandId: CommandId.make("too-many"),
                  threadId,
                  request: {
                    type: "provider-runtime.continue",
                    sourceRunId: runId,
                    processLossCount: 4,
                  },
                },
              ],
            });
          yield* engine.saveTo(saved);
          return runId;
        }),
      );
      if (reason === "orderly opt-out" || reason === "too many restarts")
        yield* orderlyShutdown(saved, continueThreadsAfterServerUpdate);

      const engine = yield* startEngine({
        cwd,
        file: saved,
        restarted: true,
        continueThreadsAfterServerUpdate,
      });
      yield* engine.until((chat) => linesAbout(chat, "WORDS").length > 0);
      yield* engine.settleAgain(cut);
      const chat = yield* engine.read;
      assert.lengthOf(linesAbout(chat, "WORDS"), 1);
      assert.lengthOf(linesAbout(chat, "has a question"), 1);
      assert.deepEqual(
        chat.runs.map(({ status }) => status),
        ["cancelled"],
      );
      assert.equal(yield* Queue.size(engine.turns), 0);
    }),
);

eachLive("Codex gets again only what it can say it has not read (%s)", [true, false], (says) =>
  Effect.gen(function* () {
    const { cwd, first, saved } = yield* files;
    const codex = { cwd, provider: "codex", confirmsRead: says } as const;
    const cut = yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ ...codex, file: first });
        const started = yield* engine.createAndStart;
        yield* engine.say("words", "WORDS", {
          dispatchMode: { type: "steer_active", targetRunId: started.turn.runId },
          deliveryIntent: "steer",
        });
        const steer = yield* engine.nextSteer;
        yield* engine.reportSteer(steer, says ? "pending" : "completed");
        assert.equal((yield* engine.recovery.goingOnAfterRestart([threadId])).has(threadId), says);
        yield* engine.saveTo(saved);
        return started.turn.runId;
      }),
    );
    const engine = yield* startEngine({ ...codex, file: saved, restarted: true });
    const goesOn = yield* engine.nextTurn;
    assert.include(goesOn.turn.message.text, CONTINUED);
    if (says) assert.equal((yield* engine.readNext).message.text, "WORDS");
    yield* engine.settleAgain(cut);
    const chat = yield* engine.finishTurn(goesOn);
    assert.isFalse(chat.runs.some(({ status }) => status === "queued"));
    assert.lengthOf(linesAbout(chat, "WORDS"), 0);
    assert.equal(yield* Queue.size(engine.steers), 0);
  }),
);

live("words that the chat called lost do not turn up beside a later question", () =>
  Effect.gen(function* () {
    const { cwd, first, saved, savedAgain } = yield* files;
    const optOut = { cwd, continueThreadsAfterServerUpdate: false };
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ ...optOut, file: first });
        yield* engine.sayUnread(yield* engine.createAndStart, "lost", "LOST");
        yield* engine.saveTo(saved);
      }),
    );
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ ...optOut, file: saved, restarted: true });
        yield* engine.say("again", "AGAIN", { deliveryIntent: "auto" });
        const again = yield* engine.nextTurn;
        assert.equal(again.turn.message.text, "AGAIN");
        yield* engine.askPerson(again);
        yield* engine.saveTo(savedAgain);
      }),
    );
    const engine = yield* startEngine({ cwd, file: savedAgain, restarted: true });
    const chat = yield* engine.read;
    assert.equal(chat.runtimeRequests[0]?.responseCapability.type, "message");
    assert.isFalse(chat.runs.some(({ status }) => status === "queued"));
    assert.lengthOf(linesAbout(chat, "LOST"), 1);
  }),
);

live("a result that comes before the cut turn goes on follows that turn", () =>
  Effect.gen(function* () {
    const { cwd, first, saved, savedAgain } = yield* files;
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ cwd, file: first });
        yield* engine.handOver(yield* engine.createAndStart);
        yield* engine.saveTo(saved);
      }),
    );
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ cwd, file: saved, restarted: true, works: false });
        yield* engine.finishReview("RESULT");
        yield* engine.saveTo(savedAgain);
      }),
    );
    const starts = yield* Deferred.make<boolean>();
    const engine = yield* startEngine({
      cwd,
      file: savedAgain,
      restarted: true,
      starts: () => Deferred.await(starts),
    });
    yield* engine.until((chat) => chat.runs.some(({ status }) => status === "queued"));
    yield* Deferred.succeed(starts, true);
    const goesOn = yield* engine.nextTurn;
    assert.include(goesOn.turn.message.text, CONTINUED);
    yield* engine.finishTurn(goesOn);
    assert.include((yield* engine.nextTurn).turn.message.text, "RESULT");
  }),
);

live("a result from an earlier turn is not called lost and arrives after the restart", () =>
  Effect.gen(function* () {
    const { cwd, first, saved } = yield* files;
    const optOut = { cwd, continueThreadsAfterServerUpdate: false };
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ ...optOut, file: first });
        const started = yield* engine.createAndStart;
        yield* engine.handOver(started);
        yield* engine.finishTurn(started);
        yield* engine.say("later", "LATER", { deliveryIntent: "auto" });
        yield* engine.until((chat) =>
          chat.providerTurns.some(({ status }) => status === "running"),
        );
        yield* engine.resultUnread("RESULT");
        yield* engine.saveTo(saved);
      }),
    );
    const engine = yield* startEngine({ ...optOut, file: saved, restarted: true });
    const result = yield* engine.nextTurn;
    assert.include(result.turn.message.text, "RESULT");
    const chat = yield* engine.finishTurn(result);
    assert.lengthOf(linesAbout(chat, "It may not have been delivered"), 0);
    assert.equal(chat.subagents[0]?.completionDelivery?.state, "delivered");
  }),
);

live("a queued agent message resumes once after the cut turn continues", () =>
  Effect.gen(function* () {
    const { cwd, first, saved } = yield* files;
    yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ cwd, file: first });
        yield* engine.createAndStart;
        yield* engine.say("queued-agent", "QUEUED-AGENT", fromAgent);
        yield* engine.until((chat) =>
          chat.runs.some((run) => run.status === "queued" && run.userMessageId === "queued-agent"),
        );
        assert.isTrue((yield* engine.recovery.goingOnAfterRestart([threadId])).has(threadId));
        yield* engine.saveTo(saved);
      }),
    );
    yield* orderlyShutdown(saved);
    const engine = yield* startEngine({ cwd, file: saved, restarted: true });
    const goesOn = yield* engine.nextTurn;
    assert.include(goesOn.turn.message.text, CONTINUED);
    yield* engine.finishTurn(goesOn);
    const queued = yield* engine.nextTurn;
    assert.equal(queued.turn.message.text, "QUEUED-AGENT");
    const chat = yield* engine.finishTurn(queued);
    assert.isFalse(chat.runs.some(({ status }) => status === "queued"));
    assert.equal(yield* Queue.size(engine.turns), 0);
  }),
);

it.effect("a turn that ended before the words were back in line starts them", () =>
  Effect.gen(function* () {
    const written: Array<unknown> = [];
    let stopped = true;
    const run = (id: string, ordinal: number, fields: object) => ({
      id: RunId.make(id),
      threadId,
      ordinal,
      requestedAt: DateTime.makeUnsafe(ordinal),
      startedAt: DateTime.makeUnsafe(ordinal),
      userMessageId: MessageId.make(id),
      providerThreadId: null,
      activeAttemptId: null,
      ...fields,
    });
    const chat = {
      thread: { archivedAt: null, deletedAt: null },
      runs: [
        run("cut", 1, { status: "cancelled" }),
        run("goes-on", 2, { status: "completed", restartContinuationOfRunId: "cut" }),
        run("words", 3, { status: "queued", queueHeld: true, restartUnreadOfRunId: "cut" }),
        run("queued", 4, { status: "queued", queueHeld: true }),
      ],
      messages: [{ id: "words" }],
      turnItems: [],
      providerTurns: [],
      providerThreads: [],
    };
    const restartUnread = RestartUnread.make({
      chats: {
        getThreadRecords: () => Effect.succeed(chat),
        hasRunInterruptRequest: () => Effect.succeed(stopped),
      } as never,
      derive: {} as never,
      withLock: (_, effect) => effect,
      write: (events) => Effect.sync(() => written.push(...events.map(({ payload }) => payload))),
      send: () => Effect.die("nothing to send"),
      startNext: (id) => Effect.sync(() => written.push(`next in ${id}`)),
      awaitsContinuation: () => Effect.succeed(false),
    });
    yield* restartUnread.afterContinuation(threadId, RunId.make("cut"));
    assert.lengthOf(written, 0);
    // Nobody stopped that turn.
    stopped = false;
    yield* restartUnread.afterContinuation(threadId, RunId.make("cut"));
    assert.deepEqual(written, [{ ...chat.runs[2], queueHeld: false }, `next in ${threadId}`]);
  }),
);

it.effect("a peer's message that an agent sent in stays held after the cut in a stopped chat", () =>
  Effect.gen(function* () {
    const written: Array<unknown> = [];
    const run = (id: string, ordinal: number, fields: object) => ({
      id: RunId.make(id),
      threadId,
      ordinal,
      requestedAt: DateTime.makeUnsafe(ordinal),
      startedAt: DateTime.makeUnsafe(ordinal),
      userMessageId: MessageId.make(id),
      providerThreadId: null,
      activeAttemptId: null,
      ...fields,
    });
    const back = {
      status: "queued",
      startedAt: null,
      queueHeld: true,
      restartUnreadOfRunId: "cut",
    };
    const chat = (stoppedBy: string) => ({
      thread: {
        id: threadId,
        archivedAt: null,
        deletedAt: null,
        lineage: { relationshipToParent: null },
      },
      runs: [
        run("stopped", 1, { status: "interrupted" }),
        run("cut", 2, { status: "cancelled" }),
        run("goes-on", 3, { status: "completed", restartContinuationOfRunId: "cut" }),
        run("words", 4, { ...back, promotedByAgent: true }),
      ],
      messages: [
        { id: "cut", createdBy: "user", creationSource: "server", scheduledTaskId: "routine" },
        { id: "goes-on", createdBy: "agent", creationSource: "server" },
        { id: "words", text: "", ...fromAgent },
      ],
      turnItems: [
        {
          type: "run_interrupt_request",
          runId: "stopped",
          message: stoppedBy,
          completedAt: DateTime.makeUnsafe(1),
        },
      ],
      providerTurns: [],
      providerThreads: [],
    });
    const settle = (stoppedBy: string) =>
      RestartUnread.make({
        chats: {
          getThreadRecords: () => Effect.succeed(chat(stoppedBy)),
          hasRunInterruptRequest: () => Effect.succeed(false),
        } as never,
        derive: {} as never,
        withLock: (_, effect) => effect,
        write: (events) => Effect.sync(() => written.push(...events.map(({ payload }) => payload))),
        send: () => Effect.die("nothing to send"),
        startNext: () => Effect.void,
        awaitsContinuation: () => Effect.succeed(false),
      }).afterContinuation(threadId, RunId.make("cut"));
    yield* settle("Stopped by user");
    assert.deepEqual(written, []);
    yield* settle("Stopped by an agent");
    assert.deepEqual(written, [{ ...chat("").runs[3], queueHeld: false }]);
  }),
);

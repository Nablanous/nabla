import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import {
  CommandId,
  MessageId,
  type NablaRestartPause,
  type OrchestrationV2ProviderTurn,
  type OrchestrationV2ThreadProjection,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  ProviderTurnId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { checkpointWorkspace } from "@nabla-engine/provider-testing/replayWorkspace";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Queue from "effect/Queue";
import * as Ref from "effect/Ref";
import * as Scope from "effect/Scope";
import * as Stream from "effect/Stream";
import * as SqlClient from "effect/sql/SqlClient";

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
import { RestartPause, layer as layerRestartPause } from "./restartPause.ts";

// D903: chats rest between two steps before the app restarts, so the restart cuts none of them.

interface Turn {
  readonly turn: ProviderAdapter.ProviderAdapterV2TurnInput;
  readonly providerTurn: OrchestrationV2ProviderTurn;
  /** The pause's state when the provider got the turn. */
  readonly startedWhile: NablaRestartPause["state"];
}

const layerSettings = ServerSettings.layerTest({ continueThreadsAfterServerUpdate: true });
const database = (file: string) =>
  SqlitePersistence.layerFromPath(file).pipe(
    Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
  );

/** One life of the engine, whose provider takes turns and reports only what the test says. */
const startEngine = Effect.fn("RestartPause.startEngine")(function* (options: {
  readonly provider: "claudeAgent" | "codex";
  readonly cwd: string;
  readonly file: string;
  readonly restarted?: boolean;
}) {
  const driver = ProviderDriverKind.make(options.provider);
  const instanceId = ProviderInstanceId.make(options.provider);
  const capabilities =
    options.provider === "codex" ? CodexProviderCapabilitiesV2 : ClaudeProviderCapabilitiesV2;
  const processes = yield* Ref.make<
    ReadonlyArray<Queue.Queue<ProviderAdapter.ProviderAdapterV2Event>>
  >([]);
  const turns = yield* Queue.unbounded<Turn>();
  let pauseNow: RestartPause["Service"]["status"] | undefined;
  const steers = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2SteerInput>();
  const adapter: ProviderAdapter.ProviderAdapterV2["Service"] = {
    instanceId,
    driver,
    getCapabilities: () => Effect.succeed(capabilities),
    planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
    openSession: (input) =>
      Effect.gen(function* () {
        const now = yield* DateTime.now;
        const events = yield* Effect.acquireRelease(
          Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>(),
          (queue) => Ref.update(processes, (open) => open.filter((other) => other !== queue)),
        );
        yield* Ref.update(processes, (open) => [...open, events]);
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
            model: "test-model",
            capabilities,
            createdAt: now,
            updatedAt: now,
            lastError: null,
          },
          events: Stream.fromQueue(events),
          ensureThread: ({ threadId }) =>
            Effect.succeed({
              id: ProviderThreadId.make(`provider-${threadId}`),
              driver,
              providerInstanceId: instanceId,
              providerSessionId: input.providerSessionId,
              appThreadId: threadId,
              ownerNodeId: null,
              nativeThreadRef: { driver, nativeId: `native:${threadId}`, strength: "strong" },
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
              yield* Queue.offer(events, { type: "provider_turn.updated", driver, providerTurn });
              const startedWhile = pauseNow === undefined ? "off" : (yield* pauseNow).state;
              yield* Queue.offer(turns, { turn, providerTurn, startedWhile });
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
  const databaseLayer = database(options.file);
  const harness = ProviderReplayHarness.layerWithRegistry(
    { name: "restart-pause" },
    ProviderAdapterRegistry.layerSingle(adapter),
    {
      databaseLayer,
      runContinuationWorker: true,
      recoverOnStartup: options.restarted === true,
      continueThreadsAfterServerUpdate: true,
    },
  );
  const layer = layerRestartPause.pipe(
    Layer.provideMerge(ProviderRuntimeRecovery.layer),
    Layer.provideMerge(ProjectionStore.layer),
    Layer.provide(Layer.merge(IdAllocator.layer, layerSettings)),
    Layer.provideMerge(Layer.merge(harness, databaseLayer)),
  );
  const context = yield* Layer.build(layer);
  const orchestrator = Context.get(context, Orchestrator.OrchestratorV2);
  const sink = Context.get(context, EventSink.EventSinkV2);
  const pause = Context.get(context, RestartPause);
  pauseNow = pause.status;
  const recovery = Context.get(context, ProviderRuntimeRecovery.ProviderRuntimeRecoveryService);
  const sql = Context.get(context, SqlClient.SqlClient);

  const report = (event: ProviderAdapter.ProviderAdapterV2Event) =>
    Ref.get(processes).pipe(Effect.flatMap((open) => Queue.offer(open.at(-1)!, event)));
  const read = (threadId: ThreadId) => orchestrator.getThreadProjection(threadId);
  const first = <A, E>(values: Stream.Stream<A, E>, test: (value: A) => boolean) =>
    values.pipe(
      Stream.filter(test),
      Stream.runHead,
      Effect.flatMap(Effect.fromOption),
      Effect.timeout("30 seconds"),
    );
  /** Every change writes an event, so looking again after each one misses nothing. */
  const until = (threadId: ThreadId, test: (chat: OrchestrationV2ThreadProjection) => boolean) =>
    first(
      sink.stream({ threadId, afterSequence: 0 }).pipe(Stream.mapEffect(() => read(threadId))),
      test,
    );
  const next = Queue.take(turns).pipe(Effect.timeout("30 seconds"));

  const say = Effect.fn("RestartPause.say")(function* (
    threadId: ThreadId,
    text: string,
    by: "person" | "agent" = "person",
  ) {
    yield* orchestrator.dispatch({
      type: "message.dispatch",
      commandId: CommandId.make(text),
      threadId,
      messageId: MessageId.make(text),
      text,
      attachments: [],
      dispatchMode: { type: "start_immediately" },
      deliveryIntent: "auto",
      ...(by === "person"
        ? { createdBy: "user" as const, creationSource: "web" as const }
        : { createdBy: "agent" as const, creationSource: "mcp" as const }),
    });
  });
  const open = Effect.fn("RestartPause.open")(function* (name: string) {
    const threadId = ThreadId.make(`thread:${name}`);
    yield* orchestrator.dispatch({
      type: "thread.create",
      commandId: CommandId.make(`create:${name}`),
      threadId,
      projectId: ProjectId.make("project:one"),
      title: name,
      modelSelection: { instanceId, model: "test-model" },
      runtimeMode: "full-access",
      interactionMode: "default",
      branch: null,
      worktreePath: options.cwd,
      createdBy: "user",
      creationSource: "web",
    });
    return threadId;
  });
  /** A chat whose agent works on what the person asked. */
  const work = Effect.fn("RestartPause.work")(function* (name: string) {
    const threadId = yield* open(name);
    yield* say(threadId, `Build ${name}`);
    const turn = yield* next;
    yield* until(threadId, (chat) => chat.providerTurns.some((row) => row.status === "running"));
    return { threadId, ...turn };
  });
  const command = Effect.fn("RestartPause.command")(function* (
    { turn, providerTurn }: Turn,
    status: "running" | "completed",
  ) {
    const now = yield* DateTime.now;
    const id = TurnItemId.make(`command:${turn.runId}`);
    yield* report({
      type: "turn_item.updated",
      driver,
      turnItem: {
        id,
        threadId: turn.threadId,
        runId: turn.runId,
        nodeId: turn.rootNodeId,
        providerThreadId: turn.providerThread.id,
        providerTurnId: providerTurn.id,
        nativeItemRef: null,
        parentItemId: null,
        ordinal: turn.runOrdinal * 100 + 10,
        status,
        title: null,
        startedAt: now,
        completedAt: status === "completed" ? now : null,
        updatedAt: now,
        type: "command_execution",
        input: "npm test",
      },
    });
    yield* until(turn.threadId, (chat) =>
      chat.turnItems.some((item) => item.id === id && item.status === status),
    );
  });
  const finish = Effect.fn("RestartPause.finish")(function* ({ turn, providerTurn }: Turn) {
    yield* report({
      type: "provider_turn.updated",
      driver,
      providerTurn: { ...providerTurn, status: "completed", completedAt: yield* DateTime.now },
    });
    yield* report({
      type: "turn.terminal",
      driver,
      providerThreadId: providerTurn.providerThreadId,
      providerTurnId: providerTurn.id,
      runOrdinal: turn.runOrdinal,
      threadDisposition: "reusable",
      status: "completed",
      failure: null,
    });
    return yield* until(turn.threadId, (chat) =>
      chat.runs.some((run) => run.id === turn.runId && run.status === "completed"),
    );
  });
  const rested = first(pause.changes, ({ state }) => state === "rested");
  /** The pause now and after each of its next two looks at the chats. */
  const twoMoreLooks = pause.changes.pipe(
    Stream.take(3),
    Stream.runCollect,
    Effect.timeout("30 seconds"),
  );
  const goesOn = (threadId: ThreadId) =>
    recovery.goingOnAfterRestart([threadId]).pipe(Effect.map((ids) => ids.has(threadId)));
  return {
    pause,
    recovery,
    report,
    read,
    until,
    next,
    turns,
    steers,
    processes,
    say,
    open,
    work,
    command,
    finish,
    rested,
    twoMoreLooks,
    goesOn,
    driver,
    saveTo: (file: string) => sql`VACUUM INTO ${file}`,
  };
});

/** What the app's own update does to the engine before it installs (serverRuntimeStartup.ts). */
const shutDown = (file: string) => {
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
        Layer.provide(Layer.mergeAll(stores, IdAllocator.layer, layerSettings)),
      ),
    ),
  );
};

const files = Effect.gen(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const dir = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-restart-pause-" });
  return {
    cwd: yield* checkpointWorkspace("restart-pause"),
    first: path.join(dir, "first.sqlite"),
    saved: path.join(dir, "saved.sqlite"),
  };
});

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

const CONTINUED = "Continue where you left off";
const minute = Duration.minutes(1);
const notices = (chat: OrchestrationV2ThreadProjection) =>
  chat.turnItems.flatMap((item) =>
    item.type === "notification"
      ? [item.summary]
      : item.type === "system_notice"
        ? [item.title]
        : [],
  );

live("a chat between two steps rests at once and goes on when nobody restarts", () =>
  Effect.gen(function* () {
    const { cwd, first } = yield* files;
    const engine = yield* startEngine({ provider: "claudeAgent", cwd, file: first });
    const lead = yield* engine.work("lead");

    yield* engine.pause.begin(minute);
    const pause = yield* engine.rested;
    assert.deepInclude(pause, { waiting: 0, paused: 1 });
    // Its agent's process is gone, and what goes on after a restart waits.
    assert.lengthOf(yield* Ref.get(engine.processes), 0);
    yield* engine.until(lead.threadId, (chat) => chat.runs.length === 2);
    assert.isTrue(yield* engine.goesOn(lead.threadId));

    assert.deepEqual(yield* engine.pause.end, {
      state: "off",
      waiting: 0,
      paused: 0,
      until: null,
    });
    const more = yield* engine.next;
    assert.equal(more.startedWhile, "off");
    assert.include(more.turn.message.text, CONTINUED);
    const chat = yield* engine.finish(more);
    assert.deepEqual(
      chat.runs.map((run) => run.status),
      ["cancelled", "completed"],
    );
  }),
);

live("a chat in a command is waited for", () =>
  Effect.gen(function* () {
    const { cwd, first } = yield* files;
    const engine = yield* startEngine({ provider: "claudeAgent", cwd, file: first });
    const lead = yield* engine.work("lead");
    yield* engine.command(lead, "running");

    assert.deepInclude(yield* engine.pause.begin(minute), { state: "resting", waiting: 1 });
    for (const look of yield* engine.twoMoreLooks)
      assert.deepInclude(look, { state: "resting", waiting: 1, paused: 0 });
    assert.lengthOf(yield* Ref.get(engine.processes), 1);

    yield* engine.command(lead, "completed");
    assert.deepInclude(yield* engine.rested, { waiting: 0, paused: 1 });
  }),
);

live("a command that takes too long is left alone", () =>
  Effect.gen(function* () {
    const { cwd, first } = yield* files;
    const engine = yield* startEngine({ provider: "claudeAgent", cwd, file: first });
    const lead = yield* engine.work("lead");
    yield* engine.command(lead, "running");

    yield* engine.pause.begin(Duration.seconds(1));
    assert.deepInclude(yield* engine.rested, { waiting: 1, paused: 0 });
    assert.equal((yield* engine.read(lead.threadId)).runs.at(-1)?.status, "running");
    // The chat goes on as if nothing had happened when the restart is called off.
    yield* engine.pause.end;
    yield* engine.command(lead, "completed");
    const chat = yield* engine.finish(lead);
    assert.deepEqual(notices(chat), []);
  }),
);

live("no new turn starts while the chats rest", () =>
  Effect.gen(function* () {
    const { cwd, first } = yield* files;
    const engine = yield* startEngine({ provider: "claudeAgent", cwd, file: first });
    const lead = yield* engine.work("lead");
    yield* engine.command(lead, "running");
    yield* engine.pause.begin(minute);

    yield* engine.say(yield* engine.open("new"), "Good morning");
    yield* engine.twoMoreLooks;
    assert.equal(yield* Queue.size(engine.turns), 0);
    yield* engine.pause.end;
    const { turn, startedWhile } = yield* engine.next;
    assert.deepEqual([turn.message.text, startedWhile], ["Good morning", "off"]);
  }),
);

live("words the agent has not read are waited for", () =>
  Effect.gen(function* () {
    const { cwd, first } = yield* files;
    const engine = yield* startEngine({ provider: "claudeAgent", cwd, file: first });
    const lead = yield* engine.work("lead");
    yield* engine.say(lead.threadId, "Use the blue one");
    const steer = yield* Queue.take(engine.steers).pipe(Effect.timeout("30 seconds"));
    const reading = (status: "pending" | "completed") =>
      engine.report({
        type: "steer.updated",
        driver: engine.driver,
        threadId: lead.threadId,
        runId: steer.runId,
        messageId: steer.message.messageId,
        status,
      });
    yield* reading("pending");
    yield* engine.until(lead.threadId, (chat) =>
      chat.turnItems.some(({ type, status }) => type === "user_message" && status === "pending"),
    );
    yield* engine.pause.begin(minute);
    for (const look of yield* engine.twoMoreLooks)
      assert.deepInclude(look, { state: "resting", waiting: 1, paused: 0 });

    yield* reading("completed");
    assert.deepInclude(yield* engine.rested, { waiting: 0, paused: 1 });
  }),
);

live("chats of one process rest together", () =>
  Effect.gen(function* () {
    const { cwd, first } = yield* files;
    const engine = yield* startEngine({ provider: "codex", cwd, file: first });
    const one = yield* engine.work("one");
    const two = yield* engine.work("two");
    assert.lengthOf(yield* Ref.get(engine.processes), 1);
    yield* engine.command(two, "running");

    yield* engine.pause.begin(minute);
    const looks = yield* engine.twoMoreLooks;
    assert.deepInclude(looks.at(-1), { state: "resting", waiting: 2, paused: 0 });

    yield* engine.command(two, "completed");
    assert.deepInclude(yield* engine.rested, { waiting: 0, paused: 2 });
    for (const { threadId } of [one, two]) {
      yield* engine.until(threadId, (chat) => chat.runs.length === 2);
      assert.isTrue(yield* engine.goesOn(threadId));
    }
    yield* engine.pause.end;
    const more = [yield* engine.next, yield* engine.next];
    assert.sameMembers(
      more.map(({ turn }) => turn.threadId),
      [one.threadId, two.threadId],
    );
  }),
);

live("an agent message queued while resting keeps the chat resumable and runs once", () =>
  Effect.gen(function* () {
    const { cwd, first } = yield* files;
    const engine = yield* startEngine({ provider: "claudeAgent", cwd, file: first });
    const lead = yield* engine.work("lead");

    yield* engine.pause.begin(minute);
    yield* engine.rested;
    yield* engine.until(lead.threadId, (chat) => chat.runs.length === 2);

    yield* engine.say(lead.threadId, "Agent follow-up", "agent");
    yield* engine.until(lead.threadId, (chat) =>
      chat.runs.some((run) => run.status === "queued" && run.userMessageId === "Agent follow-up"),
    );
    assert.isTrue(yield* engine.goesOn(lead.threadId));

    yield* engine.pause.end;
    const more = yield* engine.next;
    assert.include(more.turn.message.text, CONTINUED);
    yield* engine.finish(more);
    const followUp = yield* engine.next;
    assert.equal(followUp.turn.message.text, "Agent follow-up");
    const chat = yield* engine.finish(followUp);
    assert.isFalse(chat.runs.some(({ status }) => status === "queued"));
    assert.equal(yield* Queue.size(engine.turns), 0);
  }),
);

live("a rested chat goes on once after the restart", () =>
  Effect.gen(function* () {
    const { cwd, first, saved } = yield* files;
    const threadId = yield* Effect.scoped(
      Effect.gen(function* () {
        const engine = yield* startEngine({ provider: "claudeAgent", cwd, file: first });
        const lead = yield* engine.work("lead");
        yield* engine.pause.begin(minute);
        yield* engine.rested;
        yield* engine.until(lead.threadId, (chat) => chat.runs.length === 2);
        yield* engine.saveTo(saved);
        return lead.threadId;
      }),
    );
    yield* shutDown(saved);

    const engine = yield* startEngine({
      provider: "claudeAgent",
      cwd,
      file: saved,
      restarted: true,
    });
    const more = yield* engine.next;
    assert.equal(more.turn.threadId, threadId);
    assert.include(more.turn.message.text, CONTINUED);
    const chat = yield* engine.finish(more);
    // What the pause prepared never began. Chat shows the last of these lines alone
    // (client-runtime, nablaRestartRows.ts).
    assert.deepEqual(
      chat.runs.map(({ status, startedAt }) => [status, startedAt !== null]),
      [
        ["cancelled", true],
        ["cancelled", false],
        ["completed", true],
      ],
    );
    assert.deepEqual(notices(chat), [
      "Server restarted",
      "Nabla restarted and resumed this turn",
      "Server shut down",
      "Nabla restarted and resumed this turn",
    ]);
  }),
);

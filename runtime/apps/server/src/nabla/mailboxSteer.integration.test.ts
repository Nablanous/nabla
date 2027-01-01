import { assert, it } from "@effect/vitest";
import {
  CommandId,
  EnvironmentId,
  EventId,
  MessageId,
  NodeId,
  type OrchestrationV2ProviderTurn,
  type OrchestrationV2ThreadProjection,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  ProviderTurnId,
  RuntimeRequestId,
  ScheduledTaskId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { checkpointWorkspace } from "@nabla-engine/provider-testing/replayWorkspace";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Queue from "effect/Queue";
import * as Stream from "effect/Stream";

import { ClaudeProviderCapabilitiesV2 } from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import { CodexProviderCapabilitiesV2 } from "../orchestration-v2/Adapters/CodexAdapterV2.ts";
import * as Questions from "../orchestration-v2/DelegatedTaskQuestionReactor.ts";
import * as EventSink from "../orchestration-v2/EventSink.ts";
import * as Orchestrator from "../orchestration-v2/Orchestrator.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ProviderAdapterRegistry from "../orchestration-v2/ProviderAdapterRegistry.ts";
import * as ProviderReplayHarness from "../orchestration-v2/testkit/ProviderReplayHarness.ts";
import * as Sqlite from "../persistence/Sqlite.ts";

// D902: what the engine tells an agent by itself joins the running turn, and counts once read.

interface Turn {
  readonly turn: ProviderAdapter.ProviderAdapterV2TurnInput;
  readonly providerTurn: OrchestrationV2ProviderTurn;
}
type Steer = ProviderAdapter.ProviderAdapterV2SteerInput;

const threadId = ThreadId.make("thread:lead");

/** A chat whose provider starts turns and takes steers, but reports only what the test says. */
const leadChat = Effect.fn("MailboxSteer.leadChat")(function* (
  options: {
    readonly provider?: "claudeAgent" | "codex";
    readonly confirmsRead?: boolean;
    readonly withChild?: boolean;
    readonly beforeRunning?: Effect.Effect<void>;
    readonly onSteer?: (
      steer: Steer,
    ) => Effect.Effect<void, ProviderAdapter.ProviderAdapterV2Error>;
  } = {},
) {
  const provider = options.provider ?? "claudeAgent";
  const driver = ProviderDriverKind.make(provider);
  const instanceId = ProviderInstanceId.make(provider);
  const modelSelection = { instanceId, model: "test-model" };
  const base = provider === "codex" ? CodexProviderCapabilitiesV2 : ClaudeProviderCapabilitiesV2;
  const capabilities = options.confirmsRead
    ? { ...base, turns: { ...base.turns, activeSteeringConfirmsRead: true } }
    : base;
  const cwd = yield* checkpointWorkspace("mailbox-steer");
  const events = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
  const turns = yield* Queue.unbounded<Turn>();
  const steers = yield* Queue.unbounded<Steer>();
  const stops = yield* Queue.unbounded<ProviderTurnId>();
  const adapter: ProviderAdapter.ProviderAdapterV2["Service"] = {
    instanceId,
    driver,
    getCapabilities: () => Effect.succeed(capabilities),
    planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
    openSession: (input) =>
      Effect.gen(function* () {
        const sessionEvents =
          input.threadId === threadId
            ? events
            : yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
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
            cwd,
            model: modelSelection.model,
            capabilities,
            createdAt: now,
            updatedAt: now,
            lastError: null,
          },
          events: Stream.fromQueue(sessionEvents),
          ensureThread: () =>
            Effect.succeed({
              id: ProviderThreadId.make(`provider-thread:${input.threadId}`),
              driver,
              providerInstanceId: instanceId,
              providerSessionId: input.providerSessionId,
              appThreadId: input.threadId,
              ownerNodeId: null,
              nativeThreadRef: { driver, nativeId: `native:${input.threadId}`, strength: "strong" },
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
              yield* Queue.offer(turns, { turn, providerTurn });
              yield* options.beforeRunning ?? Effect.void;
              yield* Queue.offer(sessionEvents, {
                type: "provider_turn.updated",
                driver,
                providerTurn,
              });
            }),
          steerTurn: (steer) =>
            Queue.offer(steers, steer).pipe(
              Effect.andThen(options.onSteer?.(steer) ?? Effect.void),
            ),
          interruptTurn: ({ providerTurnId }) =>
            Queue.offer(stops, providerTurnId).pipe(Effect.asVoid),
          respondToRuntimeRequest: () => Effect.die("unused"),
          readThreadSnapshot: () => Effect.die("unused"),
          rollbackThread: () => Effect.die("unused"),
          forkThread: () => Effect.die("unused"),
        };
      }),
  };
  const databaseLayer = Sqlite.layerMemory;
  const harness = ProviderReplayHarness.layerWithRegistry(
    { name: "mailbox-steer" },
    ProviderAdapterRegistry.layerSingle(adapter),
    {
      runContinuationWorker: true,
      databaseLayer,
      useThreadManagementService: options.withChild === true,
    },
  );
  const layer = Questions.layer.pipe(
    Layer.provideMerge(
      Layer.merge(harness, ProjectionStore.layer.pipe(Layer.provide(databaseLayer))),
    ),
  );

  const open = Effect.gen(function* () {
    const orchestrator = yield* Orchestrator.OrchestratorV2;
    const sink = yield* EventSink.EventSinkV2;
    const read = orchestrator.getThreadProjection(threadId);
    /** Every change writes an event, so looking again after each one misses nothing. */
    const until = (test: (chat: OrchestrationV2ThreadProjection) => boolean) =>
      sink.stream({ threadId, afterSequence: 0 }).pipe(
        Stream.mapEffect(() => read),
        Stream.filter(test),
        Stream.runHead,
        Effect.flatMap(Effect.fromOption),
        Effect.timeout("30 seconds"),
      );
    const running = ({ turn }: Turn) =>
      until((chat) => chat.providerTurns.some((row) => row.runAttemptId === turn.attemptId));
    const next = Queue.take(turns).pipe(Effect.timeout("30 seconds"));
    const steered = Queue.take(steers).pipe(Effect.timeout("30 seconds"));

    yield* orchestrator.dispatch({
      type: "thread.create",
      commandId: CommandId.make("create"),
      threadId,
      projectId: ProjectId.make("project:lead"),
      title: "Lead",
      modelSelection,
      runtimeMode: "full-access",
      interactionMode: "default",
      branch: null,
      worktreePath: cwd,
      createdBy: "user",
      creationSource: "web",
    });

    /** The person says something in the idle chat, and its turn runs. */
    const ask = Effect.fn("MailboxSteer.ask")(function* (text: string) {
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make(text),
        threadId,
        messageId: MessageId.make(text),
        text,
        attachments: [],
        dispatchMode: { type: "start_immediately" },
        deliveryIntent: "auto",
        createdBy: "user",
        creationSource: "web",
      });
      const turn = yield* next;
      assert.equal(turn.turn.message.text, text);
      yield* running(turn);
      return turn;
    });
    const handOver = Effect.fn("MailboxSteer.handOver")(function* (
      { turn }: Turn,
      ...names: ReadonlyArray<string>
    ) {
      const now = yield* DateTime.now;
      yield* sink.write({
        events: names.map((name) => ({
          id: EventId.make(`event:${name}`),
          type: "subagent.updated" as const,
          threadId,
          runId: turn.runId,
          nodeId: NodeId.make(name),
          occurredAt: now,
          payload: {
            id: NodeId.make(name),
            threadId,
            runId: turn.runId,
            parentNodeId: turn.rootNodeId,
            origin: "app_owned" as const,
            createdBy: "agent" as const,
            driver,
            providerInstanceId: instanceId,
            providerThreadId: null,
            childThreadId: null,
            remoteChild: {
              environmentId: EnvironmentId.make("environment:box"),
              threadId: ThreadId.make(`thread:${name}`),
              label: "box",
            },
            nativeTaskRef: null,
            prompt: name,
            title: name,
            model: null,
            completionWake: "always" as const,
            completionDelivery: { state: "pending" as const, observedByRunId: null },
            status: "running" as const,
            result: null,
            startedAt: now,
            completedAt: null,
            updatedAt: now,
          },
        })),
      });
    });
    const finish = (name: string) =>
      orchestrator.dispatch({
        type: "delegated_task.remote.complete",
        commandId: CommandId.make(`finish:${name}`),
        parentThreadId: threadId,
        taskId: NodeId.make(name),
        status: "completed",
        result: `Result of ${name}.`,
        stoppedThere: "ran-out",
      });
    const askLead = (text: string, outcome: "updated" | "completed" = "updated") =>
      orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make(text),
        threadId,
        messageId: MessageId.make(text),
        text,
        notification: {
          source: { kind: "delegated_task", taskIds: [NodeId.make("review")] },
          outcome,
          summary:
            outcome === "updated" ? "Delegated task has a question" : "Delegated task finished",
        },
        attachments: [],
        dispatchMode: { type: "queue_after_active" },
        createdBy: "agent",
        creationSource: "server",
      });
    /** What the provider says about a steer it was handed. */
    const report = (steer: Steer, status: "pending" | "completed" | "cancelled") =>
      Queue.offer(events, {
        type: "steer.updated",
        driver,
        threadId,
        runId: steer.runId,
        messageId: steer.message.messageId,
        status,
      });
    /** The worker told the orchestrator that the provider has the chat's first steer. */
    const handed = sink.stream({ threadId, afterSequence: 0 }).pipe(
      Stream.filter(({ commandId }) => String(commandId).startsWith("command:mailbox-accepted:")),
      Stream.runHead,
      Effect.timeout("30 seconds"),
    );
    const finishTurn = Effect.fn("MailboxSteer.finishTurn")(function* (
      { turn, providerTurn }: Turn,
      status: "completed" | "interrupted" | "failed",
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
        ...(status === "failed"
          ? {
              status,
              failureItemOrdinal: 900,
              failure: { class: "unknown", message: "Failed", code: null, retryable: false },
            }
          : { status, failure: null }),
      });
    });
    const end = Effect.fn("MailboxSteer.end")(function* (
      ended: Turn,
      status: "completed" | "interrupted" | "failed" = "completed",
    ) {
      yield* finishTurn(ended, status);
      return yield* until((chat) =>
        chat.runs.some((run) => run.id === ended.turn.runId && run.status === status),
      );
    });
    const stop = Effect.fn("MailboxSteer.stop")(function* (by: "person" | "agent", at: Turn) {
      yield* orchestrator.dispatch(
        by === "person"
          ? { type: "thread.stop", commandId: CommandId.make("stop"), threadId }
          : {
              type: "run.interrupt",
              commandId: CommandId.make("stop"),
              threadId,
              runId: at.turn.runId,
              reason: "Stopped by another agent",
            },
      );
      yield* Queue.take(stops).pipe(Effect.timeout("30 seconds"));
    });
    const askFromChild = Effect.fn("MailboxSteer.askFromChild")(function* (active: Turn) {
      yield* orchestrator.dispatch({
        type: "delegated_task.request",
        commandId: CommandId.make("delegate"),
        parentThreadId: threadId,
        parentRunId: active.turn.runId,
        parentNodeId: active.turn.rootNodeId,
        task: "Pick a branch",
        completionWake: "always",
        modelSelection: active.turn.modelSelection,
        runtimeMode: "full-access",
        interactionMode: "default",
        createdBy: "agent",
        creationSource: "mcp",
      });
      const task = (yield* read).subagents[0]!;
      const child = yield* next;
      assert.equal(child.turn.threadId, task.childThreadId);

      const now = yield* DateTime.now;
      const event = {
        type: "runtime-request.updated",
        id: EventId.make("event:question"),
        threadId: child.turn.threadId,
        runId: child.turn.runId,
        nodeId: child.turn.rootNodeId,
        occurredAt: now,
        payload: {
          id: RuntimeRequestId.make("request:branch"),
          nodeId: child.turn.rootNodeId,
          providerTurnId: null,
          nativeRequestRef: null,
          kind: "user_input",
          status: "pending",
          responseCapability: { type: "message" },
          createdAt: now,
          resolvedAt: null,
        },
      } as const;
      yield* sink.write({ events: [event] });
      yield* (yield* Questions.DelegatedTaskQuestionReactor).handle(event);
      return child;
    });
    const acknowledge = (name: string, { turn }: Turn) =>
      orchestrator.dispatch({
        type: "delegated_task.completion-delivery.acknowledge",
        commandId: CommandId.make(`read:${name}`),
        parentThreadId: threadId,
        taskId: NodeId.make(name),
        observedByRunId: turn.runId,
      });
    const waitsForNothing = Effect.gen(function* () {
      assert.deepEqual([yield* Queue.size(turns), yield* Queue.size(steers)], [0, 0]);
      assert.isFalse((yield* read).runs.some((run) => run.status === "queued"));
    });
    return {
      orchestrator,
      read,
      until,
      next,
      steered,
      ask,
      handOver,
      finish,
      askLead,
      askFromChild,
      report,
      handed,
      finishTurn,
      end,
      stop,
      acknowledge,
      running,
      waitsForNothing,
      stops,
    };
  });
  return { layer, open };
});

const deliveries = (chat: OrchestrationV2ThreadProjection) =>
  Object.fromEntries(chat.subagents.map((task) => [task.id, task.completionDelivery?.state]));
const delivered = (name: string) => (chat: OrchestrationV2ThreadProjection) =>
  deliveries(chat)[name] === "delivered";
const rowsOf = (chat: OrchestrationV2ThreadProjection) =>
  chat.turnItems.flatMap((item) => (item.type === "notification" ? [item.status] : []));

it.live("hands a result to the running turn, and the next ones once that was read", () =>
  Effect.gen(function* () {
    const { layer, open } = yield* leadChat();
    yield* Effect.gen(function* () {
      const chat = yield* open;
      const turn = yield* chat.ask("Build it");
      yield* chat.handOver(turn, "review", "tests", "docs");
      yield* chat.finish("review");
      const first = yield* chat.steered;
      assert.equal(first.runId, turn.turn.runId);
      assert.equal(first.unreadNoticeOwner, "orchestrator");
      assert.include(first.message.text, "Result of review.");

      // Claude has it in line, but has not read it.
      yield* chat.handed;
      yield* chat.report(first, "pending");
      yield* chat.finish("tests");
      yield* chat.finish("docs");
      yield* chat.orchestrator.recoverDelegatedTasks;
      const waiting = yield* chat.read;
      assert.deepEqual(deliveries(waiting), {
        review: "claimed",
        tests: "pending",
        docs: "pending",
      });
      assert.deepEqual(rowsOf(waiting), ["pending"]);
      yield* chat.waitsForNothing;

      yield* chat.report(first, "completed");
      const second = yield* chat.steered;
      assert.include(second.message.text, "Result of tests.");
      assert.include(second.message.text, "Result of docs.");
      assert.notInclude(second.message.text, "Result of review.");
      assert.equal(deliveries(yield* chat.read).review, "delivered");
      yield* chat.report(second, "completed");
      yield* chat.until((now) => delivered("tests")(now) && delivered("docs")(now));

      const ended = yield* chat.end(turn);
      assert.lengthOf(ended.runs, 1);
      assert.isNull(ended.runs[0]?.delegatedCompletion?.delivery ?? null);
      assert.deepEqual(rowsOf(ended), ["completed", "completed"]);
      yield* chat.waitsForNothing;
    }).pipe(Effect.provide(layer));
  }),
);

it.live("counts a result as delivered at once where the provider does not report reading", () =>
  Effect.gen(function* () {
    const { layer, open } = yield* leadChat({ provider: "codex" });
    yield* Effect.gen(function* () {
      const chat = yield* open;
      const turn = yield* chat.ask("Build it");
      yield* chat.handOver(turn, "review");
      yield* chat.finish("review");
      yield* chat.steered;
      const now = yield* chat.until(delivered("review"));
      assert.deepEqual(rowsOf(now), ["completed"]);
      yield* chat.end(turn);
      yield* chat.waitsForNothing;
    }).pipe(Effect.provide(layer));
  }),
);

it.live.each(["stopped by an agent", "failed", "stopped by the person"] as const)(
  "sends a result the turn never read once more, unless the person stopped it (%s)",
  (ending) =>
    Effect.gen(function* () {
      const { layer, open } = yield* leadChat();
      yield* Effect.gen(function* () {
        const chat = yield* open;
        const first = yield* chat.ask("Build it");
        yield* chat.handOver(first, "review");
        yield* chat.end(first);
        const second = yield* chat.ask("Anything else?");
        yield* chat.finish("review");
        const steer = yield* chat.steered;
        assert.equal(steer.runId, second.turn.runId);
        yield* chat.handed;
        const { messageId } = steer.message;

        if (ending !== "failed") {
          yield* chat.stop(ending === "stopped by the person" ? "person" : "agent", second);
          yield* chat.report(steer, "cancelled");
        }
        yield* chat.end(second, ending === "failed" ? "failed" : "interrupted");

        if (ending === "stopped by the person") {
          yield* chat.end(yield* chat.ask("Go on"));
          assert.equal(deliveries(yield* chat.read).review, "disposed");
          yield* chat.waitsForNothing;
          return;
        }
        if (ending === "failed") {
          // The line waits after a failure, as it does for every message.
          const held = yield* chat.until((now) => now.runs.some((run) => run.queueHeld === true));
          assert.equal(held.runs.at(-1)?.userMessageId, messageId);
          assert.equal(deliveries(held).review, "claimed");
          yield* chat.end(yield* chat.ask("Go on"));
        }
        const again = yield* chat.next;
        assert.equal(again.turn.message.messageId, messageId);
        assert.include(again.turn.message.text, "Result of review.");
        const now = yield* chat.until(delivered("review"));
        assert.lengthOf(
          now.messages.filter((message) => message.id === messageId),
          1,
        );
        assert.deepEqual(rowsOf(now), ["completed"]);
        yield* chat.end(again);
        yield* chat.waitsForNothing;
      }).pipe(Effect.provide(layer));
    }),
);

it.live.each(["read", "never read"] as const)(
  "does not repeat a result that task_status gave first, nor hold the next one (%s)",
  (ending) =>
    Effect.gen(function* () {
      const { layer, open } = yield* leadChat();
      yield* Effect.gen(function* () {
        const chat = yield* open;
        const first = yield* chat.ask("Build it");
        yield* chat.handOver(first, "review", "tests");
        yield* chat.end(first);
        const second = yield* chat.ask("Anything else?");
        yield* chat.finish("review");
        const steer = yield* chat.steered;
        yield* chat.handed;
        yield* chat.acknowledge("review", second);
        yield* chat.finish("tests");
        assert.deepEqual(deliveries(yield* chat.read), {
          review: "acknowledged",
          tests: "pending",
        });
        let text: string;
        if (ending === "read") {
          yield* chat.report(steer, "completed");
          const joined = yield* chat.steered;
          text = joined.message.text;
          yield* chat.report(joined, "completed");
          yield* chat.until(delivered("tests"));
          yield* chat.end(second);
        } else {
          yield* chat.stop("agent", second);
          yield* chat.report(steer, "cancelled");
          yield* chat.end(second, "interrupted");
          const own = yield* chat.next;
          text = own.turn.message.text;
          yield* chat.until(delivered("tests"));
          yield* chat.end(own);
        }
        assert.include(text, "Result of tests.");
        assert.notInclude(text, "Result of review.");
        yield* chat.waitsForNothing;
      }).pipe(Effect.provide(layer));
    }),
);

it.live("tells the turn that a result started about the results that follow", () =>
  Effect.gen(function* () {
    const slowStart = yield* Deferred.make<void>();
    let starts = 0;
    const { layer, open } = yield* leadChat({
      beforeRunning: Effect.suspend(() => {
        starts += 1;
        return starts === 2 ? Deferred.await(slowStart) : Effect.void;
      }),
    });
    yield* Effect.gen(function* () {
      const chat = yield* open;
      const first = yield* chat.ask("Build it");
      yield* chat.handOver(first, "review", "tests", "docs");
      yield* chat.end(first);
      yield* chat.finish("review");
      const wake = yield* chat.next;
      assert.include(wake.turn.message.text, "Result of review.");

      // One finishes while that turn still starts, one while it works.
      yield* chat.finish("tests");
      assert.equal(deliveries(yield* chat.read).tests, "pending");
      yield* Deferred.succeed(slowStart, undefined);
      const second = yield* chat.steered;
      assert.equal(second.runId, wake.turn.runId);
      assert.include(second.message.text, "Result of tests.");
      yield* chat.report(second, "completed");
      yield* chat.until(delivered("tests"));
      yield* chat.finish("docs");
      const third = yield* chat.steered;
      assert.equal(third.runId, wake.turn.runId);
      yield* chat.report(third, "completed");
      const now = yield* chat.until(delivered("docs"));
      assert.equal(deliveries(now).review, "delivered");
      yield* chat.end(wake);
      yield* chat.waitsForNothing;
    }).pipe(Effect.provide(layer));
  }),
);

it.live.each(["agent", "person"] as const)(
  "asks a task's question again when the turn was stopped before it was read (%s)",
  (by) =>
    Effect.gen(function* () {
      const { layer, open } = yield* leadChat();
      yield* Effect.gen(function* () {
        const chat = yield* open;
        const first = yield* chat.ask("Build it");
        yield* chat.askLead("Which branch?");
        const steer = yield* chat.steered;
        assert.deepEqual(rowsOf(yield* chat.read), ["pending"]);
        yield* chat.stop(by, first);
        yield* chat.report(steer, "cancelled");
        yield* chat.end(first, "interrupted");
        if (by === "person") {
          const held = yield* chat.until((now) => now.runs.some((run) => run.queueHeld === true));
          assert.equal(held.runs.at(-1)?.userMessageId, steer.message.messageId);
          yield* chat.end(yield* chat.ask("Go on"));
        }
        const again = yield* chat.next;
        assert.equal(again.turn.message.text, "Which branch?");
        const now = yield* chat.running(again);
        assert.deepEqual(rowsOf(now), ["completed"]);
        yield* chat.end(again);
        yield* chat.waitsForNothing;
      }).pipe(Effect.provide(layer));
    }),
);

it.effect.each([
  { provider: "claudeAgent", source: "notice" },
  { provider: "claudeAgent", source: "child" },
  { provider: "codex", source: "notice" },
  { provider: "codex", source: "child" },
] as const)(
  "$provider keeps an unread task question behind the person across a scheduled turn ($source)",
  ({ provider, source }) =>
    Effect.gen(function* () {
      const { layer, open } = yield* leadChat({
        provider,
        confirmsRead: true,
        withChild: source === "child",
      });
      yield* Effect.gen(function* () {
        const chat = yield* open;
        const active = yield* chat.ask("Build it");
        const child = source === "child" ? yield* chat.askFromChild(active) : undefined;
        if (!child) yield* chat.askLead("Which branch?");
        const question = yield* chat.steered;
        yield* chat.askLead("Finished", "completed");
        const completion = yield* chat.steered;
        yield* chat.stop("person", active);
        yield* chat.report(question, "cancelled");
        yield* chat.report(completion, "cancelled");
        yield* chat.end(active, "interrupted");
        if (child) {
          // Keep the child pending before the Stop repair timeout on the test clock.
          yield* Queue.take(chat.stops);
          const state = yield* chat.orchestrator.getThreadProjection(child.turn.threadId);
          assert.equal(state.runtimeRequests[0]?.status, "pending");
        }
        yield* chat.until((now) => now.runs.filter((run) => run.queueHeld).length === 2);
        yield* chat.orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("peer"),
          threadId,
          messageId: MessageId.make("peer"),
          text: "Peer update",
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          deliveryIntent: "auto",
          createdBy: "agent",
          creationSource: "mcp",
          senderThreadId: ThreadId.make("sender"),
        });
        yield* chat.orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("scheduled"),
          threadId,
          messageId: MessageId.make("scheduled"),
          text: "Daily",
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          scheduledTaskId: ScheduledTaskId.make("daily"),
          createdBy: "user",
          creationSource: "web",
        });
        const scheduled = yield* chat.next;
        assert.equal(scheduled.turn.message.text, "Daily");
        yield* chat.running(scheduled);
        yield* chat.end(scheduled);
        // The completion starting proves the scheduled turn has processed the held queue.
        const notice = yield* chat.next;
        assert.equal(notice.turn.message.messageId, completion.message.messageId);
        const state = yield* chat.running(notice);
        assert.deepEqual(
          state.runs.filter((run) => run.queueHeld).map((run) => run.userMessageId),
          [question.message.messageId, "peer"],
        );
        yield* chat.end(notice);
        yield* chat.askLead("A new question?");
        const fresh = yield* chat.next;
        assert.equal(fresh.turn.message.text, "A new question?");
        yield* chat.end(fresh);
        yield* chat.end(yield* chat.ask("Go on"));
        const again = yield* chat.next;
        assert.equal(again.turn.message.messageId, question.message.messageId);
        yield* chat.end(again);
        const peer = yield* chat.next;
        assert.equal(peer.turn.message.text, "Peer update");
        yield* chat.end(peer);
        yield* chat.waitsForNothing;
      }).pipe(Effect.provide(layer));
    }),
);

it.live("starts one turn when the running one ends while a result is being handed over", () =>
  Effect.gen(function* () {
    const refused = yield* Deferred.make<void>();
    const { layer, open } = yield* leadChat({
      onSteer: ({ providerThread, providerTurnId }) =>
        Deferred.await(refused).pipe(
          Effect.andThen(
            Effect.fail(
              new ProviderAdapter.ProviderAdapterSteerRunError({
                driver: providerThread.driver,
                providerThreadId: providerThread.id,
                providerTurnId,
                cause: "The turn ended before the steer was sent.",
              }),
            ),
          ),
        ),
    });
    yield* Effect.gen(function* () {
      const chat = yield* open;
      const first = yield* chat.ask("Build it");
      yield* chat.handOver(first, "review");
      yield* chat.finish("review");
      const steer = yield* chat.steered;
      yield* chat.finishTurn(first, "completed");
      yield* chat.until((now) => now.runs[0]?.status === "waiting");
      yield* Deferred.succeed(refused, undefined);
      const own = yield* chat.next;
      assert.equal(own.turn.message.messageId, steer.message.messageId);
      yield* chat.until(delivered("review"));
      yield* chat.end(own);
      assert.lengthOf((yield* chat.read).runs, 2);
      yield* chat.waitsForNothing;
    }).pipe(Effect.provide(layer));
  }),
);

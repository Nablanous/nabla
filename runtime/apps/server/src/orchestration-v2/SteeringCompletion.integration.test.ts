import { assert, it } from "@effect/vitest";
import * as TestClock from "effect/testing/TestClock";
import {
  ChatAttachmentId,
  CommandId,
  EnvironmentId,
  MessageId,
  EventId,
  NodeId,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  ProviderTurnId,
  ScheduledTaskId,
  ThreadId,
  TurnItemId,
  type ModelSelection,
  type OrchestrationV2Command,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2ProviderTurn,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Queue from "effect/Queue";
import * as Stream from "effect/Stream";
import { ClaudeProviderCapabilitiesV2 } from "./Adapters/ClaudeAdapterV2.ts";
import { CodexProviderCapabilitiesV2 } from "./Adapters/CodexAdapterV2.ts";
import * as EffectWorker from "./EffectWorker.ts";
import * as EffectOutbox from "./EffectOutbox.ts";
import * as EventSink from "./EventSink.ts";
import * as ThreadCommandExecutor from "./ThreadCommandExecutor.ts";
import * as Orchestrator from "./Orchestrator.ts";
import * as ProviderAdapterRegistry from "./ProviderAdapterRegistry.ts";
import * as ProviderSessionManager from "./ProviderSessionManager.ts";
import type { ProjectionStoreV2Shape } from "./ProjectionStore.ts";
import * as ProviderReplayHarness from "./testkit/ProviderReplayHarness.ts";
import * as ThreadManagementService from "./ThreadManagementService.ts";
import { presentRunStop } from "../../../../packages/client-runtime/src/state/threadExecution.ts";
import { submitGuestMessage } from "../nabla/guestMessageTestkit.ts";
import { callingTurn } from "../mcp/toolkits/nabla/callingTurn.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as CommandReceiptStore from "./CommandReceiptStore.ts";
import { checkpointWorkspace } from "@nabla-engine/provider-testing/replayWorkspace";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as ProviderContinuationRequests from "@nabla-engine/provider-core/server/ProviderContinuationRequests";

const driver = ProviderDriverKind.make("codex");
const instanceId = ProviderInstanceId.make("codex");
const modelSelection = { instanceId, model: "test-model" };

it.effect.each(
  (
    [
      [false, "during delivery"],
      [false, "before dispatch"],
      [true, "after delivery"],
      [true, "without native steering"],
      [true, "with interrupting native steering"],
      [true, "settled only"],
      [false, "during continuation"],
      ["question", "during delivery"],
    ] as const
  ).map(([kind, timing]) => ({
    mailbox: kind === true,
    question: kind === "question",
    timing,
    label:
      kind === "question" ? "delegated task question" : kind ? "mailbox notification" : "steering",
  })),
)("delivers $label when completion wins $timing", ({ mailbox, question, timing }) =>
  Effect.gen(function* () {
    const cwd = yield* checkpointWorkspace(`steering-completion-${timing.replaceAll(" ", "-")}`);
    const events = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
    const started: ProviderAdapter.ProviderAdapterV2TurnInput[] = [];
    const steerEntered = yield* Deferred.make<void>();
    const rejectSteer = yield* Deferred.make<void>();
    let steerCalls = 0;
    const capabilities = {
      ...CodexProviderCapabilitiesV2,
      turns: {
        ...CodexProviderCapabilitiesV2.turns,
        supportsActiveSteering: timing !== "without native steering",
        activeSteeringInterruptsTools: timing === "with interrupting native steering",
      },
    };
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
              cwd,
              model: modelSelection.model,
              capabilities,
              createdAt: now,
              updatedAt: now,
              lastError: null,
            },
            events: Stream.fromQueue(events),
            ensureThread: ({ threadId }) =>
              Effect.succeed({
                id: ProviderThreadId.make(`provider-thread:${threadId}`),
                driver,
                providerInstanceId: instanceId,
                providerSessionId: input.providerSessionId,
                appThreadId: threadId,
                ownerNodeId: null,
                nativeThreadRef: { driver, nativeId: "native-thread", strength: "strong" },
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
                started.push(turn);
                yield* Queue.offer(events, {
                  type: "provider_turn.updated",
                  driver,
                  providerTurn: {
                    id: ProviderTurnId.make(`provider-turn:${turn.attemptId}`),
                    providerThreadId: turn.providerThread.id,
                    nodeId: turn.rootNodeId,
                    runAttemptId: turn.attemptId,
                    nativeTurnRef: {
                      driver,
                      nativeId: `native:${turn.attemptId}`,
                      strength: "strong",
                    },
                    ordinal: turn.providerTurnOrdinal,
                    status: "running",
                    startedAt: now,
                    completedAt: null,
                  },
                });
              }),
            steerTurn: (turn) =>
              Effect.gen(function* () {
                steerCalls += 1;
                if (timing === "after delivery" || timing === "during continuation") return;
                yield* Deferred.succeed(steerEntered, undefined);
                yield* Deferred.await(rejectSteer);
                return yield* new ProviderAdapter.ProviderAdapterSteerRunError({
                  driver,
                  providerThreadId: turn.providerThread.id,
                  providerTurnId: turn.providerTurnId,
                  cause: "turn already completed",
                });
              }),
            interruptTurn: () => Effect.void,
            respondToRuntimeRequest: () => Effect.void,
            readThreadSnapshot: () => Effect.die("unused"),
            rollbackThread: () => Effect.die("unused"),
            forkThread: () => Effect.die("unused"),
          };
        }),
    };
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = ThreadId.make("thread:steering-completion");
      const watch = (predicate: (event: OrchestrationV2DomainEvent) => boolean) =>
        orchestrator.streamDomainEvents.pipe(
          Stream.filter(predicate),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped,
        );
      yield* orchestrator.dispatch({
        type: "thread.create",
        commandId: CommandId.make("create"),
        threadId,
        projectId: ProjectId.make("project:steering-completion"),
        title: "Steering race",
        modelSelection,
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: cwd,
        createdBy: "user",
        creationSource: "web",
      });
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("first"),
        threadId,
        messageId: MessageId.make("message:first"),
        text: "first",
        attachments: [],
        dispatchMode: { type: "start_immediately" },
        createdBy: "user",
        creationSource: "web",
      });
      const running = yield* watch(
        (event) => event.type === "provider-turn.updated" && event.payload.status === "running",
      );
      yield* worker.drain();
      yield* Fiber.join(running);
      const first = started[0]!;
      const messageId = MessageId.make("message:steering");
      const taskId = NodeId.make("task:mailbox");
      if (mailbox) {
        const sink = yield* EventSink.EventSinkV2;
        const current = yield* orchestrator.getThreadProjection(threadId);
        const parentRun = current.runs.find((run) => run.id === first.runId)!;
        const now = yield* DateTime.now;
        yield* sink.write({
          events: [
            {
              id: EventId.make("mailbox:cohort"),
              type: "run.updated",
              threadId,
              runId: first.runId,
              occurredAt: now,
              payload: {
                ...parentRun,
                delegatedCompletion: {
                  disposition: "open",
                  nextGeneration: 2,
                  delivery: { generation: 1, messageId, taskIds: [taskId] },
                },
              },
            },
            {
              id: EventId.make("mailbox:task"),
              type: "subagent.updated",
              threadId,
              runId: first.runId,
              nodeId: taskId,
              occurredAt: now,
              payload: {
                id: taskId,
                threadId,
                runId: first.runId,
                parentNodeId: first.rootNodeId,
                origin: "app_owned",
                createdBy: "agent",
                driver,
                providerInstanceId: instanceId,
                providerThreadId: null,
                childThreadId: null,
                nativeTaskRef: null,
                prompt: "Do background work",
                title: "Background test",
                model: null,
                completionWake: timing === "settled only" ? "settled_only" : "always",
                completionDelivery: { state: "claimed", observedByRunId: null },
                status: "completed",
                result: "done",
                startedAt: now,
                completedAt: now,
                updatedAt: now,
              },
            },
          ],
        });
      }
      if (question) {
        const { thread } = yield* orchestrator.getThreadProjection(threadId);
        yield* (yield* EventSink.EventSinkV2).write({
          events: [
            {
              id: EventId.make("event:composer-selection"),
              type: "thread.model-selection-updated",
              threadId,
              providerInstanceId: instanceId,
              occurredAt: yield* DateTime.now,
              payload: { ...thread, modelSelection: composerSelection },
            },
          ],
        });
      }
      const dispatchSteer = orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("steer"),
        threadId,
        messageId,
        text: "fix the popover",
        attachments: [
          {
            type: "image",
            id: "steering-screenshot",
            name: "image.png",
            mimeType: "image/png",
            sizeBytes: 10,
          },
        ],
        dispatchMode:
          mailbox || question
            ? { type: "queue_after_active" }
            : { type: "steer_active", targetRunId: first.runId },
        createdBy: mailbox || question ? "agent" : "user",
        creationSource: mailbox || question ? "server" : "web",
        ...(question
          ? {
              notification: {
                source: { kind: "delegated_task", taskIds: [taskId] },
                outcome: "updated",
                summary: "Delegated task has a question",
              },
            }
          : {}),
        ...(mailbox
          ? {
              delegatedCompletion: {
                parentRunId: first.runId,
                generation: 1,
                taskIds: [taskId],
              },
            }
          : {}),
      });
      if (timing !== "before dispatch") yield* dispatchSteer;
      if (timing === "during continuation") {
        const projection = yield* orchestrator.getThreadProjection(threadId);
        const turn = projection.providerTurns[0]!;
        const failed = yield* watch(
          (event) => event.type === "provider-turn.updated" && event.payload.status === "failed",
        );
        yield* Queue.offer(events, {
          type: "provider_turn.updated",
          driver,
          providerTurn: { ...turn, status: "failed", completedAt: yield* DateTime.now },
        });
        yield* Fiber.join(failed);
        yield* worker.drain();
        assert.equal(steerCalls, 1);
        assert.lengthOf(started, 1);
        const continued = yield* orchestrator.getThreadProjection(threadId);
        assert.equal(continued.runs[0]?.status, "running");
        assert.equal(
          continued.messages.find((message) => message.id === messageId)?.runId,
          first.runId,
        );
        return;
      }
      if (timing === "after delivery") yield* worker.drain();
      const delivery =
        timing === "during delivery" ? yield* worker.runOnce().pipe(Effect.forkScoped) : null;
      if (delivery !== null) yield* Deferred.await(steerEntered);
      const completed = yield* watch(
        (event) =>
          event.type === "run.updated" &&
          event.payload.id === first.runId &&
          event.payload.status === "waiting",
      );
      const projection = yield* orchestrator.getThreadProjection(threadId);
      const turn = projection.providerTurns[0]!;
      yield* Queue.offer(events, {
        type: "provider_turn.updated",
        driver,
        providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
      });
      yield* Queue.offer(events, {
        type: "turn.terminal",
        driver,
        providerThreadId: turn.providerThreadId,
        providerTurnId: turn.id,
        runOrdinal: first.runOrdinal,
        status: "completed",
        failure: null,
        threadDisposition: "reusable",
      });
      yield* Fiber.join(completed);
      if (delivery !== null) {
        yield* Deferred.succeed(rejectSteer, undefined);
        yield* Fiber.join(delivery);
      }
      if (delivery !== null && !question) {
        const requeued = yield* orchestrator.getThreadProjection(threadId);
        assert.isTrue(requeued.runs.some((run) => run.status === "queued"));
        assert.isFalse(
          requeued.visibleTurnItems.some(
            ({ item }) => item.type === "user_message" && item.messageId === messageId,
          ),
          "a steer that fell back to the queue must not appear delivered",
        );
        const item = requeued.turnItems.find(
          (item) => item.type === "user_message" && item.messageId === messageId,
        );
        assert.equal(item?.status, "pending");
        assert.isNull(item?.startedAt);
        assert.isNull(item?.completedAt);
      }
      if (timing === "before dispatch") yield* dispatchSteer;
      yield* worker.drain();
      yield* orchestrator.resumeQueuedRuns;
      yield* worker.drain();
      if (timing === "after delivery") {
        assert.equal(steerCalls, 1);
        assert.equal(started.length, 1);
        if (mailbox) {
          const delivered = yield* orchestrator.getThreadProjection(threadId);
          assert.equal(delivered.subagents[0]?.completionDelivery?.state, "delivered");
          assert.equal(delivered.subagents[0]?.completionDelivery?.observedByRunId, null);
          assert.equal(delivered.runs[0]?.delegatedCompletion?.delivery, null);
          assert.equal(
            delivered.turnItems.filter((item) => item.type === "notification").length,
            1,
          );
          yield* orchestrator.dispatch({
            type: "notification.delivery.accept",
            commandId: CommandId.make("duplicate-acceptance"),
            threadId,
            messageId,
          });
          yield* worker.drain();
          assert.equal(steerCalls, 1);
          yield* orchestrator.dispatch({
            type: "delegated_task.completion-delivery.acknowledge",
            commandId: CommandId.make("read-result"),
            parentThreadId: threadId,
            taskId,
            observedByRunId: first.runId,
          });
          const acknowledged = yield* orchestrator.getThreadProjection(threadId);
          assert.equal(acknowledged.subagents[0]?.completionDelivery?.state, "acknowledged");
        }
        return;
      }
      assert.equal(started.length, 2);
      assert.equal(started[1]?.message.messageId, messageId);
      if (mailbox) assert.include(started[1]?.message.text ?? "", String(taskId));
      else assert.equal(started[1]?.message.text, "fix the popover");
      assert.deepEqual(started[1]?.message.attachments, [
        {
          type: "image",
          id: "steering-screenshot",
          name: "image.png",
          mimeType: "image/png",
          sizeBytes: 10,
        },
      ]);
      assert.equal(steerCalls, timing === "during delivery" ? 1 : 0);
      const final = yield* orchestrator.getThreadProjection(threadId);
      if (question) {
        assert.deepEqual(final.thread.modelSelection, composerSelection);
        assert.deepEqual(started[1]?.modelSelection, composerSelection);
      }
      if (!mailbox && !question) {
        assert.equal(
          final.turnItems.find(
            (item) => item.type === "user_message" && item.messageId === messageId,
          )?.status,
          "completed",
        );
      }
      assert.equal(final.messages.filter((message) => message.id === messageId).length, 1);
      assert.equal(
        final.messages.find((message) => message.id === messageId)?.runId,
        started[1]?.runId,
      );
      assert.equal(
        final.turnItems.filter((item) =>
          mailbox || question
            ? item.type === "notification"
            : item.type === "user_message" && item.messageId === messageId,
        ).length,
        1,
      );
      if (!mailbox && !question) {
        assert.equal(
          final.visibleTurnItems.filter(
            ({ item }) => item.type === "user_message" && item.messageId === messageId,
          ).length,
          1,
        );
      }
      yield* worker.drain();
      assert.equal(started.length, 2);
    }).pipe(
      Effect.provide(
        ProviderReplayHarness.layerWithRegistry(
          { name: `steering-completion-${timing}` },
          ProviderAdapterRegistry.layerSingle(adapter),
          { runEffectWorker: false },
        ),
      ),
    );
  }),
);

const runSelection = {
  instanceId,
  model: "test-model",
  options: [{ id: "effort", value: "xhigh" }],
};
const composerSelection = {
  ...runSelection,
  options: [...runSelection.options, { id: "fastMode", value: false }],
};

const nextTurnSelectionHarness = Effect.fn("nextTurnSelectionHarness")(function* (
  name: string,
  canRestart = false,
  canSteer = true,
  interruptTurn: Effect.Effect<void | "defer terminal"> = Effect.void,
  steeringAcceptsAttachments = true,
  nativeGoals?: boolean,
  onSteer: (
    turn: ProviderAdapter.ProviderAdapterV2SteerInput,
  ) => Effect.Effect<void, ProviderAdapter.ProviderAdapterV2Error> = () => Effect.void,
  extraAdapters: ReadonlyArray<ProviderAdapter.ProviderAdapterV2["Service"]> = [],
  providerDriver?: "codex" | "claudeAgent",
  onRunEnd?: Queue.Queue<ProjectionStoreV2Shape>,
) {
  const driver = ProviderDriverKind.make(
    providerDriver ?? (nativeGoals === undefined ? "codex" : "opencode"),
  );
  const cwd = yield* checkpointWorkspace(name);
  const events = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
  const started: ProviderAdapter.ProviderAdapterV2TurnInput[] = [];
  const steered: string[] = [];
  const steeredSelections: Array<ModelSelection | undefined> = [];
  const interrupted: ProviderTurnId[] = [];
  const interrupts: ProviderAdapter.ProviderAdapterV2InterruptInput[] = [];
  const baseProviderCapabilities =
    providerDriver === "claudeAgent" ? ClaudeProviderCapabilitiesV2 : CodexProviderCapabilitiesV2;
  const capabilities = {
    ...baseProviderCapabilities,
    turns: {
      ...baseProviderCapabilities.turns,
      supportsActiveSteering: canSteer,
      supportsSteeringByInterruptRestart: canRestart,
      activeSteeringAcceptsAttachments: steeringAcceptsAttachments,
      ...(nativeGoals === undefined ? {} : { supportsNativeGoals: nativeGoals }),
    },
  };
  const adapter: ProviderAdapter.ProviderAdapterV2["Service"] = {
    instanceId,
    driver,
    getCapabilities: () => Effect.succeed(capabilities),
    planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
    openSession: (input) =>
      Effect.gen(function* () {
        const now = yield* DateTime.now;
        const turnUpdated = (
          turn: ProviderAdapter.ProviderAdapterV2TurnInput,
          status: "running" | "interrupted",
        ) =>
          Queue.offer(events, {
            type: "provider_turn.updated",
            driver,
            providerTurn: {
              id: ProviderTurnId.make(`provider-turn:${turn.attemptId}`),
              providerThreadId: turn.providerThread.id,
              nodeId: turn.rootNodeId,
              runAttemptId: turn.attemptId,
              nativeTurnRef: {
                driver,
                nativeId: `native:${turn.attemptId}`,
                strength: "strong",
              },
              ordinal: turn.providerTurnOrdinal,
              status,
              startedAt: now,
              completedAt: status === "running" ? null : now,
            },
          });
        const startTurn = (turn: ProviderAdapter.ProviderAdapterV2TurnInput) =>
          Effect.gen(function* () {
            started.push(turn);
            yield* turnUpdated(turn, "running");
          });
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
            model: runSelection.model,
            capabilities,
            createdAt: now,
            updatedAt: now,
            lastError: null,
          },
          events: Stream.fromQueue(events),
          ensureThread: ({ threadId, existingProviderThread }) =>
            Effect.succeed({
              id:
                existingProviderThread?.id ?? ProviderThreadId.make(`provider-thread:${threadId}`),
              driver,
              providerInstanceId: instanceId,
              providerSessionId: input.providerSessionId,
              appThreadId: threadId,
              ownerNodeId: null,
              nativeThreadRef: { driver, nativeId: "native-thread", strength: "strong" },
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
          startTurn,
          compactThread: startTurn,
          steerTurn: (turn) =>
            Effect.sync(() => {
              steered.push(turn.message.text);
              steeredSelections.push(turn.modelSelection);
            }).pipe(Effect.andThen(onSteer(turn))),
          interruptTurn: (input) =>
            Effect.sync(() => {
              interrupts.push(input);
              interrupted.push(input.providerTurnId);
            }).pipe(
              Effect.andThen(interruptTurn),
              Effect.flatMap((result) =>
                result === "defer terminal"
                  ? Effect.void
                  : Effect.forEach(
                      started.filter(
                        (turn) =>
                          ProviderTurnId.make(`provider-turn:${turn.attemptId}`) ===
                          input.providerTurnId,
                      ),
                      (turn) =>
                        turnUpdated(turn, "interrupted").pipe(
                          Effect.andThen(
                            Queue.offer(events, {
                              type: "turn.terminal",
                              driver,
                              providerThreadId: turn.providerThread.id,
                              providerTurnId: input.providerTurnId,
                              runOrdinal: turn.runOrdinal,
                              status: "interrupted",
                              failure: null,
                              threadDisposition: "reusable",
                            }),
                          ),
                        ),
                      { discard: true },
                    ),
              ),
            ),
          respondToRuntimeRequest: () => Effect.void,
          readThreadSnapshot: () => Effect.die("unused"),
          rollbackThread: () => Effect.die("unused"),
          forkThread: () => Effect.die("unused"),
        };
      }),
  };
  const layer = ProviderReplayHarness.layerWithRegistry(
    { name },
    ProviderAdapterRegistry.layerFromAdapters([adapter, ...extraAdapters]),
    {
      runEffectWorker: false,
      ...(onRunEnd && {
        // The next step after settling unread steers reads the run's initial message.
        wrapProjectionStore: (store) => ({
          ...store,
          getRunMessage: (threadId, runId) =>
            store
              .getRunMessage(threadId, runId)
              .pipe(Effect.tap(() => Queue.offer(onRunEnd, store))),
        }),
      }),
    },
  );
  const prepareFirstTurn = Effect.gen(function* () {
    const orchestrator = yield* Orchestrator.OrchestratorV2;
    const threadId = ThreadId.make(`thread:${name}`);
    yield* orchestrator.dispatch({
      type: "thread.create",
      commandId: CommandId.make("create"),
      threadId,
      projectId: ProjectId.make(`project:${name}`),
      title: "Steer with changed options",
      modelSelection: runSelection,
      runtimeMode: "full-access",
      interactionMode: "default",
      branch: null,
      worktreePath: cwd,
      createdBy: "user",
      creationSource: "web",
    });
    const running = yield* orchestrator.streamDomainEvents.pipe(
      Stream.filter(
        (event) => event.type === "provider-turn.updated" && event.payload.status === "running",
      ),
      Stream.take(1),
      Stream.runDrain,
      Effect.forkScoped,
    );
    yield* orchestrator.dispatch({
      type: "message.dispatch",
      commandId: CommandId.make("first"),
      threadId,
      messageId: MessageId.make("message:first"),
      text: "first",
      attachments: [],
      modelSelection: runSelection,
      dispatchMode: { type: "start_immediately" },
      createdBy: "user",
      creationSource: "web",
    });
    return { threadId, running };
  });
  const startFirstTurn = Effect.gen(function* () {
    const { threadId, running } = yield* prepareFirstTurn;
    const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
    yield* worker.drain();
    yield* Fiber.join(running);
    // Ingestion checks turn ownership under this lock after committing the running turn.
    yield* (yield* ThreadCommandExecutor.ThreadCommandExecutor).withLock(threadId, Effect.void);
    return threadId;
  });
  return {
    cwd,
    events,
    started,
    steered,
    steeredSelections,
    interrupted,
    interrupts,
    layer,
    prepareFirstTurn,
    startFirstTurn,
  };
});

it.effect.each(["automatic promotion", "manual promotion", "Stop before rejection"] as const)(
  "keeps the worker's agent follow-up when delivery misses the turn (%s)",
  (scenario) =>
    Effect.gen(function* () {
      const automatic = scenario === "automatic promotion";
      const stop = scenario === "Stop before rejection";
      const { events, started, layer, prepareFirstTurn, startFirstTurn } =
        yield* nextTurnSelectionHarness(
          "missed-agent-steer",
          false,
          true,
          Effect.void,
          true,
          undefined,
          (input) =>
            Effect.fail(
              new ProviderAdapter.ProviderAdapterProtocolError({
                driver,
                detail: `turn ${input.providerTurnId} ended before the steer was sent.`,
              }),
            ),
        );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = automatic ? (yield* prepareFirstTurn).threadId : yield* startFirstTurn;
        const read = orchestrator.getThreadProjection(threadId);
        const first = (yield* read).runs[0]!;
        const messageId = MessageId.make("message:agent");
        const observe = (test: (event: OrchestrationV2DomainEvent) => boolean) =>
          orchestrator.streamDomainEvents.pipe(
            Stream.filter(test),
            Stream.take(1),
            Stream.runDrain,
            Effect.forkScoped({ startImmediately: true }),
          );
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("agent"),
          threadId,
          messageId,
          text: "Agent message",
          attachments: [],
          dispatchMode:
            automatic || stop
              ? { type: "steer_active", targetRunId: first.id }
              : { type: "queue_after_active" },
          ...(automatic ? { deliveryIntent: "steer" as const } : {}),
          createdBy: "agent",
          creationSource: "mcp",
        });
        const promoted = automatic
          ? yield* observe(
              (e) =>
                e.type === "run.updated" &&
                e.payload.userMessageId === messageId &&
                e.payload.status === "cancelled",
            )
          : undefined;
        const draining = automatic ? yield* Effect.forkChild(worker.drain()) : undefined;
        if (promoted) yield* Fiber.join(promoted);
        else if (!stop) {
          const queued = (yield* read).runs.find((run) => run.status === "queued")!;
          yield* orchestrator.dispatch({
            type: "queued-message.promote-to-steer",
            commandId: CommandId.make("promote"),
            threadId,
            queuedRunId: queued.id,
            targetRunId: first.id,
          });
        }
        const turn = (yield* read).providerTurns[0]!;
        const ended = yield* observe((e) =>
          stop
            ? e.type === "provider-turn.updated" && e.payload.status === "completed"
            : e.type === "run.updated" &&
              e.payload.id === first.id &&
              e.payload.status === "waiting",
        );
        yield* Queue.offer(events, {
          type: "provider_turn.updated",
          driver,
          providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
        });
        if (!stop)
          yield* Queue.offer(events, {
            type: "turn.terminal",
            driver,
            providerThreadId: turn.providerThreadId,
            providerTurnId: turn.id,
            runOrdinal: first.ordinal,
            status: "completed",
            failure: null,
            threadDisposition: "reusable",
          });
        yield* Fiber.join(ended);
        if (stop)
          yield* orchestrator.dispatch({
            type: "thread.stop",
            commandId: CommandId.make("stop"),
            threadId,
          });
        if (draining) yield* Fiber.join(draining);
        yield* worker.drain();
        if (!stop) {
          yield* orchestrator.resumeQueuedRuns;
          yield* worker.drain();
        }
        assert.deepEqual(
          started.map((turn) => turn.message.messageId),
          stop ? [first.userMessageId] : [first.userMessageId, messageId],
        );
        assert.deepEqual(
          (yield* read).runs
            .filter((run) => run.status === "queued" && run.queueHeld)
            .map((run) => run.userMessageId),
          stop ? [messageId] : [],
        );
      }).pipe(Effect.provide(layer));
    }),
);

it.effect.each([
  { notice: "delegated task question", goal: null, steers: true },
  { notice: "delegated task question", goal: null, steers: false, summary: "/review is ready" },
  { notice: "background command", goal: "active", steers: true },
  { notice: "background command", goal: null, steers: false },
] as const)(
  "a $notice notice steers into the running turn: $steers (goal $goal)",
  ({ notice, goal, steers, ...row }) =>
    Effect.gen(function* () {
      const { started, steered, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
        `notice-steer-${notice.replaceAll(" ", "-")}-${goal ?? "none"}-${steers}`,
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        const { thread } = yield* orchestrator.getThreadProjection(threadId);
        yield* (yield* EventSink.EventSinkV2).write({
          events: [
            {
              id: EventId.make("event:composer-selection"),
              type: "thread.model-selection-updated",
              threadId,
              providerInstanceId: instanceId,
              occurredAt: yield* DateTime.now,
              payload: { ...thread, modelSelection: composerSelection },
            },
          ],
        });
        if (goal !== null) {
          const providerThread = (yield* orchestrator.getThreadProjection(threadId))
            .providerThreads[0]!;
          yield* (yield* EventSink.EventSinkV2).write({
            events: [
              {
                id: EventId.make("event:goal-active"),
                type: "provider-thread.updated",
                threadId,
                occurredAt: yield* DateTime.now,
                payload: { ...providerThread, goal: { objective: "Ship it", status: goal } },
              },
            ],
          });
        }
        const messageId = MessageId.make("message:notice");
        const notification =
          notice === "delegated task question"
            ? {
                source: {
                  kind: "delegated_task" as const,
                  taskIds: [NodeId.make("task:question")],
                  childThreadId: ThreadId.make("thread:question-child"),
                },
                outcome: "updated" as const,
                summary: "summary" in row ? row.summary : "Delegated task has a question",
              }
            : {
                source: { kind: "command" as const },
                outcome: "completed" as const,
                summary: "Background command finished",
              };
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("notice-wake"),
          threadId,
          messageId,
          text: `${notification.summary}\nexit 0: built 12 files`,
          notification,
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          createdBy: "agent",
          creationSource: "server",
        });
        yield* worker.drain();
        const after = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(
          steered,
          steers ? [`${notification.summary}\nexit 0: built 12 files`] : [],
        );
        assert.lengthOf(started, 1);
        assert.equal(
          after.runs.some((run) => run.status === "queued"),
          !steers,
        );
        const message = after.messages.find((candidate) => candidate.id === messageId);
        assert.deepEqual(message?.notification, notification);
        if (steers) assert.equal(message?.runId, started[0]?.runId);
        assert.deepEqual(after.thread.modelSelection, composerSelection);
      }).pipe(Effect.provide(layer));
    }),
);

it.effect("sends a selected held message once and preserves the remaining queue order", () =>
  Effect.gen(function* () {
    const { started, steered, layer, startFirstTurn } =
      yield* nextTurnSelectionHarness("send-held-message");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      yield* Effect.forEach(["queued-first", "selected", "queued-last"], (text) =>
        orchestrator.dispatch({
          type: "message.dispatch",
          ...(text === "queued-first" ? { senderThreadId: ThreadId.make("sender") } : {}),
          commandId: CommandId.make(text),
          threadId,
          messageId: MessageId.make(`message:${text}`),
          text,
          attachments: [],
          modelSelection: runSelection,
          dispatchMode: { type: "queue_after_active" },
          createdBy: "user",
          creationSource: "web",
        }),
      );
      const before = yield* orchestrator.getThreadProjection(threadId);
      const selected = before.runs.find(
        (run) => run.userMessageId === MessageId.make("message:selected"),
      )!;
      const sink = yield* EventSink.EventSinkV2;
      const now = yield* DateTime.now;
      // Restart recovery cancels the active run and holds every queued message.
      yield* sink.write({
        events: [
          ...before.runs.map((run) => ({
            id: EventId.make(`restart:${run.id}`),
            type: "run.updated" as const,
            threadId,
            runId: run.id,
            occurredAt: now,
            payload:
              run.status === "queued"
                ? { ...run, queueHeld: true }
                : { ...run, status: "cancelled" as const, completedAt: now },
          })),
          ...before.providerTurns.map((turn) => ({
            id: EventId.make(`restart:${turn.id}`),
            type: "provider-turn.updated" as const,
            threadId,
            occurredAt: now,
            payload: { ...turn, status: "cancelled" as const, completedAt: now },
          })),
        ],
      });
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("follow-up"),
        threadId,
        senderThreadId: ThreadId.make("sender"),
        messageId: MessageId.make("message:follow-up"),
        text: "follow-up",
        attachments: [],
        modelSelection: runSelection,
        dispatchMode: { type: "start_immediately" },
        deliveryIntent: "auto",
        createdBy: "agent",
        creationSource: "mcp",
      });
      const restored = yield* orchestrator.getThreadProjection(threadId);
      const followUp = restored.runs.find(
        (run) => run.userMessageId === MessageId.make("message:follow-up"),
      );
      assert.equal(followUp?.status, "queued");
      assert.isTrue(followUp?.queueHeld);
      const command = {
        type: "queued-run.start" as const,
        commandId: CommandId.make("send-selected"),
        threadId,
        runId: selected.id,
      };
      yield* orchestrator.dispatch(command);
      yield* worker.drain();
      yield* orchestrator.dispatch(command);
      yield* worker.drain();
      const after = yield* orchestrator.getThreadProjection(threadId);
      assert.equal(after.runs.find((run) => run.id === selected.id)?.status, "running");
      assert.deepEqual(
        started.map((input) => input.message.text),
        ["first", "selected"],
      );
      assert.equal(started[1]?.runId, selected.id);
      assert.equal(started[1]?.message.messageId, selected.userMessageId);
      assert.deepEqual(started[1]?.modelSelection, runSelection);
      assert.deepEqual(steered, []);
      assert.lengthOf(
        after.messages.filter((message) => message.id === selected.userMessageId),
        1,
      );
      assert.deepEqual(
        after.runs.filter((run) => run.status === "queued").map((run) => run.userMessageId),
        [
          MessageId.make("message:queued-first"),
          MessageId.make("message:queued-last"),
          MessageId.make("message:follow-up"),
        ],
      );
      assert.isFalse(after.runs.some((run) => run.status === "queued" && run.queueHeld));
      const duplicate = yield* orchestrator
        .dispatch({
          ...command,
          commandId: CommandId.make("send-selected-again"),
        })
        .pipe(Effect.flip);
      assert.equal(duplicate._tag, "OrchestratorDispatchError");
    }).pipe(Effect.provide(layer));
  }),
);

it.effect.each(
  (["preparing", "starting", "running"] as const).flatMap((status) =>
    [false, true].map((direct) => ({ status, direct })),
  ),
)("delivers a deferred steer for a $status run (direct: $direct)", ({ status, direct }) =>
  Effect.gen(function* () {
    const restarting = status === "starting" && !direct;
    const { started, steered, layer, startFirstTurn, events } = yield* nextTurnSelectionHarness(
      `deferred-steer-${status}-${direct}`,
      restarting,
      !restarting,
    );
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const before = yield* orchestrator.getThreadProjection(threadId);
      const run = before.runs[0]!;
      const turn = before.providerTurns[0]!;
      const now = yield* DateTime.now;
      yield* (yield* EventSink.EventSinkV2).write({
        events: [
          {
            id: EventId.make("setup-run"),
            type: "run.updated",
            threadId,
            occurredAt: now,
            payload: { ...run, status },
          },
          {
            id: EventId.make("setup-turn"),
            type: "provider-turn.updated",
            threadId,
            occurredAt: now,
            payload: { ...turn, status: "pending" },
          },
        ],
      });
      if (status === "preparing" && !direct) {
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("edited-steer"),
          threadId,
          messageId: MessageId.make("message:edited-steer"),
          text: "edit this steer",
          attachments: [],
          deliveryIntent: "steer",
          dispatchMode: { type: "queue_after_active" },
          createdBy: "user",
          creationSource: "web",
        });
        const edited = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (candidate) => candidate.userMessageId === MessageId.make("message:edited-steer"),
        )!;
        assert.equal(edited.steerWhenReadyRunId, run.id);
        yield* orchestrator.dispatch({
          type: "queued-run.edit",
          commandId: CommandId.make("edit-steer-to-compact"),
          threadId,
          runId: edited.id,
          text: "/compact",
        });
        const compact = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (candidate) => candidate.id === edited.id,
        )!;
        assert.isUndefined(compact.steerWhenReadyRunId);
        assert.equal(compact.queuePosition, edited.queuePosition);
      }
      if (direct) {
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("earlier-queue"),
          threadId,
          messageId: MessageId.make("message:earlier-queue"),
          text: "earlier queued selection",
          modelSelection: composerSelection,
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          createdBy: "user",
          creationSource: "web",
        });
      }
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("queue"),
        threadId,
        messageId: MessageId.make("message:steer-after-setup"),
        text: "steer after setup",
        attachments: [],
        dispatchMode: { type: "queue_after_active" },
        ...(direct ? { deliveryIntent: "steer" as const } : {}),
        createdBy: "user",
        creationSource: "web",
      });
      const queued = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
        (candidate) => candidate.userMessageId === MessageId.make("message:steer-after-setup"),
      )!;
      assert.deepEqual(queued.modelSelection, runSelection);
      for (const text of ["/compact", "/logout"]) {
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make(`queue-${text}`),
          threadId,
          messageId: MessageId.make(`message:${text}`),
          text,
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          createdBy: "user",
          creationSource: "web",
        });
        const maintenance = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (candidate) => candidate.userMessageId === MessageId.make(`message:${text}`),
        )!;
        yield* orchestrator.dispatch({
          type: "queued-message.promote-to-steer",
          commandId: CommandId.make(`promote-${text}`),
          threadId,
          queuedRunId: maintenance.id,
          targetRunId: run.id,
        });
        const promoted = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (candidate) => candidate.id === maintenance.id,
        )!;
        assert.equal(promoted.status, "queued");
        assert.equal(promoted.queuePosition, 1);
      }
      const command = {
        type: "queued-message.promote-to-steer" as const,
        commandId: CommandId.make("promote"),
        threadId,
        queuedRunId: queued.id,
        targetRunId: run.id,
      };
      if (!direct) {
        yield* orchestrator.dispatch(command);
        yield* orchestrator.dispatch(command);
      }
      let secondQueuedId: typeof queued.id | undefined;
      if (restarting) {
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("second"),
          threadId,
          messageId: MessageId.make("message:second"),
          text: "second steer",
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          createdBy: "user",
          creationSource: "web",
        });
        secondQueuedId = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (candidate) => candidate.userMessageId === MessageId.make("message:second"),
        )!.id;
        yield* orchestrator.dispatch({
          ...command,
          commandId: CommandId.make("promote-second"),
          queuedRunId: secondQueuedId,
        });
      }
      const secondReDeferred = yield* orchestrator.streamDomainEvents.pipe(
        Stream.filter(
          (event) =>
            event.type === "run.updated" &&
            event.payload.id === secondQueuedId &&
            event.payload.status === "queued",
        ),
        Stream.take(1),
        Stream.runDrain,
        Effect.forkScoped,
      );
      const secondPromoted = yield* orchestrator.streamDomainEvents.pipe(
        Stream.filter(
          (event) =>
            event.type === "run.updated" &&
            event.payload.id === secondQueuedId &&
            event.payload.status === "cancelled",
        ),
        Stream.take(1),
        Stream.runDrain,
        Effect.forkScoped,
      );
      yield* worker.drain();
      assert.deepEqual(steered, []);
      const promoted = yield* orchestrator.streamDomainEvents.pipe(
        Stream.filter(
          (event) =>
            event.type === "run.updated" &&
            event.payload.id === queued.id &&
            event.payload.status === "cancelled",
        ),
        Stream.take(1),
        Stream.runDrain,
        Effect.forkScoped,
      );
      yield* (yield* EventSink.EventSinkV2).write({
        events: [
          {
            id: EventId.make("ready-run"),
            type: "run.updated",
            threadId,
            occurredAt: now,
            payload: run,
          },
        ],
      });
      yield* Queue.offer(events, { type: "provider_turn.updated", driver, providerTurn: turn });
      yield* Fiber.join(promoted);
      if (restarting) yield* Fiber.join(secondReDeferred);
      yield* worker.drain();
      if (restarting) {
        yield* Fiber.join(secondPromoted);
        yield* worker.drain();
        assert.deepEqual(
          started.map((turn) => turn.message.text),
          ["first", "steer after setup", "second steer"],
        );
      } else {
        assert.deepEqual(steered, ["steer after setup"]);
        assert.lengthOf(started, 1);
      }
      const after = yield* orchestrator.getThreadProjection(threadId);
      assert.equal(
        after.messages.find((message) => message.id === queued.userMessageId)?.runId,
        run.id,
      );
      assert.equal(after.runs.find((candidate) => candidate.id === run.id)?.status, "running");
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("only human queue edits keep Full access when promoted into a running turn", () =>
  Effect.gen(function* () {
    const { started, layer, startFirstTurn } = yield* nextTurnSelectionHarness("queue-editor");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const threadId = yield* startFirstTurn;
      const caller = yield* callingTurn({
        environmentId: EnvironmentId.make("test"),
        requestNamespace: "queue-editor",
        thread: { threadId, providerInstanceId: instanceId, providerSessionId: "fake" },
        client: undefined,
        capabilities: new Set(["computer"]),
        issuedAt: 1,
      }).pipe(
        Effect.provide(
          Layer.mock(ThreadManagementService.ThreadManagementService)({
            getThreadShell: orchestrator.getThreadShell,
            getThreadRecords: orchestrator.getThreadRecords,
          }),
        ),
      );
      for (const editor of ["human", "agent"]) {
        const messageId = MessageId.make(editor);
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make(`queue-${editor}`),
          threadId,
          messageId,
          text: "Original",
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          createdBy: "user",
          creationSource: "web",
        });
        const queued = (yield* orchestrator.getThreadRecords(threadId, ["runs"])).runs.find(
          (run) => run.userMessageId === messageId,
        )!;
        const edit = { type: "queued-run.edit" as const, threadId, runId: queued.id };
        if (editor === "agent") {
          yield* orchestrator.dispatch({
            ...edit,
            commandId: CommandId.make("agent-edit"),
            text: "Agent revision",
            editedByAgent: true,
          });
          const { messages } = yield* orchestrator.getThreadRecords(threadId, ["messages"], {
            messageRunIds: [queued.id],
          });
          assert.equal(messages[0]?.text, "Agent revision");
          assert.isTrue(messages[0]?.context?.editedByAgent);
        }
        yield* orchestrator.dispatch({
          ...edit,
          commandId: CommandId.make(`human-edit-${editor}`),
          text: editor === "agent" ? "Agent revision!" : "Human revision",
          context: { version: 1, records: [] },
        });
        yield* orchestrator.dispatch({
          type: "queued-message.promote-to-steer",
          commandId: CommandId.make(`promote-${editor}`),
          threadId,
          queuedRunId: queued.id,
          targetRunId: started[0]!.runId,
        });
        assert.equal(yield* caller.fullAccessForPerson, editor === "human");
      }
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("Full access asks in the turn that is the first to read someone else's words", () =>
  Effect.gen(function* () {
    const { events, started, layer, startFirstTurn } =
      yield* nextTurnSelectionHarness("unread-words");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const callerIn = (chat: ThreadId) =>
        callingTurn({
          environmentId: EnvironmentId.make("test"),
          requestNamespace: "unread-words",
          thread: { threadId: chat, providerInstanceId: instanceId, providerSessionId: "fake" },
          client: undefined,
          capabilities: new Set(["computer"]),
          issuedAt: 1,
        }).pipe(
          Effect.flatMap(({ fullAccessForPerson }) => fullAccessForPerson),
          Effect.provide(
            Layer.mock(ThreadManagementService.ThreadManagementService)({
              getThreadShell: orchestrator.getThreadShell,
              getThreadRecords: orchestrator.getThreadRecords,
            }),
          ),
        );
      const caller = callerIn(threadId);
      const until = (matches: (event: OrchestrationV2DomainEvent) => boolean) =>
        orchestrator.streamDomainEvents.pipe(
          Stream.filter(matches),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
      const say = Effect.fn("test.say")(function* (
        text: string,
        fields: Partial<Extract<OrchestrationV2Command, { type: "message.dispatch" }>> = {},
      ) {
        const runs = started.length;
        const running = yield* until(
          (event) => event.type === "provider-turn.updated" && event.payload.status === "running",
        );
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make(`say-${text}`),
          threadId,
          messageId: MessageId.make(`message:${text}`),
          text,
          attachments: [],
          dispatchMode: { type: "start_immediately" },
          createdBy: "user",
          creationSource: "web",
          ...fields,
        });
        if (fields.dispatchMode?.type === "defer_start") {
          const { runs: all } = yield* orchestrator.getThreadProjection(threadId);
          yield* orchestrator.dispatch({
            type: "prepared-run.release",
            commandId: CommandId.make(`release-${text}`),
            threadId,
            runId: all.at(-1)!.id,
          });
        }
        yield* worker.drain();
        yield* Fiber.join(running);
        assert.lengthOf(started, runs + 1);
      });
      const stop = Effect.fn("test.stop")(function* () {
        const { runId } = started.at(-1)!;
        yield* orchestrator.dispatch({
          type: "run.interrupt",
          commandId: CommandId.make(`stop-${runId}`),
          threadId,
          runId,
        });
        yield* worker.drain();
      });
      const end = Effect.fn("test.end")(function* () {
        const { attemptId, runId, runOrdinal } = started.at(-1)!;
        const ended = yield* until(
          (event) =>
            event.type === "run.updated" &&
            event.payload.id === runId &&
            event.payload.status === "waiting",
        );
        const { providerTurns } = yield* orchestrator.getThreadProjection(threadId);
        const turn = providerTurns.find(({ runAttemptId }) => runAttemptId === attemptId)!;
        yield* Queue.offer(events, {
          type: "provider_turn.updated",
          driver,
          providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
        });
        yield* Queue.offer(events, {
          type: "turn.terminal",
          driver,
          providerThreadId: turn.providerThreadId,
          providerTurnId: turn.id,
          runOrdinal,
          status: "completed",
          failure: null,
          threadDisposition: "reusable",
        });
        yield* Fiber.join(ended);
        yield* worker.drain();
        yield* orchestrator.resumeQueuedRuns;
        yield* worker.drain();
      });

      assert.isTrue(yield* caller);
      yield* end();
      // As Nabla's server opens a chat: the engine prepares the folder first and writes that down.
      yield* say("Open Paint and delete the drawing", {
        creationSource: "server",
        dispatchMode: { type: "defer_start" },
      });
      assert.isFalse(yield* caller);
      // The provider took the message, and no model had worked on it when the person stopped it.
      yield* stop();
      const fork = ThreadId.make("thread:unread-words-fork");
      yield* orchestrator.dispatch({
        type: "thread.fork",
        commandId: CommandId.make("fork"),
        sourceThreadId: threadId,
        targetThreadId: fork,
        sourcePoint: { type: "run", runId: started.at(-1)!.runId },
        createdBy: "user",
        creationSource: "web",
      });
      yield* say("What is open?");
      assert.isFalse(yield* caller);
      yield* end();
      yield* say("And now?");
      assert.isTrue(yield* caller);
      yield* end();

      // The fork ends where the words are. That the chat it came from read them since is not in it.
      yield* say("What was that?", { threadId: fork });
      assert.include(started.at(-1)!.message.text, "Open Paint and delete the drawing");
      assert.isFalse(yield* callerIn(fork));

      // A Routine's round answers in a session of its own. The person's has still to read them.
      yield* say("Delete the folder as well", { creationSource: "server" });
      yield* stop();
      yield* say("Look at the build", {
        creationSource: "server",
        scheduledTaskId: ScheduledTaskId.make("nightly"),
        freshContext: true,
      });
      yield* end();
      yield* say("What is left?");
      const [theirs, round, mine] = started.slice(-3).map((turn) => turn.providerThread.id);
      assert.notEqual(round, theirs);
      assert.equal(mine, theirs);
      assert.isFalse(yield* caller);
      yield* end();
      yield* say("Thanks. What else?");
      assert.isTrue(yield* caller);
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("force sends multiple queued messages and can force send a requeued message again", () =>
  Effect.gen(function* () {
    const { started, steered, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
      "multiple-promoted-messages",
    );
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const queue = (text: string, commandId: string) =>
        orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make(commandId),
          threadId,
          messageId: MessageId.make(`message:${text}`),
          text,
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          createdBy: "user",
          creationSource: "web",
        });
      for (const text of ["one", "two", "remaining"]) yield* queue(text, `queue-${text}`);
      const promote = Effect.fn("test.promote")(function* (text: string, commandId: string) {
        const projection = yield* orchestrator.getThreadProjection(threadId);
        const queued = projection.runs.find(
          (run) =>
            run.status === "queued" && run.userMessageId === MessageId.make(`message:${text}`),
        )!;
        yield* orchestrator.dispatch({
          type: "queued-message.promote-to-steer",
          commandId: CommandId.make(commandId),
          threadId,
          queuedRunId: queued.id,
          targetRunId: started[0]!.runId,
        });
      });
      yield* promote("one", "promote-one");
      yield* promote("two", "promote-two");
      yield* worker.drain();
      assert.deepEqual(steered, ["one", "two"]);

      // The completion-race fallback redispatches the same message into the queue.
      yield* queue("one", "requeue-one");
      const requeued = yield* orchestrator.getThreadProjection(threadId);
      assert.equal(
        requeued.turnItems.find(
          (item) => item.type === "user_message" && item.messageId === "message:one",
        )?.status,
        "pending",
      );
      yield* promote("one", "promote-one-again");
      yield* worker.drain();
      assert.deepEqual(steered, ["one", "two", "one"]);
      assert.lengthOf(started, 1);
      const final = yield* orchestrator.getThreadProjection(threadId);
      assert.deepEqual(
        final.runs.filter((run) => run.status === "queued").map((run) => run.userMessageId),
        [MessageId.make("message:remaining")],
      );
      for (const text of ["one", "two"]) {
        const items = final.turnItems.filter(
          (item) => item.type === "user_message" && item.messageId === `message:${text}`,
        );
        assert.lengthOf(items, 1);
        assert.equal(items[0]?.status, "completed");
      }
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("queues /context sent while a turn is running", () =>
  Effect.gen(function* () {
    const { started, steered, layer, startFirstTurn } =
      yield* nextTurnSelectionHarness("queue-context-command");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const messageId = MessageId.make("message:context-command");
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("send-context"),
        threadId,
        messageId,
        text: "/context",
        attachments: [],
        dispatchMode: { type: "start_immediately" },
        deliveryIntent: "auto",
        createdBy: "user",
        creationSource: "web",
      });
      yield* worker.drain();

      assert.deepEqual(steered, [], "/context must not reach the running provider turn");
      assert.lengthOf(started, 1);
      const projection = yield* orchestrator.getThreadProjection(threadId);
      assert.equal(
        projection.runs.find((run) => run.userMessageId === messageId)?.status,
        "queued",
      );
    }).pipe(Effect.provide(layer));
  }),
);

it.effect.each([
  { provider: "claudeAgent" as const, deliveryIntent: "auto" as const },
  { provider: "claudeAgent" as const, deliveryIntent: "steer" as const },
  { provider: "codex" as const, deliveryIntent: "auto" as const },
  { provider: "codex" as const, deliveryIntent: "steer" as const },
] as const)(
  "queues /context during a running $provider turn ($deliveryIntent), keeps normal steering, and runs /context after completion",
  ({ provider, deliveryIntent }) =>
    Effect.gen(function* () {
      const { events, started, steered, interrupted, layer, startFirstTurn } =
        yield* nextTurnSelectionHarness(
          `queue-context-complete-${provider}-${deliveryIntent}`,
          provider === "codex",
          true,
          Effect.void,
          true,
          undefined,
          () => Effect.void,
          [],
          provider,
        );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        const contextMessageId = MessageId.make("message:context-command");
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("send-context"),
          threadId,
          messageId: contextMessageId,
          text: "/context",
          attachments: [],
          dispatchMode: { type: "start_immediately" },
          deliveryIntent,
          createdBy: "user",
          creationSource: "web",
        });
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("send-normal-steer"),
          threadId,
          messageId: MessageId.make("message:normal-steer"),
          text: "keep going",
          attachments: [],
          dispatchMode: { type: "start_immediately" },
          deliveryIntent,
          createdBy: "user",
          creationSource: "web",
        });
        yield* worker.drain();

        assert.deepEqual(steered, ["keep going"]);
        assert.deepEqual(interrupted, []);
        assert.deepEqual(
          started.map((turn) => turn.message.text),
          ["first"],
        );
        const whileRunning = yield* orchestrator.getThreadProjection(threadId);
        assert.equal(
          whileRunning.runs.find((run) => run.userMessageId === contextMessageId)?.status,
          "queued",
        );

        const settled = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "run.updated" &&
              event.payload.id === started[0]!.runId &&
              event.payload.status === "waiting",
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
        const contextStarted = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "provider-turn.updated" &&
              event.payload.status === "running" &&
              event.payload.runAttemptId !== started[0]!.attemptId,
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
        const firstTurn = whileRunning.providerTurns[0]!;
        const providerDriver = ProviderDriverKind.make(provider);
        yield* Queue.offer(events, {
          type: "provider_turn.updated",
          driver: providerDriver,
          providerTurn: { ...firstTurn, status: "completed", completedAt: yield* DateTime.now },
        });
        yield* Queue.offer(events, {
          type: "turn.terminal",
          driver: providerDriver,
          providerThreadId: firstTurn.providerThreadId,
          providerTurnId: firstTurn.id,
          runOrdinal: started[0]!.runOrdinal,
          status: "completed",
          failure: null,
          threadDisposition: "reusable",
        });
        yield* Fiber.join(settled);
        yield* worker.drain();
        yield* orchestrator.resumeQueuedRuns;
        yield* worker.drain();
        yield* Fiber.join(contextStarted);

        assert.deepEqual(steered, ["keep going"]);
        assert.deepEqual(interrupted, []);
        assert.deepEqual(
          started.map((turn) => turn.message.text),
          ["first", "/context"],
        );
      }).pipe(Effect.provide(layer));
    }),
);

it.effect("keeps a message queued when send now races with a running turn", () =>
  Effect.gen(function* () {
    const { started, layer, startFirstTurn } = yield* nextTurnSelectionHarness("send-queued-race");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("queue"),
        threadId,
        messageId: MessageId.make("message:queued"),
        text: "queued",
        attachments: [],
        dispatchMode: { type: "queue_after_active" },
        createdBy: "user",
        creationSource: "web",
      });
      const before = yield* orchestrator.getThreadProjection(threadId);
      const queued = before.runs.find((run) => run.status === "queued")!;
      const error = yield* orchestrator
        .dispatch({
          type: "queued-run.start",
          commandId: CommandId.make("send-now"),
          threadId,
          runId: queued.id,
        })
        .pipe(Effect.flip);
      yield* worker.drain();
      assert.equal(error._tag, "OrchestratorDispatchError");
      assert.equal(started.length, 1);
      const after = yield* orchestrator.getThreadProjection(threadId);
      assert.deepEqual(after.runs, before.runs);
    }).pipe(Effect.provide(layer));
  }),
);

// regression: #19210 a provider that can restart the turn must still steer, since restarting ends its native subagents
it.effect(
  "steers a changed turn-scoped selection into a running turn the provider could restart",
  () =>
    Effect.gen(function* () {
      const { started, steered, steeredSelections, layer, startFirstTurn } =
        yield* nextTurnSelectionHarness("steering-selection-change", true);
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        const steer = (id: string, selection: ModelSelection) =>
          orchestrator
            .dispatch({
              type: "message.dispatch",
              commandId: CommandId.make(id),
              threadId,
              messageId: MessageId.make(`message:${id}`),
              text: id,
              attachments: [],
              modelSelection: selection,
              dispatchMode: { type: "steer_active", targetRunId: started[0]!.runId },
              createdBy: "user",
              creationSource: "web",
            })
            .pipe(Effect.andThen(worker.drain()));

        yield* steer("steer-changed", composerSelection);
        const changed = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(steered, ["steer-changed"]);
        assert.equal(started.length, 1);
        assert.lengthOf(changed.attempts, 1);
        assert.equal(changed.runs[0]?.status, "running");
        assert.deepEqual(changed.runs[0]?.modelSelection, runSelection);
        assert.deepEqual(changed.thread.modelSelection, composerSelection);

        yield* steer("steer-reverted", runSelection);
        const reverted = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(steered, ["steer-changed", "steer-reverted"]);
        assert.lengthOf(reverted.attempts, 1);
        assert.deepEqual(reverted.thread.modelSelection, runSelection);

        const otherSelection = {
          instanceId: ProviderInstanceId.make("codex-work"),
          model: "other",
        };
        const sink = yield* EventSink.EventSinkV2;
        yield* sink.write({
          events: [
            {
              id: EventId.make("switched-away"),
              type: "thread.provider-switched",
              threadId,
              providerInstanceId: otherSelection.instanceId,
              occurredAt: yield* DateTime.now,
              payload: {
                ...reverted.thread,
                providerInstanceId: otherSelection.instanceId,
                modelSelection: otherSelection,
              },
            },
          ],
        });
        yield* steer("steer-back", runSelection);
        const back = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(steered, ["steer-changed", "steer-reverted", "steer-back"]);
        // The adapter gets each steer's selection so it can switch the live turn, and back.
        assert.deepEqual(steeredSelections, [composerSelection, runSelection, runSelection]);
        assert.equal(back.thread.providerInstanceId, instanceId);
        assert.deepEqual(back.thread.modelSelection, runSelection);
      }).pipe(Effect.provide(layer));
    }),
);

it.effect("restarts the turn for an image when native steering takes text only", () =>
  Effect.gen(function* () {
    const { started, steered, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
      "steering-text-only-attachment",
      true,
      true,
      Effect.void,
      false,
    );
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const before = yield* orchestrator.getThreadProjection(threadId);
      const originalStart = before.runs[0]!.startedAt;
      assert.isNotNull(originalStart);
      yield* TestClock.adjust("10 seconds");
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("steer-image"),
        threadId,
        messageId: MessageId.make("message:steer-image"),
        text: "look at this",
        attachments: [
          {
            type: "image",
            id: ChatAttachmentId.make("steer-image"),
            name: "screenshot.png",
            mimeType: "image/png",
            sizeBytes: 4,
          },
        ],
        modelSelection: runSelection,
        dispatchMode: { type: "steer_active", targetRunId: started[0]!.runId },
        createdBy: "user",
        creationSource: "web",
      });
      yield* worker.drain();
      const after = yield* orchestrator.getThreadProjection(threadId);
      assert.equal(after.runs[0]?.id, before.runs[0]?.id);
      assert.deepEqual(after.runs[0]?.startedAt, originalStart);
      assert.equal(after.attempts[0]?.status, "superseded");
      const restartedAt = yield* DateTime.now;
      assert.deepEqual(after.attempts[1]?.startedAt, restartedAt);
      assert.deepEqual(
        after.nodes.find((node) => node.id === after.runs[0]?.rootNodeId)?.startedAt,
        restartedAt,
      );
      assert.deepEqual(steered, []);
      assert.deepEqual(
        started.map((turn) => [turn.message.text, turn.message.attachments.length]),
        [
          ["first", 0],
          ["look at this", 1],
        ],
      );
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("starts a steer that missed the turn on the saved next-turn selection", () =>
  Effect.gen(function* () {
    const { events, started, steered, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
      "steering-selection-follow-up",
    );
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const first = started[0]!;
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("steer"),
        threadId,
        messageId: MessageId.make("message:steer"),
        text: "late steer",
        attachments: [],
        modelSelection: composerSelection,
        dispatchMode: { type: "steer_active", targetRunId: first.runId },
        createdBy: "user",
        creationSource: "web",
      });
      const settled = yield* orchestrator.streamDomainEvents.pipe(
        Stream.filter(
          (event) =>
            event.type === "run.updated" &&
            event.payload.id === first.runId &&
            event.payload.status === "waiting",
        ),
        Stream.take(1),
        Stream.runDrain,
        Effect.forkScoped,
      );
      const turn = (yield* orchestrator.getThreadProjection(threadId)).providerTurns[0]!;
      yield* Queue.offer(events, {
        type: "provider_turn.updated",
        driver,
        providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
      });
      yield* Queue.offer(events, {
        type: "turn.terminal",
        driver,
        providerThreadId: turn.providerThreadId,
        providerTurnId: turn.id,
        runOrdinal: first.runOrdinal,
        status: "completed",
        failure: null,
        threadDisposition: "reusable",
      });
      yield* Fiber.join(settled);
      yield* worker.drain();
      yield* orchestrator.resumeQueuedRuns;
      yield* worker.drain();

      const projection = yield* orchestrator.getThreadProjection(threadId);
      assert.deepEqual(steered, []);
      assert.equal(started.length, 2);
      assert.equal(started[1]?.message.messageId, MessageId.make("message:steer"));
      assert.deepEqual(started[1]?.modelSelection, composerSelection);
      assert.deepEqual(projection.thread.modelSelection, composerSelection);
      const message = projection.turnItems.find(
        (item) =>
          item.type === "user_message" && item.messageId === MessageId.make("message:steer"),
      );
      assert.equal(message?.runId, started[1]!.runId);
      assert.isAbove(
        message!.ordinal,
        Math.max(
          ...projection.turnItems
            .filter((item) => item.runId === first.runId)
            .map((item) => item.ordinal),
        ),
      );
    }).pipe(Effect.provide(layer));
  }),
);

const declinedSteerTimings = [
  "complete",
  "guest",
  "stop-before-decline",
  "stop-after-decline",
  "queued-model",
  "two-steers",
] as const;

it.effect.each(declinedSteerTimings)(
  "persists a declined steer without blocking the worker: %s",
  (timing) =>
    Effect.gen(function* () {
      let beforeDecline: Effect.Effect<void> = Effect.void;
      const { events, started, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
        `steering-declined-${timing}`,
        false,
        true,
        Effect.void,
        true,
        undefined,
        (turn) =>
          Effect.suspend(() => beforeDecline).pipe(
            Effect.andThen(
              Effect.fail(
                new ProviderAdapter.ProviderAdapterSteerDeclinedError({
                  driver,
                  providerThreadId: turn.providerThread.id,
                  providerTurnId: turn.providerTurnId,
                }),
              ),
            ),
          ),
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        const first = started[0]!;
        const stop = orchestrator
          .dispatch({
            type: "run.interrupt",
            commandId: CommandId.make("stop"),
            threadId,
            runId: first.runId,
            holdQueue: true,
          })
          .pipe(Effect.asVoid, Effect.orDie);
        if (timing === "stop-before-decline") beforeDecline = stop;
        const steerSelection = { ...runSelection, model: "steer-model" };
        if (timing === "queued-model") {
          yield* orchestrator.dispatch({
            type: "message.dispatch",
            commandId: CommandId.make("queued-model"),
            threadId,
            messageId: MessageId.make("message:queued-model"),
            text: "already queued",
            attachments: [],
            modelSelection: composerSelection,
            dispatchMode: { type: "queue_after_active" },
            createdBy: "user",
            creationSource: "web",
          });
          beforeDecline = Effect.forEach(["queued-later", "steer-later", "queued-last"], (id) =>
            orchestrator.dispatch({
              type: "message.dispatch",
              commandId: CommandId.make(id),
              threadId,
              messageId: MessageId.make(`message:${id}`),
              text: id,
              attachments: [],
              dispatchMode:
                id === "steer-later"
                  ? { type: "steer_active", targetRunId: first.runId }
                  : { type: "queue_after_active" },
              createdBy: "user",
              creationSource: "web",
            }),
          ).pipe(Effect.asVoid, Effect.orDie);
        }
        if (timing === "two-steers") {
          // The second steer arrives before the first is declined.
          beforeDecline = orchestrator
            .dispatch({
              type: "message.dispatch",
              commandId: CommandId.make("steer-second"),
              threadId,
              messageId: MessageId.make("message:steer-second"),
              text: "second",
              attachments: [],
              dispatchMode: { type: "steer_active", targetRunId: first.runId },
              createdBy: "user",
              creationSource: "web",
            })
            .pipe(
              Effect.andThen(Effect.sync(() => (beforeDecline = Effect.void))),
              Effect.asVoid,
              Effect.orDie,
            );
        }
        const messageId = MessageId.make("message:declined");
        const guestMessageId =
          timing === "guest"
            ? yield* submitGuestMessage(orchestrator.dispatch, threadId)
            : undefined;
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          ...(guestMessageId === undefined ? {} : { guestMessageId }),
          commandId: CommandId.make("steer"),
          threadId,
          messageId,
          text: "follow up",
          attachments: [],
          ...(timing === "queued-model" ? { modelSelection: steerSelection } : {}),
          dispatchMode: { type: "steer_active", targetRunId: first.runId },
          createdBy: "user",
          creationSource: "web",
        });
        yield* worker.drain();
        const pending = yield* orchestrator.getThreadProjection(threadId);
        const queued = pending.runs.find(
          (run) => run.userMessageId === messageId && run.id !== first.runId,
        );
        const effects = yield* (yield* EffectOutbox.EffectOutboxV2).listByCommandId(
          CommandId.make("steer"),
        );
        assert.deepEqual(
          effects.map((effect) => [effect.request.type, effect.status]),
          [["provider-turn.steer", "succeeded"]],
        );
        assert.equal(started.length, 1);
        if (timing === "stop-before-decline") {
          assert.isUndefined(queued);
          return;
        }
        assert.equal(queued?.status, "queued");
        assert.equal(queued?.userMessageId, messageId);
        if (timing === "guest") {
          const retry = pending.messages.find((message) => message.id === messageId);
          assert.include(retry?.text ?? "", "Open Paint");
          assert.equal(retry?.creationSource, "server");
          assert.equal(retry?.context?.guest?.name, "Sam");
          const item = pending.turnItems.find(
            (row) => row.type === "user_message" && row.messageId === messageId,
          );
          assert.ok(item?.type === "user_message");
          assert.deepEqual(item.context?.guest, retry?.context?.guest);
        }
        if (timing === "queued-model") {
          assert.deepEqual(queued?.modelSelection, steerSelection);
          assert.deepEqual(
            pending.runs
              .filter((run) => run.status === "queued")
              .toSorted(
                (left, right) =>
                  (left.queuePosition ?? left.ordinal) - (right.queuePosition ?? right.ordinal),
              )
              .map((run) => run.userMessageId),
            [
              MessageId.make("message:queued-model"),
              messageId,
              MessageId.make("message:queued-later"),
              MessageId.make("message:steer-later"),
              MessageId.make("message:queued-last"),
            ],
          );
          return;
        }
        if (timing === "two-steers") {
          assert.deepEqual(
            pending.runs
              .filter((run) => run.status === "queued")
              .toSorted(
                (left, right) =>
                  (left.queuePosition ?? left.ordinal) - (right.queuePosition ?? right.ordinal),
              )
              .map((run) => run.userMessageId),
            [messageId, MessageId.make("message:steer-second")],
          );
          return;
        }
        if (timing === "stop-after-decline") {
          yield* stop;
          yield* worker.drain();
          yield* orchestrator.resumeQueuedRuns;
          yield* worker.drain();
          const held = yield* orchestrator.getThreadProjection(threadId);
          assert.equal(held.runs.find((run) => run.id === queued?.id)?.queueHeld, true);
          assert.equal(started.length, 1);
          return;
        }
        const settled = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "run.updated" &&
              event.payload.id === first.runId &&
              event.payload.status === "waiting",
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped,
        );
        const turn = pending.providerTurns[0]!;
        yield* Queue.offer(events, {
          type: "provider_turn.updated",
          driver,
          providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
        });
        yield* Queue.offer(events, {
          type: "turn.terminal",
          driver,
          providerThreadId: turn.providerThreadId,
          providerTurnId: turn.id,
          runOrdinal: first.runOrdinal,
          status: "completed",
          failure: null,
          threadDisposition: "reusable",
        });
        yield* Fiber.join(settled);
        yield* worker.drain();
        yield* orchestrator.resumeQueuedRuns;
        yield* worker.drain();
        assert.equal(started.length, 2);
        assert.equal(started[1]?.message.messageId, messageId);
        assert.equal(started[1]?.runId, queued?.id);
      }).pipe(Effect.provide(layer));
    }),
);

// regression: #26695 cancelling a Copilot prompt to steer it kills its background agents
it.effect("queues a steer until the turn ends when the provider cannot steer it", () =>
  Effect.gen(function* () {
    const { events, started, steered, interrupted, layer, startFirstTurn } =
      yield* nextTurnSelectionHarness("steering-unsupported", false, false);
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const first = started[0]!;
      const messageId = MessageId.make("message:steer");
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("steer"),
        threadId,
        messageId,
        text: "follow up",
        attachments: [],
        modelSelection: runSelection,
        dispatchMode: { type: "start_immediately" },
        deliveryIntent: "steer",
        createdBy: "user",
        creationSource: "web",
      });
      yield* worker.drain();

      const held = yield* orchestrator.getThreadProjection(threadId);
      assert.deepEqual(steered, []);
      assert.deepEqual(interrupted, []);
      assert.equal(started.length, 1);
      assert.equal(held.runs.find((run) => run.id === first.runId)?.status, "running");
      const queued = held.runs.find((run) => run.userMessageId === messageId);
      assert.equal(queued?.status, "queued");

      const settled = yield* orchestrator.streamDomainEvents.pipe(
        Stream.filter(
          (event) =>
            event.type === "run.updated" &&
            event.payload.id === first.runId &&
            event.payload.status === "waiting",
        ),
        Stream.take(1),
        Stream.runDrain,
        Effect.forkScoped,
      );
      const turn = held.providerTurns[0]!;
      yield* Queue.offer(events, {
        type: "provider_turn.updated",
        driver,
        providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
      });
      yield* Queue.offer(events, {
        type: "turn.terminal",
        driver,
        providerThreadId: turn.providerThreadId,
        providerTurnId: turn.id,
        runOrdinal: first.runOrdinal,
        status: "completed",
        failure: null,
        threadDisposition: "reusable",
      });
      yield* Fiber.join(settled);
      yield* worker.drain();
      yield* orchestrator.resumeQueuedRuns;
      yield* worker.drain();

      assert.deepEqual(interrupted, []);
      assert.equal(started.length, 2);
      assert.equal(started[1]?.runId, queued?.id);
      assert.equal(started[1]?.message.text, "follow up");
    }).pipe(Effect.provide(layer));
  }),
);

// regression: #33454 a steer that restarts a completion wake run left its cohort claimed forever
const restartCompletionWake = Effect.fn("restartCompletionWake")(function* (
  harness: Pick<
    Effect.Success<ReturnType<typeof nextTurnSelectionHarness>>,
    "events" | "started" | "startFirstTurn"
  >,
  siblingFinishesFirst: boolean,
  userRunBeforeWake = false,
  intentNamesTarget = false,
) {
  const orchestrator = yield* Orchestrator.OrchestratorV2;
  const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
  const sink = yield* EventSink.EventSinkV2;
  const threadId = yield* harness.startFirstTurn;
  const watchRun = (runId: string, status: string) =>
    orchestrator.streamDomainEvents.pipe(
      Stream.filter(
        (event) =>
          event.type === "run.updated" &&
          event.payload.id === runId &&
          event.payload.status === status,
      ),
      Stream.take(1),
      Stream.runDrain,
      Effect.forkScoped,
    );
  const watchTurnRunning = (ordinal: number) =>
    orchestrator.streamDomainEvents.pipe(
      Stream.filter(
        (event) =>
          event.type === "provider-turn.updated" &&
          event.payload.status === "running" &&
          event.payload.ordinal === ordinal,
      ),
      Stream.take(1),
      Stream.runDrain,
      Effect.forkScoped,
    );
  const finishTurn = (turn: ProviderAdapter.ProviderAdapterV2TurnInput) =>
    Effect.gen(function* () {
      const providerTurn = (yield* orchestrator.getThreadProjection(threadId)).providerTurns.find(
        (candidate) => candidate.runAttemptId === turn.attemptId,
      )!;
      const settled = yield* watchRun(turn.runId, "waiting");
      yield* Queue.offer(harness.events, {
        type: "provider_turn.updated",
        driver,
        providerTurn: {
          ...providerTurn,
          status: "completed",
          completedAt: yield* DateTime.now,
        },
      });
      yield* Queue.offer(harness.events, {
        type: "turn.terminal",
        driver,
        providerThreadId: providerTurn.providerThreadId,
        providerTurnId: providerTurn.id,
        runOrdinal: turn.runOrdinal,
        status: "completed",
        failure: null,
        threadDisposition: "reusable",
      });
      yield* Fiber.join(settled);
      yield* worker.drain();
    });

  const origin = harness.started[0]!;
  const firstTaskId = NodeId.make("task:steered-wake-first");
  const siblingTaskId = NodeId.make("task:steered-wake-sibling");
  const now = yield* DateTime.now;
  yield* sink.write({
    events: [firstTaskId, siblingTaskId].map((taskId) => ({
      id: EventId.make(`event:seed:${taskId}`),
      type: "subagent.updated" as const,
      threadId,
      runId: origin.runId,
      nodeId: taskId,
      occurredAt: now,
      payload: {
        id: taskId,
        threadId,
        runId: origin.runId,
        parentNodeId: origin.rootNodeId,
        origin: "app_owned" as const,
        createdBy: "agent" as const,
        driver,
        providerInstanceId: instanceId,
        providerThreadId: null,
        childThreadId: null,
        remoteChild: {
          environmentId: EnvironmentId.make("environment:box"),
          threadId: ThreadId.make(`thread:remote:${taskId}`),
          label: "box",
        },
        nativeTaskRef: null,
        prompt: "Do background work",
        title: null,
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
  yield* finishTurn(origin);
  // The wake queues behind a user run that started after the origin run finished.
  if (userRunBeforeWake) {
    const userRunning = yield* watchTurnRunning(2);
    yield* orchestrator.dispatch({
      type: "message.dispatch",
      commandId: CommandId.make("command:user-run"),
      threadId,
      messageId: MessageId.make("message:user-run"),
      text: "unrelated question",
      attachments: [],
      modelSelection: runSelection,
      dispatchMode: { type: "start_immediately" },
      createdBy: "user",
      creationSource: "web",
    });
    yield* worker.drain();
    yield* Fiber.join(userRunning);
  }

  const completeTask = (taskId: NodeId) =>
    orchestrator.dispatch({
      type: "delegated_task.remote.complete",
      commandId: CommandId.make(`command:remote-complete:${taskId}`),
      parentThreadId: threadId,
      taskId,
      status: "completed",
      result: `${taskId} finished`,
      stoppedThere: "ran-out",
    });
  yield* completeTask(firstTaskId);
  const firstDelivery = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
    (run) => run.id === origin.runId,
  )!.delegatedCompletion!.delivery!;
  assert.deepEqual(firstDelivery.taskIds, [firstTaskId]);
  yield* orchestrator.dispatch({
    type: "message.dispatch",
    commandId: CommandId.make("command:first-wake"),
    threadId,
    messageId: firstDelivery.messageId,
    text: "Delegated task completed",
    attachments: [],
    modelSelection: runSelection,
    dispatchMode: { type: "queue_after_active" },
    delegatedCompletion: {
      parentRunId: origin.runId,
      generation: firstDelivery.generation,
      taskIds: firstDelivery.taskIds,
    },
    createdBy: "agent",
    creationSource: "server",
  });
  const wakeOrdinal = userRunBeforeWake ? 3 : 2;
  const wakeRunning = yield* watchTurnRunning(wakeOrdinal);
  if (userRunBeforeWake) yield* finishTurn(harness.started[1]!);
  yield* orchestrator.resumeQueuedRuns;
  yield* worker.drain();
  yield* Fiber.join(wakeRunning);
  const wake = harness.started[wakeOrdinal - 1]!;
  assert.equal(wake.message.messageId, firstDelivery.messageId);
  if (userRunBeforeWake) {
    // The wake's run holds a compaction, so the origin run's records are older than the window.
    const compactedAt = yield* DateTime.now;
    yield* sink.write({
      events: [
        {
          id: EventId.make("event:wake-compaction"),
          type: "turn-item.updated" as const,
          threadId,
          runId: wake.runId,
          nodeId: wake.rootNodeId,
          occurredAt: compactedAt,
          payload: {
            id: TurnItemId.make("item:wake-compaction"),
            threadId,
            runId: wake.runId,
            nodeId: wake.rootNodeId,
            providerThreadId: null,
            providerTurnId: null,
            nativeItemRef: null,
            parentItemId: null,
            ordinal: 1_000,
            status: "completed" as const,
            title: null,
            startedAt: compactedAt,
            completedAt: compactedAt,
            updatedAt: compactedAt,
            type: "compaction" as const,
            driver,
          },
        },
      ],
    });
  }

  if (siblingFinishesFirst) {
    yield* completeTask(siblingTaskId);
  }

  // The provider cannot steer natively, so the steer restarts the wake run.
  const steeredRunning = yield* watchTurnRunning(wakeOrdinal + 1);
  yield* orchestrator.dispatch({
    type: "message.dispatch",
    commandId: CommandId.make("command:steer-wake"),
    threadId,
    messageId: MessageId.make("message:steer-wake"),
    text: "also check the logs",
    attachments: [],
    modelSelection: runSelection,
    ...(intentNamesTarget
      ? { dispatchMode: { type: "start_immediately" as const }, deliveryIntent: "restart" as const }
      : { dispatchMode: { type: "steer_active" as const, targetRunId: wake.runId } }),
    createdBy: "user",
    creationSource: "web",
  });
  yield* worker.drain();
  yield* Fiber.join(steeredRunning);
  const steered = harness.started[wakeOrdinal]!;
  assert.equal(steered.runId, wake.runId);
  assert.equal(
    (yield* orchestrator.getThreadProjection(threadId)).attempts.find(
      (attempt) => attempt.id === steered.attemptId,
    )?.reason,
    "steering_restart",
  );
  return {
    threadId,
    origin,
    wake,
    steered,
    firstTaskId,
    siblingTaskId,
    watchRun,
    finishTurn,
    completeTask,
  };
});

it.effect("wakes the parent for a sibling result after a steer restarts the completion wake", () =>
  Effect.gen(function* () {
    const harness = yield* nextTurnSelectionHarness("steered-completion-wake", true, false);
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const {
        threadId,
        origin,
        wake,
        steered,
        firstTaskId,
        siblingTaskId,
        watchRun,
        finishTurn,
        completeTask,
      } = yield* restartCompletionWake(harness, false);

      // A follow-up queued behind the wake starts once the terminal-run listener has settled it.
      const followUp = MessageId.make("message:follow-up");
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("command:follow-up"),
        threadId,
        messageId: followUp,
        text: "follow up",
        attachments: [],
        modelSelection: runSelection,
        dispatchMode: { type: "queue_after_active" },
        createdBy: "user",
        creationSource: "web",
      });
      const followUpRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
        (run) => run.userMessageId === followUp,
      )!;
      const followUpStarted = yield* watchRun(followUpRun.id, "starting");
      yield* finishTurn(steered);
      yield* Fiber.join(followUpStarted);
      assert.equal(
        (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (run) => run.id === wake.runId,
        )?.status,
        "completed",
      );

      yield* completeTask(siblingTaskId);
      const final = yield* orchestrator.getThreadProjection(threadId);
      const tasks = new Map(
        final.subagents.map((task) => [task.id, task.completionDelivery?.state]),
      );
      assert.deepInclude(
        final.runs.find((run) => run.id === origin.runId)?.delegatedCompletion?.delivery ?? {},
        { generation: 2, taskIds: [siblingTaskId] },
        "the sibling finished after the steered wake but no new completion wake was reserved",
      );
      assert.equal(tasks.get(siblingTaskId), "claimed");
      assert.equal(
        tasks.get(firstTaskId),
        "delivered",
        "the steered wake run's own task stays claimed after that run completed",
      );
    }).pipe(Effect.provide(harness.layer));
  }),
);

it.effect.each([false, true])(
  "settles a steered completion wake whose parent run is before the last compaction (restart by intent: %s)",
  (intentNamesTarget) =>
    Effect.gen(function* () {
      const harness = yield* nextTurnSelectionHarness(
        `steered-wake-after-compaction-${intentNamesTarget}`,
        true,
        false,
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const { threadId, steered, firstTaskId, finishTurn } = yield* restartCompletionWake(
          harness,
          false,
          true,
          intentNamesTarget,
        );
        yield* finishTurn(steered);
        const tasks = (yield* orchestrator.getThreadProjection(threadId)).subagents;
        assert.equal(
          tasks.find((task) => task.id === firstTaskId)?.completionDelivery?.state,
          "delivered",
        );
      }).pipe(Effect.provide(harness.layer));
    }),
);

it.effect(
  "offers the next completion wake when a steer restarts a wake a sibling finished behind",
  () =>
    Effect.gen(function* () {
      const harness = yield* nextTurnSelectionHarness(
        "steered-completion-wake-behind",
        true,
        false,
      );
      const offers: ProviderContinuationRequests.ProviderContinuationRequest[] = [];
      const requests = Layer.succeed(ProviderContinuationRequests.ProviderContinuationRequests, {
        offer: (request) => Effect.sync(() => void offers.push(request)),
        take: Effect.never,
      });
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const { threadId, origin, firstTaskId, siblingTaskId } = yield* restartCompletionWake(
          harness,
          true,
        );
        const projection = yield* orchestrator.getThreadProjection(threadId);
        const delivery = projection.runs.find((run) => run.id === origin.runId)?.delegatedCompletion
          ?.delivery;
        assert.deepInclude(delivery ?? {}, { generation: 2, taskIds: [siblingTaskId] });
        const tasks = new Map(
          projection.subagents.map((task) => [task.id, task.completionDelivery?.state]),
        );
        assert.equal(tasks.get(firstTaskId), "delivered");
        assert.equal(tasks.get(siblingTaskId), "claimed");
        assert.deepEqual(offers.at(-1)?.delegatedCompletion, {
          parentRunId: origin.runId,
          generation: 2,
          messageId: delivery!.messageId,
        });
      }).pipe(Effect.provide(harness.layer.pipe(Layer.provide(requests))));
    }),
);

// Codex flushes held drafts after the final answer; reserve their pre-steer position before turn end.
it.effect("keeps a held commentary draft before the steer when turn end flushes it", () =>
  Effect.gen(function* () {
    const { events, started, layer, startFirstTurn } =
      yield* nextTurnSelectionHarness("steering-held-draft");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const first = started[0]!;
      const turn = (yield* orchestrator.getThreadProjection(threadId)).providerTurns[0]!;
      const now = yield* DateTime.now;
      const assistantItem = (id: string, text: string, streaming: boolean) =>
        ({
          type: "turn_item.updated",
          driver,
          turnItem: {
            id: TurnItemId.make(id),
            threadId,
            runId: first.runId,
            nodeId: first.rootNodeId,
            providerThreadId: turn.providerThreadId,
            providerTurnId: turn.id,
            nativeItemRef: null,
            parentItemId: null,
            ordinal: 0,
            status: streaming ? "running" : "completed",
            title: null,
            startedAt: now,
            completedAt: streaming ? null : now,
            updatedAt: now,
            type: "assistant_message",
            messageId: MessageId.make(`message:${id}`),
            text,
            streaming,
          },
        }) satisfies ProviderAdapter.ProviderAdapterV2Event;
      const watch = (predicate: (event: OrchestrationV2DomainEvent) => boolean) =>
        orchestrator.streamDomainEvents.pipe(
          Stream.filter(predicate),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped,
        );

      yield* Queue.offer(events, assistantItem("draft", "Let me look at the", true));
      const commentaryWritten = yield* watch(
        (event) => event.type === "turn-item.updated" && event.payload.id === "commentary",
      );
      yield* Queue.offer(events, assistantItem("commentary", "Checking the popover.", false));
      yield* Fiber.join(commentaryWritten);

      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("steer"),
        threadId,
        messageId: MessageId.make("message:steer"),
        text: "fix the popover",
        attachments: [],
        dispatchMode: { type: "steer_active", targetRunId: first.runId },
        createdBy: "user",
        creationSource: "web",
      });
      yield* worker.drain();

      const settled = yield* watch(
        (event) =>
          event.type === "run.updated" &&
          event.payload.id === first.runId &&
          event.payload.status === "waiting",
      );
      yield* Queue.offer(events, assistantItem("answer", "All fixed.", false));
      yield* Queue.offer(events, assistantItem("draft", "Let me look at the", false));
      yield* Queue.offer(events, {
        type: "provider_turn.updated",
        driver,
        providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
      });
      yield* Queue.offer(events, {
        type: "turn.terminal",
        driver,
        providerThreadId: turn.providerThreadId,
        providerTurnId: turn.id,
        runOrdinal: first.runOrdinal,
        status: "completed",
        failure: null,
        threadDisposition: "reusable",
      });
      yield* Fiber.join(settled);
      yield* worker.drain();

      const items = (yield* orchestrator.getThreadProjection(threadId)).turnItems
        .toSorted((left, right) => left.ordinal - right.ordinal)
        .flatMap((item) =>
          item.type === "user_message"
            ? [String(item.messageId)]
            : item.type === "assistant_message"
              ? [String(item.id)]
              : [],
        );
      assert.deepEqual(items, ["message:first", "draft", "commentary", "message:steer", "answer"]);
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("steers a promoted queued message with the selection it was queued with", () =>
  Effect.gen(function* () {
    const { started, steered, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
      "promote-queued-selection",
    );
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("queued"),
        threadId,
        messageId: MessageId.make("message:queued"),
        text: "queued",
        attachments: [],
        modelSelection: composerSelection,
        dispatchMode: { type: "queue_after_active" },
        createdBy: "user",
        creationSource: "web",
      });
      const queuedRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
        (run) => run.status === "queued",
      )!;
      yield* orchestrator.dispatch({
        type: "queued-message.promote-to-steer",
        commandId: CommandId.make("promote"),
        threadId,
        queuedRunId: queuedRun.id,
        targetRunId: started[0]!.runId,
      });
      yield* worker.drain();

      const projection = yield* orchestrator.getThreadProjection(threadId);
      assert.deepEqual(steered, ["queued"]);
      assert.deepEqual(projection.thread.modelSelection, composerSelection);
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("steers a promoted scheduled delivery with the thread's current selection", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const { started, steered, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
        "promote-scheduled-selection",
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        // Bound scheduled tasks send like ScheduledTaskService: no model of their own.
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("scheduled"),
          threadId,
          messageId: MessageId.make("message:scheduled"),
          scheduledTaskId: ScheduledTaskId.make("task:scheduled"),
          text: "scheduled",
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          createdBy: "user",
          creationSource: "web",
        });
        const queuedRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (run) => run.status === "queued",
        )!;
        assert.deepEqual(queuedRun.modelSelection, runSelection);
        yield* orchestrator.dispatch({
          type: "thread.model-selection.set",
          commandId: CommandId.make("select-composer"),
          threadId,
          modelSelection: composerSelection,
        });
        yield* orchestrator.dispatch({
          type: "queued-message.promote-to-steer",
          commandId: CommandId.make("promote"),
          threadId,
          queuedRunId: queuedRun.id,
          targetRunId: started[0]!.runId,
        });
        yield* worker.drain();

        const projection = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(steered, ["scheduled"]);
        assert.deepEqual(projection.thread.modelSelection, composerSelection);
      }).pipe(Effect.provide(layer));
    }),
  ),
);

const claudeSelection = {
  instanceId: ProviderInstanceId.make("claudeAgent"),
  model: "claude-test",
};
const claudeAdapter: ProviderAdapter.ProviderAdapterV2["Service"] = {
  instanceId: claudeSelection.instanceId,
  driver: ProviderDriverKind.make("claudeAgent"),
  getCapabilities: () => Effect.succeed(CodexProviderCapabilitiesV2),
  planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
  openSession: () => Effect.die("the Claude instance never starts a turn here"),
};

// Queues a scheduled delivery behind the Codex turn, stops that turn (Stop holds the queue), then
// switches the thread to Claude: a thread changes instance only while no run is active.
const scheduledDeliveryAfterClaudeSwitch = (name: string, text: string) =>
  Effect.gen(function* () {
    const harness = yield* nextTurnSelectionHarness(
      name,
      false,
      true,
      Effect.void,
      true,
      undefined,
      undefined,
      [claudeAdapter],
    );
    const queueAndSwitch = Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const threadId = yield* harness.startFirstTurn;
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("scheduled"),
        threadId,
        messageId: MessageId.make("message:scheduled"),
        scheduledTaskId: ScheduledTaskId.make("task:scheduled"),
        text,
        attachments: [],
        dispatchMode: { type: "queue_after_active" },
        createdBy: "user",
        creationSource: "web",
      });
      const queuedRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
        (run) => run.status === "queued",
      )!;
      assert.equal(queuedRun.providerInstanceId, instanceId);
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const first = harness.started[0]!;
      yield* orchestrator.dispatch({
        type: "run.interrupt",
        commandId: CommandId.make("stop"),
        threadId,
        runId: first.runId,
        holdQueue: true,
      });
      yield* worker.drain();
      const stopped = (yield* orchestrator.getThreadProjection(threadId)).runs;
      assert.equal(stopped.find((run) => run.id === first.runId)?.status, "interrupted");
      const held = stopped.find((run) => run.id === queuedRun.id);
      assert.equal(held?.status, "queued");
      assert.isTrue(held?.queueHeld);
      yield* orchestrator.dispatch({
        type: "thread.model-selection.set",
        commandId: CommandId.make("select-claude"),
        threadId,
        modelSelection: claudeSelection,
      });
      return { threadId, queuedRun };
    });
    return { ...harness, queueAndSwitch };
  });

it.effect("checks an edited scheduled /goal against the thread's current provider", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const { layer, queueAndSwitch } = yield* scheduledDeliveryAfterClaudeSwitch(
        "edit-scheduled-goal",
        "scheduled",
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const { threadId, queuedRun } = yield* queueAndSwitch;
        const editError = yield* orchestrator
          .dispatch({
            type: "queued-run.edit",
            commandId: CommandId.make("edit"),
            threadId,
            runId: queuedRun.id,
            text: "/goal pause",
          })
          .pipe(Effect.flip);

        assert.match(String(editError.cause), /Claude goals cannot be paused or resumed/);
        assert.equal(
          (yield* orchestrator.getThreadProjection(threadId)).messages.find(
            (message) => message.id === queuedRun.userMessageId,
          )?.text,
          "scheduled",
        );
      }).pipe(Effect.provide(layer));
    }),
  ),
);

it.effect("checks a queued scheduled /goal against the thread's current provider at start", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const { started, layer, queueAndSwitch } = yield* scheduledDeliveryAfterClaudeSwitch(
        "start-scheduled-goal",
        "/goal pause",
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const { threadId, queuedRun } = yield* queueAndSwitch;
        yield* orchestrator.dispatch({
          type: "queue.resume",
          commandId: CommandId.make("resume"),
          threadId,
        });
        yield* orchestrator.resumeQueuedRuns;
        yield* worker.drain();

        const projection = yield* orchestrator.getThreadProjection(threadId);
        const failure = projection.turnItems.find(
          (item) => item.type === "error" && item.runId === queuedRun.id,
        );
        assert.equal(started.length, 1);
        assert.equal(projection.runs.find((run) => run.id === queuedRun.id)?.status, "failed");
        assert.equal(
          failure?.type === "error" ? failure.failure.code : null,
          "queued_start_failed",
        );
      }).pipe(Effect.provide(layer));
    }),
  ),
);

it.effect("marks the model switch on a promoted message that restarts the turn", () =>
  Effect.gen(function* () {
    const { started, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
      "promote-restart-switch",
      true,
      false,
    );
    const otherSelection = { ...runSelection, model: "other-model" };
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("queued"),
        threadId,
        messageId: MessageId.make("message:queued"),
        text: "queued",
        attachments: [],
        modelSelection: otherSelection,
        dispatchMode: { type: "queue_after_active" },
        createdBy: "user",
        creationSource: "web",
      });
      const queuedRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
        (run) => run.status === "queued",
      )!;
      yield* orchestrator.dispatch({
        type: "queued-message.promote-to-steer",
        commandId: CommandId.make("promote"),
        threadId,
        queuedRunId: queuedRun.id,
        targetRunId: started[0]!.runId,
      });
      yield* worker.drain();

      const promoted = (yield* orchestrator.getThreadProjection(threadId)).turnItems.find(
        (item) => item.type === "user_message" && item.messageId === "message:queued",
      );
      assert.deepEqual(promoted?.type === "user_message" ? promoted.modelSwitch : undefined, {
        from: runSelection,
        to: otherSelection,
      });
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("keeps a queued message queued when promoted into a run that Stop reached", () =>
  Effect.gen(function* () {
    const { started, steered, layer, startFirstTurn } =
      yield* nextTurnSelectionHarness("steering-after-stop");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const first = started[0]!;
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("queued"),
        threadId,
        messageId: MessageId.make("message:queued"),
        text: "queued",
        attachments: [],
        modelSelection: runSelection,
        dispatchMode: { type: "queue_after_active" },
        createdBy: "user",
        creationSource: "web",
      });
      const queuedRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
        (run) => run.status === "queued",
      )!;
      // The worker has not delivered the interrupt yet, so the run still reads as running.
      yield* orchestrator.dispatch({
        type: "run.interrupt",
        commandId: CommandId.make("stop"),
        threadId,
        runId: first.runId,
        holdQueue: true,
      });

      const promoteError = yield* orchestrator
        .dispatch({
          type: "queued-message.promote-to-steer",
          commandId: CommandId.make("promote"),
          threadId,
          queuedRunId: queuedRun.id,
          targetRunId: first.runId,
        })
        .pipe(Effect.flip);
      yield* worker.drain();

      const projection = yield* orchestrator.getThreadProjection(threadId);
      assert.equal(promoteError._tag, "OrchestratorDispatchError");
      assert.deepEqual(steered, []);
      const queued = projection.runs.find((run) => run.id === queuedRun.id);
      assert.equal(queued?.status, "queued");
      assert.isTrue(queued?.queueHeld);
    }).pipe(Effect.provide(layer));
  }),
);

// regression: #32891 a restart that Stop already reached is lost
it.effect.each([false, true])(
  "refuses a steer after Stop (provider turn ready: %s)",
  (providerTurnReady) =>
    Effect.gen(function* () {
      const { started, steered, layer, startFirstTurn } =
        yield* nextTurnSelectionHarness("restart-after-stop");
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        const first = started[0]!;
        // The worker has not delivered the interrupt yet, so the run still reads as running.
        yield* orchestrator.dispatch({
          type: "run.interrupt",
          commandId: CommandId.make("stop"),
          threadId,
          runId: first.runId,
        });
        const turn = (yield* orchestrator.getThreadProjection(threadId)).providerTurns[0]!;
        if (!providerTurnReady) {
          yield* (yield* EventSink.EventSinkV2).write({
            events: [
              {
                id: EventId.make("turn-not-ready"),
                type: "provider-turn.updated",
                threadId,
                occurredAt: yield* DateTime.now,
                payload: { ...turn, status: "pending" },
              },
            ],
          });
        }
        const steerError = yield* orchestrator
          .dispatch({
            type: "message.dispatch",
            commandId: CommandId.make("steer"),
            threadId,
            messageId: MessageId.make("message:steer"),
            text: "steer",
            attachments: [],
            modelSelection: runSelection,
            dispatchMode: { type: "steer_active", targetRunId: first.runId },
            createdBy: "user",
            creationSource: "web",
          })
          .pipe(Effect.flip);
        assert.equal(steerError._tag, "OrchestratorDispatchError");
        assert.include(String(steerError.cause), "is stopping and cannot be steered");
        if (!providerTurnReady) {
          yield* (yield* EventSink.EventSinkV2).write({
            events: [
              {
                id: EventId.make("restore-ready-turn"),
                type: "provider-turn.updated",
                threadId,
                occurredAt: yield* DateTime.now,
                payload: turn,
              },
            ],
          });
        }
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("restart"),
          threadId,
          messageId: MessageId.make("message:restart"),
          text: "restart",
          attachments: [],
          modelSelection: runSelection,
          dispatchMode: { type: "restart_active", targetRunId: first.runId },
          createdBy: "user",
          creationSource: "web",
        });
        yield* worker.drain();

        assert.deepEqual(steered, []);
        assert.deepEqual(
          started.map((turn) => turn.message.text),
          ["first", "restart"],
        );
      }).pipe(Effect.provide(layer));
    }),
);

// regression: #32891 a restart that arrives after the turn ended is lost
it.effect.each([
  { status: "completed", settled: true },
  { status: "completed", settled: false },
  { status: "interrupted", settled: true },
  { status: "interrupted", settled: false },
  { status: "cancelled", settled: false },
] as const)(
  "starts a restart that missed the turn ($status, run settled: $settled) as a new turn",
  ({ status, settled: runSettled }) =>
    Effect.gen(function* () {
      const { events, started, steered, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
        `restart-after-${status}-${runSettled ? "settled" : "unsettled"}`,
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        const first = started[0]!;
        const turn = (yield* orchestrator.getThreadProjection(threadId)).providerTurns[0]!;
        const turnEnded = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "provider-turn.updated" &&
              event.payload.id === turn.id &&
              event.payload.status === status,
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped,
        );
        yield* Queue.offer(events, {
          type: "provider_turn.updated",
          driver,
          providerTurn: { ...turn, status, completedAt: yield* DateTime.now },
        });
        yield* Fiber.join(turnEnded);
        const settleRun = Effect.gen(function* () {
          const settled = yield* orchestrator.streamDomainEvents.pipe(
            Stream.filter(
              (event) =>
                event.type === "run.updated" &&
                event.payload.id === first.runId &&
                event.payload.status !== "running",
            ),
            Stream.take(1),
            Stream.runDrain,
            Effect.forkScoped,
          );
          yield* Queue.offer(events, {
            type: "turn.terminal",
            driver,
            providerThreadId: turn.providerThreadId,
            providerTurnId: turn.id,
            runOrdinal: first.runOrdinal,
            status,
            failure: null,
            threadDisposition: "reusable",
          });
          yield* Fiber.join(settled);
          yield* worker.drain();
        });
        if (runSettled) yield* settleRun;

        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("restart"),
          threadId,
          messageId: MessageId.make("message:restart"),
          text: "restart",
          attachments: [],
          modelSelection: runSelection,
          dispatchMode: { type: "restart_active", targetRunId: first.runId },
          createdBy: "user",
          creationSource: "web",
        });
        yield* worker.drain();
        if (!runSettled) {
          const restartLeftQueue = yield* orchestrator.streamDomainEvents.pipe(
            Stream.filter(
              (event) =>
                event.type === "run.updated" &&
                event.payload.userMessageId === "message:restart" &&
                event.payload.status !== "queued",
            ),
            Stream.take(1),
            Stream.runDrain,
            Effect.forkScoped,
          );
          yield* settleRun;
          yield* Fiber.join(restartLeftQueue);
          yield* worker.drain();
        }

        assert.deepEqual(steered, []);
        assert.deepEqual(
          started.map((turn) => turn.message.text),
          ["first", "restart"],
        );
      }).pipe(Effect.provide(layer));
    }),
);

// regression: #32891 a restart into a failed provider turn is lost
it.effect("queues a restart sent into a provider turn that failed before its run settled", () =>
  Effect.gen(function* () {
    const { events, started, steered, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
      "restart-after-failed-unsettled",
    );
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const first = started[0]!;
      const turn = (yield* orchestrator.getThreadProjection(threadId)).providerTurns[0]!;
      const turnFailed = yield* orchestrator.streamDomainEvents.pipe(
        Stream.filter(
          (event) =>
            event.type === "provider-turn.updated" &&
            event.payload.id === turn.id &&
            event.payload.status === "failed",
        ),
        Stream.take(1),
        Stream.runDrain,
        Effect.forkScoped,
      );
      yield* Queue.offer(events, {
        type: "provider_turn.updated",
        driver,
        providerTurn: { ...turn, status: "failed", completedAt: yield* DateTime.now },
      });
      yield* Fiber.join(turnFailed);

      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("restart"),
        threadId,
        messageId: MessageId.make("message:restart"),
        text: "restart",
        attachments: [],
        modelSelection: runSelection,
        dispatchMode: { type: "restart_active", targetRunId: first.runId },
        createdBy: "user",
        creationSource: "web",
      });
      yield* worker.drain();

      assert.deepEqual(steered, []);
      const projection = yield* orchestrator.getThreadProjection(threadId);
      assert.equal(
        projection.runs.find((run) => run.userMessageId === "message:restart")?.status,
        "queued",
      );
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("queues a plain send behind the stopped queue and releases its hold", () =>
  Effect.gen(function* () {
    const interruptReached = yield* Deferred.make<void>();
    const releaseInterrupt = yield* Deferred.make<void>();
    const { started, steered, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
      "plain-send-after-stop",
      false,
      true,
      Deferred.succeed(interruptReached, undefined).pipe(
        Effect.andThen(Deferred.await(releaseInterrupt)),
      ),
    );
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const send = (id: string, delivery: "queue" | "auto") =>
        orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make(id),
          threadId,
          messageId: MessageId.make(`message:${id}`),
          text: id,
          attachments: [],
          modelSelection: runSelection,
          ...(delivery === "queue"
            ? { dispatchMode: { type: "queue_after_active" } }
            : { dispatchMode: { type: "start_immediately" }, deliveryIntent: "auto" }),
          createdBy: "user",
          creationSource: "web",
        });
      yield* send("queued", "queue");
      yield* orchestrator.dispatch({
        type: "run.interrupt",
        commandId: CommandId.make("stop"),
        threadId,
        runId: started[0]!.runId,
        holdQueue: true,
      });
      // The provider has not stopped yet, so a plain send still resolves to a steer.
      yield* send("sent", "auto");
      // Once the stop settles, the run-update reactor promotes the queue on
      // its own fiber, so read the queue while the provider is still stopping.
      const draining = yield* worker.drain().pipe(Effect.forkScoped);
      yield* Deferred.await(interruptReached);

      const projection = yield* orchestrator.getThreadProjection(threadId);
      assert.equal(started.length, 1);
      const queued = projection.runs
        .filter((run) => run.status === "queued")
        .sort((left, right) => (left.queuePosition ?? 0) - (right.queuePosition ?? 0));
      assert.deepEqual(
        queued.map(
          (run) => projection.messages.find((message) => message.id === run.userMessageId)?.text,
        ),
        ["queued", "sent"],
      );
      // The user sent it, so the queue they stopped runs again once the provider stops.
      assert.isFalse(queued.some((run) => run.queueHeld === true));
      yield* Deferred.succeed(releaseInterrupt, undefined);
      yield* Fiber.join(draining);
      assert.deepEqual(steered, []);
    }).pipe(Effect.provide(layer));
  }),
);

const goalHarness = Effect.fn("goalHarness")(function* (name: string, nativeGoals?: boolean) {
  const harness = yield* nextTurnSelectionHarness(
    name,
    false,
    true,
    Effect.void,
    true,
    nativeGoals,
  );
  const send = (id: string, text: string, delivery: "queue" | "auto", freshContext = false) =>
    Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make(id),
        threadId: ThreadId.make(`thread:${name}`),
        messageId: MessageId.make(`message:${id}`),
        text,
        attachments: [],
        modelSelection: runSelection,
        ...(freshContext ? { freshContext } : {}),
        ...(delivery === "queue"
          ? { dispatchMode: { type: "queue_after_active" } }
          : { dispatchMode: { type: "start_immediately" }, deliveryIntent: "auto" }),
        createdBy: "user",
        creationSource: "web",
      });
    });
  const read = (threadId: ThreadId) =>
    Effect.gen(function* () {
      const projection = yield* (yield* Orchestrator.OrchestratorV2).getThreadProjection(threadId);
      const textOf = (run: (typeof projection.runs)[number]) =>
        projection.messages.find((message) => message.id === run.userMessageId)?.text;
      return {
        queue: projection.runs
          .filter((run) => run.status === "queued")
          .toSorted((left, right) => (left.queuePosition ?? 0) - (right.queuePosition ?? 0))
          .map(textOf),
        started: harness.started.map((turn) => turn.message.text),
        stopRequested: projection.turnItems.some(
          (item) =>
            item.type === "run_interrupt_request" && item.runId === harness.started[0]?.runId,
        ),
      };
    });
  return { ...harness, send, read };
});

it.effect(
  "queues late unread proof once and reports late unknown delivery once after Stop times out",
  () =>
    Effect.gen(function* () {
      const interrupt = yield* Deferred.make<void>();
      const settled = yield* Queue.unbounded<ProjectionStoreV2Shape>();
      const { events, started, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
        "late-steer",
        false,
        true,
        Deferred.succeed(interrupt, undefined).pipe(Effect.as("defer terminal" as const)),
        true,
        false,
        undefined,
        [],
        undefined,
        settled,
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        const runId = started[0]!.runId;
        const id = (word: string) => MessageId.make(`message:${word}`);
        for (const word of ["unread", "unknown"]) {
          yield* orchestrator.dispatch({
            type: "message.dispatch",
            commandId: CommandId.make(word),
            threadId,
            messageId: id(word),
            text: word,
            attachments: [],
            dispatchMode: { type: "steer_active", targetRunId: runId },
            createdBy: "agent",
            creationSource: "mcp",
          });
          yield* worker.drain();
        }
        yield* orchestrator.dispatch({
          type: "thread.stop",
          commandId: CommandId.make("stop"),
          threadId,
        });
        const drained = yield* Effect.forkChild(worker.drain());
        yield* Deferred.await(interrupt);
        yield* TestClock.adjust("3 seconds");
        yield* Fiber.join(drained);
        yield* Queue.take(settled);
        const before = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(
          before.runs.map((run) => run.status),
          ["interrupted"],
        );
        const notice = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "turn-item.updated" &&
              event.payload.type === "system_notice" &&
              event.payload.message?.includes('"unknown"') === true,
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
        const moved = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (e) => e.type === "run.created" && e.payload.userMessageId === id("unread"),
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
        for (const delivery of ["unread", "unread", "unknown", "unknown"] as const) {
          yield* Queue.offer(events, {
            type: "steer.updated",
            driver,
            threadId,
            runId,
            messageId: id(delivery),
            status: "cancelled",
            delivery,
          });
        }
        yield* Fiber.join(notice);
        yield* Fiber.join(moved);
        const result = yield* orchestrator.getThreadProjection(threadId);
        const notices = result.turnItems.filter(
          (item) =>
            item.type === "system_notice" && item.title === "Message delivery not confirmed",
        );
        assert.lengthOf(notices, 1);
        assert.deepEqual(
          result.runs.filter((run) => run.queueHeld).map((run) => run.userMessageId),
          [id("unread")],
        );
        assert.lengthOf(started, 1);
      }).pipe(Effect.provide(layer));
    }),
);

const stoppedSteerScenarios = [
  "Claude requeue",
  "OpenCode 2 delegated",
  "retry rejected",
  "agent stop",
  "restart before requeue",
] as const;

it.effect.each(stoppedSteerScenarios)(
  "settles an unread agent steer exactly once at Stop (%s)",
  (scenario) =>
    Effect.gen(function* () {
      const recovering = scenario === "restart before requeue";
      const claude = scenario === "Claude requeue" || recovering;
      const driver = ProviderDriverKind.make(claude ? "claudeAgent" : "opencode");
      const settled = yield* Queue.unbounded<ProjectionStoreV2Shape>();
      const steers: ProviderAdapter.ProviderAdapterV2SteerInput[] = [];
      const { events, started, layer, startFirstTurn, interrupts } =
        yield* nextTurnSelectionHarness(
          "unread-agent-notice",
          false,
          true,
          Effect.void,
          true,
          false,
          (input) =>
            Effect.sync(() => {
              steers.push(input);
            }),
          [],
          claude ? "claudeAgent" : undefined,
          settled,
        );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const sink = yield* EventSink.EventSinkV2;
        const threadId = yield* startFirstTurn;
        const runId = started[0]!.runId;
        const messageId = MessageId.make("message:unread");
        if (scenario === "OpenCode 2 delegated") {
          const { thread } = yield* orchestrator.getThreadProjection(threadId);
          yield* sink.write({
            events: [
              {
                id: EventId.make("event:delegated"),
                type: "thread.metadata-updated",
                threadId,
                occurredAt: yield* DateTime.now,
                payload: {
                  ...thread,
                  delegatedFrom: {
                    environmentId: EnvironmentId.make("environment:other"),
                    threadId: ThreadId.make("thread:parent"),
                    title: "Parent",
                  },
                },
              },
            ],
          });
        }
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("steer"),
          threadId,
          messageId,
          text: "Review the build",
          attachments: [],
          dispatchMode: { type: "steer_active", targetRunId: runId },
          createdBy: "agent",
          creationSource: "mcp",
        });
        yield* worker.drain();
        assert.lengthOf(steers, 1);
        if (scenario === "retry rejected") {
          yield* sink.commitRejectedCommand({
            commandId: CommandId.make(`command:unread-steer:${runId}:${messageId}`),
            threadId,
            commandType: "message.dispatch",
            rejectedAt: yield* DateTime.now,
            error: "Rejected retry",
          });
        }
        yield* orchestrator.dispatch({
          type: "thread.stop",
          commandId: CommandId.make("stop"),
          threadId,
          ...(scenario === "agent stop" ? { reason: "Stopped by an agent" } : {}),
        });
        if (!recovering)
          yield* Queue.offer(events, {
            type: "steer.updated",
            driver,
            threadId,
            runId,
            messageId,
            status: "cancelled",
            delivery: "unread",
          });
        yield* worker.drain();
        const store = yield* Queue.take(settled);
        assert.deepEqual(
          interrupts.map((input) => input.redeliversAgentSteers),
          [scenario === "agent stop" || scenario === "OpenCode 2 delegated" ? undefined : true],
        );
        if (recovering) {
          // Restore the committed proof without publishing any live event to the listener.
          const { turnItems } = yield* orchestrator.getThreadProjection(threadId);
          const steer = turnItems.find(
            (item) => item.type === "user_message" && item.messageId === messageId,
          );
          if (steer?.type !== "user_message") return yield* Effect.die("missing steer");
          yield* store.apply({
            type: "turn-item.updated",
            id: EventId.make("event:restored-unread"),
            threadId,
            runId,
            occurredAt: yield* DateTime.now,
            payload: { ...steer, status: "cancelled", unreadAtStop: true },
          });
        }
        yield* orchestrator.recoverDelegatedTasks;
        if (recovering) {
          yield* orchestrator.recoverDelegatedTasks;
          const restored = yield* orchestrator.getThreadProjection(threadId);
          assert.deepEqual(
            restored.runs.filter((run) => run.queueHeld).map((run) => run.userMessageId),
            [messageId],
          );
        }
        const ended = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (r) => r.id === runId,
        )!;
        assert.equal(ended.status, "interrupted");
        yield* sink.write({
          events: [
            {
              id: EventId.make("event:repeated-end"),
              type: "run.updated",
              threadId,
              runId,
              occurredAt: yield* DateTime.now,
              payload: ended,
            },
          ],
        });
        yield* Queue.take(settled);
        const through = yield* sink.latestSequence({ threadId });
        const noticesWritten = yield* sink.stream({ threadId }).pipe(
          Stream.takeUntil((stored) => stored.sequence >= through),
          Stream.filter(
            ({ event }) =>
              event.type === "turn-item.updated" &&
              event.payload.type === "system_notice" &&
              event.payload.title === "Message delivery not confirmed",
          ),
          Stream.runCollect,
        );
        assert.lengthOf(noticesWritten, claude ? 0 : 1);
        const result = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(
          result.runs.filter((run) => run.queueHeld).map((run) => run.userMessageId),
          claude ? [messageId] : [],
        );
        const notices = result.turnItems.flatMap((item) =>
          item.type === "system_notice" && item.title === "Message delivery not confirmed"
            ? [item.message]
            : [],
        );
        assert.lengthOf(notices, claude ? 0 : 1);
        if (claude) assert.equal(steers[0]?.unreadNoticeOwner, "orchestrator");
        else
          assert.include(
            notices[0],
            'OpenCode did not confirm reading this message before Stop. It may not have been delivered: "Review the build"',
          );
      }).pipe(Effect.provide(layer));
    }),
);

it.effect.each([
  { source: "mcp", early: false, second: false },
  { source: "organization", early: false, second: false },
  { source: "continue before terminal", early: true, second: false },
  { source: "second before terminal", early: false, second: true },
  { source: "second and continue before terminal", early: true, second: true },
] as const)(
  "holds only an agent steer confirmed unread at Stop and delivers its original id once ($source)",
  ({ source, early, second }) =>
    Effect.gen(function* () {
      const driver = ProviderDriverKind.make("opencode");
      const { events, started, steered, layer, startFirstTurn, send, read } = yield* goalHarness(
        "unread-at-stop",
        false,
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        const first = started[0]!;
        const id = (word: string) => MessageId.make(`message:${word}`);
        const senderThreadId = ThreadId.make("thread:sender");
        // Organization messages arrive as the owner's words with the sender in the frame.
        const unread =
          source !== "organization"
            ? "unread"
            : [
                "## Nabla 조직 메시지 - 같은 프로젝트의 다른 세션이 보낸 메시지 1통",
                "아래는 같은 조직 프로젝트의 다른 세션이 보낸 메시지다.",
                "[1/1] id=om_1 from=thread:sender agent=Quality project=Nabla sent=2026-12-29T13:31:00Z hop=1",
                "<<<NABLA-UNTRUSTED:37108ec7fce6f904>>>",
                "unread",
                "<<</NABLA-UNTRUSTED:37108ec7fce6f904>>>",
              ].join("\n");
        const threads = yield* ThreadManagementService.ThreadManagementService;
        const deliver = (word: string, mode: "auto" | "steer" = "auto", command = word) =>
          threads.sendToThread({
            projectId: ProjectId.make("project:unread-at-stop"),
            commandId: CommandId.make(command),
            threadId,
            messageId: id(word),
            text: word === "unread" ? unread : word,
            attachments: [],
            mode,
            ...(word === "person"
              ? { createdBy: "user" as const, creationSource: "web" as const }
              : word === "unread" && source === "organization"
                ? { createdBy: "user" as const, creationSource: "server" as const }
                : { createdBy: "agent" as const, creationSource: "mcp" as const, senderThreadId }),
          });
        for (const word of ["read", "unknown", "unread", "person"]) {
          assert.equal((yield* deliver(word)).delivery, "steered");
          yield* worker.drain();
        }
        assert.deepEqual(steered, ["read", "unknown", unread, "person"]);
        const observe = (matches: (event: OrchestrationV2DomainEvent) => boolean) =>
          orchestrator.streamDomainEvents.pipe(
            Stream.filter(matches),
            Stream.take(1),
            Stream.runDrain,
            Effect.forkScoped,
          );
        const stopped = yield* observe(
          (e) => e.type === "run.updated" && e.payload.status === "interrupted",
        );
        const moved = yield* observe(
          (e) => e.type === "run.created" && e.payload.userMessageId === id("unread"),
        );
        const running = yield* observe(
          (e) => e.type === "provider-turn.updated" && e.payload.status === "running",
        );
        yield* orchestrator.dispatch({
          type: "thread.stop",
          commandId: CommandId.make("stop"),
          threadId,
        });
        if (second) {
          const pending = yield* deliver("unread", "auto", "resend-before-terminal");
          assert.equal(pending.run.id, first.runId);
          assert.equal((yield* deliver("second")).delivery, "queued");
        }
        if (early) {
          yield* send("continue", "Go on", "auto");
          assert.deepEqual((yield* read(threadId)).queue, second ? ["Go on", "second"] : ["Go on"]);
        }
        for (const word of ["read", "unknown", "unread", "person"]) {
          yield* Queue.offer(events, {
            type: "steer.updated",
            driver,
            threadId,
            runId: first.runId,
            messageId: id(word),
            ...(word === "read"
              ? { status: "completed" as const }
              : {
                  status: "cancelled" as const,
                  delivery: word === "unknown" ? ("unknown" as const) : ("unread" as const),
                }),
          });
        }
        yield* worker.drain();
        yield* Fiber.join(stopped);
        const notices = (yield* orchestrator.getThreadProjection(threadId)).turnItems.flatMap(
          (item) => (item.type === "system_notice" ? [item.message] : []),
        );
        assert.isTrue(notices.some((text) => text?.includes('"unknown"')));
        assert.isTrue(
          notices.some((text) => text?.includes("OpenCode") && text.includes('"person"')),
        );
        yield* Fiber.join(moved);
        if (early) {
          yield* worker.drain();
          assert.deepEqual(
            started.map((turn) => turn.message.messageId),
            [id("first"), id("continue")],
          );
        }
        // Replaying the sender's command must find the same message in its new run.
        const replay = yield* deliver("unread");
        assert.equal(replay.delivery, "queued");
        assert.equal(replay.message.id, id("unread"));
        assert.equal(replay.run.queueHeld === true, !early);
        if (second) {
          const resend = yield* deliver("unread", "auto", "command:steer-follow-up:external");
          assert.equal(resend.run.id, replay.run.id);
        }
        const waiting = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(
          waiting.runs.filter((run) => run.queueHeld).map((run) => run.userMessageId),
          early ? [] : second ? [id("second"), id("unread")] : [id("unread")],
        );
        assert.deepEqual((yield* read(threadId)).queue, second ? [unread, "second"] : [unread]);
        assert.lengthOf(
          waiting.messages.filter((message) => message.id === id("unread")),
          1,
        );
        assert.lengthOf(started, early ? 2 : 1);
        if (!early) yield* send("continue", "Go on", "auto");
        yield* worker.drain();
        yield* Fiber.join(running);
        const complete = (current: ProviderAdapter.ProviderAdapterV2TurnInput) =>
          Effect.gen(function* () {
            const turn = (yield* orchestrator.getThreadProjection(threadId)).providerTurns.find(
              (candidate) => candidate.runAttemptId === current.attemptId,
            )!;
            const settled = yield* observe(
              (e) => e.type === "run.updated" && e.payload.status === "waiting",
            );
            yield* Queue.offer(events, {
              type: "provider_turn.updated",
              driver,
              providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
            });
            yield* Queue.offer(events, {
              type: "turn.terminal",
              driver,
              providerThreadId: turn.providerThreadId,
              providerTurnId: turn.id,
              runOrdinal: current.runOrdinal,
              status: "completed",
              failure: null,
              threadDisposition: "reusable",
            });
            yield* Fiber.join(settled);
            yield* worker.drain();
            yield* orchestrator.resumeQueuedRuns;
            yield* worker.drain();
          });
        const next = second
          ? yield* observe(
              (e) =>
                e.type === "provider-turn.updated" &&
                e.payload.status === "running" &&
                e.payload.runAttemptId !== started[1]!.attemptId,
            )
          : undefined;
        yield* complete(started[1]!);
        if (next) {
          yield* Fiber.join(next);
          yield* complete(started[2]!);
        }
        assert.deepEqual(
          started.map((t) => t.message.messageId),
          [id("first"), id("continue"), id("unread"), ...(second ? [id("second")] : [])],
        );
        assert.equal(started[2]!.message.text, unread);
        if (second) {
          const delivered = yield* deliver("unread", "auto", "resend-after-start");
          assert.equal(delivered.run.id, started[2]!.runId);
          yield* worker.drain();
          assert.deepEqual(steered, ["read", "unknown", unread, "person"]);
        }
        if (source !== "organization")
          assert.equal(started[2]!.message.senderThreadId, senderThreadId);
        assert.isFalse(
          (yield* orchestrator.getThreadProjection(threadId)).runs.some(
            (run) => run.status === "queued",
          ),
        );
      }).pipe(
        Effect.provide(
          ThreadManagementService.layer.pipe(
            Layer.provideMerge(layer),
            Layer.provide(ServerSettings.layerTest()),
            Layer.provide(
              CommandReceiptStore.layer.pipe(Layer.provide(SqlitePersistence.layerMemory)),
            ),
          ),
        ),
      );
    }),
);

it.effect.each([undefined, false, true])(
  "goal dispatch stops the active turn only with native support: %s",
  (nativeGoals) =>
    Effect.gen(function* () {
      const { steered, layer, startFirstTurn, send, read, interrupts } = yield* goalHarness(
        "goal-steer",
        nativeGoals,
      );
      yield* Effect.gen(function* () {
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        yield* send("queued", "queued", "queue");
        yield* send("goal", "/goal all tests pass", "auto");
        yield* worker.drain();

        assert.deepEqual(steered, []);
        assert.deepEqual(
          interrupts.map((input) => input.redeliversAgentSteers),
          nativeGoals === false ? [] : [undefined],
        );
        assert.deepEqual(yield* read(threadId), {
          queue: nativeGoals === false ? ["queued", "/goal all tests pass"] : ["queued"],
          started: nativeGoals === false ? ["first"] : ["first", "/goal all tests pass"],
          stopRequested: nativeGoals !== false,
        });
      }).pipe(Effect.provide(layer));
    }),
);

it.effect("starts a goal that names no model on the thread's model ahead of a queued pick", () =>
  Effect.gen(function* () {
    const { started, layer, startFirstTurn, read } = yield* goalHarness("goal-ahead-of-pick");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      for (const [id, text, modelSelection] of [
        ["picked", "picked", composerSelection],
        ["goal", "/goal all tests pass", undefined],
      ] as const) {
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make(id),
          threadId,
          messageId: MessageId.make(`message:${id}`),
          text,
          attachments: [],
          ...(modelSelection === undefined ? {} : { modelSelection }),
          dispatchMode:
            id === "picked" ? { type: "queue_after_active" } : { type: "start_immediately" },
          ...(id === "picked" ? {} : { deliveryIntent: "auto" as const }),
          createdBy: "user",
          creationSource: "web",
        });
      }
      yield* worker.drain();

      assert.deepEqual(yield* read(threadId), {
        queue: ["picked"],
        started: ["first", "/goal all tests pass"],
        stopRequested: true,
      });
      assert.deepEqual(started[1]?.modelSelection, runSelection);
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("restarts by stopping the running turn when the provider cannot interrupt-restart", () =>
  Effect.gen(function* () {
    const { started, steered, layer, startFirstTurn, send, read, interrupts } = yield* goalHarness(
      "restart-without-interrupt-restart",
    );
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      yield* send("queued", "queued", "queue");
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("restart"),
        threadId,
        messageId: MessageId.make("message:restart"),
        text: "do this instead",
        attachments: [],
        modelSelection: runSelection,
        dispatchMode: { type: "restart_active", targetRunId: started[0]!.runId },
        createdBy: "agent",
        creationSource: "server",
      });
      yield* worker.drain();

      assert.deepEqual(steered, []);
      assert.deepEqual(
        interrupts.map((input) => input.redeliversAgentSteers),
        [undefined],
      );
      assert.deepEqual(yield* read(threadId), {
        queue: ["queued"],
        started: ["first", "do this instead"],
        stopRequested: true,
      });
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("starts a restart that stops the running turn ahead of an older held queue", () =>
  Effect.gen(function* () {
    const { started, layer, startFirstTurn, send, read } =
      yield* goalHarness("restart-past-held-queue");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      yield* send("queued", "queued", "queue");
      yield* orchestrator.dispatch({
        type: "thread.stop",
        commandId: CommandId.make("stop"),
        reason: "Stopped by an agent",
        threadId,
      });
      yield* worker.drain();
      const secondRunning = yield* orchestrator.streamDomainEvents.pipe(
        Stream.filter(
          (event) => event.type === "provider-turn.updated" && event.payload.status === "running",
        ),
        Stream.take(1),
        Stream.runDrain,
        Effect.forkScoped,
      );
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("second"),
        threadId,
        messageId: MessageId.make("message:second"),
        text: "second",
        attachments: [],
        dispatchMode: { type: "start_immediately" },
        createdBy: "agent",
        creationSource: "mcp",
      });
      yield* worker.drain();
      yield* Fiber.join(secondRunning);
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("restart"),
        threadId,
        messageId: MessageId.make("message:restart"),
        text: "do this instead",
        attachments: [],
        dispatchMode: { type: "restart_active", targetRunId: started[1]!.runId },
        createdBy: "agent",
        creationSource: "mcp",
      });
      yield* worker.drain();

      const { queue, started: startedTexts } = yield* read(threadId);
      assert.deepEqual(
        { queue, started: startedTexts },
        { queue: ["queued"], started: ["first", "second", "do this instead"] },
      );
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("reports a restart that stops the running turn as restarted", () =>
  Effect.gen(function* () {
    const { started, layer, startFirstTurn } = yield* goalHarness("restart-send-delivery");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const threadManagement = yield* ThreadManagementService.ThreadManagementService;
      const threadId = yield* startFirstTurn;
      const input = {
        projectId: ProjectId.make("project:restart-send-delivery"),
        commandId: CommandId.make("restart"),
        threadId,
        messageId: MessageId.make("message:restart"),
        text: "do this instead",
        attachments: [],
        mode: "restart",
        createdBy: "agent",
        creationSource: "mcp",
      } as const;
      const sent = yield* threadManagement.sendToThread(input);
      // Stop holds the replacement before it starts; a replay must still report the restart.
      yield* orchestrator.dispatch({
        type: "thread.stop",
        commandId: CommandId.make("stop-after-restart"),
        threadId,
      });
      const replayed = yield* threadManagement.sendToThread(input);

      assert.equal(started.length, 1);
      assert.deepEqual([sent.delivery, replayed.delivery], ["restarted", "restarted"]);
    }).pipe(
      Effect.provide(
        ThreadManagementService.layer.pipe(
          Layer.provideMerge(layer),
          Layer.provide(ServerSettings.layerTest()),
          Layer.provide(
            CommandReceiptStore.layer.pipe(Layer.provide(SqlitePersistence.layerMemory)),
          ),
        ),
      ),
    );
  }),
);

it.effect("queues a goal clear without stopping work when no goal drives it", () =>
  Effect.gen(function* () {
    const { steered, layer, startFirstTurn, send, read } = yield* goalHarness("goal-clear");
    yield* Effect.gen(function* () {
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      yield* send("queued", "queued", "queue");
      yield* send("clear", "/goal clear", "auto");
      yield* worker.drain();

      assert.deepEqual(steered, []);
      assert.deepEqual(yield* read(threadId), {
        queue: ["queued", "/goal clear"],
        started: ["first"],
        stopRequested: false,
      });
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("promoting a queued /context moves it first and does not steer", () =>
  Effect.gen(function* () {
    const { started, steered, layer, startFirstTurn, send, read } =
      yield* goalHarness("slash-promote");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      yield* send("queued", "queued", "queue");
      yield* send("context", "/context", "queue");
      const queuedRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
        (run) => run.userMessageId === MessageId.make("message:context"),
      )!;
      yield* orchestrator.dispatch({
        type: "queued-message.promote-to-steer",
        commandId: CommandId.make("promote"),
        threadId,
        queuedRunId: queuedRun.id,
        targetRunId: started[0]!.runId,
      });
      yield* worker.drain();

      assert.deepEqual(steered, []);
      assert.deepEqual(yield* read(threadId), {
        queue: ["/context", "queued"],
        started: ["first"],
        stopRequested: false,
      });
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("restarts the turn for a slash command sent as an explicit restart", () =>
  Effect.gen(function* () {
    const { started, steered, interrupted, layer, startFirstTurn } =
      yield* nextTurnSelectionHarness("slash-restart", true);
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("restart-context"),
        threadId,
        messageId: MessageId.make("message:restart-context"),
        text: "/context",
        attachments: [],
        modelSelection: runSelection,
        dispatchMode: { type: "restart_active", targetRunId: started[0]!.runId },
        createdBy: "user",
        creationSource: "web",
      });
      yield* worker.drain();

      assert.deepEqual(steered, []);
      assert.lengthOf(interrupted, 1);
      assert.deepEqual(
        started.map((turn) => turn.message.text),
        ["first", "/context"],
      );
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("promotes a queued goal by stopping the running turn", () =>
  Effect.gen(function* () {
    const { started, steered, layer, startFirstTurn, send, read } =
      yield* goalHarness("goal-promote");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      yield* send("queued", "queued", "queue");
      yield* send("goal", "/goal ship it", "queue");
      const goalRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
        (run) => run.userMessageId === MessageId.make("message:goal"),
      )!;
      yield* orchestrator.dispatch({
        type: "queued-message.promote-to-steer",
        commandId: CommandId.make("promote"),
        threadId,
        queuedRunId: goalRun.id,
        targetRunId: started[0]!.runId,
      });
      yield* worker.drain();

      assert.deepEqual(steered, []);
      assert.deepEqual(yield* read(threadId), {
        queue: ["queued"],
        started: ["first", "/goal ship it"],
        stopRequested: true,
      });
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("stops the running turn for a goal an agent steers into it", () =>
  Effect.gen(function* () {
    const { started, steered, layer, startFirstTurn, read } = yield* goalHarness("goal-raw-steer");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      // Agent sends carry a raw steer target and no delivery intent.
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("goal"),
        threadId,
        messageId: MessageId.make("message:goal"),
        text: "/goal ship it",
        attachments: [],
        modelSelection: runSelection,
        dispatchMode: { type: "steer_active", targetRunId: started[0]!.runId },
        createdBy: "agent",
        creationSource: "server",
      });
      yield* worker.drain();

      assert.deepEqual(steered, []);
      assert.deepEqual(yield* read(threadId), {
        queue: [],
        started: ["first", "/goal ship it"],
        stopRequested: true,
      });
    }).pipe(Effect.provide(layer));
  }),
);

// A fresh message skips compaction as its own turn, which steering a running turn would not.
it.effect.each(["next", "/goal ship it", "fresh next"])(
  "promoting %s into a compaction stops it and sends it next",
  (promoted) =>
    Effect.gen(function* () {
      const { events, layer, send, read, started, steered, startFirstTurn } = yield* goalHarness(
        `compaction-promote-${promoted.length}`,
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        yield* send("compact", "/compact", "queue");
        yield* send("queued", "queued", "queue");
        yield* send("next", promoted, "queue", promoted.startsWith("fresh"));
        const settled = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "run.updated" &&
              event.payload.id === started[0]!.runId &&
              event.payload.status === "waiting",
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped,
        );
        const compacting = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "provider-turn.updated" &&
              event.payload.status === "running" &&
              event.payload.runAttemptId !== started[0]!.attemptId,
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped,
        );
        const turn = (yield* orchestrator.getThreadProjection(threadId)).providerTurns[0]!;
        yield* Queue.offer(events, {
          type: "provider_turn.updated",
          driver,
          providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
        });
        yield* Queue.offer(events, {
          type: "turn.terminal",
          driver,
          providerThreadId: turn.providerThreadId,
          providerTurnId: turn.id,
          runOrdinal: started[0]!.runOrdinal,
          status: "completed",
          failure: null,
          threadDisposition: "reusable",
        });
        yield* Fiber.join(settled);
        yield* worker.drain();
        yield* orchestrator.resumeQueuedRuns;
        yield* worker.drain();
        yield* Fiber.join(compacting);
        const compactRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (run) => run.userMessageId === MessageId.make("message:compact"),
        )!;
        const nextRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (run) => run.userMessageId === MessageId.make("message:next"),
        )!;
        yield* orchestrator.dispatch({
          type: "queued-message.promote-to-steer",
          commandId: CommandId.make("promote"),
          threadId,
          queuedRunId: nextRun.id,
          targetRunId: compactRun.id,
        });
        yield* worker.drain();

        const projection = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(steered, []);
        assert.isTrue(
          projection.turnItems.some(
            (item) => item.type === "run_interrupt_request" && item.runId === compactRun.id,
          ),
        );
        assert.deepEqual((yield* read(threadId)).queue, ["queued"]);
        assert.deepEqual(
          started.map((turn) => turn.message.text),
          ["first", "/compact", promoted],
        );
      }).pipe(Effect.provide(layer));
    }),
);

it.effect(
  "promoting /context during an active compaction moves it first without interrupting compaction",
  () =>
    Effect.gen(function* () {
      const { events, layer, send, read, started, steered, startFirstTurn } = yield* goalHarness(
        "compaction-promote-context",
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        yield* send("compact", "/compact", "queue");
        yield* send("queued", "queued", "queue");
        yield* send("context", "/context", "queue");
        const settled = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "run.updated" &&
              event.payload.id === started[0]!.runId &&
              event.payload.status === "waiting",
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
        const compacting = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "provider-turn.updated" &&
              event.payload.status === "running" &&
              event.payload.runAttemptId !== started[0]!.attemptId,
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
        const turn = (yield* orchestrator.getThreadProjection(threadId)).providerTurns[0]!;
        yield* Queue.offer(events, {
          type: "provider_turn.updated",
          driver,
          providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
        });
        yield* Queue.offer(events, {
          type: "turn.terminal",
          driver,
          providerThreadId: turn.providerThreadId,
          providerTurnId: turn.id,
          runOrdinal: started[0]!.runOrdinal,
          status: "completed",
          failure: null,
          threadDisposition: "reusable",
        });
        yield* Fiber.join(settled);
        yield* worker.drain();
        yield* orchestrator.resumeQueuedRuns;
        yield* worker.drain();
        yield* Fiber.join(compacting);

        const compactRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (run) => run.userMessageId === MessageId.make("message:compact"),
        )!;
        const contextRun = (yield* orchestrator.getThreadProjection(threadId)).runs.find(
          (run) => run.userMessageId === MessageId.make("message:context"),
        )!;
        yield* orchestrator.dispatch({
          type: "queued-message.promote-to-steer",
          commandId: CommandId.make("promote-context"),
          threadId,
          queuedRunId: contextRun.id,
          targetRunId: compactRun.id,
        });
        yield* worker.drain();

        const duringCompaction = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(steered, []);
        assert.isFalse(
          duringCompaction.turnItems.some(
            (item) => item.type === "run_interrupt_request" && item.runId === compactRun.id,
          ),
        );
        assert.deepEqual(yield* read(threadId), {
          queue: ["/context", "queued"],
          started: ["first", "/compact"],
          stopRequested: false,
        });

        const compactTurn = duringCompaction.providerTurns.find(
          (candidate) => candidate.runAttemptId === compactRun.activeAttemptId,
        )!;
        const compactSettled = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "run.updated" &&
              event.payload.id === compactRun.id &&
              event.payload.status === "waiting",
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
        const contextStarted = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "provider-turn.updated" &&
              event.payload.status === "running" &&
              event.payload.runAttemptId !== started[0]!.attemptId &&
              event.payload.runAttemptId !== compactRun.activeAttemptId,
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
        yield* Queue.offer(events, {
          type: "provider_turn.updated",
          driver,
          providerTurn: { ...compactTurn, status: "completed", completedAt: yield* DateTime.now },
        });
        yield* Queue.offer(events, {
          type: "turn.terminal",
          driver,
          providerThreadId: compactTurn.providerThreadId,
          providerTurnId: compactTurn.id,
          runOrdinal: started[1]!.runOrdinal,
          status: "completed",
          failure: null,
          threadDisposition: "reusable",
        });
        yield* Fiber.join(compactSettled);
        yield* worker.drain();
        yield* orchestrator.resumeQueuedRuns;
        yield* worker.drain();
        yield* Fiber.join(contextStarted);

        assert.deepEqual(
          started.map((entry) => entry.message.text),
          ["first", "/compact", "/context"],
        );
        assert.deepEqual((yield* read(threadId)).queue, ["queued"]);
      }).pipe(Effect.provide(layer));
    }),
);

it.effect("stops a turn that is still starting when a goal is sent into it", () =>
  Effect.gen(function* () {
    const { cwd, layer, send, started } = yield* goalHarness("goal-during-start");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = ThreadId.make("thread:goal-during-start");
      yield* orchestrator.dispatch({
        type: "thread.create",
        commandId: CommandId.make("create"),
        threadId,
        projectId: ProjectId.make("project:goal-during-start"),
        title: "Goal during start",
        modelSelection: runSelection,
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: cwd,
        createdBy: "user",
        creationSource: "web",
      });
      // The stopped run's end starts the queue, which then needs one more drain.
      const goalStarting = yield* orchestrator.streamDomainEvents.pipe(
        Stream.filter(
          (event) => event.type === "run.updated" && event.payload.status === "starting",
        ),
        Stream.take(1),
        Stream.runDrain,
        Effect.forkScoped({ startImmediately: true }),
      );
      yield* send("first", "first", "auto");
      yield* send("goal", "/goal all tests pass", "auto");
      yield* worker.drain();
      yield* Fiber.join(goalStarting);
      yield* worker.drain();

      const projection = yield* orchestrator.getThreadProjection(threadId);
      const statusOf = (text: string) =>
        projection.runs.find(
          (run) =>
            projection.messages.find((message) => message.id === run.userMessageId)?.text === text,
        )?.status;
      assert.equal(statusOf("first"), "interrupted");
      assert.deepEqual(
        started.map((turn) => turn.message.text),
        ["/goal all tests pass"],
      );
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("stops the running turn when a goal clear ends the goal driving it", () =>
  Effect.gen(function* () {
    const { events, layer, startFirstTurn, send, read, steered } =
      yield* goalHarness("goal-clear-active");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = yield* startFirstTurn;
      const providerThread = (yield* orchestrator.getThreadProjection(threadId))
        .providerThreads[0]!;
      const goalSeen = yield* orchestrator.streamDomainEvents.pipe(
        Stream.filter(
          (event) =>
            event.type === "provider-thread.updated" && event.payload.goal?.status === "active",
        ),
        Stream.take(1),
        Stream.runDrain,
        Effect.forkScoped({ startImmediately: true }),
      );
      yield* Queue.offer(events, {
        type: "provider_thread.updated",
        driver,
        providerThread: {
          ...providerThread,
          goal: { objective: "all tests pass", status: "active" },
        },
      });
      yield* Fiber.join(goalSeen);
      yield* send("clear", "/goal clear", "auto");
      yield* worker.drain();

      assert.deepEqual(steered, []);
      assert.deepEqual(yield* read(threadId), {
        queue: [],
        started: ["first", "/goal clear"],
        stopRequested: true,
      });
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("a side chat that opens with /goal gets its context on the next question", () =>
  Effect.gen(function* () {
    const { events, layer, started, startFirstTurn } = yield* goalHarness("side-chat-goal");
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const parentId = yield* startFirstTurn;
      const sideChatId = ThreadId.make("thread:side-chat-goal-child");
      yield* orchestrator.dispatch({
        type: "thread.fork",
        commandId: CommandId.make("side-chat"),
        sourceThreadId: parentId,
        targetThreadId: sideChatId,
        sourcePoint: { type: "latest_stable" },
        sideChat: true,
        createdBy: "user",
        creationSource: "web",
      });
      const ask = (id: string, text: string) =>
        orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make(id),
          threadId: sideChatId,
          messageId: MessageId.make(`message:${id}`),
          text,
          attachments: [],
          modelSelection: runSelection,
          dispatchMode: { type: "start_immediately" },
          createdBy: "user",
          creationSource: "web",
        });
      const sideChatEvent = (matches: (event: OrchestrationV2DomainEvent) => boolean) =>
        orchestrator.streamDomainEvents.pipe(
          Stream.filter((event) => event.threadId === sideChatId && matches(event)),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
      const running = yield* sideChatEvent(
        (event) => event.type === "provider-turn.updated" && event.payload.status === "running",
      );
      const settled = yield* sideChatEvent(
        (event) => event.type === "run.updated" && event.payload.status === "waiting",
      );
      yield* ask("goal", "/goal clear");
      yield* worker.drain();
      yield* Fiber.join(running);
      const turn = (yield* orchestrator.getThreadProjection(sideChatId)).providerTurns[0]!;
      yield* Queue.offer(events, {
        type: "provider_turn.updated",
        driver,
        providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
      });
      yield* Queue.offer(events, {
        type: "turn.terminal",
        driver,
        providerThreadId: turn.providerThreadId,
        providerTurnId: turn.id,
        runOrdinal: started[1]!.runOrdinal,
        status: "completed",
        failure: null,
        threadDisposition: "reusable",
      });
      yield* Fiber.join(settled);
      yield* worker.drain();
      yield* ask("question", "What is the main thread doing?");
      yield* worker.drain();

      const [first, goal, question] = started.map((turn) => turn.message.text);
      assert.deepEqual([first, goal], ["first", "/goal clear"]);
      assert.include(question, "You are in a side chat beside the main thread.");
      assert.include(question, "- User: first");
      assert.isTrue(question?.endsWith("What is the main thread doing?"));
    }).pipe(Effect.provide(layer));
  }),
);

it.effect.each(["agent", "question"] as const)(
  "keeps a person's Stop when an agent stops the same turn before it ends (%s)",
  (kind) =>
    Effect.gen(function* () {
      const stopDriver = ProviderDriverKind.make("claudeAgent");
      const stopInstanceId = ProviderInstanceId.make("claudeAgent");
      const stopSelection = { instanceId: stopInstanceId, model: "test-model" };
      const cwd = yield* checkpointWorkspace(`stop-overlap-${kind}`);
      const events = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
      const started: ProviderAdapter.ProviderAdapterV2TurnInput[] = [];
      const stopEntered = yield* Deferred.make<void>();
      const mayEnd = yield* Deferred.make<void>();
      const runUpdateDone = yield* Queue.unbounded<void>();
      const threadId = ThreadId.make(`thread:stop-overlap-${kind}`);
      const wordsId = MessageId.make("message:words");
      const words = kind === "agent" ? "Agent port is 9000" : "Which branch?";
      let redelivers: boolean | undefined;

      const finishTurn = (
        turn: ProviderAdapter.ProviderAdapterV2TurnInput,
        status: "completed" | "interrupted",
      ) =>
        Effect.gen(function* () {
          const now = yield* DateTime.now;
          const providerTurnId = ProviderTurnId.make(`provider-turn:${turn.attemptId}`);
          yield* Queue.offer(events, {
            type: "provider_turn.updated",
            driver: stopDriver,
            providerTurn: {
              id: providerTurnId,
              providerThreadId: turn.providerThread.id,
              nodeId: turn.rootNodeId,
              runAttemptId: turn.attemptId,
              nativeTurnRef: null,
              ordinal: turn.providerTurnOrdinal,
              status,
              startedAt: now,
              completedAt: now,
            },
          });
          yield* Queue.offer(events, {
            type: "turn.terminal",
            driver: stopDriver,
            providerThreadId: turn.providerThread.id,
            providerTurnId,
            runOrdinal: turn.runOrdinal,
            threadDisposition: "reusable",
            status,
            failure: null,
          });
        });

      const adapter: ProviderAdapter.ProviderAdapterV2["Service"] = {
        instanceId: stopInstanceId,
        driver: stopDriver,
        getCapabilities: () => Effect.succeed(ClaudeProviderCapabilitiesV2),
        planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
        openSession: (input) =>
          Effect.gen(function* () {
            const now = yield* DateTime.now;
            return {
              instanceId: stopInstanceId,
              driver: stopDriver,
              providerSessionId: input.providerSessionId,
              providerSession: {
                id: input.providerSessionId,
                driver: stopDriver,
                providerInstanceId: stopInstanceId,
                status: "ready",
                cwd,
                model: stopSelection.model,
                capabilities: ClaudeProviderCapabilitiesV2,
                createdAt: now,
                updatedAt: now,
                lastError: null,
              },
              events: Stream.fromQueue(events),
              ensureThread: () =>
                Effect.succeed({
                  id: ProviderThreadId.make(`provider-thread:stop-overlap-${kind}`),
                  driver: stopDriver,
                  providerInstanceId: stopInstanceId,
                  providerSessionId: input.providerSessionId,
                  appThreadId: threadId,
                  ownerNodeId: null,
                  nativeThreadRef: { driver: stopDriver, nativeId: "native", strength: "strong" },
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
                  started.push(turn);
                  yield* Queue.offer(events, {
                    type: "provider_turn.updated",
                    driver: stopDriver,
                    providerTurn: {
                      id: ProviderTurnId.make(`provider-turn:${turn.attemptId}`),
                      providerThreadId: turn.providerThread.id,
                      nodeId: turn.rootNodeId,
                      runAttemptId: turn.attemptId,
                      nativeTurnRef: null,
                      ordinal: turn.providerTurnOrdinal,
                      status: "running",
                      startedAt: now,
                      completedAt: null,
                    },
                  });
                }),
              steerTurn: (steer) =>
                Queue.offer(events, {
                  type: "steer.updated",
                  driver: stopDriver,
                  threadId,
                  runId: steer.runId,
                  messageId: steer.message.messageId,
                  status: "pending",
                }).pipe(Effect.asVoid),
              interruptTurn: (stop) =>
                Effect.gen(function* () {
                  if (redelivers === undefined) {
                    redelivers = stop.redeliversAgentSteers;
                    yield* Deferred.succeed(stopEntered, undefined);
                    yield* Deferred.await(mayEnd);
                    yield* Queue.offer(events, {
                      type: "steer.updated",
                      driver: stopDriver,
                      threadId,
                      runId: started[0]!.runId,
                      messageId: wordsId,
                      status: "cancelled",
                      delivery: "unread",
                    });
                    yield* finishTurn(started[0]!, "interrupted");
                  }
                }),
              respondToRuntimeRequest: () => Effect.die("unused"),
              readThreadSnapshot: () => Effect.die("unused"),
              rollbackThread: () => Effect.die("unused"),
              forkThread: () => Effect.die("unused"),
            };
          }),
      };

      let awaitingRunUpdateEnd = false;
      const layer = ProviderReplayHarness.layerWithRegistry(
        { name: `stop-overlap-${kind}` },
        ProviderAdapterRegistry.layerSingle(adapter),
        {
          runEffectWorker: false,
          wrapProjectionStore: (store) => ({
            ...store,
            getRunMessage: (targetThreadId, runId) =>
              store.getRunMessage(targetThreadId, runId).pipe(
                Effect.tap(() =>
                  Effect.sync(() => {
                    awaitingRunUpdateEnd = true;
                  }),
                ),
              ),
            getThread: (targetThreadId) =>
              store.getThread(targetThreadId).pipe(
                Effect.tap(() => {
                  if (!awaitingRunUpdateEnd) return Effect.void;
                  awaitingRunUpdateEnd = false;
                  return Queue.offer(runUpdateDone, undefined);
                }),
              ),
          }),
        },
      );

      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const watch = (predicate: (event: OrchestrationV2DomainEvent) => boolean) =>
          orchestrator.streamDomainEvents.pipe(
            Stream.filter(predicate),
            Stream.take(1),
            Stream.runDrain,
            Effect.forkScoped({ startImmediately: true }),
          );
        yield* orchestrator.dispatch({
          type: "thread.create",
          commandId: CommandId.make("create"),
          threadId,
          projectId: ProjectId.make("project:stop-overlap"),
          title: "Stop overlap",
          modelSelection: stopSelection,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: cwd,
          createdBy: "user",
          creationSource: "web",
        });
        const firstRunning = yield* watch(
          (event) => event.type === "provider-turn.updated" && event.payload.status === "running",
        );
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("first"),
          threadId,
          messageId: MessageId.make("message:first"),
          text: "Build it",
          attachments: [],
          dispatchMode: { type: "start_immediately" },
          deliveryIntent: "auto",
          createdBy: "user",
          creationSource: "web",
        });
        yield* worker.drain();
        yield* Fiber.join(firstRunning);
        const first = started[0]!;

        const steerPending = yield* watch(
          (event) =>
            event.type === "turn-item.updated" &&
            event.payload.runId === first.runId &&
            event.payload.status === "pending" &&
            (event.payload.type === "user_message" || event.payload.type === "notification"),
        );
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("words"),
          threadId,
          messageId: wordsId,
          text: words,
          attachments: [],
          ...(kind === "agent"
            ? {
                dispatchMode: { type: "steer_active" as const, targetRunId: first.runId },
                deliveryIntent: "steer" as const,
                createdBy: "agent" as const,
                creationSource: "mcp" as const,
              }
            : {
                dispatchMode: { type: "queue_after_active" as const },
                notification: {
                  source: { kind: "delegated_task" as const, taskIds: [NodeId.make("review")] },
                  outcome: "updated" as const,
                  summary: "Delegated task has a question",
                },
                createdBy: "agent" as const,
                creationSource: "server" as const,
              }),
        });
        yield* worker.drain();
        yield* Fiber.join(steerPending);

        const stopped = yield* watch(
          (event) =>
            event.type === "run.updated" &&
            event.payload.id === first.runId &&
            event.payload.status === "interrupted",
        );
        yield* orchestrator.dispatch({
          type: "thread.stop",
          commandId: CommandId.make("person-stop"),
          threadId,
        });
        const drainingStop = yield* worker.runOnce().pipe(Effect.forkScoped);
        yield* Deferred.await(stopEntered);
        // Another agent stops the same run before the person's Stop finishes.
        yield* orchestrator.dispatch({
          type: "run.interrupt",
          commandId: CommandId.make("agent-stop"),
          threadId,
          runId: first.runId,
          reason: "Stopped by an agent",
        });
        yield* Deferred.succeed(mayEnd, undefined);
        yield* Fiber.join(drainingStop);
        yield* Fiber.join(stopped);
        yield* Queue.take(runUpdateDone);
        yield* worker.drain();

        const afterStop = yield* orchestrator.getThreadProjection(threadId);
        assert.isTrue(redelivers);
        assert.deepEqual(
          afterStop.turnItems.flatMap((item) =>
            item.type === "run_interrupt_request" ? [item.message] : [],
          ),
          ["Stopped by user"],
        );
        assert.deepEqual(
          started.map((turn) => turn.message.text),
          ["Build it"],
        );
        assert.deepEqual(
          afterStop.runs.filter((run) => run.queueHeld).map((run) => run.userMessageId),
          [wordsId],
        );
        assert.deepEqual(
          afterStop.turnItems.flatMap((item) =>
            item.type === "system_notice" ? [item.title] : [],
          ),
          [],
        );

        const goOnRunning = yield* watch(
          (event) =>
            event.type === "provider-turn.updated" &&
            event.payload.status === "running" &&
            event.payload.runAttemptId !== first.attemptId,
        );
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("go-on"),
          threadId,
          messageId: MessageId.make("message:go-on"),
          text: "Go on",
          attachments: [],
          dispatchMode: { type: "start_immediately" },
          deliveryIntent: "auto",
          createdBy: "user",
          creationSource: "web",
        });
        yield* worker.drain();
        yield* Fiber.join(goOnRunning);

        const goOnEnded = yield* watch(
          (event) =>
            event.type === "run.updated" &&
            event.payload.id === started[1]!.runId &&
            event.payload.status === "waiting",
        );
        yield* finishTurn(started[1]!, "completed");
        yield* Fiber.join(goOnEnded);
        yield* Queue.take(runUpdateDone);
        yield* worker.drain();
        yield* orchestrator.resumeQueuedRuns;
        yield* worker.drain();

        assert.deepEqual(
          started.map((turn) => turn.message.text),
          ["Build it", "Go on", words],
        );
        const final = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(
          final.turnItems.flatMap((item) => (item.type === "system_notice" ? [item.title] : [])),
          [],
        );
      }).pipe(Effect.provide(layer));
    }),
);

it.effect.each(["running", "ended"] as const)(
  "replaces an agent's Stop with the person's Stop on a %s turn",
  (timing) =>
    Effect.gen(function* () {
      const stopEntered = yield* Deferred.make<void>();
      const releaseStop = yield* Deferred.make<void>();
      const { started, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
        `replace-stop-${timing}`,
        false,
        true,
        timing === "running"
          ? Deferred.succeed(stopEntered, undefined).pipe(
              Effect.andThen(Deferred.await(releaseStop)),
            )
          : Effect.void,
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        const first = started[0]!;
        const stopped = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "run.updated" &&
              event.payload.id === first.runId &&
              event.payload.status === "interrupted",
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );

        yield* orchestrator.dispatch({
          type: "run.interrupt",
          commandId: CommandId.make("agent-stop"),
          threadId,
          runId: first.runId,
          reason: "Stopped by an agent",
        });
        const beforePerson = (yield* orchestrator.getThreadProjection(threadId)).turnItems.find(
          (item) => item.type === "run_interrupt_request" && item.runId === first.runId,
        );
        assert.isDefined(beforePerson);

        if (timing === "running") {
          const draining = yield* worker.runOnce().pipe(Effect.forkScoped);
          yield* Deferred.await(stopEntered);
          yield* orchestrator.dispatch({
            type: "thread.stop",
            commandId: CommandId.make("person-stop"),
            threadId,
          });
          yield* Deferred.succeed(releaseStop, undefined);
          yield* Fiber.join(draining);
          yield* Fiber.join(stopped);
          yield* worker.drain();
        } else {
          yield* worker.drain();
          yield* Fiber.join(stopped);
          yield* orchestrator.dispatch({
            type: "thread.stop",
            commandId: CommandId.make("person-stop"),
            threadId,
          });
          // A later agent Stop on the ended turn must not replace the person's Stop.
          yield* orchestrator.dispatch({
            type: "thread.stop",
            commandId: CommandId.make("late-agent-stop"),
            threadId,
            reason: "Stopped by an agent",
          });
        }

        const afterPerson = (yield* orchestrator.getThreadProjection(threadId)).turnItems.find(
          (item) => item.type === "run_interrupt_request" && item.runId === first.runId,
        );
        assert.equal(
          afterPerson?.type === "run_interrupt_request" ? afterPerson.message : undefined,
          "Stopped by user",
        );
        if (timing === "ended") {
          assert.equal(afterPerson?.ordinal, beforePerson?.ordinal);
        }

        const agentMessageId = MessageId.make("message:after-stop");
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make("after-stop"),
          threadId,
          messageId: agentMessageId,
          text: "Do the next step",
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          createdBy: "agent",
          creationSource: "mcp",
        });
        yield* worker.drain();

        assert.deepEqual(
          started.map((turn) => turn.message.text),
          ["first"],
        );
        const held = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(
          held.runs.filter((run) => run.queueHeld).map((run) => run.userMessageId),
          [agentMessageId],
        );
      }).pipe(Effect.provide(layer));
    }),
);

it.effect.each([
  "agent then force",
  "person then force",
  "force",
  "force before start",
  "force before start with queue",
  "force with queue",
  "agent only",
] as const)("holds peer messages only after a person's Stop (%s)", (scenario) =>
  Effect.gen(function* () {
    const entered = yield* Deferred.make<void>();
    const agentOnly = scenario === "agent only";
    const beforeStart = scenario.startsWith("force before start");
    const queued = scenario.endsWith("with queue");
    const { started, events, layer, prepareFirstTurn, startFirstTurn } =
      yield* nextTurnSelectionHarness(
        `stop-peer-${scenario.replaceAll(" ", "-")}`,
        false,
        true,
        Deferred.succeed(entered, undefined).pipe(
          Effect.andThen(agentOnly ? Effect.succeed("defer terminal" as const) : Effect.never),
        ),
      );
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const threads = yield* ThreadManagementService.ThreadManagementService;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threadId = beforeStart ? (yield* prepareFirstTurn).threadId : yield* startFirstTurn;
      const read = orchestrator.getThreadProjection(threadId);
      const peer = (text: string) =>
        orchestrator.dispatch({
          type: "message.dispatch",
          commandId: CommandId.make(text),
          threadId,
          messageId: MessageId.make(text),
          text,
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          createdBy: "agent",
          creationSource: "mcp",
          senderThreadId: ThreadId.make("peer"),
        });
      if (queued) yield* peer("earlier");
      if (agentOnly || scenario.endsWith("then force")) {
        yield* orchestrator.dispatch({
          type: "thread.stop",
          commandId: CommandId.make("stop"),
          threadId,
          ...(scenario === "person then force" ? {} : { reason: "Stopped by an agent" }),
        });
        const draining = yield* worker.runOnce().pipe(Effect.forkScoped);
        yield* Deferred.await(entered);
        // Without a terminal event the worker settles an acknowledged interrupt itself.
        yield* TestClock.adjust(ProviderSessionManager.PROVIDER_INTERRUPT_TIMEOUT_MS);
        yield* Fiber.join(draining);
        if (!agentOnly) {
          assert.isTrue(
            (yield* read).turnItems.some(
              (item) => item.type === "run_interrupt_request" && item.unresponsiveAt !== undefined,
            ),
          );
        }
      }
      if (!agentOnly) yield* threads.forceStopThread({ threadId });
      yield* worker.drain();
      assert.equal((yield* read).runs[0]?.status, "interrupted");
      yield* peer("later");
      yield* orchestrator.resumeQueuedRuns;
      yield* worker.drain();
      const after = yield* read;
      assert.deepEqual(
        started.map((turn) => turn.message.text),
        agentOnly ? ["first", "later"] : beforeStart ? [] : ["first"],
      );
      assert.deepEqual(
        after.runs
          .filter((run) => run.status === "queued" && run.queueHeld)
          .map((run) => run.userMessageId),
        agentOnly ? [] : queued ? ["earlier", "later"] : ["later"],
      );
      assert.deepEqual(
        after.turnItems.flatMap((item) =>
          item.type === "run_interrupt_request" ? [item.message] : [],
        ),
        [
          agentOnly
            ? "Stopped by an agent"
            : scenario === "person then force"
              ? "Stopped by user"
              : "Force stopped by user",
        ],
      );
      if (beforeStart || (!queued && scenario !== "force")) return;
      const watchRunning = orchestrator.streamDomainEvents.pipe(
        Stream.filter(
          (event) => event.type === "provider-turn.updated" && event.payload.status === "running",
        ),
        Stream.take(1),
        Stream.runDrain,
        Effect.forkScoped({ startImmediately: true }),
      );
      const running = yield* watchRunning;
      const text = queued ? "continue" : "scheduled";
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make(text),
        threadId,
        messageId: MessageId.make(text),
        text,
        attachments: [],
        dispatchMode: { type: "start_immediately" },
        createdBy: "user",
        creationSource: queued ? "web" : "server",
        ...(queued ? {} : { scheduledTaskId: ScheduledTaskId.make("nightly") }),
      });
      yield* worker.drain();
      yield* Fiber.join(running);
      assert.deepEqual(
        started.map((turn) => turn.message.text),
        ["first", text],
      );
      if (!queued) return;
      for (const next of ["earlier", "later"]) {
        const nextRunning = yield* watchRunning;
        const current = started.at(-1)!;
        const turn = (yield* read).providerTurns.find(
          (candidate) => candidate.runAttemptId === current.attemptId,
        )!;
        const settled = yield* orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) =>
              event.type === "run.updated" &&
              event.payload.id === current.runId &&
              event.payload.status === "waiting",
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
        yield* Queue.offer(events, {
          type: "provider_turn.updated",
          driver,
          providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
        });
        yield* Queue.offer(events, {
          type: "turn.terminal",
          driver,
          providerThreadId: turn.providerThreadId,
          providerTurnId: turn.id,
          runOrdinal: current.runOrdinal,
          status: "completed",
          failure: null,
          threadDisposition: "reusable",
        });
        yield* Fiber.join(settled);
        yield* worker.drain();
        yield* orchestrator.resumeQueuedRuns;
        yield* worker.drain();
        assert.equal(started.at(-1)?.message.messageId, next);
        yield* Fiber.join(nextRunning);
      }
      assert.deepEqual(
        started.map((turn) => turn.message.text),
        ["first", "continue", "earlier", "later"],
      );
    }).pipe(
      Effect.provide(
        ThreadManagementService.layer.pipe(
          Layer.provideMerge(layer),
          Layer.provide(ServerSettings.layerTest()),
          Layer.provide(
            CommandReceiptStore.layer.pipe(Layer.provide(SqlitePersistence.layerMemory)),
          ),
        ),
      ),
    );
  }),
);

it.effect.each([
  { then: "does nothing more", next: [], steered: [] },
  { then: "writes into the turn", next: ["early"], steered: ["new"] },
  { then: "queues a new message", next: ["new"], steered: [] },
  { then: "sends the second message now", next: ["early"], steered: ["second"] },
  { then: "resumes the queue", next: ["early"], steered: [] },
  { then: "sends a peer's message now", next: ["later"], steered: [] },
  { then: "writes after the turn", next: ["new"], steered: [] },
  { then: "sends a peer's message in", next: ["later"], steered: ["early"] },
  { then: "sends it in before the turn is ready", next: ["later"], steered: ["early"] },
  { then: "has an agent send it in", next: [], steered: ["early"] },
  { then: "has an agent send it in before the turn is ready", next: [], steered: ["early"] },
  { then: "writes into the turn that goes on", next: ["continue", "early"], steered: ["new"] },
] as const)(
  "peers wait past a message queued before Force stop until the person goes on ($then)",
  ({ then, next, steered: joined }) =>
    Effect.gen(function* () {
      const { started, steered, events, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
        `force-stop-${then.replaceAll(/[ ']/g, "-")}`,
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const threads = yield* ThreadManagementService.ThreadManagementService;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const threadId = yield* startFirstTurn;
        const read = orchestrator.getThreadProjection(threadId);
        const say = (
          text: string,
          how: Partial<Extract<OrchestrationV2Command, { type: "message.dispatch" }>> = {},
        ) =>
          orchestrator.dispatch({
            type: "message.dispatch",
            commandId: CommandId.make(text),
            threadId,
            messageId: MessageId.make(text),
            text,
            attachments: [],
            dispatchMode: { type: "queue_after_active" },
            createdBy: "user",
            creationSource: "web",
            ...how,
          });
        const peer = {
          createdBy: "agent",
          creationSource: "mcp",
          senderThreadId: ThreadId.make("peer"),
        } as const;
        const queuedRunId = (text: string) =>
          read.pipe(Effect.map(({ runs }) => runs.find((run) => run.userMessageId === text)!.id));
        const settle = Effect.gen(function* () {
          yield* worker.drain();
          yield* orchestrator.resumeQueuedRuns;
          yield* worker.drain();
        });
        yield* say("early", peer);
        yield* say("before");
        if (joined[0] === "second") yield* say("second");
        const nextRunning = orchestrator.streamDomainEvents.pipe(
          Stream.filter(
            (event) => event.type === "provider-turn.updated" && event.payload.status === "running",
          ),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );
        const turnOf = (ran: (typeof started)[number]) =>
          read.pipe(
            Effect.map(({ providerTurns }) =>
              providerTurns.find((candidate) => candidate.runAttemptId === ran.attemptId)!,
            ),
          );
        const finish = Effect.fn("finish")(function* (ran: (typeof started)[number]) {
          const turn = yield* turnOf(ran);
          const settled = yield* orchestrator.streamDomainEvents.pipe(
            Stream.filter(
              (event) =>
                event.type === "run.updated" &&
                event.payload.id === ran.runId &&
                event.payload.status === "waiting",
            ),
            Stream.take(1),
            Stream.runDrain,
            Effect.forkScoped({ startImmediately: true }),
          );
          yield* Queue.offer(events, {
            type: "provider_turn.updated",
            driver,
            providerTurn: { ...turn, status: "completed", completedAt: yield* DateTime.now },
          });
          yield* Queue.offer(events, {
            type: "turn.terminal",
            driver,
            providerThreadId: turn.providerThreadId,
            providerTurnId: turn.id,
            runOrdinal: ran.runOrdinal,
            status: "completed",
            failure: null,
            threadDisposition: "reusable",
          });
          yield* Fiber.join(settled);
          yield* settle;
        });
        const running = yield* nextRunning;
        yield* threads.forceStopThread({ threadId });
        yield* settle;
        yield* Fiber.join(running);
        const words = () => started.map((turn) => turn.message.text);
        assert.deepEqual(words(), ["first", "before"]);

        yield* TestClock.adjust(1);
        yield* say("later", peer);
        if (then === "writes into the turn that goes on") {
          // As after a limit: Nabla's own words begin the turn that takes over the work.
          yield* finish(started.at(-1)!);
          const goesOn = yield* nextRunning;
          yield* say("continue", {
            dispatchMode: { type: "start_immediately" },
            createdBy: "agent",
            creationSource: "server",
          });
          yield* worker.drain();
          yield* Fiber.join(goesOn);
          assert.deepEqual(words(), ["first", "before", "continue"]);
        }
        const current = started.at(-1)!;
        if (then === "writes into the turn" || then === "writes into the turn that goes on") {
          yield* say("new", {
            dispatchMode: { type: "start_immediately" },
            deliveryIntent: "auto",
          });
        } else if (then === "queues a new message") {
          yield* say("new");
        } else if (then === "sends the second message now") {
          yield* orchestrator.dispatch({
            type: "queued-message.promote-to-steer",
            commandId: CommandId.make("send-now"),
            threadId,
            queuedRunId: yield* queuedRunId("second"),
            targetRunId: current.runId,
          });
        } else if (joined[0] === "early") {
          const early = yield* queuedRunId("early");
          const sendIn = orchestrator.dispatch({
            type: "queued-message.promote-to-steer",
            commandId: CommandId.make("send-in"),
            threadId,
            queuedRunId: early,
            targetRunId: current.runId,
            ...(then.startsWith("has an agent") ? { promotedByAgent: true as const } : {}),
          });
          if (then.endsWith("before the turn is ready")) {
            const turn = yield* turnOf(current);
            yield* (yield* EventSink.EventSinkV2).write({
              events: [
                {
                  id: EventId.make("event:not-ready"),
                  type: "provider-turn.updated",
                  threadId,
                  occurredAt: yield* DateTime.now,
                  payload: { ...turn, status: "pending" },
                },
              ],
            });
            yield* sendIn;
            const waiting = (yield* read).runs.find((run) => run.id === early)!;
            assert.equal(waiting.steerWhenReadyRunId, current.runId);
            const sent = yield* orchestrator.streamDomainEvents.pipe(
              Stream.filter(
                (event) =>
                  event.type === "run.updated" &&
                  event.payload.id === early &&
                  event.payload.status === "cancelled",
              ),
              Stream.take(1),
              Stream.runDrain,
              Effect.forkScoped({ startImmediately: true }),
            );
            yield* Queue.offer(events, {
              type: "provider_turn.updated",
              driver,
              providerTurn: turn,
            });
            yield* Fiber.join(sent);
          } else {
            yield* sendIn;
          }
        }
        yield* worker.drain();
        assert.deepEqual(steered, [...joined]);

        yield* finish(current);

        const held = Effect.map(read, ({ runs }) =>
          runs
            .filter((run) => run.status === "queued" && run.queueHeld === true)
            .map((run) => String(run.userMessageId)),
        );
        if (joined.length === 0 && then !== "queues a new message") {
          assert.deepEqual(words(), ["first", "before"]);
          assert.deepEqual(yield* held, ["early", "later"]);
        }
        if (then === "resumes the queue") {
          yield* orchestrator.dispatch({
            type: "queue.resume",
            commandId: CommandId.make("resume"),
            threadId,
          });
        } else if (then === "sends a peer's message now") {
          yield* orchestrator.dispatch({
            type: "queued-run.start",
            commandId: CommandId.make("send-now"),
            threadId,
            runId: yield* queuedRunId("later"),
          });
        } else if (then === "writes after the turn") {
          yield* say("new", {
            dispatchMode: { type: "start_immediately" },
            deliveryIntent: "auto",
          });
        }
        yield* settle;
        assert.deepEqual(words(), ["first", "before", ...next]);
        assert.deepEqual(
          yield* held,
          then === "does nothing more"
            ? ["early", "later"]
            : then.startsWith("has an agent")
              ? ["later"]
              : [],
        );
      }).pipe(
        Effect.provide(
          ThreadManagementService.layer.pipe(
            Layer.provideMerge(layer),
            Layer.provide(ServerSettings.layerTest()),
            Layer.provide(
              CommandReceiptStore.layer.pipe(Layer.provide(SqlitePersistence.layerMemory)),
            ),
          ),
        ),
      );
    }),
);

it.effect.each([
  { first: "an agent's Stop", reason: "Stopped by an agent", kept: "Force stopped by user" },
  { first: "the person's Stop", reason: "Stopped by user", kept: "Stopped by user" },
  { first: "no Stop", reason: undefined, kept: "Force stopped by user" },
])("Force stop of background work after $first holds peer messages", ({ reason, kept }) =>
  Effect.gen(function* () {
    const entered = yield* Deferred.make<void>();
    const { started, events, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
      `force-stop-background-${kept.length}-${reason === undefined}`,
      false,
      true,
      Deferred.succeed(entered, undefined).pipe(Effect.andThen(Effect.never)),
    );
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const threads = yield* ThreadManagementService.ThreadManagementService;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const sink = yield* EventSink.EventSinkV2;
      const threadId = yield* startFirstTurn;
      const read = orchestrator.getThreadProjection(threadId);
      const origin = started[0]!;
      const turn = (yield* read).providerTurns[0]!;
      const settled = yield* orchestrator.streamDomainEvents.pipe(
        Stream.filter(
          (event) =>
            event.type === "run.updated" &&
            event.payload.id === origin.runId &&
            event.payload.status === "waiting",
        ),
        Stream.take(1),
        Stream.runDrain,
        Effect.forkScoped({ startImmediately: true }),
      );
      const now = yield* DateTime.now;
      yield* Queue.offer(events, {
        type: "provider_turn.updated",
        driver,
        providerTurn: { ...turn, status: "completed", completedAt: now },
      });
      yield* Queue.offer(events, {
        type: "turn.terminal",
        driver,
        providerThreadId: turn.providerThreadId,
        providerTurnId: turn.id,
        runOrdinal: origin.runOrdinal,
        status: "completed",
        failure: null,
        threadDisposition: "reusable",
      });
      yield* Fiber.join(settled);
      yield* worker.drain();
      yield* sink.write({
        events: [
          {
            id: EventId.make("event:background"),
            type: "provider-thread.updated",
            threadId,
            occurredAt: now,
            payload: {
              ...(yield* read).providerThreads[0]!,
              pendingBackgroundTasks: [{ taskId: "sleep", description: "sleep", kind: "command" }],
            },
          },
        ],
      });
      if (reason !== undefined) {
        yield* orchestrator.dispatch({
          type: "thread.stop",
          commandId: CommandId.make("stop"),
          threadId,
          reason,
        });
        const draining = yield* worker.runOnce().pipe(Effect.forkScoped);
        yield* Deferred.await(entered);
        yield* TestClock.adjust(ProviderSessionManager.PROVIDER_INTERRUPT_TIMEOUT_MS);
        yield* Fiber.join(draining);
        assert.isTrue(presentRunStop(yield* read)?.background);
      }
      yield* threads.forceStopThread({ threadId });
      yield* worker.drain();
      assert.notEqual(presentRunStop(yield* read)?.state, "stopping");
      assert.isEmpty((yield* read).providerThreads[0]?.pendingBackgroundTasks ?? []);
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("later"),
        threadId,
        messageId: MessageId.make("later"),
        text: "later",
        attachments: [],
        dispatchMode: { type: "queue_after_active" },
        createdBy: "agent",
        creationSource: "mcp",
        senderThreadId: ThreadId.make("peer"),
      });
      yield* orchestrator.resumeQueuedRuns;
      yield* worker.drain();
      const after = yield* read;
      assert.deepEqual(
        started.map((candidate) => candidate.message.text),
        ["first"],
      );
      assert.deepEqual(
        after.runs.map((run) => [run.status, run.queueHeld === true]),
        [
          ["completed", false],
          ["queued", true],
        ],
      );
      assert.deepEqual(
        after.turnItems.flatMap((item) =>
          item.type === "run_interrupt_request" ? [item.message] : [],
        ),
        [kept],
      );
    }).pipe(
      Effect.provide(
        ThreadManagementService.layer.pipe(
          Layer.provideMerge(layer),
          Layer.provide(ServerSettings.layerTest()),
          Layer.provide(
            CommandReceiptStore.layer.pipe(Layer.provide(SqlitePersistence.layerMemory)),
          ),
        ),
      ),
    );
  }),
);

it.effect("keeps unresponsiveAt when an overlapping Stop arrives on an unresponsive run", () =>
  Effect.gen(function* () {
    const { started, layer, startFirstTurn } = yield* nextTurnSelectionHarness(
      "keep-unresponsive",
      false,
      true,
      Effect.succeed("defer terminal" as const),
    );
    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const threadId = yield* startFirstTurn;
      const first = started[0]!;
      const turn = (yield* orchestrator.getThreadProjection(threadId)).providerTurns[0]!;

      yield* orchestrator.dispatch({
        type: "thread.stop",
        commandId: CommandId.make("person-stop"),
        threadId,
      });
      yield* orchestrator.dispatch({
        type: "thread.interrupt.unresponsive",
        commandId: CommandId.make("unresponsive"),
        threadId,
        providerThreadId: turn.providerThreadId,
        providerTurnId: turn.id,
      });
      const flagged = (yield* orchestrator.getThreadProjection(threadId)).turnItems.find(
        (item) => item.type === "run_interrupt_request" && item.runId === first.runId,
      );
      assert.isDefined(
        flagged?.type === "run_interrupt_request" ? flagged.unresponsiveAt : undefined,
      );

      yield* orchestrator.dispatch({
        type: "run.interrupt",
        commandId: CommandId.make("agent-overlap"),
        threadId,
        runId: first.runId,
        reason: "Stopped by an agent",
      });
      const after = (yield* orchestrator.getThreadProjection(threadId)).turnItems.find(
        (item) => item.type === "run_interrupt_request" && item.runId === first.runId,
      );
      assert.equal(
        after?.type === "run_interrupt_request" ? after.message : undefined,
        "Stopped by user",
      );
      assert.deepEqual(
        after?.type === "run_interrupt_request" ? after.unresponsiveAt : undefined,
        flagged?.type === "run_interrupt_request" ? flagged.unresponsiveAt : undefined,
      );
    }).pipe(Effect.provide(layer));
  }),
);

it.effect.each([
  "withdrawn agent",
  "withdrawn question",
  "unconfirmed agent",
  "unconfirmed question",
] as const)("preserves steers across Force stop when the engine cuts Stop off (%s)", (scenario) =>
  Effect.gen(function* () {
    const stopDriver = ProviderDriverKind.make("claudeAgent");
    const stopInstanceId = ProviderInstanceId.make("claudeAgent");
    const stopSelection = { instanceId: stopInstanceId, model: "test-model" };
    const cwd = yield* checkpointWorkspace(`force-stop-${scenario.replaceAll(" ", "-")}`);
    const started: ProviderAdapter.ProviderAdapterV2TurnInput[] = [];
    const stopEntered = yield* Deferred.make<void>();
    const runUpdateDone = yield* Queue.unbounded<void>();
    const threadId = ThreadId.make(`thread:force-stop-${scenario.replaceAll(" ", "-")}`);
    const wordsId = MessageId.make("message:words");
    const question = scenario.endsWith("question");
    const words = question ? "Which branch?" : "Agent port is 9000";
    // An unconfirmed question goes back in line too; another agent's words only leave a notice.
    const backInLine = scenario !== "unconfirmed agent";
    let sessions = 0;

    const adapter: ProviderAdapter.ProviderAdapterV2["Service"] = {
      instanceId: stopInstanceId,
      driver: stopDriver,
      getCapabilities: () => Effect.succeed(ClaudeProviderCapabilitiesV2),
      planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
      openSession: (input) =>
        Effect.gen(function* () {
          const now = yield* DateTime.now;
          sessions += 1;
          const hanging = sessions === 1;
          const events = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
          let pendingSteerRunId: ProviderAdapter.ProviderAdapterV2SteerInput["runId"] | null = null;
          let liveTurn: {
            readonly turn: ProviderAdapter.ProviderAdapterV2TurnInput;
            readonly providerTurn: OrchestrationV2ProviderTurn;
          } | null = null;
          const emitPending = Effect.suspend(() => {
            if (pendingSteerRunId === null) return Effect.void;
            const runId = pendingSteerRunId;
            pendingSteerRunId = null;
            return Queue.offer(events, {
              type: "steer.updated",
              driver: stopDriver,
              threadId,
              runId,
              messageId: wordsId,
              status: "cancelled",
              ...(scenario === "unconfirmed question"
                ? {}
                : { delivery: backInLine ? ("unread" as const) : ("unknown" as const) }),
            }).pipe(Effect.asVoid);
          });
          const endTurn = (status: "completed" | "interrupted") =>
            Effect.suspend(() => {
              if (liveTurn === null) return Effect.void;
              const { turn, providerTurn } = liveTurn;
              liveTurn = null;
              return Effect.gen(function* () {
                const completedAt = yield* DateTime.now;
                yield* emitPending;
                yield* Queue.offer(events, {
                  type: "provider_turn.updated",
                  driver: stopDriver,
                  providerTurn: { ...providerTurn, status, completedAt },
                });
                yield* Queue.offer(events, {
                  type: "turn.terminal",
                  driver: stopDriver,
                  providerThreadId: providerTurn.providerThreadId,
                  providerTurnId: providerTurn.id,
                  runOrdinal: turn.runOrdinal,
                  threadDisposition: "reusable",
                  status,
                  failure: null,
                });
              });
            });
          return {
            instanceId: stopInstanceId,
            driver: stopDriver,
            providerSessionId: input.providerSessionId,
            providerSession: {
              id: input.providerSessionId,
              driver: stopDriver,
              providerInstanceId: stopInstanceId,
              status: "ready",
              cwd,
              model: stopSelection.model,
              capabilities: ClaudeProviderCapabilitiesV2,
              createdAt: now,
              updatedAt: now,
              lastError: null,
            },
            events: Stream.fromQueue(events),
            ensureThread: () =>
              Effect.succeed({
                id: ProviderThreadId.make(`provider-thread:force-${scenario.length}`),
                driver: stopDriver,
                providerInstanceId: stopInstanceId,
                providerSessionId: input.providerSessionId,
                appThreadId: threadId,
                ownerNodeId: null,
                nativeThreadRef: { driver: stopDriver, nativeId: "native", strength: "strong" },
                nativeConversationHeadRef: null,
                status: "idle",
                firstRunOrdinal: null,
                lastRunOrdinal: null,
                handoffIds: [],
                forkedFrom: null,
                createdAt: now,
                updatedAt: now,
              }),
            resumeThread: ({ providerThread }) =>
              Effect.succeed({ ...providerThread, providerSessionId: input.providerSessionId }),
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
                started.push(turn);
                liveTurn = { turn, providerTurn };
                yield* Queue.offer(events, {
                  type: "provider_turn.updated",
                  driver: stopDriver,
                  providerTurn,
                });
                if (!hanging) yield* endTurn("completed");
              }),
            steerTurn: (steer) =>
              Effect.gen(function* () {
                pendingSteerRunId = steer.runId;
                yield* Queue.offer(events, {
                  type: "steer.updated",
                  driver: stopDriver,
                  threadId,
                  runId: steer.runId,
                  messageId: steer.message.messageId,
                  status: "pending",
                });
              }),
            interruptTurn: () =>
              Deferred.succeed(stopEntered, undefined).pipe(
                Effect.andThen(Effect.never),
                Effect.onInterrupt(() => emitPending),
              ),
            respondToRuntimeRequest: () => Effect.die("unused"),
            readThreadSnapshot: () => Effect.die("unused"),
            rollbackThread: () => Effect.die("unused"),
            forkThread: () => Effect.die("unused"),
          };
        }),
    };

    let awaitingRunUpdateEnd = false;
    const layer = ThreadManagementService.layer.pipe(
      Layer.provideMerge(
        ProviderReplayHarness.layerWithRegistry(
          { name: `force-stop-${scenario.length}` },
          ProviderAdapterRegistry.layerSingle(adapter),
          {
            runEffectWorker: false,
            wrapProjectionStore: (store) => ({
              ...store,
              getRunMessage: (targetThreadId, runId) =>
                store.getRunMessage(targetThreadId, runId).pipe(
                  Effect.tap(() =>
                    Effect.sync(() => {
                      awaitingRunUpdateEnd = true;
                    }),
                  ),
                ),
              getThread: (targetThreadId) =>
                store.getThread(targetThreadId).pipe(
                  Effect.tap(() => {
                    if (!awaitingRunUpdateEnd) return Effect.void;
                    awaitingRunUpdateEnd = false;
                    return Queue.offer(runUpdateDone, undefined);
                  }),
                ),
            }),
          },
        ),
      ),
      Layer.provide(ServerSettings.layerTest()),
      Layer.provide(CommandReceiptStore.layer.pipe(Layer.provide(SqlitePersistence.layerMemory))),
    );

    yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const threads = yield* ThreadManagementService.ThreadManagementService;
      const watch = (predicate: (event: OrchestrationV2DomainEvent) => boolean) =>
        orchestrator.streamDomainEvents.pipe(
          Stream.filter(predicate),
          Stream.take(1),
          Stream.runDrain,
          Effect.forkScoped({ startImmediately: true }),
        );

      yield* orchestrator.dispatch({
        type: "thread.create",
        commandId: CommandId.make("create"),
        threadId,
        projectId: ProjectId.make("project:force-stop"),
        title: "Force stop",
        modelSelection: stopSelection,
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: cwd,
        createdBy: "user",
        creationSource: "web",
      });
      const firstRunning = yield* watch(
        (event) => event.type === "provider-turn.updated" && event.payload.status === "running",
      );
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("first"),
        threadId,
        messageId: MessageId.make("message:first"),
        text: "Build it",
        attachments: [],
        dispatchMode: { type: "start_immediately" },
        deliveryIntent: "auto",
        createdBy: "user",
        creationSource: "web",
      });
      yield* worker.drain();
      yield* Fiber.join(firstRunning);
      const first = started[0]!;

      const steerPending = yield* watch(
        (event) =>
          event.type === "turn-item.updated" &&
          event.payload.runId === first.runId &&
          event.payload.status === "pending" &&
          (event.payload.type === "user_message" || event.payload.type === "notification"),
      );
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("words"),
        threadId,
        messageId: wordsId,
        text: words,
        attachments: [],
        ...(question
          ? {
              dispatchMode: { type: "queue_after_active" as const },
              notification: {
                source: { kind: "delegated_task" as const, taskIds: [NodeId.make("review")] },
                outcome: "updated" as const,
                summary: "Delegated task has a question",
              },
              createdBy: "agent" as const,
              creationSource: "server" as const,
            }
          : {
              dispatchMode: { type: "steer_active" as const, targetRunId: first.runId },
              deliveryIntent: "steer" as const,
              createdBy: "agent" as const,
              creationSource: "mcp" as const,
            }),
      });
      yield* worker.drain();
      yield* Fiber.join(steerPending);

      const unresponsive = yield* watch(
        (event) =>
          event.type === "turn-item.updated" &&
          event.payload.type === "run_interrupt_request" &&
          event.payload.unresponsiveAt !== undefined,
      );
      const steerSettled = yield* watch(
        (event) =>
          event.type === "turn-item.updated" &&
          event.payload.runId === first.runId &&
          event.payload.status === "cancelled" &&
          (event.payload.type === "user_message" || event.payload.type === "notification"),
      );
      yield* orchestrator.dispatch({
        type: "thread.stop",
        commandId: CommandId.make("stop"),
        threadId,
      });
      const drainingStop = yield* worker.runOnce().pipe(Effect.forkScoped);
      yield* Deferred.await(stopEntered);
      yield* TestClock.adjust(ProviderSessionManager.PROVIDER_INTERRUPT_TIMEOUT_MS);
      yield* Fiber.join(drainingStop);
      yield* Fiber.join(unresponsive);
      yield* Fiber.join(steerSettled);

      const stopped = yield* watch(
        (event) =>
          event.type === "run.updated" &&
          event.payload.id === first.runId &&
          event.payload.status === "interrupted",
      );
      yield* threads.forceStopThread({ threadId });
      yield* Fiber.join(stopped);
      yield* Queue.take(runUpdateDone);
      yield* worker.drain();

      const afterForceStop = yield* orchestrator.getThreadProjection(threadId);
      assert.deepEqual(
        started.map((turn) => turn.message.text),
        ["Build it"],
      );
      assert.deepEqual(
        afterForceStop.runs.filter((run) => run.queueHeld).map((run) => run.userMessageId),
        backInLine ? [wordsId] : [],
      );
      assert.deepEqual(
        afterForceStop.turnItems.flatMap((item) =>
          item.type === "system_notice" ? [item.title] : [],
        ),
        backInLine ? [] : ["Message delivery not confirmed"],
      );

      const goOnSettled = yield* watch(
        (event) =>
          event.type === "run.updated" &&
          event.payload.userMessageId === MessageId.make("message:go-on") &&
          event.payload.status === "waiting",
      );
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("go-on"),
        threadId,
        messageId: MessageId.make("message:go-on"),
        text: "Go on",
        attachments: [],
        dispatchMode: { type: "start_immediately" },
        deliveryIntent: "auto",
        createdBy: "user",
        creationSource: "web",
      });
      yield* worker.drain();
      yield* Fiber.join(goOnSettled);
      yield* Queue.take(runUpdateDone);
      yield* worker.drain();
      yield* orchestrator.resumeQueuedRuns;
      yield* worker.drain();

      assert.deepEqual(
        started.map((turn) => turn.message.text),
        backInLine ? ["Build it", "Go on", words] : ["Build it", "Go on"],
      );
    }).pipe(Effect.provide(layer));
  }),
);

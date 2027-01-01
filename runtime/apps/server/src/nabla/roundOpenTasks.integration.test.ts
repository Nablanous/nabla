import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import {
  CommandId,
  EnvironmentId,
  MessageId,
  nablaRoutineTaskId,
  NodeId,
  type OrchestrationV2ProviderTurn,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  ProviderTurnId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { checkpointWorkspace } from "@nabla-engine/provider-testing/replayWorkspace";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Queue from "effect/Queue";
import * as Stream from "effect/Stream";

import type { McpInvocationScope } from "../mcp/McpInvocationContext.ts";
import * as OrchestratorMcpService from "../mcp/OrchestratorMcpService.ts";
import { ClaudeProviderCapabilitiesV2 } from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import * as CommandReceiptStore from "../orchestration-v2/CommandReceiptStore.ts";
import * as EventSink from "../orchestration-v2/EventSink.ts";
import * as Orchestrator from "../orchestration-v2/Orchestrator.ts";
import * as ProviderAdapterRegistry from "../orchestration-v2/ProviderAdapterRegistry.ts";
import * as ThreadLaunchService from "../orchestration-v2/ThreadLaunchService.ts";
import * as GitVcsDriver from "../vcs/GitVcsDriver.ts";
import * as ThreadManagementService from "../orchestration-v2/ThreadManagementService.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as ProviderReplayHarness from "../orchestration-v2/testkit/ProviderReplayHarness.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as ScheduledTaskService from "../scheduledTasks/ScheduledTaskService.ts";
import * as SecretRequests from "../secrets/SecretRequests.ts";
import * as RemoteDelegation from "../peer/RemoteDelegation.ts";
import * as NablaChatStart from "./NablaChatStart.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaOrgDirectory from "./NablaOrgDirectory.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";

const driver = ProviderDriverKind.make("claudeAgent");
const instanceId = ProviderInstanceId.make("claudeAgent");
const modelSelection = { instanceId, model: "claude-test" };

interface Turn {
  readonly turn: ProviderAdapter.ProviderAdapterV2TurnInput;
  readonly events: Queue.Queue<ProviderAdapter.ProviderAdapterV2Event>;
  readonly providerTurn: OrchestrationV2ProviderTurn;
}

const setup = Effect.fn("RoutineTasks.setup")(function* () {
  const cwd = yield* checkpointWorkspace("routine-tasks");
  const turns = yield* Queue.unbounded<Turn>();
  let generation = 0;
  const adapter: ProviderAdapter.ProviderAdapterV2["Service"] = {
    instanceId,
    driver,
    getCapabilities: () => Effect.succeed(ClaudeProviderCapabilitiesV2),
    planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
    openSession: (input) =>
      Effect.gen(function* () {
        const now = yield* DateTime.now;
        const events = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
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
            capabilities: ClaudeProviderCapabilitiesV2,
            createdAt: now,
            updatedAt: now,
            lastError: null,
          },
          events: Stream.fromQueue(events),
          ensureThread: ({ threadId }) =>
            Effect.succeed({
              id: ProviderThreadId.make(`provider-thread:${threadId}:${++generation}`),
              driver,
              providerInstanceId: instanceId,
              providerSessionId: input.providerSessionId,
              appThreadId: threadId,
              ownerNodeId: null,
              nativeThreadRef: {
                driver,
                nativeId: `native:${threadId}:${generation}`,
                strength: "strong",
              },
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
              yield* Queue.offer(turns, { turn, events, providerTurn });
            }),
          steerTurn: () => Effect.die("unused"),
          interruptTurn: () => Effect.void,
          respondToRuntimeRequest: () => Effect.die("unused"),
          readThreadSnapshot: () => Effect.die("unused"),
          rollbackThread: () => Effect.die("unused"),
          forkThread: () => Effect.die("unused"),
        };
      }),
  };
  const layerAdapters = ProviderAdapterRegistry.layerSingle(adapter);
  const layerOrchestrator = ProviderReplayHarness.layerWithRegistry(
    { name: "routine-tasks" },
    layerAdapters,
    { runContinuationWorker: true },
  );
  const layerOrchestration = Layer.merge(
    layerOrchestrator,
    ThreadManagementService.layer.pipe(
      Layer.provide(layerOrchestrator),
      Layer.provide(ServerSettings.layerTest()),
      Layer.provide(CommandReceiptStore.layer.pipe(Layer.provide(SqlitePersistence.layerMemory))),
    ),
  );

  const start = NablaChatStart.layer.pipe(
    Layer.provide(
      Layer.mergeAll(
        Layer.succeed(NablaConfig.NablaConfig, {
          configured: true,
        } as NablaConfig.NablaConfig["Service"]),
        NablaAgentDirectory.layer,
        NablaOrgDirectory.layerStatic([]),
        Layer.mock(NablaTaskThreads.NablaTaskThreads)({
          isTaskThread: () => Effect.succeed(false),
        }),
        Layer.mock(NablaControlPlane.NablaControlPlane)({
          memoryStart: () => Effect.succeed({ text: "" }),
        }),
      ),
    ),
  );
  const layer = OrchestratorMcpService.layer.pipe(
    Layer.provide(Layer.mock(ThreadLaunchService.ThreadLaunchService)({})),
    Layer.provide(Layer.mock(GitVcsDriver.GitVcsDriver)({})),
    Layer.provideMerge(layerOrchestration),
    Layer.provide(start),
    Layer.provide(
      Layer.mergeAll(
        layerAdapters,
        Layer.mock(ProviderRegistry.ProviderRegistry)({
          getProviders: Effect.succeed([
            {
              instanceId,
              driver,
              enabled: true,
              installed: true,
              version: "test",
              status: "ready",
              auth: { status: "authenticated" },
              checkedAt: "2026-11-16T12:00:00.000Z",
              models: [
                { slug: modelSelection.model, name: "Test", isCustom: false, capabilities: null },
              ],
              slashCommands: [],
              skills: [],
            },
          ]),
        }),
        Layer.mock(ProjectService.ProjectService)({}),
        Layer.mock(SecretRequests.SecretRequests)({}),
        Layer.mock(RemoteDelegation.RemoteDelegation)({}),
        ServerSettings.layerTest(),
        Layer.mock(ScheduledTaskService.ScheduledTaskService)({}),
        NodeServices.layer,
        NodeCrypto.layer,
      ),
    ),
  );

  return { layer, cwd, turns };
});

const finish = Effect.fn("RoutineTasks.finish")(function* (
  { turn, events, providerTurn }: Turn,
  text: string,
) {
  const sink = yield* EventSink.EventSinkV2;
  const afterSequence = yield* sink.latestSequence();
  const now = yield* DateTime.now;
  yield* Queue.offer(events, {
    type: "turn_item.updated",
    driver,
    turnItem: {
      id: TurnItemId.make("reply:" + turn.runId),
      threadId: turn.threadId,
      runId: turn.runId,
      nodeId: turn.rootNodeId,
      providerThreadId: providerTurn.providerThreadId,
      providerTurnId: providerTurn.id,
      nativeItemRef: null,
      parentItemId: null,
      ordinal: 2,
      status: "completed",
      title: null,
      startedAt: now,
      completedAt: now,
      updatedAt: now,
      type: "assistant_message",
      messageId: MessageId.make("answer:" + turn.runId),
      text,
      streaming: false,
    },
  });
  yield* Queue.offer(events, {
    type: "provider_turn.updated",
    driver,
    providerTurn: { ...providerTurn, status: "completed", completedAt: now },
  });
  yield* Queue.offer(events, {
    type: "turn.terminal",
    driver,
    providerThreadId: providerTurn.providerThreadId,
    providerTurnId: providerTurn.id,
    runOrdinal: turn.runOrdinal,
    status: "completed",
    failure: null,
    threadDisposition: "reusable",
  });
  yield* sink.stream({ afterSequence }).pipe(
    Stream.filter(
      ({ event }) =>
        event.type === "run.updated" &&
        event.payload.id === turn.runId &&
        event.payload.status === "completed",
    ),
    Stream.take(1),
    Stream.runDrain,
  );
});

it.live(
  "a new Routine session can inspect and cancel tasks and gets the earlier round's result",
  () =>
    Effect.gen(function* () {
      const { layer, cwd, turns } = yield* setup();
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const service = yield* OrchestratorMcpService.OrchestratorMcpService;
        const parentThreadId = ThreadId.make("thread:rounds");
        yield* orchestrator.dispatch({
          type: "thread.create",
          commandId: CommandId.make("create-parent"),
          threadId: parentThreadId,
          projectId: ProjectId.make("project:rounds"),
          title: "Parent",
          modelSelection,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: cwd,
          createdBy: "user",
          creationSource: "web",
        });

        const round = Effect.fn("RoutineTasks.round")(function* (key: string, isRoutine = true) {
          yield* orchestrator.dispatch({
            type: "message.dispatch",
            commandId: CommandId.make(key),
            threadId: parentThreadId,
            messageId: MessageId.make(key),
            text: key,
            attachments: [],
            dispatchMode: { type: "start_immediately" },
            createdBy: "user",
            creationSource: "server",
            ...(isRoutine
              ? { scheduledTaskId: nablaRoutineTaskId("nightly"), freshContext: true }
              : {}),
          });
          return yield* Queue.take(turns);
        });
        const scopeOf = ({ turn }: Turn): McpInvocationScope => {
          const session = turn.providerThread.providerSessionId!;
          return {
            environmentId: EnvironmentId.make("environment:rounds"),
            requestNamespace: session,
            thread: {
              threadId: parentThreadId,
              providerSessionId: session,
              providerInstanceId: instanceId,
            },
            client: undefined,
            capabilities: new Set(["orchestration"]),
            issuedAt: 1,
          };
        };
        const first = yield* round("first");
        // Only the report section, which every round gets.
        assert.match(
          first.turn.message.text,
          /^## Report of this round\n[^#]*\n\nUser message:\nfirst$/u,
        );
        const delegate = Effect.fn("RoutineTasks.delegate")(function* (title: string, lead: Turn) {
          const task = yield* service.delegateTask(scopeOf(lead), {
            task: "Check the change",
            title,
            mode: "async",
          });
          const child = yield* Queue.take(turns);
          assert.equal(task.childThreadId, child.turn.threadId);
          return child;
        });
        const review = yield* delegate("Review", first);
        const build = yield* delegate("Build", first);
        yield* finish(first, "Both started");
        const second = yield* round("second");
        assert.notEqual(first.turn.providerThread.id, second.turn.providerThread.id);
        const text = second.turn.message.text;
        const idOf = (title: string) => {
          const id = text
            .split("\n")
            .find((line) => line.includes(' "' + title + '"'))
            ?.match(/taskId=(\S+)/u)?.[1];
          assert.isDefined(id, text);
          return NodeId.make(id);
        };
        const scope = scopeOf(second);
        const reviewId = idOf("Review");
        const buildId = idOf("Build");
        assert.equal(
          (yield* service.taskStatus(scope, reviewId)).childThreadId,
          review.turn.threadId,
        );
        assert.equal(
          (yield* service.taskStatus(scope, buildId)).childThreadId,
          build.turn.threadId,
        );
        const cancelled = yield* service.cancelTask(scope, {
          taskId: buildId,
          clientRequestId: "cancel-build",
        });
        assert.equal(cancelled.status, "cancel_requested");
        const parent = yield* orchestrator.getThreadProjection(parentThreadId);
        assert.equal(
          parent.subagents.find((task) => task.id === buildId)?.cancelledRunId,
          build.turn.runId,
        );
        assert.equal(parent.messages.find((message) => message.id === "second")?.text, "second");
        yield* finish(second, "Waiting for review");
        yield* finish(review, "Review finished");
        const wake = yield* Queue.take(turns);
        assert.equal(wake.turn.providerThread.id, second.turn.providerThread.id);
        assert.include(wake.turn.message.text, reviewId);
        assert.include(wake.turn.message.text, "Review finished");

        // What the lead assigns once a result wakes it still belongs to its Routine.
        yield* delegate("Fix", wake);
        yield* finish(wake, "Fixing");
        const third = yield* round("third");
        assert.include(third.turn.message.text, ' "Fix" (');
        yield* finish(third, "Still fixing");

        // Another member's turn names a task. The Routine then sends more work to that task's chat.
        const theirs = yield* round("from another member", false);
        const named = yield* delegate("Their words", theirs);
        yield* finish(theirs, "Started");
        const fourth = yield* round("fourth");
        assert.include(fourth.turn.message.text, "\n1 more, not described because");
        assert.notInclude(fourth.turn.message.text, "Their words");
        yield* finish(fourth, "Waiting");
        yield* finish(named, "Done");
        const noted = yield* Queue.take(turns);
        yield* finish(noted, "Noted");
        const fifth = yield* round("fifth");
        const more = yield* service.sendToThread(scopeOf(fifth), {
          threadId: named.turn.threadId,
          message: "Check it again",
          clientRequestId: "chosen-key",
        });
        assert.include(more.taskId, "chosen-key");
        yield* Queue.take(turns);
        yield* finish(fifth, "Sent");
        const sixth = yield* round("sixth");
        assert.include(sixth.turn.message.text, ' "Fix" (');
        assert.include(sixth.turn.message.text, "\n1 more, not described because");
        assert.notMatch(sixth.turn.message.text, /Their words|chosen-key/u);
      }).pipe(Effect.provide(layer));
    }),
);

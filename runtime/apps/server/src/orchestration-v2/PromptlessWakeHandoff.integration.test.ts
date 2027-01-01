import { assert, describe, it } from "@effect/vitest";
import {
  CommandId,
  ContextHandoffId,
  ContextTransferId,
  EventId,
  MessageId,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  ProviderTurnId,
  ThreadId,
  TurnItemId,
  type ModelSelection,
} from "@nabla-engine/contracts";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { makeProviderFailure } from "@nabla-engine/provider-core/server/failure";
import { checkpointWorkspace } from "@nabla-engine/provider-testing/replayWorkspace";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Queue from "effect/Queue";
import * as Stream from "effect/Stream";
import { ClaudeProviderCapabilitiesV2 } from "./Adapters/ClaudeAdapterV2.ts";
import { CodexProviderCapabilitiesV2 } from "./Adapters/CodexAdapterV2.ts";
import { OrchestrationEffectWorkerV2 } from "./EffectWorker.ts";
import { EventSinkV2 } from "./EventSink.ts";
import { OrchestratorV2 } from "./Orchestrator.ts";
import { ProviderAdapterRegistryV2 } from "./ProviderAdapterRegistry.ts";
import {
  CLAUDE_MODEL_SELECTION as claude,
  CODEX_MODEL_SELECTION as codex,
} from "./testkit/fixtures/shared.ts";
import { layerWithRegistry } from "./testkit/ProviderReplayHarness.ts";

const otherClaude = { ...claude, instanceId: ProviderInstanceId.make("claude-second") };
const threadId = ThreadId.make("thread:wake");
type Runtime = ProviderAdapter.ProviderAdapterV2SessionRuntime;
type Turn = Parameters<Runtime["startTurn"]>[0];
type Outcome = "completed" | "failed" | "interrupted" | "cancelled";

function recordingRegistry(
  turns: Turn[],
  injections: string[],
  outcome: Outcome,
  fullAtWake: boolean,
  wake?: { started: Deferred.Deferred<void>; release: Deferred.Deferred<void> },
) {
  const adapter = (
    instanceId: ProviderInstanceId,
  ): ProviderAdapter.ProviderAdapterV2["Service"] => {
    const isCodex = instanceId === codex.instanceId;
    const driver = ProviderDriverKind.make(isCodex ? "codex" : "claudeAgent");
    const capabilities = isCodex ? CodexProviderCapabilitiesV2 : ClaudeProviderCapabilitiesV2;
    return {
      instanceId,
      driver,
      getCapabilities: () => Effect.succeed(capabilities),
      planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
      openSession: ({ providerSessionId, runtimePolicy }) =>
        Effect.gen(function* () {
          const events = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
          const now = yield* DateTime.now;
          const unused = () => Effect.die("Unexpected provider operation");
          return {
            instanceId,
            driver,
            providerSessionId,
            events: Stream.fromQueue(events),
            providerSession: {
              id: providerSessionId,
              driver,
              providerInstanceId: instanceId,
              status: "ready",
              cwd: runtimePolicy.cwd ?? process.cwd(),
              model: isCodex ? codex.model : claude.model,
              capabilities,
              createdAt: now,
              updatedAt: now,
              lastError: null,
            },
            ensureThread: () =>
              Effect.succeed({
                id: ProviderThreadId.make("provider-thread:" + instanceId),
                driver,
                providerInstanceId: instanceId,
                providerSessionId,
                appThreadId: threadId,
                ownerNodeId: null,
                nativeThreadRef: {
                  driver,
                  nativeId: "native:" + instanceId + ":" + turns.length,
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
            ...(isCodex
              ? {
                  injectHistory: (history: ProviderAdapter.ProviderAdapterV2HistoricalContext) =>
                    Effect.sync(() => {
                      injections.push(JSON.stringify(history.messages));
                      return true;
                    }),
                }
              : {}),
            startTurn: (turn) =>
              Effect.gen(function* () {
                turns.push(turn);
                const at = yield* DateTime.now;
                const { runOrdinal, runId, rootNodeId: nodeId, attemptId: runAttemptId } = turn;
                if (runOrdinal === 3 && wake) {
                  yield* Deferred.succeed(wake.started, undefined);
                  yield* Deferred.await(wake.release);
                }
                const providerThreadId = turn.providerThread.id;
                const providerTurnId = ProviderTurnId.make("turn:" + runOrdinal);
                const status = runOrdinal === 3 ? outcome : "completed";
                yield* Queue.offer(events, {
                  type: "provider_turn.updated",
                  driver,
                  providerTurn: {
                    id: providerTurnId,
                    providerThreadId,
                    nodeId,
                    runAttemptId,
                    nativeTurnRef: null,
                    ...(fullAtWake && !isCodex
                      ? {
                          tokenUsage: {
                            usedTokens: runOrdinal === 1 ? 999_999 : 1_000,
                            maxTokens: 1_000_000,
                            updatedAt: DateTime.formatIso(at),
                          },
                        }
                      : {}),
                    ordinal: runOrdinal,
                    status,
                    startedAt: at,
                    completedAt: at,
                  },
                });
                yield* Queue.offer(events, {
                  type: "turn_item.updated",
                  driver,
                  turnItem: {
                    id: TurnItemId.make("reply:" + runOrdinal),
                    threadId,
                    runId,
                    nodeId,
                    providerThreadId,
                    providerTurnId,
                    nativeItemRef: null,
                    parentItemId: null,
                    ordinal: runOrdinal * 100 + 1,
                    status,
                    title: null,
                    startedAt: at,
                    completedAt: at,
                    updatedAt: at,
                    type: "assistant_message",
                    messageId: MessageId.make("answer:" + runOrdinal),
                    text: "answer-" + runOrdinal,
                    streaming: false,
                  },
                });
                yield* Queue.offer(events, {
                  type: "turn.terminal",
                  driver,
                  providerThreadId,
                  providerTurnId,
                  runOrdinal,
                  ...(status === "failed"
                    ? {
                        status,
                        failureItemOrdinal: runOrdinal * 100 + 2,
                        failure: makeProviderFailure({
                          message: "Wake failed",
                          code: "wake_failed",
                          class: "provider_error",
                        }),
                      }
                    : { status, failure: null }),
                  threadDisposition: "reusable",
                });
              }),
            steerTurn: unused,
            interruptTurn: unused,
            respondToRuntimeRequest: unused,
            readThreadSnapshot: unused,
            rollbackThread: unused,
            forkThread: unused,
          } satisfies Runtime;
        }),
    };
  };
  return Layer.succeed(
    ProviderAdapterRegistryV2,
    ProviderAdapterRegistryV2.of({
      get: (id) => Effect.succeed(adapter(id)),
      list: () => Effect.succeed([claude.instanceId, codex.instanceId, otherClaude.instanceId]),
      getMetadata: (id) => {
        const { driver, getCapabilities } = adapter(id);
        return Effect.map(Effect.orDie(getCapabilities()), (capabilities) => ({
          driver,
          capabilities,
          continuationKey: driver + ":shared",
          enabled: true,
        }));
      },
    }),
  );
}

describe("context handoff on background wakes", () => {
  it.live.each([
    ["one wake", "completed"],
    ["two wakes", "completed"],
    ["full context at wake", "completed"],
    ["restart note", "completed"],
    ["side chat", "completed"],
    ["another Claude account", "completed"],
    ["another Claude account queued during wake", "completed"],
    ["failed wake", "failed"],
    ["interrupted wake", "interrupted"],
    ["cancelled wake", "cancelled"],
    ["Codex wake", "completed"],
    ["Codex provider wake", "completed"],
  ] as const)("delivers once on the first prompt after switching back: %s", ([scenario, outcome]) =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace("wake-handoff");
      const turns: Turn[] = [];
      const injections: string[] = [];
      const target = scenario.startsWith("Codex") ? codex : claude;
      const wake =
        scenario === "another Claude account queued during wake"
          ? { started: yield* Deferred.make<void>(), release: yield* Deferred.make<void>() }
          : undefined;
      const next = scenario === "another Claude account" || wake ? otherClaude : target;
      yield* Effect.gen(function* () {
        const orchestrator = yield* OrchestratorV2;
        const worker = yield* OrchestrationEffectWorkerV2;
        const sink = yield* EventSinkV2;
        yield* orchestrator.dispatch({
          type: "thread.create",
          createdBy: "user",
          creationSource: "web",
          threadId,
          commandId: CommandId.make("create"),
          projectId: ProjectId.make("project:wake"),
          title: "Background wake",
          modelSelection: target,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: cwd,
        });
        const send = Effect.fn("WakeHandoffTest.send")(function* (
          text: string,
          modelSelection?: ModelSelection,
        ) {
          const messageId = MessageId.make("input:" + turns.length);
          const { sequence } = yield* orchestrator.dispatch({
            type: "message.dispatch",
            commandId: CommandId.make(text),
            threadId,
            messageId,
            text,
            attachments: [],
            dispatchMode: { type: "queue_after_active" },
            ...(modelSelection
              ? { createdBy: "user", creationSource: "web", modelSelection }
              : {
                  createdBy: "agent",
                  creationSource: scenario === "Codex wake" ? "server" : "provider",
                  notification: {
                    source: { kind: "background_task" },
                    outcome: "updated",
                    summary: text,
                  },
                }),
          });
          if (wake && text === "next") {
            const queued = yield* orchestrator.getThreadProjection(threadId);
            assert.equal(queued.runs.at(-1)?.status, "queued");
            yield* Deferred.succeed(wake.release, undefined);
          }
          yield* worker.drain();
          const settled = yield* sink.stream({ afterSequence: sequence }).pipe(
            Stream.filter(
              ({ event }) =>
                event.type === "run.updated" &&
                event.payload.userMessageId === messageId &&
                event.payload.completedAt !== null,
            ),
            Stream.runHead,
          );
          assert.equal(settled._tag, "Some");
          const projection = yield* orchestrator.getThreadProjection(threadId);
          const status = projection.runs.find((r) => r.userMessageId === messageId)?.status;
          assert.equal(status, text === "wake" ? outcome : "completed", text);
        });
        yield* send("first", target);
        yield* send("other-question", target === claude ? codex : claude);
        if (scenario === "restart note") {
          const runId = turns[0]!.runId;
          yield* sink.write({
            events: [
              {
                id: EventId.make("lost-work"),
                type: "run.background-work-cancelled",
                threadId,
                runId,
                occurredAt: yield* DateTime.now,
                providerInstanceId: target.instanceId,
                payload: {
                  runId,
                  restartCancelledBackgroundWork: [{ kind: "shell", label: "lost-build" }],
                },
              },
            ],
          });
        }
        yield* orchestrator.dispatch({
          type: "thread.model-selection.set",
          threadId,
          commandId: CommandId.make("select"),
          modelSelection: target,
        });
        const waking = wake ? yield* Effect.forkChild(send("wake")) : undefined;
        if (wake) yield* Deferred.await(wake.started);
        else yield* send("wake");
        if (scenario === "two wakes") yield* send("wake-again");
        const atWake = injections.join("");
        const afterWake = yield* orchestrator.getThreadProjection(threadId);
        const wakeHandoff = afterWake.contextHandoffs.find(
          (h) => h.targetRunId === afterWake.runs[2]!.id && h.strategy !== "manual_context",
        );
        yield* send("next", next);
        if (waking) yield* Fiber.join(waking);
        yield* send("last", next);
        assert.lengthOf(turns, scenario === "two wakes" ? 6 : 5);
        const prompt = turns.at(-2)!;
        if (wake) assert.notEqual(prompt.providerThread.id, turns[2]!.providerThread.id);
        assert.equal(prompt.modelSelection.instanceId, next.instanceId);
        assert.equal(
          prompt.providerThread.nativeThreadRef?.nativeId,
          turns[0]!.providerThread.nativeThreadRef?.nativeId,
        );
        for (const wakeTurn of turns.slice(2, -2)) {
          assert.equal(
            wakeTurn.providerThread.nativeThreadRef?.nativeId,
            turns[0]!.providerThread.nativeThreadRef?.nativeId,
          );
          assert.equal(wakeTurn.message.text, wakeTurn === turns[2] ? "wake" : "wake-again");
        }
        assert.isDefined(wakeHandoff);
        assert.equal(wakeHandoff.delivery?.status, target === claude ? undefined : "injected");
        if (scenario === "side chat")
          assert.lengthOf(prompt.message.text.match(/parent-context/g) ?? [], 1);
        if (scenario === "restart note")
          assert.lengthOf(prompt.message.text.match(/lost-build/g) ?? [], 1);
        const delivered = target === claude ? prompt.message.text : atWake;
        assert.lengthOf(delivered.match(/other-question/g) ?? [], 1);
        assert.lengthOf(delivered.match(/answer-2/g) ?? [], 1);
        if (target === codex) {
          assert.equal(prompt.message.text, "next");
          assert.equal(injections.join(""), atWake);
        }
        assert.equal(turns.at(-1)!.message.text, "last");
      }).pipe(
        Effect.provide(
          layerWithRegistry(
            {
              name: "wake-handoff",
              runtimePolicyOverride: {
                cwd,
                approvalPolicy: "never",
                sandboxPolicy: {
                  type: "readOnly",
                  access: { type: "fullAccess" },
                  networkAccess: false,
                },
              },
            },
            recordingRegistry(
              turns,
              injections,
              outcome,
              scenario === "full context at wake",
              wake,
            ),
            scenario === "side chat"
              ? {
                  wrapProjectionStore: (store) => ({
                    ...store,
                    getTurnStartContext: (id, runId) =>
                      store.getTurnStartContext(id, runId).pipe(
                        Effect.map((projection) => {
                          const wake = projection.contextHandoffs.find(
                            (h) => h.targetRunId === projection.runs[2]?.id,
                          );
                          const sideId = ContextHandoffId.make("side-context");
                          return {
                            ...projection,
                            thread: {
                              ...projection.thread,
                              lineage: { ...projection.thread.lineage, sideChat: true },
                            },
                            contextHandoffs:
                              !wake || projection.contextHandoffs.some((h) => h.id === sideId)
                                ? projection.contextHandoffs
                                : [
                                    ...projection.contextHandoffs,
                                    {
                                      ...wake,
                                      id: sideId,
                                      transferId: ContextTransferId.make("side-fork"),
                                      strategy: "manual_context" as const,
                                      summaryText: "parent-context",
                                    },
                                  ],
                          };
                        }),
                      ),
                  }),
                }
              : {},
          ),
        ),
      );
    }),
  );
});

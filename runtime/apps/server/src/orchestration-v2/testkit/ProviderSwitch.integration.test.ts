import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { vi } from "vite-plus/test";
import * as CodexErrors from "@nabla-engine/effect-codex-app-server/errors";
import { historyResponseItems } from "@nabla-engine/provider-core/server/handoffBudget";
import { assert, describe, it } from "@effect/vitest";
import {
  CommandId,
  type ChatAttachment,
  EnvironmentId,
  EventId,
  MessageId,
  NodeId,
  type ModelSelection,
  type OrchestrationV2Command,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2ProviderCapabilities,
  type OrchestrationV2ProviderSession,
  type OrchestrationV2ProviderThread,
  type OrchestrationV2ProviderTurnTokenUsage,
  type OrchestrationV2ThreadProjection,
  ProjectId,
  ProviderInstanceId,
  ProviderSessionId,
  ProviderThreadId,
  ProviderTurnId,
  type RunId,
  ScheduledTaskId,
  ThreadId,
  TurnItemId,
  ProviderDriverKind,
} from "@nabla-engine/contracts";
import { derivePendingBackgroundWork } from "@nabla-engine/shared/orchestrationV2PendingBackgroundWork";
import * as Context from "effect/Context";
import * as Cause from "effect/Cause";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as PubSub from "effect/PubSub";
import * as Ref from "effect/Ref";
import * as Stream from "effect/Stream";
import * as Schema from "effect/Schema";
import * as SqlClient from "effect/sql/SqlClient";

import * as CheckpointStore from "../../checkpointing/CheckpointStore.ts";
import * as NablaNextPlan from "../../nabla/NablaNextPlan.ts";
import { withoutEndedSideWakes } from "../../nabla/sideWakes.ts";
import * as SqlitePersistence from "../../persistence/Sqlite.ts";
import { CommandPolicyCapabilityUnsupportedError } from "../CommandPolicy.ts";
import {
  ClaudeAgentSdkQueryRunnerError,
  ClaudeAppendSystemPromptFileError,
  ClaudeBackgroundWorkBlocksQueryReplacementError,
  ClaudeProviderCapabilitiesV2,
} from "../Adapters/ClaudeAdapterV2.ts";
import {
  CodexProviderCapabilitiesV2,
  canReuseCodexContextUsage,
} from "../Adapters/CodexAdapterV2.ts";
import { AcpProviderCapabilitiesV2 } from "@nabla-engine/provider-acp/server/adapter";
import * as EventSink from "../EventSink.ts";
import * as EventStore from "../EventStore.ts";
import * as LegacyV1ThreadImporter from "../legacy/LegacyV1ThreadImporter.ts";
import * as Orchestrator from "../Orchestrator.ts";
import * as EffectWorker from "../EffectWorker.ts";
import * as EffectOutbox from "../EffectOutbox.ts";
import * as ProjectionReplay from "./ProjectionReplay.ts";
import * as ProjectionStore from "../ProjectionStore.ts";
import * as ProviderAdapterRegistry from "../ProviderAdapterRegistry.ts";
import { makeProviderFailure } from "@nabla-engine/provider-core/server/failure";
import {
  ACP_REGISTRY_MODEL_SELECTION,
  CLAUDE_MODEL_SELECTION,
  CODEX_MODEL_SELECTION,
  OPENCODE_MODEL_SELECTION,
} from "./fixtures/shared.ts";
import * as ProviderReplayHarness from "./ProviderReplayHarness.ts";
import { checkpointWorkspace } from "@nabla-engine/provider-testing/replayWorkspace";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { applyOrchestrationV2ProjectionEvent } from "../../../../../packages/client-runtime/src/state/orchestrationV2Projection.ts";

const encodeJson = Schema.encodeEffect(Schema.fromJsonString(Schema.Unknown));

const threadId = ThreadId.make("thread:provider-switch");
const projectId = ProjectId.make("project:provider-switch");
const CODEX_DRIVER = ProviderDriverKind.make("codex");
const CLAUDE_DRIVER = ProviderDriverKind.make("claudeAgent");
const GROK_DRIVER = ProviderDriverKind.make("acp");
const GROK_MODEL_SELECTION = ACP_REGISTRY_MODEL_SELECTION;

interface CapturedTurn {
  readonly driver: ProviderDriverKind;
  readonly instanceId: ProviderInstanceId;
  readonly threadId: ThreadId;
  readonly runId: RunId;
  readonly messageId: MessageId;
  readonly providerSessionId: ProviderSessionId | null;
  readonly providerThreadId: ProviderThreadId;
  readonly text: string;
  readonly modelSelection: ModelSelection;
  readonly attachments: ReadonlyArray<ChatAttachment>;
  readonly nativeThreadId?: string | null;
  readonly providerTurnOrdinal?: number;
  readonly nativeThreadHasTurns?: boolean;
  readonly nativeInstructionsDelivered?: boolean;
  readonly previousNativeModel?: string;
}

type TurnEnd = "completed" | "failed" | "interrupted" | "cancelled";

interface Hold {
  readonly started: Deferred.Deferred<void>;
  readonly release: Deferred.Deferred<TurnEnd | undefined>;
}

interface LostConversation extends Hold {
  readonly cause: unknown;
}

/** What Codex answers when it has no record of a conversation. */
const NO_ROLLOUT = new CodexErrors.CodexAppServerRequestError({
  code: -32600,
  errorMessage: "no rollout found for thread id 0198",
});

/** How a fake CLI goes through the turn of one message. */
interface TurnScript {
  readonly answer: string;
  readonly status?: TurnEnd;
  readonly failure?: ReturnType<typeof makeProviderFailure>;
  /** Runs on after its start, as a turn of a real CLI does, until released or interrupted. */
  readonly hold?: Hold;
  /** Why the CLI refuses the turn instead of starting it, once `hold` is released. */
  readonly refusal?: unknown;
  /** The failed turn ended because the CLI has no such conversation. */
  readonly conversationMissing?: true;
}

function unimplemented(driver: ProviderDriverKind, detail: string) {
  return Effect.fail(new ProviderAdapter.ProviderAdapterProtocolError({ driver, detail }));
}

function makeTestAdapter(input: {
  readonly instanceId: ProviderInstanceId;
  readonly driver: ProviderDriverKind;
  readonly capabilities: OrchestrationV2ProviderCapabilities;
  readonly modelSelection: ModelSelection;
  readonly responseByRunOrdinal: Readonly<Record<number, string>>;
  readonly responseByThreadId?: Readonly<Record<string, Readonly<Record<number, string>>>>;
  readonly capturedTurns: Ref.Ref<ReadonlyArray<CapturedTurn>>;
  readonly injectedHistory?: Ref.Ref<ReadonlyArray<unknown>>;
  readonly failStartOnce?: Ref.Ref<boolean>;
  readonly refuseStarts?: Ref.Ref<number>;
  readonly refusalCause?: unknown;
  readonly failInjectionOnce?: Ref.Ref<boolean>;
  readonly nativeThreadGeneration?: Ref.Ref<number>;
  readonly failResume?: boolean;
  readonly failResumeOnce?: Ref.Ref<boolean>;
  readonly initialContextUsage?: OrchestrationV2ProviderThread["contextUsage"];
  readonly getModelContextWindow?: (selection: ModelSelection) => number | undefined;
  readonly canReuseContextUsage?: ProviderAdapter.ProviderAdapterV2SessionRuntime["canReuseContextUsage"];
  readonly tokenUsageByRunOrdinal?: Readonly<
    Record<number, Omit<OrchestrationV2ProviderTurnTokenUsage, "updatedAt">>
  >;
  readonly failure?: ReturnType<typeof makeProviderFailure>;
  readonly failedRunOrdinals?: ReadonlySet<number>;
  readonly interruptedRunOrdinals?: ReadonlySet<number>;
  readonly cancelledRunOrdinals?: ReadonlySet<number>;
  readonly holdRunOrdinal?: number;
  readonly pendingBackgroundWork?: Ref.Ref<boolean>;
  readonly subagentOnlyBackgroundWork?: boolean;
  readonly holdFirstTurn?: Deferred.Deferred<void>;
  readonly releaseFirstTurn?: Deferred.Deferred<void>;
  /** A tool call the held turn reports running before it holds. */
  readonly heldRunningToolCall?: {
    readonly id: TurnItemId;
    readonly toolName: string;
  };
  readonly backgroundTasksEndWithProcess?: true;
  readonly backgroundWork?: Ref.Ref<boolean>;
  readonly closedSessions?: Ref.Ref<ReadonlyArray<string>>;
  readonly scriptTurn?: (messageId: MessageId) => TurnScript | undefined;
  /** Conversations, by native id, that this CLI can't resume any more, and why. */
  readonly lostConversations?: ReadonlyMap<string, LostConversation>;
  /** The sessions told to stop while no scripted turn of theirs ran. */
  readonly stoppedThreads?: Ref.Ref<ReadonlyArray<ProviderThreadId>>;
}): ProviderAdapter.ProviderAdapterV2["Service"] {
  return {
    instanceId: input.instanceId,
    driver: input.driver,
    getCapabilities: () => Effect.succeed(input.capabilities),
    planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
    openSession: (sessionInput) =>
      Effect.gen(function* () {
        const events = yield* PubSub.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
        if (input.closedSessions !== undefined) {
          const closedSessions = input.closedSessions;
          yield* Effect.addFinalizer(() =>
            Ref.update(closedSessions, (ids) => [...ids, sessionInput.providerSessionId]),
          );
        }
        const scope = yield* Effect.scope;
        const heldTurns = new Map<ProviderTurnId, Hold>();
        const now = yield* DateTime.now;
        const providerSession: OrchestrationV2ProviderSession = {
          id: sessionInput.providerSessionId,
          driver: input.driver,
          providerInstanceId: input.instanceId,
          status: "ready",
          cwd: sessionInput.runtimePolicy.cwd ?? process.cwd(),
          model: input.modelSelection.model,
          capabilities: input.capabilities,
          createdAt: now,
          updatedAt: now,
          lastError: null,
        };

        const runtime: ProviderAdapter.ProviderAdapterV2SessionRuntime = {
          instanceId: input.instanceId,
          driver: input.driver,
          providerSessionId: sessionInput.providerSessionId,
          providerSession,
          events: Stream.fromPubSub(events),
          ...(input.backgroundTasksEndWithProcess === undefined
            ? {}
            : { backgroundTasksEndWithProcess: input.backgroundTasksEndWithProcess }),
          ...(input.pendingBackgroundWork === undefined
            ? {}
            : {
                hasPendingBackgroundWorkForThread: (_thread, options) =>
                  input.subagentOnlyBackgroundWork && options?.includeSubagents !== true
                    ? Effect.succeed(false)
                    : Ref.get(input.pendingBackgroundWork!),
              }),
          ...(input.getModelContextWindow === undefined
            ? {}
            : { getModelContextWindow: input.getModelContextWindow }),
          ...(input.canReuseContextUsage === undefined
            ? {}
            : { canReuseContextUsage: input.canReuseContextUsage }),
          ...(input.backgroundWork === undefined
            ? {}
            : {
                // Like Claude: native subagents are visible only to the session-wide
                // probe, never to the per-thread roster probe.
                hasPendingBackgroundWork: Ref.get(input.backgroundWork),
                hasPendingBackgroundWorkForThread: () => Effect.succeed(false),
              }),
          ensureThread: (threadInput) =>
            Effect.gen(function* () {
              const createdAt = yield* DateTime.now;
              const generation =
                input.nativeThreadGeneration === undefined
                  ? ""
                  : `:${yield* Ref.getAndUpdate(input.nativeThreadGeneration, (value) => value + 1)}`;
              const nativeThreadId = `${input.driver}:${threadInput.threadId}${generation}`;
              return {
                id: ProviderThreadId.make(`provider-thread:${nativeThreadId}`),
                driver: input.driver,
                providerInstanceId: input.instanceId,
                providerSessionId: sessionInput.providerSessionId,
                appThreadId: threadInput.threadId,
                ownerNodeId: null,
                nativeThreadRef: {
                  driver: input.driver,
                  nativeId: nativeThreadId,
                  strength: "strong",
                },
                nativeConversationHeadRef: null,
                status: "idle",
                firstRunOrdinal: null,
                lastRunOrdinal: null,
                handoffIds: [],
                contextUsage: input.initialContextUsage ?? null,
                forkedFrom: null,
                createdAt,
                updatedAt: createdAt,
              } satisfies OrchestrationV2ProviderThread;
            }),
          resumeThread: ({ providerThread }) =>
            Effect.gen(function* () {
              const lost = input.lostConversations?.get(
                providerThread.nativeThreadRef?.nativeId ?? "",
              );
              if (lost !== undefined) {
                yield* Deferred.succeed(lost.started, undefined);
                yield* Deferred.await(lost.release);
                if (lost.cause === undefined) return providerThread;
                return yield* new ProviderAdapter.ProviderAdapterResumeThreadError({
                  driver: input.driver,
                  providerSessionId: sessionInput.providerSessionId,
                  providerThreadId: providerThread.id,
                  cause: lost.cause,
                });
              }
              if (
                input.failResume ||
                (input.failResumeOnce !== undefined &&
                  (yield* Ref.getAndSet(input.failResumeOnce, false)))
              )
                return yield* unimplemented(input.driver, "simulated native resume failure");
              return providerThread;
            }),
          ...(input.injectedHistory === undefined
            ? {}
            : {
                injectHistory: (history: ProviderAdapter.ProviderAdapterV2HistoricalContext) =>
                  Ref.update(input.injectedHistory!, (current) => [
                    ...current,
                    ...historyResponseItems(history.messages, history.context),
                  ]).pipe(
                    Effect.andThen(
                      Effect.gen(function* () {
                        if (
                          input.failInjectionOnce !== undefined &&
                          (yield* Ref.getAndSet(input.failInjectionOnce, false))
                        )
                          return yield* unimplemented(
                            input.driver,
                            "lost injection acknowledgement",
                          );
                        return true;
                      }),
                    ),
                  ),
              }),
          compactThread: (turnInput) => runtime.startTurn(turnInput),
          ...(input.scriptTurn === undefined
            ? {}
            : {
                resumeTurn: (turnInput: ProviderAdapter.ProviderAdapterV2ResumeTurnInput) =>
                  runtime.startTurn(ProviderAdapter.resumeTurnInput(turnInput)),
              }),
          startTurn: (turnInput) =>
            Effect.gen(function* () {
              if (
                input.failStartOnce !== undefined &&
                (yield* Ref.getAndSet(input.failStartOnce, false))
              )
                return yield* unimplemented(input.driver, "turn start failed after injection");
              if (
                input.refuseStarts !== undefined &&
                (yield* Ref.getAndUpdate(input.refuseStarts, (left) => Math.max(0, left - 1))) > 0
              )
                return yield* new ProviderAdapter.ProviderAdapterTurnStartError({
                  driver: input.driver,
                  threadId: turnInput.threadId,
                  providerThreadId: turnInput.providerThread.id,
                  runId: turnInput.runId,
                  cause:
                    input.refusalCause ?? new ClaudeBackgroundWorkBlocksQueryReplacementError(),
                });
              const refused = input.scriptTurn?.(turnInput.message.messageId);
              if (refused?.refusal !== undefined) {
                if (refused.hold !== undefined) {
                  yield* Deferred.succeed(refused.hold.started, undefined);
                  yield* Deferred.await(refused.hold.release);
                }
                return yield* new ProviderAdapter.ProviderAdapterTurnStartError({
                  driver: input.driver,
                  threadId: turnInput.threadId,
                  providerThreadId: turnInput.providerThread.id,
                  runId: turnInput.runId,
                  cause: refused.refusal,
                });
              }
              yield* Effect.yieldNow;
              yield* Ref.update(input.capturedTurns, (turns) => [
                ...turns,
                {
                  driver: input.driver,
                  instanceId: input.instanceId,
                  threadId: turnInput.threadId,
                  runId: turnInput.runId,
                  messageId: turnInput.message.messageId,
                  providerSessionId: turnInput.providerThread.providerSessionId,
                  providerThreadId: turnInput.providerThread.id,
                  text: turnInput.message.text,
                  modelSelection: turnInput.modelSelection,
                  attachments: turnInput.message.attachments,
                  nativeThreadId: turnInput.providerThread.nativeThreadRef?.nativeId ?? null,
                  providerTurnOrdinal: turnInput.providerTurnOrdinal,
                  ...(turnInput.nativeThreadHasTurns === undefined
                    ? {}
                    : { nativeThreadHasTurns: turnInput.nativeThreadHasTurns }),
                  ...(turnInput.nativeInstructionsDelivered === undefined
                    ? {}
                    : { nativeInstructionsDelivered: turnInput.nativeInstructionsDelivered }),
                  ...(turnInput.previousNativeModel === undefined
                    ? {}
                    : { previousNativeModel: turnInput.previousNativeModel }),
                },
              ]);
              const script = input.scriptTurn?.(turnInput.message.messageId);
              // A restarted run goes through one scripted turn for each of its messages.
              const [turnKey, turnOrdinal] =
                script === undefined
                  ? [`${turnInput.threadId}:${turnInput.runOrdinal}`, turnInput.runOrdinal]
                  : [turnInput.message.messageId, turnInput.providerTurnOrdinal];
              const providerTurnId = ProviderTurnId.make(
                `provider-turn:${input.driver}:${turnKey}`,
              );
              if (
                turnInput.runOrdinal === (input.holdRunOrdinal ?? 1) &&
                input.holdFirstTurn !== undefined
              ) {
                if (input.heldRunningToolCall !== undefined) {
                  const startedAt = yield* DateTime.now;
                  yield* PubSub.publish(events, {
                    type: "provider_turn.updated",
                    driver: input.driver,
                    providerTurn: {
                      id: providerTurnId,
                      providerThreadId: turnInput.providerThread.id,
                      nodeId: turnInput.rootNodeId,
                      runAttemptId: turnInput.attemptId,
                      nativeTurnRef: null,
                      ordinal: turnInput.runOrdinal,
                      status: "running",
                      startedAt,
                      completedAt: null,
                    },
                  });
                  yield* PubSub.publish(events, {
                    type: "turn_item.updated",
                    driver: input.driver,
                    turnItem: {
                      id: input.heldRunningToolCall.id,
                      threadId: turnInput.threadId,
                      runId: turnInput.runId,
                      nodeId: turnInput.rootNodeId,
                      providerThreadId: turnInput.providerThread.id,
                      providerTurnId,
                      nativeItemRef: null,
                      parentItemId: null,
                      ordinal: turnInput.runOrdinal * 100 + 1,
                      status: "running",
                      title: null,
                      startedAt,
                      completedAt: null,
                      updatedAt: startedAt,
                      type: "dynamic_tool",
                      toolName: input.heldRunningToolCall.toolName,
                      input: {},
                    },
                  });
                }
                yield* Deferred.succeed(input.holdFirstTurn, undefined);
                if (input.releaseFirstTurn === undefined) return;
                yield* Deferred.await(input.releaseFirstTurn);
              }
              let endedAs = script?.status;
              if (script?.hold !== undefined) {
                heldTurns.set(providerTurnId, script.hold);
                yield* PubSub.publish(events, {
                  type: "provider_turn.updated",
                  driver: input.driver,
                  providerTurn: {
                    id: providerTurnId,
                    providerThreadId: turnInput.providerThread.id,
                    nodeId: turnInput.rootNodeId,
                    runAttemptId: turnInput.attemptId,
                    nativeTurnRef: null,
                    ordinal: turnOrdinal,
                    status: "running",
                    startedAt: yield* DateTime.now,
                    completedAt: null,
                  },
                });
                yield* Deferred.succeed(script.hold.started, undefined);
                endedAs = (yield* Deferred.await(script.hold.release)) ?? endedAs;
              }
              const eventTime = yield* DateTime.now;
              const terminalStatus = input.failedRunOrdinals?.has(turnInput.runOrdinal)
                ? "failed"
                : input.interruptedRunOrdinals?.has(turnInput.runOrdinal)
                  ? "interrupted"
                  : input.cancelledRunOrdinals?.has(turnInput.runOrdinal)
                    ? "cancelled"
                    : (endedAs ?? "completed");
              const response =
                script?.answer ??
                input.responseByThreadId?.[turnInput.threadId]?.[turnInput.runOrdinal] ??
                input.responseByRunOrdinal[turnInput.runOrdinal] ??
                `${input.driver} response for run ${turnInput.runOrdinal}`;
              const providerEvents: ReadonlyArray<ProviderAdapter.ProviderAdapterV2Event> = [
                {
                  type: "provider_turn.updated",
                  driver: input.driver,
                  providerTurn: {
                    id: providerTurnId,
                    providerThreadId: turnInput.providerThread.id,
                    nodeId: turnInput.rootNodeId,
                    runAttemptId: turnInput.attemptId,
                    nativeTurnRef: {
                      driver: input.driver,
                      nativeId: `native-turn:${turnKey}`,
                      strength: "strong",
                    },
                    ordinal: turnOrdinal,
                    status: terminalStatus,
                    startedAt: eventTime,
                    completedAt: eventTime,
                  },
                },
                {
                  type: "turn_item.updated",
                  driver: input.driver,
                  turnItem: {
                    id: TurnItemId.make(`turn-item:${input.driver}:${turnKey}:assistant`),
                    threadId: turnInput.threadId,
                    runId: turnInput.runId,
                    nodeId: turnInput.rootNodeId,
                    providerThreadId: turnInput.providerThread.id,
                    providerTurnId,
                    nativeItemRef: null,
                    parentItemId: null,
                    ordinal: turnInput.runOrdinal * 100 + 1,
                    status: terminalStatus,
                    title: null,
                    startedAt: eventTime,
                    completedAt: eventTime,
                    updatedAt: eventTime,
                    type: "assistant_message",
                    messageId: MessageId.make(`message:${input.driver}:${turnKey}:assistant`),
                    text: response,
                    streaming: false,
                  },
                },
                {
                  type: "turn.terminal",
                  driver: input.driver,
                  providerThreadId: turnInput.providerThread.id,
                  providerTurnId,
                  runOrdinal: turnInput.runOrdinal,
                  ...(terminalStatus === "failed"
                    ? {
                        status: terminalStatus,
                        failureItemOrdinal: turnInput.runOrdinal * 100 + 2,
                        failure:
                          script?.failure ??
                          input.failure ??
                          makeProviderFailure({
                            message: "Simulated provider failure.",
                            code: "simulated_failure",
                            class: "provider_error",
                          }),
                        ...(script?.conversationMissing && { conversationMissing: true as const }),
                      }
                    : { status: terminalStatus, failure: null }),
                  threadDisposition: "reusable",
                },
              ];
              const reportedUsage = input.tokenUsageByRunOrdinal?.[turnInput.runOrdinal];
              const turnEvent = providerEvents[0];
              if (reportedUsage && turnEvent?.type === "provider_turn.updated") {
                yield* PubSub.publish(events, {
                  ...turnEvent,
                  providerTurn: {
                    ...turnEvent.providerTurn,
                    status: "running",
                    completedAt: null,
                    tokenUsage: { ...reportedUsage, updatedAt: DateTime.formatIso(eventTime) },
                  },
                });
              }
              for (const event of providerEvents) {
                yield* PubSub.publish(events, event);
              }
            }).pipe((turn) => {
              const { hold, refusal } = input.scriptTurn?.(turnInput.message.messageId) ?? {};
              return hold === undefined || refusal !== undefined
                ? turn
                : Effect.forkIn(turn, scope).pipe(Effect.andThen(Deferred.await(hold.started)));
            }),
          steerTurn: () => Effect.void,
          interruptTurn: ({ providerThread, providerTurnId }) =>
            Effect.gen(function* () {
              const held = heldTurns.get(providerTurnId);
              if (held !== undefined && !(yield* Deferred.isDone(held.release)))
                yield* Deferred.succeed(held.release, "interrupted");
              else if (input.stoppedThreads !== undefined)
                yield* Ref.update(input.stoppedThreads, (ids) => [...ids, providerThread.id]);
            }),
          respondToRuntimeRequest: () => Effect.void,
          readThreadSnapshot: () =>
            unimplemented(input.driver, "readThreadSnapshot unused in provider switch test"),
          rollbackThread: ({ providerThread }) =>
            Effect.succeed({
              providerThread,
              providerTurns: [],
              messages: [],
              runtimeRequests: [],
            }),
          forkThread: () =>
            unimplemented(input.driver, "forkThread unused in provider switch test"),
        };
        return runtime;
      }),
  };
}

const waitForProjection = Effect.fn("ProviderSwitchTest.waitForProjection")(function* (
  targetThreadId: ThreadId,
  isReached: (projection: OrchestrationV2ThreadProjection) => boolean,
) {
  const orchestrator = yield* Orchestrator.OrchestratorV2;
  const eventSink = yield* EventSink.EventSinkV2;
  const afterSequence = yield* eventSink.latestSequence();
  const current = yield* orchestrator.getThreadProjection(targetThreadId);
  if (isReached(current)) {
    return current;
  }
  // Projections commit with their events, so each later event is the only time to re-read.
  const [reached] = yield* eventSink.stream({ afterSequence }).pipe(
    Stream.mapEffect(() => orchestrator.getThreadProjection(targetThreadId)),
    Stream.filter(isReached),
    Stream.take(1),
    Stream.runCollect,
  );
  if (reached === undefined) {
    return yield* Effect.die(
      new Error("Provider switch test event stream ended before the thread got there"),
    );
  }
  return reached;
});

const waitForIdle = (targetThreadId: ThreadId) =>
  waitForProjection(targetThreadId, (projection) =>
    projection.runs.every(
      (run) => !["queued", "starting", "running", "waiting"].includes(run.status),
    ),
  );

// Same tag as the adapter's unexported error raised when Claude never answers setMcpServers.
class ClaudeMcpRegistrationTimeoutError extends Schema.TaggedError<ClaudeMcpRegistrationTimeoutError>()(
  "ClaudeMcpRegistrationTimeoutError",
  {},
) {}

describe("orchestration v2 provider switching", () => {
  it.live.each([
    "compact-native",
    "compact-legacy",
    "large-current-input",
    "screenshot-fallback",
    "screenshot-reported-capacity-native",
    "screenshot-option-change-retry-native",
    "screenshot-exhausted-target-native",
    "screenshot-exhausted-target-fallback",
    "screenshot-exhausted-target-estimate-native",
    "screenshot-exhausted-target-oversized-native",
    "screenshot-exhausted-target-tight-native",
    "screenshot-exhausted-target-background-native",
    "screenshot-exhausted-target-subagent-native",
    "prior-images-reasoning-change-replacement-small-native",
    "imported-prior-images-fallback",
    "prior-images-telemetry-native",
    "prior-images-unsent-native",
    "prior-images-legacy-replacement-native",
    "delivery-write-failure",
  ] as const)("preserves handoffs through %s", (scenario) =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace(`handoff-${scenario}`);
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const injectedHistory = yield* Ref.make<ReadonlyArray<unknown>>([]);
      const reasoningScenario = scenario.includes("reasoning-change");
      const turnUsageScenario = reasoningScenario || scenario.includes("turn-usage");
      const modelScenario =
        scenario.includes("model") || scenario.includes("option-change") || reasoningScenario;
      const failStartOnce = yield* Ref.make(false);
      const failResumeOnce = yield* Ref.make(false);
      const generation = yield* Ref.make(0);
      const pendingBackgroundWork = yield* Ref.make(false);
      const priorImages = scenario.includes("prior-images");
      const exhaustedTarget = scenario.includes("exhausted-target");
      const replaceNative = scenario.includes("replacement");
      const capacityScenario = modelScenario || scenario.includes("reported-capacity");
      const returning =
        scenario === "large-current-input" ||
        scenario.includes("-change-") ||
        priorImages ||
        exhaustedTarget;
      const targetSelection: ModelSelection = !modelScenario
        ? CLAUDE_MODEL_SELECTION
        : {
            ...CLAUDE_MODEL_SELECTION,
            ...(reasoningScenario
              ? { options: [{ id: "reasoningEffort", value: "low" }] }
              : scenario.includes("option-change")
                ? { options: [{ id: "contextWindow", value: "1m" }] }
                : { model: `${CLAUDE_MODEL_SELECTION.model}-large` }),
          };
      const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
        makeTestAdapter({
          instanceId: CODEX_MODEL_SELECTION.instanceId,
          driver: CODEX_DRIVER,
          capabilities: CodexProviderCapabilitiesV2,
          modelSelection: CODEX_MODEL_SELECTION,
          responseByRunOrdinal: { 1: "Original partial work" },
          capturedTurns,
        }),
        makeTestAdapter({
          instanceId: CLAUDE_MODEL_SELECTION.instanceId,
          driver: CLAUDE_DRIVER,
          capabilities: ClaudeProviderCapabilitiesV2,
          modelSelection: CLAUDE_MODEL_SELECTION,
          responseByRunOrdinal: scenario.includes("target-estimate")
            ? { 2: "x".repeat(64_000) }
            : {},
          capturedTurns,
          ...(scenario.includes("retry") || scenario.includes("unsent") ? { failStartOnce } : {}),
          ...(replaceNative ? { failResumeOnce, nativeThreadGeneration: generation } : {}),
          ...(exhaustedTarget ? { nativeThreadGeneration: generation } : {}),
          ...(scenario.includes("target-background") || scenario.includes("target-subagent")
            ? {
                pendingBackgroundWork,
                subagentOnlyBackgroundWork: scenario.includes("target-subagent"),
              }
            : {}),
          ...(scenario.includes("reported-capacity")
            ? { initialContextUsage: { usedTokens: 999_999, maxTokens: 1_000_000 } }
            : {}),
          ...(turnUsageScenario
            ? {
                canReuseContextUsage: canReuseCodexContextUsage,
                tokenUsageByRunOrdinal: {
                  2: {
                    usedTokens: replaceNative ? 30_000 : 37_321,
                    maxTokens: replaceNative
                      ? scenario.includes("small")
                        ? 32_000
                        : 64_000
                      : 258_400,
                  },
                },
              }
            : modelScenario
              ? {
                  getModelContextWindow: (selection: ModelSelection) =>
                    selection.model.endsWith("-large") ||
                    selection.options?.some(
                      (option) => option.id === "contextWindow" && option.value === "1m",
                    )
                      ? 1_000_000
                      : 32_000,
                }
              : scenario === "large-current-input" || priorImages || exhaustedTarget
                ? {
                    getModelContextWindow: () =>
                      scenario.includes("target-tight") ? 18_241 : 32_000,
                  }
                : {}),
          ...(scenario.endsWith("-native") || scenario === "large-current-input"
            ? { injectedHistory }
            : {}),
        }),
      ]);
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const eventSink = yield* EventSink.EventSinkV2;
        const screenshot: ChatAttachment = {
          type: "image",
          id: "screenshot",
          name: "screenshot.png",
          mimeType: "image/png",
          sizeBytes: 100_000,
        };
        const screenshots = Array.from(
          {
            length:
              scenario.includes("eight") || capacityScenario
                ? 8
                : scenario.includes("pair")
                  ? 2
                  : 1,
          },
          (_, index) => ({ ...screenshot, id: `screenshot-${index}` }),
        );
        const targetOrdinal = returning ? 4 : 2;
        const dispatch = (ordinal: number, text: string, selection: ModelSelection) =>
          orchestrator.dispatch({
            type: "message.dispatch",
            commandId: CommandId.make(`regression:${ordinal}`),
            threadId,
            messageId: MessageId.make(`regression:${ordinal}`),
            createdBy: "user",
            creationSource: "web",
            text,
            attachments:
              turnUsageScenario && ordinal === 2
                ? Array.from({ length: 8 }, (_, index) => ({
                    ...screenshot,
                    id: `prior-${index}`,
                  }))
                : turnUsageScenario && ordinal >= targetOrdinal
                  ? [screenshot, { ...screenshot, id: "current-2" }]
                  : scenario.startsWith("screenshot") &&
                      ordinal >= targetOrdinal &&
                      (!exhaustedTarget || ordinal === targetOrdinal)
                    ? screenshots
                    : priorImages && ordinal === (scenario.startsWith("imported") ? 1 : 2)
                      ? [screenshot]
                      : [],
            modelSelection: selection,
            dispatchMode: { type: "start_immediately" },
          });
        const wait = (ordinal: number) =>
          orchestrator.streamStoredEvents.pipe(
            Stream.filter(
              ({ event }) =>
                event.type === "run.updated" &&
                event.payload.ordinal === ordinal &&
                (event.payload.status === "completed" || event.payload.status === "failed"),
            ),
            Stream.runHead,
            Effect.andThen(worker.drain()),
          );
        yield* orchestrator.dispatch({
          type: "thread.create",
          commandId: CommandId.make("regression:create"),
          threadId,
          projectId,
          createdBy: "user",
          creationSource: "web",
          title: "Handoff regression",
          modelSelection: CODEX_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: null,
        });
        yield* dispatch(1, "Original request with constraints", CODEX_MODEL_SELECTION);
        yield* wait(1);
        const write = eventSink.write;
        const spy =
          scenario === "delivery-write-failure"
            ? vi.spyOn(eventSink, "write").mockImplementation((input) =>
                input.events.some(
                  (event) =>
                    event.type === "context-handoff.updated" &&
                    event.payload.delivery?.status === "inline",
                )
                  ? Effect.fail(
                      new EventSink.EventSinkWriteError({
                        eventCount: input.events.length,
                        cause: "bookkeeping unavailable",
                      }),
                    )
                  : write(input),
              )
            : undefined;
        yield* Effect.addFinalizer(() => Effect.sync(() => spy?.mockRestore()));
        const current = scenario.startsWith("compact")
          ? "/compact"
          : scenario.includes("target-oversized")
            ? "x".repeat(40_000)
            : capacityScenario && !turnUsageScenario
              ? "x".repeat(70_000)
              : scenario === "large-current-input"
                ? "x".repeat(9_000)
                : "Continue work";
        if (returning) {
          if (scenario.includes("unsent")) yield* Ref.set(failStartOnce, true);
          yield* dispatch(
            2,
            turnUsageScenario
              ? "x".repeat(27_460)
              : scenario.includes("target-estimate")
                ? "x".repeat(12_000)
                : "Establish target",
            CLAUDE_MODEL_SELECTION,
          );
          yield* wait(2);
          if (exhaustedTarget) {
            assert.equal(
              (yield* orchestrator.getThreadProjection(threadId)).runs.at(-1)?.status,
              "completed",
            );
          }
          if (exhaustedTarget && !scenario.includes("target-estimate")) {
            const target = (yield* orchestrator.getThreadProjection(threadId)).providerThreads.find(
              (thread) => thread.providerInstanceId === CLAUDE_MODEL_SELECTION.instanceId,
            )!;
            yield* eventSink.write({
              events: [
                {
                  id: EventId.make("exhausted-target-usage"),
                  type: "provider-thread.updated",
                  threadId,
                  occurredAt: yield* DateTime.now,
                  payload: { ...target, contextUsage: { usedTokens: 30_000, maxTokens: 32_000 } },
                },
              ],
            });
          }
          if (modelScenario && !turnUsageScenario) {
            const target = (yield* orchestrator.getThreadProjection(threadId)).providerThreads.find(
              (thread) => thread.providerInstanceId === CLAUDE_MODEL_SELECTION.instanceId,
            )!;
            yield* eventSink.write({
              events: [
                {
                  id: EventId.make("old-model-usage"),
                  type: "provider-thread.updated",
                  threadId,
                  occurredAt: yield* DateTime.now,
                  payload: {
                    ...target,
                    contextUsage: {
                      usedTokens: 30_000,
                      maxTokens: 32_000,
                      autoCompactThreshold: 31_000,
                    },
                  },
                },
              ],
            });
          }
          if (scenario.includes("legacy-replacement")) {
            const existing = yield* orchestrator.getThreadProjection(threadId);
            yield* eventSink.write({
              events: existing.attempts.map(
                ({ nativeThreadId: _nativeThreadId, ...legacy }, index) => ({
                  id: EventId.make(`legacy-attempt:${index}`),
                  type: "run-attempt.updated" as const,
                  threadId,
                  occurredAt: existing.thread.createdAt,
                  payload: legacy,
                }),
              ),
            });
          }
          if (scenario.includes("telemetry")) {
            const target = (yield* orchestrator.getThreadProjection(threadId)).providerThreads.find(
              (thread) => thread.providerInstanceId === CLAUDE_MODEL_SELECTION.instanceId,
            )!;
            yield* eventSink.write({
              events: [
                {
                  id: EventId.make("compacted-context-usage"),
                  type: "provider-thread.updated",
                  threadId,
                  occurredAt: yield* DateTime.now,
                  payload: { ...target, contextUsage: { usedTokens: 100, maxTokens: 32_000 } },
                },
              ],
            });
          }
          yield* dispatch(
            3,
            priorImages && !replaceNative
              ? "New source constraint " + "q".repeat(9_000)
              : "New source constraint",
            CODEX_MODEL_SELECTION,
          );
          yield* wait(3);
        }
        if (replaceNative) {
          // Switching back to Codex already released Claude's session.
          yield* Ref.set(failResumeOnce, true);
        }
        if (scenario.includes("retry")) yield* Ref.set(failStartOnce, true);
        if (scenario.includes("target-background") || scenario.includes("target-subagent"))
          yield* Ref.set(pendingBackgroundWork, true);
        yield* dispatch(targetOrdinal, current, targetSelection);
        yield* wait(targetOrdinal);
        if (scenario.includes("retry")) {
          const failed = yield* orchestrator.getThreadProjection(threadId);
          assert.equal(failed.runs.at(-1)?.status, "failed");
          const failedUsage = failed.providerThreads.find(
            (thread) => thread.providerInstanceId === CLAUDE_MODEL_SELECTION.instanceId,
          )!.contextUsage;
          if (reasoningScenario || scenario.includes("turn-usage")) {
            assert.deepEqual(failedUsage, { usedTokens: 37_321, maxTokens: 258_400 });
          } else {
            assert.deepEqual(failedUsage, { usedTokens: 30_000, maxTokens: 1_000_000 });
          }
          if (reasoningScenario) {
            const target = failed.providerThreads.find(
              (thread) => thread.providerInstanceId === CLAUDE_MODEL_SELECTION.instanceId,
            )!;
            yield* orchestrator.dispatch({
              type: "provider-session.detach",
              commandId: CommandId.make("detach-before-reasoning-retry"),
              threadId,
              providerSessionId: target.providerSessionId!,
            });
            yield* worker.drain();
          }
          yield* dispatch(targetOrdinal + 1, current, targetSelection);
          yield* wait(targetOrdinal + 1);
        }
        if (reasoningScenario && replaceNative) {
          const replaced = yield* orchestrator.getThreadProjection(threadId);
          assert.equal(
            replaced.runs.at(-1)?.status,
            scenario.includes("small") ? "failed" : "completed",
          );
          const target = replaced.providerThreads.find(
            (thread) => thread.providerInstanceId === CLAUDE_MODEL_SELECTION.instanceId,
          )!;
          assert.isNull(target.contextUsage);
          assert.equal(yield* Ref.get(generation), 2);
          assert.equal(
            (yield* Ref.get(capturedTurns)).at(-1)!.driver,
            scenario.includes("small") ? CODEX_DRIVER : CLAUDE_DRIVER,
          );
          return;
        }
        if (replaceNative) {
          if (scenario.includes("legacy-replacement")) {
            const recovered = yield* orchestrator.getThreadProjection(threadId);
            const handoff = recovered.contextHandoffs.at(-1)!;
            const { history: _history, ...legacyHandoff } = handoff;
            yield* eventSink.write({
              events: [
                {
                  id: EventId.make("legacy-replacement-handoff"),
                  type: "context-handoff.updated",
                  threadId,
                  occurredAt: yield* DateTime.now,
                  payload: {
                    ...legacyHandoff,
                    delivery: {
                      nativeThreadId: handoff.delivery!.nativeThreadId,
                      status: handoff.delivery!.status,
                      itemIds: [],
                    },
                  },
                },
              ],
            });
          }
          yield* dispatch(
            targetOrdinal + 1,
            "Continue after native replacement",
            CLAUDE_MODEL_SELECTION,
          );
          yield* wait(targetOrdinal + 1);
          yield* dispatch(
            targetOrdinal + 2,
            "Another source constraint " + "q".repeat(9_000),
            CODEX_MODEL_SELECTION,
          );
          yield* wait(targetOrdinal + 2);
          yield* dispatch(targetOrdinal + 3, current, CLAUDE_MODEL_SELECTION);
          yield* wait(targetOrdinal + 3);
        }
        const projection = yield* orchestrator.getThreadProjection(threadId);
        if (
          scenario.includes("target-oversized") ||
          scenario.includes("target-tight") ||
          scenario.includes("target-background") ||
          scenario.includes("target-subagent")
        ) {
          assert.equal(projection.runs.at(-1)?.status, "failed");
          assert.equal(yield* Ref.get(generation), 1);
          assert.equal(projection.messages.at(-1)!.text, current);
          assert.deepEqual(projection.messages.at(-1)!.attachments, screenshots);
          if (scenario.includes("target-background") || scenario.includes("target-subagent")) {
            assert.isTrue(yield* Ref.get(pendingBackgroundWork));
            const failure = projection.turnItems.findLast((item) => item.type === "error");
            assert.equal(
              failure?.type === "error" ? failure.failure.message : null,
              "The target provider still has background work running. Wait for it to finish or stop it before retrying the handoff.",
            );
          }
          return;
        }
        assert.equal(projection.runs.at(-1)?.status, "completed");
        if (exhaustedTarget) {
          assert.equal(yield* Ref.get(generation), 2);
          const turns = (yield* Ref.get(capturedTurns)).filter(
            (turn) => turn.driver === CLAUDE_DRIVER,
          );
          assert.notEqual(turns[0]!.nativeThreadId, turns[1]!.nativeThreadId);
          const latestRun = projection.runs.at(-1)!;
          assert.equal(
            projection.attempts.find((attempt) => attempt.id === latestRun.activeAttemptId)!
              .nativeThreadId,
            turns[1]!.nativeThreadId,
          );
          const context = scenario.endsWith("-native")
            ? yield* encodeJson(yield* Ref.get(injectedHistory))
            : turns[1]!.text;
          assert.include(context, "Original request with constraints");
          assert.include(context, "Original partial work");
          assert.include(context, "New source constraint");
          assert.include(turns[1]!.text, current);
          assert.deepEqual(turns[1]!.attachments, screenshots);
          const historyBeforeFollowup = yield* Ref.get(injectedHistory);
          yield* dispatch(5, "Continue after automatic recovery", CLAUDE_MODEL_SELECTION);
          yield* wait(5);
          assert.equal(
            (yield* orchestrator.getThreadProjection(threadId)).runs.at(-1)?.status,
            "completed",
          );
          assert.equal(yield* Ref.get(generation), 2);
          assert.equal(
            (yield* Ref.get(capturedTurns)).at(-1)!.text,
            "Continue after automatic recovery",
          );
          assert.deepEqual(yield* Ref.get(injectedHistory), historyBeforeFollowup);
          if (scenario.includes("target-estimate")) {
            yield* dispatch(6, "Another source turn", CODEX_MODEL_SELECTION);
            yield* wait(6);
            yield* dispatch(7, "Return after recovery", CLAUDE_MODEL_SELECTION);
            yield* wait(7);
            assert.equal(
              (yield* orchestrator.getThreadProjection(threadId)).runs.at(-1)?.status,
              "completed",
            );
            assert.equal(yield* Ref.get(generation), 2);
          }
          return;
        }
        if (priorImages) {
          const handoff = projection.contextHandoffs.at(-1)!;
          const context = scenario.endsWith("-native")
            ? yield* encodeJson(yield* Ref.get(injectedHistory))
            : (yield* Ref.get(capturedTurns)).at(-1)!.text;
          const shouldFit =
            turnUsageScenario ||
            scenario.startsWith("imported") ||
            scenario.includes("telemetry") ||
            scenario.includes("unsent") ||
            replaceNative;
          const sourceText =
            `${replaceNative ? "Another" : "New"} source constraint ` + "q".repeat(9_000);
          const sourceItem = projection.turnItems.find(
            (item) => item.type === "user_message" && item.text === sourceText,
          )!;
          assert.isDefined(sourceItem);
          if (shouldFit) {
            assert.include(context, sourceText);
            assert.include(
              projection.contextHandoffs
                .filter(
                  (record) =>
                    record.targetRunId ===
                    (scenario.includes("retry")
                      ? projection.runs.find((run) => run.ordinal === targetOrdinal)!.id
                      : projection.runs.at(-1)!.id),
                )
                .flatMap((record) => record.delivery?.itemIds ?? []),
              sourceItem.id,
            );
          } else {
            assert.notInclude(context, "q".repeat(9_000));
            assert.isAbove(handoff.delivery!.omittedItemIds!.length, 0);
          }
          const latestRun = projection.runs.at(-1)!;
          const latestAttempt = projection.attempts.find(
            (attempt) => attempt.id === latestRun.activeAttemptId,
          )!;
          const target = projection.providerThreads.find(
            (thread) => thread.id === latestAttempt.providerThreadId,
          )!;
          assert.equal(latestAttempt.nativeThreadId, target.nativeThreadRef!.nativeId);
          if (turnUsageScenario) {
            if (replaceNative) assert.isNull(target.contextUsage);
            else assert.deepEqual(target.contextUsage, { usedTokens: 37_321, maxTokens: 258_400 });
            assert.lengthOf((yield* Ref.get(capturedTurns)).at(-1)!.attachments, 2);
          }
          if (replaceNative) assert.equal(yield* Ref.get(generation), 2);
          return;
        }
        const handoff = projection.contextHandoffs.at(-1)!;
        if (scenario.startsWith("screenshot")) {
          assert.deepEqual((yield* Ref.get(capturedTurns)).at(-1)!.attachments, screenshots);
        }
        if (scenario === "compact-legacy") {
          const { history: _history, ...legacyHandoff } = handoff;
          yield* eventSink.write({
            events: [
              {
                id: EventId.make("legacy-handoff-shape"),
                type: "context-handoff.updated",
                threadId,
                runId: handoff.targetRunId,
                occurredAt: yield* DateTime.now,
                payload: legacyHandoff,
              },
            ],
          });
          assert.isUndefined(handoff.delivery);
          yield* dispatch(3, "Continue after compact", CLAUDE_MODEL_SELECTION);
          yield* wait(3);
          assert.include(
            (yield* Ref.get(capturedTurns)).at(-1)!.text,
            "Original request with constraints",
          );
          assert.equal(
            (yield* orchestrator.getThreadProjection(threadId)).contextHandoffs.at(-1)?.delivery
              ?.status,
            "inline",
          );
        } else if (
          scenario === "delivery-write-failure" ||
          (scenario.startsWith("screenshot") && scenario.endsWith("fallback"))
        ) {
          assert.equal(
            handoff.delivery?.status,
            scenario.startsWith("screenshot") ? "inline" : "pending",
          );
          assert.include(
            (yield* Ref.get(capturedTurns)).at(-1)!.text,
            "Original request with constraints",
          );
        } else {
          assert.equal(handoff.delivery?.status, "injected");
          assert.equal((yield* Ref.get(capturedTurns)).at(-1)!.text, current);
          assert.include(
            yield* encodeJson(yield* Ref.get(injectedHistory)),
            "Original request with constraints",
          );
        }
      }).pipe(
        Effect.provide(
          ProviderReplayHarness.layerWithRegistry(
            {
              name: `handoff-${scenario}`,
              runtimePolicyOverride: {
                cwd,
                approvalPolicy: "never",
                sandboxPolicy: { type: "readOnly" },
              },
            },
            layerRegistry,
          ),
        ),
      );
    }),
  );
  it.live.each([
    "turn-start",
    "injection",
    "large-missed-request",
    "exhausted-target-retry",
  ] as const)(
    "recovers %s failure without duplicating history in the same native thread",
    (failure) =>
      Effect.gen(function* () {
        const cwd = yield* checkpointWorkspace(`handoff-retry-${failure}`);
        const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
        const injectedHistory = yield* Ref.make<ReadonlyArray<unknown>>([]);
        const failOnce = yield* Ref.make(true);
        const generation = yield* Ref.make(0);
        const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
          makeTestAdapter({
            instanceId: CODEX_MODEL_SELECTION.instanceId,
            driver: CODEX_DRIVER,
            capabilities: CodexProviderCapabilitiesV2,
            modelSelection: CODEX_MODEL_SELECTION,
            responseByRunOrdinal: { 1: "Original partial work" },
            capturedTurns,
          }),
          makeTestAdapter({
            instanceId: CLAUDE_MODEL_SELECTION.instanceId,
            driver: CLAUDE_DRIVER,
            capabilities: ClaudeProviderCapabilitiesV2,
            modelSelection: CLAUDE_MODEL_SELECTION,
            responseByRunOrdinal: {},
            capturedTurns,
            injectedHistory,
            nativeThreadGeneration: generation,
            getModelContextWindow: () => 32_000,
            ...(failure !== "injection"
              ? { failStartOnce: failOnce }
              : { failInjectionOnce: failOnce }),
          }),
        ]);
        yield* Effect.gen(function* () {
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
          const dispatch = (ordinal: number, text: string, selection: ModelSelection) =>
            orchestrator.dispatch({
              type: "message.dispatch",
              commandId: CommandId.make(`retry:${ordinal}`),
              threadId,
              messageId: MessageId.make(`retry:${ordinal}`),
              createdBy: "user",
              creationSource: "web",
              text,
              attachments: [],
              modelSelection: selection,
              dispatchMode: { type: "start_immediately" },
            });
          const wait = (ordinal: number, status: "failed" | "completed") =>
            orchestrator.streamStoredEvents.pipe(
              Stream.filter(
                ({ event }) =>
                  event.type === "run.updated" &&
                  event.payload.ordinal === ordinal &&
                  (event.payload.status === "completed" || event.payload.status === "failed"),
              ),
              Stream.runHead,
              Effect.andThen(worker.drain()),
              Effect.andThen(
                Effect.gen(function* () {
                  assert.equal(
                    (yield* orchestrator.getThreadProjection(threadId)).runs.at(-1)?.status,
                    status,
                  );
                }),
              ),
            );
          yield* orchestrator.dispatch({
            type: "thread.create",
            commandId: CommandId.make("retry:create"),
            threadId,
            projectId,
            createdBy: "user",
            creationSource: "web",
            title: "Handoff retry",
            modelSelection: CODEX_MODEL_SELECTION,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: null,
          });
          yield* dispatch(1, "Original request with constraints", CODEX_MODEL_SELECTION);
          yield* wait(1, "completed");
          yield* dispatch(
            2,
            failure === "large-missed-request" ? "x".repeat(7_000) : "First target request",
            CLAUDE_MODEL_SELECTION,
          );
          yield* wait(2, "failed");
          const failed = yield* orchestrator.getThreadProjection(threadId);
          const failedHandoff = failed.contextHandoffs.at(-1)!;
          assert.equal(
            failedHandoff.delivery?.status,
            failure !== "injection" ? "injected" : "pending",
          );
          const historyBeforeRetry = (yield* Ref.get(injectedHistory)).length;
          if (failure === "exhausted-target-retry") {
            const target = failed.providerThreads.find(
              (thread) => thread.providerInstanceId === CLAUDE_MODEL_SELECTION.instanceId,
            )!;
            yield* (yield* EventSink.EventSinkV2).write({
              events: [
                {
                  id: EventId.make("exhausted-retry-usage"),
                  type: "provider-thread.updated",
                  threadId,
                  occurredAt: yield* DateTime.now,
                  payload: { ...target, contextUsage: { usedTokens: 30_000, maxTokens: 32_000 } },
                },
              ],
            });
          }
          const retryText =
            failure === "large-missed-request" ? "y".repeat(10_000) : "Retry target request";
          yield* dispatch(3, retryText, CLAUDE_MODEL_SELECTION);
          yield* wait(3, "completed");
          const retried = yield* orchestrator.getThreadProjection(threadId);
          const lastTurn = (yield* Ref.get(capturedTurns)).at(-1)!;
          assert.equal(lastTurn.text, retryText);
          if (failure !== "injection" && failure !== "exhausted-target-retry") {
            const delta = yield* encodeJson(
              (yield* Ref.get(injectedHistory)).slice(historyBeforeRetry),
            );
            if (failure === "large-missed-request") {
              assert.include(delta, "omitted 1 items");
              const missedRequest = retried.turnItems.find(
                (item) => item.type === "user_message" && item.text === "x".repeat(7_000),
              )!;
              const delivery = retried.contextHandoffs.at(-1)!.delivery!;
              assert.include(delivery.omittedItemIds ?? [], missedRequest.id);
              assert.notInclude(delivery.itemIds, missedRequest.id);
            } else assert.include(delta, "First target request");
            assert.notInclude(delta, "Original request with constraints");
            assert.notInclude(delta, "Original partial work");
            assert.equal(yield* Ref.get(generation), 1);
          } else {
            assert.equal(yield* Ref.get(generation), 2);
            assert.notEqual(
              retried.contextHandoffs.at(-1)?.delivery?.nativeThreadId,
              failedHandoff.delivery?.nativeThreadId,
            );
            const newHistory = yield* encodeJson(
              (yield* Ref.get(injectedHistory)).slice(historyBeforeRetry),
            );
            assert.include(newHistory, "Original request with constraints");
            assert.include(newHistory, "Original partial work");
            assert.notInclude(newHistory, "Retry target request");
          }
          const beforeFollowup = yield* Ref.get(injectedHistory);
          const followup = "z".repeat(6_000);
          yield* dispatch(4, followup, CLAUDE_MODEL_SELECTION);
          yield* wait(4, "completed");
          assert.equal((yield* Ref.get(capturedTurns)).at(-1)!.text, followup);
          assert.deepEqual(yield* Ref.get(injectedHistory), beforeFollowup);
          assert.equal(
            (yield* orchestrator.getThreadProjection(threadId)).contextHandoffs.length,
            retried.contextHandoffs.length,
          );
        }).pipe(
          Effect.provide(
            ProviderReplayHarness.layerWithRegistry(
              {
                name: `handoff-retry-${failure}`,
                runtimePolicyOverride: {
                  cwd,
                  approvalPolicy: "never",
                  sandboxPolicy: { type: "readOnly" },
                },
              },
              layerRegistry,
            ),
          ),
        );
      }),
  );

  it.live("keeps a native session whose stored prose is far below an unreported window", () =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace("handoff-estimate-headroom");
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const generation = yield* Ref.make(0);
      // About 112 KB of ordinary English is about 25k tokens: a quarter of a 128k window.
      const prose = "The quick brown fox jumps over the lazy dog. ".repeat(2_500);
      const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
        makeTestAdapter({
          instanceId: CODEX_MODEL_SELECTION.instanceId,
          driver: CODEX_DRIVER,
          capabilities: CodexProviderCapabilitiesV2,
          modelSelection: CODEX_MODEL_SELECTION,
          responseByRunOrdinal: { 2: "Source work" },
          capturedTurns,
        }),
        // No window and no usage, like an ACP registry agent that sends no usage_update.
        makeTestAdapter({
          instanceId: CLAUDE_MODEL_SELECTION.instanceId,
          driver: CLAUDE_DRIVER,
          capabilities: ClaudeProviderCapabilitiesV2,
          modelSelection: CLAUDE_MODEL_SELECTION,
          responseByRunOrdinal: { 1: prose },
          capturedTurns,
          nativeThreadGeneration: generation,
        }),
      ]);
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const dispatch = (ordinal: number, text: string, selection: ModelSelection) =>
          orchestrator.dispatch({
            type: "message.dispatch",
            commandId: CommandId.make(`headroom:${ordinal}`),
            threadId,
            messageId: MessageId.make(`headroom:${ordinal}`),
            createdBy: "user",
            creationSource: "web",
            text,
            attachments: [],
            modelSelection: selection,
            dispatchMode: { type: "start_immediately" },
          });
        const wait = (ordinal: number) =>
          orchestrator.streamStoredEvents.pipe(
            Stream.filter(
              ({ event }) =>
                event.type === "run.updated" &&
                event.payload.ordinal === ordinal &&
                (event.payload.status === "completed" || event.payload.status === "failed"),
            ),
            Stream.runHead,
            Effect.andThen(worker.drain()),
          );
        yield* orchestrator.dispatch({
          type: "thread.create",
          commandId: CommandId.make("headroom:create"),
          threadId,
          projectId,
          createdBy: "user",
          creationSource: "web",
          title: "Handoff estimate headroom",
          modelSelection: CLAUDE_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: null,
        });
        yield* dispatch(1, "Write the long report", CLAUDE_MODEL_SELECTION);
        yield* wait(1);
        yield* dispatch(2, "Continue elsewhere", CODEX_MODEL_SELECTION);
        yield* wait(2);
        yield* dispatch(3, "Back to the first provider", CLAUDE_MODEL_SELECTION);
        yield* wait(3);
        assert.equal(
          (yield* orchestrator.getThreadProjection(threadId)).runs.at(-1)?.status,
          "completed",
        );
        // A second generation means Nabla discarded the native session as full.
        assert.equal(yield* Ref.get(generation), 1);
      }).pipe(
        Effect.provide(
          ProviderReplayHarness.layerWithRegistry(
            {
              name: "handoff-estimate-headroom",
              runtimePolicyOverride: {
                cwd,
                approvalPolicy: "never",
                sandboxPolicy: { type: "readOnly" },
              },
            },
            layerRegistry,
          ),
        ),
      );
    }),
  );

  it.live.each(["native", "legacy"] as const)(
    "starts a replacement native thread as new after the resume fallback with %s attempts",
    (attempts) =>
      Effect.gen(function* () {
        const cwd = yield* checkpointWorkspace("resume-fallback-native-turns");
        const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
        const failResumeOnce = yield* Ref.make(false);
        const generation = yield* Ref.make(0);
        const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
          makeTestAdapter({
            instanceId: CLAUDE_MODEL_SELECTION.instanceId,
            driver: CLAUDE_DRIVER,
            capabilities: ClaudeProviderCapabilitiesV2,
            modelSelection: CLAUDE_MODEL_SELECTION,
            responseByRunOrdinal: {},
            capturedTurns,
            failResumeOnce,
            nativeThreadGeneration: generation,
          }),
        ]);
        yield* Effect.gen(function* () {
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
          const runToCompletion = Effect.fn("runToCompletion")(function* (ordinal: number) {
            yield* orchestrator.dispatch({
              type: "message.dispatch",
              commandId: CommandId.make(`resume-fallback:${ordinal}`),
              threadId,
              messageId: MessageId.make(`resume-fallback:${ordinal}`),
              createdBy: "user",
              creationSource: "web",
              text: `Request ${ordinal}`,
              attachments: [],
              modelSelection: CLAUDE_MODEL_SELECTION,
              dispatchMode: { type: "start_immediately" },
            });
            yield* orchestrator.streamStoredEvents.pipe(
              Stream.filter(
                ({ event }) =>
                  event.type === "run.updated" &&
                  event.payload.ordinal === ordinal &&
                  (event.payload.status === "completed" || event.payload.status === "failed"),
              ),
              Stream.runHead,
            );
            yield* worker.drain();
            assert.equal(
              (yield* orchestrator.getThreadProjection(threadId)).runs.at(-1)?.status,
              "completed",
            );
          });
          yield* orchestrator.dispatch({
            type: "thread.create",
            commandId: CommandId.make("resume-fallback:create"),
            threadId,
            projectId,
            createdBy: "user",
            creationSource: "web",
            title: "Resume fallback",
            modelSelection: CLAUDE_MODEL_SELECTION,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: null,
          });
          yield* runToCompletion(1);
          const providerThread = (yield* orchestrator.getThreadProjection(
            threadId,
          )).providerThreads.at(0);
          if (providerThread === undefined || providerThread.providerSessionId === null) {
            return yield* Effect.die("Expected a provider session after the first turn.");
          }
          yield* orchestrator.dispatch({
            type: "provider-session.detach",
            commandId: CommandId.make("resume-fallback:detach"),
            threadId,
            providerSessionId: providerThread.providerSessionId,
          });
          yield* worker.drain();
          if (attempts === "legacy") {
            const existing = yield* orchestrator.getThreadProjection(threadId);
            yield* (yield* EventSink.EventSinkV2).write({
              events: existing.attempts.map(
                ({ nativeThreadId: _nativeThreadId, ...legacy }, index) => ({
                  id: EventId.make(`resume-fallback-legacy-attempt:${index}`),
                  type: "run-attempt.updated" as const,
                  threadId,
                  occurredAt: existing.thread.createdAt,
                  payload: legacy,
                }),
              ),
            });
          }
          yield* Ref.set(failResumeOnce, true);
          yield* runToCompletion(2);
          yield* runToCompletion(3);

          const turns = yield* Ref.get(capturedTurns);
          assert.equal(turns.length, 3);
          assert.equal(yield* Ref.get(generation), 2);
          assert.notEqual(turns[1]?.nativeThreadId, turns[0]?.nativeThreadId);
          assert.isAbove(turns[1]?.providerTurnOrdinal ?? 0, 1);
          assert.isFalse(turns[1]?.nativeThreadHasTurns);
          assert.isUndefined(turns[1]?.nativeInstructionsDelivered);
          assert.equal(turns[2]?.nativeThreadId, turns[1]?.nativeThreadId);
          assert.isTrue(turns[2]?.nativeThreadHasTurns);
          assert.isTrue(turns[2]?.nativeInstructionsDelivered);
          assert.equal(turns[2]?.previousNativeModel, turns[1]?.modelSelection.model);

          const projection = yield* orchestrator.getThreadProjection(threadId);
          const run2 = projection.runs[1]!;
          const handoff = projection.contextHandoffs.find(
            (candidate) => candidate.targetRunId === run2.id,
          );
          assert.deepEqual(
            projection.turnItems
              .filter((item) => item.runId === run2.id)
              .toSorted((left, right) => left.ordinal - right.ordinal)
              .slice(0, 2)
              .map((item) => (item.type === "handoff" ? item.contextHandoffId : item.type)),
            [handoff?.id, "user_message"],
          );
        }).pipe(
          Effect.provide(
            ProviderReplayHarness.layerWithRegistry(
              {
                name: "resume-fallback-native-turns",
                runtimePolicyOverride: {
                  cwd,
                  approvalPolicy: "never",
                  sandboxPolicy: { type: "readOnly" },
                },
              },
              layerRegistry,
            ),
          ),
        );
      }),
  );

  it.live.each(["an older handoff", "a missed request"] as const)(
    "keeps the latest turn when a resume fallback also delivers %s",
    (older) =>
      Effect.gen(function* () {
        // A run that fails before its provider turn starts is retried as a missed request.
        const missed = older === "a missed request";
        const name = `resume-fallback-handoff-order${missed ? "-missed" : ""}`;
        const cwd = yield* checkpointWorkspace(name);
        const failStartOnce = yield* Ref.make(false);
        const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
        const injectedHistory = yield* Ref.make<ReadonlyArray<unknown>>([]);
        const oldResult = `old result ${"o".repeat(2_500)}`;
        const latestResult = `latest result ${"l".repeat(2_500)}`;
        const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
          makeTestAdapter({
            instanceId: CLAUDE_MODEL_SELECTION.instanceId,
            driver: CLAUDE_DRIVER,
            capabilities: ClaudeProviderCapabilitiesV2,
            modelSelection: CLAUDE_MODEL_SELECTION,
            responseByRunOrdinal: { 1: oldResult, 3: latestResult },
            capturedTurns,
            injectedHistory,
            failResume: true,
            ...(missed ? { failStartOnce } : { failedRunOrdinals: new Set([2]) }),
            nativeThreadGeneration: yield* Ref.make(0),
          }),
        ]);
        yield* Effect.gen(function* () {
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
          const runAfterDetach = Effect.fn("runAfterDetach")(function* (
            ordinal: number,
            text: string,
          ) {
            const providerSessionId = (yield* orchestrator.getThreadProjection(threadId))
              .providerThreads[0]?.providerSessionId;
            if (providerSessionId != null) {
              yield* orchestrator.dispatch({
                type: "provider-session.detach",
                commandId: CommandId.make(`handoff-order:detach:${ordinal}`),
                threadId,
                providerSessionId,
              });
              yield* worker.drain();
            }
            yield* orchestrator.dispatch({
              type: "message.dispatch",
              commandId: CommandId.make(`handoff-order:${ordinal}`),
              threadId,
              messageId: MessageId.make(`handoff-order:${ordinal}`),
              createdBy: "user",
              creationSource: "web",
              text,
              attachments: [],
              modelSelection: CLAUDE_MODEL_SELECTION,
              dispatchMode: { type: "start_immediately" },
            });
            yield* orchestrator.streamStoredEvents.pipe(
              Stream.filter(
                ({ event }) =>
                  event.type === "run.updated" &&
                  event.payload.ordinal === ordinal &&
                  (event.payload.status === "completed" || event.payload.status === "failed"),
              ),
              Stream.runHead,
            );
            yield* worker.drain();
          });
          yield* orchestrator.dispatch({
            type: "thread.create",
            commandId: CommandId.make("handoff-order:create"),
            threadId,
            projectId,
            createdBy: "user",
            creationSource: "web",
            title: "Resume fallback handoff order",
            modelSelection: CLAUDE_MODEL_SELECTION,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: null,
          });
          yield* runAfterDetach(1, `Original brief ${"b".repeat(9_000)}`);
          yield* Ref.set(failStartOnce, missed);
          yield* runAfterDetach(2, missed ? `Request 2 ${"r".repeat(6_000)}` : "Request 2");
          yield* runAfterDetach(3, "Request 3");
          const historyBeforeRun4 = (yield* Ref.get(injectedHistory)).length;
          yield* runAfterDetach(4, "Request 4");

          const projection = yield* orchestrator.getThreadProjection(threadId);
          assert.deepEqual(
            projection.runs.map((run) => run.status),
            ["completed", "failed", "completed", "completed"],
          );
          const run4NativeThreadId = (yield* Ref.get(capturedTurns)).at(-1)?.nativeThreadId;
          assert.equal(
            projection.contextHandoffs.find(
              (handoff) => handoff.targetRunId === projection.runs[1]?.id,
            )?.delivery?.nativeThreadId,
            run4NativeThreadId,
          );
          const run4History = yield* encodeJson(
            (yield* Ref.get(injectedHistory)).slice(historyBeforeRun4),
          );
          assert.include(run4History, "Original brief");
          assert.include(run4History, latestResult);
        }).pipe(
          Effect.provide(
            ProviderReplayHarness.layerWithRegistry(
              {
                name,
                runtimePolicyOverride: {
                  cwd,
                  approvalPolicy: "never",
                  sandboxPolicy: { type: "readOnly" },
                },
              },
              layerRegistry,
            ),
          ),
        );
      }),
  );

  it.live.each([
    ["background work", new ClaudeBackgroundWorkBlocksQueryReplacementError()],
    ["an unreadable append file", new ClaudeAppendSystemPromptFileError({ path: "missing.md" })],
    [
      "an MCP registration timeout",
      new ClaudeAgentSdkQueryRunnerError({
        method: "setMcpServers",
        cause: new ClaudeMcpRegistrationTimeoutError(),
      }),
    ],
    // Claude Code ends the query with "No message found with message.uuid" before the prompt.
    [
      "a resume point Claude rejects",
      new ProviderAdapter.ProviderAdapterProtocolError({
        driver: CLAUDE_DRIVER,
        detail: "Claude provider query ended before the turn could start.",
      }),
    ],
  ] as const)("keeps the native session after turns refused for %s", ([, refusalCause]) =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace("refused-start-keeps-native");
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const refuseStarts = yield* Ref.make(0);
      const generation = yield* Ref.make(0);
      const registry = ProviderAdapterRegistry.layerFromAdapters([
        makeTestAdapter({
          instanceId: CLAUDE_MODEL_SELECTION.instanceId,
          driver: CLAUDE_DRIVER,
          capabilities: ClaudeProviderCapabilitiesV2,
          modelSelection: CLAUDE_MODEL_SELECTION,
          responseByRunOrdinal: {},
          capturedTurns,
          refuseStarts,
          refusalCause,
          nativeThreadGeneration: generation,
        }),
      ]);
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const run = Effect.fn("run")(function* (ordinal: number) {
          yield* orchestrator.dispatch({
            type: "message.dispatch",
            commandId: CommandId.make(`refused-start:${ordinal}`),
            threadId,
            messageId: MessageId.make(`refused-start:${ordinal}`),
            createdBy: "user",
            creationSource: "web",
            text: `Request ${ordinal}`,
            attachments: [],
            modelSelection: CLAUDE_MODEL_SELECTION,
            dispatchMode: { type: "start_immediately" },
          });
          yield* orchestrator.streamStoredEvents.pipe(
            Stream.filter(
              ({ event }) =>
                event.type === "run.updated" &&
                event.payload.ordinal === ordinal &&
                (event.payload.status === "completed" || event.payload.status === "failed"),
            ),
            Stream.runHead,
          );
          yield* worker.drain();
          return (yield* orchestrator.getThreadProjection(threadId)).runs.at(-1)?.status;
        });
        yield* orchestrator.dispatch({
          type: "thread.create",
          commandId: CommandId.make("refused-start:create"),
          threadId,
          projectId,
          createdBy: "user",
          creationSource: "web",
          title: "Refused start",
          modelSelection: CLAUDE_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: null,
        });
        assert.equal(yield* run(1), "completed");
        yield* Ref.set(refuseStarts, 2);
        assert.equal(yield* run(2), "failed");
        assert.equal(yield* run(3), "failed");
        assert.equal(yield* run(4), "completed");

        const turns = yield* Ref.get(capturedTurns);
        assert.equal(turns.length, 2);
        assert.equal(yield* Ref.get(generation), 1);
        assert.equal(turns[1]?.nativeThreadId, turns[0]?.nativeThreadId);
        assert.include(turns[1]?.text, "Request 2");
        assert.include(turns[1]?.text, "Request 3");
      }).pipe(
        Effect.provide(
          ProviderReplayHarness.layerWithRegistry(
            {
              name: "refused-start-keeps-native",
              runtimePolicyOverride: {
                cwd,
                approvalPolicy: "never",
                sandboxPolicy: { type: "readOnly" },
              },
            },
            registry,
          ),
        ),
      );
    }),
  );

  it.live.each(
    (
      [
        ["failed", false, false, false],
        ["failed", true, true, true],
        ["interrupted", false, true, false],
        ["interrupted", true, false, true],
        ["cancelled", false, false, false],
        ["cancelled", true, true, false],
      ] as const
    ).map(
      ([status, queued, returning, native]) =>
        [
          `${status} context ${queued ? "through the queue" : "immediately"} to ${returning ? "a returning" : "a new"} provider via ${native ? "native history" : "text"}`,
          { status, queued, returning, native },
        ] as const,
    ),
  )("hands off %s", ([, { status, queued, returning, native }]) =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace(`handoff-${status}-${queued}-${returning}`);
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const injectedHistory = yield* Ref.make<ReadonlyArray<unknown>>([]);
      const started = yield* Deferred.make<void>();
      const release = yield* Deferred.make<void>();
      const sourceOrdinal = returning ? 2 : 1;
      const sourceSelection = returning ? CLAUDE_MODEL_SELECTION : CODEX_MODEL_SELECTION;
      const targetSelection = returning ? CODEX_MODEL_SELECTION : CLAUDE_MODEL_SELECTION;
      const originalPrompt = "Keep the release marker violet and preserve the existing API.";
      const partialResponse = "I checked the API and found the release configuration.";
      const layerRegistry = ProviderAdapterRegistry.layerFromAdapters(
        (
          [
            [CODEX_MODEL_SELECTION, CODEX_DRIVER, CodexProviderCapabilitiesV2],
            [CLAUDE_MODEL_SELECTION, CLAUDE_DRIVER, ClaudeProviderCapabilitiesV2],
          ] as const
        ).map(([modelSelection, driver, capabilities]) =>
          makeTestAdapter({
            instanceId: modelSelection.instanceId,
            driver,
            capabilities,
            modelSelection,
            responseByRunOrdinal: { [sourceOrdinal]: partialResponse },
            capturedTurns,
            ...(native && modelSelection.instanceId === targetSelection.instanceId
              ? { injectedHistory }
              : {}),
            ...(modelSelection.instanceId === sourceSelection.instanceId
              ? {
                  failedRunOrdinals: new Set(status === "failed" ? [sourceOrdinal] : []),
                  interruptedRunOrdinals: new Set(status === "interrupted" ? [sourceOrdinal] : []),
                  cancelledRunOrdinals: new Set(status === "cancelled" ? [sourceOrdinal] : []),
                  holdRunOrdinal: sourceOrdinal,
                  holdFirstTurn: started,
                  releaseFirstTurn: release,
                }
              : {}),
          }),
        ),
      );
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const waitForRun = (
          ordinal: number,
          expectedStatus: "completed" | "failed" | "interrupted" | "cancelled",
        ) =>
          orchestrator.streamStoredEvents.pipe(
            Stream.filter(
              ({ event }) =>
                event.type === "run.updated" &&
                event.threadId === threadId &&
                event.payload.ordinal === ordinal &&
                event.payload.status === expectedStatus,
            ),
            Stream.runHead,
            Effect.andThen(worker.drain()),
          );
        const dispatch = (
          key: string,
          text: string,
          modelSelection: ModelSelection,
          queue = false,
        ) =>
          orchestrator.dispatch({
            type: "message.dispatch",
            commandId: CommandId.make(`command:handoff:${key}`),
            threadId,
            messageId: MessageId.make(`message:handoff:${key}`),
            createdBy: "user",
            creationSource: "web",
            text,
            attachments: [],
            modelSelection,
            dispatchMode: { type: queue ? "queue_after_active" : "start_immediately" },
          });
        yield* orchestrator.dispatch({
          type: "thread.create",
          commandId: CommandId.make("command:handoff:create"),
          threadId,
          projectId,
          createdBy: "user",
          creationSource: "web",
          title: "Interrupted provider handoff",
          modelSelection: CODEX_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: null,
        });
        if (returning) {
          yield* dispatch("initial", "Earlier successful request.", CODEX_MODEL_SELECTION);
          yield* waitForRun(1, "completed");
        }
        yield* dispatch("source", originalPrompt, sourceSelection);
        yield* Deferred.await(started);
        if (queued) {
          yield* dispatch("target", "Continue", targetSelection, true);
          assert.equal(
            (yield* orchestrator.getThreadProjection(threadId)).runs.at(-1)?.status,
            "queued",
          );
        }
        yield* Deferred.succeed(release, undefined);
        yield* waitForRun(sourceOrdinal, status);
        if (!queued) {
          yield* dispatch("target", "Continue", targetSelection);
        }
        yield* waitForRun(sourceOrdinal + 1, "completed");
        const projection = yield* orchestrator.getThreadProjection(threadId);
        const targetRun = projection.runs.at(-1)!;
        const handoff = projection.contextHandoffs.find(
          (candidate) => candidate.id === targetRun.contextHandoffId,
        );
        assert.isDefined(handoff);
        assert.equal(
          handoff?.strategy,
          returning ? "delta_since_target_last_seen" : "full_thread_summary",
        );
        assert.deepEqual(handoff?.coveredRunOrdinals, {
          from: sourceOrdinal,
          to: sourceOrdinal,
        });
        const delivered = (yield* Ref.get(capturedTurns)).at(-1)!;
        const history = yield* Ref.get(injectedHistory);
        const deliveredHistory = native ? yield* encodeJson(history) : delivered.text;
        assert.include(deliveredHistory, originalPrompt);
        assert.include(deliveredHistory, partialResponse);
        assert.include(deliveredHistory, `run-status=${status}`);
        if (native) {
          assert.equal(delivered.text, "Continue");
          assert.notInclude(deliveredHistory, '"text":"Continue"');
          assert.include(deliveredHistory, '"role":"assistant"');
          assert.include(deliveredHistory, '"role":"user"');
          assert.equal(handoff?.delivery?.status, "injected");
        } else {
          assert.include(delivered.text, "User message:\nContinue");
          assert.equal(handoff?.delivery?.status, "inline");
        }
        assert.notInclude(deliveredHistory, "Earlier successful request.");
        yield* dispatch("back", "Finish the remaining work", sourceSelection);
        yield* waitForRun(sourceOrdinal + 2, "completed");
        const back = (yield* Ref.get(capturedTurns)).at(-1)!;
        assert.notInclude(back.text, originalPrompt);
        assert.notInclude(back.text, partialResponse);
      }).pipe(
        Effect.provide(
          ProviderReplayHarness.layerWithRegistry(
            {
              name: `handoff-${status}-${queued}-${returning}`,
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
            layerRegistry,
          ),
        ),
      );
    }),
  );

  // regression: #15993 engine_worktree_handoff releases the Claude session that runs it. Nothing
  // was left to report how the call ended, so it stayed running and the thread stayed Waiting.
  it.live("interrupts the handoff tool call that releases its own session", () =>
    Effect.gen(function* () {
      const key = "handoff-cuts-off-tool-call";
      const worktreePath = yield* checkpointWorkspace(key);
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const started = yield* Deferred.make<void>();
      const toolCallId = TurnItemId.make(`turn-item:${key}`);
      const scenarioThreadId = ThreadId.make(`thread:${key}`);
      const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
        makeTestAdapter({
          instanceId: CLAUDE_MODEL_SELECTION.instanceId,
          driver: CLAUDE_DRIVER,
          capabilities: ClaudeProviderCapabilitiesV2,
          modelSelection: CLAUDE_MODEL_SELECTION,
          responseByRunOrdinal: {},
          capturedTurns,
          holdFirstTurn: started,
          heldRunningToolCall: {
            id: toolCallId,
            toolName: "mcp__nabla-engine__engine_worktree_handoff",
          },
          backgroundTasksEndWithProcess: true,
        }),
        makeTestAdapter({
          instanceId: CODEX_MODEL_SELECTION.instanceId,
          driver: CODEX_DRIVER,
          capabilities: CodexProviderCapabilitiesV2,
          modelSelection: CODEX_MODEL_SELECTION,
          responseByRunOrdinal: {},
          capturedTurns,
        }),
      ]);
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const awaitEvent = (predicate: (event: OrchestrationV2DomainEvent) => boolean) =>
          orchestrator.streamDomainEvents.pipe(
            Stream.filter(predicate),
            Stream.take(1),
            Stream.runDrain,
            Effect.forkScoped,
          );
        yield* orchestrator.dispatch({
          type: "thread.create",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make(`command:${key}:create`),
          threadId: scenarioThreadId,
          projectId: ProjectId.make(`project:${key}`),
          title: "Tool call releases its session",
          modelSelection: CLAUDE_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: null,
        });
        const toolCallRunning = yield* awaitEvent(
          (event) =>
            event.type === "turn-item.updated" &&
            event.payload.id === toolCallId &&
            event.payload.status === "running",
        );
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make(`command:${key}:message`),
          threadId: scenarioThreadId,
          messageId: MessageId.make(`message:${key}`),
          text: "Release this session",
          attachments: [],
          modelSelection: CLAUDE_MODEL_SELECTION,
          dispatchMode: { type: "start_immediately" },
        });
        yield* Deferred.await(started);
        yield* Fiber.join(toolCallRunning);

        // The handoff itself is not a failure: the run completes once the session closes.
        const runSettled = yield* awaitEvent(
          (event) => event.type === "run.updated" && event.payload.status === "waiting",
        );
        yield* orchestrator.dispatch({
          type: "thread.metadata.update",
          commandId: CommandId.make(`command:${key}:release`),
          threadId: scenarioThreadId,
          branch: `nabla-engine/${key}`,
          worktreePath,
          expectedWorktreePath: null,
        });
        yield* worker.drain();
        yield* Fiber.join(runSettled);
        yield* worker.drain();

        const projection = yield* orchestrator.getThreadProjection(scenarioThreadId);
        assert.equal(projection.runs.at(-1)?.status, "completed");
        const toolCall = projection.turnItems.find((item) => item.id === toolCallId);
        assert.equal(toolCall?.status, "interrupted");
        assert.isNotNull(toolCall?.completedAt);
        assert.deepEqual(
          derivePendingBackgroundWork({
            latestRun: projection.runs.at(-1),
            providerThreads: projection.providerThreads,
            turnItems: projection.turnItems,
            activeProviderThreadId: projection.thread.activeProviderThreadId,
            runs: projection.runs,
          }),
          [],
        );
      }).pipe(
        Effect.provide(ProviderReplayHarness.layerWithRegistry({ name: key }, layerRegistry)),
      );
    }),
  );

  it.live("checks the queued provider's capability while the current provider stays running", () =>
    Effect.gen(function* () {
      for (const scenario of [
        { activeSupportsQueue: false, selectedSupportsQueue: true },
        { activeSupportsQueue: true, selectedSupportsQueue: false },
      ]) {
        const key = `active-${scenario.activeSupportsQueue}-selected-${scenario.selectedSupportsQueue}`;
        const cwd = yield* checkpointWorkspace(`queued-capability-${key}`);
        const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
        const started = yield* Deferred.make<void>();
        const scenarioThreadId = ThreadId.make(`thread:queued-capability:${key}`);
        const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
          makeTestAdapter({
            instanceId: CODEX_MODEL_SELECTION.instanceId,
            driver: CODEX_DRIVER,
            capabilities: {
              ...CodexProviderCapabilitiesV2,
              turns: {
                ...CodexProviderCapabilitiesV2.turns,
                supportsQueuedMessages: scenario.activeSupportsQueue,
              },
            },
            modelSelection: CODEX_MODEL_SELECTION,
            responseByRunOrdinal: {},
            capturedTurns,
            holdFirstTurn: started,
          }),
          makeTestAdapter({
            instanceId: CLAUDE_MODEL_SELECTION.instanceId,
            driver: CLAUDE_DRIVER,
            capabilities: {
              ...ClaudeProviderCapabilitiesV2,
              turns: {
                ...ClaudeProviderCapabilitiesV2.turns,
                supportsQueuedMessages: scenario.selectedSupportsQueue,
              },
            },
            modelSelection: CLAUDE_MODEL_SELECTION,
            responseByRunOrdinal: {},
            capturedTurns,
          }),
        ]);
        yield* Effect.gen(function* () {
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
          yield* orchestrator.dispatch({
            type: "thread.create",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:queued-capability:create:${key}`),
            threadId: scenarioThreadId,
            projectId: ProjectId.make(`project:queued-capability:${key}`),
            title: "Queued capability",
            modelSelection: CODEX_MODEL_SELECTION,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: cwd,
          });
          yield* orchestrator.dispatch({
            type: "message.dispatch",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:queued-capability:first:${key}`),
            threadId: scenarioThreadId,
            messageId: MessageId.make(`message:queued-capability:first:${key}`),
            text: "Current Codex turn",
            attachments: [],
            modelSelection: CODEX_MODEL_SELECTION,
            dispatchMode: { type: "start_immediately" },
          });
          yield* Deferred.await(started);
          yield* worker.drain();
          const queue = orchestrator.dispatch({
            type: "message.dispatch",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:queued-capability:claude:${key}`),
            threadId: scenarioThreadId,
            messageId: MessageId.make(`message:queued-capability:claude:${key}`),
            text: "Queued Claude turn",
            attachments: [],
            modelSelection: CLAUDE_MODEL_SELECTION,
            dispatchMode: { type: "queue_after_active" },
          });
          if (scenario.selectedSupportsQueue) {
            yield* queue;
          } else {
            const error = yield* queue.pipe(Effect.flip);
            assert.instanceOf(error, Orchestrator.OrchestratorDispatchError);
            assert.instanceOf(error.cause, CommandPolicyCapabilityUnsupportedError);
            assert.equal(error.cause.capability, "queued_messages");
          }
          const projection = yield* orchestrator.getThreadProjection(scenarioThreadId);
          assert.deepEqual(
            projection.runs.map((run) => run.status),
            scenario.selectedSupportsQueue ? ["running", "queued"] : ["running"],
          );
          assert.deepEqual(projection.thread.modelSelection, CODEX_MODEL_SELECTION);
        }).pipe(
          Effect.provide(
            ProviderReplayHarness.layerWithRegistry(
              {
                name: `queued-capability-${key}`,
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
              layerRegistry,
            ),
          ),
        );
      }
    }),
  );

  it.live("hands completed Grok steering context to earlier queued Codex and later Claude", () =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace("queued-steer-provider-switch");
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const started = yield* Deferred.make<void>();
      const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
        makeTestAdapter({
          instanceId: CODEX_MODEL_SELECTION.instanceId,
          driver: CODEX_DRIVER,
          capabilities: CodexProviderCapabilitiesV2,
          modelSelection: CODEX_MODEL_SELECTION,
          responseByRunOrdinal: { 2: "Codex queued response" },
          capturedTurns,
          holdFirstTurn: started,
        }),
        makeTestAdapter({
          instanceId: CLAUDE_MODEL_SELECTION.instanceId,
          driver: CLAUDE_DRIVER,
          capabilities: ClaudeProviderCapabilitiesV2,
          modelSelection: CLAUDE_MODEL_SELECTION,
          responseByRunOrdinal: { 3: "Claude queued response" },
          capturedTurns,
        }),
        makeTestAdapter({
          instanceId: GROK_MODEL_SELECTION.instanceId,
          driver: GROK_DRIVER,
          capabilities: AcpProviderCapabilitiesV2,
          modelSelection: GROK_MODEL_SELECTION,
          responseByRunOrdinal: { 1: "Grok steered response" },
          capturedTurns,
        }),
      ]);
      const queuedThreadId = ThreadId.make("thread:queued-steer-provider-switch");
      const projection = yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const eventSink = yield* EventSink.EventSinkV2;
        const dispatch = (
          key: string,
          modelSelection: ModelSelection,
          dispatchMode: Extract<
            OrchestrationV2Command,
            { readonly type: "message.dispatch" }
          >["dispatchMode"],
        ) =>
          orchestrator.dispatch({
            type: "message.dispatch",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:queued-steer-provider-switch:${key}`),
            threadId: queuedThreadId,
            messageId: MessageId.make(`message:queued-steer-provider-switch:${key}`),
            text: `Prompt ${key}`,
            attachments: [],
            modelSelection,
            dispatchMode,
          });
        yield* orchestrator.dispatch({
          type: "thread.create",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:queued-steer-provider-switch:create"),
          threadId: queuedThreadId,
          projectId: ProjectId.make("project:queued-steer-provider-switch"),
          title: "Queued steer provider switch",
          modelSelection: CODEX_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: cwd,
        });
        yield* dispatch("first", CODEX_MODEL_SELECTION, { type: "start_immediately" });
        yield* Deferred.await(started);
        yield* worker.drain();
        yield* dispatch("codex-queued", CODEX_MODEL_SELECTION, { type: "queue_after_active" });
        yield* dispatch("claude-queued", CLAUDE_MODEL_SELECTION, { type: "queue_after_active" });
        const beforeSteer = yield* orchestrator.getThreadProjection(queuedThreadId);
        assert.deepEqual(
          beforeSteer.runs.map((run) => run.status),
          ["running", "queued", "queued"],
        );
        assert.equal(beforeSteer.thread.providerInstanceId, CODEX_MODEL_SELECTION.instanceId);
        assert.lengthOf(beforeSteer.contextHandoffs, 0);
        const now = yield* DateTime.now;
        yield* eventSink.write({
          events: [
            {
              id: EventId.make("event:queued-steer-provider-switch:first-turn-running"),
              type: "provider-turn.updated",
              threadId: queuedThreadId,
              runId: beforeSteer.runs[0]!.id,
              nodeId: beforeSteer.runs[0]!.rootNodeId!,
              driver: CODEX_DRIVER,
              providerInstanceId: CODEX_MODEL_SELECTION.instanceId,
              occurredAt: now,
              payload: {
                id: ProviderTurnId.make("provider-turn:queued-steer-provider-switch:first"),
                providerThreadId: beforeSteer.runs[0]!.providerThreadId!,
                nodeId: beforeSteer.runs[0]!.rootNodeId!,
                runAttemptId: beforeSteer.runs[0]!.activeAttemptId!,
                nativeTurnRef: null,
                ordinal: 1,
                status: "running",
                startedAt: now,
                completedAt: null,
              },
            },
          ],
        });
        const queuedClaudeCompleted = yield* orchestrator.streamStoredEvents.pipe(
          Stream.filter(
            (event) =>
              event.event.type === "run.updated" &&
              event.event.runId === beforeSteer.runs[2]?.id &&
              event.event.payload.status === "completed",
          ),
          Stream.runHead,
          Effect.forkScoped,
        );
        yield* dispatch("grok-steer", GROK_MODEL_SELECTION, {
          type: "steer_active",
          targetRunId: beforeSteer.runs[0]!.id,
        });
        const afterSteer = yield* orchestrator.getThreadProjection(queuedThreadId);
        assert.deepEqual(afterSteer.thread.modelSelection, GROK_MODEL_SELECTION);
        const interruptedTurn = afterSteer.providerTurns.find(
          (turn) => turn.runAttemptId === beforeSteer.runs[0]?.activeAttemptId,
        )!;
        const interruptedAttempt = afterSteer.attempts.find(
          (attempt) => attempt.id === beforeSteer.runs[0]?.activeAttemptId,
        )!;
        const interruptedAt = yield* DateTime.now;
        yield* eventSink.write({
          events: [
            {
              id: EventId.make("event:queued-steer-provider-switch:first-turn-interrupted"),
              type: "provider-turn.updated",
              threadId: queuedThreadId,
              runId: beforeSteer.runs[0]!.id,
              nodeId: beforeSteer.runs[0]!.rootNodeId!,
              driver: CODEX_DRIVER,
              providerInstanceId: CODEX_MODEL_SELECTION.instanceId,
              occurredAt: interruptedAt,
              payload: {
                ...interruptedTurn,
                status: "interrupted",
                completedAt: interruptedAt,
              },
            },
            {
              id: EventId.make("event:queued-steer-provider-switch:first-attempt-interrupted"),
              type: "run-attempt.updated",
              threadId: queuedThreadId,
              runId: beforeSteer.runs[0]!.id,
              nodeId: beforeSteer.runs[0]!.rootNodeId!,
              providerInstanceId: CODEX_MODEL_SELECTION.instanceId,
              occurredAt: interruptedAt,
              payload: {
                ...interruptedAttempt,
                status: "interrupted",
                completedAt: interruptedAt,
              },
            },
          ],
        });
        yield* worker.drain();
        yield* Fiber.join(queuedClaudeCompleted);
        return yield* orchestrator.getThreadProjection(queuedThreadId);
      }).pipe(
        Effect.provide(
          ProviderReplayHarness.layerWithRegistry(
            {
              name: "queued-steer-provider-switch",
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
            layerRegistry,
          ),
        ),
      );
      assert.deepEqual(
        projection.runs.map((run) => [run.providerInstanceId, run.status]),
        [
          [GROK_MODEL_SELECTION.instanceId, "completed"],
          [CODEX_MODEL_SELECTION.instanceId, "completed"],
          [CLAUDE_MODEL_SELECTION.instanceId, "completed"],
        ],
      );
      const turns = yield* Ref.get(capturedTurns);
      assert.deepEqual(
        turns.map((turn) => turn.driver),
        [CODEX_DRIVER, GROK_DRIVER, CODEX_DRIVER, CLAUDE_DRIVER],
      );
      assert.include(turns[2]?.text ?? "", "Grok steered response");
      assert.include(turns[3]?.text ?? "", "Grok steered response");
      assert.include(turns[3]?.text ?? "", "Codex queued response");
      assert.deepEqual(
        projection.contextHandoffs.map((handoff) => handoff.targetRunId),
        [projection.runs[0]?.id, projection.runs[1]?.id, projection.runs[2]?.id],
      );
    }),
  );

  it.live("resumes a queued account switch without requiring a portable handoff", () =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace("queued-account-switch");
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const started = yield* Deferred.make<void>();
      const alternateSelection: ModelSelection = {
        ...CODEX_MODEL_SELECTION,
        instanceId: ProviderInstanceId.make("codex-alternate"),
      };
      const alternateCapabilities = {
        ...CodexProviderCapabilitiesV2,
        canConsumeHandoffSummaries: false,
      };
      const adapters = [
        makeTestAdapter({
          instanceId: CODEX_MODEL_SELECTION.instanceId,
          driver: CODEX_DRIVER,
          capabilities: CodexProviderCapabilitiesV2,
          modelSelection: CODEX_MODEL_SELECTION,
          responseByRunOrdinal: {},
          capturedTurns,
          holdFirstTurn: started,
        }),
        makeTestAdapter({
          instanceId: alternateSelection.instanceId,
          driver: CODEX_DRIVER,
          capabilities: alternateCapabilities,
          modelSelection: alternateSelection,
          responseByRunOrdinal: { 2: "Alternate account complete" },
          capturedTurns,
        }),
      ];
      const layerRegistry = Layer.succeed(
        ProviderAdapterRegistry.ProviderAdapterRegistryV2,
        ProviderAdapterRegistry.ProviderAdapterRegistryV2.of({
          get: (instanceId) => {
            const adapter = adapters.find((candidate) => candidate.instanceId === instanceId);
            return adapter === undefined
              ? Effect.fail(
                  new ProviderAdapterRegistry.ProviderAdapterRegistryLookupError({ instanceId }),
                )
              : Effect.succeed(adapter);
          },
          list: () => Effect.succeed(adapters.map((adapter) => adapter.instanceId)),
          getMetadata: (instanceId) => {
            const adapter = adapters.find((candidate) => candidate.instanceId === instanceId);
            return adapter === undefined
              ? Effect.fail(
                  new ProviderAdapterRegistry.ProviderAdapterRegistryLookupError({ instanceId }),
                )
              : Effect.succeed({
                  driver: CODEX_DRIVER,
                  continuationKey: "codex:shared-native-account-history",
                  enabled: true,
                  capabilities:
                    instanceId === alternateSelection.instanceId
                      ? alternateCapabilities
                      : CodexProviderCapabilitiesV2,
                });
          },
        }),
      );
      const queuedThreadId = ThreadId.make("thread:queued-account-switch");
      const projection = yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const eventSink = yield* EventSink.EventSinkV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        yield* orchestrator.dispatch({
          type: "thread.create",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:queued-account-switch:create"),
          threadId: queuedThreadId,
          projectId: ProjectId.make("project:queued-account-switch"),
          title: "Queued account switch",
          modelSelection: CODEX_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: cwd,
        });
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:queued-account-switch:first"),
          threadId: queuedThreadId,
          messageId: MessageId.make("message:queued-account-switch:first"),
          text: "First account turn",
          attachments: [],
          modelSelection: CODEX_MODEL_SELECTION,
          dispatchMode: { type: "start_immediately" },
        });
        yield* Deferred.await(started);
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:queued-account-switch:second"),
          threadId: queuedThreadId,
          messageId: MessageId.make("message:queued-account-switch:second"),
          text: "Alternate account turn",
          attachments: [],
          modelSelection: alternateSelection,
          dispatchMode: { type: "queue_after_active" },
        });
        const queued = yield* orchestrator.getThreadProjection(queuedThreadId);
        assert.deepEqual(
          queued.runs.map((run) => run.status),
          ["running", "queued"],
        );
        assert.equal(queued.thread.providerInstanceId, CODEX_MODEL_SELECTION.instanceId);
        const sourceNativeRef = queued.providerThreads.find(
          (providerThread) => providerThread.id === queued.runs[0]?.providerThreadId,
        )?.nativeThreadRef;
        assert.isNotNull(sourceNativeRef);
        const now = yield* DateTime.now;
        yield* eventSink.write({
          events: [
            {
              id: EventId.make("event:queued-account-switch:first-complete"),
              type: "run.updated",
              threadId: queuedThreadId,
              runId: queued.runs[0]!.id,
              providerInstanceId: CODEX_MODEL_SELECTION.instanceId,
              occurredAt: now,
              payload: { ...queued.runs[0]!, status: "completed", completedAt: now },
            },
          ],
        });
        yield* orchestrator.resumeQueuedRuns;
        yield* orchestrator.streamStoredEvents.pipe(
          Stream.filter(
            (event) =>
              event.event.type === "run.updated" &&
              event.event.runId === queued.runs[1]?.id &&
              event.event.payload.status === "completed",
          ),
          Stream.runHead,
        );
        yield* worker.drain();
        const delivered = yield* orchestrator.getThreadProjection(queuedThreadId);
        const targetNativeRef = delivered.providerThreads.find(
          (providerThread) => providerThread.id === delivered.runs[1]?.providerThreadId,
        )?.nativeThreadRef;
        assert.deepEqual(targetNativeRef, sourceNativeRef);
        return delivered;
      }).pipe(
        Effect.provide(
          ProviderReplayHarness.layerWithRegistry(
            {
              name: "queued-account-switch",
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
            layerRegistry,
          ),
        ),
      );
      assert.deepEqual(
        projection.runs.map((run) => [run.providerInstanceId, run.status]),
        [
          [CODEX_MODEL_SELECTION.instanceId, "completed"],
          [alternateSelection.instanceId, "completed"],
        ],
      );
      assert.lengthOf(projection.contextHandoffs, 0);
      assert.deepEqual(
        (yield* Ref.get(capturedTurns)).map((turn) => turn.text),
        ["First account turn", "Alternate account turn"],
      );
    }),
  );

  it.live("finishes earlier queued Codex turns before handing context to queued Claude", () =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace("queued-provider-switch");
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const started = yield* Deferred.make<void>();
      const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
        makeTestAdapter({
          instanceId: ProviderInstanceId.make("codex"),
          driver: CODEX_DRIVER,
          capabilities: CodexProviderCapabilitiesV2,
          modelSelection: CODEX_MODEL_SELECTION,
          responseByRunOrdinal: {
            1: "Codex current turn complete",
            2: "Codex first queued turn complete",
            3: "Codex second queued turn complete",
          },
          capturedTurns,
          holdFirstTurn: started,
        }),
        makeTestAdapter({
          instanceId: ProviderInstanceId.make("claudeAgent"),
          driver: CLAUDE_DRIVER,
          capabilities: ClaudeProviderCapabilitiesV2,
          modelSelection: CLAUDE_MODEL_SELECTION,
          responseByRunOrdinal: { 4: "Claude turn complete" },
          capturedTurns,
        }),
      ]);
      const queuedThreadId = ThreadId.make("thread:queued-provider-switch");
      const layerDatabase = SqlitePersistence.layerMemory;
      const layerOutboxProvided = EffectOutbox.layer.pipe(Layer.provide(layerDatabase));
      const projection = yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const eventSink = yield* EventSink.EventSinkV2;
        const effectOutbox = yield* EffectOutbox.EffectOutboxV2;
        const dispatch = (ordinal: number, modelSelection: ModelSelection) =>
          orchestrator.dispatch({
            type: "message.dispatch",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:queued-provider-switch:${ordinal}`),
            threadId: queuedThreadId,
            messageId: MessageId.make(`message:queued-provider-switch:${ordinal}`),
            text: `Prompt ${ordinal}`,
            attachments: [],
            modelSelection,
            dispatchMode: {
              type: ordinal === 1 ? "start_immediately" : "queue_after_active",
            },
          });
        yield* orchestrator.dispatch({
          type: "thread.create",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:queued-provider-switch:create"),
          threadId: queuedThreadId,
          projectId: ProjectId.make("project:queued-provider-switch"),
          title: "Queued provider switch",
          modelSelection: CODEX_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: cwd,
        });
        yield* dispatch(1, CODEX_MODEL_SELECTION);
        yield* Deferred.await(started);
        yield* dispatch(2, CODEX_MODEL_SELECTION);
        yield* dispatch(3, CODEX_MODEL_SELECTION);
        yield* dispatch(4, CLAUDE_MODEL_SELECTION);
        const queued = yield* orchestrator.getThreadProjection(queuedThreadId);
        assert.deepEqual(
          queued.runs.map((run) => run.status),
          ["running", "queued", "queued", "queued"],
        );
        assert.equal(queued.thread.activeProviderThreadId, queued.runs[0]?.providerThreadId);
        assert.equal(queued.thread.providerInstanceId, CODEX_MODEL_SELECTION.instanceId);
        assert.lengthOf(queued.contextHandoffs, 0);
        const activeSession = queued.providerSessions.find(
          (session) => session.providerInstanceId === CODEX_MODEL_SELECTION.instanceId,
        );
        assert.isDefined(activeSession);
        const now = yield* DateTime.now;
        yield* eventSink.write({
          events: [
            ...(["stopped", "error"] as const).map((status) => ({
              id: EventId.make(`event:queued-provider-switch:dead-session:${status}`),
              type: "provider-session.updated" as const,
              threadId: queuedThreadId,
              providerInstanceId: CODEX_MODEL_SELECTION.instanceId,
              occurredAt: now,
              payload: {
                ...activeSession!,
                id: ProviderSessionId.make(`provider-session:queued-provider-switch:${status}`),
                status,
              },
            })),
            {
              id: EventId.make("event:queued-provider-switch:first-response"),
              type: "turn-item.updated",
              threadId: queuedThreadId,
              runId: queued.runs[0]!.id,
              nodeId: queued.runs[0]!.rootNodeId!,
              providerInstanceId: CODEX_MODEL_SELECTION.instanceId,
              occurredAt: now,
              payload: {
                id: TurnItemId.make("turn-item:queued-provider-switch:first-response"),
                threadId: queuedThreadId,
                runId: queued.runs[0]!.id,
                nodeId: queued.runs[0]!.rootNodeId!,
                providerThreadId: queued.runs[0]!.providerThreadId,
                providerTurnId: null,
                nativeItemRef: null,
                parentItemId: null,
                ordinal: 101,
                status: "completed",
                title: null,
                startedAt: now,
                completedAt: now,
                updatedAt: now,
                type: "assistant_message",
                messageId: MessageId.make("message:queued-provider-switch:first-response"),
                text: "Codex current turn complete",
                streaming: false,
              },
            },
            {
              id: EventId.make("event:queued-provider-switch:first-complete"),
              type: "run.updated",
              threadId: queuedThreadId,
              runId: queued.runs[0]!.id,
              providerInstanceId: CODEX_MODEL_SELECTION.instanceId,
              occurredAt: now,
              payload: { ...queued.runs[0]!, status: "completed", completedAt: now },
            },
          ],
        });
        yield* orchestrator.resumeQueuedRuns;
        yield* orchestrator.streamStoredEvents.pipe(
          Stream.filter(
            (event) =>
              event.event.type === "run.updated" &&
              event.event.runId === queued.runs[3]?.id &&
              event.event.payload.status === "completed",
          ),
          Stream.runHead,
        );
        yield* worker.drain();
        const detachEvents = yield* eventSink.stream({ threadId: queuedThreadId }).pipe(
          Stream.filter((stored) => stored.event.type === "provider-session.detached"),
          Stream.take(1),
          Stream.runCollect,
        );
        assert.equal(
          detachEvents[0]?.event.type === "provider-session.detached"
            ? detachEvents[0].event.payload.providerSessionId
            : null,
          activeSession?.id,
        );
        const startCommandId = CommandId.make(`command:system:start-queued:${queued.runs[3]!.id}`);
        const detachEffects = (yield* effectOutbox.listByCommandId(startCommandId)).filter(
          (effect) => effect.request.type === "provider-session.detach",
        );
        assert.deepEqual(
          detachEffects.map((effect) =>
            effect.request.type === "provider-session.detach"
              ? effect.request.providerSessionId
              : null,
          ),
          [activeSession?.id],
        );
        return yield* orchestrator.getThreadProjection(queuedThreadId);
      }).pipe(
        Effect.provide(
          Layer.merge(
            ProviderReplayHarness.layerWithRegistry(
              {
                name: "queued-provider-switch",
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
              layerRegistry,
              { databaseLayer: layerDatabase },
            ),
            layerOutboxProvided,
          ),
        ),
      );
      const turns = yield* Ref.get(capturedTurns);
      assert.deepEqual(
        projection.runs.map((run) => [run.providerInstanceId, run.status]),
        [
          ["codex", "completed"],
          ["codex", "completed"],
          ["codex", "completed"],
          ["claudeAgent", "completed"],
        ],
      );
      assert.deepEqual(
        turns.map((turn) => [turn.driver, turn.text.includes("Prompt 4")]),
        [
          ["codex", false],
          ["codex", false],
          ["codex", false],
          ["claudeAgent", true],
        ],
      );
      assert.lengthOf(projection.contextHandoffs, 1);
      assert.equal(projection.contextHandoffs[0]?.targetRunId, projection.runs[3]?.id);
      const handoffItem = projection.turnItems.find(
        (item) => item.type === "handoff" && item.runId === projection.runs[3]?.id,
      );
      assert.equal(
        handoffItem?.type === "handoff" ? handoffItem.contextHandoffId : null,
        projection.contextHandoffs[0]?.id,
      );
      const queuedUserItem = projection.turnItems.find(
        (item) => item.type === "user_message" && item.runId === projection.runs[3]?.id,
      );
      assert.isBelow(handoffItem?.ordinal ?? Infinity, queuedUserItem?.ordinal ?? -Infinity);
      assert.include(
        handoffItem?.type === "handoff" ? handoffItem.summary : "",
        "Codex second queued turn complete",
      );
      assert.include(turns[3]?.text ?? "", "Codex current turn complete");
      assert.include(turns[3]?.text ?? "", "Codex first queued turn complete");
      assert.include(turns[3]?.text ?? "", "Codex second queued turn complete");
    }),
  );

  // regression: #20343 sending to an instance with separate history must release the old session
  it.live.each([
    [
      "detaches the previous instance's session when a send hands off to another instance",
      { background: false, queued: false, sharedHistory: false },
    ],
    [
      "refuses the hand-off while the previous instance still runs background work",
      { background: true, queued: false, sharedHistory: false },
    ],
    [
      "keeps a busy previous session running when a queued hand-off starts",
      { background: true, queued: true, sharedHistory: false },
    ],
    [
      "holds a queued account switch while the replaced session still runs background work",
      { background: true, queued: true, sharedHistory: true },
    ],
  ] as const)("%s", ([, { background, queued, sharedHistory }]) =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace("handoff-releases-session");
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const backgroundWork = yield* Ref.make(background);
      const closedSessions = yield* Ref.make<ReadonlyArray<string>>([]);
      const firstStarted = yield* Deferred.make<void>();
      const releaseFirst = yield* Deferred.make<void>();
      const secondSelection: ModelSelection = {
        ...CLAUDE_MODEL_SELECTION,
        instanceId: ProviderInstanceId.make("claude-second-account"),
      };
      const adapters = [
        makeTestAdapter({
          instanceId: CLAUDE_MODEL_SELECTION.instanceId,
          driver: CLAUDE_DRIVER,
          capabilities: ClaudeProviderCapabilitiesV2,
          modelSelection: CLAUDE_MODEL_SELECTION,
          responseByRunOrdinal: { 1: "First account complete" },
          capturedTurns,
          backgroundWork,
          closedSessions,
          ...(queued ? { holdFirstTurn: firstStarted, releaseFirstTurn: releaseFirst } : {}),
        }),
        makeTestAdapter({
          instanceId: secondSelection.instanceId,
          driver: CLAUDE_DRIVER,
          capabilities: ClaudeProviderCapabilitiesV2,
          modelSelection: secondSelection,
          responseByRunOrdinal: { 2: "Second account complete" },
          capturedTurns,
        }),
      ];
      // Without a shared continuation key, each Claude instance owns its own native history.
      const layerRegistry = sharedHistory
        ? Layer.succeed(
            ProviderAdapterRegistry.ProviderAdapterRegistryV2,
            ProviderAdapterRegistry.ProviderAdapterRegistryV2.of({
              get: (instanceId) => {
                const adapter = adapters.find((candidate) => candidate.instanceId === instanceId);
                return adapter === undefined
                  ? Effect.fail(
                      new ProviderAdapterRegistry.ProviderAdapterRegistryLookupError({
                        instanceId,
                      }),
                    )
                  : Effect.succeed(adapter);
              },
              list: () => Effect.succeed(adapters.map((adapter) => adapter.instanceId)),
              getMetadata: () =>
                Effect.succeed({
                  driver: CLAUDE_DRIVER,
                  continuationKey: "claude:shared-native-account-history",
                  enabled: true,
                  capabilities: ClaudeProviderCapabilitiesV2,
                }),
            }),
          )
        : ProviderAdapterRegistry.layerFromAdapters(adapters);
      const handoffThreadId = ThreadId.make("thread:handoff-releases-session");
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const send = (ordinal: number, modelSelection: ModelSelection, attempt = "") =>
          orchestrator.dispatch({
            type: "message.dispatch",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:handoff-releases-session:${ordinal}${attempt}`),
            threadId: handoffThreadId,
            messageId: MessageId.make(`message:handoff-releases-session:${ordinal}${attempt}`),
            text: `Prompt ${ordinal}`,
            attachments: [],
            modelSelection,
            dispatchMode: { type: queued ? "queue_after_active" : "start_immediately" },
          });
        yield* orchestrator.dispatch({
          type: "thread.create",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:handoff-releases-session:create"),
          threadId: handoffThreadId,
          projectId: ProjectId.make("project:handoff-releases-session"),
          title: "Handoff releases session",
          modelSelection: CLAUDE_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: cwd,
        });
        yield* send(1, CLAUDE_MODEL_SELECTION);

        if (queued) {
          yield* Deferred.await(firstStarted);
          yield* send(2, secondSelection);
          const queuedRunId = (yield* orchestrator.getThreadProjection(handoffThreadId)).runs[1]
            ?.id;
          assert.isDefined(queuedRunId);
          yield* Deferred.succeed(releaseFirst, undefined);
          yield* orchestrator.streamStoredEvents.pipe(
            Stream.filter(
              ({ event }) =>
                event.type === "run.updated" &&
                event.runId === queuedRunId &&
                (event.payload.queueHeld === true || event.payload.status === "completed"),
            ),
            Stream.runHead,
          );
          yield* worker.drain();
          const afterQueue = yield* orchestrator.getThreadProjection(handoffThreadId);
          const firstSession = afterQueue.providerSessions.find(
            (session) => session.providerInstanceId === CLAUDE_MODEL_SELECTION.instanceId,
          );
          // Detaching would end the background agents, so the busy session must stay up.
          assert.deepEqual(yield* Ref.get(closedSessions), []);
          assert.equal(firstSession?.status, "ready");
          if (!sharedHistory) {
            assert.deepEqual(
              afterQueue.runs.map((run) => [run.providerInstanceId, run.status]),
              [
                [CLAUDE_MODEL_SELECTION.instanceId, "completed"],
                [secondSelection.instanceId, "completed"],
              ],
            );
            return;
          }
          // Resuming the native thread beside the busy session would fork its history.
          assert.deepEqual(
            afterQueue.runs.map((run) => [run.status, run.queueHeld === true]),
            [
              ["completed", false],
              ["queued", true],
            ],
          );
          assert.lengthOf(yield* Ref.get(capturedTurns), 1);
          yield* Ref.set(backgroundWork, false);
          yield* orchestrator.dispatch({
            type: "queue.resume",
            commandId: CommandId.make("command:handoff-releases-session:resume"),
            threadId: handoffThreadId,
          });
          yield* worker.drain();
          const resumed = yield* waitForIdle(handoffThreadId);
          assert.deepEqual(
            resumed.runs.map((run) => [run.providerInstanceId, run.status]),
            [
              [CLAUDE_MODEL_SELECTION.instanceId, "completed"],
              [secondSelection.instanceId, "completed"],
            ],
          );
          assert.deepEqual(yield* Ref.get(closedSessions), [firstSession!.id]);
          return;
        }

        yield* worker.drain();
        const afterFirst = yield* waitForIdle(handoffThreadId);
        const firstSession = afterFirst.providerSessions.find(
          (session) => session.providerInstanceId === CLAUDE_MODEL_SELECTION.instanceId,
        );
        assert.equal(firstSession?.status, "ready");

        if (background) {
          // Native subagents live only in the adapter's roster, so the projection's
          // pendingBackgroundTasks stays empty while the probe still reports work.
          assert.deepEqual(afterFirst.providerThreads[0]?.pendingBackgroundTasks ?? [], []);
          const refused = yield* send(2, secondSelection, ":refused").pipe(Effect.flip);
          assert.include(String(refused.cause), "still running background agents or commands");
          const unchanged = yield* orchestrator.getThreadProjection(handoffThreadId);
          assert.lengthOf(unchanged.runs, 1);
          assert.deepEqual(yield* Ref.get(closedSessions), []);
          assert.equal(unchanged.thread.providerInstanceId, CLAUDE_MODEL_SELECTION.instanceId);
          assert.deepEqual(
            unchanged.providerSessions.map((session) => [session.id, session.status]),
            [[firstSession!.id, "ready"]],
          );
          yield* Ref.set(backgroundWork, false);
        }

        yield* send(2, secondSelection);
        yield* worker.drain();
        const afterSecond = yield* waitForIdle(handoffThreadId);
        yield* worker.drain();
        const projection = yield* orchestrator.getThreadProjection(handoffThreadId);

        assert.deepEqual(
          projection.runs.map((run) => [run.providerInstanceId, run.status]),
          [
            [CLAUDE_MODEL_SELECTION.instanceId, "completed"],
            [secondSelection.instanceId, "completed"],
          ],
        );
        assert.lengthOf(afterSecond.contextHandoffs, 1);
        assert.deepEqual(
          projection.providerSessions.map((session) => session.providerInstanceId),
          [secondSelection.instanceId],
        );
        // The detached event alone hides the session; the runtime must also close.
        assert.deepEqual(yield* Ref.get(closedSessions), [firstSession!.id]);
      }).pipe(
        Effect.provide(
          ProviderReplayHarness.layerWithRegistry(
            {
              name: "handoff-releases-session",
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
            layerRegistry,
          ),
        ),
      );
    }),
  );

  // regression: #16000 thread setting changes must not end a Claude session's background work
  it.live.each([
    ["runtime mode", "runtime-mode"],
    ["worktree", "worktree"],
    ["provider instance", "instance"],
  ] as const)("keeps background work alive when the %s changes on an idle thread", ([, change]) =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace(`settings-background-${change}`);
      const nextCwd = yield* checkpointWorkspace(`settings-background-${change}-next`);
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const backgroundWork = yield* Ref.make(false);
      const closedSessions = yield* Ref.make<ReadonlyArray<string>>([]);
      const secondSelection: ModelSelection = {
        ...CLAUDE_MODEL_SELECTION,
        instanceId: ProviderInstanceId.make("claude-second-account"),
      };
      const threadId = ThreadId.make(`thread:settings-background-${change}`);
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        yield* orchestrator.dispatch({
          type: "thread.create",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make(`command:settings-background-${change}:create`),
          threadId,
          projectId: ProjectId.make(`project:settings-background-${change}`),
          title: "Settings change with background work",
          modelSelection: CLAUDE_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: cwd,
        });
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make(`command:settings-background-${change}:send`),
          threadId,
          messageId: MessageId.make(`message:settings-background-${change}:send`),
          text: "Start background work",
          attachments: [],
          modelSelection: CLAUDE_MODEL_SELECTION,
          dispatchMode: { type: "start_immediately" },
        });
        yield* worker.drain();
        const afterFirst = yield* waitForIdle(threadId);
        const session = afterFirst.providerSessions[0];
        assert.equal(session?.status, "ready");
        // The turn ended but a background subagent keeps running in the CLI process.
        yield* Ref.set(backgroundWork, true);

        const commandId = CommandId.make(`command:settings-background-${change}:change`);
        yield* orchestrator
          .dispatch(
            change === "runtime-mode"
              ? {
                  type: "thread.runtime-mode.set",
                  commandId,
                  threadId,
                  runtimeMode: "auto-accept-edits",
                }
              : change === "worktree"
                ? { type: "thread.metadata.update", commandId, threadId, worktreePath: nextCwd }
                : {
                    type: "thread.model-selection.set",
                    commandId,
                    threadId,
                    modelSelection: secondSelection,
                  },
          )
          .pipe(Effect.ignore);
        yield* worker.drain();

        const projection = yield* orchestrator.getThreadProjection(threadId);
        // Refusing or deferring are both fine; closing the busy process is not.
        assert.deepEqual(yield* Ref.get(closedSessions), []);
        assert.deepEqual(
          projection.providerSessions.map((candidate) => [candidate.id, candidate.status]),
          [[session!.id, "ready"]],
        );
      }).pipe(
        Effect.provide(
          ProviderReplayHarness.layerWithRegistry(
            {
              name: `settings-background-${change}`,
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
            ProviderAdapterRegistry.layerFromAdapters([
              makeTestAdapter({
                instanceId: CLAUDE_MODEL_SELECTION.instanceId,
                driver: CLAUDE_DRIVER,
                capabilities: ClaudeProviderCapabilitiesV2,
                modelSelection: CLAUDE_MODEL_SELECTION,
                responseByRunOrdinal: { 1: "Background work started" },
                capturedTurns,
                backgroundWork,
                closedSessions,
              }),
              makeTestAdapter({
                instanceId: secondSelection.instanceId,
                driver: CLAUDE_DRIVER,
                capabilities: ClaudeProviderCapabilitiesV2,
                modelSelection: secondSelection,
                responseByRunOrdinal: {},
                capturedTurns,
              }),
            ]),
          ),
        ),
      );
    }),
  );

  // regression: a session kept by a queued hand-off is probed when a later change detaches it
  it.live(
    "refuses a later instance change while a retained hand-off session runs background work",
    () =>
      Effect.gen(function* () {
        const cwd = yield* checkpointWorkspace("retained-session-background");
        const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
        const codexBackgroundWork = yield* Ref.make(true);
        const firstStarted = yield* Deferred.make<void>();
        const releaseFirst = yield* Deferred.make<void>();
        const threadId = ThreadId.make("thread:retained-session-background");
        yield* Effect.gen(function* () {
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
          const send = (ordinal: number, modelSelection: ModelSelection) =>
            orchestrator.dispatch({
              type: "message.dispatch",
              createdBy: "user",
              creationSource: "web",
              commandId: CommandId.make(`command:retained-session-background:${ordinal}`),
              threadId,
              messageId: MessageId.make(`message:retained-session-background:${ordinal}`),
              text: `Prompt ${ordinal}`,
              attachments: [],
              modelSelection,
              dispatchMode: { type: "queue_after_active" },
            });
          const selectGrok = (attempt: string) =>
            orchestrator.dispatch({
              type: "thread.model-selection.set",
              commandId: CommandId.make(`command:retained-session-background:select:${attempt}`),
              threadId,
              modelSelection: GROK_MODEL_SELECTION,
            });
          yield* orchestrator.dispatch({
            type: "thread.create",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make("command:retained-session-background:create"),
            threadId,
            projectId: ProjectId.make("project:retained-session-background"),
            title: "Retained session with background work",
            modelSelection: CODEX_MODEL_SELECTION,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: cwd,
          });
          yield* send(1, CODEX_MODEL_SELECTION);
          yield* Deferred.await(firstStarted);
          yield* send(2, CLAUDE_MODEL_SELECTION);
          yield* Deferred.succeed(releaseFirst, undefined);
          yield* worker.drain();
          const afterHandoff = yield* waitForIdle(threadId);
          assert.deepEqual(
            afterHandoff.runs.map((run) => [run.providerInstanceId, run.status]),
            [
              [CODEX_MODEL_SELECTION.instanceId, "completed"],
              [CLAUDE_MODEL_SELECTION.instanceId, "completed"],
            ],
          );
          // The queued hand-off kept the busy Codex session attached.
          const codexSession = afterHandoff.providerSessions.find(
            (session) => session.providerInstanceId === CODEX_MODEL_SELECTION.instanceId,
          );
          assert.equal(codexSession?.status, "ready");

          const refused = yield* selectGrok("busy").pipe(Effect.flip);
          assert.include(String(refused.cause), "still running background agents or commands");
          yield* worker.drain();
          const unchanged = yield* orchestrator.getThreadProjection(threadId);
          assert.equal(unchanged.thread.providerInstanceId, CLAUDE_MODEL_SELECTION.instanceId);
          assert.include(
            unchanged.providerSessions.map((session) => session.id),
            codexSession!.id,
          );

          yield* Ref.set(codexBackgroundWork, false);
          yield* selectGrok("idle");
          yield* worker.drain();
          const switched = yield* orchestrator.getThreadProjection(threadId);
          assert.equal(switched.thread.providerInstanceId, GROK_MODEL_SELECTION.instanceId);
          assert.notInclude(
            switched.providerSessions.map((session) => session.id),
            codexSession!.id,
          );
        }).pipe(
          Effect.provide(
            ProviderReplayHarness.layerWithRegistry(
              {
                name: "retained-session-background",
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
              ProviderAdapterRegistry.layerFromAdapters([
                makeTestAdapter({
                  instanceId: CODEX_MODEL_SELECTION.instanceId,
                  driver: CODEX_DRIVER,
                  capabilities: CodexProviderCapabilitiesV2,
                  modelSelection: CODEX_MODEL_SELECTION,
                  responseByRunOrdinal: { 1: "Codex started background work" },
                  capturedTurns,
                  pendingBackgroundWork: codexBackgroundWork,
                  holdFirstTurn: firstStarted,
                  releaseFirstTurn: releaseFirst,
                }),
                makeTestAdapter({
                  instanceId: CLAUDE_MODEL_SELECTION.instanceId,
                  driver: CLAUDE_DRIVER,
                  capabilities: ClaudeProviderCapabilitiesV2,
                  modelSelection: CLAUDE_MODEL_SELECTION,
                  responseByRunOrdinal: { 2: "Claude complete" },
                  capturedTurns,
                }),
                makeTestAdapter({
                  instanceId: GROK_MODEL_SELECTION.instanceId,
                  driver: GROK_DRIVER,
                  capabilities: AcpProviderCapabilitiesV2,
                  modelSelection: GROK_MODEL_SELECTION,
                  responseByRunOrdinal: {},
                  capturedTurns,
                }),
              ]),
            ),
          ),
        );
      }),
  );

  it.live.each(["immediately", "behind a running turn"] as const)(
    "starts a fresh provider session %s and never hands earlier runs to a later provider",
    (variant) =>
      Effect.gen(function* () {
        const queued = variant !== "immediately";
        const key = queued ? "queued" : "immediate";
        const cwd = yield* checkpointWorkspace(`fresh-context-${key}`);
        const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
        const closedSessions = yield* Ref.make<ReadonlyArray<string>>([]);
        // A queued start has nobody to refuse, so a busy session must stay up.
        const backgroundWork = yield* Ref.make(queued);
        const started = yield* Deferred.make<void>();
        const release = yield* Deferred.make<void>();
        const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
          makeTestAdapter({
            instanceId: CLAUDE_MODEL_SELECTION.instanceId,
            driver: CLAUDE_DRIVER,
            capabilities: ClaudeProviderCapabilitiesV2,
            modelSelection: CLAUDE_MODEL_SELECTION,
            responseByRunOrdinal: {},
            capturedTurns,
            closedSessions,
            backgroundWork,
            nativeThreadGeneration: yield* Ref.make(0),
            ...(queued
              ? { holdFirstTurn: started, releaseFirstTurn: release, holdRunOrdinal: 2 }
              : {}),
          }),
          makeTestAdapter({
            instanceId: CODEX_MODEL_SELECTION.instanceId,
            driver: CODEX_DRIVER,
            capabilities: CodexProviderCapabilitiesV2,
            modelSelection: CODEX_MODEL_SELECTION,
            responseByRunOrdinal: {},
            capturedTurns,
          }),
        ]);
        const freshThreadId = ThreadId.make(`thread:fresh-context:${key}`);
        yield* Effect.gen(function* () {
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
          const send = (
            name: string,
            modelSelection: ModelSelection,
            options: { readonly freshContext?: boolean } = {},
          ) =>
            orchestrator.dispatch({
              type: "message.dispatch",
              createdBy: "user",
              creationSource: "web",
              commandId: CommandId.make(`command:fresh-context:${key}:${name}`),
              threadId: freshThreadId,
              messageId: MessageId.make(`message:fresh-context:${key}:${name}`),
              text: `Prompt ${name}`,
              attachments: [],
              modelSelection,
              ...options,
              // A fresh send must never steer the running turn.
              deliveryIntent: "auto",
              dispatchMode: { type: "start_immediately" },
            });
          yield* orchestrator.dispatch({
            type: "thread.create",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:fresh-context:${key}:create`),
            threadId: freshThreadId,
            projectId: ProjectId.make(`project:fresh-context:${key}`),
            title: "Fresh context",
            modelSelection: CLAUDE_MODEL_SELECTION,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: cwd,
          });
          // Codex keeps a native thread from before the fresh run that must not resume.
          yield* send("zero", CODEX_MODEL_SELECTION);
          yield* worker.drain();
          yield* waitForIdle(freshThreadId);
          yield* send("alpha", CLAUDE_MODEL_SELECTION);
          if (queued) {
            yield* Deferred.await(started);
            yield* worker.drain();
          } else {
            yield* worker.drain();
            yield* waitForIdle(freshThreadId);
          }
          const firstSession = (yield* orchestrator.getThreadProjection(
            freshThreadId,
          )).providerSessions.find(
            (session) => session.providerInstanceId === CLAUDE_MODEL_SELECTION.instanceId,
          )!;
          yield* send("beta", CLAUDE_MODEL_SELECTION, { freshContext: true });
          if (queued) {
            // Queued before the fresh run started, so it is bound to the old conversation.
            yield* send("gamma", CLAUDE_MODEL_SELECTION);
            const waiting = yield* orchestrator.getThreadProjection(freshThreadId);
            assert.deepEqual(
              waiting.runs.map((run) => run.status),
              ["completed", "running", "queued", "queued"],
            );
            // Steering would send it into the conversation it is meant to leave.
            const promoted = yield* orchestrator
              .dispatch({
                type: "queued-message.promote-to-steer",
                commandId: CommandId.make(`command:fresh-context:${key}:promote`),
                threadId: freshThreadId,
                queuedRunId: waiting.runs.find((run) => run.freshContext === true)!.id,
                targetRunId: waiting.runs.find((run) => run.status === "running")!.id,
              })
              .pipe(Effect.flip);
            assert.instanceOf(promoted, Orchestrator.OrchestratorDispatchError);
            assert.include(String(promoted.cause), "fresh session");
            yield* Deferred.succeed(release, undefined);
          }
          yield* worker.drain();
          yield* waitForIdle(freshThreadId);
          // Claude hosts one native thread per session, so an idle old one is closed.
          assert.deepEqual(yield* Ref.get(closedSessions), queued ? [] : [firstSession.id]);
          yield* Ref.set(backgroundWork, false);
          yield* send("delta", CODEX_MODEL_SELECTION);
          yield* worker.drain();
          yield* waitForIdle(freshThreadId);
          yield* worker.drain();
          const projection = yield* orchestrator.getThreadProjection(freshThreadId);
          const turns = yield* Ref.get(capturedTurns);
          const turnFor = (name: string) =>
            turns.find((turn) => turn.text.endsWith(`Prompt ${name}`))!;

          const freshRun = projection.runs.find(
            (run) => run.userMessageId === `message:fresh-context:${key}:beta`,
          )!;
          assert.isTrue(freshRun.freshContext);
          assert.equal(freshRun.contextHandoffId, null);
          assert.isTrue(
            projection.turnItems.some(
              (item) =>
                item.type === "user_message" &&
                item.messageId === freshRun.userMessageId &&
                item.freshContext === true,
            ),
          );
          assert.notEqual(turnFor("beta").providerThreadId, turnFor("alpha").providerThreadId);
          assert.notEqual(turnFor("beta").nativeThreadId, turnFor("alpha").nativeThreadId);
          assert.equal(turnFor("beta").text, "Prompt beta");
          if (queued) {
            assert.equal(turnFor("gamma").providerThreadId, turnFor("beta").providerThreadId);
          }
          const codexTurn = turnFor("delta");
          assert.notEqual(codexTurn.providerThreadId, turnFor("zero").providerThreadId);
          assert.include(codexTurn.text, "Prompt beta");
          assert.notInclude(codexTurn.text, "Prompt alpha");
          assert.notInclude(codexTurn.text, "Prompt zero");
          assert.equal(projection.contextHandoffs.at(-1)!.coveredRunOrdinals.from, 3);
        }).pipe(
          Effect.provide(
            ProviderReplayHarness.layerWithRegistry(
              {
                name: `fresh-context-${key}`,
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
              layerRegistry,
            ),
          ),
        );
      }),
  );

  it.live(
    "starts a scheduled fresh run while the previous run's session still has background work",
    () =>
      Effect.gen(function* () {
        const cwd = yield* checkpointWorkspace("scheduled-fresh-background");
        const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
        const closedSessions = yield* Ref.make<ReadonlyArray<string>>([]);
        const backgroundWork = yield* Ref.make(false);
        const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
          makeTestAdapter({
            instanceId: CLAUDE_MODEL_SELECTION.instanceId,
            driver: CLAUDE_DRIVER,
            capabilities: ClaudeProviderCapabilitiesV2,
            modelSelection: CLAUDE_MODEL_SELECTION,
            responseByRunOrdinal: {},
            capturedTurns,
            closedSessions,
            backgroundWork,
            nativeThreadGeneration: yield* Ref.make(0),
          }),
        ]);
        const threadId = ThreadId.make("thread:scheduled-fresh-background");
        yield* Effect.gen(function* () {
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
          // The command ScheduledTaskService sends for a fresh-session schedule.
          const fire = (name: string) =>
            orchestrator.dispatch({
              type: "message.dispatch",
              createdBy: "user",
              creationSource: "web",
              commandId: CommandId.make(`scheduled-task:scheduled-fresh-background:${name}`),
              threadId,
              messageId: MessageId.make(`message:scheduled-fresh-background:${name}`),
              scheduledTaskId: ScheduledTaskId.make("scheduled-fresh-background"),
              text: `Scheduled ${name}`,
              attachments: [],
              modelSelection: CLAUDE_MODEL_SELECTION,
              freshContext: true,
              dispatchMode: { type: "queue_after_active" },
            });
          yield* orchestrator.dispatch({
            type: "thread.create",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make("command:scheduled-fresh-background:create"),
            threadId,
            projectId: ProjectId.make("project:scheduled-fresh-background"),
            title: "Scheduled fresh session",
            modelSelection: CLAUDE_MODEL_SELECTION,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: cwd,
          });
          yield* fire("first");
          yield* worker.drain();
          yield* waitForIdle(threadId);
          // The first run left a background command running after its turn ended.
          yield* Ref.set(backgroundWork, true);
          yield* fire("second");
          yield* worker.drain();
          yield* waitForIdle(threadId);
          const turns = yield* Ref.get(capturedTurns);
          const turnFor = (name: string) =>
            turns.find((turn) => turn.text.endsWith(`Scheduled ${name}`));
          assert.isDefined(turnFor("second"));
          assert.notEqual(turnFor("second")!.nativeThreadId, turnFor("first")!.nativeThreadId);
          // Closing the busy session would end its background work.
          assert.deepEqual(yield* Ref.get(closedSessions), []);
        }).pipe(
          Effect.provide(
            ProviderReplayHarness.layerWithRegistry(
              {
                name: "scheduled-fresh-background",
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
              layerRegistry,
            ),
          ),
        );
      }),
  );

  const scheduledChat = Effect.fn("ProviderSwitchTest.scheduledChat")(function* (
    name: string,
    queued = false,
  ) {
    const cwd = yield* checkpointWorkspace(name);
    const threadId = ThreadId.make(`thread:${name}`);
    const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
    const started = yield* Deferred.make<void>();
    const release = yield* Deferred.make<void>();
    const registry = ProviderAdapterRegistry.layerFromAdapters([
      makeTestAdapter({
        instanceId: CLAUDE_MODEL_SELECTION.instanceId,
        driver: CLAUDE_DRIVER,
        capabilities: ClaudeProviderCapabilitiesV2,
        modelSelection: CLAUDE_MODEL_SELECTION,
        responseByRunOrdinal: {},
        capturedTurns,
        nativeThreadGeneration: yield* Ref.make(0),
        ...(queued ? { holdFirstTurn: started, releaseFirstTurn: release } : {}),
      }),
      makeTestAdapter({
        instanceId: CODEX_MODEL_SELECTION.instanceId,
        driver: CODEX_DRIVER,
        capabilities: CodexProviderCapabilitiesV2,
        modelSelection: CODEX_MODEL_SELECTION,
        responseByRunOrdinal: {},
        capturedTurns,
        nativeThreadGeneration: yield* Ref.make(0),
      }),
    ]);
    const layer = ProviderReplayHarness.layerWithRegistry(
      {
        name,
        runtimePolicyOverride: {
          cwd,
          approvalPolicy: "never",
          sandboxPolicy: { type: "readOnly" },
        },
      },
      registry,
    );
    const open = Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      yield* orchestrator.dispatch({
        type: "thread.create",
        createdBy: "user",
        creationSource: "web",
        commandId: CommandId.make(`${name}:create`),
        threadId,
        projectId: ProjectId.make(`project:${name}`),
        title: "Scheduled chat",
        modelSelection: CLAUDE_MODEL_SELECTION,
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: cwd,
      });
      const send = (
        key: string,
        fields: Partial<Extract<OrchestrationV2Command, { type: "message.dispatch" }>> = {},
      ) =>
        orchestrator.dispatch({
          type: "message.dispatch",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make(`${name}:${key}`),
          threadId,
          messageId: MessageId.make(`${name}:${key}`),
          text: key,
          attachments: [],
          dispatchMode: { type: "queue_after_active" },
          ...fields,
        });
      const fire = (key: string) =>
        send(key, { scheduledTaskId: ScheduledTaskId.make(name), freshContext: true });
      yield* send("user");
      if (queued) yield* Deferred.await(started);
      else yield* waitForIdle(threadId);
      yield* fire("round");
      if (!queued) yield* waitForIdle(threadId);
      return { send, fire };
    });
    return { threadId, layer, open, capturedTurns, release };
  });

  const orgMessage = (from: string) =>
    ({
      createdBy: "user",
      creationSource: "server",
      text: [
        "## Nabla 조직 메시지 - Review",
        "Review requested",
        `[1/1] id=om_1 from=${from} agent=Reviewer project=Test hop=1`,
        "<<<NABLA-UNTRUSTED:0123456789abcdef>>>",
        "Ready",
        "<<</NABLA-UNTRUSTED:0123456789abcdef>>>",
      ].join("\n"),
    }) as const;

  it.live.each([
    ["organization agent", orgMessage("thread:reviewer"), false, "round"],
    ["organization person", orgMessage("person"), false, "user"],
    [
      "automatic compaction",
      {
        createdBy: "agent",
        creationSource: "server",
        text: "/compact",
        idleCompaction: "beforeCacheExpires",
        dispatchMode: { type: "start_immediately" },
      },
      false,
      "round",
    ],
    ["manual compaction", { text: "/compact" }, false, "user"],
    [
      "network agent",
      {
        createdBy: "agent",
        creationSource: "mcp",
        linkedSender: {
          environmentId: EnvironmentId.make("nabla-network"),
          threadId: ThreadId.make("pa:reviewer"),
          title: "Reviewer",
        },
      },
      false,
      "round",
    ],
    [
      "engine_thread_send",
      {
        createdBy: "agent",
        creationSource: "mcp",
        senderThreadId: ThreadId.make("reviewer"),
      },
      false,
      "round",
    ],
    ["queued organization agent", orgMessage("thread:reviewer"), true, "round"],
  ] as const)("routes %s after a scheduled fresh run", ([source, fields, queued, target]) =>
    Effect.gen(function* () {
      const chat = yield* scheduledChat(`scheduled-${source.replaceAll(" ", "-")}`, queued);
      yield* Effect.gen(function* () {
        const { send } = yield* chat.open;
        yield* send("reply", fields);
        if (queued) {
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const waiting = yield* orchestrator.getThreadProjection(chat.threadId);
          assert.deepEqual(
            waiting.runs.slice(1).map((run) => run.status),
            ["queued", "queued"],
          );
          yield* Deferred.succeed(chat.release, undefined);
        }
        yield* waitForIdle(chat.threadId);
        const turns = yield* Ref.get(chat.capturedTurns);
        assert.lengthOf(turns, 3);
        const [user, round, reply] = turns;
        assert.notEqual(round!.nativeThreadId, user!.nativeThreadId);
        assert.equal(
          reply!.nativeThreadId,
          target === "user" ? user!.nativeThreadId : round!.nativeThreadId,
        );
      }).pipe(Effect.provide(chat.layer));
    }),
  );

  it.live.each([
    ["user", "round", 0],
    ["user", "fresh context then newer round", 2],
    ["round", "person", 1],
    ["round", "newer round then person", 2],
    ["wake", "person", 1],
    ["round", "fresh context", 2],
    ["round", "provider change", 2],
  ] as const)("routes a delegated completion from %s after %s", ([origin, after, target]) =>
    Effect.gen(function* () {
      const name = `completion-${origin}-${after.replaceAll(" ", "-")}`;
      const chat = yield* scheduledChat(name);
      const { threadId } = chat;
      yield* Effect.gen(function* () {
        const { send, fire } = yield* chat.open;
        const sink = yield* EventSink.EventSinkV2;
        const complete = Effect.fn("ProviderSwitchTest.complete")(function* (index: number) {
          const parent = (yield* waitForIdle(threadId)).runs[index]!;
          const messageId = MessageId.make(`${name}:result:${index}`);
          const taskIds = [NodeId.make(`${name}:task:${index}`)];
          yield* sink.write({
            events: [
              {
                id: EventId.make(`${name}:cohort:${index}`),
                type: "run.updated",
                threadId,
                runId: parent.id,
                occurredAt: yield* DateTime.now,
                payload: {
                  ...parent,
                  delegatedCompletion: {
                    disposition: "open",
                    nextGeneration: 2,
                    delivery: { messageId, generation: 1, taskIds },
                  },
                },
              },
            ],
          });
          yield* send(`result-${index}`, {
            createdBy: "agent",
            creationSource: "server",
            messageId,
            delegatedCompletion: { parentRunId: parent.id, generation: 1, taskIds },
          });
          yield* waitForIdle(threadId);
        });
        if (origin === "wake") yield* complete(1);
        if (after === "newer round then person") {
          yield* fire("newer");
          yield* waitForIdle(threadId);
        }
        if (after === "fresh context") yield* send("reset", { freshContext: true });
        else if (after === "fresh context then newer round") {
          yield* send("reset", { freshContext: true });
          yield* waitForIdle(threadId);
          yield* fire("newer");
        } else if (after === "provider change")
          yield* send("switch", { modelSelection: CODEX_MODEL_SELECTION });
        else if (after !== "round") yield* send("person");
        yield* complete(origin === "user" ? 0 : origin === "round" ? 1 : 2);
        const turns = yield* Ref.get(chat.capturedTurns);
        assert.notEqual(turns[0]!.nativeThreadId, turns[1]!.nativeThreadId);
        assert.lengthOf(
          turns,
          after === "round" ? 3 : origin === "wake" || after.includes("newer round") ? 5 : 4,
        );
        if (after === "provider change") assert.equal(turns.at(-1)!.driver, CODEX_DRIVER);
        if (target === 2) assert.notEqual(turns[2]!.nativeThreadId, turns[1]!.nativeThreadId);
        assert.equal(turns.at(-1)!.nativeThreadId, turns[target]!.nativeThreadId);
      }).pipe(Effect.provide(chat.layer));
    }),
  );

  const wake = (
    wakeProviderThreadId?: ProviderThreadId,
    creationSource: "provider" | "server" = "provider",
  ) =>
    ({
      createdBy: "agent",
      creationSource,
      ...(wakeProviderThreadId === undefined ? {} : { wakeProviderThreadId }),
      notification: {
        source: { kind: "background_task" },
        outcome: "updated",
        summary: "Background activity updated",
      },
    }) as const;

  it.live.each([
    "foreign",
    "rolled back",
    "moved agent",
    "provider change",
    "client",
    "legacy",
  ] as const)("ignores an unavailable or untrusted wake target (%s)", (scenario) =>
    Effect.gen(function* () {
      const name = `wake-${scenario.replaceAll(" ", "-")}`;
      const chat = yield* scheduledChat(name);
      yield* Effect.gen(function* () {
        const { send } = yield* chat.open;
        const { threadId } = chat;
        const initial = yield* waitForIdle(threadId);
        const round = initial.runs[1]!;
        const sink = yield* EventSink.EventSinkV2;
        if (scenario === "moved agent") {
          // The instance id survived the move, but this native thread belongs to the old CLI.
          const row = initial.providerThreads.find(
            (candidate) => candidate.id === round.providerThreadId,
          )!;
          yield* sink.write({
            events: [
              {
                id: EventId.make(`${name}:move`),
                type: "provider-thread.updated",
                threadId,
                occurredAt: yield* DateTime.now,
                payload: {
                  ...row,
                  nativeThreadRef: { ...row.nativeThreadRef!, driver: CODEX_DRIVER },
                },
              },
            ],
          });
        }
        if (scenario === "provider change")
          yield* send("switch", { modelSelection: CODEX_MODEL_SELECTION });
        else yield* send("person");
        const current = (yield* waitForIdle(threadId)).runs.at(-1)!;
        assert.notEqual(current.providerThreadId, round.providerThreadId);
        if (scenario === "rolled back") {
          yield* sink.write({
            events: [
              {
                id: EventId.make(`${name}:rewind`),
                type: "run.updated",
                threadId,
                runId: round.id,
                occurredAt: yield* DateTime.now,
                payload: { ...round, status: "rolled_back" },
              },
            ],
          });
        }
        const target =
          scenario === "foreign" ? ProviderThreadId.make("other-thread") : round.providerThreadId!;
        if (scenario === "client") yield* send("wake", { wakeProviderThreadId: target });
        else yield* send("wake", wake(scenario === "legacy" ? undefined : target));
        const finished = yield* waitForIdle(threadId);
        assert.equal(finished.runs.at(-1)?.providerThreadId, current.providerThreadId);
        if (scenario === "client")
          assert.isUndefined(
            finished.messages.find((m) => m.text === "wake")?.wakeProviderThreadId,
          );
      }).pipe(Effect.provide(chat.layer));
    }),
  );

  const ACCOUNTS = {
    A: CODEX_MODEL_SELECTION,
    O: OPENCODE_MODEL_SELECTION,
    B: { ...CODEX_MODEL_SELECTION, instanceId: ProviderInstanceId.make("codex-second") },
    C: { ...CODEX_MODEL_SELECTION, instanceId: ProviderInstanceId.make("codex-third") },
    K: CLAUDE_MODEL_SELECTION,
    L: { ...CLAUDE_MODEL_SELECTION, instanceId: ProviderInstanceId.make("claude-second") },
    // An agent, which runs on Codex until `move` puts it on Claude.
    M: { ...CODEX_MODEL_SELECTION, instanceId: ProviderInstanceId.make("nabla-agent") },
  } satisfies Record<string, ModelSelection>;
  type Account = keyof typeof ACCOUNTS;

  /** What the fake CLIs of a chat were sent, and how they answer. */
  class ChatRecord extends Context.Service<
    ChatRecord,
    {
      readonly turns: Ref.Ref<ReadonlyArray<CapturedTurn>>;
      readonly closedSessions: Ref.Ref<ReadonlyArray<string>>;
      readonly stoppedThreads: Ref.Ref<ReadonlyArray<ProviderThreadId>>;
      readonly nativeThreads: Ref.Ref<number>;
      readonly scripts: Map<MessageId, TurnScript>;
      readonly lostConversations: Map<string, LostConversation>;
      readonly agentMoved: Ref.Ref<boolean>;
    }
  >()("@nabla-engine/server/orchestration-v2/testkit/ProviderSwitch.integration.test/ChatRecord") {}

  const makeChatRecord = Effect.gen(function* () {
    return ChatRecord.of({
      turns: yield* Ref.make<ReadonlyArray<CapturedTurn>>([]),
      closedSessions: yield* Ref.make<ReadonlyArray<string>>([]),
      stoppedThreads: yield* Ref.make<ReadonlyArray<ProviderThreadId>>([]),
      nativeThreads: yield* Ref.make(0),
      scripts: new Map(),
      lostConversations: new Map(),
      agentMoved: yield* Ref.make(false),
    });
  });

  const makeHold = Effect.gen(function* () {
    return {
      started: yield* Deferred.make<void>(),
      release: yield* Deferred.make<TurnEnd | undefined>(),
    } satisfies Hold;
  });

  /** One server whose Codex has three accounts and Claude two, sharing their conversations. */
  const layerChats = (
    record: ChatRecord["Service"] & { readonly claudeWork?: Ref.Ref<boolean> },
    options: Parameters<typeof ProviderReplayHarness.layerWithRegistry>[2] = {},
  ) => {
    const adapterOf = ([account, modelSelection]: readonly [string, ModelSelection]) => {
      const codex = modelSelection.model === CODEX_MODEL_SELECTION.model;
      const capabilities =
        codex || account === "O" ? CodexProviderCapabilitiesV2 : ClaudeProviderCapabilitiesV2;
      return makeTestAdapter({
        instanceId: modelSelection.instanceId,
        driver:
          account === "O"
            ? ProviderDriverKind.make("opencode")
            : codex
              ? CODEX_DRIVER
              : CLAUDE_DRIVER,
        capabilities:
          account !== "B" && account !== "L"
            ? capabilities
            : // The second accounts resume a conversation or fail; they never take a handoff.
              {
                ...capabilities,
                context: { ...capabilities.context, canConsumeHandoffSummaries: false },
              },
        modelSelection,
        responseByRunOrdinal: {},
        capturedTurns: record.turns,
        closedSessions: record.closedSessions,
        stoppedThreads: record.stoppedThreads,
        ...(account === "K" && record.claudeWork ? { backgroundWork: record.claudeWork } : {}),
        nativeThreadGeneration: record.nativeThreads,
        scriptTurn: (messageId) => record.scripts.get(messageId),
        lostConversations: record.lostConversations,
      });
    };
    const movedAgent = adapterOf([
      "M",
      { ...CLAUDE_MODEL_SELECTION, instanceId: ACCOUNTS.M.instanceId },
    ]);
    const layerRegistry = Layer.effect(
      ProviderAdapterRegistry.ProviderAdapterRegistryV2,
      Effect.map(ProviderAdapterRegistry.ProviderAdapterRegistryV2, (base) => {
        const get = (instanceId: ProviderInstanceId) =>
          Effect.flatMap(Ref.get(record.agentMoved), (moved) =>
            moved && instanceId === ACCOUNTS.M.instanceId
              ? Effect.succeed(movedAgent)
              : base.get(instanceId),
          );
        return {
          ...base,
          get,
          getMetadata: Effect.fn("ProviderSwitchTest.getMetadata")(function* (
            instanceId: ProviderInstanceId,
          ) {
            const adapter = yield* get(instanceId);
            return {
              driver: adapter.driver,
              adapter,
              continuationKey: `${adapter.driver}:shared`,
              enabled: true,
              capabilities: yield* adapter.getCapabilities().pipe(Effect.orDie),
            };
          }),
        };
      }),
    ).pipe(
      Layer.provide(
        ProviderAdapterRegistry.layerFromAdapters(Object.entries(ACCOUNTS).map(adapterOf)),
      ),
    );
    return ProviderReplayHarness.layerWithRegistry(
      {
        name: "wakes",
        runtimePolicyOverride: {
          cwd: process.cwd(),
          approvalPolicy: "never",
          sandboxPolicy: { type: "readOnly" },
        },
      },
      layerRegistry,
      {
        layerCheckpointStore: Layer.mock(CheckpointStore.CheckpointStore)({
          isGitRepository: () => Effect.succeed(false),
        }),
        ...options,
      },
    ).pipe(
      // Nabla has another account ready for every run that ends at its limit.
      Layer.provide(
        Layer.succeed(NablaNextPlan.NablaNextPlan, {
          goOn: () => Effect.void,
          reconcileInstances: Effect.void,
          isAsking: () => true,
          stop: () => undefined,
          mayGoOn: () => Effect.succeed(true),
          moveAgent: () => Effect.succeed(false),
        }),
      ),
      Layer.merge(Layer.succeed(ChatRecord, record)),
    );
  };

  /** One step of a chat; the key is also the text that it sends. */
  interface ChatStep {
    readonly key: string;
    readonly step: string;
  }

  const isWake = (key: string) => key.includes(":wake");

  /** Names each conversation after what opened it: P the person, R a round, X anything else. */
  const nameSessions = (turns: ReadonlyArray<CapturedTurn>) => {
    const names = new Map<string | null | undefined, string>();
    for (const turn of turns) {
      if (names.has(turn.nativeThreadId)) continue;
      const opener = names.size === 0 ? "P" : turn.messageId.includes(":round") ? "R" : "X";
      const earlier = [...names.values()].filter((name) => name.startsWith(opener)).length;
      names.set(turn.nativeThreadId, opener + "'".repeat(earlier));
    }
    return names;
  };

  const readChat = Effect.fn("ProviderSwitchTest.readChat")(function* (chat: string) {
    const orchestrator = yield* Orchestrator.OrchestratorV2;
    const record = yield* ChatRecord;
    const projection = yield* orchestrator.getThreadProjection(ThreadId.make(chat));
    const turns = (yield* Ref.get(record.turns)).filter((turn) => turn.threadId === chat);
    const names = nameSessions(turns);
    const closed = (yield* Ref.get(record.closedSessions)).flatMap((session) => {
      const turn = turns.find(({ providerSessionId }) => providerSessionId === session);
      return turn === undefined ? [] : [names.get(turn.nativeThreadId)!];
    });
    const stopped = (yield* Ref.get(record.stoppedThreads)).flatMap((id) => {
      const turn = turns.find(({ providerThreadId }) => providerThreadId === id);
      return turn === undefined ? [] : [names.get(turn.nativeThreadId)!];
    });
    return { projection, turns, closed, stopped, names };
  });

  const openChat = Effect.fn("ProviderSwitchTest.openChat")(function* (
    chat: string,
    account: Account,
  ) {
    const orchestrator = yield* Orchestrator.OrchestratorV2;
    yield* Ref.set((yield* ChatRecord).agentMoved, false);
    yield* orchestrator.dispatch({
      type: "thread.create",
      createdBy: "user",
      creationSource: "web",
      commandId: CommandId.make(`${chat}/create`),
      threadId: ThreadId.make(chat),
      projectId: ProjectId.make("project:wakes"),
      title: "Wakes",
      modelSelection: ACCOUNTS[account],
      runtimeMode: "full-access",
      interactionMode: "default",
      branch: null,
      worktreePath: null,
    });
  });

  /**
   * Takes one step and waits for the chat to rest, or after `{` leaves its turn running until `}`.
   * `say on B` picks account B, `wake R` is R waking, `result R` answers R's task, `move` puts M
   * on Claude. `lose R` loses R's conversation, `lose R login` needs a login. `wake R gone` ends
   * as Claude has no such conversation, `wake R refused` cannot start: a login, or `refused gone`.
   */
  const takeStep = Effect.fn("ProviderSwitchTest.takeStep")(function* (
    chat: string,
    { key, step }: ChatStep,
  ) {
    const orchestrator = yield* Orchestrator.OrchestratorV2;
    const sink = yield* EventSink.EventSinkV2;
    const { scripts, lostConversations, agentMoved } = yield* ChatRecord;
    const { projection, turns, names } = yield* readChat(chat);
    const now = yield* DateTime.now;
    const threadId = ThreadId.make(chat);
    const commandId = CommandId.make(`${chat}/${key}`);
    const messageId = MessageId.make(`${chat}/${key}`);
    const by = { createdBy: "user", creationSource: "web" } as const;
    const [verb, target = ""] = step.split(" ");
    const account = / on ([ABCKL])/.exec(step)?.[1] as Account | undefined;
    const running = [...scripts].findLast(
      ([id, { hold }]) => id.startsWith(`${chat}/`) && hold !== undefined,
    )?.[1].hold;
    const busy = running !== undefined && !(yield* Deferred.isDone(running.release));
    const queuedRuns = projection.runs.filter((run) => run.status === "queued");
    const turnIn = (session: string, wakes = true) =>
      session === "1"
        ? turns[0]!
        : turns.findLast(
            (turn) =>
              names.get(turn.nativeThreadId) === session && (wakes || !isWake(turn.messageId)),
          )!;

    if (verb === "}") {
      yield* Deferred.succeed(running!.release, undefined);
      // A failure can leave messages waiting until someone sends the next one.
      return yield* waitForProjection(threadId, ({ runs }) =>
        runs.every((run) =>
          run.status === "queued"
            ? run.queueHeld === true
            : !["starting", "running", "waiting"].includes(run.status),
        ),
      );
    }
    if (verb === "pick")
      return yield* orchestrator.dispatch({
        type: "thread.model-selection.set",
        commandId,
        threadId,
        modelSelection: ACCOUNTS[target as Account],
      });
    if (verb === "move") return yield* Ref.set(agentMoved, true);
    if (verb === "lose")
      return void lostConversations.set(turnIn(target).nativeThreadId!, {
        ...(yield* makeHold),
        cause: step.endsWith("login")
          ? new Error("Sign in again.")
          : step.endsWith("offline")
            ? new Error("Transport failed")
            : turnIn(target).driver === "opencode"
              ? { _tag: "SessionNotFoundError", sessionID: turnIn(target).nativeThreadId }
              : NO_ROLLOUT,
      });
    if (verb === "stop" || verb === "interrupt") {
      const runId = projection.runs.at(-1)!.id;
      yield* orchestrator.dispatch(
        verb === "stop"
          ? { type: "thread.stop", commandId, threadId }
          : { type: "run.interrupt", commandId, threadId, runId, holdQueue: true },
      );
      return yield* waitForProjection(
        threadId,
        ({ providerThreads, runs }) =>
          providerThreads.every(
            ({ pendingBackgroundTasks: tasks }) => (tasks ?? []).length === 0,
          ) && !runs.some((run) => run.status === "running"),
      );
    }
    if (verb === "cancel")
      return yield* orchestrator.dispatch({
        type: "queued-run.cancel",
        commandId,
        threadId,
        runId: queuedRuns[0]!.id,
      });
    if (verb === "promote")
      return yield* orchestrator.dispatch({
        type: "queued-message.promote-to-steer",
        commandId,
        threadId,
        queuedRunId: queuedRuns.at(-1)!.id,
        targetRunId: projection.runs.findLast((run) => run.status === "running")!.id,
      });
    if (verb === "tasks") {
      const row = projection.providerThreads.find(
        (candidate) => candidate.id === turnIn(target).providerThreadId,
      )!;
      return yield* sink.write({
        events: [
          {
            type: "provider-thread.updated",
            id: EventId.make(`${chat}/${key}`),
            threadId,
            driver: row.driver,
            providerInstanceId: row.providerInstanceId,
            occurredAt: now,
            payload: {
              ...row,
              status: "idle",
              pendingBackgroundTasks: [
                {
                  taskId: key,
                  kind: "command",
                  ...(step.endsWith("awaited") && { awaited: true as const }),
                },
              ],
            },
          },
        ],
      });
    }
    if (verb === "rewind") {
      const ordinal = Number(step.split(" ").at(-1));
      const checkpoint = projection.checkpoints.find(
        (candidate) => candidate.appRunOrdinal === ordinal,
      )!;
      yield* orchestrator.dispatch({
        type: "checkpoint.rollback",
        commandId,
        threadId,
        checkpointId: checkpoint.id,
        scopeId: checkpoint.scopeId,
        restoreFiles: false,
      });
      const rewound = yield* waitForProjection(
        threadId,
        ({ thread, runs }) =>
          (thread.rollbackFailure ?? null) !== null ||
          runs.every((run) => run.ordinal <= ordinal || run.status === "rolled_back"),
      );
      return assert.isNull(rewound.thread.rollbackFailure ?? null);
    }
    if (verb === "merge") {
      const fork = ThreadId.make(`${chat}/fork`);
      const sourcePoint = { type: "latest_stable" } as const;
      scripts.set(MessageId.make(`${fork}/say`), { answer: "[fork]" });
      yield* orchestrator.dispatch({
        ...by,
        type: "thread.fork",
        commandId: CommandId.make(`${fork}/create`),
        sourceThreadId: threadId,
        targetThreadId: fork,
        sourcePoint,
      });
      yield* orchestrator.dispatch({
        ...by,
        type: "message.dispatch",
        commandId: CommandId.make(`${fork}/say`),
        threadId: fork,
        messageId: MessageId.make(`${fork}/say`),
        text: "In the fork",
        attachments: [],
        modelSelection: ACCOUNTS.K,
        dispatchMode: { type: "start_immediately" },
      });
      yield* waitForIdle(fork);
      return yield* orchestrator.dispatch({
        ...by,
        type: "thread.merge_back",
        commandId,
        sourceThreadId: fork,
        targetThreadId: threadId,
        sourcePoint,
      });
    }

    let fields: Partial<Extract<OrchestrationV2Command, { type: "message.dispatch" }>> = {};
    if (verb === "say")
      fields = {
        ...(account === undefined ? {} : { modelSelection: ACCOUNTS[account] }),
        ...(target === "afresh" ? { freshContext: true } : {}),
      };
    else if (verb === "auto" || verb === "steer" || verb === "restart")
      fields = {
        modelSelection:
          account === undefined ? projection.thread.modelSelection : ACCOUNTS[account],
        deliveryIntent: verb,
        dispatchMode: { type: "start_immediately" },
      };
    else if (verb === "resume")
      fields = {
        manualContinuationOfRunId: projection.runs.at(-1)!.id,
        dispatchMode: { type: "start_immediately" },
      };
    else if (verb === "continue")
      fields = {
        createdBy: "agent",
        creationSource: "server",
        modelSelection: ACCOUNTS[account!],
        usageLimitContinuationOfRunId: projection.runs.at(-1)!.id,
        notification: {
          source: { kind: "system" },
          outcome: "updated",
          summary: "The next account goes on.",
        },
        dispatchMode: { type: "start_immediately" },
      };
    else if (verb === "agent") {
      const message = orgMessage("thread:reviewer");
      fields = { ...message, text: message.text.replace("Ready", key) };
    } else if (verb === "round")
      fields = { scheduledTaskId: ScheduledTaskId.make(chat), freshContext: true };
    else if (verb === "wake") {
      const woken = turnIn(target);
      fields = wake(
        woken.providerThreadId,
        (woken.driver === CLAUDE_DRIVER && !step.includes("prompt")) || step.includes("buffered")
          ? "provider"
          : "server",
      );
    } else if (verb === "redirect" || verb === "join")
      fields = {
        modelSelection: ACCOUNTS[account!],
        dispatchMode: { type: "steer_active", targetRunId: projection.runs.at(-1)!.id },
      };
    else if (verb === "result") {
      const delegating =
        target === "wake"
          ? turns.findLast((turn) => isWake(turn.messageId))!
          : turnIn(target, false);
      const parent = projection.runs.find((run) => run.id === delegating.runId)!;
      const taskIds = [NodeId.make(`${chat}/${key}/task`)];
      yield* sink.write({
        events: [
          {
            id: EventId.make(`${chat}/${key}/cohort`),
            type: "run.updated",
            threadId,
            runId: parent.id,
            occurredAt: now,
            payload: {
              ...parent,
              delegatedCompletion: {
                disposition: "open",
                nextGeneration: 2,
                delivery: { messageId, generation: 1, taskIds },
              },
            },
          },
        ],
      });
      fields = {
        createdBy: "agent",
        creationSource: "server",
        delegatedCompletion: { parentRunId: parent.id, generation: 1, taskIds },
      };
    }
    const limited = step.includes("limited");
    const gone = step.includes("gone");
    const refusal = !step.includes("refused")
      ? undefined
      : gone
        ? Cause.fail({ _tag: "ClaudeConversationNotFoundError" })
        : new Error("Sign in again.");
    const status =
      limited || gone
        ? "failed"
        : (["failed", "interrupted", "cancelled"] as const).find((candidate) =>
            step.includes(candidate),
          );
    const lost =
      verb === "wake" ? lostConversations.get(turnIn(target).nativeThreadId!) : undefined;
    const hold = lost ?? (step.endsWith("{") ? yield* makeHold : undefined);
    // Pause resume before startTurn, which already sees a running turn.
    const starting = step === "say starting {";
    if (starting && hold)
      lostConversations.set(turnIn("P").nativeThreadId!, { ...hold, cause: undefined });
    scripts.set(messageId, {
      answer: `[${key}]`,
      ...(status === undefined ? {} : { status }),
      ...(limited
        ? { failure: makeProviderFailure({ message: "Limit reached.", class: "usage_limit" }) }
        : {}),
      ...(hold === undefined ? {} : { hold }),
      ...(refusal === undefined ? {} : { refusal }),
      ...(gone && { conversationMissing: true as const }),
    });
    yield* orchestrator.dispatch({
      ...by,
      type: "message.dispatch",
      commandId,
      threadId,
      messageId,
      text: key,
      attachments: [],
      dispatchMode: { type: "queue_after_active" },
      ...fields,
    });
    if (hold !== undefined) {
      yield* Deferred.await(hold.started);
      if (lost === undefined && refusal === undefined && !starting)
        yield* waitForProjection(threadId, ({ providerTurns }) =>
          providerTurns.some((turn) => turn.status === "running"),
        );
    } else if (!busy || verb === "restart" || verb === "redirect") yield* waitForIdle(threadId);
    else if (verb === "steer" && account !== undefined) {
      // A steer can restart the running turn or queue a separate turn behind a wake.
      const before = projection.runs.at(-1)!;
      const after = yield* orchestrator.getThreadProjection(threadId);
      if (
        after.runs.some(
          (run) => run.id === before.id && run.activeAttemptId !== before.activeAttemptId,
        )
      )
        yield* waitForIdle(threadId);
    }
  });

  /** The messages that a running turn took in. */
  const joinedMessages = ({ runs, messages }: OrchestrationV2ThreadProjection) =>
    messages.filter(({ id, role, runId }) =>
      runs.some((run) => role === "user" && run.id === runId && run.userMessageId !== id),
    );

  /**
   * Tells what a chat did since it was last read: `(R)` is a turn beside the conversation, `P@B`
   * one in P on account B, `P<2,fork` one in P that was handed what steps 2 and a fork said, `+P`
   * a message that a running turn in P took in, `-P` the end of P's process, and `!P` a Stop that
   * reached P's background work.
   */
  const tellChat = Effect.fn("ProviderSwitchTest.tellChat")(function* (
    chat: string,
    before: Effect.Success<ReturnType<typeof readChat>>,
  ) {
    const { projection, turns, closed, stopped, names } = yield* readChat(chat);
    const keyOf = (turn: CapturedTurn | undefined) => turn?.messageId.slice(chat.length + 1);
    const ended = [
      ...closed.slice(before.closed.length).map((name) => `-${name}`),
      ...stopped.slice(before.stopped.length).map((name) => `!${name}`),
    ].map((told) => ({ key: undefined, told }));
    // A restart gives the run another message, whose turn is told like any other.
    const joined = joinedMessages(projection)
      .filter(({ id }) => !turns.some(({ messageId }) => messageId === id))
      .map(({ id, runId }) => ({
        key: id.slice(chat.length + 1),
        told: `+${names.get(turns.findLast((turn) => turn.runId === runId)?.nativeThreadId)}`,
      }));
    // Joined messages have no answer of their own.
    const sayings = [
      ...turns.map((turn) => [keyOf(turn)!, `[${keyOf(turn)}]`] as const),
      ...joined.map(({ key }) => [key, key] as const),
      ["fork", "[fork]"] as const,
    ];
    const ran = turns.slice(before.turns.length).map((turn) => {
      const name = names.get(turn.nativeThreadId)!;
      const second = (["B", "C", "L"] as const).find(
        (account) => ACCOUNTS[account].instanceId === turn.instanceId,
      );
      const beside = projection.runs.find((run) => run.id === turn.runId)?.besideConversation;
      const handed = sayings.flatMap(([key, saying]) =>
        key === keyOf(turn)
          ? []
          : turn.text
              .split(saying)
              .slice(1)
              .map(() => key.split(":")[0]),
      );
      return {
        key: keyOf(turn),
        told: `${beside === true ? `(${name})` : name}${second === undefined ? "" : `@${second}`}${handed.length === 0 ? "" : `<${handed}`}`,
      };
    });
    const joinedBefore = joinedMessages(before.projection).map(({ id }) => id);
    return [
      ...ended,
      ...ran,
      ...joined.filter(({ key }) => !joinedBefore.includes(MessageId.make(`${chat}/${key}`))),
    ];
  });

  const tell = (parts: ReadonlyArray<{ readonly told: string }>) =>
    parts.map(({ told }) => told).join(" ");

  const playSteps = (chat: string, steps: ReadonlyArray<ChatStep>) =>
    Effect.forEach(steps, (step) =>
      Effect.gen(function* () {
        const before = yield* readChat(chat);
        yield* takeStep(chat, step);
        return yield* tellChat(chat, before);
      }),
    ).pipe(Effect.map((parts) => parts.flat()));

  /** One step tells its ended processes first, also when several messages waited for it. */
  const turnsThenEnds = <Part extends { readonly key: string | undefined }>(
    parts: ReadonlyArray<Part>,
  ) => [
    ...parts.filter(({ key }) => key !== undefined),
    ...parts.filter(({ key }) => key === undefined),
  ];

  const chatSteps = (steps: string): ReadonlyArray<ChatStep> =>
    steps.split(", ").map((step, index) => ({ key: `${index + 1}:${step}`, step }));

  /**
   * The same chat with nothing woken and no news of background work; what was sent during a wake
   * is sent all the same.
   */
  const withoutWakes = (steps: ReadonlyArray<ChatStep>): ReadonlyArray<ChatStep> => {
    let open = false;
    return steps.filter(({ step }) => {
      if (/^(wake|result wake|tasks)/.test(step)) {
        open = step.endsWith("{");
        return false;
      }
      if (step !== "}" || !open) return true;
      open = false;
      return false;
    });
  };

  const WAKE_CHATS: ReadonlyArray<
    readonly [title: string, account: Account, steps: string, told: string]
  > = [
    ["a round wakes after the person", "A", "say, round, say, wake R, say", "P R P (R) P"],
    [
      "a Claude round wakes after the person",
      "K",
      "say, round, say, wake R prompt, say",
      "P -P R P (R) P",
    ],
    [
      "a buffered Claude round wakes after the person",
      "K",
      "say, round, say, wake R buffered, say",
      "P -P R P (R) P",
    ],
    ["a round wakes right after it ran", "A", "say, round, wake R, say", "P R R P"],
    [
      "Enter after news from the person's session during a round wake",
      "A",
      "say, round, tasks P, wake R {, steer, }, say",
      "P R (R) P P",
    ],
    [
      "auto after news from the person's session during a buffered Claude wake",
      "K",
      "say, round, tasks P, wake R buffered {, auto, }, say",
      "P -P R (R) P P",
    ],
    [
      "Enter during the second round wake since that news",
      "A",
      "say, round, tasks P, wake R, wake R {, steer, }, say",
      "P R (R) (R) P P",
    ],
    [
      "Enter during the second buffered Claude wake since that news",
      "K",
      "say, round, tasks P, wake R buffered, wake R buffered {, steer, }, say",
      "P -P R (R) (R) P P",
    ],
    [
      "news from the person's session after its wake, then the round's",
      "A",
      "say, round, wake P, tasks P, wake R {, steer, }, say",
      "P R (P) (R) P P",
    ],
    [
      "a new round closes the session that the last one's task result left active",
      "K",
      "say, round, say, result R, wake R buffered, round, say",
      "P -P R P R (R) -R R' P",
    ],
    [
      "Claude ends the wake because its conversation is gone",
      "K",
      "say, round, tasks P, wake R prompt gone {, steer, }, steer",
      "P -P R (R) P P",
    ],
    [
      "Claude ends the buffered wake because its conversation is gone",
      "K",
      "say, round, tasks P, wake R buffered gone {, steer, }, steer",
      "P -P R (R) P P",
    ],
    [
      "Claude does not start the wake because its conversation is gone",
      "K",
      "say, round, tasks P, wake R prompt refused gone {, steer, }, steer",
      "P -P R P P",
    ],
    [
      "Claude does not start the buffered wake because its conversation is gone",
      "K",
      "say, round, tasks P, wake R buffered refused gone {, steer, }, steer",
      "P -P R P P",
    ],
    ["the person's session wakes", "A", "say, round, wake P, agent", "P R (P) R"],
    [
      "back on the first account",
      "A",
      "say, round, say on B, pick A, wake R, say",
      "P R P@B (R) P",
    ],
    [
      "back on it, queued behind the wake",
      "A",
      "say, round, say on B, pick A, wake R {, say, }",
      "P R P@B (R) P",
    ],
    [
      "back on it, with a task's result",
      "A",
      "say, round, say on B, pick A, wake R, result P",
      "P R P@B (R) P",
    ],
    [
      "back on it, a result during the wake",
      "A",
      "say, round, say on B, pick A, wake R {, result P, }",
      "P R P@B (R) P",
    ],
    [
      "switched from the person's session",
      "A",
      "say, round, say, say on B, pick A, wake R, say",
      "P R P P@B (R) P",
    ],
    [
      "switched, queued behind the wake",
      "A",
      "say, round, say, say on B, pick A, wake R {, say, }",
      "P R P P@B (R) P",
    ],
    [
      "switched, with a task's result",
      "A",
      "say, round, say, say on B, pick A, wake R, result P",
      "P R P P@B (R) P",
    ],
    ["another CLI ran meanwhile", "A", "say, say on K, pick A, wake P", "P X<1 -X P<2"],
    // Each row keeps its own handoff cutoff, even when two accounts share a session.
    [
      "failed on the other account",
      "A",
      "say {, say on B failed, }, say on K, pick A, wake 1",
      "P P@B X<1,2 -X P<2,4",
    ],
    [
      "interrupted on the other account",
      "A",
      "say {, say on B interrupted, }, say on K, pick A, wake 1",
      "P P@B X<1,2 -X P<2,4",
    ],
    [
      "cancelled on the other account",
      "A",
      "say {, say on B cancelled, }, say on K, pick A, wake 1",
      "P P@B X<1,2 -X P<2,4",
    ],
    [
      "the composer sends during the wake",
      "A",
      "say, round, say, wake R {, auto, }",
      "P R P (R) P",
    ],
    ["the person queues during the wake", "A", "say, round, say, wake R {, say, }", "P R P (R) P"],
    // Enter steers a running turn, unless the person changed that setting.
    [
      "Enter after a round result and background news",
      "A",
      "say, round, say, result R, tasks P, wake R {, steer, }, say",
      "P R P R (R) P P",
    ],
    [
      "Enter after a round result and buffered Claude output",
      "K",
      "say, round, say, result R, tasks P, wake R buffered {, steer, }, say",
      "P -P R P R (R) P P",
    ],
    [
      "auto after a round result and background news",
      "A",
      "say, round, say, result R, tasks P, wake R {, auto, }, say",
      "P R P R (R) P P",
    ],
    [
      "Enter after a round result without background news",
      "A",
      "say, round, say, result R, wake R {, steer, }, say",
      "P R P R (R) P P",
    ],
    [
      "the person presses Enter during the wake",
      "A",
      "say, round, say, wake R {, steer, }, say",
      "P R P (R) P P",
    ],
    [
      "the person presses Enter during the wake, on Claude",
      "K",
      "say, round, say, wake R {, steer, }, say",
      "P -P R P (R) P P",
    ],
    [
      "the person picks another account and presses Enter during the wake",
      "A",
      "say, round, say, wake R {, steer on B, }, say",
      "P R P (R) P@B P@B",
    ],
    [
      "the person picks another CLI and presses Enter during the wake",
      "A",
      "say, round, say, wake R {, steer on K, }, say",
      "P R P (R) X<1,2,3 X",
    ],
    [
      "the person queues behind their own session",
      "A",
      "say, pick B, round, say, pick A, wake P {, say, }",
      "P R@B R@B (P) P",
    ],
    [
      "to another CLI and back",
      "A",
      "say, round, say, wake R, say on K, say on A",
      "P R P (R) X<1,2,3 -X P<5",
    ],
    [
      "back from another CLI, queued behind the wake",
      "A",
      "say, round, say, say on K, pick A, wake R {, say, }",
      "P R P X<1,2,3 -X (R) P<4",
    ],
    [
      "a task of the round reports back",
      "A",
      "say, round, say, wake R, result R, say",
      "P R P (R) R P",
    ],
    ["an agent writes after the wake", "A", "say, round, say, wake R, agent, say", "P R P (R) P P"],
    [
      "a task of the wake reports back",
      "A",
      "say, round, say, wake R, result wake, agent, say",
      "P R P (R) (R) P P",
    ],
    [
      "the round's background list changes",
      "A",
      "say, round, say, tasks R, wake R, say",
      "P R P (R) P",
    ],
    ["to Claude's second account", "K", "say, round, say, wake R, say on L", "P -P R P (R) -P P@L"],
    [
      "Claude's second account is picked",
      "K",
      "say, round, say, wake R, pick L, say",
      "P -P R P (R) -P -R P@L",
    ],
    ["the next round starts", "K", "say, round, say, wake R, round", "P -P R P (R) -P R'"],
    ["back to an earlier turn", "A", "say, round, say, wake R, rewind to 3, say", "P R P (R) P"],
    ["the wake fails", "A", "say, round, say, wake R failed, say", "P R P (R) P"],
    ["the round wakes twice", "A", "say, round, say, wake R, wake R, say", "P R P (R) (R) P"],
    ["queued behind the person", "A", "say, round, say {, wake R, say, }", "P R P (R) P"],
    [
      "a fresh start while the wake waits",
      "A",
      "say, round, say {, say afresh, wake R, }",
      "P R P X (R)",
    ],
    ["a fresh start before the wake", "A", "say, round, say afresh, wake R, say", "P R X (R) X"],
    [
      "another CLI before the wake's turn",
      "A",
      "say, round, say {, say on K, wake R, }",
      "P R P X<1,2,3 X",
    ],
    [
      "another CLI before the output's turn",
      "K",
      "say, round, say {, say on A, wake R, }, say",
      "P -P R P -R -P X<1,2,3 (R) X",
    ],
    [
      "the first account wakes after a switch",
      "A",
      "say {, say on B, }, pick A, tasks 1, wake 1, say",
      "P P@B P P",
    ],
    [
      "the person's session wakes behind a switch",
      "A",
      "say, round, say {, say on B, wake P, }, say",
      "P R P P@B P@B P@B",
    ],
    ["its background list changes later", "A", "say, round, wake P, tasks P, agent", "P R (P) R"],
    [
      "a waiting switch is cancelled",
      "A",
      "say, round, say {, say on K, wake R, cancel, }, say",
      "P R P (R) P",
    ],
    [
      "a later turn moves to another CLI",
      "A",
      "say, round, say, wake R, say {, redirect on K",
      "P R P (R) P X<1,2,3",
    ],
    [
      "a later turn moves back to the first CLI",
      "K",
      "say, round, say, wake R, say on A {, redirect on K",
      "P -P R P (R) -R -P X<1,2,3 P<1,2,3",
    ],
    [
      "afresh on the other account, then a message",
      "A",
      "say, round, say, wake R {, say afresh on B, say, }, say",
      "P R P (R) X@B X@B X@B",
    ],
    [
      "afresh there, then a message that names it",
      "A",
      "say, round, say, wake R {, say afresh on B, say on B, }, say",
      "P R P (R) X@B X@B X@B",
    ],
    [
      "afresh there, then a task's result",
      "A",
      "say, round, say, wake R {, say afresh on B, result P, }, say",
      "P R P (R) X@B X@B X@B",
    ],
    [
      "afresh there, then the result of the round's task",
      "A",
      "say, round, say, wake R {, say afresh on B, result R, }, say",
      "P R P (R) X@B X@B X@B",
    ],
    [
      "afresh there, then another agent",
      "A",
      "say, round, say, wake R {, say afresh on B, agent, }, say",
      "P R P (R) X@B X@B X@B",
    ],
    [
      "afresh on Claude's second account, then a message",
      "K",
      "say, round, say, wake R {, say afresh on L, say, }, say",
      "P -P R P (R) -P X@L X@L X@L",
    ],
    [
      "to another CLI, then the other account",
      "A",
      "say, round, say, wake R {, say on K, say on C, }, say",
      "P R P (R) -X X<1,2,3 X'@C<1,2,3,5 X'@C",
    ],
    [
      "afresh on another CLI, then the other account",
      "A",
      "say, round, say, wake R {, say afresh on K, say on C, }, say",
      "P R P (R) -X X X'@C<5 X'@C",
    ],
  ];

  /** Chats in which someone deals with the wake itself or hears of it, so that no twin can tell. */
  const WAKE_ANSWERS: ReadonlyArray<
    readonly [title: string, steps: string, told: string, account?: Account]
  > = [
    [
      "the round gets its result after both sessions wake on different accounts",
      "say, round, say, pick B, wake P, pick A, wake R, result R, agent",
      "P R P P@B (R) R R",
    ],
    [
      "the round gets its result after both sessions wake with buffered output",
      "say, round, say, pick B, tasks P, wake P buffered, pick A, tasks R, wake R buffered, result R, agent",
      "P R P P@B (R) R R",
    ],
    [
      "the round gets its result queued behind its wake",
      "say, round, say, pick B, tasks P, wake P, pick A, tasks R, wake R {, result R, }, agent",
      "P R P P@B (R) R R",
    ],
    [
      "the round gets the result of its wake after a queued switch",
      "say, round, say on B, say {, say on K, }, pick B, tasks R, wake R buffered, result wake",
      "P@B R@B P@B P@B X<1,2,3,4 -X (R)@B (R)@B",
      "B",
    ],
    [
      "the round gets the queued result of its wake after a queued switch",
      "say, round, say on B, say {, say on K, }, pick B, tasks R, wake R buffered {, result wake, }",
      "P@B R@B P@B P@B X<1,2,3,4 -X (R)@B (R)@B",
      "B",
    ],
    [
      "a side wake leaves the buffered handoff for the next Claude prompt",
      "say, round, say, say on A, pick K, wake P buffered, wake R prompt, say, say",
      "P -P R P -R -P X<1,2,3 P (R) P<4 P",
      "K",
    ],
    [
      "a named steer joins the wake and reaches the next CLI",
      "say, round, say, wake R {, join on A, }, say on K",
      "P R P (R) +R X<1,2,3,4,5",
    ],
    [
      "a named steer joins the wake and the person stays in their session",
      "say, round, say, wake R {, join on A, }, say",
      "P R P (R) +R P",
    ],
    // A regular wake takes the handoff that the next message would otherwise receive.
    [
      "back after it, and the round wakes",
      "say, round, say, result R, say on K, pick A, wake R, say",
      "P R P R X<1,2,3,4 -X R<5 R",
    ],
    // Returning to a CLI keeps its last root session, including a round.
    [
      "returns to the round behind its wake and a task result",
      "say, round, say on K, pick A, wake R {, result R, say, }",
      "P R X<1,2 -X R<3 R R",
    ],
    // A side turn would leave the fork waiting, and no message can queue while one waits.
    ["a fork waits to merge back", "say, round, say, merge, wake R {, auto, }", "P R P P<fork +P"],
    [
      "the first account wakes, and the second goes on later",
      "say on B {, say on A, }, pick B, tasks 1, wake 1, say on K, say on A",
      "P@B P P@B X<1,2,6 -X P<6,7",
    ],
    [
      "both sessions wake, and a task of the round between them",
      "say, round, say on B, pick A, wake P {, result R, wake R, }, say on K, say on A",
      "P R P@B P R (R) X<1,2,3,5,6 -X R<9",
    ],
    [
      "the person's session wakes on the way back from another CLI",
      "say, round, say on K, pick A, wake P {, say, }, say",
      "P R X<1,2 -X (P) R<3 R",
    ],
    [
      "moves the wake to another CLI",
      "say, round, say, wake R {, restart on K, say on A",
      "P R P (R) X<1,2,3 -X R<3,4,5",
    ],
    [
      "sends a queued message into the wake and goes on",
      "say, round, say, wake R {, say, promote, }, say",
      "P R P (R) +R P",
    ],
    [
      "presses Enter during the wake and goes to another CLI",
      "say, round, say, wake R {, steer, }, say on K",
      "P R P (R) P X<1,2,3,5",
    ],
    [
      "sends a queued message into it",
      "say, round, say, wake R {, say, promote, }, say on K",
      "P R P (R) +R X<1,2,3,4,5",
    ],
    [
      "restarts it with another message",
      "say, round, say, wake R {, restart, say on K",
      "P R P (R) R X<1,2,3,4,5",
    ],
    [
      "resumes the wake that was stopped",
      "say, round, say, wake R interrupted, resume, say",
      "P R P (R) (R) P",
    ],
    [
      "the next account takes over at a limit",
      "say, round, say, wake R limited, continue on B, say",
      "P R P (R) P@B P@B",
    ],
    // The wake holds open the session of the account that was picked, not the conversation's.
    [
      "one Claude account is picked, and the other one hears the person during the wake",
      "say, round, say, say on A, pick L, wake R {, say on K, }, say",
      "P@L -P R@L P@L -R -P X<1,2,3 (R)@L -R X'<1,2,3,4 X'",
      "L",
    ],
    [
      "one Codex account is picked, and the other one hears the person during the wake",
      "say, round, say, say on K, pick A, wake R {, say on C, }, say",
      "P R P X<1,2,3 -X (R) X'@C<1,2,3,4 X'@C",
    ],
    // Claude then has the agent, and still cannot open the Codex session that woke.
    [
      "the agent that woke moves to Claude, and a message for another account restarts the wake",
      "say, round, say on K, pick M, wake R {, move, restart on K",
      "P R X<1,2 -X R<3 X<3",
      "M",
    ],
    [
      "the agent moves to Claude after its wake, and the person goes on with another account",
      "say, round, pick K, round, pick M, wake R, move, say on K",
      "P R R' -R' R<4 R'<6",
      "M",
    ],
    [
      "the agent moves to Claude during its wake, and a message for another account waits",
      "say, round, pick K, round, pick M, wake R {, move, say on K, }",
      "P R R' -R' R<4 R'<6",
      "M",
    ],
    [
      "stops what the person left running",
      "say, round, say, wake R, tasks P, stop",
      "P R P (R) !P",
    ],
    [
      "another agent goes where the news before the wake left the conversation",
      "say, round, tasks P, wake R, agent, say",
      "P R (R) P P",
    ],
    [
      "stops what the person left running before the wake",
      "say, round, tasks P, wake R, stop",
      "P R (R) !P",
    ],
    ["stops it from the wake's own turn", "say, round, tasks P, wake R, interrupt", "P R (R) !P"],
    [
      "stops it after the round got a task's result",
      "say, round, say, result R, tasks P, wake R, stop",
      "P R P R (R) !P",
    ],
    [
      "stops it from that wake's own turn",
      "say, round, say, result R, tasks P, wake R, interrupt",
      "P R P R (R) !P",
    ],
    [
      "stops what the person's own wake left running",
      "say, round, wake P, tasks P, stop",
      "P R (P) !P",
    ],
    [
      "stops what the round's wake left running",
      "say, round, say, wake R, tasks R, stop",
      "P R P (R) !R",
    ],
    [
      "stops what both sessions left running",
      "say, round, tasks P, wake R, tasks R, stop",
      "P R (R) !P !R",
    ],
    [
      "stops what the round left running before the person's own wake",
      "say, round, say, tasks R, wake P, stop",
      "P R P P !R",
    ],
    [
      "stops it from the person's own wake",
      "say, round, say, tasks R, wake P, interrupt",
      "P R P P !R",
    ],
    [
      "stops the person's own wake and what the round left running",
      "say, round, say, tasks R, wake P {, stop, }, say",
      "P R P P !R P",
    ],
    [
      "stops the wake and what the person left running",
      "say, round, tasks P, wake R {, stop, }, say",
      "P R (R) !P P",
    ],
    [
      "stops what the person left running in Claude before the round's result",
      "say, round, say, tasks P, result R, wake R buffered, stop",
      "P -P R P R (R) !P",
      "K",
    ],
  ];

  it.live.each([
    ["A", "beside the conversation", "say, round, tasks P, wake R {, say", "P"],
    ["K", "beside the conversation", "say, round, tasks P, wake R {, say", "P"],
    ["A", "in the conversation", "say, round, say, tasks R, wake P {, say", "R"],
    ["K", "in the conversation", "say, round, say, tasks R, wake P {, say", "R"],
    ["A", "after its task", "say, round, say, tasks R, wake P, result wake {, say", "R"],
    ["K", "after its task", "say, round, say, tasks R, wake P, result wake {, say", "R"],
  ] as const)(
    "interrupts a live wake on %s %s and the other session's work without holding the queue",
    ([account, place, steps, left]) =>
      Effect.gen(function* () {
        const record = yield* makeChatRecord;
        // Claude must already report work when the round starts, before its task list arrives.
        const claudeWork = yield* Ref.make(true);
        yield* Effect.gen(function* () {
          const chat = `interrupt live wake on ${account} ${place}`;
          const threadId = ThreadId.make(chat);
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          yield* openChat(chat, account);
          yield* playSteps(chat, chatSteps(steps));
          const { projection, closed } = yield* readChat(chat);
          const at = projection.runs.length - 2;
          const wake = projection.runs[at]!;
          assert.isEmpty(closed);
          assert.equal(wake.besideConversation === true, place === "beside the conversation");
          assert.equal(wake.status, "running");
          assert.equal(projection.runs[at + 1]?.status, "queued");
          yield* orchestrator.dispatch({
            type: "run.interrupt",
            commandId: CommandId.make(`${chat}/interrupt`),
            threadId,
            runId: wake.id,
          });
          const { runs } = yield* waitForIdle(threadId);
          const { stopped, turns } = yield* readChat(chat);
          assert.equal(runs[at]?.status, "interrupted");
          assert.deepEqual(stopped, [left]);
          assert.equal(runs[at + 1]?.status, "completed");
          assert.equal(turns[at + 1]?.nativeThreadId, turns[0]!.nativeThreadId);
        }).pipe(Effect.provide(layerChats({ ...record, claudeWork })));
      }),
  );

  const layerChatsAnew = Layer.unwrap(Effect.map(makeChatRecord, (record) => layerChats(record)));
  it.layer(layerChatsAnew, { excludeTestServices: true })("a session that wakes", (it) => {
    it.effect.each(WAKE_CHATS)("%s", ([title, account, steps, told]) =>
      Effect.gen(function* () {
        yield* openChat(title, account);
        const played = yield* playSteps(title, chatSteps(steps));
        const undisturbedTitle = `${title}, undisturbed`;
        yield* openChat(undisturbedTitle, account);
        const undisturbed = yield* playSteps(undisturbedTitle, withoutWakes(chatSteps(steps)));
        assert.equal(tell(played), told);
        const sent = new Set(undisturbed.map(({ key }) => key));
        assert.deepEqual(
          turnsThenEnds(played.filter(({ key }) => sent.has(key))),
          turnsThenEnds(undisturbed),
        );
      }),
    );

    it.effect.each(WAKE_ANSWERS)("%s", ([title, steps, told, account = "A"]) =>
      Effect.gen(function* () {
        yield* openChat(title, account);
        assert.equal(tell(yield* playSteps(title, chatSteps(steps))), told);
      }),
    );

    it.effect.each([
      ["A", "say, round, say, say on K, pick A, wake R {, steer, restart on B, }, say"],
      ["A", "say, round, say, say on K, pick A, wake R {, auto, restart on B, }, say"],
      [
        "M",
        "say, round, say, say on K, pick M, tasks R, wake R {, auto, pick K, restart on B, round, move, }, say on K",
      ],
      ["A", "say, say on K, pick B, round {, say on A, }, say"],
    ] as const)("keeps native IDs on their own CLI: %s %s", ([account, steps]) =>
      Effect.gen(function* () {
        const chat = `native IDs on ${account}: ${steps}`;
        yield* openChat(chat, account);
        for (const step of chatSteps(steps)) {
          if (step.step === "pick K") {
            const result = yield* Effect.result(takeStep(chat, step));
            assert.equal(result._tag, "Failure");
            if (result._tag === "Failure")
              assert.instanceOf(
                result.failure,
                Orchestrator.OrchestratorProviderSelectionBusyError,
              );
          } else yield* takeStep(chat, step);
        }
        const { turns } = yield* readChat(chat);
        for (const turn of turns) {
          assert.equal(turn.nativeThreadId?.split(":")[0], turn.driver, turn.messageId);
        }
        const queued = turns.find((turn) => /:(steer|auto|say on A)$/.test(turn.messageId));
        assert.isDefined(queued);
        assert.include(queued!.text, steps.includes("wake") ? "[4:say on K]" : "[2:say on K]");
      }),
    );

    it.effect.each(["starting", "running"] as const)(
      "rejects a late interrupt of a wake while the next turn is %s",
      (status) =>
        Effect.gen(function* () {
          const chat = `late interrupt while ${status}`;
          const threadId = ThreadId.make(chat);
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const sink = yield* EventSink.EventSinkV2;
          yield* openChat(chat, "A");
          yield* playSteps(chat, chatSteps(`say, round, say, wake R, say ${status} {`));
          const { runs } = (yield* readChat(chat)).projection;
          const wake = runs[3]!;
          assert.isTrue(wake.besideConversation);
          assert.equal(runs[4]?.status, status);
          const before = yield* sink.latestSequence({ threadId });
          const result = yield* Effect.result(
            orchestrator.dispatch({
              type: "run.interrupt",
              commandId: CommandId.make(`${chat}/interrupt`),
              threadId,
              runId: wake.id,
              holdQueue: true,
            }),
          );
          assert.equal(result._tag, "Failure");
          if (result._tag === "Failure") {
            assert.instanceOf(result.failure, Orchestrator.OrchestratorDispatchError);
            assert.equal(result.failure.cause, `Run ${wake.id} is not interruptible.`);
          }
          assert.equal(yield* sink.latestSequence({ threadId }), before);
          yield* playSteps(chat, chatSteps("}"));
        }),
    );

    it.effect("only releases the OpenCode queue for a missing session, not an outage", () =>
      Effect.gen(function* () {
        for (const offline of [true, false]) {
          const chat = offline ? "OpenCode offline" : "OpenCode missing session";
          yield* openChat(chat, "O");
          const played = yield* playSteps(
            chat,
            chatSteps(`say, round, say, lose R${offline ? " offline" : ""}, wake R {, auto, }`),
          );
          const { runs, turnItems } = (yield* readChat(chat)).projection;
          assert.isTrue(runs[3]?.besideConversation);
          assert.equal(runs[3]?.status, "failed");
          const failure = turnItems.find(
            (item) => item.type === "error" && item.runId === runs[3]?.id,
          );
          assert.equal(
            failure?.type === "error" && failure.failure.class,
            offline ? "provider_error" : "validation_error",
          );
          assert.equal(runs[4]?.queueHeld === true, offline);
          assert.equal(runs[4]?.status, offline ? "queued" : "completed");
          assert.equal(tell(played), offline ? "P R P" : "P R P P");
        }
      }),
    );

    it.effect.each(["prompt failed", "buffered failed", "prompt refused", "buffered refused"])(
      "holds the queue after a Claude wake that ends in an outage: %s",
      (outage) =>
        Effect.gen(function* () {
          const chat = `a Claude wake ${outage}`;
          yield* openChat(chat, "K");
          yield* playSteps(chat, chatSteps(`say, round, tasks P, wake R ${outage} {, steer, }`));
          const { runs, turnItems } = (yield* readChat(chat)).projection;
          const [wake, message] = runs.slice(-2);
          assert.isTrue(wake?.besideConversation);
          assert.equal(wake?.status, "failed");
          const failure = turnItems.find(
            (item) => item.type === "error" && item.runId === wake?.id,
          );
          assert.equal(failure?.type === "error" && failure.failure.class, "provider_error");
          assert.deepEqual([message?.status, message?.queueHeld], ["queued", true]);
        }),
    );

    it.effect("ends a wake whose conversation its CLI lost, and nothing else", () =>
      Effect.gen(function* () {
        const chat = "a lost conversation";
        const { nativeThreads } = yield* ChatRecord;
        yield* openChat(chat, "A");
        const steps = chatSteps("say, say afresh, round, say, lose R, wake R {, auto, }");
        const played = yield* playSteps(chat, steps.slice(0, 5));
        const opened = yield* Ref.get(nativeThreads);
        assert.equal(tell([...played, ...(yield* playSteps(chat, steps.slice(5)))]), "P X R X X");
        assert.equal(yield* Ref.get(nativeThreads), opened);
        const { runs, turnItems } = (yield* readChat(chat)).projection;
        assert.equal(runs[4]?.status, "failed");
        const failure = turnItems.find(
          (item) => item.type === "error" && item.runId === runs[4]?.id,
        );
        assert.equal(failure?.type === "error" && failure.failure.class, "validation_error");
      }),
    );

    it.effect("holds the queue when the wake's account needs a login, as after any turn", () =>
      Effect.gen(function* () {
        const chat = "a login";
        yield* openChat(chat, "A");
        const steps = chatSteps("say, round, say, lose R login, wake R {, say, say, }, say");
        assert.equal(tell(yield* playSteps(chat, steps.slice(0, 8))), "P R P");
        const { runs, turnItems } = (yield* readChat(chat)).projection;
        assert.deepEqual(
          runs.slice(3).map((run) => [run.status, run.queueHeld === true]),
          [
            ["failed", false],
            ["queued", true],
            ["queued", true],
          ],
        );
        const failure = turnItems.find((item) => item.type === "error");
        assert.equal(failure?.type === "error" && failure.failure.class, "provider_error");
        assert.equal(tell(yield* playSteps(chat, steps.slice(8))), "P P P");
      }),
    );

    it.effect("forks the conversation through its last turn, without the wakes beside it", () =>
      Effect.gen(function* () {
        const chat = "a fork after the wakes";
        const { turns } = yield* ChatRecord;
        yield* openChat(chat, "A");
        const steps = chatSteps("say, round, say, wake R, say, wake R, merge");
        yield* playSteps(chat, steps);
        const fork = (yield* Ref.get(turns)).find(({ threadId }) => threadId === `${chat}/fork`);
        const handed = steps.filter(({ key }) => fork?.text.includes(`[${key}]`));
        assert.equal(handed.map(({ key }) => key[0]).join(" "), "1 2 3 5");
      }),
    );

    it.effect("tells the active session and the last turn alike in every projection", () =>
      Effect.gen(function* () {
        const chat = "a chat in every projection";
        yield* openChat(chat, "A");
        yield* playSteps(
          chat,
          chatSteps("say, round, say {, wake R, }, tasks R, wake R {, tasks R, }, say"),
        );
        const { turns, names } = yield* readChat(chat);
        const eventSink = yield* EventSink.EventSinkV2;
        const lastSequence = yield* eventSink.latestSequence({ threadId: ThreadId.make(chat) });
        const events = yield* eventSink.stream({ threadId: ThreadId.make(chat) }).pipe(
          Stream.takeUntil(({ sequence }) => sequence === lastSequence),
          Stream.runCollect,
        );
        const told = yield* Effect.gen(function* () {
          const store = yield* ProjectionStore.ProjectionStoreV2;
          const active: Array<string | undefined> = [];
          let memory: OrchestrationV2ThreadProjection | null = null;
          let client: OrchestrationV2ThreadProjection | null = null;
          for (const { event } of events) {
            yield* store.apply(event);
            if (event.type === "thread.created") {
              memory = ProjectionStore.emptyProjection(event);
              client = memory;
            } else if (memory !== null && client !== null) {
              memory = ProjectionStore.applyToProjection(memory, event);
              client = applyOrchestrationV2ProjectionEvent(client, event);
            }
            const { activeProviderThreadId } = yield* store.getThread(event.threadId);
            assert.equal(memory?.thread.activeProviderThreadId, activeProviderThreadId);
            assert.equal(client?.thread.activeProviderThreadId, activeProviderThreadId);
            const latest = yield* store.getThreadRecords(event.threadId, ["runs"], {
              runStatuses: [],
              includeLatestRun: true,
            });
            assert.equal(latest.runs[0]?.id, withoutEndedSideWakes(memory!.runs).at(-1)?.id);
            const turn = turns.find((run) => run.providerThreadId === activeProviderThreadId);
            const name = names.get(turn?.nativeThreadId);
            if (name !== active.at(-1)) active.push(name);
          }
          return active.filter((name) => name !== undefined).join(" ");
        }).pipe(
          // A store of its own: the chat's own layer is not reused.
          Effect.provide(
            ProjectionStore.layer.pipe(Layer.provideMerge(SqlitePersistence.layerMemory)),
            { local: true },
          ),
        );
        // Each wake names its own session first, and its commit ends in the conversation's.
        assert.equal(told, "P R P R P R P");
      }),
    );
  });

  it.live.each([
    ["a woken round", "say, round, say, wake R {", "P R P (R) -P (R) P"],
    [
      "what the person waits for, not the round that woke since",
      "say, round, say, tasks P awaited, wake R",
      "P R P (R) -P P P",
    ],
    [
      "what a woken round waits for",
      "say, round, say, wake R, tasks R awaited",
      "P R P (R) -P (R) P",
    ],
  ] as const)("continues %s after a restart", ([title, steps, told]) =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const directory = yield* fileSystem.makeTempDirectoryScoped();
      const snapshot = path.join(directory, "restarted.sqlite");
      const record = yield* makeChatRecord;
      const chat = `a restart: ${title}`;
      const before = yield* Effect.gen(function* () {
        yield* openChat(chat, "A");
        const played = yield* playSteps(chat, chatSteps(steps));
        const sql = yield* SqlClient.SqlClient;
        yield* sql`VACUUM INTO ${snapshot}`;
        return { played, ...(yield* readChat(chat)) };
      }).pipe(Effect.provide(Layer.merge(layerChats(record), SqlitePersistence.layerMemory)));
      // The turn that was held ended with its process.
      record.scripts.clear();
      const after = yield* Effect.gen(function* () {
        yield* (yield* EffectWorker.OrchestrationEffectWorkerV2).drain();
        yield* waitForIdle(ThreadId.make(chat));
        const continued = yield* tellChat(chat, before);
        return [...continued, ...(yield* playSteps(chat, [{ key: "last:say", step: "say" }]))];
      }).pipe(
        Effect.provide(
          layerChats(record, {
            databaseLayer: SqlitePersistence.layerFromPath(snapshot).pipe(
              Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
            ),
            recoverOnStartup: true,
            continueThreadsAfterServerUpdate: true,
          }),
        ),
      );
      assert.equal(tell([...before.played, ...after]), told);
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.live("keeps the user's conversation after a scheduled fresh run in the same thread", () =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace("scheduled-fresh-user-chat");
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
        makeTestAdapter({
          instanceId: CLAUDE_MODEL_SELECTION.instanceId,
          driver: CLAUDE_DRIVER,
          capabilities: ClaudeProviderCapabilitiesV2,
          modelSelection: CLAUDE_MODEL_SELECTION,
          responseByRunOrdinal: {},
          capturedTurns,
          nativeThreadGeneration: yield* Ref.make(0),
        }),
      ]);
      const threadId = ThreadId.make("thread:scheduled-fresh-user-chat");
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const send = (name: string, scheduled: boolean) =>
          orchestrator.dispatch({
            type: "message.dispatch",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:scheduled-fresh-user-chat:${name}`),
            threadId,
            messageId: MessageId.make(`message:scheduled-fresh-user-chat:${name}`),
            text: name,
            attachments: [],
            modelSelection: CLAUDE_MODEL_SELECTION,
            dispatchMode: { type: "queue_after_active" },
            ...(scheduled
              ? {
                  scheduledTaskId: ScheduledTaskId.make("scheduled-fresh-user-chat"),
                  freshContext: true,
                }
              : {}),
          });
        yield* orchestrator.dispatch({
          type: "thread.create",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:scheduled-fresh-user-chat:create"),
          threadId,
          projectId: ProjectId.make("project:scheduled-fresh-user-chat"),
          title: "User chat with a fresh-session schedule",
          modelSelection: CLAUDE_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: cwd,
        });
        const eventSink = yield* EventSink.EventSinkV2;
        for (const [name, scheduled] of [
          ["user-first", false],
          ["scheduled", true],
          ["user-second", false],
          ["compaction", false],
          ["scheduled-after-compaction", true],
          ["user-third", false],
        ] as const) {
          if (name === "compaction") {
            // The user's run compacts, so later dispatches no longer read the first scheduled run's message.
            const run = (yield* orchestrator.getThreadProjection(threadId)).runs.at(-1)!;
            const compactedAt = yield* DateTime.now;
            yield* eventSink.write({
              events: [
                {
                  id: EventId.make("event:scheduled-fresh-user-chat:compaction"),
                  type: "turn-item.updated",
                  threadId,
                  runId: run.id,
                  nodeId: run.rootNodeId!,
                  occurredAt: compactedAt,
                  payload: {
                    id: TurnItemId.make("item:scheduled-fresh-user-chat:compaction"),
                    threadId,
                    runId: run.id,
                    nodeId: run.rootNodeId,
                    providerThreadId: null,
                    providerTurnId: null,
                    nativeItemRef: null,
                    parentItemId: null,
                    ordinal: 1_000,
                    status: "completed",
                    title: null,
                    startedAt: compactedAt,
                    completedAt: compactedAt,
                    updatedAt: compactedAt,
                    type: "compaction",
                    driver: CLAUDE_DRIVER,
                  },
                },
              ],
            });
            continue;
          }
          yield* send(name, scheduled);
          yield* worker.drain();
          yield* waitForIdle(threadId);
        }
        const turns = yield* Ref.get(capturedTurns);
        const turnFor = (name: string) => turns.find((turn) => turn.text.endsWith(name));
        assert.notEqual(
          turnFor("scheduled")!.nativeThreadId,
          turnFor("user-first")!.nativeThreadId,
        );
        // The scheduled run's fresh session must not replace the user's conversation.
        assert.equal(turnFor("user-second")!.nativeThreadId, turnFor("user-first")!.nativeThreadId);
        assert.equal(turnFor("user-third")!.nativeThreadId, turnFor("user-first")!.nativeThreadId);
      }).pipe(
        Effect.provide(
          ProviderReplayHarness.layerWithRegistry(
            {
              name: "scheduled-fresh-user-chat",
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
            layerRegistry,
          ),
        ),
      );
    }),
  );

  it.live("keeps the thread a queued fresh run reserved for that run", () =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace("fresh-context-reserved");
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const started = yield* Deferred.make<void>();
      const release = yield* Deferred.make<void>();
      const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
        makeTestAdapter({
          instanceId: CLAUDE_MODEL_SELECTION.instanceId,
          driver: CLAUDE_DRIVER,
          capabilities: ClaudeProviderCapabilitiesV2,
          modelSelection: CLAUDE_MODEL_SELECTION,
          responseByRunOrdinal: {},
          capturedTurns,
          nativeThreadGeneration: yield* Ref.make(0),
          holdFirstTurn: started,
          releaseFirstTurn: release,
          holdRunOrdinal: 2,
        }),
        makeTestAdapter({
          instanceId: CODEX_MODEL_SELECTION.instanceId,
          driver: CODEX_DRIVER,
          capabilities: CodexProviderCapabilitiesV2,
          modelSelection: CODEX_MODEL_SELECTION,
          responseByRunOrdinal: {},
          capturedTurns,
          nativeThreadGeneration: yield* Ref.make(0),
        }),
      ]);
      const reservedThreadId = ThreadId.make("thread:fresh-context-reserved");
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        const send = (
          name: string,
          modelSelection: ModelSelection,
          options: { readonly freshContext?: boolean } = {},
        ) =>
          orchestrator.dispatch({
            type: "message.dispatch",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:fresh-context-reserved:${name}`),
            threadId: reservedThreadId,
            messageId: MessageId.make(`message:fresh-context-reserved:${name}`),
            text: `Prompt ${name}`,
            attachments: [],
            modelSelection,
            ...options,
            dispatchMode: { type: "queue_after_active" },
          });
        yield* orchestrator.dispatch({
          type: "thread.create",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:fresh-context-reserved:create"),
          threadId: reservedThreadId,
          projectId: ProjectId.make("project:fresh-context-reserved"),
          title: "Fresh context reserved",
          modelSelection: CODEX_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: cwd,
        });
        yield* send("zero", CODEX_MODEL_SELECTION);
        yield* worker.drain();
        yield* waitForIdle(reservedThreadId);
        yield* send("alpha", CLAUDE_MODEL_SELECTION);
        yield* Deferred.await(started);
        yield* worker.drain();
        // Queued while no fresh run has started: gamma binds to zero's Codex thread, and
        // delta reserves its own. Once beta starts, gamma must not take delta's thread.
        yield* send("beta", CLAUDE_MODEL_SELECTION, { freshContext: true });
        yield* send("gamma", CODEX_MODEL_SELECTION);
        yield* send("delta", CODEX_MODEL_SELECTION, { freshContext: true });
        yield* Deferred.succeed(release, undefined);
        yield* worker.drain();
        yield* waitForIdle(reservedThreadId);
        yield* worker.drain();
        const turns = yield* Ref.get(capturedTurns);
        const turnFor = (name: string) =>
          turns.find((turn) => turn.text.endsWith(`Prompt ${name}`))!;

        assert.notEqual(turnFor("gamma").providerThreadId, turnFor("zero").providerThreadId);
        assert.notEqual(turnFor("delta").providerThreadId, turnFor("gamma").providerThreadId);
        assert.notEqual(turnFor("delta").nativeThreadId, turnFor("gamma").nativeThreadId);
        assert.equal(turnFor("delta").text, "Prompt delta");
      }).pipe(
        Effect.provide(
          ProviderReplayHarness.layerWithRegistry(
            {
              name: "fresh-context-reserved",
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
            layerRegistry,
          ),
        ),
      );
    }),
  );

  // regression: #21314 a queued PR update must follow the provider that took over the thread
  it.live.each([
    ["automatic", "Claude"],
    ["queue.resume", "compatible Codex"],
  ] as const)(
    "delivers a queued PR update on the current provider through %s (%s)",
    ([delivery, target]) =>
      Effect.gen(function* () {
        const cwd = yield* checkpointWorkspace(`pr-wake-${delivery}`);
        const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
        const started = yield* Deferred.make<void>();
        const release = yield* Deferred.make<void>();
        const compatible = target === "compatible Codex";
        const selection = {
          ...(compatible
            ? { ...CODEX_MODEL_SELECTION, instanceId: ProviderInstanceId.make("codex-alternate") }
            : CLAUDE_MODEL_SELECTION),
          options: [{ id: "reasoningEffort", value: "low" }],
        };
        const targetCapabilities = compatible
          ? {
              ...CodexProviderCapabilitiesV2,
              context: {
                ...CodexProviderCapabilitiesV2.context,
                canConsumeHandoffSummaries: false,
              },
            }
          : ClaudeProviderCapabilitiesV2;
        const adapters = [
          makeTestAdapter({
            instanceId: CODEX_MODEL_SELECTION.instanceId,
            driver: CODEX_DRIVER,
            capabilities: CodexProviderCapabilitiesV2,
            modelSelection: CODEX_MODEL_SELECTION,
            responseByRunOrdinal: {},
            capturedTurns,
            holdFirstTurn: started,
            releaseFirstTurn: release,
            failedRunOrdinals: new Set([1]),
            failure: makeProviderFailure({
              message: "Usage limit reached",
              class: "usage_limit",
              code: "usage_limit",
            }),
          }),
          makeTestAdapter({
            instanceId: selection.instanceId,
            driver: compatible ? CODEX_DRIVER : CLAUDE_DRIVER,
            capabilities: targetCapabilities,
            modelSelection: selection,
            responseByRunOrdinal: {},
            capturedTurns,
          }),
        ];
        const layerRegistry = compatible
          ? Layer.succeed(
              ProviderAdapterRegistry.ProviderAdapterRegistryV2,
              ProviderAdapterRegistry.ProviderAdapterRegistryV2.of({
                get: (instanceId) => {
                  const adapter = adapters.find((candidate) => candidate.instanceId === instanceId);
                  return adapter === undefined
                    ? Effect.fail(
                        new ProviderAdapterRegistry.ProviderAdapterRegistryLookupError({
                          instanceId,
                        }),
                      )
                    : Effect.succeed(adapter);
                },
                list: () => Effect.succeed(adapters.map((adapter) => adapter.instanceId)),
                getMetadata: (instanceId) =>
                  Effect.succeed({
                    driver: CODEX_DRIVER,
                    continuationKey: "codex:shared-native-account-history",
                    enabled: true,
                    capabilities:
                      instanceId === selection.instanceId
                        ? targetCapabilities
                        : CodexProviderCapabilitiesV2,
                  }),
              }),
            )
          : ProviderAdapterRegistry.layerFromAdapters(adapters);
        yield* Effect.gen(function* () {
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
          const dispatch = (text: string, modelSelection: ModelSelection) =>
            orchestrator.dispatch({
              type: "message.dispatch",
              commandId: CommandId.make(text),
              messageId: MessageId.make(text),
              threadId,
              text,
              modelSelection,
              attachments: [],
              createdBy: "user",
              creationSource: "web",
              dispatchMode: { type: "start_immediately" },
            });
          yield* orchestrator.dispatch({
            type: "thread.create",
            commandId: CommandId.make("create"),
            threadId,
            projectId,
            createdBy: "user",
            creationSource: "web",
            title: "PR wake",
            modelSelection: CODEX_MODEL_SELECTION,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: cwd,
          });
          yield* dispatch("Original work", CODEX_MODEL_SELECTION);
          yield* Deferred.await(started);
          yield* orchestrator.dispatch({
            type: "message.dispatch",
            commandId: CommandId.make("wake"),
            messageId: MessageId.make("wake"),
            threadId,
            text: "Review the new PR comments",
            attachments: [],
            createdBy: "agent",
            creationSource: "server",
            dispatchMode: { type: "queue_after_active" },
            notification: {
              source: { kind: "monitor" },
              outcome: "updated",
              summary: "New PR comments",
            },
          });
          const [active, wake] = (yield* orchestrator.getThreadProjection(threadId)).runs;
          assert.isDefined(active);
          assert.isDefined(wake);
          assert.equal(wake.status, "queued");
          yield* Deferred.succeed(release, undefined);
          yield* orchestrator.streamStoredEvents.pipe(
            Stream.filter(
              ({ event }) =>
                event.type === "run.updated" &&
                event.runId === active.id &&
                event.payload.status === "failed",
            ),
            Stream.runHead,
          );
          yield* worker.drain();

          if (delivery === "automatic") {
            yield* dispatch("Take over the work", selection);
          } else {
            yield* orchestrator.dispatch({
              type: "thread.model-selection.set",
              commandId: CommandId.make("select"),
              threadId,
              modelSelection: selection,
            });
            yield* orchestrator.dispatch({
              type: "queue.resume",
              commandId: CommandId.make("resume"),
              threadId,
            });
          }
          yield* orchestrator.streamStoredEvents.pipe(
            Stream.filter(
              ({ event }) =>
                event.type === "run.updated" &&
                event.runId === wake.id &&
                (event.payload.status === "completed" || event.payload.status === "failed"),
            ),
            Stream.runHead,
          );
          yield* worker.drain();
          const after = yield* orchestrator.getThreadProjection(threadId);
          const turns = yield* Ref.get(capturedTurns);
          assert.lengthOf(turns, delivery === "automatic" ? 3 : 2);
          const executed = turns.at(-1)!;
          assert.equal(executed.driver, compatible ? CODEX_DRIVER : CLAUDE_DRIVER);
          assert.include(executed.text, "Review the new PR comments");
          assert.deepEqual(executed.modelSelection, selection);
          assert.deepEqual(after.thread.modelSelection, selection);
          const delivered = after.runs.find((run) => run.id === wake.id)!;
          assert.equal(delivered.status, "completed");
          assert.deepEqual(delivered.modelSelection, selection);
          assert.equal(delivered.providerInstanceId, selection.instanceId);
          assert.equal(delivered.providerThreadId, executed.providerThreadId);
          assert.equal(after.thread.activeProviderThreadId, delivered.providerThreadId);
          if (delivery === "automatic") {
            assert.equal(executed.providerThreadId, turns[1]!.providerThreadId);
            assert.equal(executed.nativeThreadId, turns[1]!.nativeThreadId);
          }
          if (compatible) {
            assert.equal(executed.nativeThreadId, turns[0]!.nativeThreadId);
            assert.isEmpty(after.contextHandoffs);
          }
          assert.equal(
            after.providerThreads.find((entry) => entry.id === delivered.providerThreadId)
              ?.providerInstanceId,
            selection.instanceId,
          );
          assert.equal(
            after.turnItems.find(
              (entry) => entry.type === "notification" && entry.runId === wake.id,
            )?.providerThreadId,
            delivered.providerThreadId,
          );
          const attempt = after.attempts.find((entry) => entry.id === delivered.activeAttemptId);
          const root = after.nodes.find((entry) => entry.id === delivered.rootNodeId);
          assert.equal(attempt?.providerInstanceId, selection.instanceId);
          assert.equal(attempt?.providerThreadId, delivered.providerThreadId);
          assert.equal(root?.providerThreadId, delivered.providerThreadId);
          assert.equal(
            after.checkpointScopes.find((entry) => entry.id === root?.checkpointScopeId)
              ?.providerThreadId,
            delivered.providerThreadId,
          );
        }).pipe(
          Effect.provide(
            ProviderReplayHarness.layerWithRegistry(
              { name: `pr-wake-${delivery}`, runtimePolicyOverride: { cwd } },
              layerRegistry,
            ),
          ),
        );
      }),
  );

  it.live("fails an unsupported queued handoff and advances to the next queued provider", () =>
    Effect.gen(function* () {
      const cwd = yield* checkpointWorkspace("queued-handoff-rejection");
      const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
      const started = yield* Deferred.make<void>();
      const rejectedThreadId = ThreadId.make("thread:queued-handoff-rejection");
      const rejectedMessageId = MessageId.make("message:queued-handoff-rejection:claude");
      const unsupportedClaudeCapabilities = {
        ...ClaudeProviderCapabilitiesV2,
        context: {
          ...ClaudeProviderCapabilitiesV2.context,
          canConsumeHandoffSummaries: false,
        },
      };
      const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
        makeTestAdapter({
          instanceId: CODEX_MODEL_SELECTION.instanceId,
          driver: CODEX_DRIVER,
          capabilities: CodexProviderCapabilitiesV2,
          modelSelection: CODEX_MODEL_SELECTION,
          responseByRunOrdinal: { 3: "Later Codex queued turn complete" },
          capturedTurns,
          holdFirstTurn: started,
        }),
        makeTestAdapter({
          instanceId: CLAUDE_MODEL_SELECTION.instanceId,
          driver: CLAUDE_DRIVER,
          capabilities: unsupportedClaudeCapabilities,
          modelSelection: CLAUDE_MODEL_SELECTION,
          responseByRunOrdinal: {},
          capturedTurns,
        }),
      ]);
      const projection = yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const eventSink = yield* EventSink.EventSinkV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        yield* orchestrator.dispatch({
          type: "thread.create",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:queued-handoff-rejection:create"),
          threadId: rejectedThreadId,
          projectId: ProjectId.make("project:queued-handoff-rejection"),
          title: "Queued handoff rejection",
          modelSelection: CODEX_MODEL_SELECTION,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: cwd,
        });
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:queued-handoff-rejection:first"),
          threadId: rejectedThreadId,
          messageId: MessageId.make("message:queued-handoff-rejection:first"),
          text: "First Codex turn",
          attachments: [],
          modelSelection: CODEX_MODEL_SELECTION,
          dispatchMode: { type: "start_immediately" },
        });
        yield* Deferred.await(started);
        const active = yield* orchestrator.getThreadProjection(rejectedThreadId);
        const now = yield* DateTime.now;
        yield* eventSink.write({
          events: [
            {
              id: EventId.make("event:queued-handoff-rejection:existing-item"),
              type: "turn-item.updated",
              threadId: rejectedThreadId,
              runId: active.runs[0]!.id,
              nodeId: active.runs[0]!.rootNodeId!,
              providerInstanceId: CODEX_MODEL_SELECTION.instanceId,
              occurredAt: now,
              payload: {
                id: TurnItemId.make("turn-item:queued-handoff-rejection:existing-item"),
                threadId: rejectedThreadId,
                runId: active.runs[0]!.id,
                nodeId: active.runs[0]!.rootNodeId!,
                providerThreadId: active.runs[0]!.providerThreadId,
                providerTurnId: null,
                nativeItemRef: null,
                parentItemId: null,
                ordinal: 150,
                status: "completed",
                title: null,
                inputIntent: "turn_start",
                startedAt: now,
                completedAt: now,
                updatedAt: now,
                type: "user_message",
                messageId: rejectedMessageId,
                text: "Unsupported Claude turn",
                attachments: [],
                createdBy: "user",
                creationSource: "web",
              },
            },
          ],
        });
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:queued-handoff-rejection:claude"),
          threadId: rejectedThreadId,
          messageId: rejectedMessageId,
          text: "Unsupported Claude turn",
          attachments: [],
          modelSelection: CLAUDE_MODEL_SELECTION,
          dispatchMode: { type: "queue_after_active" },
        });
        yield* orchestrator.dispatch({
          type: "message.dispatch",
          createdBy: "user",
          creationSource: "web",
          commandId: CommandId.make("command:queued-handoff-rejection:later"),
          threadId: rejectedThreadId,
          messageId: MessageId.make("message:queued-handoff-rejection:later"),
          text: "Later Codex turn",
          attachments: [],
          modelSelection: CODEX_MODEL_SELECTION,
          dispatchMode: { type: "queue_after_active" },
        });
        const queued = yield* orchestrator.getThreadProjection(rejectedThreadId);
        assert.deepEqual(
          queued.runs.map((run) => run.status),
          ["running", "queued", "queued"],
        );
        const queuedItem = queued.turnItems.find(
          (item) => item.type === "user_message" && item.messageId === rejectedMessageId,
        );
        assert.equal(queuedItem?.runId, queued.runs[1]?.id);
        assert.equal(queuedItem?.providerThreadId, queued.runs[1]?.providerThreadId);
        assert.equal(queuedItem?.status, "pending");
        assert.isNull(queuedItem?.startedAt);
        assert.isNull(queuedItem?.completedAt);
        assert.isFalse(queued.visibleTurnItems.some((row) => row.item.id === queuedItem?.id));
        const queuedSequence = yield* eventSink.latestSequence({ threadId: rejectedThreadId });
        yield* eventSink.write({
          events: [
            {
              id: EventId.make("event:queued-handoff-rejection:first-complete"),
              type: "run.updated",
              threadId: rejectedThreadId,
              runId: queued.runs[0]!.id,
              providerInstanceId: CODEX_MODEL_SELECTION.instanceId,
              occurredAt: now,
              payload: { ...queued.runs[0]!, status: "completed", completedAt: now },
            },
          ],
        });
        yield* orchestrator.resumeQueuedRuns;
        yield* orchestrator.streamStoredEvents.pipe(
          Stream.filter(
            (event) =>
              event.event.type === "run.updated" &&
              event.event.runId === queued.runs[2]?.id &&
              event.event.payload.status === "completed",
          ),
          Stream.runHead,
        );
        yield* worker.drain();
        // Clients whose bounded snapshot omitted the hidden queued item must
        // receive it while the run is still queued, before it fails.
        const throughSequence = yield* eventSink.latestSequence({ threadId: rejectedThreadId });
        const failureEvents = yield* eventSink
          .stream({ threadId: rejectedThreadId, afterSequence: queuedSequence })
          .pipe(
            Stream.takeUntil((stored) => stored.sequence === throughSequence),
            Stream.map(({ event }) => event),
            Stream.filter((event) => event.runId === queued.runs[1]!.id),
            Stream.runCollect,
          );
        const republished = failureEvents.findIndex(
          (event) =>
            event.type === "turn-item.updated" &&
            event.payload.type === "user_message" &&
            event.payload.messageId === rejectedMessageId,
        );
        assert.isAtLeast(republished, 0);
        const restored = failureEvents[republished];
        assert.equal(restored?.type, "turn-item.updated");
        if (restored?.type === "turn-item.updated") {
          assert.deepEqual(restored.payload, {
            ...queuedItem,
            // Its run is now the second one, so it moves into that run's positions.
            ordinal: 2_000_001,
            status: "failed",
            completedAt: restored.occurredAt,
            updatedAt: restored.occurredAt,
          });
        }
        assert.isBelow(
          republished,
          failureEvents.findIndex(
            (event) => event.type === "run.updated" && event.payload.status === "failed",
          ),
        );
        return yield* orchestrator.getThreadProjection(rejectedThreadId);
      }).pipe(
        Effect.provide(
          ProviderReplayHarness.layerWithRegistry(
            {
              name: "queued-handoff-rejection",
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
            layerRegistry,
          ),
        ),
      );
      assert.deepEqual(
        projection.runs.map((run) => run.status),
        ["completed", "failed", "completed"],
      );
      assert.equal(projection.runs[1]?.queuePosition, null);
      assert.equal(
        projection.attempts.find((attempt) => attempt.runId === projection.runs[1]?.id)?.status,
        "failed",
      );
      assert.equal(
        projection.nodes.find((node) => node.runId === projection.runs[1]?.id)?.status,
        "failed",
      );
      assert.equal(projection.thread.providerInstanceId, CODEX_MODEL_SELECTION.instanceId);
      assert.lengthOf(projection.contextHandoffs, 1);
      assert.include((yield* Ref.get(capturedTurns)).at(-1)!.text, "Unsupported Claude turn");
      const failureItem = projection.turnItems.find(
        (item) => item.type === "error" && item.runId === projection.runs[1]?.id,
      );
      assert.equal(
        failureItem?.type === "error" ? failureItem.failure.code : null,
        "context_handoff_unsupported",
      );
      assert.isBelow(
        projection.turnItems.find(
          (item) => item.type === "user_message" && item.messageId === rejectedMessageId,
        )!.ordinal,
        failureItem!.ordinal,
      );
      assert.isTrue(
        projection.visibleTurnItems.some(
          ({ item }) => item.type === "user_message" && item.messageId === rejectedMessageId,
        ),
      );
      assert.deepEqual(
        (yield* Ref.get(capturedTurns)).map((turn) => turn.driver),
        [CODEX_DRIVER, CODEX_DRIVER],
      );
    }),
  );

  const importedFailureScenario = (queueBeforeFailure: boolean) =>
    Effect.scoped(
      Effect.gen(function* () {
        const importedThreadId = ThreadId.make("thread:provider-switch:legacy-import");
        const importedProjectId = ProjectId.make("project:provider-switch:legacy-import");
        const failedPrompt = "This first provider attempt should fail.";
        const recoveryPrompt = "What was the imported release marker?";
        const cwd = yield* checkpointWorkspace("provider-switch-legacy-import");
        const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
        const firstTurnStarted = yield* Deferred.make<void>();
        const releaseFirstTurn = yield* Deferred.make<void>();
        const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
          makeTestAdapter({
            instanceId: ProviderInstanceId.make("codex"),
            driver: CODEX_DRIVER,
            capabilities: CodexProviderCapabilitiesV2,
            modelSelection: CODEX_MODEL_SELECTION,
            responseByRunOrdinal: {},
            capturedTurns,
            failedRunOrdinals: new Set([1]),
            ...(queueBeforeFailure ? { holdFirstTurn: firstTurnStarted, releaseFirstTurn } : {}),
          }),
          makeTestAdapter({
            instanceId: ProviderInstanceId.make("claudeAgent"),
            driver: CLAUDE_DRIVER,
            capabilities: ClaudeProviderCapabilitiesV2,
            modelSelection: CLAUDE_MODEL_SELECTION,
            responseByRunOrdinal: { 2: "The imported release marker is violet." },
            capturedTurns,
          }),
        ]);
        const layerDatabase = SqlitePersistence.layerMemory;
        const layerEventStoreProvided = EventStore.layer.pipe(Layer.provideMerge(layerDatabase));
        const layerProjectionStoreProvided = ProjectionStore.layer.pipe(
          Layer.provideMerge(layerDatabase),
        );
        const layerStoresProvided = Layer.mergeAll(
          layerDatabase,
          layerEventStoreProvided,
          layerProjectionStoreProvided,
        );
        const layerEventSinkProvided = EventSink.layer.pipe(Layer.provide(layerStoresProvided));
        const layerImporterProvided = LegacyV1ThreadImporter.layer.pipe(
          Layer.provide(Layer.mergeAll(layerStoresProvided, layerEventSinkProvided)),
        );
        const layerMaintenanceProvided = ProjectionReplay.layer.pipe(
          Layer.provide(layerStoresProvided),
        );
        const layerOrchestratorProvided = ProviderReplayHarness.layerWithRegistry(
          {
            name: "provider-switch-legacy-import",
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
          layerRegistry,
          { databaseLayer: layerDatabase },
        );
        const layerTest = Layer.mergeAll(
          layerStoresProvided,
          layerImporterProvided,
          layerMaintenanceProvided,
          layerOrchestratorProvided,
        );

        const projection = yield* Effect.gen(function* () {
          const sql = yield* SqlClient.SqlClient;
          const importer = yield* LegacyV1ThreadImporter.LegacyV1ThreadImporter;
          const maintenance = yield* ProjectionReplay.ProjectionReplay;
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;

          yield* sql`
        INSERT INTO projection_projects (
          project_id,
          title,
          workspace_root,
          default_model_selection_json,
          scripts_json,
          created_at,
          updated_at,
          deleted_at
        ) VALUES (
          ${importedProjectId},
          'Imported provider switch project',
          ${cwd},
          '{"instanceId":"codex","model":"gpt-5.4"}',
          '[]',
          '2026-01-01T00:00:00.000Z',
          '2026-01-01T00:00:00.000Z',
          NULL
        )
      `;
          yield* sql`
        INSERT INTO projection_threads (
          thread_id,
          project_id,
          title,
          model_selection_json,
          runtime_mode,
          interaction_mode,
          branch,
          worktree_path,
          latest_turn_id,
          created_at,
          updated_at,
          archived_at,
          settled_override,
          settled_at,
          deleted_at
        ) VALUES (
          ${importedThreadId},
          ${importedProjectId},
          'Imported provider switch thread',
          '{"instanceId":"codex","model":"gpt-5.4"}',
          'full-access',
          'default',
          'main',
          ${cwd},
          NULL,
          '2026-01-01T00:00:00.000Z',
          '2026-01-01T00:00:00.000Z',
          NULL,
          NULL,
          NULL,
          NULL
        )
      `;
          yield* sql`
        INSERT INTO projection_thread_messages (
          message_id,
          thread_id,
          turn_id,
          role,
          text,
          attachments_json,
          is_streaming,
          created_at,
          updated_at
        ) VALUES
          (
            'message:provider-switch:legacy-import:user',
            ${importedThreadId},
            NULL,
            'user',
            'Remember that the imported release marker is violet.',
            '[]',
            0,
            '2026-01-01T01:00:00.000Z',
            '2026-01-01T01:00:00.000Z'
          ),
          (
            'message:provider-switch:legacy-import:assistant',
            ${importedThreadId},
            NULL,
            'assistant',
            'I will remember violet.',
            '[]',
            0,
            '2026-01-01T01:01:00.000Z',
            '2026-01-01T01:01:00.000Z'
          )
      `;

          yield* importer.reconcileShells;
          yield* maintenance.rebuild;
          yield* importer.ensureTranscript(importedThreadId);

          yield* orchestrator.dispatch({
            type: "message.dispatch",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make("command:provider-switch:legacy-import:failed"),
            threadId: importedThreadId,
            messageId: MessageId.make("message:provider-switch:legacy-import:failed"),
            text: failedPrompt,
            attachments: [],
            modelSelection: CODEX_MODEL_SELECTION,
            dispatchMode: { type: "start_immediately" },
          });
          if (queueBeforeFailure) {
            yield* Deferred.await(firstTurnStarted);
          } else {
            yield* waitForIdle(importedThreadId);
          }
          yield* orchestrator.dispatch({
            type: "message.dispatch",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make("command:provider-switch:legacy-import:recovery"),
            threadId: importedThreadId,
            messageId: MessageId.make("message:provider-switch:legacy-import:recovery"),
            text: recoveryPrompt,
            attachments: [],
            modelSelection: CLAUDE_MODEL_SELECTION,
            dispatchMode: {
              type: queueBeforeFailure ? "queue_after_active" : "start_immediately",
            },
          });
          if (queueBeforeFailure) {
            const queued = yield* orchestrator.getThreadProjection(importedThreadId);
            assert.deepEqual(
              queued.runs.map((run) => run.status),
              ["running", "queued"],
            );
            assert.deepEqual(
              queued.contextHandoffs.map((handoff) => handoff.targetRunId),
              [queued.runs[0]?.id],
            );
            yield* Deferred.succeed(releaseFirstTurn, undefined);
            yield* orchestrator.streamStoredEvents.pipe(
              Stream.filter(
                (event) =>
                  event.event.type === "run.updated" &&
                  event.event.runId === queued.runs[1]?.id &&
                  event.event.payload.status === "completed",
              ),
              Stream.runHead,
            );
            yield* worker.drain();
          } else {
            yield* waitForIdle(importedThreadId);
          }
          const beforeRebuild = yield* orchestrator.getThreadProjection(importedThreadId);
          for (const attempt of beforeRebuild.attempts) {
            const nativeId = beforeRebuild.providerThreads.find(
              (thread) => thread.id === attempt.providerThreadId,
            )?.nativeThreadRef?.nativeId;
            assert.isDefined(nativeId);
            assert.equal(attempt.nativeThreadId, nativeId);
          }
          yield* maintenance.rebuild;
          const rebuilt = yield* orchestrator.getThreadProjection(importedThreadId);
          assert.deepEqual(rebuilt.attempts, beforeRebuild.attempts);
          return rebuilt;
        }).pipe(Effect.provide(layerTest));

        const turns = yield* Ref.get(capturedTurns);
        assert.deepEqual(
          projection.runs.map((run) => [run.providerInstanceId, run.status]),
          [
            ["codex", "failed"],
            ["claudeAgent", "completed"],
          ],
        );
        assert.sameDeepMembers(
          projection.contextHandoffs.map((handoff) => [
            handoff.targetRunId,
            handoff.strategy,
            handoff.status,
          ]),
          [
            [projection.runs[0]?.id, "manual_context", "ready"],
            [projection.runs[1]?.id, "manual_context", "ready"],
            [projection.runs[1]?.id, "full_thread_summary", "ready"],
          ],
        );
        const recoveryHandoff = projection.contextHandoffs.find(
          (handoff) => handoff.id === projection.runs[1]?.contextHandoffId,
        );
        assert.equal(recoveryHandoff?.strategy, "full_thread_summary");
        assert.include(recoveryHandoff?.summaryText ?? "", failedPrompt);
        if (queueBeforeFailure) {
          const handoffItem = projection.turnItems.find(
            (item) => item.type === "handoff" && item.runId === projection.runs[1]?.id,
          );
          assert.equal(
            handoffItem?.type === "handoff" ? handoffItem.contextHandoffId : null,
            recoveryHandoff?.id,
          );
        }
        assert.include(turns[1]?.text ?? "", "Context handoff (manual_context):");
        assert.include(turns[1]?.text ?? "", "imported release marker is violet");
        assert.include(turns[1]?.text ?? "", "I will remember violet.");
        assert.include(turns[1]?.text ?? "", recoveryPrompt);
        assert.include(turns[1]?.text ?? "", failedPrompt);
      }),
    );
  it.live(
    "reissues imported v1 context when a queued provider starts after the first provider fails",
    () => importedFailureScenario(true),
  );

  it.live.each([
    "immediately",
    "behind a running turn",
    "after a cancelled queued switch",
  ] as const)(
    "hands a portable fork's inherited conversation to a provider switched %s",
    (variant) =>
      Effect.gen(function* () {
        const queued = variant !== "immediately";
        const cancelled = variant === "after a cancelled queued switch";
        const key = cancelled ? "cancelled" : queued ? "queued" : "immediate";
        const cwd = yield* checkpointWorkspace(`fork-switch-history-${key}`);
        const capturedTurns = yield* Ref.make<ReadonlyArray<CapturedTurn>>([]);
        const started = yield* Deferred.make<void>();
        const release = yield* Deferred.make<void>();
        const layerRegistry = ProviderAdapterRegistry.layerFromAdapters([
          makeTestAdapter({
            instanceId: CODEX_MODEL_SELECTION.instanceId,
            driver: CODEX_DRIVER,
            capabilities: CodexProviderCapabilitiesV2,
            modelSelection: CODEX_MODEL_SELECTION,
            responseByRunOrdinal: { 1: "The release marker is violet." },
            capturedTurns,
          }),
          makeTestAdapter({
            instanceId: CLAUDE_MODEL_SELECTION.instanceId,
            driver: CLAUDE_DRIVER,
            capabilities: ClaudeProviderCapabilitiesV2,
            modelSelection: CLAUDE_MODEL_SELECTION,
            responseByRunOrdinal: {},
            capturedTurns,
            ...(queued ? { holdFirstTurn: started, releaseFirstTurn: release } : {}),
          }),
        ]);
        const sourceThreadId = ThreadId.make(`thread:fork-switch-history:${key}:source`);
        const forkThreadId = ThreadId.make(`thread:fork-switch-history:${key}:fork`);
        yield* Effect.gen(function* () {
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
          const send = (threadId: ThreadId, name: string, modelSelection: ModelSelection) =>
            orchestrator.dispatch({
              type: "message.dispatch",
              createdBy: "user",
              creationSource: "web",
              commandId: CommandId.make(`command:fork-switch-history:${key}:${name}`),
              threadId,
              messageId: MessageId.make(`message:fork-switch-history:${key}:${name}`),
              text: `Prompt ${name}`,
              attachments: [],
              modelSelection,
              dispatchMode: { type: "start_immediately" },
            });
          const settle = (threadId: ThreadId) =>
            worker.drain().pipe(
              Effect.andThen(waitForIdle(threadId)),
              Effect.tap(() => worker.drain()),
            );
          yield* orchestrator.dispatch({
            type: "thread.create",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:fork-switch-history:${key}:create`),
            threadId: sourceThreadId,
            projectId,
            title: "Fork switch history",
            modelSelection: CODEX_MODEL_SELECTION,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: null,
          });
          yield* send(sourceThreadId, "source", CODEX_MODEL_SELECTION);
          const source = yield* settle(sourceThreadId);
          yield* orchestrator.dispatch({
            type: "thread.fork",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:fork-switch-history:${key}:fork`),
            sourceThreadId,
            targetThreadId: forkThreadId,
            sourcePoint: { type: "run", runId: source.runs[0]!.id },
            title: "Fork",
          });
          // A first turn on another provider resolves the fork through portable context.
          yield* send(forkThreadId, "fork-claude", CLAUDE_MODEL_SELECTION);
          if (queued) {
            yield* Deferred.await(started);
            yield* worker.drain();
            yield* send(
              forkThreadId,
              cancelled ? "fork-codex-cancelled" : "fork-codex",
              CODEX_MODEL_SELECTION,
            );
            if (cancelled) {
              // The cancelled run leaves its reserved Codex row behind without a native thread.
              const pending = (yield* orchestrator.getThreadProjection(forkThreadId)).runs.at(-1)!;
              yield* orchestrator.dispatch({
                type: "queued-run.cancel",
                commandId: CommandId.make(`command:fork-switch-history:${key}:cancel`),
                threadId: forkThreadId,
                runId: pending.id,
              });
            }
            yield* Deferred.succeed(release, undefined);
            if (cancelled) {
              yield* settle(forkThreadId);
              yield* send(forkThreadId, "fork-codex", CODEX_MODEL_SELECTION);
            }
          } else {
            yield* settle(forkThreadId);
            yield* send(forkThreadId, "fork-codex", CODEX_MODEL_SELECTION);
          }
          yield* settle(forkThreadId);
          yield* send(forkThreadId, "fork-claude-again", CLAUDE_MODEL_SELECTION);
          yield* settle(forkThreadId);

          const turns = yield* Ref.get(capturedTurns);
          const turnFor = (name: string) =>
            turns.find((turn) => turn.text.endsWith(`Prompt ${name}`))!.text;
          const switched = turnFor("fork-codex");
          // The switched provider gets the conversation the fork shows, oldest first.
          assert.include(switched, "Prompt source");
          const positions = ["Prompt source", "release marker is violet", "Prompt fork-claude"].map(
            (text) => switched.indexOf(text),
          );
          assert.deepEqual(
            positions,
            positions.toSorted((a, b) => a - b),
          );
          // Claude already saw the inherited rows, so its return only carries the Codex run.
          const returned = turnFor("fork-claude-again");
          assert.include(returned, "Prompt fork-codex");
          assert.notInclude(returned, "Prompt source");
        }).pipe(
          Effect.provide(
            ProviderReplayHarness.layerWithRegistry(
              {
                name: `fork-switch-history-${key}`,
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
              layerRegistry,
            ),
          ),
        );
      }),
  );
});

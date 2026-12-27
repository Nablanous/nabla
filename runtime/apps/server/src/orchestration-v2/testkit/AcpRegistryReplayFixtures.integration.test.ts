import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, describe, it } from "@effect/vitest";
import {
  ProviderDriverKind,
  ProviderInstanceId,
  RunId,
  ThreadId,
  type ProviderReplayTranscript,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Stream from "effect/Stream";
import { TestClock } from "effect/testing";

import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import { makeProviderReplayGate } from "@nabla-engine/provider-testing/replayGate";
import { checkpointWorkspace } from "@nabla-engine/provider-testing/replayWorkspace";
import { AcpRegistryOrchestratorReplayHarness } from "../Adapters/AcpRegistryAdapterV2.testkit.ts";
import * as EffectWorker from "../EffectWorker.ts";
import * as Orchestrator from "../Orchestrator.ts";
import { provideDeterministicTestRuntime } from "./DeterministicRuntime.ts";
import { materializeFixtureInput, SIMPLE_PROMPT } from "./fixtures/shared.ts";
import {
  assertReplayParagraphStreamingTrace,
  findReplayFixture,
  itRunsReplayFixtures,
  readReplayFixtureTranscript,
  runReplayFixture,
} from "./ProviderReplayFixtures.ts";
import {
  layerProviderReplay,
  runOrchestratorV2ProviderReplayScenario,
  type ReplayStreamingTraceEntry,
} from "./ProviderReplayHarness.ts";
import { materializeReplayTranscriptRuntimeInstructions } from "./ReplayRuntimeInstructions.ts";

describe("ACP registry replay fixtures", () => {
  it.effect.each([
    { name: "open", firstTurn: false, code: -32602 },
    { name: "switch", firstTurn: true, code: -32602 },
    { name: "authentication", firstTurn: false, code: -32000 },
  ])("preserves the ACP model-write $name failure through orchestration", (testCase) =>
    Effect.gen(function* () {
      const name = `acp_model_write_${testCase.name}`;
      const sessionId = "grok-replay-session-1";
      const rejectedModel = "replay-model-b";
      const modelSelection = {
        instanceId: ProviderInstanceId.make("acpRegistry"),
        model: rejectedModel,
      };
      const recorded = yield* readReplayFixtureTranscript(
        new URL("./fixtures/simple/registry_transcript.ndjson", import.meta.url),
      );
      const sessionIndex = recorded.entries.findIndex(
        (entry) => "label" in entry && entry.label === "session.created",
      );
      assert.isAtLeast(sessionIndex, 0);
      const transcript = {
        ...recorded,
        scenario: name,
        entries: [
          ...recorded.entries.slice(0, sessionIndex),
          {
            type: "emit_inbound",
            label: "session.created",
            frame: {
              kind: "response",
              method: "session/new",
              result: {
                sessionId,
                configOptions: [
                  {
                    id: "model",
                    name: "Model",
                    category: "model",
                    type: "select",
                    currentValue: "replay-model-a",
                    options: [
                      { value: "replay-model-a", name: "Model A" },
                      { value: rejectedModel, name: "Model B" },
                    ],
                  },
                ],
              },
            },
          },
          ...(testCase.firstTurn
            ? recorded.entries
                .slice(sessionIndex + 1)
                .filter((entry) => entry.type !== "runtime_exit")
            : []),
          {
            type: "expect_outbound",
            label: "session.set_model",
            frame: {
              kind: "request",
              method: "session/set_config_option",
              params: { sessionId, configId: "model", value: rejectedModel },
            },
          },
          {
            type: "emit_inbound",
            label: "session.set_model.rejected",
            frame: {
              kind: "response",
              method: "session/set_config_option",
              error: {
                code: testCase.code,
                message: testCase.code === -32602 ? "Invalid provider" : "Authentication required",
              },
            },
          },
        ],
      } satisfies ProviderReplayTranscript;
      const materialized = yield* materializeFixtureInput({
        scenario: name,
        fixtureInput: {
          steps: Array.from({ length: testCase.firstTurn ? 2 : 1 }, () => ({
            type: "message" as const,
            text: SIMPLE_PROMPT,
          })),
        },
        driver: ProviderDriverKind.make("acpRegistry"),
        modelSelection: {
          ...modelSelection,
          model: testCase.firstTurn ? "replay-model-a" : rejectedModel,
        },
      });
      const scenario = {
        ...materialized,
        name,
        transcript: yield* AcpRegistryOrchestratorReplayHarness.decodeTranscript(
          materializeReplayTranscriptRuntimeInstructions(transcript, {
            driver: ProviderDriverKind.make("acpRegistry"),
            model: "replay-model-a",
          }),
        ),
        runtimePolicyOverride: { cwd: yield* checkpointWorkspace(name) },
      };
      yield* Effect.gen(function* () {
        const orchestrator = yield* Orchestrator.OrchestratorV2;
        const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
        if (testCase.firstTurn) yield* EffectWorker.runDaemon.pipe(Effect.forkScoped);
        for (const [index, command] of materialized.commands.entries()) {
          const isFirstTurn =
            testCase.firstTurn && command.type === "message.dispatch" && index === 1;
          yield* orchestrator.dispatch(
            command.type === "message.dispatch" && !isFirstTurn
              ? { ...command, modelSelection }
              : command,
          );
          if (isFirstTurn) {
            // Wait for the committed terminal event before switching models.
            yield* orchestrator.streamStoredEvents.pipe(
              Stream.filter(
                ({ event }) => event.type === "run.updated" && event.payload.status === "completed",
              ),
              Stream.runHead,
            );
          }
        }
        if (testCase.firstTurn) {
          yield* orchestrator.streamStoredEvents.pipe(
            Stream.filter(
              ({ event }) => event.type === "run.updated" && event.payload.status === "failed",
            ),
            Stream.runHead,
          );
        } else {
          // Failed opens retry on the outbox schedule. Advance to each recorded
          // deadline, draining effects instead of polling the projection.
          for (let attempt = 0; attempt < 10; attempt++) {
            yield* worker.drain();
            const next = yield* worker.nextClaimableAt();
            if (Option.isNone(next)) break;
            const now = yield* DateTime.now;
            yield* TestClock.adjust(
              Math.max(0, DateTime.toEpochMillis(next.value) - DateTime.toEpochMillis(now)),
            );
          }
        }
        const projection = yield* orchestrator.getThreadProjection(
          materialized.projectionThreadIds[0]!,
        );
        assert.deepEqual(
          projection.runs.map((run) => run.status),
          testCase.firstTurn ? ["completed", "failed"] : ["failed"],
        );
        const errors = projection.turnItems.filter((item) => item.type === "error");
        assert.lengthOf(errors, 1);
        assert.equal(errors[0]?.failure.class, "provider_error");
        assert.equal(
          errors[0]?.failure.message,
          testCase.code === -32602
            ? 'The agent did not accept the model "replay-model-b". Choose another model for this provider, then retry.'
            : "The provider needs you to sign in. Sign in from its provider settings or with its own CLI or app, then retry the turn.",
        );
      }).pipe(
        Effect.provide(
          layerProviderReplay(scenario, AcpRegistryOrchestratorReplayHarness, {
            runEffectWorker: false,
          }),
        ),
      );
    }).pipe(
      Effect.scoped,
      provideDeterministicTestRuntime,
      Effect.provide(Layer.merge(IdAllocator.layer, NodeServices.layer)),
    ),
  );

  itRunsReplayFixtures("acpRegistry", (input) =>
    runReplayFixture({ ...input, harness: AcpRegistryOrchestratorReplayHarness }),
  );

  it.effect(
    "rejects premature streaming assistant artifacts injected into the ACP simple replay",
    () =>
      Effect.gen(function* () {
        const fixture = findReplayFixture("simple");
        const provider = fixture?.providers.find((entry) => entry.driver === "acpRegistry");
        assert.isDefined(fixture);
        assert.isDefined(provider);

        const result = yield* runReplayFixture({
          fixtureName: fixture.name,
          buildInput: fixture.buildInput,
          driver: provider,
          harness: AcpRegistryOrchestratorReplayHarness,
          serverSettings: { responseStreamingMode: "turn" },
        });

        const streamingEvents = result.domainEvents.filter(
          (event) =>
            (event.type === "message.updated" &&
              event.payload.role === "assistant" &&
              event.payload.streaming) ||
            (event.type === "turn-item.updated" &&
              (event.payload.type === "assistant_message" || event.payload.type === "reasoning") &&
              event.payload.streaming),
        );
        assert.isEmpty(streamingEvents);

        const providerMessageIndex = result.streamingTrace.findIndex(
          (entry) =>
            entry.kind === "provider" &&
            entry.event.type === "message.updated" &&
            entry.event.message.role === "assistant" &&
            entry.event.message.streaming &&
            entry.event.message.text === "fixture simple ",
        );
        const providerTurnItemIndex = result.streamingTrace.findIndex(
          (entry) =>
            entry.kind === "provider" &&
            entry.event.type === "turn_item.updated" &&
            entry.event.turnItem.type === "assistant_message" &&
            entry.event.turnItem.streaming &&
            entry.event.turnItem.text === "fixture simple ",
        );
        const providerReasoningIndex = result.streamingTrace.findIndex(
          (entry) =>
            entry.kind === "provider" &&
            entry.event.type === "turn_item.updated" &&
            entry.event.turnItem.type === "reasoning" &&
            entry.event.turnItem.streaming &&
            entry.event.turnItem.text === "I should ",
        );
        assert.isAtLeast(providerMessageIndex, 0);
        assert.isAtLeast(providerTurnItemIndex, 0);
        assert.isAtLeast(providerReasoningIndex, 0);

        const finalMessage = result.domainEvents.find(
          (event) =>
            event.type === "message.updated" &&
            event.payload.role === "assistant" &&
            !event.payload.streaming,
        );
        const finalTurnItem = result.domainEvents.find(
          (event) =>
            event.type === "turn-item.updated" &&
            event.payload.type === "assistant_message" &&
            !event.payload.streaming,
        );
        const finalReasoning = result.domainEvents.find(
          (event) =>
            event.type === "turn-item.updated" &&
            event.payload.type === "reasoning" &&
            !event.payload.streaming,
        );
        assert.isDefined(finalMessage);
        assert.isDefined(finalTurnItem);
        assert.isDefined(finalReasoning);
        if (
          finalMessage?.type !== "message.updated" ||
          finalTurnItem?.type !== "turn-item.updated" ||
          finalTurnItem.payload.type !== "assistant_message" ||
          finalReasoning?.type !== "turn-item.updated" ||
          finalReasoning.payload.type !== "reasoning"
        ) {
          return;
        }

        const providerMessageAt = result.streamingTrace[providerMessageIndex]!.atMs;
        const providerTurnItemAt = result.streamingTrace[providerTurnItemIndex]!.atMs;
        const providerReasoningAt = result.streamingTrace[providerReasoningIndex]!.atMs;

        const assistantNode = result.domainEvents.find(
          (event) => event.type === "node.updated" && event.payload.kind === "assistant_message",
        );
        assert.isDefined(assistantNode);
        if (assistantNode.type !== "node.updated") assert.fail("Expected an assistant node");
        const runningNode: ReplayStreamingTraceEntry = {
          kind: "persisted",
          atMs: providerMessageAt,
          event: {
            ...assistantNode,
            payload: { ...assistantNode.payload, status: "running", completedAt: null },
          },
        };
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace([
              ...result.streamingTrace.slice(0, providerMessageIndex + 1),
              runningNode,
              ...result.streamingTrace.slice(providerMessageIndex + 1),
            ]),
          /running assistant message nodes/,
        );

        const prematureMessage: ReplayStreamingTraceEntry = {
          kind: "persisted",
          atMs: providerMessageAt,
          event: {
            ...finalMessage,
            payload: { ...finalMessage.payload, text: "fixture simple ", streaming: true },
          },
        };
        const prematureTurnItem: ReplayStreamingTraceEntry = {
          kind: "persisted",
          atMs: providerTurnItemAt,
          event: {
            ...finalTurnItem,
            payload: {
              ...finalTurnItem.payload,
              text: "fixture simple ",
              streaming: true,
              status: "running",
            },
          },
        };
        const prematureReasoning: ReplayStreamingTraceEntry = {
          kind: "persisted",
          atMs: providerReasoningAt,
          event: {
            ...finalReasoning,
            payload: {
              ...finalReasoning.payload,
              text: "I should ",
              streaming: true,
              status: "running",
            },
          },
        };

        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace([
              ...result.streamingTrace.slice(0, providerMessageIndex + 1),
              prematureMessage,
              ...result.streamingTrace.slice(providerMessageIndex + 1),
            ]),
          /premature or unexpected streaming artifact message\.updated/,
        );
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace([
              ...result.streamingTrace.slice(0, providerTurnItemIndex + 1),
              prematureTurnItem,
              ...result.streamingTrace.slice(providerTurnItemIndex + 1),
            ]),
          /premature or unexpected streaming artifact turn-item\.updated/,
        );
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace([
              ...result.streamingTrace.slice(
                0,
                Math.max(providerMessageIndex, providerTurnItemIndex) + 1,
              ),
              prematureMessage,
              prematureTurnItem,
              ...result.streamingTrace.slice(
                Math.max(providerMessageIndex, providerTurnItemIndex) + 1,
              ),
            ]),
          /premature or unexpected streaming artifact/,
        );
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace([
              ...result.streamingTrace.slice(0, providerReasoningIndex + 1),
              prematureReasoning,
              ...result.streamingTrace.slice(providerReasoningIndex + 1),
            ]),
          /premature or unexpected streaming artifact turn-item\.updated/,
        );

        // Premature partial text persisted as streaming:false before provider final must also fail.
        const prematureFinalMessage: ReplayStreamingTraceEntry = {
          kind: "persisted",
          atMs: providerMessageAt,
          event: {
            ...finalMessage,
            payload: { ...finalMessage.payload, text: "fixture simple ", streaming: false },
          },
        };
        const prematureFinalTurnItem: ReplayStreamingTraceEntry = {
          kind: "persisted",
          atMs: providerTurnItemAt,
          event: {
            ...finalTurnItem,
            payload: { ...finalTurnItem.payload, text: "fixture simple ", streaming: false },
          },
        };
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace([
              ...result.streamingTrace.slice(0, providerMessageIndex + 1),
              prematureFinalMessage,
              ...result.streamingTrace.slice(providerMessageIndex + 1),
            ]),
          /premature or unconfirmed final artifact message\.updated/,
        );
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace([
              ...result.streamingTrace.slice(0, providerTurnItemIndex + 1),
              prematureFinalTurnItem,
              ...result.streamingTrace.slice(providerTurnItemIndex + 1),
            ]),
          /premature or unconfirmed final artifact turn-item\.updated/,
        );

        // Same event IDs with mutated text or reversed order in domainEvents must fail verification.
        const mutatedDomainEvents = result.domainEvents.map((event) =>
          event.id === finalMessage.id && event.type === "message.updated"
            ? { ...event, payload: { ...event.payload, text: "fixture simple " } }
            : event,
        );
        assert.throws(
          () => assertReplayParagraphStreamingTrace(result.streamingTrace, mutatedDomainEvents),
          /must match the verified replay streaming trace/,
        );
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace(
              result.streamingTrace,
              [...result.domainEvents].reverse(),
            ),
          /must match the verified replay streaming trace/,
        );

        // Swapping target threadId/runId on the final persisted message in both trace and domainEvents must fail.
        const swappedThreadId = ThreadId.make("thread:tampered");
        const swappedRunId = RunId.make("run:tampered");
        const swapFinalMessageTarget = (event: (typeof result.domainEvents)[number]) =>
          event.id === finalMessage.id && event.type === "message.updated"
            ? {
                ...event,
                threadId: swappedThreadId,
                runId: swappedRunId,
                payload: {
                  ...event.payload,
                  threadId: swappedThreadId,
                  runId: swappedRunId,
                },
              }
            : event;
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace(
              result.streamingTrace.map((entry) =>
                entry.kind === "persisted"
                  ? { ...entry, event: swapFinalMessageTarget(entry.event) }
                  : entry,
              ),
              result.domainEvents.map(swapFinalMessageTarget),
            ),
          /premature or unconfirmed final artifact message\.updated/,
        );
      }),
  );

  it.effect.each([800, 1900] as const)(
    "verifies the ACP simple idle flush with the next input held until %sms",
    (releaseAtMs) =>
      Effect.gen(function* () {
        const name = "acp_simple_idle_flush";
        const recorded = yield* readReplayFixtureTranscript(
          new URL("./fixtures/simple/registry_transcript.ndjson", import.meta.url),
        );
        const materialized = yield* materializeFixtureInput({
          scenario: name,
          fixtureInput: {
            steps: [{ type: "message", text: SIMPLE_PROMPT }],
          },
          driver: ProviderDriverKind.make("acpRegistry"),
          modelSelection: {
            instanceId: ProviderInstanceId.make("acpRegistry"),
            model: "grok-build",
          },
        });
        const replayGate = makeProviderReplayGate(["assistant.2"]);
        const streamingTrace: Array<ReplayStreamingTraceEntry> = [];
        let resolveAssistant1!: () => void;
        const assistant1Observed = new Promise<void>((resolve) => {
          resolveAssistant1 = resolve;
        });
        let resolveIdleFlushed!: () => void;
        const idleFlushedObserved = new Promise<void>((resolve) => {
          resolveIdleFlushed = resolve;
        });
        let resolveCompleted!: () => void;
        const completedObserved = new Promise<void>((resolve) => {
          resolveCompleted = resolve;
        });
        const scenario = {
          ...materialized,
          name,
          transcript: yield* AcpRegistryOrchestratorReplayHarness.decodeTranscript(
            materializeReplayTranscriptRuntimeInstructions(recorded, {
              driver: ProviderDriverKind.make("acpRegistry"),
              model: "grok-build",
            }),
          ),
          runtimePolicyOverride: { cwd: yield* checkpointWorkspace(name) },
        };

        const persistedDomainEvents = yield* Effect.gen(function* () {
          const orchestrator = yield* Orchestrator.OrchestratorV2;
          for (const command of materialized.commands) {
            yield* orchestrator.dispatch(command);
          }

          const reached = yield* Effect.promise(() => replayGate.waitForReached("assistant.2"));
          assert.isTrue(reached);
          yield* Effect.promise(() => assistant1Observed);
          // Yield so the forked 800ms idle-flush timer fiber registers on TestClock before adjusting.
          yield* TestClock.adjust("0 millis");
          yield* TestClock.adjust("799 millis");
          const beforeIdle = streamingTrace.filter(
            (entry) =>
              entry.kind === "persisted" &&
              ((entry.event.type === "message.updated" &&
                entry.event.payload.role === "assistant" &&
                entry.event.payload.streaming) ||
                (entry.event.type === "turn-item.updated" &&
                  entry.event.payload.type === "assistant_message" &&
                  entry.event.payload.streaming)),
          );
          assert.isEmpty(beforeIdle);

          yield* TestClock.adjust("1 millis");
          yield* Effect.promise(() => idleFlushedObserved);
          yield* TestClock.adjust(`${releaseAtMs - 800} millis`);

          replayGate.release("assistant.2");
          yield* Effect.promise(() => completedObserved);

          return streamingTrace
            .filter((entry) => entry.kind === "persisted")
            .map((entry) => entry.event);
        }).pipe(
          Effect.provide(
            layerProviderReplay(scenario, AcpRegistryOrchestratorReplayHarness, {
              replayGate,
              serverSettings: { responseStreamingMode: "turn" },
              onStreamingTrace: (entry) => {
                streamingTrace.push(entry);
                if (
                  entry.kind === "provider" &&
                  entry.event.type === "turn_item.updated" &&
                  entry.event.turnItem.type === "assistant_message" &&
                  entry.event.turnItem.streaming &&
                  entry.event.turnItem.text === "fixture simple "
                ) {
                  resolveAssistant1();
                }
                if (
                  entry.kind === "persisted" &&
                  entry.event.type === "turn-item.updated" &&
                  entry.event.payload.type === "assistant_message" &&
                  entry.event.payload.streaming &&
                  entry.event.payload.text === "fixture simple "
                ) {
                  resolveIdleFlushed();
                }
                if (
                  entry.kind === "persisted" &&
                  entry.event.type === "run.updated" &&
                  entry.event.payload.status === "completed"
                ) {
                  resolveCompleted();
                }
              },
            }),
          ),
        );

        const idleFlushedMessages = persistedDomainEvents.filter(
          (event) =>
            event.type === "message.updated" &&
            event.payload.role === "assistant" &&
            event.payload.streaming &&
            event.payload.text === "fixture simple ",
        );
        const idleFlushedItems = persistedDomainEvents.filter(
          (event) =>
            event.type === "turn-item.updated" &&
            event.payload.type === "assistant_message" &&
            event.payload.streaming &&
            event.payload.text === "fixture simple ",
        );
        assert.lengthOf(idleFlushedMessages, 1);
        assert.lengthOf(idleFlushedItems, 1);

        assertReplayParagraphStreamingTrace(streamingTrace, persistedDomainEvents);
        assertReplayParagraphStreamingTrace(streamingTrace, persistedDomainEvents, {
          requireIdleFlushBeforeOverdue: true,
        });

        // Wall-clock skew where the idle_flush timer decided at 800ms (Math.max(now, wokeAt))
        // while EventSink stamped 799ms must still pass verification (Item 2).
        const skewedPersistedTrace = streamingTrace.map((entry) =>
          entry.kind === "persisted" &&
          entry.event.type === "message.updated" &&
          entry.event.payload.role === "assistant" &&
          entry.event.payload.streaming &&
          entry.event.payload.text === "fixture simple "
            ? { ...entry, atMs: entry.atMs - 1 }
            : entry,
        );
        assertReplayParagraphStreamingTrace(skewedPersistedTrace);

        // Shifting the idle_flush timer itself to 799ms while keeping persisted at 800ms must fail.
        const earlyTimerTrace = streamingTrace.map((entry) =>
          entry.kind === "idle_flush" ? { ...entry, atMs: entry.atMs - 1 } : entry,
        );
        assert.throws(
          () => assertReplayParagraphStreamingTrace(earlyTimerTrace),
          /premature or unexpected streaming artifact/,
        );

        // Removing the idle_flush timer entry altogether must fail verification.
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace(
              streamingTrace.filter((entry) => entry.kind !== "idle_flush"),
              persistedDomainEvents,
            ),
          /premature or unexpected streaming artifact/,
        );

        // Dropping the 800ms idle-flushed intermediate message, turn-item, or both while keeping
        // the final writes must fail verification.
        const idleMsgId = idleFlushedMessages[0]!.id;
        const idleItemId = idleFlushedItems[0]!.id;
        for (const droppedIds of [
          new Set([idleMsgId]),
          new Set([idleItemId]),
          new Set([idleMsgId, idleItemId]),
        ]) {
          assert.throws(
            () =>
              assertReplayParagraphStreamingTrace(
                streamingTrace.filter(
                  (entry) => entry.kind !== "persisted" || !droppedIds.has(entry.event.id),
                ),
                persistedDomainEvents.filter((event) => !droppedIds.has(event.id)),
              ),
            /dropped expected idle_flush streaming artifact/,
          );
        }

        const droppedIdleAndPersistedIds = new Set([idleMsgId, idleItemId]);
        const withoutIdle = streamingTrace.filter(
          (entry) =>
            entry.kind !== "idle_flush" &&
            (entry.kind !== "persisted" || !droppedIdleAndPersistedIds.has(entry.event.id)),
        );
        const withoutSaves = persistedDomainEvents.filter(
          (event) => !droppedIdleAndPersistedIds.has(event.id),
        );
        // 기본 모드는 800ms에 받은 입력이 같은 시각의 tick보다 먼저 처리된 경우와 구분하지 않는다.
        const deletionModes =
          releaseAtMs === 800
            ? [{ requireIdleFlushBeforeOverdue: true }]
            : [undefined, { requireIdleFlushBeforeOverdue: true }];
        for (const options of deletionModes) {
          assert.throws(
            () => assertReplayParagraphStreamingTrace(withoutIdle, withoutSaves, options),
            /missed expected idle_flush streaming artifact/,
          );
        }

        // Dropping the final persisted message, turn-item, or both from trace and domainEvents must fail.
        const finalMessage = persistedDomainEvents.find(
          (event) =>
            event.type === "message.updated" &&
            event.payload.role === "assistant" &&
            !event.payload.streaming &&
            event.payload.text === "fixture simple ok",
        );
        const finalTurnItem = persistedDomainEvents.find(
          (event) =>
            event.type === "turn-item.updated" &&
            event.payload.type === "assistant_message" &&
            !event.payload.streaming &&
            event.payload.text === "fixture simple ok",
        );
        assert.isDefined(finalMessage);
        assert.isDefined(finalTurnItem);
        for (const droppedIds of [
          new Set([finalMessage.id]),
          new Set([finalTurnItem.id]),
          new Set([finalMessage.id, finalTurnItem.id]),
        ]) {
          assert.throws(
            () =>
              assertReplayParagraphStreamingTrace(
                streamingTrace.filter(
                  (entry) => entry.kind !== "persisted" || !droppedIds.has(entry.event.id),
                ),
                persistedDomainEvents.filter((event) => !droppedIds.has(event.id)),
              ),
            /dropped accepted provider final artifact/,
          );
        }

        // Tampering final turn-item status from completed to running in both trace and domainEvents must fail.
        const rewriteFinalStatus = (event: (typeof persistedDomainEvents)[number]) =>
          event.id === finalTurnItem.id && event.type === "turn-item.updated"
            ? { ...event, payload: { ...event.payload, status: "running" as const } }
            : event;
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace(
              streamingTrace.map((entry) =>
                entry.kind === "persisted"
                  ? { ...entry, event: rewriteFinalStatus(entry.event) }
                  : entry,
              ),
              persistedDomainEvents.map(rewriteFinalStatus),
            ),
          /premature or unconfirmed final artifact turn-item\.updated/,
        );
      }).pipe(
        Effect.scoped,
        provideDeterministicTestRuntime,
        Effect.provide(Layer.merge(IdAllocator.layer, NodeServices.layer)),
      ),
  );

  it.effect("allocates an isolated streamingTrace on each execution of a replay Effect", () =>
    Effect.gen(function* () {
      const fixture = findReplayFixture("simple");
      const provider = fixture?.providers.find((candidate) => candidate.driver === "acpRegistry");
      assert.isDefined(fixture);
      assert.isDefined(provider);
      const recorded = yield* readReplayFixtureTranscript(provider.transcriptFile);
      const replayTranscript = materializeReplayTranscriptRuntimeInstructions(recorded, {
        driver: provider.driver,
        model: provider.modelSelection.model,
      });
      const fixtureInput = fixture.buildInput();
      const workspace = yield* checkpointWorkspace(
        "acp_simple_repeat_effect",
        fixtureInput.workspaceFiles,
      );
      const transcript =
        yield* AcpRegistryOrchestratorReplayHarness.decodeTranscript(replayTranscript);
      const materialized = yield* materializeFixtureInput({
        scenario: "acp_simple_repeat_effect",
        fixtureInput,
        driver: provider.driver,
        modelSelection: provider.modelSelection,
      });
      const replayEffect = runOrchestratorV2ProviderReplayScenario(
        {
          name: "acp_simple_repeat_effect",
          transcript,
          commands: materialized.commands,
          steps: materialized.steps,
          projectionThreadIds: materialized.projectionThreadIds,
          runtimePolicyOverride: {
            ...provider.runtimePolicyOverride,
            cwd: workspace,
          },
        },
        AcpRegistryOrchestratorReplayHarness,
      ).pipe(provideDeterministicTestRuntime);

      const first = yield* replayEffect;
      const firstCount = first.streamingTrace.length;
      const second = yield* replayEffect;

      assert.isAbove(firstCount, 0);
      assert.equal(first.streamingTrace.length, firstCount);
      assert.equal(second.streamingTrace.length, firstCount);
      assert.notStrictEqual(first.streamingTrace, second.streamingTrace);
      assertReplayParagraphStreamingTrace(first.streamingTrace, first.domainEvents);
      assertReplayParagraphStreamingTrace(second.streamingTrace, second.domainEvents);
    }).pipe(
      Effect.scoped,
      provideDeterministicTestRuntime,
      Effect.provide(Layer.merge(IdAllocator.layer, NodeServices.layer)),
    ),
  );
});

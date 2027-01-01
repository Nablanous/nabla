import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import {
  type ModelSelection,
  type NablaUsageReport,
  type ProviderReplayEntry,
  type ProviderReplayTranscript,
} from "@nabla-engine/contracts";
import * as CodexReplay from "@nabla-engine/effect-codex-app-server/replay";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import {
  materializeReplayTranscriptWorkspace,
  readProviderReplayTranscript,
} from "@nabla-engine/provider-testing/replayTranscript";
import { checkpointWorkspace } from "@nabla-engine/provider-testing/replayWorkspace";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Queue from "effect/Queue";
import * as Stream from "effect/Stream";
import * as SqlClient from "effect/sql/SqlClient";

import {
  ClaudeOrchestratorReplayHarness,
  makeClaudeRestartReplayHarness,
} from "../orchestration-v2/Adapters/ClaudeAdapterV2.testkit.ts";
import * as CodexAdapterV2Testkit from "../orchestration-v2/Adapters/CodexAdapterV2.testkit.ts";
import * as EventSink from "../orchestration-v2/EventSink.ts";
import * as Orchestrator from "../orchestration-v2/Orchestrator.ts";
import { provideDeterministicTestRuntime } from "../orchestration-v2/testkit/DeterministicRuntime.ts";
import {
  CLAUDE_MODEL_SELECTION,
  CODEX_MODEL_SELECTION,
  materializeFixtureInput,
  MULTI_TURN_FIRST_PROMPT,
  MULTI_TURN_SECOND_PROMPT,
  projectionFor,
  PROVIDER_THREAD_RESUME_FIRST_PROMPT,
  PROVIDER_THREAD_RESUME_SECOND_PROMPT,
} from "../orchestration-v2/testkit/fixtures/shared.ts";
import {
  layerProviderReplay,
  type OrchestratorV2ProviderReplayHarness,
  runOrchestratorV2ProviderReplayScenario,
} from "../orchestration-v2/testkit/ProviderReplayHarness.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as NablaUsageReporter from "./NablaUsageReporter.ts";

// The turn a restart cuts off keeps the tokens it had used, and is reported once.

interface RestartedTurns {
  /** Two lives of one provider: the first turn has two answers and no end, the next one ends. */
  readonly transcript: ProviderReplayTranscript;
  readonly prompts: readonly [string, string];
  /** The context size the second answer reports, which the crash waits for. */
  readonly contextAtCrash: number;
  readonly cutOff: Readonly<Record<string, number>>;
  readonly next: Readonly<Record<string, number>>;
}

const fixture = (name: string) =>
  readProviderReplayTranscript(
    new URL(`../orchestration-v2/testkit/fixtures/${name}_transcript.ndjson`, import.meta.url),
  );

const inbound = (label: string, frame: unknown): ProviderReplayEntry => ({
  type: "emit_inbound",
  label,
  frame,
});

const claudeTurns = Effect.gen(function* () {
  const recorded = yield* fixture("multi_turn/claude");
  const entries = recorded.entries;
  const firstResult = entries.findIndex((entry) => "label" in entry && entry.label === "result");
  const open = entries[0];
  if (open?.type !== "expect_outbound" || firstResult < 0) {
    return yield* Effect.die("multi_turn/claude must open a query and answer");
  }
  const openFrame = open.frame as { readonly options: Record<string, unknown> };
  const { sessionId, ...resumeOptions } = openFrame.options;
  const answer = entries.find((entry) => "label" in entry && entry.label === "assistant")!;
  const second = {
    id: "msg_second_answer",
    type: "message",
    role: "assistant",
    model: "claude-sonnet-4-6",
    content: [{ type: "text", text: "Still working." }],
    stop_reason: null,
    stop_sequence: null,
    usage: {
      input_tokens: 5,
      cache_creation_input_tokens: 10,
      cache_read_input_tokens: 11_792,
      output_tokens: 1,
    },
  };
  const frame = (type: string, uuid: string, content: object) =>
    inbound(type, { type, parent_tool_use_id: null, session_id: sessionId, uuid, ...content });
  return {
    transcript: {
      ...recorded,
      entries: [
        ...entries.slice(0, firstResult),
        // Claude sends one answer again for each of its blocks.
        answer,
        frame("stream_event", "second-start", {
          event: { type: "message_start", message: { ...second, content: [] } },
        }),
        frame("assistant", "second-block-1", { message: second }),
        frame("assistant", "second-block-2", { message: second }),
        frame("stream_event", "second-delta", {
          event: {
            type: "message_delta",
            delta: { stop_reason: "tool_use", stop_sequence: null },
            usage: { output_tokens: 30 },
          },
        }),
        {
          ...open,
          frame: { ...openFrame, options: { ...resumeOptions, resume: sessionId } },
        },
        ...entries.slice(firstResult + 1),
      ],
    },
    prompts: [MULTI_TURN_FIRST_PROMPT, MULTI_TURN_SECOND_PROMPT],
    contextAtCrash: 5 + 10 + 11_792 + 30,
    cutOff: {
      inputTokens: 3 + 2_337 + 9_455 + 5 + 10 + 11_792,
      cachedInputTokens: 9_455 + 11_792,
      cacheCreationTokens: 2_337 + 10,
      outputTokens: 1 + 30,
    },
    next: {
      inputTokens: 3 + 19 + 11_792,
      cachedInputTokens: 11_792,
      cacheCreationTokens: 19,
      outputTokens: 7,
    },
  } satisfies RestartedTurns;
});

const codexTurns = Effect.gen(function* () {
  const recorded = yield* fixture("provider_thread_resume/codex");
  const exit = recorded.entries.findIndex((entry) => entry.type === "runtime_exit");
  const isUsage = (entry: ProviderReplayEntry) =>
    "label" in entry && entry.label === "thread/tokenUsage/updated";
  const used = (input: number, cached: number, output: number, reasoning: number) => ({
    totalTokens: input + output,
    inputTokens: input,
    cachedInputTokens: cached,
    cacheWriteInputTokens: 0,
    outputTokens: output,
    reasoningOutputTokens: reasoning,
  });
  const withUsage = (entry: ProviderReplayEntry, total: object, last: object) => {
    if (entry.type !== "emit_inbound") return entry;
    const frame = entry.frame as { readonly params: { readonly tokenUsage: object } };
    const tokenUsage = { ...frame.params.tokenUsage, total, last };
    return { ...entry, frame: { ...frame, params: { ...frame.params, tokenUsage } } };
  };
  const first = used(21_421, 21_248, 11, 0);
  const second = used(21_500, 21_300, 20, 5);
  const both = used(21_421 + 21_500, 21_248 + 21_300, 11 + 20, 5);
  const third = used(21_476, 21_248, 39, 18);
  const all = used(21_421 + 21_500 + 21_476, 21_248 + 21_300 + 21_248, 11 + 20 + 39, 5 + 18);
  const firstUsage = recorded.entries.findIndex(isUsage);
  const firstAnswer = recorded.entries[firstUsage]!;
  // Codex repeats the cut-off turn's totals when it resumes the thread.
  const resumedUsage = [
    [both, second],
    [all, third],
  ] as const;
  let seen = 0;
  return {
    transcript: {
      ...recorded,
      entries: [
        ...recorded.entries.slice(0, firstUsage),
        withUsage(firstAnswer, first, first),
        withUsage(firstAnswer, both, second),
        ...recorded.entries.slice(exit + 1).map((entry) => {
          if (!isUsage(entry)) return entry;
          const [total, last] = resumedUsage[seen++]!;
          return withUsage(entry, total, last);
        }),
      ],
    },
    prompts: [PROVIDER_THREAD_RESUME_FIRST_PROMPT, PROVIDER_THREAD_RESUME_SECOND_PROMPT],
    contextAtCrash: 21_520,
    cutOff: {
      inputTokens: 42_921,
      cachedInputTokens: 42_548,
      cacheCreationTokens: 0,
      outputTokens: 31,
      reasoningTokens: 5,
    },
    next: {
      inputTokens: 21_476,
      cachedInputTokens: 21_248,
      cacheCreationTokens: 0,
      outputTokens: 39,
      reasoningTokens: 18,
    },
  } satisfies RestartedTurns;
});

const restart = Effect.fn("usageAcrossRestart.restart")(function* <
  Transcript extends ProviderReplayTranscript,
  E,
>(
  turns: RestartedTurns,
  base: OrchestratorV2ProviderReplayHarness<Transcript, E>,
  sharedBy: (
    transcript: Transcript,
  ) => Effect.Effect<OrchestratorV2ProviderReplayHarness<Transcript, E>>,
  modelSelection: ModelSelection,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const cwd = yield* checkpointWorkspace("usage-across-restart");
  const dir = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-usage-restart-" });
  const database = (name: string) =>
    SqlitePersistence.layerFromPath(path.join(dir, name)).pipe(
      Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
    );
  const transcript = yield* base.decodeTranscript(
    materializeReplayTranscriptWorkspace(turns.transcript, cwd),
  );
  const harness = yield* sharedBy(transcript);
  const name = transcript.scenario;
  const { steps, projectionThreadIds } = yield* materializeFixtureInput({
    scenario: name,
    fixtureInput: { steps: turns.prompts.map((text) => ({ type: "message" as const, text })) },
    driver: harness.driver,
    modelSelection,
  });
  const life = (own: typeof steps) => ({
    name,
    transcript,
    commands: own.flatMap((step) => (step.type === "dispatch" ? [step.command] : [])),
    steps: own,
    projectionThreadIds,
    runtimePolicyOverride: { cwd },
  });
  const firstIdle = steps.findIndex((step) => step.type === "await_thread_idle");

  const first = life(steps.slice(0, firstIdle));
  const atCrash = path.join(dir, "at-crash.sqlite");
  yield* Effect.gen(function* () {
    const orchestrator = yield* Orchestrator.OrchestratorV2;
    const sink = yield* EventSink.EventSinkV2;
    const sql = yield* SqlClient.SqlClient;
    for (const command of first.commands) yield* orchestrator.dispatch(command);
    yield* sink.stream({ threadId: projectionThreadIds[0]!, afterSequence: 0 }).pipe(
      Stream.filter(
        ({ event }) =>
          event.type === "provider-turn.updated" &&
          event.payload.tokenUsage?.usedTokens === turns.contextAtCrash,
      ),
      Stream.runHead,
    );
    yield* sql`VACUUM INTO ${atCrash}`;
  }).pipe(
    Effect.provide(
      Layer.merge(
        layerProviderReplay(first, harness, { databaseLayer: database("first.sqlite") }),
        database("first.sqlite"),
      ),
    ),
    Effect.scoped,
  );

  const restarted = yield* runOrchestratorV2ProviderReplayScenario(
    life(steps.slice(firstIdle + 1)),
    harness,
    {
      databaseLayer: database("at-crash.sqlite"),
      recoverOnStartup: true,
      continueThreadsAfterServerUpdate: false,
    },
  ).pipe(Effect.scoped);

  const sent = yield* Queue.unbounded<NablaUsageReport>();
  const reporter = yield* NablaUsageReporter.makeUsageReporter({
    send: (report) => Queue.offer(sent, report),
    facts: () =>
      Effect.succeed({ shell: null, projectRoot: null, agentId: null, driver: harness.driver }),
  });
  const ended = yield* SqlClient.SqlClient.use((sql) =>
    NablaUsageReporter.readRecentEndedTurns(sql, {
      since: DateTime.makeUnsafe(0),
      limit: NablaUsageReporter.USAGE_BACKFILL_LIMIT,
    }),
  ).pipe(Effect.provide(database("at-crash.sqlite")), Effect.scoped);
  // The engine reports what its stored turns hold at each start; the second look adds nothing.
  yield* reporter.backfill(ended);
  yield* reporter.backfill(ended);
  return {
    turns: projectionFor(restarted, name).providerTurns,
    reports: yield* Queue.clear(sent),
  };
});

const check = (turns: RestartedTurns, result: Effect.Success<ReturnType<typeof restart>>) => {
  const [cutOff, next] = result.turns.toSorted((left, right) => left.ordinal - right.ordinal);
  assert.lengthOf(result.turns, 2);
  assert.equal(cutOff?.status, "cancelled");
  assert.deepInclude(cutOff?.turnTokenUsage, { usageStatus: "partial", ...turns.cutOff });
  assert.equal(next?.status, "completed");
  assert.deepInclude(next?.turnTokenUsage, { usageStatus: "complete", ...turns.next });

  const reportsOf = (id: string | undefined) =>
    result.reports.filter((report) => report.providerTurnId === id);
  assert.lengthOf(result.reports, 2);
  assert.lengthOf(reportsOf(cutOff?.id), 1);
  assert.deepInclude(reportsOf(cutOff?.id)[0]?.turnTokenUsage, {
    usageStatus: "partial",
    ...turns.cutOff,
  });
  assert.deepInclude(reportsOf(next?.id)[0]?.turnTokenUsage, {
    usageStatus: "complete",
    ...turns.next,
  });
};

const services = Layer.mergeAll(IdAllocator.layer, NodeServices.layer, NodeCrypto.layer);

it.effect("a Claude turn a restart cut off keeps and reports the tokens it had used", () =>
  claudeTurns.pipe(
    Effect.flatMap((turns) =>
      restart(
        turns,
        ClaudeOrchestratorReplayHarness,
        (transcript) => Effect.succeed(makeClaudeRestartReplayHarness(transcript).harness),
        CLAUDE_MODEL_SELECTION,
      ).pipe(Effect.map((result) => check(turns, result))),
    ),
    Effect.scoped,
    provideDeterministicTestRuntime,
    Effect.provide(services),
  ),
);

it.effect("a Codex turn a restart cut off keeps and reports the tokens it had used", () =>
  codexTurns.pipe(
    Effect.flatMap((turns) =>
      restart(
        turns,
        CodexAdapterV2Testkit.CodexOrchestratorReplayHarness,
        (transcript) =>
          CodexReplay.makeReplayDriver(transcript).pipe(
            Effect.map((driver) => ({
              ...CodexAdapterV2Testkit.CodexOrchestratorReplayHarness,
              makeProviderAdapterRegistryLayer: () =>
                CodexAdapterV2Testkit.layer({ transcript, driver }),
            })),
          ),
        CODEX_MODEL_SELECTION,
      ).pipe(Effect.map((result) => check(turns, result))),
    ),
    Effect.scoped,
    provideDeterministicTestRuntime,
    Effect.provide(services),
  ),
);

import { expect, it } from "@effect/vitest";
import {
  EventId,
  type NablaUsageReport,
  NodeId,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2ProviderTurn,
  OrchestrationV2ProviderTurnJson,
  type OrchestrationV2ThreadShell,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  ProviderTurnId,
  RunAttemptId,
  RunId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as SqlClient from "effect/sql/SqlClient";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import { describe } from "vite-plus/test";

import * as ThreadManagement from "../orchestration-v2/ThreadManagementService.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaUsageReporter from "./NablaUsageReporter.ts";

const encodeProviderTurn = Schema.encodeSync(
  Schema.fromJsonString(OrchestrationV2ProviderTurnJson),
);

const threadId = ThreadId.make("thread-1");
const claude = ProviderDriverKind.make("claudeAgent");
const reviewer = ProviderInstanceId.make("nabla-code_reviewer");
const startedAt = DateTime.makeUnsafe("2026-11-19T00:00:00.000Z");
const completedAt = DateTime.makeUnsafe("2026-11-19T00:00:05.000Z");

const providerTurn = (
  overrides: Partial<OrchestrationV2ProviderTurn> = {},
): OrchestrationV2ProviderTurn => ({
  id: ProviderTurnId.make("provider-turn-1"),
  providerThreadId: ProviderThreadId.make("provider-thread-1"),
  nodeId: NodeId.make("node-1"),
  runAttemptId: RunAttemptId.make("attempt-1"),
  nativeTurnRef: null,
  ordinal: 1,
  status: "completed",
  startedAt,
  completedAt,
  turnTokenUsage: {
    usageScope: "main_agent",
    usageStatus: "complete",
    inputTokens: 1200,
    outputTokens: 80,
    cachedInputTokens: 1000,
    hasSubagents: false,
    models: ["claude-opus-5-5"],
  },
  model: "claude-opus-5-5",
  ...overrides,
});

const turnEvent = (
  turn: OrchestrationV2ProviderTurn,
  overrides: Partial<{ readonly threadId: ThreadId }> = {},
): OrchestrationV2DomainEvent =>
  ({
    id: EventId.make(`event:${turn.id}:${turn.status}`),
    type: "provider-turn.updated",
    threadId,
    runId: RunId.make("run-1"),
    driver: claude,
    providerInstanceId: reviewer,
    occurredAt: completedAt,
    payload: turn,
    ...overrides,
  }) as OrchestrationV2DomainEvent;

const shell = (overrides: Partial<OrchestrationV2ThreadShell> = {}) =>
  ({
    id: threadId,
    projectId: "project:repo",
    title: "Fix the login redirect",
    providerInstanceId: reviewer,
    modelSelection: { instanceId: reviewer, model: "claude-opus-5-5" },
    worktreePath: null,
    lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
    delegatedFrom: undefined,
    ...overrides,
  }) as unknown as OrchestrationV2ThreadShell;

const facts = {
  shell: shell(),
  projectRoot: "C:/work/repo",
  agentId: "code_reviewer",
  driver: claude,
} satisfies NablaUsageReporter.UsageReportThreadFacts;

const unreachable = new NablaControlPlane.NablaControlPlaneUnreachableError({
  operation: "usageReport",
  reason: "transport",
});
const refused = new NablaControlPlane.NablaControlPlaneHttpError({
  operation: "usageReport",
  status: 400,
  code: "invalid_request",
  message: "No.",
});

describe("NablaUsageReporter", () => {
  it("reports an ended turn's counts, folder, instance and agent, and no content", () => {
    const turn = NablaUsageReporter.endedProviderTurn(turnEvent(providerTurn()))!;
    expect(NablaUsageReporter.usageReportOf(turn, facts)).toEqual({
      threadId: "thread-1",
      runId: "run-1",
      attemptId: "attempt-1",
      providerTurnId: "provider-turn-1",
      status: "completed",
      startedAt: "2026-11-19T00:00:00.000Z",
      completedAt: "2026-11-19T00:00:05.000Z",
      instanceId: reviewer,
      driver: claude,
      agentId: "code_reviewer",
      model: "claude-opus-5-5",
      turnTokenUsage: {
        inputTokens: 1200,
        outputTokens: 80,
        cachedInputTokens: 1000,
        cacheCreationTokens: null,
        reasoningTokens: null,
        usageStatus: "complete",
        models: ["claude-opus-5-5"],
        hasSubagents: false,
        otherUsage: null,
      },
      workspacePath: "C:/work/repo",
      subagent: false,
      parentThreadId: null,
    } satisfies NablaUsageReport);
  });

  it("carries the counts a Claude turn spent beyond its main agent", () => {
    // As the Claude ledger reports a turn whose native subagents outspent the main agent
    // (orchestration-v2 fixture claude_nested_subagent_model).
    const turn = NablaUsageReporter.endedProviderTurn(
      turnEvent(
        providerTurn({
          turnTokenUsage: {
            usageScope: "main_agent",
            usageStatus: "complete",
            inputTokens: 74_167,
            outputTokens: 1_204,
            hasSubagents: true,
            otherUsage: { inputTokens: 87_409, outputTokens: 2_311 },
          },
        }),
      ),
    )!;
    expect(NablaUsageReporter.usageReportOf(turn, facts)?.turnTokenUsage).toEqual({
      inputTokens: 74_167,
      outputTokens: 1_204,
      cachedInputTokens: null,
      cacheCreationTokens: null,
      reasoningTokens: null,
      usageStatus: "complete",
      models: null,
      hasSubagents: true,
      otherUsage: { inputTokens: 87_409, outputTokens: 2_311 },
    });
  });

  it("reads a worktree, a subagent's parent and a turn without counts", () => {
    const turn = NablaUsageReporter.endedProviderTurn(
      turnEvent(
        providerTurn({ status: "interrupted", turnTokenUsage: undefined, model: undefined }),
      ),
    )!;
    const child = shell({
      worktreePath: "C:/work/repo-wt",
      lineage: {
        parentThreadId: ThreadId.make("thread-parent"),
        relationshipToParent: "subagent",
        rootThreadId: ThreadId.make("thread-parent"),
      },
    });
    expect(NablaUsageReporter.usageReportOf(turn, { ...facts, shell: child })).toMatchObject({
      status: "interrupted",
      model: "claude-opus-5-5",
      turnTokenUsage: {
        inputTokens: null,
        outputTokens: null,
        usageStatus: "unavailable",
        models: null,
        hasSubagents: false,
        otherUsage: null,
      },
      workspacePath: "C:/work/repo-wt",
      subagent: true,
      parentThreadId: "thread-parent",
    });
    // A thread the engine no longer has still reports what the event names.
    expect(
      NablaUsageReporter.usageReportOf(turn, {
        shell: null,
        projectRoot: null,
        agentId: null,
        driver: null,
      }),
    ).toMatchObject({ workspacePath: null, agentId: null, subagent: false, model: null });
  });

  it("takes only provider turns that ended", () => {
    for (const status of ["pending", "running"] as const) {
      expect(NablaUsageReporter.endedProviderTurn(turnEvent(providerTurn({ status })))).toBe(
        undefined,
      );
    }
    expect(
      NablaUsageReporter.endedProviderTurn({
        ...turnEvent(providerTurn()),
        type: "provider-thread.updated",
      } as OrchestrationV2DomainEvent),
    ).toBe(undefined);
  });

  it("retries only what Nabla could not take", () => {
    expect(NablaUsageReporter.isRetryable(unreachable)).toBe(true);
    expect(NablaUsageReporter.isRetryable(refused)).toBe(false);
    for (const status of [500, 503, 429]) {
      expect(
        NablaUsageReporter.isRetryable(
          new NablaControlPlane.NablaControlPlaneHttpError({
            operation: "usageReport",
            status,
            code: "http_error",
            message: "Later.",
          }),
        ),
      ).toBe(true);
    }
  });

  it.effect("sends each ended turn once, beside the turn, and never waits on Nabla", () =>
    Effect.gen(function* () {
      const sent = yield* Queue.unbounded<NablaUsageReport>();
      const release = yield* Deferred.make<void>();
      const reporter = yield* NablaUsageReporter.makeUsageReporter({
        // Nabla holds the first report until the test lets it go.
        send: (report) => Queue.offer(sent, report).pipe(Effect.andThen(Deferred.await(release))),
        facts: () => Effect.succeed(facts),
        retryDelays: [],
      });
      const delivering = yield* Effect.forkChild(reporter.deliver);
      const event = turnEvent(providerTurn());
      // The same turn's update again, a running turn and another thread's turn.
      yield* reporter.observe(event);
      yield* reporter.observe(event);
      yield* reporter.observe(turnEvent(providerTurn({ status: "running" })));
      yield* reporter.observe(turnEvent(providerTurn(), { threadId: ThreadId.make("thread-2") }));
      // Every observe returned while Nabla holds the first send.
      expect((yield* Queue.take(sent)).threadId).toBe("thread-1");
      expect(yield* Queue.size(reporter.queue)).toBe(1);
      yield* Deferred.succeed(release, undefined);
      expect((yield* Queue.take(sent)).threadId).toBe("thread-2");
      expect(yield* Queue.size(reporter.queue)).toBe(0);
      expect(yield* Queue.size(sent)).toBe(0);
      yield* Fiber.interrupt(delivering);
    }),
  );

  it.effect("retries an unreachable Nabla, then drops; drops a refusal at once", () =>
    Effect.gen(function* () {
      const attempts = yield* Queue.unbounded<string>();
      const outcomes = [unreachable, unreachable, undefined, unreachable, refused];
      const reporter = yield* NablaUsageReporter.makeUsageReporter({
        send: (report) =>
          Queue.offer(attempts, report.threadId).pipe(
            Effect.andThen(
              Effect.suspend(() => {
                const outcome = outcomes.shift();
                return outcome === undefined
                  ? Effect.succeed({ recorded: true })
                  : Effect.fail(outcome);
              }),
            ),
          ),
        facts: () => Effect.succeed(facts),
        retryDelays: [Duration.seconds(1), Duration.seconds(5)],
      });
      const delivering = yield* Effect.forkChild(reporter.deliver);
      yield* reporter.observe(turnEvent(providerTurn()));
      yield* reporter.observe(turnEvent(providerTurn(), { threadId: ThreadId.make("thread-2") }));
      // Two failures, each followed by its wait, then a success.
      expect(yield* Queue.take(attempts)).toBe("thread-1");
      yield* TestClock.adjust(Duration.seconds(1));
      expect(yield* Queue.take(attempts)).toBe("thread-1");
      yield* TestClock.adjust(Duration.seconds(5));
      expect(yield* Queue.take(attempts)).toBe("thread-1");
      // The second: unreachable once, then a refusal, which is never retried.
      expect(yield* Queue.take(attempts)).toBe("thread-2");
      yield* TestClock.adjust(Duration.seconds(1));
      expect(yield* Queue.take(attempts)).toBe("thread-2");
      yield* TestClock.adjust(Duration.minutes(10));
      expect(yield* Queue.size(attempts)).toBe(0);
      yield* Fiber.interrupt(delivering);
    }),
  );

  it.effect("drops a report after the last retry", () =>
    Effect.gen(function* () {
      const attempts = yield* Queue.unbounded<string>();
      const reporter = yield* NablaUsageReporter.makeUsageReporter({
        send: (report) =>
          Queue.offer(attempts, report.threadId).pipe(Effect.andThen(Effect.fail(unreachable))),
        facts: () => Effect.succeed(facts),
        retryDelays: [Duration.seconds(1)],
      });
      const delivering = yield* Effect.forkChild(reporter.deliver);
      yield* reporter.observe(turnEvent(providerTurn()));
      expect(yield* Queue.take(attempts)).toBe("thread-1");
      yield* TestClock.adjust(Duration.seconds(1));
      expect(yield* Queue.take(attempts)).toBe("thread-1");
      yield* TestClock.adjust(Duration.minutes(10));
      expect(yield* Queue.size(attempts)).toBe(0);
      yield* Fiber.interrupt(delivering);
    }),
  );

  it.effect("keeps at most its capacity waiting and lets the oldest go", () =>
    Effect.gen(function* () {
      const reporter = yield* NablaUsageReporter.makeUsageReporter({
        send: () => Effect.never,
        facts: () => Effect.succeed(facts),
        capacity: 2,
      });
      for (const id of ["a", "b", "c"]) {
        yield* reporter.observe(turnEvent(providerTurn({ id: ProviderTurnId.make(id) })));
      }
      const waiting = [];
      for (let i = 0; i < 2; i += 1)
        waiting.push((yield* Queue.take(reporter.queue)).providerTurn.id);
      expect(waiting).toEqual(["b", "c"]);
    }),
  );

  it.effect(
    "backfills missed turns one by one without evicting the live queue and skips live-observed turns",
    () =>
      Effect.gen(function* () {
        const sent = yield* Queue.unbounded<string>();
        const releaseFirst = yield* Deferred.make<void>();
        const reporter = yield* NablaUsageReporter.makeUsageReporter({
          send: (report) =>
            Queue.offer(sent, report.providerTurnId).pipe(
              Effect.andThen(
                report.providerTurnId === "missed-1" ? Deferred.await(releaseFirst) : Effect.void,
              ),
              Effect.as({ recorded: true }),
            ),
          facts: () => Effect.succeed(facts),
          capacity: 1,
        });
        const liveEvent = turnEvent(providerTurn({ id: ProviderTurnId.make("live-1") }));
        yield* reporter.observe(liveEvent);
        const missed1 = NablaUsageReporter.endedProviderTurn(
          turnEvent(providerTurn({ id: ProviderTurnId.make("missed-1") })),
        )!;
        const missed2 = NablaUsageReporter.endedProviderTurn(
          turnEvent(providerTurn({ id: ProviderTurnId.make("missed-2") })),
        )!;
        const liveTurn = NablaUsageReporter.endedProviderTurn(liveEvent)!;
        const running = yield* Effect.forkChild(reporter.backfill([liveTurn, missed1, missed2]));
        // Only missed-1 starts; missed-2 waits until missed-1 finishes (sequential, one at a time).
        expect(yield* Queue.take(sent)).toBe("missed-1");
        expect(yield* Queue.size(sent)).toBe(0);
        // The live queue was never pushed to or evicted by backfill.
        expect(yield* Queue.size(reporter.queue)).toBe(1);
        yield* Deferred.succeed(releaseFirst, undefined);
        expect(yield* Queue.take(sent)).toBe("missed-2");
        yield* Fiber.join(running);
        expect(yield* Queue.size(sent)).toBe(0);
        expect((yield* Queue.take(reporter.queue)).providerTurn.id).toBe("live-1");
      }),
  );

  it.effect(
    "stops backfilling on unreachable or 5xx without retrying, and skips a single 400 refusal",
    () =>
      Effect.gen(function* () {
        const makeTurn = (id: string) =>
          NablaUsageReporter.endedProviderTurn(
            turnEvent(providerTurn({ id: ProviderTurnId.make(id) })),
          )!;
        const serverErr = new NablaControlPlane.NablaControlPlaneHttpError({
          operation: "usageReport",
          status: 503,
          code: "not_recorded",
          message: "Unavailable.",
        });

        // Unreachable stops immediately on the first turn without retrying or touching the rest.
        const unreachableAttempts: Array<string> = [];
        const r1 = yield* NablaUsageReporter.makeUsageReporter({
          send: (report) => {
            unreachableAttempts.push(report.providerTurnId);
            return Effect.fail(unreachable);
          },
          facts: () => Effect.succeed(facts),
          retryDelays: [Duration.seconds(1)],
        });
        yield* r1.backfill([makeTurn("t-1"), makeTurn("t-2"), makeTurn("t-3")]);
        expect(unreachableAttempts).toEqual(["t-1"]);

        // 400 skips only that turn; 503 stops the remainder immediately.
        const mixedAttempts: Array<string> = [];
        const r2 = yield* NablaUsageReporter.makeUsageReporter({
          send: (report) => {
            mixedAttempts.push(report.providerTurnId);
            if (report.providerTurnId === "bad-400") return Effect.fail(refused);
            if (report.providerTurnId === "boom-503") return Effect.fail(serverErr);
            return Effect.succeed({ recorded: true });
          },
          facts: () => Effect.succeed(facts),
        });
        yield* r2.backfill([
          makeTurn("bad-400"),
          makeTurn("ok-1"),
          makeTurn("boom-503"),
          makeTurn("never-sent"),
        ]);
        expect(mixedAttempts).toEqual(["bad-400", "ok-1", "boom-503"]);
      }),
  );
});

describe("NablaUsageReporter.readRecentEndedTurns", () => {
  const insertStoredTurn = Effect.fn(function* (
    sql: SqlClient.SqlClient,
    input: {
      readonly id: string;
      readonly threadId: string;
      readonly status: OrchestrationV2ProviderTurn["status"];
      readonly completedAt: string | null;
      readonly startedAt?: string | null;
      readonly instanceId?: string;
      readonly driver?: string;
      readonly runId?: string | null;
    },
  ) {
    const providerThreadId = ProviderThreadId.make(`pt-${input.id}`);
    const attemptId = input.runId === null ? null : RunAttemptId.make(`attempt-${input.id}`);
    const instanceId = input.instanceId ?? reviewer;
    const driver = input.driver ?? claude;
    const started = input.startedAt === undefined ? "2026-11-19T00:00:00.000Z" : input.startedAt;
    const turn = providerTurn({
      id: ProviderTurnId.make(input.id),
      providerThreadId,
      runAttemptId: attemptId,
      status: input.status,
      startedAt: started === null ? null : DateTime.makeUnsafe(started),
      completedAt: input.completedAt === null ? null : DateTime.makeUnsafe(input.completedAt),
    });
    yield* sql`INSERT INTO orchestration_v2_projection_provider_threads ${sql.insert({
      provider_thread_id: providerThreadId,
      thread_id: input.threadId,
      owner_node_id: turn.nodeId,
      provider: instanceId,
      driver,
      provider_instance_id: instanceId,
      provider_session_id: null,
      status: "ready",
      first_run_ordinal: 1,
      last_run_ordinal: 1,
      updated_at: input.completedAt ?? started ?? "2026-11-19T00:00:00.000Z",
      payload_json: "{}",
    })}`;
    if (attemptId !== null) {
      yield* sql`INSERT INTO orchestration_v2_projection_run_attempts ${sql.insert({
        attempt_id: attemptId,
        thread_id: input.threadId,
        run_id: input.runId ?? `run-${input.id}`,
        attempt_ordinal: 1,
        root_node_id: turn.nodeId,
        provider: instanceId,
        provider_instance_id: instanceId,
        provider_thread_id: providerThreadId,
        provider_turn_id: turn.id,
        status: input.status === "running" ? "running" : "completed",
        payload_json: "{}",
      })}`;
    }
    yield* sql`INSERT INTO orchestration_v2_projection_provider_turns ${sql.insert({
      provider_turn_id: turn.id,
      thread_id: input.threadId,
      provider_thread_id: providerThreadId,
      node_id: turn.nodeId,
      run_attempt_id: attemptId,
      ordinal: 1,
      status: turn.status,
      started_at: started,
      completed_at: input.completedAt,
      payload_json: encodeProviderTurn(turn),
    })}`;
  });

  it.effect("reads ended turns in the 30-day window, newest first and capped at limit", () =>
    Effect.gen(function* () {
      const sql = yield* SqlClient.SqlClient;
      const delegated =
        "thread:delegated-task:command%3Amcp%3A11111111-2222-3333-4444-555555555555%3Adelegate-task%3Agemini";
      yield* insertStoredTurn(sql, {
        id: "old-31d",
        threadId: "thread-old",
        status: "completed",
        startedAt: "2026-10-18T00:00:00.000Z",
        completedAt: "2026-10-18T00:01:00.000Z",
      });
      yield* insertStoredTurn(sql, {
        id: "still-running",
        threadId: "thread-live",
        status: "running",
        startedAt: "2026-11-19T10:00:00.000Z",
        completedAt: null,
      });
      yield* insertStoredTurn(sql, {
        id: "recent-1",
        threadId: "thread-1",
        status: "completed",
        startedAt: "2026-11-10T00:00:00.000Z",
        completedAt: "2026-11-10T00:01:00.000Z",
      });
      yield* insertStoredTurn(sql, {
        id: "recent-2",
        threadId: delegated,
        status: "interrupted",
        startedAt: "2026-11-18T00:00:00.000Z",
        completedAt: "2026-11-18T00:01:00.000Z",
        instanceId: "nabla-gemini_coder",
        driver: "antigravity",
        runId: null,
      });
      yield* insertStoredTurn(sql, {
        id: "recent-3",
        threadId: "thread-3",
        status: "failed",
        startedAt: "2026-11-19T11:00:00.000Z",
        completedAt: "2026-11-19T11:05:00.000Z",
      });

      const since = DateTime.makeUnsafe("2026-10-20T12:00:00.000Z");
      const all = yield* NablaUsageReporter.readRecentEndedTurns(sql, { since, limit: 10 });
      expect(all.map((t) => t.providerTurn.id)).toEqual(["recent-3", "recent-2", "recent-1"]);
      expect(all[1]).toMatchObject({
        threadId: delegated,
        runId: null,
        instanceId: "nabla-gemini_coder",
        driver: "antigravity",
        providerTurn: { id: "recent-2", status: "interrupted" },
      });

      const capped = yield* NablaUsageReporter.readRecentEndedTurns(sql, { since, limit: 2 });
      expect(capped.map((t) => t.providerTurn.id)).toEqual(["recent-3", "recent-2"]);
    }).pipe(Effect.provide(SqlitePersistence.layerMemory)),
  );
});

describe("NablaUsageReporter.layer", () => {
  const nablaConfig = (configured: boolean) =>
    Layer.succeed(
      NablaConfig.NablaConfig,
      NablaConfig.NablaConfig.of({
        configured,
        controlPlaneUrl: configured ? "http://127.0.0.1:8100" : undefined,
        connectionId: "chat-engine",
        connectionKeyFile: configured ? "C:/nabla/synthetic-engine.key" : undefined,
        agentPollInterval: Duration.seconds(10),
        embedSecretFile: undefined,
        frameAncestors: [],
        engineInstance: undefined,
      }),
    );

  /** The engine's services as the reporter reads them; the first event stream fails. */
  const engine = Effect.fn(function* (events: ReadonlyArray<OrchestrationV2DomainEvent>) {
    const sent = yield* Queue.unbounded<NablaUsageReport>();
    let subscriptions = 0;
    const services = Layer.mergeAll(
      Layer.mock(NablaControlPlane.NablaControlPlane)({
        usageReport: (report) => Queue.offer(sent, report).pipe(Effect.as({ recorded: true })),
      }),
      Layer.mock(ThreadManagement.ThreadManagementService)({
        getThreadShell: (id) =>
          Effect.succeed(
            id === threadId
              ? shell()
              : shell({ id, worktreePath: "C:\\work\\repo-wt", providerInstanceId: basic }),
          ),
        streamDomainEvents: Stream.suspend(() => {
          subscriptions += 1;
          return subscriptions === 1
            ? Stream.die(new Error("synthetic stream failure"))
            : Stream.fromIterable(events);
        }),
      }),
      Layer.mock(ProjectService.ProjectService)({
        getById: () => Effect.succeedSome({ workspaceRoot: "C:\\work\\repo" } as never),
      }),
      Layer.mock(NablaAgentDirectory.NablaAgentDirectory)({
        snapshot: Effect.succeed({ revision: "r1", agents: [], installed: [] }),
        changes: Stream.empty,
        lookup: (instanceId) =>
          Effect.succeed(
            instanceId === reviewer
              ? Option.some({ agentId: "code_reviewer" } as never)
              : Option.none(),
          ),
      }),
      Layer.mock(ProviderRegistry.ProviderRegistry)({
        getProviders: Effect.succeed([{ instanceId: basic, driver: codex } as never]),
      }),
      SqlitePersistence.layerMemory,
    );
    return { sent, services, subscriptions: () => subscriptions } as const;
  });

  const basic = ProviderInstanceId.make("codex");
  const codex = ProviderDriverKind.make("codex");

  it.effect(
    "reports the engine's ended turns with their folder and agent, after a stream failure",
    () =>
      Effect.gen(function* () {
        const other = ThreadId.make("thread-2");
        const harness = yield* engine([
          turnEvent(providerTurn()),
          // A turn whose event names no instance or driver: the shell and the registry do.
          {
            ...turnEvent(providerTurn({ id: ProviderTurnId.make("provider-turn-2") }), {
              threadId: other,
            }),
            driver: undefined,
            providerInstanceId: undefined,
          } as OrchestrationV2DomainEvent,
        ]);
        yield* Effect.gen(function* () {
          yield* Layer.build(NablaUsageReporter.layer.pipe(Layer.provide(nablaConfig(true))));
          // The first stream failed; the reporter follows it again after 5 s.
          yield* TestClock.adjust(Duration.seconds(5));
          const first = yield* Queue.take(harness.sent);
          expect(first).toMatchObject({
            threadId: "thread-1",
            instanceId: reviewer,
            driver: claude,
            agentId: "code_reviewer",
            workspacePath: "C:\\work\\repo",
            turnTokenUsage: { inputTokens: 1200, usageStatus: "complete" },
          });
          const second = yield* Queue.take(harness.sent);
          expect(second).toMatchObject({
            threadId: "thread-2",
            providerTurnId: "provider-turn-2",
            instanceId: basic,
            driver: codex,
            agentId: null,
            workspacePath: "C:\\work\\repo-wt",
          });
          expect(harness.subscriptions()).toBe(2);
        }).pipe(Effect.provide(harness.services));
      }),
  );

  it.effect("reports nothing while the control plane is not configured", () =>
    Effect.gen(function* () {
      const harness = yield* engine([turnEvent(providerTurn())]);
      yield* Effect.gen(function* () {
        yield* Layer.build(NablaUsageReporter.layer.pipe(Layer.provide(nablaConfig(false))));
        yield* TestClock.adjust(Duration.minutes(1));
        expect(yield* Queue.size(harness.sent)).toBe(0);
        expect(harness.subscriptions()).toBe(0);
      }).pipe(Effect.provide(harness.services));
    }),
  );

  it.effect(
    "backfills recent ended turns once after startup delay and waits for NablaAgentDirectory",
    () =>
      Effect.gen(function* () {
        const sent = yield* Queue.unbounded<NablaUsageReport>();
        const delegatedId = ThreadId.make(
          "thread:delegated-task:command%3Amcp%3A11111111-2222-3333-4444-555555555555%3Adelegate-task%3Areviewer",
        );
        const now = DateTime.makeUnsafe("2026-11-19T12:00:00.000Z");
        yield* TestClock.setTime(DateTime.toEpochMillis(now));

        const services = Layer.mergeAll(
          SqlitePersistence.layerMemory,
          NablaAgentDirectory.layer,
          Layer.mock(NablaControlPlane.NablaControlPlane)({
            usageReport: (report) => Queue.offer(sent, report).pipe(Effect.as({ recorded: true })),
          }),
          Layer.mock(ThreadManagement.ThreadManagementService)({
            getThreadShell: (id) =>
              Effect.succeed(
                shell({
                  id,
                  providerInstanceId: reviewer,
                  lineage: {
                    parentThreadId: ThreadId.make("thread-team-lead"),
                    relationshipToParent: "subagent",
                    rootThreadId: ThreadId.make("thread-team-lead"),
                  },
                }),
              ),
            streamDomainEvents: Stream.never,
          }),
          Layer.mock(ProjectService.ProjectService)({
            getById: () => Effect.succeedSome({ workspaceRoot: "C:\\work\\repo" } as never),
          }),
          Layer.mock(ProviderRegistry.ProviderRegistry)({
            getProviders: Effect.succeed([]),
          }),
        );

        yield* Effect.gen(function* () {
          const sql = yield* SqlClient.SqlClient;
          const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
          const recentTurn = providerTurn({
            id: ProviderTurnId.make("missed-delegated-1"),
            providerThreadId: ProviderThreadId.make("pt-del-1"),
            runAttemptId: RunAttemptId.make("att-del-1"),
            startedAt: DateTime.makeUnsafe("2026-11-19T10:00:00.000Z"),
            completedAt: DateTime.makeUnsafe("2026-11-19T10:01:00.000Z"),
          });
          const staleTurn = providerTurn({
            id: ProviderTurnId.make("stale-31d"),
            providerThreadId: ProviderThreadId.make("pt-old-1"),
            runAttemptId: null,
            startedAt: DateTime.makeUnsafe("2026-10-18T10:00:00.000Z"),
            completedAt: DateTime.makeUnsafe("2026-10-18T10:01:00.000Z"),
          });
          for (const [tid, t] of [
            [delegatedId, recentTurn],
            [ThreadId.make("thread-old"), staleTurn],
          ] as const) {
            yield* sql`INSERT INTO orchestration_v2_projection_provider_threads ${sql.insert({
              provider_thread_id: t.providerThreadId,
              thread_id: tid,
              owner_node_id: t.nodeId,
              provider: reviewer,
              driver: claude,
              provider_instance_id: reviewer,
              provider_session_id: null,
              status: "ready",
              first_run_ordinal: 1,
              last_run_ordinal: 1,
              updated_at: "2026-11-19T10:01:00.000Z",
              payload_json: "{}",
            })}`;
            yield* sql`INSERT INTO orchestration_v2_projection_provider_turns ${sql.insert({
              provider_turn_id: t.id,
              thread_id: tid,
              provider_thread_id: t.providerThreadId,
              node_id: t.nodeId,
              run_attempt_id: t.runAttemptId,
              ordinal: 1,
              status: t.status,
              started_at: DateTime.formatIso(t.startedAt!),
              completed_at: DateTime.formatIso(t.completedAt!),
              payload_json: encodeProviderTurn(t),
            })}`;
          }

          yield* Layer.build(NablaUsageReporter.layer.pipe(Layer.provide(nablaConfig(true))));
          // Still nothing before startup delay.
          expect(yield* Queue.size(sent)).toBe(0);
          // After delay, still waits until NablaAgentDirectory receives its first agent list.
          yield* TestClock.adjust(NablaUsageReporter.USAGE_BACKFILL_DELAY);
          expect(yield* Queue.size(sent)).toBe(0);

          yield* directory.replace({
            revision: "rev-1",
            agents: [
              {
                agentId: "code_reviewer",
                instanceId: reviewer,
                name: "Code reviewer",
                description: "",
                accentColor: null,
                baseDriver: "claudeAgent",
                homePath: null,
                model: "claude-opus-5-5",
                allowedModels: ["claude-opus-5-5"],
                effort: null,
                runtimeModeCeiling: null,
                delegatable: true,
                enabled: true,
                builtIn: false,
                revision: 1,
                refusal: null,
              },
            ],
            installed: [],
          });

          const backfilled = yield* Queue.take(sent);
          expect(backfilled).toMatchObject({
            threadId: delegatedId,
            providerTurnId: "missed-delegated-1",
            instanceId: reviewer,
            driver: claude,
            agentId: "code_reviewer",
            subagent: true,
            parentThreadId: "thread-team-lead",
          });
          // Stale turn is outside 30 days and never sent; backfill runs only once.
          yield* TestClock.adjust(Duration.minutes(10));
          expect(yield* Queue.size(sent)).toBe(0);
          // Backfill is read-only and leaves stored turns and provider threads unchanged.
          const stored = yield* sql<{ readonly provider_turn_id: string; readonly status: string }>`
            SELECT provider_turn_id, status
            FROM orchestration_v2_projection_provider_turns
            ORDER BY provider_turn_id
          `;
          expect(stored).toEqual([
            { provider_turn_id: "missed-delegated-1", status: "completed" },
            { provider_turn_id: "stale-31d", status: "completed" },
          ]);
        }).pipe(Effect.provide(services));
      }),
  );
});

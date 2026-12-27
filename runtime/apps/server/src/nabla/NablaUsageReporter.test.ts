import { expect, it } from "@effect/vitest";
import {
  EventId,
  type NablaUsageReport,
  NodeId,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2ProviderTurn,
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
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import { describe } from "vite-plus/test";

import * as ThreadManagement from "../orchestration-v2/ThreadManagementService.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaUsageReporter from "./NablaUsageReporter.ts";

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
});

import {
  isProviderDriverKind,
  type NablaUsageReport,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2ProviderTurn,
  OrchestrationV2ProviderTurnJson,
  type OrchestrationV2ThreadShell,
  type ProviderDriverKind,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as NodeSqliteClient from "@nabla-engine/shared/nodeSqliteClient";
import * as DateTime from "effect/DateTime";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import type * as Scope from "effect/Scope";
import * as SqlClient from "effect/sql/SqlClient";
import * as Stream from "effect/Stream";

import * as ThreadManagement from "../orchestration-v2/ThreadManagementService.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import { forkParked } from "../serverActivation.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";

// Interface 4.3b. After every provider turn that ends, the engine tells Nabla's control plane how
// many tokens it used: which thread, folder, instance, agent and model, never a word of it. The
// report runs beside the turn and never holds it up: a turn has ended before it is built, and
// when Nabla cannot take it the engine retries a few times, then lets it go.

/** At most this many reports wait for Nabla; past it the oldest goes. */
const USAGE_REPORT_QUEUE_CAPACITY = 1_000;
/** The waits before each retry of a report Nabla could not take; then it is dropped. */
const USAGE_REPORT_RETRY_DELAYS: ReadonlyArray<Duration.Duration> = [
  Duration.seconds(1),
  Duration.seconds(5),
  Duration.seconds(30),
  Duration.minutes(2),
];
// A turn's update repeats while it settles; each provider turn is reported once per process.
const MAX_REPORTED_TURNS = 4_096;
/** Startup backfill covers the last 30 days, after a short delay, capped and newest first. */
export const USAGE_BACKFILL_WINDOW = Duration.days(30);
export const USAGE_BACKFILL_DELAY = Duration.seconds(15);
export const USAGE_BACKFILL_LIMIT = 2_000;

const decodeProviderTurn = Schema.decodeUnknownOption(
  Schema.fromJsonString(OrchestrationV2ProviderTurnJson),
);

type EndedTurnStatus = NablaUsageReport["status"];

const ENDED_STATUSES: ReadonlySet<OrchestrationV2ProviderTurn["status"]> = new Set([
  "completed",
  "failed",
  "interrupted",
  "cancelled",
]);

/** A provider turn that ended, as its `provider-turn.updated` event carries it. */
export interface EndedProviderTurn {
  readonly threadId: ThreadId;
  readonly runId: string | null;
  readonly instanceId: ProviderInstanceId | undefined;
  readonly driver: ProviderDriverKind | undefined;
  readonly providerTurn: OrchestrationV2ProviderTurn & { readonly status: EndedTurnStatus };
}

export const endedProviderTurn = (
  event: OrchestrationV2DomainEvent,
): EndedProviderTurn | undefined => {
  if (event.type !== "provider-turn.updated" || !ENDED_STATUSES.has(event.payload.status)) {
    return undefined;
  }
  return {
    threadId: event.threadId,
    runId: event.runId ?? null,
    instanceId: event.providerInstanceId,
    driver: event.driver,
    providerTurn: event.payload as EndedProviderTurn["providerTurn"],
  };
};

/** What the engine knows of the turn's thread; every field may be missing. */
export interface UsageReportThreadFacts {
  readonly shell: OrchestrationV2ThreadShell | null;
  readonly projectRoot: string | null;
  readonly agentId: string | null;
  readonly agentInstanceId?: ProviderInstanceId | undefined;
  readonly driver: ProviderDriverKind | null;
}

const isoOrNull = (value: DateTime.Utc | null) =>
  value === null ? null : DateTime.formatIso(value);

/** The report for one ended turn, or undefined when the engine cannot name its instance. */
export const usageReportOf = (
  turn: EndedProviderTurn,
  facts: UsageReportThreadFacts,
): NablaUsageReport | undefined => {
  const { providerTurn } = turn;
  const { shell } = facts;
  const instanceId = turn.instanceId ?? shell?.providerInstanceId;
  const driver = turn.driver ?? facts.driver;
  if (instanceId === undefined || driver === undefined || driver === null) return undefined;
  const usage = providerTurn.turnTokenUsage;
  const model = providerTurn.model ?? shell?.modelSelection.model ?? null;
  return {
    threadId: turn.threadId,
    runId: turn.runId,
    attemptId: providerTurn.runAttemptId,
    providerTurnId: providerTurn.id,
    status: providerTurn.status,
    startedAt: isoOrNull(providerTurn.startedAt),
    completedAt: isoOrNull(providerTurn.completedAt),
    instanceId: facts.agentInstanceId ?? instanceId,
    driver,
    agentId: facts.agentId,
    model: model === null || model.trim().length === 0 ? null : model,
    turnTokenUsage: {
      inputTokens: usage?.inputTokens ?? null,
      outputTokens: usage?.outputTokens ?? null,
      cachedInputTokens: usage?.cachedInputTokens ?? null,
      cacheCreationTokens: usage?.cacheCreationTokens ?? null,
      reasoningTokens: usage?.reasoningTokens ?? null,
      usageStatus: usage?.usageStatus ?? "unavailable",
      models: usage?.models === undefined || usage.models.length === 0 ? null : [...usage.models],
      hasSubagents: usage?.hasSubagents ?? false,
      otherUsage:
        usage?.otherUsage === undefined
          ? null
          : {
              inputTokens: usage.otherUsage.inputTokens,
              outputTokens: usage.otherUsage.outputTokens,
            },
    },
    workspacePath: shell?.worktreePath ?? facts.projectRoot,
    subagent:
      shell !== null &&
      (shell.lineage.relationshipToParent === "subagent" || shell.delegatedFrom != null),
    parentThreadId: shell?.lineage.parentThreadId ?? null,
  };
};

/**
 * Whether a failed delivery is worth another try: Nabla could not be reached, timed out, or
 * answered 5xx or 429. Any other answer refused this report and would refuse it again.
 */
export const isRetryable = (error: NablaControlPlane.NablaControlPlaneError) => {
  switch (error._tag) {
    case "NablaControlPlaneUnreachableError":
    case "NablaControlPlaneNotConfiguredError":
      return true;
    case "NablaControlPlaneHttpError":
      return error.status >= 500 || error.status === 429;
    case "NablaControlPlaneDecodeError":
      return false;
  }
};

const errorCode = (error: NablaControlPlane.NablaControlPlaneError) => {
  switch (error._tag) {
    case "NablaControlPlaneHttpError":
      return `${error.status} ${error.code}`;
    case "NablaControlPlaneUnreachableError":
      return error.reason;
    case "NablaControlPlaneNotConfiguredError":
      return error.reason;
    case "NablaControlPlaneDecodeError":
      return "bad_answer";
  }
};

const isBackfillStop = (error: NablaControlPlane.NablaControlPlaneError) =>
  isRetryable(error) ||
  (error._tag === "NablaControlPlaneHttpError" &&
    (error.status === 401 || error.status === 403 || error.status === 404));

/** Reads recent ended provider turns from the projection tables, newest first, without transcripts. */
export const readRecentEndedTurns = Effect.fn("NablaUsageReporter.readRecentEndedTurns")(function* (
  sql: SqlClient.SqlClient,
  options: { readonly since: DateTime.Utc; readonly limit: number },
) {
  const sinceIso = DateTime.formatIso(options.since);
  const rows = yield* sql<{
    readonly thread_id: string;
    readonly payload_json: string;
    readonly run_id: string | null;
    readonly provider_instance_id: string | null;
    readonly driver: string | null;
  }>`
    SELECT
      turn.thread_id AS thread_id,
      turn.payload_json AS payload_json,
      attempt.run_id AS run_id,
      COALESCE(
        attempt.provider_instance_id,
        provider_thread.provider_instance_id,
        attempt.provider,
        provider_thread.provider
      ) AS provider_instance_id,
      provider_thread.driver AS driver
    FROM orchestration_v2_projection_provider_turns AS turn
    LEFT JOIN orchestration_v2_projection_run_attempts AS attempt
      ON attempt.attempt_id = turn.run_attempt_id
      AND attempt.thread_id = turn.thread_id
    LEFT JOIN orchestration_v2_projection_provider_threads AS provider_thread
      ON provider_thread.provider_thread_id = turn.provider_thread_id
    WHERE turn.status IN ('completed', 'failed', 'interrupted', 'cancelled')
      AND COALESCE(turn.completed_at, turn.started_at) >= ${sinceIso}
    ORDER BY COALESCE(turn.completed_at, turn.started_at) DESC, turn.provider_turn_id DESC
    LIMIT ${options.limit}
  `.pipe(NodeSqliteClient.readOnly);

  const turns: Array<EndedProviderTurn> = [];
  for (const row of rows) {
    const decoded = decodeProviderTurn(row.payload_json);
    if (Option.isNone(decoded) || !ENDED_STATUSES.has(decoded.value.status)) continue;
    turns.push({
      threadId: ThreadId.make(row.thread_id),
      runId: row.run_id,
      instanceId:
        row.provider_instance_id === null
          ? undefined
          : ProviderInstanceId.make(row.provider_instance_id),
      driver: row.driver !== null && isProviderDriverKind(row.driver) ? row.driver : undefined,
      providerTurn: decoded.value as EndedProviderTurn["providerTurn"],
    });
  }
  return turns as ReadonlyArray<EndedProviderTurn>;
});

export interface UsageReporterOptions {
  readonly send: (
    report: NablaUsageReport,
  ) => Effect.Effect<unknown, NablaControlPlane.NablaControlPlaneError>;
  readonly facts: (turn: EndedProviderTurn) => Effect.Effect<UsageReportThreadFacts>;
  readonly retryDelays?: ReadonlyArray<Duration.Duration>;
  readonly capacity?: number;
}

/**
 * The reporter's halves: `observe` queues live events without waiting on Nabla, `deliver` drains
 * that queue, and `backfill` replays stored turns sequentially beside it without evicting live work.
 */
export const makeUsageReporter = Effect.fn("NablaUsageReporter.make")(function* (
  options: UsageReporterOptions,
) {
  const capacity = options.capacity ?? USAGE_REPORT_QUEUE_CAPACITY;
  const retryDelays = options.retryDelays ?? USAGE_REPORT_RETRY_DELAYS;
  const queue = yield* Queue.sliding<EndedProviderTurn>(capacity);
  const reported = new Set<string>();
  let overflowed = 0;

  const turnKey = (turn: EndedProviderTurn) => `${turn.threadId}\u0000${turn.providerTurn.id}`;
  const rememberReported = (key: string) => {
    reported.add(key);
    if (reported.size > MAX_REPORTED_TURNS) {
      const oldest = reported.values().next().value;
      if (oldest !== undefined) reported.delete(oldest);
    }
  };

  const observe = (event: OrchestrationV2DomainEvent) =>
    Effect.suspend(() => {
      const turn = endedProviderTurn(event);
      if (turn === undefined) return Effect.void;
      const key = turnKey(turn);
      if (reported.has(key)) return Effect.void;
      rememberReported(key);
      return Queue.size(queue).pipe(
        Effect.flatMap((size) => {
          if (size < capacity) return Effect.void;
          overflowed += 1;
          return overflowed === 1 || overflowed % 100 === 0
            ? Effect.logWarning(
                "Nabla usage reports were dropped while Nabla was not taking them",
                {
                  dropped: overflowed,
                },
              )
            : Effect.void;
        }),
        Effect.andThen(Queue.offer(queue, turn)),
        Effect.asVoid,
      );
    });

  const deliverOne = Effect.fn("NablaUsageReporter.deliverOne")(function* (
    turn: EndedProviderTurn,
  ) {
    const report = usageReportOf(turn, yield* options.facts(turn));
    if (report === undefined) {
      return yield* Effect.logDebug("A provider turn's usage was not reported: no instance", {
        threadId: turn.threadId,
        providerTurnId: turn.providerTurn.id,
      });
    }
    for (let attempt = 0; ; attempt += 1) {
      const outcome = yield* options.send(report).pipe(Effect.result);
      if (outcome._tag === "Success") return;
      const error = outcome.failure;
      const delay = retryDelays[attempt];
      if (!isRetryable(error) || delay === undefined) {
        return yield* Effect.logWarning("Nabla did not take a turn's usage report", {
          threadId: turn.threadId,
          providerTurnId: turn.providerTurn.id,
          code: errorCode(error),
          attempts: attempt + 1,
        });
      }
      yield* Effect.sleep(delay);
    }
  });

  const backfill = Effect.fn("NablaUsageReporter.backfill")(function* (
    turns: ReadonlyArray<EndedProviderTurn>,
  ) {
    let sent = 0;
    for (let index = 0; index < turns.length; index += 1) {
      const turn = turns[index]!;
      const key = turnKey(turn);
      if (reported.has(key)) continue;
      const report = usageReportOf(turn, yield* options.facts(turn));
      if (report === undefined) continue;
      const outcome = yield* options.send(report).pipe(Effect.result);
      if (outcome._tag === "Success") {
        rememberReported(key);
        sent += 1;
        continue;
      }
      const error = outcome.failure;
      if (isBackfillStop(error)) {
        return yield* Effect.logWarning(
          "Stopped backfilling turn usage reports; will try again on next start",
          {
            code: errorCode(error),
            sent,
            remaining: turns.length - index,
          },
        );
      }
      yield* Effect.logWarning("Nabla did not take a backfilled turn's usage report", {
        threadId: turn.threadId,
        providerTurnId: turn.providerTurn.id,
        code: errorCode(error),
      });
    }
  });

  const deliver = Queue.take(queue).pipe(
    Effect.flatMap((turn) => deliverOne(turn).pipe(Effect.ignoreCause({ log: true }))),
    Effect.forever,
  );

  return { observe, deliver, backfill, queue } as const;
});

/** The engine's facts about a turn's thread, each read on its own so one failure loses only it. */
const threadFacts = Effect.fn("NablaUsageReporter.threadFacts")(function* (
  turn: EndedProviderTurn,
) {
  const threads = yield* ThreadManagement.ThreadManagementService;
  const projects = yield* ProjectService.ProjectService;
  const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
  const providerRegistry = yield* ProviderRegistry.ProviderRegistry;
  const shell = yield* threads.getThreadShell(turn.threadId).pipe(Effect.orElseSucceed(() => null));
  const project =
    shell === null || shell.worktreePath !== null
      ? Option.none()
      : yield* projects.getById(shell.projectId).pipe(Effect.orElseSucceed(() => Option.none()));
  const instanceId = turn.instanceId ?? shell?.providerInstanceId;
  const agent = instanceId === undefined ? Option.none() : yield* directory.lookup(instanceId);
  const driver =
    turn.driver ??
    (instanceId === undefined
      ? undefined
      : (yield* providerRegistry.getProviders).find((entry) => entry.instanceId === instanceId)
          ?.driver);
  return {
    shell,
    projectRoot: Option.getOrUndefined(project)?.workspaceRoot ?? null,
    agentId: Option.getOrUndefined(agent)?.agentId ?? null,
    agentInstanceId: Option.getOrUndefined(agent)?.instanceId,
    driver: driver ?? null,
  } satisfies UsageReportThreadFacts;
});

/**
 * Starts the reporter when the control plane is configured; an engine on its own reports nothing.
 * Follows live domain events and once per start backfills recent ended turns from SQLite.
 */
const start: Effect.Effect<
  void,
  never,
  | Scope.Scope
  | NablaConfig.NablaConfig
  | NablaControlPlane.NablaControlPlane
  | ThreadManagement.ThreadManagementService
  | ProjectService.ProjectService
  | NablaAgentDirectory.NablaAgentDirectory
  | ProviderRegistry.ProviderRegistry
  | SqlClient.SqlClient
> = Effect.gen(function* () {
  const config = yield* NablaConfig.NablaConfig;
  if (!config.configured) return;
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const threads = yield* ThreadManagement.ThreadManagementService;
  const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
  const sql = yield* SqlClient.SqlClient;
  const services = yield* Effect.context<
    | ThreadManagement.ThreadManagementService
    | ProjectService.ProjectService
    | NablaAgentDirectory.NablaAgentDirectory
    | ProviderRegistry.ProviderRegistry
  >();
  const reporter = yield* makeUsageReporter({
    send: controlPlane.usageReport,
    facts: (turn) => threadFacts(turn).pipe(Effect.provideContext(services)),
  });
  yield* forkParked(reporter.deliver);
  yield* forkParked(
    Stream.runForEach(threads.streamDomainEvents, reporter.observe).pipe(
      Effect.ignoreCause({ log: true }),
      // A stream the orchestrator ended or failed is followed again from its latest event.
      Effect.andThen(Effect.sleep(Duration.seconds(5))),
      Effect.forever,
    ),
  );
  yield* forkParked(
    Effect.gen(function* () {
      yield* Effect.sleep(USAGE_BACKFILL_DELAY);
      if (!NablaAgentDirectory.hasListed(yield* directory.snapshot)) {
        yield* directory.changes.pipe(Stream.filter(NablaAgentDirectory.hasListed), Stream.runHead);
      }
      const since = DateTime.subtractDuration(yield* DateTime.now, USAGE_BACKFILL_WINDOW);
      const turns = yield* readRecentEndedTurns(sql, {
        since,
        limit: USAGE_BACKFILL_LIMIT,
      }).pipe(
        Effect.catch((error) =>
          Effect.logWarning("Could not read recent provider turns for usage backfill", {
            error: error.message,
          }).pipe(Effect.as<ReadonlyArray<EndedProviderTurn>>([])),
        ),
      );
      if (turns.length > 0) {
        yield* reporter.backfill(turns);
      }
    }).pipe(Effect.ignoreCause({ log: true })),
  );
});

/** The reporter worker, beside the `/api/nabla/*` routes (`runtime.ts`). */
export const layer = Layer.effectDiscard(start);

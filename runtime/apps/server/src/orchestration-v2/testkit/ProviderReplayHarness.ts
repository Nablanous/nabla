import * as OtelEnvironment from "@nabla-engine/shared/otelEnvironment";
import { DEFAULT_SIGNAL_EXPORT } from "@nabla-engine/shared/observability";
import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import type {
  ManagedPolicyDocument,
  OrchestrationV2DomainEvent,
  OrchestrationV2StoredEvent,
  ProviderDriverKind,
  ProviderReplayTranscript,
} from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as PlatformError from "effect/PlatformError";
import type * as Scope from "effect/Scope";
import * as Stream from "effect/Stream";
import type * as SqlClient from "effect/sql/SqlClient";
import type { MigrationError } from "effect/sql/Migrator";
import type { SqlError } from "effect/sql/SqlError";

import * as CheckpointStore from "../../checkpointing/CheckpointStore.ts";
import * as ServerConfig from "../../config.ts";
import * as SqlitePersistence from "../../persistence/Sqlite.ts";
import * as ServerSettings from "../../serverSettings.ts";
import * as ManagedPolicy from "../../policy/ManagedPolicy.ts";
import * as ThreadManagementService from "../ThreadManagementService.ts";
import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import * as McpSessionRegistryTestkit from "../../mcp/McpSessionRegistry.testkit.ts";
import * as VcsDriverRegistry from "../../vcs/VcsDriverRegistry.ts";
import * as GitVcsDriver from "../../vcs/GitVcsDriver.ts";
import * as VcsProcess from "../../vcs/VcsProcess.ts";
import * as CheckpointCaptureService from "../CheckpointCaptureService.ts";
import * as CheckpointService from "../CheckpointService.ts";
import * as CheckpointRollbackService from "../CheckpointRollbackService.ts";
import * as CommandPolicy from "../CommandPolicy.ts";
import * as CommandReceiptStore from "../CommandReceiptStore.ts";
import * as ContextHandoffService from "../ContextHandoffService.ts";
import * as EffectOutbox from "../EffectOutbox.ts";
import * as EffectWorker from "../EffectWorker.ts";
import * as EventSink from "../EventSink.ts";
import * as EventStore from "../EventStore.ts";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import * as Orchestrator from "../Orchestrator.ts";
import * as ProjectionStore from "../ProjectionStore.ts";
import * as ProjectStore from "../ProjectStore.ts";
import * as ProviderAdapterRegistry from "../ProviderAdapterRegistry.ts";
import * as ProviderAuthService from "../../provider/ProviderAuthService.ts";
import * as ProviderContinuationRequests from "@nabla-engine/provider-core/server/ProviderContinuationRequests";
import * as ProviderContinuationService from "../ProviderContinuationService.ts";
import * as ProviderEventIngestor from "../ProviderEventIngestor.ts";
import * as ProviderInstallationGate from "../../provider/ProviderInstallationGate.ts";
import * as ProviderInstanceRegistry from "../../provider/ProviderInstanceRegistry.ts";
import * as ProviderRuntimeRecoveryService from "../ProviderRuntimeRecoveryService.ts";
import * as ProviderSessionManager from "../ProviderSessionManager.ts";
import * as CommandOutputRecorder from "./CommandOutputRecorder.ts";
import * as ProviderSwitchService from "../ProviderSwitchService.ts";
import * as ProviderTurnControlService from "../ProviderTurnControlService.ts";
import * as ProviderTurnStartService from "../ProviderTurnStartService.ts";
import * as ProviderTurnStartServiceTestkit from "../ProviderTurnStartService.testkit.ts";
import * as McpAppModelContext from "../../mcpApps/McpAppModelContext.ts";
import * as PreviewAgentActivity from "../../preview/PreviewAgentActivity.ts";
import * as RunExecutionService from "../RunExecutionService.ts";
import * as RunFinalizationService from "../RunFinalizationService.ts";
import * as ThreadTitleRegenerationService from "../ThreadTitleRegenerationService.ts";
import * as RuntimePolicy from "../RuntimePolicy.ts";
import * as TurnItemPositionStore from "../TurnItemPositionStore.ts";
import * as RuntimeRequestService from "../RuntimeRequestService.ts";
import * as ThreadCommandExecutor from "../ThreadCommandExecutor.ts";
import * as ThreadForkService from "../ThreadForkService.ts";
import {
  runOrchestratorV2Scenario,
  type OrchestratorV2ScenarioStepError,
  type OrchestratorV2Scenario,
  type OrchestratorV2ScenarioResult,
} from "./OrchestratorScenario.ts";
import {
  makeProviderReplayGate,
  type ProviderReplayGate,
} from "@nabla-engine/provider-testing/replayGate";

export function makeReplayServerConfig(
  scenario: string,
): Effect.Effect<
  ServerConfig.ServerConfig["Service"],
  PlatformError.PlatformError,
  FileSystem.FileSystem | Path.Path | Scope.Scope
> {
  const safeScenario = scenario.replace(/[^a-z0-9_-]+/gi, "-");
  return Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const baseDir = yield* fs.makeTempDirectoryScoped({
      prefix: `nabla-engine-orchestration-v2-replay-${safeScenario}-`,
    });
    const stateDir = path.join(baseDir, "userdata");
    const logsDir = path.join(stateDir, "logs");
    const providerLogsDir = path.join(logsDir, "provider");
    const terminalLogsDir = path.join(logsDir, "terminals");
    const attachmentsDir = path.join(stateDir, "attachments");
    const environmentThemesDir = path.join(stateDir, "themes");
    const worktreesDir = path.join(baseDir, "worktrees");
    const providerStatusCacheDir = path.join(baseDir, "caches");

    for (const directory of [
      stateDir,
      logsDir,
      providerLogsDir,
      terminalLogsDir,
      attachmentsDir,
      environmentThemesDir,
      worktreesDir,
      providerStatusCacheDir,
    ]) {
      yield* fs.makeDirectory(directory, { recursive: true });
    }

    return {
      logLevel: "Error",
      traceMinLevel: "Info",
      traceTimingEnabled: true,
      traceBatchWindowMs: 200,
      traceMaxBytes: 10 * 1024 * 1024,
      traceMaxFiles: 10,
      otelEnvironment: OtelEnvironment.none,
      otlpTracesUrl: undefined,
      otlpMetricsUrl: undefined,
      otlpLogsUrl: undefined,
      otlpTracesExport: DEFAULT_SIGNAL_EXPORT,
      otlpMetricsExport: DEFAULT_SIGNAL_EXPORT,
      otlpLogsExport: DEFAULT_SIGNAL_EXPORT,
      mode: "web",
      port: 0,
      host: undefined,
      cwd: process.cwd(),
      baseDir,
      staticDir: undefined,
      devUrl: undefined,
      devAllowedOrigins: [],
      noBrowser: false,
      startupPresentation: "browser",
      tailscaleServeEnabled: false,
      tailscaleServePort: 443,
      desktopBootstrapToken: undefined,
      autoBootstrapProjectFromCwd: false,
      logWebSocketEvents: false,
      stateDir,
      dbPath: path.join(stateDir, "state.sqlite"),
      keybindingsConfigPath: path.join(stateDir, "keybindings.json"),
      settingsPath: path.join(stateDir, "settings.json"),
      providerStatusCacheDir,
      worktreesDir,
      worktreeCheckoutCacheDir: path.join(providerStatusCacheDir, "worktree-checkouts"),
      attachmentsDir,
      browserArtifactsDir: path.join(stateDir, "browser-artifacts"),
      environmentThemesDir,
      logsDir,
      serverLogPath: path.join(logsDir, "server.log"),
      serverTracePath: path.join(logsDir, "server.trace.ndjson"),
      providerLogsDir,
      providerEventLogPath: path.join(providerLogsDir, "events.log"),
      terminalLogsDir,
      anonymousIdPath: path.join(stateDir, "anonymous-id"),
      environmentIdPath: path.join(stateDir, "environment-id"),
      serverRuntimeStatePath: path.join(stateDir, "server-runtime.json"),
      secretsDir: path.join(stateDir, "secrets"),
    };
  });
}

export interface OrchestratorV2ProviderReplayScenario<
  Transcript extends ProviderReplayTranscript = ProviderReplayTranscript,
> extends OrchestratorV2Scenario {
  readonly transcript: Transcript;
  readonly runtimePolicyOverride?: RuntimePolicy.RuntimePolicyV2Override;
}

export interface OrchestratorV2ProviderReplayHarness<
  Transcript extends ProviderReplayTranscript = ProviderReplayTranscript,
  Error = never,
> {
  readonly driver: ProviderDriverKind;
  readonly decodeTranscript: (
    transcript: ProviderReplayTranscript,
  ) => Effect.Effect<Transcript, Error>;
  readonly makeProviderAdapterRegistryLayer: (
    transcript: Transcript,
    options?: { readonly replayGate?: ProviderReplayGate },
  ) => Layer.Layer<
    ProviderAdapterRegistry.ProviderAdapterRegistryV2,
    Error,
    McpProviderSessions.McpProviderSessions
  >;
}

/** `runId`: 이 기록을 남긴 run 소비자. `receivedAtMs`: 그 소비자가 이벤트를 구독 스트림에서 꺼낸 시각. */
export interface ReplayTraceTags {
  readonly runId?: string;
  readonly receivedAtMs?: number;
}

export type ReplayStreamingTraceEntry =
  | (RunExecutionService.AssistantStreamingTraceEvent & ReplayTraceTags)
  | {
      readonly kind: "ingestion";
      readonly runId: string;
      readonly startedAtMs: number;
      readonly atMs: number;
      readonly childTurnsContinue?: boolean;
    }
  /** run의 provider 소비가 끝난 시각. RunExecutionService는 이때 그 run의 유휴 타이머를 닫는다. */
  | {
      readonly kind: "consumer_closed";
      readonly runId: string;
      readonly atMs: number;
    }
  | {
      readonly kind: "persisted";
      readonly atMs: number;
      readonly receivedAtMs?: number;
      readonly writeBatchId?: number;
      readonly event: OrchestrationV2DomainEvent;
    };

export interface OrchestratorV2ProviderReplayScenarioResult extends OrchestratorV2ScenarioResult {
  readonly streamingTrace: ReadonlyArray<ReplayStreamingTraceEntry>;
}

type Ingest = ProviderEventIngestor.ProviderEventIngestorV2Shape["ingestNormalized"];
type Consume = EventSink.EventSinkV2Shape["consumeProviderEvents"];
type RunExecution = RunExecutionService.RunExecutionServiceV2Shape;
type SessionEvents =
  RunExecutionService.RunExecutionServiceV2StartRootRunInput["session"]["events"];

interface ReplayRunState {
  readonly runId: string;
  readonly receivedAtMs: WeakMap<object, number>;
}

// run 하나의 소비 fiber들과 공유 commit worker의 작업이 함께 물려받는다.
const ReplayRun = Context.Reference<ReplayRunState | undefined>(
  "@nabla-engine/server/orchestration-v2/testkit/ProviderReplayHarness/ReplayRun",
  { defaultValue: () => undefined },
);
const ReplayReceivedAt = Context.Reference<number | undefined>(
  "@nabla-engine/server/orchestration-v2/testkit/ProviderReplayHarness/ReplayReceivedAt",
  { defaultValue: () => undefined },
);

/** 지금 처리 중인 provider 이벤트를 run이 받은 시각. 저장 기록을 직접 남기는 테스트가 쓴다. */
export const replayReceivedAtMs = (): number | undefined =>
  Fiber.getCurrent()?.getRef(ReplayReceivedAt);

// 꺼낸 묶음은 merge에서 차례를 기다린다. 그 뒤에 걸린 유휴 tick은 이 이벤트를 앞지르지 못한다.
const stampReceipts = (events: SessionEvents, run: ReplayRunState): SessionEvents =>
  events.pipe(
    Stream.mapArrayEffect((chunk) =>
      Effect.map(DateTime.now, (now) => {
        for (const event of chunk) run.receivedAtMs.set(event, DateTime.toEpochMillis(now));
        return chunk;
      }),
    ),
  );

/** run마다 provider 이벤트를 받은 시각을 기록하고, 그 run의 소비 흐름에 run을 알린다. */
export function traceReplayRuns(service: RunExecution): RunExecution {
  return {
    ...service,
    startRootRun: (input) => {
      const run: ReplayRunState = { runId: input.run.id, receivedAtMs: new WeakMap() };
      // 세션의 getter와 메서드는 원래 객체에서 읽는다.
      const session = new Proxy(input.session, {
        get: (target, property) => {
          if (property === "events") return stampReceipts(target.events, run);
          if (property === "subscribeEvents") {
            return target.subscribeEvents?.pipe(
              Effect.map((subscription) => ({
                ...subscription,
                events: stampReceipts(subscription.events, run),
              })),
            );
          }
          const value: unknown = Reflect.get(target, property, target);
          return typeof value === "function" ? value.bind(target) : value;
        },
      });
      return service
        .startRootRun({ ...input, session })
        .pipe(Effect.provideService(ReplayRun, run));
    },
  };
}

/**
 * 처리 중에 받은 시각을 알리고, 시간이 걸린 처리 구간을 남긴다. 그동안 유휴 타이머는 다시 걸리지 않는다.
 * 소비가 끝난 시각도 남긴다. RunExecutionService는 그때 `Effect.ensuring(closeIdleFlush)`로
 * 그 run의 유휴 타이머를 닫는다.
 */
export function traceReplayConsumer(
  consume: Consume,
  record: ((entry: ReplayStreamingTraceEntry) => void) | undefined,
): Consume {
  if (record === undefined) return consume;
  return (source, process, after, canBatch) =>
    Effect.gen(function* () {
      const run = yield* ReplayRun;
      if (run === undefined) return yield* consume(source, process, after, canBatch);
      return yield* consume(
        source,
        (event) =>
          Effect.gen(function* () {
            const startedAtMs = DateTime.toEpochMillis(yield* DateTime.now);
            yield* process(event).pipe(
              Effect.provideService(ReplayReceivedAt, run.receivedAtMs.get(event)),
            );
            const atMs = DateTime.toEpochMillis(yield* DateTime.now);
            if (atMs > startedAtMs) {
              record({ kind: "ingestion", runId: run.runId, startedAtMs, atMs });
            }
          }),
        after,
        canBatch,
      ).pipe(
        Effect.ensuring(
          Effect.map(DateTime.now, (now) =>
            record({
              kind: "consumer_closed",
              runId: run.runId,
              atMs: DateTime.toEpochMillis(now),
            }),
          ),
        ),
      );
    });
}

/** 스트리밍 필터 기록에 처리한 run과 받은 시각을 붙인다. */
export function traceReplayObserver(
  record: (entry: ReplayStreamingTraceEntry) => void,
): (entry: RunExecutionService.AssistantStreamingTraceEvent) => void {
  return (entry) => {
    const fiber = Fiber.getCurrent();
    const runId = fiber?.getRef(ReplayRun)?.runId;
    const receivedAtMs = entry.kind === "provider" ? fiber?.getRef(ReplayReceivedAt) : undefined;
    record({
      ...entry,
      ...(runId === undefined ? {} : { runId }),
      ...(receivedAtMs === undefined ? {} : { receivedAtMs }),
    });
  };
}

// 실패한 루트 턴이 자식을 계속 돌리는지는 저장된 이벤트에 남지 않는다.
export function traceReplayIngestion(
  ingest: Ingest,
  record: ((entry: ReplayStreamingTraceEntry) => void) | undefined,
): Ingest {
  if (record === undefined) return ingest;
  return (input) =>
    Effect.gen(function* () {
      const startedAtMs = DateTime.toEpochMillis(yield* DateTime.now);
      const stored = yield* ingest(input);
      const atMs = DateTime.toEpochMillis(yield* DateTime.now);
      const { runId, event } = input;
      if (runId !== undefined && event.type === "turn.terminal" && event.status === "failed") {
        record({
          kind: "ingestion",
          runId,
          startedAtMs,
          atMs,
          childTurnsContinue: event.childTurnsContinue === true,
        });
      }
      return stored;
    });
}

function wrapEventSinkForStreamingTrace(
  sink: EventSink.EventSinkV2["Service"],
  record: (entry: ReplayStreamingTraceEntry) => void,
): EventSink.EventSinkV2["Service"] {
  let nextWriteBatchId = 0;
  const recordStored = (storedEvents: ReadonlyArray<OrchestrationV2StoredEvent>) => {
    if (storedEvents.length === 0) return;
    const writeBatchId = ++nextWriteBatchId;
    const receivedAtMs = replayReceivedAtMs();
    for (const stored of storedEvents) {
      record({
        kind: "persisted",
        atMs: DateTime.toEpochMillis(stored.event.occurredAt),
        ...(receivedAtMs === undefined ? {} : { receivedAtMs }),
        writeBatchId,
        event: stored.event,
      });
    }
  };
  return EventSink.EventSinkV2.of({
    ...sink,
    consumeProviderEvents: traceReplayConsumer(sink.consumeProviderEvents, record),
    write: (input) =>
      sink.write(input).pipe(Effect.tap((stored) => Effect.sync(() => recordStored(stored)))),
    writeWithEffects: (input) =>
      sink
        .writeWithEffects(input)
        .pipe(Effect.tap((stored) => Effect.sync(() => recordStored(stored)))),
    writeIfRunCurrent: (input) =>
      sink
        .writeIfRunCurrent(input)
        .pipe(Effect.tap((result) => Effect.sync(() => recordStored(result.storedEvents)))),
    writeIfProviderThreadOwner: (input) =>
      sink
        .writeIfProviderThreadOwner(input)
        .pipe(Effect.tap((result) => Effect.sync(() => recordStored(result.storedEvents)))),
    writeIfProviderThreadUnchanged: (input) =>
      sink
        .writeIfProviderThreadUnchanged(input)
        .pipe(Effect.tap((result) => Effect.sync(() => recordStored(result.storedEvents)))),
    writeIfTurnItemUnchanged: (input) =>
      sink
        .writeIfTurnItemUnchanged(input)
        .pipe(Effect.tap((result) => Effect.sync(() => recordStored(result.storedEvents)))),
    writeIfSubagentUnchanged: (input) =>
      sink
        .writeIfSubagentUnchanged(input)
        .pipe(Effect.tap((result) => Effect.sync(() => recordStored(result.storedEvents)))),
    commitCommand: (input) =>
      sink
        .commitCommand(input)
        .pipe(Effect.tap((result) => Effect.sync(() => recordStored(result.storedEvents)))),
  });
}

export function runOrchestratorV2ProviderReplayScenario<
  Transcript extends ProviderReplayTranscript,
  Error,
>(
  scenario: OrchestratorV2ProviderReplayScenario<Transcript>,
  harness: OrchestratorV2ProviderReplayHarness<Transcript, Error>,
  options: {
    readonly databaseLayer?: Layer.Layer<
      SqlClient.SqlClient,
      MigrationError | PlatformError.PlatformError | SqlError
    >;
    readonly runEffectWorker?: boolean;
    readonly runContinuationWorker?: boolean;
    readonly recoverOnStartup?: boolean;
    readonly continueThreadsAfterServerUpdate?: boolean;
    readonly serverSettings?: Parameters<typeof ServerSettings.layerTest>[0];
    readonly managedPolicy?: ManagedPolicyDocument;
  } = {},
): Effect.Effect<
  OrchestratorV2ProviderReplayScenarioResult,
  | Orchestrator.OrchestratorV2Error
  | OrchestratorV2ScenarioStepError
  | Error
  | MigrationError
  | PlatformError.PlatformError
  | SqlError,
  never
> {
  return Effect.suspend(() => {
    const replayGate = makeProviderReplayGate(
      scenario.steps?.flatMap((step) =>
        step.type === "release_replay_gate" || step.type === "release_replay_gate_after_waiting"
          ? [step.label]
          : [],
      ) ?? [],
    );
    const streamingTrace: Array<ReplayStreamingTraceEntry> = [];
    const layer = layerProviderReplay(scenario, harness, {
      ...options,
      replayGate,
      onStreamingTrace: (entry) => {
        streamingTrace.push(entry);
      },
    });

    return Effect.gen(function* () {
      const result = yield* runOrchestratorV2Scenario(scenario, { replayGate });
      const recorder = yield* CommandOutputRecorder.CommandOutputRecorder;
      return { ...result, commandOutput: yield* recorder.snapshot, streamingTrace };
    }).pipe(Effect.provide(layer));
  });
}

export function layerProviderReplay<Transcript extends ProviderReplayTranscript, Error>(
  scenario: OrchestratorV2ProviderReplayScenario<Transcript>,
  harness: OrchestratorV2ProviderReplayHarness<Transcript, Error>,
  options: {
    readonly databaseLayer?: Layer.Layer<
      SqlClient.SqlClient,
      MigrationError | PlatformError.PlatformError | SqlError
    >;
    readonly runEffectWorker?: boolean;
    readonly runContinuationWorker?: boolean;
    readonly recoverOnStartup?: boolean;
    readonly continueThreadsAfterServerUpdate?: boolean;
    readonly serverSettings?: Parameters<typeof ServerSettings.layerTest>[0];
    readonly managedPolicy?: ManagedPolicyDocument;
    readonly replayGate?: ProviderReplayGate;
    readonly onStreamingTrace?: (entry: ReplayStreamingTraceEntry) => void;
  } = {},
): Layer.Layer<
  | Orchestrator.OrchestratorV2
  | EffectWorker.OrchestrationEffectWorkerV2
  | EventSink.EventSinkV2
  | CommandOutputRecorder.CommandOutputRecorder
  | ProviderSessionManager.ProviderSessionManagerV2,
  Error | MigrationError | PlatformError.PlatformError | SqlError
> {
  const layerRegistry = harness.makeProviderAdapterRegistryLayer(
    scenario.transcript,
    options.replayGate === undefined ? {} : { replayGate: options.replayGate },
  );
  return layerWithRegistry(scenario, layerRegistry, options);
}

export function layerWithRegistry<Error>(
  scenario: Pick<OrchestratorV2ProviderReplayScenario, "name" | "runtimePolicyOverride">,
  registryLayer: Layer.Layer<
    ProviderAdapterRegistry.ProviderAdapterRegistryV2,
    Error,
    McpProviderSessions.McpProviderSessions
  >,
  options: {
    readonly databaseLayer?: Layer.Layer<
      SqlClient.SqlClient,
      MigrationError | PlatformError.PlatformError | SqlError
    >;
    readonly runEffectWorker?: boolean;
    readonly runContinuationWorker?: boolean;
    readonly recoverOnStartup?: boolean;
    readonly continueThreadsAfterServerUpdate?: boolean;
    readonly serverSettings?: Parameters<typeof ServerSettings.layerTest>[0];
    /** Lets a test hold a projection read open to order concurrent dispatches. */
    readonly wrapProjectionStore?: (
      store: ProjectionStore.ProjectionStoreV2Shape,
    ) => ProjectionStore.ProjectionStoreV2Shape;
    readonly managedPolicy?: ManagedPolicyDocument;
    readonly onStreamingTrace?: (entry: ReplayStreamingTraceEntry) => void;
    readonly useThreadManagementService?: boolean;
    /** Replaces the Git checkpoint store in tests whose turns need no Git processes. */
    readonly layerCheckpointStore?: Layer.Layer<CheckpointStore.CheckpointStore>;
  } = {},
): Layer.Layer<
  | Orchestrator.OrchestratorV2
  | EffectOutbox.EffectOutboxV2
  | EffectWorker.OrchestrationEffectWorkerV2
  | EventSink.EventSinkV2
  | ProviderSessionManager.ProviderSessionManagerV2
  | CommandOutputRecorder.CommandOutputRecorder
  | ThreadCommandExecutor.ThreadCommandExecutor,
  Error | MigrationError | PlatformError.PlatformError | SqlError
> {
  const layerServerConfig = Layer.effect(
    ServerConfig.ServerConfig,
    makeReplayServerConfig(scenario.name).pipe(Effect.orDie),
  ).pipe(Layer.provide(NodeServices.layer));
  const layerRuntimeBase =
    scenario.runtimePolicyOverride === undefined
      ? RuntimePolicy.layer
      : RuntimePolicy.layerWithOverride(scenario.runtimePolicyOverride).pipe(
          Layer.provide(RuntimePolicy.layer),
        );
  const layerDatabase = options.databaseLayer ?? SqlitePersistence.layerMemory;
  // Share one continuation queue across adapters, orchestrator, and worker through layer memoization.
  const layerContinuationRequests =
    options.runContinuationWorker === true ? ProviderContinuationRequests.layer : Layer.empty;
  const layerProvidedRegistry = registryLayer.pipe(
    Layer.provide(Layer.merge(layerContinuationRequests, McpProviderSessions.layer)),
  );
  const layerServerSettings = Layer.unwrap(
    Effect.map(ManagedPolicy.fromDocument("/test/policy.json", options.managedPolicy), (policy) => {
      const serverSettingsOverrides =
        options.continueThreadsAfterServerUpdate === undefined
          ? (options.serverSettings ?? {})
          : {
              ...options.serverSettings,
              continueThreadsAfterServerUpdate: options.continueThreadsAfterServerUpdate,
            };
      return ServerSettings.layerTest(serverSettingsOverrides, policy.summary);
    }),
  ).pipe(Layer.orDie);
  const layerEffectOutboxProvided = EffectOutbox.layer.pipe(Layer.provide(layerDatabase));
  const wrapProjectionStore = options.wrapProjectionStore;
  const layerProjectionStore =
    wrapProjectionStore === undefined
      ? ProjectionStore.layer
      : Layer.effect(
          ProjectionStore.ProjectionStoreV2,
          Effect.gen(function* () {
            return wrapProjectionStore(yield* ProjectionStore.ProjectionStoreV2);
          }),
        ).pipe(Layer.provide(ProjectionStore.layer));
  const layerStores = Layer.mergeAll(
    EventStore.layer,
    layerProjectionStore,
    ProjectStore.layer,
    CommandReceiptStore.layer,
    layerEffectOutboxProvided,
    TurnItemPositionStore.layer,
  ).pipe(Layer.provide(layerDatabase));
  const layerEventSinkBase = EventSink.layerFromStores.pipe(
    Layer.provide(Layer.mergeAll(layerStores, layerDatabase)),
  );
  const onStreamingTrace = options.onStreamingTrace;
  const layerEventSinkProvided =
    onStreamingTrace === undefined
      ? layerEventSinkBase
      : Layer.effect(
          EventSink.EventSinkV2,
          Effect.map(EventSink.EventSinkV2, (sink) =>
            wrapEventSinkForStreamingTrace(sink, onStreamingTrace),
          ),
        ).pipe(Layer.provide(layerEventSinkBase));
  const layerRuntime = RuntimePolicy.layerEnforcingCeiling.pipe(
    Layer.provide(Layer.merge(layerRuntimeBase, layerServerSettings)),
  );
  const layerCommandReceiptStoreProvided = CommandReceiptStore.layer.pipe(
    Layer.provide(layerDatabase),
  );
  const layerProviderEventIngestorProvided = ProviderEventIngestor.layer.pipe(
    Layer.provide(
      Layer.mergeAll(
        Layer.mock(ProviderInstanceRegistry.ProviderInstanceRegistry)({
          getInstance: () => Effect.undefined,
        }),
        layerStores,
        layerEventSinkProvided,
        IdAllocator.layer,
        ThreadCommandExecutor.layer,
        GitVcsDriver.layer.pipe(
          Layer.provide(layerServerConfig),
          Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
        ),
      ),
    ),
  );
  const layerVcsDriverRegistry = VcsDriverRegistry.layer.pipe(
    Layer.provide(VcsProcess.layer),
    Layer.provide(layerServerConfig),
    Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
  );
  const layerCheckpointStore =
    options.layerCheckpointStore ??
    CheckpointStore.layer.pipe(
      Layer.provide(layerVcsDriverRegistry),
      Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
    );
  const layerCheckpointServiceProvided = CheckpointService.layer.pipe(
    Layer.provide(Layer.mergeAll(layerCheckpointStore, IdAllocator.layer)),
  );
  const layerContextHandoffServiceProvided = ContextHandoffService.layer.pipe(
    Layer.provide(IdAllocator.layer),
  );
  const layerPersistence = Layer.mergeAll(
    layerStores,
    layerEventSinkProvided,
    layerCommandReceiptStoreProvided,
    IdAllocator.layer,
    layerProviderEventIngestorProvided,
  );
  const layerCommandOutputHubProvided = CommandOutputRecorder.layer.pipe(
    Layer.provide(Layer.merge(layerEventSinkProvided, layerStores)),
  );
  const layerProviderSessionManagerProvided = ProviderSessionManager.layerWithOptions({
    configureMcp: false,
  }).pipe(
    Layer.provide(
      Layer.mergeAll(
        layerCommandOutputHubProvided,
        layerProvidedRegistry,
        layerEventSinkProvided,
        IdAllocator.layer,
        McpProviderSessions.layer,
        McpSessionRegistryTestkit.layer,
        layerProviderEventIngestorProvided,
        layerStores,
        ProviderInstallationGate.layer,
      ),
    ),
  );
  const layerProviderSwitchServiceProvided = ProviderSwitchService.layer.pipe(
    Layer.provide(layerProvidedRegistry),
  );
  const layerStreamingTraceObserver =
    onStreamingTrace === undefined
      ? Layer.empty
      : Layer.succeed(
          RunExecutionService.AssistantStreamingTraceObserver,
          traceReplayObserver(onStreamingTrace),
        );
  const layerTracedIngestor = Layer.effect(
    ProviderEventIngestor.ProviderEventIngestorV2,
    Effect.map(ProviderEventIngestor.ProviderEventIngestorV2, (ingestor) => ({
      ...ingestor,
      ingestNormalized: traceReplayIngestion(ingestor.ingestNormalized, onStreamingTrace),
    })),
  ).pipe(Layer.provide(layerProviderEventIngestorProvided));
  const layerRunExecutionService =
    onStreamingTrace === undefined
      ? RunExecutionService.layer
      : Layer.effect(
          RunExecutionService.RunExecutionServiceV2,
          Effect.map(RunExecutionService.RunExecutionServiceV2, traceReplayRuns),
        ).pipe(Layer.provide(RunExecutionService.layer));
  const layerRunExecutionServiceProvided = layerRunExecutionService.pipe(
    Layer.provide(
      Layer.mergeAll(
        McpAppModelContext.layerEmpty,
        PreviewAgentActivity.layer,
        layerCheckpointServiceProvided,
        layerEventSinkProvided,
        IdAllocator.layer,
        layerTracedIngestor,
        layerServerSettings,
        layerStores,
        ThreadCommandExecutor.layer,
        layerStreamingTraceObserver,
      ),
    ),
  );
  const layerProviderTurnStartServiceProvided = ProviderTurnStartService.layer.pipe(
    Layer.provide(
      Layer.mergeAll(
        layerContextHandoffServiceProvided,
        layerEventSinkProvided,
        IdAllocator.layer,
        layerStores,
        layerProviderSessionManagerProvided,
        Layer.mock(ProviderAuthService.ProviderAuthService)({
          tryHandlePromptCommand: () => Effect.succeed(false),
        }),
        layerRunExecutionServiceProvided,
        layerRuntime,
        layerServerConfig,
        layerServerSettings,
      ),
    ),
  );
  const layerProviderTurnControlServiceProvided = ProviderTurnControlService.layer.pipe(
    Layer.provide(
      Layer.mergeAll(layerEventSinkProvided, layerStores, layerProviderSessionManagerProvided),
    ),
  );
  const layerRuntimeRequestServiceProvided = RuntimeRequestService.layer.pipe(
    Layer.provide(Layer.merge(layerStores, layerProviderSessionManagerProvided)),
  );
  const layerCheckpointRollbackServiceProvided = CheckpointRollbackService.layer.pipe(
    Layer.provide(
      Layer.mergeAll(
        layerCheckpointServiceProvided,
        layerEventSinkProvided,
        IdAllocator.layer,
        layerStores,
        layerProviderSessionManagerProvided,
        ThreadCommandExecutor.layer,
        layerRuntime,
        layerServerConfig,
        layerServerSettings,
      ),
    ),
  );
  const layerCheckpointCaptureServiceProvided = CheckpointCaptureService.layer.pipe(
    Layer.provide(
      Layer.mergeAll(
        layerCheckpointServiceProvided,
        layerEventSinkProvided,
        IdAllocator.layer,
        layerStores,
      ),
    ),
  );
  const layerRunFinalizationServiceProvided = RunFinalizationService.layer.pipe(
    Layer.provide(Layer.merge(layerCheckpointCaptureServiceProvided, layerStores)),
  );
  const layerThreadTitleRegenerationTest = Layer.succeed(
    ThreadTitleRegenerationService.ThreadTitleRegenerationService,
    ThreadTitleRegenerationService.ThreadTitleRegenerationService.of({
      execute: Effect.fn("ThreadTitleRegenerationService.execute")(function () {
        return Effect.void;
      }),
    }),
  );
  const layerOrchestratorProvided = Orchestrator.layer.pipe(
    Layer.provide(
      Layer.mergeAll(
        layerCheckpointServiceProvided,
        CommandPolicy.layer,
        layerContextHandoffServiceProvided,
        layerPersistence,
        layerProvidedRegistry,
        layerContinuationRequests,
        layerRuntime,
        layerProviderSessionManagerProvided,
        layerProviderSwitchServiceProvided,
        layerRunExecutionServiceProvided,
        layerServerSettings,
        ThreadForkService.layer,
      ),
    ),
  );
  const layerThreadManagementMock = Layer.unwrap(
    Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      return Layer.mock(ThreadManagementService.ThreadManagementService)({
        dispatch: orchestrator.dispatch,
        getThreadRecords: orchestrator.getThreadRecords,
        getThreadProjection: orchestrator.getThreadProjection,
        recoverDelegatedTask: orchestrator.recoverDelegatedTask,
        cancelDelegatedTask: orchestrator.cancelDelegatedTask,
        delegatedTaskResultPending: orchestrator.delegatedTaskResultPending,
        streamStoredEventsFrom: orchestrator.streamStoredEventsFrom,
      });
    }),
  ).pipe(Layer.provide(layerOrchestratorProvided));
  const layerThreadManagementProvided = options.useThreadManagementService
    ? ThreadManagementService.layer.pipe(
        Layer.provide(
          Layer.mergeAll(
            layerOrchestratorProvided,
            layerProviderSessionManagerProvided,
            layerServerSettings,
            layerCommandReceiptStoreProvided,
          ),
        ),
      )
    : layerThreadManagementMock;
  const layerContinuationWorkerProvided =
    options.runContinuationWorker === true
      ? ProviderContinuationService.layer.pipe(
          Layer.provide(
            Layer.mergeAll(
              layerContinuationRequests,
              layerThreadManagementProvided,
              IdAllocator.layer,
            ),
          ),
        )
      : Layer.empty;
  const layerEffectExecutorProvided = EffectWorker.layerExecutor.pipe(
    Layer.provide(
      Layer.mergeAll(
        layerRunFinalizationServiceProvided,
        layerCheckpointRollbackServiceProvided,
        layerProviderSessionManagerProvided,
        layerProviderTurnControlServiceProvided,
        layerProviderTurnStartServiceProvided,
        layerRuntimeRequestServiceProvided,
        layerThreadTitleRegenerationTest,
        layerServerSettings,
        layerThreadManagementProvided,
        layerStores,
      ),
    ),
  );
  const layerEffectWorkerProvided = EffectWorker.layer.pipe(
    Layer.provide(Layer.merge(layerStores, layerEffectExecutorProvided)),
  );
  const layerReplayRuntime = Layer.mergeAll(
    layerEffectOutboxProvided,
    layerOrchestratorProvided,
    layerProviderSessionManagerProvided,
    layerEffectWorkerProvided,
    layerEventSinkProvided,
    layerContinuationWorkerProvided,
    layerCommandOutputHubProvided,
    ThreadCommandExecutor.layer,
  ).pipe(
    Layer.provide(ProviderTurnStartServiceTestkit.layer),
    Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
  );

  if (options.runEffectWorker === false) {
    return layerReplayRuntime;
  }
  // Build recovery before runtime so it commits before the effect worker claims work.
  const layerStartupRecovery: Layer.Layer<
    never,
    MigrationError | PlatformError.PlatformError | SqlError
  > =
    options.recoverOnStartup === true
      ? Layer.effectDiscard(
          ProviderRuntimeRecoveryService.ProviderRuntimeRecoveryService.use(
            (recovery) => recovery.recover,
          ).pipe(Effect.orDie),
        ).pipe(
          Layer.provide(ProviderRuntimeRecoveryService.layer),
          Layer.provide(
            Layer.mergeAll(
              layerStores,
              layerEventSinkProvided,
              IdAllocator.layer,
              layerServerSettings,
            ),
          ),
        )
      : Layer.empty;
  return Layer.effect(
    Orchestrator.OrchestratorV2,
    Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      yield* orchestrator.recoverDelegatedTasks;
      yield* EffectWorker.runDaemon.pipe(Effect.forkScoped);
      return orchestrator;
    }),
  ).pipe(Layer.provideMerge(layerReplayRuntime), Layer.provide(layerStartupRecovery));
}

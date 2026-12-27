// Isolated End-to-End regression test for Nabla Connect against the real Chat Engine server
// (NablaRemoteAccess Mode 3 gate + EnvironmentAuth + OrchestrationHttp + production Ws.layer
//  + Orchestrator + TerminalManager + SessionStore revocation) in a single continuous remote-client scenario.
// @effect-diagnostics nodeBuiltinImport:off
import * as NodeCrypto from "node:crypto";
import * as NodeHttp from "node:http";
import * as EffectNodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as NodeServices from "@effect/platform-node/NodeServices";
import * as NodeSocket from "@effect/platform-node/NodeSocket";
import { WebSocket as NodeWebSocket } from "@effect/platform-node/NodeWS";
import { expect, it } from "@effect/vitest";
import {
  AuthAccessTokenType,
  AuthEnvironmentBootstrapTokenType,
  AuthTokenExchangeGrantType,
  CommandId,
  DEFAULT_TERMINAL_ID,
  EnvironmentHttpApi,
  EventId,
  MessageId,
  ORCHESTRATION_PROTOCOL_HEADER,
  ORCHESTRATION_PROTOCOL_QUERY_PARAM,
  ORCHESTRATION_PROTOCOL_VERSION,
  ORCHESTRATION_PROTOCOL_VERSION_TEXT,
  ORCHESTRATION_V2_WS_METHODS,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  ProviderTurnId,
  RuntimeRequestId,
  ThreadId,
  TurnItemId,
  WS_METHODS,
  WsRpcGroup,
  type ModelSelection,
  type OrchestrationV2ShellStreamItem,
  type OrchestrationV2ThreadStreamItem,
  type TerminalAttachStreamEvent,
} from "@nabla-engine/contracts";
import * as AcpRegistryRuntimeCoordinator from "@nabla-engine/provider-acp-registry/server/AcpRegistryRuntimeCoordinator";
import * as AcpRegistrySupport from "@nabla-engine/provider-acp-registry/server/AcpRegistrySupport";
import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as ProviderLatestVersions from "@nabla-engine/provider-core/server/ProviderLatestVersions";
import type { ProviderInstance } from "@nabla-engine/provider-core/server/driver";
import * as SecretResolver from "@nabla-engine/secret-provider-core/server/SecretResolver";
import type * as PtyAdapter from "@nabla-engine/shared/PtyAdapter";
import { X_NABLA_CONNECT_TUNNEL_HEADER } from "@nabla-engine/shared/nablaRemoteAccess";
import * as RelayClient from "@nabla-engine/shared/relayClient";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as PubSub from "effect/PubSub";
import * as Queue from "effect/Queue";
import * as Redacted from "effect/Redacted";
import * as Schedule from "effect/Schedule";
import * as Stream from "effect/Stream";
import { HttpRouter, HttpServer } from "effect/http";
import * as FetchHttpClient from "effect/http/FetchHttpClient";
import * as HttpApi from "effect/http-api/HttpApi";
import * as HttpApiBuilder from "effect/http-api/HttpApiBuilder";
import { RpcClient, RpcSerialization } from "effect/rpc";
import * as Socket from "effect/socket/Socket";
import { describe } from "vite-plus/test";

import * as AssetSigner from "../assets/AssetSigner.ts";
import * as EnvironmentAuth from "../auth/EnvironmentAuth.ts";
import * as AuthHttp from "../auth/http.ts";
import * as McpOAuth from "../auth/McpOAuth.ts";
import * as McpOAuthHttp from "../auth/mcpOAuthHttp.ts";
import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as BackgroundPolicy from "../background/BackgroundPolicy.ts";
import * as CheckpointDiffQuery from "../checkpointing/CheckpointDiffQuery.ts";
import * as CheckpointStore from "../checkpointing/CheckpointStore.ts";
import * as CloudLink from "../cloud/CloudLink.ts";
import * as EnvironmentKeys from "../cloud/environmentKeys.ts";
import * as ServerSelfUpdate from "../cloud/selfUpdate.ts";
import * as ServerConfig from "../config.ts";
import * as DeviceService from "../device/DeviceService.ts";
import * as ProcessDiagnostics from "../diagnostics/ProcessDiagnostics.ts";
import * as ProcessResourceMonitor from "../diagnostics/ProcessResourceMonitor.ts";
import * as TraceDiagnostics from "../diagnostics/TraceDiagnostics.ts";
import * as DirectEndpoints from "../environment/DirectEndpoints.ts";
import * as RemoteOpenTargets from "../environment/RemoteOpenTargets.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as EnvironmentTheme from "../environmentTheme.ts";
import * as GitWorkflow from "../git/GitWorkflowService.ts";
import * as GuestShareService from "../guest/GuestShareService.ts";
import * as ServerHttp from "../http.ts";
import * as Keybindings from "../keybindings.ts";
import * as McpSessionRegistryTestkit from "../mcp/McpSessionRegistry.testkit.ts";
import * as McpAppRequests from "../mcpApps/McpAppRequests.ts";
import { CodexProviderCapabilitiesV2 } from "../orchestration-v2/Adapters/CodexAdapterV2.ts";
import * as CommandOutputHub from "../orchestration-v2/CommandOutputHub.ts";
import * as EffectWorker from "../orchestration-v2/EffectWorker.ts";
import * as OrchestrationHttp from "../orchestration-v2/http.ts";
import * as NativeChildWorkQuery from "../orchestration-v2/NativeChildWorkQuery.ts";
import * as Orchestrator from "../orchestration-v2/Orchestrator.ts";
import * as ProjectStore from "../orchestration-v2/ProjectStore.ts";
import * as PullRequestSyncReactor from "../orchestration-v2/PullRequestSyncReactor.ts";
import * as RuntimeLayer from "../orchestration-v2/runtimeLayer.ts";
import * as ThreadLaunchService from "../orchestration-v2/ThreadLaunchService.ts";
import * as ThreadSearch from "../orchestration-v2/ThreadSearch.ts";
import * as PeerLinkRequests from "../peer/PeerLinkRequests.ts";
import * as PeerLinks from "../peer/PeerLinks.ts";
import * as DatabaseStorage from "../persistence/DatabaseStorage.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ManagedPolicy from "../policy/ManagedPolicy.ts";
import * as PortScanner from "../preview/PortScanner.ts";
import * as PreviewManager from "../preview/Manager.ts";
import * as ServerBrowser from "../preview/ServerBrowser.ts";
import * as ExternalLauncher from "../process/externalLauncher.ts";
import * as ProcessRunner from "../processRunner.ts";
import * as AgentSessionImporter from "../project/AgentSessionImporter.ts";
import * as AgentSessionScanner from "../project/AgentSessionScanner.ts";
import * as ManagedProjectFolders from "../project/ManagedProjectFolders.ts";
import * as ProjectCloneTracker from "../project/ProjectCloneTracker.ts";
import * as ProjectEnrichmentService from "../project/ProjectEnrichmentService.ts";
import * as ProjectFaviconResolver from "../project/ProjectFaviconResolver.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as ProjectSetupScriptRunner from "../project/ProjectSetupScriptRunner.ts";
import * as RepositoryIdentityResolver from "../project/RepositoryIdentityResolver.ts";
import * as ScratchThreadPromotion from "../project/ScratchThreadPromotion.ts";
import * as WorktreeSetupTracker from "../project/WorktreeSetupTracker.ts";
import * as AntigravityInstallation from "../provider/AntigravityInstallation.ts";
import * as CodexInstallation from "../provider/CodexInstallation.ts";
import * as DocumentText from "../provider/DocumentText.ts";
import * as ModelManifest from "../provider/ModelManifest.ts";
import * as ProviderAuthService from "../provider/ProviderAuthService.ts";
import * as ProviderInstallation from "../provider/providerInstallation.ts";
import * as ProviderInstallationGate from "../provider/ProviderInstallationGate.ts";
import * as ProviderInstanceRegistry from "../provider/ProviderInstanceRegistry.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as PullRequestReviewGuideService from "../pullRequest/PullRequestReviewGuideService.ts";
import * as PullRequestService from "../pullRequest/PullRequestService.ts";
import * as ComputerUse from "./computer/ComputerUse.ts";
import * as HostResources from "../resourceTelemetry/HostResources.ts";
import * as ResourceTelemetry from "../resourceTelemetry/ResourceTelemetry.ts";
import * as ReviewService from "../review/ReviewService.ts";
import * as ScheduledTasks from "../scheduledTasks/ScheduledTaskService.ts";
import * as SecretCheck from "../secrets/SecretCheck.ts";
import * as SecretRequests from "../secrets/SecretRequests.ts";
import * as ServerLifecycleEvents from "../serverLifecycleEvents.ts";
import * as ServerRuntimeStartup from "../serverRuntimeStartup.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as SourceControlDiscovery from "../sourceControl/SourceControlDiscovery.ts";
import * as SourceControlProviderRegistry from "../sourceControl/SourceControlProviderRegistry.ts";
import * as SourceControlRepositoryService from "../sourceControl/SourceControlRepositoryService.ts";
import * as SourceControlSignIn from "../sourceControl/SourceControlSignIn.ts";
import * as StorageCleanup from "../storageCleanup.ts";
import * as AnalyticsService from "../telemetry/AnalyticsService.ts";
import * as TerminalManager from "../terminal/Manager.ts";
import * as TextGenerators from "../textGeneration/TextGenerators.ts";
import * as TriageService from "../triage/TriageService.ts";
import * as UsageLimitSources from "../usage/UsageLimitSources.ts";
import * as UsageService from "../usage/UsageService.ts";
import * as VcsDriverRegistry from "../vcs/VcsDriverRegistry.ts";
import * as VcsProcess from "../vcs/VcsProcess.ts";
import * as VcsProvisioningService from "../vcs/VcsProvisioningService.ts";
import * as VcsStatusBroadcaster from "../vcs/VcsStatusBroadcaster.ts";
import * as WorkspaceEntries from "../workspace/WorkspaceEntries.ts";
import * as WorkspaceFileSystem from "../workspace/WorkspaceFileSystem.ts";
import * as WorkspacePaths from "../workspace/WorkspacePaths.ts";
import * as Ws from "../ws.ts";
import * as EmbedTicket from "./EmbedTicket.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaRemoteAccess from "./NablaRemoteAccess.ts";
import * as NablaHttp from "./http.ts";

const EMBED_SECRET = `synthetic-nabla-e2e-embed-fixture-${"a".repeat(24)}`;
const TUNNEL_SECRET = `synthetic-nabla-e2e-tunnel-fixture-${"b".repeat(24)}`;

const DRIVER = ProviderDriverKind.make("codex");
const INSTANCE_ID = ProviderInstanceId.make("codex");
const MODEL_SELECTION: ModelSelection = { instanceId: INSTANCE_ID, model: "gpt-5.4" };

class ConnectRemoteE2eHttpApi extends HttpApi.make("environment")
  .add(EnvironmentHttpApi.groups.metadata)
  .add(EnvironmentHttpApi.groups.auth)
  .add(EnvironmentHttpApi.groups.mcpOAuth)
  .add(EnvironmentHttpApi.groups.orchestration) {}

interface HttpAnswer {
  readonly status: number;
  readonly headers: NodeHttp.IncomingHttpHeaders;
  readonly body: string;
}

const sendHttp = (
  port: number,
  options: {
    readonly method?: string;
    readonly path: string;
    readonly headers?: Record<string, string>;
    readonly body?: string;
  },
) =>
  Effect.promise(
    () =>
      new Promise<HttpAnswer>((resolve, reject) => {
        const req = NodeHttp.request(
          {
            host: "127.0.0.1",
            port,
            method: options.method ?? "GET",
            path: options.path,
            agent: false,
            headers: options.headers,
          },
          (res) => {
            const chunks: Buffer[] = [];
            res.on("data", (chunk) => chunks.push(Buffer.from(chunk)));
            res.on("end", () =>
              resolve({
                status: res.statusCode ?? 0,
                headers: res.headers,
                body: Buffer.concat(chunks).toString("utf8"),
              }),
            );
            res.on("error", reject);
          },
        );
        req.on("error", reject);
        if (options.body !== undefined) req.write(options.body);
        req.end();
      }),
  );

class InteractiveFakePtyProcess implements PtyAdapter.PtyProcess {
  readonly pid: number;
  readonly writes: Array<string> = [];
  private readonly dataListeners = new Set<(data: string) => void>();
  private readonly exitListeners = new Set<(event: PtyAdapter.PtyExitEvent) => void>();

  constructor(pid: number) {
    this.pid = pid;
  }

  write(data: string | Buffer): void {
    const text = typeof data === "string" ? data : data.toString("utf8");
    this.writes.push(text);
    const trimmed = text.trim();
    if (trimmed.startsWith("echo ")) {
      this.emitData(`${trimmed.slice(5)}\r\n`);
    } else if (trimmed.length > 0) {
      this.emitData(`ran:${trimmed}\r\n`);
    }
  }

  resize(): void {}

  kill(): void {
    for (const listener of this.exitListeners) {
      listener({ exitCode: 0, signal: null });
    }
  }

  onData(callback: (data: string) => void): () => void {
    this.dataListeners.add(callback);
    return () => {
      this.dataListeners.delete(callback);
    };
  }

  onExit(callback: (event: PtyAdapter.PtyExitEvent) => void): () => void {
    this.exitListeners.add(callback);
    return () => {
      this.exitListeners.delete(callback);
    };
  }

  emitData(data: string): void {
    for (const listener of this.dataListeners) {
      listener(data);
    }
  }
}

type PtyAdapterService = PtyAdapter.PtyAdapter["Service"];

class InteractiveFakePtyAdapter implements PtyAdapterService {
  readonly processes: Array<InteractiveFakePtyProcess> = [];
  private nextPid = 7100;

  spawn(): Effect.Effect<PtyAdapter.PtyProcess, PtyAdapter.PtySpawnError> {
    const proc = new InteractiveFakePtyProcess(this.nextPid++);
    this.processes.push(proc);
    return Effect.succeed(proc);
  }
}

const makeStreamCollector = <A>() =>
  Effect.gen(function* () {
    const queue = yield* Queue.unbounded<A>();
    const seen: Array<A> = [];
    return {
      offer: (item: A) => Queue.offer(queue, item),
      waitFor: (
        predicate: (item: A) => boolean,
        label: string,
        timeout = Duration.seconds(10),
      ): Effect.Effect<A> =>
        Effect.gen(function* () {
          const existing = seen.find(predicate);
          if (existing !== undefined) {
            return existing;
          }
          while (true) {
            const next = yield* Queue.take(queue).pipe(Effect.timeoutOption(timeout));
            if (next._tag === "None") {
              return yield* Effect.die(`Timed out waiting for ${label}`);
            }
            seen.push(next.value);
            if (predicate(next.value)) {
              return next.value;
            }
          }
        }),
    };
  });

describe("Nabla Connect remote client E2E (real Chat Engine)", () => {
  it.live(
    "verifies (a) existing threads, (b) remote turn streaming, (c) live PTY re-attach & I/O, (d) remote tool approval resume, and (e) immediate revocation blocking",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          const nodeCtx = yield* Layer.build(
            Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer),
          );
          const fs = Context.get(nodeCtx, FileSystem.FileSystem);
          const pathApi = Context.get(nodeCtx, Path.Path);
          const tempRoot = yield* fs
            .makeTempDirectoryScoped({
              prefix: "nabla-connect-remote-e2e-",
            })
            .pipe(Effect.provide(nodeCtx));
          const workspaceDir = pathApi.join(tempRoot, "workspace");
          const terminalLogsDir = pathApi.join(tempRoot, "terminal-logs");
          const tunnelSecretFile = pathApi.join(tempRoot, "connect-tunnel-secret");
          yield* fs.makeDirectory(workspaceDir, { recursive: true }).pipe(Effect.provide(nodeCtx));
          yield* fs
            .makeDirectory(terminalLogsDir, { recursive: true })
            .pipe(Effect.provide(nodeCtx));
          yield* fs.writeFileString(tunnelSecretFile, TUNNEL_SECRET).pipe(Effect.provide(nodeCtx));

          // Deterministic in-process provider adapter: streams initial assistant text, pauses on
          // a real pending tool approval request, and resumes + completes only after remote approval.
          const approvalResolved = yield* Deferred.make<{
            readonly requestId: RuntimeRequestId;
            readonly decision: string;
          }>();
          let providerTurnResumed = false;
          let providerTurnCompleted = false;

          const mockAdapter: ProviderAdapter.ProviderAdapterV2["Service"] = {
            instanceId: INSTANCE_ID,
            driver: DRIVER,
            getCapabilities: () => Effect.succeed(CodexProviderCapabilitiesV2),
            planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
            openSession: (openInput) =>
              Effect.gen(function* () {
                const events = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
                const now = yield* DateTime.now;
                let activeTurn: {
                  readonly threadId: ThreadId;
                  readonly runId: ProviderAdapter.ProviderAdapterV2TurnInput["runId"];
                  readonly rootNodeId: ProviderAdapter.ProviderAdapterV2TurnInput["rootNodeId"];
                  readonly providerThreadId: ProviderThreadId;
                  readonly providerTurnId: ProviderTurnId;
                  readonly attemptId: ProviderAdapter.ProviderAdapterV2TurnInput["attemptId"];
                  readonly ordinal: number;
                } | null = null;
                let pendingRequestId: RuntimeRequestId | null = null;

                return {
                  instanceId: INSTANCE_ID,
                  driver: DRIVER,
                  providerSessionId: openInput.providerSessionId,
                  providerSession: {
                    id: openInput.providerSessionId,
                    driver: DRIVER,
                    providerInstanceId: INSTANCE_ID,
                    status: "ready",
                    cwd: workspaceDir,
                    model: MODEL_SELECTION.model,
                    capabilities: CodexProviderCapabilitiesV2,
                    createdAt: now,
                    updatedAt: now,
                    lastError: null,
                  },
                  events: Stream.fromQueue(events),
                  ensureThread: ({ threadId }) =>
                    Effect.succeed({
                      id: ProviderThreadId.make(`provider-thread:${threadId}`),
                      driver: DRIVER,
                      providerInstanceId: INSTANCE_ID,
                      providerSessionId: openInput.providerSessionId,
                      appThreadId: threadId,
                      ownerNodeId: null,
                      nativeThreadRef: {
                        driver: DRIVER,
                        nativeId: `native:${threadId}`,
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
                      const turnNow = yield* DateTime.now;
                      const providerTurnId = ProviderTurnId.make(`provider-turn:${turn.attemptId}`);
                      const requestId = RuntimeRequestId.make("req-remote-tool-approval-1");
                      activeTurn = {
                        threadId: turn.threadId,
                        runId: turn.runId,
                        rootNodeId: turn.rootNodeId,
                        providerThreadId: turn.providerThread.id,
                        providerTurnId,
                        attemptId: turn.attemptId,
                        ordinal: turn.providerTurnOrdinal,
                      };
                      pendingRequestId = requestId;

                      yield* Queue.offer(events, {
                        type: "provider_turn.updated",
                        driver: DRIVER,
                        providerTurn: {
                          id: providerTurnId,
                          providerThreadId: turn.providerThread.id,
                          nodeId: turn.rootNodeId,
                          runAttemptId: turn.attemptId,
                          nativeTurnRef: {
                            driver: DRIVER,
                            nativeId: `native-turn:${turn.attemptId}`,
                            strength: "strong",
                          },
                          ordinal: turn.providerTurnOrdinal,
                          status: "running",
                          startedAt: turnNow,
                          completedAt: null,
                        },
                      });

                      // (b) Emit initial streaming assistant delta
                      yield* Queue.offer(events, {
                        type: "turn_item.updated",
                        driver: DRIVER,
                        turnItem: {
                          id: TurnItemId.make("item-assistant-stream-1"),
                          type: "assistant_message",
                          threadId: turn.threadId,
                          runId: turn.runId,
                          nodeId: turn.rootNodeId,
                          providerThreadId: turn.providerThread.id,
                          providerTurnId,
                          nativeItemRef: {
                            driver: DRIVER,
                            nativeId: "native-msg-1",
                            strength: "strong",
                          },
                          parentItemId: null,
                          ordinal: 1,
                          status: "running",
                          title: null,
                          startedAt: turnNow,
                          completedAt: null,
                          updatedAt: turnNow,
                          messageId: MessageId.make("msg-assistant-stream-1"),
                          text: "Streaming chunk 1: preparing tool execution...\n\n",
                          streaming: true,
                        },
                      });

                      // (d) Emit pending tool approval request and wait for remote response
                      yield* Queue.offer(events, {
                        type: "runtime_request.updated",
                        driver: DRIVER,
                        threadId: turn.threadId,
                        runtimeRequest: {
                          id: requestId,
                          nodeId: turn.rootNodeId,
                          providerTurnId,
                          nativeRequestRef: {
                            driver: DRIVER,
                            nativeId: "native-req-1",
                            strength: "strong",
                          },
                          kind: "command",
                          status: "pending",
                          responseCapability: {
                            type: "live",
                            providerSessionId: openInput.providerSessionId,
                          },
                          createdAt: turnNow,
                          resolvedAt: null,
                        },
                      });
                    }),
                  steerTurn: () => Effect.void,
                  interruptTurn: () => Effect.void,
                  respondToRuntimeRequest: (response) =>
                    Effect.gen(function* () {
                      const resolvedNow = yield* DateTime.now;
                      if (
                        activeTurn === null ||
                        pendingRequestId === null ||
                        response.requestId !== pendingRequestId
                      ) {
                        return;
                      }
                      const decision = response.decision ?? "accept";
                      providerTurnResumed = true;
                      yield* Deferred.succeed(approvalResolved, {
                        requestId: response.requestId,
                        decision,
                      });

                      yield* Queue.offer(events, {
                        type: "runtime_request.updated",
                        driver: DRIVER,
                        threadId: activeTurn.threadId,
                        runtimeRequest: {
                          id: response.requestId,
                          nodeId: activeTurn.rootNodeId,
                          providerTurnId: activeTurn.providerTurnId,
                          nativeRequestRef: {
                            driver: DRIVER,
                            nativeId: "native-req-1",
                            strength: "strong",
                          },
                          kind: "command",
                          status: "resolved",
                          responseCapability: {
                            type: "live",
                            providerSessionId: openInput.providerSessionId,
                          },
                          createdAt: resolvedNow,
                          resolvedAt: resolvedNow,
                          decision,
                        },
                      });

                      yield* Queue.offer(events, {
                        type: "turn_item.updated",
                        driver: DRIVER,
                        turnItem: {
                          id: TurnItemId.make("item-assistant-stream-1"),
                          type: "assistant_message",
                          threadId: activeTurn.threadId,
                          runId: activeTurn.runId,
                          nodeId: activeTurn.rootNodeId,
                          providerThreadId: activeTurn.providerThreadId,
                          providerTurnId: activeTurn.providerTurnId,
                          nativeItemRef: {
                            driver: DRIVER,
                            nativeId: "native-msg-1",
                            strength: "strong",
                          },
                          parentItemId: null,
                          ordinal: 1,
                          status: "completed",
                          title: null,
                          startedAt: resolvedNow,
                          completedAt: resolvedNow,
                          updatedAt: resolvedNow,
                          messageId: MessageId.make("msg-assistant-stream-1"),
                          text: "Streaming chunk 1: preparing tool execution... Resumed after approval: completed.",
                          streaming: false,
                        },
                      });

                      providerTurnCompleted = true;
                      yield* Queue.offer(events, {
                        type: "provider_turn.updated",
                        driver: DRIVER,
                        providerTurn: {
                          id: activeTurn.providerTurnId,
                          providerThreadId: activeTurn.providerThreadId,
                          nodeId: activeTurn.rootNodeId,
                          runAttemptId: activeTurn.attemptId,
                          nativeTurnRef: {
                            driver: DRIVER,
                            nativeId: `native-turn:${activeTurn.attemptId}`,
                            strength: "strong",
                          },
                          ordinal: activeTurn.ordinal,
                          status: "completed",
                          startedAt: resolvedNow,
                          completedAt: resolvedNow,
                        },
                      });
                      yield* Queue.offer(events, {
                        type: "turn.terminal",
                        driver: DRIVER,
                        providerThreadId: activeTurn.providerThreadId,
                        providerTurnId: activeTurn.providerTurnId,
                        runOrdinal: activeTurn.ordinal,
                        status: "completed",
                        failure: null,
                        threadDisposition: "reusable",
                      });
                    }),
                  readThreadSnapshot: () => Effect.die("unused"),
                  rollbackThread: () => Effect.die("unused"),
                  forkThread: () => Effect.die("unused"),
                };
              }),
          };

          const providerInstance = {
            instanceId: INSTANCE_ID,
            driverKind: DRIVER,
            continuationIdentity: { driverKind: DRIVER, continuationKey: "codex:e2e" },
            displayName: "Codex E2E",
            enabled: true,
            snapshot: {
              getSnapshot: Effect.succeed({}),
            } as unknown as ProviderInstance["snapshot"],
            orchestrationAdapter: mockAdapter,
            textGeneration: {} as ProviderInstance["textGeneration"],
          } satisfies ProviderInstance;

          const layerProviderInstances = Layer.succeed(
            ProviderInstanceRegistry.ProviderInstanceRegistry,
            {
              getInstance: (id) =>
                Effect.succeed(id === INSTANCE_ID ? providerInstance : undefined),
              listInstances: Effect.succeed([providerInstance]),
              listUnavailable: Effect.succeed([]),
              streamChanges: Stream.empty,
              subscribeChanges: Effect.never,
            },
          );

          const layerServerConfig = ServerConfig.layerTest(workspaceDir, {
            prefix: "nabla-connect-e2e-cfg-",
          });
          const layerSqlite = SqlitePersistence.layerMemory;
          const layerServerSettings = ServerSettings.layerTest({
            linkedEnvironmentsEnabled: true,
          });
          const layerPlatform = Layer.mergeAll(
            NodeServices.layer,
            EffectNodeCrypto.layer,
            Layer.mock(SourceControlProviderRegistry.SourceControlProviderRegistry)({
              resolveLink: () => Effect.die("unused"),
            }),
          );
          const layerVcs = VcsDriverRegistry.layer.pipe(
            Layer.provide(VcsProcess.layer),
            Layer.provide(layerServerConfig),
            Layer.provide(layerPlatform),
          );
          const layerCheckpointStore = CheckpointStore.layer.pipe(Layer.provide(layerVcs));
          const layerGitWorkflow = Layer.mock(GitWorkflow.GitWorkflowService)({
            pruneWorktrees: () => Effect.void,
            createWorktree: () => Effect.succeed({} as never),
          });
          const layerProjectService = Layer.mock(ProjectService.ProjectService)({
            getById: () => Effect.succeedNone,
          });
          const enrichmentPubSub = yield* PubSub.unbounded<never>();
          const layerProjectEnrichment = Layer.mock(
            ProjectEnrichmentService.ProjectEnrichmentService,
          )({
            getAvailable: () => Effect.succeed({ repositoryIdentity: null } as never),
            subscribeChanges: PubSub.subscribe(enrichmentPubSub),
          });

          const ptyAdapter = new InteractiveFakePtyAdapter();
          const terminalManager = yield* TerminalManager.makeWithOptions({
            logsDir: terminalLogsDir,
            historyLineLimit: 50,
            ptyAdapter,
            foregroundProcessGroup: (pid) => Effect.succeed(pid),
            processKillGraceMs: 1,
          }).pipe(
            Effect.provide(
              Layer.mergeAll(
                NodeServices.layer,
                EffectNodeCrypto.layer,
                Layer.mock(ProcessRunner.ProcessRunner)({}),
              ),
            ),
          );

          const layerEmbedTicket = Layer.succeed(
            EmbedTicket.EmbedTicket,
            EmbedTicket.EmbedTicket.of({
              verifySecret: (secret) =>
                secret !== undefined && Redacted.value(secret) === EMBED_SECRET
                  ? Effect.void
                  : Effect.fail(
                      new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }),
                    ),
              issue: () => Effect.die("unused"),
            }),
          );
          const layerNablaConfig = Layer.succeed(
            NablaConfig.NablaConfig,
            NablaConfig.NablaConfig.of({
              configured: false,
              controlPlaneUrl: undefined,
              connectionId: "chat-engine",
              connectionKeyFile: undefined,
              agentPollInterval: Duration.seconds(10),
              embedSecretFile: undefined,
              frameAncestors: [],
              engineInstance: undefined,
              connectDirectMode: "off",
              connectTunnelSecretFile: tunnelSecretFile,
            }),
          );
          const layerDirectEndpoints = Layer.succeed(
            DirectEndpoints.DirectEndpoints,
            DirectEndpoints.DirectEndpoints.of({
              resolveAvailable: () => Effect.succeed([]),
              resolve: () => Effect.succeed([]),
            }),
          );
          const layerPeerLinksStub = Layer.succeed(
            PeerLinks.PeerLinks,
            PeerLinks.PeerLinks.of({
              enabled: Effect.succeed(true),
              list: Effect.succeed([]),
              get: () => Effect.succeedNone,
              link: () => Effect.die("unused"),
              unlink: () => Effect.succeed(false),
              resolve: () => Effect.die("unused"),
              recordOutcome: () => Effect.void,
            }),
          );

          const appServicesLayer = Layer.mergeAll(
            EnvironmentAuth.layer,
            EnvironmentKeys.layer,
            RuntimeLayer.layer,
            RuntimeLayer.layerEventInfrastructure,
            ProjectStore.layer,
            Layer.succeed(TerminalManager.TerminalManager, terminalManager),
            layerProjectEnrichment,
            layerEmbedTicket,
            layerNablaConfig,
            layerDirectEndpoints,
            layerPeerLinksStub,
          ).pipe(
            Layer.provideMerge(
              NablaRemoteAccess.layer.pipe(
                Layer.provide(layerNablaConfig),
                Layer.provide(layerServerConfig),
                Layer.provide(layerPlatform),
              ),
            ),
            Layer.provide(ManagedPolicy.layerTest()),
            Layer.provideMerge(layerServerSettings),
            Layer.provideMerge(layerSqlite),
            Layer.provideMerge(ServerEnvironment.layer),
            Layer.provideMerge(ServerSecretStore.layer),
            Layer.provideMerge(layerServerConfig),
            Layer.provide(McpSessionRegistryTestkit.layer),
            Layer.provide(McpProviderSessions.layer),
            Layer.provide(layerCheckpointStore),
            Layer.provideMerge(layerProviderInstances),
            Layer.provideMerge(layerGitWorkflow),
            Layer.provideMerge(layerProjectService),
            Layer.provideMerge(layerPlatform),
            Layer.fresh,
          );

          const appCtx = yield* Layer.build(appServicesLayer);

          // Start the real Orchestration EffectWorker daemon in scope
          yield* EffectWorker.runDaemon.pipe(Effect.provide(appCtx), Effect.forkScoped);

          const orchestrator = Context.get(appCtx, Orchestrator.OrchestratorV2);
          const projectStore = Context.get(appCtx, ProjectStore.ProjectStoreV2);

          // ── Pre-existing Host State BEFORE any remote client connects ──────────────
          const projectId = ProjectId.make("project-host-e2e");
          const threadId = ThreadId.make("thread-host-existing-e2e");
          const createdAt = DateTime.formatIso(yield* DateTime.now);
          yield* projectStore.apply({
            sequence: 0,
            eventId: EventId.make("seed:project-host-e2e"),
            aggregateKind: "project",
            aggregateId: projectId,
            occurredAt: createdAt,
            commandId: null,
            causationEventId: null,
            correlationId: null,
            metadata: {},
            type: "project.created",
            payload: {
              projectId,
              title: "Host E2E Project",
              workspaceRoot: workspaceDir,
              defaultModelSelection: MODEL_SELECTION,
              scripts: [],
              createdAt,
              updatedAt: createdAt,
            },
          });
          yield* orchestrator.dispatch({
            type: "thread.create",
            commandId: CommandId.make("cmd-seed-thread"),
            threadId,
            projectId,
            title: "Host Existing Thread",
            modelSelection: MODEL_SELECTION,
            runtimeMode: "approval-required",
            interactionMode: "default",
            branch: null,
            worktreePath: workspaceDir,
            createdBy: "user",
            creationSource: "web",
          });

          // Open a live PTY on the host thread and emit pre-existing output BEFORE remote attaches
          yield* terminalManager.open({
            threadId,
            terminalId: DEFAULT_TERMINAL_ID,
            cwd: workspaceDir,
            cols: 100,
            rows: 24,
          });
          expect(ptyAdapter.processes).toHaveLength(1);
          ptyAdapter.processes[0]!.emitData("host-pty-boot$ ready\r\n");

          // Unrelated sibling RPC services required to mount the real production `Ws.layer`.
          // Every Connect / Auth / Orchestration / Terminal service comes directly from `appCtx`.
          const layerUnusedWsSiblingServices = Layer.mergeAll(
            Keybindings.layer.pipe(Layer.provide(Layer.succeedContext(appCtx))),
            AssetSigner.layer.pipe(Layer.provide(Layer.succeedContext(appCtx))),
            ProviderInstallationGate.layer,
            FetchHttpClient.layer,
            VcsProcess.layer.pipe(Layer.provide(Layer.succeedContext(appCtx))),
            Layer.mock(ServerBrowser.ServerBrowser)({
              profileReporter: Effect.succeed(() => Effect.void),
            }),
            Layer.mock(AnalyticsService.AnalyticsService)({
              recordOwners: () => Effect.void,
              record: () => Effect.void,
            }),
            Layer.mock(ManagedProjectFolders.ManagedProjectFolders)({
              namedProjectsRoot: workspaceDir,
            }),
            Layer.mock(DocumentText.DocumentText)({}),
            Layer.mock(SecretCheck.SecretCheck)({}),
            Layer.mock(SecretResolver.SecretResolver)({}),
            Layer.mock(WorkspacePaths.WorkspacePaths)({}),
            Layer.mock(TraceDiagnostics.TraceDiagnostics)({}),
            Layer.mock(TriageService.TriageService)({}),
            Layer.mock(TextGenerators.TextGenerators)({}),
            Layer.mock(ProjectFaviconResolver.ProjectFaviconResolver)({}),
            Layer.mock(AcpRegistryRuntimeCoordinator.AcpRegistryRuntimeCoordinator)({}),
            Layer.mock(AcpRegistrySupport.AcpRegistryCatalog)({}),
            Layer.mock(AgentSessionImporter.AgentSessionImporter)({}),
            Layer.mock(AgentSessionScanner.AgentSessionScanner)({}),
            Layer.mock(AntigravityInstallation.AntigravityInstallation)({
              managedDirectory: workspaceDir,
            }),
            Layer.mock(BackgroundPolicy.BackgroundPolicy)({}),
            Layer.mock(CheckpointDiffQuery.CheckpointDiffQuery)({}),
            Layer.mock(NativeChildWorkQuery.NativeChildWorkQuery)({}),
            Layer.mock(CommandOutputHub.CommandOutputHub)({}),
            Layer.mock(CodexInstallation.CodexInstallation)({ managedDirectory: workspaceDir }),
            Layer.mock(DeviceService.DeviceService)({}),
            Layer.mock(EnvironmentTheme.EnvironmentThemeService)({}),
            Layer.mock(ComputerUse.ComputerUse)({}),
            Layer.mock(HostResources.HostResources)({}),
            Layer.mock(McpAppRequests.McpAppRequests)({}),
            Layer.mock(ModelManifest.ModelManifest)({}),
            Layer.mock(PeerLinkRequests.PeerLinkRequests)({}),
            Layer.mock(PortScanner.PortDiscovery)({ trackAgent: () => () => undefined }),
            Layer.mock(PreviewManager.PreviewManager)({}),
            Layer.mock(ProcessDiagnostics.ProcessDiagnostics)({}),
            Layer.mock(ProcessResourceMonitor.ProcessResourceMonitor)({}),
            Layer.mock(ProjectCloneTracker.ProjectCloneTracker)({}),
            Layer.mock(ProjectSetupScriptRunner.ProjectSetupScriptRunner)({}),
            Layer.mock(ProviderAuthService.ProviderAuthService)({}),
            Layer.mock(ProviderInstallation.ProviderInstallation)({}),
            Layer.mock(ProviderLatestVersions.ProviderLatestVersions)({}),
            Layer.mock(ProviderRegistry.ProviderRegistry)({}),
            Layer.mock(PullRequestReviewGuideService.PullRequestReviewGuideService)({}),
            Layer.mock(PullRequestService.PullRequestService)({}),
            Layer.mock(PullRequestSyncReactor.PullRequestSyncReactor)({}),
            Layer.mock(RelayClient.RelayClient)({}),
            Layer.mock(RemoteOpenTargets.RemoteOpenTargets)({}),
            Layer.mock(RepositoryIdentityResolver.RepositoryIdentityResolver)({}),
            Layer.mock(ResourceTelemetry.ResourceTelemetry)({}),
            Layer.mock(ReviewService.ReviewService)({}),
            Layer.mock(ScheduledTasks.ScheduledTaskService)({}),
            Layer.mock(SecretRequests.SecretRequests)({}),
            Layer.mock(GuestShareService.GuestShareService)({}),
            Layer.mock(ServerLifecycleEvents.ServerLifecycleEvents)({}),
            Layer.mock(ServerRuntimeStartup.ServerRuntimeStartup)({
              awaitCommandReady: Effect.void,
              markHttpListening: Effect.void,
              enqueueCommand: (effect) => effect,
            }),
            Layer.mock(ServerSelfUpdate.ServerSelfUpdate)({}),
            Layer.mock(ScratchThreadPromotion.ScratchThreadPromotion)({}),
            Layer.mock(SourceControlDiscovery.SourceControlDiscovery)({}),
            Layer.mock(SourceControlRepositoryService.SourceControlRepositoryService)({}),
            Layer.mock(SourceControlSignIn.SourceControlSignIn)({}),
            Layer.mock(StorageCleanup.StorageCleanup)({}),
            Layer.mock(DatabaseStorage.DatabaseStorage)({}),
            Layer.mock(ThreadLaunchService.ThreadLaunchService)({}),
            Layer.mock(ThreadSearch.ThreadSearch)({}),
            Layer.mock(UsageLimitSources.UsageLimitSources)({}),
            Layer.mock(UsageService.UsageService)({}),
            Layer.mock(VcsProvisioningService.VcsProvisioningService)({}),
            Layer.mock(VcsStatusBroadcaster.VcsStatusBroadcaster)({}),
            Layer.mock(WorkspaceEntries.WorkspaceEntries)({}),
            Layer.mock(WorkspaceFileSystem.WorkspaceFileSystem)({}),
            Layer.mock(WorktreeSetupTracker.WorktreeSetupTracker)({}),
            Layer.mock(ExternalLauncher.ExternalLauncher)({}),
          );

          const serverCtx = yield* Layer.build(
            Layer.fresh(
              NodeHttpServer.layer(NodeHttp.createServer, {
                host: "127.0.0.1",
                port: 0,
              }),
            ),
          );
          const server = Context.get(serverCtx, HttpServer.HttpServer);
          if (server.address._tag === "UnixPathAddress") {
            return yield* Effect.die("Expected a TCP address");
          }
          const port = server.address.port;

          // Mount the REAL production `Ws.layer` directly alongside Mode 3 gate, Auth/Orchestration
          // HTTP APIs, and Connect routes (zero test-authored `/ws` close/revocation code).
          const layerRoutes = Layer.mergeAll(
            HttpApiBuilder.layer(ConnectRemoteE2eHttpApi).pipe(
              Layer.provide(ServerHttp.layerServerEnvironmentHttpApi),
              Layer.provide(AuthHttp.layer),
              Layer.provide(OrchestrationHttp.layer),
              Layer.provide(
                McpOAuthHttp.layer.pipe(
                  Layer.provide(McpOAuth.layer),
                  Layer.provide(
                    Layer.mock(CloudLink.CloudLink)({
                      linkState: () =>
                        Effect.succeed({
                          linked: false,
                          cloudUserId: null,
                          relayUrl: null,
                          relayIssuer: null,
                          publishAgentActivity: false,
                        }),
                    }),
                  ),
                ),
              ),
              Layer.provide(AuthHttp.layerAuthenticatedAuth),
            ),
            Ws.layer,
            NablaHttp.layerConnectRoutes,
          ).pipe(
            Layer.provide(NablaRemoteAccess.layerGate),
            Layer.provide(Layer.succeedContext(appCtx)),
            Layer.provide(layerUnusedWsSiblingServices),
          );

          yield* HttpRouter.serve(layerRoutes, {
            disableListenLog: true,
            disableLogger: true,
          }).pipe(
            Layer.provide(Layer.succeedContext(serverCtx)),
            Layer.provide(Layer.succeedContext(appCtx)),
            Layer.provide(layerUnusedWsSiblingServices),
            Layer.fresh,
            Layer.build,
          );

          const embedHeaders = { "x-nabla-embed-secret": EMBED_SECRET };
          const tunnelHeaders = { [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET };

          // Confirm Mode 3 gate enforces tunnel secret and rejects cookies
          const badTunnel = yield* sendHttp(port, {
            path: "/api/auth/session",
            headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: "wrong-secret" },
          });
          expect(badTunnel.status).toBe(403);
          const cookieRefused = yield* sendHttp(port, {
            path: "/api/auth/session",
            headers: { ...tunnelHeaders, cookie: "session=forbidden" },
          });
          expect(cookieRefused.status).toBe(403);

          const issuer = `https://connect.example/v1/devices/dev_${"a".repeat(26)}/engine`;
          const relayHeaders = { ...tunnelHeaders, "x-nabla-connect-mcp-base": issuer };
          const metadata = yield* sendHttp(port, {
            path: "/.well-known/oauth-authorization-server",
            headers: relayHeaders,
          });
          expect(JSON.parse(metadata.body)).toMatchObject({
            issuer,
            token_endpoint: `${issuer}/oauth/mcp/token`,
            authorization_endpoint: `${issuer}/oauth/mcp/authorize`,
          });
          const resource = `${issuer}/mcp`;
          const protectedResource = yield* sendHttp(port, {
            path: "/.well-known/oauth-protected-resource/mcp",
            headers: relayHeaders,
          });
          expect(JSON.parse(protectedResource.body)).toMatchObject({
            resource,
            authorization_servers: [issuer],
          });
          const postMcp = (route: string, payload: unknown, source?: string) =>
            sendHttp(port, {
              method: "POST",
              path: `/oauth/mcp/${route}`,
              headers: {
                ...relayHeaders,
                "content-type": "application/json",
                ...(source ? { "x-nabla-connect-mcp-source": source } : {}),
              },
              body: JSON.stringify(payload),
            });
          const redirect = "grokbot://mcp/oauth/callback";
          const otherCallback = "https://external.example/return";
          const registered = yield* postMcp("register", {
            redirect_uris: [redirect, otherCallback],
          });
          const clientId = (JSON.parse(registered.body) as { client_id: string }).client_id;
          const verifier = NodeCrypto.randomBytes(32).toString("base64url");
          const authorization = {
            resource,
            response_type: "code",
            redirect_uri: redirect,
            client_id: clientId,
            code_challenge: NodeCrypto.createHash("sha256").update(verifier).digest("base64url"),
            code_challenge_method: "S256",
            state: "external",
          };
          const details = yield* postMcp("approval", authorization);
          expect(details.status).toBe(200);
          expect(JSON.parse(details.body)).not.toHaveProperty("csrfToken");
          const auth = Context.get(appCtx, EnvironmentAuth.EnvironmentAuth);
          const approvals = yield* auth.relayApprovals();
          const readId = (JSON.parse(details.body) as { relayRequestId: string }).relayRequestId;
          expect(yield* approvals.list).toMatchObject([
            { id: readId, redirectUri: redirect, clientName: "MCP client", issuer },
          ]);
          expect(yield* approvals.issue(readId, "approval-required")).toBeUndefined();
          const elevated = yield* postMcp("approval", {
            ...authorization,
            scope: "orchestration:operate",
          });
          const elevatedId = (JSON.parse(elevated.body) as { relayRequestId: string })
            .relayRequestId;
          const supervised = (yield* approvals.issue(elevatedId, "approval-required"))!;
          const decide = (access: string, code: string, scope?: string) =>
            postMcp("decision", {
              authorization: { ...authorization, scope },
              decision: { _tag: "pairing-code", access, code },
            });
          expect((yield* decide("approval-required", supervised.credential)).status).toBe(400);
          expect(
            (yield* decide("approval-required", supervised.credential, "orchestration:operate"))
              .status,
          ).toBe(200);
          const generic = yield* auth.issuePairingCredential({ access: "read-only" });
          expect((yield* decide("read-only", generic.credential)).status).toBe(400);
          const pc = yield* auth.issueSession();
          const mintLocalCode = (headers: Record<string, string>) =>
            sendHttp(port, {
              path: "/api/auth/pairing-token",
              method: "POST",
              headers: {
                ...headers,
                authorization: `Bearer ${pc.token}`,
                "content-type": "application/json",
              },
              body: JSON.stringify({ access: "read-only", relayRequestId: readId }),
            });
          expect((yield* mintLocalCode(tunnelHeaders)).status).toBe(403);
          const localCode = yield* mintLocalCode({});
          expect(localCode.status).toBe(200);
          const read = JSON.parse(localCode.body) as { credential: string };
          const other = yield* postMcp("register", {
            client_name: "Other",
            redirect_uris: [redirect],
          });
          for (const changed of [
            { redirect_uri: otherCallback },
            { code_challenge: NodeCrypto.randomBytes(32).toString("base64url") },
            { client_id: (JSON.parse(other.body) as { client_id: string }).client_id },
            { state: "other" },
          ]) {
            expect(
              (yield* postMcp("decision", {
                authorization: { ...authorization, ...changed },
                decision: { _tag: "pairing-code", access: "read-only", code: read.credential },
              })).status,
            ).toBe(400);
          }
          expect((yield* decide("read-only", "wrong")).status).toBe(400);
          const approved = yield* decide("read-only", read.credential);
          expect((yield* decide("read-only", read.credential)).status).toBe(400);
          expect((yield* mintLocalCode({})).status).toBe(403);
          expect(yield* approvals.list).toEqual([]);
          const busySource = "a".repeat(32);
          for (let i = 0; i < 34; i++) {
            const flood = yield* postMcp(
              "approval",
              { ...authorization, state: `flood-${i}` },
              busySource,
            );
            expect(flood.status).toBe(200);
          }
          expect(yield* approvals.list).toHaveLength(4);
          // 같은 출처에서 등록을 반복해도 출처별 한도를 공유한다.
          for (let i = 0; i < 6; i++) {
            const app = yield* postMcp("register", {
              client_name: `App ${i}`,
              redirect_uris: [redirect],
            });
            const rotated = yield* postMcp(
              "approval",
              {
                ...authorization,
                client_id: (JSON.parse(app.body) as { client_id: string }).client_id,
              },
              busySource,
            );
            expect(rotated.status).toBe(200);
          }
          expect(yield* approvals.list).toHaveLength(8);
          const legitimate = yield* postMcp(
            "approval",
            {
              ...authorization,
              client_id: (JSON.parse(other.body) as { client_id: string }).client_id,
            },
            "b".repeat(32),
          );
          expect(legitimate.status).toBe(200);
          expect(yield* approvals.list).toHaveLength(9);
          const legitimateId = (JSON.parse(legitimate.body) as { relayRequestId: string })
            .relayRequestId;
          expect((yield* approvals.issue(legitimateId, "read-only"))?.id).toBe(legitimateId);
          const callback = new URL(
            (JSON.parse(approved.body) as { redirectTo: string }).redirectTo,
          );
          expect(callback.searchParams.get("iss")).toBe(issuer);
          expect(callback.searchParams.get("state")).toBe("external");
          const exchanged = yield* sendHttp(port, {
            method: "POST",
            path: "/oauth/mcp/token",
            headers: { ...relayHeaders, "content-type": "application/x-www-form-urlencoded" },
            body: new URLSearchParams({
              grant_type: "authorization_code",
              code: callback.searchParams.get("code")!,
              redirect_uri: redirect,
              client_id: clientId,
              code_verifier: verifier,
              resource,
            }).toString(),
          });
          expect(JSON.parse(exchanged.body)).toMatchObject({ scope: "orchestration:read" });
          expect(
            (JSON.parse(exchanged.body) as { expires_in: number }).expires_in,
          ).toBeLessThanOrEqual(1800);

          // ── Host mints one-time Connect pairing credential for remote device ───────
          const deviceThumbprint = NodeCrypto.randomBytes(24).toString("base64url");
          const mintRes = yield* sendHttp(port, {
            method: "POST",
            path: "/api/nabla/connect-pairing-credential",
            headers: { ...embedHeaders, "content-type": "application/json" },
            body: JSON.stringify({
              role: "client",
              label: "Remote E2E Laptop",
              deviceThumbprint,
            }),
          });
          expect(mintRes.status).toBe(200);
          const minted = JSON.parse(mintRes.body) as { readonly credential: string };

          // ── Remote client exchanges pairing credential for Bearer token (Mode 3) ───
          const tokenBody = new URLSearchParams({
            grant_type: AuthTokenExchangeGrantType,
            subject_token: minted.credential,
            subject_token_type: AuthEnvironmentBootstrapTokenType,
            requested_token_type: AuthAccessTokenType,
          }).toString();
          const tokenRes = yield* sendHttp(port, {
            method: "POST",
            path: "/oauth/token",
            headers: {
              ...tunnelHeaders,
              "content-type": "application/x-www-form-urlencoded",
            },
            body: tokenBody,
          });
          expect(tokenRes.status).toBe(200);
          const tokenJson = JSON.parse(tokenRes.body) as {
            readonly access_token: string;
            readonly token_type: string;
          };
          expect(tokenJson.token_type).toBe("Bearer");
          const remoteBearerHeaders = {
            ...tunnelHeaders,
            authorization: `Bearer ${tokenJson.access_token}`,
          };

          const sessionBefore = yield* sendHttp(port, {
            path: "/api/auth/session",
            headers: remoteBearerHeaders,
          });
          expect(sessionBefore.status).toBe(200);
          expect(JSON.parse(sessionBefore.body)).toMatchObject({ authenticated: true });

          // (a) HTTP shell snapshot exposes Host's existing thread list
          const shellHttpRes = yield* sendHttp(port, {
            path: "/api/orchestration/shell",
            headers: {
              ...remoteBearerHeaders,
              [ORCHESTRATION_PROTOCOL_HEADER]: ORCHESTRATION_PROTOCOL_VERSION_TEXT,
            },
          });
          expect(shellHttpRes.status).toBe(200);
          const shellHttpJson = JSON.parse(shellHttpRes.body) as {
            readonly snapshot?: {
              readonly threads?: ReadonlyArray<{ readonly id: string; readonly title: string }>;
            };
            readonly threads?: ReadonlyArray<{ readonly id: string; readonly title: string }>;
          };
          const httpThreads = shellHttpJson.snapshot?.threads ?? shellHttpJson.threads ?? [];
          expect(
            httpThreads.some((t) => t.id === threadId && t.title === "Host Existing Thread"),
          ).toBe(true);

          // Mint RPC WebSocket ticket and open a live typed WebSocket RPC client (Mode 3)
          const ticketRes = yield* sendHttp(port, {
            method: "POST",
            path: "/api/auth/websocket-ticket/rpc",
            headers: remoteBearerHeaders,
          });
          expect(ticketRes.status).toBe(200);
          const wsTicket = (JSON.parse(ticketRes.body) as { readonly ticket: string }).ticket;

          const socketClosed = yield* Deferred.make<number>();
          const trackedSockets: Array<{ readonly readyState: number }> = [];
          const wsUrl = `ws://127.0.0.1:${port}/ws?wsTicket=${encodeURIComponent(wsTicket)}&${ORCHESTRATION_PROTOCOL_QUERY_PARAM}=${ORCHESTRATION_PROTOCOL_VERSION}`;
          const layerTrackingWsConstructor = Layer.effect(
            Socket.WebSocketConstructor,
            Effect.gen(function* () {
              const make = yield* Socket.WebSocketConstructor;
              return (url, options) => {
                const sock = make(url, options);
                trackedSockets.push(sock);
                sock.addEventListener("close", (event) => {
                  Deferred.doneUnsafe(
                    socketClosed,
                    Exit.succeed(typeof event.code === "number" ? event.code : 1000),
                  );
                });
                sock.addEventListener("error", () => undefined);
                return sock;
              };
            }),
          ).pipe(Layer.provide(NodeSocket.layerWebSocketConstructor));

          const layerRpcClient = Layer.effect(
            RpcClient.Protocol,
            RpcClient.makeProtocolSocket({
              pingTimeout: Duration.seconds(15),
              retryTransientErrors: false,
              retryPolicy: Schedule.recurs(0),
            }),
          ).pipe(
            Layer.provide(
              Socket.layerWebSocket(wsUrl, {
                // Windows에서 병렬 테스트 중 첫 RPC 연결에 16초 이상 걸릴 수 있다.
                openTimeout: Duration.seconds(30),
                headers: tunnelHeaders,
              }).pipe(Layer.provide(layerTrackingWsConstructor)),
            ),
            Layer.provide(RpcSerialization.layerJson),
          );
          const rpcClientCtx = yield* Layer.build(layerRpcClient);
          const rpcClient = yield* RpcClient.make(WsRpcGroup).pipe(Effect.provide(rpcClientCtx));

          // ── (a) Remote client sees Host's existing thread list over WS subscribeShell ─
          const shellItems = yield* makeStreamCollector<OrchestrationV2ShellStreamItem>();
          const shellFiber = yield* rpcClient[ORCHESTRATION_V2_WS_METHODS.subscribeShell]({}).pipe(
            Stream.runForEach((item) => shellItems.offer(item)),
            Effect.ignore,
            Effect.forkScoped,
          );
          const shellSnap = yield* shellItems.waitFor(
            (item) => item.kind === "snapshot",
            "WS shell snapshot",
            Duration.seconds(40),
          );
          expect(shellSnap.kind).toBe("snapshot");
          if (shellSnap.kind === "snapshot") {
            expect(
              shellSnap.snapshot.threads.some(
                (t) => t.id === threadId && t.title === "Host Existing Thread",
              ),
            ).toBe(true);
          }
          yield* Fiber.interrupt(shellFiber);

          // ── (b) Start a turn remotely and receive streaming updates over subscribeThread ─
          const threadItems = yield* makeStreamCollector<OrchestrationV2ThreadStreamItem>();
          const threadFiber = yield* rpcClient[ORCHESTRATION_V2_WS_METHODS.subscribeThread]({
            threadId,
          }).pipe(
            Stream.runForEach((item) => threadItems.offer(item)),
            Effect.ignore,
            Effect.forkScoped,
          );
          // Wait for initial thread snapshot before dispatching turn
          yield* threadItems.waitFor((item) => item.kind === "snapshot", "initial thread snapshot");

          yield* rpcClient[ORCHESTRATION_V2_WS_METHODS.dispatchCommand]({
            type: "message.dispatch",
            commandId: CommandId.make("cmd-remote-turn-start"),
            threadId,
            messageId: MessageId.make("msg-remote-user-1"),
            text: "Start remote connect verification turn",
            attachments: [],
            dispatchMode: { type: "start_immediately" },
            createdBy: "user",
            creationSource: "web",
          });

          const streamedDelta = yield* threadItems.waitFor(
            (item) =>
              item.kind === "event" &&
              item.event.type === "turn-item.updated" &&
              item.event.payload.type === "assistant_message" &&
              item.event.payload.text.includes("Streaming chunk 1"),
            "remote streaming assistant delta",
          );
          expect(streamedDelta.kind).toBe("event");

          // Wait for the pending tool approval request to arrive on the remote thread stream
          const pendingApprovalEvent = yield* threadItems.waitFor(
            (item) =>
              item.kind === "event" &&
              item.event.type === "runtime-request.updated" &&
              item.event.payload.status === "pending",
            "pending tool approval event",
          );
          expect(pendingApprovalEvent.kind).toBe("event");
          const pendingRequestId =
            pendingApprovalEvent.kind === "event" &&
            pendingApprovalEvent.event.type === "runtime-request.updated"
              ? pendingApprovalEvent.event.payload.id
              : RuntimeRequestId.make("missing");
          expect(providerTurnResumed).toBe(false);
          expect(providerTurnCompleted).toBe(false);

          // ── (c) Re-attach to the Host's existing live PTY on the SAME thread & send I/O ─
          const ptyEvents = yield* makeStreamCollector<TerminalAttachStreamEvent>();
          const ptyFiber = yield* rpcClient[WS_METHODS.terminalAttach]({
            threadId,
            terminalId: DEFAULT_TERMINAL_ID,
            cwd: workspaceDir,
            cols: 100,
            rows: 24,
          }).pipe(
            Stream.runForEach((event) => ptyEvents.offer(event)),
            Effect.ignore,
            Effect.forkScoped,
          );

          const ptySnapshot = yield* ptyEvents.waitFor(
            (ev) => ev.type === "snapshot",
            "live PTY attach snapshot",
          );
          expect(ptySnapshot.type).toBe("snapshot");
          if (ptySnapshot.type === "snapshot") {
            expect(ptySnapshot.snapshot.history).toContain("host-pty-boot$ ready");
          }
          // Proves re-attach reused the existing live Host PTY rather than spawning a second one
          expect(ptyAdapter.processes).toHaveLength(1);

          yield* rpcClient[WS_METHODS.terminalWrite]({
            threadId,
            terminalId: DEFAULT_TERMINAL_ID,
            data: "echo remote-pty-check\r",
          });

          const ptyOutput = yield* ptyEvents.waitFor(
            (ev) => ev.type === "output" && ev.data.includes("remote-pty-check"),
            "live PTY echoed output",
          );
          expect(ptyOutput.type).toBe("output");
          expect(ptyAdapter.processes[0]!.writes).toContain("echo remote-pty-check\r");

          // ── (d) Approve pending tool request remotely -> turn resumes and completes ─
          yield* rpcClient[ORCHESTRATION_V2_WS_METHODS.dispatchCommand]({
            type: "runtime-request.respond",
            commandId: CommandId.make("cmd-remote-approve"),
            threadId,
            requestId: pendingRequestId,
            decision: "accept",
          });

          const resolvedDecision = yield* Deferred.await(approvalResolved).pipe(
            Effect.timeout(Duration.seconds(5)),
          );
          expect(resolvedDecision).toEqual({
            requestId: pendingRequestId,
            decision: "accept",
          });

          yield* threadItems.waitFor(
            (item) =>
              item.kind === "event" &&
              item.event.type === "turn-item.updated" &&
              item.event.payload.type === "assistant_message" &&
              item.event.payload.streaming === false &&
              item.event.payload.text.includes("Resumed after approval: completed."),
            "resumed post-approval assistant completion",
          );
          yield* threadItems.waitFor(
            (item) =>
              item.kind === "event" &&
              item.event.type === "provider-turn.updated" &&
              item.event.payload.status === "completed",
            "completed provider turn",
          );
          expect(providerTurnResumed).toBe(true);
          expect(providerTurnCompleted).toBe(true);

          // ── (e) Revoke device on Host -> production Ws.layer closes active WS & blocks ALL credentials ─
          // Before revoking, mint an UNUSED WebSocket ticket and an UNUSED pairing grant bound to the
          // same device so we prove revocation invalidates never-used credentials (not merely single-use replay).
          const unusedTicketRes = yield* sendHttp(port, {
            method: "POST",
            path: "/api/auth/websocket-ticket/rpc",
            headers: remoteBearerHeaders,
          });
          expect(unusedTicketRes.status).toBe(200);
          const unusedWsTicket = (JSON.parse(unusedTicketRes.body) as { readonly ticket: string })
            .ticket;
          expect(unusedWsTicket).not.toBe(wsTicket);

          const unusedMintRes = yield* sendHttp(port, {
            method: "POST",
            path: "/api/nabla/connect-pairing-credential",
            headers: { ...embedHeaders, "content-type": "application/json" },
            body: JSON.stringify({
              label: "Remote Device Unused Grant",
              ttlSeconds: 120,
              deviceThumbprint,
            }),
          });
          expect(unusedMintRes.status).toBe(200);
          const unusedGrant = (JSON.parse(unusedMintRes.body) as { readonly credential: string })
            .credential;
          expect(unusedGrant).not.toBe(minted.credential);

          expect(trackedSockets.length).toBeGreaterThanOrEqual(1);
          expect(trackedSockets[0]!.readyState).toBe(NodeWebSocket.OPEN);

          const revokeRes = yield* sendHttp(port, {
            method: "POST",
            path: "/api/nabla/connect-clients/revoke",
            headers: { ...embedHeaders, "content-type": "application/json" },
            body: JSON.stringify({ deviceThumbprint }),
          });
          expect(revokeRes.status).toBe(200);
          expect(JSON.parse(revokeRes.body)).toMatchObject({
            ok: true,
            revoked: true,
            revokedSessions: 1,
            revokedGrants: 1,
          });

          // Live WebSocket served by production `Ws.layer` closes immediately on revocation
          yield* Deferred.await(socketClosed).pipe(Effect.timeout(Duration.seconds(5)));
          expect(trackedSockets[0]!.readyState).not.toBe(NodeWebSocket.OPEN);

          // Same Bearer token is rejected across session check, shell snapshot, and WS ticket mint
          const sessionAfter = yield* sendHttp(port, {
            path: "/api/auth/session",
            headers: remoteBearerHeaders,
          });
          expect(sessionAfter.status).toBe(200);
          expect(JSON.parse(sessionAfter.body)).toMatchObject({ authenticated: false });

          const shellAfter = yield* sendHttp(port, {
            path: "/api/orchestration/shell",
            headers: {
              ...remoteBearerHeaders,
              [ORCHESTRATION_PROTOCOL_HEADER]: ORCHESTRATION_PROTOCOL_VERSION_TEXT,
            },
          });
          expect(shellAfter.status).toBe(401);

          const ticketAfter = yield* sendHttp(port, {
            method: "POST",
            path: "/api/auth/websocket-ticket/rpc",
            headers: remoteBearerHeaders,
          });
          expect(ticketAfter.status).toBe(401);

          // Revocation blocks the NEVER-USED pairing grant bound to the revoked device
          const unusedGrantBody = new URLSearchParams({
            grant_type: AuthTokenExchangeGrantType,
            subject_token: unusedGrant,
            subject_token_type: AuthEnvironmentBootstrapTokenType,
            requested_token_type: AuthAccessTokenType,
          }).toString();
          const unusedGrantRes = yield* sendHttp(port, {
            method: "POST",
            path: "/oauth/token",
            headers: {
              ...tunnelHeaders,
              "content-type": "application/x-www-form-urlencoded",
            },
            body: unusedGrantBody,
          });
          expect(unusedGrantRes.status).toBe(401);

          // Re-using the previously consumed pairing credential is also blocked
          const reuseGrant = yield* sendHttp(port, {
            method: "POST",
            path: "/oauth/token",
            headers: {
              ...tunnelHeaders,
              "content-type": "application/x-www-form-urlencoded",
            },
            body: tokenBody,
          });
          expect(reuseGrant.status).toBe(401);

          const attemptWsUpgrade = (ticket: string) =>
            Effect.promise(
              () =>
                new Promise<number>((resolve, reject) => {
                  const targetUrl = `ws://127.0.0.1:${port}/ws?wsTicket=${encodeURIComponent(ticket)}&${ORCHESTRATION_PROTOCOL_QUERY_PARAM}=${ORCHESTRATION_PROTOCOL_VERSION}`;
                  const retrySock = new NodeWebSocket(targetUrl, { headers: tunnelHeaders });
                  retrySock.once("unexpected-response", (_req, res) => {
                    retrySock.terminate();
                    resolve(res.statusCode ?? 0);
                  });
                  retrySock.once("open", () => {
                    retrySock.terminate();
                    resolve(101);
                  });
                  retrySock.once("error", reject);
                }),
            );

          // Revocation blocks the NEVER-USED WebSocket ticket minted before revocation
          expect(yield* attemptWsUpgrade(unusedWsTicket)).toBe(401);

          // Re-using the previously used wsTicket is also rejected
          expect(yield* attemptWsUpgrade(wsTicket)).toBe(401);

          yield* Fiber.interrupt(ptyFiber);
          yield* Fiber.interrupt(threadFiber);
        }),
      ),
  );
});

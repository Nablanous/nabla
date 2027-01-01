import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  CommandId,
  EventId,
  GitCommandError,
  MessageId,
  NablaInstanceId,
  nablaNetworkMessageText,
  type NablaEngineAgent,
  type NablaThreadCreateRequest,
  type NablaThreadRequestAnswer,
  NodeId,
  type OrchestrationV2AppThread,
  type OrchestrationV2ExecutionNode,
  type OrchestrationV2ProviderFailure,
  type OrchestrationV2Run,
  type OrchestrationV2RuntimeRequest,
  type OrchestrationV2TurnItem,
  type Project,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderSessionId,
  RunId,
  RuntimeRequestId,
  type ServerProvider,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Context from "effect/Context";
import type * as Digest from "effect/crypto/Digest";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Redacted from "effect/Redacted";
import { HttpClient, HttpClientRequest, HttpRouter } from "effect/http";
import * as TestClock from "effect/testing/TestClock";
import { describe, vi } from "vite-plus/test";

import * as AssetSigner from "../assets/AssetSigner.ts";
import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as CheckpointStore from "../checkpointing/CheckpointStore.ts";
import * as ServerConfig from "../config.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as GitWorkflow from "../git/GitWorkflowService.ts";
import * as OrchestratorMcpService from "../mcp/OrchestratorMcpService.ts";
import { ClaudeProviderCapabilitiesV2 } from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import * as CommandReceiptStore from "../orchestration-v2/CommandReceiptStore.ts";
import * as EventSink from "../orchestration-v2/EventSink.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ProviderAdapterRegistry from "../orchestration-v2/ProviderAdapterRegistry.ts";
import * as ProviderRuntimeRecovery from "../orchestration-v2/ProviderRuntimeRecoveryService.ts";
import * as ThreadLaunch from "../orchestration-v2/ThreadLaunchService.ts";
import * as ThreadManagement from "../orchestration-v2/ThreadManagementService.ts";
import * as ProviderReplayHarness from "../orchestration-v2/testkit/ProviderReplayHarness.ts";
import * as RemoteDelegation from "../peer/RemoteDelegation.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ManagedProjectFolders from "../project/ManagedProjectFolders.ts";
import * as ProjectCloneTracker from "../project/ProjectCloneTracker.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as ProjectSetupScriptRunner from "../project/ProjectSetupScriptRunner.ts";
import * as WorktreeSetupTracker from "../project/WorktreeSetupTracker.ts";
import * as DocumentText from "../provider/DocumentText.ts";
import * as ProviderRegistryMock from "../provider/testUtils/providerRegistryMock.ts";
import * as ScheduledTaskService from "../scheduledTasks/ScheduledTaskService.ts";
import * as SecretRequests from "../secrets/SecretRequests.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as TerminalManager from "../terminal/Manager.ts";
import * as TextGeneration from "../textGeneration/TextGeneration.ts";
import * as GitVcsDriver from "../vcs/GitVcsDriver.ts";
import * as EmbedTicket from "./EmbedTicket.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";
import * as NablaThreadApi from "./NablaThreadApi.ts";

// Interface 6a against the engine's real thread machinery: the orchestrator on an in-memory
// database, the thread launch and management services, the thread intake and the agents' thread
// tools (OrchestratorMcpService). Provider turns never start: the effect worker is off, so no
// model is ever called. Git, terminals and the project registry are stand-ins.

const claude = ProviderDriverKind.make("claudeAgent");
const codex = ProviderDriverKind.make("codex");
const claudeDefault = ProviderInstanceId.make("claudeAgent");
const claudeAlt = ProviderInstanceId.make("claude-alt");
const claudeWork = ProviderInstanceId.make("claude_work");
const codexDefault = ProviderInstanceId.make("codex");
const reviewerInstance = NablaInstanceId.make("nabla-code_reviewer");
const scratchProjectId = ProjectId.make("project:scratch");
const environmentId = "environment-nabla-test";
// The commit the linked worktree has checked out; the project root has `main`.
const LINKED_HEAD = "5a1e0c4b9d7f3e2a1c0b8d6f4e2a0c8b6d4f2e0a";
// The newest commit of `main` on its remote.
const REMOTE_HEAD = "c7f1a9e3b5d2c4f6a8e0b1d3f5a7c9e2b4d6f8a0";

const effortDescriptor = {
  id: "effort",
  label: "Effort",
  type: "select" as const,
  options: [
    { id: "low", label: "Low" },
    { id: "high", label: "High" },
  ],
};

const provider = (instanceId: ProviderInstanceId, driver: ProviderDriverKind): ServerProvider => ({
  instanceId,
  driver,
  enabled: true,
  installed: true,
  version: "test",
  status: "ready",
  auth: { status: "authenticated" },
  checkedAt: "2026-11-17T00:00:00.000Z",
  models: [
    {
      slug: "claude-opus-5-5",
      name: "Opus",
      isCustom: false,
      capabilities: { optionDescriptors: [effortDescriptor] },
    },
    { slug: "claude-sonnet-5-5", name: "Sonnet", isCustom: false, capabilities: null },
  ],
  slashCommands: [],
  skills: [],
});

// Ordered as a settings file may order them: an agent and another account ahead of the default.
const providers = [
  provider(reviewerInstance, claude),
  provider(claudeAlt, claude),
  provider(claudeWork, claude),
  provider(claudeDefault, claude),
  provider(codexDefault, codex),
];

const reviewer: NablaEngineAgent = {
  agentId: "code_reviewer",
  profile_icon: "terminal",
  profile_color: "blue",
  profile_head: "console",
  accountVersion: "current",
  instanceId: reviewerInstance,
  name: "Code reviewer",
  description: "Reviews diffs",
  accentColor: null,
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-opus-5-5",
  allowedModels: ["claude-opus-5-5"],
  effort: "high",
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 2,
  refusal: null,
};
const agents: ReadonlyArray<NablaEngineAgent> = [
  reviewer,
  {
    ...reviewer,
    agentId: "isolated",
    instanceId: NablaInstanceId.make("nabla-isolated"),
    name: "Isolated",
    refusal: { code: "isolated_harness", message: "This agent runs in an isolated harness." },
  },
  {
    ...reviewer,
    agentId: "sleeper",
    instanceId: NablaInstanceId.make("nabla-sleeper"),
    name: "Sleeper",
    enabled: false,
  },
  // Listed by Nabla, but the engine has not registered its instance yet.
  {
    ...reviewer,
    agentId: "newcomer",
    instanceId: NablaInstanceId.make("nabla-newcomer"),
    name: "Newcomer",
  },
];

const adapter = (instanceId: ProviderInstanceId) =>
  ({
    instanceId,
    driver: claude,
    getCapabilities: () => Effect.succeed(ClaudeProviderCapabilitiesV2),
    planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" as const }),
    openSession: () => Effect.die("provider execution is disabled in thread API tests"),
  }) as ProviderAdapter.ProviderAdapterV2["Service"];

const projectRecord = (id: ProjectId, workspaceRoot: string): Project =>
  ({
    id,
    title: workspaceRoot,
    workspaceRoot,
    repositoryIdentity: null,
    faviconPath: null,
    defaultModelSelection: null,
    defaultThreadEnvMode: null,
    scripts: [],
    pinnedAt: null,
    archivedAt: null,
    createdAt: "2026-11-17T00:00:00.000Z",
    updatedAt: "2026-11-17T00:00:00.000Z",
    deletedAt: null,
  }) as unknown as Project;

interface Folders {
  /** A registered project's root, a linked worktree of its repository, a folder of neither. */
  readonly repo: string;
  readonly linked: string;
  readonly fresh: string;
  /** A folder outside any Git repository. */
  readonly plain: string;
}

/**
 * The engine's thread services over one in-memory database, with the thread API on top. `folders`
 * are real directories; the project registry knows `repo`, and git lists `linked` as its worktree.
 */
const makeHarness = (
  folders: Folders,
  taskThreads: Layer.Layer<
    NablaTaskThreads.NablaTaskThreads,
    never,
    ServerConfig.ServerConfig | FileSystem.FileSystem | Path.Path | Digest.Digest
  > = NablaTaskThreads.layer,
  settings: Parameters<typeof ServerSettings.layerTest>[0] = {},
) => {
  const registered = new Map<ProjectId, Project>([
    [ProjectId.make("project:repo"), projectRecord(ProjectId.make("project:repo"), folders.repo)],
    [scratchProjectId, projectRecord(scratchProjectId, folders.fresh)],
  ]);
  const bootstrapped: Array<ProjectService.ProjectBootstrapInput> = [];
  const renamed: Array<{ readonly projectId: string; readonly title: string | undefined }> = [];
  const layerProjects = Layer.mock(ProjectService.ProjectService)({
    getById: (id) => Effect.succeed(Option.fromNullishOr(registered.get(id))),
    getByWorkspaceRoot: (root) =>
      Effect.succeed(
        Option.fromNullishOr(
          [...registered.values()].find(
            (project) => project.workspaceRoot === root && project.id !== scratchProjectId,
          ),
        ),
      ),
    bootstrap: (input) =>
      Effect.sync(() => {
        bootstrapped.push(input);
        const project = {
          ...projectRecord(input.projectId, input.workspaceRoot),
          title: input.title,
        };
        registered.set(input.projectId, project);
        return { project, created: true };
      }),
    update: (input) =>
      Effect.sync(() => {
        renamed.push({ projectId: input.projectId, title: input.title });
        const project = {
          ...registered.get(input.projectId)!,
          ...(input.title ? { title: input.title } : {}),
        };
        registered.set(input.projectId, project);
        return project;
      }),
  });
  const layerDatabase = SqlitePersistence.layerMemory;
  const layerRegistry = ProviderAdapterRegistry.layerFromAdapters(
    [claudeDefault, claudeWork, reviewerInstance].map(adapter),
  );
  const layerOrchestrator = ProviderReplayHarness.layerWithRegistry(
    { name: "nabla-thread-api" },
    layerRegistry,
    { databaseLayer: layerDatabase, runEffectWorker: false },
  );
  const layerSettings = ServerSettings.layerTest({
    ...settings,
    providerInstances: {
      // The same account folder as the request names, written another way.
      [claudeWork]: { driver: claude, config: { homePath: "C:\\accounts\\work\\" } },
      // As the agent registry writes an agent's instance.
      [reviewerInstance]: { driver: claude, displayName: "Code reviewer", enabled: true },
    },
  });
  const layerReceipts = CommandReceiptStore.layer.pipe(Layer.provide(layerDatabase));
  const layerThreads = ThreadManagement.layer.pipe(
    Layer.provide(layerOrchestrator),
    Layer.provide(layerSettings),
    Layer.provide(layerReceipts),
  );
  const layerProviders = ProviderRegistryMock.layer(providers);
  const layerFolders = Layer.mock(ManagedProjectFolders.ManagedProjectFolders)({
    namedProjectsRoot: "/projects",
    isScratchProject: (projectId) => Effect.succeed(projectId === scratchProjectId),
    folderForThread: () => Effect.succeedNone,
    ensureScratchProject: Effect.succeed({ projectId: scratchProjectId }),
  });
  // What a fetch of `main` finds on its remote, and whether that has every commit of `main`.
  type FetchedBase = ReturnType<
    GitWorkflow.GitWorkflowService["Service"]["fetchWorktreeBaseCommit"]
  >;
  let remote = { fetch: Effect.succeed(null) as FetchedBase, hasEveryCommit: true };
  const layerGitWorkflow = Layer.mock(GitWorkflow.GitWorkflowService)({
    fetchWorktreeBaseCommit: () => remote.fetch,
    repositoryRoot: (cwd) => Effect.succeed(cwd === folders.plain ? null : cwd),
    // The linked worktree has a commit checked out, not a branch.
    currentBranch: (cwd) => Effect.succeed(cwd === folders.linked ? null : "main"),
    hasCommit: () => Effect.succeed(true),
    listLocalBranchNames: () => Effect.succeed([]),
    createWorktree: (input) =>
      Effect.succeed({
        worktree: { path: `${folders.repo}-wt`, refName: input.newRefName, headSha: "abc" },
      } as never),
  });
  const layerGit = Layer.mock(GitVcsDriver.GitVcsDriver)({
    listWorktreePaths: (cwd) =>
      Effect.succeed(
        cwd === folders.repo || cwd === folders.linked ? [folders.repo, folders.linked] : [],
      ),
    resolveCommit: ({ cwd, revision }) =>
      cwd === folders.linked && revision === "HEAD"
        ? Effect.succeed({ commitSha: LINKED_HEAD })
        : Effect.die(`no commit ${revision} in ${cwd}`),
    execute: ({ args }) =>
      args.join(" ") === `merge-base --is-ancestor HEAD ${REMOTE_HEAD}`
        ? Effect.succeed({ exitCode: remote.hasEveryCommit ? 0 : 1 } as never)
        : Effect.die(`git ${args.join(" ")}`),
  });
  const layerLaunchServices = Layer.mergeAll(
    WorktreeSetupTracker.layer,
    Layer.mock(ProjectCloneTracker.ProjectCloneTracker)({ get: () => Effect.succeed(null) }),
    Layer.mock(TerminalManager.TerminalManager)({ close: () => Effect.void }),
    Layer.mock(CheckpointStore.CheckpointStore)({ isGitRepository: () => Effect.succeed(true) }),
    layerProjects,
    layerGitWorkflow,
    Layer.succeed(ProjectSetupScriptRunner.ProjectSetupScriptRunner, {
      runForThread: () => Effect.succeed({ status: "no-script" as const }),
    }),
    Layer.mock(TextGeneration.TextGeneration)({
      generateThreadTitle: () => Effect.succeed({ title: "Generated title" }),
      generateBranchName: () => Effect.succeed({ branch: "generated-branch" }),
    }),
    layerSettings,
    layerProviders,
    layerFolders,
  );
  const layerLaunch = ThreadLaunch.layer.pipe(
    Layer.provide(
      Layer.mergeAll(
        layerLaunchServices,
        layerThreads,
        layerReceipts,
        layerOrchestrator,
        IdAllocator.layer,
      ),
    ),
  );
  const layerOrchestratorMcp = OrchestratorMcpService.layer.pipe(
    Layer.provide(
      Layer.mergeAll(
        NodeCrypto.layer,
        layerThreads,
        layerLaunch,
        layerGit,
        layerProviders,
        layerRegistry,
        Layer.mock(ScheduledTaskService.ScheduledTaskService)({}),
        layerProjects,
        Layer.mock(SecretRequests.SecretRequests)({}),
        layerSettings,
        Layer.mock(RemoteDelegation.RemoteDelegation)({}),
      ),
    ),
  );
  const layerFiles = Layer.mergeAll(
    AssetSigner.layer.pipe(Layer.provide(ServerSecretStore.layer)),
    DocumentText.layer,
  ).pipe(
    Layer.provideMerge(
      ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-nabla-threads-" }),
    ),
    Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
  );
  // The thread API's receipt reads can be made to miss once: a retry that reads before the first
  // call with its command commits.
  const receiptMiss = { armed: false };
  const beforeNextSettle: { run: (() => Effect.Effect<void, never>) | undefined } = {
    run: undefined,
  };
  const layerApiThreads = Layer.effect(
    ThreadManagement.ThreadManagementService,
    Effect.gen(function* () {
      const service = yield* ThreadManagement.ThreadManagementService;
      return ThreadManagement.ThreadManagementService.of({
        ...service,
        dispatch: (command) =>
          Effect.gen(function* () {
            if (command.type === "thread.settle" && beforeNextSettle.run !== undefined) {
              const hook = beforeNextSettle.run;
              beforeNextSettle.run = undefined;
              yield* hook();
            }
            return yield* service.dispatch(command);
          }),
      });
    }),
  ).pipe(Layer.provide(layerThreads));
  const layerApiReceipts = Layer.effect(
    CommandReceiptStore.CommandReceiptStoreV2,
    Effect.gen(function* () {
      const store = yield* CommandReceiptStore.CommandReceiptStoreV2;
      return CommandReceiptStore.CommandReceiptStoreV2.of({
        ...store,
        getByCommandId: (id) =>
          receiptMiss.armed
            ? Effect.sync(() => {
                receiptMiss.armed = false;
                return Option.none();
              })
            : store.getByCommandId(id),
      });
    }),
  ).pipe(Layer.provide(layerReceipts));
  let liveAgents = agents;
  const layerProjections = ProjectionStore.layer.pipe(Layer.provide(layerDatabase));
  const layerRecovery = ProviderRuntimeRecovery.layer.pipe(
    Layer.provide(
      Layer.mergeAll(layerOrchestrator, layerProjections, layerSettings, IdAllocator.layer),
    ),
  );
  const layerApi = NablaThreadApi.layer.pipe(
    Layer.provide(
      Layer.mock(NablaControlPlane.NablaControlPlane)({
        listAgents: () =>
          Effect.succeed({
            revision: "agents-1",
            agents: liveAgents,
            installed: [
              {
                agentId: "base",
                accountVersion: "base-current",
                name: "Base",
                instanceId: claudeDefault,
                driver: claude,
                refusal: null,
              },
            ],
          }),
      }),
    ),
    Layer.provideMerge(NablaAgentDirectory.layer),
    Layer.provideMerge(taskThreads.pipe(Layer.provide(layerFiles))),
    Layer.provide(
      Layer.mergeAll(
        layerApiThreads,
        layerLaunch,
        layerOrchestratorMcp,
        layerProjects,
        layerProviders,
        layerSettings,
        layerApiReceipts,
        layerProjections,
        layerRecovery,
        Layer.succeed(ServerEnvironment.ServerEnvironmentIdentity, {
          getEnvironmentId: Effect.succeed(environmentId as never),
        }),
        layerFolders,
        layerGit,
        layerGitWorkflow,
        layerFiles,
      ),
    ),
  );
  return {
    layer: Layer.mergeAll(layerApi, layerThreads, layerOrchestrator, layerFiles),
    bootstrapped,
    setLiveAgents: (rows: typeof agents) => {
      liveAgents = rows;
    },
    renamed,
    setRemote: (next: typeof remote) => {
      remote = next;
    },
    missNextReceipt: () => {
      receiptMiss.armed = true;
    },
    beforeNextSettle: (hook: () => Effect.Effect<void, never>) => {
      beforeNextSettle.run = hook;
    },
  };
};

const withFolders = <A, E, R>(
  body: (folders: Folders) => Effect.Effect<A, E, R>,
): Effect.Effect<A, E, Exclude<R, FileSystem.FileSystem | Path.Path>> =>
  Effect.gen(function* () {
    const fileSystem = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const root = yield* fileSystem.realPath(
      yield* fileSystem.makeTempDirectoryScoped({ prefix: "nabla-engine-nabla-thread-api-" }),
    );
    const folders = {
      repo: path.join(root, "repo"),
      linked: path.join(root, "repo-linked"),
      fresh: path.join(root, "fresh"),
      plain: path.join(root, "plain"),
    };
    for (const folder of Object.values(folders)) {
      yield* fileSystem.makeDirectory(folder, { recursive: true });
    }
    return yield* body(folders);
  }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)) as never;

/** Runs `body` with the harness over fresh folders, the agents Nabla lists already in place. */
const withApi = <A, E>(
  body: (input: {
    readonly api: NablaThreadApi.NablaThreadApi["Service"];
    readonly threads: ThreadManagement.ThreadManagementService["Service"];
    readonly taskThreads: NablaTaskThreads.NablaTaskThreads["Service"];
    readonly folders: Folders;
    readonly bootstrapped: ReadonlyArray<ProjectService.ProjectBootstrapInput>;
    readonly renamed: ReadonlyArray<{
      readonly projectId: string;
      readonly title: string | undefined;
    }>;
    readonly setLiveAgents: (rows: typeof agents) => void;
    /** Replaces the agents the engine itself lists, as its next poll of Nabla would. */
    readonly listAgents: (rows: typeof agents) => Effect.Effect<void>;
    readonly setRemote: ReturnType<typeof makeHarness>["setRemote"];
    readonly missNextReceipt: () => void;
    readonly beforeNextSettle: (hook: () => Effect.Effect<void, never>) => void;
  }) => Effect.Effect<A, E, EventSink.EventSinkV2>,
  taskThreads?: Parameters<typeof makeHarness>[1],
  settings?: Parameters<typeof makeHarness>[2],
) =>
  withFolders((folders) => {
    const harness = makeHarness(folders, taskThreads, settings);
    return Effect.gen(function* () {
      const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
      yield* directory.replace({ revision: "agents-1", agents, installed: [] });
      return yield* body({
        api: yield* NablaThreadApi.NablaThreadApi,
        threads: yield* ThreadManagement.ThreadManagementService,
        taskThreads: yield* NablaTaskThreads.NablaTaskThreads,
        folders,
        bootstrapped: harness.bootstrapped,
        renamed: harness.renamed,
        setLiveAgents: harness.setLiveAgents,
        listAgents: (rows) =>
          directory.replace({ revision: "agents-2", agents: rows, installed: [] }),
        setRemote: harness.setRemote,
        missNextReceipt: harness.missNextReceipt,
        beforeNextSettle: harness.beforeNextSettle,
      });
    }).pipe(Effect.provide(harness.layer));
  });

let counter = 0;
const hex40 = () => (counter += 1).toString(16).padStart(40, "0");
const commandId = () => `nabla:${hex40()}`;
const uuid = () => {
  const tail = (counter += 1).toString(16).padStart(12, "0");
  return `0d6c2a8e-1b2c-4d3e-8f4a-${tail}`;
};

const createRequest = (
  folders: Folders,
  overrides: Partial<NablaThreadCreateRequest> = {},
): NablaThreadCreateRequest => ({
  commandId: commandId(),
  threadId: uuid(),
  sender: "person",
  target: { driver: "claudeAgent", homePath: null },
  workspace: { path: folders.repo },
  workspaceStrategy: "root",
  title: "Fix the login redirect",
  runtimeMode: "approval-required",
  interactionMode: "default",
  model: null,
  effort: null,
  message: null,
  ...overrides,
});

const refusalOf = <A>(effect: Effect.Effect<A, NablaThreadApi.NablaThreadApiError>) =>
  effect.pipe(
    Effect.flip,
    Effect.map((error) => ({ status: error.status, code: error.code, hint: error.hint })),
  );

/** What a provider writes into a run: nodes, turn items and runtime requests. */
const writeEvents = (
  threadId: string,
  payloads: ReadonlyArray<
    | { readonly type: "thread.created"; readonly payload: OrchestrationV2AppThread }
    | { readonly type: "thread.pull-request-synced"; readonly payload: OrchestrationV2AppThread }
    | { readonly type: "run.updated"; readonly payload: OrchestrationV2Run }
    | { readonly type: "node.updated"; readonly payload: OrchestrationV2ExecutionNode }
    | { readonly type: "turn-item.updated"; readonly payload: OrchestrationV2TurnItem }
    | { readonly type: "runtime-request.updated"; readonly payload: OrchestrationV2RuntimeRequest }
  >,
) =>
  Effect.gen(function* () {
    const eventSink = yield* EventSink.EventSinkV2;
    const now = yield* DateTime.now;
    yield* eventSink.write({
      events: payloads.map((entry) => ({
        ...entry,
        id: EventId.make(`event:${(counter += 1)}`),
        threadId: ThreadId.make(threadId),
        driver: claude,
        providerInstanceId: claudeDefault,
        occurredAt: now,
      })) as never,
    });
  });

/** A request's own item sits on the request's node, where the engine looks for it. */
const itemBase = (
  threadId: string,
  runId: RunId | null,
  id: string,
  ordinal: number,
  requestId?: string,
) =>
  Effect.map(DateTime.now, (now) => ({
    id: TurnItemId.make(id),
    threadId: ThreadId.make(threadId),
    runId,
    nodeId: requestId === undefined ? null : NodeId.make(`node:${requestId}`),
    providerThreadId: null,
    providerTurnId: null,
    nativeItemRef: null,
    parentItemId: null,
    ordinal,
    status: "completed" as const,
    title: null,
    startedAt: now,
    completedAt: now,
    updatedAt: now,
  }));

const pendingRequest = (
  id: string,
  kind: OrchestrationV2RuntimeRequest["kind"],
  responseCapability: OrchestrationV2RuntimeRequest["responseCapability"],
) =>
  Effect.map(DateTime.now, (now): OrchestrationV2RuntimeRequest => ({
    id: RuntimeRequestId.make(id),
    nodeId: NodeId.make(`node:${id}`),
    providerTurnId: null,
    nativeRequestRef: null,
    kind,
    status: "pending",
    responseCapability,
    createdAt: now,
    resolvedAt: null,
  }));

const readAll = { limit: 50, maxCharsPerItem: 4000, runLimit: 10, view: "messages" } as const;

describe("NablaThreadApi", () => {
  it.effect("creates an empty thread as a person's, then reads, interrupts and lists it idle", () =>
    withApi(({ api, threads, taskThreads, folders }) =>
      Effect.gen(function* () {
        const request = createRequest(folders);
        const created = yield* api.create(request);
        // The terminal chat is the owner's own, with the engine's tools as any thread has them.
        expect(yield* taskThreads.isTaskThread(ThreadId.make(request.threadId))).toBe(false);

        expect(created).toEqual({
          threadId: request.threadId,
          projectId: "project:repo",
          instanceId: "claudeAgent",
          model: "claude-opus-5-5",
          runtimeMode: "approval-required",
          interactionMode: "default",
          runId: null,
          status: "idle",
          replayed: false,
        });
        // The owner's typed words read as a person's, as the composer's do.
        const shell = yield* threads.getThreadShell(ThreadId.make(request.threadId));
        expect([shell?.createdBy, shell?.creationSource]).toEqual(["user", "server"]);

        const view = yield* api.read(request.threadId, readAll);
        expect(view.thread).toMatchObject({
          threadId: request.threadId,
          title: "Fix the login redirect",
          workspacePath: folders.repo,
          instanceId: "claudeAgent",
          status: "idle",
          latestRunId: null,
          pendingRequestCount: 0,
          archived: false,
        });
        expect(view).toMatchObject({
          runs: [],
          items: [],
          pendingRequests: [],
          nextPosition: null,
        });

        expect(yield* api.interrupt(request.threadId, { commandId: commandId() })).toEqual({
          runId: null,
          status: "no_active_run",
        });
        expect(
          yield* api.interrupt(request.threadId, { commandId: commandId(), stop: true }),
        ).toEqual({ runId: null, status: "no_active_run" });
        expect(yield* api.status({ threadIds: [request.threadId, "thread-gone"] })).toEqual({
          threads: [
            {
              threadId: request.threadId,
              status: "idle",
              latestRunId: null,
              activeRunId: null,
              pendingRequestCount: 0,
              undeliveredAnswerCount: 0,
              pendingRequests: [],
              undeliveredAnswers: [],
              runs: [],
            },
          ],
          missing: ["thread-gone"],
        });
        expect(yield* api.wait(request.threadId, { timeoutMs: 20_000 })).toEqual({
          threadId: request.threadId,
          runId: null,
          status: "idle",
          timedOut: false,
          pendingRequestCount: 0,
        });
        expect(yield* refusalOf(api.read("thread-gone", readAll))).toMatchObject({
          status: 404,
          code: "thread_not_found",
        });
      }),
    ),
  );

  it.effect("stamps Nabla's own thread and message as the engine's, and replays a retry", () =>
    withApi(({ api, threads, taskThreads, folders }) =>
      Effect.gen(function* () {
        const messageId = uuid();
        const request = createRequest(folders, {
          sender: "nabla",
          message: { messageId, text: "Nabla task from Grok Bot: fix the redirect." },
        });
        const created = yield* api.create(request);
        expect(created.runId).not.toBeNull();
        expect(created.replayed).toBe(false);
        // A delegated task's thread is marked, so its sessions hold only the nabla_* tools.
        expect(yield* taskThreads.isTaskThread(ThreadId.make(request.threadId))).toBe(true);

        const records = yield* threads.getThreadRecords(ThreadId.make(request.threadId), [
          "messages",
          "runs",
        ]);
        expect(records.thread).toMatchObject({ createdBy: "system", creationSource: "server" });
        expect(records.messages).toEqual([
          expect.objectContaining({
            id: messageId,
            role: "user",
            createdBy: "system",
            creationSource: "server",
          }),
        ]);
        // The cost door hears this message's id with its run's start (interface 4.3).
        expect(records.runs[0]?.userMessageId).toBe(messageId);

        // A lost answer is safe to ask for again: the same command replays.
        const replayed = yield* api.create(request);
        expect(replayed).toMatchObject({ runId: created.runId, replayed: true });
        const reusedFor = uuid();
        expect(yield* refusalOf(api.create({ ...request, threadId: reusedFor }))).toMatchObject({
          status: 409,
          code: "command_reused",
        });
        // A refused create marks nothing.
        expect(yield* taskThreads.isTaskThread(ThreadId.make(reusedFor))).toBe(false);
        expect(yield* refusalOf(api.create({ ...request, commandId: commandId() }))).toMatchObject({
          status: 409,
          code: "thread_exists",
        });
      }),
    ),
  );

  it.effect("replays a create whose first call committed after the retry read its receipt", () =>
    withApi(({ api, folders, missNextReceipt }) =>
      Effect.gen(function* () {
        const request = createRequest(folders, {
          sender: "nabla",
          message: { messageId: uuid(), text: "Nabla task from Grok Bot: fix the redirect." },
        });
        const created = yield* api.create(request);
        // The retry finds no receipt yet, then the thread the first call made.
        missNextReceipt();
        expect(yield* api.create(request)).toMatchObject({
          threadId: request.threadId,
          runId: created.runId,
          replayed: true,
        });
        // A thread another command made stays refused.
        expect(yield* refusalOf(api.create({ ...request, commandId: commandId() }))).toMatchObject({
          status: 409,
          code: "thread_exists",
        });
      }),
    ),
  );

  it.effect("makes no task thread it could not mark first", () => {
    const unwritable = Layer.succeed(
      NablaTaskThreads.NablaTaskThreads,
      NablaTaskThreads.NablaTaskThreads.of({
        mark: (threadId) =>
          Effect.fail(
            new NablaTaskThreads.NablaTaskThreadMarkError({ threadId, cause: "disk full" }),
          ),
        isTaskThread: () => Effect.succeed(false),
      }),
    );
    return withApi(
      ({ api, threads, folders }) =>
        Effect.gen(function* () {
          const request = createRequest(folders, {
            sender: "nabla",
            message: { messageId: uuid(), text: "Nabla task from Grok Bot: fix the redirect." },
          });
          expect(yield* refusalOf(api.create(request))).toMatchObject({
            status: 500,
            code: "engine_error",
          });
          expect(yield* threads.getThreadShell(ThreadId.make(request.threadId))).toBeNull();

          // Nor does Nabla's message reach a thread it could not mark.
          const { threadId } = yield* api.create(createRequest(folders));
          const send = {
            commandId: commandId(),
            messageId: uuid(),
            sender: "nabla" as const,
            text: "Nabla: the task's follow-up.",
            mode: "queue" as const,
          };
          expect(yield* refusalOf(api.send(threadId, send))).toMatchObject({
            status: 500,
            code: "engine_error",
          });
          const { messages } = yield* threads.getThreadRecords(ThreadId.make(threadId), [
            "messages",
          ]);
          expect(messages).toEqual([]);
        }),
      unwritable,
    );
  });

  it.effect("resolves a target to its agent, or to a basic instance on that account only", () =>
    withApi(({ api }) =>
      Effect.gen(function* () {
        const resolved = yield* api.targets({
          targets: [
            { agentId: "code_reviewer" },
            { agentId: "isolated" },
            { agentId: "sleeper" },
            { agentId: "newcomer" },
            { agentId: "nobody" },
            { driver: "claudeAgent", homePath: null },
            { driver: "claudeAgent", homePath: "C:/accounts/work" },
            { driver: "claudeAgent", homePath: "C:/accounts/other" },
            { driver: "grok", homePath: null },
          ],
        });
        const refusedAs = (code: string, hint: string | null) => ({
          instanceId: null,
          model: null,
          runtimeModeCeiling: null,
          refusal: [code, hint],
        });
        const runsOn = (instanceId: string, runtimeModeCeiling: string | null = null) => ({
          instanceId,
          model: "claude-opus-5-5",
          runtimeModeCeiling,
          refusal: null,
        });
        expect(
          resolved.targets.map(({ instanceId, model, runtimeModeCeiling, refusal }) => ({
            instanceId,
            model,
            runtimeModeCeiling,
            refusal: refusal === null ? null : [refusal.code, refusal.hint ?? null],
          })),
        ).toEqual([
          runsOn("nabla-code_reviewer", "auto-accept-edits"),
          refusedAs("agent_unavailable", "isolated_harness"),
          refusedAs("agent_unavailable", "disabled"),
          refusedAs("agent_unavailable", "not_registered"),
          refusedAs("agent_unavailable", "unknown_agent"),
          // The driver's default instance, though another of its instances sorts first.
          runsOn("claudeAgent"),
          runsOn("claude_work"),
          refusedAs("no_matching_instance", null),
          refusedAs("no_matching_instance", null),
        ]);
      }),
    ),
  );

  it.effect(
    "rejects a change visible only in the live roster and keeps accepted retries safe",
    () =>
      withApi(({ api, threads, folders, setLiveAgents }) =>
        Effect.gen(function* () {
          const request = createRequest(folders, {
            target: {
              destination: { agentId: reviewer.agentId },
              accountVersion: "current",
              rosterId: reviewer.agentId,
            },
          });
          const switched = [{ ...reviewer, accountVersion: "switched" }];
          setLiveAgents(switched);
          expect(yield* refusalOf(api.create(request))).toMatchObject({ code: "account_changed" });
          expect(yield* threads.getThreadShell(ThreadId.make(request.threadId))).toBeNull();
          setLiveAgents(agents);
          expect((yield* api.create(request)).replayed).toBe(false);
          setLiveAgents(switched);
          expect((yield* api.create(request)).replayed).toBe(true);

          const basic = createRequest(folders, {
            target: {
              destination: { driver: "claudeAgent", homePath: null },
              rosterId: "base",
              accountVersion: "base-current",
            },
          });
          expect((yield* api.create(basic)).replayed).toBe(false);
        }),
      ),
  );

  it.effect("names a local model agent's model as Nabla does when it refuses another", () =>
    withApi(({ api, folders, listAgents }) =>
      Effect.gen(function* () {
        const endpoint = "ep_0123456789abcdef";
        const local = { baseDriver: "localModel", model: endpoint, allowedModels: [endpoint] };
        yield* listAgents([{ ...reviewer, ...local, modelLabel: "Ticket sorter" }]);
        const request = createRequest(folders, {
          target: { agentId: reviewer.agentId },
          model: "labs:ep_ffffffffffffffff@r1",
        });
        expect(yield* api.create(request).pipe(Effect.flip)).toMatchObject({
          code: "model_not_allowed",
          message: "Code reviewer runs only on Ticket sorter.",
        });
      }),
    ),
  );

  it.effect("runs an agent within its ceiling, its models and its effort, never lowered", () =>
    withApi(({ api, threads, folders }) =>
      Effect.gen(function* () {
        const cases: ReadonlyArray<readonly [Partial<NablaThreadCreateRequest>, string]> = [
          [{ runtimeMode: "full-access" }, "runtime_mode_above_ceiling"],
          [{ model: "claude-sonnet-5-5" }, "model_not_allowed"],
          [{ effort: "low" }, "effort_not_allowed"],
          [{ target: { agentId: "isolated" } }, "agent_unavailable"],
          [
            { target: { driver: "claudeAgent", homePath: null }, model: "gpt-9" },
            "model_not_allowed",
          ],
          [
            { target: { driver: "claudeAgent", homePath: null }, effort: "max" },
            "effort_not_allowed",
          ],
          [{ target: { driver: "claudeAgent", homePath: "D:/nobody" } }, "no_matching_instance"],
        ];
        for (const [overrides, code] of cases) {
          const request = createRequest(folders, {
            target: { agentId: "code_reviewer" },
            ...overrides,
          });
          expect(yield* refusalOf(api.create(request)), code).toMatchObject({ code });
          // A refused create leaves no thread behind.
          expect(yield* threads.getThreadShell(ThreadId.make(request.threadId))).toBeNull();
        }

        const changed = createRequest(folders, {
          target: {
            destination: { agentId: "code_reviewer" },
            accountVersion: "previous",
            rosterId: "code_reviewer",
          },
        });
        expect(yield* refusalOf(api.create(changed))).toMatchObject({ code: "account_changed" });
        expect(yield* threads.getThreadShell(ThreadId.make(changed.threadId))).toBeNull();

        const agentThread = createRequest(folders, {
          target: {
            destination: { agentId: "code_reviewer" },
            accountVersion: "current",
            rosterId: "code_reviewer",
          },
          runtimeMode: "auto-accept-edits",
          effort: "high",
        });
        const face = { profile_icon: "terminal", profile_color: "blue", profile_head: "console" };
        expect(yield* api.create(agentThread)).toMatchObject({
          ...face,
          instanceId: "nabla-code_reviewer",
          model: "claude-opus-5-5",
          runtimeMode: "auto-accept-edits",
        });
        expect((yield* api.read(agentThread.threadId, readAll)).thread).toMatchObject({
          ...face,
          effort: "high",
        });
        expect((yield* api.status({ threadIds: [agentThread.threadId] })).threads[0]).toMatchObject(
          face,
        );
        expect((yield* api.create(agentThread)).replayed).toBe(true);
        const basicThread = createRequest(folders, { model: "claude-opus-5-5", effort: "low" });
        yield* api.create(basicThread);
        const selections = yield* Effect.forEach([agentThread, basicThread], (request) =>
          threads
            .getThreadShell(ThreadId.make(request.threadId))
            .pipe(Effect.map((shell) => shell?.modelSelection)),
        );
        expect(selections).toEqual([
          {
            instanceId: "nabla-code_reviewer",
            model: "claude-opus-5-5",
            options: [{ id: "effort", value: "high" }],
          },
          {
            instanceId: "claudeAgent",
            model: "claude-opus-5-5",
            options: [{ id: "effort", value: "low" }],
          },
        ]);
      }),
    ),
  );

  it.effect("works in a project's root, a linked worktree of it, a new project or Scratch", () =>
    withApi(({ api, threads, folders, bootstrapped }) =>
      Effect.gen(function* () {
        const shellOf = (threadId: string) => threads.getThreadShell(ThreadId.make(threadId));
        const inRoot = yield* api.create(createRequest(folders));
        expect((yield* shellOf(inRoot.threadId))?.worktreePath).toBeNull();

        const inLinked = yield* api.create(
          createRequest(folders, { workspace: { path: folders.linked } }),
        );
        expect(inLinked.projectId).toBe("project:repo");
        expect((yield* shellOf(inLinked.threadId))?.worktreePath).toBe(folders.linked);

        const freshRequest = createRequest(folders, { workspace: { path: folders.fresh } });
        const inFresh = yield* api.create(freshRequest);
        expect(inFresh.projectId).toBe(`${freshRequest.commandId}:project`);
        expect(bootstrapped).toEqual([
          expect.objectContaining({ workspaceRoot: folders.fresh, title: "fresh" }),
        ]);

        const inScratch = yield* api.create(
          createRequest(folders, { workspace: { scratch: true } }),
        );
        expect(inScratch.projectId).toBe(scratchProjectId);

        // A writing task gets its own checkout of the folder's branch.
        const inWorktree = yield* api.create(
          createRequest(folders, {
            workspaceStrategy: "worktree",
            message: { messageId: uuid(), text: "Make the change." },
          }),
        );
        const { runs } = yield* threads.getThreadRecords(ThreadId.make(inWorktree.threadId), [
          "runs",
        ]);
        expect(runs[0]?.workspacePreparation).toMatchObject({
          type: "worktree",
          baseRef: "main",
          startFromOrigin: false,
        });

        for (const path of [`${folders.repo}-missing`, "relative/folder"]) {
          expect(
            yield* refusalOf(api.create(createRequest(folders, { workspace: { path } }))),
            path,
          ).toMatchObject({ status: 422, code: "workspace_unusable" });
        }
      }),
    ),
  );

  const startOf = (
    { api, threads, folders }: Parameters<Parameters<typeof withApi>[0]>[0],
    message = "Make the change.",
  ) =>
    Effect.gen(function* () {
      const created = yield* api.create(
        createRequest(folders, {
          workspaceStrategy: "worktree",
          message: { messageId: uuid(), text: message },
        }),
      );
      const { runs } = yield* threads.getThreadRecords(ThreadId.make(created.threadId), ["runs"]);
      return runs[0]?.workspacePreparation;
    });

  const fetched = Effect.succeed({ commitSha: REMOTE_HEAD, remoteRefName: "origin/main" });

  it.effect("starts a new checkout from the remote that has every commit of the branch", () =>
    withApi((world) =>
      Effect.gen(function* () {
        const failed = new GitCommandError({
          operation: "fetch",
          command: "git fetch",
          cwd: world.folders.repo,
          detail: "offline",
        });
        for (const [name, remote, startFromOrigin] of [
          ["has every commit", { fetch: fetched, hasEveryCommit: true }, true],
          ["lacks a commit", { fetch: fetched, hasEveryCommit: false }, false],
          ["no such branch", { fetch: Effect.succeed(null), hasEveryCommit: true }, false],
          ["does not answer", { fetch: failed, hasEveryCommit: true }, false],
        ] as const) {
          world.setRemote(remote);
          expect(yield* startOf(world), name).toMatchObject({
            type: "worktree",
            baseRef: "main",
            startFromOrigin,
          });
        }
      }),
    ),
  );

  it.effect("starts from the local branch when the remote takes too long", () =>
    withApi((world) =>
      Effect.gen(function* () {
        const asked = yield* Deferred.make<void>();
        world.setRemote({
          fetch: Deferred.succeed(asked, undefined).pipe(Effect.andThen(Effect.never)),
          hasEveryCommit: true,
        });
        const start = yield* Effect.forkChild(startOf(world));
        yield* Deferred.await(asked);
        yield* TestClock.adjust("12 seconds");
        expect(yield* Fiber.join(start)).toMatchObject({ baseRef: "main", startFromOrigin: false });
      }),
    ),
  );

  it.effect("starts from the local branch where the person turned starting from remote off", () =>
    withApi(
      (world) =>
        Effect.gen(function* () {
          world.setRemote({ fetch: fetched, hasEveryCommit: true });
          expect(yield* startOf(world)).toMatchObject({ baseRef: "main", startFromOrigin: false });
        }),
      undefined,
      { newWorktreesStartFromOrigin: false },
    ),
  );

  it.effect("lists only visible, dated merges on active and archived shells", () =>
    withApi(({ api, folders, threads }) =>
      Effect.gen(function* () {
        const { threadId } = yield* api.create(createRequest(folders));
        const { thread } = yield* threads.getThreadRecords(ThreadId.make(threadId), ["runs"]);
        const repo = { host: "github.com", repository: "example/repo" };
        const mergedAt = "2026-11-19T10:00:41Z";
        const merged = {
          state: "merged" as const,
          mergedAt,
          syncedAt: mergedAt,
          title: "Fix it",
          headBranch: "fix",
          baseBranch: "main",
          isDraft: false,
          updatedAt: null,
        };
        const link = (number: number) => ({
          ...repo,
          number,
          url: `https://github.com/example/repo/pull/${number}`,
          source: "manual" as const,
          linkedAt: mergedAt,
          snapshot: merged,
          stack: null,
        });
        yield* writeEvents(threadId, [
          {
            type: "thread.pull-request-synced",
            payload: {
              ...thread,
              pullRequests: [
                link(1),
                { ...link(2), snapshot: { ...merged, state: "closed" } },
                { ...link(3), snapshot: { ...merged, mergedAt: null } },
                { ...link(4), source: "stack-dismissed" },
                { ...link(5), snapshot: null },
              ],
            },
          },
        ]);
        const query = { workspaceRoot: folders.repo, limit: 100 };
        const expected = [{ ...repo, number: 1, mergedAt }];
        expect((yield* api.list(query)).threads[0]?.mergedPullRequests).toEqual(expected);
        yield* api.archive(threadId, { commandId: commandId(), archived: true });
        expect((yield* api.list(query)).archivedThreads[0]?.mergedPullRequests).toEqual(expected);
      }),
    ),
  );

  it.effect("lists a project folder's threads as shells, and archives and restores one", () =>
    withApi(({ api, folders }) =>
      Effect.gen(function* () {
        const inRoot = yield* api.create(createRequest(folders, { title: "In the root" }));
        const inLinked = yield* api.create(
          createRequest(folders, {
            title: "In the linked worktree",
            workspace: { path: folders.linked },
          }),
        );
        const withAgent = yield* api.create(
          createRequest(folders, {
            title: "Agent's",
            sender: "nabla",
            target: { agentId: "code_reviewer" },
            message: { messageId: uuid(), text: "Review it." },
          }),
        );
        yield* api.create(createRequest(folders, { workspace: { path: folders.fresh } }));

        const listed = yield* api.list({ workspaceRoot: folders.repo, limit: 100 });
        expect(listed).toMatchObject({
          workspaceRoot: folders.repo,
          projectId: "project:repo",
          archivedThreads: [],
          truncated: false,
        });
        expect(listed.threads.map((row) => row.threadId).toSorted()).toEqual(
          [inRoot.threadId, inLinked.threadId, withAgent.threadId].toSorted(),
        );
        const rowOf = (threadId: string) =>
          listed.threads.find((row) => row.threadId === threadId)!;
        expect(rowOf(inRoot.threadId)).toMatchObject({
          title: "In the root",
          workspacePath: folders.repo,
          instanceId: "claudeAgent",
          driver: "claudeAgent",
          agentId: null,
          model: "claude-opus-5-5",
          status: "idle",
          latestRunId: null,
          activeRunId: null,
          pendingRequest: false,
          archived: false,
          createdBy: "user",
          creationSource: "server",
        });
        expect(rowOf(inLinked.threadId)).toMatchObject({
          workspacePath: folders.linked,
          projectPath: folders.repo,
        });
        expect(rowOf(withAgent.threadId)).toMatchObject({
          profile_icon: "terminal",
          profile_color: "blue",
          profile_head: "console",
          instanceId: "nabla-code_reviewer",
          agentId: "code_reviewer",
          createdBy: "system",
          latestRunId: withAgent.runId,
        });
        // A shell carries no message text.
        expect(Object.keys(rowOf(withAgent.threadId))).not.toContain("text");
        expect(JSON.stringify(listed)).not.toContain("Review it.");

        // A linked worktree lists only the threads working there; other folders list nothing.
        const linked = yield* api.list({ workspaceRoot: folders.linked, limit: 100 });
        expect(linked.projectId).toBe("project:repo");
        expect(linked.threads.map((row) => row.threadId)).toEqual([inLinked.threadId]);
        for (const workspaceRoot of [folders.plain, `${folders.repo}-missing`]) {
          expect(yield* api.list({ workspaceRoot, limit: 100 }), workspaceRoot).toEqual({
            workspaceRoot,
            projectId: null,
            threads: [],
            archivedThreads: [],
            truncated: false,
          });
        }
        const page = yield* api.list({ workspaceRoot: folders.repo, limit: 1 });
        expect([page.threads.length, page.truncated]).toEqual([1, true]);

        const groups = [[folders.repo, folders.linked], [folders.linked], [folders.plain]];
        const before = yield* api.counts({ groups });
        expect(before.counts.map((count) => count.total)).toEqual([3, 1, 0]);
        expect(before.counts[0]?.lastActivityAt).toBe(listed.threads[0]?.lastActivityAt);
        expect(yield* api.lookup(inRoot.threadId, [folders.linked])).toBeNull();
        expect(yield* api.lookup(inLinked.threadId, [folders.linked])).toEqual(
          rowOf(inLinked.threadId),
        );

        const archiveId = commandId();
        expect(
          yield* api.archive(inRoot.threadId, { commandId: archiveId, archived: true }),
        ).toEqual({ threadId: inRoot.threadId, archived: true, replayed: false });
        expect((yield* api.counts({ groups })).counts[0]?.total).toBe(2);
        expect(yield* api.lookup(inRoot.threadId, [folders.repo])).toMatchObject({
          archived: true,
        });
        const afterArchive = yield* api.list({ workspaceRoot: folders.repo, limit: 100 });
        expect(afterArchive.threads.map((row) => row.threadId)).not.toContain(inRoot.threadId);
        expect(afterArchive.archivedThreads).toEqual([
          expect.objectContaining({ threadId: inRoot.threadId, archived: true }),
        ]);
        // A retry replays; archiving an archived thread changes nothing.
        expect(
          yield* api.archive(inRoot.threadId, { commandId: archiveId, archived: true }),
        ).toEqual({ threadId: inRoot.threadId, archived: true, replayed: true });
        expect(
          yield* api.archive(inRoot.threadId, { commandId: commandId(), archived: true }),
        ).toEqual({ threadId: inRoot.threadId, archived: true, replayed: false });
        // An archived thread takes no message until it is restored.
        expect(
          yield* refusalOf(
            api.send(inRoot.threadId, {
              commandId: commandId(),
              messageId: uuid(),
              sender: "person",
              text: "Again.",
              mode: "auto",
            }),
          ),
        ).toMatchObject({ status: 409, code: "thread_archived" });

        expect(
          yield* api.archive(inRoot.threadId, { commandId: commandId(), archived: false }),
        ).toEqual({ threadId: inRoot.threadId, archived: false, replayed: false });
        const restored = yield* api.list({ workspaceRoot: folders.repo, limit: 100 });
        expect(restored.threads.map((row) => row.threadId)).toContain(inRoot.threadId);
        expect(restored.archivedThreads).toEqual([]);

        // The first command's id names an archive, not a restore.
        expect(
          yield* refusalOf(api.archive(inRoot.threadId, { commandId: archiveId, archived: false })),
        ).toMatchObject({ status: 409, code: "command_reused" });
        expect(
          yield* refusalOf(api.archive("thread-gone", { commandId: commandId(), archived: true })),
        ).toMatchObject({ status: 404, code: "thread_not_found" });
      }),
    ),
  );

  it.effect(
    "settles an idle thread once per commandId and rejects reused ids or missing threads",
    () =>
      withApi(({ api, threads, folders }) =>
        Effect.gen(function* () {
          const first = yield* api.create(
            createRequest(folders, { message: { messageId: uuid(), text: "Round one." } }),
          );
          const firstId = ThreadId.make(first.threadId);
          const [run] = (yield* threads.getThreadRecords(firstId, ["runs"])).runs;
          yield* writeEvents(first.threadId, [
            {
              type: "run.updated",
              payload: { ...run!, status: "completed", completedAt: yield* DateTime.now },
            },
          ]);

          const settleId = commandId();
          expect(yield* api.settle(first.threadId, { commandId: settleId })).toEqual({
            threadId: first.threadId,
            settled: true,
            replayed: false,
          });
          const settledShell = yield* threads.getThreadShell(firstId);
          expect(settledShell?.settledOverride).toBe("settled");
          expect(settledShell?.settledAt).not.toBeNull();

          // A retry with the same commandId replays without touching settledAt.
          yield* TestClock.adjust("5 minutes");
          expect(yield* api.settle(first.threadId, { commandId: settleId })).toEqual({
            threadId: first.threadId,
            settled: true,
            replayed: true,
          });
          expect((yield* threads.getThreadShell(firstId))?.settledAt).toEqual(
            settledShell?.settledAt,
          );

          // A fresh commandId on an already settled thread does nothing and answers settled: false.
          const secondSettleId = commandId();
          expect(yield* api.settle(first.threadId, { commandId: secondSettleId })).toEqual({
            threadId: first.threadId,
            settled: false,
            replayed: false,
          });
          const afterAgain = yield* threads.getThreadShell(firstId);
          expect(afterAgain?.settledAt).toEqual(settledShell?.settledAt);
          expect(afterAgain?.updatedAt).toEqual(settledShell?.updatedAt);

          // Reusing a settled commandId on another thread or for another command is 409 command_reused.
          const other = yield* api.create(createRequest(folders, { title: "Other" }));
          expect(
            yield* refusalOf(api.settle(other.threadId, { commandId: settleId })),
          ).toMatchObject({ status: 409, code: "command_reused" });
          expect(
            yield* refusalOf(api.archive(first.threadId, { commandId: settleId, archived: true })),
          ).toMatchObject({ status: 409, code: "command_reused" });

          // Unknown and deleted threads are 404 thread_not_found.
          expect(
            yield* refusalOf(api.settle("thread-gone", { commandId: commandId() })),
          ).toMatchObject({ status: 404, code: "thread_not_found" });
          yield* threads.dispatch({
            type: "thread.delete",
            commandId: CommandId.make(commandId()),
            threadId: ThreadId.make(other.threadId),
          });
          expect(
            yield* refusalOf(api.settle(other.threadId, { commandId: commandId() })),
          ).toMatchObject({ status: 404, code: "thread_not_found" });
        }),
      ),
  );

  it.effect("leaves threads a person is holding untouched and answers settled: false", () =>
    withApi(({ api, threads, folders, beforeNextSettle }) =>
      Effect.gen(function* () {
        const makeIdle = (title: string) =>
          Effect.gen(function* () {
            const created = yield* api.create(
              createRequest(folders, { title, message: { messageId: uuid(), text: title } }),
            );
            const id = ThreadId.make(created.threadId);
            const [run] = (yield* threads.getThreadRecords(id, ["runs"])).runs;
            yield* writeEvents(created.threadId, [
              {
                type: "run.updated",
                payload: { ...run!, status: "completed", completedAt: yield* DateTime.now },
              },
            ]);
            return { threadId: created.threadId, id, run: run! };
          });

        // 1. Running turn.
        const running = yield* api.create(
          createRequest(folders, {
            title: "Running",
            message: { messageId: uuid(), text: "Still working." },
          }),
        );
        const runningId = ThreadId.make(running.threadId);
        expect(yield* api.settle(running.threadId, { commandId: commandId() })).toEqual({
          threadId: running.threadId,
          settled: false,
          replayed: false,
        });
        expect((yield* threads.getThreadShell(runningId))?.settledOverride).toBeNull();

        // 2. Queued turn — including an automatic routine-queued run that thread.settle would cancel.
        const queued = yield* api.create(
          createRequest(folders, {
            title: "Queued",
            message: { messageId: uuid(), text: "First round." },
          }),
        );
        const queuedId = ThreadId.make(queued.threadId);
        const sentQueued = yield* api.send(queued.threadId, {
          commandId: commandId(),
          messageId: uuid(),
          sender: "person",
          text: "Queued follow-up.",
          mode: "queue",
          routine: { id: "tidy-up" },
        });
        const [firstRun, secondRun] = (yield* threads.getThreadRecords(queuedId, ["runs"])).runs;
        expect(secondRun?.id).toBe(sentQueued.runId);
        yield* writeEvents(queued.threadId, [
          {
            type: "run.updated",
            payload: { ...firstRun!, status: "failed", completedAt: yield* DateTime.now },
          },
          {
            type: "run.updated",
            payload: { ...secondRun!, status: "queued", queueHeld: true },
          },
        ]);
        expect(yield* api.settle(queued.threadId, { commandId: commandId() })).toEqual({
          threadId: queued.threadId,
          settled: false,
          replayed: false,
        });
        const queuedAfter = yield* threads.getThreadRecords(queuedId, ["runs"]);
        expect(queuedAfter.thread.settledOverride).toBeNull();
        expect(queuedAfter.runs.find((r) => r.id === secondRun!.id)?.status).toBe("queued");

        // 3a. Waiting for a person's approval (live request).
        const approval = yield* makeIdle("Approval");
        yield* writeEvents(approval.threadId, [
          {
            type: "runtime-request.updated",
            payload: yield* pendingRequest("req:approval", "command", {
              type: "live",
              providerSessionId: ProviderSessionId.make("session-1"),
            }),
          },
        ]);
        expect(yield* api.settle(approval.threadId, { commandId: commandId() })).toEqual({
          threadId: approval.threadId,
          settled: false,
          replayed: false,
        });
        const approvalAfter = yield* threads.getThreadRecords(approval.id, ["runtimeRequests"]);
        expect(approvalAfter.thread.settledOverride).toBeNull();
        expect(approvalAfter.runtimeRequests[0]?.status).toBe("pending");

        // 3b. Waiting for a person's answer (async user_input question, which thread.settle would cancel).
        const question = yield* makeIdle("Question");
        yield* writeEvents(question.threadId, [
          {
            type: "runtime-request.updated",
            payload: yield* pendingRequest("req:question", "user_input", { type: "message" }),
          },
        ]);
        expect(yield* api.settle(question.threadId, { commandId: commandId() })).toEqual({
          threadId: question.threadId,
          settled: false,
          replayed: false,
        });
        const questionAfter = yield* threads.getThreadRecords(question.id, ["runtimeRequests"]);
        expect(questionAfter.thread.settledOverride).toBeNull();
        expect(questionAfter.runtimeRequests[0]?.status).toBe("pending");

        // 3c. Waiting for a delegated subagent's approval.
        const lead = yield* makeIdle("Lead");
        const memberId = ThreadId.make("thread:member-settle");
        const leadThread = (yield* threads.getThreadRecords(lead.id, ["runs"])).thread;
        yield* writeEvents(memberId, [
          {
            type: "thread.created",
            payload: {
              ...leadThread,
              id: memberId,
              title: "Member",
              lineage: {
                rootThreadId: lead.id,
                parentThreadId: lead.id,
                relationshipToParent: "subagent",
              },
            },
          },
          {
            type: "runtime-request.updated",
            payload: yield* pendingRequest("req:member-approval", "command", {
              type: "live",
              providerSessionId: ProviderSessionId.make("session-2"),
            }),
          },
        ]);
        expect(yield* api.settle(lead.threadId, { commandId: commandId() })).toEqual({
          threadId: lead.threadId,
          settled: false,
          replayed: false,
        });
        expect((yield* threads.getThreadShell(lead.id))?.settledOverride).toBeNull();

        // 4. Pinned by the person.
        const pinned = yield* makeIdle("Pinned");
        yield* threads.dispatch({
          type: "thread.pin",
          commandId: CommandId.make(commandId()),
          threadId: pinned.id,
        });
        const pinnedBefore = yield* threads.getThreadShell(pinned.id);
        expect(pinnedBefore?.pinnedAt).not.toBeNull();
        expect(yield* api.settle(pinned.threadId, { commandId: commandId() })).toEqual({
          threadId: pinned.threadId,
          settled: false,
          replayed: false,
        });
        const pinnedAfter = yield* threads.getThreadShell(pinned.id);
        expect(pinnedAfter?.pinnedAt).toEqual(pinnedBefore?.pinnedAt);
        expect(pinnedAfter?.settledOverride).toBeNull();

        // 5. Snoozed by the person until the future; once the snooze wakes, it can settle.
        const snoozed = yield* makeIdle("Snoozed");
        const now = yield* DateTime.now;
        const wakeAt = DateTime.formatIso(DateTime.add(now, { hours: 1 }));
        yield* threads.dispatch({
          type: "thread.snooze",
          commandId: CommandId.make(commandId()),
          threadId: snoozed.id,
          snoozedUntil: wakeAt,
        });
        const snoozedBefore = yield* threads.getThreadShell(snoozed.id);
        expect(snoozedBefore?.snoozedUntil).not.toBeNull();
        expect(yield* api.settle(snoozed.threadId, { commandId: commandId() })).toEqual({
          threadId: snoozed.threadId,
          settled: false,
          replayed: false,
        });
        const snoozedAfter = yield* threads.getThreadShell(snoozed.id);
        expect(snoozedAfter?.snoozedUntil).toEqual(snoozedBefore?.snoozedUntil);
        expect(snoozedAfter?.settledOverride).toBeNull();

        yield* TestClock.adjust("2 hours");
        expect(yield* api.settle(snoozed.threadId, { commandId: commandId() })).toEqual({
          threadId: snoozed.threadId,
          settled: true,
          replayed: false,
        });
        expect((yield* threads.getThreadShell(snoozed.id))?.settledOverride).toBe("settled");

        // 5b. Brought back from Settled by the person.
        yield* threads.dispatch({
          type: "thread.unsettle",
          commandId: CommandId.make(commandId()),
          threadId: snoozed.id,
          reason: "user",
        });
        expect(yield* api.settle(snoozed.threadId, { commandId: commandId() })).toEqual({
          threadId: snoozed.threadId,
          settled: false,
          replayed: false,
        });
        expect((yield* threads.getThreadShell(snoozed.id))?.settledOverride).toBe("active");

        // 6. Archived thread: short-circuits without recording a rejected receipt.
        const archived = yield* makeIdle("Archived");
        yield* api.archive(archived.threadId, { commandId: commandId(), archived: true });
        const archivedBefore = yield* threads.getThreadShell(archived.id);
        const archivedSettleId = commandId();
        expect(yield* api.settle(archived.threadId, { commandId: archivedSettleId })).toEqual({
          threadId: archived.threadId,
          settled: false,
          replayed: false,
        });
        expect(yield* api.settle(archived.threadId, { commandId: archivedSettleId })).toEqual({
          threadId: archived.threadId,
          settled: false,
          replayed: false,
        });
        const archivedAfter = yield* threads.getThreadShell(archived.id);
        expect(archivedAfter?.archivedAt).toEqual(archivedBefore?.archivedAt);
        expect(archivedAfter?.settledOverride).toBeNull();

        // 7. A race where the engine itself refuses thread.settle reads as settled: false,
        //    and retrying that commandId replays settled: false; a concurrent delete is still 404.
        const raced = yield* makeIdle("Raced");
        const racedSettleId = commandId();
        beforeNextSettle(() =>
          api
            .send(raced.threadId, {
              commandId: commandId(),
              messageId: uuid(),
              sender: "person",
              text: "Wait, keep this open.",
              mode: "queue",
            })
            .pipe(Effect.ignore),
        );
        expect(yield* api.settle(raced.threadId, { commandId: racedSettleId })).toEqual({
          threadId: raced.threadId,
          settled: false,
          replayed: false,
        });
        expect((yield* threads.getThreadShell(raced.id))?.settledOverride).toBeNull();
        expect(yield* api.settle(raced.threadId, { commandId: racedSettleId })).toEqual({
          threadId: raced.threadId,
          settled: false,
          replayed: true,
        });

        const deletedInRace = yield* makeIdle("Deleted in race");
        beforeNextSettle(() =>
          threads
            .dispatch({
              type: "thread.delete",
              commandId: CommandId.make(commandId()),
              threadId: deletedInRace.id,
            })
            .pipe(Effect.ignore),
        );
        expect(
          yield* refusalOf(api.settle(deletedInRace.threadId, { commandId: commandId() })),
        ).toMatchObject({ status: 404, code: "thread_not_found" });
      }),
    ),
  );

  it.effect("adds no project for a writing task in a folder outside Git", () =>
    withApi(({ api, threads, folders, bootstrapped }) =>
      Effect.gen(function* () {
        const request = createRequest(folders, {
          workspace: { path: folders.plain },
          workspaceStrategy: "worktree",
          message: { messageId: uuid(), text: "Make the change." },
        });
        expect(yield* refusalOf(api.create(request))).toMatchObject({
          status: 422,
          code: "workspace_unusable",
        });
        expect(bootstrapped).toEqual([]);
        expect(yield* threads.getThreadShell(ThreadId.make(request.threadId))).toBeNull();
      }),
    ),
  );

  it.effect("checks out a detached linked worktree's own commit, not the project root's", () =>
    withApi(({ api, threads, folders }) =>
      Effect.gen(function* () {
        const created = yield* api.create(
          createRequest(folders, {
            workspace: { path: folders.linked },
            workspaceStrategy: "worktree",
            message: { messageId: uuid(), text: "Review this commit." },
          }),
        );
        expect(created.projectId).toBe("project:repo");
        const { runs } = yield* threads.getThreadRecords(ThreadId.make(created.threadId), ["runs"]);
        // `HEAD` would resolve in the project root, which has `main` checked out.
        expect(runs[0]?.workspacePreparation).toMatchObject({
          type: "worktree",
          baseRef: LINKED_HEAD,
          startFromOrigin: false,
        });
      }),
    ),
  );

  it.effect("opens a person's thread with an agent's words, held until its worktree is ready", () =>
    withApi(({ api, threads, folders }) =>
      Effect.gen(function* () {
        const opening = {
          messageId: uuid(),
          from: {
            address: "pa:dot",
            name: "Dots",
            runtimeMode: "auto-accept-edits" as const,
            interactionMode: "default" as const,
          },
          networkMessageId: "nm_01KD3H6Q2V7W8X9Y0Z1A2B3C4D",
          words: "Fix the redirect.",
        };
        const request = createRequest(folders, {
          workspaceStrategy: "worktree",
          message: opening,
        });
        const created = yield* api.create(request);
        const { thread, messages, runs } = yield* threads.getThreadRecords(
          ThreadId.make(created.threadId),
          ["messages", "runs"],
        );
        expect([thread.createdBy, thread.creationSource]).toEqual(["user", "server"]);
        // One write makes the thread, the message and the run that waits for the checkout.
        expect(runs.map((run) => [run.id, run.workspacePreparation])).toEqual([
          [created.runId, { type: "worktree", baseRef: "main", startFromOrigin: false }],
        ]);
        expect(messages).toMatchObject([
          {
            id: opening.messageId,
            createdBy: "agent",
            creationSource: "mcp",
            linkedSender: { environmentId: "nabla-network", threadId: "pa:dot", title: "Dots" },
            text: nablaNetworkMessageText({
              from: "pa:dot",
              id: opening.networkMessageId,
              words: opening.words,
            }),
          },
        ]);
        expect(yield* api.create(request)).toMatchObject({ runId: created.runId, replayed: true });

        const above = createRequest(folders, { runtimeMode: "full-access", message: opening });
        expect(yield* refusalOf(api.create(above))).toMatchObject({
          status: 409,
          code: "thread_above_sender",
        });
        expect(yield* threads.getThreadShell(ThreadId.make(above.threadId))).toBeNull();
      }),
    ),
  );

  it.effect("sends a person's and Nabla's messages with their stamps and replays a retry", () =>
    withApi(({ api, threads, taskThreads, folders }) =>
      Effect.gen(function* () {
        const { threadId } = yield* api.create(createRequest(folders));
        const personSend = {
          commandId: commandId(),
          messageId: uuid(),
          sender: "person" as const,
          text: "Look at the redirect first.",
          mode: "auto" as const,
        };
        const sent = yield* api.send(threadId, personSend);
        expect(sent).toMatchObject({ messageId: personSend.messageId, replayed: false });
        expect(yield* taskThreads.isTaskThread(ThreadId.make(threadId))).toBe(false);
        const nablaSend = {
          ...personSend,
          commandId: commandId(),
          messageId: uuid(),
          sender: "nabla" as const,
          text: "Nabla: the task's follow-up.",
          mode: "queue" as const,
        };
        const queued = yield* api.send(threadId, nablaSend);
        expect(queued.runId).not.toBe(sent.runId);
        // A thread that carries a delegated task's words is that task's from then on.
        expect(yield* taskThreads.isTaskThread(ThreadId.make(threadId))).toBe(true);

        const { messages } = yield* threads.getThreadRecords(ThreadId.make(threadId), ["messages"]);
        expect(
          messages.map((message) => [message.id, message.createdBy, message.creationSource]),
        ).toEqual([
          [personSend.messageId, "user", "server"],
          [nablaSend.messageId, "system", "server"],
        ]);

        expect(yield* api.send(threadId, personSend)).toMatchObject({
          runId: sent.runId,
          replayed: true,
        });
        const other = yield* api.create(createRequest(folders));
        const refusals: ReadonlyArray<readonly [string, typeof personSend, string]> = [
          [other.threadId, personSend, "command_reused"],
          ["thread-gone", { ...personSend, commandId: commandId() }, "thread_not_found"],
          [threadId, { ...personSend, commandId: commandId(), text: "  " }, "invalid_request"],
        ];
        for (const [target, send, code] of refusals) {
          expect(yield* refusalOf(api.send(target, send)), code).toMatchObject({ code });
        }
      }),
    ),
  );

  it.effect("keeps which Routine sent a message and starts the new session it asks for", () =>
    withApi(({ api, threads, taskThreads, folders }) =>
      Effect.gen(function* () {
        const opening = { messageId: uuid(), text: "Check the build.", routine: { id: "nightly" } };
        const request = createRequest(folders, { message: opening });
        const { threadId } = yield* api.create(request);
        const again = {
          commandId: commandId(),
          messageId: uuid(),
          sender: "person" as const,
          text: opening.text,
          mode: "queue" as const,
          routine: opening.routine,
        };
        const sent = yield* api.send(threadId, again);
        const fresh = {
          ...again,
          commandId: commandId(),
          messageId: uuid(),
          routine: { ...opening.routine, freshSession: true },
        };
        yield* api.send(threadId, fresh);

        const { messages, runs } = yield* threads.getThreadRecords(ThreadId.make(threadId), [
          "messages",
          "runs",
        ]);
        expect(
          messages.map((message) => [
            message.createdBy,
            message.creationSource,
            message.scheduledTaskId,
          ]),
        ).toEqual(Array.from({ length: 3 }, () => ["user", "server", "nabla-routine:nightly"]));
        expect(runs.map((run) => [run.userMessageId, run.freshContext === true])).toEqual([
          [opening.messageId, false],
          [again.messageId, false],
          [fresh.messageId, true],
        ]);
        expect(yield* taskThreads.isTaskThread(ThreadId.make(threadId))).toBe(false);
        expect(yield* api.send(threadId, again)).toMatchObject({
          runId: sent.runId,
          replayed: true,
        });

        // The words of a delegated task are Nabla's, never a Routine's.
        const task = {
          ...again,
          commandId: commandId(),
          messageId: uuid(),
          sender: "nabla" as const,
        };
        const taskThread = createRequest(folders, { message: opening, sender: "nabla" });
        const refusal = { status: 400, code: "invalid_request" };
        expect(yield* refusalOf(api.send(threadId, task))).toMatchObject(refusal);
        expect(yield* refusalOf(api.create(taskThread))).toMatchObject(refusal);
        expect(yield* threads.getThreadShell(ThreadId.make(taskThread.threadId))).toBeNull();
        expect(yield* taskThreads.isTaskThread(ThreadId.make(threadId))).toBe(false);
      }),
    ),
  );

  it.effect("brings a run's result back as background work, behind the turn that is running", () =>
    withApi(({ api, threads, taskThreads, folders }) =>
      Effect.gen(function* () {
        const { threadId } = yield* api.create(createRequest(folders));
        const result = {
          commandId: commandId(),
          messageId: uuid(),
          sender: "run" as const,
          text: "The swarm finished. Its answer: 40 of 40 lemmas are proved.",
          notice: { outcome: "completed" as const, summary: "Lean proofs · finished" },
        };
        const started = yield* api.send(threadId, result);
        expect(started).toMatchObject({
          messageId: result.messageId,
          delivery: "started",
          replayed: false,
        });
        const failed = {
          ...result,
          commandId: commandId(),
          messageId: uuid(),
          notice: { outcome: "failed" as const, summary: "Lean proofs · stopped by an error" },
        };
        expect(yield* api.send(threadId, failed)).toMatchObject({ delivery: "queued" });

        const { messages, turnItems } = yield* threads.getThreadRecords(ThreadId.make(threadId), [
          "messages",
          "turnItems",
        ]);
        expect(
          messages.map((message) => [
            message.createdBy,
            message.creationSource,
            message.notification,
          ]),
        ).toEqual(
          [result, failed].map(({ notice }) => [
            "agent",
            "server",
            { source: { kind: "background_task" }, ...notice },
          ]),
        );
        // The person sees one line, never the words meant for the agent as if someone typed them.
        expect(turnItems.map((item) => item.type)).toEqual(["notification"]);
        expect(turnItems[0]).toMatchObject(result.notice);
        expect(yield* taskThreads.isTaskThread(ThreadId.make(threadId))).toBe(false);

        expect(yield* api.send(threadId, result)).toMatchObject({
          runId: started.runId,
          replayed: true,
        });
        yield* api.archive(threadId, { commandId: commandId(), archived: true });
        const late = { ...result, commandId: commandId(), messageId: uuid() };
        const refusals: ReadonlyArray<readonly [string, typeof result, string]> = [
          [threadId, late, "thread_archived"],
          ["thread-gone", late, "thread_not_found"],
          [threadId, { ...late, text: " " }, "invalid_request"],
        ];
        for (const [target, send, code] of refusals) {
          expect(yield* refusalOf(api.send(target, send)), code).toMatchObject({ code });
        }
      }),
    ),
  );

  it.effect("hands one agent's words to another's thread, linked back to their sender", () =>
    withApi(({ api, threads, taskThreads, folders }) =>
      Effect.gen(function* () {
        const sender = yield* api.create(createRequest(folders, { title: "Reviewer" }));
        const target = yield* api.create(createRequest(folders));
        const fromThread = {
          commandId: commandId(),
          messageId: uuid(),
          sender: "agent" as const,
          from: { threadId: sender.threadId },
          networkMessageId: "nm_01KD3H6Q2V7W8X9Y0Z1A2B3C4D",
          text: "/clear drops the query string.",
          mode: "auto" as const,
        };
        const started = yield* api.send(target.threadId, fromThread);
        expect(started).toMatchObject({ messageId: fromThread.messageId, delivery: "started" });
        const fromAssistant = {
          ...fromThread,
          commandId: commandId(),
          messageId: uuid(),
          from: {
            address: "pa:claude-duet",
            name: "Claude Duet",
            runtimeMode: "full-access" as const,
            interactionMode: "default" as const,
          },
          networkMessageId: "nm_01KD3H6Q2V7W8X9Y0Z1A2B3C4E",
          inReplyTo: "nm_01KD3H6Q2V7W8X9Y0Z1A2B3C4F",
          mode: "queue" as const,
        };
        yield* api.send(target.threadId, fromAssistant);

        const { messages } = yield* threads.getThreadRecords(ThreadId.make(target.threadId), [
          "messages",
        ]);
        expect(
          messages.map((message) => ({
            id: message.id,
            stamp: [message.createdBy, message.creationSource],
            senderThreadId: message.senderThreadId,
            linkedSender: message.linkedSender,
            text: message.text,
          })),
        ).toEqual([
          {
            id: fromThread.messageId,
            stamp: ["agent", "mcp"],
            senderThreadId: sender.threadId,
            linkedSender: undefined,
            // Framed, so the recipient reads another agent's words and never runs them as a command.
            text: nablaNetworkMessageText({
              from: `thread:${sender.threadId}`,
              id: fromThread.networkMessageId,
              words: fromThread.text,
            }),
          },
          {
            id: fromAssistant.messageId,
            stamp: ["agent", "mcp"],
            senderThreadId: undefined,
            linkedSender: {
              environmentId: "nabla-network",
              threadId: "pa:claude-duet",
              title: "Claude Duet",
            },
            text: nablaNetworkMessageText({
              from: "pa:claude-duet",
              id: fromAssistant.networkMessageId,
              inReplyTo: fromAssistant.inReplyTo,
              words: fromAssistant.text,
            }),
          },
        ]);
        // Another agent's words make neither thread a delegated task's.
        for (const { threadId } of [sender, target]) {
          expect(yield* taskThreads.isTaskThread(ThreadId.make(threadId))).toBe(false);
        }
      }),
    ),
  );

  it.effect("starts no thread above its sender, except with an answer it asked for", () =>
    withApi(({ api, taskThreads, folders }) =>
      Effect.gen(function* () {
        const narrow = yield* api.create(createRequest(folders));
        const planning = yield* api.create(createRequest(folders, { interactionMode: "plan" }));
        const wide = yield* api.create(createRequest(folders, { runtimeMode: "full-access" }));
        const task = yield* api.create(createRequest(folders, { sender: "nabla" }));
        const message = (from: string, extra: { readonly answer?: boolean } = {}) => ({
          commandId: commandId(),
          messageId: uuid(),
          sender: "agent" as const,
          from: { threadId: from },
          networkMessageId: "nm_01KD3H6Q2V7W8X9Y0Z1A2B3C4D",
          text: "Can you check this?",
          mode: "auto" as const,
          ...extra,
        });
        const refusals: ReadonlyArray<readonly [string, string, string]> = [
          [narrow.threadId, wide.threadId, "thread_above_sender"],
          [planning.threadId, narrow.threadId, "thread_above_sender"],
          // A connection steers a delegated task: nothing goes in, and it starts nothing else.
          [wide.threadId, task.threadId, "thread_reserved"],
          [task.threadId, narrow.threadId, "sender_unavailable"],
          ["thread-gone", narrow.threadId, "sender_unavailable"],
          [narrow.threadId, narrow.threadId, "invalid_request"],
        ];
        for (const [from, to, code] of refusals) {
          expect(yield* refusalOf(api.send(to, message(from))), code).toMatchObject({ code });
        }
        const assistant = {
          ...message(narrow.threadId),
          from: {
            address: "pa:muse",
            name: "Muse",
            runtimeMode: "auto-accept-edits" as const,
            interactionMode: "default" as const,
          },
        };
        expect(yield* refusalOf(api.send(wide.threadId, assistant))).toMatchObject({
          status: 409,
          code: "thread_above_sender",
        });

        const down = message(wide.threadId);
        expect(yield* api.send(narrow.threadId, down)).toMatchObject({ delivery: "started" });
        const answer = message(narrow.threadId, { answer: true });
        const answered = yield* api.send(wide.threadId, answer);
        expect(answered).toMatchObject({ delivery: "started", replayed: false });
        // A retry answers as the first call did, even once the sender may start nothing.
        yield* taskThreads.mark(ThreadId.make(narrow.threadId));
        expect(yield* api.send(wide.threadId, answer)).toMatchObject({
          runId: answered.runId,
          replayed: true,
        });
      }),
    ),
  );

  it.effect("lists the threads other agents may message, in every project", () =>
    withApi(({ api, folders }) =>
      Effect.gen(function* () {
        const first = yield* api.create(
          createRequest(folders, { title: "First", workspace: { path: folders.linked } }),
        );
        yield* api.create(createRequest(folders, { sender: "nabla", title: "A task" }));
        const archived = yield* api.create(createRequest(folders, { title: "Archived" }));
        yield* api.archive(archived.threadId, { commandId: commandId(), archived: true });
        const other = yield* api.create(
          createRequest(folders, {
            title: "Another project",
            workspace: { path: folders.fresh },
            runtimeMode: "full-access",
          }),
        );
        const { threads: open, truncated } = yield* api.open(10);
        expect(truncated).toBe(false);
        expect(open.map((row) => row.threadId).toSorted()).toEqual(
          [first.threadId, other.threadId].toSorted(),
        );
        expect(open.find((row) => row.threadId === first.threadId)).toMatchObject({
          workspacePath: folders.linked,
          projectPath: folders.repo,
        });
        expect(open.find((row) => row.threadId === other.threadId)).toMatchObject({
          title: "Another project",
          workspacePath: folders.fresh,
          projectPath: folders.fresh,
          instanceId: "claudeAgent",
          driver: "claudeAgent",
          status: "idle",
          runtimeMode: "full-access",
          interactionMode: "default",
        });
        const cut = yield* api.open(1);
        expect(cut.threads).toHaveLength(1);
        expect(cut.truncated).toBe(true);
      }),
    ),
  );

  it.effect("batches the last 20 run summaries without losing an older active run", () =>
    withApi(({ api, threads, folders }) =>
      Effect.gen(function* () {
        const first = yield* api.create(
          createRequest(folders, { message: { messageId: uuid(), text: "Start" } }),
        );
        const other = yield* api.create(createRequest(folders));
        const { runs } = yield* threads.getThreadRecords(ThreadId.make(first.threadId), ["runs"]);
        const queued = Array.from({ length: 25 }, (_, i) => ({
          ...runs[0]!,
          ordinal: i + 2,
          id: RunId.make(`run:queued:${i}`),
          userMessageId: MessageId.make(uuid()),
          status: "queued" as const,
        }));
        yield* writeEvents(
          first.threadId,
          queued.map((payload) => ({ type: "run.updated", payload })),
        );
        using shells = vi.spyOn(threads, "getThreadShell");
        using records = vi.spyOn(threads, "getThreadRecords");
        const batch = yield* api.status({
          threadIds: [other.threadId, first.threadId, other.threadId, "missing"],
        });
        expect(batch.missing).toEqual(["missing"]);
        expect(shells).not.toHaveBeenCalled();
        expect(records).not.toHaveBeenCalled();
        expect(batch.threads.map((row) => row.threadId)).toEqual([other.threadId, first.threadId]);
        expect(batch.threads[1]).toMatchObject({
          latestRunId: queued.at(-1)!.id,
          activeRunId: first.runId,
          runs: queued
            .slice(-20)
            .reverse()
            .map((run) => ({
              runId: run.id,
              userMessageId: run.userMessageId,
              status: "queued",
            })),
        });
      }),
    ),
  );

  it.effect("tells a message the queue holds from one that starts by itself", () =>
    withApi(({ api, threads, folders }) =>
      Effect.gen(function* () {
        const { threadId, runId } = yield* api.create(
          createRequest(folders, { message: { messageId: uuid(), text: "Start" } }),
        );
        const [first] = (yield* threads.getThreadRecords(ThreadId.make(threadId), ["runs"])).runs;
        const waiting = {
          ...first!,
          ordinal: 2,
          id: RunId.make("run:waiting"),
          userMessageId: MessageId.make(uuid()),
          status: "queued" as const,
          queueHeld: true,
        };
        const status = api
          .status({ threadIds: [threadId] })
          .pipe(Effect.map((batch) => batch.threads[0]));
        yield* writeEvents(threadId, [
          {
            type: "run.updated",
            payload: { ...first!, status: "failed", completedAt: yield* DateTime.now },
          },
          { type: "run.updated", payload: waiting },
        ]);
        expect(yield* status).toMatchObject({
          status: "failed",
          latestRunId: runId,
          activeRunId: null,
          runs: [
            { runId: waiting.id, status: "queued", held: true },
            { runId, status: "failed", held: false },
          ],
        });

        yield* writeEvents(threadId, [
          { type: "run.updated", payload: { ...waiting, queueHeld: false } },
        ]);
        expect(yield* status).toMatchObject({
          status: "queued",
          latestRunId: waiting.id,
          runs: [{ held: false }, { held: false }],
        });
      }),
    ),
  );

  it.effect("keeps complete proposals but blocks legacy fallback for registered Studio saves", () =>
    withApi(({ api, folders }) =>
      Effect.gen(function* () {
        const { threadId, runId } = yield* api.create(
          createRequest(folders, { message: { messageId: uuid(), text: "Add a tool." } }),
        );
        const suggestion = {
          type: "capability_suggestion",
          version: 1,
          id: "proposal",
          reason: "Repeated work",
          question: "Add it?",
          items: [
            {
              kind: "tool",
              mode: "attach",
              id: "parts",
              title: "Parts",
              description: "Read parts.",
              icon: "wrench",
              status: "pending",
            },
            {
              kind: "skill",
              mode: "attach",
              id: "review",
              title: "Review",
              description: "Review parts.",
              icon: "book",
              status: "pending",
            },
            {
              kind: "plugin",
              mode: "attach",
              id: "catalog",
              title: "Catalog",
              description: "Read the catalog.",
              icon: "plug",
              provider: "mcp",
              status: "pending",
            },
          ],
        };
        yield* writeEvents(threadId, [
          {
            type: "turn-item.updated",
            payload: {
              ...(yield* itemBase(threadId, runId as RunId, "item:proposal", 10)),
              type: "assistant_message",
              messageId: MessageId.make("message:proposal"),
              text: ["```nabla-capability", JSON.stringify(suggestion), "```"].join("\n"),
              streaming: false,
            },
          },
        ]);
        const full = yield* api.read(threadId, readAll);
        expect(
          full.items.find((item) => item.messageId === "message:proposal")?.suggestion,
        ).toEqual(suggestion);
        expect(
          full.items.find((item) => item.messageId === "message:proposal")?.capabilityCards,
        ).toEqual([
          {
            id: "parts",
            kind: "tool_add",
            title: "Parts",
            subtitle: "Read parts.",
            icon: "wrench",
            mode: "attach",
            action: "unsupported",
            status: "pending",
          },
          {
            id: "review",
            kind: "skill_add",
            title: "Review",
            subtitle: "Review parts.",
            icon: "book",
            mode: "attach",
            action: "unsupported",
            status: "pending",
          },
          {
            id: "catalog",
            kind: "plugin_add",
            title: "Catalog",
            subtitle: "Read the catalog.",
            icon: "plug",
            mode: "attach",
            action: "capability",
            status: "pending",
          },
        ]);
        const cut = yield* api.read(threadId, { ...readAll, maxCharsPerItem: 20 });
        expect(cut.items.some((item) => item.suggestion || item.capabilityCards)).toBe(false);
      }),
    ),
  );

  it.effect("projects accepted builder calls in headless activity without leaking the plan", () =>
    withApi(({ api, folders }) =>
      Effect.gen(function* () {
        const { threadId, runId } = yield* api.create(
          createRequest(folders, { message: { messageId: uuid(), text: "Plan a workflow." } }),
        );
        const input = {
          id: "review",
          name: "Review",
          description: "Review changes.",
          steps: [{ id: "first", agent: "editor", name: "Inspect", task: "Read the diff." }],
        };
        yield* writeEvents(threadId, [
          {
            type: "turn-item.updated",
            payload: {
              ...(yield* itemBase(threadId, runId as RunId, "item:build", 10)),
              type: "dynamic_tool",
              toolName: "nabla-engine.nabla_build_workflow",
              input,
              output: { shown: true, next: "Wait." },
            },
          },
        ]);
        const activity = { ...readAll, view: "activity" as const };
        const full = yield* api.read(threadId, activity);
        expect(full.items.flatMap((item) => item.capabilityCards ?? [])).toEqual([
          {
            id: "review",
            title: "Review",
            kind: "workflow_create",
            mode: "create",
            icon: "workflow",
            action: "save_structure",
            status: "pending",
          },
        ]);
        const cut = yield* api.read(threadId, { ...activity, maxCharsPerItem: 20 });
        expect(cut.items.some((item) => item.capabilityCards)).toBe(false);
      }),
    ),
  );

  it.effect("reads a run's final answer and the requests waiting for a person", () =>
    withApi(({ api, folders }) =>
      Effect.gen(function* () {
        const created = yield* api.create(
          createRequest(folders, { message: { messageId: uuid(), text: "Review the diff." } }),
        );
        const { threadId } = created;
        const runId = created.runId as RunId;
        const longAnswer = `${"한".repeat(12_000)}tail`;
        const longCommand = `pnpm build ${"한".repeat(1_970)}`;
        yield* writeEvents(threadId, [
          {
            type: "turn-item.updated",
            payload: {
              ...(yield* itemBase(threadId, runId, "item:draft", 10)),
              type: "assistant_message",
              messageId: MessageId.make("message:draft"),
              text: "A first draft.",
              streaming: false,
            },
          },
          {
            type: "turn-item.updated",
            payload: {
              ...(yield* itemBase(threadId, runId, "item:final", 11)),
              type: "assistant_message",
              messageId: MessageId.make("message:final"),
              text: longAnswer,
              streaming: false,
            },
          },
          {
            type: "runtime-request.updated",
            payload: yield* pendingRequest("request:command", "command", {
              type: "live",
              providerSessionId: ProviderSessionId.make("session-1"),
            }),
          },
          {
            type: "turn-item.updated",
            payload: {
              ...(yield* itemBase(threadId, runId, "item:approval", 12, "request:command")),
              status: "running",
              type: "approval_request",
              requestId: RuntimeRequestId.make("request:command"),
              requestKind: "command",
              prompt: longCommand,
              reason: "The build needs the network.",
              cwd: "/work/site",
            },
          },
          {
            type: "runtime-request.updated",
            payload: yield* pendingRequest("request:question", "user_input", { type: "message" }),
          },
          {
            type: "turn-item.updated",
            payload: {
              ...(yield* itemBase(threadId, runId, "item:question", 13, "request:question")),
              status: "running",
              type: "user_input_request",
              requestId: RuntimeRequestId.make("request:question"),
              questions: [
                {
                  id: "folder",
                  header: "Folder",
                  question: "Which folder holds the redirect?",
                  options: [
                    { label: "src", description: "The app source" },
                    { label: "The API", description: "The server", value: "backend/api" },
                  ],
                },
              ],
              responseMode: "message",
            },
          },
          {
            type: "runtime-request.updated",
            payload: yield* pendingRequest("request:preview", "user_input", { type: "message" }),
          },
          {
            type: "turn-item.updated",
            payload: {
              ...(yield* itemBase(threadId, runId, "item:preview", 14, "request:preview")),
              status: "running",
              type: "user_input_request",
              requestId: RuntimeRequestId.make("request:preview"),
              questions: [
                {
                  id: "layout",
                  header: "Layout",
                  question: "Which layout?",
                  options: [{ label: "Wide", description: "One row", preview: "[ a ][ b ]" }],
                },
              ],
              responseMode: "message",
            },
          },
          {
            type: "runtime-request.updated",
            payload: yield* pendingRequest("request:auth", "auth_refresh", { type: "message" }),
          },
        ]);

        const view = yield* api.read(threadId, { ...readAll, maxCharsPerItem: 20 });
        expect(view.runs).toEqual([
          expect.objectContaining({
            runId,
            ordinal: 1,
            createdBy: "user",
            finalText: "한".repeat(12_000),
            finalTextTruncated: true,
          }),
        ]);
        expect(view.items.find((item) => item.type === "assistant_message")).toMatchObject({
          runId,
          text: "A first draft.",
          textTruncated: false,
        });
        // Oldest first; these came at the same moment, so by id.
        expect(view.pendingRequests).toEqual([
          expect.objectContaining({
            requestId: "request:auth",
            runId: null,
            kind: "auth_refresh",
            title: "Sign-in needed",
            detail: "",
            answer: "none",
          }),
          expect.objectContaining({
            requestId: "request:command",
            runId,
            kind: "command",
            status: "pending",
            title: "Command approval",
            detail: `${longCommand}\nReason: The build…`,
            createdAt: "1970-01-01T00:00:00.000Z",
            answer: "approve",
            questions: [],
          }),
          expect.objectContaining({
            requestId: "request:preview",
            answer: "questions",
            questions: [],
          }),
          expect.objectContaining({
            requestId: "request:question",
            runId,
            kind: "user_input",
            title: "Folder",
            detail: "Which folder holds the redirect?",
            answer: "questions",
            questions: [
              {
                id: "folder",
                header: "Folder",
                question: "Which folder holds the redirect?",
                multiSelect: false,
                options: [
                  { value: "src", label: "src", description: "The app source" },
                  { value: "backend/api", label: "The API", description: "The server" },
                ],
              },
            ],
          }),
        ]);
        expect(view.thread.pendingRequestCount).toBe(4);
        expect((yield* api.status({ threadIds: [threadId] })).threads[0]).toMatchObject({
          latestRunId: runId,
          pendingRequestCount: 4,
          pendingRequests: view.pendingRequests,
        });
        // Read on from the last item, and nothing comes twice.
        const after = yield* api.read(threadId, {
          ...readAll,
          afterPosition: view.nextPosition ?? 0,
        });
        expect(after.items).toEqual([]);
        expect(after.nextPosition).toBe(view.nextPosition);
      }),
    ),
  );

  it.effect(
    "answers a waiting question, then refuses a late answer and what only chat answers",
    () =>
      withApi(({ api, folders }) =>
        Effect.gen(function* () {
          const created = yield* api.create(
            createRequest(folders, { message: { messageId: uuid(), text: "Ask me first." } }),
          );
          const { threadId } = created;
          const runId = created.runId as RunId;
          yield* writeEvents(threadId, [
            {
              type: "runtime-request.updated",
              payload: yield* pendingRequest("request:question", "user_input", { type: "message" }),
            },
            {
              type: "turn-item.updated",
              payload: {
                ...(yield* itemBase(threadId, runId, "item:question", 20, "request:question")),
                status: "running",
                type: "user_input_request",
                requestId: RuntimeRequestId.make("request:question"),
                questions: [
                  {
                    id: "folder",
                    header: "Folder",
                    question: "Which folder?",
                    options: [{ label: "src", description: "The app source" }],
                  },
                ],
                responseMode: "message",
              },
            },
            {
              type: "runtime-request.updated",
              payload: yield* pendingRequest("request:auth", "auth_refresh", { type: "message" }),
            },
            {
              type: "runtime-request.updated",
              payload: yield* pendingRequest("request:command", "command", {
                type: "live",
                providerSessionId: ProviderSessionId.make("session-1"),
              }),
            },
          ]);

          const answer = { commandId: commandId(), answers: { folder: "src" } };
          expect(yield* api.answer(threadId, "request:question", answer)).toEqual({
            requestId: "request:question",
            status: "resolved",
          });
          // The same command again replays; another one finds the request answered.
          expect(yield* api.answer(threadId, "request:question", answer)).toEqual({
            requestId: "request:question",
            status: "resolved",
          });
          const refusals: ReadonlyArray<readonly [string, NablaThreadRequestAnswer, string]> = [
            ["request:question", { ...answer, commandId: commandId() }, "request_not_pending"],
            [
              "request:auth",
              { commandId: commandId(), decision: "accept" },
              "request_not_answerable",
            ],
            ["request:command", { commandId: commandId(), answers: { a: "b" } }, "invalid_request"],
            [
              "request:command",
              { commandId: commandId(), decision: "accept", feedback: "No." },
              "invalid_request",
            ],
            ["request:gone", { commandId: commandId(), decision: "decline" }, "request_not_found"],
          ];
          for (const [requestId, body, code] of refusals) {
            expect(yield* refusalOf(api.answer(threadId, requestId, body)), code).toMatchObject({
              code,
            });
          }
        }),
      ),
  );

  it.effect("reports what an agent it gave work to asks, and answers it there", () =>
    withApi(({ api, folders, threads }) =>
      Effect.gen(function* () {
        const { threadId } = yield* api.create(
          createRequest(folders, { message: { messageId: uuid(), text: "Have it checked." } }),
        );
        const lead = ThreadId.make(threadId);
        const { thread, runs } = yield* threads.getThreadRecords(lead, ["runs"]);
        const leadTurn = (status: OrchestrationV2Run["status"]) =>
          writeEvents(lead, [{ type: "run.updated", payload: { ...runs[0]!, status } }]);
        yield* leadTurn("running");
        const member = ThreadId.make("thread:member");
        const giveWork = (id: ThreadId, from: ThreadId, instanceId: string) =>
          writeEvents(id, [
            {
              type: "thread.created",
              payload: {
                ...thread,
                id,
                providerInstanceId: ProviderInstanceId.make(instanceId),
                lineage: {
                  parentThreadId: from,
                  relationshipToParent: "subagent",
                  rootThreadId: lead,
                },
              },
            },
          ]);
        yield* giveWork(member, lead, "nabla-code_reviewer");
        // The member hands a part on, and that agent asks too.
        const helper = ThreadId.make("thread:helper");
        yield* giveWork(helper, member, "claudeAgent");
        yield* writeEvents(member, [
          {
            type: "runtime-request.updated",
            payload: yield* pendingRequest("request:member", "command", {
              type: "live",
              providerSessionId: ProviderSessionId.make("session-1"),
            }),
          },
          {
            type: "turn-item.updated",
            payload: {
              ...(yield* itemBase(member, null, "item:member", 1, "request:member")),
              status: "running",
              type: "approval_request",
              requestId: RuntimeRequestId.make("request:member"),
              requestKind: "command",
              prompt: "how to test a pull request",
              appName: "web search",
            },
          },
        ]);
        yield* writeEvents(helper, [
          {
            type: "runtime-request.updated",
            payload: yield* pendingRequest("request:helper", "auth_refresh", { type: "message" }),
          },
        ]);
        yield* writeEvents(member, [
          {
            type: "runtime-request.updated",
            payload: yield* pendingRequest("request:question", "user_input", {
              type: "live",
              providerSessionId: ProviderSessionId.make("session-1"),
            }),
          },
        ]);

        const [status] = (yield* api.status({ threadIds: [threadId] })).threads;
        expect(status).toMatchObject({
          pendingRequestCount: 2,
          pendingRequests: [
            { requestId: "request:helper", member: { instanceId: "claudeAgent", name: null } },
            {
              requestId: "request:member",
              appName: "web search",
              detail: "how to test a pull request",
              member: { instanceId: "nabla-code_reviewer", name: "Code reviewer" },
            },
          ],
        });
        const view = yield* api.read(threadId, readAll);
        expect(view.pendingRequests).toEqual(status?.pendingRequests);
        expect(view.thread.pendingRequestCount).toBe(2);

        // The lead hears a member's question first. It waits for the person when the lead stopped.
        yield* leadTurn("completed");
        const [stopped] = (yield* api.status({ threadIds: [threadId] })).threads;
        expect(stopped?.pendingRequests.map((request) => request.requestId)).toContain(
          "request:question",
        );
        expect(stopped?.pendingRequestCount).toBe(3);
        expect((yield* api.wait(threadId, { timeoutMs: 1 })).pendingRequestCount).toBe(3);

        // The answer goes to the thread that asks; what may not be answered here is still refused.
        expect(
          yield* refusalOf(
            api.answer(threadId, "request:helper", { commandId: commandId(), decision: "accept" }),
          ),
        ).toMatchObject({ code: "request_not_answerable" });
        const { threadId: other } = yield* api.create(createRequest(folders));
        expect(
          yield* refusalOf(
            api.answer(other, "request:member", { commandId: commandId(), decision: "accept" }),
          ),
        ).toMatchObject({ code: "request_not_found" });
        expect((yield* api.status({ threadIds: [other] })).threads[0]?.pendingRequestCount).toBe(0);
      }),
    ),
  );

  it.effect("says why a run broke off, in the words of its chat", () =>
    withApi(({ api, threads, folders }) =>
      Effect.gen(function* () {
        const { threadId } = yield* api.create(
          createRequest(folders, { message: { messageId: uuid(), text: "Check the models." } }),
        );
        const { runs } = yield* threads.getThreadRecords(ThreadId.make(threadId), ["runs"]);
        const broke = (ordinal: number, failure: OrchestrationV2ProviderFailure) =>
          Effect.map(itemBase(threadId, runs[0]!.id, `item:error-${ordinal}`, ordinal), (item) => ({
            type: "turn-item.updated" as const,
            payload: { ...item, status: "failed" as const, type: "error" as const, failure },
          }));
        const turn = (status: OrchestrationV2Run["status"]) =>
          writeEvents(threadId, [{ type: "run.updated", payload: { ...runs[0]!, status } }]);
        yield* turn("running");
        yield* writeEvents(threadId, [
          yield* broke(12, {
            class: "provider_error",
            message: "The provider process exited with code 143. Check the server logs.",
            code: null,
            retryable: null,
          }),
          yield* broke(13, {
            class: "transport_error",
            message: "Claude Code process exited with code 143.",
            code: "process_exited_nonzero",
            retryable: null,
          }),
        ]);
        expect((yield* api.read(threadId, readAll)).runs[0]?.problem).toBeNull();

        yield* turn("failed");
        expect((yield* api.read(threadId, readAll)).runs[0]).toMatchObject({
          status: "failed",
          problem: "Connection lost. Try again.",
        });
      }),
    ),
  );

  it.effect("shows an answer that never reached the agent while its run goes on", () =>
    withApi(({ api, threads, folders }) =>
      Effect.gen(function* () {
        const created = yield* api.create(
          createRequest(folders, { message: { messageId: uuid(), text: "Ask me first." } }),
        );
        const { threadId } = created;
        const runId = created.runId as RunId;
        const request = yield* pendingRequest("request:question", "user_input", {
          type: "live",
          providerSessionId: ProviderSessionId.make("session-1"),
        });
        yield* writeEvents(threadId, [
          {
            type: "node.updated",
            payload: {
              id: request.nodeId,
              threadId: ThreadId.make(threadId),
              runId,
              parentNodeId: null,
              rootNodeId: request.nodeId,
              kind: "user_input_request",
              status: "completed",
              countsForRun: false,
              providerThreadId: null,
              providerTurnId: null,
              nativeItemRef: null,
              runtimeRequestId: request.id,
              checkpointScopeId: null,
              startedAt: request.createdAt,
              completedAt: request.createdAt,
            },
          },
          {
            type: "runtime-request.updated",
            payload: { ...request, status: "resolved", resolvedAt: request.createdAt },
          },
        ]);
        expect((yield* api.read(threadId, readAll)).undeliveredAnswers).toEqual([]);

        yield* threads.dispatch({
          type: "runtime-request.delivery.fail",
          commandId: CommandId.make(commandId()),
          threadId: ThreadId.make(threadId),
          requestId: request.id,
        });
        expect(yield* api.read(threadId, readAll)).toMatchObject({
          pendingRequests: [],
          undeliveredAnswers: [{ requestId: request.id, status: "undelivered", answer: "none" }],
        });
        expect((yield* api.status({ threadIds: [threadId] })).threads[0]).toMatchObject({
          pendingRequestCount: 0,
          undeliveredAnswerCount: 1,
          undeliveredAnswers: [{ requestId: request.id, status: "undelivered", answer: "none" }],
        });

        const unrelated = yield* pendingRequest("request:other", "user_input", { type: "message" });
        yield* writeEvents(threadId, [
          {
            type: "runtime-request.updated",
            payload: { ...unrelated, status: "resolved", resolvedAt: unrelated.createdAt },
          },
        ]);
        const stillFailed = (yield* api.read(threadId, readAll)).undeliveredAnswers;
        expect(stillFailed.map((answer) => answer.requestId)).toEqual([request.id]);
        expect(
          (yield* api.status({ threadIds: [threadId] })).threads[0]?.undeliveredAnswers,
        ).toEqual(stillFailed);

        yield* api.interrupt(threadId, { commandId: commandId(), stop: true });
        expect((yield* api.read(threadId, readAll)).undeliveredAnswers).toEqual([]);
        expect((yield* api.status({ threadIds: [threadId] })).threads[0]).toMatchObject({
          undeliveredAnswerCount: 0,
        });
      }),
    ),
  );

  it.effect("interrupts the running run, or stops the thread as its Stop button does", () =>
    withApi(({ api, threads, folders }) =>
      Effect.gen(function* () {
        const created = yield* api.create(
          createRequest(folders, { message: { messageId: uuid(), text: "Run a while." } }),
        );
        const interrupt = { commandId: commandId(), runId: created.runId! };
        expect(yield* api.interrupt(created.threadId, interrupt)).toEqual({
          runId: created.runId,
          status: "interrupt_requested",
        });
        // Asked again, the same command names the same run.
        expect((yield* api.interrupt(created.threadId, interrupt)).runId).toBe(created.runId);
        expect(
          yield* refusalOf(api.interrupt(created.threadId, { ...interrupt, stop: true })),
        ).toMatchObject({ code: "command_reused" });

        const stopped = yield* api.create(
          createRequest(folders, { message: { messageId: uuid(), text: "Run longer." } }),
        );
        const stop = yield* api.interrupt(stopped.threadId, {
          commandId: commandId(),
          stop: true,
          reason: "Stopped in Nabla",
        });
        expect(["interrupt_requested", "no_active_run"]).toContain(stop.status);
        const { runs } = yield* threads.getThreadRecords(ThreadId.make(stopped.threadId), ["runs"]);
        expect(ThreadManagement.latestActiveRun({ runs })).toBeUndefined();
      }),
    ),
  );

  it.effect("stops the run the caller names only while it is the one at work", () =>
    withApi(({ api, threads, folders }) =>
      Effect.gen(function* () {
        const { threadId, runId } = yield* api.create(
          createRequest(folders, { message: { messageId: uuid(), text: "Run a while." } }),
        );
        const active = threads
          .getThreadRecords(ThreadId.make(threadId), ["runs"])
          .pipe(Effect.map(({ runs }) => ThreadManagement.latestActiveRun({ runs })?.id));
        const other = { commandId: commandId(), stop: true, runId: "run:someone-else" };
        expect(yield* refusalOf(api.interrupt(threadId, other))).toMatchObject({
          code: "thread_not_interruptible",
        });
        expect(yield* active).toBe(runId);

        const named = { commandId: commandId(), stop: true, runId: runId! };
        const stopped = yield* api.interrupt(threadId, named);
        expect(stopped.runId).toBe(runId);
        expect(yield* active).toBeUndefined();
        // Asked again after the run ended, the same command still answers.
        expect((yield* api.interrupt(threadId, named)).runId).toBe(runId);
      }),
    ),
  );

  it.effect("names a folder's project as Nabla's Workspace does, never over a person's name", () =>
    withApi(({ api, folders, bootstrapped, renamed }) =>
      Effect.gen(function* () {
        // A project the call creates takes the name, trimmed.
        yield* api.create(
          createRequest(folders, {
            workspace: { path: folders.fresh },
            projectTitle: "  Web App  ",
          }),
        );
        expect(bootstrapped.at(-1)).toMatchObject({
          workspaceRoot: folders.fresh,
          title: "Web App",
        });
        // One with a bidirectional mark is ignored: the folder's name stays.
        yield* api.create(
          createRequest(folders, {
            workspace: { path: folders.plain },
            projectTitle: "Invoice‮txt.exe",
          }),
        );
        expect(bootstrapped.at(-1)).toMatchObject({ workspaceRoot: folders.plain, title: "plain" });

        // A registered project that still carries only its folder takes the name once.
        yield* api.create(createRequest(folders, { projectTitle: "Repo in Nabla" }));
        expect(renamed).toEqual([{ projectId: "project:repo", title: "Repo in Nabla" }]);
        // Now it has a name of its own, which a later call never replaces.
        yield* api.create(createRequest(folders, { projectTitle: "Something else" }));
        // A linked worktree's call names its main project the same way.
        yield* api.create(
          createRequest(folders, { workspace: { path: folders.linked }, projectTitle: "Other" }),
        );
        yield* api.create(createRequest(folders, { projectTitle: null }));
        expect(renamed).toHaveLength(1);

        expect(
          [
            "x".repeat(80),
            "x".repeat(81),
            "Line\nbreak",
            "Tab\there",
            "Rtl⁧mark",
            "   ",
            "공부 파이프라인",
            undefined,
          ].map(NablaThreadApi.projectTitleOf),
        ).toEqual([
          "x".repeat(80),
          undefined,
          undefined,
          undefined,
          undefined,
          undefined,
          "공부 파이프라인",
          undefined,
        ]);
      }),
    ),
  );

  it.effect("lists every thread whose run starts or runs, or that waits for a person", () =>
    withApi(({ api, threads, folders }) =>
      Effect.gen(function* () {
        const started = (text: string) =>
          api.create(createRequest(folders, { message: { messageId: uuid(), text } }));
        const running = yield* started("Build it.");
        const starting = yield* started("Start it.");
        const asking = yield* started("Ask first.");
        const finished = yield* started("Done already.");
        const backgrounded = yield* started("Wait on a build.");
        // A thread with no run, as Chat's own new conversations start.
        yield* api.create(createRequest(folders));
        const setRun = (threadId: string, status: OrchestrationV2Run["status"]) =>
          Effect.gen(function* () {
            const { runs } = yield* threads.getThreadRecords(ThreadId.make(threadId), ["runs"]);
            const eventSink = yield* EventSink.EventSinkV2;
            const now = yield* DateTime.now;
            yield* eventSink.write({
              events: [
                {
                  type: "run.updated",
                  id: EventId.make(`event:${(counter += 1)}`),
                  threadId: ThreadId.make(threadId),
                  driver: claude,
                  providerInstanceId: claudeDefault,
                  occurredAt: now,
                  payload: {
                    ...runs[0]!,
                    status,
                    ...(status === "completed" ? { completedAt: now } : {}),
                  },
                },
              ] as never,
            });
          });
        yield* setRun(running.threadId, "running");
        yield* setRun(starting.threadId, "starting");
        yield* setRun(asking.threadId, "waiting");
        yield* setRun(finished.threadId, "completed");
        yield* setRun(backgrounded.threadId, "waiting");
        yield* writeEvents(asking.threadId, [
          {
            type: "runtime-request.updated",
            payload: yield* pendingRequest("request:approve", "command", { type: "message" }),
          },
        ]);

        const active = yield* api.active();
        expect(active).toEqual({
          instanceId: null,
          truncated: false,
          threads: [
            // No provider took these two prompts of a person's, so a restart holds them for them.
            {
              threadId: running.threadId,
              activeRunId: running.runId,
              status: "running",
              pendingRequestCount: 0,
              resumes: false,
            },
            {
              threadId: starting.threadId,
              activeRunId: starting.runId,
              status: "starting",
              pendingRequestCount: 0,
              resumes: false,
            },
            {
              threadId: asking.threadId,
              activeRunId: asking.runId,
              status: "waiting",
              pendingRequestCount: 1,
              resumes: true,
            },
          ].toSorted((left, right) => (left.threadId < right.threadId ? -1 : 1)),
        });

        // Only the thread that asks waits for a person; a turn still closing counts as work.
        const { counts } = yield* api.counts({ groups: [[folders.repo]] });
        expect(counts).toMatchObject([{ total: 6, working: 3, waiting: 1 }]);
      }),
    ),
  );

  it.effect("stores one uploaded file as a pending attachment a message can carry", () =>
    withApi(({ api, folders }) =>
      Effect.gen(function* () {
        const { attachment } = yield* api.upload({
          name: "notes.txt",
          mimeType: "text/plain",
          bytes: new TextEncoder().encode("redirect notes"),
        });
        expect(attachment).toMatchObject({ type: "file", name: "notes.txt", sizeBytes: 14 });
        const image = yield* api.upload({
          name: "a.png",
          mimeType: "image/png",
          bytes: new Uint8Array(8),
        });
        expect(image.attachment.type).toBe("image");
        expect(
          yield* refusalOf(
            api.upload({ name: "empty.txt", mimeType: "text/plain", bytes: new Uint8Array() }),
          ),
        ).toMatchObject({ status: 400, code: "attachment_unusable" });

        const { threadId } = yield* api.create(createRequest(folders));
        const sent = yield* api.send(threadId, {
          commandId: commandId(),
          messageId: uuid(),
          sender: "person",
          text: "",
          attachments: [attachment],
          mode: "auto",
        });
        expect(sent.runId).toBeTruthy();
      }),
    ),
  );
});

// The routes over a stand-in service: who may call, what reaches the service, how it answers.

const SECRET = "right-secret";
const createBody = {
  commandId: `nabla:${"a".repeat(40)}`,
  threadId: "0d6c2a8e-1b2c-4d3e-8f4a-0123456789ab",
  sender: "nabla",
  target: { agentId: "code_reviewer" },
  workspace: { path: "C:/work/repo" },
  workspaceStrategy: "root",
  title: "Fix the login redirect",
  runtimeMode: "approval-required",
  interactionMode: "plan",
  model: null,
  effort: null,
  message: { messageId: "a2b9c0d4-5e6f-4a1b-8c2d-3e4f5a6b7c8d", text: "Fix it." },
};

const serveRoutes = Effect.fn(function* (
  service: Partial<NablaThreadApi.NablaThreadApi["Service"]>,
  secret: "configured" | "unset" = "configured",
) {
  const verifySecret: EmbedTicket.EmbedTicket["Service"]["verifySecret"] = (presented) =>
    secret === "unset"
      ? Effect.fail(new EmbedTicket.NablaEmbedUnavailableError({ reason: "secret_file_unset" }))
      : presented !== undefined && Redacted.value(presented) === SECRET
        ? Effect.void
        : Effect.fail(new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }));
  const services = yield* Layer.build(
    HttpRouter.serve(
      NablaThreadApi.layerRoutes.pipe(
        HttpRouter.provideRequest(
          Layer.mergeAll(
            Layer.mock(EmbedTicket.EmbedTicket)({ verifySecret }),
            Layer.mock(NablaThreadApi.NablaThreadApi)(service),
          ),
        ),
      ),
      { disableListenLog: true, disableLogger: true },
    ).pipe(Layer.provideMerge(NodeHttpServer.layerTest), Layer.provide(NodeServices.layer)),
  );
  return Context.get(services, HttpClient.HttpClient);
});

const withSecret = HttpClientRequest.setHeaders({ "x-nabla-embed-secret": SECRET });

describe("Nabla thread API routes", () => {
  it.effect("answers only this machine with the embed secret, before reading anything", () =>
    Effect.gen(function* () {
      let called = 0;
      const client = yield* serveRoutes({
        status: () => Effect.sync(() => ((called += 1), { threads: [], missing: [] })),
      });
      const status = HttpClientRequest.post("/api/nabla/threads/status").pipe(
        HttpClientRequest.bodyJsonUnsafe({ threadIds: ["thread-1"] }),
      );

      const relayed = yield* client.execute(
        status.pipe(withSecret, HttpClientRequest.setHeaders({ "x-forwarded-for": "203.0.113.9" })),
      );
      expect(relayed.status).toBe(403);
      expect(yield* relayed.json).toMatchObject({ error: { code: "loopback_only" } });
      const anonymous = yield* client.execute(status);
      expect(anonymous.status).toBe(401);
      expect(yield* anonymous.json).toMatchObject({ error: { code: "embed_secret_invalid" } });
      expect(called).toBe(0);

      const answered = yield* client.execute(status.pipe(withSecret));
      expect(answered.status).toBe(200);
      expect(answered.headers["cache-control"]).toBe("no-store");
      expect(called).toBe(1);

      const unconfigured = yield* serveRoutes({}, "unset");
      const refused = yield* unconfigured.execute(status.pipe(withSecret));
      expect(refused.status).toBe(503);
      expect(yield* refused.json).toMatchObject({ error: { code: "embed_not_configured" } });
    }),
  );

  // Nabla asks before it quits or updates which turns would be cut (Nabla D659 7).
  it.effect("answers the active threads to the embed secret alone, as Bearer or its header", () =>
    Effect.gen(function* () {
      let called = 0;
      const answer = {
        instanceId: "start-7",
        threads: [
          {
            threadId: "thread-1",
            activeRunId: "run-1",
            status: "running",
            pendingRequestCount: 0,
            resumes: true,
          },
        ],
        truncated: false,
      } as const;
      const client = yield* serveRoutes({
        active: () => Effect.sync(() => ((called += 1), answer)),
      });
      const get = (headers: Record<string, string>) =>
        client.execute(
          HttpClientRequest.get("/api/nabla/threads/active").pipe(
            HttpClientRequest.setHeaders(headers),
          ),
        );

      for (const headers of [
        {},
        { authorization: "Bearer synthetic-wrong-secret" },
        { authorization: `Basic ${SECRET}` },
        { authorization: SECRET },
        // A browser session, a pairing token and the connection key are not the secret.
        { cookie: "nabla_engine_session=synthetic-session" },
        { authorization: "Bearer synthetic-pairing-token" },
        { "x-nabla-connection-key": "synthetic-connection-key" },
        // Every credential presented must be the secret, even beside a valid embed secret.
        { authorization: "Bearer synthetic-pairing-token", "x-nabla-embed-secret": SECRET },
        { authorization: `Bearer ${SECRET}`, cookie: "nabla_engine_session=synthetic-session" },
        { "x-nabla-embed-secret": SECRET, cookie: "nabla_engine_session=synthetic-session" },
        {
          authorization: `Bearer ${SECRET}`,
          cookie: "theme=dark; nabla_engine_session_3774=synthetic-session",
        },
        { "x-nabla-embed-secret": SECRET, cookie: "engine_dev_session_abc=synthetic-session" },
        { authorization: `Bearer ${SECRET}`, cookie: "engine_guest_share1=synthetic-session" },
        {
          authorization: `Bearer ${SECRET}`,
          "x-nabla-connection-key": "synthetic-connection-key",
        },
        {
          "x-nabla-embed-secret": SECRET,
          "x-nabla-connection-key": "synthetic-connection-key",
        },
        {
          authorization: `Bearer ${SECRET}`,
          "x-nabla-embed-secret": SECRET,
          cookie: "nabla_engine_session=synthetic-session",
        },
      ]) {
        const refused = yield* get(headers);
        expect(refused.status, JSON.stringify(headers)).toBe(401);
        expect(yield* refused.json).toEqual({
          error: {
            code: "embed_secret_invalid",
            message: "The embed secret is missing or does not match.",
          },
          detail: "The embed secret is missing or does not match.",
        });
      }
      const relayed = yield* get({
        authorization: `Bearer ${SECRET}`,
        "x-forwarded-for": "203.0.113.9",
      });
      expect(relayed.status).toBe(403);
      expect(called).toBe(0);

      for (const headers of [
        { authorization: `Bearer ${SECRET}` },
        { authorization: `bearer ${SECRET}` },
        { "x-nabla-embed-secret": SECRET },
      ]) {
        const answered = yield* get(headers);
        expect(answered.status).toBe(200);
        expect(yield* answered.json).toEqual(answer);
        expect(answered.headers["cache-control"]).toBe("no-store");
        expect(answered.headers["access-control-allow-origin"]).toBeUndefined();
      }
      // `active` is the route's own, not a thread id the read route takes.
      expect(called).toBe(3);

      const unconfigured = yield* serveRoutes({}, "unset");
      const refused = yield* unconfigured.execute(
        HttpClientRequest.get("/api/nabla/threads/active").pipe(
          HttpClientRequest.setHeaders({ authorization: `Bearer ${SECRET}` }),
        ),
      );
      expect(refused.status).toBe(503);
    }),
  );

  it.effect("creates and replays with 201, and refuses a body the contract does not name", () =>
    Effect.gen(function* () {
      const created: Array<NablaThreadCreateRequest> = [];
      const client = yield* serveRoutes({
        create: (request) =>
          Effect.sync(() => {
            created.push(request);
            return {
              threadId: request.threadId,
              projectId: "project-1",
              instanceId: "nabla-code_reviewer",
              model: "claude-opus-5-5",
              runtimeMode: request.runtimeMode,
              interactionMode: request.interactionMode,
              runId: "run-1",
              status: "preparing" as const,
              replayed: created.length > 1,
            };
          }),
      });
      const post = (body: unknown) =>
        client.execute(
          HttpClientRequest.post("/api/nabla/threads").pipe(
            withSecret,
            HttpClientRequest.bodyJsonUnsafe(body),
          ),
        );

      const first = yield* post(createBody);
      expect(first.status).toBe(201);
      expect(yield* first.json).toMatchObject({ threadId: createBody.threadId, replayed: false });
      expect(created[0]).toEqual(createBody);
      const replayed = yield* post(createBody);
      expect(replayed.status).toBe(201);
      expect(yield* replayed.json).toMatchObject({ threadId: createBody.threadId, replayed: true });

      // The optional project name reaches the service as sent; the service judges it.
      yield* post({ ...createBody, projectTitle: "Web App" });
      expect(created.at(-1)).toEqual({ ...createBody, projectTitle: "Web App" });
      created.pop();

      for (const body of [
        { ...createBody, projectTitle: 80 },
        { ...createBody, extra: true },
        { ...createBody, commandId: "nabla:short" },
        { ...createBody, threadId: "thread:project:a:b" },
        { ...createBody, sender: "agent" },
        { ...createBody, runtimeMode: "yolo" },
        { ...createBody, title: "x".repeat(201) },
      ]) {
        const refused = yield* post(body);
        expect(refused.status, JSON.stringify(body).slice(0, 80)).toBe(400);
        expect(yield* refused.json).toMatchObject({
          error: { code: "invalid_request" },
          detail: expect.any(String),
        });
      }
      expect(created).toHaveLength(2);
    }),
  );

  it.effect("passes path ids decoded and query values checked, and maps refusals", () =>
    Effect.gen(function* () {
      const reads: Array<readonly [string, NablaThreadApi.NablaThreadReadQuery]> = [];
      const client = yield* serveRoutes({
        read: (threadId, query) =>
          Effect.suspend(() => {
            reads.push([threadId, query]);
            return threadId === "thread-gone"
              ? Effect.fail(
                  new NablaThreadApi.NablaThreadApiError({
                    status: 404,
                    code: "thread_not_found",
                    message: "The engine has no thread thread-gone.",
                  }),
                )
              : Effect.fail(
                  new NablaThreadApi.NablaThreadApiError({
                    status: 409,
                    code: "runtime_mode_above_ceiling",
                    message: "Too high.",
                    hint: "auto-accept-edits",
                  }),
                );
          }),
        wait: (threadId, query) =>
          Effect.succeed({
            threadId,
            runId: query.runId ?? null,
            status: "running" as const,
            timedOut: true,
            pendingRequestCount: query.timeoutMs,
          }),
      });
      const get = (path: string) => client.execute(HttpClientRequest.get(path).pipe(withSecret));

      const engineId = "thread:project:p%2F1:t 1";
      const refused = yield* get(
        `/api/nabla/threads/${encodeURIComponent(engineId)}?afterPosition=4&limit=7&runLimit=2`,
      );
      expect(refused.status).toBe(409);
      expect(yield* refused.json).toEqual({
        error: {
          code: "runtime_mode_above_ceiling",
          message: "Too high.",
          hint: "auto-accept-edits",
        },
        detail: "Too high.",
      });
      expect(reads[0]).toEqual([
        engineId,
        { afterPosition: 4, limit: 7, maxCharsPerItem: 4000, runLimit: 2, view: "messages" },
      ]);
      expect((yield* get("/api/nabla/threads/thread-gone")).status).toBe(404);
      for (const query of [
        "limit=0",
        "limit=101",
        "maxCharsPerItem=20001",
        "afterPosition=x",
        "view=all",
      ]) {
        expect((yield* get(`/api/nabla/threads/thread-1?${query}`)).status, query).toBe(400);
      }
      expect(reads).toHaveLength(2);

      const waited = yield* get("/api/nabla/threads/thread-1/wait?runId=run-1");
      expect(yield* waited.json).toMatchObject({ runId: "run-1", pendingRequestCount: 20_000 });
      expect((yield* get("/api/nabla/threads/thread-1/wait?timeoutMs=20001")).status).toBe(400);
    }),
  );

  it.effect("lists a folder's threads for an absolute path only, and archives by commandId", () =>
    Effect.gen(function* () {
      const listed: Array<NablaThreadApi.NablaThreadListQuery> = [];
      const archived: Array<readonly [string, unknown]> = [];
      const client = yield* serveRoutes({
        list: (query) =>
          Effect.sync(() => {
            listed.push(query);
            return {
              workspaceRoot: query.workspaceRoot,
              projectId: null,
              threads: [],
              archivedThreads: [],
              truncated: false,
            };
          }),
        archive: (threadId, request) =>
          Effect.sync(() => {
            archived.push([threadId, request]);
            return { threadId, archived: request.archived, replayed: false };
          }),
      });
      const get = (query: string) =>
        client.execute(HttpClientRequest.get(`/api/nabla/threads${query}`).pipe(withSecret));

      for (const root of ["C:\\work\\repo", "C:/work/repo", "/home/me/repo"]) {
        const answered = yield* get(`?workspaceRoot=${encodeURIComponent(root)}`);
        expect(answered.status, root).toBe(200);
        expect(answered.headers["cache-control"]).toBe("no-store");
      }
      expect(listed.map((query) => query.limit)).toEqual([100, 100, 100]);
      yield* get(`?workspaceRoot=${encodeURIComponent("C:/work/repo")}&limit=200`);
      expect(listed.at(-1)).toEqual({ workspaceRoot: "C:/work/repo", limit: 200 });
      for (const query of [
        "",
        "?workspaceRoot=",
        "?workspaceRoot=relative%2Frepo",
        // A network share or a device path: the engine never opens one for Nabla.
        ...["\\\\server\\share", "//server/share", "\\\\?\\C:\\work", "\\\\.\\pipe\\x"].map(
          (root) => `?workspaceRoot=${encodeURIComponent(root)}`,
        ),
        `?workspaceRoot=${encodeURIComponent("C:/work/repo")}&limit=0`,
        `?workspaceRoot=${encodeURIComponent("C:/work/repo")}&limit=201`,
        `?workspaceRoot=${encodeURIComponent(`C:/${"a".repeat(4_100)}`)}`,
      ]) {
        const refused = yield* get(query);
        expect(refused.status, query.slice(0, 60)).toBe(400);
        expect(yield* refused.json).toMatchObject({ error: { code: "invalid_request" } });
      }
      expect(listed).toHaveLength(4);

      const post = (threadId: string, body: unknown) =>
        client.execute(
          HttpClientRequest.post(`/api/nabla/threads/${encodeURIComponent(threadId)}/archive`).pipe(
            withSecret,
            HttpClientRequest.bodyJsonUnsafe(body),
          ),
        );
      const engineId = "thread:project:p%2F1:t 1";
      const body = { commandId: `nabla:${"a".repeat(40)}`, archived: true };
      const answered = yield* post(engineId, body);
      expect(answered.status).toBe(200);
      expect(yield* answered.json).toEqual({ threadId: engineId, archived: true, replayed: false });
      expect(archived).toEqual([[engineId, body]]);
      for (const refusedBody of [
        { archived: true },
        { ...body, archived: "yes" },
        { ...body, extra: 1 },
        { ...body, commandId: "nabla:short" },
      ]) {
        expect((yield* post(engineId, refusedBody)).status).toBe(400);
      }
      expect(archived).toHaveLength(1);
    }),
  );

  it.effect("settles a thread only with the embed secret, direct loopback and a commandId", () =>
    Effect.gen(function* () {
      const settled: Array<readonly [string, unknown]> = [];
      const client = yield* serveRoutes({
        settle: (threadId, request) =>
          Effect.sync(() => {
            settled.push([threadId, request]);
            return { threadId, settled: true, replayed: false };
          }),
      });
      const engineId = "thread:project:p%2F1:t 1";
      const body = { commandId: `nabla:${"b".repeat(40)}` };
      const post = (
        payload: unknown,
        transform: (
          req: HttpClientRequest.HttpClientRequest,
        ) => HttpClientRequest.HttpClientRequest = withSecret,
      ) =>
        client.execute(
          HttpClientRequest.post(`/api/nabla/threads/${encodeURIComponent(engineId)}/settle`).pipe(
            transform,
            HttpClientRequest.bodyJsonUnsafe(payload),
          ),
        );

      // Requests without the secret or through a proxy are rejected before reaching the service.
      expect((yield* post(body, (req) => req)).status).toBe(401);
      expect(
        (yield* post(body, (req) =>
          req.pipe(withSecret, HttpClientRequest.setHeaders({ "x-forwarded-for": "203.0.113.9" })),
        )).status,
      ).toBe(403);
      expect(settled).toHaveLength(0);

      const answered = yield* post(body);
      expect(answered.status).toBe(200);
      expect(answered.headers["cache-control"]).toBe("no-store");
      expect(yield* answered.json).toEqual({ threadId: engineId, settled: true, replayed: false });
      expect(settled).toEqual([[engineId, body]]);

      for (const refusedBody of [{}, { commandId: "nabla:short" }, { ...body, extra: 1 }]) {
        expect((yield* post(refusedBody)).status).toBe(400);
      }
      expect(settled).toHaveLength(1);
    }),
  );

  it.effect("lists open threads ahead of the thread read, within its limit", () =>
    Effect.gen(function* () {
      const limits: number[] = [];
      const client = yield* serveRoutes({
        open: (limit) =>
          Effect.sync(() => {
            limits.push(limit);
            return { threads: [], truncated: false };
          }),
      });
      const get = (query: string) =>
        client.execute(HttpClientRequest.get(`/api/nabla/threads/open${query}`).pipe(withSecret));
      const answered = yield* get("");
      expect(answered.status).toBe(200);
      expect(yield* answered.json).toEqual({ threads: [], truncated: false });
      yield* get("?limit=200");
      expect(limits).toEqual([100, 200]);
      for (const query of ["?limit=0", "?limit=201", "?limit=many"]) {
        expect((yield* get(query)).status, query).toBe(400);
      }
      expect(limits).toHaveLength(2);
    }),
  );

  it.effect("takes exactly one uploaded file as multipart form data", () =>
    Effect.gen(function* () {
      const uploads: Array<NablaThreadApi.NablaThreadUpload> = [];
      const client = yield* serveRoutes({
        upload: (file) =>
          Effect.sync(() => {
            uploads.push(file);
            return {
              attachment: {
                type: "file" as const,
                id: "pending-attachment" as never,
                name: file.name,
                mimeType: file.mimeType,
                sizeBytes: file.bytes.byteLength,
              },
            };
          }),
      });
      const upload = (form: FormData) =>
        client.execute(
          HttpClientRequest.post("/api/nabla/attachments").pipe(
            withSecret,
            HttpClientRequest.bodyFormData(form),
          ),
        );
      const one = new FormData();
      one.append("file", new Blob(["redirect notes"], { type: "text/plain" }), "notes.txt");
      const stored = yield* upload(one);
      expect(stored.status).toBe(201);
      expect(yield* stored.json).toMatchObject({
        attachment: { name: "notes.txt", sizeBytes: 14 },
      });
      expect(
        uploads.map((file) => [file.name, file.mimeType, new TextDecoder().decode(file.bytes)]),
      ).toEqual([["notes.txt", "text/plain", "redirect notes"]]);

      const two = new FormData();
      two.append("file", new Blob(["a"], { type: "text/plain" }), "a.txt");
      two.append("other", new Blob(["b"], { type: "text/plain" }), "b.txt");
      expect((yield* upload(two)).status).toBe(400);
      const json = yield* client.execute(
        HttpClientRequest.post("/api/nabla/attachments").pipe(
          withSecret,
          HttpClientRequest.bodyJsonUnsafe({ name: "notes.txt" }),
        ),
      );
      expect(json.status).toBe(400);
      expect(uploads).toHaveLength(1);
    }),
  );
});

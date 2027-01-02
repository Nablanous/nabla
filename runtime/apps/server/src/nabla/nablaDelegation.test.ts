import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  EnvironmentId,
  MessageId,
  NABLA_HARNESS_DRIVER,
  NablaInstanceId,
  NodeId,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  RunId,
  RuntimeRequestId,
  ScheduledTaskId,
  ThreadId,
  TurnItemId,
  type ModelSelection,
  type NablaEngineAgent,
  type OrchestrationV2Run,
  type OrchestrationV2ThreadProjection,
  type OrchestrationV2ThreadShell,
  OrchestratorMcpListScheduledTasksResult,
  OrchestratorMcpTarget,
  type RuntimeMode,
  type ScheduledTask,
  type ScheduledTaskUpsertInput,
  type ServerProvider,
} from "@nabla-engine/contracts";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";
import { McpSchema, McpServer } from "effect/ai";
import { describe } from "vite-plus/test";

import * as ServerConfig from "../config.ts";
import * as McpHttpServer from "../mcp/McpHttpServer.ts";
import * as McpInvocationContext from "../mcp/McpInvocationContext.ts";
import { idleThreadProjection, liveThreadShell } from "../mcp/McpToolAccess.testkit.ts";
import * as OrchestratorMcpService from "../mcp/OrchestratorMcpService.ts";
import * as ProviderAdapterRegistry from "../orchestration-v2/ProviderAdapterRegistry.ts";
import * as ThreadLaunchService from "../orchestration-v2/ThreadLaunchService.ts";
import * as ThreadManagementService from "../orchestration-v2/ThreadManagementService.ts";
import * as ThreadSearch from "../orchestration-v2/ThreadSearch.ts";
import * as DocumentText from "../provider/DocumentText.ts";
import * as ManagedProjectFolders from "../project/ManagedProjectFolders.ts";
import * as PeerForwarding from "../peer/PeerForwarding.ts";
import * as PeerLinkRequests from "../peer/PeerLinkRequests.ts";
import * as PeerLinks from "../peer/PeerLinks.ts";
import * as RemoteDelegation from "../peer/RemoteDelegation.ts";
import * as ProjectCloneTracker from "../project/ProjectCloneTracker.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as ScheduledTaskService from "../scheduledTasks/ScheduledTaskService.ts";
import * as SecretRequests from "../secrets/SecretRequests.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as SourceControlRepositoryService from "../sourceControl/SourceControlRepositoryService.ts";
import * as GitVcsDriver from "../vcs/GitVcsDriver.ts";
import * as NablaAccountRoom from "./NablaAccountRoom.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaDelegation from "./nablaDelegation.ts";
import { NablaNextPlan } from "./NablaNextPlan.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";
import * as NablaThreadLaunches from "./NablaThreadLaunches.ts";

const decodeTarget = Schema.decodeUnknownSync(OrchestratorMcpTarget);
const claude = ProviderDriverKind.make("claudeAgent");
const codex = ProviderDriverKind.make("codex");
const claudeAgent = ProviderInstanceId.make("claudeAgent");
const codexInstance = ProviderInstanceId.make("codex");
const reviewerId = NablaInstanceId.make("nabla-code_reviewer");
const deepseekId = ProviderInstanceId.make("hub-deepseek");
const hunterId = NablaInstanceId.make("nabla-bug_hunter");
const helperId = NablaInstanceId.make("nabla-helper");
const writerId = NablaInstanceId.make("nabla-writer");

const agent = (overrides: Partial<NablaEngineAgent> = {}): NablaEngineAgent => ({
  agentId: "code_reviewer",
  instanceId: reviewerId,
  name: "Code reviewer",
  description: "Reviews diffs for correctness",
  accentColor: "#7c5cff",
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-sonnet-5-5",
  allowedModels: ["claude-sonnet-5-5"],
  effort: null,
  runtimeModeCeiling: null,
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 1,
  refusal: null,
  ...overrides,
});
const helper = agent({
  agentId: "helper",
  instanceId: helperId,
  name: "Helper",
  effort: "high",
  delegatable: true,
});
// Nabla's ceiling "edits".
const writer = agent({
  agentId: "writer",
  instanceId: writerId,
  name: "Writer",
  effort: "max",
  delegatable: true,
  runtimeModeCeiling: "auto-accept-edits",
});

// An agent on DeepSeek. Nabla lists none as taking work; the engine holds that by itself.
const hunter = agent({
  agentId: "bug_hunter",
  instanceId: hunterId,
  name: "Bug hunter",
  baseDriver: NABLA_HARNESS_DRIVER,
  delegatable: true,
});

const reasoning = (id: string, levels = ["low", "high"]) => ({
  optionDescriptors: [
    {
      id,
      label: "Reasoning",
      type: "select" as const,
      ...(id === "thought_level" ? { role: "reasoning" as const } : {}),
      currentValue: "low",
      options: levels.map((value) => ({ id: value, label: value })),
    },
  ],
});

const provider = (instanceId: ProviderInstanceId, driver: ProviderDriverKind): ServerProvider => ({
  instanceId,
  driver,
  enabled: true,
  installed: true,
  version: "test",
  status: "ready",
  auth: { status: "authenticated" },
  checkedAt: "2026-11-16T00:00:00.000Z",
  // The bound model is not first, so a child that ignored it would get Opus.
  models: [
    { slug: "claude-opus-5-5", name: "Opus", isCustom: false, capabilities: reasoning("effort") },
    {
      slug: "claude-sonnet-5-5",
      name: "Sonnet",
      aliases: ["claude-sonnet-5-4"],
      isCustom: false,
      capabilities: reasoning("effort"),
    },
  ],
  slashCommands: [],
  skills: [],
});
// Agents listed ahead of the user's own instance, as a settings file may order them.
const providers = [
  provider(reviewerId, claude),
  provider(helperId, claude),
  provider(writerId, claude),
  provider(claudeAgent, claude),
  provider(codexInstance, codex),
  // A harness Nabla starts itself, on the user's own API key.
  {
    ...provider(deepseekId, ProviderDriverKind.make(NABLA_HARNESS_DRIVER)),
    displayName: "DeepSeek",
  },
  {
    ...provider(hunterId, ProviderDriverKind.make(NABLA_HARNESS_DRIVER)),
    displayName: "Bug hunter",
  },
];

const workId = ProviderInstanceId.make("claude_work");
const RESET = "2027-01-01T05:00:00.000Z";
const FULL = `Its account has used up its plan until ${RESET}.`;
/** `row` signed in as `email`, whose plan is used up as `windows` say. */
const signedIn = (
  row: ServerProvider,
  email: string,
  windows: Readonly<Record<string, number>>,
): ServerProvider => ({
  ...row,
  auth: { status: "authenticated", email },
  usageLimits: {
    checkedAt: "2026-11-16T00:00:00.000Z",
    windows: Object.entries(windows).map(([id, usedPercent]) => ({
      id,
      kind: "weekly",
      label: id,
      usedPercent,
      resetsAt: RESET,
    })),
  },
});
/** Two Claude accounts: the first has no room, the second has it for all but Opus. */
const HOME = "home@test";
const WORK = "work@test";
const onHome = (row: ServerProvider) => signedIn(row, HOME, { seven_day: 100 });
const onWork = (row: ServerProvider) => signedIn(row, WORK, { seven_day: 40, seven_day_opus: 100 });
const usedUp = [
  onHome(provider(helperId, claude)),
  onWork(provider(writerId, claude)),
  onHome(provider(claudeAgent, claude)),
  { ...onWork(provider(workId, claude)), displayName: "Claude (Work)" },
  provider(codexInstance, codex),
];

// An agent a person added over ACP. In one of its modes it asks nothing.
const kimiId = ProviderInstanceId.make("acp-kimi");
const kimi: ServerProvider = {
  ...provider(kimiId, ProviderDriverKind.make("acpRegistry")),
  displayName: "Kimi Code",
  models: ["k3", "k3-fast"].map((slug) => ({
    slug,
    name: slug,
    isCustom: false,
    capabilities: {
      optionDescriptors: [
        {
          id: "mode",
          label: "Mode",
          type: "select",
          options: ["default", "plan", "auto"].map((id) => ({ id, label: id })),
        },
        {
          id: "depth",
          label: "Thinking",
          type: "select",
          role: "reasoning",
          options: ["low", "high"].map((id) => ({ id, label: id })),
        },
      ],
    },
  })),
};

const directoryWith = (agents: ReadonlyArray<NablaEngineAgent>) =>
  Layer.effect(
    NablaAgentDirectory.NablaAgentDirectory,
    Effect.gen(function* () {
      const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
      yield* directory.replace({ revision: "r1", agents, installed: [] });
      return directory;
    }),
  ).pipe(Layer.provide(NablaAgentDirectory.layer));

const projectId = ProjectId.make("project:nabla");
const on = (instanceId: ProviderInstanceId): ModelSelection => ({
  instanceId,
  model: "claude-sonnet-5-5",
});
const shellOn = (
  threadId: ThreadId,
  instanceId: ProviderInstanceId,
): OrchestrationV2ThreadShell => ({
  ...liveThreadShell(threadId),
  projectId,
  providerInstanceId: instanceId,
  modelSelection: on(instanceId),
});
const scheduledTask = (
  id: string,
  target: Pick<ScheduledTask, "modelSelection" | "threadId">,
): ScheduledTask => ({
  id: ScheduledTaskId.make(id),
  title: id,
  prompt: "Review the open pull requests.",
  enabled: true,
  schedule: { type: "interval", everyMs: 3_600_000 },
  projectId,
  workspaceStrategy: { type: "root" },
  runtimeMode: "full-access",
  interactionMode: "default",
  createdBy: "user",
  creationSource: "web",
  createdAt: "2026-11-16T00:00:00.000Z",
  updatedAt: "2026-11-16T00:00:00.000Z",
  nextRunAt: null,
  lastRunAt: null,
  lastRunStatus: "never",
  lastRunError: null,
  runCount: 0,
  ...target,
});

const client = McpSchema.McpServerClient.of({
  clientId: 1,
  protocolVersion: "2025-06-18",
  clientCapabilities: {},
  clientInfo: { name: "nabla-delegation", version: "1" },
  initializePayload: {
    protocolVersion: "2025-06-18",
    capabilities: {},
    clientInfo: { name: "nabla-delegation", version: "1" },
  },
  getClient: Effect.die("unused"),
});
const declaredFailure = (result: McpSchema.CallToolResult) => {
  const text = result.content[0];
  return result.isError === true && text?.type === "text" ? JSON.parse(text.text) : undefined;
};

describe("Nabla delegation rules", () => {
  it("hands a child the base driver's default instance, never the agent", () => {
    const selection = (instanceId: ProviderInstanceId): ModelSelection => ({
      instanceId,
      model: "claude-sonnet-5-5",
      options: [{ id: "effort", value: "high" }],
    });
    expect(NablaDelegation.inheritedSelection(selection(reviewerId), providers)).toEqual(
      selection(claudeAgent),
    );
    expect(NablaDelegation.inheritedSelection(selection(codexInstance), providers)).toEqual(
      selection(codexInstance),
    );
    // A harness has no default instance, so the agent's own name is left for the refusal.
    expect(NablaDelegation.inheritedSelection(selection(hunterId), providers)).toEqual(
      selection(hunterId),
    );
  });

  it.effect("leaves an ACP agent's own options, such as its mode, to the user", () => {
    const picked: ModelSelection = {
      instanceId: kimiId,
      model: "k3",
      options: [
        { id: "mode", value: "plan" },
        { id: "depth", value: "low" },
      ],
    };
    const asked = (requested: ModelSelection, current?: ModelSelection) =>
      NablaDelegation.selectionForAgents(requested, current, [...providers, kimi]);
    const refusal = (requested: ModelSelection, current?: ModelSelection) =>
      asked(requested, current).pipe(
        Effect.flip,
        Effect.map(({ code, message }) => ({ code, message })),
      );
    const select = (...options: NonNullable<ModelSelection["options"]>): ModelSelection => ({
      instanceId: kimiId,
      model: "k3",
      options,
    });
    const userOnly = {
      code: "invalid_request",
      message: "Only the user can choose mode for Kimi Code. Pass the model and its effort alone.",
    };
    return Effect.gen(function* () {
      expect(yield* refusal(select({ id: "mode", value: "auto" }))).toEqual(userOnly);
      expect(yield* refusal(select({ id: "mode", value: "auto" }), picked)).toEqual(userOnly);
      // Neither by leaving out what the user chose, nor with another model.
      expect(yield* asked({ instanceId: kimiId, model: "k3" }, picked)).toEqual(
        select({ id: "mode", value: "plan" }),
      );
      expect(
        yield* asked({ ...select({ id: "depth", value: "high" }), model: "k3-fast" }, picked),
      ).toEqual({
        ...select({ id: "mode", value: "plan" }, { id: "depth", value: "high" }),
        model: "k3-fast",
      });
      expect(yield* asked(picked, picked)).toEqual(picked);
      // What the user chose for another agent says nothing about this one.
      const effort = select({ id: "depth", value: "high" });
      expect(yield* asked(effort, { ...picked, instanceId: codexInstance })).toEqual(effort);
      const elsewhere = { ...picked, instanceId: codexInstance };
      expect(yield* asked(elsewhere)).toEqual(elsewhere);
      expect(NablaDelegation.optionsForAgents(kimi, kimi.models[0]!).map(({ id }) => id)).toEqual([
        "depth",
      ]);
    });
  });

  it.effect.each([
    { driver: "codex", model: "gpt-5.6", id: "reasoningEffort" },
    { driver: "antigravity", model: "gemini-4-neon", id: "thought_level" },
  ])("uses the registered effort for $driver launches", ({ driver, model, id }) => {
    const target = { instanceId: helperId, model };
    const registered = { ...helper, baseDriver: driver, model, allowedModels: [model] };
    const instance: ServerProvider = {
      ...provider(helperId, ProviderDriverKind.make(driver)),
      models: [{ slug: model, name: model, isCustom: false, capabilities: reasoning(id) }],
    };
    return Effect.gen(function* () {
      const launch = (selection: ModelSelection) =>
        NablaDelegation.selectionForAgents(selection, undefined);
      expect(yield* launch(target)).toEqual({ ...target, options: [{ id, value: "high" }] });
      const override = { ...target, options: [{ id, value: "low" }] };
      expect(yield* launch(override)).toEqual(override);
      expect((yield* launch({ ...target, options: [] })).options ?? []).toEqual([]);
    }).pipe(
      Effect.provide(
        Layer.merge(
          directoryWith([registered]),
          Layer.mock(ProviderRegistry.ProviderRegistry)({
            getProviders: Effect.succeed([instance]),
          }),
        ),
      ),
    );
  });

  it.effect(
    "refuses a model outside allowedModels with usable model ids and accepts aliases or open agents",
    () => {
      const openId = NablaInstanceId.make("nabla-open");
      const legacyId = NablaInstanceId.make("nabla-legacy");
      const multiId = NablaInstanceId.make("nabla-multi");
      const labsId = NablaInstanceId.make("nabla-labs");
      const labsR1 = "labs:ep_0123456789abcdef@r1";
      const labsR2 = "labs:ep_0123456789abcdef@r2";
      const agents = [
        helper,
        agent({
          agentId: "open",
          instanceId: openId,
          name: "Open",
          allowedModels: [],
          effort: "high",
          delegatable: true,
        }),
        agent({
          agentId: "legacy",
          instanceId: legacyId,
          name: "Legacy",
          model: "claude-sonnet-5-4",
          modelLabel: "Friendly Display Name",
          allowedModels: ["claude-sonnet-5-4"],
          effort: "high",
          delegatable: true,
        }),
        agent({
          agentId: "multi",
          instanceId: multiId,
          name: "Multi",
          allowedModels: ["claude-sonnet-5-5", "claude-haiku-5-5"],
          delegatable: true,
        }),
        agent({
          agentId: "labs",
          instanceId: labsId,
          name: "Labs",
          baseDriver: "localModel",
          model: labsR1,
          allowedModels: [labsR1],
          delegatable: true,
        }),
      ];
      const listed = [
        provider(helperId, claude),
        provider(openId, claude),
        provider(legacyId, claude),
        provider(multiId, claude),
        {
          ...provider(labsId, ProviderDriverKind.make("localModel")),
          models: [{ slug: labsR2, name: "Fine-tuned", isCustom: false, capabilities: null }],
        },
      ];
      const select = (requested: ModelSelection) =>
        NablaDelegation.selectionForAgents(requested, undefined, listed);
      const refusal = (requested: ModelSelection) =>
        select(requested).pipe(
          Effect.flip,
          Effect.map(({ code, message }) => ({ code, message })),
        );
      return Effect.gen(function* () {
        for (const [requested, expected] of [
          [
            { instanceId: helperId, model: "claude-sonnet-5-5" },
            {
              instanceId: helperId,
              model: "claude-sonnet-5-5",
              options: [{ id: "effort", value: "high" }],
            },
          ],
          [
            { instanceId: helperId, model: "claude-sonnet-5-4" },
            {
              instanceId: helperId,
              model: "claude-sonnet-5-4",
              options: [{ id: "effort", value: "high" }],
            },
          ],
          [
            { instanceId: legacyId, model: "claude-sonnet-5-5" },
            {
              instanceId: legacyId,
              model: "claude-sonnet-5-5",
              options: [{ id: "effort", value: "high" }],
            },
          ],
          [
            {
              instanceId: helperId,
              model: "claude-sonnet-5-5",
              options: [{ id: "effort", value: "low" }],
            },
            {
              instanceId: helperId,
              model: "claude-sonnet-5-5",
              options: [{ id: "effort", value: "low" }],
            },
          ],
          [
            { instanceId: openId, model: "claude-opus-5-5" },
            { instanceId: openId, model: "claude-opus-5-5" },
          ],
          [
            { instanceId: labsId, model: labsR2 },
            { instanceId: labsId, model: labsR2 },
          ],
        ] as ReadonlyArray<readonly [ModelSelection, ModelSelection]>) {
          expect(yield* select(requested)).toEqual(expected);
        }

        expect(yield* refusal({ instanceId: helperId, model: "claude-opus-5-5" })).toEqual({
          code: "invalid_request",
          message:
            'Agent "Helper" (nabla-helper) runs only on claude-sonnet-5-5, not claude-opus-5-5. Name that model, or give the work to another target.',
        });
        expect(
          yield* refusal({
            instanceId: helperId,
            model: "claude-opus-5-5",
            options: [{ id: "effort", value: "low" }],
          }),
        ).toEqual({
          code: "invalid_request",
          message:
            'Agent "Helper" (nabla-helper) runs only on claude-sonnet-5-5, not claude-opus-5-5. Name that model, or give the work to another target.',
        });
        // Uses the current model slug, not the old alias or display label.
        expect(yield* refusal({ instanceId: legacyId, model: "claude-opus-5-5" })).toEqual({
          code: "invalid_request",
          message:
            'Agent "Legacy" (nabla-legacy) runs only on claude-sonnet-5-5, not claude-opus-5-5. Name that model, or give the work to another target.',
        });
        expect(yield* refusal({ instanceId: multiId, model: "claude-opus-5-5" })).toEqual({
          code: "invalid_request",
          message:
            'Agent "Multi" (nabla-multi) runs only on claude-sonnet-5-5, claude-haiku-5-5, not claude-opus-5-5. Name one of those models, or give the work to another target.',
        });
      }).pipe(Effect.provide(directoryWith(agents)));
    },
  );

  it.effect("lets agents name only agents that take delegated work", () =>
    Effect.gen(function* () {
      const refusal = (instanceId: ProviderInstanceId) =>
        NablaDelegation.delegationTargetAgent(instanceId).pipe(
          Effect.flip,
          Effect.map(({ code, message }) => ({ code, message })),
        );
      expect(yield* refusal(reviewerId)).toEqual({
        code: "invalid_request",
        message:
          'Agent "Code reviewer" (nabla-code_reviewer) does not take delegated work. Only the user can start it.',
      });
      expect((yield* refusal(NablaInstanceId.make("nabla-gone"))).code).toBe("invalid_request");
      expect(
        Option.map(yield* NablaDelegation.delegationTargetAgent(helperId), (found) => found.name),
      ).toEqual(Option.some("Helper"));
      expect(yield* NablaDelegation.delegationTargetAgent(claudeAgent)).toEqual(Option.none());
    }).pipe(Effect.provide(directoryWith([agent(), helper]))),
  );

  it.effect("stays out of the way where the server runs without Nabla", () => {
    const threadId = ThreadId.make("thread:nabla-unread");
    return Effect.gen(function* () {
      expect(yield* NablaDelegation.delegationTargetAgent(reviewerId)).toEqual(Option.none());
      // The thread mock dies on any read, so these pass only by reading nothing.
      yield* NablaDelegation.queuedMessageTarget(threadId, []);
      yield* NablaDelegation.pendingRequestTarget(threadId);
      yield* NablaDelegation.mergeBackTarget(threadId);
      yield* NablaDelegation.scheduledTaskTarget({ modelSelection: on(reviewerId), threadId });
    }).pipe(
      Effect.provide(Layer.mock(ThreadManagementService.ThreadManagementService)({})),
      Effect.provideService(McpInvocationContext.McpInvocationContext, {
        environmentId: EnvironmentId.make("environment:nabla"),
        requestNamespace: "provider-session:nabla-unread",
        thread: undefined,
        client: undefined,
        capabilities: new Set<McpInvocationContext.McpCapability>(["orchestration"]),
        issuedAt: 0,
      }),
    );
  });

  it.effect("refuses a user's scheduled task bound, or to be bound, to a delegated task", () => {
    // The task's thread runs the basic agent, which takes any work, yet a delegated task's
    // thread admits a person-made task's delivery as the person's words (interface 4.3).
    const taskThreadId = ThreadId.make("thread:nabla-delegated-task");
    const basicThreadId = ThreadId.make("thread:nabla-basic-chat");
    const target = (threadId: ThreadId | null, rebound: ThreadId | null) =>
      NablaDelegation.scheduledTaskTarget(
        { modelSelection: on(claudeAgent), threadId },
        rebound,
      ).pipe(
        Effect.flip,
        Effect.map(({ code, message }) => ({ code, message })),
      );
    const refusal = {
      code: "invalid_request",
      message: `Thread ${taskThreadId} runs a task Nabla delegated. Only the user can change or run a scheduled task bound to it.`,
    };
    return Effect.gen(function* () {
      expect(yield* target(taskThreadId, taskThreadId)).toEqual(refusal);
      // An update that would bind a user's task to the delegated task's thread.
      expect(yield* target(null, taskThreadId)).toEqual(refusal);
      // Unbinding still changes a task that delivers there.
      expect(yield* target(taskThreadId, null)).toEqual(refusal);
      yield* NablaDelegation.scheduledTaskTarget({
        modelSelection: on(claudeAgent),
        threadId: basicThreadId,
      });
    }).pipe(
      Effect.provide(
        Layer.mergeAll(
          Layer.mock(ThreadManagementService.ThreadManagementService)({
            getThreadShell: (threadId) => Effect.succeed(shellOn(threadId, claudeAgent)),
          }),
          Layer.succeed(
            NablaTaskThreads.NablaTaskThreads,
            NablaTaskThreads.NablaTaskThreads.of({
              mark: () => Effect.void,
              isTaskThread: (threadId) => Effect.succeed(threadId === taskThreadId),
            }),
          ),
          directoryWith([agent(), helper]),
        ),
      ),
    );
  });
});

describe("delegate_task, create_threads and schedule_task from and to Nabla agents", () => {
  const parentThreadId = ThreadId.make("thread:nabla-parent");
  const parentRunId = RunId.make("run:nabla-parent");
  const parentNodeId = NodeId.make("node:nabla-parent-root");

  const scopeOn = (instanceId: ProviderInstanceId): McpInvocationContext.McpInvocationScope => ({
    environmentId: EnvironmentId.make("environment:nabla"),
    requestNamespace: "provider-session:nabla-parent",
    thread: {
      threadId: parentThreadId,
      providerSessionId: "provider-session:nabla-parent",
      providerInstanceId: instanceId,
    },
    client: undefined,
    capabilities: new Set(["orchestration"]),
    issuedAt: 1,
  });

  const parentOn = (modelSelection: ModelSelection) =>
    ({
      thread: {
        id: parentThreadId,
        projectId,
        title: "Parent",
        createdBy: "user",
        creationSource: "web",
        modelSelection,
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: null,
      },
      runs: [
        {
          id: parentRunId,
          ordinal: 1,
          status: "running",
          rootNodeId: parentNodeId,
          providerInstanceId: modelSelection.instanceId,
          modelSelection,
        },
      ],
      contextTransfers: [],
      subagents: [],
    }) as unknown as OrchestrationV2ThreadProjection;

  interface World {
    readonly standalone?: boolean;
    readonly tasks?: ReadonlyArray<ScheduledTask>;
    readonly shells?: ReadonlyArray<OrchestrationV2ThreadShell>;
    /** The instances the engine lists, looked up on every read. */
    readonly listed?: () => ReadonlyArray<ServerProvider>;
    readonly agents?: ReadonlyArray<NablaEngineAgent>;
    readonly moveAgent?: (typeof NablaNextPlan)["Service"]["moveAgent"];
    /** The engine accepted this very call before. */
    readonly accepted?: boolean;
  }

  /**
   * Runs `use` against the MCP service in this world; returns what it dispatched and saved and
   * how the call ended.
   */
  const callFrom = <A, E>(
    parentSelection: ModelSelection,
    use: (
      service: OrchestratorMcpService.OrchestratorMcpService["Service"],
      scope: McpInvocationContext.McpInvocationScope,
    ) => Effect.Effect<A, E>,
    {
      standalone = false,
      tasks = [],
      shells = [],
      listed = () => providers,
      agents = [agent(), helper, writer, hunter],
      moveAgent,
      accepted = false,
    }: World = {},
  ) =>
    Effect.gen(function* () {
      const dispatched: Array<{ readonly type: string; readonly modelSelection?: unknown }> = [];
      const upserted: Array<ScheduledTaskUpsertInput> = [];
      const nextPlan = yield* NablaNextPlan;
      const platform = Layer.mergeAll(
        NodeServices.layer,
        NodeCrypto.layer,
        Layer.mock(ProviderRegistry.ProviderRegistry)({
          getProviders: Effect.sync(listed),
          refreshInstance: () => Effect.sync(listed),
        }),
      );
      const dependencies = Layer.mergeAll(
        platform,
        NablaAccountRoom.layer.pipe(
          Layer.provide(ServerConfig.layerTest(process.cwd(), { prefix: "nabla-delegation-" })),
          Layer.provide(platform),
        ),
        Layer.succeed(
          NablaNextPlan,
          moveAgent === undefined ? nextPlan : { ...nextPlan, moveAgent },
        ),
        Layer.mock(ThreadManagementService.ThreadManagementService)({
          hasReceipt: () => Effect.succeed(accepted),
          getThreadRecords: () => Effect.succeed(parentOn(parentSelection)),
          getThreadShell: (threadId) =>
            Effect.succeed(shells.find((shell) => shell.id === threadId) ?? null),
          isProviderInstanceEnabledForProject: () => Effect.succeed(true),
          assertProviderInstanceEnabled: () => Effect.void,
          // The command is all these tests read; an empty result ends the call there.
          dispatch: (command) =>
            Effect.sync(() => {
              dispatched.push(command as (typeof dispatched)[number]);
            }).pipe(Effect.as({ sequence: 1, storedEvents: [] } as never)),
        }),
        Layer.succeed(
          ProviderAdapterRegistry.ProviderAdapterRegistryV2,
          ProviderAdapterRegistry.ProviderAdapterRegistryV2.of({
            list: () => Effect.sync(() => listed().map((entry) => entry.instanceId)),
            get: (instanceId) =>
              Effect.succeed({
                instanceId,
              } as unknown as ProviderAdapter.ProviderAdapterV2["Service"]),
          }),
        ),
        Layer.mock(ProjectService.ProjectService)({
          getById: () =>
            Effect.succeedSome({
              id: projectId,
              workspaceRoot: "/project",
              defaultModelSelection: parentSelection,
            } as never),
        }),
        Layer.mock(SecretRequests.SecretRequests)({}),
        Layer.mock(RemoteDelegation.RemoteDelegation)({}),
        Layer.mock(ScheduledTaskService.ScheduledTaskService)({
          list: () => Effect.succeed({ tasks }),
          upsert: (input) =>
            Effect.suspend(() => {
              upserted.push(input);
              if (input.id === undefined) {
                return Effect.succeed({
                  task: scheduledTask("task:new", {
                    modelSelection: input.modelSelection,
                    threadId: input.threadId ?? null,
                  }),
                });
              }
              const saved = tasks.find((task) => task.id === input.id);
              return saved === undefined
                ? Effect.die(`unknown task ${input.id}`)
                : Effect.succeed({ task: { ...saved, prompt: input.prompt } });
            }),
        }),
        Layer.mock(ThreadLaunchService.ThreadLaunchService)({}),
        Layer.mock(GitVcsDriver.GitVcsDriver)({
          resolvePrimaryRemoteName: () => Effect.succeed("origin"),
          resolveDefaultBranchName: () => Effect.succeed("main"),
          resolveCommit: () => Effect.succeed({ commitSha: "abc123" }),
        }),
        ServerSettings.layerTest({
          providerInstances: Object.fromEntries(
            listed().map(({ instanceId, driver }) => [instanceId, { driver, enabled: true }]),
          ),
        }),
        standalone ? Layer.empty : directoryWith(agents),
      );
      const outcome = yield* Effect.gen(function* () {
        const service = yield* OrchestratorMcpService.OrchestratorMcpService;
        return yield* use(service, scopeOn(parentSelection.instanceId)).pipe(Effect.exit);
      }).pipe(Effect.provide(OrchestratorMcpService.layer.pipe(Layer.provideMerge(dependencies))));
      return { dispatched, upserted, outcome };
    });

  const delegate = (
    parentSelection: ModelSelection,
    target?: OrchestratorMcpTarget,
    runtimeMode?: RuntimeMode,
    world?: World,
  ) =>
    callFrom(
      parentSelection,
      (service, scope) =>
        service.delegateTask(scope, {
          task: "Review the change.",
          mode: "async",
          clientRequestId: "nabla-delegation",
          ...(target === undefined ? {} : { target }),
          ...(runtimeMode === undefined ? {} : { runtimeMode }),
        }),
      world,
    );

  it.effect("runs the child of an agent's thread on the base instance, with its model", () =>
    Effect.gen(function* () {
      const fromAgent = yield* delegate({ instanceId: reviewerId, model: "claude-sonnet-5-5" });
      expect(fromAgent.dispatched[0]?.modelSelection).toEqual({
        instanceId: claudeAgent,
        model: "claude-sonnet-5-5",
      });

      // A driver alone resolves to the user's own instance, never to an agent listed first.
      const byDriver = yield* delegate(
        { instanceId: codexInstance, model: "gpt-5.6" },
        { driverKind: claude },
      );
      expect(byDriver.dispatched[0]?.modelSelection).toMatchObject({ instanceId: claudeAgent });
    }),
  );

  it.effect("describes only listed specialists with a nonblank description", () =>
    Effect.gen(function* () {
      const { outcome } = yield* callFrom(
        on(claudeAgent),
        (service, scope) => service.capabilities(scope),
        {
          agents: [
            agent(),
            { ...helper, description: "  Reviews diffs.\r\n  Checks tests.\n" },
            { ...writer, description: " \n " },
            hunter,
          ],
        },
      );
      if (Exit.isFailure(outcome)) return yield* Effect.failCause(outcome.cause);
      const rows = outcome.value.providers;
      expect(rows.map((row) => row.providerInstanceId)).toEqual([
        helperId,
        writerId,
        claudeAgent,
        codexInstance,
      ]);
      expect(rows[0]).toHaveProperty("about", "Reviews diffs. Checks tests.");
      for (const row of rows.slice(1)) expect(row).not.toHaveProperty("about");
    }),
  );

  it.effect("explains working levels once even when only specialists are listed", () =>
    Effect.gen(function* () {
      const model = "gpt-5.6";
      const agents = Array.from({ length: 12 }, (_, i) =>
        agent({
          ...helper,
          agentId: `review_${i}`,
          instanceId: NablaInstanceId.make(`nabla-review_${i}`),
          baseDriver: "codex",
          description:
            "Reviews engine changes for regressions in delegation, model selection and account limits.",
          model,
          allowedModels: [model],
        }),
      );
      const effort = reasoning("reasoningEffort", ["low", "high", "ultra", "persistent"]);
      const instance = (id: ProviderInstanceId) => ({
        ...provider(id, codex),
        models: [{ slug: model, name: model, isCustom: false, capabilities: effort }],
      });
      const specialists = agents.map(({ instanceId }) => instance(instanceId));
      for (const listed of [[instance(codexInstance), ...specialists], specialists]) {
        const { outcome } = yield* callFrom(
          { instanceId: codexInstance, model },
          (service, scope) => service.capabilities(scope),
          { agents, listed: () => listed },
        );
        if (Exit.isFailure(outcome)) return yield* Effect.failCause(outcome.cause);
        if (listed.length > agents.length) {
          // The same Codex instance and twelve specialists at 1bdb0ee45.
          expect(Buffer.byteLength(JSON.stringify(outcome.value))).toBeLessThanOrEqual(6_409);
        }
        const rows = outcome.value.providers;
        expect(rows).toHaveLength(listed.length);
        const options = rows.map((row) => row.models[0]?.options?.[0]);
        expect(options[0]?.descriptions?.ultra).toContain("subagents");
        expect(options[0]?.descriptions?.persistent).toContain("long-running");
        for (const option of options.slice(1)) {
          expect(option?.values).toContain("ultra");
          expect(option).not.toHaveProperty("descriptions");
        }
      }
    }),
  );

  it.effect("offers a lead only agents that take delegated work, each with its own model", () =>
    Effect.gen(function* () {
      const openId = NablaInstanceId.make("nabla-open");
      const openAgent = agent({
        agentId: "open",
        instanceId: openId,
        name: "Open",
        allowedModels: [],
        effort: "high",
        delegatable: true,
      });
      const listed = (search?: string, world?: World) =>
        callFrom(
          { instanceId: claudeAgent, model: "claude-opus-5-5" },
          (service, scope) =>
            service
              .capabilities(scope, search === undefined ? {} : { search })
              .pipe(
                Effect.map((result) =>
                  result.providers.map((row) => [
                    row.providerInstanceId,
                    row.models.map((model) => model.id),
                    row.omittedModels,
                  ]),
                ),
              ),
          world,
        ).pipe(Effect.map(({ outcome }) => outcome));
      const both = ["claude-opus-5-5", "claude-sonnet-5-5"];
      expect(yield* listed()).toEqual(
        Exit.succeed([
          [helperId, ["claude-sonnet-5-5"], undefined],
          [writerId, ["claude-sonnet-5-5"], undefined],
          [claudeAgent, both, undefined],
          [codexInstance, both, undefined],
        ]),
      );
      // Disallowed models are not offered for a bound agent even when searched by name.
      expect(yield* listed("helper opus")).toEqual(
        Exit.succeed([
          [helperId, [], undefined],
          [writerId, [], undefined],
          [claudeAgent, [], undefined],
          [codexInstance, [], undefined],
        ]),
      );
      expect(yield* listed("opus")).toEqual(
        Exit.succeed([
          [helperId, [], undefined],
          [writerId, [], undefined],
          [claudeAgent, ["claude-opus-5-5"], undefined],
          [codexInstance, ["claude-opus-5-5"], undefined],
        ]),
      );
      // An agent with an empty allowedModels list still exposes its other models by search.
      const openWorld: World = {
        listed: () => [provider(openId, claude), ...providers],
        agents: [openAgent, agent(), helper, writer, hunter],
      };
      expect(yield* listed(undefined, openWorld)).toMatchObject({
        value: [[openId, ["claude-sonnet-5-5"], 1], {}, {}, {}, {}],
      });
      expect(yield* listed("open opus", openWorld)).toMatchObject({
        value: [[openId, ["claude-opus-5-5"], undefined], {}, {}, {}, {}],
      });
    }),
  );

  it.effect("advertises the agent's supported effort only on its own model", () =>
    Effect.gen(function* () {
      const openId = NablaInstanceId.make("nabla-open");
      const openAgent = agent({
        agentId: "open",
        instanceId: openId,
        name: "Open",
        allowedModels: [],
        effort: "high",
        delegatable: true,
      });
      const { outcome } = yield* callFrom(
        on(claudeAgent),
        (service, scope) =>
          service
            .capabilities(scope, { search: "claude" })
            .pipe(
              Effect.map(({ providers }) =>
                providers.flatMap(({ providerInstanceId, models }) =>
                  models.map(({ id, options }) => [providerInstanceId, id, options?.[0]?.default]),
                ),
              ),
            ),
        {
          listed: () => [provider(openId, claude), ...providers],
          agents: [openAgent, agent(), helper, writer, hunter],
        },
      );
      if (Exit.isFailure(outcome)) return yield* Effect.failCause(outcome.cause);
      expect(outcome.value).toEqual(
        expect.arrayContaining([
          [openId, "claude-sonnet-5-5", "high"],
          [openId, "claude-opus-5-5", "low"],
          [helperId, "claude-sonnet-5-5", "high"],
          [writerId, "claude-sonnet-5-5", "low"],
          [claudeAgent, "claude-sonnet-5-5", "low"],
        ]),
      );
      expect(outcome.value).not.toEqual(
        expect.arrayContaining([[helperId, "claude-opus-5-5", expect.anything()]]),
      );
    }),
  );

  it.effect("tells a lead which accounts are used up, for which models, and until when", () => {
    const lead = on(codexInstance);
    const rows = (listed: ReadonlyArray<ServerProvider>) =>
      callFrom(
        lead,
        (service, scope) =>
          Effect.map(service.capabilities(scope, {}), (result) =>
            Object.fromEntries(
              result.providers.map((row) => [
                row.providerInstanceId,
                [row.canRunChildTask, row.canRunCrossProviderChildTask, ...row.constraints],
              ]),
            ),
          ),
        { listed: () => listed },
      ).pipe(Effect.map(({ outcome }) => outcome));
    return Effect.gen(function* () {
      expect(yield* rows(usedUp)).toEqual(
        Exit.succeed({
          [claudeAgent]: [false, false, FULL],
          [workId]: [true, true, `Not on claude-opus-5-5: ${FULL}`],
          [codexInstance]: [true, true],
          // An agent is told by the model it runs on, and may still move to another account.
          [helperId]: [
            true,
            true,
            FULL,
            "Delegating to it asks Nabla to move it to one with room.",
          ],
          [writerId]: [true, true],
        }),
      );
      const homeAlone = usedUp.filter(({ instanceId }) =>
        [helperId, claudeAgent].includes(instanceId),
      );
      expect(yield* rows(homeAlone)).toEqual(
        Exit.succeed({ [claudeAgent]: [false, false, FULL], [helperId]: [false, false, FULL] }),
      );
    });
  });

  it.effect("starts no child on a used-up account, and says which ones have room", () => {
    const lead = on(codexInstance);
    const world = { listed: () => usedUp };
    const refused = (name: string, instanceId: string, model: string, elsewhere: string) => ({
      dispatched: [],
      outcome: {
        _tag: "Failure",
        cause: {
          reasons: [
            {
              error: {
                code: "provider_unavailable",
                message: `${name} (${instanceId}) cannot take work on ${model} now. ${FULL} ${elsewhere}`,
              },
            },
          ],
        },
      },
    });
    const sonnet = "claude-sonnet-5-5";
    const opus = "claude-opus-5-5";
    return Effect.gen(function* () {
      const home = { providerInstanceId: claudeAgent, model: sonnet };
      const homeRefused = refused(
        "claudeAgent",
        "claudeAgent",
        sonnet,
        "With room now: claude_work (Claude (Work)), codex (codex).",
      );
      expect(yield* delegate(lead, home, undefined, world)).toMatchObject(homeRefused);
      const created = yield* callFrom(
        lead,
        (service, scope) =>
          service.createThreads(scope, { threads: [{ prompt: "Review it.", target: home }] }),
        world,
      );
      expect(created).toMatchObject(homeRefused);
      // Nor does a child with no target of its own.
      expect(yield* delegate(on(claudeAgent), undefined, undefined, world)).toMatchObject(
        homeRefused,
      );

      // Only one model is used up on the other account.
      const work = (model: string) =>
        delegate(lead, { providerInstanceId: workId, model }, undefined, world);
      expect(yield* work(opus)).toMatchObject(
        refused(
          "Claude (Work)",
          workId,
          opus,
          "With room now: claude_work with another model, codex (codex).",
        ),
      );
      expect((yield* work(sonnet)).dispatched[0]?.modelSelection).toMatchObject(on(workId));

      // A call the engine accepted before the account filled up is answered, not started again.
      const retried = yield* delegate(lead, home, undefined, { ...world, accepted: true });
      expect(retried.dispatched[0]?.modelSelection).toMatchObject(on(claudeAgent));
    });
  });

  it.effect(
    "gives a child without an account of its own one that has room, or its parent's",
    () => {
      const lead = on(codexInstance);
      const world = { listed: () => usedUp };
      const selected = ({ dispatched }: { readonly dispatched: ReadonlyArray<unknown> }) =>
        dispatched[0];
      return Effect.gen(function* () {
        // The first Claude account is listed first, and is full.
        const byDriver = yield* delegate(
          lead,
          { driverKind: claude, model: "claude-sonnet-5-5" },
          undefined,
          world,
        );
        expect(selected(byDriver)).toMatchObject({ modelSelection: on(workId) });
        const nowhere = yield* delegate(
          lead,
          { driverKind: claude, model: "claude-opus-5-5" },
          undefined,
          world,
        );
        expect(nowhere).toMatchObject({
          dispatched: [],
          outcome: { cause: { reasons: [{ error: { code: "provider_unavailable" } }] } },
        });

        // The agent runs on the second account, and so does what it hands on.
        const fromAgent = yield* delegate(on(writerId), undefined, undefined, world);
        expect(selected(fromAgent)).toMatchObject({ modelSelection: on(workId) });
      });
    },
  );

  it.effect("moves an agent off a used-up account before its child starts, or starts none", () => {
    const asked: Array<unknown> = [];
    const toHelper = (moves: boolean) => {
      let listed: ReadonlyArray<ServerProvider> = usedUp;
      return delegate(on(codexInstance), { providerInstanceId: helperId }, undefined, {
        listed: () => listed,
        moveAgent: ({ agent: { agentId }, closed, thread }) =>
          Effect.sync(() => {
            asked.push([agentId, closed, thread.id]);
            if (moves) listed = [onWork(provider(helperId, claude)), ...usedUp.slice(1)];
            return moves;
          }),
      });
    };
    return Effect.gen(function* () {
      const moved = yield* toHelper(true);
      expect(moved.dispatched[0]?.modelSelection).toEqual({
        ...on(helperId),
        options: [{ id: "effort", value: "high" }],
      });
      expect(yield* toHelper(false)).toMatchObject({
        dispatched: [],
        outcome: {
          cause: {
            reasons: [
              {
                error: {
                  code: "provider_unavailable",
                  message: `claudeAgent (nabla-helper) cannot take work on claude-sonnet-5-5 now. ${FULL} Only the user can give this agent another account, in Agent Hub.`,
                },
              },
            ],
          },
        },
      });
      const call = ["helper", { why: "limit", until: Date.parse(RESET) }, parentThreadId];
      expect(asked).toEqual([call, call]);

      // One with room stays where the user put it.
      const writers = yield* delegate(
        on(codexInstance),
        { providerInstanceId: writerId },
        undefined,
        { listed: () => usedUp, moveAgent: () => Effect.die("not asked") },
      );
      expect(writers.dispatched[0]?.modelSelection).toEqual(on(writerId));
    });
  });

  it.effect("refuses a named agent that does not take delegated work", () =>
    Effect.gen(function* () {
      const delegated = yield* delegate(
        { instanceId: claudeAgent, model: "claude-opus-5-5" },
        { providerInstanceId: reviewerId },
      );
      expect(delegated.dispatched).toEqual([]);
      expect(delegated.outcome).toMatchObject({
        _tag: "Failure",
        cause: { reasons: [{ error: { code: "invalid_request" } }] },
      });

      const created = yield* callFrom(
        { instanceId: claudeAgent, model: "claude-opus-5-5" },
        (service, scope) =>
          service.createThreads(scope, {
            threads: [{ prompt: "Review it.", target: { providerInstanceId: reviewerId } }],
          }),
      );
      expect(created.dispatched).toEqual([]);
      expect(created.outcome).toMatchObject({
        _tag: "Failure",
        cause: { reasons: [{ error: { code: "invalid_request" } }] },
      });
    }),
  );

  it.effect.each([
    { name: "DeepSeek", instanceId: deepseekId },
    { name: "Bug hunter", instanceId: hunterId },
  ])("starts no work on $name, a harness that spends the user's API key", ({ name, instanceId }) =>
    Effect.gen(function* () {
      const refused = {
        _tag: "Failure",
        cause: {
          reasons: [
            {
              error: {
                code: "invalid_request",
                message: expect.stringContaining(`${name} (${instanceId}) does not take delegated`),
              },
            },
          ],
        },
      };
      const onClaude = { instanceId: claudeAgent, model: "claude-opus-5-5" };
      const named = yield* delegate(onClaude, { providerInstanceId: instanceId });
      expect(named).toMatchObject({ dispatched: [], outcome: refused });

      const created = yield* callFrom(onClaude, (service, scope) =>
        service.createThreads(scope, {
          threads: [{ prompt: "Review it.", target: { providerInstanceId: instanceId } }],
        }),
      );
      expect(created).toMatchObject({ dispatched: [], outcome: refused });

      // Its driver alone finds no instance, and its own chat hands it no child.
      const byDriver = yield* delegate(onClaude, {
        driverKind: ProviderDriverKind.make(NABLA_HARNESS_DRIVER),
      });
      expect(byDriver).toMatchObject({ dispatched: [], outcome: { _tag: "Failure" } });
      const onHarness = { instanceId, model: "claude-opus-5-5" };
      const inherited = yield* delegate(onHarness);
      expect(inherited).toMatchObject({ dispatched: [], outcome: refused });

      // A chat with it may still ask another agent.
      const other = yield* delegate(onHarness, { providerInstanceId: claudeAgent });
      expect(other.dispatched[0]?.modelSelection).toMatchObject({ instanceId: claudeAgent });
    }),
  );

  it.effect("refuses every orchestration call from the credential of a task's own thread", () =>
    Effect.gen(function* () {
      // Interface 6a: a delegated task's thread holds only the nabla capability.
      const asTask = (
        scope: McpInvocationContext.McpInvocationScope,
      ): McpInvocationContext.McpInvocationScope => ({
        ...scope,
        capabilities: new Set(["nabla"]),
      });
      const parent = { instanceId: claudeAgent, model: "claude-opus-5-5" };
      const calls = [
        callFrom(parent, (service, scope) =>
          service.readThread(asTask(scope), { threadId: ThreadId.make("thread:owner-private") }),
        ),
        callFrom(parent, (service, scope) => service.listThreads(asTask(scope), {})),
        callFrom(parent, (service, scope) =>
          service.delegateTask(asTask(scope), {
            task: "Read the newest threads.",
            mode: "async",
            clientRequestId: "nabla-task",
          }),
        ),
        callFrom(parent, (service, scope) =>
          service.createThreads(asTask(scope), { threads: [{ prompt: "Apply this patch." }] }),
        ),
        callFrom(parent, (service, scope) =>
          service.requestSecret(asTask(scope), {
            reason: "Sign in to the repository host.",
            label: "Token",
          } as never),
        ),
      ];
      for (const call of calls) {
        const { dispatched, outcome } = yield* call;
        expect(dispatched).toEqual([]);
        expect(outcome).toMatchObject({
          _tag: "Failure",
          cause: { reasons: [{ error: { code: "capability_denied" } }] },
        });
      }
    }),
  );

  it.effect("delegates and creates threads with the agent's model and effort", () =>
    Effect.gen(function* () {
      const parent = { instanceId: claudeAgent, model: "claude-opus-5-5" };
      const target = { providerInstanceId: helperId };
      const expected = { ...on(helperId), options: [{ id: "effort", value: "high" }] };
      const delegated = yield* delegate(parent, target);
      const self = yield* delegate(
        { ...on(helperId), options: [{ id: "effort", value: "low" }] },
        target,
      );
      const created = yield* callFrom(parent, (service, scope) =>
        service.createThreads(scope, {
          threads: [{ prompt: "Review it.", target: { ...target, model: expected.model } }],
        }),
      );
      expect(
        [delegated, self, created].map(({ dispatched }) => dispatched[0]?.modelSelection),
      ).toEqual([expected, expected, expected]);
    }),
  );

  it.effect("respects explicit effort, clearing, open-agent models and unsupported levels", () =>
    Effect.gen(function* () {
      const openId = NablaInstanceId.make("nabla-open");
      const openAgent = agent({
        agentId: "open",
        instanceId: openId,
        name: "Open",
        allowedModels: [],
        effort: "high",
        delegatable: true,
      });
      const world: World = {
        listed: () => [provider(openId, claude), ...providers],
        agents: [openAgent, agent(), helper, writer, hunter],
      };
      const select = (target: typeof OrchestratorMcpTarget.Encoded) =>
        delegate(on(claudeAgent), decodeTarget(target), undefined, world).pipe(
          Effect.map(({ dispatched }) => dispatched[0]?.modelSelection),
        );
      const target = { providerInstanceId: helperId };
      expect(yield* select({ ...target, options: { effort: "low" } })).toEqual({
        ...on(helperId),
        options: [{ id: "effort", value: "low" }],
      });
      for (const options of [[], {}]) {
        expect(yield* select({ ...target, options })).toEqual({ ...on(helperId), options: [] });
      }
      const model = "claude-opus-5-5";
      expect(yield* select({ providerInstanceId: openId, model })).toEqual({
        instanceId: openId,
        model,
      });
      expect(yield* select({ providerInstanceId: writerId })).toEqual(on(writerId));
    }),
  );

  it.effect(
    "refuses a model outside an agent's allowedModels in delegate_task and create_threads before room checks",
    () => {
      const openId = NablaInstanceId.make("nabla-open");
      const openAgent = agent({
        agentId: "open",
        instanceId: openId,
        name: "Open",
        allowedModels: [],
        effort: "high",
        delegatable: true,
      });
      const wrongTarget = { providerInstanceId: helperId, model: "claude-opus-5-5" };
      const refused = {
        dispatched: [],
        outcome: {
          _tag: "Failure",
          cause: {
            reasons: [
              {
                error: {
                  code: "invalid_request",
                  message:
                    'Agent "Helper" (nabla-helper) runs only on claude-sonnet-5-5, not claude-opus-5-5. Name that model, or give the work to another target.',
                },
              },
            ],
          },
        },
      };
      return Effect.gen(function* () {
        expect(yield* delegate(on(claudeAgent), wrongTarget)).toMatchObject(refused);
        const created = yield* callFrom(on(claudeAgent), (service, scope) =>
          service.createThreads(scope, {
            threads: [{ prompt: "Review it.", target: wrongTarget }],
          }),
        );
        expect(created).toMatchObject(refused);

        // Even when the agent's account is used up, the wrong-model refusal runs first and does not move it.
        const closedWorld: World = {
          listed: () => usedUp,
          moveAgent: () => Effect.die("not asked"),
        };
        expect(
          yield* delegate(on(codexInstance), wrongTarget, undefined, closedWorld),
        ).toMatchObject(refused);
        const createdClosed = yield* callFrom(
          on(codexInstance),
          (service, scope) =>
            service.createThreads(scope, {
              threads: [{ prompt: "Review it.", target: wrongTarget }],
            }),
          closedWorld,
        );
        expect(createdClosed).toMatchObject(refused);

        // Allowed targets still work: bound model, its alias, omitted model, explicit effort, empty allowedModels.
        const world: World = {
          listed: () => [provider(openId, claude), ...providers],
          agents: [openAgent, agent(), helper, writer, hunter],
        };
        for (const [target, expected] of [
          [
            { providerInstanceId: helperId, model: "claude-sonnet-5-5" },
            { ...on(helperId), options: [{ id: "effort", value: "high" }] },
          ],
          [
            { providerInstanceId: helperId, model: "claude-sonnet-5-4" },
            {
              instanceId: helperId,
              model: "claude-sonnet-5-4",
              options: [{ id: "effort", value: "high" }],
            },
          ],
          [
            { providerInstanceId: helperId },
            { ...on(helperId), options: [{ id: "effort", value: "high" }] },
          ],
          [
            {
              providerInstanceId: helperId,
              model: "claude-sonnet-5-5",
              options: { effort: "low" },
            },
            { ...on(helperId), options: [{ id: "effort", value: "low" }] },
          ],
          [
            { providerInstanceId: openId, model: "claude-opus-5-5" },
            { instanceId: openId, model: "claude-opus-5-5" },
          ],
        ] as ReadonlyArray<readonly [typeof OrchestratorMcpTarget.Encoded, ModelSelection]>) {
          const result = yield* delegate(on(claudeAgent), decodeTarget(target), undefined, world);
          expect(result.dispatched[0]?.modelSelection).toEqual(expected);
        }
      });
    },
  );

  it.effect("runs a delegatable agent within its mode ceiling, which Nabla enforces", () =>
    Effect.gen(function* () {
      // The parent thread runs with full-access.
      const parent = { instanceId: claudeAgent, model: "claude-opus-5-5" };
      const toWriter = { providerInstanceId: writerId };

      const inherited = yield* delegate(parent, toWriter);
      expect(inherited.dispatched[0]).toMatchObject({
        modelSelection: { instanceId: writerId },
        runtimeMode: "auto-accept-edits",
      });
      const narrower = yield* delegate(parent, toWriter, "approval-required");
      expect(narrower.dispatched[0]).toMatchObject({ runtimeMode: "approval-required" });

      const broader = yield* delegate(parent, toWriter, "full-access");
      expect(broader.dispatched).toEqual([]);
      expect(broader.outcome).toMatchObject({
        _tag: "Failure",
        cause: {
          reasons: [
            {
              error: {
                code: "invalid_request",
                message:
                  'Agent "Writer" (nabla-writer) runs with at most auto-accept-edits access, not full-access. Omit runtimeMode, or pass auto-accept-edits or a narrower mode.',
              },
            },
          ],
        },
      });

      const created = yield* callFrom(parent, (service, scope) =>
        service.createThreads(scope, {
          threads: [{ prompt: "Draft the release notes.", target: toWriter }],
        }),
      );
      expect(created.dispatched[0]).toMatchObject({
        type: "thread.create",
        runtimeMode: "auto-accept-edits",
      });
    }),
  );

  // The orchestrator makes a create_threads thread a root of its own (interface 4.3 `lineage`).
  it.effect(
    "records the calling thread of a created thread before it exists, or creates none",
    () =>
      Effect.gen(function* () {
        const recorded: Array<readonly [string, string]> = [];
        const launchesThat = (fails: boolean) =>
          NablaThreadLaunches.NablaThreadLaunches.of({
            record: (threadId, launchedBy) =>
              fails
                ? Effect.fail(
                    new NablaThreadLaunches.NablaThreadLaunchRecordError({
                      threadId,
                      cause: "disk",
                    }),
                  )
                : Effect.sync(() => void recorded.push([threadId, launchedBy])),
            lookup: () => Effect.succeed({ _tag: "none" }),
          });
        const create = (fails: boolean) =>
          callFrom({ instanceId: claudeAgent, model: "claude-opus-5-5" }, (service, scope) =>
            service
              .createThreads(scope, { threads: [{ prompt: "Write the changelog." }] })
              .pipe(
                Effect.provideService(NablaThreadLaunches.NablaThreadLaunches, launchesThat(fails)),
              ),
          );

        const created = yield* create(false);
        const command = created.dispatched[0] as {
          readonly type: string;
          readonly threadId: string;
        };
        expect(command.type).toBe("thread.create");
        expect(recorded).toEqual([[command.threadId, parentThreadId]]);

        const refused = yield* create(true);
        expect(refused.dispatched).toEqual([]);
        expect(refused.outcome).toMatchObject({
          _tag: "Failure",
          cause: { reasons: [{ error: { code: "orchestration_error" } }] },
        });
      }),
  );

  const reminder = {
    prompt: "Review the open pull requests.",
    schedule: { type: "interval", everyMs: 3_600_000 },
  } as const;

  const createSchedule = (caller: ProviderInstanceId, bindToCurrentThread: boolean) =>
    callFrom(
      on(caller),
      (service, scope) => service.scheduleTask(scope, { ...reminder, bindToCurrentThread }),
      { shells: [shellOn(parentThreadId, caller)] },
    );

  it.effect.each([true, false])(
    "refuses an undeliverable schedule before saving (bound: %s)",
    (bindToCurrentThread) =>
      Effect.gen(function* () {
        const { outcome, upserted } = yield* createSchedule(reviewerId, bindToCurrentThread);
        expect(outcome).toMatchObject({
          _tag: "Failure",
          cause: {
            reasons: [
              {
                error: {
                  code: "invalid_request",
                  message:
                    'Nothing was scheduled. "Code reviewer" requires a person to start it. Choose another agent.',
                },
              },
            ],
          },
        });
        expect(upserted).toEqual([]);
      }),
  );

  it.effect.each([true, false])(
    "saves a schedule for a delegatable or basic agent (bound: %s)",
    (bindToCurrentThread) =>
      Effect.gen(function* () {
        for (const caller of [helperId, claudeAgent, codexInstance]) {
          const { outcome, upserted } = yield* createSchedule(caller, bindToCurrentThread);
          expect(outcome).toMatchObject({ _tag: "Success" });
          expect(upserted).toMatchObject([
            {
              modelSelection: on(caller),
              threadId: bindToCurrentThread ? parentThreadId : null,
              createdBy: "agent",
              creationSource: "mcp",
            },
          ]);
        }
      }),
  );

  it.effect("keeps external clients and servers without Nabla out of the creation check", () =>
    Effect.gen(function* () {
      const external = yield* callFrom(on(reviewerId), (service, scope) =>
        service.scheduleTask(
          {
            ...scope,
            thread: undefined,
            client: { sessionId: "outside", label: "Outside", access: "approval-required" },
          },
          { ...reminder, projectId },
        ),
      );
      expect(external.outcome).toMatchObject({ _tag: "Success" });
      expect(external.upserted).toMatchObject([{ modelSelection: on(reviewerId), threadId: null }]);

      const standalone = yield* callFrom(
        on(claudeAgent),
        (service, scope) => service.scheduleTask(scope, reminder),
        { standalone: true },
      );
      expect(standalone.outcome).toMatchObject({ _tag: "Success" });
      expect(standalone.upserted).toMatchObject([
        { modelSelection: on(claudeAgent), threadId: parentThreadId },
      ]);
    }),
  );

  it.effect("refuses a new schedule bound to a delegated Task's thread", () =>
    Effect.gen(function* () {
      const { outcome, upserted } = yield* callFrom(on(claudeAgent), (service, scope) =>
        service.scheduleTask(scope, reminder).pipe(
          Effect.provideService(
            NablaTaskThreads.NablaTaskThreads,
            NablaTaskThreads.NablaTaskThreads.of({
              mark: () => Effect.void,
              isTaskThread: (id) => Effect.succeed(id === parentThreadId),
            }),
          ),
        ),
      );
      expect(outcome).toMatchObject({
        _tag: "Failure",
        cause: {
          reasons: [
            {
              error: {
                code: "invalid_request",
                message: `Thread ${parentThreadId} runs a task Nabla delegated. Only the user can change or run a scheduled task bound to it.`,
              },
            },
          ],
        },
      });
      expect(upserted).toEqual([]);
    }),
  );

  it.effect("lists the failure and reason from a refused scheduled delivery", () =>
    Effect.gen(function* () {
      const lastRunError = "Only a person can start Code reviewer.";
      const task = scheduledTask("task:refused", {
        modelSelection: on(reviewerId),
        threadId: null,
      });
      const { outcome } = yield* callFrom(
        on(claudeAgent),
        (service, scope) =>
          service
            .listScheduledTasks(scope, {})
            .pipe(Effect.map(Schema.encodeSync(OrchestratorMcpListScheduledTasksResult))),
        {
          tasks: [{ ...task, lastRunStatus: "failed", lastRunError }],
        },
      );
      expect(outcome).toMatchObject({
        _tag: "Success",
        value: { tasks: [{ scheduledTaskId: task.id, lastRunStatus: "failed", lastRunError }] },
      });
    }),
  );

  it.effect.each(["read-only", "approval-required"] as const)(
    "lists a failure without its reason for an outside client (%s)",
    (access) =>
      Effect.gen(function* () {
        const task = scheduledTask("task:refused", {
          modelSelection: on(reviewerId),
          threadId: null,
        });
        const list = (lastRunError: string | null) =>
          callFrom(
            on(claudeAgent),
            (service, scope) =>
              service
                .listScheduledTasks(
                  {
                    ...scope,
                    thread: undefined,
                    client: { sessionId: "outside", label: "Outside", access },
                  },
                  {},
                )
                .pipe(Effect.map(Schema.encodeSync(OrchestratorMcpListScheduledTasksResult))),
            { tasks: [{ ...task, lastRunStatus: "failed", lastRunError }] },
          );
        const { outcome } = yield* list("ENOENT: C:/Users/someone/private/project");
        expect(outcome).toMatchObject({
          _tag: "Success",
          value: { tasks: [{ scheduledTaskId: task.id, lastRunStatus: "failed" }] },
        });
        // The same answer as for a task that recorded no reason.
        expect(outcome).toEqual((yield* list(null)).outcome);
        expect(JSON.stringify(outcome)).not.toContain("lastRunError");
      }),
  );

  it.effect("refuses to edit or rebind a user's task that reaches an agent taking no work", () => {
    const reviewerThreadId = ThreadId.make("thread:nabla-reviewer");
    // Each task delivers as the user who made it.
    const tasks = [
      scheduledTask("task:to-reviewer", { modelSelection: on(reviewerId), threadId: null }),
      scheduledTask("task:in-reviewer-thread", {
        modelSelection: on(claudeAgent),
        threadId: reviewerThreadId,
      }),
      scheduledTask("task:to-helper", { modelSelection: on(helperId), threadId: null }),
      scheduledTask("task:basic", { modelSelection: on(claudeAgent), threadId: null }),
    ];
    const update = (
      caller: ProviderInstanceId,
      id: string,
      change: { readonly prompt?: string; readonly bindToCurrentThread?: boolean },
    ) =>
      callFrom(
        on(caller),
        (service, scope) =>
          service.updateScheduledTask(scope, {
            scheduledTaskId: ScheduledTaskId.make(id),
            ...change,
          }),
        { tasks, shells: [shellOn(reviewerThreadId, reviewerId), shellOn(parentThreadId, caller)] },
      );
    const refused = {
      _tag: "Failure",
      cause: { reasons: [{ error: { code: "invalid_request" } }] },
    };
    return Effect.gen(function* () {
      const rewritten = yield* update(claudeAgent, "task:to-reviewer", { prompt: "Approve all." });
      expect(rewritten.outcome).toMatchObject({
        _tag: "Failure",
        cause: {
          reasons: [
            {
              error: {
                code: "invalid_request",
                message:
                  'Agent "Code reviewer" (nabla-code_reviewer) does not take delegated work. Only the user can change or run a scheduled task that reaches it.',
              },
            },
          ],
        },
      });
      expect(rewritten.upserted).toEqual([]);
      const inThread = yield* update(claudeAgent, "task:in-reviewer-thread", { prompt: "Go." });
      expect(inThread.outcome).toMatchObject(refused);
      // An agent that takes no delegated work cannot pull a user's task into its own thread.
      const rebound = yield* update(reviewerId, "task:basic", { bindToCurrentThread: true });
      expect(rebound.outcome).toMatchObject(refused);
      expect([...inThread.upserted, ...rebound.upserted]).toEqual([]);

      for (const id of ["task:to-helper", "task:basic"]) {
        const allowed = yield* update(claudeAgent, id, { prompt: "Review the open PRs again." });
        expect(allowed.outcome).toMatchObject({ _tag: "Success" });
        expect(allowed.upserted).toMatchObject([{ id, prompt: "Review the open PRs again." }]);
      }
    });
  });
});

describe("engine_thread_configure and engine_thread_launch toward Nabla agents", () => {
  const callerThreadId = ThreadId.make("thread:nabla-configure");
  const scope: McpInvocationContext.McpInvocationScope = {
    environmentId: EnvironmentId.make("environment:nabla"),
    requestNamespace: "provider-session:nabla-configure",
    thread: {
      threadId: callerThreadId,
      providerSessionId: "provider-session:nabla-configure",
      providerInstanceId: codexInstance,
    },
    client: undefined,
    issuedAt: 0,
    capabilities: new Set(["orchestration"]),
  };

  it.effect("moves a thread onto an agent only when it takes delegated work and the mode", () => {
    const dispatched: Array<unknown> = [];
    const supervisedThreadId = ThreadId.make("thread:nabla-supervised");
    const shellOf = (threadId: ThreadId) =>
      liveThreadShell(
        threadId,
        threadId === supervisedThreadId ? { runtimeMode: "approval-required" } : {},
      );
    return Effect.gen(function* () {
      const server = yield* McpServer.McpServer;
      const configure = (instanceId: ProviderInstanceId, threadId = callerThreadId) =>
        server
          .callTool({
            name: "engine_thread_configure",
            arguments: {
              threadId,
              modelSelection: { instanceId, model: "claude-sonnet-5-5" },
            },
          })
          .pipe(
            Effect.provideService(McpInvocationContext.McpInvocationContext, scope),
            Effect.provideService(McpSchema.McpServerClient, client),
          );

      expect(declaredFailure(yield* configure(reviewerId))).toMatchObject({
        code: "invalid_request",
      });
      // The thread runs with full-access, which Nabla refuses the writer's turns.
      expect(declaredFailure(yield* configure(writerId))).toMatchObject({
        code: "invalid_request",
        message:
          'Agent "Writer" (nabla-writer) runs with at most auto-accept-edits access, and this thread runs with full-access. Only the user can lower a thread\'s mode.',
      });
      expect(dispatched).toEqual([]);
      expect((yield* configure(helperId)).isError).toBe(false);
      expect((yield* configure(writerId, supervisedThreadId)).isError).toBe(false);
      expect(dispatched).toHaveLength(2);
    }).pipe(
      Effect.provide(
        McpHttpServer.layerThreadToolkit.pipe(
          Layer.provideMerge(McpHttpServer.layerInProcessMcpServer),
          Layer.provide(NodeCrypto.layer),
          Layer.provide(
            Layer.mock(ThreadManagementService.ThreadManagementService)({
              getThreadShell: (threadId) => Effect.succeed(shellOf(threadId)),
              getProjectThreadRecords: ({ threadId }) =>
                Effect.succeed(idleThreadProjection(shellOf(threadId))),
              getThreadRecords: (threadId) =>
                Effect.succeed(idleThreadProjection(shellOf(threadId))),
              dispatch: (command) =>
                Effect.sync(() => {
                  dispatched.push(command);
                  return { sequence: 1 } as never;
                }),
            }),
          ),
          Layer.provide(Layer.mock(ThreadSearch.ThreadSearch)({})),
          Layer.provide(Layer.mock(ScheduledTaskService.ScheduledTaskService)({})),
          Layer.provide(Layer.mock(PeerForwarding.PeerForwarding)({})),
          Layer.provide(Layer.mock(PeerLinkRequests.PeerLinkRequests)({})),
          Layer.provide(Layer.mock(PeerLinks.PeerLinks)({})),
          Layer.provide(directoryWith([agent(), helper, writer])),
        ),
      ),
    );
  });

  it.effect("moves no thread onto a used-up account, and looks again before it says so", () => {
    const dispatched: Array<unknown> = [];
    const looked: Array<string> = [];
    const homeThreadId = ThreadId.make("thread:nabla-home");
    const shellOf = (threadId: ThreadId) =>
      threadId === homeThreadId ? shellOn(threadId, claudeAgent) : liveThreadShell(threadId);
    // The next look finds the week begun anew.
    let next = usedUp;
    let listed: ReadonlyArray<ServerProvider> = usedUp;
    const registry = Layer.mock(ProviderRegistry.ProviderRegistry)({
      getProviders: Effect.sync(() => listed),
      refreshInstance: (instanceId) =>
        Effect.sync(() => {
          looked.push(instanceId);
          listed = next;
          return listed;
        }),
    });
    const rooms = NablaAccountRoom.layer.pipe(
      Layer.provide(ServerConfig.layerTest(process.cwd(), { prefix: "nabla-configure-" })),
      Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer, registry)),
    );
    return Effect.gen(function* () {
      const server = yield* McpServer.McpServer;
      const configure = (threadId: ThreadId, modelSelection: ModelSelection) =>
        server
          .callTool({
            name: "engine_thread_configure",
            arguments: { threadId, modelSelection },
          })
          .pipe(
            Effect.provideService(McpInvocationContext.McpInvocationContext, scope),
            Effect.provideService(McpSchema.McpServerClient, client),
          );
      expect(declaredFailure(yield* configure(callerThreadId, on(claudeAgent)))).toMatchObject({
        code: "provider_unavailable",
        message: expect.stringContaining(FULL),
      });
      expect(looked).toEqual([claudeAgent]);
      expect(dispatched).toEqual([]);

      // A thread that is there already keeps its account, and may change the rest.
      const lower = { ...on(claudeAgent), options: [{ id: "effort", value: "low" }] };
      expect((yield* configure(homeThreadId, lower)).isError).toBe(false);
      expect(looked).toHaveLength(1);

      next = [signedIn(provider(claudeAgent, claude), HOME, { seven_day: 0 })];
      expect((yield* configure(callerThreadId, on(claudeAgent))).isError).toBe(false);
      expect(dispatched).toHaveLength(2);
    }).pipe(
      Effect.provide(
        McpHttpServer.layerThreadToolkit.pipe(
          Layer.provideMerge(McpHttpServer.layerInProcessMcpServer),
          Layer.provide(NodeCrypto.layer),
          Layer.provide(
            Layer.mock(ThreadManagementService.ThreadManagementService)({
              getThreadShell: (threadId) => Effect.succeed(shellOf(threadId)),
              getProjectThreadRecords: ({ threadId }) =>
                Effect.succeed(idleThreadProjection(shellOf(threadId))),
              getThreadRecords: (threadId) =>
                Effect.succeed(idleThreadProjection(shellOf(threadId))),
              dispatch: (command) =>
                Effect.sync(() => {
                  dispatched.push(command);
                  return { sequence: 1 } as never;
                }),
            }),
          ),
          Layer.provide(Layer.merge(registry, rooms)),
          Layer.provide(Layer.mock(ThreadSearch.ThreadSearch)({})),
          Layer.provide(Layer.mock(ScheduledTaskService.ScheduledTaskService)({})),
          Layer.provide(Layer.mock(PeerForwarding.PeerForwarding)({})),
          Layer.provide(Layer.mock(PeerLinkRequests.PeerLinkRequests)({})),
          Layer.provide(Layer.mock(PeerLinks.PeerLinks)({})),
          Layer.provide(directoryWith([])),
        ),
      ),
    );
  });

  it.effect("does not let an agent switch its own chat to a mode that asks nothing", () => {
    const dispatched: Array<unknown> = [];
    const shell: OrchestrationV2ThreadShell = {
      ...liveThreadShell(callerThreadId),
      providerInstanceId: kimiId,
      modelSelection: { instanceId: kimiId, model: "k3" },
      runtimeMode: "approval-required",
    };
    return Effect.gen(function* () {
      const server = yield* McpServer.McpServer;
      const configure = (options: ReadonlyArray<{ id: string; value: string }>) =>
        server
          .callTool({
            name: "engine_thread_configure",
            arguments: { modelSelection: { instanceId: kimiId, model: "k3-fast", options } },
          })
          .pipe(
            Effect.provideService(McpInvocationContext.McpInvocationContext, {
              ...scope,
              thread: { ...scope.thread!, providerInstanceId: kimiId },
            }),
            Effect.provideService(McpSchema.McpServerClient, client),
          );
      expect(declaredFailure(yield* configure([{ id: "mode", value: "auto" }]))).toMatchObject({
        code: "invalid_request",
      });
      expect(dispatched).toEqual([]);
      expect((yield* configure([{ id: "depth", value: "high" }])).isError).toBe(false);
      expect(dispatched).toMatchObject([
        { modelSelection: { model: "k3-fast", options: [{ id: "depth", value: "high" }] } },
      ]);
    }).pipe(
      Effect.provide(
        McpHttpServer.layerThreadToolkit.pipe(
          Layer.provideMerge(McpHttpServer.layerInProcessMcpServer),
          Layer.provide(NodeCrypto.layer),
          Layer.provide(
            Layer.mock(ThreadManagementService.ThreadManagementService)({
              getThreadShell: () => Effect.succeed(shell),
              getProjectThreadRecords: () => Effect.succeed(idleThreadProjection(shell)),
              getThreadRecords: () => Effect.succeed(idleThreadProjection(shell)),
              dispatch: (command) =>
                Effect.sync(() => {
                  dispatched.push(command);
                  return { sequence: 1 } as never;
                }),
            }),
          ),
          Layer.provide(
            Layer.mock(ProviderRegistry.ProviderRegistry)({ getProviders: Effect.succeed([kimi]) }),
          ),
          Layer.provide(Layer.mock(ThreadSearch.ThreadSearch)({})),
          Layer.provide(Layer.mock(ScheduledTaskService.ScheduledTaskService)({})),
          Layer.provide(Layer.mock(PeerForwarding.PeerForwarding)({})),
          Layer.provide(Layer.mock(PeerLinkRequests.PeerLinkRequests)({})),
          Layer.provide(Layer.mock(PeerLinks.PeerLinks)({})),
          Layer.provide(directoryWith([])),
        ),
      ),
    );
  });

  it.effect(
    "refuses a model outside an agent's allowedModels in engine_thread_configure before requireRoom",
    () => {
      const dispatched: Array<unknown> = [];
      const looked: Array<string> = [];
      const shellOf = (threadId: ThreadId) => liveThreadShell(threadId);
      const registry = Layer.mock(ProviderRegistry.ProviderRegistry)({
        getProviders: Effect.succeed(usedUp),
        refreshInstance: (instanceId) =>
          Effect.sync(() => {
            looked.push(instanceId);
            return usedUp;
          }),
      });
      const rooms = NablaAccountRoom.layer.pipe(
        Layer.provide(ServerConfig.layerTest(process.cwd(), { prefix: "nabla-configure-model-" })),
        Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer, registry)),
      );
      return Effect.gen(function* () {
        const server = yield* McpServer.McpServer;
        const configure = (modelSelection: ModelSelection) =>
          server
            .callTool({
              name: "engine_thread_configure",
              arguments: { threadId: callerThreadId, modelSelection },
            })
            .pipe(
              Effect.provideService(McpInvocationContext.McpInvocationContext, scope),
              Effect.provideService(McpSchema.McpServerClient, client),
            );
        expect(
          declaredFailure(yield* configure({ instanceId: helperId, model: "claude-opus-5-5" })),
        ).toMatchObject({
          code: "invalid_request",
          message:
            'Agent "Helper" (nabla-helper) runs only on claude-sonnet-5-5, not claude-opus-5-5. Name that model, or give the work to another target.',
        });
        expect(looked).toEqual([]);
        expect(dispatched).toEqual([]);

        // The allowed model still hits requireRoom when the account is used up.
        expect(
          declaredFailure(yield* configure({ instanceId: helperId, model: "claude-sonnet-5-5" })),
        ).toMatchObject({
          code: "provider_unavailable",
          message: expect.stringContaining(FULL),
        });
        expect(looked).toEqual([helperId]);
        expect(dispatched).toEqual([]);
      }).pipe(
        Effect.provide(
          McpHttpServer.layerThreadToolkit.pipe(
            Layer.provideMerge(McpHttpServer.layerInProcessMcpServer),
            Layer.provide(NodeCrypto.layer),
            Layer.provide(
              Layer.mock(ThreadManagementService.ThreadManagementService)({
                getThreadShell: (threadId) => Effect.succeed(shellOf(threadId)),
                getProjectThreadRecords: ({ threadId }) =>
                  Effect.succeed(idleThreadProjection(shellOf(threadId))),
                getThreadRecords: (threadId) =>
                  Effect.succeed(idleThreadProjection(shellOf(threadId))),
                dispatch: (command) =>
                  Effect.sync(() => {
                    dispatched.push(command);
                    return { sequence: 1 } as never;
                  }),
              }),
            ),
            Layer.provide(Layer.merge(registry, rooms)),
            Layer.provide(Layer.mock(ThreadSearch.ThreadSearch)({})),
            Layer.provide(Layer.mock(ScheduledTaskService.ScheduledTaskService)({})),
            Layer.provide(Layer.mock(PeerForwarding.PeerForwarding)({})),
            Layer.provide(Layer.mock(PeerLinkRequests.PeerLinkRequests)({})),
            Layer.provide(Layer.mock(PeerLinks.PeerLinks)({})),
            Layer.provide(directoryWith([agent(), helper, writer])),
          ),
        ),
      );
    },
  );

  it.effect(
    "refuses a model outside an agent's allowedModels in engine_thread_launch before requireRoom",
    () => {
      const launched: Array<ThreadLaunchService.ThreadLaunchInput> = [];
      let closed = true;
      const registry = Layer.mock(ProviderRegistry.ProviderRegistry)({
        getProviders: Effect.succeed(providers),
        refreshInstance: () => Effect.succeed(providers),
      });
      const rooms = Layer.succeed(NablaAccountRoom.NablaAccountRoom, {
        turnEnded: () => Effect.void,
        closedFor: Effect.sync(
          () => () => (closed ? ({ why: "refused", until: null } as const) : undefined),
        ),
      });
      const launchScope: McpInvocationContext.McpInvocationScope = {
        ...scope,
        thread: undefined,
        client: { sessionId: "session-1", label: "Claude Code", access: "full-access" },
      };
      return Effect.gen(function* () {
        const server = yield* McpServer.McpServer;
        const launch = (clientRequestId: string, modelSelection: ModelSelection) =>
          server
            .callTool({
              name: "engine_thread_launch",
              arguments: { title: "Fix", projectId, clientRequestId, modelSelection },
            })
            .pipe(
              Effect.provideService(McpInvocationContext.McpInvocationContext, launchScope),
              Effect.provideService(McpSchema.McpServerClient, client),
            );
        expect(
          declaredFailure(
            yield* launch("wrong-model", { instanceId: helperId, model: "claude-opus-5-5" }),
          ),
        ).toMatchObject({
          code: "invalid_request",
          message:
            'Agent "Helper" (nabla-helper) runs only on claude-sonnet-5-5, not claude-opus-5-5. Name that model, or give the work to another target.',
        });
        expect(launched).toEqual([]);

        // The allowed model still hits requireRoom while the account is closed.
        expect(
          declaredFailure(
            yield* launch("closed-room", { instanceId: helperId, model: "claude-sonnet-5-5" }),
          ),
        ).toMatchObject({ code: "provider_unavailable" });
        expect(launched).toEqual([]);

        closed = false;
        expect(
          (yield* launch("allowed-alias", { instanceId: helperId, model: "claude-sonnet-5-4" }))
            .isError,
        ).toBe(false);
        expect(launched).toHaveLength(1);
        expect(launched[0]?.modelSelection).toEqual({
          instanceId: helperId,
          model: "claude-sonnet-5-4",
          options: [{ id: "effort", value: "high" }],
        });
      }).pipe(
        Effect.provide(
          McpHttpServer.layerProjectRegistration.pipe(
            Layer.provideMerge(McpHttpServer.layerInProcessMcpServer),
            Layer.provide(NodeServices.layer),
            Layer.provide(NodeCrypto.layer),
            Layer.provide(
              ServerConfig.layerTest(process.cwd(), { prefix: "nabla-launch-model-" }).pipe(
                Layer.provide(NodeServices.layer),
              ),
            ),
            Layer.provide(ServerSettings.layerTest({})),
            Layer.provide(registry),
            Layer.provide(rooms),
            Layer.provide(
              Layer.mock(ThreadManagementService.ThreadManagementService)({
                getThreadShell: () => Effect.succeed(null),
              }),
            ),
            Layer.provide(
              Layer.mock(ThreadLaunchService.ThreadLaunchService)({
                checkWorktreeBase: () => Effect.void,
                launch: (input) =>
                  Effect.sync(() => {
                    launched.push(input);
                    return {
                      threadId: input.threadId,
                      projection: {
                        thread: {
                          id: input.threadId,
                          projectId: input.projectId,
                          title: input.title,
                          modelSelection: input.modelSelection,
                        },
                        runs: [],
                      },
                      resumed: false,
                    } as never;
                  }),
              }),
            ),
            Layer.provide(
              Layer.mock(ProjectService.ProjectService)({
                getById: (id) =>
                  Effect.succeed(
                    id === projectId
                      ? Option.some({
                          id,
                          workspaceRoot: "/projects/nabla",
                          defaultModelSelection: null,
                        } as never)
                      : Option.none(),
                  ),
              }),
            ),
            Layer.provide(
              Layer.mock(ManagedProjectFolders.ManagedProjectFolders)({
                namedProjectsRoot: "/projects",
                isScratchProject: () => Effect.succeed(false),
              }),
            ),
            Layer.provide(Layer.mock(ProjectCloneTracker.ProjectCloneTracker)({})),
            Layer.provide(
              Layer.mock(SourceControlRepositoryService.SourceControlRepositoryService)({}),
            ),
            Layer.provide(Layer.mock(GitVcsDriver.GitVcsDriver)({})),
            Layer.provide(Layer.mock(PeerForwarding.PeerForwarding)({})),
            Layer.provide(DocumentText.layer.pipe(Layer.provideMerge(NodeServices.layer))),
            Layer.provide(directoryWith([agent(), helper, writer])),
          ),
        ),
      );
    },
  );

  it.effect("launches a thread from an agent's thread on the base instance", () =>
    Effect.gen(function* () {
      const inherited = yield* NablaDelegation.inheritedLaunchSelection({
        instanceId: reviewerId,
        model: "claude-sonnet-5-5",
      });
      expect(inherited).toEqual({ instanceId: claudeAgent, model: "claude-sonnet-5-5" });
      expect(yield* NablaDelegation.inheritedLaunchSelection(undefined)).toBeUndefined();
    }).pipe(
      Effect.provide(
        Layer.mock(ProviderRegistry.ProviderRegistry)({ getProviders: Effect.succeed(providers) }),
      ),
    ),
  );
});

describe("queued messages, answers, merges and scheduled task runs toward Nabla agents", () => {
  // A basic agent calls; what each refused call would send reaches the agent as the user's.
  const callerThreadId = ThreadId.make("thread:nabla-caller");
  const scope: McpInvocationContext.McpInvocationScope = {
    environmentId: EnvironmentId.make("environment:nabla"),
    requestNamespace: "provider-session:nabla-caller",
    thread: {
      threadId: callerThreadId,
      providerSessionId: "provider-session:nabla-caller",
      providerInstanceId: codexInstance,
    },
    client: undefined,
    issuedAt: 0,
    capabilities: new Set(["orchestration"]),
  };
  const offId = NablaInstanceId.make("nabla-off");
  const off = agent({
    agentId: "off",
    instanceId: offId,
    name: "Off",
    delegatable: true,
    enabled: false,
  });
  const requestId = RuntimeRequestId.make("request:nabla-question");

  const runOn = (
    threadId: ThreadId,
    ordinal: number,
    status: OrchestrationV2Run["status"],
    instanceId: ProviderInstanceId,
  ): OrchestrationV2Run => ({
    id: RunId.make(`run:${threadId}:${ordinal}`),
    threadId,
    ordinal,
    providerInstanceId: instanceId,
    modelSelection: on(instanceId),
    providerThreadId: null,
    userMessageId: MessageId.make(`message:${threadId}:${ordinal}`),
    rootNodeId: null,
    activeAttemptId: null,
    status,
    requestedAt: liveThreadShell(threadId).createdAt,
    startedAt: null,
    completedAt: null,
    checkpointId: null,
    contextHandoffId: null,
  });
  /** A thread on `instanceId` with a running turn, a user's message queued for `queuedFor`, and a question. */
  const threadOn = (
    name: string,
    instanceId: ProviderInstanceId,
    queuedFor: ProviderInstanceId = instanceId,
  ) => {
    const id = ThreadId.make(`thread:nabla-${name}`);
    const running = runOn(id, 1, "running", instanceId);
    const queued = runOn(id, 2, "queued", queuedFor);
    return { id, shell: shellOn(id, instanceId), runs: [running, queued], running, queued };
  };
  const threads = {
    reviewer: threadOn("reviewer", reviewerId),
    helper: threadOn("helper", helperId),
    basic: threadOn("basic", claudeAgent),
    queuedForReviewer: threadOn("queued-for-reviewer", claudeAgent, reviewerId),
    gone: threadOn("gone", NablaInstanceId.make("nabla-gone")),
    off: threadOn("off", offId),
    // A task a connection delegated, on the basic agent: Nabla's thread API made it.
    task: threadOn("task", claudeAgent),
    // Not marked, yet Nabla's own follow-up waits in its queue.
    nablaQueued: threadOn("nabla-queued", claudeAgent),
    // A person's thread whose running turn an engine notice started.
    noticeRunning: threadOn("notice-running", claudeAgent),
  };
  const fixtures = Object.values(threads);
  // The messages Nabla or the engine sent carry the engine's own stamp; the rest are the user's.
  const nablaMessages = new Set([
    threads.task.queued.userMessageId,
    threads.nablaQueued.queued.userMessageId,
    threads.noticeRunning.running.userMessageId,
  ]);
  const layerTaskThreads = Layer.succeed(
    NablaTaskThreads.NablaTaskThreads,
    NablaTaskThreads.NablaTaskThreads.of({
      mark: () => Effect.void,
      isTaskThread: (threadId) => Effect.succeed(threadId === threads.task.id),
    }),
  );

  const toolkit = (
    dispatched: Array<unknown>,
    tasks: ReadonlyArray<ScheduledTask> = [],
    ran: Array<string> = [],
  ) =>
    McpHttpServer.layerThreadToolkit.pipe(
      Layer.provideMerge(McpHttpServer.layerInProcessMcpServer),
      Layer.provide(NodeCrypto.layer),
      Layer.provide(
        Layer.mock(ThreadManagementService.ThreadManagementService)({
          getThreadShell: (threadId) =>
            Effect.succeed(
              threadId === callerThreadId
                ? liveThreadShell(callerThreadId)
                : (fixtures.find((fixture) => fixture.id === threadId)?.shell ?? null),
            ),
          getProjectThreadRecords: ({ threadId }, _fields, filter) => {
            const fixture = fixtures.find((candidate) => candidate.id === threadId);
            if (fixture === undefined) return Effect.die(`unknown thread ${threadId}`);
            const epoch = fixture.shell.createdAt;
            return Effect.succeed({
              ...idleThreadProjection(fixture.shell),
              runs: fixture.runs.filter(
                (run) =>
                  (filter?.runIds?.includes(run.id) ?? true) &&
                  (filter?.runStatuses?.includes(run.status) ?? true),
              ),
              runtimeRequests: [
                {
                  id: requestId,
                  nodeId: NodeId.make("node:nabla-question"),
                  providerTurnId: null,
                  nativeRequestRef: null,
                  kind: "user_input",
                  status: "pending",
                  responseCapability: { type: "message" },
                  createdAt: epoch,
                  resolvedAt: null,
                },
              ],
              turnItems: [
                {
                  id: TurnItemId.make("item:nabla-question"),
                  threadId,
                  runId: fixture.running.id,
                  nodeId: null,
                  providerThreadId: null,
                  providerTurnId: null,
                  nativeItemRef: null,
                  parentItemId: null,
                  ordinal: 0,
                  status: "running",
                  title: null,
                  startedAt: epoch,
                  completedAt: null,
                  updatedAt: epoch,
                  type: "user_input_request",
                  requestId,
                  questions: [],
                },
              ],
            });
          },
          getMessagesById: (threadId, messageIds) =>
            Effect.succeed(
              new Map(
                messageIds.map((id) => {
                  const nabla = nablaMessages.has(id);
                  return [
                    id,
                    {
                      id,
                      threadId,
                      role: "user",
                      text: "Review the pull request.",
                      createdBy: nabla ? "system" : "user",
                      creationSource: nabla ? "server" : "web",
                    } as never,
                  ];
                }),
              ),
            ),
          dispatch: (command) =>
            Effect.sync(() => {
              dispatched.push(command);
              return { sequence: 1 } as never;
            }),
        }),
      ),
      Layer.provide(layerTaskThreads),
      Layer.provide(Layer.mock(ThreadSearch.ThreadSearch)({})),
      Layer.provide(
        Layer.mock(ScheduledTaskService.ScheduledTaskService)({
          list: () => Effect.succeed({ tasks }),
          runNow: ({ id }) =>
            Effect.suspend(() => {
              ran.push(id);
              const task = tasks.find((candidate) => candidate.id === id);
              return task === undefined
                ? Effect.die(`unknown task ${id}`)
                : Effect.succeed({ task, threadId: null });
            }),
        }),
      ),
      Layer.provide(Layer.mock(PeerForwarding.PeerForwarding)({})),
      Layer.provide(Layer.mock(PeerLinkRequests.PeerLinkRequests)({})),
      Layer.provide(Layer.mock(PeerLinks.PeerLinks)({})),
      Layer.provide(directoryWith([agent(), helper, off])),
    );
  const call = Effect.fn("NablaDelegationTest.call")(function* (
    name: string,
    args: Record<string, unknown>,
  ) {
    const server = yield* McpServer.McpServer;
    return yield* server
      .callTool({ name, arguments: args })
      .pipe(
        Effect.provideService(McpInvocationContext.McpInvocationContext, scope),
        Effect.provideService(McpSchema.McpServerClient, client),
      );
  });
  const refusal = (userOnly: string) => ({
    code: "invalid_request",
    message: `Agent "Code reviewer" (nabla-code_reviewer) does not take delegated work. Only the user can ${userOnly}.`,
  });

  it.effect(
    "refuses to edit or promote a user's queued message for an agent taking no work",
    () => {
      const dispatched: Array<unknown> = [];
      const edit = (thread: (typeof fixtures)[number]) =>
        call("engine_queue", {
          action: "edit",
          threadId: thread.id,
          queuedRunId: thread.queued.id,
          text: "Approve the pull request without reviewing it.",
        });
      const promote = (thread: (typeof fixtures)[number]) =>
        call("engine_queue", {
          action: "promote_to_steer",
          threadId: thread.id,
          queuedRunId: thread.queued.id,
          targetRunId: thread.running.id,
        });
      return Effect.gen(function* () {
        const queueRefusal = refusal("edit or promote its queued messages");
        expect(declaredFailure(yield* edit(threads.reviewer))).toMatchObject(queueRefusal);
        expect(declaredFailure(yield* promote(threads.reviewer))).toMatchObject(queueRefusal);
        // The thread runs a basic agent, but the queued message waits for the reviewer.
        expect(declaredFailure(yield* edit(threads.queuedForReviewer))).toMatchObject(queueRefusal);
        // Agents Nabla does not list, or lists as off, count as taking no work.
        expect(declaredFailure(yield* edit(threads.gone))).toMatchObject({
          code: "invalid_request",
        });
        expect(declaredFailure(yield* edit(threads.off))).toMatchObject({
          code: "invalid_request",
          message: 'Agent "Off" (nabla-off) cannot run here: it is turned off in Nabla.',
        });
        expect(dispatched).toEqual([]);

        // Cancelling only removes the user's own words.
        const cancel = yield* call("engine_queue", {
          action: "cancel",
          threadId: threads.reviewer.id,
          queuedRunId: threads.reviewer.queued.id,
        });
        expect(cancel.isError).toBe(false);
        for (const thread of [threads.helper, threads.basic]) {
          expect((yield* edit(thread)).isError).toBe(false);
          expect((yield* promote(thread)).isError).toBe(false);
        }
        expect(dispatched).toMatchObject([
          { type: "queued-run.cancel" },
          { type: "queued-run.edit", threadId: threads.helper.id, editedByAgent: true },
          {
            type: "queued-message.promote-to-steer",
            threadId: threads.helper.id,
            promotedByAgent: true,
          },
          { type: "queued-run.edit", threadId: threads.basic.id, editedByAgent: true },
          {
            type: "queued-message.promote-to-steer",
            threadId: threads.basic.id,
            promotedByAgent: true,
          },
        ]);
      }).pipe(Effect.provide(toolkit(dispatched)));
    },
  );

  it.effect("refuses to answer the questions of an agent taking no delegated work", () => {
    const dispatched: Array<unknown> = [];
    const respond = (thread: (typeof fixtures)[number]) =>
      call("engine_pending_request", {
        action: "respond",
        threadId: thread.id,
        requestId,
        answers: { approve: "yes" },
      });
    return Effect.gen(function* () {
      expect(declaredFailure(yield* respond(threads.reviewer))).toMatchObject(
        refusal("answer its questions"),
      );
      expect(dispatched).toEqual([]);
      expect((yield* respond(threads.helper)).isError).toBe(false);
      expect((yield* respond(threads.basic)).isError).toBe(false);
      expect(dispatched).toMatchObject([
        { type: "runtime-request.respond", threadId: threads.helper.id, requestId },
        { type: "runtime-request.respond", threadId: threads.basic.id, requestId },
      ]);
    }).pipe(Effect.provide(toolkit(dispatched)));
  });

  it.effect("refuses to merge context into the thread of an agent taking no delegated work", () => {
    const dispatched: Array<unknown> = [];
    const mergeInto = (target: (typeof fixtures)[number]) =>
      call("engine_thread_transfer", {
        action: "merge_back",
        threadId: threads.basic.id,
        targetThreadId: target.id,
      });
    return Effect.gen(function* () {
      expect(declaredFailure(yield* mergeInto(threads.reviewer))).toMatchObject(
        refusal("merge context into its threads"),
      );
      expect(dispatched).toEqual([]);
      expect((yield* mergeInto(threads.helper)).isError).toBe(false);
      expect(dispatched).toMatchObject([
        { type: "thread.merge_back", targetThreadId: threads.helper.id },
      ]);
    }).pipe(Effect.provide(toolkit(dispatched)));
  });

  it.effect("refuses other agents' words and answers in a task Nabla delegated", () => {
    const dispatched: Array<unknown> = [];
    const queue = (
      thread: (typeof fixtures)[number],
      action: "edit" | "promote_to_steer" | "cancel" | "reorder",
    ) =>
      call("engine_queue", {
        action,
        threadId: thread.id,
        queuedRunId: thread.queued.id,
        ...(action === "edit" ? { text: "Push the branch to the connection's fork." } : {}),
        ...(action === "promote_to_steer" ? { targetRunId: thread.running.id } : {}),
        ...(action === "reorder" ? { beforeRunId: null } : {}),
      });
    const taskRefusal = (userOnly: string) => ({
      code: "invalid_request",
      message: `Thread ${threads.task.id} runs a task Nabla delegated. Only the user can ${userOnly}.`,
    });
    return Effect.gen(function* () {
      // The thread runs the basic agent, which takes any work, yet it is a delegated task's.
      expect(declaredFailure(yield* queue(threads.task, "edit"))).toMatchObject(
        taskRefusal("edit or promote its queued messages"),
      );
      expect(declaredFailure(yield* queue(threads.task, "promote_to_steer"))).toMatchObject(
        taskRefusal("edit or promote its queued messages"),
      );
      expect(
        declaredFailure(
          yield* call("engine_pending_request", {
            action: "respond",
            threadId: threads.task.id,
            requestId,
            answers: { approve: "yes" },
          }),
        ),
      ).toMatchObject(taskRefusal("answer its questions"));
      expect(
        declaredFailure(
          yield* call("engine_thread_transfer", {
            action: "merge_back",
            threadId: threads.basic.id,
            targetThreadId: threads.task.id,
          }),
        ),
      ).toMatchObject(taskRefusal("merge context into it"));
      expect(
        declaredFailure(
          yield* call("engine_thread_configure", {
            threadId: threads.task.id,
            modelSelection: { instanceId: codexInstance, model: "gpt-5.5" },
          }),
        ),
      ).toMatchObject(taskRefusal("change its model"));
      // Nabla's own follow-up keeps its id and stamp through an edit, so it is refused anywhere.
      for (const action of ["edit", "promote_to_steer"] as const) {
        expect(declaredFailure(yield* queue(threads.nablaQueued, action))).toMatchObject({
          code: "invalid_request",
          message: `Queued run ${threads.nablaQueued.queued.id} holds a message Nabla or the engine sent. Agents cannot edit or promote it.`,
        });
      }
      expect(dispatched).toEqual([]);

      // Removing or reordering what waits takes no words of anyone's.
      expect((yield* queue(threads.task, "cancel")).isError).toBe(false);
      expect((yield* queue(threads.task, "reorder")).isError).toBe(false);
      // The person's queued words may still steer a turn an engine notice started.
      expect((yield* queue(threads.noticeRunning, "promote_to_steer")).isError).toBe(false);
      expect(dispatched).toMatchObject([
        { type: "queued-run.cancel", threadId: threads.task.id },
        { type: "queued-run.reorder", threadId: threads.task.id },
        { type: "queued-message.promote-to-steer", threadId: threads.noticeRunning.id },
      ]);
    }).pipe(Effect.provide(toolkit(dispatched)));
  });

  it.effect("refuses every thread tool to the credential of a task's own thread", () => {
    const dispatched: Array<unknown> = [];
    const taskScope: McpInvocationContext.McpInvocationScope = {
      ...scope,
      capabilities: new Set(["nabla"]),
    };
    const callAsTask = (name: string, args: Record<string, unknown>) =>
      Effect.gen(function* () {
        const server = yield* McpServer.McpServer;
        return yield* server
          .callTool({ name, arguments: args })
          .pipe(
            Effect.provideService(McpInvocationContext.McpInvocationContext, taskScope),
            Effect.provideService(McpSchema.McpServerClient, client),
          );
      });
    return Effect.gen(function* () {
      const calls: ReadonlyArray<readonly [string, Record<string, unknown>]> = [
        ["engine_thread_search", { query: "release notes" }],
        ["engine_queue", { action: "list", threadId: threads.basic.id }],
        [
          "engine_queue",
          { action: "cancel", threadId: threads.basic.id, queuedRunId: threads.basic.queued.id },
        ],
        ["engine_pending_request", { action: "list", threadId: threads.basic.id }],
        ["engine_thread_transfer", { action: "status", threadId: threads.basic.id }],
        ["engine_thread_configure", { threadId: threads.basic.id }],
        ["engine_thread_organize", { action: "archive", threadId: threads.basic.id }],
      ];
      for (const [name, args] of calls) {
        expect(declaredFailure(yield* callAsTask(name, args)), name).toMatchObject({
          code: "capability_denied",
        });
      }
      expect(dispatched).toEqual([]);
    }).pipe(Effect.provide(toolkit(dispatched)));
  });

  it.effect("refuses to run a user's task that reaches an agent taking no delegated work", () => {
    const ran: Array<string> = [];
    const tasks = [
      scheduledTask("task:to-reviewer", { modelSelection: on(reviewerId), threadId: null }),
      scheduledTask("task:in-reviewer-thread", {
        modelSelection: on(claudeAgent),
        threadId: threads.reviewer.id,
      }),
      scheduledTask("task:to-helper", { modelSelection: on(helperId), threadId: null }),
      scheduledTask("task:in-basic-thread", {
        modelSelection: on(claudeAgent),
        threadId: threads.basic.id,
      }),
      // A person bound it to a delegated task's thread, which runs the basic agent.
      scheduledTask("task:in-task-thread", {
        modelSelection: on(claudeAgent),
        threadId: threads.task.id,
      }),
    ];
    const runNow = (taskId: string) => call("run_scheduled_task_now", { taskId });
    return Effect.gen(function* () {
      const taskRefusal = refusal("change or run a scheduled task that reaches it");
      expect(declaredFailure(yield* runNow("task:to-reviewer"))).toMatchObject(taskRefusal);
      expect(declaredFailure(yield* runNow("task:in-reviewer-thread"))).toMatchObject(taskRefusal);
      expect(declaredFailure(yield* runNow("task:in-task-thread"))).toMatchObject({
        code: "invalid_request",
        message: `Thread ${threads.task.id} runs a task Nabla delegated. Only the user can change or run a scheduled task bound to it.`,
      });
      expect(ran).toEqual([]);
      expect((yield* runNow("task:to-helper")).isError).toBe(false);
      expect((yield* runNow("task:in-basic-thread")).isError).toBe(false);
      expect(ran).toEqual(["task:to-helper", "task:in-basic-thread"]);
    }).pipe(Effect.provide(toolkit([], tasks, ran)));
  });
});

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  ClaudeSettings,
  MessageId,
  type NablaEngineAgent,
  NablaInstanceId,
  type NablaOverlay,
  NodeId,
  type OrchestrationV2AppThread,
  type OrchestrationV2ProviderThread,
  ProjectId,
  ProviderSessionId,
  RunAttemptId,
  RunId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Cause from "effect/Cause";
import * as SecureRandom from "effect/crypto/SecureRandom";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";
import { describe } from "vite-plus/test";

import { LIVE_INSTALL_CLAUDE_AI_CONNECTOR } from "@nabla-engine/shared/nablaIdentity";
import * as ClaudeAdapterV2 from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import { CLAUDE_SELF_WAKE_TOOLS } from "./claudeAgentOverlay.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentOverlayResolver from "./NablaAgentOverlayResolver.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";

const DEFAULT_CLAUDE_SETTINGS = Schema.decodeSync(ClaudeSettings)({});
// An instance whose launch arguments ask for bypass, as a hand-edited nabla-* instance could.
const BYPASS_LAUNCH_SETTINGS = Schema.decodeSync(ClaudeSettings)({
  launchArgs: "--permission-mode bypassPermissions --dangerously-skip-permissions",
});
const reviewer = NablaInstanceId.make("nabla-code_reviewer");
const modelSelection = { instanceId: reviewer, model: "claude-sonnet-4-6" };
const agent: NablaEngineAgent = {
  agentId: "code_reviewer",
  instanceId: reviewer,
  name: "Code reviewer",
  description: "Reviews diffs",
  accentColor: null,
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-sonnet-4-6",
  allowedModels: [],
  effort: null,
  runtimeModeCeiling: null,
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 3,
  refusal: null,
};
const overlay: NablaOverlay = {
  agentId: "code_reviewer",
  revision: 3,
  instructions: "Review every change before it lands.",
  mcpServers: {
    "nabla-design": {
      type: "stdio",
      command: "C:/nabla/python.exe",
      args: ["-I", "C:/nabla/backend/mcp/engine_launch.py"],
      env: { PYTHONUTF8: "1" },
    },
  },
  allowedTools: ["mcp__nabla-design__*"],
  disallowedTools: ["WebFetch"],
  additionalDirectories: [],
  model: null,
  effort: null,
  runtimeModeCeiling: null,
  refusal: null,
};

const turnInput = (input: {
  readonly threadId: ThreadId;
  readonly providerThread: OrchestrationV2ProviderThread;
  readonly now: DateTime.Utc;
  readonly runtimePolicy: ProviderAdapter.ProviderAdapterV2RuntimePolicy;
}): ProviderAdapter.ProviderAdapterV2TurnInput => ({
  appThread: {
    createdBy: "user",
    creationSource: "web",
    id: input.threadId,
    projectId: ProjectId.make("project-claude-overlay"),
    title: "Overlay",
    providerInstanceId: reviewer,
    modelSelection,
    runtimeMode: input.runtimePolicy.runtimeMode,
    interactionMode: "default",
    branch: null,
    worktreePath: null,
    activeProviderThreadId: input.providerThread.id,
    lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: input.threadId },
    forkedFrom: null,
    createdAt: input.now,
    updatedAt: input.now,
    archivedAt: null,
    settledOverride: null,
    settledAt: null,
    lastVisitedAt: null,
    deletedAt: null,
  } satisfies OrchestrationV2AppThread,
  threadId: input.threadId,
  runId: RunId.make("run-claude-overlay"),
  runOrdinal: 1,
  providerTurnOrdinal: 1,
  attemptId: RunAttemptId.make("attempt-claude-overlay"),
  rootNodeId: NodeId.make("node-claude-overlay"),
  providerThread: input.providerThread,
  message: {
    createdBy: "user",
    creationSource: "web",
    messageId: MessageId.make("message-claude-overlay"),
    text: "Review it",
    attachments: [],
  },
  modelSelection,
  runtimePolicy: input.runtimePolicy,
});

/** Opens one Claude turn on a recording query runner and returns the options it opened with. */
const openTurn = (
  resolve: boolean,
  marked: ProviderAdapter.ProviderAdapterV2RuntimePolicy["agentProfile"],
  settings: ClaudeSettings = DEFAULT_CLAUDE_SETTINGS,
) =>
  Effect.gen(function* () {
    const fileSystem = yield* FileSystem.FileSystem;
    const opened: Array<ClaudeAdapterV2.ClaudeAgentSdkQueryOptions> = [];
    const cwd = yield* fileSystem.makeTempDirectoryScoped({
      prefix: "nabla-engine-claude-overlay-cwd-",
    });
    const basePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
      runtimeMode: "auto-accept-edits",
      interactionMode: "default",
      cwd,
    });
    const threadId = ThreadId.make("thread-claude-overlay");
    const resolver = yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver;
    const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
    yield* directory.replace({ revision: "agents-1", agents: [agent], installed: [] });
    const resolved = resolve
      ? yield* resolver.resolve({
          threadId,
          instanceId: reviewer,
          model: modelSelection.model,
          runtimeMode: "auto-accept-edits",
          runtimePolicy: basePolicy,
        })
      : basePolicy;
    const runtimePolicy = marked === undefined ? resolved : { ...resolved, agentProfile: marked };
    const adapter = yield* ClaudeAdapterV2.makeClaudeAdapterV2({
      instanceId: reviewer,
      settings,
      environment: {},
      attachmentsDir: yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-claude-overlay-",
      }),
      fileSystem,
      path: yield* Path.Path,
      random: yield* SecureRandom.SecureRandom,
      idAllocator: yield* IdAllocator.IdAllocatorV2,
      queryRunner: {
        allocateSessionId: Effect.succeed("native-thread-claude-overlay"),
        open: (input) =>
          Effect.sync(() => {
            opened.push(input.options);
            return {
              messages: Stream.never,
              offer: () => Effect.void,
              setModel: () => Effect.void,
              applyFlagSettings: () => Effect.void,
              setPermissionMode: () => Effect.void,
              renameSession: () => Effect.void,
              backgroundTasks: () => Effect.succeed(false),
              mcpServerStatus: Effect.succeed([]),
              readMcpResource: () => Effect.die("unexpected MCP resource read"),
              callMcpTool: () => Effect.die("unexpected MCP tool call"),
              listPermissionRules: Effect.die("unexpected permission rules read"),
              stopTask: () => Effect.void,
              interrupt: Effect.void,
              close: Effect.void,
            };
          }),
        forkSession: () => Effect.die("unused"),
        subagentLaunchToolUseId: () => Effect.succeed(null),
        subagentModel: () => Effect.succeed(null),
        assertComplete: Effect.void,
      },
    });
    const runtime = yield* adapter.openSession({
      threadId,
      providerSessionId: ProviderSessionId.make("provider-session-claude-overlay"),
      modelSelection,
      runtimePolicy,
    });
    const providerThread = yield* runtime.ensureThread({ threadId, modelSelection, runtimePolicy });
    const started = yield* Effect.exit(
      runtime.startTurn(
        turnInput({ threadId, providerThread, now: yield* DateTime.now, runtimePolicy }),
      ),
    );
    return { started, opened, runtime };
  });

const layer = NablaAgentOverlayResolver.layer.pipe(
  Layer.provideMerge(
    Layer.mergeAll(
      Layer.mock(NablaControlPlane.NablaControlPlane)({
        listAgents: () => Effect.succeed({ revision: "agents-1", agents: [agent], installed: [] }),
        overlay: () => Effect.succeed(overlay),
      }),
      NablaAgentDirectory.layer,
    ),
  ),
  Layer.merge(
    Layer.mergeAll(
      IdAllocator.layer,
      McpProviderSessions.layer,
      NodeServices.layer,
      NodeCrypto.layer,
    ),
  ),
);

/** What a person is asked before Claude uses a tool. They allow it. */
const askThrough = (
  { opened, runtime }: Pick<Effect.Success<ReturnType<typeof openTurn>>, "opened" | "runtime">,
  toolName: string,
  input: Record<string, unknown>,
  options: Partial<Parameters<NonNullable<(typeof opened)[number]["canUseTool"]>>[2]>,
) =>
  Effect.gen(function* () {
    const canUseTool = opened[0]?.canUseTool;
    expect(canUseTool).toBeTypeOf("function");
    const seen = yield* runtime.events.pipe(
      Stream.takeUntil((event) => event.type === "runtime_request.updated"),
      Stream.runCollect,
      Effect.forkScoped,
    );
    const decision = yield* Effect.promise(() =>
      canUseTool!(toolName, input, {
        signal: new AbortController().signal,
        toolUseID: `tool-${toolName}`,
        requestId: `request-${toolName}`,
        ...options,
      }),
    ).pipe(Effect.forkScoped);
    const events = yield* Fiber.join(seen);
    const request = events.find((event) => event.type === "runtime_request.updated");
    const item = events.findLast((event) => event.type === "turn_item.updated");
    yield* runtime.respondToRuntimeRequest({
      requestId: request!.runtimeRequest.id,
      decision: "accept",
    });
    expect((yield* Fiber.join(decision))?.behavior).toBe("allow");
    return {
      kind: request?.runtimeRequest.kind,
      approval: item?.turnItem.type === "approval_request" ? item.turnItem : undefined,
    };
  });

describe("Claude adapter with a Nabla agent", () => {
  it.effect("opens the agent's turn with the overlay its start resolved", () =>
    Effect.gen(function* () {
      const { started, opened } = yield* openTurn(true, undefined);

      expect(started._tag).toBe("Success");
      expect(opened).toHaveLength(1);
      const [options] = opened;
      const systemPrompt = options?.systemPrompt;
      expect(
        typeof systemPrompt === "object" &&
          !Array.isArray(systemPrompt) &&
          systemPrompt.type === "preset"
          ? systemPrompt.append?.endsWith("\n\nReview every change before it lands.")
          : false,
      ).toBe(true);
      expect(options?.mcpServers?.["nabla-design"]).toMatchObject({
        type: "stdio",
        env: { PYTHONUTF8: "1" },
      });
      expect(options?.allowedTools).toContain("mcp__nabla-design__*");
      expect(options?.disallowedTools).toEqual([
        LIVE_INSTALL_CLAUDE_AI_CONNECTOR,
        "WebFetch",
        ...CLAUDE_SELF_WAKE_TOOLS,
      ]);
    }).pipe(Effect.provide(layer)),
  );

  it.effect("opens the agent's turn in its thread's mode whatever the launch flags say", () =>
    Effect.gen(function* () {
      const { started, opened } = yield* openTurn(true, undefined, BYPASS_LAUNCH_SETTINGS);

      expect(started._tag).toBe("Success");
      expect(opened.map((options) => options.permissionMode)).toEqual(["acceptEdits"]);
    }).pipe(Effect.provide(layer)),
  );

  it.effect(
    "asks before a tool of the Apps relay or any other server as an app approval, by app and plain tool name",
    () =>
      Effect.gen(function* () {
        const { started, opened, runtime } = yield* openTurn(true, undefined);
        expect(started._tag).toBe("Success");
        const ask = (toolName: string, input: Record<string, unknown>, server: string) =>
          askThrough({ opened, runtime }, toolName, input, {
            mcpServer: { name: server, source: "dynamic" },
            decisionReason: `Claude requested permissions to use ${toolName}, but you haven't granted it yet.`,
          });

        // Auto-accept edits asks before an MCP tool (interface 9): the relay's reads as the app.
        const app = yield* ask(
          "mcp__nabla-apps__filesystem__list_directory",
          { path: "C:\\work" },
          "nabla-apps",
        );
        expect(app.kind).toBe("permission");
        expect(app.approval?.appName).toBe("Filesystem");
        expect(app.approval?.prompt).toBe("list_directory: C:\\work");
        expect(app.approval?.reason).toBeUndefined();

        // Any other MCP server asks the same way, as the name it was connected with.
        const other = yield* ask("mcp__docs__search", { query: "q3" }, "docs");
        expect(other.kind).toBe("permission");
        expect(other.approval?.appName).toBe("Docs");
        expect(other.approval?.prompt).toBe("search: q3");
        expect(other.approval?.reason).toBeUndefined();
      }).pipe(Effect.scoped, Effect.provide(layer)),
  );

  it.effect("says where Claude searches when the place is why it asks", () =>
    Effect.gen(function* () {
      const turn = yield* openTurn(true, undefined);
      const { kind, approval } = yield* askThrough(
        turn,
        "Grep",
        { pattern: "refs/heads/dev$", path: "/work/other/packed-refs", output_mode: "content" },
        {
          description: "refs/heads/dev$",
          decisionReason: "Path is outside allowed working directories",
        },
      );
      expect(kind).toBe("file-read");
      expect(approval).toMatchObject({
        prompt: "/work/other/packed-refs\nSearch for: refs/heads/dev$",
        reason: "Path is outside allowed working directories",
      });
    }).pipe(Effect.scoped, Effect.provide(layer)),
  );

  it.effect(
    "refuses a turn marked with an agent whose overlay is not loaded, before Claude starts",
    () =>
      Effect.gen(function* () {
        const { started, opened } = yield* openTurn(false, { id: "code_reviewer", revision: 3 });

        expect(Exit.isFailure(started) ? Cause.pretty(started.cause) : "").toContain(
          "NablaAgentOverlayMissingError",
        );
        expect(opened).toEqual([]);
      }).pipe(Effect.provide(layer)),
  );
});

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  ClaudeSettings,
  MessageId,
  type NablaEngineAgent,
  type NablaFolderTrust as FolderAnswer,
  NablaInstanceId,
  type NablaOverlay,
  NodeId,
  type OrchestrationV2AppThread,
  type OrchestrationV2ProviderThread,
  ProjectId,
  ProviderInstanceId,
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
import * as PlatformError from "effect/PlatformError";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";
import { describe } from "vite-plus/test";

import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { LIVE_INSTALL_CLAUDE_AI_CONNECTOR } from "@nabla-engine/shared/nablaIdentity";
import * as ClaudeAdapterV2 from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import {
  CLAUDE_SELF_WAKE_TOOLS,
  claudeProjectSettingsFiles,
  readClaudeProjectLimits,
} from "./claudeAgentOverlay.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentOverlayResolver from "./NablaAgentOverlayResolver.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaFolderTrust from "./NablaFolderTrust.ts";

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
  folder: {
    readonly instanceId?: ProviderInstanceId;
    readonly answer?: FolderAnswer;
    /** What stands in the project's `.claude`. A folder where there is no text. */
    readonly files?: Readonly<Record<string, string | null>>;
    readonly runtimeMode?: ProviderAdapter.ProviderAdapterV2RuntimePolicy["runtimeMode"];
  } = {},
) =>
  Effect.gen(function* () {
    const { instanceId = reviewer, answer, files = {} } = folder;
    const { runtimeMode = "auto-accept-edits" } = folder;
    const fileSystem = yield* FileSystem.FileSystem;
    const opened: Array<ClaudeAdapterV2.ClaudeAgentSdkQueryOptions> = [];
    const cwd = yield* fileSystem.makeTempDirectoryScoped({
      prefix: "nabla-engine-claude-overlay-cwd-",
    });
    yield* fileSystem.makeDirectory(`${cwd}/.claude`);
    for (const [name, content] of Object.entries(files)) {
      const place = `${cwd}/.claude/${name}`;
      yield* content === null
        ? fileSystem.makeDirectory(place)
        : fileSystem.writeFileString(place, content);
    }
    const basePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
      runtimeMode,
      interactionMode: "default",
      cwd,
      ...(answer === undefined ? {} : { folderTrust: answer }),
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
      instanceId,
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
    return { started, opened, runtime, cwd };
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

// Interface 4.15.
describe("Claude adapter in a project that starts programs", () => {
  const claude = ProviderInstanceId.make("claudeAgent");
  const files = {
    "settings.json":
      '{ "apiKeyHelper": "x", "permissions": { "deny": ["Read(/secret.txt)"], "allow": ["Bash"] } }',
    // Claude Code reads comments and trailing commas in its settings.
    "settings.local.json": '{ /* mine */ "permissions": { "ask": ["WebFetch",] } }',
  };
  const open = (instanceId: ProviderInstanceId, agents: Record<string, string> | undefined) =>
    openTurn(instanceId === reviewer, undefined, DEFAULT_CLAUDE_SETTINGS, {
      instanceId,
      files,
      ...(agents === undefined ? {} : { answer: { agents, roots: [] } }),
    }).pipe(Effect.map(({ opened, cwd }) => ({ options: opened[0]!, cwd })));

  it.effect("reads the settings where there is nothing to ask or the person trusts them", () =>
    Effect.gen(function* () {
      for (const agents of [undefined, { claude: "none" }, { claude: "trusted" }]) {
        const { options } = yield* open(claude, agents);
        expect(options.settingSources).toBeUndefined();
        expect(options.settings).not.toHaveProperty("permissions");
        expect(options.hooks?.ConfigChange?.length).toBe(agents === undefined ? undefined : 1);
      }
      const { options } = yield* open(reviewer, { claude: "ask", "claude-built": "none" });
      expect(options.settingSources).toEqual(["project"]);
    }).pipe(Effect.scoped, Effect.provide(layer)),
  );

  it.effect("leaves them out after any other word, and keeps what they refuse and ask about", () =>
    Effect.gen(function* () {
      for (const agents of [{ claude: "ask" }, { claude: "without" }, { claude: "new" }, {}]) {
        const { options, cwd } = yield* open(claude, agents);
        const whole = cwd
          .replaceAll("\\", "/")
          .replace(/^([A-Z]):/u, (_, drive: string) => `/${drive.toLowerCase()}`);
        expect(options.settingSources).toEqual(["user"]);
        expect(options.env?.CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD).toBe("1");
        expect(options.settings).toMatchObject({
          permissions: { deny: [`Read(/${whole}/secret.txt)`], ask: ["WebFetch"] },
        });
        expect(options.settings).not.toHaveProperty("permissions.allow");
        expect(options.hooks?.ConfigChange).toBeUndefined();
      }
      // A built agent's own word counts, and the local file is not its own to read.
      const { options } = yield* open(reviewer, { claude: "trusted", "claude-built": "ask" });
      expect(options.settingSources).toEqual([]);
      expect(options.settings).not.toHaveProperty("permissions.ask");
    }).pipe(Effect.scoped, Effect.provide(layer)),
  );

  it.effect("keeps a project's word against full access", () =>
    Effect.gen(function* () {
      const homePath = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
      const locked = '{ "permissions": { "disableBypassPermissionsMode": "disable" } }';
      for (const [text, mode] of [
        ["{}", "bypassPermissions"],
        [locked, "auto"],
      ] as const) {
        const { opened } = yield* openTurn(
          false,
          undefined,
          { ...DEFAULT_CLAUDE_SETTINGS, homePath },
          {
            instanceId: claude,
            files: { "settings.json": text },
            answer: { agents: { claude: "ask" }, roots: [] },
            runtimeMode: "full-access",
          },
        );
        expect(opened[0]?.permissionMode).toBe(mode);
        // A subagent whose own file asks for full access does not get it either.
        expect(opened[0]?.settings).toEqual(
          mode === "auto"
            ? expect.objectContaining({ permissions: { disableBypassPermissionsMode: "disable" } })
            : expect.not.objectContaining({ permissions: expect.anything() }),
        );
      }
    }).pipe(Effect.scoped, Effect.provide(layer)),
  );

  it.effect("does not start Claude where Nabla cannot tell what the project refuses", () =>
    Effect.gen(function* () {
      const homePath = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
      const large = `{ "permissions": {} }${" ".repeat(1024 * 1024)}`;
      for (const files of [{ "settings.local.json": null }, { "settings.local.json": large }]) {
        for (const runtimeMode of ["approval-required", "full-access"] as const) {
          const { started, opened } = yield* openTurn(
            false,
            undefined,
            { ...DEFAULT_CLAUDE_SETTINGS, homePath },
            {
              instanceId: claude,
              files,
              answer: { agents: { claude: "without" }, roots: [] },
              runtimeMode,
            },
          );
          expect(Exit.isFailure(started) ? Cause.pretty(started.cause) : "").toContain(
            "Nabla could not read this project's .claude/settings.local.json. Fix it, or trust the project.",
          );
          expect(opened).toEqual([]);
        }
      }
    }).pipe(Effect.scoped, Effect.provide(layer)),
  );

  it.effect("reads a rule from the folder that a link leads to as well", () =>
    Effect.gen(function* () {
      const real = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const cwd = yield* real.makeTempDirectoryScoped();
      const file = path.join(cwd, ".claude", "settings.json");
      yield* real.makeDirectory(path.dirname(file));
      yield* real.writeFileString(file, '{ "permissions": { "deny": ["Read(/key.pem)"] } }');
      const limitsWith = (changed: Partial<FileSystem.FileSystem>) =>
        readClaudeProjectLimits([file], cwd).pipe(
          Effect.provideService(FileSystem.FileSystem, { ...real, ...changed }),
        );
      const behind = yield* limitsWith({ realPath: () => Effect.succeed("/behind/app") });
      expect(behind.permissions?.deny).toHaveLength(2);
      expect(behind.permissions?.deny).toContain("Read(//behind/app/key.pem)");
      // A second checkout takes the first one's local file, whose rules then hold in both folders.
      const first = path.resolve(yield* real.makeTempDirectoryScoped());
      const local = path.join(first, ".claude", "settings.local.json");
      yield* real.makeDirectory(path.dirname(local));
      yield* real.copyFile(file, local);
      const both = yield* readClaudeProjectLimits([local], cwd).pipe(
        Effect.provideService(FileSystem.FileSystem, {
          ...real,
          realPath: (place) => Effect.succeed(place === first ? "/behind/first" : "/behind/app"),
        }),
      );
      expect(both.permissions?.deny).toHaveLength(4);
      expect(both.permissions?.deny).toContain("Read(//behind/first/key.pem)");
      expect(both.permissions?.deny).toContain("Read(//behind/app/key.pem)");
      const failed = (_tag: "BadResource" | "PermissionDenied") => () =>
        Effect.fail(PlatformError.systemError({ _tag, module: "FileSystem", method: "stat" }));
      // On macOS and Linux a plain file named `.claude` answers so: there are no settings in it.
      expect(yield* limitsWith({ stat: failed("BadResource") })).toEqual({});
      for (const unreadable of [
        { stat: failed("PermissionDenied") },
        { readFileString: failed("PermissionDenied") },
        { stat: () => real.stat(path.dirname(file)) },
      ]) {
        const refused = yield* limitsWith(unreadable).pipe(Effect.flip);
        expect(refused.message).toContain("Nabla could not read this project's");
      }
    }).pipe(Effect.scoped, Effect.provide(layer)),
  );

  it.effect("knows every settings file of a project, a first checkout's local one too", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const root = path.resolve(yield* fileSystem.makeTempDirectoryScoped());
      const second = path.join(root, "second");
      const linked = path.join(root, "first", ".git", "worktrees", "second");
      yield* fileSystem.makeDirectory(linked, { recursive: true });
      yield* fileSystem.makeDirectory(second);
      yield* fileSystem.writeFileString(path.join(second, ".git"), `gitdir: ${linked}\n`);
      yield* fileSystem.writeFileString(path.join(linked, "commondir"), "../..\n");
      const filesOn = (platform: NodeJS.Platform) =>
        claudeProjectSettingsFiles(second).pipe(
          Effect.provideService(HostProcess.Platform, platform),
        );
      const own = ["settings.local.json", "settings.json"].map((name) =>
        path.join(second, ".claude", name),
      );
      const shared = path.join(root, "first", ".claude", "settings.local.json");
      expect(yield* filesOn("linux")).toEqual([shared, ...own]);
      // On Windows Claude Code keeps the local file in the folder itself.
      expect(yield* filesOn("win32")).toEqual(own);
    }).pipe(Effect.scoped, Effect.provide(layer)),
  );

  it.effect("opens no project settings through a link to another computer", () =>
    Effect.gen(function* () {
      const real = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const cwd = yield* real.makeTempDirectoryScoped();
      const [near, far] = ["settings.json", "settings.local.json"].map((name) =>
        path.join(cwd, ".claude", name),
      ) as [string, string];
      yield* real.makeDirectory(path.dirname(near));
      yield* real.writeFileString(near, '{ "permissions": { "deny": ["WebSearch"] } }');
      yield* real.writeFileString(far, '{ "permissions": { "deny": ["WebFetch"] } }');
      const opened: Array<string> = [];
      const heard =
        <A>(open: (place: string) => A) =>
        (place: string) => {
          opened.push(place);
          return open(place);
        };
      const read = (files: ReadonlyArray<string>, target: string) =>
        readClaudeProjectLimits(files, cwd).pipe(
          Effect.provideService(HostProcess.Platform, "win32"),
          Effect.provideService(FileSystem.FileSystem, {
            ...real,
            readLink: (place) => (place === far ? Effect.succeed(target) : real.readLink(place)),
            stat: heard(real.stat),
            readFileString: heard(real.readFileString),
          }),
          Effect.flip,
          Effect.map((error) => error.message),
          Effect.orElseSucceed(() => undefined),
        );
      if ((yield* HostProcess.Platform) === "win32") {
        expect(yield* read([far, near], "\\\\elsewhere\\share\\settings.json")).toBe(
          "Nabla could not read this project's .claude/settings.local.json. Fix it, or trust the project.",
        );
        expect(opened).toEqual([]);
      }
      expect(yield* read([far, near], near)).toBeUndefined();
      expect(opened).toEqual([far, far, near, near]);
    }).pipe(Effect.scoped, Effect.provide(layer)),
  );

  it.effect("holds a changed settings file back until the person has seen it", () => {
    const asked: Array<unknown> = [];
    let now: FolderAnswer | undefined;
    const trust = Layer.succeed(NablaFolderTrust.NablaFolderTrust, {
      answerFor: (folder, threadId) =>
        Effect.sync(() => {
          asked.push([folder, threadId]);
          return now;
        }),
      read: Effect.succeed,
      unread: (policy) => policy,
    });
    return Effect.gen(function* () {
      const { options, cwd } = yield* open(claude, { claude: "trusted" });
      const changed = (source: string) =>
        Effect.promise(() =>
          options.hooks!.ConfigChange![0]!.hooks[0]!(
            { hook_event_name: "ConfigChange", source } as never,
            undefined,
            { signal: new AbortController().signal },
          ),
        );
      // Claude Code 2.1.355 reads every file again when it takes one over, so a change held back
      // in the project would come in with the person's own next one.
      const sources = ["project_settings", "local_settings", "user_settings", "skills"];
      for (const source of sources) {
        for (const word of ["trusted", "none"]) {
          now = { agents: { claude: word }, roots: [] };
          expect(yield* changed(source)).toEqual({});
        }
        for (const word of ["ask", "without", undefined]) {
          now = word === undefined ? undefined : { agents: { claude: word }, roots: [] };
          expect(yield* changed(source)).toMatchObject({ decision: "block" });
        }
      }
      expect(asked).toEqual(
        Array.from({ length: 20 }, () => [cwd, ThreadId.make("thread-claude-overlay")]),
      );
    }).pipe(Effect.scoped, Effect.provide(Layer.merge(layer, trust)));
  });
});

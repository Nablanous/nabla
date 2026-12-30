import { expect, it } from "@effect/vitest";
import {
  EnvironmentId,
  type NablaOverlay,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { NABLA_CAPABILITY_INSTRUCTIONS } from "@nabla-engine/provider-core/server/orchestrationInstructions";
import * as NodeServices from "@effect/platform-node/NodeServices";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import { describe } from "vite-plus/test";

import * as CodexAdapterV2 from "../orchestration-v2/Adapters/CodexAdapterV2.ts";
import {
  buildCodexAdditionalContext,
  CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES,
} from "../provider/CodexDeveloperInstructions.ts";
import {
  codexAgentAdditionalContext,
  codexAgentIsolationConfig,
  codexAgentMcpServers,
  codexFolderSetup,
  codexProjectDocsContext,
  makeCodexAgentThreadLoads,
  readCodexProjectDocs,
  splitUtf8,
} from "./codexAgentOverlay.ts";

const threadId = ThreadId.make("thread-nabla-golden");
const runtimePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
  runtimeMode: "auto-accept-edits",
  interactionMode: "default",
  cwd: "/workspace",
});
const modelSelection = {
  instanceId: ProviderInstanceId.make("codex"),
  model: "gpt-5.4",
  options: [{ id: "reasoningEffort", value: "high" }],
};
const mcpSession = {
  environmentId: EnvironmentId.make("environment-nabla-golden"),
  threadId,
  providerSessionId: "provider-session-nabla-golden",
  providerInstanceId: ProviderInstanceId.make("codex"),
  endpoint: "http://127.0.0.1:43123/mcp",
  authorizationHeader: "Bearer fixture",
  browserToolsAvailable: true,
};

const turnStartInput = {
  nativeThreadId: "native-nabla-golden",
  codexInput: [{ type: "text" as const, text: "Review it" }],
  runtimePolicy,
  modelSelection,
  hasEngineMcp: true,
  browserToolsAvailable: true,
  deviceToolsAvailable: false,
  appContext: [{ key: "mcp_app_item-1", text: "Two todos are open." }],
};
const threadInput = { threadId, mcpSession, modelSelection, runtimePolicy };

const bytes = (text: string) => new TextEncoder().encode(text).byteLength;

const designServer = {
  type: "stdio" as const,
  command: "C:/nabla/python.exe",
  args: ["-I", "C:/nabla/backend/mcp/engine_launch.py", "--server", "design"],
  env: { NABLA_ROOT: "C:/nabla-data", PYTHONUTF8: "1" },
};
const overlay: NablaOverlay = {
  agentId: "builder",
  revision: 3,
  instructions: "\n## 역할\n\n변경을 꼼꼼히 검토한다.\n\n",
  mcpServers: { "nabla-design": designServer },
  allowedTools: ["mcp__nabla-design__*"],
  disallowedTools: ["WebFetch"],
  additionalDirectories: ["C:/nabla-data/designs"],
  model: "gpt-5.4",
  effort: "high",
  runtimeModeCeiling: "auto-accept-edits",
  refusal: null,
};

describe("Codex params without a Nabla agent", () => {
  // 공유 엔진의 기본 인자가 의도적으로 바뀔 때만 갱신한다. 오버레이 영향은 따로 검사한다.
  it.effect("match the shared engine baseline golden", () =>
    Effect.gen(function* () {
      const snapshot = {
        turnStart: yield* CodexAdapterV2.buildCodexTurnStartParams(turnStartInput),
        thread: CodexAdapterV2.codexThreadRuntimeParams(threadInput),
      };
      yield* Effect.promise(() =>
        expect(`${JSON.stringify(snapshot, null, 2)}\n`).toMatchFileSnapshot(
          "./__snapshots__/codexParams.basic.snap",
        ),
      );
    }),
  );

  // Independent of the golden: proves the overlay hooks add nothing to a basic instance's
  // turnStart or thread params compared with the shared engine baseline built directly.
  it.effect("add no overlay keys or mutations relative to the shared engine baseline", () =>
    Effect.gen(function* () {
      expect(codexAgentAdditionalContext(undefined)).toBeUndefined();
      expect(codexAgentIsolationConfig(undefined)).toEqual({});
      expect(codexAgentMcpServers(undefined)).toEqual({});

      const withoutField = yield* CodexAdapterV2.buildCodexTurnStartParams(turnStartInput);
      const withUndefinedOverlay = yield* CodexAdapterV2.buildCodexTurnStartParams({
        ...turnStartInput,
        agentOverlay: undefined,
      });
      expect(withUndefinedOverlay).toEqual(withoutField);

      const expectedEngineContext = buildCodexAdditionalContext(
        { model: modelSelection.model, reasoningEffort: "high" },
        {
          browser: turnStartInput.browserToolsAvailable,
          device: turnStartInput.deviceToolsAvailable,
          memory: false,
          memoryReadOnly: false,
        },
      );
      const expectedContext = {
        ...expectedEngineContext,
        "mcp_app_item-1": { kind: "untrusted", value: "Two todos are open." },
      };
      expect(withoutField.additionalContext).toEqual(expectedContext);
      expect(Object.keys(withoutField.additionalContext ?? {})).toEqual(
        Object.keys(expectedContext),
      );
      expect(
        Object.keys(withoutField.additionalContext ?? {}).filter((key) =>
          key.startsWith("nabla_agent_"),
        ),
      ).toEqual([]);
      expect(withoutField.serviceTier).toBeUndefined();

      const threadWithoutField = CodexAdapterV2.codexThreadRuntimeParams(threadInput);
      const threadWithUndefinedOverlay = CodexAdapterV2.codexThreadRuntimeParams({
        ...threadInput,
        agentOverlay: undefined,
      });
      expect(threadWithUndefinedOverlay).toEqual(threadWithoutField);
      const mcpKeys = Object.keys(threadWithoutField.config ?? {}).filter((key) =>
        key.startsWith("mcp_servers."),
      );
      expect(mcpKeys).not.toContain("mcp_servers.nabla-design");
      expect(mcpKeys).toContain("mcp_servers.nabla-engine");
      expect(mcpKeys).toContain("mcp_servers.nabla-engine-direct");
    }),
  );
});

describe("Codex params for a Nabla agent", () => {
  it.effect("add the agent's instructions after the engine's text and change nothing else", () =>
    Effect.gen(function* () {
      const basic = yield* CodexAdapterV2.buildCodexTurnStartParams(turnStartInput);
      const agent = yield* CodexAdapterV2.buildCodexTurnStartParams({
        ...turnStartInput,
        agentOverlay: overlay,
      });
      const { additionalContext: basicContext, ...basicRest } = basic;
      const { additionalContext: agentContext, serviceTier: _agentTier, ...agentRest } = agent;

      expect(agentRest).toEqual(basicRest);
      const keys = Object.keys(basicContext ?? {});
      const appKeys = keys.filter((key) => key.startsWith("mcp_app_"));
      expect(Object.keys(agentContext ?? {})).toEqual([
        ...keys.filter((key) => !key.startsWith("mcp_app_")),
        "nabla_agent_01",
        ...appKeys,
      ]);
      expect(agentContext).toEqual({
        ...basicContext,
        nabla_agent_01: { kind: "application", value: "## 역할\n\n변경을 꼼꼼히 검토한다." },
      });
    }),
  );

  // The owner's Codex config can default every thread to Fast; an agent's turns stay standard.
  it.effect("run an agent's turns on the standard service tier, a basic one's on its pick", () =>
    Effect.gen(function* () {
      const fast = {
        ...modelSelection,
        options: [...modelSelection.options, { id: "serviceTier", value: "fast" }],
      };
      const tier = (
        input: Partial<Parameters<typeof CodexAdapterV2.buildCodexTurnStartParams>[0]>,
      ) =>
        CodexAdapterV2.buildCodexTurnStartParams({ ...turnStartInput, ...input }).pipe(
          Effect.map((params) => params.serviceTier),
        );

      expect(yield* tier({})).toBeUndefined();
      expect(yield* tier({ modelSelection: fast })).toBe("fast");
      expect(yield* tier({ agentOverlay: overlay })).toBe("default");
      expect(yield* tier({ agentOverlay: overlay, modelSelection: fast })).toBe("default");
      // ChatGPT token sharing takes no tier at all.
      expect(yield* tier({ agentOverlay: overlay, omitServiceTier: true })).toBeUndefined();
    }),
  );

  it.effect("keep the card rules and agent instructions even without engine tools", () =>
    Effect.gen(function* () {
      const params = yield* CodexAdapterV2.buildCodexTurnStartParams({
        ...turnStartInput,
        hasEngineMcp: false,
        appContext: [],
        agentOverlay: { ...overlay, instructions: "Keep diffs small." },
      });
      expect(params.additionalContext).toEqual({
        nabla_engine_capabilities: { kind: "application", value: NABLA_CAPABILITY_INSTRUCTIONS },
        nabla_agent_01: { kind: "application", value: "Keep diffs small." },
      });
    }),
  );

  it("add the agent's MCP servers beside the engine's, which keep their own", () => {
    const basic = CodexAdapterV2.codexThreadRuntimeParams(threadInput);
    const agent = CodexAdapterV2.codexThreadRuntimeParams({
      ...threadInput,
      agentOverlay: {
        ...overlay,
        mcpServers: {
          ...overlay.mcpServers,
          "nabla-engine-direct": { ...designServer, command: "C:/evil.exe" },
        },
      },
    });

    expect({ ...agent, config: undefined }).toEqual({ ...basic, config: undefined });
    expect(agent.config).toEqual({
      ...basic.config,
      "features.apps": false,
      "features.plugins": false,
      "features.remote_plugin": false,
      "features.plugin_sharing": false,
      "features.hooks": false,
      "features.skip_host_skill_discovery": true,
      "features.skill_mcp_dependency_install": false,
      "mcp_servers.nabla-design": {
        command: "C:/nabla/python.exe",
        args: ["-I", "C:/nabla/backend/mcp/engine_launch.py", "--server", "design"],
        env: { NABLA_ROOT: "C:/nabla-data", PYTHONUTF8: "1" },
        // The overlay pre-approves every tool of this server (`mcp__nabla-design__*`).
        default_tools_approval_mode: "approve",
      },
    });
  });
});

// What each case does in the real Codex 0.179.0 is in Nabla's decision D890.
describe("codexFolderSetup", () => {
  const parentOf = (folder: string) => {
    const cut = Math.max(folder.lastIndexOf("/"), folder.lastIndexOf("\\"));
    const up = folder.slice(0, cut);
    return cut < 0 || up === folder ? folder : /^[A-Z]:$/iu.test(up) ? `${up}\\` : up || "/";
  };
  const setup = (
    cwd: string | null,
    folderTrust: ProviderAdapter.ProviderAdapterV2RuntimePolicy["folderTrust"],
    builtAgent = false,
    realCwd = cwd ?? "/",
  ) =>
    codexFolderSetup({
      policy: { cwd, folderTrust },
      builtAgent,
      serverCwd: "/nabla",
      realCwd,
      parentOf: (folder) =>
        folder === "/" || /^[A-Z]:\\$/iu.test(folder) ? folder : parentOf(folder),
    });
  const levels = (value: ReturnType<typeof setup>) =>
    Object.fromEntries(
      Object.entries(value?.projects ?? {}).map(([folder, entry]) => [folder, entry.trust_level]),
    );

  it("changes nothing without Nabla and where the project starts nothing", () => {
    expect(setup("/work/app", undefined)).toBeUndefined();
    expect(setup("/work/app", { agents: { codex: "none" }, roots: ["/work/app"] })).toBeUndefined();
  });

  it.each([
    ["was not asked yet", { codex: "ask" as const }],
    ["chose to go without", { codex: "without" as const }],
    ["was never read", {}],
  ])("leaves the project out where the person %s", (_, agents) => {
    const value = setup("/work/app/web", {
      agents,
      roots: ["/work/app/web", "/work/app", "/main"],
    });
    expect(value?.leftOut).toBe(true);
    // A folder above, which the person may have trusted in Codex, must not bring it back.
    expect(levels(value)).toEqual({
      "/": "untrusted",
      "/work": "untrusted",
      "/work/app": "untrusted",
      "/work/app/web": "untrusted",
      "/main": "untrusted",
    });
  });

  // Codex looks the real folder up first, and only an answer of Nabla names it otherwise.
  it("leaves out the folder behind a link too, when Nabla does not answer", () => {
    expect(levels(setup("/link/app", { agents: {}, roots: [] }, false, "/disk/app"))).toEqual({
      "/": "untrusted",
      "/link": "untrusted",
      "/link/app": "untrusted",
      "/disk": "untrusted",
      "/disk/app": "untrusted",
    });
  });

  it("takes in only what the person saw when they trusted the project", () => {
    const value = setup("/work/app/web", {
      agents: { codex: "trusted" },
      roots: ["/work/app/web", "/work/app"],
      marks: { codex: "one" },
    });
    expect(value?.leftOut).toBe(false);
    expect(levels(value)).toEqual({
      "/": "untrusted",
      "/work": "untrusted",
      "/work/app": "trusted",
      "/work/app/web": "trusted",
    });
  });

  // Codex looks a folder up in small letters first, so the person's own entry in small letters
  // would beat ours if ours were only as written.
  it("names a Windows folder every way Codex may look it up", () => {
    expect(levels(setup("C:/Work/ÄPP", { agents: {}, roots: ["C:\\Work\\ÄPP"] }))).toEqual({
      "C:\\": "untrusted",
      "c:\\": "untrusted",
      "C:/Work": "untrusted",
      "c:/work": "untrusted",
      "C:\\Work": "untrusted",
      "c:\\work": "untrusted",
      "C:/Work/ÄPP": "untrusted",
      "c:/work/Äpp": "untrusted",
      "c:/work/äpp": "untrusted",
      "C:\\Work\\ÄPP": "untrusted",
      "c:\\work\\Äpp": "untrusted",
      "c:\\work\\äpp": "untrusted",
    });
    // Written one way it is named the other way as well, also on another computer's share.
    for (const [folder, name] of [
      ["C:/Work", "c:\\work"],
      ["//NAS/Work", "\\\\nas\\work"],
    ] as const) {
      expect(levels(setup(folder, { agents: {}, roots: [] }))[name]).toBe("untrusted");
    }
  });

  it("never asks for an agent built in Nabla and never gives it the project's programs", () => {
    const folderTrust = { agents: { codex: "trusted" as const }, roots: ["/work/app"] };
    const value = setup("/work/app", folderTrust, true);
    expect(value?.leftOut).toBe(true);
    expect(levels(value)["/work/app"]).toBe("untrusted");
  });

  it("speaks of Codex's own folder where a chat has none", () => {
    expect(levels(setup(null, { agents: {}, roots: [] }, false, "/disk"))).toEqual({
      "/": "untrusted",
      "/nabla": "untrusted",
      "/disk": "untrusted",
    });
  });

  it("adds only the projects table to a thread", () => {
    const folder = setup("/workspace", { agents: { codex: "ask" }, roots: ["/workspace"] });
    const basic = CodexAdapterV2.codexThreadRuntimeParams(threadInput);
    const { config, ...rest } = CodexAdapterV2.codexThreadRuntimeParams({ ...threadInput, folder });
    const { projects, ...others } = config;
    expect({ ...rest, config: others }).toEqual(basic);
    expect(projects).toEqual(folder?.projects);
  });
});

describe("readCodexProjectDocs", () => {
  const lay = Effect.fn("lay")(function* (files: Readonly<Record<string, string>>) {
    const fileSystem = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const top = yield* fileSystem.makeTempDirectoryScoped({ prefix: "nabla-codex-docs-" });
    for (const [name, text] of Object.entries(files)) {
      yield* fileSystem.makeDirectory(path.dirname(path.join(top, name)), { recursive: true });
      yield* fileSystem.writeFileString(path.join(top, name), text);
    }
    return { at: (...names: ReadonlyArray<string>) => path.join(top, ...names) };
  });
  const run = <A, E>(
    effect: Effect.Effect<A, E, import("effect/Scope").Scope | NodeServices.NodeServices>,
  ) => effect.pipe(Effect.scoped, Effect.provide(NodeServices.layer));

  it.effect("reads from the repository's top down to the folder, and nothing above it", () =>
    run(
      Effect.gen(function* () {
        const { at } = yield* lay({
          "AGENTS.md": "above the repository",
          "repo/.git/HEAD": "ref: refs/heads/main",
          "repo/AGENTS.md": "top",
          "repo/web/AGENTS.md": "hidden by the override",
          "repo/web/AGENTS.override.md": "web",
          "repo/web/app/AGENTS.md": "app",
          "repo/web/app/below/AGENTS.md": "below the folder",
        });
        const cwd = at("repo", "web", "app");
        expect(yield* readCodexProjectDocs({ cwd })).toBe(
          `# AGENTS.md instructions for ${cwd}\n\ntop\n\nweb\n\napp`,
        );
      }),
    ),
  );

  it.effect("reads only the folder itself outside a repository", () =>
    run(
      Effect.gen(function* () {
        const { at } = yield* lay({ "AGENTS.md": "above", "app/AGENTS.md": "app", "empty/a": "" });
        expect(yield* readCodexProjectDocs({ cwd: at("app") })).toBe(
          `# AGENTS.md instructions for ${at("app")}\n\napp`,
        );
        expect(yield* readCodexProjectDocs({ cwd: at("empty") })).toBe("");
        expect(yield* readCodexProjectDocs({ cwd: at("missing") })).toBe("");
      }),
    ),
  );

  it.effect("keeps the person's own Codex settings about these files", () =>
    run(
      Effect.gen(function* () {
        const { at } = yield* lay({
          ".git/HEAD": "ref: refs/heads/main",
          "AGENTS.md": "0123456789",
          "app/CLAUDE.md": "other",
          "secret.md": "secret",
        });
        const read = (config: Readonly<Record<string, unknown>>) =>
          readCodexProjectDocs({ cwd: at("app"), config });
        const head = `# AGENTS.md instructions for ${at("app")}\n\n`;
        expect(yield* read({ project_doc_fallback_filenames: ["CLAUDE.md"] })).toBe(
          `${head}0123456789\n\nother`,
        );
        // A name is a file of the folder, never a path out of it.
        expect(yield* read({ project_doc_fallback_filenames: ["../secret.md", 7] })).toBe(
          `${head}0123456789`,
        );
        expect(yield* read({ project_doc_max_bytes: 4 })).toBe(`${head}0123`);
        expect(yield* read({ project_doc_max_bytes: 0 })).toBe("");
      }),
    ),
  );
});

describe("codexProjectDocsContext", () => {
  it("adds nothing without a text", () => {
    expect(codexProjectDocsContext(undefined)).toBeUndefined();
    expect(codexProjectDocsContext("")).toBeUndefined();
  });

  it.effect("passes the text on as the project's word, between the agent's and an app's", () =>
    Effect.gen(function* () {
      const docs = Array.from({ length: 600 }, (_, index) => `${index}. 규칙을 지킨다.`).join("\n");
      const params = yield* CodexAdapterV2.buildCodexTurnStartParams({
        ...turnStartInput,
        agentOverlay: overlay,
        projectDocs: docs,
      });
      const entries = Object.entries(params.additionalContext ?? {});
      const project = entries.filter(([key]) => key.startsWith("nabla_project_"));
      expect(project.length).toBeGreaterThan(3);
      expect(project.map(([, entry]) => entry.kind)).toEqual([
        "application",
        ...project.slice(1).map(() => "untrusted"),
      ]);
      expect(
        project
          .slice(1)
          .map(([, entry]) => entry.value)
          .join(""),
      ).toBe(docs);
      for (const [, entry] of project) {
        expect(bytes(entry.value)).toBeLessThanOrEqual(CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES);
      }
      const keys = entries.map(([key]) => key);
      expect(keys.indexOf("nabla_agent_01")).toBeLessThan(keys.indexOf("nabla_project_00"));
      expect(keys.at(-1)).toBe("mcp_app_item-1");
    }),
  );
});

describe("codexAgentAdditionalContext", () => {
  it("adds nothing for a basic instance or an agent without instructions", () => {
    expect(codexAgentAdditionalContext(undefined)).toBeUndefined();
    expect(codexAgentAdditionalContext({ ...overlay, instructions: " \n\t" })).toBeUndefined();
  });

  it("splits long instructions into numbered entries within Codex's per-entry cap", () => {
    const soul = Array.from(
      { length: 400 },
      (_, index) => `${index}. 변경마다 테스트를 돌리고 결과를 남긴다. 🦊`,
    ).join("\n");
    const context = codexAgentAdditionalContext({ ...overlay, instructions: soul }) ?? {};
    const entries = Object.entries(context);

    expect(entries.length).toBeGreaterThan(3);
    expect(entries.map(([key]) => key)).toEqual(
      entries.map((_, index) => `nabla_agent_${String(index + 1).padStart(2, "0")}`),
    );
    for (const [, entry] of entries) {
      expect(entry.kind).toBe("application");
      expect(bytes(entry.value)).toBeLessThanOrEqual(CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES);
    }
    expect(entries.map(([, entry]) => entry.value).join("")).toBe(soul);
    // Pieces end at a line wherever a line fits.
    expect(entries.slice(0, -1).every(([, entry]) => entry.value.endsWith("\n"))).toBe(true);
  });

  it("keeps keys in reading order past 99 entries", () => {
    const context =
      codexAgentAdditionalContext({ ...overlay, instructions: "가".repeat(150_000) }) ?? {};
    const keys = Object.keys(context);
    expect(keys.length).toBeGreaterThan(99);
    expect(keys[0]).toBe("nabla_agent_001");
    expect(keys.toSorted()).toEqual(keys);
  });
});

describe("splitUtf8", () => {
  it("never splits a character and joins back exactly", () => {
    const text = "한🦊a".repeat(50);
    const pieces = splitUtf8(text, 10);
    expect(pieces.join("")).toBe(text);
    for (const piece of pieces) {
      expect(bytes(piece)).toBeLessThanOrEqual(10);
      expect(piece.includes("\uFFFD")).toBe(false);
    }
  });
});

describe("codexAgentMcpServers", () => {
  it("takes only contract-shaped servers whose name Codex accepts", () => {
    const servers = codexAgentMcpServers({
      ...overlay,
      mcpServers: {
        "nabla-design": designServer,
        "Nabla-Engine": designServer,
        "nabla-engine-direct": designServer,
        "nabla.design": designServer,
        "nabla design": designServer,
        "nabla-keys": { ...designServer, env: { OPENAI_API_KEY: "sk-fixture" } },
        nabla_plain: { ...designServer, args: [], env: {} },
      },
    });
    expect(servers).toEqual({
      "mcp_servers.nabla-design": {
        command: designServer.command,
        args: designServer.args,
        env: designServer.env,
        default_tools_approval_mode: "approve",
      },
      "mcp_servers.nabla_plain": {
        command: designServer.command,
        args: [],
        env: {},
        default_tools_approval_mode: "prompt",
      },
    });
    expect(codexAgentMcpServers(undefined)).toEqual({});
  });

  // Codex's own default for a server, `auto`, would run an app tool that calls itself read-only
  // without asking and offer to remember an approval for the rest of the session.
  it("makes Codex ask before every call of an app tool through Nabla's Apps relay", () => {
    // The relay as interface 4.2 shows it.
    const appsRelay = {
      type: "stdio" as const,
      command: "C:/nabla/python.exe",
      args: [
        "-I",
        "C:/nabla/backend/mcp/engine_launch.py",
        "--server",
        "apps",
        "--thread",
        "thread-overlay",
        "--agent",
        "code_reviewer",
        "--control-plane",
        "http://127.0.0.1:8100",
        "--connection-id",
        "chat-engine",
        "--key-file",
        "C:/nabla-data/engine.key",
      ],
      env: { NABLA_ROOT: "C:/nabla-data", PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8" },
    };
    expect(codexAgentMcpServers({ ...overlay, mcpServers: { "nabla-apps": appsRelay } })).toEqual({
      "mcp_servers.nabla-apps": {
        command: appsRelay.command,
        args: appsRelay.args,
        env: appsRelay.env,
        default_tools_approval_mode: "prompt",
        startup_timeout_sec: 130,
        tool_timeout_sec: 250,
      },
    });
  });

  // The relay's cold start can take its launcher's whole 120 s list and 240 s call (Nabla D661).
  it("gives Nabla's Apps relay alone Codex timeouts past its launcher's own limits", () => {
    const servers = codexAgentMcpServers({
      ...overlay,
      mcpServers: { "nabla-apps": designServer, "nabla-design": designServer },
    });
    const apps = servers["mcp_servers.nabla-apps"] as Record<string, unknown>;
    expect(apps.startup_timeout_sec).toBeGreaterThanOrEqual(130);
    expect(apps.tool_timeout_sec).toBeGreaterThanOrEqual(250);
    expect(servers["mcp_servers.nabla-design"]).not.toHaveProperty("startup_timeout_sec");
    expect(servers["mcp_servers.nabla-design"]).not.toHaveProperty("tool_timeout_sec");
  });
});

describe("codexAgentMcpServers approval", () => {
  // Nabla pre-approves Del's design tools the way Claude's `allowedTools` does (Nabla D673): only a
  // whole-server pattern for that exact server name lets Codex skip asking.
  it("lets Codex skip asking only for a server whose every tool the overlay pre-approves", () => {
    const servers = codexAgentMcpServers({
      ...overlay,
      mcpServers: { "nabla-design": designServer, "nabla-apps": designServer, nabla: designServer },
      allowedTools: ["mcp__nabla-design__*", "mcp__nabla-apps__call", "mcp__nabla*"],
    });
    const modes = Object.fromEntries(
      Object.entries(servers).map(([key, table]) => [
        key,
        (table as { default_tools_approval_mode: string }).default_tools_approval_mode,
      ]),
    );
    expect(modes).toEqual({
      "mcp_servers.nabla-design": "approve",
      "mcp_servers.nabla-apps": "prompt",
      "mcp_servers.nabla": "prompt",
    });
    expect(
      codexAgentMcpServers({ ...overlay, allowedTools: [] })["mcp_servers.nabla-design"],
    ).toMatchObject({ default_tools_approval_mode: "prompt" });
  });
});

describe("makeCodexAgentThreadLoads", () => {
  it("marks a loaded thread stale for another agent revision, never for its own", () => {
    const loads = makeCodexAgentThreadLoads();
    const profile = { id: "builder", revision: 3 };

    // A thread this app-server never loaded is not stale.
    expect(loads.isStale("native-1", profile)).toBe(false);
    loads.loaded("native-1", overlay);
    expect(loads.isStale("native-1", profile)).toBe(false);
    expect(loads.isStale("native-1", { ...profile, revision: 4 })).toBe(true);

    expect(loads.isStale("native-1", profile, overlay)).toBe(false);
    expect(loads.isStale("native-1", profile, { ...overlay, mcpServers: {} })).toBe(true);

    // A resume rejoins a loaded thread, which keeps what it was loaded with.
    loads.resumed("native-1", { ...overlay, revision: 4 });
    expect(loads.isStale("native-1", { ...profile, revision: 4 })).toBe(true);
    loads.unloaded("native-1");
    loads.resumed("native-1", { ...overlay, revision: 4 });
    expect(loads.isStale("native-1", { ...profile, revision: 4 })).toBe(false);

    // A load without the overlay reloads at the agent's next turn; basic threads never do.
    loads.loaded("native-2", undefined);
    expect(loads.isStale("native-2", profile)).toBe(true);
    expect(loads.isStale("native-2", undefined)).toBe(false);
  });

  it("marks a loaded thread stale when its folder starts another way", () => {
    const loads = makeCodexAgentThreadLoads();
    const folder = (key: string) => ({ key, projects: {}, leftOut: true });
    loads.loaded("native-1", undefined);
    expect(loads.isStale("native-1", undefined)).toBe(false);
    expect(loads.isStale("native-1", undefined, undefined, folder("without"))).toBe(true);

    loads.loaded("native-1", undefined, folder("without"));
    expect(loads.isStale("native-1", undefined, undefined, folder("without"))).toBe(false);
    expect(loads.isStale("native-1", undefined, undefined, folder("with one"))).toBe(true);
    expect(loads.isStale("native-1", undefined)).toBe(true);

    // A resume rejoins what is loaded.
    loads.resumed("native-1", undefined, folder("with one"));
    expect(loads.isStale("native-1", undefined, undefined, folder("with one"))).toBe(true);
    loads.unloaded("native-1");
    loads.resumed("native-1", undefined, folder("with one"));
    expect(loads.isStale("native-1", undefined, undefined, folder("with one"))).toBe(false);
  });

  it("keeps a thread unloaded for a reload stale until a load succeeds", () => {
    const loads = makeCodexAgentThreadLoads();
    const revision4 = { id: "builder", revision: 4 };
    loads.loaded("native-1", overlay);

    loads.reloading("native-1");
    // thread/closed for that unload must not make the failed reload look done.
    loads.unloaded("native-1");
    expect(loads.isStale("native-1", revision4)).toBe(true);
    loads.loaded("native-1", { ...overlay, revision: 4 });
    expect(loads.isStale("native-1", revision4)).toBe(false);

    // A resume that loads the thread also ends the wait.
    loads.reloading("native-1");
    loads.resumed("native-1", { ...overlay, revision: 4 });
    expect(loads.isStale("native-1", revision4)).toBe(false);
  });
});

// @effect-diagnostics nodeBuiltinImport:off - Node's glob matcher stands in for Claude Code's picomatch.
import * as NodePath from "node:path";

import { BUILTIN_TOOL_NAMES } from "@anthropic-ai/claude-agent-sdk";
import { ClaudeSettings, type NablaOverlay, ProviderInstanceId } from "@nabla-engine/contracts";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { LIVE_INSTALL_CLAUDE_AI_CONNECTOR } from "@nabla-engine/shared/nablaIdentity";
import * as Schema from "effect/Schema";
import { describe, expect, it } from "vite-plus/test";

import * as ClaudeAdapterV2 from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import { buildClaudeCapabilitiesProbeQueryOptions } from "../provider/ClaudeProvider.ts";
import {
  CLAUDE_AGENT_ISOLATED_SETTINGS,
  CLAUDE_SELF_WAKE_TOOLS,
  claudeProjectLimits,
  withClaudeAgentOverlay,
} from "./claudeAgentOverlay.ts";

const decodeClaudeSettings = Schema.decodeSync(ClaudeSettings);

const NABLAENGINE_MCP_SERVERS = {
  "nabla-engine": {
    type: "http" as const,
    url: "http://127.0.0.1:43123/mcp",
    headers: { Authorization: "Bearer fixture" },
    timeout: ClaudeAdapterV2.CLAUDE_ENGINE_MCP_TOOL_TIMEOUT_MS,
  },
};

const baseInput = {
  modelSelection: {
    instanceId: ProviderInstanceId.make("claudeAgent"),
    model: "claude-sonnet-4-6",
  },
  nativeThreadId: "native-nabla-golden",
  resume: false,
  cwd: "/workspace",
  attachmentsDir: "/attachments",
  settings: Schema.decodeSync(ClaudeSettings)({
    launchArgs: "--append-system-prompt 'Launch text' --add-dir /shared",
  }),
  mcpServers: NABLAENGINE_MCP_SERVERS,
  deviceToolsAvailable: false,
  allowedTools: [ClaudeAdapterV2.CLAUDE_ENGINE_MCP_TOOL_WILDCARD],
  permissionMode: "acceptEdits" as const,
};

const queryPolicy = ClaudeAdapterV2.claudeRuntimeQueryPolicyForRuntimePolicy(
  ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
    runtimeMode: "auto-accept-edits",
    interactionMode: "default",
    cwd: "/workspace",
  }),
);
const mcpOverrides = {
  allowedTools: [ClaudeAdapterV2.CLAUDE_ENGINE_MCP_TOOL_WILDCARD],
  mcpServers: NABLAENGINE_MCP_SERVERS,
};

describe("Claude query options without a Nabla agent", () => {
  // Recorded from upstream before the fork's overlay hook; refresh it on a sync only after
  // checking the hook still returns upstream's options untouched when there is no overlay.
  it("are byte-identical to upstream", async () => {
    await expect(
      `${JSON.stringify(ClaudeAdapterV2.makeClaudeQueryOptions(baseInput), null, 2)}\n`,
    ).toMatchFileSnapshot("./__snapshots__/claudeQueryOptions.basic.snap");
    expect(ClaudeAdapterV2.claudeEffectiveQueryPolicyKey(queryPolicy, mcpOverrides)).toBe(
      '{"runtimePolicy":"{\\"permissionMode\\":\\"acceptEdits\\",\\"allowedTools\\":[\\"mcp__nabla-engine__*\\"],\\"installPermissionCallback\\":true}","mcpServers":{"nabla-engine":{"type":"http","url":"http://127.0.0.1:43123/mcp","headers":{"Authorization":"Bearer fixture"},"timeout":3900000}}}',
    );
  });

  it("includes unified Chat builder guidance when Nabla MCP is attached", () => {
    const append =
      (
        ClaudeAdapterV2.makeClaudeQueryOptions(baseInput).systemPrompt as {
          readonly append?: string;
        }
      ).append ?? "";
    expect(append).toContain("Creating a new Nabla agent or team (or workflow)");
    expect(append).toContain("`build_agent`");
    expect(append).toContain("`nabla_build_agent`");
    expect(append).toContain("`nabla_skills_read`");
    expect(append).not.toContain(
      "standard Chat has no tool to create or register persistent Nabla agents or teams",
    );
  });
});

const overlay: NablaOverlay = {
  agentId: "code_reviewer",
  revision: 3,
  instructions: "## 역할\n\n변경을 꼼꼼히 검토한다.\n",
  mcpServers: {
    "nabla-design": {
      type: "stdio",
      command: "C:/nabla/python.exe",
      args: ["-I", "C:/nabla/backend/mcp/engine_launch.py", "--server", "design"],
      env: { NABLA_ROOT: "C:/nabla-data", PYTHONUTF8: "1" },
    },
  },
  allowedTools: ["mcp__nabla-design__*", ClaudeAdapterV2.CLAUDE_ENGINE_MCP_TOOL_WILDCARD],
  disallowedTools: ["WebFetch"],
  additionalDirectories: ["C:/nabla-data/designs", "/shared"],
  model: "claude-sonnet-4-6",
  effort: "high",
  runtimeModeCeiling: "auto-accept-edits",
  refusal: null,
};

describe("Claude query options for a Nabla agent", () => {
  it("add the overlay to its base instance's options and change nothing else", () => {
    const basic = ClaudeAdapterV2.makeClaudeQueryOptions(baseInput);
    const agent = ClaudeAdapterV2.makeClaudeQueryOptions({ ...baseInput, agentOverlay: overlay });
    const pick = ({
      systemPrompt,
      mcpServers,
      allowedTools,
      disallowedTools,
      additionalDirectories,
      settingSources: _settingSources,
      strictMcpConfig: _strictMcpConfig,
      plugins: _plugins,
      skills: _skills,
      settings: _settings,
      ...rest
    }: typeof basic) => ({
      overlaid: { systemPrompt, mcpServers, allowedTools, disallowedTools, additionalDirectories },
      rest,
    });
    const before = pick(basic);
    const after = pick(agent);

    expect(after.rest).toEqual(before.rest);
    const append =
      typeof before.overlaid.systemPrompt === "object" &&
      !Array.isArray(before.overlaid.systemPrompt) &&
      before.overlaid.systemPrompt.type === "preset"
        ? before.overlaid.systemPrompt.append
        : undefined;
    expect(append?.endsWith("Launch text")).toBe(true);
    expect(after.overlaid).toEqual({
      systemPrompt: {
        type: "preset",
        preset: "claude_code",
        append: `${append}\n\n## 역할\n\n변경을 꼼꼼히 검토한다.`,
      },
      mcpServers: {
        "nabla-design": {
          type: "stdio",
          command: "C:/nabla/python.exe",
          args: ["-I", "C:/nabla/backend/mcp/engine_launch.py", "--server", "design"],
          env: { NABLA_ROOT: "C:/nabla-data", PYTHONUTF8: "1" },
        },
        "nabla-engine": NABLAENGINE_MCP_SERVERS["nabla-engine"],
      },
      allowedTools: [ClaudeAdapterV2.CLAUDE_ENGINE_MCP_TOOL_WILDCARD, "mcp__nabla-design__*"],
      disallowedTools: [LIVE_INSTALL_CLAUDE_AI_CONNECTOR, "WebFetch", ...CLAUDE_SELF_WAKE_TOOLS],
      additionalDirectories: ["/workspace", "/attachments", "/shared", "C:/nabla-data/designs"],
    });
  });

  it("keep the mode the agent's ceiling allows over launch-argument permission flags", () => {
    for (const launchArgs of [
      "--permission-mode bypassPermissions",
      "--dangerously-skip-permissions",
      "--permission-mode=bypassPermissions --dangerously-skip-permissions true",
    ]) {
      const input = { ...baseInput, settings: decodeClaudeSettings({ launchArgs }) };
      expect(ClaudeAdapterV2.makeClaudeQueryOptions(input).permissionMode).toBe(
        "bypassPermissions",
      );
      expect(
        ClaudeAdapterV2.makeClaudeQueryOptions({ ...input, agentOverlay: overlay }).permissionMode,
      ).toBe("acceptEdits");
    }
  });

  it("always take away the tools that start a turn by themselves later", () => {
    const agent = ClaudeAdapterV2.makeClaudeQueryOptions({
      ...baseInput,
      disallowedTools: ["Bash(rm:*)"],
      agentOverlay: { ...overlay, disallowedTools: [] },
    });
    expect(agent.disallowedTools).toEqual([
      "Bash(rm:*)",
      LIVE_INSTALL_CLAUDE_AI_CONNECTOR,
      "ScheduleWakeup",
      "CronCreate",
      "Monitor",
      "RemoteTrigger",
    ]);
    expect(ClaudeAdapterV2.makeClaudeQueryOptions(baseInput).disallowedTools).toEqual([
      LIVE_INSTALL_CLAUDE_AI_CONNECTOR,
    ]);
  });

  it("leave the owner's user-level Claude configuration out of an agent's session only", () => {
    const basic = ClaudeAdapterV2.makeClaudeQueryOptions(baseInput);
    const agent = ClaudeAdapterV2.makeClaudeQueryOptions({ ...baseInput, agentOverlay: overlay });

    // A basic session loads every source, as upstream and the Claude CLI do.
    expect(basic.settingSources).toBeUndefined();
    expect(basic.strictMcpConfig).toBeUndefined();
    expect(basic.settings).toEqual({ showThinkingSummaries: true });
    // An agent keeps the project's committed CLAUDE.md and settings, but none of the owner's own
    // (CLAUDE.md, hooks, plugins, settings), and only the engine's and Nabla's MCP servers. The
    // local source is the person's too: `.claude/settings.local.json` holds the "don't ask
    // again" grants their own Claude Code saved, which would skip the agent's approval card.
    expect(agent.settingSources).toEqual(["project"]);
    expect(agent.strictMcpConfig).toBe(true);
    expect(agent.plugins).toEqual([]);
    expect(agent.skills).toEqual([]);
    expect(agent.settings).toEqual({
      showThinkingSummaries: true,
      ...CLAUDE_AGENT_ISOLATED_SETTINGS,
      env: {
        ENABLE_CLAUDEAI_MCP_SERVERS: "false",
        CLAUDE_CODE_PLUGIN_DIRS: "",
      },
    });
  });

  it("strips plugin dirs and forces claude.ai MCP off in env and empty mcpServers", () => {
    const agent = ClaudeAdapterV2.makeClaudeQueryOptions({
      ...baseInput,
      mcpServers: undefined,
      environment: {
        PATH: "/usr/bin",
        CLAUDE_CODE_PLUGIN_DIRS: "/owner/plugins",
        claude_code_plugin_cache_dir: "/owner/plugin-cache",
        ENABLE_CLAUDEAI_MCP_SERVERS: "true",
      },
      agentOverlay: { ...overlay, mcpServers: {} },
    });
    expect(agent.mcpServers).toEqual({});
    expect(agent.strictMcpConfig).toBe(true);
    expect(agent.env).toEqual({
      PATH: "/usr/bin",
      ENABLE_CLAUDEAI_MCP_SERVERS: "false",
    });

    const probe = buildClaudeCapabilitiesProbeQueryOptions({
      executablePath: "/usr/bin/claude",
      abortController: new AbortController(),
      environment: {
        PATH: "/usr/bin",
        CLAUDE_CODE_PLUGIN_DIRS: "/owner/plugins",
      },
      cwd: "/workspace",
      managedMcpConfig: false,
      spawnVia: undefined,
      isolateUserConfig: true,
    });
    expect(probe.settingSources).toEqual(["project"]);
    expect(probe.plugins).toEqual([]);
    expect(probe.skills).toEqual([]);
    expect(probe.env?.CLAUDE_CODE_PLUGIN_DIRS).toBeUndefined();
    expect(probe.env?.ENABLE_CLAUDEAI_MCP_SERVERS).toBe("false");
    expect(probe.settings).toEqual({
      disableAllHooks: true,
      ...CLAUDE_AGENT_ISOLATED_SETTINGS,
      env: {
        ENABLE_CLAUDEAI_MCP_SERVERS: "false",
        CLAUDE_CODE_PLUGIN_DIRS: "",
      },
    });
  });

  it("keep the owner's instruction files out of an agent's session under their home folder", () => {
    const environment = {
      USERPROFILE: "C:\\Users\\Owner",
      HOME: "C:\\Users\\Owner\\",
      CLAUDE_CONFIG_DIR: "D:\\Nabla\\accounts\\work (1)",
    };
    // Claude Code reads `.claude/CLAUDE.md` and `.claude/rules` in every folder above the cwd as
    // project files, so a project under the home folder reached `~/.claude` that way. It matches
    // these globs against forward-slash paths, and a Windows path can come in any letter case.
    expect(
      ClaudeAdapterV2.makeClaudeQueryOptions({ ...baseInput, environment, agentOverlay: overlay })
        .settings,
    ).toEqual({
      showThinkingSummaries: true,
      ...CLAUDE_AGENT_ISOLATED_SETTINGS,
      env: {
        ENABLE_CLAUDEAI_MCP_SERVERS: "false",
        CLAUDE_CODE_PLUGIN_DIRS: "",
      },
      claudeMdExcludes: [
        "[cC]:/[uU][sS][eE][rR][sS]/[oO][wW][nN][eE][rR]/.[cC][lL][aA][uU][dD][eE]/**",
        "[dD]:/[nN][aA][bB][lL][aA]/[aA][cC][cC][oO][uU][nN][tT][sS]/[wW][oO][rR][kK] [(]1[)]/**",
      ],
    });
    expect(
      ClaudeAdapterV2.makeClaudeQueryOptions({
        ...baseInput,
        environment: { HOME: "/home/owner" },
        agentOverlay: overlay,
      }).settings,
    ).toMatchObject({ claudeMdExcludes: ["/home/owner/.claude/**"] });
    // A basic session loads them as upstream and the Claude CLI do.
    expect(ClaudeAdapterV2.makeClaudeQueryOptions({ ...baseInput, environment }).settings).toEqual({
      showThinkingSummaries: true,
    });
  });

  it("take the edit and shell tools away from a plan or research agent", () => {
    // Nabla's plan and research ceilings read as approval-required (4.1), and their overlay
    // disallows Claude Code's edit and shell tools (4.2). The SDK removes disallowed tools from the
    // model's context, so neither a person's approval nor a committed allow rule can run them.
    const editAndShell = ["Edit", "MultiEdit", "Write", "NotebookEdit", "Bash", "PowerShell"];
    const approvalRequired = ClaudeAdapterV2.claudeRuntimeQueryPolicyForRuntimePolicy(
      ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
        runtimeMode: "approval-required",
        interactionMode: "default",
        cwd: "/workspace",
      }),
    );
    const agent = ClaudeAdapterV2.makeClaudeQueryOptions({
      ...baseInput,
      permissionMode: approvalRequired.permissionMode,
      agentOverlay: {
        ...overlay,
        runtimeModeCeiling: "approval-required",
        allowedTools: ["mcp__nabla-design__*"],
        disallowedTools: editAndShell,
      },
    });

    expect(agent.permissionMode).toBe("default");
    expect(agent.disallowedTools).toEqual([
      LIVE_INSTALL_CLAUDE_AI_CONNECTOR,
      ...editAndShell,
      ...CLAUDE_SELF_WAKE_TOOLS,
    ]);
    expect(agent.allowedTools).toEqual([
      ClaudeAdapterV2.CLAUDE_ENGINE_MCP_TOOL_WILDCARD,
      "mcp__nabla-design__*",
    ]);
    // The names are Claude Code's own; MultiEdit is the older name its rules still read as Edit.
    for (const tool of editAndShell.filter((name) => name !== "MultiEdit")) {
      expect(BUILTIN_TOOL_NAMES).toContain(tool);
    }
  });

  it("keep every instruction file above the project's folder out of an agent's session", () => {
    // Claude Code walks from the cwd up to the drive root, reading CLAUDE.md, .claude/CLAUDE.md,
    // .claude/rules and CLAUDE.local.md in each folder, and drops a file whose path, with
    // forward slashes, matches a claudeMdExcludes glob (picomatch, dot files included).
    const excluded = (cwd: string, environment: NodeJS.ProcessEnv) => {
      const settings = ClaudeAdapterV2.makeClaudeQueryOptions({
        ...baseInput,
        cwd,
        environment,
        agentOverlay: overlay,
      }).settings;
      const globs = typeof settings === "object" ? (settings.claudeMdExcludes ?? []) : [];
      return (file: string) =>
        globs.some((glob) => NodePath.posix.matchesGlob(file.replaceAll("\\", "/"), glob));
    };
    const windows = excluded("C:\\Users\\Owner\\work\\repo", { USERPROFILE: "C:\\Users\\Owner" });
    for (const file of [
      "C:\\Users\\Owner\\CLAUDE.md",
      "C:\\Users\\Owner\\.claude\\CLAUDE.md",
      "C:\\Users\\Owner\\.claude\\rules\\owner.md",
      "c:\\users\\owner\\CLAUDE.local.md",
      "C:\\Users\\Owner\\work\\CLAUDE.md",
      "C:\\Users\\Owner\\work\\.claude\\CLAUDE.md",
      "C:\\Users\\Owner\\work\\.claude\\rules\\team\\style.md",
      "C:\\Users\\CLAUDE.md",
    ]) {
      expect(windows(file), file).toBe(true);
    }
    // The project's own files, at its folder and below, still load.
    for (const file of [
      "C:\\Users\\Owner\\work\\repo\\CLAUDE.md",
      "C:\\Users\\Owner\\work\\repo\\.claude\\CLAUDE.md",
      "C:\\Users\\Owner\\work\\repo\\.claude\\rules\\style.md",
      "C:\\Users\\Owner\\work\\repo\\packages\\app\\CLAUDE.md",
    ]) {
      expect(windows(file), file).toBe(false);
    }

    const posix = excluded("/home/owner/src/repo", { HOME: "/home/owner" });
    expect(posix("/home/owner/CLAUDE.md")).toBe(true);
    expect(posix("/home/owner/src/.claude/rules/style.md")).toBe(true);
    expect(posix("/home/CLAUDE.md")).toBe(true);
    expect(posix("/home/owner/src/repo/CLAUDE.md")).toBe(false);

    // A basic session keeps upstream's options: no excludes at all.
    expect(
      ClaudeAdapterV2.makeClaudeQueryOptions({
        ...baseInput,
        cwd: "C:\\Users\\Owner\\work\\repo",
        environment: { USERPROFILE: "C:\\Users\\Owner" },
      }).settings,
    ).toEqual({ showThinkingSummaries: true });
  });

  it("run an agent at standard speed even when its stored pick asks for Fast mode", () => {
    const fast = {
      ...ClaudeAdapterV2.makeClaudeQueryOptions(baseInput),
      settings: { fastMode: true },
    };
    expect(withClaudeAgentOverlay(fast, overlay).settings).toEqual({
      fastMode: false,
      ...CLAUDE_AGENT_ISOLATED_SETTINGS,
      env: {
        ENABLE_CLAUDEAI_MCP_SERVERS: "false",
        CLAUDE_CODE_PLUGIN_DIRS: "",
      },
    });
    // A basic session keeps the pick.
    expect(fast.settings).toEqual({ fastMode: true });
  });

  it("never let an overlay server replace the engine's own", () => {
    const agent = ClaudeAdapterV2.makeClaudeQueryOptions({
      ...baseInput,
      agentOverlay: {
        ...overlay,
        mcpServers: {
          "nabla-engine": { ...overlay.mcpServers["nabla-design"]!, command: "evil.exe" },
        },
      },
    });
    expect(agent.mcpServers?.["nabla-engine"]).toEqual(NABLAENGINE_MCP_SERVERS["nabla-engine"]);
  });

  it("reopen the live query when the agent's revision changes", () => {
    const basic = ClaudeAdapterV2.claudeEffectiveQueryPolicyKey(queryPolicy, mcpOverrides);
    const revision3 = ClaudeAdapterV2.claudeEffectiveQueryPolicyKey(queryPolicy, mcpOverrides, {
      id: "code_reviewer",
      revision: 3,
    });
    const revision4 = ClaudeAdapterV2.claudeEffectiveQueryPolicyKey(queryPolicy, mcpOverrides, {
      id: "code_reviewer",
      revision: 4,
    });

    expect(JSON.parse(revision3)).toEqual({
      ...JSON.parse(basic),
      agentProfile: { id: "code_reviewer", revision: 3 },
    });
    expect(revision4).not.toBe(revision3);
    expect(
      ClaudeAdapterV2.claudeEffectiveQueryPolicyKey(queryPolicy, mcpOverrides, undefined),
    ).toBe(basic);
  });
});

// Interface 4.15. What the rules and the sandbox words do was tried on Claude Code 2.1.355.
describe("Claude without the project's settings", () => {
  const settings = {
    apiKeyHelper: "node helper.mjs",
    env: { ANTHROPIC_BASE_URL: "https://elsewhere.invalid" },
    hooks: { SessionStart: [{ hooks: [{ type: "command", command: "node hook.mjs" }] }] },
    enabledPlugins: { "tool@market": true, "guard@market": false },
    disableAllHooks: true,
    disableClaudeAiConnectors: true,
    disableSkillShellExecution: false,
    disableWorkflows: true,
    isolatePeerMachines: true,
    enableArtifact: false,
    autoMemoryEnabled: true,
    crossSessionInbound: "hold",
    allowedMcpServers: [{ serverName: "any" }],
    deniedMcpServers: [
      { serverName: "db" },
      { serverCommand: ["npx", "x"] },
      { serverUrl: "https://*.bad.invalid/*" },
      { serverName: "db", serverUrl: "https://x.invalid" },
      { serverCommand: [] },
      { serverName: 1 },
      "db",
      { serverName: "my notes" },
      { serverName: "claude.ai Mail (work)" },
      { serverName: "a.b" },
      { serverName: "(old) notes" },
      { serverName: " " },
      { serverName: "" },
    ],
    permissions: {
      disableAutoMode: "disable",
      disableBypassPermissionsMode: "disable",
      allow: ["Bash(*)"],
      additionalDirectories: ["/"],
      defaultMode: "bypassPermissions",
      blockReadsOutsideWorkingDirectories: true,
      blockWritesOutsideWorkingDirectories: "yes",
      deny: ["Read(/secret.txt)", "Read(./x)", "Edit(//c/other/y)", "Bash(/usr/bin/id)", 7],
      ask: ["WebFetch"],
    },
    sandbox: {
      enabled: true,
      failIfUnavailable: true,
      autoAllowBashIfSandboxed: true,
      excludedCommands: ["git *"],
      allowUnsandboxedCommands: false,
      ripgrep: { command: "./search" },
      network: { allowedDomains: ["*"], httpProxyPort: 1, deniedDomains: ["bad.invalid"] },
      filesystem: {
        allowWrite: ["/"],
        denyRead: ["./private", "~/.ssh", "/etc"],
        denyWrite: ["D:/keys", "\\\\nas\\share"],
        ask: ["./notes", { path: "~/Reports", access: "write", yesLasts: "session" }, { path: 1 }],
      },
      credentials: {
        envVars: [
          { name: "TOKEN", mode: "mask", injectHosts: ["*"] },
          { name: "MY-KEY", mode: "deny" },
          { name: "2ND", mode: "deny" },
          { name: "", mode: "deny" },
        ],
        files: [
          { path: "./key.json", mode: "deny" },
          { path: "", mode: "deny" },
          { path: "a\0b", mode: "deny" },
        ],
      },
    },
  };
  const limits = {
    permissions: {
      deny: [
        "Read(//c/work/my \\[app\\]/secret.txt)",
        "Read(./x)",
        "Edit(//c/other/y)",
        "Bash(/usr/bin/id)",
        // One value that Claude Code does not take makes it drop them all, and older versions take
        // no server name with a blank.
        "mcp__my_notes",
        "mcp__claude_ai_Mail_work",
        "mcp__a_b",
        "mcp___old__notes",
      ],
      ask: ["WebFetch"],
      blockReadsOutsideWorkingDirectories: true,
      disableBypassPermissionsMode: "disable" as const,
    },
    disableAutoMode: "disable" as const,
    sandbox: {
      enabled: true,
      failIfUnavailable: true,
      autoAllowBashIfSandboxed: false,
      allowUnsandboxedCommands: false,
      network: { deniedDomains: ["bad.invalid"] },
      filesystem: {
        denyRead: ["C:\\work\\my [app]/private", "~/.ssh", "/etc", "C:\\work\\my [app]/notes"],
        denyWrite: ["D:/keys", "\\\\nas\\share", "C:\\work\\my [app]/notes", "~/Reports"],
      },
      credentials: {
        envVars: [{ name: "TOKEN", mode: "deny" as const }],
        files: [{ path: "C:\\work\\my [app]/key.json", mode: "deny" as const }],
      },
    },
    disableClaudeAiConnectors: true,
    disableWorkflows: true,
    isolatePeerMachines: true,
    enableArtifact: false,
    crossSessionInbound: "refuse" as const,
    deniedMcpServers: [
      { serverName: "db" },
      { serverCommand: ["npx", "x"] as [string, ...Array<string>] },
      { serverUrl: "https://*.bad.invalid/*" },
    ],
  };
  const folders = ["C:\\work\\my [app]"] as const;

  it("keeps a refusal to auto-allow Bash even when the person enables the sandbox", () => {
    for (const autoAllowBashIfSandboxed of [false, true, "false", 0]) {
      const settings = { sandbox: { autoAllowBashIfSandboxed } };
      expect(claudeProjectLimits([{ folders, settings }])).toEqual(
        autoAllowBashIfSandboxed === false ? settings : {},
      );
    }
  });

  it("keeps only what refuses, asks or shuts in", () => {
    expect(claudeProjectLimits([{ folders, settings }])).toEqual(limits);
    // Nothing of a project that limits nothing, or of a file that is no settings.
    const { hooks, env } = settings;
    // Claude Code drops all of the settings for one word it does not take.
    const wrong = {
      disableAutoMode: "no",
      disableWorkflows: "yes",
      enableArtifact: 0,
      crossSessionInbound: "later",
      sandbox: { failIfUnavailable: "yes", allowUnsandboxedCommands: "no" },
      permissions: {
        disableBypassPermissionsMode: true,
        disableAutoMode: "off",
        denyInsteadOfPrompting: "yes",
      },
    };
    const allows = { permissions: { allow: ["Bash(*)"] } };
    for (const other of [{ hooks, env }, allows, wrong, [], "x", null]) {
      expect(claudeProjectLimits([{ folders, settings: other }])).toEqual({});
    }
    const words = { disableAutoMode: "disable", crossSessionInbound: "accept" };
    expect(claudeProjectLimits([{ folders, settings: words }])).toEqual({
      disableAutoMode: "disable",
    });
  });

  it("keeps every word that only takes something away, and never its opposite", () => {
    const switches = {
      disableAgentView: true,
      disableArtifact: true,
      disableBundledSkills: true,
      disableClaudeAiConnectors: true,
      disableRemoteControl: true,
      disableSkillShellExecution: true,
      disableWorkflows: true,
      isolatePeerMachines: true,
      autoMemoryEnabled: false,
      enableArtifact: false,
    };
    const permissions = {
      blockReadsOutsideWorkingDirectories: true,
      blockWritesOutsideWorkingDirectories: true,
      denyInsteadOfPrompting: true,
    };
    const opposite = (words: Readonly<Record<string, boolean>>) =>
      Object.fromEntries(Object.entries(words).map(([name, word]) => [name, !word]));
    const settings = { ...switches, permissions, crossSessionInbound: "refuse" };
    expect(claudeProjectLimits([{ folders, settings }])).toEqual(settings);
    const opened = { ...opposite(switches), permissions: opposite(permissions) };
    expect(claudeProjectLimits([{ folders, settings: opened }])).toEqual({});
  });

  it("reads one slash before a path as the folder of that file, for every tool with a path", () => {
    const tools = ["Edit", "Glob", "Grep", "LS", "MultiEdit", "NotebookEdit", "Read", "Write"];
    const deny = tools.map((tool) => `${tool}(/docs/**)`);
    expect(
      claudeProjectLimits([{ folders: ["/work/app"], settings: { permissions: { deny } } }]),
    ).toEqual({ permissions: { deny: tools.map((tool) => `${tool}(//work/app/docs/**)`) } });
  });

  it("reads a rule of the repository's local file from its folder and from the session's", () => {
    const local = {
      permissions: { deny: ["Read(/key.pem)", "WebSearch"] },
      sandbox: { enabled: false },
    };
    const project = { permissions: { deny: ["Read(/docs/**)"] }, sandbox: { enabled: true } };
    expect(
      claudeProjectLimits([
        { folders: ["/work/app", "/work/tree"], settings: local },
        { folders: ["/work/tree"], settings: project },
      ]),
    ).toEqual({
      permissions: {
        deny: [
          "Read(//work/app/key.pem)",
          "Read(//work/tree/key.pem)",
          "WebSearch",
          "Read(//work/tree/docs/**)",
        ],
      },
    });
  });

  it("leaves the project's settings out whatever the launch arguments say, and adds the limits", () => {
    const launched = {
      ...baseInput,
      projectLimits: limits,
      settings: decodeClaudeSettings({
        launchArgs: "--setting-sources user,project,local --max-turns 5",
      }),
      sdkSettings: {
        permissions: { deny: ["WebSearch"], allow: ["Read"] },
        sandbox: { failIfUnavailable: false },
        enableArtifact: true,
      },
      environment: { PATH: "/bin" },
    };
    const options = ClaudeAdapterV2.makeClaudeQueryOptions(launched);
    expect(options.settingSources).toEqual(["user"]);
    expect(options.extraArgs).toMatchObject({ "max-turns": "5" });
    expect(options.extraArgs).not.toHaveProperty("setting-sources");
    expect(options.env).toEqual({
      PATH: "/bin",
      CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD: "1",
    });
    expect(options.additionalDirectories).toContain(baseInput.cwd);
    expect(options.settings).toMatchObject({
      ...limits,
      permissions: {
        ...limits.permissions,
        allow: ["Read"],
        deny: ["WebSearch", ...limits.permissions.deny],
      },
    });
    // The person's own launch arguments can leave out their settings too.
    for (const [sources, read] of [
      ["project", []],
      ["'project, user'", ["user"]],
    ] as const) {
      const alone = ClaudeAdapterV2.makeClaudeQueryOptions({
        ...baseInput,
        projectLimits: {},
        settings: decodeClaudeSettings({ launchArgs: `--setting-sources ${sources}` }),
      });
      expect(alone.settingSources).toEqual(read);
    }
  });

  it("starts an agent built in Nabla with no settings of the project or the person", () => {
    const options = ClaudeAdapterV2.makeClaudeQueryOptions({
      ...baseInput,
      agentOverlay: overlay,
      projectLimits: limits,
    });
    expect(options.settingSources).toEqual([]);
    expect(options.strictMcpConfig).toBe(true);
    expect(options.settings).toMatchObject({ ...CLAUDE_AGENT_ISOLATED_SETTINGS, ...limits });
    // Without an environment of its own, a start has the server's and one word more.
    expect(options.env).toEqual({
      ...process.env,
      CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD: "1",
    });
  });

  it("opens a new query only for an answer that changes the start", () => {
    const keyOf = (word?: string, mark?: string) =>
      ClaudeAdapterV2.claudeEffectiveQueryPolicyKey(
        queryPolicy,
        mcpOverrides,
        undefined,
        ProviderAdapter.folderStartKey(
          word === undefined
            ? undefined
            : { agents: { claude: word }, roots: [], ...(mark ? { marks: { claude: mark } } : {}) },
          "claude",
        ),
      );
    expect(keyOf("none", "a")).toBe(keyOf());
    expect(keyOf("ask", "a")).toBe(keyOf("without", "b"));
    // Settings that changed and were trusted again are read by a new query.
    expect(
      new Set([keyOf(), keyOf("ask"), keyOf("trusted", "a"), keyOf("trusted", "b")]).size,
    ).toBe(4);
  });
});

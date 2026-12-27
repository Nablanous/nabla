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

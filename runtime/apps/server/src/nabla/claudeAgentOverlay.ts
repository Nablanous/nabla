import type { McpStdioServerConfig } from "@anthropic-ai/claude-agent-sdk";
import type { NablaOverlay } from "@nabla-engine/contracts";

import type { ClaudeAgentSdkQueryOptions } from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import { isReservedEngineMcpServerName } from "./NablaAgentOverlayResolver.ts";

/**
 * Claude Code tools that make a session start model work later by itself: a scheduled wakeup, a
 * cron prompt, a Monitor whose events wake it, and a cloud trigger that runs outside the engine.
 * The cost door admits a turn before it starts, but these run first and are admitted afterwards
 * at best, so a specialized agent never gets them (interface 4.3, provider self-started turns).
 */
export const CLAUDE_SELF_WAKE_TOOLS = [
  "ScheduleWakeup",
  "CronCreate",
  "Monitor",
  "RemoteTrigger",
] as const;

// An agent runs as its soul and overlay define: none of the owner's user-level or local settings,
// CLAUDE.md, hooks or plugins, MCP servers or claude.ai connectors. `.claude/settings.local.json`
// holds the person's own "don't ask again" grants, which would skip the agent's approval card.
// The repository's committed CLAUDE.md and settings still load (interface 9).
const CLAUDE_AGENT_SETTING_SOURCES = ["project"] as const;

// Picomatch syntax a folder name may contain; a bracket class matches it literally.
const GLOB_SYNTAX = new Set(["*", "?", "[", "]", "{", "}", "(", ")"]);

// An absolute path as Claude Code matches CLAUDE.md paths: forward slashes, and on Windows any
// letter case. `firstFolder` counts the segments of its root (`C:`, `//server/share`, `/`).
function absolutePath(path: string) {
  const slashed = path.trim().replaceAll("\\", "/");
  const unc = slashed.startsWith("//");
  const drive = /^[A-Za-z]:(\/|$)/.test(slashed);
  if (!unc && !drive && !slashed.startsWith("/")) return undefined;
  const windows = unc || drive;
  const root = unc ? "//" : slashed.startsWith("/") ? "/" : "";
  const segments = slashed.split("/").filter((segment) => segment.length > 0);
  const glob = (count: number) =>
    Array.from(root + segments.slice(0, count).join("/"), (char) => {
      if (GLOB_SYNTAX.has(char)) return `[${char}]`;
      const lower = char.toLowerCase();
      const upper = char.toUpperCase();
      return windows && lower !== upper ? `[${lower}${upper}]` : char;
    }).join("");
  return { segments, firstFolder: unc ? 3 : drive ? 2 : 1, glob, windows, root };
}

// Everything under an absolute folder.
function folderContentsGlob(folder: string): string | undefined {
  const path = absolutePath(folder);
  if (path === undefined || path.segments.length === 0) return undefined;
  if (path.windows && path.segments.length === 1 && path.root === "") return undefined;
  return `${path.glob(path.segments.length)}/**`;
}

// What Claude Code reads as instructions in each folder from the cwd up to the drive root.
const FOLDER_INSTRUCTION_FILES = [
  "CLAUDE.md",
  "CLAUDE.local.md",
  ".claude/CLAUDE.md",
  ".claude/rules/**",
] as const;

// The instruction files of every folder above the session's cwd, which describe whatever holds
// the project (the owner's home folder, a workspace folder), not the project. Its own files, in
// the cwd and below, still load.
function ancestorInstructionExcludes(cwd: string | undefined): Array<string> {
  const path = cwd === undefined ? undefined : absolutePath(cwd);
  if (path === undefined) return [];
  return Array.from({ length: Math.max(0, path.segments.length - path.firstFolder) }, (_, index) =>
    path.glob(path.firstFolder + index),
  ).flatMap((folder) => FOLDER_INSTRUCTION_FILES.map((file) => `${folder}/${file}`));
}

// Everything in the session's Claude config folders, by the environment it runs in: the walk above
// the cwd reaches `~/.claude` too, and an import or an additional directory can name a file there.
function ownerInstructionExcludes(environment: NodeJS.ProcessEnv | undefined): Array<string> {
  if (environment === undefined) return [];
  const folders = [
    ...[environment.USERPROFILE, environment.HOME].flatMap((home) =>
      home?.trim() ? [`${home.trim()}/.claude`] : [],
    ),
    ...(environment.CLAUDE_CONFIG_DIR === undefined ? [] : [environment.CLAUDE_CONFIG_DIR]),
  ];
  return Array.from(new Set(folders.flatMap((folder) => folderContentsGlob(folder) ?? [])));
}

// Undefined when the overlay adds nothing, so the engine's list stays exactly as it was.
const extended = (
  base: ReadonlyArray<string> | undefined,
  added: ReadonlyArray<string>,
): Array<string> | undefined =>
  added.length === 0 ? undefined : Array.from(new Set([...(base ?? []), ...added]));

/**
 * Settings forced on specialized Claude agents so claude.ai connectors, synced cloud skills/plugins,
 * local plugins, and owner auto-memory never enter the agent's session.
 */
export const CLAUDE_AGENT_ISOLATED_SETTINGS = {
  disableClaudeAiConnectors: true,
  syncClaudeAiPlugins: false,
  syncClaudeAiSkills: false,
  autoMemoryEnabled: false,
  enabledPlugins: {},
} as const;

const CLAUDE_AGENT_STRIPPED_ENV_KEYS = new Set([
  "CLAUDE_CODE_PLUGIN_DIRS",
  "CLAUDE_CODE_PLUGIN_CACHE_DIR",
  "ENABLE_CLAUDEAI_MCP_SERVERS",
]);

/** Drops plugin-directory and claude.ai MCP overrides from a specialized agent's process env. */
export function isolatedClaudeAgentEnvironment(environment: NodeJS.ProcessEnv): NodeJS.ProcessEnv {
  const cleaned: NodeJS.ProcessEnv = {};
  for (const [key, value] of Object.entries(environment)) {
    if (!CLAUDE_AGENT_STRIPPED_ENV_KEYS.has(key.toUpperCase())) {
      cleaned[key] = value;
    }
  }
  cleaned.ENABLE_CLAUDEAI_MCP_SERVERS = "false";
  return cleaned;
}

/**
 * Lays a specialized agent's overlay over the options of its base Claude instance (interface 9):
 * its instructions after the engine's appended text, its MCP servers beside `nabla-engine`, and its
 * tool and directory lists added to the engine's. The self-wake tools are always disallowed, and
 * the owner's user-level configuration, plugins, skills, and connectors stay out.
 */
export function withClaudeAgentOverlay(
  options: ClaudeAgentSdkQueryOptions,
  overlay: NablaOverlay,
): ClaudeAgentSdkQueryOptions {
  const { systemPrompt, settings } = options;
  const instructions = overlay.instructions.trim();
  const servers = Object.entries(overlay.mcpServers)
    .filter(([name]) => !isReservedEngineMcpServerName(name))
    .map(([name, server]): [string, McpStdioServerConfig] => [
      name,
      { type: "stdio", command: server.command, args: [...server.args], env: { ...server.env } },
    ]);
  const allowedTools = extended(options.allowedTools, overlay.allowedTools);
  const disallowedTools = extended(options.disallowedTools, [
    ...overlay.disallowedTools,
    ...CLAUDE_SELF_WAKE_TOOLS,
  ]);
  const additionalDirectories = extended(
    options.additionalDirectories,
    overlay.additionalDirectories,
  );
  const claudeMdExcludes = extended(
    typeof settings === "object" ? settings.claudeMdExcludes : undefined,
    [...ownerInstructionExcludes(options.env), ...ancestorInstructionExcludes(options.cwd)],
  );
  const mcpServers = { ...Object.fromEntries(servers), ...options.mcpServers };
  return {
    ...options,
    ...(options.env === undefined ? {} : { env: isolatedClaudeAgentEnvironment(options.env) }),
    ...(instructions.length > 0 &&
    typeof systemPrompt === "object" &&
    !Array.isArray(systemPrompt) &&
    systemPrompt.type === "preset"
      ? {
          systemPrompt: {
            ...systemPrompt,
            append: [systemPrompt.append, instructions].filter(Boolean).join("\n\n"),
          },
        }
      : {}),
    // Always pass an explicit mcpServers map beside strictMcpConfig so no filesystem MCP loads,
    // and let the engine's own servers win a name clash so nothing replaces `nabla-engine`.
    mcpServers,
    ...(allowedTools === undefined ? {} : { allowedTools }),
    ...(disallowedTools === undefined ? {} : { disallowedTools }),
    ...(additionalDirectories === undefined ? {} : { additionalDirectories }),
    settingSources: [...CLAUDE_AGENT_SETTING_SOURCES],
    strictMcpConfig: true,
    plugins: [],
    skills: [],
    // A settings file path takes no extra keys; an agent's instance never carries `--settings`.
    // An agent runs at standard speed (interface 12), so a Fast mode its stored pick holds is off.
    ...(typeof settings === "string"
      ? {}
      : {
          settings: {
            ...settings,
            ...(settings?.fastMode === true ? { fastMode: false } : {}),
            ...CLAUDE_AGENT_ISOLATED_SETTINGS,
            env: {
              ...settings?.env,
              ENABLE_CLAUDEAI_MCP_SERVERS: "false",
              CLAUDE_CODE_PLUGIN_DIRS: "",
            },
            ...(claudeMdExcludes === undefined ? {} : { claudeMdExcludes }),
          },
        }),
  };
}

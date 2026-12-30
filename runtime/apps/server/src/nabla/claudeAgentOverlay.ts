import type { McpStdioServerConfig } from "@anthropic-ai/claude-agent-sdk";
import type { NablaOverlay } from "@nabla-engine/contracts";
import { NablaHarnessStartError } from "@nabla-engine/provider-core/server/failure";
import { linksStayHere } from "@nabla-engine/provider-core/server/runtimeInstructions";
import { fromLenientJson } from "@nabla-engine/shared/schemaJson";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";

import type { ClaudeAgentSdkQueryOptions } from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import { claudeLocalSettingsDirectory } from "../provider/Drivers/ClaudeHome.ts";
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

type ClaudeSettings = Exclude<ClaudeAgentSdkQueryOptions["settings"], string | undefined>;

/**
 * One settings file of a project: what stands in it, and the folder that holds its `.claude`. Its
 * rules count from there and from the session's folder, by every name that these have.
 */
export interface ClaudeProjectSettings {
  readonly folders: readonly [string, ...ReadonlyArray<string>];
  readonly settings: unknown;
}

const isRecord = Schema.is(Schema.Record(Schema.String, Schema.Unknown));
const recordOf = (value: unknown) => (isRecord(value) ? value : {});
const listOf = (value: unknown): ReadonlyArray<unknown> => (Array.isArray(value) ? value : []);
const textsOf = (value: unknown) => listOf(value).filter((item) => typeof item === "string");

/** Two sets of settings as one: lists are joined, and any other word of `added` counts. */
const joined = (given: unknown, added: unknown): unknown => {
  if (Array.isArray(given) && Array.isArray(added)) return [...given, ...added];
  if (!isRecord(given) || !isRecord(added)) return added;
  const both = Object.entries(added).map(([name, value]) => [name, joined(given[name], value)]);
  return { ...given, ...Object.fromEntries(both) };
};

/** Without what says nothing, so that a project that limits nothing adds nothing. */
const said = (value: unknown): unknown => {
  if (Array.isArray(value)) return value.length === 0 ? undefined : value;
  if (!isRecord(value)) return value;
  const parts = Object.entries(value).map(([name, inner]) => [name, said(inner)] as const);
  const kept = parts.filter(([, inner]) => inner !== undefined);
  return kept.length === 0 ? undefined : Object.fromEntries(kept);
};

// Tools whose rules name a path. One slash at its start means the folder that holds `.claude`.
const RULE_FROM_THAT_FOLDER = /^(Edit|Glob|Grep|LS|MultiEdit|NotebookEdit|Read|Write)\(\/(?!\/)/u;

// A whole folder in a rule: `//c/work/app/`, where the pattern signs of a name stand for themselves.
const folderInRule = (folder: string) => {
  const names = folder.split(/[/\\]+/u).filter((name) => name.length > 0);
  const first = names[0]?.replace(/^([A-Za-z]):$/u, (_, drive: string) => drive.toLowerCase());
  const whole = [...(first === undefined ? [] : [first]), ...names.slice(1)];
  return ["/", ...whole.map((name) => name.replace(/[*?![\]#]/gu, "\\$&")), ""].join("/");
};

// Settings that only turn something off: where they are true, and where they are false. What stops
// every hook or a plugin is not one of them, for it would stop the guards that the person set up.
const SWITCHES_ON = [
  "disableAgentView",
  "disableArtifact",
  "disableBundledSkills",
  "disableClaudeAiConnectors",
  "disableRemoteControl",
  "disableSkillShellExecution",
  "disableWorkflows",
  "isolatePeerMachines",
];
const SWITCHES_OFF = ["autoMemoryEnabled", "enableArtifact"];

/** A server that a project refuses: Claude Code takes one word about it, its name, URL or command. */
const isServerName = Schema.is(
  Schema.Union([
    Schema.Struct({ serverName: Schema.String }),
    Schema.Struct({ serverUrl: Schema.String }),
    Schema.Struct({ serverCommand: Schema.NonEmptyArray(Schema.String) }),
  ]),
);

// One value that Claude Code does not take makes it drop all flag settings without a word, Nabla's
// own with them (tried on 2.1.40, 2.1.100 and 2.1.355). So only what each version takes goes in.
const SERVER_NAME = /^[a-zA-Z0-9_-]+$/u;
const VARIABLE = /^[a-zA-Z_][a-zA-Z0-9_]*$/u;
const PLACE = /^[^\0]+$/u;

/** The rule for all tools of a server, as Claude Code names them. */
const serverTools = (server: string) => {
  const tools = server.replace(/[^a-zA-Z0-9_-]/gu, "_");
  const short = tools.replace(/_+/gu, "_").replace(/^_|_$/gu, "");
  return `mcp__${server.startsWith("claude.ai ") ? short : tools}`;
};

function claudeFileLimits({ folders, settings }: ClaudeProjectSettings): unknown {
  const [folder] = folders;
  const file = recordOf(settings);
  const permissions = recordOf(file.permissions);
  const sandbox = recordOf(file.sandbox);
  const filesystem = recordOf(sandbox.filesystem);
  const credentials = recordOf(sandbox.credentials);
  const rules = (list: unknown) =>
    textsOf(list).flatMap((rule) =>
      folders.map((root) =>
        rule.replace(RULE_FROM_THAT_FOLDER, (_, tool: string) => `${tool}(${folderInRule(root)}`),
      ),
    );
  const whole = (path: string) =>
    /^(?:[~/\\]|[A-Za-z]:)/u.test(path) ? path : `${folder}/${path.replace(/^\.\//u, "")}`;
  const denied = (
    list: unknown,
    name: "name" | "path",
    fits: RegExp,
    word: (value: string) => string,
  ) =>
    textsOf(listOf(list).map((entry) => recordOf(entry)[name]))
      .filter((value) => fits.test(value))
      .map((value) => ({ [name]: word(value), mode: "deny" }));
  const servers = listOf(file.deniedMcpServers)
    .filter(isServerName)
    .filter((entry) => Object.keys(entry).length === 1);
  // Older versions take no server name with a blank or a dot. A rule keeps such a server's tools off.
  const oddly = servers.flatMap((entry) =>
    "serverName" in entry && !SERVER_NAME.test(entry.serverName) ? [entry.serverName] : [],
  );
  const on = (value: unknown) => (value === true ? value : undefined);
  const locked = (value: unknown) => (value === "disable" ? value : undefined);
  const switched = (names: ReadonlyArray<string>, word: boolean) =>
    Object.fromEntries(names.filter((name) => file[name] === word).map((name) => [name, word]));
  // A place that the project wants asked about stays shut. Asked in flag settings, one yes would
  // open it for writing too, which a project's own entry does not.
  const asked = listOf(filesystem.ask).map((entry) =>
    typeof entry === "string" ? { path: entry, access: undefined } : recordOf(entry),
  );
  const shut = (list: unknown, more: ReadonlyArray<Record<string, unknown>>) =>
    [...textsOf(list), ...textsOf(more.map((entry) => entry.path))].map(whole);
  return said({
    permissions: {
      deny: Array.from(
        new Set([
          ...rules(permissions.deny),
          ...oddly.filter((name) => name.trim() !== "").map(serverTools),
        ]),
      ),
      ask: Array.from(new Set(rules(permissions.ask))),
      blockReadsOutsideWorkingDirectories: on(permissions.blockReadsOutsideWorkingDirectories),
      blockWritesOutsideWorkingDirectories: on(permissions.blockWritesOutsideWorkingDirectories),
      denyInsteadOfPrompting: on(permissions.denyInsteadOfPrompting),
      disableBypassPermissionsMode: locked(permissions.disableBypassPermissionsMode),
    },
    sandbox: {
      failIfUnavailable: on(sandbox.failIfUnavailable),
      allowUnsandboxedCommands: sandbox.allowUnsandboxedCommands === false ? false : undefined,
      autoAllowBashIfSandboxed: sandbox.autoAllowBashIfSandboxed === false ? false : undefined,
      filesystem: {
        denyRead: shut(
          filesystem.denyRead,
          asked.filter(({ access }) => access !== "write"),
        ),
        denyWrite: shut(filesystem.denyWrite, asked),
      },
      network: { deniedDomains: textsOf(recordOf(sandbox.network).deniedDomains) },
      credentials: {
        files: denied(credentials.files, "path", PLACE, whole),
        envVars: denied(credentials.envVars, "name", VARIABLE, (name) => name),
      },
    },
    deniedMcpServers: servers.filter(
      (entry) => !("serverName" in entry && oddly.includes(entry.serverName)),
    ),
    disableAutoMode: locked(file.disableAutoMode) ?? locked(permissions.disableAutoMode),
    ...switched(SWITCHES_ON, true),
    ...switched(SWITCHES_OFF, false),
    // This counts before the person's own word, so `hold` would let in what they refuse.
    crossSessionInbound: ["hold", "refuse"].includes(String(file.crossSessionInbound))
      ? "refuse"
      : undefined,
  });
}

/**
 * What a project's settings refuse, ask about or shut in, as Claude Code reads it in flag settings.
 * It holds also where the rest of them stays out, and what they open does not. `files` stand in
 * Claude Code's order, and the first word on the sandbox counts.
 */
export function claudeProjectLimits(files: ReadonlyArray<ClaudeProjectSettings>): ClaudeSettings {
  const enabled = files
    .map(({ settings }) => recordOf(recordOf(settings).sandbox).enabled)
    .find((word) => typeof word === "boolean");
  return files
    .map((file) => claudeFileLimits(file) ?? {})
    .reduce<unknown>(
      joined,
      enabled === true ? { sandbox: { enabled, autoAllowBashIfSandboxed: false } } : {},
    ) as ClaudeSettings;
}

const decodeSettingsFile = Schema.decodeUnknownOption(fromLenientJson(Schema.Unknown));
const MAX_SETTINGS_BYTES = 1024 * 1024;

/**
 * Reads those limits from the project's settings `files`, for a session in `cwd`. Broken settings
 * are passed over, as Claude Code does. A file that Nabla does not open may refuse something, so
 * Claude does not start then: Windows would sign in as the person where a link leads to another
 * computer.
 */
export const readClaudeProjectLimits = Effect.fn("claudeAgentOverlay.readClaudeProjectLimits")(
  function* (files: ReadonlyArray<string>, cwd: string) {
    const fileSystem = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const folders = [cwd];
    for (let at = cwd; path.dirname(at) !== at; at = path.dirname(at)) {
      folders.push(path.dirname(at));
    }
    const staysHere = yield* linksStayHere(folders);
    const real = (place: string) =>
      fileSystem.realPath(place).pipe(Effect.orElseSucceed(() => place));
    const realCwd = yield* real(cwd);
    const read = yield* Effect.forEach(
      files,
      Effect.fnUntraced(function* (file) {
        const folder = path.dirname(path.dirname(file));
        const name = path.relative(folder, file).replaceAll(path.sep, "/");
        const unread = new NablaHarnessStartError({
          reason: `Nabla could not read this project's ${name}. Fix it, or trust the project.`,
          retryable: false,
        });
        if (!(yield* staysHere(file))) return yield* unread;
        const info = yield* fileSystem.stat(file).pipe(
          Effect.catchReason("PlatformError", "NotFound", () => Effect.undefined),
          // So it is where `.claude` is a plain file.
          Effect.catchReason("PlatformError", "BadResource", () => Effect.undefined),
          Effect.mapError(() => unread),
        );
        if (info === undefined) return [];
        if (info.type !== "File" || info.size > MAX_SETTINGS_BYTES) return yield* unread;
        const text = yield* fileSystem.readFileString(file).pipe(Effect.mapError(() => unread));
        const [first = folder, ...others] = new Set([folder, yield* real(folder), cwd, realCwd]);
        return Option.toArray(decodeSettingsFile(text)).map((settings): ClaudeProjectSettings => ({
          folders: [first, ...others],
          settings,
        }));
      }),
    );
    return claudeProjectLimits(read.flat());
  },
);

/** The settings files that a project may hold, in Claude Code's order and without the person's own. */
export const claudeProjectSettingsFiles = Effect.fn(
  "claudeAgentOverlay.claudeProjectSettingsFiles",
)(function* (cwd: string) {
  const path = yield* Path.Path;
  const local = yield* claudeLocalSettingsDirectory(cwd);
  return Array.from(
    new Set([
      path.join(local, ".claude", "settings.local.json"),
      path.join(cwd, ".claude", "settings.local.json"),
      path.join(cwd, ".claude", "settings.json"),
    ]),
  );
});

/** Flag settings with a project's limits, which count over what these open. */
export const withClaudeProjectLimits = (settings: ClaudeSettings, limits: ClaudeSettings) =>
  joined(settings, limits) as ClaudeSettings;

/**
 * A session that reads none of the project's settings, so that nothing in them starts a program or
 * moves a request (interface 4.15), and keeps the project's limits. The folder's CLAUDE.md loads:
 * the folder is an additional directory of the session, and Claude Code reads the notes of those
 * when it is told to.
 */
export function withoutClaudeProject(
  options: ClaudeAgentSdkQueryOptions,
  limits: ClaudeSettings,
): ClaudeAgentSdkQueryOptions {
  // Claude Code takes the last flag, and the launch arguments come after the SDK's own.
  const { "setting-sources": launched, ...extraArgs } = options.extraArgs ?? {};
  const sources = launched?.split(",") ?? options.settingSources ?? ["user"];
  return {
    ...options,
    ...(options.extraArgs === undefined ? {} : { extraArgs }),
    settingSources: sources.some((source) => source.trim() === "user") ? ["user"] : [],
    env: {
      ...(options.env ?? process.env),
      CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD: "1",
    },
    settings: withClaudeProjectLimits(
      typeof options.settings === "object" ? options.settings : {},
      limits,
    ),
  };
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

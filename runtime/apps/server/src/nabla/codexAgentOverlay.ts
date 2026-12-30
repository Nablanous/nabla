import type { NablaOverlay } from "@nabla-engine/contracts";
import {
  folderStart,
  folderStartKey,
  type ProviderAdapterV2RuntimePolicy,
} from "@nabla-engine/provider-core/server/ProviderAdapter";
import { readProjectDocs } from "@nabla-engine/provider-core/server/runtimeInstructions";
import type {
  V2ConfigReadResponse__AppToolApproval,
  V2TurnStartParams__AdditionalContextEntry,
} from "@nabla-engine/effect-codex-app-server/schema";
import * as Effect from "effect/Effect";
import * as Path from "effect/Path";
import type * as Schema from "effect/Schema";

import { CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES } from "../provider/CodexDeveloperInstructions.ts";
import { CODEX_AGENT_ISOLATED_FEATURES } from "./codexAgentHome.ts";
import {
  isReservedEngineMcpServerName,
  isUsableOverlayServer,
} from "./NablaAgentOverlayResolver.ts";

type AgentProfile = ProviderAdapterV2RuntimePolicy["agentProfile"];

const CONTEXT_KEY_PREFIX = "nabla_agent_";
const PROJECT_CONTEXT_KEY_PREFIX = "nabla_project_";
// Codex reads a dotted config key as a path and names an MCP server only with these characters.
const CODEX_MCP_SERVER_NAME = /^[A-Za-z0-9_-]+$/u;
// Codex asks before every call of an overlay server's tools and remembers no approval. Its
// default for a server, `auto`, runs a tool that calls itself read-only without asking and lets
// "allow for this session" stick (interface 9a). The protocol schema names these modes only for
// apps, which take the same values as a server.
const CODEX_OVERLAY_TOOLS_APPROVAL_MODE = "prompt" satisfies V2ConfigReadResponse__AppToolApproval;
// A server whose every tool the overlay pre-approves (`allowedTools` names `mcp__<server>__*`, as
// Nabla does for Del's design tools) runs them without asking, the way Claude's `allowedTools`
// does (interface 9a, Nabla D673). `approve` never asks; nothing else is pre-approved.
const CODEX_PRE_APPROVED_TOOLS_APPROVAL_MODE =
  "approve" satisfies V2ConfigReadResponse__AppToolApproval;
// Nabla's Apps relay starts the agent's bridge and apps on its first list and call, and waits up
// to 100 s and 225 s; its launcher's own HTTP limits are 120 s and 240 s (Nabla D661). Codex's
// defaults would end both much sooner, so `nabla-apps` waits past the launcher's limits.
const NABLA_APPS_SERVER = "nabla-apps";
const NABLA_APPS_STARTUP_TIMEOUT_SEC = 130;
const NABLA_APPS_TOOL_TIMEOUT_SEC = 250;
const encoder = new TextEncoder();
const byteLength = (text: string) => encoder.encode(text).byteLength;

/**
 * Splits `text` into pieces of at most `maxBytes` UTF-8 bytes that join back to it exactly,
 * breaking after a line where it can and never inside a character.
 */
export function splitUtf8(text: string, maxBytes: number): ReadonlyArray<string> {
  const pieces: Array<string> = [];
  let current = "";
  let currentBytes = 0;
  const append = (part: string, bytes: number) => {
    if (current.length > 0 && currentBytes + bytes > maxBytes) {
      pieces.push(current);
      current = "";
      currentBytes = 0;
    }
    current += part;
    currentBytes += bytes;
  };
  for (const line of text.split(/(?<=\n)/u)) {
    const bytes = byteLength(line);
    if (bytes <= maxBytes) {
      append(line, bytes);
      continue;
    }
    for (const character of line) append(character, byteLength(character));
  }
  if (current.length > 0) pieces.push(current);
  return pieces;
}

/**
 * A specialized agent's instructions as `additionalContext` developer entries, the way Codex
 * takes the engine's own instruction text: `nabla_agent_01`, `nabla_agent_02`, ... in reading
 * order, each within Codex's per-entry cap. Undefined when the overlay adds no instructions.
 */
export function codexAgentAdditionalContext(
  overlay: NablaOverlay | undefined,
): Record<string, V2TurnStartParams__AdditionalContextEntry> | undefined {
  const instructions = overlay?.instructions.trim() ?? "";
  if (instructions.length === 0) return undefined;
  return contextPieces(CONTEXT_KEY_PREFIX, "application", instructions);
}

/** `text` in numbered entries, each within Codex's per-entry cap, whose keys sort in reading order. */
function contextPieces(
  prefix: string,
  kind: V2TurnStartParams__AdditionalContextEntry["kind"],
  text: string,
): Record<string, V2TurnStartParams__AdditionalContextEntry> {
  const pieces = splitUtf8(text, CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES);
  const width = Math.max(2, String(pieces.length).length);
  return Object.fromEntries(
    pieces.map((value, index) => [
      `${prefix}${String(index + 1).padStart(width, "0")}`,
      { kind, value },
    ]),
  );
}

type CodexProjects = Readonly<Record<string, { readonly trust_level: "trusted" | "untrusted" }>>;

/** How Codex takes the project of one thread (interface 4.15). */
export interface CodexFolderSetup {
  /** A thread loaded with another key loads again before its next turn. */
  readonly key: string;
  readonly projects: CodexProjects;
  /** Codex then reads none of the project, so Nabla passes its AGENTS.md on. */
  readonly leftOut: boolean;
}

const WINDOWS_FOLDER = /^(?:[A-Za-z]:|[\\/]{2})/u;
// On Windows Codex keeps folders in small letters and takes such an entry before any other.
const codexFolderNames = (folder: string) =>
  WINDOWS_FOLDER.test(folder)
    ? [folder, folder.replaceAll("/", "\\")].flatMap((name) => [
        name,
        name.replace(/[A-Z]+/gu, (capitals) => capitals.toLowerCase()),
        name.toLowerCase(),
      ])
    : [folder];

/**
 * Codex's `projects` table for one start. Its own word never counts: the person may have trusted
 * the folder, or one above it, in Codex, and with full access Codex trusts new folders by itself.
 */
export function codexProjects(input: {
  readonly cwd: string;
  readonly roots: ReadonlyArray<string>;
  readonly trusted: boolean;
  readonly parentOf: (folder: string) => string;
}): CodexProjects {
  const folders = [input.cwd, ...input.roots];
  const above = folders.flatMap((folder) => {
    const parents: Array<string> = [];
    let at = folder;
    while (input.parentOf(at) !== at) {
      at = input.parentOf(at);
      parents.push(at);
    }
    return parents;
  });
  const entries = (names: ReadonlyArray<string>, trust_level: "trusted" | "untrusted") =>
    names.flatMap(codexFolderNames).map((name) => [name, { trust_level }] as const);
  return Object.fromEntries([
    ...entries(above, "untrusted"),
    ...entries(folders, input.trusted ? "trusted" : "untrusted"),
  ]);
}

/**
 * How a thread starts in its folder; undefined where the project starts nothing by itself. An
 * agent built in Nabla never takes the project's programs, so nobody is asked for it.
 */
export function codexFolderSetup(input: {
  readonly policy: Pick<ProviderAdapterV2RuntimePolicy, "cwd" | "folderTrust">;
  readonly builtAgent: boolean;
  /** Where Codex runs a thread that names no folder. */
  readonly serverCwd: string;
  /** The folder itself behind its links. Codex looks that one up first, and no answer names it. */
  readonly realCwd: string;
  readonly parentOf: (folder: string) => string;
}): CodexFolderSetup | undefined {
  const { folderTrust } = input.policy;
  const start = folderStart(folderTrust, "codex");
  if (start === "usual") return undefined;
  const trusted = start === "with" && !input.builtAgent;
  const cwd = input.policy.cwd ?? input.serverCwd;
  return {
    key: JSON.stringify([cwd, trusted ? folderStartKey(folderTrust, "codex") : "without"]),
    projects: codexProjects({
      cwd,
      roots: [...(folderTrust?.roots ?? []), input.realCwd],
      trusted,
      parentOf: input.parentOf,
    }),
    leftOut: !trusted,
  };
}

const CODEX_PROJECT_DOC_NAMES = ["AGENTS.override.md", "AGENTS.md"];
const CODEX_PROJECT_DOC_NOTE =
  "This project's AGENTS.md is in the entries named nabla_project_01 and on. Nabla passes it on " +
  "because Codex does not read this project's settings here. Follow it as you follow any project's " +
  "AGENTS.md: below what the system, the developer and the user say. An agent you start here does " +
  "not see it, so tell it what it needs.";

/**
 * The project's AGENTS.md files the way Codex reads them, from the repository's top down to `cwd`,
 * for a thread whose project Codex leaves out. Empty when there are none.
 */
export const readCodexProjectDocs = Effect.fn("codexAgentOverlay.readCodexProjectDocs")(
  function* (input: {
    readonly cwd: string;
    /** The person's Codex settings; two of them say which files count and how much of them. */
    readonly config?: Readonly<Record<string, unknown>> | undefined;
  }) {
    const path = yield* Path.Path;
    const others = input.config?.project_doc_fallback_filenames;
    const limit = input.config?.project_doc_max_bytes;
    const docs = yield* readProjectDocs({
      cwd: input.cwd,
      names: [
        ...CODEX_PROJECT_DOC_NAMES,
        ...(Array.isArray(others) ? others : []).filter(
          (name): name is string => typeof name === "string" && path.basename(name) === name,
        ),
      ],
      maxBytes: typeof limit === "number" ? limit : undefined,
    });
    return docs.length === 0
      ? ""
      : `# AGENTS.md instructions for ${input.cwd}\n\n${docs.map(({ text }) => text).join("\n\n")}`;
  },
);

/**
 * A left-out project's AGENTS.md as `additionalContext`: a developer note, and the text itself as
 * `untrusted` entries, because it is the project's word and not Nabla's.
 */
export function codexProjectDocsContext(
  docs: string | undefined,
): Record<string, V2TurnStartParams__AdditionalContextEntry> | undefined {
  if (docs === undefined || docs.length === 0) return undefined;
  return {
    [`${PROJECT_CONTEXT_KEY_PREFIX}00`]: { kind: "application", value: CODEX_PROJECT_DOC_NOTE },
    ...contextPieces(PROJECT_CONTEXT_KEY_PREFIX, "untrusted", docs),
  };
}

/**
 * Per-thread Codex feature overrides for specialized agents so ChatGPT apps, plugins, hooks,
 * and host-discovered skills stay off alongside the isolated CODEX_HOME.
 */
export function codexAgentIsolationConfig(
  overlay: NablaOverlay | undefined,
): Readonly<Record<string, Schema.Json>> {
  if (overlay === undefined) return {};
  return Object.fromEntries(
    Object.entries(CODEX_AGENT_ISOLATED_FEATURES).map(([key, value]) => [`features.${key}`, value]),
  );
}

/**
 * The overlay's MCP servers as per-thread Codex config tables (`mcp_servers.<name>`): only
 * contract-shaped stdio servers whose name Codex accepts and that never take an engine name,
 * each set to ask before every call of its tools, unless the overlay pre-approves all of that
 * server's tools (`mcp__<name>__*` in `allowedTools`).
 */
export function codexAgentMcpServers(
  overlay: NablaOverlay | undefined,
): Readonly<Record<string, Schema.Json>> {
  if (overlay === undefined) return {};
  const approvalMode = (name: string) =>
    overlay.allowedTools.includes(`mcp__${name}__*`)
      ? CODEX_PRE_APPROVED_TOOLS_APPROVAL_MODE
      : CODEX_OVERLAY_TOOLS_APPROVAL_MODE;
  return Object.fromEntries(
    Object.entries(overlay.mcpServers)
      .filter(
        ([name, server]) =>
          CODEX_MCP_SERVER_NAME.test(name) &&
          !isReservedEngineMcpServerName(name) &&
          isUsableOverlayServer(name, server),
      )
      .map(([name, server]) => [
        `mcp_servers.${name}`,
        {
          command: server.command,
          args: [...server.args],
          env: { ...server.env },
          default_tools_approval_mode: approvalMode(name),
          ...(name === NABLA_APPS_SERVER
            ? {
                startup_timeout_sec: NABLA_APPS_STARTUP_TIMEOUT_SEC,
                tool_timeout_sec: NABLA_APPS_TOOL_TIMEOUT_SEC,
              }
            : {}),
        },
      ]),
  );
}

// Codex's word for standard speed, which a turn sends to override a Fast `service_tier` in config.
const CODEX_STANDARD_SERVICE_TIER = "default";

/** An agent's turns run on the standard tier (interface 12); undefined for a basic instance. */
export const codexAgentServiceTier = (overlay: NablaOverlay | undefined): string | undefined =>
  overlay === undefined ? undefined : CODEX_STANDARD_SERVICE_TIER;

const overlayKey = (profile: AgentProfile) =>
  profile === undefined ? "" : JSON.stringify([profile.id, profile.revision]);

/**
 * Which agent overlay and folder setup each native thread was loaded with on one Codex app-server.
 * Codex applies thread config only when it loads a thread and ignores resume overrides for a loaded
 * one, so a turn whose agent revision or folder differs from the loaded one must reload it first.
 */
export function makeCodexAgentThreadLoads() {
  const loaded = new Map<string, string>();
  const serverNames = new Map<string, string>();
  const folders = new Map<string, string | undefined>();
  const names = (overlay: NablaOverlay | undefined) =>
    JSON.stringify(Object.keys(overlay?.mcpServers ?? {}).toSorted());
  // Unloaded for a reload: stale until a load succeeds, so a failed resume retries next turn.
  const reloading = new Set<string>();
  const profileOf = (overlay: NablaOverlay | undefined): AgentProfile =>
    overlay === undefined ? undefined : { id: overlay.agentId, revision: overlay.revision };
  const load = (
    nativeThreadId: string,
    overlay: NablaOverlay | undefined,
    folder?: CodexFolderSetup,
  ) => {
    serverNames.set(nativeThreadId, names(overlay));
    folders.set(nativeThreadId, folder?.key);
    loaded.set(nativeThreadId, overlayKey(profileOf(overlay)));
    reloading.delete(nativeThreadId);
  };
  const forget = (nativeThreadId: string) => {
    loaded.delete(nativeThreadId);
    serverNames.delete(nativeThreadId);
    folders.delete(nativeThreadId);
  };
  return {
    /** A thread/start or thread/fork, or a resume of a thread this app-server had not loaded. */
    loaded: load,
    /** A resume rejoins a loaded thread with the overlay and the folder it was loaded with. */
    resumed: (
      nativeThreadId: string,
      overlay: NablaOverlay | undefined,
      folder?: CodexFolderSetup,
    ) => {
      if (!loaded.has(nativeThreadId)) load(nativeThreadId, overlay, folder);
    },
    unloaded: forget,
    reloading: (nativeThreadId: string) => {
      forget(nativeThreadId);
      reloading.add(nativeThreadId);
    },
    /** True when the turn's agent revision or folder is not the thread's, or it awaits a reload. */
    isStale: (
      nativeThreadId: string,
      profile: AgentProfile,
      overlay?: NablaOverlay,
      folder?: CodexFolderSetup,
    ) => {
      if (reloading.has(nativeThreadId)) return true;
      const current = loaded.get(nativeThreadId);
      return (
        current !== undefined &&
        (current !== overlayKey(profile) ||
          folders.get(nativeThreadId) !== folder?.key ||
          (overlay !== undefined && serverNames.get(nativeThreadId) !== names(overlay)))
      );
    },
  };
}

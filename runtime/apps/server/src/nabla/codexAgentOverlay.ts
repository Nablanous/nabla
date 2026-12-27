import type { NablaOverlay } from "@nabla-engine/contracts";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import type {
  V2ConfigReadResponse__AppToolApproval,
  V2TurnStartParams__AdditionalContextEntry,
} from "@nabla-engine/effect-codex-app-server/schema";
import type * as Schema from "effect/Schema";

import { CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES } from "../provider/CodexDeveloperInstructions.ts";
import { CODEX_AGENT_ISOLATED_FEATURES } from "./codexAgentHome.ts";
import {
  isReservedEngineMcpServerName,
  isUsableOverlayServer,
} from "./NablaAgentOverlayResolver.ts";

type AgentProfile = ProviderAdapter.ProviderAdapterV2RuntimePolicy["agentProfile"];

const CONTEXT_KEY_PREFIX = "nabla_agent_";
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
  const pieces = splitUtf8(instructions, CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES);
  // Keys sort in reading order however many pieces there are.
  const width = Math.max(2, String(pieces.length).length);
  return Object.fromEntries(
    pieces.map((value, index) => [
      `${CONTEXT_KEY_PREFIX}${String(index + 1).padStart(width, "0")}`,
      { kind: "application" as const, value },
    ]),
  );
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
 * Which agent overlay each native thread was loaded with on one Codex app-server. Codex applies
 * thread config only when it loads a thread and ignores resume overrides for a loaded one, so a
 * turn whose agent revision differs from the loaded one must reload the thread first.
 */
export function makeCodexAgentThreadLoads() {
  const loaded = new Map<string, string>();
  const serverNames = new Map<string, string>();
  const names = (overlay: NablaOverlay | undefined) =>
    JSON.stringify(Object.keys(overlay?.mcpServers ?? {}).toSorted());
  // Unloaded for a reload: stale until a load succeeds, so a failed resume retries next turn.
  const reloading = new Set<string>();
  const profileOf = (overlay: NablaOverlay | undefined): AgentProfile =>
    overlay === undefined ? undefined : { id: overlay.agentId, revision: overlay.revision };
  const load = (nativeThreadId: string, overlay: NablaOverlay | undefined) => {
    serverNames.set(nativeThreadId, names(overlay));
    loaded.set(nativeThreadId, overlayKey(profileOf(overlay)));
    reloading.delete(nativeThreadId);
  };
  return {
    /** A thread/start or thread/fork, or a resume of a thread this app-server had not loaded. */
    loaded: load,
    /** A resume rejoins a loaded thread with the overlay it was loaded with. */
    resumed: (nativeThreadId: string, overlay: NablaOverlay | undefined) => {
      if (!loaded.has(nativeThreadId)) load(nativeThreadId, overlay);
    },
    unloaded: (nativeThreadId: string) => {
      loaded.delete(nativeThreadId);
      serverNames.delete(nativeThreadId);
    },
    reloading: (nativeThreadId: string) => {
      loaded.delete(nativeThreadId);
      serverNames.delete(nativeThreadId);
      reloading.add(nativeThreadId);
    },
    /** True when the thread holds another agent revision than the turn's, or awaits a reload. */
    isStale: (nativeThreadId: string, profile: AgentProfile, overlay?: NablaOverlay) => {
      if (reloading.has(nativeThreadId)) return true;
      const current = loaded.get(nativeThreadId);
      return (
        current !== undefined &&
        (current !== overlayKey(profile) ||
          (overlay !== undefined && serverNames.get(nativeThreadId) !== names(overlay)))
      );
    },
  };
}

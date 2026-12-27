import type { NablaOverlay } from "@nabla-engine/contracts";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";

import { isReservedEngineMcpServerName } from "./NablaAgentOverlayResolver.ts";

/** What a start shows when an Antigravity release cannot take the agent's instructions. */
export const ANTIGRAVITY_OVERLAY_NOT_CARRIED =
  "This Antigravity release cannot take a Nabla agent's instructions, so Nabla did not start the agent. Update Antigravity, then send the message again.";

/**
 * Why an overlay cannot run on Antigravity, or undefined when it can. An ACP session takes no tool
 * deny list, so an overlay that withholds tools fails closed instead of running wider (interface 9).
 */
export function antigravityOverlayRefusal(overlay: NablaOverlay | undefined): string | undefined {
  if (overlay === undefined || overlay.disallowedTools.length === 0) return undefined;
  return `Antigravity cannot keep ${overlay.disallowedTools.join(", ")} from this agent, so Nabla did not start it.`;
}

/** The agent's instructions after the engine's own appended text. */
export function antigravitySystemPromptAppend(
  base: string,
  overlay: NablaOverlay | undefined,
): string {
  const instructions = overlay?.instructions.trim() ?? "";
  return instructions.length === 0 ? base : `${base}\n\n${instructions}`;
}

/** Whether the agent's turns depend on the session's system prompt carrying its instructions. */
export const overlayNeedsSystemPrompt = (overlay: NablaOverlay | undefined): boolean =>
  (overlay?.instructions.trim().length ?? 0) > 0;

/** The overlay's stdio servers as ACP servers, never under an engine or live-install name. */
export function antigravityOverlayMcpServers(
  overlay: NablaOverlay | undefined,
): ReadonlyArray<EffectAcpSchema.McpServer> {
  if (overlay === undefined) return [];
  return Object.entries(overlay.mcpServers)
    .filter(([name]) => !isReservedEngineMcpServerName(name))
    .map(([name, server]) => ({
      name,
      command: server.command,
      args: [...server.args],
      env: Object.entries(server.env).map(([key, value]) => ({ name: key, value })),
    }));
}

interface McpServerLists {
  readonly mcpServers?: ReadonlyArray<EffectAcpSchema.McpServer> | undefined;
  readonly acpMcpServers?: ReadonlyArray<EffectAcpSchema.McpServer> | undefined;
  readonly httpMcpServers?: ReadonlyArray<EffectAcpSchema.McpServer> | undefined;
}

/**
 * The lists with the overlay's servers beside the engine's. A session takes one list: the ACP or
 * HTTP one when the agent offers that and it is not empty, else the stdio one, so the servers join
 * every list it could take and no empty list is filled.
 */
export function withAntigravityOverlayServers<Lists extends McpServerLists>(
  lists: Lists,
  servers: ReadonlyArray<EffectAcpSchema.McpServer>,
): Lists {
  if (servers.length === 0) return lists;
  const joined = (list: ReadonlyArray<EffectAcpSchema.McpServer> | undefined) =>
    list !== undefined && list.length > 0 ? [...list, ...servers] : list;
  return {
    ...lists,
    mcpServers: [...(lists.mcpServers ?? []), ...servers],
    ...(lists.acpMcpServers === undefined ? {} : { acpMcpServers: joined(lists.acpMcpServers) }),
    ...(lists.httpMcpServers === undefined ? {} : { httpMcpServers: joined(lists.httpMcpServers) }),
  };
}

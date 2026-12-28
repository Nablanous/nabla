import type { NablaOverlay } from "@nabla-engine/contracts";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import { overlayMcpServers } from "@nabla-engine/provider-acp/server/AcpSessionRuntime";

import { isReservedEngineMcpServerName } from "./NablaAgentOverlayResolver.ts";

export { withOverlayServers as withAntigravityOverlayServers } from "@nabla-engine/provider-acp/server/AcpSessionRuntime";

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
  return overlayMcpServers(overlay).filter(({ name }) => !isReservedEngineMcpServerName(name));
}

import {
  isNablaInstanceId,
  type ModelSelection,
  type NablaEngineAgent,
  type ProviderInstanceId,
} from "@nabla-engine/contracts";

import type { ProviderInstanceEntry } from "../providerInstances";
import { nablaAgentNameForInstance } from "./agentNames";

const DEL_AGENT_ID = "del";

/**
 * O14: Del runs on a fixed OpenRouter Luna model through the Codex relay, with no user-facing
 * model or effort override in Nabla Chat or Agent Hub.
 */
export function isFixedNablaAgent(agent: NablaEngineAgent | null | undefined): boolean {
  return agent != null && agent.builtIn && agent.agentId === DEL_AGENT_ID;
}

/**
 * Resolves the human-readable agent/provider name for Nabla's `Message <Agent>` placeholder.
 * Specialized Nabla agents (including Del) show their agent name; default Claude shows "Claude Code";
 * every other provider or custom instance shows its display name.
 */
function resolveNablaComposerAgentName(input: {
  readonly nablaAgent: Pick<NablaEngineAgent, "name" | "agentId"> | null;
  readonly selectedInstanceId: ProviderInstanceId;
  readonly selectedProviderEntry: Pick<
    ProviderInstanceEntry,
    "driverKind" | "displayName" | "isDefault"
  > | null;
}): string | null {
  if (input.nablaAgent !== null) {
    return input.nablaAgent.name.trim() || input.nablaAgent.agentId;
  }
  if (isNablaInstanceId(input.selectedInstanceId)) {
    return nablaAgentNameForInstance(input.selectedInstanceId, input.selectedProviderEntry);
  }
  const entry = input.selectedProviderEntry;
  if (!entry) return null;
  if (entry.driverKind === "claudeAgent" && entry.isDefault && entry.displayName === "Claude") {
    return "Claude Code";
  }
  return entry.displayName.trim() || null;
}

/** Nabla's idle composer placeholder when an agent or provider is ready. */
export function resolveNablaComposerPlaceholder(input: {
  readonly nablaAgent: Pick<NablaEngineAgent, "name" | "agentId"> | null;
  readonly selectedInstanceId: ProviderInstanceId;
  readonly selectedProviderEntry: Pick<
    ProviderInstanceEntry,
    "driverKind" | "displayName" | "isDefault"
  > | null;
  readonly multipleModelSelections: ReadonlyArray<ModelSelection> | null;
}): string {
  if (input.multipleModelSelections !== null && input.multipleModelSelections.length > 1) {
    return "Message selected models";
  }
  const name = resolveNablaComposerAgentName(input);
  return name ? `Message ${name}` : "Message";
}

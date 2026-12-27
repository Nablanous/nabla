import type { V2TurnStartParams__AdditionalContextEntry } from "@nabla-engine/effect-codex-app-server/schema";
import {
  buildRuntimeInstructions,
  nablaMemoryInstructions,
} from "@nabla-engine/provider-core/server/runtimeInstructions";

import {
  NABLAENGINE_BROWSER_TOOL_INSTRUCTIONS,
  NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS,
  NABLAENGINE_ORCHESTRATION_SECTIONS,
} from "@nabla-engine/provider-core/server/orchestrationInstructions";

import { CODEX_COMPUTER_USE_INSTRUCTIONS } from "../nabla/codexBrowserTools.ts";

/** Codex silently truncates additionalContext values over 1,000 tokens, counted as UTF-8 bytes / 4. */
export const CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES = 4_000;

export interface EngineToolAvailability {
  readonly browser: boolean;
  readonly device: boolean;
  /** Nabla: the session is linked to Nabla, whose memory tools it can call. */
  readonly memory?: boolean;
  /** Nabla: omit memory write/forget advice in read-only mode (e.g. Plan mode). */
  readonly memoryReadOnly?: boolean;
}

const normalizeAvailability = (
  availability: boolean | EngineToolAvailability,
): EngineToolAvailability =>
  typeof availability === "boolean" ? { browser: availability, device: false } : availability;

/** Instructions for unavailable tools would steer the model away from its remaining automation. */
const toolInstructions = (availability: boolean | EngineToolAvailability): string => {
  const tools = normalizeAvailability(availability);
  return [
    tools.browser
      ? `${NABLAENGINE_BROWSER_TOOL_INSTRUCTIONS.trimEnd()} ${CODEX_COMPUTER_USE_INSTRUCTIONS}\n`
      : "",
    tools.device ? NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS : "",
  ]
    .filter(Boolean)
    .join("\n\n");
};

export interface CodexRuntimeInfo {
  readonly model: string;
  readonly modelName?: string | undefined;
  readonly reasoningEffort?: string | undefined;
}

/** Keep this outside collaboration mode; model-catalog mode text overrides client developer_instructions. */
export function buildCodexAdditionalContext(
  runtime: CodexRuntimeInfo,
  toolsAvailable: boolean | EngineToolAvailability = true,
): Record<string, V2TurnStartParams__AdditionalContextEntry> {
  const tools = toolInstructions(toolsAvailable);
  // Split values to fit per-entry caps; number keys because Codex emits them in key order.
  return {
    ...Object.fromEntries(
      NABLAENGINE_ORCHESTRATION_SECTIONS.map((section, index) => [
        `nabla_engine_orchestration_${String(index + 1).padStart(2, "0")}`,
        { kind: "application" as const, value: section },
      ]),
    ),
    nabla_engine_runtime: {
      kind: "application",
      value: buildRuntimeInstructions({ harness: "Codex", ...runtime }),
    },
    ...(tools ? { nabla_engine_tools: { kind: "application", value: tools } } : {}),
    ...(typeof toolsAvailable !== "boolean" && toolsAvailable.memory === true
      ? {
          nabla_engine_memory: {
            kind: "application",
            value: nablaMemoryInstructions({ readOnly: toolsAvailable.memoryReadOnly === true }),
          },
        }
      : {}),
  };
}

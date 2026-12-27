import {
  isNablaInstanceId,
  type NablaEngineAgent,
  type ProviderInstanceId,
  type ProviderOptionSelection,
  type RuntimeMode,
} from "@nabla-engine/contracts";

import type { ModelEsque } from "../components/chat/providerIconUtils";
import { useStableCallback } from "../hooks/useStableCallback";
import type { ProviderInstanceEntry } from "../providerInstances";
import { agentPickModes, agentPickSelection, selectedAgent } from "./agentPicker.logic";

// The mode each composer had before its first agent, which a basic pick restores. A reload forgets
// it, and the project's default mode stands in.
const modeBeforeAgentByComposer = new Map<string, RuntimeMode>();

/**
 * The composer's model pick with Nabla's agents in it (interface 12). An agent selects its
 * instance on its bound model with its effort and standard speed, and lowers the mode to its
 * ceiling; a basic model picked while an agent is selected leaves the agent for the mode from
 * before it. A pick the composer refuses changes neither the mode nor that memory.
 */
export function useNablaAgentPick(input: {
  /** Names the composer, so each thread and draft keeps its own mode from before an agent. */
  readonly composerKey: string;
  readonly agents: ReadonlyArray<NablaEngineAgent>;
  readonly selectedInstanceId: ProviderInstanceId;
  readonly instanceEntries: ReadonlyArray<ProviderInstanceEntry>;
  readonly modelOptionsByInstance: ReadonlyMap<ProviderInstanceId, ReadonlyArray<ModelEsque>>;
  readonly runtimeMode: RuntimeMode;
  readonly runtimeModes: ReadonlyArray<RuntimeMode>;
  /** The project's default mode, restored when the mode before the agent is not known. */
  readonly defaultRuntimeMode: RuntimeMode | undefined;
  /** The composer's own pick; false when it refused it. */
  readonly onProviderModelSelect: (
    instanceId: ProviderInstanceId,
    model: string,
    options?: {
      readonly focusComposer?: boolean;
      readonly modelOptions?: ReadonlyArray<ProviderOptionSelection>;
    },
  ) => boolean;
  readonly onRuntimeModeChange: (mode: RuntimeMode) => void;
}) {
  return useStableCallback(
    (
      instanceId: ProviderInstanceId,
      model: string,
      options?: { readonly focusComposer?: boolean },
    ): void => {
      const agent = selectedAgent(input.agents, instanceId);
      // An agent the engine no longer lists has no ceiling to hold the mode to.
      if (agent === null && isNablaInstanceId(instanceId)) return;
      const from = input.selectedInstanceId;
      if (agent === null && !isNablaInstanceId(from)) {
        input.onProviderModelSelect(instanceId, model, options);
        return;
      }
      const selectAgent = (picked: NablaEngineAgent) => {
        const entry = input.instanceEntries.find(
          (candidate) => candidate.instanceId === picked.instanceId,
        );
        if (entry === undefined) return false;
        const selection = agentPickSelection(
          picked,
          entry,
          input.modelOptionsByInstance.get(picked.instanceId) ?? [],
        );
        return input.onProviderModelSelect(picked.instanceId, selection.model, {
          ...options,
          modelOptions: selection.modelOptions,
        });
      };
      const applied =
        agent === null
          ? input.onProviderModelSelect(instanceId, model, options)
          : selectAgent(agent);
      if (!applied) return;
      const next = agentPickModes({
        from,
        to: agent,
        runtimeMode: input.runtimeMode,
        runtimeModes: input.runtimeModes,
        remembered: modeBeforeAgentByComposer.get(input.composerKey),
        defaultRuntimeMode: input.defaultRuntimeMode,
      });
      if (next.remembered === undefined) modeBeforeAgentByComposer.delete(input.composerKey);
      else modeBeforeAgentByComposer.set(input.composerKey, next.remembered);
      if (next.runtimeMode !== input.runtimeMode) input.onRuntimeModeChange(next.runtimeMode);
    },
  );
}

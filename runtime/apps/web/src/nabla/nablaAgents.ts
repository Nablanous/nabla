import {
  AuthOrchestrationReadScope,
  isNablaTeam,
  type EnvironmentId,
  type NablaEngineAgent,
  type NablaInstalledAgent,
  type ProviderInstanceId,
} from "@nabla-engine/contracts";
import { createNablaAgentsAtoms } from "@nabla-engine/client-runtime/state/nabla-agents";

import { connectionAtomRuntime } from "../connection/runtime";
import { useEnvironmentQuery, useEnvironmentQuerySelector } from "../state/query";
import { useEnvironmentScope } from "../state/session";
import { nablaTeamLead } from "./agentNames";
import { selectedAgent } from "./agentPicker.logic";
import { isDelAvailableNow } from "./nablaSlashCommands";

const nablaAgents = createNablaAgentsAtoms(connectionAtomRuntime);
const NO_AGENTS: ReadonlyArray<NablaEngineAgent> = [];
const NO_INSTALLED: ReadonlyArray<NablaInstalledAgent> = [];
const NO_AGENTS_BY_ENVIRONMENT: ReadonlyMap<string, ReadonlyArray<NablaEngineAgent>> = new Map();

/** An environment's `nabla.subscribeAgents` stream, for reads outside React. */
export const nablaAgentsAtom = (environmentId: EnvironmentId) =>
  nablaAgents.agents({ environmentId, input: {} });

/** Both specialized and installed base agents an environment's engine lists. */
export function useNablaAgentsSnapshot(environmentId: EnvironmentId | null): {
  readonly agents: ReadonlyArray<NablaEngineAgent>;
  readonly installed: ReadonlyArray<NablaInstalledAgent>;
} {
  const canRead = useEnvironmentScope(environmentId, AuthOrchestrationReadScope);
  const query = useEnvironmentQuery(
    environmentId === null || !canRead ? null : nablaAgentsAtom(environmentId),
  );
  return {
    agents: query.data?.agents ?? NO_AGENTS,
    installed: query.data?.installed ?? NO_INSTALLED,
  };
}

/** The specialized agents an environment's engine lists; none until it answers. */
export function useNablaAgents(
  environmentId: EnvironmentId | null,
): ReadonlyArray<NablaEngineAgent> {
  return useNablaAgentsSnapshot(environmentId).agents;
}

/** Whether Del's commands (`/del`, Chat with Del) show: the engine lists Del unrefused right now. */
export function useDelAvailable(environmentId: EnvironmentId | null): boolean {
  const canRead = useEnvironmentScope(environmentId, AuthOrchestrationReadScope);
  return useEnvironmentQuerySelector(
    environmentId === null || !canRead ? null : nablaAgentsAtom(environmentId),
    isDelAvailableNow,
  );
}

/**
 * The agent lists the sidebar's rows name agents from, by environment, read once for every row
 * (interface 12c). The agents are the engine's that serves this web: the primary environment's.
 */
export function useNablaAgentsByEnvironment(
  primaryEnvironmentId: EnvironmentId | null,
): ReadonlyMap<string, ReadonlyArray<NablaEngineAgent>> {
  const agents = useNablaAgents(primaryEnvironmentId);
  return primaryEnvironmentId === null
    ? NO_AGENTS_BY_ENVIRONMENT
    : new Map([[primaryEnvironmentId, agents]]);
}

/** The agent a selection on `instanceId` runs, if it is one of Nabla's. */
export function useSelectedNablaAgent(
  environmentId: EnvironmentId | null,
  instanceId: ProviderInstanceId | null | undefined,
) {
  const agents = useNablaAgents(environmentId);
  const agent = instanceId == null ? null : selectedAgent(agents, instanceId);
  const lead = agent && isNablaTeam(agent) ? nablaTeamLead(agent, agents) : null;
  return { agent, recipient: lead ?? agent };
}

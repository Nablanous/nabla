import { useAtomValue } from "@effect/atom-react";
import {
  AuthOrchestrationReadScope,
  isNablaTeam,
  type EnvironmentId,
  type NablaEngineAgent,
  type NablaInstalledAgent,
  type ProviderInstanceId,
} from "@nabla-engine/contracts";
import { createNablaAgentsAtoms } from "@nabla-engine/client-runtime/state/nabla-agents";
import { sessionDeniesScope } from "@nabla-engine/client-runtime/state/session";
import * as Option from "effect/Option";
import { AsyncResult, Atom } from "effect/reactivity";

import { connectionAtomRuntime } from "../connection/runtime";
import { environmentSummaries } from "../state/presentation";
import { useEnvironmentQuery, useEnvironmentQuerySelector } from "../state/query";
import { environmentSession, sessionHasScope, useEnvironmentScope } from "../state/session";
import { nablaTeamLead } from "./agentNames";
import { selectedAgent } from "./agentPicker.logic";
import { isDelAvailableNow } from "./nablaSlashCommands";

const nablaAgents = createNablaAgentsAtoms(connectionAtomRuntime);
const NO_AGENTS: ReadonlyArray<NablaEngineAgent> = [];
const NO_INSTALLED: ReadonlyArray<NablaInstalledAgent> = [];

type AgentsByEnvironment = ReadonlyMap<string, ReadonlyArray<NablaEngineAgent>>;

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

const sameLists = (left: AgentsByEnvironment, right: AgentsByEnvironment) =>
  left.size === right.size && [...left].every(([id, agents]) => right.get(id) === agents);

/**
 * Every connected computer's list. One that goes quiet keeps the last list it gave, as its threads
 * stay in the sidebar too. One that refuses the read, or whose engine lists no agents, has none.
 */
export const nablaAgentsByEnvironmentAtom = Atom.make((get): AgentsByEnvironment => {
  const previous = Option.getOrNull(get.self<AgentsByEnvironment>());
  const next = new Map<string, ReadonlyArray<NablaEngineAgent>>();
  for (const environmentId of get(environmentSummaries.environmentIdsAtom)) {
    const session = get(environmentSession.sessionStateAtom(environmentId));
    if (sessionDeniesScope(session, AuthOrchestrationReadScope)) continue;
    const snapshot = sessionHasScope(session, AuthOrchestrationReadScope)
      ? AsyncResult.getOrElse(get(nablaAgentsAtom(environmentId)), () => null)
      : null;
    const agents = snapshot?.agents ?? previous?.get(environmentId);
    if (agents !== undefined) next.set(environmentId, agents);
  }
  return previous !== null && sameLists(previous, next) ? previous : next;
}).pipe(Atom.withLabel("web-nabla-agents-by-environment"));

/**
 * The agent lists the sidebar's rows name agents from, by environment, read once for every row
 * (interface 12c): a thread of another computer runs that computer's agents.
 */
export const useNablaAgentsByEnvironment = (): AgentsByEnvironment =>
  useAtomValue(nablaAgentsByEnvironmentAtom);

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

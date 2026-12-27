import { Atom } from "effect/reactivity";

import { primaryEnvironmentIdAtom } from "../state/primaryEnvironment";
import { environmentServerConfigsAtom } from "../state/server";
import { environmentShell } from "../state/shell";
import { nablaAgentsAtom } from "./nablaAgents";
import type { NablaAgentOpenContext } from "./openAgent.logic";

/** Null until the primary environment's projects, providers and agent list have all loaded. */
export const openContextAtom = Atom.make((get): NablaAgentOpenContext | null => {
  const environmentId = get(primaryEnvironmentIdAtom);
  if (environmentId === null || get(environmentShell.statusAtom(environmentId)) !== "live") {
    return null;
  }
  const config = get(environmentServerConfigsAtom).get(environmentId);
  const agents = get(nablaAgentsAtom(environmentId));
  if (config === undefined || agents._tag === "Initial") return null;
  return {
    agents: agents._tag === "Success" ? agents.value.agents : [],
    providers: config.providers,
    settings: config.settings,
  };
}).pipe(Atom.withLabel("web-nabla-open-agent-context"));

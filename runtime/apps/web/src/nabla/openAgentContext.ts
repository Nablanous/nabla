import type { EnvironmentId } from "@nabla-engine/contracts";
import { Atom } from "effect/reactivity";

import { primaryEnvironmentIdAtom } from "../state/primaryEnvironment";
import { environmentServerConfigsAtom } from "../state/server";
import { environmentShell } from "../state/shell";
import { nablaAgentsAtom } from "./nablaAgents";
import type { NablaAgentOpenContext } from "./openAgent.logic";

/** Null until an environment's projects, providers and agent list have all loaded. */
export const openContextIn = Atom.family((environmentId: EnvironmentId) =>
  Atom.make((get): NablaAgentOpenContext | null => {
    if (get(environmentShell.statusAtom(environmentId)) !== "live") return null;
    const config = get(environmentServerConfigsAtom).get(environmentId);
    const agents = get(nablaAgentsAtom(environmentId));
    if (config === undefined || agents._tag === "Initial") return null;
    return {
      agents: agents._tag === "Success" ? agents.value.agents : [],
      providers: config.providers,
      settings: config.settings,
    };
  }).pipe(Atom.withLabel(`web-nabla-open-agent-context:${environmentId}`)),
);

/** The primary environment's. */
export const openContextAtom = Atom.make((get): NablaAgentOpenContext | null => {
  const environmentId = get(primaryEnvironmentIdAtom);
  return environmentId === null ? null : get(openContextIn(environmentId));
}).pipe(Atom.withLabel("web-nabla-open-agent-context"));

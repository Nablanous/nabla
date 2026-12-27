import { WS_METHODS } from "@nabla-engine/contracts";
import type { Atom } from "effect/reactivity";

import type { EnvironmentRegistry } from "../connection/registry.ts";
import { createEnvironmentRpcSubscriptionAtomFamily } from "./runtime.ts";

/** Per environment: the specialized agents its engine holds, as `nabla.subscribeAgents` streams. */
export function createNablaAgentsAtoms<R, E>(
  runtime: Atom.AtomRuntime<EnvironmentRegistry | R, E>,
) {
  return {
    agents: createEnvironmentRpcSubscriptionAtomFamily(runtime, {
      label: "environment-data:nabla:agents",
      tag: WS_METHODS.nablaSubscribeAgents,
    }),
  };
}

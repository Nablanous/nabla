import { Atom } from "effect/reactivity";

import { appAtomRegistry } from "../rpc/atomRegistry";

/**
 * An agent the Chat was asked for and has not opened yet; `wanted` turns false once a newer request
 * replaces it. The landing waits meanwhile: the draft it starts by itself runs on the default
 * provider, so the person would write to somebody other than the agent they picked.
 */
export const agentOpeningAtom = Atom.make<{ readonly wanted: () => boolean } | null>(null).pipe(
  Atom.keepAlive,
  Atom.withLabel("nabla:agent-opening"),
);

/** Keeps the landing waiting until the agent has opened, or the Chat has said why it cannot. */
export function noteAgentOpening(wanted: () => boolean, opened: Promise<void>): void {
  const opening = { wanted };
  appAtomRegistry.set(agentOpeningAtom, opening);
  void opened.finally(() => {
    if (appAtomRegistry.get(agentOpeningAtom) === opening) {
      appAtomRegistry.set(agentOpeningAtom, null);
    }
  });
}

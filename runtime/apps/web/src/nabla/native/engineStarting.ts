import { useAtomValue } from "@effect/atom-react";
import type { EnvironmentId } from "@nabla-engine/contracts";
import { Atom } from "effect/reactivity";

import { primaryHeldAtom } from "../../connection/platform";
import { useEnvironmentStateHeldFor } from "../../hooks/useEnvironmentDisconnectDelay";
import { appAtomRegistry } from "../../rpc/atomRegistry";
import { primaryEnvironmentIdAtom } from "../../state/primaryEnvironment";

const startingEngineIdAtom = Atom.make((get) =>
  get(primaryHeldAtom) ? get(primaryEnvironmentIdAtom) : null,
).pipe(Atom.withLabel("nabla:starting-engine-id"));

const sendTriedAtom = Atom.make(false).pipe(
  Atom.keepAlive,
  Atom.withLabel("nabla:starting-engine-send-tried"),
);

/**
 * Whether this is the page's own engine, drawn from memory, and it has not answered since the page
 * opened (D783). It is on its way then, not lost.
 */
export function useEngineStarting(environmentId: EnvironmentId | null): boolean {
  const starting = useAtomValue(startingEngineIdAtom);
  return environmentId !== null && starting === environmentId;
}

/** A message could not go out because the engine still starts: the chat says so from now on. */
export function noteSendWhileStarting(): void {
  appAtomRegistry.set(sendTriedAtom, true);
}

/** Whether a chat on a starting engine should say so: after `graceMs`, or once a send was tried. */
export function useEngineStartingNote(
  environmentId: EnvironmentId | null,
  graceMs: number,
): boolean {
  const starting = useEngineStarting(environmentId);
  const held = useEnvironmentStateHeldFor(starting ? environmentId : null, graceMs);
  const sendTried = useAtomValue(sendTriedAtom);
  return starting && (held || sendTried);
}

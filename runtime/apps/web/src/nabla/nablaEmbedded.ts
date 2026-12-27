import { useAtomValue } from "@effect/atom-react";
import { Atom } from "effect/reactivity";

import { appAtomRegistry } from "../rpc/atomRegistry";
import { setNablaLook } from "./nablaLook";

// True only on Nabla's page (the native mount, interface 6 "Inside Nabla"): `startNativeRuntime`
// sets it before the first render, and it never goes back to false within a page's life.
const nablaEmbeddedAtom = Atom.make(false).pipe(Atom.keepAlive, Atom.withLabel("nabla:embedded"));

/** Whether this runtime runs in Nabla's page, so Nabla's own Settings, Usage and setup screens apply. */
export function isNablaEmbedded(): boolean {
  return appAtomRegistry.get(nablaEmbeddedAtom);
}

export function setNablaEmbedded(embedded: boolean): void {
  if (appAtomRegistry.get(nablaEmbeddedAtom) !== embedded) {
    appAtomRegistry.set(nablaEmbeddedAtom, embedded);
  }
  // Nabla's look (`nablaLook.css`) follows.
  setNablaLook(embedded);
}

export function useNablaEmbedded(): boolean {
  return useAtomValue(nablaEmbeddedAtom);
}

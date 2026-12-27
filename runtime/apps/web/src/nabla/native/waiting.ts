import { arrayElementsEqual } from "@nabla-engine/client-runtime/state/entities";
import type { EnvironmentThreadShell } from "@nabla-engine/client-runtime/state/models";
import { effectiveSnoozed } from "@nabla-engine/client-runtime/state/thread-settled";
import { type EnvironmentId, isListedThreadLineage } from "@nabla-engine/contracts";
import type { Atom, AtomRegistry } from "effect/reactivity";

import { resolveBackgroundThreadRequest } from "../../components/backgroundThreadAnnouncement";
import type { NablaHostSource } from "./host";

export function waitingThreadsSource(
  registry: AtomRegistry.AtomRegistry,
  threadsAtom: Atom.Atom<ReadonlyArray<EnvironmentThreadShell>>,
  liveEnvironmentIdsAtom: Atom.Atom<ReadonlySet<EnvironmentId>>,
): NablaHostSource<ReadonlyArray<string>> {
  let previous: ReadonlyArray<string> = [];
  return {
    current: () => {
      const live = registry.get(liveEnvironmentIdsAtom);
      const now = new Date().toISOString();
      const next = registry
        .get(threadsAtom)
        .filter(
          (thread) =>
            thread.archivedAt === null &&
            isListedThreadLineage(thread.lineage) &&
            live.has(thread.environmentId) &&
            !effectiveSnoozed(thread, { now }) &&
            resolveBackgroundThreadRequest(thread).request !== null,
        )
        .map((thread) => thread.id);
      if (!arrayElementsEqual(previous, next)) previous = next;
      return previous;
    },
    subscribe: (onChange) => {
      const unsubscribes = [
        registry.subscribe(threadsAtom, onChange),
        registry.subscribe(liveEnvironmentIdsAtom, onChange),
      ];
      return () => {
        for (const unsubscribe of unsubscribes) unsubscribe();
      };
    },
  };
}

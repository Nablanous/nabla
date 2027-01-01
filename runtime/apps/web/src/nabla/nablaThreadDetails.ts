import { scopedThreadKey } from "@nabla-engine/client-runtime/environment";
import type { ScopedThreadRef } from "@nabla-engine/contracts";
import { create } from "zustand";

import { useHasAssistantWork } from "./NablaAssistantWork";
import { useNablaAgentsOpen } from "./agents/nablaAgentsView";
import { useNablaCrewIsCurrent } from "./agents/useNablaCrew";

type ByThread = Readonly<Record<string, true>>;

interface NablaThreadDetailsState {
  /** Threads whose full details the person opened. */
  readonly inlineOpenByThreadKey: ByThread;
  /** Threads whose list of agents the person closed. */
  readonly agentsClosedByThreadKey: ByThread;
}

const CLOSED: NablaThreadDetailsState = {
  inlineOpenByThreadKey: {},
  agentsClosedByThreadKey: {},
};

/** Session-scoped visibility of `ThreadDetailsCard` inside Nabla; defaults closed. */
const useNablaThreadDetailsStore = create<NablaThreadDetailsState>()(() => CLOSED);

export function getNablaThreadDetailsInlineOpen(ref: ScopedThreadRef | null | undefined): boolean {
  if (!ref) return false;
  return useNablaThreadDetailsStore.getState().inlineOpenByThreadKey[scopedThreadKey(ref)] === true;
}

/**
 * What the card beside a thread's chat shows: all details once the person opened them, else the
 * thread's present agents by themselves. They stay away once closed, or while the panel has them.
 * `crewRef` is the thread as the server knows it; null for a draft, which has no agents.
 */
export function useNablaDetailsView(
  ref: ScopedThreadRef | null,
  crewRef: ScopedThreadRef | null,
): "full" | "agents" | "closed" {
  const key = ref === null ? null : scopedThreadKey(ref);
  const full = useNablaThreadDetailsStore(
    (state) => key !== null && state.inlineOpenByThreadKey[key] === true,
  );
  const agentsClosed = useNablaThreadDetailsStore(
    (state) => key !== null && state.agentsClosedByThreadKey[key] === true,
  );
  const present = useNablaCrewIsCurrent(crewRef);
  const assistants = useHasAssistantWork(crewRef);
  const inPanel = useNablaAgentsOpen(crewRef);
  if (full) return "full";
  return (present || assistants) && !agentsClosed && !inPanel ? "agents" : "closed";
}

export function toggleNablaThreadDetailsInlineOpen(ref: ScopedThreadRef): boolean {
  const key = scopedThreadKey(ref);
  const open = !getNablaThreadDetailsInlineOpen(ref);
  useNablaThreadDetailsStore.setState(({ inlineOpenByThreadKey }) => {
    const { [key]: _was, ...rest } = inlineOpenByThreadKey;
    return { inlineOpenByThreadKey: open ? { ...rest, [key]: true } : rest };
  });
  return open;
}

/** Puts the agents that show by themselves away, for as long as this window lives. */
export function closeNablaAgentsCard(ref: ScopedThreadRef): void {
  useNablaThreadDetailsStore.setState(({ agentsClosedByThreadKey }) => ({
    agentsClosedByThreadKey: { ...agentsClosedByThreadKey, [scopedThreadKey(ref)]: true },
  }));
}

export function resetNablaThreadDetailsStore(): void {
  useNablaThreadDetailsStore.setState(CLOSED);
}

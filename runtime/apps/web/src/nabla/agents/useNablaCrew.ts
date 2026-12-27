import { useAtomValue } from "@effect/atom-react";
import {
  arrayElementsEqual,
  parseThreadKey,
  threadKey,
} from "@nabla-engine/client-runtime/state/entities";
import type {
  OrchestrationV2ProjectedTurnItem,
  OrchestrationV2ThreadShell,
  RunId,
  ScopedThreadRef,
} from "@nabla-engine/contracts";
import { Atom } from "effect/reactivity";

import { environmentThreadDetails, environmentThreadShells } from "../../state/threads";
import {
  keepNablaCrew,
  nablaCrew,
  nablaCrewIsCurrent,
  nablaCrewMembers,
  nablaCrewShells,
  nablaCrewTurn,
  type NablaCrewAgent,
} from "./crew.logic";
import { nablaCrewStep } from "./crewStep.logic";

const NO_CREW: ReadonlyArray<NablaCrewAgent> = Object.freeze([]);
const NO_CREW_ATOM = Atom.make(NO_CREW).pipe(Atom.withLabel("nabla-crew:none"));
const NO_TURN_ATOM = Atom.make<RunId | null>(null).pipe(Atom.withLabel("nabla-crew-turn:none"));
const NO_STEP_ATOM = Atom.make<string | null>(null).pipe(Atom.withLabel("nabla-crew-step:none"));
const NOT_CURRENT_ATOM = Atom.make(false).pipe(Atom.withLabel("nabla-crew-current:none"));

/** Reads the quiet shells, so an agent's streaming ticks do not render every list that names it. */
const crewShellsAtomFamily = Atom.family((key: string) => {
  const { environmentId, threadId } = parseThreadKey(key);
  let previous: ReadonlyArray<OrchestrationV2ThreadShell> = [];
  return Atom.make((get) => {
    const threads = get(environmentThreadShells.environmentThreadsAtom(environmentId));
    const next = nablaCrewShells(threadId, threads).map((thread) => {
      const ref = { environmentId, threadId: thread.id };
      return get(environmentThreadShells.quietThreadShellAtom(ref))?.source ?? thread;
    });
    if (!arrayElementsEqual(previous, next)) previous = next;
    return previous;
  }).pipe(Atom.withLabel(`nabla-crew-shells:${key}`));
});

const crewAtomFamily = Atom.family((key: string) => {
  let previous = NO_CREW;
  return Atom.make((get) => {
    const thread = get(environmentThreadDetails.quietThreadAtom(parseThreadKey(key)));
    const subagents = thread?.projection.subagents ?? [];
    previous = keepNablaCrew(previous, nablaCrew(subagents, get(crewShellsAtomFamily(key))));
    return previous;
  }).pipe(Atom.withLabel(`nabla-crew:${key}`));
});

const crewMembersAtomFamily = Atom.family((key: string) => {
  let previous = NO_CREW;
  return Atom.make((get) => {
    previous = keepNablaCrew(previous, nablaCrewMembers(get(crewAtomFamily(key))));
    return previous;
  }).pipe(Atom.withLabel(`nabla-crew-members:${key}`));
});

const crewTurnAtomFamily = Atom.family((key: string) =>
  Atom.make((get) =>
    nablaCrewTurn(
      get(environmentThreadDetails.quietThreadAtom(parseThreadKey(key)))?.projection.runs ?? [],
    ),
  ).pipe(Atom.withLabel(`nabla-crew-turn:${key}`)),
);

const crewCurrentAtomFamily = Atom.family((key: string) =>
  Atom.make((get) =>
    nablaCrewIsCurrent(get(crewAtomFamily(key)), get(crewTurnAtomFamily(key))),
  ).pipe(Atom.withLabel(`nabla-crew-current:${key}`)),
);

const crewStepAtomFamily = Atom.family((key: string) =>
  Atom.make((get) => {
    const thread = get(environmentThreadDetails.quietThreadAtom(parseThreadKey(key)));
    if (thread === null) return null;
    const { visibleTurnItems, thread: about } = thread.projection;
    return nablaCrewStep(
      // The structure leaves out only streamed text, and no step is read from that.
      visibleTurnItems as ReadonlyArray<OrchestrationV2ProjectedTurnItem>,
      about.worktreePath ?? undefined,
    );
  }).pipe(Atom.withLabel(`nabla-crew-step:${key}`)),
);

/**
 * The agents a thread put to work, each once, worked out once for every place that shows them. It
 * loads the thread, so ask only for threads that are open, or whose agents the person looks at.
 */
export const useNablaCrew = (ref: ScopedThreadRef | null): ReadonlyArray<NablaCrewAgent> =>
  useAtomValue(ref === null ? NO_CREW_ATOM : crewMembersAtomFamily(threadKey(ref)));

/** The same agents, once for every task they got: what a line of the conversation names. */
export const useNablaCrewTasks = (ref: ScopedThreadRef | null): ReadonlyArray<NablaCrewAgent> =>
  useAtomValue(ref === null ? NO_CREW_ATOM : crewAtomFamily(threadKey(ref)));

/** The turn a thread's agents count as its present ones in. */
export const useNablaCrewTurn = (ref: ScopedThreadRef | null): RunId | null =>
  useAtomValue(ref === null ? NO_TURN_ATOM : crewTurnAtomFamily(threadKey(ref)));

/** Whether a thread's agents are worth a place beside its chat now. */
export const useNablaCrewIsCurrent = (ref: ScopedThreadRef | null): boolean =>
  useAtomValue(ref === null ? NOT_CURRENT_ATOM : crewCurrentAtomFamily(threadKey(ref)));

/** The step an agent is at, in words; null between two steps. It loads the agent's thread. */
export const useNablaCrewStep = (ref: ScopedThreadRef | null): string | null =>
  useAtomValue(ref === null ? NO_STEP_ATOM : crewStepAtomFamily(threadKey(ref)));

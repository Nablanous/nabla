import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type { EnvironmentId, RunId, ThreadId } from "@nabla-engine/contracts";
import { ChevronRightIcon } from "lucide-react";
import { useState } from "react";

import { CrewRow } from "./CrewRow";
import { nablaCrewIsBusy, nablaCrewSize, nablaCrewSplit, type NablaCrewAgent } from "./crew.logic";
import { useNablaCrew, useNablaCrewTurn } from "./useNablaCrew";

interface CrewListProps {
  readonly environmentId: EnvironmentId;
  readonly crew: ReadonlyArray<NablaCrewAgent>;
  /** The turn whose agents count as present; null keeps only the ones at work in sight. */
  readonly turn: RunId | null;
  readonly onOpen: (agent: NablaCrewAgent) => void;
  readonly size: "large" | "medium" | "small";
  readonly selected?: ThreadId | null;
  /** Lists under each member the agents it put to work itself, which loads its thread. */
  readonly branches?: boolean;
}

/** The agents of a thread: who is at work now, and the others behind one line. */
export function CrewList(props: CrewListProps) {
  const { crew, turn, selected = null, branches = false, ...row } = props;
  const { shown, folded } = nablaCrewSplit(crew, turn);
  const [opened, setOpened] = useState(false);
  // The agent whose conversation is open is never behind the line.
  const unfolded =
    opened || folded.some(({ threadId }) => threadId !== null && threadId === selected);
  const member = (agent: NablaCrewAgent, load: boolean) => (
    <CrewRow
      key={agent.threadId ?? agent.key}
      {...row}
      agent={agent}
      selected={agent.threadId !== null && agent.threadId === selected}
    >
      {branches ? (
        <CrewBranch {...row} agent={agent} selected={selected} size="small" load={load} />
      ) : null}
    </CrewRow>
  );
  return (
    <ul data-nabla-crew="" data-size={props.size}>
      {shown.map((agent) => member(agent, true))}
      {folded.length === 0 ? null : (
        <li>
          <button
            type="button"
            data-nabla-crew-more=""
            aria-expanded={unfolded}
            onClick={() => setOpened(!unfolded)}
          >
            {shown.length === 0 ? nablaCrewSize(folded) : `${folded.length} finished`}
            <ChevronRightIcon aria-hidden />
          </button>
        </li>
      )}
      {/* Of a long thread's earlier agents only the picked one loads its own. */}
      {unfolded ? folded.map((agent) => member(agent, agent.threadId === selected)) : null}
    </ul>
  );
}

/** The agents a member put to work, under its own row; nothing when it works alone. */
function CrewBranch(
  props: Omit<CrewListProps, "crew" | "turn" | "branches"> & {
    readonly agent: NablaCrewAgent;
    readonly load: boolean;
  },
) {
  const { agent, load, ...list } = props;
  const { threadId } = agent;
  const ref =
    load && threadId !== null && !agent.workflow
      ? scopeThreadRef(props.environmentId, threadId)
      : null;
  const own = useNablaCrew(ref);
  const turn = useNablaCrewTurn(ref);
  const crew = own.length > 0 ? own : agent.crew;
  if (crew.length === 0) return null;
  return <CrewList {...list} crew={crew} turn={nablaCrewIsBusy(agent) ? turn : null} />;
}

import type { ScopedThreadRef } from "@nabla-engine/contracts";
import { UserIcon, UsersIcon } from "lucide-react";
import { useSyncExternalStore } from "react";

import { AgentElapsed } from "../../components/chat/AgentElapsed";
import { useRightPanelStore } from "../../rightPanelStore";
import { AgentFace } from "../AgentFace";
import { readNablaHost } from "../native/host";
import { NablaRunningArc } from "../NablaRunningArc";
import { NablaWorkRow } from "../NablaWorkLine";
import { CrewWorkGroup, CrewWorkRow } from "./CrewGroup";
import { nablaCrewLines } from "./crew.logic";
import {
  readNablaTeamRun,
  teamRunAgentTells,
  teamRunClock,
  teamRunHead,
  teamRunWord,
  type NablaTeamRun,
  type NablaTeamRunAgent,
} from "./teamRun.logic";

const nothing = () => undefined;
const never = () => nothing;

/** A request as it stands now; null until Nabla has read it, and where it has no such request. */
function useTeamRun(requestId: string): NablaTeamRun | null {
  const source = readNablaHost()?.teamRuns?.follow(requestId);
  const value = useSyncExternalStore(source?.subscribe ?? never, source?.current ?? nothing);
  return readNablaTeamRun(value);
}

const WORDS = {
  waiting: "Needs you",
  failed: "Failed",
  usage_limited: "Usage limit reached",
  stopped: "Stopped",
  skipped: "Skipped",
} as const;
const LOOKS = { waiting: "attention", failed: "err" } as const;

/** The right end of an agent's line. One whose turn has not come says nothing. */
function StepEnd({ agent }: { readonly agent: NablaTeamRunAgent }) {
  const { state } = agent;
  if (state === "idle" || state === "queued") return null;
  if (state !== "running" && state !== "done") {
    return (
      <span
        data-nabla-crew-end=""
        data-look={state === "waiting" || state === "failed" ? LOOKS[state] : undefined}
      >
        {WORDS[state]}
      </span>
    );
  }
  return (
    <span data-nabla-crew-end="">
      {state === "running" ? <NablaRunningArc label="Working" /> : null}
      {agent.since === null && agent.seconds < 1 ? null : (
        <AgentElapsed agent={teamRunClock(agent)} />
      )}
    </span>
  );
}

function StepLine(props: { readonly agent: NablaTeamRunAgent; readonly onOpen: () => void }) {
  const { agent } = props;
  const { agentId, name, title } = agent;
  const identity = agentId === null ? null : { agentId, name, driverKind: agent.driverKind };
  return (
    <button
      type="button"
      data-nabla-crew-link=""
      data-nabla-team-step={agent.id}
      aria-label={`Open ${name}`}
      onClick={props.onOpen}
    >
      <CrewWorkRow
        face={
          identity === null ? (
            <UserIcon className="size-4" />
          ) : (
            <span aria-hidden data-nabla-crew-face="">
              <AgentFace agent={identity} size={20} harness={false} />
            </span>
          )
        }
        name={name}
        identity={identity}
        about={agent.now || (title === name ? "" : title)}
        end={<StepEnd agent={agent} />}
        opens
      />
    </button>
  );
}

/** The right end of the head: what the person can do, or how the run ended when no line says it. */
function RunEnd(props: { readonly run: NablaTeamRun; readonly onReview: () => void }) {
  const { run } = props;
  if (run.state === "asked") {
    return (
      <button
        type="button"
        data-nabla-crew-details=""
        data-look="attention"
        onClick={props.onReview}
      >
        Review
      </button>
    );
  }
  if (run.state === "starting") {
    return (
      <span data-nabla-crew-end="">
        <NablaRunningArc label="Starting" />
      </span>
    );
  }
  const word = teamRunWord(run);
  if (word === "") return null;
  return (
    <span data-nabla-crew-end="" data-look={run.state === "failed" ? "err" : undefined}>
      {word}
    </span>
  );
}

/**
 * A team run an agent asked for (contract 4.6), where the conversation says so: that it waits for
 * the person, then who works on it and at what, with "Details" for their conversations.
 */
export function TeamRunCard(props: {
  readonly threadRef: ScopedThreadRef;
  readonly requestId: string;
}) {
  const { threadRef, requestId } = props;
  const run = useTeamRun(requestId);
  if (run === null) {
    return <NablaWorkRow icon={<UsersIcon className="size-4" />} label="Asked for a team run" />;
  }
  const { runId, team } = run;
  const open = (step: string | null) => {
    if (runId === null) return;
    const view = { kind: "run", runId, title: team || "Team run", step } as const;
    useRightPanelStore.getState().openNabla(threadRef, view);
  };
  const { shown, more } = nablaCrewLines(run.agents, teamRunAgentTells);
  return (
    <CrewWorkGroup
      label={teamRunHead(run)}
      end={<RunEnd run={run} onReview={() => readNablaHost()?.teamRuns?.review(requestId)} />}
      onDetails={runId === null ? null : () => open(null)}
      more={more}
    >
      {shown.map((agent) => (
        <StepLine key={agent.id} agent={agent} onOpen={() => open(agent.id)} />
      ))}
    </CrewWorkGroup>
  );
}

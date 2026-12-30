import type { ScopedThreadRef } from "@nabla-engine/contracts";

import { Tooltip, TooltipPopup, TooltipTrigger } from "../../components/ui/tooltip";
import { CrewFace, useCrewIdentity } from "./CrewParts";
import { nablaCrewCount, nablaCrewSplit, type NablaCrewAgent } from "./crew.logic";
import { openNablaAgents, useNablaAgentsOpen } from "./nablaAgentsView";
import { useNablaCrew, useNablaCrewTurn } from "./useNablaCrew";

const FACES = 3;

/**
 * Who is at work for a thread, in its header while neither the card beside the chat nor the panel
 * says so. A click opens them in the panel.
 */
export function NablaAgentsTrigger(props: {
  readonly threadRef: ScopedThreadRef;
  readonly teamName?: string | undefined;
}) {
  const { threadRef, teamName } = props;
  const crew = useNablaCrew(threadRef);
  const turn = useNablaCrewTurn(teamName ? null : threadRef);
  const shown = teamName ? crew : nablaCrewSplit(crew, turn).shown;
  const open = useNablaAgentsOpen(threadRef);
  if (open || shown.length === 0) return null;
  const faces = shown.filter(
    (agent, index) =>
      shown.findIndex((other) => other.providerInstanceId === agent.providerInstanceId) === index,
  );
  const count = teamName
    ? `${shown.length} ${shown.length === 1 ? "member" : "members"}`
    : nablaCrewCount(shown);
  const label = teamName ? `Show ${count} of ${teamName}` : "Show agents";
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <button
            type="button"
            data-nabla-agents-trigger=""
            className={teamName ? "@max-md/header:hidden!" : undefined}
            aria-label={teamName ? label : `Show agents (${count})`}
            onClick={() => openNablaAgents(threadRef, null)}
          />
        }
      >
        <span data-nabla-agents-faces="">
          {faces.slice(0, FACES).map((agent) => (
            <TriggerFace key={agent.key} threadRef={threadRef} agent={agent} />
          ))}
        </span>
        {count}
      </TooltipTrigger>
      <TooltipPopup side="bottom">{label}</TooltipPopup>
    </Tooltip>
  );
}

function TriggerFace(props: {
  readonly threadRef: ScopedThreadRef;
  readonly agent: NablaCrewAgent;
}) {
  const { environmentId } = props.threadRef;
  const identity = useCrewIdentity(environmentId, props.agent);
  return (
    <CrewFace environmentId={environmentId} agent={props.agent} identity={identity} size={18} />
  );
}

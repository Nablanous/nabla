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
export function NablaAgentsTrigger(props: { readonly threadRef: ScopedThreadRef }) {
  const { threadRef } = props;
  const { shown } = nablaCrewSplit(useNablaCrew(threadRef), useNablaCrewTurn(threadRef));
  const open = useNablaAgentsOpen(threadRef);
  if (open || shown.length === 0) return null;
  const faces = shown.filter(
    (agent, index) =>
      shown.findIndex((other) => other.providerInstanceId === agent.providerInstanceId) === index,
  );
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <button
            type="button"
            data-nabla-agents-trigger=""
            aria-label={`Show agents (${nablaCrewCount(shown)})`}
            onClick={() => openNablaAgents(threadRef, null)}
          />
        }
      >
        <span data-nabla-agents-faces="">
          {faces.slice(0, FACES).map((agent) => (
            <TriggerFace key={agent.key} threadRef={threadRef} agent={agent} />
          ))}
        </span>
        {nablaCrewCount(shown)}
      </TooltipTrigger>
      <TooltipPopup side="bottom">Show agents</TooltipPopup>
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

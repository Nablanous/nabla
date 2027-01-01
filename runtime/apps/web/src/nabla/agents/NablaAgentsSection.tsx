import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type { EnvironmentId, ThreadId } from "@nabla-engine/contracts";
import { PanelRightOpenIcon, XIcon } from "lucide-react";
import type { ReactNode } from "react";

import { ThreadDetailsSection } from "../../components/chat/ThreadDetailsSection";
import { Button } from "../../components/ui/button";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../../components/ui/tooltip";
import { NablaAssistantWork } from "../NablaAssistantWork";
import { closeNablaAgentsCard } from "../nablaThreadDetails";
import { CrewList } from "./CrewList";
import { openNablaAgents } from "./nablaAgentsView";
import { useNablaCrew, useNablaCrewTurn } from "./useNablaCrew";

/**
 * The agents a thread put to work, first in the card beside its chat. While they are present the
 * card shows by itself with nothing else in it (`alone`), until the person closes it.
 */
export function NablaAgentsSection(props: {
  readonly environmentId: EnvironmentId;
  readonly threadId: ThreadId;
  readonly alone: boolean;
}) {
  const { environmentId, threadId } = props;
  const ref = scopeThreadRef(environmentId, threadId);
  return (
    <>
      <Agents {...props} />
      <NablaAssistantWork threadRef={ref} inline={false} />
    </>
  );
}

function Agents(props: {
  readonly environmentId: EnvironmentId;
  readonly threadId: ThreadId;
  readonly alone: boolean;
}) {
  const { environmentId, threadId, alone } = props;
  const ref = scopeThreadRef(environmentId, threadId);
  const crew = useNablaCrew(ref);
  const turn = useNablaCrewTurn(ref);
  if (crew.length === 0) return null;
  return (
    <ThreadDetailsSection
      headingId="thread-details-agents-heading"
      title="Agents"
      separated={false}
      data-nabla-agents-card=""
      data-thread-relationships-panel=""
      actions={
        <>
          <CardButton label="Open in the panel" onClick={() => openNablaAgents(ref, null)}>
            <PanelRightOpenIcon />
          </CardButton>
          {alone ? (
            <CardButton label="Close" onClick={() => closeNablaAgentsCard(ref)}>
              <XIcon />
            </CardButton>
          ) : null}
        </>
      }
    >
      <CrewList
        environmentId={environmentId}
        crew={crew}
        turn={turn}
        size="medium"
        onOpen={(agent) => openNablaAgents(ref, agent.threadId)}
      />
    </ThreadDetailsSection>
  );
}

function CardButton(props: {
  readonly label: string;
  readonly onClick: () => void;
  readonly children: ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button size="icon-xs" variant="ghost" aria-label={props.label} onClick={props.onClick} />
        }
      >
        {props.children}
      </TooltipTrigger>
      <TooltipPopup side="bottom">{props.label}</TooltipPopup>
    </Tooltip>
  );
}

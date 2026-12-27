import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type { ScopedThreadRef, ThreadId } from "@nabla-engine/contracts";
import { useNavigate } from "@tanstack/react-router";
import { ArrowLeftIcon, ArrowUpRightIcon } from "lucide-react";
import { useEffect, useState } from "react";

import ChatView from "../../components/ChatView";
import { BackgroundThreadContext } from "../../components/chat/backgroundThread";
import { Button } from "../../components/ui/button";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../../components/ui/tooltip";
import { ComposerHandleContext } from "../../composerHandleContext";
import { observeResize } from "../../lib/observeResize";
import type { SideChatParentPanel } from "../../lib/sideChatPane";
import { hostRightPanel } from "../../rightPanelStore";
import { useQuietThreadProjection } from "../../state/entities";
import { buildThreadRouteParams } from "../../threadRoutes";
import { CrewList } from "./CrewList";
import { CrewEnd, CrewFace, useCrewIdentity } from "./CrewParts";
import { CrewStop, useCrewModel } from "./CrewRow";
import { nablaCrewList, type NablaCrewAgent } from "./crew.logic";
import { NablaAgentsPaneCtx, openNablaAgents } from "./nablaAgentsView";
import { useNablaCrew, useNablaCrewTurn } from "./useNablaCrew";

/** From this width on, a conversation has the list beside it. */
const SIDE_BY_SIDE = 760;

/**
 * The agents a thread put to work, in the right panel (D790): all of them with the step each is
 * at and the agents it put to work itself, or the conversation of the one the person picked.
 */
export function NablaAgentsPane(props: {
  readonly hostRef: ScopedThreadRef;
  readonly threadId: ThreadId | null;
  readonly parentPanel: SideChatParentPanel;
}) {
  const { hostRef, threadId } = props;
  const crew = useNablaCrew(hostRef);
  const turn = useNablaCrewTurn(hostRef);
  const [wide, setWide] = useState(false);
  const measure = (element: HTMLDivElement | null) =>
    element === null
      ? undefined
      : observeResize(element, ([entry]) => {
          if (entry) setWide(entry.contentRect.width >= SIDE_BY_SIDE);
        });
  const list = {
    environmentId: hostRef.environmentId,
    crew,
    turn,
    onOpen: (agent: NablaCrewAgent) => openNablaAgents(hostRef, agent.threadId),
    branches: true,
  };
  return (
    <div ref={measure} data-nabla-agents-pane="">
      {threadId === null ? (
        <div data-nabla-agents-all="">
          {crew.length === 0 ? (
            <p data-nabla-agents-none="">No agents yet</p>
          ) : (
            <CrewList {...list} size="large" />
          )}
        </div>
      ) : (
        <>
          {wide ? (
            <nav aria-label="Agents" data-nabla-agents-side="">
              <CrewList {...list} size="medium" selected={threadId} />
            </nav>
          ) : null}
          <CrewConversation key={threadId} {...props} threadId={threadId} />
        </>
      )}
    </div>
  );
}

/** The member a thread belongs to: one of the host's, or one that a member put to work itself. */
function useCrewMember(hostRef: ScopedThreadRef, threadId: ThreadId): NablaCrewAgent | null {
  const { environmentId } = hostRef;
  const known = nablaCrewList(useNablaCrew(hostRef)).find((agent) => agent.threadId === threadId);
  const thread = useQuietThreadProjection(scopeThreadRef(environmentId, threadId))?.projection
    .thread;
  const ownerId = thread?.lineage.parentThreadId ?? null;
  const owned = useNablaCrew(ownerId === null ? null : scopeThreadRef(environmentId, ownerId));
  return owned.find((agent) => agent.threadId === threadId) ?? known ?? null;
}

function CrewConversation(props: {
  readonly hostRef: ScopedThreadRef;
  readonly threadId: ThreadId;
  readonly parentPanel: SideChatParentPanel;
}) {
  const { hostRef, threadId, parentPanel } = props;
  const { environmentId } = hostRef;
  const agent = useCrewMember(hostRef, threadId);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- registers the panel's thread as host of this conversation's panel actions
  useEffect(
    () => hostRightPanel(scopeThreadRef(environmentId, threadId), hostRef),
    [environmentId, hostRef, threadId],
  );
  const embedded: SideChatParentPanel = {
    ...parentPanel,
    openToolDiff: (target) =>
      parentPanel.openToolDiff({
        ...target,
        sourceThreadRef: target.sourceThreadRef ?? scopeThreadRef(environmentId, threadId),
      }),
  };
  return (
    <section data-side-chat-pane={threadId} data-nabla-agents-one="">
      <CrewHead hostRef={hostRef} threadId={threadId} agent={agent} />
      <BackgroundThreadContext value>
        <ComposerHandleContext value={null}>
          <NablaAgentsPaneCtx value>
            <ChatView
              environmentId={environmentId}
              threadId={threadId}
              routeKind="server"
              embedded={embedded}
            />
          </NablaAgentsPaneCtx>
        </ComposerHandleContext>
      </BackgroundThreadContext>
    </section>
  );
}

/** Whose conversation it is and how it stands, with the way back to all of them. */
function CrewHead(props: {
  readonly hostRef: ScopedThreadRef;
  readonly threadId: ThreadId;
  readonly agent: NablaCrewAgent | null;
}) {
  const { hostRef, threadId, agent } = props;
  const navigate = useNavigate();
  const params = buildThreadRouteParams(scopeThreadRef(hostRef.environmentId, threadId));
  return (
    <header data-nabla-agents-head="">
      <HeadButton label="All agents" onClick={() => openNablaAgents(hostRef, null)}>
        <ArrowLeftIcon />
      </HeadButton>
      {agent === null ? (
        <span data-nabla-crew-what="" />
      ) : (
        <CrewTitle environmentId={hostRef.environmentId} agent={agent} />
      )}
      <HeadButton
        label="Open as a thread"
        onClick={() => void navigate({ to: "/$environmentId/$threadId", params })}
      >
        <ArrowUpRightIcon />
      </HeadButton>
    </header>
  );
}

function CrewTitle(props: {
  readonly environmentId: ScopedThreadRef["environmentId"];
  readonly agent: NablaCrewAgent;
}) {
  const { environmentId, agent } = props;
  const identity = useCrewIdentity(environmentId, agent);
  const model = useCrewModel(environmentId, agent);
  const name = identity?.name ?? agent.task;
  const line = identity === null ? model : agent.task;
  return (
    <>
      <CrewFace environmentId={environmentId} agent={agent} identity={identity} size={28} />
      <span data-nabla-crew-what="">
        <h3 data-nabla-crew-name="">{name}</h3>
        {line === null ? null : <span data-nabla-crew-line="">{line}</span>}
      </span>
      <CrewEnd environmentId={environmentId} agent={agent} />
      <CrewStop environmentId={environmentId} agent={agent} name={name} />
    </>
  );
}

function HeadButton(props: {
  readonly label: string;
  readonly onClick: () => void;
  readonly children: React.ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button size="icon-sm" variant="ghost" aria-label={props.label} onClick={props.onClick} />
        }
      >
        {props.children}
      </TooltipTrigger>
      <TooltipPopup side="bottom">{props.label}</TooltipPopup>
    </Tooltip>
  );
}

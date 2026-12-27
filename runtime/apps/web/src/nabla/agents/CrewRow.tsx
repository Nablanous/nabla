import { useAtomValue } from "@effect/atom-react";
import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import { resolveSubagentMetadata } from "@nabla-engine/client-runtime/state/subagent-display";
import type { EnvironmentId } from "@nabla-engine/contracts";
import { SquareIcon } from "lucide-react";
import type { ReactNode } from "react";

import { ThreadHoverCard, ThreadHoverCardPopup } from "../../components/ThreadHoverCard";
import { Button } from "../../components/ui/button";
import { Spinner } from "../../components/ui/spinner";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../../components/ui/tooltip";
import { serverEnvironment } from "../../state/server";
import { AgentModelLine } from "../AgentFace";
import type { NablaAgentIdentity } from "../agentNames";
import {
  CrewEnd,
  CrewFace,
  useCrewIdentity,
  useOpenCrewAgent,
  useStopCrewAgent,
} from "./CrewParts";
import type { NablaCrewAgent } from "./crew.logic";
import { useNablaCrewStep } from "./useNablaCrew";

/** The model a member runs, as its provider names it. */
export function useCrewModel(environmentId: EnvironmentId, agent: NablaCrewAgent): string | null {
  const homeId = agent.remote?.environmentId ?? environmentId;
  return useAtomValue(serverEnvironment.providersValueAtom(homeId), (providers) =>
    agent.model === null
      ? null
      : resolveSubagentMetadata({
          model: agent.model,
          provider: providers?.find((entry) => entry.instanceId === agent.providerInstanceId),
        }).modelLabel,
  );
}

/** What a narrow row cuts off: the whole task, who does it on which model, and its news. */
export function CrewHoverCard(props: {
  readonly environmentId: EnvironmentId;
  readonly agent: NablaCrewAgent;
  readonly identity: NablaAgentIdentity | null;
}) {
  const { agent, identity } = props;
  const model = useCrewModel(props.environmentId, agent);
  return (
    <ThreadHoverCard title={agent.task}>
      {identity !== null ? <AgentModelLine agent={identity} model={model} /> : model}
      {agent.news === null ? null : <span className="line-clamp-4">{agent.news}</span>}
    </ThreadHoverCard>
  );
}

/** Stop for one member, as an icon button; nothing where this client cannot stop it. */
export function CrewStop(props: {
  readonly environmentId: EnvironmentId;
  readonly agent: NablaCrewAgent;
  readonly name: string;
}) {
  const stopper = useStopCrewAgent(props.environmentId, props.agent);
  if (stopper === null) return null;
  return (
    <span data-nabla-crew-stop="">
      <Tooltip>
        <TooltipTrigger
          render={
            <Button
              size="icon-xs"
              variant="ghost-destructive"
              aria-label={`Stop ${props.name}`}
              disabled={stopper.stopping}
              onClick={stopper.stop}
            />
          }
        >
          {stopper.stopping ? <Spinner size="xs" /> : <SquareIcon className="fill-current" />}
        </TooltipTrigger>
        <TooltipPopup side="left">Stop</TooltipPopup>
      </Tooltip>
    </span>
  );
}

const FACE = { large: 40, medium: 28, small: 20 } as const;

/**
 * One member of a crew: an agent of Nabla's by its face, name and task, a harness's own subagent
 * by its logo and task. A click opens its conversation. Large rows also tell the step it is at;
 * smaller ones keep its news on a hover card. `children` are the agents it put to work itself.
 */
export function CrewRow(props: {
  readonly environmentId: EnvironmentId;
  readonly agent: NablaCrewAgent;
  readonly onOpen: (agent: NablaCrewAgent) => void;
  readonly size?: keyof typeof FACE;
  readonly selected?: boolean;
  readonly children?: ReactNode;
}) {
  const { environmentId, agent, size = "medium", selected = false } = props;
  const { news, remote, state, task, threadId } = agent;
  const identity = useCrewIdentity(environmentId, agent);
  const open = useOpenCrewAgent(agent, props.onOpen);
  const large = size === "large";
  const step = useNablaCrewStep(
    large && state === "working" && threadId !== null
      ? scopeThreadRef(environmentId, threadId)
      : null,
  );
  const name = identity?.name ?? task;
  const place = remote === null ? null : `on ${remote.label}`;
  const does = [identity === null ? null : task, place].filter(Boolean).join(" · ");
  const small = size === "small";
  // A subagent's name is its task already, so a line of its own tells the news.
  const about = !large && identity === null && remote === null ? news : does;
  const moment = large ? (step ?? news) : null;
  const content = (
    <>
      <CrewFace environmentId={environmentId} agent={agent} identity={identity} size={FACE[size]} />
      <span data-nabla-crew-what="">
        <span data-nabla-crew-name="">{name}</span>
        {small || !about ? null : <span data-nabla-crew-line="">{about}</span>}
        {moment === null ? null : <span data-nabla-crew-line="news">{moment}</span>}
      </span>
      <CrewEnd environmentId={environmentId} agent={agent} compact={!large} />
    </>
  );
  const row =
    open === null ? (
      <div data-nabla-crew-open="">{content}</div>
    ) : (
      <button
        type="button"
        data-nabla-crew-open=""
        aria-label={identity === null ? name : `${name}: ${task}`}
        aria-current={selected ? "true" : undefined}
        onClick={open}
      >
        {content}
      </button>
    );
  return (
    <li data-nabla-crew-member="" data-size={size} data-state={state}>
      <div data-nabla-crew-row="" data-selected={selected ? "" : undefined}>
        {large ? (
          row
        ) : (
          <Tooltip>
            <TooltipTrigger delay={400} render={row} />
            <ThreadHoverCardPopup side="left">
              <CrewHoverCard environmentId={environmentId} agent={agent} identity={identity} />
            </ThreadHoverCardPopup>
          </Tooltip>
        )}
        <CrewStop environmentId={environmentId} agent={agent} name={name} />
      </div>
      {props.children}
    </li>
  );
}

import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type {
  EnvironmentId,
  NodeId,
  OrchestrationV2Notification,
  OrchestrationV2TurnItem,
  ScopedThreadRef,
  ThreadId,
} from "@nabla-engine/contracts";
import { use, type ReactNode } from "react";

import { TimelineRowCtx } from "../../components/chat/timelineRowContext";
import { ThreadHoverCardPopup } from "../../components/ThreadHoverCard";
import { Tooltip, TooltipTrigger } from "../../components/ui/tooltip";
import { CrewWorkGroup, CrewWorkRow } from "./CrewGroup";
import { CrewEnd, CrewFace, useCrewIdentity, useOpenCrewAgent } from "./CrewParts";
import { CrewHoverCard } from "./CrewRow";
import {
  nablaCrewIsBusy,
  nablaCrewLines,
  nablaCrewMembers,
  nablaCrewOfItem,
  nablaCrewSize,
  nablaCrewTells,
  type NablaCrewAgent,
  type NablaCrewItem,
} from "./crew.logic";
import { openNablaAgents } from "./nablaAgentsView";
import { useNablaCrewTasks } from "./useNablaCrew";

/** Opens an agent beside the conversation on show. A fork shows lines of the thread it came from. */
function useOpenBeside(threadRef: ScopedThreadRef): (threadId: ThreadId | null) => void {
  const shown = use(TimelineRowCtx).threadRef ?? threadRef;
  return (threadId) => openNablaAgents(shown, threadId);
}

/** The agents some lines of the conversation name, as they stand now. */
function useNamedCrew(
  threadRef: ScopedThreadRef,
  items: ReadonlyArray<NablaCrewItem>,
): ReadonlyArray<NablaCrewAgent> {
  const crew = useNablaCrewTasks(threadRef);
  return items.flatMap(
    (item) => crew.find((agent) => agent.key === item.subagentId) ?? nablaCrewOfItem(item) ?? [],
  );
}

/** One agent on a line of the conversation, in the metrics of the steps around it. */
function CrewLine(props: {
  readonly threadRef: ScopedThreadRef;
  readonly agent: NablaCrewAgent;
  /** The right end of a line that reports one moment instead of how the agent stands. */
  readonly end?: ReactNode;
}) {
  const { threadRef, agent } = props;
  const { environmentId } = threadRef;
  const identity = useCrewIdentity(environmentId, agent);
  const openBeside = useOpenBeside(threadRef);
  const open = useOpenCrewAgent(agent, () => openBeside(agent.threadId));
  const name = identity?.name ?? agent.task;
  const place = agent.remote === null ? null : `on ${agent.remote.label}`;
  const about = [identity === null ? agent.news : agent.task, place].filter(Boolean).join(" · ");
  const row = (
    <CrewWorkRow
      face={
        <CrewFace
          environmentId={environmentId}
          agent={agent}
          identity={identity}
          size={identity === null ? 16 : 20}
        />
      }
      name={name}
      identity={identity}
      about={about}
      end={props.end ?? <CrewEnd environmentId={environmentId} agent={agent} />}
      opens={open !== null}
    />
  );
  return (
    <Tooltip>
      <TooltipTrigger
        delay={400}
        render={
          open === null ? (
            <div data-v2-item-type="subagent">{row}</div>
          ) : (
            <button
              type="button"
              data-v2-item-type="subagent"
              data-nabla-crew-link=""
              aria-label={`Open ${name}`}
              onClick={open}
            >
              {row}
            </button>
          )
        }
      />
      <ThreadHoverCardPopup>
        <CrewHoverCard environmentId={environmentId} agent={agent} identity={identity} />
      </ThreadHoverCardPopup>
    </Tooltip>
  );
}

/**
 * Agents a turn put to work, where the conversation says so: a line for each, and above more than
 * one how many there are, with "Details" for all of them.
 */
export function NablaCrewItems(props: {
  readonly environmentId: EnvironmentId;
  readonly items: ReadonlyArray<OrchestrationV2TurnItem>;
}) {
  const items = props.items.filter((item) => item.type === "subagent");
  const threadRef = scopeThreadRef(props.environmentId, items[0]!.threadId);
  const crew = useNamedCrew(threadRef, items);
  const openBeside = useOpenBeside(threadRef);
  const [only] = crew;
  if (only === undefined) return null;
  if (crew.length === 1) return <CrewLine threadRef={threadRef} agent={only} />;
  const { shown, more } = nablaCrewLines(crew, nablaCrewTells);
  return (
    <CrewWorkGroup
      label={`${crew.some(nablaCrewIsBusy) ? "Working" : "Worked"} with ${nablaCrewSize(nablaCrewMembers(crew))}`}
      onDetails={() => openBeside(null)}
      more={more}
    >
      {shown.map((agent) => (
        <CrewLine key={agent.key} threadRef={threadRef} agent={agent} />
      ))}
    </CrewWorkGroup>
  );
}

const OUTCOME = {
  completed: "Finished",
  failed: "Failed",
  cancelled: "Stopped",
  updated: "Updated",
  unknown: "Finished",
} satisfies Record<OrchestrationV2Notification["outcome"], string>;

/** What an agent reported when it was done, as a line; `fallback` when no agent is known for it. */
export function NablaCrewNotice(props: {
  readonly threadRef: ScopedThreadRef;
  readonly childThreadId: ThreadId;
  readonly taskIds?: ReadonlyArray<NodeId> | undefined;
  readonly outcome: OrchestrationV2Notification["outcome"];
  readonly fallback: ReactNode;
}) {
  const { threadRef, childThreadId, taskIds, outcome } = props;
  const agent = useNablaCrewTasks(threadRef).find((one) =>
    taskIds === undefined
      ? one.threadId === childThreadId
      : taskIds.some((taskId) => taskId === one.key),
  );
  if (agent === undefined) return props.fallback;
  const failed = outcome === "failed";
  return (
    <CrewLine
      threadRef={threadRef}
      agent={agent}
      end={
        <span data-nabla-crew-end="" data-look={failed ? "err" : undefined}>
          {OUTCOME[outcome]}
        </span>
      }
    />
  );
}

import { WorkLogBlock } from "./WorkLog";
import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import { useAtomValue } from "@effect/atom-react";
import { environmentThreadDetails } from "../../state/threads";
import {
  subagentGroupSummary,
  summarizeSubagentStatuses,
} from "@nabla-engine/client-runtime/state/subagent-display";
import { memo, use, useState } from "react";
import { ChevronDownIcon } from "lucide-react";
import { cn } from "~/lib/utils";
import { Collapsible, CollapsibleTrigger, CollapsiblePanel } from "../ui/collapsible";
import { EnvironmentSubagentAvatar, SubagentElapsed, V2LifecycleRow } from "./V2LifecycleRow";
import { LinkRequestCard } from "./LinkRequestCard";
import { SecretRequestCard } from "./SecretRequestCard";
import { TimelineRowCtx, type TimelineRow } from "./timelineRowContext";
import { subagentGroupTiming } from "./TimelineV2EventRow.logic";
import { NablaCrewItems } from "../../nabla/agents/CrewLine";
import { NablaCardAuthor } from "../../nabla/NablaFoldAuthor";
import { TeamRunCard } from "../../nabla/agents/TeamRunCard";
import { teamRunRequestOf } from "../../nabla/agents/teamRun.logic";
import { useNablaEmbedded } from "../../nabla/nablaEmbedded";
import {
  NablaReceivedOrgNoticeRows,
  NablaSentOrgMessageRows,
} from "../../nabla/NablaOrgMessageRow";
import { receivedOrgNoticesOf, sentOrgMessagesOf } from "../../nabla/orgMessage.logic";
import { ReportCard } from "../../nabla/reports/ReportCard";
import { reportCardOf } from "../../nabla/reports/reportCard.logic";
import NablaBuildCard from "../../nabla/builder/BuildCard";
import { RoutineCards } from "../../nabla/routines/RoutineCards";

export function V2EventTimelineRow({ row }: { row: Extract<TimelineRow, { kind: "event" }> }) {
  const ctx = use(TimelineRowCtx);
  const insideNabla = useNablaEmbedded();
  const { item, visibility } = row.projectedItem;
  if (item.type === "subagent" && insideNabla) {
    return (
      <WorkLogBlock continues={row.continuesWorkLog}>
        <NablaCrewItems
          environmentId={ctx.activeThreadEnvironmentId}
          items={(row.subagents ?? [row.projectedItem]).map((subagent) => subagent.item)}
        />
      </WorkLogBlock>
    );
  }
  if (item.type === "subagent" && (row.subagents?.length ?? 1) > 1) {
    return <V2SubagentGroup key={row.id} row={row} />;
  }
  if (item.type === "secret_request") {
    return (
      <SecretRequestCard
        environmentId={ctx.activeThreadEnvironmentId}
        item={item}
        visibility={visibility}
      />
    );
  }
  if (item.type === "link_request") {
    return (
      <LinkRequestCard
        environmentId={ctx.activeThreadEnvironmentId}
        item={item}
        visibility={visibility}
      />
    );
  }
  const teamRunRequest = teamRunRequestOf(item);
  if (teamRunRequest !== undefined) {
    const own = scopeThreadRef(ctx.activeThreadEnvironmentId, item.threadId);
    return (
      <WorkLogBlock>
        <TeamRunCard threadRef={ctx.threadRef ?? own} requestId={teamRunRequest} />
      </WorkLogBlock>
    );
  }
  const sentOrgMessages = sentOrgMessagesOf(item);
  if (sentOrgMessages !== undefined) {
    return <NablaSentOrgMessageRows row={row} sent={sentOrgMessages} />;
  }
  const receivedOrgNotices = receivedOrgNoticesOf(item);
  if (receivedOrgNotices !== undefined) {
    return <NablaReceivedOrgNoticeRows row={row} notices={receivedOrgNotices} />;
  }
  const reportId = reportCardOf(item);
  if (reportId !== undefined) {
    return (
      <ReportCard
        key={reportId}
        id={reportId}
        threadId={item.threadId}
        environmentId={ctx.activeThreadEnvironmentId}
      />
    );
  }
  if (row.routineRows) {
    return (
      <RoutineCards
        cardId={row.id}
        rows={row.routineRows}
        environmentId={ctx.activeThreadEnvironmentId}
        onOpenThread={ctx.onOpenThread}
      />
    );
  }
  if (item.type === "dynamic_tool") {
    return (
      <>
        <NablaCardAuthor row={row} />
        <NablaBuildCard row={row.projectedItem} />
      </>
    );
  }
  return (
    <V2LifecycleRow
      environmentId={ctx.activeThreadEnvironmentId}
      item={item}
      resourceSummary={row.resourceSummary}
      runs={ctx.runs}
      onOpenThread={ctx.onOpenThread}
    />
  );
}

const V2SubagentGroup = memo(function V2SubagentGroup({
  row,
}: {
  row: Extract<TimelineRow, { kind: "event" }>;
}) {
  const ctx = use(TimelineRowCtx);
  const groupId = `subagent-group:${row.id}`;
  const [expanded, setExpanded] = useState(() =>
    ctx.workGroupViewState.expandedEntries.has(groupId),
  );
  const members = (row.subagents ?? [row.projectedItem]).flatMap(({ item }) =>
    item.type === "subagent" ? [item] : [],
  );
  const liveAgents = useAtomValue(
    environmentThreadDetails.threadAtom(
      scopeThreadRef(ctx.activeThreadEnvironmentId, row.projectedItem.item.threadId),
    ),
    (thread) => thread?.projection.subagents,
  );
  const agents = members.map((item) => {
    const live = liveAgents?.find((agent) => agent.id === item.subagentId);
    return {
      item,
      status: live?.status ?? item.status,
      startedAt: live?.startedAt ?? item.startedAt,
      completedAt: live?.completedAt ?? item.completedAt,
    };
  });
  const summary = subagentGroupSummary(agents);
  const label = `${members.length} ${members.length === 1 ? "subagent" : "subagents"}`;
  const statusSummary = summarizeSubagentStatuses(agents.map(({ status }) => status));
  const toggleExpanded = (open: boolean) => {
    ctx.onToggleWorkEntry(row.id, expanded);
    if (open) ctx.workGroupViewState.expandedEntries.add(groupId);
    else ctx.workGroupViewState.expandedEntries.delete(groupId);
    setExpanded(open);
  };
  return (
    <WorkLogBlock continues={row.continuesWorkLog}>
      <Collapsible open={expanded} onOpenChange={toggleExpanded} data-subagent-group>
        {/* pr-3.25 matches the panel border, padding, and row inset so the times line up. */}
        <CollapsibleTrigger
          aria-label={label}
          aria-description={statusSummary}
          className={cn(
            "flex w-full min-w-0 items-center gap-2.5 py-2 pr-3.25 text-left transition-opacity hover:opacity-100",
            expanded || summary.active
              ? "text-foreground opacity-100"
              : "text-muted-foreground opacity-55",
          )}
        >
          <span className="flex shrink-0 items-center gap-1" aria-hidden>
            {agents.slice(0, 3).map(({ item, status }) => (
              <EnvironmentSubagentAvatar
                key={item.id}
                environmentId={ctx.activeThreadEnvironmentId}
                providerInstanceId={item.providerInstanceId}
                driver={item.driver}
                remote={item.remoteChild}
                status={agents.length === 1 ? status : undefined}
              />
            ))}
            {agents.length > 3 ? (
              <span className="text-2xs font-medium text-muted-foreground tabular-nums">
                +{agents.length - 3}
              </span>
            ) : null}
          </span>
          <span className="min-w-0 flex-1">
            <span className="block text-xs font-semibold">{label}</span>
            <span
              className={cn(
                "block truncate text-3xs text-muted-foreground",
                summary.active ? "text-info" : summary.failed && "text-destructive",
              )}
            >
              {statusSummary}
            </span>
          </span>
          <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
            <SubagentElapsed agent={subagentGroupTiming(agents)} />
          </span>
          <ChevronDownIcon
            aria-hidden
            className={cn(
              "size-3.5 shrink-0 text-muted-foreground transition-transform",
              expanded && "rotate-180",
            )}
          />
        </CollapsibleTrigger>
        {/* Virtualized rows must settle before disclosure scroll anchoring resumes. */}
        <CollapsiblePanel animate={false}>
          {expanded ? (
            <div className="mt-1 mb-1 rounded-lg border border-border/60 bg-card/30 p-1">
              {members.map((item) => (
                <V2LifecycleRow
                  environmentId={ctx.activeThreadEnvironmentId}
                  key={item.id}
                  item={item}
                  runs={ctx.runs}
                  onOpenThread={ctx.onOpenThread}
                />
              ))}
            </div>
          ) : null}
        </CollapsiblePanel>
      </Collapsible>
    </WorkLogBlock>
  );
});

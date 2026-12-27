import { use, useState, type ReactNode } from "react";

import { SimpleWorkEntryRow } from "../components/chat/TimelineWorkEntryRow";
import {
  TimelineRowActivityCtx,
  TimelineRowCtx,
  type TimelineWorkEntry,
} from "../components/chat/timelineRowContext";
import { WorkLogButton } from "../components/chat/WorkLog";
import { observeVisibleAnimation } from "../lib/visibleAnimation";
import {
  NablaLiveStepsCtx,
  nablaLiveSteps,
  NablaWorkChevron,
  NablaWorkStatus,
} from "./NablaWorkLine";
import { nablaLiveWorkView } from "./nablaWork.logic";

/**
 * The work of a turn that goes on: the last steps as rows, the earlier ones behind one line, and
 * "Thinking" while no step runs. `expanded` steps are listed by the timeline row that follows.
 */
export function NablaLiveWork({
  rowId,
  entries,
  groupId,
  expanded,
  active,
}: {
  rowId: string;
  entries: ReadonlyArray<TimelineWorkEntry>;
  groupId: string;
  expanded: boolean;
  active: boolean;
}) {
  const ctx = use(TimelineRowCtx);
  const steps = nablaLiveSteps(entries, active);
  const thinking = active && steps.movingId === null;
  // A step a person opened stays in sight while later ones arrive.
  const [openedIds, setOpenedIds] = useState<ReadonlySet<string>>(() => new Set());
  const { earlier, shown } = nablaLiveWorkView(entries, [...steps.runningIds, ...openedIds]);
  const setOpened = (entryId: string, opened: boolean) =>
    setOpenedIds((previous) => {
      const next = new Set(previous);
      if (opened) next.add(entryId);
      else next.delete(entryId);
      return next;
    });

  return (
    <NablaLiveStepsCtx value={steps}>
      <section aria-label="Activity" data-nabla-live-work="">
        {expanded || earlier > 0 ? (
          <WorkLogButton
            data-nabla-work-earlier=""
            aria-expanded={expanded}
            onClick={() => ctx.onToggleWorkGroup(groupId, rowId)}
            icon={<NablaWorkChevron open={expanded} />}
            label={
              <span
                ref={expanded && thinking ? observeVisibleAnimation : undefined}
                className={expanded && thinking ? "live-tool-shine" : undefined}
              >
                {expanded ? `${entries.length} steps` : `${earlier} earlier steps`}
              </span>
            }
          />
        ) : null}
        {expanded
          ? null
          : shown.map((entry) => (
              <SimpleWorkEntryRow
                key={entry.id}
                workEntry={entry}
                workspaceRoot={ctx.workspaceRoot}
                onToggleEntry={(collapsed) => {
                  setOpened(entry.id, !collapsed);
                  ctx.onToggleWorkEntry(rowId, collapsed, entry.id);
                }}
                onContentReady={() => ctx.onWorkEntryContentReady?.(rowId, entry.id)}
              />
            ))}
        {thinking && !expanded ? <NablaWorkStatus moving>Thinking</NablaWorkStatus> : null}
      </section>
    </NablaLiveStepsCtx>
  );
}

/** Tells the rows of an opened list which of its steps still run. */
export function NablaListedSteps({
  entries,
  children,
}: {
  entries: ReadonlyArray<TimelineWorkEntry>;
  children: ReactNode;
}) {
  const { isWorking, latestRunId } = use(TimelineRowActivityCtx);
  const live = entries.filter((entry) => entry.runId == null || entry.runId === latestRunId);
  return <NablaLiveStepsCtx value={nablaLiveSteps(live, isWorking)}>{children}</NablaLiveStepsCtx>;
}

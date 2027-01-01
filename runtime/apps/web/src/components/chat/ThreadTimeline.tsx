import type { ScopedThreadRef } from "@nabla-engine/contracts";
import { type ComponentProps, useLayoutEffect } from "react";
import { useIncrementalTimelineEntries } from "../../hooks/useIncrementalTimelineEntries";
import { laterPart } from "../../nabla/laterPart";
import type { TimelineEntriesInput, TimelineEntry } from "../../session-logic";
import { useTimelineVisibleTurnItems } from "../../state/entities";
import {
  peekRememberedThreadTimeline,
  rememberReadyThreadTimeline,
  resolveThreadSwitchTimeline,
  timelineHasEphemeralPreviewUrls,
} from "../ChatView.logic";
import type { MessagesTimeline } from "./MessagesTimeline";

// Nabla: the list, Markdown, diffs and card renderers load after the Chat's first picture (D927).
const LaterTimeline = laterPart(
  () => import("./MessagesTimeline").then((module) => module.MessagesTimeline),
  {
    ahead: 0,
    fallback: <div className="h-full min-h-0 bg-background" data-timeline-loading="true" />,
  },
);

/**
 * The timeline with the streamed text. ChatView reads the thread through its quiet
 * atoms, which hold through text deltas; this reads the live turn items, so a
 * reasoning delta re-renders the timeline without re-rendering ChatView. Streamed
 * assistant text reaches only its own row, through useAssistantMessageText.
 */
export function ThreadTimeline({
  threadDetailRef,
  entriesInput,
  draftEntries,
  activeThreadKey,
  syncing,
  detailLoading,
  ...timelineProps
}: Omit<ComponentProps<typeof MessagesTimeline>, "timelineEntries"> & {
  /** Null until the thread's detail may load; see resolveThreadDetailRef. */
  threadDetailRef: ScopedThreadRef | null;
  entriesInput: Omit<TimelineEntriesInput, "visibleTurnItems">;
  /** A local draft's optimistic rows; null for a server thread. */
  draftEntries: ReadonlyArray<TimelineEntry> | null;
  activeThreadKey: string | null;
  syncing: boolean;
  detailLoading: boolean;
}) {
  const visibleTurnItems = useTimelineVisibleTurnItems(threadDetailRef);
  const serverEntries = useIncrementalTimelineEntries(activeThreadKey, {
    ...entriesInput,
    visibleTurnItems,
  });
  const entries = draftEntries ?? serverEntries;
  const displayedEntries = resolveThreadSwitchTimeline({
    loading: entries.length === 0 && syncing,
    activeThreadKey,
    nextEntries: entries,
    rememberedForActive: peekRememberedThreadTimeline<typeof entries>(activeThreadKey),
  });
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- stores the committed ready timeline in the module-level cache used during thread switches
  useLayoutEffect(() => {
    if (detailLoading || entries.length === 0 || timelineHasEphemeralPreviewUrls(entries)) {
      return;
    }
    rememberReadyThreadTimeline({ threadKey: activeThreadKey, entries });
  }, [activeThreadKey, detailLoading, entries]);

  // Nabla: an empty thread shows its placeholder before the timeline's chunk is here. The timeline
  // draws the same one itself and takes over as soon as it is loaded, so the first turn is announced.
  const isEmpty =
    displayedEntries.length === 0 &&
    !timelineProps.isWorking &&
    !timelineProps.runlessWorkActive &&
    !timelineProps.isCompacting &&
    !timelineProps.isPreparingWorktree &&
    !timelineProps.worktreeSetup &&
    !timelineProps.parentThreadLink &&
    !timelineProps.workflowOpening &&
    (timelineProps.pendingApprovals?.length ?? 0) === 0 &&
    !timelineProps.footer &&
    timelineProps.historyControls === undefined &&
    !timelineProps.announcedFailure &&
    !timelineProps.latestRun;

  const timelineLoaded = LaterTimeline.useLoaded();
  if (!isEmpty || timelineLoaded) {
    return <LaterTimeline {...timelineProps} timelineEntries={displayedEntries} />;
  }
  if (timelineProps.hideEmptyPlaceholder) {
    return <div className="h-full min-h-0 bg-background" data-timeline-loading="true" />;
  }
  return (
    <div
      className="flex h-full items-center justify-center ps-(--chat-lane-inset-start) pe-(--chat-lane-inset-end)"
      style={{ paddingBottom: timelineProps.emptyPlaceholderInset }}
    >
      <p className="text-sm text-muted-foreground">Send a message to start the conversation.</p>
    </div>
  );
}

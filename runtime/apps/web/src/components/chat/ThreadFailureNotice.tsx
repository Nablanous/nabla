import type { ThreadStructure } from "@nabla-engine/client-runtime/state/shell";
import { latestExecutedRun } from "@nabla-engine/shared/orchestrationV2ThreadError";
import type { LegendListRef } from "@legendapp/list/react";
import { CircleAlertIcon, XIcon } from "lucide-react";
import { type RefObject, useSyncExternalStore } from "react";
import { observeResize } from "../../lib/observeResize";
import { Alert, AlertAction, AlertTitle } from "../ui/alert";
import { Button } from "../ui/button";
import { getThreadErrorBannerMessage } from "./ThreadErrorBanner";

const SHORT_REASON_LENGTH = 100;

/** The reason a turn failed, if it fits one short line. */
export function shortFailureReason(message: string): string | null {
  const reason = getThreadErrorBannerMessage(message).trim();
  return reason.length > SHORT_REASON_LENGTH || reason.includes("\n") ? null : reason;
}

/** The last ended turn's row, if it already prints `error`. A usage limit's row leaves it out. */
export function findThreadErrorRowId(
  thread: Pick<ThreadStructure, "runs" | "visibleTurnItems"> | null,
  error: string | null,
): string | null {
  if (thread === null || error === null) return null;
  const run = latestExecutedRun(thread.runs.filter(({ completedAt }) => completedAt !== null));
  const row = thread.visibleTurnItems.findLast(
    ({ item }) =>
      item.type === "error" &&
      item.status === "failed" &&
      item.runId === run?.id &&
      item.failure.class !== "usage_limit" &&
      item.failure.message === error,
  );
  return row?.item.id ?? null;
}

function subscribeToRowPositions(list: LegendListRef | null, onChange: () => void): () => void {
  const scrollNode: HTMLElement | null = list?.getScrollableNode() ?? null;
  if (list === null || scrollNode === null) return () => {};
  const state = list.getState();
  const unsubscribes = [
    state.listen("readyToRender", onChange),
    state.listen("totalSize", onChange),
    observeResize(scrollNode, onChange),
  ];
  scrollNode.addEventListener("scroll", onChange, { passive: true });
  return () => {
    scrollNode.removeEventListener("scroll", onChange);
    for (const unsubscribe of unsubscribes) unsubscribe();
  };
}

/** Asks the list, since a row far off screen has no element. */
function isRowOffScreen(
  list: LegendListRef | null,
  rowId: string,
  findBarBottom: number,
  composerInset: number,
) {
  const row = list?.anchorVisibleContent({ key: rowId, hold: false });
  const viewport = list?.getScrollableNode();
  if (!list || !row || !viewport) return false;
  const top = -row.offset;
  const bottom = top + (list.getState().sizes.get(rowId) ?? 0);
  return bottom <= findBarBottom || top >= viewport.clientHeight - composerInset;
}

export function ThreadFailureNotice({
  rowId,
  listRef,
  findBarBottom,
  composerInset,
  onShow,
  onDismiss,
}: {
  rowId: string;
  listRef: RefObject<LegendListRef | null>;
  /** How much of the list's start the open Find bar covers. */
  findBarBottom: number;
  /** How much of the list's end the composer covers. */
  composerInset: number;
  onShow: (rowId: string) => void;
  onDismiss: () => void;
}) {
  const offScreen = useSyncExternalStore(
    (onChange) => subscribeToRowPositions(listRef.current, onChange),
    () => isRowOffScreen(listRef.current, rowId, findBarBottom, composerInset),
  );
  if (!offScreen) return null;
  return (
    // The delay outlasts a thread switch, while the list is still finding its position.
    <div className="pointer-events-auto mx-auto w-84 max-w-[calc(100%-2rem)] pt-3 transition-opacity delay-150 duration-150 ease-out starting:opacity-0 motion-reduce:duration-0">
      {/* Not an alert: ThreadActivityAnnouncer already says that the turn failed. */}
      <Alert
        variant="error"
        surface="glass"
        controlAlignment="first-line"
        role="group"
        aria-label="Response failed"
      >
        <CircleAlertIcon />
        <AlertTitle>Response failed</AlertTitle>
        <AlertAction>
          <Button variant="outline" size="xs" onClick={() => onShow(rowId)}>
            Show
          </Button>
          <Button variant="ghost" size="icon-xs" aria-label="Dismiss" onClick={onDismiss}>
            <XIcon />
          </Button>
        </AlertAction>
      </Alert>
    </div>
  );
}

import { toServerClock } from "@nabla-engine/client-runtime/clock";
import { formatWorkingDurationLabel } from "@nabla-engine/client-runtime/state/models";
import { resolveThreadActivityTimestamp } from "@nabla-engine/client-runtime/state/thread-sort";
import type { EnvironmentId } from "@nabla-engine/contracts";
import { CheckIcon } from "lucide-react";
import type { MouseEventHandler, PointerEventHandler } from "react";
import { resolveWorkingStartedAt } from "../components/Sidebar.logic";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { useNowSecond } from "../hooks/useNowSecond";
import { cn } from "../lib/utils";
import type { SidebarThreadSummary } from "../types";
import { NablaRowTime } from "./NablaRowTime";
import { NablaRunningArc } from "./NablaRunningArc";
import { NablaStateWord } from "./NablaStateWord";
import type { NablaStateWords } from "./nablaThreadState";

function WorkingDuration(props: { environmentId: EnvironmentId; startedAt: string | null }) {
  const startedMs = props.startedAt !== null ? Date.parse(props.startedAt) : Number.NaN;
  if (Number.isNaN(startedMs)) return null;
  return <WorkingDurationLabel environmentId={props.environmentId} startedMs={startedMs} />;
}

function WorkingDurationLabel(props: { environmentId: EnvironmentId; startedMs: number }) {
  const nowMs = useNowSecond();
  return (
    <span className="tabular-nums">
      {formatWorkingDurationLabel(toServerClock(props.environmentId, nowMs) - props.startedMs)}
    </span>
  );
}

/** The status gives way to Settle on hover or keyboard focus. */
export function NablaRowStatus({
  thread,
  state,
  showActivityTime,
  onSettle,
  onPointerDown,
}: {
  thread: SidebarThreadSummary;
  state: NablaStateWords | "running" | null;
  showActivityTime?: boolean;
  onSettle: MouseEventHandler | undefined;
  onPointerDown?: PointerEventHandler;
}) {
  return (
    <span
      data-nabla-row-status-slot=""
      className={
        showActivityTime || state !== null
          ? "group/sidebar-status-slot relative ml-auto flex h-4 min-w-8 shrink-0 items-stretch justify-end text-xs"
          : "group/sidebar-status-slot relative -ml-2.5 flex h-4 shrink-0 items-stretch justify-end text-xs group-focus-visible/sidebar-row:ml-auto group-any-hover/sidebar-row:ml-auto has-[:focus-visible]:ml-auto"
      }
    >
      <span
        data-nabla-row-status-content=""
        className={cn(
          "flex items-center self-center justify-self-end gap-1.5",
          onSettle &&
            "pointer-events-none group-focus-visible/sidebar-row:absolute group-focus-visible/sidebar-row:right-0 group-focus-visible/sidebar-row:opacity-0 group-has-[:focus-visible]/sidebar-status-slot:absolute group-has-[:focus-visible]/sidebar-status-slot:right-0 group-has-[:focus-visible]/sidebar-status-slot:opacity-0 group-any-hover/sidebar-row:absolute group-any-hover/sidebar-row:right-0 group-any-hover/sidebar-row:opacity-0",
        )}
      >
        {state === "running" ? (
          <>
            <NablaRunningArc />
            <span
              data-testid="nabla-row-time"
              data-nabla-row-time=""
              className="shrink-0 tabular-nums text-sidebar-muted-foreground"
            >
              <WorkingDuration
                environmentId={thread.environmentId}
                startedAt={resolveWorkingStartedAt(thread)}
              />
            </span>
          </>
        ) : state !== null ? (
          <NablaStateWord {...state} />
        ) : showActivityTime ? (
          <NablaRowTime timestamp={resolveThreadActivityTimestamp(thread)} />
        ) : null}
      </span>
      {onSettle ? (
        <span
          data-testid="nabla-row-settle-slot"
          data-nabla-row-settle-slot=""
          className="pointer-events-none absolute inset-y-0 right-0 flex items-stretch opacity-0 group-focus-visible/sidebar-row:pointer-events-auto group-focus-visible/sidebar-row:static group-focus-visible/sidebar-row:opacity-100 has-[:focus-visible]:pointer-events-auto has-[:focus-visible]:static has-[:focus-visible]:opacity-100 group-any-hover/sidebar-row:pointer-events-auto group-any-hover/sidebar-row:static group-any-hover/sidebar-row:opacity-100"
        >
          <Tooltip>
            <TooltipTrigger
              render={
                <button
                  type="button"
                  aria-label="Settle thread"
                  onClick={onSettle}
                  onPointerDown={onPointerDown}
                  className="-mr-1 inline-flex cursor-pointer items-center gap-1 rounded-md bg-transparent px-1.5 text-xs text-muted-foreground hover:text-foreground focus-visible:-my-0.5 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                />
              }
            >
              <CheckIcon className="size-3.5" />
              Settle
            </TooltipTrigger>
            <TooltipPopup>Settle thread</TooltipPopup>
          </Tooltip>
        </span>
      ) : null}
    </span>
  );
}

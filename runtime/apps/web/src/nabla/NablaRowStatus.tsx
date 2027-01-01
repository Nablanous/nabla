import { toServerClock } from "@nabla-engine/client-runtime/clock";
import { formatWorkingDurationLabel } from "@nabla-engine/client-runtime/state/models";
import { resolveThreadActivityTimestamp } from "@nabla-engine/client-runtime/state/thread-sort";
import type { EnvironmentId } from "@nabla-engine/contracts";
import { CheckIcon, type LucideIcon } from "lucide-react";
import type { MouseEventHandler, PointerEventHandler, ReactNode } from "react";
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

/** The one thing a row offers at its end: settling a chat, or throwing a draft away. */
interface NablaRowAction {
  /** Its accessible name and tooltip. */
  readonly name: string;
  readonly word: string;
  readonly icon: LucideIcon;
  readonly onClick: MouseEventHandler;
  readonly onPointerDown?: PointerEventHandler | undefined;
}

/** A row's end: how the chat stands, which gives way to the row's action on hover or focus. */
export function NablaRowEnd({
  children,
  action,
}: {
  readonly children: ReactNode;
  readonly action?: NablaRowAction | undefined;
}) {
  return (
    <span
      data-nabla-row-status-slot=""
      className="group/sidebar-status-slot relative ml-auto flex h-4 min-w-8 shrink-0 items-stretch justify-end text-xs"
    >
      <span
        data-nabla-row-status-content=""
        className={cn(
          "flex items-center self-center justify-self-end gap-1.5",
          action &&
            "pointer-events-none group-focus-visible/sidebar-row:absolute group-focus-visible/sidebar-row:right-0 group-focus-visible/sidebar-row:opacity-0 group-has-[:focus-visible]/sidebar-status-slot:absolute group-has-[:focus-visible]/sidebar-status-slot:right-0 group-has-[:focus-visible]/sidebar-status-slot:opacity-0 group-any-hover/sidebar-row:absolute group-any-hover/sidebar-row:right-0 group-any-hover/sidebar-row:opacity-0",
        )}
      >
        {children}
      </span>
      {action ? (
        <span
          data-testid="nabla-row-action-slot"
          data-nabla-row-action-slot=""
          className="pointer-events-none absolute inset-y-0 right-0 flex items-stretch opacity-0 group-focus-visible/sidebar-row:pointer-events-auto group-focus-visible/sidebar-row:static group-focus-visible/sidebar-row:opacity-100 has-[:focus-visible]:pointer-events-auto has-[:focus-visible]:static has-[:focus-visible]:opacity-100 group-any-hover/sidebar-row:pointer-events-auto group-any-hover/sidebar-row:static group-any-hover/sidebar-row:opacity-100"
        >
          <Tooltip>
            <TooltipTrigger
              render={
                <button
                  type="button"
                  aria-label={action.name}
                  onClick={action.onClick}
                  onPointerDown={action.onPointerDown}
                  className="-mr-1 inline-flex cursor-pointer items-center gap-1 rounded-md bg-transparent px-1.5 text-xs text-muted-foreground hover:text-foreground focus-visible:-my-0.5 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                />
              }
            >
              <action.icon className="size-3.5" />
              {action.word}
            </TooltipTrigger>
            <TooltipPopup>{action.name}</TooltipPopup>
          </Tooltip>
        </span>
      ) : null}
    </span>
  );
}

/** The end of a started chat's row: the arc and its time, a word, or when it was last active. */
export function NablaRowStatus({
  thread,
  state,
  onSettle,
  onPointerDown,
}: {
  thread: SidebarThreadSummary;
  state: NablaStateWords | "running" | null;
  onSettle: MouseEventHandler | undefined;
  onPointerDown?: PointerEventHandler;
}) {
  return (
    <NablaRowEnd
      action={
        onSettle && {
          name: "Settle thread",
          word: "Settle",
          icon: CheckIcon,
          onClick: onSettle,
          onPointerDown,
        }
      }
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
      ) : (
        <NablaRowTime timestamp={resolveThreadActivityTimestamp(thread)} />
      )}
    </NablaRowEnd>
  );
}

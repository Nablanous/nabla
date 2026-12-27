import { type ReactNode } from "react";
import type { HandoffTimelineRun } from "@nabla-engine/client-runtime/handoff";
import type { RunId, ScopedThreadRef } from "@nabla-engine/contracts";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../ui/tooltip";
import { cn } from "~/lib/utils";
import { type TimestampFormat } from "@nabla-engine/contracts/settings";
import { formatChatTimestampTooltip, formatDayAwareTimestamp } from "../../timestampFormat";
import { useNablaEmbedded } from "../../nabla/nablaEmbedded";
import { NablaTurnAuthorHeader } from "../../nabla/NablaTurnAuthorHeader";

export const MESSAGE_HEADING_LEVEL = 3;

export function MessageAuthorHeading({
  children,
  assistant,
}: {
  children: string;
  assistant?:
    | {
        readonly threadRef: ScopedThreadRef | null;
        readonly runs: ReadonlyArray<HandoffTimelineRun>;
        readonly runId: RunId | null | undefined;
      }
    | undefined;
}) {
  const insideNabla = useNablaEmbedded();
  if (insideNabla && assistant) {
    return (
      <NablaTurnAuthorHeader
        fallbackName={children}
        threadRef={assistant.threadRef}
        runs={assistant.runs}
        runId={assistant.runId}
      />
    );
  }
  return <h3 className="sr-only select-none">{children}</h3>;
}

export function TimelineRowTimestamp({
  createdAt,
  timestampFormat,
  className,
  alwaysVisible = false,
}: {
  createdAt: string;
  timestampFormat: TimestampFormat;
  className?: string;
  alwaysVisible?: boolean;
}) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <span
            className={cn(
              "pointer-events-none absolute me-1 shrink-0 whitespace-nowrap rounded-md text-muted-foreground text-xs tabular-nums opacity-0 group-hover/timeline-row:pointer-events-auto group-hover/timeline-row:static group-hover/timeline-row:opacity-100 group-focus-within/timeline-row:pointer-events-auto group-focus-within/timeline-row:static group-focus-within/timeline-row:opacity-100",
              alwaysVisible && "pointer-events-auto static opacity-100",
              className,
            )}
          />
        }
      >
        {formatDayAwareTimestamp(createdAt, timestampFormat)}
      </TooltipTrigger>
      <TooltipPopup>{formatChatTimestampTooltip(createdAt, timestampFormat)}</TooltipPopup>
    </Tooltip>
  );
}

export function ActivityShimmerOverlay({ children }: { children: ReactNode }) {
  return (
    <span
      aria-hidden
      className="live-activity-focus pointer-events-none absolute inset-y-0 select-none"
    >
      <span className="live-activity-focus-counter block">
        <span className="live-activity-focus-aligned block text-foreground">{children}</span>
      </span>
    </span>
  );
}

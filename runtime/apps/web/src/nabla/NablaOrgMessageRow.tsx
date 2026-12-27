import { ChevronDownIcon, MessagesSquareIcon } from "lucide-react";
import { use, useState } from "react";

import { findRevealRef } from "../components/chat/markdownFindContext";
import { MessageAuthorHeading } from "../components/chat/TimelineRowParts";
import { TimelineRowCtx, type TimelineRow } from "../components/chat/timelineRowContext";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { cn } from "~/lib/utils";
import { formatChatTimestampTooltip, formatDayAwareTimestamp } from "../timestampFormat";
import {
  type NablaOrgMessage,
  nablaOrgMessageFirstLine,
  nablaOrgMessageLabel,
  nablaOrgMessageToggleLabel,
} from "./nablaOrgMessages";

export function NablaOrgMessageRow({
  row,
  orgMessage,
}: {
  readonly row: Extract<TimelineRow, { kind: "message" }>;
  readonly orgMessage: NablaOrgMessage;
}) {
  const ctx = use(TimelineRowCtx);
  const [expanded, setExpanded] = useState(false);
  const [showRaw, setShowRaw] = useState(false);
  const revealRef = findRevealRef(() => setExpanded(true));

  const body = row.message.text.slice(orgMessage.bodyStart, orgMessage.bodyEnd);
  const label = nablaOrgMessageLabel(orgMessage);
  const firstLine = nablaOrgMessageFirstLine(body);
  const toggleLabel = nablaOrgMessageToggleLabel(orgMessage, firstLine);
  const timestamp = formatDayAwareTimestamp(row.message.createdAt, ctx.timestampFormat);
  const timestampTooltip = formatChatTimestampTooltip(row.message.createdAt, ctx.timestampFormat);
  const bodyMounted = expanded || ctx.findActive;

  return (
    <div
      className="my-1 w-full rounded-xl border border-border/70 bg-card/70 text-foreground"
      data-nabla-org-message="true"
      data-nabla-org-message-kind={orgMessage.kind}
    >
      <MessageAuthorHeading>{label}</MessageAuthorHeading>
      <div className="relative">
        <button
          type="button"
          aria-expanded={expanded}
          aria-label={toggleLabel}
          data-scroll-anchor-ignore
          onClick={() => setExpanded((value) => !value)}
          className="flex w-full min-w-0 cursor-pointer items-start gap-2.5 rounded-xl px-3 py-2 text-left text-sm transition-colors hover:bg-muted/40 focus-visible:outline-2 focus-visible:outline-ring"
        >
          <MessagesSquareIcon
            aria-hidden="true"
            className="mt-0.5 size-4 shrink-0 text-muted-foreground"
          />
          <span className="min-w-0 flex-1">
            <span className="block truncate pe-14 font-medium text-foreground">{label}</span>
            {firstLine.length > 0 ? (
              <span className="mt-0.5 flex items-center gap-2">
                <span className="min-w-0 flex-1 truncate text-muted-foreground">{firstLine}</span>
                <ChevronDownIcon
                  aria-hidden="true"
                  className={cn(
                    "size-3.5 shrink-0 text-muted-foreground transition-transform",
                    expanded && "rotate-180",
                  )}
                />
              </span>
            ) : (
              <span className="mt-0.5 flex justify-end">
                <ChevronDownIcon
                  aria-hidden="true"
                  className={cn(
                    "size-3.5 shrink-0 text-muted-foreground transition-transform",
                    expanded && "rotate-180",
                  )}
                />
              </span>
            )}
          </span>
        </button>
        <Tooltip>
          <TooltipTrigger
            render={
              <span className="absolute top-2 end-3 text-xs text-muted-foreground tabular-nums" />
            }
          >
            {timestamp}
          </TooltipTrigger>
          <TooltipPopup>{timestampTooltip}</TooltipPopup>
        </Tooltip>
      </div>
      {bodyMounted ? (
        <div
          ref={revealRef}
          hidden={!expanded}
          className="border-t border-border/60 px-3 pt-2.5 pb-3"
          data-thread-find-text="true"
        >
          <div
            className="whitespace-pre-wrap break-words text-sm text-foreground"
            data-nabla-org-message-body="true"
          >
            {body}
          </div>
          <div className="mt-2">
            <button
              type="button"
              aria-expanded={showRaw}
              data-scroll-anchor-ignore
              onClick={() => setShowRaw((value) => !value)}
              className="cursor-pointer rounded-sm text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-2 focus-visible:outline-ring"
            >
              Show what the agent read
            </button>
            {showRaw ? (
              <pre
                data-nabla-org-message-raw="true"
                className="mt-2 max-h-72 overflow-auto rounded-lg border border-border/60 bg-muted/40 p-2.5 font-mono text-xs whitespace-pre-wrap break-words text-muted-foreground"
              >
                {row.message.text}
              </pre>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}

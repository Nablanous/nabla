import type { ContextWindowSnapshot } from "@nabla-engine/client-runtime/state/context-window";
import { GaugeIcon } from "lucide-react";

import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { formatContextWindowTokens } from "../lib/contextWindow";
import { cn } from "../lib/utils";

/**
 * Compact header trigger for per-thread context & provider limits inside Nabla (DE3).
 *
 * Clicking toggles `ThreadDetailsPanel` (where `ThreadDetailsUsage` and `ThreadDetailsContext`
 * live) without introducing a second global Usage surface (O11). Its accessible name intentionally
 * avoids the word "Usage" so global rail-Usage invariants stay unambiguous.
 */
export function NablaHeaderContextTrigger({
  contextWindow,
  detailsOpen,
  onToggleDetails,
}: {
  readonly contextWindow: ContextWindowSnapshot | null;
  readonly detailsOpen: boolean;
  readonly onToggleDetails: () => void;
}) {
  const maxTokens =
    contextWindow?.maxTokens != null && contextWindow.maxTokens > 0
      ? contextWindow.maxTokens
      : null;
  const usedPercent =
    maxTokens !== null && contextWindow?.usedPercentage != null
      ? Math.round(Math.max(0, Math.min(100, contextWindow.usedPercentage)))
      : null;
  const usedTokens =
    contextWindow && contextWindow.usedTokens > 0
      ? formatContextWindowTokens(contextWindow.usedTokens)
      : null;
  const compactLabel = usedPercent !== null ? `${usedPercent}%` : usedTokens;
  const tone =
    usedPercent === null
      ? null
      : usedPercent >= 90
        ? "error"
        : usedPercent >= 80
          ? "warning"
          : null;
  const ariaLabel =
    usedPercent !== null
      ? `Context: ${usedPercent}% used. Toggle thread details`
      : usedTokens !== null
        ? `Context: ${usedTokens} tokens. Toggle thread details`
        : "Thread context and limits";

  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <button
            type="button"
            data-nabla-context-trigger=""
            data-active={detailsOpen ? "true" : undefined}
            aria-label={ariaLabel}
            aria-pressed={detailsOpen}
            onClick={onToggleDetails}
            className={cn(
              "inline-flex h-7 shrink-0 cursor-pointer items-center gap-1 rounded-md px-1.5 text-xs font-medium tabular-nums transition-colors [-webkit-app-region:no-drag] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
              tone === "error"
                ? "text-error-foreground hover:bg-error-surface"
                : tone === "warning"
                  ? "text-warning-foreground hover:bg-warning-surface"
                  : "text-muted-foreground hover:bg-accent hover:text-foreground data-[active=true]:bg-accent data-[active=true]:text-foreground",
            )}
          />
        }
      >
        <GaugeIcon aria-hidden="true" className="size-3.5 shrink-0" />
        {compactLabel !== null ? <span>{compactLabel}</span> : null}
      </TooltipTrigger>
      <TooltipPopup side="bottom">
        <div className="flex flex-col gap-0.5">
          <span>
            {usedPercent !== null
              ? `Context: ${usedPercent}% used`
              : usedTokens !== null
                ? `Context: ${usedTokens} tokens`
                : "Context & limits"}
          </span>
          {contextWindow && maxTokens !== null ? (
            <span className="text-muted-foreground">
              {contextWindow.usedTokens.toLocaleString("en-US")} /{" "}
              {maxTokens.toLocaleString("en-US")} tokens
            </span>
          ) : null}
        </div>
      </TooltipPopup>
    </Tooltip>
  );
}

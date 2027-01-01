import type { NablaEngineClosed } from "@nabla-engine/contracts";
import type { TimestampFormat } from "@nabla-engine/contracts/settings";
import { formatDuration } from "@nabla-engine/shared/usageLimits";

import { formatUpcomingTimestamp } from "../timestampFormat";

/** Returns `closed` while it still holds at `now`, or null once its `until` has passed. */
export const activeClosed = (
  closed: NablaEngineClosed | undefined,
  now: number,
): NablaEngineClosed | null =>
  !closed || (closed.until !== null && Date.parse(closed.until) <= now) ? null : closed;

/** Screen copy for an account that takes no work for any model (D906). */
export function describeAccountClosed(
  closed: NablaEngineClosed,
  timestampFormat: TimestampFormat,
  now: number,
) {
  if (closed.why === "limit") {
    const until = closed.until !== null ? Date.parse(closed.until) : Number.NaN;
    const resetText =
      closed.until !== null && until > now
        ? `Resets in ${formatDuration(until - now)} · ${formatUpcomingTimestamp(closed.until, timestampFormat, now)}`
        : null;
    return {
      kind: "limit" as const,
      label: "Limit reached" as const,
      tone: "warning" as const,
      resetText,
      summary: resetText ? `Limit reached · ${resetText}` : "Limit reached",
    };
  }
  const label =
    closed.because === "plan" ? ("Plan inactive" as const) : ("Access refused" as const);
  return {
    kind: closed.because === "plan" ? ("plan" as const) : ("refused" as const),
    label,
    tone: "error" as const,
    resetText: null,
    summary: label,
  };
}

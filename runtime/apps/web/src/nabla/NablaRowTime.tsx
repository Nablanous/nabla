import { useNowMinute } from "../hooks/useNowMinute";
import { formatRelativeTimeLabel } from "../timestampFormat";

function compactLabel(label: string): string {
  if (label === "just now") return "now";
  return label.endsWith(" ago") ? label.slice(0, -4) : label;
}

/** When a row was last active, in as few letters as say it: `now`, `4m`, `2d`. */
export function NablaRowTime({ timestamp }: { readonly timestamp: string | null }) {
  const nowMinute = useNowMinute();
  if (timestamp === null) return null;
  return (
    <span
      data-testid="nabla-row-time"
      data-nabla-row-time=""
      className="shrink-0 tabular-nums text-sidebar-muted-foreground"
    >
      {compactLabel(formatRelativeTimeLabel(timestamp, Date.parse(`${nowMinute}:00.000Z`)))}
    </span>
  );
}

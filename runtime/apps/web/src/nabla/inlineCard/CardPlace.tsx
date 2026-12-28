import { MonitorIcon } from "lucide-react";

import { cn } from "../../lib/utils";

/** The person's other computer that a card saves or runs on (Nabla D886). This one needs no line. */
export function CardPlace(props: { readonly children: string; readonly className?: string }) {
  return (
    <p
      data-nabla-place=""
      className={cn(
        "flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground",
        props.className,
      )}
    >
      <MonitorIcon aria-hidden className="size-3.5 shrink-0" />
      <span className="min-w-0 wrap-anywhere">{props.children}</span>
    </p>
  );
}

import type { ReactNode } from "react";

/** A card's last line: what is left to say or to look at, then what the person can answer. */
export function CardFoot(props: { readonly children?: ReactNode; readonly answers: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 pt-1 pr-5 pb-4 pl-3">
      <div className="flex min-w-0 flex-wrap items-center">{props.children}</div>
      <div className="ml-auto flex shrink-0 items-center gap-1">{props.answers}</div>
    </div>
  );
}

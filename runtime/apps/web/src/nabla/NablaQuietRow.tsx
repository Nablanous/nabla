import { snoozeWakeLabel } from "@nabla-engine/client-runtime/state/thread-settled";
import { AlarmClockIcon, ChevronDownIcon } from "lucide-react";
import { type ComponentProps, type ReactNode, useRef } from "react";

import { CollapsibleSectionHeader } from "../components/ui/collapsible-section-header";
import { useNowMinute } from "../hooks/useNowMinute";
import { cn } from "../lib/utils";
import type { NablaSettledTail, NablaShelf } from "./nablaSettledTail";
import { NablaStateWord } from "./NablaStateWord";
import "./nablaSidebar.css";

/** The open rows' picture column, which a quiet row keeps: the thread list's or the region's. */
type RowColumn = "list" | "region";

const PICTURE_COLUMN: Readonly<Record<RowColumn, string>> = { list: "w-8", region: "w-5" };
const ROW_SIZE: Readonly<Record<RowColumn, string>> = {
  list: "h-9 gap-2.5",
  region: "h-8 gap-2",
};

/** A line parts what is put away from the open rows above it, and takes no room of its own. */
export const NABLA_SHELF_LINE =
  "relative before:absolute before:inset-x-2 before:top-0 before:h-px before:bg-sidebar-border before:content-['']";

/**
 * What a heading that folds rows says at its end: how many of the folded rows wait for the person,
 * else how many rows it holds. A `null` count is one this client cannot tell.
 */
export function NablaShelfCount(props: {
  readonly waiting: number;
  readonly count: number | null;
}) {
  const { waiting, count } = props;
  if (waiting > 0) {
    return (
      <NablaStateWord
        word={waiting === 1 ? "1 needs you" : `${waiting} need you`}
        look="attention"
      />
    );
  }
  return count === null ? null : <span className="font-normal tabular-nums">{count}</span>;
}

/** The heading of what is put away in a list Nabla draws; it opens and closes those rows. */
export function NablaShelfHeading(props: {
  readonly column: RowColumn;
  readonly label: "Snoozed" | "Settled";
  readonly shelf: NablaShelf;
  /** The rows it holds; `null` when older ones may be missing here. */
  readonly count: number | null;
  /** How many of them wait for the person. */
  readonly waiting?: number;
  /** Whether open rows stand right above it. */
  readonly first: boolean;
}) {
  const { column, label, shelf, count, waiting = 0, first } = props;
  return (
    <li className={cn("list-none", column === "list" && "mx-0.5", first && NABLA_SHELF_LINE)}>
      <CollapsibleSectionHeader
        expanded={shelf.expanded}
        onClick={shelf.toggle}
        data-nabla-shelf={label.toLowerCase()}
        data-nabla-org-row={column === "region" ? "" : undefined}
        // Open, the rows say it themselves.
        accessory={<NablaShelfCount waiting={shelf.expanded ? 0 : waiting} count={count} />}
      >
        {label}
      </CollapsibleSectionHeader>
    </li>
  );
}

/** A conversation put away: one quiet line, with its picture in the open rows' column. */
export function NablaQuietRow({
  column,
  active,
  title,
  face,
  end,
  ...props
}: Omit<ComponentProps<"button">, "title" | "children" | "className"> & {
  readonly column: RowColumn;
  readonly active: boolean;
  readonly title: string;
  readonly face: ReactNode;
  /** What stands at the row's end: its time, or its state. */
  readonly end: ReactNode;
}) {
  return (
    <button
      {...props}
      type="button"
      aria-current={active ? "page" : undefined}
      data-nabla-quiet-row=""
      className={cn(
        "flex w-full cursor-pointer items-center rounded-md px-2.5 text-left outline-none select-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        ROW_SIZE[column],
        active ? "bg-sidebar-row-active" : "hover:bg-sidebar-row-hover",
      )}
    >
      <span
        aria-hidden
        data-nabla-quiet-face=""
        className={cn("flex shrink-0 items-center justify-center", PICTURE_COLUMN[column])}
      >
        {face}
      </span>
      <span data-nabla-quiet-title="" className="min-w-0 flex-1 truncate">
        {title}
      </span>
      {end}
    </button>
  );
}

/** When a snoozed thread comes back; the clock tells the time to go from an age. */
export function NablaWakeTime({ until }: { readonly until: string }) {
  const nowMinute = useNowMinute();
  return (
    <span
      data-nabla-row-time=""
      className="inline-flex shrink-0 items-center gap-1 text-sidebar-muted-foreground tabular-nums"
    >
      <AlarmClockIcon aria-hidden className="size-3" />
      {snoozeWakeLabel(until, { now: `${nowMinute}:00.000Z` })}
    </span>
  );
}

/** Under a list's quiet rows: shows more of them, and folds them back to the first ones. */
export function NablaShowMore(props: {
  readonly column: RowColumn;
  readonly tail: NablaSettledTail;
  /** Whether rows are left to show. */
  readonly more: boolean;
  /** How the threads this client does not hold yet are doing, when there are any. */
  readonly older?: {
    readonly loading: boolean;
    readonly failed: boolean;
    readonly retry: () => void;
  };
}) {
  const { column, tail, more, older } = props;
  const mainRef = useRef<HTMLButtonElement>(null);
  const { showLess } = tail;
  if (!more && showLess === undefined) return null;
  const loading = more && older?.loading === true;
  const button =
    "flex cursor-pointer items-center rounded-md px-2.5 text-xs text-sidebar-muted-foreground outline-none hover:text-sidebar-foreground focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring";
  return (
    <li className="flex list-none">
      <button
        ref={mainRef}
        type="button"
        data-nabla-org-row={column === "region" ? "" : undefined}
        data-sidebar-row="settled:more"
        aria-disabled={loading || undefined}
        onClick={() => {
          if (!more) return showLess?.();
          if (loading) return;
          older?.retry();
          tail.showMore();
        }}
        className={cn(button, ROW_SIZE[column], "min-w-0 flex-1")}
      >
        <span className={cn("flex shrink-0 justify-center", PICTURE_COLUMN[column])}>
          <ChevronDownIcon aria-hidden className={cn("size-3.5", !more && "rotate-180")} />
        </span>
        <span className="truncate">
          {!more
            ? "Show less"
            : loading
              ? "Loading"
              : older?.failed
                ? "Could not load older threads. Retry"
                : "Show more"}
        </span>
      </button>
      {more && showLess ? (
        <button
          type="button"
          onClick={() => {
            // This button goes away; the one beside it stays.
            mainRef.current?.focus({ preventScroll: true });
            showLess();
          }}
          className={cn(button, ROW_SIZE[column], "shrink-0")}
        >
          Show less
        </button>
      ) : null}
    </li>
  );
}

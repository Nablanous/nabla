import { snoozeWakeLabel } from "@nabla-engine/client-runtime/state/thread-settled";
import { AlarmClockIcon, AlarmClockOffIcon, ChevronDownIcon, Undo2Icon } from "lucide-react";
import { type ComponentProps, type ReactNode, useRef } from "react";

import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { useNowMinute } from "../hooks/useNowMinute";
import { cn } from "../lib/utils";
import type { NablaSettledTail } from "./nablaSettledTail";
import { NablaStateWord } from "./NablaStateWord";
import "./nablaSidebar.css";

/** The open rows' picture column, which a quiet row keeps. */
const PICTURE_COLUMN = "w-8";
const ROW_SIZE = "h-9 gap-2.5";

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

export function nablaQuietRowClass(active: boolean) {
  return cn(
    "flex w-full cursor-pointer items-center rounded-md px-2.5 text-left outline-none select-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
    ROW_SIZE,
    active ? "bg-sidebar-row-active" : "hover:bg-sidebar-row-hover",
  );
}

type QuietContent = { title: string; face: ReactNode; end: ReactNode };

export function NablaQuietContent({ title, face, end }: QuietContent) {
  return (
    <>
      <span
        aria-hidden
        data-nabla-quiet-face=""
        className={cn("flex shrink-0 items-center justify-center", PICTURE_COLUMN)}
      >
        {face}
      </span>
      <span data-nabla-quiet-title="" className="min-w-0 flex-1 truncate">
        {title}
      </span>
      {end}
    </>
  );
}

/** A conversation put away: one quiet line, with its picture in the open rows' column. */
export function NablaQuietRow({
  active,
  title,
  face,
  end,
  ...props
}: Omit<ComponentProps<"button">, "title" | "children" | "className"> &
  QuietContent & { active: boolean }) {
  return (
    <button
      {...props}
      type="button"
      aria-current={active ? "page" : undefined}
      data-nabla-quiet-row=""
      className={nablaQuietRowClass(active)}
    >
      <NablaQuietContent title={title} face={face} end={end} />
    </button>
  );
}

export function NablaRestoreButton({
  action,
  isWoke,
  onClick,
  onPointerDown,
}: Pick<ComponentProps<"button">, "onClick" | "onPointerDown"> & {
  action: "unsnooze" | "unsettle";
  isWoke?: boolean;
}) {
  const wake = action === "unsnooze";
  const props = {
    type: "button" as const,
    onClick,
    onPointerDown,
    className: cn(
      "pointer-events-none absolute inset-y-0 right-0 -mr-1 inline-flex cursor-pointer items-center gap-1 rounded-md bg-transparent px-1.5 text-xs text-muted-foreground opacity-0 transition-opacity hover:text-foreground focus-visible:pointer-events-auto focus-visible:opacity-100 group-any-hover/sidebar-row:pointer-events-auto group-any-hover/sidebar-row:opacity-100",
      isWoke && "group-any-hover/sidebar-row:static",
    ),
  };
  return wake ? (
    <button {...props} aria-label="Wake thread now">
      <AlarmClockOffIcon className="mb-px size-3" />
    </button>
  ) : (
    <Tooltip>
      <TooltipTrigger render={<button {...props} aria-label="Un-settle thread" />}>
        <Undo2Icon className="mb-px size-3.5" />
      </TooltipTrigger>
      <TooltipPopup side="top">Un-settle thread</TooltipPopup>
    </Tooltip>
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
  const { tail, more, older } = props;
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
        data-sidebar-row="settled:more"
        aria-disabled={loading || undefined}
        onClick={() => {
          if (!more) return showLess?.();
          if (loading) return;
          older?.retry();
          tail.showMore();
        }}
        className={cn(button, ROW_SIZE, "min-w-0 flex-1")}
      >
        <span className={cn("flex shrink-0 justify-center", PICTURE_COLUMN)}>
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
          className={cn(button, ROW_SIZE, "shrink-0")}
        >
          Show less
        </button>
      ) : null}
    </li>
  );
}

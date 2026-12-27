import * as Schema from "effect/Schema";
import { useState } from "react";

import { useLocalStorage } from "../hooks/useLocalStorage";

/** Settled rows an open list shows until the person asks for more, and how many each ask adds. */
export const NABLA_SETTLED_ROWS = 10;
const NABLA_SETTLED_STEP = 25;

export interface NablaSettledTail {
  /** How many settled rows the list shows. */
  readonly count: number;
  readonly showMore: () => void;
  /** Back to the first rows; absent while they are all it shows. */
  readonly showLess: (() => void) | undefined;
}

/** How far a list of settled rows is open; under another key it starts over. */
export function useNablaSettledTail(scopeKey: string | null): NablaSettledTail {
  const [tail, setTail] = useState({ scopeKey, count: NABLA_SETTLED_ROWS });
  if (tail.scopeKey !== scopeKey) setTail({ scopeKey, count: NABLA_SETTLED_ROWS });
  const count = tail.scopeKey === scopeKey ? tail.count : NABLA_SETTLED_ROWS;
  return {
    count,
    showMore: () =>
      setTail((current) => ({ ...current, count: current.count + NABLA_SETTLED_STEP })),
    showLess:
      count > NABLA_SETTLED_ROWS
        ? () => setTail((current) => ({ ...current, count: NABLA_SETTLED_ROWS }))
        : undefined,
  };
}

/** A folded part of a list: what is put away, under a heading that opens and closes it. */
export interface NablaShelf {
  readonly expanded: boolean;
  readonly toggle: () => void;
}

/** Whether that part of a list Nabla draws is open. It starts folded, and this device remembers. */
export function useNablaShelf(
  name: "organization-settled" | "organization-snoozed" | "personal-agents-settled",
): NablaShelf {
  const [expanded, setExpanded] = useLocalStorage(
    `nabla:sidebar:${name}-open`,
    false,
    Schema.Boolean,
  );
  return { expanded, toggle: () => setExpanded((value) => !value) };
}

/**
 * The settled rows whose number decides whether older ones are read. Only an open list asks.
 * Together they only have to fill the first rows; a list the person took further is filled on
 * its own.
 */
export function nablaSettledDemand<T>(
  lists: ReadonlyArray<{
    readonly rows: readonly T[];
    readonly count: number;
    readonly open: boolean;
  }>,
): readonly T[] {
  const open = lists.filter((list) => list.open);
  const further = open.filter((list) => list.count > NABLA_SETTLED_ROWS);
  if (further.length === 0) return open.flatMap((list) => list.rows);
  const short = further.find((list) => list.rows.length < list.count);
  return (short ?? further.toSorted((left, right) => right.count - left.count)[0]!).rows;
}

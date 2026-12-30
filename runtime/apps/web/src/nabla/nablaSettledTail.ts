import { useState } from "react";

export const NABLA_WORKING_OPEN_KEY = "nabla:sidebar:working-open";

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
  // A shared Show more moves both limits together. An empty organization must not
  // make the engine fetch every older page while the personal side fills the request.
  if (open.length > 1 && open.every((list) => list.count === open[0]!.count)) {
    return open.flatMap((list) => list.rows);
  }
  const further = open.filter((list) => list.count > NABLA_SETTLED_ROWS);
  if (further.length === 0) return open.flatMap((list) => list.rows);
  const short = further.find((list) => list.rows.length < list.count);
  return (short ?? further.toSorted((left, right) => right.count - left.count)[0]!).rows;
}

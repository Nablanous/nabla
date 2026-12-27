/** Counts go up and down in a row that stays the same. */
export const withoutCounts = (key: string) => key.replace(/\d+/gu, "0");

/** What is the only one of its key. Undefined stands for several. */
export const singles = <Entry>(entries: Iterable<Entry>, keyOf: (entry: Entry) => string) => {
  const found = new Map<string, Entry | undefined>();
  for (const entry of entries) {
    const key = keyOf(entry);
    found.set(key, found.has(key) ? undefined : entry);
  }
  return found;
};

/**
 * Finds the rows of a list in its next read, each given by its words: where the only one of its
 * words was and is. What draws a row may show another one by now, so nothing else tells which it is.
 */
export const knownRows = (
  before: ReadonlyArray<string>,
  after: ReadonlyArray<string>,
): ReadonlyMap<number, number> => {
  const now = singles(after.keys(), (index) => after[index]!);
  const known = new Map<number, number>();
  for (const [key, index] of singles(before.keys(), (at) => before[at]!)) {
    const match = now.get(key);
    if (index !== undefined && match !== undefined) known.set(index, match);
  }
  return known;
};

export interface Between {
  readonly before: ReadonlyArray<number>;
  readonly after: ReadonlyArray<number>;
  /** The same known row comes next in both. */
  readonly closed: boolean;
}

/** The rows below each known row and above them all, up to the next one known. */
export const betweenKnown = (
  known: ReadonlyMap<number, number>,
  before: number,
  after: number,
): ReadonlyArray<Between> => {
  const sections = (count: number, knownAt: (index: number) => number | undefined) => {
    let section = { rows: new Array<number>(), next: undefined as number | undefined };
    const found = new Map<number | undefined, typeof section>([[undefined, section]]);
    for (let index = 0; index < count; index += 1) {
      const row = knownAt(index);
      if (row === undefined) {
        section.rows.push(index);
      } else {
        section.next = row;
        found.set(row, (section = { rows: [], next: undefined }));
      }
    }
    return found;
  };
  const matches = new Set(known.values());
  const now = sections(after, (index) => (matches.has(index) ? index : undefined));
  return Array.from(
    sections(before, (index) => known.get(index)),
    ([row, { next, rows }]) => {
      const match = now.get(row)!;
      return { before: rows, after: match.rows, closed: match.next === next };
    },
  );
};

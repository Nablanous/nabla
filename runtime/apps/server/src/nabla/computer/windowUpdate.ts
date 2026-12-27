import { betweenKnown, knownRows, singles, withoutCounts } from "../sameRows.ts";
import { rowText, type WindowRow } from "./windowRows.ts";

/** A row with the number an agent uses for it. Text that cannot be acted on has none. */
export interface NumberedRow extends WindowRow {
  readonly ref: number | undefined;
}

export interface WindowUpdate {
  readonly rows: ReadonlyArray<NumberedRow>;
  readonly added: ReadonlySet<NumberedRow>;
  /** Rows that now read differently, and how they read before. */
  readonly changed: ReadonlyMap<NumberedRow, string>;
  readonly gone: ReadonlyArray<NumberedRow>;
}

/** What one list shows before it asks for `find`. */
const MAX_LISTED_ROWS = 300;
const MAX_LISTED_CHARS = 20_000;

/** How rows are told apart: by name, and by all that is with it where several share one. */
const wordsOf = (...reads: ReadonlyArray<ReadonlyArray<WindowRow>>) => {
  // `Remove 1` and `Remove 2` in a list may trade their entries.
  const nameOf = ({ entry, key }: WindowRow) => (entry === undefined ? key : withoutCounts(key));
  const shared = new Set<string>();
  for (const rows of reads) {
    for (const [name, row] of singles(rows, nameOf)) if (row === undefined) shared.add(name);
  }
  return (row: WindowRow) =>
    shared.has(nameOf(row))
      ? [row.key, row.content, row.entry ?? row.anchor ?? row.place].join("|")
      : row.key;
};

/** What a row reads where the rows around it are known. A count next to a button may go up. */
const wordsInPlace = ({ content, entry, key, name, role }: WindowRow) =>
  role === "Text" && entry === undefined && !/\p{L}/u.test(name) ? role : `${key}|${content}`;

/** What the agent used, by number, and the text it put there if it did. */
export type Used = ReadonlyMap<number, string | undefined>;

/**
 * Whether a row that the agent used is still the same one with something else in it. It is when it
 * holds the text it was given, or when its entry has more in it that only that entry says.
 */
const madeBy = (used: Used, before: ReadonlyArray<NumberedRow>) => {
  const isUsed = ({ ref }: NumberedRow) => ref !== undefined && used.has(ref);
  const words = ({ content, key }: WindowRow) => `${withoutCounts(key)}|${content}`;
  const told = new Set<string | undefined>();
  for (const row of used.size === 0 ? [] : singles(before, words).values()) {
    if (row?.entry !== undefined && !isUsed(row)) told.add(row.entry);
  }
  return (was: NumberedRow, is: WindowRow) =>
    isUsed(was) && was.key === is.key && (used.get(was.ref!) === is.content || told.has(was.entry));
};

/** Finds each row of a new read among those of an earlier one, by its index there. */
const matchRows = (
  before: ReadonlyArray<NumberedRow>,
  rows: ReadonlyArray<WindowRow>,
  used: Used = new Map(),
): ReadonlyArray<number | undefined> => {
  const earlier = new Array<number | undefined>(rows.length).fill(undefined);
  const taken = new Set<number>();
  const take = (index: number, old: number) => {
    earlier[index] = old;
    taken.add(old);
  };
  const words = wordsOf(before, rows);
  const known = knownRows(before.map(words), rows.map(words));
  for (const [old, index] of known) take(index, old);
  const isOwnChange = madeBy(used, before);
  for (const section of betweenKnown(known, before.length, rows.length)) {
    const { after, closed } = section;
    const alike =
      closed &&
      section.before.length === after.length &&
      section.before.every((old, at) => {
        const [was, is] = [before[old]!, rows[after[at]!]!];
        return wordsInPlace(was) === wordsInPlace(is) || isOwnChange(was, is);
      });
    if (alike) section.before.forEach((old, at) => take(after[at]!, old));
  }
  const anchors = singles(before.keys(), (old) => before[old]!.anchor ?? "");
  for (const [anchor, index] of singles(rows.keys(), (at) => rows[at]!.anchor ?? "")) {
    const old = anchors.get(anchor);
    if (anchor === "" || index === undefined || old === undefined) continue;
    if (earlier[index] === undefined && !taken.has(old)) take(index, old);
  }
  // Text that changed in place, such as a status line: it follows the same row as before.
  rows.forEach((row, index) => {
    if (earlier[index] !== undefined || row.role !== "Text") return;
    const previous = index === 0 ? -1 : earlier[index - 1];
    if (previous === undefined || taken.has(previous + 1)) return;
    const candidate = before[previous + 1];
    if (candidate?.role === "Text" && candidate.place === row.place) take(index, previous + 1);
  });
  return earlier;
};

/**
 * Numbers what can be acted on. A control keeps its number while it is certainly the same one, and
 * a number never goes to another, so one that an agent still remembers cannot hit something else.
 */
export const numberRows = (
  before: ReadonlyArray<NumberedRow>,
  rows: ReadonlyArray<WindowRow>,
  next: () => number,
  used?: Used,
): ReadonlyArray<NumberedRow> => {
  const earlier = matchRows(before, rows, used);
  return rows.map((row, index) => ({
    ...row,
    ref: row.token === undefined ? undefined : (before[earlier[index] ?? -1]?.ref ?? next()),
  }));
};

/** While a window waits for a dialog, the entries of its lists are off with it, which is no news. */
export const stillOn = (
  before: ReadonlyArray<NumberedRow>,
  rows: ReadonlyArray<NumberedRow>,
): ReadonlyArray<NumberedRow> => {
  const isOff = ({ states }: NumberedRow) => states.includes("disabled");
  const on = new Set(before.filter((row) => !isOff(row)).map(({ ref }) => ref));
  return rows.map((row) =>
    row.ref !== undefined && on.has(row.ref) && isOff(row)
      ? { ...row, states: row.states.filter((state) => state !== "disabled") }
      : row,
  );
};

/** What is different from what an agent was told. */
export const changesSince = (
  told: ReadonlyArray<NumberedRow>,
  rows: ReadonlyArray<NumberedRow>,
): WindowUpdate => {
  const earlier = matchRows(told, rows);
  const numbered = new Map(told.map((row, index) => [row.ref, index]));
  const added = new Set<NumberedRow>();
  const changed = new Map<NumberedRow, string>();
  const left = new Set(told.keys());
  rows.forEach((row, index) => {
    const at = row.ref === undefined ? earlier[index] : numbered.get(row.ref);
    const old = at === undefined ? undefined : told[at];
    if (at === undefined || old === undefined || old.ref !== row.ref) {
      added.add(row);
      return;
    }
    left.delete(at);
    if (rowText(old) !== rowText(row)) changed.set(row, rowText(old));
  });
  // The rows of a table go by their numbers, which say nothing about what is in them.
  const headings = singles(
    [...left].filter((index) => told[index]!.role === "Custom" && told[index]!.ref === undefined),
    (index) => rowText(told[index]!),
  );
  for (const row of added) {
    const at = row.ref === undefined ? headings.get(rowText(row)) : undefined;
    if (at !== undefined && left.delete(at)) added.delete(row);
  }
  return { rows, added, changed, gone: [...left].map((index) => told[index]!) };
};

const line = (row: NumberedRow, indent: number) =>
  `${" ".repeat(indent)}${row.ref === undefined ? "" : `${row.ref} `}${rowText(row)}`;

export const listRows = (rows: ReadonlyArray<NumberedRow>): string => {
  const shown: Array<string> = [];
  let chars = 0;
  for (const row of rows) {
    const text = line(row, Math.min(row.depth, 8));
    chars += text.length + 1;
    if (shown.length === MAX_LISTED_ROWS || chars > MAX_LISTED_CHARS) {
      shown.push(`… ${rows.length - shown.length} more rows. Pass \`find\` to get to them.`);
      break;
    }
    shown.push(text);
  }
  return shown.join("\n");
};

/** What one entry of a list has at most. With more in it, it is a folder or a page. */
const MAX_ENTRY_ROWS = 24;
const MAX_ROWS_AFTER_TEXT = 4;

/** What belongs to a row that was found: the buttons next to a name, the field after its label. */
const companionsOf = (rows: ReadonlyArray<NumberedRow>) => {
  const entries = Map.groupBy(rows, (row) => row.entry);
  return (row: NumberedRow, at: number): ReadonlyArray<NumberedRow> => {
    if (row.entry !== undefined) {
      // A file is an entry of its own, and what is around it is a folder.
      const isLeaf = (rows[at + 1]?.depth ?? 0) <= row.depth;
      if (isLeaf && (row.role === "ListItem" || row.role === "TreeItem")) return [];
      const entry = entries.get(row.entry)!;
      return entry.length > MAX_ENTRY_ROWS ? [] : entry;
    }
    if (row.role !== "Text") return [];
    const after = rows.slice(at + 1, at + 1 + MAX_ROWS_AFTER_TEXT);
    const end = after.findIndex(({ depth, role }) => role === "Text" || depth < row.depth);
    return end < 0 ? after : after.slice(0, end);
  };
};

/** The rows with any of the `a|b` words in them, with what belongs to them and what they sit in. */
export const findRows = (rows: ReadonlyArray<NumberedRow>, find: string) => {
  const words = find
    .toLowerCase()
    .split("|")
    .map((word) => word.trim())
    .filter((word) => word !== "");
  const companions = companionsOf(rows);
  const kept = new Set<NumberedRow>();
  let matches = 0;
  const above: Array<NumberedRow> = [];
  rows.forEach((row, index) => {
    while (above.length > 0 && above.at(-1)!.depth >= row.depth) above.pop();
    const text = rowText(row).toLowerCase();
    if (words.some((word) => text.includes(word))) {
      matches += 1;
      for (const shown of [...above, row, ...companions(row, index)]) kept.add(shown);
    }
    above.push(row);
  });
  return { matches, rows: rows.filter((row) => kept.has(row)) };
};

/** `3, 7-12`: numbers that no longer stand for anything. */
const refRanges = (refs: ReadonlyArray<number>) => {
  const sorted = refs.toSorted((left, right) => left - right);
  const ranges: Array<string> = [];
  for (let start = 0; start < sorted.length;) {
    let end = start;
    while (sorted[end + 1] === sorted[end]! + 1) end += 1;
    ranges.push(end === start ? `${sorted[start]}` : `${sorted[start]}-${sorted[end]}`);
    start = end + 1;
  }
  return ranges.join(", ");
};

/**
 * What changed, one line each: `~` reads differently, `+` is new, `-` is gone. Undefined when so
 * much did that the whole list says it better.
 */
export const describeUpdate = (update: WindowUpdate): string | undefined => {
  const total = update.added.size + update.changed.size + update.gone.length;
  if (total > Math.max(12, update.rows.length * 0.6)) return undefined;
  const lines: Array<string> = [];
  for (const row of update.rows) {
    if (update.added.has(row)) lines.push(`+ ${line(row, 0)}`);
    const was = update.changed.get(row);
    if (was !== undefined) {
      lines.push(row.ref === undefined ? `~ ${rowText(row)} (was ${was})` : `~ ${line(row, 0)}`);
    }
  }
  const refs = update.gone.flatMap((row) => (row.ref === undefined ? [] : [row.ref]));
  for (const row of update.gone) if (row.ref === undefined) lines.push(`- ${rowText(row)}`);
  if (refs.length > 0) lines.push(`- ${refRanges(refs)}`);
  return lines.join("\n");
};

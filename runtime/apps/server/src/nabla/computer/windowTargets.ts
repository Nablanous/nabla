import * as Result from "effect/Result";

import { closeTo, copiedFrom, LABEL_CHARS, nameFitter } from "../nameFit.ts";
import { rowText } from "./windowRows.ts";
import type { NumberedRow } from "./windowUpdate.ts";

/** What the row is for: a press, or text and options that go into it. */
export type NameUse = "press" | "field";

/** Nothing is called that yet, or several rows are and an agent has to say which. */
export interface NameMiss {
  readonly several: boolean;
  readonly message: string;
}

const FIELDS: ReadonlySet<string> = new Set(["Edit", "Document", "ComboBox", "Slider", "Spinner"]);
/** `Delete` is not `Delete all`, so one of these goes by all that is on it. */
const COMMANDS: ReadonlySet<string> = new Set(["Button", "HeaderItem", "MenuItem", "SplitButton"]);
const RANKS = [0, 1, 2, 3] as const;
/** The text in one of these is what a person calls it by. */
const LABELLED: ReadonlySet<string> = new Set([
  "Button",
  "CheckBox",
  "DataItem",
  "HeaderItem",
  "Hyperlink",
  "ListItem",
  "MenuItem",
  "RadioButton",
  "SplitButton",
  "TabItem",
  "TreeItem",
]);
const MAX_CHOICES = 6;
const MAX_CLOSE = 4;

const clip = (text: string, limit: number) =>
  text.length <= limit ? text : `${text.slice(0, limit - 1)}…`;
const oneLine = (text: string) => text.replace(/\s+/gu, " ").trim();

interface Candidate {
  readonly row: NumberedRow;
  readonly names: ReadonlyArray<string>;
  /** What else is on it, or stands right before it. */
  readonly labels: ReadonlyArray<string>;
}

/** The text in each control, by its place among the rows. */
const textsInside = (rows: ReadonlyArray<NumberedRow>) => {
  const texts = new Map<NumberedRow, Array<string>>();
  const above: Array<NumberedRow> = [];
  for (const row of rows) {
    while (above.length > 0 && above.at(-1)!.depth >= row.depth) above.pop();
    if (row.ref !== undefined) above.push(row);
    const around = above.at(-1);
    if (row.role !== "Text" || around === undefined || !LABELLED.has(around.role)) continue;
    texts.set(around, [...(texts.get(around) ?? []), row.name]);
  }
  return texts;
};

/** The label of a field without a name: the text before it, unless labels and fields are apart. */
const labelBefore = (rows: ReadonlyArray<NumberedRow>, at: number) => {
  const label = rows[at - 1];
  if (label?.role !== "Text") return [];
  const next = rows[at + 1];
  const areApart = rows[at - 2]?.role === "Text" && next !== undefined && FIELDS.has(next.role);
  return areApart ? [] : [label.name];
};

const candidatesFor = (
  rows: ReadonlyArray<NumberedRow>,
  use: NameUse,
): ReadonlyArray<Candidate> => {
  const texts = textsInside(rows);
  return rows.flatMap((row, at) => {
    const isField = FIELDS.has(row.role);
    if (row.ref === undefined || (use === "field" && !isField && !row.writable)) return [];
    // Without a name it goes by what its app calls it, which is seldom what a person sees.
    const called = row.key.slice(row.role.length + 1);
    const unnamed = row.name === "" || row.anchor?.startsWith(`${row.key}|`) === true;
    const labels = isField ? (unnamed ? labelBefore(rows, at) : []) : [row.value];
    return [
      {
        row,
        names: [row.name === "" ? called : row.name].filter((name) => name !== ""),
        labels: [...labels, ...(texts.get(row) ?? [])].filter((name) => name !== ""),
      },
    ];
  });
};

const isInside = (rows: ReadonlyArray<NumberedRow>, inner: NumberedRow, outer: NumberedRow) => {
  const from = rows.indexOf(outer);
  const to = rows.indexOf(inner);
  return to > from && rows.slice(from + 1, to + 1).every(({ depth }) => depth > outer.depth);
};

/** The name of what a row sits in. */
const parentName = (rows: ReadonlyArray<NumberedRow>, row: NumberedRow) => {
  let { depth } = row;
  for (let at = rows.indexOf(row) - 1; at >= 0 && depth > 0; at -= 1) {
    if (rows[at]!.depth >= depth) continue;
    if (rows[at]!.name !== "") return rows[at]!.name;
    depth = rows[at]!.depth;
  }
  return "";
};

/** A row with its number and what it sits in, for an agent to choose from. */
const choiceOf = (rows: ReadonlyArray<NumberedRow>, row: NumberedRow) => {
  const around = row.entry === undefined ? parentName(rows, row) : oneLine(row.entry);
  const text = `${row.ref} ${clip(rowText(row), 80)}`;
  return around === "" || rowText(row).includes(around) ? text : `${text} in "${clip(around, 60)}"`;
};

const textsOf = ({ labels, names }: Candidate) => [...names, ...labels];
const goesByBeginning = (role: string, text: string) =>
  role === "Hyperlink" ? text.length > LABEL_CHARS : !COMMANDS.has(role);

/** How well a name fits a row, best first: its name, the text on it, how either begins. */
const rankOf = (candidate: Candidate, fit: ReturnType<typeof nameFitter>) => {
  const names = candidate.names.map(fit);
  if (names.includes("whole")) return 0;
  if (names.includes("said")) return 1;
  const labels = candidate.labels.map(fit);
  if (labels.includes("whole") || labels.includes("said")) return 2;
  const { role } = candidate.row;
  const begins = (text: string) => fit(text) === "begins" && goesByBeginning(role, text);
  return textsOf(candidate).some(begins) ? 3 : undefined;
};

/**
 * Finds what an agent means by a name: the row called exactly that, or with that text on it, or
 * else the only one whose name begins with it. What is merely close may be another thing.
 */
export const findByName = (
  rows: ReadonlyArray<NumberedRow>,
  name: string,
  use: NameUse,
): Result.Result<number, NameMiss> => {
  const candidates = candidatesFor(rows, use);
  const fit = nameFitter(name);
  const ranked = candidates.map((candidate) => ({
    row: candidate.row,
    rank: rankOf(candidate, fit),
  }));
  const pools = [
    ...RANKS.map((wanted) => ranked.filter(({ rank }) => rank === wanted)),
    copiedFrom(ranked, name, ({ row }) => ({
      number: row.ref,
      texts: row.name === "" ? [] : [rowText({ ...row, value: "", states: [] }), rowText(row)],
    })),
  ];
  for (const pool of pools) {
    const found = narrow(
      rows,
      pool.map(({ row }) => row),
    );
    if (found.length === 0) continue;
    if (found.length === 1) return Result.succeed(found[0]!.ref!);
    const choices = found
      .slice(0, MAX_CHOICES)
      .map((row) => choiceOf(rows, row))
      .join("; ");
    const more = found.length - MAX_CHOICES;
    return Result.fail({
      several: true,
      message: `fits ${found.length} things called "${name}". Use the number of one: ${choices}${more > 0 ? `; and ${more} more` : ""}.`,
    });
  }
  if (/^\d+$/u.test(name) && rows.some(({ ref }) => ref === Number(name))) {
    return Result.succeed(Number(name));
  }
  return Result.fail({ several: false, message: missOf(rows, candidates, name, use) });
};

const narrow = (
  rows: ReadonlyArray<NumberedRow>,
  found: ReadonlyArray<NumberedRow>,
): ReadonlyArray<NumberedRow> => {
  if (found.length < 2) return found;
  const either = (some: ReadonlyArray<NumberedRow>, all: ReadonlyArray<NumberedRow>) =>
    some.length > 0 ? some : all;
  const own = either(
    found.filter(({ closesWindow }) => !closesWindow),
    found,
  );
  const left = either(
    own.filter(({ states }) => !states.includes("disabled")),
    own,
  );
  // A column is called like the field that fills it, and a press on a field changes nothing.
  const named = left.some(({ role }) => FIELDS.has(role))
    ? left.filter(({ role }) => role !== "HeaderItem")
    : left;
  // What an open menu or drop-down shows goes before what it covers.
  const openers = rows.filter(({ role }) => role === "ComboBox" || role === "MenuItem");
  const popped = named.filter(
    (row) =>
      (row.role === "MenuItem" || row.role === "ListItem") &&
      row.frame !== undefined &&
      openers.some((opener) => isInside(rows, row, opener)),
  );
  const shown = either(popped, named);
  // The text in a combo box is its own.
  return shown.filter(
    (row) =>
      !shown.some(
        (other) => other.role === "ComboBox" && other !== row && isInside(rows, row, other),
      ),
  );
};

const missOf = (
  rows: ReadonlyArray<NumberedRow>,
  candidates: ReadonlyArray<Candidate>,
  name: string,
  use: NameUse,
) => {
  const miss = `found ${use === "field" ? "no field" : "nothing"} called "${name}".`;
  if (use === "field") {
    const other = findByName(rows, name, "press");
    const row = Result.isSuccess(other) ? rows.find(({ ref }) => ref === other.success) : undefined;
    if (row !== undefined) return `${miss} ${choiceOf(rows, row)} takes no text: click it.`;
  }
  const close = closeTo(candidates, name, textsOf).slice(0, MAX_CLOSE);
  return close.length === 0
    ? miss
    : `${miss} Close to it: ${close.map(({ row }) => choiceOf(rows, row)).join("; ")}.`;
};

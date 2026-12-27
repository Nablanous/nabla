import * as Result from "effect/Result";

import { closeTo, copiedFrom, LABEL_CHARS, nameFitter } from "../nameFit.ts";
import { clip, comparable, itemText } from "./pageLines.ts";
import {
  isListedItem,
  type ListedItem,
  type ListedLine,
  lineText,
  type PageList,
} from "./pageList.ts";

const FIELDS: ReadonlySet<string> = new Set([
  "textbox",
  "searchbox",
  "combobox",
  "spinbutton",
  "slider",
]);
/** `Delete` is not `Delete all`, so one of these goes by all that is on it. */
const COMMANDS: ReadonlySet<string> = new Set([
  "button",
  "menuitem",
  "menuitemcheckbox",
  "menuitemradio",
]);
const MAX_CHOICES = 6;
const MAX_CLOSE = 4;

/** What a step can act on. Plain text can be clicked, and has no number. */
export interface PageTarget {
  readonly ref: string;
  readonly item: ListedItem | undefined;
}

export type TargetUse = "click" | "field";

/** Nothing has that text yet, or several things do and an agent has to say which. */
export interface TargetMiss {
  readonly several: boolean;
  readonly message: string;
}

interface Candidate extends PageTarget {
  readonly line: ListedLine;
  readonly names: ReadonlyArray<string>;
}

export const itemByNumber = (list: PageList, number: number): ListedItem | undefined => {
  for (const { parts } of list) {
    for (const part of parts) if (isListedItem(part) && part.number === number) return part;
  }
  return undefined;
};

/** Where an item stands, for an agent to tell it from others of its name. */
const placeOf = ({ item, line }: Candidate) => {
  if (item === undefined) return `"${clip(lineText(line), 80)}"`;
  const beside = line.parts
    .filter((part) => part !== item)
    .map((part) => (isListedItem(part) ? part.name : part.text))
    .join(" ");
  return `[${item.number} ${itemText(item)}]${beside === "" ? "" : ` beside "${clip(beside, 80)}"`}`;
};

/** The text right before a field that has no name of its own. */
const labelBefore = (line: ListedLine, item: ListedItem, above: ListedLine | undefined) => {
  const before = line.parts[line.parts.indexOf(item) - 1];
  if (before !== undefined) return isListedItem(before) ? "" : before.text;
  if (line.title !== "") return line.title;
  const last = above?.parts.at(-1);
  return last === undefined || isListedItem(last) ? "" : last.text;
};

interface Candidates {
  readonly controls: ReadonlyArray<Candidate>;
  /** Parts of the page that take a click without saying what they are. */
  readonly areas: ReadonlyArray<Candidate>;
  readonly texts: ReadonlyArray<Candidate>;
}

const candidatesFor = (list: PageList, use: TargetUse): Candidates => {
  const fields: Array<Candidate> = [];
  const controls: Array<Candidate> = [];
  const areas: Array<Candidate> = [];
  const texts: Array<Candidate> = [];
  list.forEach((line, index) => {
    for (const part of line.parts) {
      if (!isListedItem(part)) {
        if (part.ref !== undefined) {
          texts.push({ ref: part.ref, item: undefined, line, names: [part.text] });
        }
        continue;
      }
      const field = FIELDS.has(part.role);
      const names = [
        part.name,
        ...(field && part.name === "" ? [part.hint, labelBefore(line, part, list[index - 1])] : []),
        ...(field && part.hint !== "" ? [part.hint] : []),
      ];
      const candidate: Candidate = {
        ref: part.ref,
        item: part,
        line,
        names: names.filter((name) => name !== ""),
      };
      if (field) fields.push(candidate);
      else if (part.role === "") {
        // What it holds is its name when it has none.
        areas.push(part.name === "" ? { ...candidate, names: [wordsIn(line)] } : candidate);
      } else controls.push(candidate);
    }
  });
  return use === "field"
    ? { controls: fields, areas: [], texts: [] }
    : { controls: [...controls, ...fields], areas, texts };
};

const wordsIn = (line: ListedLine) =>
  line.parts.map((part) => (isListedItem(part) ? part.name : part.text)).join(" ");

/** A link may lead anywhere, so only what is longer than a label goes by how it begins. */
const goesByBeginning = (item: ListedItem | undefined, name: string) =>
  item === undefined || item.role === "" || item.role === "link"
    ? name.length > LABEL_CHARS
    : !COMMANDS.has(item.role);

const onlyOne = (
  found: ReadonlyArray<Candidate>,
  text: string,
): Result.Result<PageTarget, TargetMiss> => {
  const [first] = found;
  if (found.length === 1) return Result.succeed(first!);
  const choices = found.slice(0, MAX_CHOICES).map(placeOf);
  const more = found.length - choices.length;
  const how = first!.item === undefined ? "Give more of the text" : "Use the number";
  return Result.fail({
    several: true,
    message: `fits ${found.length} things called "${text}". ${how} of one: ${choices.join("; ")}${more > 0 ? `; and ${more} more` : ""}.`,
  });
};

/**
 * Finds what an agent means by its text: what is called that, or else the only one whose name
 * begins with it. What is merely close may be another thing, unless it is text that does nothing.
 */
export const findTarget = (
  list: PageList,
  text: string,
  use: TargetUse,
): Result.Result<PageTarget, TargetMiss> => {
  const { areas, controls, texts } = candidatesFor(list, use);
  const fit = nameFitter(text);
  for (const wanted of ["whole", "said", "begins"] as const) {
    const fits = ({ item, names }: Candidate) =>
      names.some(
        (name) => fit(name) === wanted && (wanted !== "begins" || goesByBeginning(item, name)),
      );
    for (const pool of [controls, areas]) {
      const found = narrow(pool.filter(fits));
      if (found.length > 0) return onlyOne(found, text);
    }
  }
  const copied = narrow(
    copiedFrom([...controls, ...areas], text, ({ item }) => ({
      number: item?.number,
      texts:
        item === undefined || item.name === "" || item.role === ""
          ? []
          : [`${item.role} ${item.name}`, itemText(item)],
    })),
  );
  if (copied.length > 0) return onlyOne(copied, text);
  const numbered = /^\d+$/u.test(text) ? itemByNumber(list, Number(text)) : undefined;
  if (numbered !== undefined) return Result.succeed({ ref: numbered.ref, item: numbered });

  const close = closeTo([...controls, ...areas], text, ({ names }) => names).slice(0, MAX_CLOSE);
  const wanted = comparable(text);
  const has = (matches: (name: string) => boolean) =>
    narrow(texts.filter(({ names }) => names.some((name) => matches(comparable(name)))));
  const exact = has((name) => name === wanted);
  const read =
    exact.length > 0 || close.length > 0 || wanted.length < 2
      ? exact
      : has((name) => name.includes(wanted));
  if (read.length > 0) return onlyOne(read, text);

  const miss = `found ${use === "field" ? "no field" : "nothing"} called "${text}".`;
  const other = use === "field" ? findTarget(list, text, "click") : undefined;
  const control = other !== undefined && Result.isSuccess(other) ? other.success.item : undefined;
  const hint =
    control !== undefined
      ? ` [${control.number} ${itemText(control)}] takes no text: click it.`
      : close.length > 0
        ? ` Close to it: ${close.map(placeOf).join("; ")}.`
        : "";
  return Result.fail({ several: false, message: `${miss}${hint}` });
};

const narrow = (found: ReadonlyArray<Candidate>): ReadonlyArray<Candidate> => {
  if (found.length < 2) return found;
  const inDialog = found.filter(({ line }) => line.inDialog);
  const shown = inDialog.length > 0 ? inDialog : found;
  const usable = shown.filter(({ item }) => item?.states.includes("disabled") !== true);
  const left = usable.length > 0 ? usable : shown;
  // The picture and the title of an article often lead to the same place.
  const address = left[0]?.item?.url;
  return address !== undefined && left.every(({ item }) => item?.url === address)
    ? left.slice(0, 1)
    : left;
};

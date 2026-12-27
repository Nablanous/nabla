import { betweenKnown, knownRows, singles, withoutCounts } from "../sameRows.ts";
import { isItem, type PageItem, type PageLine } from "./pageLines.ts";
import { isListedItem, type ListedItem, type PageList } from "./pageList.ts";

/** An element keeps the last piece of its ref, whichever read it is from. */
const elementOf = ({ ref }: PageItem) => ref.slice(ref.lastIndexOf("-") + 1);
const itemKey = ({ name, role, url }: PageItem) => JSON.stringify([role, name, url]);
/** What makes a line the one it is, whatever its fields hold and its boxes are ticked. */
const lineKey = ({ kind, parts, title }: PageLine) =>
  JSON.stringify([kind, title, ...parts.map((part) => (isItem(part) ? itemKey(part) : part.text))]);
const leadsSomewhere = (url = "#") => !/^(?:#|javascript:)/iu.test(url);

/**
 * Finds the lines of a page in its next look: those that are still the same ones, and the places of
 * those that may read differently. A line without words of its own is known by the row it is in.
 */
const matchLines = (before: PageList, after: ReadonlyArray<PageLine>) => {
  const old = before.map(lineKey);
  const now = after.map(lineKey);
  const known = knownRows(old, now);
  const same: Array<readonly [number, number]> = [...known];
  const places = new Map<number, number>();
  for (const section of betweenKnown(known, old.length, now.length)) {
    const common = (loose: (key: string) => string) => {
      const differs = section.before.findIndex((line, index) => {
        const match = now[section.after[index]!];
        return match === undefined || loose(old[line]!) !== loose(match);
      });
      return section.before.slice(0, differs < 0 ? section.before.length : differs);
    };
    common(withoutCounts).forEach((line, index) => places.set(line, section.after[index]!));
    const start = common((key) => key);
    const next = [old[section.before[start.length]!], now[section.after[start.length]!]];
    const differing = next.filter((key) => key !== undefined);
    const around = [...start.map((line) => old[line]!), ...differing];
    // Where the same lines come again, nothing says which of them went.
    if (differing.length > 0 && new Set(around).size < around.length) continue;
    start.forEach((line, index) => same.push([line, section.after[index]!]));
  }
  return { same, places };
};

/**
 * Numbers what can be acted on. A thing keeps its number while it is certainly the same, also after
 * the page drew it anew. A number never goes to another, so one that an agent still remembers
 * cannot hit the wrong thing.
 */
export const numberLines = (
  before: PageList,
  lines: ReadonlyArray<PageLine>,
  next: () => number,
): PageList => {
  const old = before.flatMap(({ parts }, line) =>
    parts.filter(isListedItem).map((item) => ({ item, line })),
  );
  const now = lines.flatMap(({ parts }, line) =>
    parts.filter(isItem).map((item) => ({ item, line })),
  );
  const numbers = new Map<PageItem, number>();
  const gone = new Set(old.map(({ item }) => item.number));
  const keep = ({ number }: ListedItem, item: PageItem) => {
    if (!numbers.has(item) && gone.delete(number)) numbers.set(item, number);
  };

  const { places, same } = matchLines(before, lines);
  for (const [was, is] of same) {
    const items = lines[is]!.parts.filter(isItem);
    before[was]!.parts.filter(isListedItem).forEach((item, index) => keep(item, items[index]!));
  }
  const singleBefore = singles(old, ({ item }) => itemKey(item));
  const singleNow = singles(now, ({ item }) => itemKey(item));
  const elements = new Map(old.map((entry) => [elementOf(entry.item), entry]));
  for (const { item, line } of now) {
    const was = elements.get(elementOf(item));
    if (was === undefined) continue;
    const single =
      singleBefore.get(itemKey(was.item)) !== undefined &&
      singleNow.get(itemKey(item)) !== undefined;
    if (single || places.get(was.line) === line) keep(was.item, item);
  }
  for (const [key, was] of singleBefore) {
    const is = singleNow.get(key);
    if (was !== undefined && is !== undefined && leadsSomewhere(is.item.url)) {
      keep(was.item, is.item);
    }
  }
  return lines.map((line) => ({
    ...line,
    parts: line.parts.map((part) =>
      isItem(part) ? { ...part, number: numbers.get(part) ?? next() } : part,
    ),
  }));
};

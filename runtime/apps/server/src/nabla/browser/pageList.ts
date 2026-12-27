import {
  addressName,
  clip,
  isItem,
  itemText,
  leadText,
  type PageItem,
  type PageLine,
  type PageText,
} from "./pageLines.ts";

/** Something to click or fill in, with the number an agent uses for it. */
export interface ListedItem extends PageItem {
  readonly number: number;
}
export type ListedPart = ListedItem | PageText;
export interface ListedLine extends Omit<PageLine, "parts"> {
  readonly parts: ReadonlyArray<ListedPart>;
}
export type PageList = ReadonlyArray<ListedLine>;

/** Longer results end up in a file that an agent has to open. */
const PART_BYTES = 16_000;
const MAX_LINE_CHARS = 4_000;
const MAX_INDENT = 6;
const MAX_OLD_CHARS = 160;
/** More lines than this times each other are compared as a whole. */
const MAX_COMPARED = 2_000_000;

export const isListedItem = (part: ListedPart): part is ListedItem => isItem(part);
export const itemsOf = (list: PageList) => list.flatMap(({ parts }) => parts.filter(isListedItem));

const partText = (part: PageItem | PageText) =>
  isItem(part) ? itemText(part) : part.image ? `(image: ${part.text})` : part.text;
const numbered = (part: ListedPart) => {
  if (!isListedItem(part)) return partText(part);
  const text = itemText(part);
  return `[${part.number}${text === "" ? "" : ` ${text}`}]`;
};
const join = (line: Omit<PageLine, "parts">, parts: ReadonlyArray<string>) =>
  [leadText(line), ...parts].filter((text) => text !== "").join(" ");
export const lineText = (line: ListedLine) => join(line, line.parts.map(numbered));
const withAddress = (item: ListedItem, url: string) => {
  const text = itemText(item.name === addressName(url) ? { ...item, name: "" } : item);
  return `[${item.number}${text === "" ? "" : ` ${text}`} → ${clip(url, 200)}]`;
};
const pieces = (text: string) => {
  const cut: Array<string> = [];
  let rest = text;
  while (rest.length > MAX_LINE_CHARS) {
    const space = rest.lastIndexOf(" ", MAX_LINE_CHARS);
    const end = space > MAX_LINE_CHARS / 2 ? space : MAX_LINE_CHARS;
    cut.push(rest.slice(0, end));
    rest = rest.slice(end).trimStart();
  }
  return [...cut, rest];
};

const cutParts = (lines: ReadonlyArray<string>): ReadonlyArray<string> => {
  const parts: Array<string> = [];
  let open: Array<string> = [];
  let bytes = 0;
  for (const line of lines.flatMap(pieces)) {
    const size = Buffer.byteLength(line) + 1;
    if (open.length > 0 && bytes + size > PART_BYTES) {
      parts.push(open.join("\n"));
      open = [];
      bytes = 0;
    }
    open.push(line);
    bytes += size;
  }
  return [...parts, open.join("\n")];
};

const indented = (line: ListedLine) =>
  `${" ".repeat(Math.min(line.depth, MAX_INDENT))}${lineText(line)}`;

/** The page as an agent reads it, one part at a time when it is long. */
export const listPage = (list: PageList, part = 1): string => {
  if (list.length === 0) return "The page is empty.";
  const parts = cutParts(list.map(indented));
  const shown = Math.min(Math.max(Math.trunc(part), 1), parts.length);
  const text = parts[shown - 1]!;
  if (parts.length === 1) return text;
  const more = shown === parts.length ? "" : ` Pass \`part\`: ${shown + 1} for more, or \`find\`.`;
  return `${text}\nPart ${shown} of ${parts.length}.${more}`;
};

/** The lines with any of the `a|b` words in them, below what they stand in. */
export const findLines = (list: PageList, find: string) => {
  const words = find
    .split("|")
    .map((word) => word.trim().toLowerCase())
    .filter((word) => word !== "");
  const has = (text: string) => {
    const lower = text.toLowerCase();
    return words.some((word) => lower.includes(word));
  };
  const shown: Array<string> = [];
  let matches = 0;
  let above: Array<ListedLine> = [];
  let heading: ListedLine | undefined;
  const told = new Set<ListedLine>();
  for (const line of list) {
    above = above.filter(({ depth }) => depth < line.depth);
    const isHeading = /^h\d$/u.test(line.kind);
    if (isHeading) heading = line;
    if (has(join(line, line.parts.map(partText)))) {
      matches += 1;
      for (const context of [...above, ...(heading === undefined ? [] : [heading])]) {
        if (context === line || told.has(context)) continue;
        told.add(context);
        shown.push(clip(indented(context), 200));
      }
      told.add(line);
      // A long line is told by what matches in it.
      const long = lineText(line).length > 600;
      const parts = line.parts
        .filter((part) => !long || has(partText(part)))
        .map((part) =>
          isListedItem(part) && part.url !== undefined && has(partText(part))
            ? withAddress(part, part.url)
            : numbered(part),
        );
      shown.push(`${" ".repeat(Math.min(line.depth, MAX_INDENT))}${join(line, parts)}`);
    }
    if (line.parts.length === 0) above.push(line);
  }
  if (matches === 0) return undefined;
  const parts = cutParts(shown);
  return parts.length === 1
    ? parts[0]!
    : `${parts[0]!}\nThat is not all ${matches} lines. Find something narrower.`;
};

interface Hunk {
  readonly gone: ReadonlyArray<ListedLine>;
  readonly added: ReadonlyArray<ListedLine>;
}

/** What differs between two lists of lines, in order, by their longest common part. */
const compare = (before: PageList, after: PageList): ReadonlyArray<Hunk> | undefined => {
  const old = before.map(lineText);
  const now = after.map(lineText);
  let start = 0;
  while (start < old.length && start < now.length && old[start] === now[start]) start += 1;
  let end = 0;
  while (
    end < old.length - start &&
    end < now.length - start &&
    old[old.length - 1 - end] === now[now.length - 1 - end]
  ) {
    end += 1;
  }
  const rows = old.length - start - end;
  const columns = now.length - start - end;
  if (rows * columns > MAX_COMPARED) return undefined;
  const width = columns + 1;
  const common = new Uint32Array((rows + 1) * width);
  for (let row = rows - 1; row >= 0; row -= 1) {
    for (let column = columns - 1; column >= 0; column -= 1) {
      common[row * width + column] =
        old[start + row] === now[start + column]
          ? common[(row + 1) * width + column + 1]! + 1
          : Math.max(common[(row + 1) * width + column]!, common[row * width + column + 1]!);
    }
  }
  const hunks: Array<Hunk> = [];
  let gone: Array<ListedLine> = [];
  let added: Array<ListedLine> = [];
  const close = () => {
    if (gone.length + added.length > 0) hunks.push({ gone, added });
    gone = [];
    added = [];
  };
  for (let row = 0, column = 0; row < rows || column < columns;) {
    if (row < rows && column < columns && old[start + row] === now[start + column]) {
      close();
      row += 1;
      column += 1;
    } else if (
      column < columns &&
      (row === rows || common[row * width + column + 1]! >= common[(row + 1) * width + column]!)
    ) {
      added.push(after[start + column]!);
      column += 1;
    } else {
      gone.push(before[start + row]!);
      row += 1;
    }
  }
  close();
  return hunks;
};

const numbersIn = (line: ListedLine) => line.parts.filter(isListedItem).map(({ number }) => number);

/**
 * What changed, one line each: `~` reads differently, `+` is new, `-` is gone. Undefined when so
 * much did that the whole page says it better, and empty when nothing did.
 */
export const describeChanges = (before: PageList, after: PageList): string | undefined => {
  const hunks = compare(before, after);
  if (hunks === undefined) return undefined;
  const lines: Array<string> = [];
  const present = new Set(after.flatMap(numbersIn));
  for (const { gone, added } of hunks) {
    const left = new Set(gone);
    const isText = (line: ListedLine) => numbersIn(line).length === 0;
    // As many texts as before are the same ones, reading differently.
    const inPlace = gone.filter(isText).length === added.filter(isText).length;
    for (const line of added) {
      const numbers = numbersIn(line);
      const old = gone.find(
        (candidate) =>
          left.has(candidate) &&
          (numbers.length === 0
            ? inPlace && isText(candidate) && candidate.kind === line.kind
            : numbersIn(candidate).some((number) => numbers.includes(number))),
      );
      if (old === undefined) {
        lines.push(`+ ${lineText(line)}`);
        continue;
      }
      left.delete(old);
      lines.push(
        numbers.length === 0
          ? `~ ${lineText(line)} (was ${clip(lineText(old), MAX_OLD_CHARS)})`
          : `~ ${lineText(line)}`,
      );
    }
    for (const line of left) {
      // What it held stands in another line now.
      if (numbersIn(line).some((number) => present.has(number))) continue;
      lines.push(`- ${clip(lineText(line), MAX_OLD_CHARS)}`);
    }
  }
  if (lines.length > Math.max(12, after.length * 0.6)) return undefined;
  const parts = cutParts(lines);
  return parts.length === 1 ? parts[0]! : undefined;
};

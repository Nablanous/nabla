import type { PageBox, PageNode } from "./pageTree.ts";

/** Something on a page that can be clicked or filled in. */
export interface PageItem {
  readonly role: string;
  /** Empty when it is what holds the rest of its line. */
  readonly name: string;
  readonly value: string;
  readonly states: ReadonlyArray<string>;
  /** What a drop-down of the browser's own offers. */
  readonly options: ReadonlyArray<string>;
  /** The example a field shows while it is empty. */
  readonly hint: string;
  readonly url: string | undefined;
  readonly ref: string;
  readonly box: PageBox | undefined;
}

export interface PageText {
  readonly text: string;
  readonly image: boolean;
  /** The element it is in. */
  readonly ref: string | undefined;
}

export type PagePart = PageItem | PageText;

export interface PageLine {
  /** Nesting among the parts of a page that are shown as such, like a dialog. */
  readonly depth: number;
  /** `h2`, `dialog`, `nav`, or empty. */
  readonly kind: string;
  /** What the page calls this part of it. */
  readonly title: string;
  readonly parts: ReadonlyArray<PagePart>;
  /** It is in a dialog of the page, which covers the rest. */
  readonly inDialog: boolean;
}

export const isItem = (part: PagePart): part is PageItem => "role" in part;

const FIELDS: ReadonlySet<string> = new Set([
  "textbox",
  "searchbox",
  "combobox",
  "spinbutton",
  "slider",
]);
const CONTROLS: ReadonlySet<string> = new Set([
  ...FIELDS,
  "link",
  "button",
  "checkbox",
  "radio",
  "switch",
  "tab",
  "option",
  "menuitem",
  "menuitemcheckbox",
  "menuitemradio",
  "treeitem",
]);
/** A click is all there is to do with them, so what they are goes without saying. */
const PLAIN: ReadonlySet<string> = new Set(["", "link", "option", "menuitem", "treeitem"]);
const KINDS: Readonly<Record<string, string>> = {
  banner: "header",
  navigation: "nav",
  main: "main",
  complementary: "aside",
  contentinfo: "footer",
  dialog: "dialog",
  alertdialog: "dialog",
  alert: "alert",
  status: "status",
};
/** They hold one run of text with links in it, however many lines that takes on the screen. */
const PARAGRAPHS: ReadonlySet<string> = new Set([
  "paragraph",
  "heading",
  "caption",
  "term",
  "note",
  "status",
  "alert",
  "blockquote",
]);
/** They sit in a line of text and never begin a new one. */
const PHRASES: ReadonlySet<string> = new Set([
  "text",
  "link",
  "button",
  "img",
  "emphasis",
  "strong",
  "code",
  "mark",
  "time",
  "subscript",
  "superscript",
  "insertion",
  "deletion",
]);
/** A table with one of these in its cells only places things. */
const BLOCKS: ReadonlySet<string> = new Set(["table", "heading", "list", "form", "row"]);
const FURNITURE: ReadonlySet<string> = new Set(["separator", "scrollbar"]);
const UNSAID_STATES: ReadonlySet<string> = new Set(["active", "aria-hidden"]);

const MAX_NAME_CHARS = 160;
const MAX_VALUE_CHARS = 400;
const MAX_CELL_CHARS = 400;
const MAX_JOINED_CHARS = 240;
const MAX_RUNNING_CHARS = 600;
/** Taller than this, a row of things is more than one line of text. */
const LINE_HEIGHT = 40;
/** Far left of the window is where pages hide what only screen readers should find. */
const HIDDEN_LEFT = -1_000;

export const clip = (text: string, limit: number) =>
  text.length <= limit ? text : `${text.slice(0, limit - 1).trimEnd()}…`;
/** Text as it is compared: case, spaces and the marks after a label make no difference. */
export const comparable = (text: string) =>
  text
    .replace(/\s+/gu, "")
    .replace(/[:：*]+$/u, "")
    .toLowerCase();

const statesOf = (node: PageNode) => node.states.filter((state) => !UNSAID_STATES.has(state));
const textPart = (text: string, ref?: string, image = false): PageText => ({ text, ref, image });
const SEPARATOR: PageText = textPart("|");
const wordsOf = (parts: ReadonlyArray<PagePart>): string =>
  parts
    .map((part) => (part === SEPARATOR ? "" : isItem(part) ? part.name : part.text))
    .filter((text) => text !== "")
    // A picture is often called what the title beside it says.
    .filter((text, index, texts) => text !== texts[index - 1])
    .join(" ");

/** Text that only says the name of the field or the box beside it once more. */
const isLabelOf = (part: PagePart, beside: PagePart | undefined) => {
  if (isItem(part) || part === SEPARATOR || beside === undefined || !isItem(beside)) return false;
  const text = comparable(part.text);
  const name = comparable(beside.name);
  return (
    name !== "" &&
    (text === name || (text !== "" && FIELDS.has(beside.role) && name.startsWith(text)))
  );
};
const withoutLabels = (parts: ReadonlyArray<PagePart>) =>
  parts.filter(
    (part, index) => !isLabelOf(part, parts[index - 1]) && !isLabelOf(part, parts[index + 1]),
  );

interface Piece {
  readonly parts: ReadonlyArray<PagePart>;
  readonly box: PageBox | undefined;
  /** Sits in a line of text. */
  readonly phrase: boolean;
  /** Has lines of its own. */
  readonly lines?: ReadonlyArray<PageLine> | undefined;
}

const NOTHING: ReadonlyArray<Piece> = [];
const inline = (parts: ReadonlyArray<PagePart>, node: PageNode): Piece => ({
  parts,
  box: node.box,
  phrase: PHRASES.has(node.role),
});
const partsOf = (pieces: ReadonlyArray<Piece>): ReadonlyArray<PagePart> =>
  pieces.flatMap((piece) => piece.lines?.flatMap((line) => line.parts) ?? piece.parts);

const sideBySide = (left: Piece, right: Piece) => {
  if (left.box === undefined || right.box === undefined) {
    // Text between elements has no place of its own. What is small enough runs on in it.
    const other = left.box ?? right.box;
    return (left.phrase && right.phrase) || (other !== undefined && other.height <= LINE_HEIGHT);
  }
  const top = Math.max(left.box.y, right.box.y);
  const bottom = Math.min(left.box.y + left.box.height, right.box.y + right.box.height);
  return bottom - top > Math.min(left.box.height, right.box.height) / 2;
};

const isBelow = (upper: Piece, lower: Piece) =>
  upper.box !== undefined &&
  lower.box !== undefined &&
  lower.box.y >= upper.box.y + upper.box.height;

/**
 * Joins what stands in one line on the screen, and things to click that follow each other. All of a
 * paragraph is one run of text. What is no taller than a line is one too, unless it holds two.
 */
const arrange = (
  pieces: ReadonlyArray<Piece>,
  run: "paragraph" | "low" | undefined,
): ReadonlyArray<Piece> => {
  const arranged: Array<Piece> = [];
  for (const piece of pieces) {
    const last = arranged.at(-1);
    if (last === undefined || last.lines !== undefined || piece.lines !== undefined) {
      arranged.push(piece);
      continue;
    }
    const flow = run === "paragraph" || (run === "low" && !isBelow(last, piece));
    const runsOn = flow || (last.phrase && piece.phrase);
    const chars = wordsOf([...last.parts, ...piece.parts]).length;
    const short = chars <= MAX_JOINED_CHARS;
    const onlyItems = last.parts.every(isItem) && piece.parts.every(isItem);
    const inLine =
      sideBySide(last, piece) && chars <= (runsOn ? MAX_RUNNING_CHARS : MAX_JOINED_CHARS);
    if (!flow && !inLine && !(onlyItems && short)) {
      arranged.push(piece);
      continue;
    }
    // Two texts that stand apart are two things.
    const apart = !runsOn && !isItem(last.parts.at(-1)!) && !isItem(piece.parts[0]!);
    arranged[arranged.length - 1] = {
      parts: withoutLabels([...last.parts, ...(apart ? [SEPARATOR] : []), ...piece.parts]),
      box: last.box === undefined || piece.box === undefined ? undefined : piece.box,
      phrase: last.phrase && piece.phrase,
    };
  }
  return arranged;
};

interface Place {
  readonly depth: number;
  readonly inDialog: boolean;
  /** Where the page begins. What it keeps above that is not for the eye. */
  readonly top: number;
}

const lineOf = (place: Place, parts: ReadonlyArray<PagePart>, kind = "", title = ""): PageLine => ({
  depth: place.depth,
  inDialog: place.inDialog,
  kind,
  title,
  parts,
});
const linesOf = (pieces: ReadonlyArray<Piece>, place: Place) =>
  pieces.flatMap(
    (piece) => piece.lines ?? (piece.parts.length === 0 ? [] : [lineOf(place, piece.parts)]),
  );

const isHidden = (box: PageBox | undefined, place: Place) =>
  box !== undefined &&
  box.width > 0 &&
  (box.y + box.height <= place.top || box.x + box.width <= HIDDEN_LEFT);

const childPieces = (node: PageNode, place: Place) =>
  node.children.flatMap((child) => piecesOf(child, place));

/** What a link without a name is called. */
export const addressName = (url: string | undefined) =>
  url === undefined || url.startsWith("#") ? "" : `→ ${clip(url.replace(/[?#].*$/su, ""), 80)}`;

const nameOf = (node: PageNode, inner: ReadonlyArray<PagePart>) => {
  const inside = node.children.length === 0 ? node.text : wordsOf(inner);
  if (node.name === "") return inside === "" ? addressName(node.url) : inside;
  const said = comparable(node.name);
  const texts = node.children.length === 0 ? [node.text] : inner.map((part) => wordsOf([part]));
  const unsaid = texts.filter((text) => !said.includes(comparable(text))).join(" ");
  if (unsaid === "") return node.name;
  return comparable(unsaid).includes(said) ? unsaid : `${node.name} (${unsaid})`;
};

const itemPieces = (node: PageNode, ref: string, place: Place): ReadonlyArray<Piece> => {
  const field = FIELDS.has(node.role);
  const base = {
    role: CONTROLS.has(node.role) ? node.role : "",
    states: statesOf(node),
    options: [],
    hint: node.placeholder ?? "",
    url: node.url,
    ref,
    box: node.box,
  };
  const options = node.children.flatMap((child) =>
    child.role === "option" ? [child] : child.role === "group" ? child.children : [],
  );
  if (field && options.length > 0) {
    const chosen = options.filter(({ states }) => states.includes("selected"));
    const item: PageItem = {
      ...base,
      name: clip(node.name, MAX_NAME_CHARS),
      value: chosen.map(({ name }) => name).join(", "),
      options: options.map(({ name }) => name),
    };
    return [inline([item], node)];
  }
  const pieces = childPieces(node, place);
  const inner = partsOf(pieces);
  if (field) {
    const value = node.children.length === 0 ? node.text : wordsOf(inner);
    // A drop-down is often named after what it holds.
    const name = value !== "" && node.name.endsWith(` ${value}`);
    const item: PageItem = {
      ...base,
      name: clip(name ? node.name.slice(0, -value.length - 1) : node.name, MAX_NAME_CHARS),
      value: clip(value, MAX_VALUE_CHARS),
    };
    return [inline([item], node)];
  }
  const nested = inner.filter(isItem);
  if (base.role === "" && nested.length > 0) {
    const item: PageItem = { ...base, name: "", value: "" };
    const [first, ...rest] = pieces;
    return first === undefined || first.lines !== undefined
      ? [inline([item], node), ...pieces]
      : [{ ...first, parts: [item, ...first.parts] }, ...rest];
  }
  const said = inner.filter((part) => !isItem(part));
  const name = nameOf(node, said.length === 0 ? inner : said);
  const item: PageItem = { ...base, name: clip(name, MAX_NAME_CHARS), value: "" };
  return [inline([item, ...nested], node)];
};

/** A button that takes no clicks as it is, such as one under a page's own cover. */
const idlePieces = (node: PageNode, place: Place): ReadonlyArray<Piece> => {
  if (node.name === "" && node.children.length > 0) return childPieces(node, place);
  const name = node.name === "" ? node.text : node.name;
  if (name === "") return NOTHING;
  const states = statesOf(node);
  const words = [
    ...(PLAIN.has(node.role) ? [] : [node.role]),
    clip(name, MAX_NAME_CHARS),
    ...(states.length === 0 ? [] : [`(${states.join(", ")})`]),
  ];
  return [inline([textPart(words.join(" "))], node)];
};

const rowPieces = (node: PageNode, place: Place): ReadonlyArray<Piece> => {
  const cells = node.children.map((cell) => ({ cell, pieces: piecesOf(cell, place) }));
  const holdsBlocks = ({ role, children }: PageNode): boolean =>
    BLOCKS.has(role) || children.some(holdsBlocks);
  const onlyPlaces =
    cells.length < 2 ||
    cells.some(
      ({ cell, pieces }) =>
        cell.children.some(holdsBlocks) || wordsOf(partsOf(pieces)).length > MAX_CELL_CHARS,
    );
  if (onlyPlaces) return cells.flatMap(({ pieces }) => pieces);
  const parts = cells.flatMap(({ pieces }, index) => [
    ...(index === 0 ? [] : [SEPARATOR]),
    ...partsOf(pieces),
  ]);
  if (parts.every((part) => part === SEPARATOR)) return NOTHING;
  return [{ ...inline(parts, node), lines: [lineOf(place, parts)] }];
};

const piecesOf = (node: PageNode, place: Place): ReadonlyArray<Piece> => {
  if (FURNITURE.has(node.role) || isHidden(node.box, place)) return NOTHING;
  if (node.role === "text") return [inline([textPart(node.text)], node)];
  if (node.ref !== undefined && (CONTROLS.has(node.role) || node.pointer)) {
    return itemPieces(node, node.ref, place);
  }
  if (node.role === "img") {
    if (node.name === "") return NOTHING;
    return [inline([textPart(clip(node.name, MAX_NAME_CHARS), node.ref, true)], node)];
  }
  if (CONTROLS.has(node.role)) return idlePieces(node, place);
  if (node.role === "row") return rowPieces(node, place);

  const heading = node.role === "heading";
  const kind = heading ? `h${node.level ?? 2}` : (KINDS[node.role] ?? "");
  const within: Place = {
    // The main part of a page is most of it, so it stays at the edge.
    depth: place.depth + ((kind !== "" && kind !== "main") || node.name !== "" ? 1 : 0),
    inDialog: place.inDialog || kind === "dialog",
    top: place.top,
  };
  const pieces =
    node.children.length > 0
      ? childPieces(node, within)
      : node.text === ""
        ? NOTHING
        : [inline([textPart(node.text, node.ref)], node)];
  const inOneLine = pieces.every(({ lines }) => lines === undefined);
  const paragraph = inOneLine && PARAGRAPHS.has(node.role);
  const low = inOneLine && node.box !== undefined && node.box.height <= LINE_HEIGHT;
  const arranged = arrange(pieces, paragraph ? "paragraph" : low ? "low" : undefined);
  const at: Place = { ...place, inDialog: within.inDialog };

  if (heading) {
    const inner = partsOf(arranged);
    const parts = inner.length === 0 && node.name !== "" ? [textPart(node.name, node.ref)] : inner;
    if (parts.length === 0) return NOTHING;
    return [{ ...inline(parts, node), lines: [lineOf(at, parts, kind)] }];
  }
  // A name that only repeats what is inside says nothing.
  const repeats = comparable(wordsOf(partsOf(arranged))).startsWith(comparable(node.name));
  const title = node.role === "tabpanel" || repeats ? "" : clip(node.name, MAX_NAME_CHARS);
  if (kind === "" && title === "") {
    if (paragraph && arranged.length > 0) {
      return [{ ...arranged[0]!, lines: linesOf(arranged, place) }];
    }
    const [line] = arranged;
    if (arranged.length !== 1 || line!.lines !== undefined || node.box === undefined) {
      return arranged;
    }
    // It stands where its element does, and runs on with the text around it when it is a part of it.
    const phrase = line!.phrase && node.role === "generic" && node.box.height <= LINE_HEIGHT;
    return [{ ...line!, box: node.box, phrase }];
  }
  if (arranged.length === 0) {
    return node.children.length > 0 || title === ""
      ? NOTHING
      : [inline([textPart(title, node.ref)], node)];
  }
  const [only] = arranged;
  if (arranged.length === 1 && only!.lines === undefined) {
    return [{ ...inline(only!.parts, node), lines: [lineOf(at, only!.parts, kind, title)] }];
  }
  return [
    { ...inline([], node), lines: [lineOf(at, [], kind, title), ...linesOf(arranged, within)] },
  ];
};

/** What a page shows, as lines of text with the things to click and fill in where they stand. */
export const pageLines = (nodes: ReadonlyArray<PageNode>): ReadonlyArray<PageLine> => {
  const place: Place = { depth: 0, inDialog: false, top: Math.min(nodes[0]?.box?.y ?? 0, 0) };
  // Its size says how long the page is, not that it is one line.
  const pieces = nodes.flatMap((node) => piecesOf({ ...node, box: undefined }, place));
  const lines = linesOf(arrange(pieces, undefined), place);
  // A label may stand in a line of its own, above its field.
  const parts = lines.map((line) => line.parts);
  return lines.flatMap((line, index) => {
    const [first] = line.parts;
    if (line.parts.length !== 1 || line.kind !== "" || isItem(first!)) return [line];
    const above = parts[index - 1]?.at(-1);
    return isLabelOf(first!, above) || isLabelOf(first!, parts[index + 1]?.[0]) ? [] : [line];
  });
};

/** `button Save = … (disabled)`: an item without its number. */
export const itemText = (item: PageItem): string => {
  const shown = item.options.slice(0, 12);
  const more = item.options.length - shown.length;
  return [
    PLAIN.has(item.role) ? "" : item.role,
    item.name,
    item.value === "" ? "" : `= ${item.value}`,
    item.value !== "" || item.hint === "" || item.name.includes(item.hint)
      ? ""
      : `(such as ${clip(item.hint, 80)})`,
    item.states.length === 0 ? "" : `(${item.states.join(", ")})`,
    shown.length === 0
      ? ""
      : `(of ${clip(shown.join(", "), 200)}${more > 0 ? `, … ${more} more` : ""})`,
  ]
    .filter((part) => part !== "")
    .join(" ");
};

/** What stands before the parts of a line: `h2`, `nav Pages:`, `Notify me by:`. */
export const leadText = ({ kind, title }: Pick<PageLine, "kind" | "title">): string => {
  if (/^h\d$/u.test(kind)) return kind;
  const lead = [kind, title].filter((part) => part !== "").join(" ");
  return lead === "" ? "" : `${lead}:`;
};

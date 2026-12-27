export interface PageBox {
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly height: number;
}

/** One element of a page as the browser's accessibility tree has it, or a run of text. */
export interface PageNode {
  /** `text` for text that has no element of its own. */
  readonly role: string;
  readonly name: string;
  /** Text directly inside, when there is nothing else in it. The value, for a field. */
  readonly text: string;
  readonly states: ReadonlyArray<string>;
  readonly level: number | undefined;
  /** Names the element for an action until the page is read again. */
  readonly ref: string | undefined;
  /** The page shows a hand over it. */
  readonly pointer: boolean;
  /** Where it is in the window, in CSS pixels. */
  readonly box: PageBox | undefined;
  readonly url: string | undefined;
  readonly placeholder: string | undefined;
  readonly children: ReadonlyArray<PageNode>;
}

const LINE = /^( *)- (.*)$/su;
const KEY = /^([^\s"':]+)(?: ("(?:[^"\\]|\\.)*"))?((?: \[[^\]]*\])*)(?::(?: (.*))?)?$/su;
const QUOTED_KEY = /^'((?:[^']|'')*)'(?::(?: (.*))?)?$/su;
const ESCAPES: Readonly<Record<string, string>> = {
  b: "\b",
  f: "\f",
  n: "\n",
  r: "\r",
  t: "\t",
};

const unquote = (value: string) =>
  value.length > 1 && value.startsWith('"') && value.endsWith('"')
    ? value
        .slice(1, -1)
        .replace(/\\(?:x([\da-f]{2})|u([\da-f]{4})|(.))/giu, (_, short, long, char: string) =>
          char === undefined
            ? String.fromCharCode(Number.parseInt((short ?? long) as string, 16))
            : (ESCAPES[char] ?? char),
        )
    : value;

const oneLine = (text: string) => text.replace(/[\s\u200b]+/gu, " ").trim();

interface OpenNode extends PageNode {
  text: string;
  url: string | undefined;
  placeholder: string | undefined;
  readonly children: Array<PageNode>;
}

const textNode = (text: string): OpenNode => ({
  role: "text",
  name: "",
  text,
  states: [],
  level: undefined,
  ref: undefined,
  pointer: false,
  box: undefined,
  url: undefined,
  placeholder: undefined,
  children: [],
});

const elementNode = (key: string): OpenNode | undefined => {
  const quoted = QUOTED_KEY.exec(key);
  const match = KEY.exec(quoted === null ? key : quoted[1]!.replaceAll("''", "'"));
  if (match === null) return undefined;
  const [, role = "", name, marks = "", inline] = match;
  const node = textNode(oneLine(unquote(quoted?.[2] ?? inline ?? "")));
  const states: Array<string> = [];
  let level: number | undefined;
  let ref: string | undefined;
  let pointer = false;
  let box: PageBox | undefined;
  for (const [, mark = ""] of marks.matchAll(/\[([^\]]*)\]/gu)) {
    const at = mark.indexOf("=");
    const word = at < 0 ? mark : mark.slice(0, at);
    const rest = at < 0 ? "" : mark.slice(at + 1);
    if (word === "ref") ref = rest;
    else if (word === "level") level = Number(rest);
    else if (word === "cursor") pointer = rest === "pointer";
    else if (word === "box") {
      const [x = 0, y = 0, width = 0, height = 0] = rest.split(",").map(Number);
      box = { x, y, width, height };
    } else states.push(rest === "mixed" ? "mixed" : word);
  }
  return { ...node, role, name: oneLine(unquote(name ?? "")), states, level, ref, pointer, box };
};

/** Reads the text form of the tree. A line in no known form is left out with what is under it. */
export const readPageTree = (tree: string): ReadonlyArray<PageNode> => {
  const root = textNode("");
  const open: Array<{ readonly depth: number; readonly node: OpenNode | undefined }> = [
    { depth: -1, node: root },
  ];
  for (const line of tree.split("\n")) {
    const [, indent = "", content = ""] = LINE.exec(line) ?? [];
    if (content === "") continue;
    const depth = indent.length / 2;
    while (open.at(-1)!.depth >= depth) open.pop();
    const parent = open.at(-1)!.node;
    if (parent === undefined) continue;
    const detail = /^(\/[\w-]+|text): (.*)$/su.exec(content);
    if (detail !== null) {
      const value = unquote(detail[2]!);
      if (detail[1] === "/url") parent.url = value;
      else if (detail[1] === "/placeholder") parent.placeholder = oneLine(value);
      else if (detail[1] === "text" && oneLine(value) !== "") {
        parent.children.push(textNode(oneLine(value)));
      }
      continue;
    }
    const node = elementNode(content);
    if (node !== undefined) parent.children.push(node);
    open.push({ depth, node });
  }
  return root.children;
};

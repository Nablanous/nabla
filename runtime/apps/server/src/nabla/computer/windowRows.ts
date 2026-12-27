import { withoutCounts } from "../sameRows.ts";
import type {
  DriverElement,
  DriverFrame,
  DriverObservation,
  WindowState,
} from "./driverReplies.ts";
import type { HandResult } from "./windowHandProgram.ts";

/** One control or line of text of a window, as an agent reads it. */
export interface WindowRow {
  readonly role: string;
  readonly name: string;
  readonly value: string;
  readonly states: ReadonlyArray<string>;
  /** Nesting among the shown rows. */
  readonly depth: number;
  /** What it is, and what it or its app calls it. */
  readonly key: string;
  /** What it says besides its name, unless a person puts that in. */
  readonly content: string;
  /** All that the entry of a list says that this is or sits in. It tells its rows from others. */
  readonly entry: string | undefined;
  /** What it sits in. */
  readonly place: string;
  /** Finds a control that its app gave an id again when its name changes. */
  readonly anchor: string | undefined;
  /** Set on what can be acted on. */
  readonly token: string | undefined;
  readonly frame: DriverFrame | undefined;
  readonly password: boolean;
  /** Text can be put in without the keyboard. */
  readonly writable: boolean;
  /** It has a text of its own to edit, unlike a box that only offers options. */
  readonly editable: boolean;
  /** A press turns it on or off, such as `Bold` in a toolbar. */
  readonly toggles: boolean;
  /** It takes a press itself. On anything else, a press goes to where it is. */
  readonly pressable: boolean;
  /** It opens something, such as the menu below it. */
  readonly expands: boolean;
  /** Opens and closes the list of a combo box: the arrow in it, which has no row. */
  readonly arrow: string | undefined;
  /** The nearest thing around it that scrolls, or itself. */
  readonly scroller: string | undefined;
  /** All that scrolls around it, the nearest first. It shows only where all of these do. */
  readonly within: ReadonlyArray<Scroller>;
  /** It is the button of the title bar. A dialog often has one more of that name. */
  readonly closesWindow: boolean;
}

/** A part of a window that scrolls. */
export interface Scroller {
  readonly token: string;
  readonly frame: DriverFrame;
  readonly role: string;
}

const MAX_NAME_CHARS = 120;
const MAX_VALUE_CHARS = 1_000;

/** Named or not, these are worth a row: something can be done with them. */
const CONTROLS: ReadonlySet<string> = new Set([
  "Button",
  "SplitButton",
  "CheckBox",
  "RadioButton",
  "ComboBox",
  "Edit",
  "Document",
  "Hyperlink",
  "ListItem",
  "MenuItem",
  "Slider",
  "Spinner",
  "TabItem",
  "TreeItem",
  "DataItem",
  "HeaderItem",
]);
/** A value that says something the name does not. */
const VALUED: ReadonlySet<string> = new Set([
  "Edit",
  "Document",
  "ComboBox",
  "Slider",
  "Spinner",
  "ProgressBar",
  "DataItem",
  "Text",
  "Custom",
]);
/** What these read was put in by a person, so it is no name for them. */
const FIELDS: ReadonlySet<string> = new Set([
  "Edit",
  "Document",
  "ComboBox",
  "Slider",
  "Spinner",
  "ProgressBar",
]);
/** What lists, tables and trees are made of. */
const ENTRIES: ReadonlySet<string> = new Set(["ListItem", "TreeItem", "DataItem"]);
/** What is on or off, which the driver tells as selected. */
const SWITCHES: ReadonlySet<string> = new Set(["CheckBox", "RadioButton", "MenuItem"]);
/** The ways in which a control takes a press itself. */
const PRESSES: ReadonlySet<string> = new Set(["invoke", "toggle", "select", "expand"]);
/** Window furniture: scrolling and moving a window have their own actions. */
const FURNITURE: ReadonlySet<string> = new Set(["ScrollBar", "Thumb", "Separator", "TitleBar"]);

const clip = (text: string, limit: number) =>
  text.length <= limit ? text : `${text.slice(0, limit - 1)}…`;
const oneLine = (text: string) => text.replace(/\s+/gu, " ").trim();
/** Without the mark before the letter that a name can be pressed with, as in `_Save`. */
const comparable = (text: string) =>
  oneLine(text)
    .replace(/[:：*]+$/u, "")
    .replace(/[&_](?=\S)/u, "")
    .trim()
    .toLowerCase();
const compact = (text: string) => text.replace(/\s+/gu, "").toLowerCase();

interface Node {
  readonly role: string;
  readonly name: string;
  readonly value: string;
  readonly id: string;
  readonly depth: number;
  readonly parent: number;
  readonly element: DriverElement | undefined;
  /** A cell of a table that numbers its rows. */
  readonly cell: boolean;
}

type PlainText = DriverObservation & {
  readonly element_index?: undefined;
  /** Only its line in the tree is there, which does not say what control is around it. */
  readonly printed?: true;
};

/** Reads such a line after its role: ` "Total" = "12" [id=sum]`. */
const printedText = (role: string, depth: number, rest: string): PlainText | undefined => {
  const match = /^(?: "(.*?)"?)?(?: = "(.*?)"?)?(?: \[(?:id=|enabled=|selected=).*\])?$/u.exec(
    rest,
  );
  if (match === null) return undefined;
  return { role, depth, label: match[1], value: match[2], printed: true };
};

/**
 * Controls and plain text arrive in two lists, and only the text form of the tree says how they
 * interleave. Names are printed there as they are, so a line counts only when it is the next
 * control, or one of the next pieces of text at the depth it is printed at.
 */
const inOrder = (state: WindowState): ReadonlyArray<DriverElement | PlainText> => {
  const elements = state.elements ?? [];
  const observations = state.observations ?? [];
  const ordered: Array<DriverElement | PlainText> = [];
  let nextElement = 0;
  let nextObservation = 0;
  for (const line of (state.tree_markdown ?? "").split("\n")) {
    const match = /^( *)- (?:\[(\d+)\] )?(\w+)(.*)/u.exec(line);
    if (match === null) continue;
    const [, indent = "", index, role = "", rest = ""] = match;
    if (index !== undefined) {
      const element = elements[nextElement];
      if (element === undefined || element.element_index !== Number(index)) continue;
      ordered.push(element);
      nextElement += 1;
      continue;
    }
    if (state.observations_truncated === true && nextObservation === observations.length) {
      const printed = printedText(role, indent.length / 2, rest);
      if (printed !== undefined) ordered.push(printed);
      continue;
    }
    const at = observations.slice(nextObservation, nextObservation + 6).findIndex((candidate) => {
      if (candidate.role !== role || candidate.depth * 2 !== indent.length) return false;
      const start = (candidate.label ?? "").split("\n")[0]!.slice(0, 24);
      return !rest.startsWith(' "') || rest.startsWith(start, 2);
    });
    if (at < 0) continue;
    ordered.push(observations[nextObservation + at]!);
    nextObservation += at + 1;
  }
  return [...ordered, ...elements.slice(nextElement)];
};

/** Windows Forms calls the rows of a table `Row 0`, `Row 1` and so on, whatever is in them. */
const isNumberedRow = ({ name, role }: Node) => role === "Custom" && /\d/u.test(name);

const toNodes = (state: WindowState): ReadonlyArray<Node> => {
  const nodes: Array<Node> = [];
  const open: Array<number> = [];
  const others = new Set(state.owned_windows?.map(({ title }) => title));
  /** How deep the window stands that is passed over, as it is read by itself. */
  let other = Infinity;
  for (const item of inOrder(state)) {
    if (item.depth > other) continue;
    const isOther = item.role === "Window" && item.depth > 0 && others.has(item.label ?? "");
    other = isOther ? item.depth : Infinity;
    if (isOther) continue;
    while (open.length > 0 && nodes[open.at(-1)!]!.depth >= item.depth) open.pop();
    for (;;) {
      if (item.element_index === undefined && item.printed === true) break;
      const at = open.findLastIndex((index) => nodes[index]!.element !== undefined);
      if (at < 0 || nodes[open[at]!]!.element?.element_index === item.parent_index) break;
      open.length = at;
    }
    const id = item.automation_id ?? "";
    const label = item.label ?? "";
    const value = item.value ?? "";
    // Without a name, the label repeats the value or the id. The value of a folder is its name.
    const unnamed = (label === value && VALUED.has(item.role)) || (label === id && id !== "");
    const name = unnamed ? "" : oneLine(label);
    const parent = open.at(-1) ?? -1;
    const row = nodes[parent];
    // The cells of such a row repeat its name after that of their column: `City Row 1, not sorted`.
    const column = row !== undefined && isNumberedRow(row) ? name.indexOf(` ${row.name}`) : -1;
    nodes.push({
      role: item.role,
      name: clip(column > 0 ? name.slice(0, column) : name, MAX_NAME_CHARS),
      value,
      id,
      depth: item.depth,
      parent,
      element: item.element_index === undefined ? undefined : item,
      cell: column > 0,
    });
    open.push(nodes.length - 1);
  }
  return nodes;
};

/** Windows Forms calls a number field a combo box, with its arrows and its text as two parts. */
const joinNumberFields = (read: ReadonlyArray<Node>) => {
  const nodes = [...read];
  const parts = new Set<number>();
  read.forEach((node, index) => {
    const outer = read[node.parent];
    if (node.role !== "Edit" || outer?.role !== "ComboBox" || outer.name !== node.name) return;
    const arrows = read.findIndex(
      (other) => other.parent === node.parent && other.role === "Spinner",
    );
    if (arrows < 0) return;
    nodes[node.parent] = { ...outer, role: "Spinner", value: node.value, element: node.element };
    parts.add(index).add(arrows);
  });
  return { nodes, parts };
};

/**
 * The arrow of each combo box, which does no more than a press on the box, and is called something
 * else whenever the list opens. A page may put other buttons in such a box, such as one that
 * clears it.
 */
const arrowsOf = (nodes: ReadonlyArray<Node>): ReadonlyMap<number, number> => {
  const isInPage = (index: number): boolean =>
    index >= 0 && (nodes[index]!.role === "Document" || isInPage(nodes[index]!.parent));
  const buttons = Map.groupBy(
    [...nodes.keys()].filter((index) => {
      const { parent, role } = nodes[index]!;
      return role === "Button" && nodes[parent]?.role === "ComboBox" && !isInPage(parent);
    }),
    (index) => nodes[index]!.parent,
  );
  return new Map(
    [...buttons].flatMap(([box, [arrow, ...others]]) =>
      arrow === undefined || others.length > 0 ? [] : [[box, arrow] as const],
    ),
  );
};

/**
 * The options of lists that were closed again, which WPF goes on telling of, and with them the one
 * that each box shows. It says that in no other way.
 */
const closedOptions = (nodes: ReadonlyArray<Node>) => {
  const boxOf = (index: number): number | undefined =>
    nodes[index]?.role === "ComboBox" ? index : index < 0 ? undefined : boxOf(nodes[index]!.parent);
  const options: Array<number> = [];
  const chosen = new Map<number, string>();
  nodes.forEach(({ element, name, parent, role }, index) => {
    if (role !== "ListItem" || element === undefined || (element.frame?.h ?? 0) > 0) return;
    const box = boxOf(parent);
    if (box === undefined) return;
    options.push(index);
    if (element.selected === true) chosen.set(box, name);
  });
  return { options, chosen };
};

/** What Windows Forms calls the window of an open menu. */
const isMenuWindow = ({ name, role }: Node) =>
  (role === "ToolBar" || role === "Menu") && name.endsWith("DropDown");
/** It lists what is in there once by itself, and once below each item on the way to it. */
const repeatedMenuItems = (nodes: ReadonlyArray<Node>): ReadonlyArray<number> => {
  const depthOf = (index: number): number => {
    const node = nodes[index];
    return node === undefined ? 0 : depthOf(node.parent) + (node.role === "MenuItem" ? 1 : 0);
  };
  const places = Map.groupBy(
    [...nodes.keys()].filter(
      (index) => nodes[index]!.role === "MenuItem" && nodes[index]!.element?.frame != null,
    ),
    (index) => {
      const { element, name } = nodes[index]!;
      const { x, y, w, h } = element!.frame!;
      return [x, y, w, h, name].join();
    },
  );
  return [...places.values()].flatMap((same) =>
    same.toSorted((left, right) => depthOf(left) - depthOf(right)).slice(0, -1),
  );
};

const isWebAddress = (value: string) => /^[a-z][a-z0-9+.-]*:\/\//iu.test(value);

const shownValue = (node: Node) => {
  if (node.element?.is_password === true) return "";
  if (!node.cell && !VALUED.has(node.role)) return "";
  if (node.role === "Document" && isWebAddress(node.value)) return "";
  const value = node.value.replaceAll("\r\n", "\n").replaceAll("\r", "\n").trimEnd();
  return value === node.name ? "" : clip(value, MAX_VALUE_CHARS).replaceAll("\n", "\\n");
};

const statesOf = (element: DriverElement | undefined, role: string) => {
  if (element === undefined) return [];
  const states: Array<string> = [];
  if (element.enabled === false) states.push("disabled");
  // Of an entry with a check mark the driver tells only that, and not whether it is chosen.
  const isMarked = ENTRIES.has(role) && element.actions?.includes("toggle") === true;
  if (element.selected === true) {
    states.push(isMarked || SWITCHES.has(role) ? "checked" : "selected");
  } else if (isMarked) states.push("unchecked");
  if (element.is_password === true) states.push("password");
  return states;
};

const scrolls = (element: DriverElement | undefined) =>
  element?.actions?.includes("scroll") === true;
const asScroller = (element: DriverElement | undefined): ReadonlyArray<Scroller> =>
  scrolls(element) && element?.element_token != null && element.frame != null
    ? [{ token: element.element_token, frame: element.frame, role: element.role }]
    : [];

/** What scrolls in a window, the largest first. A one-line field says it does too, so fields last. */
export const windowScrollers = (state: WindowState): ReadonlyArray<Scroller> => {
  const area = ({ frame, role }: Scroller) =>
    frame.w * frame.h - (role === "Edit" ? Number.MAX_SAFE_INTEGER : 0);
  return (state.elements ?? [])
    .flatMap(asScroller)
    .toSorted((left, right) => area(right) - area(left));
};

/** Finds, for each node, the entry of a list around it, and what all of that says. */
const entriesOf = (nodes: ReadonlyArray<Node>, furniture: ReadonlySet<number>) => {
  const counts = new Map<string, number>();
  const count = (key: string) => counts.set(key, (counts.get(key) ?? 0) + 1);
  const isSeveral = (key: string) => (counts.get(key) ?? 0) > 1;
  const nameKey = ({ name, role }: Node) => `${role}|${name}`;
  const siblingKey = ({ name, parent, role }: Node) => `${parent}|${role}|${withoutCounts(name)}`;
  const isEntry = (node: Node) =>
    ENTRIES.has(node.role) || isNumberedRow(node) || isSeveral(siblingKey(node));
  const listed = new Set<number>();
  nodes.forEach((node, index) => {
    if (ENTRIES.has(node.role) || listed.has(node.parent)) listed.add(index);
    if (furniture.has(index)) return;
    count(nameKey(node));
    count(siblingKey(node));
  });
  /** The fields of a list share the names of its columns, and what they hold tells them apart. */
  const isColumn = (node: Node, index: number) =>
    node.cell || (listed.has(index) && node.name !== "" && isSeveral(nameKey(node)));
  const contentOf = (node: Node, index: number) =>
    FIELDS.has(node.role) && !isColumn(node, index) ? "" : shownValue(node);

  const inside = nodes.map(() => "");
  for (let index = nodes.length - 1; index >= 0; index -= 1) {
    const node = nodes[index]!;
    const parent = nodes[node.parent];
    if (parent === undefined || furniture.has(index)) continue;
    const said = parent.name !== "" && node.name === parent.name ? "" : node.name;
    const parts = [said, contentOf(node, index), inside[index], inside[node.parent]];
    inside[node.parent] = parts.join("\n");
  }
  const words = inside.map(compact);

  return (index: number): Pick<WindowRow, "content" | "entry"> => {
    const row = nodes[index]!;
    const content = contentOf(row, index);
    const own = compact(row.name + shownValue(row));
    // A control is no list entry of its own, whatever it is made of.
    let at = CONTROLS.has(row.role) && !ENTRIES.has(row.role) ? row.parent : index;
    for (; nodes[at] !== undefined && nodes[at]!.parent >= 0; at = nodes[at]!.parent) {
      const node = nodes[at]!;
      if (words[at] === "" || words[at] === own) continue;
      if (!isEntry(node)) continue;
      const name = isNumberedRow(node) ? "" : node.name;
      return { content, entry: `${name}\n${inside[at]}` };
    }
    return { content, entry: undefined };
  };
};

/** What the hand told of an entry in an open menu has its number there instead of a token. */
const MENU_TOKEN = "menu:";
export const menuEntryOf = ({ token }: Pick<WindowRow, "token">) =>
  token?.startsWith(MENU_TOKEN) === true ? Number(token.slice(MENU_TOKEN.length)) : undefined;

const isSameFrame = (left: DriverFrame, right: DriverFrame) =>
  (["x", "y", "w", "h"] as const).every((side) => Math.abs(left[side] - right[side]) <= 2);

/**
 * The same read with the open menus that Windows draws, told as the driver tells of others. It sees
 * only those of the menu bar by itself, and its own word for those is left out.
 */
export const withMenus = (
  state: WindowState,
  { entries = [], menu }: Pick<HandResult, "entries" | "menu">,
): WindowState => {
  const told = ({ frame, label }: DriverElement) =>
    frame != null &&
    entries.some((entry) => entry.name === label && isSameFrame(entry.frame, frame));
  const elements = (state.elements ?? []).filter((element) => !told(element));
  const next = elements.reduce((top, { element_index }) => Math.max(top, element_index + 1), 0);
  if (menu === "unread") {
    const label = "open, but it cannot be read";
    return {
      ...state,
      elements: [...elements, { element_index: next, role: "Menu", label, depth: 1 }],
    };
  }
  if (entries.length === 0) return state;
  /** What is around an entry, by its depth. */
  const around = [next];
  const items = entries.map((entry, index): DriverElement => {
    const element_index = next + 1 + index;
    around[entry.depth + 1] = element_index;
    return {
      element_index,
      element_token: `${MENU_TOKEN}${index}`,
      role: "MenuItem",
      label: entry.name,
      enabled: !entry.isOff,
      selected: entry.isChecked,
      depth: entry.depth + 2,
      parent_index: around[entry.depth],
      frame: entry.frame,
      actions: [entry.opens ? "expand" : "invoke"],
    };
  });
  const list = { element_index: next, role: "Menu", label: "DropDown", depth: 1 };
  return { ...state, elements: [...elements, list, ...items] };
};

/** The rows of a window worth an agent's reading, in the order the app lists them. */
export const windowRows = (state: WindowState): ReadonlyArray<WindowRow> => {
  const { nodes: joined, parts } = joinNumberFields(toNodes(state));
  const { options, chosen } = closedOptions(joined);
  const nodes = joined.map((node, index) =>
    node.value === "" && chosen.has(index) ? { ...node, value: chosen.get(index)! } : node,
  );
  const title = comparable(state.window_title ?? "");
  const arrows = arrowsOf(nodes);
  const hidden = new Set([...parts, ...options, ...arrows.values(), ...repeatedMenuItems(nodes)]);

  // The last button of a title bar closes the window. The rest of it is furniture.
  const closeButtons = new Map<number, number>();
  nodes.forEach((node, index) => {
    const parent = nodes[node.parent];
    if (parent?.role === "TitleBar" && node.role === "Button") closeButtons.set(node.parent, index);
  });
  const closing = new Set(closeButtons.values());
  nodes.forEach((node, index) => {
    if (!closing.has(index) && (FURNITURE.has(node.role) || hidden.has(node.parent))) {
      hidden.add(index);
    }
  });

  const entryOf = entriesOf(nodes, hidden);
  const children = new Map<number, Array<number>>();
  nodes.forEach((node, index) => {
    if (hidden.has(index)) return;
    const siblings = children.get(node.parent) ?? [];
    siblings.push(index);
    children.set(node.parent, siblings);
  });
  const namesBelow = (index: number): string =>
    (children.get(index) ?? [])
      .map((child) => (nodes[child]!.name === "" ? namesBelow(child) : nodes[child]!.name))
      .join("");

  nodes.forEach((node, index) => {
    if (hidden.has(index)) return;
    const control = CONTROLS.has(node.role) && node.element !== undefined;
    if (node.name === "") {
      if (!control && shownValue(node) === "") hidden.add(index);
      return;
    }
    if (control) return;
    const name = comparable(node.name);
    const parent = nodes[node.parent];
    const siblings = children.get(node.parent) ?? [];
    const at = siblings.indexOf(index);
    const neighbours = [nodes[siblings[at - 1] ?? -1], nodes[siblings[at + 1] ?? -1]];
    if (
      // The window's own name, and text that says its control's name once more.
      (node.parent < 0 && node.role === "Window") ||
      isMenuWindow(node) ||
      (node.role !== "Text" && name === title) ||
      (parent !== undefined && name === comparable(parent.name || shownValue(parent))) ||
      (node.role === "Text" &&
        neighbours.some(
          (neighbour) =>
            neighbour !== undefined &&
            CONTROLS.has(neighbour.role) &&
            comparable(neighbour.name) === name,
        ))
    ) {
      hidden.add(index);
      return;
    }
    // A container named after everything in it.
    const below = compact(namesBelow(index));
    if (below !== "" && compact(node.name) === below) hidden.add(index);
  });

  const rows: Array<WindowRow> = [];
  nodes.forEach((node, index) => {
    if (hidden.has(index)) return;
    let depth = 0;
    const path: Array<string> = [];
    for (let up = node.parent; up >= 0; up = nodes[up]!.parent) {
      const ancestor = nodes[up]!;
      if (!hidden.has(up)) depth += 1;
      if (path.length === 3 || ancestor.parent < 0) continue;
      // A page's title changes with what it shows, and its controls are still the same ones.
      const name =
        ancestor.role === "Document" || comparable(ancestor.name) === title ? "" : ancestor.name;
      if (name !== "" || ancestor.id !== "") path.push(`${ancestor.role}:${ancestor.id}:${name}`);
    }
    const place = path.join("/");
    const around: Array<Scroller> = [];
    for (let up = node.parent; up >= 0; up = nodes[up]!.parent) {
      around.push(...asScroller(nodes[up]!.element));
    }
    const element = node.element;
    const control = CONTROLS.has(node.role) && element !== undefined;
    const value = shownValue(node);
    // Some ids are only the number that Windows gave the control this time.
    const called = node.name === "" && /\D/u.test(node.id) ? node.id : node.name;
    const { content, entry } = entryOf(index);
    rows.push({
      role: node.role,
      name: control && value === "" ? called : node.name,
      value,
      states: statesOf(element, node.role),
      depth,
      key: `${node.role}|${called}`,
      content,
      entry,
      place,
      // Another entry may be shown in what had this id before.
      anchor:
        node.id === "" || entry !== undefined || ENTRIES.has(node.role)
          ? undefined
          : `${node.role}|${node.id}|${place}`,
      token: element?.element_token ?? undefined,
      frame: element?.frame ?? undefined,
      password: element?.is_password === true,
      writable: element?.actions?.includes("set_value") === true,
      editable: element?.actions?.includes("text") === true,
      toggles: element?.actions?.includes("toggle") === true,
      pressable: element?.actions?.some((action) => PRESSES.has(action)) === true,
      expands: element?.actions?.includes("expand") === true,
      arrow: nodes[arrows.get(index) ?? -1]?.element?.element_token ?? undefined,
      scroller: (scrolls(element) ? element?.element_token : undefined) ?? around[0]?.token,
      // The list of a box is a window of its own, below or above that.
      within: around.filter(({ role }) => role !== "ComboBox"),
      closesWindow: closing.has(index),
    });
  });
  return rows;
};

const ROLE_NAMES: Readonly<Record<string, string>> = { Hyperlink: "Link" };

/** `Edit Display = 12 (disabled)`: the row without its number. */
export const rowText = (row: WindowRow) =>
  [
    ROLE_NAMES[row.role] ?? row.role,
    row.name,
    row.value === "" ? "" : `= ${row.value}`,
    row.states.length === 0 ? "" : `(${row.states.join(", ")})`,
  ]
    .filter((part) => part !== "")
    .join(" ");

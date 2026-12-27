import * as Result from "effect/Result";

import type { KeyPress } from "../keyChord.ts";
import {
  aimAt,
  asksForText,
  type ComputerAction,
  followsFocus,
  nameOf,
  opensWindow,
  promisesDialog,
  refOf,
} from "./computerActions.ts";
import type { Bounds, DriverFrame } from "./driverReplies.ts";
import type { HandCall, HandResult, HandSteps, OpenMenu } from "./windowHandProgram.ts";
import { PROBLEMS } from "./windowProblems.ts";
import { menuEntryOf, type Scroller } from "./windowRows.ts";
import { findByName, type NameMiss } from "./windowTargets.ts";
import type { NumberedRow } from "./windowUpdate.ts";

export interface Size {
  readonly width: number;
  readonly height: number;
}

/**
 * How a window takes input. `web` is Chromium, which lists its controls only after it was first
 * asked. `forms` and `wpf` are the two ways to build an app with .NET. Such an app takes what is in
 * a field when the keyboard leaves that, so its input has to come as it does from a person.
 */
export type WindowKind = "forms" | "wpf" | "web" | "other";

/**
 * What ran since a window was read, at most. After some time alone the rows are still those the
 * agent was told of, but may be somewhere else. After a long time it is `anything`.
 */
export type Since = "nothing" | "text" | "time" | "choice" | "anything";

/** What planning needs to know of a window. */
export interface PlannedWindow {
  readonly kind: WindowKind;
  readonly bounds: Bounds;
  readonly rows: ReadonlyArray<NumberedRow>;
  readonly scrollers: ReadonlyArray<Scroller>;
  /** What the hand last said of a menu that is open in front of it. */
  readonly menu?: HandResult["menu"];
  /** The driver's latest picture of it, in which it measures points. */
  readonly frame: Size | undefined;
  /** The picture the agent saw last. */
  readonly shown: Size | undefined;
  readonly since: Since;
}

/** A step for the driver. One request to it carries many. */
export type DriverStep = Readonly<Record<string, Readonly<Record<string, unknown>>>>;
export type HandStep = HandCall & {
  /** What is done instead where the hand finds nothing to do. */
  readonly otherwise?: ReadonlyArray<Step>;
};
export type Step = DriverStep | HandStep;
export const isByHand = (step: Step): step is HandStep => "hand" in step;

export interface StepBatch {
  /** The actions in it, with a number for every row they name. */
  readonly actions: ReadonlyArray<ComputerAction>;
  readonly steps: ReadonlyArray<Step>;
  /** The action each step belongs to. */
  readonly owners: ReadonlyArray<number>;
  /** The first action that is not in it. */
  readonly end: number;
  /** Points need a picture of the window first. */
  readonly needsFrame: boolean;
  /** Why the action at `end` cannot run. */
  readonly problem: string | undefined;
}

type Planned =
  | {
      readonly steps: ReadonlyArray<Step>;
      /**
       * They go to where a row was when the window was read, not to the row itself. The hand only
       * goes into a `field` where one of that size still is, which will do after some time alone.
       */
      readonly byPlace?: boolean | "field";
    }
  | { readonly needsFrame: true }
  | { readonly problem: string };

/** The wheel notches that move about a page. */
const NOTCHES_PER_PAGE = 5;
/** The driver takes 64 in one request. A press has at most 50, so any one action fits. */
const MAX_STEPS = 60;
/** Typed at once. Stop takes effect between two of them. */
const TYPED_PIECE = /.{1,500}/gsu;
const TEXT_FIELDS: ReadonlySet<string> = new Set(["Edit", "Document", "ComboBox", "Spinner"]);
/** A field that is higher than this has room for several lines. */
const MAX_LINE_HEIGHT = 60;
/** A press on these does something, also one that was meant for what lies below. */
const PRESSED: ReadonlySet<string> = new Set([
  "Button",
  "CheckBox",
  "ComboBox",
  "Hyperlink",
  "RadioButton",
  "SplitButton",
]);
/** They lie on the rows of their table that are scrolled away above it. */
const HEADERS: ReadonlySet<string> = new Set(["Header", "HeaderItem"]);
/** Of an entry at the edge of its list, fewer pixels than this are easily missed. */
const MIN_ENTRY_HEIGHT = 6;
/** These take no text, so what is typed after a press on one belongs in what that brings up. */
const COMMANDS: ReadonlySet<string> = new Set(["Button", "Hyperlink", "MenuItem", "SplitButton"]);
/** One press on these chooses something. It opens no window. */
const CHOICES: ReadonlySet<string> = new Set(["CheckBox", "RadioButton", "ListItem", "TabItem"]);
/** One press on these changes them, and at most brings up a field or two. */
const SWITCHES: ReadonlySet<string> = new Set(["CheckBox", "RadioButton"]);
/** A person who presses one of these goes on with it by the keyboard. */
const LIST_ENTRIES: ReadonlySet<string> = new Set(["ListItem", "DataItem"]);
/** Windows' own lists and tabs tell their app of a press on one, and not of what else chooses it. */
const ENTRIES: ReadonlySet<string> = new Set(["ListItem", "DataItem", "TabItem", "TreeItem"]);

const centre = (frame: DriverFrame) => ({
  x: frame.x + frame.w / 2,
  y: frame.y + frame.h / 2,
});
const contains = (frame: DriverFrame, point: { readonly x: number; readonly y: number }) =>
  point.x >= frame.x &&
  point.y >= frame.y &&
  point.x <= frame.x + frame.w &&
  point.y <= frame.y + frame.h;
const asFrame = (bounds: Bounds): DriverFrame => ({
  x: bounds.x,
  y: bounds.y,
  w: bounds.width,
  h: bounds.height,
});

export const rowOf = (window: Pick<PlannedWindow, "rows">, ref: number) =>
  window.rows.find((row) => row.ref === ref);

/** From the screen to the driver's latest picture of the window. */
const toFrame = (
  window: PlannedWindow,
  frame: Size,
  point: { readonly x: number; readonly y: number },
) => ({
  x: ((point.x - window.bounds.x) * frame.width) / window.bounds.width,
  y: ((point.y - window.bounds.y) * frame.height) / window.bounds.height,
});

/** From the picture the agent saw to the screen. */
const fromPicture = (
  window: PlannedWindow,
  point: { readonly x: number; readonly y: number },
): { readonly x: number; readonly y: number } | string => {
  const { shown, bounds } = window;
  if (shown === undefined) return "needs a picture to point at. Pass `screenshot: true` first.";
  if (point.x < 0 || point.y < 0 || point.x > shown.width || point.y > shown.height) {
    return `points outside the picture, which is ${shown.width}x${shown.height}.`;
  }
  return {
    x: bounds.x + (point.x * bounds.width) / shown.width,
    y: bounds.y + (point.y * bounds.height) / shown.height,
  };
};

const inside = (rows: ReadonlyArray<NumberedRow>, at: number) => {
  let end = at + 1;
  while (end < rows.length && rows[end]!.depth > rows[at]!.depth) end += 1;
  return rows.slice(at + 1, end);
};

const missing = (ref: number) => `needs row ${ref}, which this window does not have.`;
const unfound = (name: string) => `found nothing called "${name}".`;
export const NOT_SHOWN = PROBLEMS.element_not_visible;

/** The control that lies where the middle of a row is. Nothing says which one is on top. */
const crossing = (rows: ReadonlyArray<NumberedRow>, row: NumberedRow, frame: DriverFrame) => {
  const own = new Set(inside(rows, rows.indexOf(row)));
  const middle = centre(frame);
  return rows.find(
    (other, at) =>
      other !== row &&
      (PRESSED.has(other.role) || HEADERS.has(other.role)) &&
      other.frame !== undefined &&
      contains(other.frame, middle) &&
      // Those that are scrolled away have a place as well.
      other.within.every((area) => contains(area.frame, middle)) &&
      !own.has(other) &&
      !inside(rows, at).includes(row),
  );
};

/** The nearest row of some kind around another one, such as the combo box of an option. */
const around = (rows: ReadonlyArray<NumberedRow>, at: number, role: string) => {
  let depth = rows[at]!.depth;
  for (let index = at - 1; index >= 0 && depth > 0; index -= 1) {
    if (rows[index]!.depth >= depth) continue;
    if (rows[index]!.role === role) return index;
    depth = rows[index]!.depth;
  }
  return undefined;
};

/** How a tab is pressed, which a control that is too narrow for all of them may hide. */
const tabOf = (
  { kind, rows }: Pick<PlannedWindow, "kind" | "rows">,
  row: NumberedRow,
): Partial<Pick<HandSteps["click"], "frame" | "hidden" | "tab">> => {
  if (kind === "wpf" || row.role !== "TabItem") return {};
  // Their control often has no name, and then it has no row either.
  const beside = rows.filter(
    ({ depth, place, role }) => role === "TabItem" && depth === row.depth && place === row.place,
  );
  const tab = beside.indexOf(row);
  if (row.frame !== undefined) return { tab };
  const frame = beside.find((other) => other.frame !== undefined)?.frame;
  return frame === undefined ? {} : { tab, frame, hidden: true };
};

const isCutAway = ({ role }: NumberedRow, frame: DriverFrame) =>
  frame.h <= 0 || (ENTRIES.has(role) && frame.h < MIN_ENTRY_HEIGHT);

/** Whether a press on a row lands on it: that shows, also in all that it scrolls in. */
const isInReach = ({ bounds, kind, rows }: PlannedWindow, row: NumberedRow, frame = row.frame) => {
  if (frame === undefined || isCutAway(row, frame)) return false;
  if (frame === row.frame && frame.w <= 0) return false;
  const middle = centre(frame);
  const shows =
    contains(asFrame(bounds), middle) && row.within.every((area) => contains(area.frame, middle));
  // Pages stretch a link over all of a card, below the buttons in it.
  return shows && (kind === "web" || crossing(rows, row, frame) === undefined);
};

/** The scrolling to an entry by its order, as lists give no place to those that do not show. */
const scrollInOrder = (
  rows: ReadonlyArray<NumberedRow>,
  row: NumberedRow,
): DriverStep | undefined => {
  const [area] = row.within;
  if (area === undefined || !ENTRIES.has(row.role)) return undefined;
  const entries = rows.filter(
    ({ role, within }) => role === row.role && within[0]?.token === area.token,
  );
  // The last one that shows is often cut off, and scrolling by a page does not count it.
  const height = 0.9 * Math.max(...entries.map(({ frame }) => frame?.h ?? 0));
  const isWhole = (entry: NumberedRow) =>
    entry.frame !== undefined &&
    entry.frame.h >= height &&
    contains(area.frame, centre(entry.frame)) &&
    crossing(rows, entry, entry.frame) === undefined;
  const shown = entries.flatMap((entry, at) => (isWhole(entry) ? [at] : []));
  const [first] = shown;
  if (first === undefined) return undefined;
  const at = entries.indexOf(row);
  const far = at < first ? first - at : at - shown.at(-1)!;
  const amount = Math.min(Math.max(Math.ceil(far / shown.length), 1), 50);
  return { scroll: { direction: at < first ? "up" : "down", amount, element_token: area.token } };
};

/** The scrolling that brings a row into view, or nothing where that would not help. */
export const scrollTowards = (
  rows: ReadonlyArray<NumberedRow>,
  row: NumberedRow,
): DriverStep | undefined => {
  const { frame, within } = row;
  if (frame === undefined || isCutAway(row, frame)) return scrollInOrder(rows, row);
  const middle = centre(frame);
  const area = within.find((other) => !contains(other.frame, middle));
  if (area === undefined) {
    const isBelowHeader = HEADERS.has(crossing(rows, row, frame)?.role ?? "");
    return isBelowHeader ? scrollInOrder(rows, row) : undefined;
  }
  if (area.frame.w <= 0 || area.frame.h <= 0) return undefined;
  const [across, down] = [
    (middle.x - centre(area.frame).x) / area.frame.w,
    (middle.y - centre(area.frame).y) / area.frame.h,
  ];
  const isBeside = Math.abs(down) <= 0.5;
  const pages = isBeside ? across : down;
  const direction = isBeside ? (across > 0 ? "right" : "left") : down > 0 ? "down" : "up";
  const amount = Math.min(Math.max(Math.round(Math.abs(pages)), 1), 50);
  return { scroll: { direction, amount, element_token: area.token } };
};

/** A tree goes back to what was just pressed in it, so it is left to do that before it scrolls. */
export const scrollingBy = (
  { kind, scrollers }: Pick<PlannedWindow, "kind" | "scrollers">,
  step: DriverStep,
): ReadonlyArray<Step> => {
  const area = scrollers.find(({ token }) => token === step.scroll?.element_token);
  return area === undefined || kind === "web" || kind === "wpf"
    ? [step]
    : [{ hand: "rest", args: { frame: area.frame } }, step];
};

/** Whether an item of a menu shows. Those of a closed menu have no place, if they are listed. */
export const isPlaced = ({ frame }: NumberedRow) =>
  frame !== undefined && frame.w > 0 && frame.h > 0;

/** The items of a menu: of the one that opens at a row, or of the bar at the top. */
export const menuItemsIn = (rows: ReadonlyArray<NumberedRow>, parent: number | undefined) =>
  rows.filter(
    (row, at) =>
      row.role === "MenuItem" && rows[around(rows, at, "MenuItem") ?? -1]?.ref === parent,
  );

/** Where the items of a menu are that a right click opened in Windows Forms. */
const CONTEXT_MENU = /^(?:ToolBar|Menu):[^:]*:[^/]*DropDown/u;
/** Whether a menu item is in a window of its own, which opened above the one it belongs to. */
export const isInOpenMenu = (rows: ReadonlyArray<NumberedRow>, row: NumberedRow) =>
  isPlaced(row) &&
  (CONTEXT_MENU.test(row.place) || around(rows, rows.indexOf(row), "MenuItem") !== undefined);

const isSimple = (action: Extract<ComputerAction, { kind: "click" }>) =>
  action.count === 1 && action.button === "left";

/** One of the names on the way to a command, with its row where the agent gave that. */
export interface MenuEntry {
  readonly name: string;
  readonly ref?: number | undefined;
}

/** The way to a command in a menu that is not open. */
export const menuPathOf = (
  { kind, rows }: Pick<PlannedWindow, "kind" | "rows">,
  action: ComputerAction,
): ReadonlyArray<MenuEntry> | undefined => {
  if (action.kind === "menu") return action.path.map((name) => ({ name }));
  if (action.kind !== "click" || !isSimple(action) || kind === "web") return undefined;
  const { target } = action;
  let at: number | undefined =
    "ref" in target ? rows.findIndex((row) => row.ref === target.ref) : undefined;
  const row = rows[at ?? -1];
  if (row?.role !== "MenuItem" || isInOpenMenu(rows, row)) return undefined;
  const path: Array<MenuEntry> = [];
  for (; at !== undefined; at = around(rows, at, "MenuItem")) path.unshift(rows[at]!);
  return path;
};

export const byHand = (call: HandCall, otherwise?: ReadonlyArray<Step>): ReadonlyArray<Step> => [
  otherwise === undefined ? call : { ...call, otherwise },
];

/**
 * A press on an item of a menu, which stays open where that opens one more. A menu of WPF slides
 * open, so what is in it says a wrong place at first, and there the driver presses the item itself.
 */
export const menuPress = (
  { kind, rows }: Pick<PlannedWindow, "kind" | "rows">,
  item: NumberedRow,
): ReadonlyArray<Step> => {
  const popup = isInOpenMenu(rows, item);
  return popup && kind === "wpf"
    ? [{ click: { element_token: item.token } }]
    : byHand({ hand: "click", args: { frame: item.frame!, opens: true, popup } });
};

/** The options that a combo box lists while its list is open. */
export const optionsOf = (rows: ReadonlyArray<NumberedRow>, ref: number) =>
  inside(
    rows,
    rows.findIndex((row) => row.ref === ref),
  ).filter((row) => row.role === "ListItem");

type MenuView = Pick<PlannedWindow, "kind" | "menu" | "rows">;
/**
 * How many menus were open in a window when it was read, or that a list was, and an entry of the
 * last one. A menu bar keeps the keyboard after its last menu is closed, so that is one more.
 */
const openIn = ({ kind, menu, rows }: MenuView) => {
  const path: Array<NumberedRow> = [];
  let levels = menu === undefined ? 0 : 1;
  let entry: NumberedRow | undefined;
  for (const row of rows) {
    while (path.length > 0 && path.at(-1)!.depth >= row.depth) path.pop();
    let level = 0;
    if (row.role === "MenuItem" && isPlaced(row)) {
      const menus = path.filter(({ role }) => role === "MenuItem").length;
      if (menus > 0 || CONTEXT_MENU.test(row.place)) level = menus + 1;
    }
    // In another app the list closes by itself.
    const isOption = kind === "wpf" && row.role === "ListItem";
    if (isOption && path.some(({ role }) => role === "ComboBox")) level = 1;
    if (level > levels) [levels, entry] = [level, row];
    path.push(row);
  }
  const at: OpenMenu = entry?.frame === undefined ? {} : { frame: entry.frame };
  return { levels, isList: entry?.role === "ListItem", at };
};
/** Closes the menus and the list that are open in a window, which would take the next click or key. */
export const closeOpen = (window: MenuView): ReadonlyArray<Step> => {
  const { levels, at } = openIn(window);
  if (levels === 0) return [];
  return byHand({ hand: "closeMenus", args: window.menu === "listed" ? {} : { levels, ...at } });
};

/**
 * Sets a combo box that Windows draws to an option by its name. Its list is a window of its own, so
 * a press at the place of an option lands on what is below, and a list that is open stays open.
 */
const setOption = (
  { kind, rows }: Pick<PlannedWindow, "kind" | "rows">,
  combo: number,
  name: string,
): ReadonlyArray<Step> => {
  const { arrow, frame, token } = rows[combo]!;
  const set = { set_value: { element_token: token, value: name } };
  if (!inside(rows, combo).some((row) => row.role === "ListItem")) return [set];
  const press = arrow === undefined ? [] : [{ click: { element_token: arrow } }];
  if (frame === undefined || kind === "web") return [set, ...press];
  return [set, ...byHand({ hand: "drop", args: { frame, close: true } }, press)];
};

/** An option of a combo box that the app draws itself, which only its list can change. */
export interface OptionPick {
  /** The row of the combo box. */
  readonly combo: number;
  readonly name: string;
  /** The row of the option, when that was what the agent pressed. */
  readonly option?: number | undefined;
}

export const optionPickOf = (
  window: Pick<PlannedWindow, "kind" | "rows">,
  action: ComputerAction,
): OptionPick | undefined => {
  const { rows, kind } = window;
  const pick = (at: number | undefined, name: string, option?: number) => {
    const combo = at === undefined ? undefined : rows[at];
    if (combo?.role !== "ComboBox" || combo.ref === undefined) return undefined;
    // A page says that it takes a value, and then keeps the old one unless it is text.
    const settable = kind === "web" ? combo.editable : combo.writable;
    return settable ? undefined : { combo: combo.ref, name, option };
  };
  if (action.kind === "fill") {
    const ref = refOf(action);
    return pick(
      rows.findIndex((row) => row.ref === ref),
      action.text,
    );
  }
  if (action.kind !== "click" || !("ref" in action.target)) return undefined;
  if (action.count !== 1 || action.button !== "left") return undefined;
  const { ref } = action.target;
  const at = rows.findIndex((row) => row.ref === ref);
  return rows[at]?.role === "ListItem"
    ? pick(around(rows, at, "ComboBox"), rows[at]!.name, ref)
    : undefined;
};

/** Whether a step may have left a menu or a list open, as nobody has looked since. */
export const mayLeaveOpen = (
  window: Pick<PlannedWindow, "kind" | "rows">,
  action: ComputerAction | undefined,
): boolean => {
  // Elsewhere the hand says so after each step.
  if (window.kind !== "forms" && window.kind !== "wpf") return false;
  if (action?.kind === "press") {
    return action.keys.some(({ key, modifiers }) => key === "f10" || modifiers.includes("alt"));
  }
  if (action?.kind !== "click") return action?.kind === "menu";
  const role = rowOf(window, refOf(action) ?? -1)?.role;
  return action.button === "right" || role === "MenuItem" || role === "ComboBox";
};

/** Whether a key opens a menu, or goes to the menu bar. */
const isMenuKey = ({ key, modifiers }: KeyPress) =>
  key === "f10"
    ? modifiers.every((held) => held === "shift")
    : /^\p{L}$/u.test(key) && modifiers.length === 1 && modifiers[0] === "alt";
/** Whether a press starts with a key that an open menu would take. */
const isForMenu = (action: ComputerAction | undefined) => {
  if (action?.kind !== "press" || action.target !== undefined) return false;
  const { key, modifiers } = action.keys[0]!;
  return modifiers.length === 0 && key !== "escape" && !/^f\d/u.test(key);
};
/** Whether a press has the keys for the menu that the action before it opens. */
const isForMenuOf = (previous: ComputerAction | undefined, action: ComputerAction | undefined) => {
  const opensMenu =
    previous?.kind === "press"
      ? isMenuKey(previous.keys.at(-1)!)
      : previous?.kind === "click" && previous.button === "right";
  return opensMenu && isForMenu(action);
};
/** The menu that was open when a window was last read, if a press is for that. */
const openMenuFor = (
  window: PlannedWindow,
  previous: ComputerAction | undefined,
  action: ComputerAction,
): OpenMenu | undefined => {
  // An action since then may have closed it.
  const isAsRead = previous === undefined || window.since === "nothing";
  if (!isAsRead || window.kind === "web" || !isForMenu(action)) return undefined;
  const { levels, isList, at } = openIn(window);
  return levels > 0 && !isList ? at : undefined;
};

/** Whether an action is meant for the window below its open menu or list, if there is one. */
export const isForBelow = (
  window: Pick<PlannedWindow, "kind" | "rows">,
  action: ComputerAction,
): boolean => {
  const { kind, rows } = window;
  if (kind === "web") return false;
  const pick = optionPickOf(window, action);
  if (pick !== undefined) return optionsOf(rows, pick.combo).length === 0;
  switch (action.kind) {
    case "click": {
      const row = "ref" in action.target ? rowOf(window, action.target.ref) : undefined;
      return row !== undefined && row.role !== "MenuItem";
    }
    case "press":
      return action.target !== undefined || action.keys.every(({ key }) => key === "escape");
    default:
      return action.kind === "fill" || action.kind === "type";
  }
};

/** Whether what a step was for is done already, so nothing is lost when it does not work. */
export const onlyTidiesUp = (
  { steps, owners }: Pick<StepBatch, "steps" | "owners">,
  at: number,
): boolean => {
  const step = steps[at]!;
  // The caret stays in front of a new text, or the list open that an option was picked in.
  if (isByHand(step)) return step.hand === "toEnd" || (step.hand === "drop" && !!step.args.close);
  const isSame = at > 0 && owners[at] === owners[at - 1];
  return isSame && "click" in step && "set_value" in steps[at - 1]!;
};

/**
 * Where a row is pressed, which may be in one half of it when something lies on its middle. An entry
 * of a tree in WPF reaches around all that is below it, and its name comes after the arrow that
 * opens it, which is about as wide as a line is high.
 */
const pressedAt = (window: PlannedWindow, row: NumberedRow): DriverFrame | undefined => {
  const { kind, rows } = window;
  const { frame } = row;
  if (frame === undefined) return undefined;
  if (kind !== "wpf" || row.role !== "TreeItem") {
    if (!ENTRIES.has(row.role)) return frame;
    const half = { ...frame, w: frame.w / 2 };
    const places = [frame, half, { ...half, x: frame.x + half.w }];
    return places.find((place) => isInReach(window, row, place)) ?? frame;
  }
  const below = inside(rows, rows.indexOf(row)).flatMap((other) =>
    other.frame !== undefined && other.frame.y > frame.y ? [other.frame.y - frame.y] : [],
  );
  const h = Math.min(frame.h, ...below);
  return { x: frame.x + Math.min(1.6 * h, frame.w - 4), y: frame.y, w: 0, h };
};

/** A press that the driver gives to the control itself. */
const clickByDriver = (
  window: PlannedWindow,
  row: NumberedRow,
  action: Extract<ComputerAction, { kind: "click" }>,
): Planned => {
  const simple = isSimple(action);
  if (simple && row.arrow !== undefined) {
    return { steps: [{ click: { element_token: row.arrow } }] };
  }
  // The driver sends these to where the row was when it was read.
  const byPlace = !simple || window.kind === "web" || !row.pressable;
  if (byPlace && row.frame !== undefined && !isInReach(window, row)) return { problem: NOT_SHOWN };
  const extra = {
    ...(action.count === 2 ? { count: 2 } : {}),
    ...(action.button === "right" ? { button: "right" } : {}),
  };
  return { steps: [{ click: { element_token: row.token, ...extra } }], byPlace };
};

/** A press in any other app, which only hears of some of them when they come from the mouse. */
const clickNatively = (
  window: PlannedWindow,
  row: NumberedRow,
  action: Extract<ComputerAction, { kind: "click" }>,
): Planned => {
  const byDriver = clickByDriver(window, row, action);
  const isEntry = ENTRIES.has(row.role);
  if (isSimple(action) && !isEntry) {
    const isBox = row.role === "ComboBox" && row.frame !== undefined && "steps" in byDriver;
    if (!isBox) return byDriver;
    const args = { frame: row.frame };
    return { steps: byHand({ hand: "drop", args }, byDriver.steps), byPlace: "field" };
  }
  const tab = tabOf(window, row);
  const frame = pressedAt(window, row) ?? tab.frame;
  if (frame === undefined || !(isInReach(window, row, frame) || "tab" in tab)) {
    const isBelow = isEntry && scrollTowards(window.rows, row) !== undefined;
    return isBelow ? { problem: NOT_SHOWN } : byDriver;
  }
  const args = {
    ...tab,
    frame,
    natively: true,
    right: action.button === "right",
    ...(action.count === 2 ? { count: 2 } : {}),
  };
  const otherwise = "steps" in byDriver ? byDriver.steps : undefined;
  return { steps: byHand({ hand: "click", args }, otherwise), byPlace: true };
};

/** A press in an app of .NET, which takes the keyboard from the field that it was in. */
const clickByHand = (
  window: PlannedWindow,
  row: NumberedRow,
  action: Extract<ComputerAction, { kind: "click" }>,
): Planned => {
  const { rows } = window;
  const isWpf = window.kind === "wpf";
  const simple = isSimple(action);
  const tab = tabOf(window, row);
  const frame = pressedAt(window, row) ?? tab.frame;
  const byDriver = clickByDriver(window, row, action);
  const canScroll = scrollTowards(rows, row) !== undefined;
  if (frame === undefined) {
    if (!isWpf) return canScroll ? { problem: NOT_SHOWN } : byDriver;
    if (!("steps" in byDriver)) return byDriver;
    return { steps: [...byHand({ hand: "leave", args: {} }), ...byDriver.steps] };
  }
  const isShown = isInReach(window, row, frame) || "tab" in tab;
  const count = action.count === 2 ? { count: 2 } : {};
  const extra = { ...count, ...tab, right: action.button === "right" };
  const press = (
    more: Partial<HandSteps["click"]> = {},
    otherwise?: ReadonlyArray<Step>,
  ): Planned => ({
    steps: byHand({ hand: "click", args: { ...extra, frame, ...more } }, otherwise),
    byPlace: true,
  });
  if (row.role === "MenuItem") return { steps: menuPress(window, row), byPlace: true };
  // Only a press that the control takes itself can do without the mouse.
  if (!("steps" in byDriver) || !simple || !row.pressable) {
    if (!isShown) return { problem: NOT_SHOWN };
    if (!simple || !TEXT_FIELDS.has(row.role)) return press();
  }
  const { steps } = "steps" in byDriver ? byDriver : { steps: [] };
  if (row.role === "ComboBox" && !isWpf) {
    if (!isShown && canScroll) return { problem: NOT_SHOWN };
    const drop = byHand({ hand: "drop", args: { frame } }, steps);
    const enter = byHand({ hand: "enter", args: { frame } }, []);
    return { steps: [...enter, ...drop], byPlace: "field" };
  }
  /** The driver finds out whether that is still so. */
  const isOff = row.states.includes("disabled");
  const unseen: Planned = isWpf
    ? { steps: [...byHand({ hand: "leave", args: {} }), ...steps] }
    : { steps };
  if (isShown && row.role === "ComboBox") {
    return row.writable
      ? { steps: [...byHand({ hand: "enter", args: { frame } }, []), ...steps], byPlace: true }
      : press({ opens: true });
  }
  if (isShown && TEXT_FIELDS.has(row.role)) {
    const click = press();
    const otherwise = isWpf || !("steps" in click) ? [] : click.steps;
    return { steps: byHand({ hand: "enter", args: { frame } }, otherwise), byPlace: true };
  }
  if (isOff) return unseen;
  if (!isWpf) {
    const toggles = SWITCHES.has(row.role);
    if (isShown) return toggles ? press({ toggles }, steps) : press();
    const isListed = row.within[0]?.role === "List";
    if (PRESSED.has(row.role) && !isListed) return press({ hidden: true, toggles }, steps);
    // The app hears nothing of an entry that is chosen in some lists without the mouse.
    return canScroll ? { problem: NOT_SHOWN } : unseen;
  }
  const holdsControl = inside(rows, rows.indexOf(row)).some(
    (other) =>
      (PRESSED.has(other.role) || TEXT_FIELDS.has(other.role)) &&
      other.frame !== undefined &&
      contains(other.frame, centre(frame)),
  );
  if (!isShown || holdsControl || row.role === "Hyperlink" || row.role === "TreeItem") {
    return unseen;
  }
  return LIST_ENTRIES.has(row.role) ? press() : press({ ifEditing: true }, steps);
};

const planClick = (
  window: PlannedWindow,
  action: Extract<ComputerAction, { kind: "click" }>,
): Planned => {
  const { target } = action;
  const isOwnWay = window.kind === "forms" || window.kind === "wpf";
  if ("ref" in target) {
    const at = window.rows.findIndex((row) => row.ref === target.ref);
    const row = window.rows[at];
    if (row === undefined) return { problem: missing(target.ref) };
    if (isSimple(action) && row.closesWindow) {
      return { steps: byHand({ hand: "close", args: {} }) };
    }
    const entry = menuEntryOf(row);
    if (entry !== undefined) {
      return { steps: byHand({ hand: "pick", args: { entry } }), byPlace: true };
    }
    const combo = around(window.rows, at, "ComboBox");
    // The list is a window of its own, and a press where an option is lands on what is below.
    if (combo !== undefined && row.role === "ListItem") {
      if (action.button === "right") return { problem: PROBLEMS.nothing };
      const options = inside(window.rows, combo).filter(({ role }) => role === "ListItem");
      const isOnly = options.filter(({ name }) => name === row.name).length === 1;
      // A name that is cut short, or that two options share, does not say which one.
      const byDriver =
        isOnly && !row.name.endsWith("…")
          ? setOption(window, combo, row.name)
          : [{ click: { element_token: row.token } }];
      const { frame } = window.rows[combo]!;
      if (frame === undefined || window.kind === "web") return { steps: byDriver };
      const args = { frame, option: options.indexOf(row) };
      const steps = byHand({ hand: "choose", args }, byDriver);
      return window.kind === "wpf" ? { steps } : { steps, byPlace: "field" };
    }
    if (isOwnWay) return clickByHand(window, row, action);
    return window.kind === "other"
      ? clickNatively(window, row, action)
      : clickByDriver(window, row, action);
  }
  if ("name" in target) return { problem: unfound(target.name) };
  const point = fromPicture(window, target);
  if (typeof point === "string") return { problem: point };
  const right = action.button === "right";
  // Without controls there is nothing for UI Automation to press at that point.
  if (isOwnWay || (window.kind === "other" && window.rows.length === 0)) {
    const frame = { ...point, w: 0, h: 0 };
    const count = action.count === 2 ? { count: 2 } : {};
    return { steps: byHand({ hand: "click", args: { frame, ...count, right } }) };
  }
  if (window.frame === undefined) return { needsFrame: true };
  const extra = {
    ...(action.count === 2 ? { count: 2 } : {}),
    ...(right ? { button: "right" } : {}),
  };
  return { steps: [{ click: { ...toFrame(window, window.frame, point), ...extra } }] };
};

/** A press on a row, with nothing around it. */
export const pressOf = (window: PlannedWindow, ref: number) =>
  planClick(window, { kind: "click", target: { ref }, button: "left", count: 1 });

const planScroll = (
  window: PlannedWindow,
  action: Extract<ComputerAction, { kind: "scroll" }>,
): Planned => {
  const { target, direction } = action;
  let token: string | undefined;
  let point: { readonly x: number; readonly y: number } | undefined;
  if (target === undefined) {
    token = window.scrollers[0]?.token;
  } else if ("ref" in target) {
    const row = rowOf(window, target.ref);
    if (row === undefined) return { problem: missing(target.ref) };
    token = row.scroller;
    point = row.frame === undefined ? undefined : centre(row.frame);
  } else if ("name" in target) {
    return { problem: unfound(target.name) };
  } else {
    const at = fromPicture(window, target);
    if (typeof at === "string") return { problem: at };
    point = at;
    // The largest come first, so the last one around the point is the innermost.
    token = window.scrollers.findLast((scroller) => contains(scroller.frame, at))?.token;
  }
  if (token !== undefined) {
    const step = { scroll: { direction, amount: action.pages, element_token: token } };
    return { steps: scrollingBy(window, step) };
  }
  // Nothing there says it scrolls. The wheel still may, and it needs the window in front.
  const wheel = {
    direction,
    amount: Math.min(action.pages * NOTCHES_PER_PAGE, 50),
    delivery_mode: "foreground",
  };
  if (point === undefined) return { steps: [{ scroll: wheel }] };
  if (window.frame === undefined) return { needsFrame: true };
  return {
    steps: [{ scroll: { ...wheel, ...toFrame(window, window.frame, point) } }],
    byPlace: target !== undefined && "ref" in target,
  };
};

const PASSWORD = "is for a password. Ask the person to type it themselves.";

/** Where the keyboard goes for a row. Only a field takes a whole click without doing something. */
const keyboardFor = (window: PlannedWindow, row: NumberedRow): HandSteps["enter"] | undefined => {
  const frame = pressedAt(window, row);
  if (frame === undefined || window.kind === "web") return undefined;
  return TEXT_FIELDS.has(row.role) ? { frame } : { frame, touch: true };
};

/** The fields of WPF are no windows of their own, so there nothing says whether one is there. */
const fieldBy = ({ kind }: PlannedWindow) => (kind === "wpf" ? true : "field");

/** A field reads its new text from the start, and what is typed next belongs behind that. */
const TO_END = byHand({ hand: "toEnd", args: {} });
/** Whether the keyboard goes somewhere else with that, so the caret matters no more. */
const isElsewhere = (step: Step | undefined) =>
  step !== undefined && isByHand(step) && (step.hand === "enter" || step.hand === "click");

const typeByHand = (
  text: string,
  first: Partial<HandSteps["type"]>,
  isUnsure: boolean,
): ReadonlyArray<Step> =>
  (text.match(TYPED_PIECE) ?? []).flatMap((piece, index) => {
    const args = { ...first, ...(index === 0 ? {} : { into: undefined }), text: piece };
    const otherwise = [{ type_text: { text: piece, literal: true } }];
    return byHand({ hand: "type", args }, isUnsure ? otherwise : undefined);
  });

const pressByDriver = (
  keys: Extract<ComputerAction, { kind: "press" }>["keys"],
  row?: NumberedRow,
): ReadonlyArray<Step> => {
  const into = row === undefined ? {} : { element_token: row.token };
  return keys.map(({ key, modifiers }) =>
    modifiers.length === 0
      ? { press_key: { key, ...into } }
      : { hotkey: { keys: [...modifiers, key], ...into } },
  );
};

const putsText = (action: ComputerAction | undefined) =>
  action?.kind === "fill" || action?.kind === "type";
/** The row that a step is for. The keys after a text are for the field that it went into. */
export const rowMeant = (
  window: Pick<PlannedWindow, "rows">,
  action: ComputerAction,
  previous: ComputerAction | undefined,
): NumberedRow | undefined => {
  const isForField = action.kind === "press" && putsText(previous);
  const ref = refOf(action) ?? (isForField ? refOf(previous!) : undefined);
  return ref === undefined ? undefined : rowOf(window, ref);
};

const planPress = (
  window: PlannedWindow,
  action: Extract<ComputerAction, { kind: "press" }>,
  own: NumberedRow | undefined,
  previous: ComputerAction | undefined,
): Planned => {
  const { keys } = action;
  const last = rowOf(window, (previous && refOf(previous)) ?? -1);
  // An entry of a tree in WPF is chosen without the mouse, so the tree does not have the keyboard.
  const wasChosen =
    previous?.kind === "click" && window.kind === "wpf" && last?.role === "TreeItem";
  const row = wasChosen ? (own ?? last) : rowMeant(window, action, previous);
  const focusByDriver =
    own === undefined && row !== undefined && row.role !== "ComboBox"
      ? [{ click: { element_token: row.token } }]
      : [];
  const byDriver = [...focusByDriver, ...pressByDriver(keys, focusByDriver.length > 0 ? own : row)];
  if (window.kind === "web") return { steps: byDriver, byPlace: focusByDriver.length > 0 };
  const into = row === undefined ? undefined : keyboardFor(window, row);
  const args = {
    strokes: keys,
    ...(window.kind === "other" ? { natively: true } : {}),
    ...(into === undefined ? {} : { into }),
  };
  if (window.kind === "other" || row === undefined || into === undefined) {
    const steps = byHand({ hand: "keys", args }, byDriver);
    return { steps, byPlace: into !== undefined };
  }
  const isShown = isInReach(window, row, into.frame);
  if (!isShown && window.kind === "wpf") return { problem: NOT_SHOWN };
  // The row of a list is no window of its own, and a click on it gives the list the keyboard.
  const click =
    isShown && window.kind === "forms"
      ? byHand({ hand: "click", args: { frame: into.frame } })
      : [];
  const alone = byHand({ hand: "keys", args: { strokes: keys } });
  return {
    steps: byHand(
      { hand: "keys", args },
      isShown ? [...click, ...alone] : pressByDriver(keys, row),
    ),
    byPlace: true,
  };
};

const planType = (
  window: PlannedWindow,
  { text }: Extract<ComputerAction, { kind: "type" }>,
  own: NumberedRow | undefined,
  previous: ComputerAction | undefined,
): Planned => {
  const { kind } = window;
  const clicked =
    previous?.kind === "click" && previous.button === "left" && "ref" in previous.target
      ? rowOf(window, previous.target.ref)
      : undefined;
  if (own === undefined && clicked?.password === true) return { problem: PASSWORD };
  const row =
    own ?? (clicked?.writable === true && TEXT_FIELDS.has(clicked.role) ? clicked : undefined);
  if (row?.password === true) return { problem: PASSWORD };
  const into = row === undefined ? {} : { element_token: row.token };
  const byDriver = [{ type_text: { text, literal: true, ...into } }];
  if (kind === "web") return { steps: byDriver };
  if (own === undefined) {
    if (row !== undefined) return { steps: byDriver };
    return { steps: typeByHand(text, kind === "other" ? { natively: true } : {}, true) };
  }
  const entry = keyboardFor(window, own);
  if (entry === undefined) return { steps: byDriver };
  if (kind === "wpf" && !isInReach(window, own, entry.frame)) return { problem: NOT_SHOWN };
  const atEnd = { ...entry, atEnd: true };
  if (kind === "wpf" && !own.writable) {
    return { steps: typeByHand(text, { into: atEnd }, false), byPlace: true };
  }
  const steps = [...byHand({ hand: "enter", args: atEnd }, []), ...byDriver, ...TO_END];
  return { steps, byPlace: fieldBy(window) };
};

const planFill = (
  window: PlannedWindow,
  { text, target }: Extract<ComputerAction, { kind: "fill" }>,
  row: NumberedRow,
  byKeyboard: boolean,
): Planned => {
  if (row.password) return { problem: PASSWORD };
  const entry = keyboardFor(window, row);
  if (entry !== undefined && window.kind === "wpf" && !isInReach(window, row, entry.frame)) {
    return { problem: NOT_SHOWN };
  }
  if (row.writable && !byKeyboard) {
    const steps =
      row.role === "ComboBox"
        ? setOption(window, window.rows.indexOf(row), text)
        : [{ set_value: { element_token: row.token, value: text } }];
    if (entry === undefined) return { steps };
    const after = row.role === "ComboBox" ? [] : TO_END;
    return {
      steps: [...byHand({ hand: "enter", args: entry }, []), ...steps, ...after],
      byPlace: fieldBy(window),
    };
  }
  const click = planClick(window, { kind: "click", target, button: "left", count: 1 });
  if (!("steps" in click)) return click;
  const isEmpty = text === "";
  const strokes = [
    { key: "a", modifiers: ["ctrl"] },
    ...(isEmpty ? [{ key: "delete", modifiers: [] }] : []),
  ];
  const byDriver = [...click.steps, ...pressByDriver(strokes)];
  if (entry === undefined) {
    const typed = isEmpty ? [] : [{ type_text: { text, literal: true } }];
    return { ...click, steps: [...byDriver, ...typed] };
  }
  const natively = window.kind === "other" ? { natively: true } : {};
  const otherwise =
    window.kind === "other"
      ? byDriver
      : [...click.steps, ...byHand({ hand: "keys", args: { strokes } })];
  return {
    steps: [
      ...byHand({ hand: "keys", args: { strokes, into: entry, ...natively } }, otherwise),
      ...typeByHand(text, natively, window.kind === "other"),
    ],
    byPlace: true,
  };
};

const planAction = (
  window: PlannedWindow,
  action: ComputerAction,
  previous: ComputerAction | undefined,
  byKeyboard: boolean,
): Planned => {
  const name = nameOf(action);
  if (name !== undefined) return { problem: unfound(name) };
  const ref = refOf(action);
  const own = ref === undefined ? undefined : rowOf(window, ref);
  if (ref !== undefined && own === undefined) return { problem: missing(ref) };
  switch (action.kind) {
    case "click":
      return planClick(window, action);
    case "fill":
      return planFill(window, action, own!, byKeyboard);
    case "type":
      return planType(window, action, own, previous);
    case "press":
      return planPress(window, action, own, previous);
    case "scroll":
      return planScroll(window, action);
    case "drag": {
      const from = fromPicture(window, action.from);
      const to = fromPicture(window, action.to);
      if (typeof from === "string") return { problem: from };
      if (typeof to === "string") return { problem: to };
      if (window.frame === undefined) return { needsFrame: true };
      const start = toFrame(window, window.frame, from);
      const end = toFrame(window, window.frame, to);
      return {
        steps: [
          {
            drag: { from_x: start.x, from_y: start.y, to_x: end.x, to_y: end.y, duration_ms: 300 },
          },
        ],
      };
    }
    // These run on their own.
    case "menu":
    case "wait":
      return { steps: [] };
  }
};

/** Whether a press chose an entry with a check mark, as the driver tells only of the mark. */
export const choseMarked = (
  window: Pick<PlannedWindow, "rows">,
  action: ComputerAction | undefined,
): boolean => {
  if (action?.kind !== "click" || !isSimple(action)) return false;
  const row = rowOf(window, refOf(action) ?? -1);
  return row !== undefined && ENTRIES.has(row.role) && row.toggles;
};

/** Whether a step may open a window, and how sure that is. */
export const opening = (
  window: Pick<PlannedWindow, "rows">,
  action: ComputerAction | undefined,
): "dialog" | "maybe" | "no" => {
  if (action?.kind === "click" && "ref" in action.target) {
    const row = rowOf(window, action.target.ref);
    if (row === undefined) return "maybe";
    if (action.count === 1 && action.button === "left" && CHOICES.has(row.role)) return "no";
    if (promisesDialog(row.name)) return "dialog";
    return TEXT_FIELDS.has(row.role) ? "no" : "maybe";
  }
  if (action?.kind === "menu") return promisesDialog(action.path.at(-1) ?? "") ? "dialog" : "maybe";
  if (action?.kind === "click") return "maybe";
  if (action?.kind === "press") return action.keys.some(opensWindow) ? "maybe" : "no";
  return "no";
};

/**
 * Whether what is typed next needs something that this step brings up first, and how sure that is.
 * A dialog can be slow to open, and until then the text would go to the window below it.
 */
export const bringsPlaceToType = (
  window: Pick<PlannedWindow, "rows">,
  action: ComputerAction,
  next: ComputerAction | undefined,
): "surely" | "maybe" | "no" => {
  if (!followsFocus(next)) return "no";
  if (opening(window, action) === "dialog") return "surely";
  if (next?.kind !== "type") return "no";
  if (action.kind === "press") return action.keys.some(asksForText) ? "surely" : "no";
  if (action.kind === "menu") return "maybe";
  const ref = refOf(action);
  if (action.kind !== "click" || ref === undefined) return "no";
  const row = rowOf(window, ref);
  const isCommand = row !== undefined && COMMANDS.has(row.role) && !row.toggles;
  return isCommand || action.count === 2 ? "maybe" : "no";
};

/** An app scrolls to a field that shows only in part when that gets the keyboard. */
const isCutOff = ({ frame, within }: NumberedRow) =>
  frame !== undefined &&
  within.some(
    ({ frame: area }) =>
      !contains(area, frame) || !contains(area, { x: frame.x + frame.w, y: frame.y + frame.h }),
  );

/** What a step may have done to the rows of its window. An option may bring up other fields. */
export const effectOf = (window: Pick<PlannedWindow, "rows">, action: ComputerAction): Since => {
  const row = rowOf(window, refOf(action) ?? -1);
  const role = row?.role;
  const typed = row !== undefined && isCutOff(row) ? "choice" : "text";
  switch (action.kind) {
    case "wait":
      return "nothing";
    case "type":
      return typed;
    case "fill":
      return role === "ComboBox" ? "choice" : typed;
    case "click":
      if (role !== undefined && role !== "ComboBox" && TEXT_FIELDS.has(role)) return typed;
      return role !== undefined && SWITCHES.has(role) ? "choice" : "anything";
    default:
      return "anything";
  }
};
const SINCE: ReadonlyArray<Since> = ["nothing", "text", "time", "choice", "anything"];
/** Whether rows may be somewhere else now, or stand for something else. */
const mayHaveMoved = (since: Since) => SINCE.indexOf(since) >= SINCE.indexOf("time");
export const laterOf = (left: Since, right: Since) =>
  SINCE.indexOf(left) > SINCE.indexOf(right) ? left : right;

/** Whether another row may be in the place of this one after its app did something. */
export const mayTradePlaces = ({ rows }: Pick<PlannedWindow, "rows">, row: NumberedRow) =>
  row.entry !== undefined ||
  rows.some((other) => other !== row && other.ref !== undefined && other.key === row.key);

/** Whether a step could hit something else than the row it names, unless that is read again. */
export const needsLook = (
  window: PlannedWindow,
  action: ComputerAction,
  previous: ComputerAction | undefined,
  byKeyboard: boolean,
): boolean => {
  if (window.since === "nothing") return false;
  const planned = standsAlone(window, action)
    ? undefined
    : planAction(window, action, previous, byKeyboard);
  const ref = refOf(action);
  const byPlace =
    planned !== undefined &&
    ("needsFrame" in planned ? ref !== undefined : "steps" in planned && planned.byPlace);
  const isSure = byPlace === "field" && window.since === "time";
  if (byPlace && mayHaveMoved(window.since) && !isSure) return true;
  const row = ref === undefined ? undefined : rowOf(window, ref);
  if (row === undefined) return false;
  // What was just put in may have turned it on.
  const isOff = action.kind === "click" && row.states.includes("disabled");
  if (isOff && (window.kind === "forms" || window.kind === "wpf")) return true;
  if (!mayTradePlaces(window, row)) return false;
  if (action.kind !== "click") return mayHaveMoved(window.since);
  // Pressing the same thing again is no other row, as in `+ + +`.
  return byPlace === true || previous?.kind !== "click" || refOf(previous) !== ref;
};

/** A field that gets a text once more, after a step that may still take out the one it `had`. */
export interface Refill {
  readonly had: string;
  /** The row of that step, such as a button that saves, unless it was a key. */
  readonly by: number | undefined;
}
/** An app may take a moment to empty a form. The first field that is filled anew shows that. */
export const refillOf = (
  window: Pick<PlannedWindow, "rows">,
  action: ComputerAction,
  earlier: ReadonlyArray<ComputerAction>,
): Refill | undefined => {
  const ref = refOf(action);
  if (!putsText(action) || ref === undefined) return undefined;
  const at = earlier.findLastIndex((step) => effectOf(window, step) === "anything");
  if (at < 0 || earlier.slice(at + 1).some(putsText)) return undefined;
  const before = earlier.slice(0, at).findLast((step) => putsText(step) && refOf(step) === ref);
  const isText = before?.kind === "fill" || before?.kind === "type";
  return isText ? { had: before.text, by: refOf(earlier[at]!) } : undefined;
};

/** The action with the number of the row it names, as the window was last read. */
export const aimByName = (
  { rows }: Pick<PlannedWindow, "rows">,
  action: ComputerAction,
): Result.Result<ComputerAction, NameMiss> => {
  const name = nameOf(action);
  if (name === undefined) return Result.succeed(action);
  const use = action.kind === "fill" || action.kind === "type" ? "field" : "press";
  return Result.map(findByName(rows, name, use), (ref) => aimAt(action, ref));
};

/**
 * Text typed into a field is what that should read, unless it goes on with what the agent put there
 * just before. A field of several lines keeps its text.
 */
export const asMeant = (
  window: Pick<PlannedWindow, "rows">,
  action: ComputerAction,
  earlier: ReadonlyArray<ComputerAction>,
): ComputerAction => {
  const ref = refOf(action);
  if (action.kind !== "type" || action.target === undefined || ref === undefined) return action;
  const row = rowOf(window, ref);
  const goesOn = earlier.some(
    (step) => (step.kind === "fill" || step.kind === "type") && refOf(step) === ref,
  );
  if (row === undefined || goesOn) return action;
  const isLine =
    row.role !== "Document" &&
    row.value !== "" &&
    !row.value.includes("\\n") &&
    (row.frame?.h ?? 0) <= MAX_LINE_HEIGHT;
  return row.role === "ComboBox" || isLine
    ? { kind: "fill", text: action.text, target: action.target }
    : action;
};

/** These run on their own, between batches. */
export const standsAlone = (window: Pick<PlannedWindow, "kind" | "rows">, action: ComputerAction) =>
  action.kind === "wait" ||
  menuPathOf(window, action) !== undefined ||
  optionPickOf(window, action) !== undefined;

/** As many of the next actions as one request to the driver can carry. */
export const planBatch = (
  window: PlannedWindow,
  actions: ReadonlyArray<ComputerAction>,
  start: number,
  options: {
    /** Actions that did not take the text directly, so it is typed. */
    readonly byKeyboard: ReadonlySet<number>;
    /** Look at the window between any two actions. */
    readonly oneByOne: boolean;
  },
): StepBatch => {
  const steps: Array<Step> = [];
  const owners: Array<number> = [];
  const ran = actions.slice(0, start);
  let { since } = window;
  let end = start;
  const batch = (rest?: Partial<StepBatch>): StepBatch => ({
    actions: ran.slice(start),
    steps,
    owners,
    end,
    needsFrame: false,
    problem: undefined,
    ...rest,
  });
  while (end < actions.length) {
    // A name may stand for something that only comes up now.
    if (nameOf(actions[end]!) !== undefined && since === "anything") break;
    const aimed = aimByName(window, actions[end]!);
    if (Result.isFailure(aimed)) break;
    const action = asMeant(window, aimed.success, ran);
    if (standsAlone(window, action)) break;
    const previous = ran.at(-1);
    const byKeyboard = options.byKeyboard.has(end);
    // The caller has looked for the first of them.
    const isEarly = refillOf(window, action, ran) !== undefined;
    const isUnsure = isEarly || needsLook({ ...window, since }, action, previous, byKeyboard);
    if (end > start && isUnsure) break;
    const planned = planAction(window, action, previous, byKeyboard);
    if ("problem" in planned) return batch({ problem: planned.problem });
    if ("needsFrame" in planned) return batch({ needsFrame: true });
    if (steps.length > 0 && steps.length + planned.steps.length > MAX_STEPS) break;
    const forMenu =
      end > start && isForMenuOf(previous, action)
        ? true
        : openMenuFor({ ...window, since }, previous, action);
    if (steps.at(-1) === TO_END[0] && isElsewhere(planned.steps[0])) {
      steps.pop();
      owners.pop();
    }
    for (const step of planned.steps) {
      const isMarked = forMenu !== undefined && isByHand(step) && step.hand === "keys";
      steps.push(isMarked ? { ...step, args: { ...step.args, forMenu } } : step);
      owners.push(end);
    }
    ran.push(action);
    end += 1;
    since = laterOf(since, effectOf(window, action));
    const opens = opening(window, action);
    if (options.oneByOne || opens === "dialog") break;
    const isNextInMenu = window.kind !== "web" && isForMenuOf(action, actions[end]);
    if (opens === "maybe" && !isNextInMenu && followsFocus(actions[end])) break;
  }
  return batch();
};

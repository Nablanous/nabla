import * as Clock from "effect/Clock";
import * as Effect from "effect/Effect";
import * as Result from "effect/Result";
import * as Schema from "effect/Schema";

import { nameFitter, pickByName } from "../nameFit.ts";
import { type ComputerAction, nameOf, refOf } from "./computerActions.ts";
import type { ComputerDriver, ComputerDriverError, DriverReply } from "./ComputerDriver.ts";
import { ComputerUseError } from "./ComputerUseError.ts";
import {
  type Bounds,
  type DriverWindow,
  windowDetailsOf,
  windowsOf,
  type WindowState,
  windowStateOf,
} from "./driverReplies.ts";
import type { WindowHand } from "./windowHand.ts";
import type { HandResult } from "./windowHandProgram.ts";
import { CUT_SHORT, makeWindowInput } from "./windowInput.ts";
import { makeWindowMenus } from "./windowMenus.ts";
import { firstSentences, missingOption, problemOf, PROBLEMS } from "./windowProblems.ts";
import { rowText, type Scroller, windowRows, windowScrollers, withMenus } from "./windowRows.ts";
import {
  aimByName,
  asMeant,
  bringsPlaceToType,
  closeOpen,
  effectOf,
  isForBelow,
  laterOf,
  mayLeaveOpen,
  mayTradePlaces,
  type MenuEntry,
  menuPathOf,
  needsLook,
  NOT_SHOWN,
  opening,
  type OptionPick,
  optionPickOf,
  optionsOf,
  planBatch,
  pressOf,
  refillOf,
  rowMeant,
  rowOf,
  scrollingBy,
  scrollTowards,
  type Since,
  type Size,
  standsAlone,
  type WindowKind,
} from "./windowSteps.ts";
import { type NumberedRow, numberRows, stillOn } from "./windowUpdate.ts";

/** What the engine knows of one window: how it last read, and what it last showed the agent. */
export interface WindowView {
  readonly id: number;
  readonly pid: number;
  readonly process: string;
  readonly programFile: string | undefined;
  readonly kind: WindowKind;
  title: string;
  bounds: Bounds;
  rows: ReadonlyArray<NumberedRow>;
  scrollers: ReadonlyArray<Scroller>;
  /** A menu that the driver does not list is open in front of it. */
  menu: HandResult["menu"];
  frame: Size | undefined;
  shown: Size | undefined;
  /** The rows of the last answer to the agent. */
  told: ReadonlyArray<NumberedRow> | undefined;
  /** Whether its controls were ever listed. */
  read: boolean;
  /** Until then only pictures say what is in it, as it does not list its controls in time. */
  silentUntil: number;
  /** It was given up on early, as nobody had asked what is in it. */
  hurried: boolean;
  /** Its app was still at work on a step when that was given up on. */
  busy: boolean;
  /** It has more than its rows. */
  cut: boolean;
  /** Its rows are from before, as the app did not say in time what is in it now. */
  missed: boolean;
  /** Its dialogs and palettes, which are windows of their own. */
  owned: ReadonlySet<number>;
  /** It takes no input before a dialog is answered. */
  waits: boolean;
  /** What was in front of it when it refused a step. Not every app says that a window waits. */
  heldBy: number | undefined;
  /** The windows that were there when it last took input, so it waits for none of them. */
  beside: ReadonlySet<number>;
  /** The windows of its app when the driver last said whether it waits. */
  asked: string;
  /** The window that a step was in when this one opened. */
  from: WindowView | undefined;
  /** When its rows were read or last found as they were, and what ran since. */
  readAt: number;
  since: Since;
  /** What the hand remembers of its controls from right before they were read. */
  note: number | undefined;
  /** The buttons that were seen to leave its fields as they are. */
  readonly keeps: Set<number | undefined>;
  /** What the actions of one call used in it, and how many of them there were. */
  used: Map<number, string | undefined>;
  ran: number;
}

export interface WindowPicture {
  readonly data: string;
  readonly mimeType: string;
}

export interface Performed {
  /** The window the last step ended in. */
  readonly view: WindowView;
  readonly done: number;
  /** The last step that ran, with the number of its row, unless its effect was awaited already. */
  readonly last: ComputerAction | undefined;
  /** Why the next step did not run. */
  readonly problem: string | undefined;
  /** It names something that is not there. */
  readonly lost: boolean;
  /** The hand knows how the window was right before the last step. */
  readonly isWatched: boolean;
}

/** An action with the number of the row it names, or why there is none. */
type Aimed = { readonly view: WindowView } & (
  | { readonly action: ComputerAction }
  | { readonly problem: string; readonly lost: boolean }
);

export interface Settled {
  /** Undefined when the app has no window left. */
  readonly view: WindowView | undefined;
  readonly picture: WindowPicture | undefined;
  /** The window that is gone since. */
  readonly closed: string | undefined;
  /** Why the agent may not see what the window shows now. */
  readonly refusal: string | undefined;
}

export interface ComputerWindowsOptions<E> {
  readonly driver: ComputerDriver<E>;
  readonly hand: WindowHand;
  /** Keeps what the driver remembers for one agent apart from the others. */
  readonly session: string;
  /** Settings can change between inputs of a plan. */
  readonly accessRevision: () => number;
  /** Why the agent may not use a window, which can change with what it shows. */
  readonly refusal: (
    window: Pick<WindowView, "process" | "programFile" | "title">,
  ) => string | undefined;
  /** Whether what the window shows can change to something else at any step, as in a browser. */
  readonly changesPages: (process: string) => boolean;
  readonly isNabla: (window: DriverWindow) => boolean;
  readonly appName: (window: DriverWindow) => string;
}

/** Long enough for a picture of any size to measure points in, and quick to take. */
const POINT_PICTURE_EDGE = 48;
const PICTURE_EDGE = 1_280;
/** The most the driver lists. It reads all of a window first, so asking for less saves no time. */
const MAX_ELEMENTS = 5_000;
const LOOK_TIMEOUT_MS = 8_000;
/** Listing the controls keeps the app itself busy, so one that never gets done is left alone. */
const SILENCE_MS = 60_000;
/**
 * A file dialog takes under a second to list itself, some four on a busy machine, and one full of
 * files far longer. Most are used by typing a path instead.
 */
const HURRIED_LOOK_TIMEOUT_MS = 5_000;

/** A dialog may open another one, and so on. */
const MAX_DIALOGS = 4;

const POLL_MS = 60;
const DIALOG_WAIT_MS = 3_000;
const SHORTCUT_WAIT_MS = 1_000;
const FOLLOW_WAIT_MS = 130;
/** How long a press on a button may take to bring up what is typed into next. */
const PLACE_WAIT_MS = 1_200;
/** Most dialogs are there by then. */
const USUAL_DIALOG_MS = 700;
const CLOSING_MS = 500;
/** How long a window may take to react before its answer is that nothing changed. */
const REACTION_MS = 400;
/** How long something that is named may take to come up after the step before. */
const NAME_WAIT_MS = 1_500;
const WEB_SETTLE_MS = 1_200;
const WAIT_LIMIT_MS = 10_000;
const LAUNCH_WAIT_MS = 10_000;
/** What was read longer ago than this may have moved by itself, or by the person's hand. */
const FRESH_MS = 1_000;
/** For so long a name still means the row that the agent was told of. */
const KNOWN_MS = 20_000;
/** How often a step is scrolled to at most, a few pages at a time. */
const MAX_SCROLLS = 6;
/** Beyond this many, the windows that are closed are forgotten. */
const KEPT_VIEWS = 40;

/** The driver no longer has what a step names, so the window is read again and the step repeated. */
const STALE_CODES: ReadonlySet<string> = new Set([
  "invalid_element_token",
  "screenshot_context_missing",
  "stale_element_token",
  "stale_geometry",
  "stale_observation",
  "stale_revision",
]);
/** Typing would not help either. */
const FINAL_FILL_CODES: ReadonlySet<string> = new Set([
  "element_disabled",
  "hand_missing",
  "keyboard_kept",
  "option_not_found",
  "screen_in_use",
  "window_target_not_found",
]);
/** What the lists of pages are made of. */
const OPTIONS: ReadonlySet<string> = new Set(["ListItem", "MenuItem", "TreeItem", "DataItem"]);
const ENTRIES: ReadonlySet<string> = new Set(["ListItem", "TreeItem", "DataItem"]);
/** The window class of a console that Windows draws itself. */
const CONSOLE = "ConsoleWindowClass";
/** What the window classes of the two kinds of .NET app begin with. */
const FORMS_CLASS = "WindowsForms10.";
const WPF_CLASS = "HwndWrapper[";
/** Most controls of these are windows of their own. */
const MADE_OF_WINDOWS: ReadonlySet<WindowKind> = new Set(["forms", "other"]);
const WATCH = { hand: "watch", args: { within: 0 } } as const;
const CLOSING_KEYS: ReadonlySet<string> = new Set(["return", "escape", "space", "f4"]);
/** Pickers Windows opens for an app, in a program of its own. */
export const isPicker = (process: string) => process.toLowerCase() === "pickerhost.exe";
export const UNKNOWN_PICKER =
  "Cannot verify which app opened this file dialog. Use the app that opened it.";

const now = Clock.currentTimeMillis;
const isUseError = Schema.is(ComputerUseError);

/** The desktop itself, and the agents' cursor that the driver draws over the other windows. */
const isBackdrop = ({ app_name, title }: DriverWindow) => {
  const program = app_name.toLowerCase();
  return (
    program === "cua-driver.exe" || (program === "explorer.exe" && title === "Program Manager")
  );
};

const cameUp = (title: string) => `did not run, as "${title}" opened.`;
const isBehind = (title: string) => `did not run, as "${title}" is open in front of its window.`;
/** Such a window is printed as disabled in the first line of its tree. */
const isDisabled = (state: WindowState) =>
  state.window_enabled === false ||
  /^- Window[^\n]* \[(?:[^\n]* )?enabled=false/u.test(state.tree_markdown ?? "");
const NOTHING_CAME = "did not run, as the step before it opened nothing to type into.";

/** The windows of one agent's thread, and the driver calls that read and move them. */
export const makeComputerWindows = <E>(options: ComputerWindowsOptions<E>) => {
  const { driver, session } = options;
  const views = new Map<number, WindowView>();
  const hand: WindowHand = {
    ...options.hand,
    use: (window, step) =>
      options.hand.use(window, step).pipe(
        Effect.tap(({ menu }) =>
          Effect.sync(() => {
            const view = views.get(window.id);
            if (view !== undefined) view.menu = menu;
          }),
        ),
      ),
  };
  let refs = 0;
  let current: WindowView | undefined;
  let known: ReadonlyArray<DriverWindow> = [];
  const pickerOwners = new Map<number, DriverWindow>();
  let knownAt = 0;
  /** The windows that were there before the steps now running. */
  let before: ReadonlySet<number> = new Set();
  /** Those that were there when the agent last got an answer. */
  let told: ReadonlySet<number> | undefined;
  let run: number | undefined;
  let sessionRun: number | undefined;
  /** The process that reads the windows. */
  let reader: number | undefined;

  const call = (tool: string, args: Readonly<Record<string, unknown>>, timeout?: string) =>
    driver.call(tool, args, timeout as "30 seconds" | undefined).pipe(
      Effect.tap((reply) =>
        Effect.sync(() => {
          run = reply.run;
          reader = reply.pid;
        }),
      ),
    );

  /**
   * Reading a window takes most of the time of a call, and much more of it at a low speed. What is
   * known of an open menu stays as it is: keys that are for one must not go to the window below.
   */
  const hurry = (view: WindowView) =>
    options.hand.use(view, {
      hand: "hurry",
      args: { helpers: reader === undefined ? [] : [reader] },
    });

  const input = makeWindowInput({
    call,
    hand,
    session,
    ownWindows: () => known.filter(options.isNabla).map(({ window_id }) => window_id),
    appOf: (id) => known.filter(({ window_id }) => window_id === id).map(options.appName)[0],
  });

  /** Shows the agent's own cursor without the driver's name on it. Lost when the driver restarts. */
  const begin = Effect.suspend(() =>
    sessionRun !== undefined && sessionRun === run
      ? Effect.void
      : call("start_session", { session, cursor_badge: { show_session_label: false } }).pipe(
          Effect.map((reply) => {
            sessionRun = reply.run;
          }),
        ),
  );

  const list = Effect.gen(function* () {
    const reply = yield* call("list_windows", {});
    const earlier = known;
    known = windowsOf(reply.structured).filter((window) => !isBackdrop(window));
    pickerOwners.clear();
    for (const { app_name, window_id, pid } of known) {
      if (!isPicker(app_name)) continue;
      const { ok, owner } = yield* options.hand.use(
        { id: window_id, pid },
        { hand: "owner", args: {} },
      );
      if (!ok || owner === undefined) continue;
      const parent = known.find((w) => w.window_id === owner.id && w.pid === owner.pid);
      if (parent !== undefined) pickerOwners.set(window_id, parent);
    }
    knownAt = yield* now;
    // An app that a dialog held up answers again when that is closed.
    for (const { pid, window_id } of earlier) {
      if (known.some((window) => window.window_id === window_id)) continue;
      for (const view of views.values()) if (view.pid === pid) view.silentUntil = 0;
    }
    return known;
  }).pipe(Effect.withSpan("ComputerWindows.list"));

  const remember = () => {
    before = new Set(known.map((window) => window.window_id));
  };

  const isOpen = (view: WindowView) => known.some((window) => window.window_id === view.id);

  /** Whether the window is still there, which then has its title of now. */
  const renew = (view: WindowView) =>
    list.pipe(
      Effect.map((windows) => {
        const live = windows.find((window) => window.window_id === view.id);
        if (live !== undefined) view.title = live.title;
        return live !== undefined;
      }),
    );

  const front = (windows: ReadonlyArray<DriverWindow>) =>
    windows.toSorted((left, right) => (right.z_index ?? 0) - (left.z_index ?? 0))[0];

  const ownsPicker = (view: WindowView, id: number) => {
    const parent = pickerOwners.get(id);
    return parent?.window_id === view.id && parent.pid === view.pid;
  };
  const belongsTo = (view: WindowView) => (window: DriverWindow) => {
    if (isPicker(window.app_name)) return ownsPicker(view, window.window_id);
    return window.pid === view.pid || window.app_name.toLowerCase() === view.process.toLowerCase();
  };

  /** The window that says which app one is of. A file dialog can run in a program of its own. */
  const appView = (view: WindowView) => {
    let owner = view;
    for (let hops = 0; isPicker(owner.process); hops += 1) {
      if (
        hops >= MAX_DIALOGS ||
        !owner.from ||
        !ownsPicker(owner.from, owner.id) ||
        !known.some((window) => window.window_id === owner.id && window.pid === owner.pid)
      )
        return undefined;
      owner = owner.from;
    }
    return owner;
  };
  const refusalOf = (view: WindowView) => {
    const app = appView(view);
    return app === undefined ? UNKNOWN_PICKER : options.refusal(app);
  };

  /** The windows of the same app in front of one. */
  const above = (view: WindowView) => {
    const place = known.find(({ window_id }) => window_id === view.id)?.z_index ?? 0;
    return known.filter(belongsTo(view)).filter(({ z_index }) => (z_index ?? 0) > place);
  };
  /** What holds a window up: one that came up since it last took input, or a dialog of its own. */
  const holderOf = (view: WindowView) => {
    const own = known.filter(belongsTo(view)).filter(({ window_id }) => view.owned.has(window_id));
    const isNew = ({ window_id }: DriverWindow) => !view.beside.has(window_id);
    const over = above(view);
    return front(own.filter(isNew)) ?? front(over.filter(isNew)) ?? front(own) ?? front(over);
  };
  /** The dialog that a window waits for, as far as is known. */
  const dialogOf = (view: WindowView) => {
    const holder = known.find(
      (window) => window.window_id === view.heldBy && belongsTo(view)(window),
    );
    return holder !== undefined || !view.waits ? holder : holderOf(view);
  };

  const appWindows = (view: WindowView) =>
    known
      .filter(belongsTo(view))
      .map(({ window_id }) => window_id)
      .toSorted((left, right) => left - right)
      .join();
  /** Keeps what a reply says of the other windows of an app. */
  const noteOthers = Effect.fnUntraced(function* (view: WindowView, state: WindowState) {
    view.owned = new Set(state.owned_windows?.map(({ window_id }) => window_id));
    view.waits = isDisabled(state);
    const listed = new Set(known.map(({ window_id }) => window_id));
    if (!view.owned.isSubsetOf(listed)) yield* list;
    view.asked = appWindows(view);
    if (state.window_enabled === true) {
      view.beside = new Set(known.map(({ window_id }) => window_id));
    }
  });

  /** The view of a window, with how it takes input. */
  const open = Effect.fn("ComputerWindows.open")(function* (window: DriverWindow) {
    const seen = views.get(window.window_id);
    if (
      seen !== undefined &&
      seen.pid === window.pid &&
      (!isPicker(seen.process) || appView(seen) !== undefined)
    ) {
      seen.title = window.title;
      seen.bounds = window.bounds;
      return seen;
    }
    const details = windowDetailsOf(
      (yield* call("debug_window_info", { pid: window.pid })).structured,
    );
    const { windows: own = [] } = details;
    const name = own.find(({ hwnd }) => hwnd === window.window_id)?.class_name ?? "";
    const has = (prefix: string) => own.some((entry) => entry.class_name?.startsWith(prefix));
    const sibling = [...views.values()].find((view) => view.pid === window.pid)?.kind;
    /** How the app goes, for a window that Windows draws for it, such as a file dialog. */
    const appKind = has(FORMS_CLASS) ? "forms" : has("Chrome_WidgetWin") ? "web" : "other";
    const view: WindowView = {
      id: window.window_id,
      pid: window.pid,
      // Windows says a console belongs to the program that runs in it, whichever that is.
      process: name === CONSOLE ? "conhost.exe" : window.app_name,
      programFile: details.exe_path ?? undefined,
      kind: name.startsWith(WPF_CLASS)
        ? "wpf"
        : name.startsWith(FORMS_CLASS)
          ? "forms"
          : sibling === undefined || sibling === "wpf"
            ? appKind
            : sibling,
      title: window.title,
      bounds: window.bounds,
      rows: [],
      scrollers: [],
      menu: undefined,
      frame: undefined,
      shown: undefined,
      told: undefined,
      read: false,
      silentUntil: 0,
      hurried: false,
      busy: false,
      cut: false,
      missed: false,
      owned: new Set(),
      waits: false,
      heldBy: undefined,
      beside: new Set(),
      asked: "",
      from: undefined,
      readAt: 0,
      since: "nothing",
      note: undefined,
      keeps: new Set(),
      used: new Map(),
      ran: 0,
    };
    if (views.size >= KEPT_VIEWS) {
      for (const [id, old] of views) if (old !== current && !isOpen(old)) views.delete(id);
    }
    views.set(view.id, view);
    return view;
  });

  /** The view of a window that came up in front of another one. */
  const enter = Effect.fnUntraced(function* (window: DriverWindow, from: WindowView) {
    const view = yield* open(window);
    if (view !== from && from.from !== view) view.from ??= from;
    return view;
  });

  /** Where a person is once a window is closed: in the one it was opened from. */
  const behind = (view: WindowView) => {
    const passed = new Set([view]);
    for (let { from } = view; from !== undefined && !passed.has(from); { from } = from) {
      passed.add(from);
      const window = known.find(({ window_id }) => window_id === from?.id);
      if (window !== undefined) return window;
    }
    return front(known.filter(belongsTo(view)));
  };

  const closedError = (view: WindowView) =>
    new ComputerUseError({ detail: `"${view.title}" was closed.` });
  const unreadable = Effect.fn("ComputerWindows.unreadable")(function* (
    view: WindowView,
    reply: DriverReply,
  ) {
    yield* list;
    return isOpen(view)
      ? new ComputerUseError({
          detail: `Could not read "${view.title}". ${firstSentences(reply.text)}`,
        })
      : closedError(view);
  });

  const isMinimized = (view: WindowView) =>
    known.some(({ window_id, minimized }) => window_id === view.id && minimized === true);
  /** Shows a window that is minimised, and leaves the keyboard with the person. */
  const restore = Effect.fn("ComputerWindows.restore")(function* (view: WindowView) {
    const { ok, code = "window_minimized" } = yield* input.show(view);
    yield* list;
    return ok || !isMinimized(view) ? undefined : problemOf(code, "");
  });

  /** Takes a picture. A minimised window has none, so it is shown again first. */
  const capture = Effect.fn("ComputerWindows.capture")(function* (view: WindowView, edge: number) {
    if (view.kind === "web") yield* input.uncover(view);
    for (let restored = false; ; restored = true) {
      const reply = yield* call("get_window_state", {
        pid: view.pid,
        window_id: view.id,
        session,
        include_screenshot: true,
        include_accessibility_tree: false,
        max_image_dimension: edge,
      });
      const state = windowStateOf(reply.structured);
      if (!reply.isError && state.screenshot_width != null && state.screenshot_height != null) {
        view.bounds = state.window_bounds ?? view.bounds;
        view.frame = { width: state.screenshot_width, height: state.screenshot_height };
        return reply.image;
      }
      const error = yield* unreadable(view, reply);
      if (restored || !isMinimized(view)) return yield* error;
      yield* restore(view);
    }
  });

  /** A picture for the agent, which then points in it. */
  const picture = (view: WindowView) =>
    capture(view, PICTURE_EDGE).pipe(
      Effect.tap(() =>
        Effect.sync(() => {
          view.shown = view.frame;
        }),
      ),
    );

  /** Reads what the window shows now. Its rows keep their numbers. */
  const look = Effect.fn("ComputerWindows.look")(function* (
    view: WindowView,
    want: {
      readonly picture?: boolean;
      /** It just opened, and nobody asked yet what is in it. */
      readonly arrived?: boolean;
      /** The agent needs its rows, so they are worth a wait. */
      readonly asked?: boolean;
      readonly settled?: boolean;
    },
  ) {
    if (isPicker(view.process) && appView(view) === undefined) {
      return yield* new ComputerUseError({ detail: UNKNOWN_PICKER });
    }
    const startedAt = yield* now;
    // A dialog that came up with the step keeps it from saying anything until that is answered.
    const isWorthATry = view.busy
      ? above(view).every(({ window_id }) => view.beside.has(window_id))
      : want.asked === true && view.hurried;
    const silent = startedAt < view.silentUntil && !isWorthATry;
    const hurried = want.arrived === true && !view.read;
    const edge = want.picture ? PICTURE_EDGE : undefined;
    if (silent && edge === undefined) {
      if (!(yield* renew(view))) return yield* closedError(view);
      view.readAt = yield* now;
      view.since = "nothing";
      return undefined;
    }
    if (view.kind === "web") yield* input.uncover(view);
    // What changes from here on is found by it, also what changes while the rows are read.
    const { note } = MADE_OF_WINDOWS.has(view.kind)
      ? yield* hand.use(view, { hand: "note", args: {} })
      : {};
    let seen = -1;
    for (;;) {
      const reply = yield* call("get_window_state", {
        pid: view.pid,
        window_id: view.id,
        session,
        include_screenshot: edge !== undefined,
        ...(edge === undefined ? {} : { max_image_dimension: edge }),
        ...(silent
          ? { include_accessibility_tree: false }
          : {
              tree_format: "both",
              max_elements: MAX_ELEMENTS,
              timeout_ms: hurried ? HURRIED_LOOK_TIMEOUT_MS : LOOK_TIMEOUT_MS,
            }),
      });
      if (reply.isError) {
        const error = yield* unreadable(view, reply);
        return yield* error;
      }
      const read = windowStateOf(reply.structured);
      yield* noteOthers(view, read);
      const menus =
        view.menu === undefined ? {} : yield* hand.use(view, { hand: "listMenus", args: {} });
      const state = withMenus(read, menus);
      const count = (read.elements?.length ?? 0) + (read.observations?.length ?? 0);
      const unsettled = view.kind === "web" && want.settled === true && count !== seen && !silent;
      seen = count;
      if (unsettled && (yield* now) - startedAt < WEB_SETTLE_MS) continue;

      view.read = true;
      view.title = state.window_title ?? view.title;
      view.bounds = state.window_bounds ?? view.bounds;
      view.frame =
        edge === undefined || state.screenshot_width == null || state.screenshot_height == null
          ? undefined
          : { width: state.screenshot_width, height: state.screenshot_height };
      if (want.picture && view.frame !== undefined) view.shown = view.frame;
      // An app that is busy lists nothing, and its rows are still what the agent knows them as.
      view.missed = count === 0 && state.truncated === true && view.rows.length > 0;
      if (count > 0) {
        const rows = numberRows(view.rows, windowRows(state), () => ++refs, view.used);
        view.rows = view.waits ? stillOn(view.rows, rows) : rows;
        view.note = note;
        view.scrollers = windowScrollers(state);
        view.cut = state.truncated === true;
        view.busy = false;
        view.silentUntil = 0;
      } else if (state.truncated === true && view.rows.length === 0) {
        view.silentUntil = (yield* now) + SILENCE_MS;
        view.hurried = hurried;
      }
      view.readAt = yield* now;
      view.since = "nothing";
      if (want.picture !== true) return undefined;
      // The controls still say what is in a window that gives no picture.
      return (
        reply.image ??
        (yield* picture(view).pipe(Effect.catchIf(isUseError, () => Effect.undefined)))
      );
    }
  });

  /** Reads a window that may close at any moment. Undefined when it did. */
  const lookIfOpen = (view: WindowView, want: Parameters<typeof look>[1]) =>
    look(view, want).pipe(
      Effect.map((image) => ({ image })),
      Effect.catchIf(isUseError, (error) => (isOpen(view) ? Effect.fail(error) : Effect.undefined)),
    );

  const isTold = (id: number) => views.get(id)?.told !== undefined;
  /**
   * The window that takes input when an agent names one of an app: that, or the dialog it waits for
   * once the agent was told of it.
   */
  const inFront = Effect.fn("ComputerWindows.inFront")(function* (named: WindowView) {
    let view = named;
    for (let depth = 0; depth < MAX_DIALOGS; depth += 1) {
      const others = known.filter(belongsTo(view)).filter(({ window_id }) => window_id !== view.id);
      if (!others.some(({ window_id }) => isTold(window_id))) return view;
      if (view.asked !== appWindows(view)) {
        // A small picture says so as well, and takes less time than all that is in the window.
        const reply = yield* call("get_window_state", {
          pid: view.pid,
          window_id: view.id,
          session,
          include_screenshot: true,
          include_accessibility_tree: false,
          max_image_dimension: POINT_PICTURE_EDGE,
        });
        yield* noteOthers(view, windowStateOf(reply.structured));
      }
      const dialog = dialogOf(view);
      if (dialog === undefined || !isTold(dialog.window_id)) return view;
      view = yield* enter(dialog, view);
    }
    return view;
  });

  /** Reads the dialogs that a window waits for. The one that takes input is the first. */
  const dialogsOver = Effect.fn("ComputerWindows.dialogsOver")(function* (view: WindowView) {
    const over: Array<WindowView> = [];
    while (over.length < MAX_DIALOGS) {
      const below = over[0] ?? view;
      const dialog = dialogOf(below);
      const next = dialog && (yield* enter(dialog, below));
      if (next === undefined || next === view || over.includes(next)) break;
      if (refusalOf(next) !== undefined) break;
      if ((yield* lookIfOpen(next, { arrived: true, settled: true })) === undefined) break;
      over.unshift(next);
    }
    return over;
  });

  /** Whether a window refused a step as it waits for a dialog, and not for the control itself. */
  const isHeldUp = Effect.fnUntraced(function* (view: WindowView, action: ComputerAction) {
    if ((yield* lookIfOpen(view, {})) === undefined) return false;
    if (dialogOf(view) !== undefined) return true;
    const row = rowOf(view, refOf(action) ?? -1);
    // The entries of a list are told as disabled together with their window.
    if (row?.states.includes("disabled") === true && !ENTRIES.has(row.role)) return false;
    view.heldBy = holderOf(view)?.window_id;
    return view.heldBy !== undefined;
  });

  /** A window of the app that was not there before. */
  const opened = (windows: ReadonlyArray<DriverWindow>, view: WindowView) =>
    front(windows.filter((window) => !before.has(window.window_id) && belongsTo(view)(window)));

  const awaitOpened = Effect.fn("ComputerWindows.awaitOpened")(function* (
    view: WindowView,
    limitMs: number,
  ) {
    const startedAt = yield* now;
    for (;;) {
      const found = opened(yield* list, view);
      if (found !== undefined || (yield* now) - startedAt >= limitMs) return found;
      yield* Effect.sleep(POLL_MS);
    }
  });

  /**
   * Waits for what the next text goes into: a window that opens, or a control that comes up in the
   * one that is there. An app that is busy with that answers no read before it is done.
   */
  const awaitPlace = Effect.fn("ComputerWindows.awaitPlace")(function* (
    view: WindowView,
    /** Until then only new windows are looked for, as reading the one below takes longer. */
    windowsMs: number,
    limitMs: number,
  ) {
    const startedAt = yield* now;
    const had = new Set(view.rows.map(({ ref }) => ref));
    const early = yield* awaitOpened(view, view.kind === "web" ? FOLLOW_WAIT_MS : windowsMs);
    if (early !== undefined) return { window: early, came: true };
    for (;;) {
      const seen = yield* lookIfOpen(view, {});
      const window = opened(yield* list, view);
      const isKnown = view.rows.length > 0 && seen !== undefined;
      const came = view.rows.some(({ ref }) => ref !== undefined && !had.has(ref));
      if (window !== undefined || came || !isKnown) return { window, came: true };
      if ((yield* now) - startedAt >= limitMs) return { window, came: false };
      yield* Effect.sleep(POLL_MS);
    }
  });

  const print = (view: WindowView) =>
    `${view.title}\n${view.rows.map((row) => `${row.ref ?? ""} ${rowText(row)}`).join("\n")}`;

  /** Whether the app did anything since its window was last read. */
  const hasReacted = Effect.fn("ComputerWindows.hasReacted")(function* (view: WindowView) {
    const earlier = print(view);
    if (opened(yield* list, view) !== undefined) return true;
    return (yield* lookIfOpen(view, {})) === undefined || print(view) !== earlier;
  });

  const waitFor = Effect.fn("ComputerWindows.waitFor")(function* (view: WindowView, text: string) {
    const startedAt = yield* now;
    const wanted = text.toLowerCase();
    let watched = view;
    for (;;) {
      const windows = yield* list;
      const titled = front(
        windows.filter(
          (window) => window.title.toLowerCase().includes(wanted) && belongsTo(view)(window),
        ),
      );
      if (titled !== undefined) return yield* enter(titled, view);
      if (!isOpen(watched)) {
        const next = behind(watched);
        if (next !== undefined) watched = yield* open(next);
      }
      const over = opened(windows, view) ?? dialogOf(watched);
      const newest = over && (yield* enter(over, watched));
      for (const window of new Set(newest === undefined ? [watched] : [newest, watched])) {
        if (!isOpen(window) || (yield* lookIfOpen(window, {})) === undefined) continue;
        if (window.rows.some((row) => rowText(row).toLowerCase().includes(wanted))) return window;
      }
      if ((yield* now) - startedAt >= WAIT_LIMIT_MS) return undefined;
      yield* Effect.sleep(POLL_MS * 4);
    }
  });

  const isGone = (view: WindowView) =>
    lookIfOpen(view, {}).pipe(Effect.map((seen) => seen === undefined));
  /** Presses a row as it stands, and says what is wrong when that does not work. */
  const press = (view: WindowView, ref: number) => {
    const planned = pressOf(view, ref);
    return "steps" in planned
      ? input.runOne(view, planned.steps)
      : Effect.succeed("problem" in planned ? planned.problem : PROBLEMS.nothing);
  };

  /** Opens the list of a combo box the app draws itself, and presses an option in it. */
  const pick = Effect.fn("ComputerWindows.pick")(function* (
    view: WindowView,
    { combo, name, option: pressed }: OptionPick,
  ) {
    const earlier = new Set(view.rows.map((row) => row.ref));
    const own = () => optionsOf(view.rows, combo);
    // A page may draw the list anywhere, so there it is what came with the press.
    const offered = () => {
      const inside = own();
      return inside.length > 0
        ? inside
        : view.rows.filter((row) => OPTIONS.has(row.role) && !earlier.has(row.ref));
    };
    if (own().length === 0) {
      const problem = yield* press(view, combo);
      if (problem !== undefined) return problem;
      const startedAt = yield* now;
      for (;;) {
        const seen = yield* lookIfOpen(view, { settled: true });
        if (seen === undefined) return PROBLEMS.window_target_not_found;
        if (offered().length > 0 || (yield* now) - startedAt >= REACTION_MS) break;
        yield* Effect.sleep(POLL_MS);
      }
    }
    /** Closes the list, which would stay above the person's other windows. */
    const close = Effect.fnUntraced(function* () {
      const listed = new Set(own());
      if (view.kind === "web" || listed.size === 0) return;
      const isStuck = yield* view.kind === "wpf"
        ? input.runOne(view, closeOpen(view))
        : press(view, combo);
      // One more Escape for a list that is gone would be for the window.
      if (isStuck === undefined) view.rows = view.rows.filter((row) => !listed.has(row));
    });
    const options = offered();
    const option =
      pressed === undefined
        ? pickByName(options, name, (row) => row.name)
        : options.find((row) => row.ref === pressed);
    if (option === undefined) {
      yield* close();
      return options.length === 0
        ? "opened a list that is not told here. Use the arrow keys and enter."
        : missingOption(
            name,
            options.map((row) => row.name),
          );
    }
    if (view.kind === "web" && own().length > 0) {
      // This list is a window of its own, and a press there lands on the page below. It takes keys.
      if (options.find((row) => row.name === option.name) !== option) {
        return `is one of several options called "${option.name}". Use the arrow keys and enter.`;
      }
      const box = { element_token: rowOf(view, combo)?.token };
      const problem =
        (yield* input.runOne(view, [
          { type_text: { ...box, text: option.name, literal: true } },
        ])) ?? (yield* input.runOne(view, [{ press_key: { key: "tab" } }]));
      if (problem !== undefined) return problem;
      yield* lookIfOpen(view, {});
      const value = rowOf(view, combo)?.value ?? "";
      return nameFitter(option.name)(value) === "whole"
        ? undefined
        : `did not take: it still reads "${value}".`;
    }
    const problem = yield* input.runOne(view, [{ click: { element_token: option.token } }]);
    // Most lists close with that, and then the same key would do something else in the window.
    if (view.kind !== "web" && !(yield* isGone(view))) yield* close();
    return problem;
  });

  const menus = makeWindowMenus({
    hand,
    input,
    look: (view: WindowView) => Effect.map(isGone(view), (gone) => !gone),
  });
  /** Goes through the menus of a window to a command, or opens the one at the end of the path. */
  const runMenu = Effect.fn("ComputerWindows.runMenu")(function* (
    view: WindowView,
    action: ComputerAction,
    path: ReadonlyArray<MenuEntry>,
  ) {
    const inBar = view.kind === "web" ? undefined : yield* menus.inBar(view, path);
    if (inBar !== undefined) return inBar.problem;
    if (view.kind === "forms" || view.kind === "wpf") {
      const isFresh = view.read && view.since === "nothing";
      if (!isFresh && (yield* isGone(view))) return PROBLEMS.window_target_not_found;
      return yield* menus.inWindow(view, path);
    }
    const ref = refOf(action);
    if (ref !== undefined) return yield* press(view, ref);
    const reply = yield* call("invoke_menu", {
      pid: view.pid,
      window_id: view.id,
      session,
      path: path.map(({ name }) => name),
    });
    return reply.isError ? `did not work: ${firstSentences(reply.text)}` : undefined;
  });

  /** Scrolls until a row shows, as a person would before a press on it. */
  const reveal = Effect.fn("ComputerWindows.reveal")(function* (view: WindowView, ref: number) {
    const places = () =>
      view.rows.map(({ frame }) => (frame === undefined ? "" : `${frame.x},${frame.y}`)).join(" ");
    for (let turn = 0; ; turn += 1) {
      const row = rowOf(view, ref);
      const step = row && scrollTowards(view.rows, row);
      if (step === undefined) return turn > 0 && row !== undefined;
      if (turn === MAX_SCROLLS) return false;
      const earlier = places();
      if ((yield* input.runOne(view, scrollingBy(view, step))) !== undefined) return false;
      const startedAt = yield* now;
      for (;;) {
        if (yield* isGone(view)) return false;
        if (places() !== earlier) break;
        // At the end of what scrolls there, or it only says that it does.
        if ((yield* now) - startedAt >= REACTION_MS) return false;
        yield* Effect.sleep(POLL_MS);
      }
    }
  });

  /**
   * Reads a window again right before a step whose row may have moved, traded places or gone. Says
   * why the step cannot run, which is seldom.
   */
  const catchUp = Effect.fn("ComputerWindows.catchUp")(function* (
    view: WindowView,
    after: {
      /** The window of the step before, which closes when that answered a dialog. */
      readonly from: WindowView | undefined;
      /** Waits for the app to react to that step. */
      readonly patient: boolean;
      /** Whether a field still holds what the app may be about to take out. */
      readonly isKept: () => boolean;
    },
  ) {
    const { from, isKept, patient } = after;
    const isClosing = () => from !== undefined && from !== view && isOpen(from);
    const startedAt = yield* now;
    while (isClosing() && (yield* now) - startedAt < CLOSING_MS) {
      yield* Effect.sleep(POLL_MS);
      yield* list;
    }
    const readAt = yield* now;
    for (;;) {
      const reacted = yield* hasReacted(view);
      const isReady = (reacted || !patient) && !isKept();
      if (isReady || (yield* now) - readAt >= REACTION_MS) break;
      yield* Effect.sleep(POLL_MS);
    }
    // A question may have come up while the window was read.
    const window = opened(yield* list, view);
    if (window !== undefined) return cameUp(window.title);
    if (!isOpen(view)) return PROBLEMS.window_target_not_found;
    return view.missed ? PROBLEMS.ax_timeout : undefined;
  });

  /** Whether a step answers a dialog, which then goes away a moment later. */
  const mayClose = (view: WindowView, last: ComputerAction | undefined) =>
    ((last?.kind === "click" && opening(view, last) === "maybe") ||
      (last?.kind === "press" && CLOSING_KEYS.has(last.keys.at(-1)?.key ?? ""))) &&
    [...views.values()].some((other) => other !== view && other.pid === view.pid && isOpen(other));

  /** The same as `refillOf`, unless the step in between is known to leave the fields alone. */
  const refillIn = (
    view: WindowView,
    action: ComputerAction,
    earlier: ReadonlyArray<ComputerAction>,
  ) => {
    const refill = refillOf(view, action, earlier);
    return refill === undefined || view.keeps.has(refill.by) ? undefined : refill;
  };

  /**
   * Whether the row of a step is still the control that it was when its window was read. Windows
   * says so at once of one that is a window of its own, and to read all again takes far longer.
   */
  const stands = Effect.fn("ComputerWindows.stands")(function* (
    view: WindowView,
    action: ComputerAction,
    earlier: ReadonlyArray<ComputerAction>,
  ) {
    const { note } = view;
    const last = earlier.at(-1);
    const row = rowMeant(view, action, last);
    if (note === undefined || row?.frame === undefined || row.entry !== undefined) return false;
    if (view.busy || view.missed || row.states.includes("disabled")) return false;
    if (view.since === "anything" && last !== undefined) {
      if (mayClose(view, last)) return false;
      if (opened(yield* list, view) !== undefined || !isOpen(view)) return false;
    }
    const refill = refillIn(view, action, earlier);
    const { ok, isKept } = yield* hand.use(view, {
      hand: "stands",
      args: { note, frame: row.frame, name: row.name, had: refill?.had },
    });
    if (!ok) return false;
    if (isKept === true) view.keeps.add(refill?.by);
    // Of the entries in its lists this says nothing.
    if (view.since === "anything") view.since = "choice";
    view.readAt = yield* now;
    return true;
  });

  const awaitClosed = Effect.fnUntraced(function* (view: WindowView, startedAt: number) {
    while (isOpen(view) && (yield* now) - startedAt < CLOSING_MS) {
      yield* Effect.sleep(POLL_MS);
      yield* list;
    }
  });

  /** Finds it in a palette of the window, or in another one of its own that the agent knows. */
  const aimBeside = Effect.fn("ComputerWindows.aimBeside")(function* (
    view: WindowView,
    action: ComputerAction,
    earlier: ReadonlyArray<ComputerAction>,
  ) {
    const found: Array<Aimed> = [];
    for (const id of view.owned) {
      const other = views.get(id);
      if (other?.told === undefined || refusalOf(other) !== undefined) continue;
      const seen = isOpen(other) && (yield* lookIfOpen(other, { asked: true }));
      const aimed = seen ? aimByName(other, action) : undefined;
      if (aimed === undefined || Result.isFailure(aimed)) continue;
      found.push({ view: other, action: asMeant(other, aimed.success, earlier) });
    }
    return found.length === 1 ? found[0] : undefined;
  });

  /**
   * Finds the row an action calls by its name. The steps before may only just bring it up, in this
   * window, in one that opens, or in the one below when they answered a dialog.
   */
  const aim = Effect.fn("ComputerWindows.aim")(function* (
    start: WindowView,
    action: ComputerAction,
    {
      earlier,
      acted,
      ...given
    }: {
      readonly earlier: ReadonlyArray<ComputerAction>;
      /** The window of the last step that ran. */
      readonly acted: WindowView | undefined;
      /** The dialog that is used instead of the window behind it, which the agent named. */
      readonly instead: WindowView | undefined;
    },
  ): Effect.fn.Return<Aimed, ComputerUseError | ComputerDriverError | E> {
    const last = earlier.at(-1);
    let { instead } = given;
    let view = start;
    if (view.read && !view.waits) {
      const found = aimByName(view, action);
      if (Result.isSuccess(found)) {
        const meant = asMeant(view, found.success, earlier);
        const isSure =
          view.since !== "anything" &&
          !needsLook(view, meant, last, false) &&
          refillIn(view, meant, earlier) === undefined;
        if (isSure || (yield* stands(view, meant, earlier))) return { view, action: meant };
      } else if (found.failure.several && view.since === "nothing") {
        return { view, problem: found.failure.message, lost: false };
      }
    }
    let startedAt = yield* now;
    // One that this step opened is there to stay.
    if (acted === view && mayClose(view, last)) yield* awaitClosed(view, startedAt);
    const patience = acted === undefined ? 0 : NAME_WAIT_MS;
    let arrived = false;
    let reacted = acted === undefined;
    let looked = false;
    for (;;) {
      const windows = yield* list;
      const fresh = opened(windows, view);
      const next = fresh ?? (isOpen(view) ? undefined : behind(view));
      if (next !== undefined) {
        view = yield* fresh === undefined ? open(next) : enter(fresh, view);
        remember();
        arrived = true;
        looked = false;
        reacted = true;
      } else if (!isOpen(view)) {
        return { view, problem: PROBLEMS.window_target_not_found, lost: false };
      }
      const refusal = refusalOf(view);
      if (refusal !== undefined) return { view, problem: `did not run. ${refusal}`, lost: false };
      const dialog = looked ? dialogOf(view) : undefined;
      if (dialog !== undefined) {
        view = yield* enter(dialog, view);
        // The agent has to see one that it may not know before anything is pressed in it.
        if (view.told === undefined && before.has(view.id)) {
          return { view, problem: isBehind(view.title), lost: false };
        }
        remember();
        instead = view;
        arrived = true;
        looked = false;
        reacted = true;
        continue;
      }
      if (looked) {
        if (view.missed) return { view, problem: PROBLEMS.ax_timeout, lost: false };
        const found = aimByName(view, action);
        const waited = (yield* now) - startedAt;
        const settled = reacted || waited >= REACTION_MS;
        if (Result.isSuccess(found)) {
          const row = rowOf(view, refOf(found.success) ?? -1);
          const refill = refillIn(view, found.success, earlier);
          const isKept = refill !== undefined && row?.value === refill.had;
          const isDone = !isKept || waited >= REACTION_MS;
          if (isDone && (settled || row === undefined || !mayTradePlaces(view, row))) {
            if (isKept) view.keeps.add(refill.by);
            return { view, action: asMeant(view, found.success, earlier) };
          }
        } else if (waited >= patience || (found.failure.several && settled)) {
          const { message, several } = found.failure;
          if (several) return { view, problem: message, lost: false };
          const problem = view === instead ? isBehind(view.title) : message;
          return (yield* aimBeside(view, action, earlier)) ?? { view, problem, lost: true };
        }
        yield* Effect.sleep(POLL_MS);
      }
      const known = view.read ? print(view) : undefined;
      const settled = known === undefined;
      looked = (yield* lookIfOpen(view, { asked: true, settled })) !== undefined;
      reacted ||= known !== undefined && print(view) !== known;
      // It may have been slow to show anything, and what is named comes up in it from now on.
      if (looked && arrived) startedAt = yield* now;
      if (looked) arrived = false;
    }
  });

  /** The window an action is about: its row numbers belong to one window each. */
  const windowOf = (action: ComputerAction, view: WindowView) => {
    const ref = refOf(action);
    if (ref === undefined || view.rows.some((row) => row.ref === ref)) return view;
    return [...views.values()].find((other) => other.rows.some((row) => row.ref === ref)) ?? view;
  };

  /** Runs steps in order and stops at the first that does not work. */
  const perform = Effect.fn("ComputerWindows.perform")(function* (
    start: WindowView,
    written: ReadonlyArray<ComputerAction>,
  ) {
    /** As they run: with the number of each row that they name. */
    const actions = [...written];
    let view = start;
    let index = 0;
    let repeated = -1;
    let looked = -1;
    let revealed = -1;
    let closed = -1;
    let isWatched = false;
    /** The window of the last step that ran. */
    let acted: WindowView | undefined;
    const byKeyboard = new Set<number>();
    const stopAt = (done: number, problem: string, lost = false): Performed => ({
      view,
      done,
      last: actions[done - 1],
      problem,
      lost,
      isWatched: false,
    });
    /** Whether the last of the steps is one whose effect may take the app a moment. */
    const isWorthWatching = (at: number) =>
      at === actions.length - 1 &&
      view.note !== undefined &&
      opening(view, actions[at]) === "maybe";
    /** Stops where a dialog keeps a step from its window, which is what the agent sees next. */
    const stopBehind = Effect.fnUntraced(function* (done: number, dialog: DriverWindow) {
      view = yield* enter(dialog, view);
      return { ...stopAt(done, isBehind(dialog.title)), last: undefined };
    });
    /** Scrolls to the row of the step at `index`, once. */
    const comeInReach = Effect.fnUntraced(function* (action: ComputerAction) {
      const ref = refOf(action);
      if (ref === undefined || revealed === index) return false;
      revealed = index;
      return yield* reveal(view, ref);
    });
    /** Stops at a step that did not work, unless it can go on in the dialog that is in its way. */
    const giveUp = Effect.fnUntraced(function* (at: number, problem: string) {
      index = at;
      const action = actions[at]!;
      const isOff = problem === PROBLEMS.element_disabled;
      const dialog = isOff && (yield* isHeldUp(view, action)) ? dialogOf(view) : undefined;
      if (dialog !== undefined) {
        if (nameOf(written[at]!) === undefined || !isTold(dialog.window_id)) {
          return yield* stopBehind(at, dialog);
        }
        // The agent named the app, and what it knows to be in front there.
        view = yield* enter(dialog, view);
        instead = view;
        actions.splice(at, actions.length, ...written.slice(at));
        return undefined;
      }
      const row = rowOf(view, refOf(action) ?? -1);
      const isOn = isOff && isOpen(view) && row?.states.includes("disabled") === false;
      // Leaving a field is what turns on some buttons, and that can take a moment.
      if (isOn && repeated !== at && (action.kind === "click" || action.kind === "fill")) {
        repeated = at;
        actions.splice(at, actions.length, ...written.slice(at));
        return undefined;
      }
      const cover = row === undefined ? front(above(view)) : undefined;
      const note = cover === undefined ? "" : ` "${cover.title}" is open in front of it.`;
      return stopAt(at, `${problem}${note}`);
    });
    const ran = (window: WindowView, steps: ReadonlyArray<ComputerAction>) => {
      acted = window;
      window.ran += steps.length;
      let effect: Since = "nothing";
      for (const step of steps) {
        effect = laterOf(effect, effectOf(window, step));
        const ref = refOf(step);
        if (ref !== undefined) window.used.set(ref, step.kind === "fill" ? step.text : undefined);
      }
      for (const other of views.values()) other.since = laterOf(other.since, effect);
    };
    for (const known of views.values()) {
      known.used.clear();
      known.ran = 0;
    }
    if ((yield* now) - knownAt > FRESH_MS) yield* list;
    view = yield* inFront(start);
    let instead = view === start ? undefined : view;
    // A window that the agent was not told of yet may be the one that its keys and text would hit.
    before = told ?? new Set(known.map((window) => window.window_id));
    const unknown = opened(known, view);
    const [first] = written;
    if (unknown !== undefined && unknown.window_id !== view.id) {
      if (first?.kind !== "wait" && refOf(first!) === undefined) {
        return stopAt(0, cameUp(unknown.title));
      }
    }
    remember();

    while (index < actions.length) {
      view = windowOf(actions[index]!, view);
      current = view;
      const oneByOne = options.changesPages(view.process) || isPicker(view.process);
      if (oneByOne && !(yield* renew(view))) {
        return stopAt(index, PROBLEMS.window_target_not_found);
      }
      const checkedAt = options.accessRevision();
      const checkedTitle = view.title;
      const refusal = refusalOf(view);
      if (refusal !== undefined) return stopAt(index, `did not run. ${refusal}`);
      if (isMinimized(view)) {
        const problem = yield* restore(view);
        if (problem !== undefined) return stopAt(index, problem);
        // All of it was somewhere else.
        if (yield* isGone(view)) return stopAt(index, PROBLEMS.window_target_not_found);
      }
      if (view.kind === "web") yield* input.uncover(view);

      const age = (yield* now) - view.readAt;
      if (age > FRESH_MS) {
        view.since = laterOf(view.since, age > KNOWN_MS ? "anything" : "time");
      }
      const earlier = actions.slice(0, index);
      if (nameOf(actions[index]!) !== undefined) {
        const aimed = yield* aim(view, actions[index]!, { earlier, acted, instead });
        view = aimed.view;
        if ("problem" in aimed) {
          return { ...stopAt(index, aimed.problem, aimed.lost), last: undefined };
        }
        actions[index] = aimed.action;
        looked = index;
        continue;
      }
      const action = asMeant(view, actions[index]!, earlier);
      actions[index] = action;
      const refill = refillIn(view, action, earlier);
      if (
        view.read &&
        looked !== index &&
        (refill !== undefined || needsLook(view, action, actions[index - 1], byKeyboard.has(index)))
      ) {
        looked = index;
        if (yield* stands(view, action, earlier)) continue;
        const ref = refOf(action);
        const row = rowOf(view, ref ?? -1);
        const patient = acted !== undefined && row !== undefined && mayTradePlaces(view, row);
        const isKept = () => refill !== undefined && rowOf(view, ref ?? -1)?.value === refill.had;
        const problem = yield* catchUp(view, { from: acted, patient, isKept });
        if (isKept()) view.keeps.add(refill?.by);
        if (problem !== undefined) return stopAt(index, problem);
        const dialog = dialogOf(view);
        if (dialog !== undefined) return yield* stopBehind(index, dialog);
        continue;
      }

      const isInWay =
        closeOpen(view).length > 0 ||
        (view.since !== "nothing" && mayLeaveOpen(view, actions[index - 1]));
      if (closed !== index && isInWay && isForBelow(view, action)) {
        closed = index;
        if (view.since !== "nothing") yield* lookIfOpen(view, {});
        const steps = closeOpen(view);
        if (steps.length > 0) {
          const problem = yield* input.runOne(view, steps);
          if (problem !== undefined) return stopAt(index, problem);
          ran(view, [action]);
          yield* lookIfOpen(view, {});
          // Its own Escapes are among those.
          if (action.kind === "press" && action.target === undefined) index += 1;
          continue;
        }
      }

      if (standsAlone(view, action)) {
        if (action.kind === "wait") {
          const found = yield* waitFor(view, action.text);
          if (found === undefined)
            return stopAt(index, `waited 10 s for "${action.text}" in vain.`);
          if (found !== view) {
            view = found;
            remember();
          }
        } else {
          isWatched = isWorthWatching(index);
          if (isWatched) yield* hand.use(view, WATCH);
          const path = menuPathOf(view, action);
          // The window is read once more after an option was picked, and not after a command.
          if (path === undefined) ran(view, [action]);
          const problem =
            path === undefined
              ? yield* pick(view, optionPickOf(view, action)!)
              : yield* runMenu(view, action, path);
          if (path !== undefined) ran(view, [action]);
          if (problem === PROBLEMS.stale_element_token && repeated !== index) {
            repeated = index;
            if ((yield* lookIfOpen(view, {})) !== undefined) continue;
          }
          if (problem === NOT_SHOWN && (yield* comeInReach(action))) continue;
          if (problem !== undefined) {
            const stopped = yield* giveUp(index, problem);
            if (stopped !== undefined) return stopped;
            continue;
          }
        }
      } else {
        // It names nothing the agent read, so it may be the first thing done in a window.
        if (!view.read && action.kind === "scroll") yield* lookIfOpen(view, {});
        const plan = () => planBatch(view, actions, index, { byKeyboard, oneByOne });
        let batch = plan();
        if (batch.needsFrame && batch.steps.length === 0) {
          // Points are measured in a picture the driver took after its last list of controls.
          const failed = yield* capture(view, POINT_PICTURE_EDGE).pipe(
            Effect.as(undefined),
            Effect.catchIf(isUseError, (error) => Effect.succeed(error.detail)),
          );
          if (failed !== undefined) return stopAt(index, `did not run. ${failed}`);
          batch = plan();
        }
        if (batch.steps.length === 0) {
          if (batch.problem === NOT_SHOWN && (yield* comeInReach(action))) continue;
          return stopAt(index, batch.problem ?? PROBLEMS.ax_timeout);
        }
        actions.splice(index, batch.actions.length, ...batch.actions);
        ran(view, batch.actions);
        // What the last step does is told from what those before it did.
        const lastAt = batch.owners.at(-1) ?? index;
        isWatched = isWorthWatching(lastAt);
        if (isWatched) {
          const at = batch.owners.indexOf(lastAt);
          const steps = batch.steps.toSpliced(at, 0, WATCH);
          batch = { ...batch, steps, owners: batch.owners.toSpliced(at, 0, lastAt) };
        }

        // Avoid searching installed apps at every keystroke while the same grant stands.
        const { end, broken, isBusy, isInMenu, stopped } = yield* input.run(view, batch, () =>
          !oneByOne && checkedAt === options.accessRevision() && checkedTitle === view.title
            ? undefined
            : refusalOf(view),
        );
        if (stopped !== undefined) return stopAt(end, `did not run. ${stopped}`);
        let done = end;
        if (isInMenu) view.menu = "listed";
        // While such a menu is open, its app is not done with the press that opened it.
        const { menu } = isBusy ? yield* hand.use(view, { hand: "listMenus", args: {} }) : view;
        if (isBusy && menu === undefined) {
          view.silentUntil = (yield* now) + SILENCE_MS;
          view.busy = true;
        }
        if (broken !== undefined) {
          const { owner: at, code, text } = broken;
          index = at;
          const { kind } = actions[at]!;
          if (CUT_SHORT.test(text) && !(yield* renew(view))) {
            // A key that closes its window has none left to be let go in.
            done = at + 1;
          } else if (repeated !== at && STALE_CODES.has(code)) {
            repeated = at;
            if (yield* isGone(view)) return stopAt(at, PROBLEMS.window_target_not_found);
            // What they name may have a new number.
            actions.splice(at, actions.length, ...written.slice(at));
            continue;
          } else if (repeated !== at && code === "window_minimized") {
            repeated = at;
            yield* list;
            continue;
          } else if (code === "menu_missing") {
            // A key before may have opened a window instead, and then this one is for that.
            const window =
              actions[at - 1]?.kind === "press"
                ? yield* awaitOpened(view, SHORTCUT_WAIT_MS)
                : undefined;
            if (window === undefined) return stopAt(at, problemOf(code, text));
            view = yield* enter(window, view);
            remember();
            continue;
          } else if (kind === "fill" && !byKeyboard.has(at) && !FINAL_FILL_CODES.has(code)) {
            byKeyboard.add(at);
            continue;
          } else {
            const stopped = yield* giveUp(at, problemOf(code, text));
            if (stopped !== undefined) return stopped;
            continue;
          }
        } else view.beside = before;
        index = done - 1;
      }

      // What comes next may belong in a window that this step opened.
      const last = actions[index]!;
      index += 1;
      const next = actions[index];
      if (next === undefined) break;
      const opens = opening(view, last);
      if (opens === "no") continue;
      // Looking again before the next step also finds a window that opened.
      if (opens === "maybe") {
        if (nameOf(next) !== undefined) continue;
        if (needsLook(windowOf(next, view), next, last, byKeyboard.has(index))) continue;
      }
      const limitMs =
        opens === "dialog"
          ? DIALOG_WAIT_MS
          : last.kind === "press"
            ? SHORTCUT_WAIT_MS
            : FOLLOW_WAIT_MS;
      const place = bringsPlaceToType(view, last, next);
      const { window, came } =
        place === "no"
          ? { window: yield* awaitOpened(view, limitMs), came: true }
          : yield* awaitPlace(
              view,
              Math.max(limitMs, USUAL_DIALOG_MS),
              place === "surely" ? DIALOG_WAIT_MS : PLACE_WAIT_MS,
            );
      if (!came && place === "surely") return stopAt(index, NOTHING_CAME);
      if (window === undefined) {
        // Keys after the answer to a dialog are for the window behind it.
        if (refOf(next) !== undefined || view.from === undefined || !mayClose(view, last)) continue;
        yield* awaitClosed(view, yield* now);
        const below = isOpen(view) ? undefined : behind(view);
        if (below === undefined) continue;
        view = yield* open(below);
        remember();
        continue;
      }
      view = yield* enter(window, view);
      remember();
      const ref = refOf(next);
      if (ref !== undefined && rowOf(view, ref) === undefined) {
        return stopAt(index, cameUp(view.title));
      }
    }
    return {
      view,
      done: actions.length,
      last: actions.at(-1),
      problem: undefined,
      lost: false,
      isWatched,
    } satisfies Performed;
  });

  /** Looks at where the steps led: a window that opened, the same one, or what is left of the app. */
  const settle = Effect.fn("ComputerWindows.settle")(function* (
    { view, last, isWatched }: Performed,
    want: { readonly picture: boolean },
  ) {
    const refused = refusalOf(view);
    if (refused !== undefined)
      return { view, picture: undefined, closed: undefined, refusal: refused };
    const startedAt = yield* now;
    const opens = opening(view, last);
    /**
     * What tells that the app reacted to the last step. After a press on a button that is not the
     * text or the check marks that the steps before it put in.
     */
    const signs = (isAfter: boolean) => {
      const own = last && refOf(last);
      const isSign = ({ ref, value }: NumberedRow) => {
        if (ref === undefined || ref === own || !view.used.has(ref)) return true;
        const text = view.used.get(ref);
        return isAfter && text !== undefined && value !== text;
      };
      return print(opens === "no" ? view : { ...view, rows: view.rows.filter(isSign) });
    };
    const earlier = signs(false);
    // Without a step that ran there is nothing to wait for.
    const limit =
      last === undefined
        ? 0
        : opens === "maybe" && last.kind === "press"
          ? SHORTCUT_WAIT_MS
          : REACTION_MS;
    /** Whether the app did anything since this was last asked. One that is gone surely did. */
    const didMore = Effect.fnUntraced(function* (within: number) {
      if (last === undefined || view.note === undefined) return false;
      const { ok, hasChanged } = yield* hand.use(view, { hand: "watch", args: { within } });
      return !ok || hasChanged === true;
    });
    let hasReacted = (yield* didMore(0)) && isWatched;
    let isLast = false;
    /** What another window shows, unless it closes meanwhile. */
    const arrive = Effect.fn("ComputerWindows.arrive")(function* (
      window: DriverWindow,
      closed: string | undefined,
      arrived: boolean,
    ): Effect.fn.Return<Settled | undefined, ComputerUseError | ComputerDriverError | E> {
      const next = yield* arrived ? enter(window, view) : open(window);
      const refusal = refusalOf(next);
      if (refusal !== undefined) return { view: next, picture: undefined, closed, refusal };
      const seen = yield* lookIfOpen(next, {
        picture: want.picture,
        arrived,
        settled: true,
      });
      return seen && { view: next, picture: seen.image, closed, refusal: refusalOf(next) };
    });
    const first = yield* awaitOpened(view, opens === "dialog" ? DIALOG_WAIT_MS : 0);
    if (first === undefined && mayClose(view, last)) yield* awaitClosed(view, startedAt);
    for (;;) {
      const fresh = opened(known, view);
      if (fresh !== undefined || !isOpen(view)) {
        const closed = isOpen(view) ? undefined : view.title;
        if (closed !== undefined) views.delete(view.id);
        const window = fresh ?? behind(view);
        if (window === undefined) {
          return {
            view: undefined,
            picture: undefined,
            closed,
            refusal: undefined,
          } satisfies Settled;
        }
        const settled = yield* arrive(window, closed, fresh !== undefined);
        if (settled !== undefined) return settled;
        continue;
      }
      const seen = yield* lookIfOpen(view, { picture: want.picture, settled: true });
      const refusal = refusalOf(view);
      if (refusal !== undefined) {
        return { view, picture: undefined, closed: undefined, refusal } satisfies Settled;
      }
      yield* list;
      if (opened(known, view) !== undefined || !isOpen(view)) continue;
      // Of what the app did while it was read, a part may be missing.
      if (!isLast && (yield* didMore(0))) {
        hasReacted = true;
        isLast = true;
        continue;
      }
      hasReacted ||= signs(true) !== earlier;
      const left = limit - ((yield* now) - startedAt);
      if (hasReacted || left <= 0) {
        // The app may only be slow, and then what is named next is not there yet.
        if (!hasReacted && last !== undefined) view.since = effectOf(view, last);
        return {
          view,
          picture: seen?.image,
          closed: undefined,
          refusal: undefined,
        } satisfies Settled;
      }
      // Not everything that an app draws is a window of its own, so it is read again anyway.
      hasReacted = yield* didMore(left);
      if (!hasReacted) yield* Effect.sleep(POLL_MS * 2);
      yield* list;
    }
  });

  /**
   * The window behind one that came up, read again if a call did more in it than bring that up.
   * A check box pressed on the way would otherwise be pressed once more, and be off again.
   */
  const changedBehind = Effect.fn("ComputerWindows.changedBehind")(function* (view: WindowView) {
    const { from } = view;
    if (from === undefined || from === view || from.ran < 2 || !isOpen(from)) return undefined;
    // Of one that it never saw there is nothing to tell.
    if (from.told === undefined || refusalOf(from) !== undefined) return undefined;
    return yield* look(from, {}).pipe(
      Effect.as(from),
      Effect.catchIf(isUseError, () => Effect.undefined),
    );
  });

  /** Starts a Store app, which Windows does itself, and returns the ids of its windows. */
  const activate = Effect.fn("ComputerWindows.activate")(function* (name: string, aumid: string) {
    const reply = yield* call("launch_app", { aumid }, "40 seconds");
    if (reply.isError) {
      return yield* new ComputerUseError({
        detail: `Could not open ${name}. ${firstSentences(reply.text)}`,
      });
    }
    return windowsOf({ windows: launchedWindows(reply.structured) }).map(
      (window) => window.window_id,
    );
  });

  /** Starts an app and returns its window. */
  const launch = Effect.fn("ComputerWindows.launch")(function* (app: {
    readonly name: string;
    /** The file name of its program in lower case, when it is known. */
    readonly program: string | undefined;
    /** The id of a Store app, or how any other app starts. */
    readonly start: string | Effect.Effect<void, ComputerUseError>;
  }) {
    const { name, program, start } = app;
    const earlier = new Set((yield* list).map((window) => window.window_id));
    const own: ReadonlySet<number> = new Set(
      typeof start === "string"
        ? yield* activate(name, start)
        : yield* start.pipe(Effect.as<ReadonlyArray<number>>([])),
    );
    const startedAt = yield* now;
    for (;;) {
      const windows = yield* list;
      const fresh = windows.filter((window) => !earlier.has(window.window_id));
      const found =
        front(windows.filter((window) => own.has(window.window_id))) ??
        front(fresh.filter((window) => window.app_name.toLowerCase() === program)) ??
        // An app that already ran may only have shown its window again.
        front(windows.filter((window) => window.app_name.toLowerCase() === program)) ??
        ((yield* now) - startedAt > LAUNCH_WAIT_MS / 4 ? front(fresh) : undefined);
      if (found !== undefined) return { window: found, own: own.has(found.window_id) };
      if ((yield* now) - startedAt >= LAUNCH_WAIT_MS) {
        return yield* new ComputerUseError({
          detail: `${name} was started but shows no window yet. Try again in a moment.`,
        });
      }
      yield* Effect.sleep(POLL_MS * 3);
    }
  });

  /** Whether a menu or a list is open in the window in use, as of its last read. */
  const leavesOpen = () => current !== undefined && closeOpen(current).length > 0;
  const closeMenus = Effect.suspend(() =>
    current === undefined ? Effect.void : Effect.ignore(input.runOne(current, closeOpen(current))),
  );

  return {
    begin,
    list,
    renew,
    hurry,
    open,
    dialogsOver,
    look,
    picture,
    perform,
    settle,
    changedBehind,
    launch,
    putBack: input.putBack,
    leavesOpen,
    closeMenus,
    known: () => known,
    current: () => current,
    use: (view: WindowView | undefined) => {
      current = view;
    },
    /** The agent gets an answer, and what opens from now on is new to it. */
    answer: () => {
      told = new Set(known.map((window) => window.window_id));
    },
    /** The program a window runs, when this agent has used one of its windows. */
    appView,
    refusalOf,
    programFile: (window: DriverWindow) =>
      [...views.values()].find((view) => view.pid === window.pid)?.programFile,
  };
};
export type ComputerWindows<E> = ReturnType<typeof makeComputerWindows<E>>;

const launchedWindows = (structured: unknown): ReadonlyArray<unknown> => {
  if (typeof structured !== "object" || structured === null) return [];
  const { windows, pid, name } = structured as Readonly<Record<string, unknown>>;
  return Array.isArray(windows)
    ? windows.map((window: unknown) => ({
        app_name: typeof name === "string" ? name : "",
        pid,
        ...(typeof window === "object" ? window : {}),
      }))
    : [];
};

import * as Effect from "effect/Effect";

import type { ComputerDriver, DriverReply } from "./ComputerDriver.ts";
import type { Bounds, DriverApp, DriverFrame, WindowState } from "./driverReplies.ts";
import type { WindowHand } from "./windowHand.ts";
import type { HandCall, HandFrame, HandResult, HandStroke } from "./windowHandProgram.ts";
import { isByHand, type Step } from "./windowSteps.ts";

/** One control of a made-up window. Without `actions` the driver lists it as plain text. */
export interface FakeControl {
  readonly role: string;
  name?: string;
  value?: string;
  id?: string;
  actions?: ReadonlyArray<string>;
  enabled?: boolean;
  selected?: boolean;
  password?: boolean;
  frame?: DriverFrame;
  /** The driver does not say where it is. */
  placeless?: boolean;
  /** The app draws it itself, so only the driver knows of it. */
  drawn?: boolean;
  children?: ReadonlyArray<FakeControl>;
  /** What a press does to the app. */
  onPress?: () => void;
  /** What a right click on it opens. */
  popup?: FakePopup;
}

/** An open menu that only the hand knows of. Nobody can read one without entries. */
export interface FakePopup {
  readonly entries?: ReadonlyArray<{ readonly name: string; readonly onPress?: () => void }>;
}

export const text = (name: string): FakeControl => ({ role: "Text", name });
export const button = (name: string, onPress?: () => void): FakeControl => ({
  role: "Button",
  name,
  actions: ["invoke"],
  ...(onPress === undefined ? {} : { onPress }),
});
export const edit = (name: string, value = "", more: Partial<FakeControl> = {}): FakeControl => ({
  role: "Edit",
  name,
  value,
  actions: ["set_value"],
  ...more,
});

/** The process that the made-up driver says it is. */
export const DRIVER_PID = 4_000;

const FIRST = ["touch", "into", "frame", "text", "strokes"];
const words = (args: object): ReadonlyArray<string> =>
  Object.entries(args)
    .toSorted(([left], [right]) => FIRST.indexOf(right) - FIRST.indexOf(left))
    .flatMap(([name, value]) => {
      if (value === undefined || value === false) return [];
      if (value === true) return [name];
      if (typeof value === "number") return [`${name} ${value}`];
      if (typeof value.w === "number") {
        return [`${value.x + value.w / 2},${value.y + value.h / 2}`];
      }
      if (name === "into" || name === "forMenu") return [name, ...words(value)];
      if (name !== "strokes") return [String(value)];
      const strokes: ReadonlyArray<HandStroke> = value;
      return strokes.map(({ key, modifiers }) => [...modifiers, key].join("+"));
    });
/** A step in short: `click s1:0` by the driver, `~click 160,70 else click s1:0` by the hand. */
export const brief = (step: Step): string => {
  if (!isByHand(step)) {
    return Object.entries(step)
      .flatMap(([name, args]) => [name, ...words(args)])
      .join(" ");
  }
  const { args, hand, otherwise } = step;
  const own = [`~${hand}`, ...words(args)].join(" ");
  if (otherwise === undefined) return own;
  return `${own} else ${otherwise.map(brief).join("; ") || "nothing"}`;
};

interface Listed {
  readonly control: FakeControl;
  readonly depth: number;
  readonly parent: number | undefined;
  readonly index: number | undefined;
}

const flatten = (controls: ReadonlyArray<FakeControl>): ReadonlyArray<Listed> => {
  const listed: Array<Listed> = [];
  let index = 0;
  const visit = (control: FakeControl, depth: number, parent: number | undefined) => {
    const own = control.actions === undefined ? undefined : index++;
    listed.push({ control, depth, parent, index: own });
    for (const child of control.children ?? []) visit(child, depth + 1, own ?? parent);
  };
  for (const control of controls) visit(control, 1, undefined);
  return listed;
};

/** What the driver answers when it reads such a window. */
export const windowState = (
  title: string,
  controls: ReadonlyArray<FakeControl>,
  options: {
    readonly snapshot?: string;
    readonly bounds?: Bounds;
    readonly picture?: { readonly width: number; readonly height: number };
    /** It takes no input before a dialog is answered. */
    readonly waits?: boolean;
  } = {},
): WindowState => {
  const listed = flatten(controls);
  const snapshot = options.snapshot ?? "s1";
  const bounds = options.bounds ?? { x: 0, y: 0, width: 800, height: 600 };
  const labelOf = (control: FakeControl) => control.name ?? control.value ?? control.id;
  return {
    window_title: title,
    window_bounds: bounds,
    tree_markdown: [
      `- Window "${title}"${options.waits === true ? " [enabled=false]" : ""}`,
      ...listed.map(({ control, depth, index }) => {
        const label = labelOf(control);
        return `${"  ".repeat(depth)}- ${index === undefined ? "" : `[${index}] `}${control.role}${label === undefined ? "" : ` "${label}"`}`;
      }),
    ].join("\n"),
    elements: listed.flatMap(({ control, depth, parent, index }) =>
      index === undefined
        ? []
        : [
            {
              element_index: index,
              element_token: `${snapshot}:${index}`,
              role: control.role,
              label: labelOf(control),
              value: control.value,
              automation_id: control.id,
              enabled: control.enabled ?? true,
              selected: control.selected,
              is_password: control.password,
              depth,
              parent_index: parent,
              frame: control.placeless
                ? undefined
                : (control.frame ?? {
                    x: bounds.x + 10,
                    y: bounds.y + 10 + index * 20,
                    w: 100,
                    h: 20,
                  }),
              actions: control.actions,
            },
          ],
    ),
    observations: [
      { role: "Window", label: title, depth: 0 },
      ...listed.flatMap(({ control, depth, parent, index }) =>
        index !== undefined
          ? []
          : [
              {
                role: control.role,
                label: labelOf(control),
                value: control.value,
                automation_id: control.id,
                depth,
                parent_index: parent,
              },
            ],
      ),
    ],
    ...(options.picture === undefined
      ? {}
      : {
          screenshot_width: options.picture.width,
          screenshot_height: options.picture.height,
        }),
  };
};

/** An entry of a menu bar that Windows draws. */
export interface FakeMenu {
  readonly name: string;
  readonly items?: ReadonlyArray<FakeMenu>;
  readonly enabled?: boolean;
  readonly onPress?: () => void;
}

export interface FakeWindow {
  readonly id: number;
  readonly pid: number;
  readonly process: string;
  readonly programFile: string;
  readonly classes: ReadonlyArray<string>;
  bounds: Bounds;
  title: string;
  minimized: boolean;
  controls: ReadonlyArray<FakeControl>;
  /** Windows of other apps lie over all of it. */
  covered?: boolean;
  /** Its controls are windows of their own, so the hand can tell whether they still stand. */
  readonly isMadeOfWindows?: boolean;
  readonly menus?: ReadonlyArray<FakeMenu>;
  popup?: FakePopup | undefined;
  /** The window it is a dialog or a palette of. The driver lists what is in it there as well. */
  readonly owner?: FakeWindow | undefined;
  /** The window that takes no input before this one is closed. */
  readonly holds?: FakeWindow | undefined;
  /** Nothing says so but the refusal of a step there. */
  readonly holdsUntold?: boolean | undefined;
}

type Reply = Partial<Omit<DriverReply, "run">>;

const refused = (code: string, message: string): Reply => ({
  isError: true,
  text: message,
  structured: { ok: false, steps: [{ index: 0, ok: false, code, message }] },
});

/** A computer with made-up windows behind the driver's own tools. Windows are listed back to front. */
export const makeFakeComputer = () => {
  const windows: Array<FakeWindow> = [];
  const calls: Array<{ readonly tool: string; readonly args: Readonly<Record<string, any>> }> = [];
  const typed: Array<string> = [];
  const snapshots = new Map<number, string>();
  const frames = new Map<number, { readonly width: number; readonly height: number }>();
  const programs = new Map<string, () => void>();
  /** The controls of a window at each note of the hand, with their places. */
  const notes: Array<ReadonlyArray<unknown>> = [];
  const watched = new Map<FakeWindow, string>();
  let apps: ReadonlyArray<DriverApp> = [];
  let nextId = 100;
  let reads = 0;
  let focused: FakeControl | undefined;
  /** Answers a call instead of the made-up windows, when it returns something. */
  let intercept: (tool: string, args: Readonly<Record<string, any>>) => Reply | undefined = () =>
    undefined;

  const open = (
    process: string,
    title: string,
    controls: ReadonlyArray<FakeControl> = [],
    more: Partial<FakeWindow> = {},
  ): FakeWindow => {
    const window: FakeWindow = {
      id: ++nextId,
      pid: windows.find((other) => other.process === process)?.pid ?? nextId * 10,
      process,
      programFile: `C:\\Apps\\${process}`,
      classes: ["Window"],
      bounds: { x: 0, y: 0, width: 800, height: 600 },
      title,
      minimized: false,
      controls,
      ...more,
    };
    windows.push(window);
    return window;
  };
  const close = (window: FakeWindow) => {
    const at = windows.indexOf(window);
    if (at >= 0) windows.splice(at, 1);
  };
  const listed = (window: FakeWindow) => ({
    app_name: window.process,
    pid: window.pid,
    window_id: window.id,
    title: window.title,
    bounds: window.bounds,
    minimized: window.minimized,
    z_index: windows.indexOf(window),
  });

  const ownedBy = (window: FakeWindow) => windows.filter(({ owner }) => owner === window);
  const isHeld = (window: FakeWindow) => windows.some(({ holds }) => holds === window);
  const controlsOf = (window: FakeWindow): ReadonlyArray<FakeControl> => [
    ...ownedBy(window).map((own): FakeControl => ({
      role: "Window",
      name: own.title,
      children: controlsOf(own),
    })),
    ...window.controls,
  ];
  /** What the driver adds to its answer about a window that has others of its own. */
  const othersOf = (window: FakeWindow) => {
    const own = ownedBy(window);
    return own.length === 0
      ? {}
      : {
          owned_windows: own.map(({ id, title }) => ({ window_id: id, title })),
          window_enabled: !isHeld(window),
        };
  };

  const controlAt = (window: FakeWindow, token: string) => {
    const [snapshot, index] = token.split(":");
    return snapshot === snapshots.get(window.id)
      ? flatten(controlsOf(window)).find((entry) => entry.index === Number(index))?.control
      : undefined;
  };
  /** The innermost control at a point of the screen. */
  const controlOn = (window: FakeWindow, x: number, y: number) => {
    const controls = controlsOf(window);
    const state = windowState(window.title, controls, { bounds: window.bounds });
    const index = state.elements?.findLast(
      ({ frame: box }) =>
        box != null && x >= box.x && x <= box.x + box.w && y >= box.y && y <= box.y + box.h,
    )?.element_index;
    return flatten(controls).find((entry) => index !== undefined && entry.index === index)?.control;
  };
  /** Each control and its place, one after the other. */
  const outlineOf = (window: FakeWindow): ReadonlyArray<unknown> => {
    const controls = controlsOf(window);
    const { elements = [] } = windowState(window.title, controls, { bounds: window.bounds });
    return flatten(controls)
      .filter(({ index }) => index !== undefined)
      .flatMap(({ control }, at) => [control, JSON.stringify(elements?.[at]?.frame)]);
  };
  /** The same for a point of the driver's last picture. */
  const controlUnder = (window: FakeWindow, x: number, y: number) => {
    const frame = frames.get(window.id);
    if (frame === undefined) return undefined;
    const { bounds } = window;
    return controlOn(
      window,
      bounds.x + (x * bounds.width) / frame.width,
      bounds.y + (y * bounds.height) / frame.height,
    );
  };

  const step = (window: FakeWindow, tool: string, args: any): Reply | undefined => {
    if (!windows.includes(window)) return refused("window_target_not_found", "No such window.");
    if (isHeld(window)) return refused("element_disabled", "Its window is disabled.");
    if (args.element_token !== undefined || args.x !== undefined || args.from_x !== undefined) {
      if (window.minimized) return refused("window_minimized", "The window is minimized.");
    }
    let control =
      args.element_token === undefined ? undefined : controlAt(window, args.element_token);
    if (args.element_token !== undefined && control === undefined) {
      return refused("stale_element_token", "The element token is stale.");
    }
    if (control?.enabled === false) return refused("element_disabled", "It is disabled.");
    switch (tool) {
      case "click":
      case "drag": {
        const x = args.x ?? args.from_x;
        if (x !== undefined) control ??= controlUnder(window, x, args.y ?? args.from_y);
        focused = control;
        control?.onPress?.();
        return undefined;
      }
      case "set_value":
        if (control === undefined || control.actions?.includes("set_value") !== true) {
          return refused("write_not_applied", "The control takes no value.");
        }
        control.value = args.value;
        return undefined;
      case "type_text":
        typed.push(args.text);
        control ??= focused;
        if (control !== undefined) control.value = `${control.value ?? ""}${args.text}`;
        return undefined;
      case "press_key":
        typed.push(`{${args.key}}`);
        return undefined;
      case "hotkey":
        typed.push(`{${args.keys.join("+")}}`);
        return undefined;
      default:
        return undefined;
    }
  };

  const no = (code: HandResult["code"]): HandResult => ({ ok: false, ...(code && { code }) });
  const DONE: HandResult = { ok: true };
  /** The menu at a place in the bar. */
  const menuAt = (window: FakeWindow, at: ReadonlyArray<number>) =>
    at.reduce<ReadonlyArray<FakeMenu> | undefined>(
      (items, place) => items?.[place]?.items,
      window.menus,
    );

  const doByHand = (window: FakeWindow | undefined, { hand, args }: HandCall): HandResult => {
    if (window === undefined || !windows.includes(window)) return no("window_target_not_found");
    if (hand === "owner") {
      const owner = window.owner;
      return owner === undefined
        ? no("nothing")
        : { ok: true, owner: { id: owner.id, pid: owner.pid } };
    }
    if (hand === "show") {
      const isHidden = window.minimized || window.covered === true;
      window.minimized = false;
      window.covered = false;
      return isHidden ? { ok: true, under: [1] } : DONE;
    }
    if (hand === "hide") {
      window.covered = true;
      return DONE;
    }
    if (window.minimized) return no("window_minimized");
    if (isHeld(window)) return no("element_disabled");
    const controlIn = ({ x, y, w, h }: HandFrame) => controlOn(window, x + w / 2, y + h / 2);
    const enter = (into: { readonly frame: HandFrame } | undefined): HandResult => {
      if (into === undefined) return DONE;
      const control = controlIn(into.frame);
      if (control === undefined) return no("nothing");
      if (control.enabled === false) return no("element_disabled");
      focused = control;
      return DONE;
    };
    switch (hand) {
      case "enter":
        return enter(args);
      case "click": {
        const control = controlIn(args.frame);
        const isEditing = focused?.role === "Edit" && focused !== control;
        if (args.ifEditing === true && !isEditing) return no("nothing");
        if (control?.enabled === false) return no("element_disabled");
        if (window.covered === true && args.natively !== true && args.hidden !== true) {
          return no("background_occluded");
        }
        focused = control;
        if (args.right === true) window.popup = control?.popup;
        else control?.onPress?.();
        return DONE;
      }
      case "keys": {
        const { forMenu } = args;
        const at = typeof forMenu === "object" ? forMenu.frame : undefined;
        const isOpen = window.popup !== undefined || (at !== undefined && controlIn(at));
        if (forMenu !== undefined && !isOpen) return no("menu_missing");
        const entered = enter(args.into);
        if (!entered.ok) return entered;
        for (const { key, modifiers } of args.strokes)
          typed.push(`{${[...modifiers, key].join("+")}}`);
        return DONE;
      }
      case "listMenus": {
        const entries = (window.popup?.entries ?? []).map(({ name }, index) => ({
          name,
          depth: 0,
          frame: { x: 300, y: 300 + 20 * index, w: 120, h: 20 },
          isOff: false,
          isChecked: false,
          opens: false,
        }));
        return { ok: true, entries };
      }
      case "pick": {
        const entry = window.popup?.entries?.[args.entry];
        if (entry === undefined) return no("stale_geometry");
        window.popup = undefined;
        entry.onPress?.();
        return DONE;
      }
      case "closeMenus":
        window.popup = undefined;
        return DONE;
      case "type": {
        const entered = enter(args.into);
        if (!entered.ok) return entered;
        typed.push(args.text);
        if (focused !== undefined) focused.value = `${focused.value ?? ""}${args.text}`;
        return DONE;
      }
      case "choose":
      case "drop": {
        const box = controlIn(args.frame);
        // A box that its app draws itself is no window of its own.
        if (box?.role !== "ComboBox" || box.actions?.includes("set_value") !== true) {
          return no("nothing");
        }
        const options = (box.children ?? []).filter(({ role }) => role === "ListItem");
        if (hand === "drop") {
          if (args.close !== true || options.length > 0) box.onPress?.();
          return DONE;
        }
        const option = options[args.option];
        if (option === undefined) return no("nothing");
        box.value = option.name ?? "";
        box.children = (box.children ?? []).filter(({ role }) => role !== "ListItem");
        option.onPress?.();
        return DONE;
      }
      case "menu": {
        const names = menuAt(window, args.at)?.map(({ name }) => name);
        return names === undefined ? no("nothing") : { ok: true, names };
      }
      case "command": {
        const command = menuAt(window, args.at.slice(0, -1))?.[args.at.at(-1) ?? 0];
        if (command === undefined || command.items !== undefined) return no("nothing");
        if (command.enabled === false) return no("element_disabled");
        command.onPress?.();
        return DONE;
      }
      case "close":
        close(window);
        return DONE;
      case "note":
        if (window.isMadeOfWindows !== true) return DONE;
        return { ok: true, note: notes.push(outlineOf(window)) };
      case "watch": {
        const own = window.controls.filter(({ drawn }) => drawn !== true);
        const [earlier, state] = [watched.get(window), JSON.stringify(own)];
        watched.set(window, state);
        return { ok: true, hasChanged: earlier !== undefined && earlier !== state };
      }
      case "stands": {
        const [noted = [], outline] = [notes[args.note - 1], outlineOf(window)];
        const isSame =
          noted.length === outline.length && noted.every((part, at) => part === outline[at]);
        const control = controlIn(args.frame);
        if (!isSame || control?.name !== args.name) return no("stale_geometry");
        return { ok: true, isKept: args.had !== undefined && control.value === args.had };
      }
      default:
        return DONE;
    }
  };

  const answerByHand = (window: FakeWindow | undefined, call: HandCall): HandResult => {
    const result = doByHand(window, call);
    const popup = window?.popup;
    if (popup === undefined) return result;
    return { ...result, menu: popup.entries === undefined ? "unread" : "listed" };
  };

  const answer = (tool: string, args: Readonly<Record<string, any>>): Reply => {
    const window = windows.find(({ id }) => id === args.window_id);
    switch (tool) {
      case "list_windows":
        return { structured: { windows: windows.map(listed) } };
      case "debug_window_info": {
        const own = windows.filter(({ pid }) => pid === args.pid);
        return {
          structured: {
            exe_path: own[0]?.programFile ?? null,
            windows: own.flatMap(({ id, classes }) =>
              classes.map((class_name) => ({ hwnd: id, class_name })),
            ),
          },
        };
      }
      case "get_window_state": {
        if (window === undefined) return { isError: true, text: "No window with that id exists." };
        if (args.include_screenshot !== true && args.include_accessibility_tree === false) {
          return { isError: true, text: "Nothing to return." };
        }
        const pictured = args.include_screenshot === true && !window.minimized;
        const edge = args.max_image_dimension ?? 800;
        const picture = { width: edge, height: Math.round((edge * 600) / 800) };
        if (pictured) frames.set(window.id, picture);
        const image = pictured ? { mimeType: "image/png", data: `picture-${edge}` } : undefined;
        if (args.include_accessibility_tree === false) {
          return {
            image,
            structured: pictured
              ? {
                  ...othersOf(window),
                  window_bounds: window.bounds,
                  screenshot_width: picture.width,
                  screenshot_height: picture.height,
                }
              : {},
          };
        }
        const snapshot = `s${++reads}`;
        snapshots.set(window.id, snapshot);
        return {
          image,
          structured: {
            ...othersOf(window),
            ...windowState(window.title, controlsOf(window), {
              snapshot,
              bounds: window.bounds,
              waits: windows.some(({ holds, holdsUntold }) => holds === window && !holdsUntold),
              ...(pictured ? { picture } : {}),
            }),
          },
        };
      }
      case "run_steps": {
        const steps: Array<unknown> = [];
        for (const [index, entry] of args.steps.entries()) {
          const [name, own] = Object.entries(entry)[0]!;
          const failure =
            window === undefined
              ? refused("window_target_not_found", "No such window.")
              : step(window, name, own);
          if (failure === undefined) {
            steps.push({ index, ok: true });
            continue;
          }
          const [reason] = (failure.structured as { steps: ReadonlyArray<object> }).steps;
          steps.push({ ...reason, index });
          return { ...failure, structured: { ok: false, steps } };
        }
        return { structured: { ok: true, steps } };
      }
      case "invoke_menu":
        typed.push(`{menu ${args.path.join(" > ")}}`);
        return {};
      case "bring_to_front":
        if (window !== undefined) window.minimized = false;
        return {};
      case "launch_app": {
        const start = programs.get(args.launch_path ?? args.aumid);
        if (start === undefined) return { isError: true, text: "The app was not found." };
        const before = windows.length;
        start();
        return { structured: { windows: windows.slice(before).map(listed) } };
      }
      case "list_apps":
        return { structured: { apps } };
      default:
        return {};
    }
  };

  const driver: ComputerDriver<never> = {
    call: (tool, args) =>
      Effect.sync(() => {
        calls.push({ tool, args });
        return {
          text: "",
          isError: false,
          structured: undefined,
          image: undefined,
          run: 1,
          pid: DRIVER_PID,
          ...(intercept(tool, args) ?? answer(tool, args)),
        };
      }),
    stop: Effect.void,
  };
  /** Its calls are among those of the driver, with a `~` before their names. */
  const hand: WindowHand = {
    warm: Effect.void,
    use: Effect.fnUntraced(function* ({ id }, step) {
      const [tool, args] = [`~${step.hand}`, { ...step.args, window_id: id }];
      calls.push({ tool, args });
      const given = intercept(tool, args);
      if (given !== undefined) return given.structured as HandResult;
      const answerNow = () => {
        const window = windows.find((candidate) => candidate.id === id);
        return answerByHand(window, step);
      };
      let result = answerNow();
      const within = step.hand === "watch" ? step.args.within : 0;
      for (let waited = 0; waited < within && result.hasChanged === false; waited += 20) {
        yield* Effect.sleep(20);
        result = answerNow();
      }
      return result;
    }),
    stop: Effect.void,
  };

  return {
    driver,
    hand,
    windows,
    open,
    close,
    calls,
    typed,
    /** An installed app, and what starting it does. */
    install: (app: DriverApp, start: () => void) => {
      apps = [...apps, app];
      programs.set(app.launch_path ?? app.name, start);
      const aumid = /^shell:appsfolder\\(.+)$/iu.exec(app.launch_path ?? "")?.[1];
      if (aumid !== undefined) programs.set(aumid, start);
    },
    start: (app: DriverApp) => programs.get(app.launch_path ?? app.name)?.(),
    intercept: (answers: typeof intercept) => {
      intercept = answers;
    },
    /** The steps every `run_steps` call carried, by their names. */
    steps: () =>
      calls
        .filter(({ tool }) => tool === "run_steps")
        .map(({ args }) => args.steps.map((entry: object) => Object.keys(entry)[0])),
    /** All that was done in the windows, step by step. */
    sent: () =>
      calls.flatMap(({ tool, args }): ReadonlyArray<string> => {
        if (tool === "run_steps") return args.steps.flatMap((entry: object) => Object.keys(entry));
        return /^~(?!hurry|note|stands|watch)/u.test(tool) ? [tool] : [];
      }),
  };
};
export type FakeComputer = ReturnType<typeof makeFakeComputer>;

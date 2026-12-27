import * as Result from "effect/Result";
import * as Schema from "effect/Schema";

import { type KeyPress, readPresses } from "../keyChord.ts";

const Target = Schema.Union([Schema.Number, Schema.String, Schema.Array(Schema.Number)]);
const Field = Schema.Union([Schema.Number, Schema.String]);

/** One step as an agent writes it: exactly one verb, and what that verb takes. */
export const ComputerActionInput = Schema.Struct({
  click: Schema.optional(
    Target.annotate({ description: "Its number, the text on it, or [x,y] in the picture." }),
  ),
  double_click: Schema.optional(Target),
  right_click: Schema.optional(Target),
  fill: Schema.optional(
    Schema.String.annotate({
      description:
        "Replace the text of field `into`. For a ComboBox, the option to pick: do not open it first, as a name it lacks is answered with those it has.",
    }),
  ),
  into: Schema.optional(
    Field.annotate({ description: "The field: its number or what it is called." }),
  ),
  type: Schema.optional(
    Schema.String.annotate({ description: "Type at the caret. For a field use `fill`." }),
  ),
  press: Schema.optional(
    Schema.String.annotate({ description: "Keys in turn, such as 'ctrl+s' or 'down down enter'." }),
  ),
  menu: Schema.optional(Schema.String.annotate({ description: "Such as 'File > Save as'." })),
  scroll: Schema.optional(Schema.Literals(["up", "down", "left", "right"])),
  amount: Schema.optional(Schema.Number.annotate({ description: "Pages to scroll. Default 1." })),
  at: Schema.optional(Target.annotate({ description: "Where to scroll." })),
  drag: Schema.optional(
    Schema.Array(Schema.Number).annotate({ description: "[x1,y1,x2,y2] in the picture." }),
  ),
  wait: Schema.optional(
    Schema.String.annotate({ description: "Until this text or window title shows, up to 10 s." }),
  ),
});
export type ComputerActionInput = typeof ComputerActionInput.Type;

/** A row by its number, or by the text on it. */
export type RowTarget = { readonly ref: number } | { readonly name: string };
export type ActionTarget = RowTarget | { readonly x: number; readonly y: number };

export type ComputerAction =
  | {
      readonly kind: "click";
      readonly target: ActionTarget;
      readonly button: "left" | "right";
      readonly count: 1 | 2;
    }
  | { readonly kind: "fill"; readonly text: string; readonly target: RowTarget }
  | { readonly kind: "type"; readonly text: string; readonly target: RowTarget | undefined }
  | {
      readonly kind: "press";
      readonly keys: ReadonlyArray<KeyPress>;
      readonly target: RowTarget | undefined;
    }
  | { readonly kind: "menu"; readonly path: ReadonlyArray<string> }
  | {
      readonly kind: "scroll";
      readonly direction: "up" | "down" | "left" | "right";
      readonly pages: number;
      readonly target: ActionTarget | undefined;
    }
  | {
      readonly kind: "drag";
      readonly from: { readonly x: number; readonly y: number };
      readonly to: { readonly x: number; readonly y: number };
    }
  | { readonly kind: "wait"; readonly text: string };

const VERBS = [
  "click",
  "double_click",
  "right_click",
  "fill",
  "type",
  "press",
  "menu",
  "scroll",
  "drag",
  "wait",
] as const;

const MAX_PAGES = 20;

/** Some keys reach the desktop, not the app the person allowed. */
const refuseKeys = ({ key, modifiers }: KeyPress, chord: string) => {
  if (key === "meta" || modifiers.includes("meta")) {
    return `"${chord}" is a Windows shortcut. Use another way, such as \`app\` to open an app.`;
  }
  return (modifiers.includes("alt") && key === "tab") ||
    (modifiers.includes("ctrl") && key === "escape")
    ? `"${chord}" leaves the app. Pass \`app\` to use another one.`
    : undefined;
};

const readRow = (value: number | string): RowTarget | undefined => {
  if (typeof value === "number") return { ref: value };
  const name = value.trim();
  return name === "" ? undefined : { name };
};
const readTarget = (value: number | string | ReadonlyArray<number>): ActionTarget | undefined => {
  if (typeof value === "number" || typeof value === "string") return readRow(value);
  const [x, y] = value;
  if (value.length === 1 && x !== undefined) return { ref: x };
  return value.length === 2 && x !== undefined && y !== undefined ? { x, y } : undefined;
};
const NO_TARGET = "needs a number, the text on it, or [x,y].";

const readAction = (input: ComputerActionInput): Result.Result<ComputerAction, string> => {
  const verbs = VERBS.filter((verb) => input[verb] !== undefined);
  if (verbs.length !== 1) {
    return Result.fail(
      verbs.length === 0
        ? `needs one of ${VERBS.join(", ")}.`
        : `has ${verbs.join(" and ")}. Give each its own action.`,
    );
  }
  const into = input.into === undefined ? undefined : readRow(input.into);
  const click = input.click ?? input.double_click ?? input.right_click;
  if (click !== undefined) {
    const target = readTarget(click);
    if (target === undefined) return Result.fail(NO_TARGET);
    return Result.succeed({
      kind: "click",
      target,
      button: input.right_click === undefined ? "left" : "right",
      count: input.double_click === undefined ? 1 : 2,
    });
  }
  if (input.fill !== undefined) {
    return into === undefined
      ? Result.fail("needs `into`: the number of the field or what it is called.")
      : Result.succeed({ kind: "fill", text: input.fill, target: into });
  }
  if (input.type !== undefined) {
    return Result.succeed({ kind: "type", text: input.type, target: into });
  }
  if (input.press !== undefined) {
    return Result.map(readPresses(input.press, refuseKeys), (keys) => ({
      kind: "press",
      keys,
      target: into,
    }));
  }
  if (input.menu !== undefined) {
    const path = input.menu
      .split(">")
      .map((part) => part.trim())
      .filter((part) => part !== "");
    return path.length === 0
      ? Result.fail("`menu` needs a path, such as 'File > Save as'.")
      : Result.succeed({ kind: "menu", path });
  }
  if (input.scroll !== undefined) {
    const target = input.at === undefined ? undefined : readTarget(input.at);
    if (input.at !== undefined && target === undefined) {
      return Result.fail(`\`at\` ${NO_TARGET}`);
    }
    return Result.succeed({
      kind: "scroll",
      direction: input.scroll,
      pages: Math.min(Math.max(Math.round(input.amount ?? 1), 1), MAX_PAGES),
      target,
    });
  }
  if (input.drag !== undefined) {
    const [x1, y1, x2, y2] = input.drag;
    return input.drag.length !== 4 ||
      x1 === undefined ||
      y1 === undefined ||
      x2 === undefined ||
      y2 === undefined
      ? Result.fail("`drag` needs [x1,y1,x2,y2].")
      : Result.succeed({ kind: "drag", from: { x: x1, y: y1 }, to: { x: x2, y: y2 } });
  }
  const wait = (input.wait ?? "").trim();
  return wait === ""
    ? Result.fail("`wait` needs the text to wait for.")
    : Result.succeed({ kind: "wait", text: wait });
};

/** The steps, or what is wrong with the first bad one. Nothing runs unless all of them read. */
export const readActions = (
  inputs: ReadonlyArray<ComputerActionInput>,
): Result.Result<ReadonlyArray<ComputerAction>, string> => {
  const actions: Array<ComputerAction> = [];
  for (const [index, input] of inputs.entries()) {
    const action = readAction(input);
    if (Result.isFailure(action)) return Result.fail(`Action ${index + 1} ${action.failure}`);
    actions.push(action.success);
  }
  return Result.succeed(actions);
};

/** Shortcuts that open a window of the same app in most programs. */
export const opensWindow = (press: KeyPress) =>
  /^f(?:\d+)$/u.test(press.key) ||
  press.modifiers.includes("alt") ||
  (press.modifiers.includes("ctrl") &&
    (press.modifiers.includes("shift") || /^[fghknopst]$/u.test(press.key)));

/** Those that show something to type into: a file dialog, a search, a line to go to. */
export const asksForText = ({ key, modifiers }: KeyPress) =>
  key === "f12" ||
  (modifiers.includes("ctrl") && !modifiers.includes("alt") && /^[fghops]$/u.test(key));

const targetOf = (action: ComputerAction) => ("target" in action ? action.target : undefined);

/** The number of the row an action is about. */
export const refOf = (action: ComputerAction): number | undefined => {
  const target = targetOf(action);
  return target !== undefined && "ref" in target ? target.ref : undefined;
};

/** What an action calls the row it is about, when it gives no number. */
export const nameOf = (action: ComputerAction): string | undefined => {
  const target = targetOf(action);
  return target !== undefined && "name" in target ? target.name : undefined;
};

/** The same action, now that the row it names is known. */
export const aimAt = (action: ComputerAction, ref: number): ComputerAction =>
  "target" in action ? { ...action, target: { ref } } : action;

/** Whether what is typed next belongs in the window this step may open. */
export const followsFocus = (action: ComputerAction | undefined) =>
  (action?.kind === "type" || action?.kind === "press") && action.target === undefined;

/** `Save as…` and `Save as...` promise a dialog. */
export const promisesDialog = (name: string) => /(?:…|\.\.\.)\s*(?:\(.*\))?$/u.test(name.trim());

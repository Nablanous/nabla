import * as Result from "effect/Result";
import * as Schema from "effect/Schema";

import { type KeyPress, readPresses } from "../keyChord.ts";

const Target = Schema.Union([Schema.Number, Schema.String, Schema.Array(Schema.Number)]);
const ItemTarget = Schema.Union([Schema.Number, Schema.String]);

/** One step as an agent writes it: exactly one verb, and what that verb takes. */
export const BrowserActionInput = Schema.Struct({
  click: Schema.optional(
    Target.annotate({ description: "Its number, the text on it, or [x,y] in the picture." }),
  ),
  double_click: Schema.optional(Target),
  right_click: Schema.optional(Target),
  hover: Schema.optional(Target),
  fill: Schema.optional(
    Schema.String.annotate({
      description:
        "Replace the text of field `into`. For a drop-down, the option to pick: do not open it first, as a name it lacks is answered with those it has. A date as 2027-01-31, a time as 14:30.",
    }),
  ),
  type: Schema.optional(
    Schema.String.annotate({ description: "Type at the caret. For a field use `fill`." }),
  ),
  into: Schema.optional(
    ItemTarget.annotate({ description: "The field: its number or what it is called." }),
  ),
  press: Schema.optional(
    Schema.String.annotate({ description: "Keys in turn, such as 'enter' or 'ctrl+a delete'." }),
  ),
  scroll: Schema.optional(
    Schema.Literals(["up", "down", "left", "right"]).annotate({
      description: "Only to load more or for a picture: the text has all of the page.",
    }),
  ),
  amount: Schema.optional(Schema.Number.annotate({ description: "Windows to scroll. Default 1." })),
  at: Schema.optional(Target.annotate({ description: "What to scroll. Default the page." })),
  drag: Schema.optional(
    Schema.Array(Target).annotate({
      description: "[what, where to], each a number, a text or [x,y].",
    }),
  ),
  upload: Schema.optional(
    Schema.Array(Schema.String).annotate({ description: "Full file paths, for field `into`." }),
  ),
  wait: Schema.optional(
    Schema.String.annotate({ description: "Until this text shows, up to 10 s." }),
  ),
  go: Schema.optional(
    Schema.Literals(["back", "forward", "reload", "close"]).annotate({
      description: "`close` closes the tab, as the last step.",
    }),
  ),
  dialog: Schema.optional(
    Schema.String.annotate({
      description: "Answer a dialog of the browser: 'accept', 'dismiss', or the text it asks for.",
    }),
  ),
});
export type BrowserActionInput = typeof BrowserActionInput.Type;

/** An item by its number, or by the text on it. */
export type ItemTarget = { readonly number: number } | { readonly text: string };
export type BrowserTarget = ItemTarget | { readonly x: number; readonly y: number };

export type BrowserAction =
  | {
      readonly kind: "click";
      readonly target: BrowserTarget;
      readonly button: "left" | "right";
      readonly count: 1 | 2;
    }
  | { readonly kind: "hover"; readonly target: BrowserTarget }
  | { readonly kind: "fill"; readonly text: string; readonly into: ItemTarget }
  | { readonly kind: "type"; readonly text: string; readonly into: ItemTarget | undefined }
  | {
      readonly kind: "press";
      readonly keys: ReadonlyArray<KeyPress>;
      readonly into: ItemTarget | undefined;
    }
  | {
      readonly kind: "scroll";
      readonly direction: "up" | "down" | "left" | "right";
      readonly pages: number;
      readonly at: BrowserTarget | undefined;
    }
  | { readonly kind: "drag"; readonly from: BrowserTarget; readonly to: BrowserTarget }
  | {
      readonly kind: "upload";
      readonly paths: ReadonlyArray<string>;
      readonly into: ItemTarget | undefined;
    }
  | { readonly kind: "wait"; readonly text: string }
  | { readonly kind: "go"; readonly where: "back" | "forward" | "reload" }
  | { readonly kind: "dialog"; readonly accept: boolean; readonly text: string | undefined }
  | { readonly kind: "close" };
/** One that works in the page, and leaves it there. */
export type PageAction = Exclude<BrowserAction, { readonly kind: "close" }>;

const VERBS = [
  "click",
  "double_click",
  "right_click",
  "hover",
  "fill",
  "type",
  "press",
  "scroll",
  "drag",
  "upload",
  "wait",
  "go",
  "dialog",
] as const;
const MAX_PAGES = 50;

const itemTarget = (value: number | string): ItemTarget | undefined =>
  typeof value === "number"
    ? { number: value }
    : value.trim() === ""
      ? undefined
      : { text: value.trim() };

const anyTarget = (value: number | string | ReadonlyArray<number>): BrowserTarget | undefined => {
  if (typeof value === "number" || typeof value === "string") return itemTarget(value);
  const [x, y] = value;
  if (value.length === 1 && x !== undefined) return { number: x };
  return value.length === 2 && x !== undefined && y !== undefined ? { x, y } : undefined;
};

const NO_TARGET = "needs a number, the text on it, or [x,y].";
const NO_FIELD = "needs `into`: the number of the field or what it is called.";

const readAction = (input: BrowserActionInput): Result.Result<BrowserAction, string> => {
  const verbs = VERBS.filter((verb) => input[verb] !== undefined);
  if (verbs.length !== 1) {
    return Result.fail(
      verbs.length === 0
        ? `needs one of ${VERBS.join(", ")}.`
        : `has ${verbs.join(" and ")}. Give each its own action.`,
    );
  }
  const into = input.into === undefined ? undefined : itemTarget(input.into);
  const click = input.click ?? input.double_click ?? input.right_click;
  if (click !== undefined) {
    const target = anyTarget(click);
    return target === undefined
      ? Result.fail(NO_TARGET)
      : Result.succeed({
          kind: "click",
          target,
          button: input.right_click === undefined ? "left" : "right",
          count: input.double_click === undefined ? 1 : 2,
        });
  }
  if (input.hover !== undefined) {
    const target = anyTarget(input.hover);
    return target === undefined
      ? Result.fail(NO_TARGET)
      : Result.succeed({ kind: "hover", target });
  }
  if (input.fill !== undefined) {
    return into === undefined
      ? Result.fail(NO_FIELD)
      : Result.succeed({ kind: "fill", text: input.fill, into });
  }
  if (input.type !== undefined) return Result.succeed({ kind: "type", text: input.type, into });
  if (input.press !== undefined) {
    return Result.map(readPresses(input.press), (keys) => ({ kind: "press", keys, into }));
  }
  if (input.scroll !== undefined) {
    const at = input.at === undefined ? undefined : anyTarget(input.at);
    return input.at !== undefined && at === undefined
      ? Result.fail(`\`at\` ${NO_TARGET}`)
      : Result.succeed({
          kind: "scroll",
          direction: input.scroll,
          pages: Math.min(Math.max(input.amount ?? 1, 0.1), MAX_PAGES),
          at,
        });
  }
  if (input.drag !== undefined) {
    const [from, to] = input.drag.map(anyTarget);
    return input.drag.length !== 2 || from === undefined || to === undefined
      ? Result.fail("needs [what, where to], each a number, a text or [x,y].")
      : Result.succeed({ kind: "drag", from, to });
  }
  if (input.upload !== undefined) {
    return input.upload.length === 0
      ? Result.fail("`upload` needs the full path of a file.")
      : Result.succeed({ kind: "upload", paths: input.upload, into });
  }
  if (input.go === "close") return Result.succeed({ kind: "close" });
  if (input.go !== undefined) return Result.succeed({ kind: "go", where: input.go });
  if (input.dialog !== undefined) {
    const dismissed = /^(?:dismiss|cancel)$/iu.test(input.dialog.trim());
    const plain = dismissed || /^(?:accept|ok)$/iu.test(input.dialog.trim());
    return Result.succeed({
      kind: "dialog",
      accept: !dismissed,
      text: plain ? undefined : input.dialog,
    });
  }
  const wait = (input.wait ?? "").trim();
  return wait === ""
    ? Result.fail("`wait` needs the text to wait for.")
    : Result.succeed({ kind: "wait", text: wait });
};

/** The steps, or what is wrong with the first bad one. Nothing runs unless all of them read. */
export const readBrowserActions = (
  inputs: ReadonlyArray<BrowserActionInput>,
): Result.Result<ReadonlyArray<BrowserAction>, string> => {
  const actions: Array<BrowserAction> = [];
  for (const [index, input] of inputs.entries()) {
    const action = readAction(input);
    if (Result.isFailure(action)) return Result.fail(`Action ${index + 1} ${action.failure}`);
    if (action.success.kind === "close" && index < inputs.length - 1) {
      return Result.fail(`Action ${index + 1} closes the tab, so it has to be the last.`);
    }
    actions.push(action.success);
  }
  return Result.succeed(actions);
};

const KEY_NAMES: Readonly<Record<string, string>> = {
  return: "Enter",
  tab: "Tab",
  escape: "Escape",
  space: "Space",
  backspace: "Backspace",
  delete: "Delete",
  insert: "Insert",
  home: "Home",
  end: "End",
  pageup: "PageUp",
  pagedown: "PageDown",
  up: "ArrowUp",
  down: "ArrowDown",
  left: "ArrowLeft",
  right: "ArrowRight",
  meta: "Meta",
};
const MODIFIER_NAMES: Readonly<Record<string, string>> = {
  ctrl: "Control",
  shift: "Shift",
  alt: "Alt",
  meta: "Meta",
};

/** The same press as the browser names it. */
export const browserKeys = ({ key, modifiers }: KeyPress) => ({
  key: KEY_NAMES[key] ?? (/^f\d+$/u.test(key) ? key.toUpperCase() : key),
  modifiers: modifiers.map((name) => MODIFIER_NAMES[name]!),
});

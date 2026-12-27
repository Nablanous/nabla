import * as Result from "effect/Result";

/** Keys pressed at once: `ctrl+shift+s` is `s` with `ctrl` and `shift` held. */
export interface KeyPress {
  readonly key: string;
  readonly modifiers: ReadonlyArray<string>;
}

const MAX_KEYS = 50;

const KEY_NAMES: Readonly<Record<string, string>> = {
  enter: "return",
  return: "return",
  tab: "tab",
  esc: "escape",
  escape: "escape",
  space: "space",
  spacebar: "space",
  backspace: "backspace",
  del: "delete",
  delete: "delete",
  ins: "insert",
  insert: "insert",
  home: "home",
  end: "end",
  pageup: "pageup",
  pgup: "pageup",
  pagedown: "pagedown",
  pgdn: "pagedown",
  up: "up",
  down: "down",
  left: "left",
  right: "right",
  arrowup: "up",
  arrowdown: "down",
  arrowleft: "left",
  arrowright: "right",
  plus: "+",
};
const META = ["win", "windows", "meta", "cmd", "command", "super"];
const MODIFIERS: Readonly<Record<string, string>> = {
  ctrl: "ctrl",
  control: "ctrl",
  shift: "shift",
  alt: "alt",
  option: "alt",
  ...Object.fromEntries(META.map((name) => [name, "meta"])),
};

const readChord = (chord: string): KeyPress | undefined => {
  // A trailing plus is the key itself: `+`, `ctrl++`.
  const plus = chord === "+" || chord.endsWith("++");
  const names = (plus ? chord.slice(0, -1) : chord)
    .split("+")
    .filter((name) => name !== "")
    .map((name) => name.toLowerCase());
  if (plus) names.push("plus");
  const last = names.at(-1) ?? "";
  const key =
    KEY_NAMES[last] ??
    (META.includes(last) ? "meta" : undefined) ??
    (/^(?:f(?:[1-9]|1[0-2])|\S)$/u.test(last) ? last : undefined);
  const modifiers = names.slice(0, -1).flatMap((name) => MODIFIERS[name] ?? []);
  return key === undefined || modifiers.length !== names.length - 1
    ? undefined
    : { key, modifiers };
};

/** `down down enter`, one press after another, or what is wrong with it. */
export const readPresses = (
  text: string,
  refuse: (press: KeyPress, chord: string) => string | undefined = () => undefined,
): Result.Result<ReadonlyArray<KeyPress>, string> => {
  const chords = text.split(/\s+/u).filter((part) => part !== "");
  if (chords.length === 0) return Result.fail("`press` needs a key.");
  if (chords.length > MAX_KEYS) {
    return Result.fail(`has ${chords.length} keys. Press at most ${MAX_KEYS} at a time.`);
  }
  const presses: Array<KeyPress> = [];
  for (const chord of chords) {
    const press = readChord(chord);
    if (press === undefined) {
      return Result.fail(
        `"${chord}" is not a key. Write keys like "enter", "ctrl+s" or "f5", with a space between presses.`,
      );
    }
    const refusal = refuse(press, chord);
    if (refusal !== undefined) return Result.fail(refusal);
    presses.push(press);
  }
  return Result.succeed(presses);
};

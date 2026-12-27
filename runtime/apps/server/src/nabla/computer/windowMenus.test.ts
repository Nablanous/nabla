import { assert, it } from "@effect/vitest";
import * as Effect from "effect/Effect";

import { finish } from "../finish.testkit.ts";
import {
  brief,
  button,
  type FakeControl,
  type FakeMenu,
  makeFakeComputer,
  windowState,
} from "./ComputerUse.testkit.ts";
import { makeWindowMenus } from "./windowMenus.ts";
import { windowRows } from "./windowRows.ts";
import type { Step, WindowKind } from "./windowSteps.ts";
import { type NumberedRow, numberRows } from "./windowUpdate.ts";

/** The menu bar that Windows draws for an app, and the commands that were run. */
const inBar = (menus: ReadonlyArray<FakeMenu> | undefined) => {
  const computer = makeFakeComputer();
  const { id, pid } = computer.open("notes.exe", "Notes", [], menus === undefined ? {} : { menus });
  const own = makeWindowMenus({
    hand: computer.hand,
    input: { runOne: () => Effect.die("A bar needs no presses.") },
    look: () => Effect.succeed(true),
  });
  return (...path: ReadonlyArray<string>) =>
    own
      .inBar(
        { id, pid, kind: "other", rows: [] },
        path.map((name) => ({ name })),
      )
      .pipe(Effect.map((ran) => (ran === undefined ? "no bar" : (ran.problem ?? "ran"))));
};

it.effect("runs a command of a menu bar that Windows draws, which it need not open", () =>
  Effect.gen(function* () {
    const ran: Array<string> = [];
    const command = (name: string, enabled = true): FakeMenu => ({
      name,
      enabled,
      onPress: () => ran.push(name),
    });
    const recent = { name: "Recent", items: [command("a.txt"), command("b.txt")] };
    const file = [command("New"), command("Save as..."), command(""), recent];
    const run = inBar([
      { name: "File", items: file },
      { name: "Edit", items: [command("Undo", false)] },
    ]);
    assert.strictEqual(yield* run("file", "save as"), "ran");
    assert.strictEqual(yield* run("File", "Recent", "b.txt"), "ran");
    assert.deepStrictEqual(ran, ["Save as...", "b.txt"]);
    // A line between two commands has no name.
    assert.strictEqual(
      yield* run("File", "Print"),
      'found no "Print" in the menu. It has "New", "Save as...", "Recent".',
    );
    assert.strictEqual(yield* run("Edit", "Undo"), "is on something disabled.");
    assert.strictEqual(
      yield* run("File", "Recent"),
      'is on a menu. It has "a.txt", "b.txt". Name one of them too, such as { "menu": "File > Recent > a.txt" }.',
    );
    assert.deepStrictEqual(ran, ["Save as...", "b.txt"]);
    assert.strictEqual(yield* inBar(undefined)("File", "New"), "no bar");
  }),
);

/** A window that draws its own menus, and shows what is in one a moment after a press on it. */
const inWindow = (kind: WindowKind, delay = 1) => {
  const ran: Array<string> = [];
  const steps: Array<string> = [];
  let refs = 0;
  let looks = 0;
  /** The menus that are open, and those that a press has asked for. */
  let open: ReadonlyArray<string> = [];
  let asked: { readonly path: ReadonlyArray<string>; readonly from: number } | undefined;
  const item = (
    path: ReadonlyArray<string>,
    y: number,
    children?: ReadonlyArray<FakeControl>,
    more: Partial<FakeControl> = {},
  ): FakeControl => ({
    role: "MenuItem",
    name: path.at(-1)!,
    actions: children === undefined ? ["invoke"] : ["invoke", "expand"],
    frame: { x: 50 * path.length, y, w: 40, h: 20 },
    ...(children !== undefined && open.join().startsWith(path.join()) ? { children } : {}),
    ...more,
  });
  const read = (before: ReadonlyArray<NumberedRow>) => {
    const recent = item(["File", "Recent"], 40, [item(["File", "Recent", "a.txt"], 40)]);
    const file = [
      item(["File", "New"], 20),
      recent,
      item(["File", "Print"], 60, undefined, { enabled: false }),
    ];
    const controls = [
      item(["File"], 0, file),
      item(["Help"], 0, [item(["Help", "About"], 20)], { frame: { x: 200, y: 0, w: 40, h: 20 } }),
      item(["Empty"], 0, [], { frame: { x: 300, y: 0, w: 40, h: 20 } }),
      { ...button("Send"), frame: { x: 0, y: 300, w: 40, h: 20 } },
    ];
    return numberRows(before, windowRows(windowState("Shop", controls)), () => ++refs);
  };
  const view = { id: 1, pid: 1, kind, rows: read([]) };
  const pressAt = (name: string) => {
    const [top] = open;
    if (["New", "a.txt", "About"].includes(name)) {
      ran.push(name);
      open = [];
    } else asked = { path: name === "Recent" ? [top!, name] : [name], from: looks };
  };
  const menus = makeWindowMenus({
    hand: makeFakeComputer().hand,
    look: (own: typeof view) =>
      Effect.sync(() => {
        looks += 1;
        if (asked !== undefined && looks - asked.from >= delay) {
          open = asked.path;
          asked = undefined;
        }
        own.rows = read(own.rows);
        return true;
      }),
    input: {
      runOne: (own, given: ReadonlyArray<Step>) =>
        Effect.sync(() => {
          for (const step of given) {
            steps.push(brief(step));
            if (steps.at(-1)!.startsWith("~closeMenus")) open = [];
            const at = view.rows.find(
              ({ frame, token }) =>
                steps.at(-1) === `click ${token}` ||
                steps.at(-1)!.startsWith(`~click ${(frame?.x ?? 0) + 20},${(frame?.y ?? 0) + 10} `),
            );
            if (at !== undefined) pressAt(at.name);
          }
          assert.strictEqual(own.id, 1);
          return undefined;
        }),
    },
  });
  const walk = (...path: ReadonlyArray<string>) =>
    finish(
      menus.inWindow(
        view,
        path.map((name) => ({ name })),
      ),
    ).pipe(Effect.map((problem) => problem ?? "ran"));
  return { view, ran, steps, walk };
};

it.effect("opens one menu after the other in an app that draws them itself", () =>
  Effect.gen(function* () {
    const forms = inWindow("forms", 3);
    assert.strictEqual(yield* forms.walk("file", "recent", "a.txt"), "ran");
    assert.deepStrictEqual(forms.ran, ["a.txt"]);
    assert.deepStrictEqual(forms.steps, [
      "~click 70,10 opens",
      "~click 120,50 opens popup",
      "~click 170,50 opens popup",
    ]);
    // Its menus slide open in WPF, so there an item is pressed by what it is.
    const wpf = inWindow("wpf");
    assert.strictEqual(yield* wpf.walk("File", "New"), "ran");
    assert.strictEqual(wpf.steps[0], "~click 70,10 opens");
    assert.match(wpf.steps[1]!, /^click s1:\d$/u);
    assert.deepStrictEqual(wpf.ran, ["New"]);
  }),
);

it.effect("uses the menu that is open already, and closes another one first", () =>
  Effect.gen(function* () {
    const { ran, steps, walk } = inWindow("forms");
    assert.strictEqual(yield* walk("File"), "ran");
    assert.deepStrictEqual(steps, ["~click 70,10 opens"]);
    assert.strictEqual(yield* walk("File"), "ran");
    assert.strictEqual(yield* walk("File", "Recent"), "ran");
    assert.strictEqual(yield* walk("Help", "About"), "ran");
    assert.deepStrictEqual(ran, ["About"]);
    assert.include(steps, "~closeMenus 120,30 levels 2");
  }),
);

it.effect("says what is wrong on the way, and leaves no menu open", () =>
  Effect.gen(function* () {
    const { ran, steps, walk } = inWindow("forms");
    assert.strictEqual(
      yield* walk("File", "Close"),
      'found no "Close" in the menu. It has "New", "Recent", "Print".',
    );
    assert.strictEqual(steps.at(-1), "~closeMenus 120,30 levels 2");
    assert.strictEqual(yield* walk("File", "Print"), "is on something disabled.");
    assert.strictEqual(steps.at(-1), "~closeMenus 120,30 levels 2");
    assert.strictEqual(
      yield* walk("File", "New", "Blank"),
      'is not possible, as "New" opens no menu.',
    );
    assert.strictEqual(yield* walk("Empty", "All"), 'opened "Empty", which showed nothing.');
    assert.deepStrictEqual(ran, []);
  }),
);

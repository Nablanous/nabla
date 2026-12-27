import { assert, describe, it } from "@effect/vitest";
import * as Result from "effect/Result";

import {
  aimAt,
  type ComputerActionInput,
  nameOf,
  opensWindow,
  promisesDialog,
  readActions,
  refOf,
} from "./computerActions.ts";

const read = (...inputs: ReadonlyArray<ComputerActionInput>) => {
  const actions = readActions(inputs);
  return Result.isSuccess(actions) ? actions.success : actions.failure;
};

describe("readActions", () => {
  it("reads every verb", () => {
    assert.deepStrictEqual(
      read(
        { click: 4 },
        { double_click: [10, 20] },
        { right_click: 5 },
        { click: " Save " },
        { click: [8] },
        { fill: "Kim", into: 7 },
        { fill: "Kim", into: "Name" },
        { type: " Lee" },
        { press: "ctrl+shift+s down Enter ctrl++" },
        { menu: "File > Save as" },
        { scroll: "down" },
        { scroll: "up", amount: 3, at: [5, 6] },
        { drag: [1, 2, 3, 4] },
        { wait: " Saved " },
      ),
      [
        { kind: "click", target: { ref: 4 }, button: "left", count: 1 },
        { kind: "click", target: { x: 10, y: 20 }, button: "left", count: 2 },
        { kind: "click", target: { ref: 5 }, button: "right", count: 1 },
        { kind: "click", target: { name: "Save" }, button: "left", count: 1 },
        { kind: "click", target: { ref: 8 }, button: "left", count: 1 },
        { kind: "fill", text: "Kim", target: { ref: 7 } },
        { kind: "fill", text: "Kim", target: { name: "Name" } },
        { kind: "type", text: " Lee", target: undefined },
        {
          kind: "press",
          keys: [
            { key: "s", modifiers: ["ctrl", "shift"] },
            { key: "down", modifiers: [] },
            { key: "return", modifiers: [] },
            { key: "+", modifiers: ["ctrl"] },
          ],
          target: undefined,
        },
        { kind: "menu", path: ["File", "Save as"] },
        { kind: "scroll", direction: "down", pages: 1, target: undefined },
        { kind: "scroll", direction: "up", pages: 3, target: { x: 5, y: 6 } },
        { kind: "drag", from: { x: 1, y: 2 }, to: { x: 3, y: 4 } },
        { kind: "wait", text: "Saved" },
      ],
    );
  });

  it("says which action is wrong and how, and runs none of them", () => {
    const cases: ReadonlyArray<readonly [ComputerActionInput, string]> = [
      [{}, "Action 2 needs one of click, double_click"],
      [{ click: 1, type: "a" }, "Action 2 has click and type. Give each its own action."],
      [{ click: [1, 2, 3] }, "Action 2 needs a number, the text on it, or [x,y]."],
      [{ click: " " }, "Action 2 needs a number, the text on it, or [x,y]."],
      [{ fill: "Kim" }, "Action 2 needs `into`: the number of the field or what it is called."],
      [{ press: "  " }, "Action 2 `press` needs a key."],
      [{ press: "ctrl+nonsense" }, 'Action 2 "ctrl+nonsense" is not a key.'],
      [{ press: Array(51).fill("down").join(" ") }, "Action 2 has 51 keys."],
      [{ menu: " > " }, "Action 2 `menu` needs a path"],
      [{ scroll: "down", at: [1, 2, 3] }, "Action 2 `at` needs a number, the text on it"],
      [{ drag: [1, 2] }, "Action 2 `drag` needs [x1,y1,x2,y2]."],
      [{ wait: "" }, "Action 2 `wait` needs the text to wait for."],
    ];
    for (const [input, message] of cases) {
      const actions = read({ click: 1 }, input);
      assert.isTrue(typeof actions === "string" && actions.startsWith(message), String(actions));
    }
  });

  it("refuses the keys that leave the app for Windows itself", () => {
    for (const keys of ["win", "win+r", "cmd+space", "ctrl+Super+d"]) {
      assert.include(read({ press: keys }), "is a Windows shortcut");
    }
    for (const keys of ["alt+tab", "alt+shift+tab", "ctrl+esc", "ctrl+shift+escape"]) {
      assert.include(read({ press: keys }), "leaves the app");
    }
    assert.isArray(read({ press: "ctrl+tab alt+f4 shift+tab" }));
  });

  it("keeps a scroll between one page and twenty", () => {
    const pages = (amount: number) => {
      const [action] = read({ scroll: "down", amount });
      return typeof action === "object" && action.kind === "scroll" ? action.pages : undefined;
    };
    assert.deepStrictEqual([0, -3, 1.6, 900].map(pages), [1, 1, 2, 20]);
  });
});

it("tells the row an action is about, by its number or its name", () => {
  const named = read({ click: "Save" }, { fill: "a", into: "Name" }, { click: 4 });
  assert.isArray(named);
  if (typeof named === "string") return;
  assert.deepStrictEqual(named.map(nameOf), ["Save", "Name", undefined]);
  assert.deepStrictEqual(
    named.map((action) => refOf(aimAt(action, 9))),
    [9, 9, 9],
  );

  const actions = read(
    { click: 4 },
    { click: [1, 2] },
    { fill: "a", into: 5 },
    { type: "a" },
    { press: "tab", into: 6 },
    { scroll: "down", at: 7 },
    { scroll: "down" },
    { menu: "File" },
  );
  assert.isArray(actions);
  assert.deepStrictEqual(typeof actions === "string" ? [] : actions.map(refOf), [
    4,
    undefined,
    5,
    undefined,
    6,
    7,
    undefined,
    undefined,
  ]);
});

it("knows the shortcuts and names that open a window", () => {
  const opens = (press: string) => {
    const [action] = read({ press });
    return typeof action === "object" && action.kind === "press" && action.keys.some(opensWindow);
  };
  assert.deepStrictEqual(["ctrl+o", "ctrl+shift+s", "alt+f", "f12"].filter(opens).length, 4);
  assert.deepStrictEqual(["ctrl+c", "ctrl+v", "ctrl+a", "tab", "o"].filter(opens), []);
  assert.deepStrictEqual(
    ["Save as…", "Open...", "열기(O)...", "찾기...(F)", "Save", "Wait... done"].filter(
      promisesDialog,
    ),
    ["Save as…", "Open...", "열기(O)...", "찾기...(F)"],
  );
});

import { assert, it } from "@effect/vitest";
import * as Result from "effect/Result";

import { type BrowserActionInput, browserKeys, readBrowserActions } from "./browserActions.ts";

const read = (...inputs: ReadonlyArray<BrowserActionInput>) => {
  const actions = readBrowserActions(inputs);
  return Result.isSuccess(actions) ? actions.success : actions.failure;
};

it("reads every verb", () => {
  assert.deepStrictEqual(
    read(
      { click: 4 },
      { double_click: " Save " },
      { right_click: [10, 20] },
      { hover: [7] },
      { fill: "Kim", into: "Name" },
      { type: " Lee" },
      { press: "ctrl+Enter", into: 3 },
      { scroll: "down" },
      { scroll: "up", amount: 900, at: "List" },
      { drag: [4, [5, 6]] },
      { upload: ["C:/a.png"], into: 2 },
      { wait: " Saved " },
      { go: "back" },
      { dialog: "OK" },
      { dialog: "cancel" },
      { dialog: "Kim" },
      { go: "close" },
    ),
    [
      { kind: "click", target: { number: 4 }, button: "left", count: 1 },
      { kind: "click", target: { text: "Save" }, button: "left", count: 2 },
      { kind: "click", target: { x: 10, y: 20 }, button: "right", count: 1 },
      { kind: "hover", target: { number: 7 } },
      { kind: "fill", text: "Kim", into: { text: "Name" } },
      { kind: "type", text: " Lee", into: undefined },
      { kind: "press", keys: [{ key: "return", modifiers: ["ctrl"] }], into: { number: 3 } },
      { kind: "scroll", direction: "down", pages: 1, at: undefined },
      { kind: "scroll", direction: "up", pages: 50, at: { text: "List" } },
      { kind: "drag", from: { number: 4 }, to: { x: 5, y: 6 } },
      { kind: "upload", paths: ["C:/a.png"], into: { number: 2 } },
      { kind: "wait", text: "Saved" },
      { kind: "go", where: "back" },
      { kind: "dialog", accept: true, text: undefined },
      { kind: "dialog", accept: false, text: undefined },
      { kind: "dialog", accept: true, text: "Kim" },
      { kind: "close" },
    ],
  );
});

it("says which action is wrong and how, and runs none of them", () => {
  const cases: ReadonlyArray<readonly [BrowserActionInput, string]> = [
    [{}, "Action 2 needs one of click, double_click"],
    [{ into: "Name" }, "Action 2 needs one of click, double_click"],
    [{ click: 1, type: "a" }, "Action 2 has click and type. Give each its own action."],
    [{ click: [1, 2, 3] }, "Action 2 needs a number, the text on it, or [x,y]."],
    [{ click: " " }, "Action 2 needs a number, the text on it, or [x,y]."],
    [{ fill: "Kim" }, "Action 2 needs `into`"],
    [{ press: "ctrl+nonsense" }, 'Action 2 "ctrl+nonsense" is not a key.'],
    [{ scroll: "down", at: [] }, "Action 2 `at` needs a number"],
    [{ drag: [1] }, "Action 2 needs [what, where to]"],
    [{ upload: [] }, "Action 2 `upload` needs the full path of a file."],
    [{ wait: "" }, "Action 2 `wait` needs the text to wait for."],
  ];
  for (const [input, message] of cases) {
    const actions = read({ click: 1 }, input);
    assert.isTrue(typeof actions === "string" && actions.startsWith(message), String(actions));
  }
  assert.strictEqual(
    read({ go: "close" }, { click: 1 }),
    "Action 1 closes the tab, so it has to be the last.",
  );
});

it("names keys as the browser does", () => {
  const keys = (press: string) => {
    const [action] = read({ press });
    return typeof action === "object" && action.kind === "press"
      ? action.keys.map(browserKeys)
      : [];
  };
  assert.deepStrictEqual(keys("ctrl+shift+a esc f5 pgdn arrowup cmd+k +"), [
    { key: "a", modifiers: ["Control", "Shift"] },
    { key: "Escape", modifiers: [] },
    { key: "F5", modifiers: [] },
    { key: "PageDown", modifiers: [] },
    { key: "ArrowUp", modifiers: [] },
    { key: "k", modifiers: ["Meta"] },
    { key: "+", modifiers: [] },
  ]);
});

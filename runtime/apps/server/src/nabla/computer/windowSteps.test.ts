import { assert, describe, it } from "@effect/vitest";
import * as Result from "effect/Result";

import { type ComputerActionInput, readActions, refOf } from "./computerActions.ts";
import { brief, button, edit, type FakeControl, text, windowState } from "./ComputerUse.testkit.ts";
import { windowRows, windowScrollers } from "./windowRows.ts";
import {
  bringsPlaceToType,
  choseMarked,
  closeOpen,
  isByHand,
  isForBelow,
  mayLeaveOpen,
  needsLook,
  opening,
  type PlannedWindow,
  planBatch,
  refillOf,
  scrollTowards,
  type Since,
  type Step,
  type WindowKind,
} from "./windowSteps.ts";
import { numberRows } from "./windowUpdate.ts";

const planned = (
  controls: ReadonlyArray<FakeControl>,
  more: Partial<PlannedWindow> = {},
): PlannedWindow => {
  const state = windowState("App", controls, {
    bounds: { x: 100, y: 50, width: 800, height: 600 },
  });
  let refs = 0;
  return {
    kind: "other",
    bounds: { x: 100, y: 50, width: 800, height: 600 },
    rows: numberRows([], windowRows(state), () => ++refs),
    scrollers: windowScrollers(state),
    frame: undefined,
    shown: undefined,
    since: "nothing",
    ...more,
  };
};
const actionOf = (input: ComputerActionInput) => Result.getOrThrow(readActions([input]))[0]!;
const plan = (
  window: PlannedWindow,
  inputs: ReadonlyArray<ComputerActionInput>,
  options: { readonly byKeyboard?: ReadonlyArray<number>; readonly oneByOne?: boolean } = {},
) => {
  const actions = Result.getOrThrow(readActions(inputs));
  return planBatch(window, actions, 0, {
    byKeyboard: new Set(options.byKeyboard),
    oneByOne: options.oneByOne ?? false,
  });
};
/** The steps of a plan in short. */
const says = (...args: Parameters<typeof plan>) => plan(...args).steps.map(brief);

const FORM = [button("Seven"), edit("Name"), edit("Pin", "", { password: true }), button("Open…")];

describe("planBatch", () => {
  it("puts steps that name what is there into one request too", () => {
    const batch = plan(planned(FORM), [
      { click: "seven" },
      { fill: "Kim", into: "Name" },
      { press: "tab", into: "name" },
      { click: "Seven" },
    ]);
    // What a press brings up may have the name that comes next.
    assert.deepStrictEqual(batch.steps, [{ click: { element_token: "s1:0" } }]);
    const rest = plan(planned(FORM, { kind: "web" }), [
      { fill: "Kim", into: "Name" },
      { type: " Lee", into: 2 },
      { click: "Seven" },
      { click: "Eight" },
    ]);
    assert.deepStrictEqual(rest.steps, [
      { set_value: { element_token: "s1:1", value: "Kim" } },
      { type_text: { text: " Lee", literal: true, element_token: "s1:1" } },
      { click: { element_token: "s1:0" } },
    ]);
    assert.deepStrictEqual(rest.actions.map(refOf), [2, 2, 1]);
    assert.isUndefined(rest.problem);
  });

  it("takes text for a field that holds a line already as what it should read", () => {
    const notes = edit("Notes", "Call Lee", { frame: { x: 110, y: 200, w: 300, h: 120 } });
    const window = planned([
      edit("Count", "1"),
      edit("Memo", "one\ntwo"),
      notes,
      { role: "Document", name: "Letter", value: "Dear", actions: ["set_value"] },
      { role: "ComboBox", name: "Item", actions: ["set_value"] },
    ]);
    const typed = (ref: number) =>
      plan(window, [{ type: "4", into: ref }]).steps.flatMap((step) =>
        isByHand(step) ? [] : Object.keys(step),
      );
    assert.deepStrictEqual([1, 2, 3, 4].flatMap(typed), [
      "set_value",
      "type_text",
      "type_text",
      "type_text",
    ]);
    assert.deepStrictEqual(says(window, [{ type: "Bun", into: "Item" }]), [
      "~enter 160,150 else nothing",
      "set_value s1:4 Bun",
    ]);
  });

  it("plans known steps one after the other, each owned by its action", () => {
    const actions = [
      { fill: "Kim", into: 2 },
      { type: "!", into: 2 },
      { press: "tab ctrl+s", into: 2 },
      { click: 1 },
    ];
    const page = plan(planned(FORM, { kind: "web" }), actions);
    assert.deepStrictEqual(page.steps, [
      { set_value: { element_token: "s1:1", value: "Kim" } },
      { type_text: { text: "!", literal: true, element_token: "s1:1" } },
      { press_key: { key: "tab", element_token: "s1:1" } },
      { hotkey: { keys: ["ctrl", "s"], element_token: "s1:1" } },
    ]);
    assert.deepStrictEqual(page.owners, [0, 1, 2, 2]);
    // The keys may have moved the page, where a press goes to a place.
    assert.strictEqual(page.end, 3);
    assert.isUndefined(page.problem);

    const native = plan(planned(FORM), actions);
    assert.deepStrictEqual(native.steps.map(brief), [
      "~enter 160,90 else nothing",
      "set_value s1:1 Kim",
      "~enter 160,90 atEnd else nothing",
      "type_text ! literal s1:1",
      "~toEnd",
      "~keys tab ctrl+s into 160,90 natively else press_key tab s1:1; hotkey ctrl,s s1:1",
      "click s1:0",
    ]);
    assert.deepStrictEqual(native.owners, [0, 0, 1, 1, 1, 2, 3]);
    assert.strictEqual(native.end, 4);
  });

  it("puts the caret behind a text it filled in, unless the next step goes elsewhere", () => {
    const window = planned([edit("Name"), edit("City"), button("Save")], { kind: "forms" });
    const fills = [
      { fill: "Kim", into: 1 },
      { fill: "Seoul", into: 2 },
    ];
    const [first, second] = ["~enter 160,70 else nothing", "~enter 160,90 else nothing"];
    const filled = [first, "set_value s1:0 Kim", second, "set_value s1:1 Seoul"];
    assert.deepStrictEqual(says(window, fills), [...filled, "~toEnd"]);
    assert.deepStrictEqual(says(window, [...fills, { click: 3 }]), [...filled, "~click 160,110"]);
    assert.deepStrictEqual(says(window, [...fills, { type: "!" }]), [
      ...filled,
      "~toEnd",
      "~type ! else type_text ! literal",
    ]);
  });

  it("stops after a step that opens a dialog, or before keys that a new window would get", () => {
    const window = planned(FORM);
    assert.strictEqual(plan(window, [{ click: 4 }, { click: 1 }]).end, 1);
    assert.strictEqual(plan(window, [{ click: 1 }, { type: "a" }]).end, 1);
    assert.strictEqual(plan(window, [{ press: "ctrl+o" }, { type: "a" }]).end, 1);
    // What was clicked is a field, or the next step names its own.
    assert.strictEqual(plan(window, [{ click: 2 }, { type: "a" }]).end, 2);
    const page = planned(FORM, { kind: "web" });
    assert.strictEqual(plan(page, [{ click: 1 }, { type: "a", into: 2 }]).end, 2);
  });

  it("goes one by one where any step may turn the page", () => {
    const batch = plan(planned(FORM), [{ click: 1 }, { click: 1 }], { oneByOne: true });
    assert.strictEqual(batch.end, 1);
  });

  it("types into the field that was clicked, without waiting for the caret", () => {
    assert.deepStrictEqual(plan(planned(FORM), [{ click: 2 }, { type: "Kim" }]).steps[1], {
      type_text: { text: "Kim", literal: true, element_token: "s1:1" },
    });
  });

  it("clicks, selects and types where a field does not take its text", () => {
    const typed = (kind: WindowKind, text: string) =>
      says(planned(FORM, { kind }), [{ fill: text, into: 2 }], { byKeyboard: [0] });
    assert.deepStrictEqual(typed("web", "Kim"), [
      "click s1:1",
      "hotkey ctrl,a",
      "type_text Kim literal",
    ]);
    assert.strictEqual(typed("web", "").at(-1), "press_key delete");
    assert.deepStrictEqual(typed("other", "Kim"), [
      "~keys ctrl+a into 160,90 natively else click s1:1; hotkey ctrl,a",
      "~type Kim natively else type_text Kim literal",
    ]);
    assert.deepStrictEqual(typed("forms", ""), [
      "~keys ctrl+a delete into 160,90 else ~enter 160,90 else ~click 160,90; ~keys ctrl+a delete",
    ]);
  });

  it("types a long text in pieces, between which it can be stopped", () => {
    const window = planned(FORM, { kind: "forms" });
    const pieces = plan(window, [{ type: "a".repeat(1_200) }]).steps.map((step) =>
      isByHand(step) && step.hand === "type" ? step.args.text.length : 0,
    );
    assert.deepStrictEqual(pieces, [500, 500, 200]);
  });

  it("picks an option by its name, and closes a list that is open", () => {
    const options = (names: ReadonlyArray<string>): ReadonlyArray<FakeControl> =>
      names.map((name) => ({ role: "ListItem", name, actions: ["select"] }));
    const combo = (children: ReadonlyArray<FakeControl>): FakeControl => ({
      role: "ComboBox",
      name: "Colour",
      actions: ["expand", "set_value"],
      children,
    });
    const pick = (value: string) => `set_value s1:0 ${value}`;
    const enter = "~enter 160,70 else nothing";
    const closed = planned([combo([button("Open")])], { kind: "forms" });
    assert.deepStrictEqual(says(closed, [{ fill: "Red", into: 1 }]), [enter, pick("Red")]);
    // In a box that also takes text, a press anywhere else opens nothing.
    const toggle = "~drop 160,70 else click s1:1";
    assert.deepStrictEqual(says(closed, [{ click: 1 }]), [enter, toggle]);
    const native = planned([combo([button("Open")])], { kind: "other" });
    assert.deepStrictEqual(says(native, [{ click: 1 }]), [toggle]);

    const open = planned([combo([button("Close"), ...options(["Red", "Blue"])])], {
      kind: "forms",
    });
    const close = "~drop 160,70 close else click s1:1";
    assert.deepStrictEqual(says(open, [{ fill: "Blue", into: 1 }]), [enter, pick("Blue"), close]);
    const chosen = [`~choose 160,70 option 1 else ${pick("Blue")}; ${close}`];
    assert.deepStrictEqual(says(open, [{ click: 3 }]), chosen);
    assert.deepStrictEqual(says(open, [{ double_click: 3 }]), chosen);
    const list = { role: "List", name: "Options", actions: ["scroll"], children: options(["Red"]) };
    const nested = planned([combo([button("Close"), list])], { kind: "forms" });
    assert.deepStrictEqual(says(nested, [{ click: 3 }]), [
      `~choose 160,70 option 0 else ${pick("Red")}; ${close}`,
    ]);
    const typed = {
      ...combo([button("Close"), ...options(["Red"])]),
      actions: ["set_value", "text"],
    };
    const page = planned([typed], { kind: "web" });
    assert.deepStrictEqual(says(page, [{ click: 2 }]), [pick("Red"), "click s1:1"]);

    // The name does not say which of these two is meant, and their list lies over the window.
    for (const kind of ["forms", "other"] as const) {
      const twins = planned([combo([button("Close"), ...options(["Red", "Red"])])], { kind });
      const second = "~choose 160,70 option 1 else click s1:3";
      assert.deepStrictEqual(says(twins, [{ click: 3 }]), [second]);
      assert.include(plan(twins, [{ right_click: 3 }]).problem, "nothing there that takes it");
    }
  });

  it("opens a list through its control, as mouse messages break off when it comes up", () => {
    const box = { role: "ComboBox", name: "Colour", actions: ["expand"] };
    const window = planned([box], { kind: "forms" });
    assert.deepStrictEqual(says(window, [{ click: 1 }]), [
      "~enter 160,70 else nothing",
      "~drop 160,70 else click s1:0",
    ]);
    // The list of one that is scrolled away would come up over some other window.
    const form = { role: "Pane", actions: ["scroll"], frame: { x: 100, y: 50, w: 400, h: 100 } };
    const below = { ...box, frame: { x: 110, y: 400, w: 100, h: 20 } };
    const scrolled = planned([{ ...form, children: [below] }], { kind: "forms" });
    assert.include(plan(scrolled, [{ click: 1 }]).problem, "Scroll to it first.");
  });

  it("leaves passwords to the person", () => {
    const window = planned(FORM);
    for (const inputs of [
      [{ fill: "1234", into: 3 }],
      [{ type: "1234", into: 3 }],
      [{ click: 3 }, { type: "1234" }],
    ]) {
      assert.include(plan(window, inputs).problem, "Ask the person to type it themselves.");
    }
  });

  it("runs what comes before an action it cannot plan", () => {
    const batch = plan(planned(FORM), [{ click: 1 }, { click: 99 }]);
    assert.strictEqual(batch.steps.length, 1);
    assert.strictEqual(batch.end, 1);
    assert.strictEqual(batch.problem, "needs row 99, which this window does not have.");
  });

  it("carries at most what the driver takes in one request", () => {
    const press = { press: Array(25).fill("down").join(" ") };
    const batch = plan(planned(FORM, { kind: "web" }), [press, press, press]);
    assert.strictEqual(batch.steps.length, 50);
    assert.strictEqual(batch.end, 2);
  });
});

describe("rows that may have moved", () => {
  const mail = (name: string): FakeControl => ({
    role: "ListItem",
    name,
    actions: ["select"],
    children: [button("Read"), button("Delete")],
  });
  const MAILS = [
    {
      role: "List",
      actions: ["scroll"],
      frame: { x: 100, y: 50, w: 400, h: 300 },
      children: [mail("Invoice"), mail("Lunch")],
    },
    edit("Search"),
    button("Refresh"),
  ];
  const rows = { Invoice: 1, read: 2, delete: 3, Lunch: 4, readOther: 5, deleteOther: 6 };
  const search = 7;
  const refresh = 8;
  /** Where a batch ends, as the window needs a look before the next action. */
  const endOf = (inputs: ReadonlyArray<ComputerActionInput>, more?: Partial<PlannedWindow>) =>
    plan(planned(MAILS, more), inputs).end;

  it("are read again before a step that could hit another one", () => {
    // Deleting the first one may bring the other one to its place.
    assert.strictEqual(endOf([{ click: rows.delete }, { click: rows.deleteOther }]), 1);
    assert.strictEqual(endOf([{ click: refresh }, { click: rows.Invoice }]), 1);
    assert.strictEqual(endOf([{ press: "delete" }, { fill: "a", into: rows.Lunch }]), 1);
    // A right click goes to where its row was.
    assert.strictEqual(endOf([{ click: rows.Lunch }, { right_click: refresh }]), 1);
  });

  it("are not read again where that changes nothing", () => {
    assert.strictEqual(endOf([{ click: rows.delete }, { click: refresh }, { click: refresh }]), 3);
    assert.strictEqual(endOf([{ click: rows.read }, { click: rows.read }]), 2);
    assert.strictEqual(endOf([{ fill: "a", into: search }, { right_click: refresh }]), 2);
    const fill = [{ click: rows.delete }, { fill: "a", into: search }];
    assert.strictEqual(endOf(fill, { kind: "web" }), 2);
    // Anywhere else the keyboard goes into the field first, to where that was.
    assert.strictEqual(endOf(fill), 1);
  });

  it("are filled without that after some time alone, where the hand sees a field", () => {
    const isRead = (since: Since, input: ComputerActionInput, kind: WindowKind) =>
      needsLook(planned(MAILS, { kind, since }), actionOf(input), undefined, false);
    const fill = { fill: "a", into: search };
    for (const kind of ["forms", "other"] as const) {
      assert.isFalse(isRead("time", fill, kind));
      assert.isTrue(isRead("choice", fill, kind));
      // Keys may do anything, and a press hits whatever is there now.
      assert.isTrue(isRead("time", { press: "enter", into: search }, kind));
      assert.isTrue(isRead("time", { right_click: refresh }, kind));
    }
    assert.isTrue(isRead("time", fill, "wpf"));
    assert.isFalse(isRead("choice", fill, "web"));
  });

  it("are pressed where they are by mouse messages, so any step before one is a reason", () => {
    const forms = { kind: "forms" } as const;
    assert.strictEqual(endOf([{ click: rows.delete }, { click: refresh }], forms), 1);
    assert.strictEqual(endOf([{ click: rows.read }, { click: rows.read }], forms), 1);
    assert.strictEqual(endOf([{ fill: "a", into: search }, { click: refresh }], forms), 2);
  });

  it("are pressed where they are too in a page, and where nothing takes the press itself", () => {
    const page = { kind: "web" } as const;
    assert.strictEqual(endOf([{ click: refresh }, { click: refresh }], page), 1);
    assert.strictEqual(endOf([{ fill: "a", into: search }, { click: refresh }], page), 2);
    assert.strictEqual(endOf([{ click: refresh }, { click: search }]), 1);

    const far = { ...button("Far down"), frame: { x: 110, y: 2_000, w: 100, h: 20 } };
    assert.include(plan(planned([far], page), [{ click: 1 }]).problem, "Scroll to it first.");
    assert.isUndefined(plan(planned([far]), [{ click: 1 }]).problem);
    // A link over all of a card lies below the button in it.
    const card = { ...button("Card"), frame: { x: 100, y: 100, w: 400, h: 200 } };
    const save = { ...button("Save"), frame: { x: 200, y: 180, w: 80, h: 20 } };
    assert.isUndefined(plan(planned([card, save], page), [{ click: 2 }]).problem);
  });

  it("are not pressed at a place where something else may be", () => {
    const at = (y: number, h = 20) => ({ x: 110, y, w: 100, h });
    const controls: ReadonlyArray<FakeControl> = [
      { ...button("Below the window"), frame: at(700) },
      {
        role: "Pane",
        actions: ["scroll"],
        frame: { x: 100, y: 50, w: 400, h: 100 },
        children: [{ ...button("Scrolled away"), frame: at(200) }],
      },
      { ...button("Send"), frame: at(300) },
      { ...button("Delete all"), frame: at(290, 40) },
      { ...button("Reply"), frame: at(400), children: [{ ...button("More"), frame: at(400) }] },
    ];
    const window = planned(controls, { kind: "forms" });
    // A button that is a window of its own takes a press wherever it is.
    assert.deepStrictEqual(
      [1, 2, 3, 4, 5, 6].flatMap((ref) => says(window, [{ click: ref }])),
      [
        "~click 160,710 hidden else click s1:0",
        "~click 160,210 hidden else click s1:2",
        "~click 160,310 hidden else click s1:3",
        "~click 160,310 hidden else click s1:4",
        "~click 160,410",
        "~click 160,410",
      ],
    );
    const batch = plan(window, [{ double_click: 1 }]);
    assert.deepStrictEqual(batch.steps, []);
    assert.include(batch.problem, "not shown");
  });
});

describe("points in a picture", () => {
  const window = planned(FORM, {
    shown: { width: 400, height: 300 },
    frame: { width: 48, height: 36 },
  });

  it("needs a picture the agent saw, and stays inside it", () => {
    assert.include(plan(planned(FORM), [{ click: [1, 1] }]).problem, "`screenshot: true` first");
    assert.include(plan(window, [{ click: [401, 1] }]).problem, "outside the picture");
    assert.isTrue(plan({ ...window, frame: undefined }, [{ click: [1, 1] }]).needsFrame);
  });

  it("translates them to the picture the driver took last", () => {
    assert.deepStrictEqual(plan(window, [{ click: [200, 150] }]).steps, [
      { click: { x: 24, y: 18 } },
    ]);
    assert.deepStrictEqual(plan(window, [{ drag: [0, 0, 400, 300] }]).steps, [
      { drag: { from_x: 0, from_y: 0, to_x: 48, to_y: 36, duration_ms: 300 } },
    ]);
  });

  it("goes to the place on the screen in a .NET app, and where a window lists no controls", () => {
    const pressed = (more: Partial<PlannedWindow>) => [
      ...says({ ...window, ...more }, [{ click: [200, 150] }]),
      ...says({ ...window, ...more }, [{ double_click: [200, 150] }]),
    ];
    const byHand = ["~click 500,350", "~click 500,350 count 2"];
    assert.deepStrictEqual(pressed({ rows: [] }), byHand);
    assert.deepStrictEqual(pressed({ kind: "wpf" }), byHand);
    assert.deepStrictEqual(pressed({ kind: "web", rows: [] }), [
      "click x 24 y 18",
      "click x 24 y 18 count 2",
    ]);
  });
});

describe("a .NET app", () => {
  const at = (x: number, y: number, w = 100, h = 20) => ({ x, y, w, h });

  it("is told of a press by mouse messages of its own", () => {
    const off = { ...button("Off"), enabled: false };
    const window = planned([button("Ask"), off], { kind: "forms" });
    assert.deepStrictEqual(says(window, [{ click: 1 }]), ["~click 160,70"]);
    assert.deepStrictEqual(says(window, [{ double_click: 1 }]), ["~click 160,70 count 2"]);
    assert.deepStrictEqual(says(window, [{ right_click: 1 }]), ["~click 160,70 right"]);
    // The driver finds out whether it is still disabled.
    assert.deepStrictEqual(says(window, [{ click: 2 }]), ["click s1:1"]);
  });

  it("gives up the field it is in when something else is pressed", () => {
    const paid = { role: "CheckBox", name: "Paid", actions: ["toggle"] };
    const forms = planned([edit("Name"), paid], { kind: "forms" });
    assert.deepStrictEqual(says(forms, [{ click: 1 }]), ["~enter 160,70 else ~click 160,70"]);
    assert.deepStrictEqual(says(forms, [{ click: 2 }]), ["~click 160,90 toggles else click s1:1"]);

    const wpf = planned(
      [
        edit("Name"),
        button("Save"),
        { role: "Hyperlink", name: "Help", actions: ["invoke"] },
        { ...button("Down there"), frame: at(110, 900) },
        { role: "ListItem", name: "Kim", actions: ["select"] },
        { role: "ComboBox", name: "City", actions: ["expand"] },
      ],
      { kind: "wpf" },
    );
    // The driver presses the control itself, and the mouse is only for a field that is left.
    assert.deepStrictEqual(says(wpf, [{ click: 2 }]), ["~click 160,90 ifEditing else click s1:1"]);
    assert.deepStrictEqual(says(wpf, [{ click: 3 }]), ["~leave", "click s1:2"]);
    assert.deepStrictEqual(says(wpf, [{ click: 4 }]), ["~leave", "click s1:3"]);
    assert.deepStrictEqual(says(wpf, [{ click: 5 }]), ["~click 160,150"]);
    assert.include(plan(wpf, [{ right_click: 4 }]).problem, "not shown");
  });

  it("gets the keys after a text in the field that has it", () => {
    const window = planned([edit("Name"), button("Save")], { kind: "forms" });
    assert.strictEqual(
      says(window, [{ fill: "Kim", into: 1 }, { press: "enter" }]).at(-1),
      "~keys return into 160,70 else ~click 160,70; ~keys return",
    );
    assert.deepStrictEqual(says(window, [{ press: "enter" }]), [
      "~keys return else press_key return",
    ]);
    // A button that gets a key stays as it is until then.
    assert.deepStrictEqual(says(window, [{ press: "space", into: 2 }]), [
      "~keys space into 160,90 touch else ~click 160,90; ~keys space",
    ]);
  });

  it("is pressed on the name of an entry in a tree, and not on the arrow before it", () => {
    const busan = { role: "TreeItem", name: "Busan", actions: ["select"], frame: at(130, 90, 180) };
    const shops: FakeControl = {
      role: "TreeItem",
      name: "Shops",
      actions: ["select", "expand"],
      frame: at(110, 70, 200, 40),
      children: [busan],
    };
    const window = planned([shops], { kind: "wpf" });
    // It reaches around all that is below it.
    assert.deepStrictEqual(says(window, [{ right_click: 1 }]), ["~click 142,80 right"]);
    assert.deepStrictEqual(says(window, [{ click: 2 }]), ["~leave", "click s1:1"]);
  });
});

/** A part of a window that scrolls, one line of 20 pixels for each of its entries. */
const list = (children: ReadonlyArray<FakeControl>, h = 100): FakeControl => ({
  role: "List",
  name: "Cities",
  actions: ["scroll"],
  frame: { x: 110, y: 100, w: 200, h },
  children,
});
const entry = (name: string, y: number, more: Partial<FakeControl> = {}): FakeControl => ({
  role: "ListItem",
  name,
  actions: ["select"],
  frame: { x: 110, y, w: 200, h: 20 },
  ...more,
});

describe("the entries of a list", () => {
  it("are pressed with the mouse, as their app may hear of nothing else", () => {
    const window = planned([list([entry("Seoul", 100), entry("Busan", 120)])]);
    const press = (kind: WindowKind) => says({ ...window, kind }, [{ click: 3 }]);
    assert.deepStrictEqual(press("other"), ["~click 210,130 natively else click s1:2"]);
    assert.deepStrictEqual(press("forms"), ["~click 210,130"]);
    assert.deepStrictEqual(press("web"), ["click s1:2"]);
  });

  it("are pressed beside a control that lies on their middle", () => {
    const remove = { ...button("Remove"), frame: { x: 190, y: 100, w: 60, h: 20 } };
    const window = planned([list([entry("Seoul", 100)]), remove]);
    assert.deepStrictEqual(says(window, [{ click: 2 }]), [
      "~click 160,110 natively else click s1:1",
    ]);
  });

  it("are not pressed below the edge of it, or where one shows only by a pixel", () => {
    const names = ["a", "b", "c", "d", "e", "f"];
    const places = names.map((name, index) => entry(name, 100 + 20 * index));
    const cut = entry("e", 180, { frame: { x: 110, y: 180, w: 200, h: 1 } });
    const window = planned([list(places.with(4, cut))]);
    assert.deepStrictEqual(says(window, [{ click: 5 }]), [
      "~click 210,170 natively else click s1:4",
    ]);
    for (const ref of [6, 7]) assert.include(plan(window, [{ click: ref }]).problem, "not shown");
  });

  it("are toggled where they have a check mark, and scrolled to in Windows Forms", () => {
    const mark = { role: "CheckBox", actions: ["toggle"] };
    const tasks = [entry("Task 1", 100, mark), entry("Task 9", 260, mark)];
    const window = planned([list(tasks)], { kind: "forms" });
    assert.deepStrictEqual(says(window, [{ click: 2 }]), [
      "~click 210,110 toggles else click s1:1",
    ]);
    assert.include(plan(window, [{ click: 3 }]).problem, "not shown");
  });

  it("are only chosen by a press, which the driver does not tell of those with a mark", () => {
    const tart = entry("Tart", 100, { actions: ["select", "toggle"] });
    const window = planned([list([tart, entry("Pie", 120)])]);
    assert.isTrue(choseMarked(window, actionOf({ click: 2 })));
    assert.isFalse(choseMarked(window, actionOf({ click: 3 })));
    assert.isFalse(choseMarked(window, actionOf({ double_click: 2 })));
    assert.isFalse(choseMarked(window, undefined));
  });
});

it("presses a tab as one of those beside it, as a narrow control hides some", () => {
  const tab = (name: string, x: number): FakeControl => ({
    role: "TabItem",
    name,
    actions: ["select"],
    frame: { x, y: 100, w: 60, h: 20 },
  });
  const inner: FakeControl = { role: "Tab", children: [tab("Inner", 300)] };
  const page: FakeControl = { role: "Pane", name: "Page", children: [inner] };
  const four = { role: "TabItem", name: "Four", actions: ["select"], placeless: true };
  const tabs = [tab("One", 110), tab("Two", 170), tab("Three", 950), four, page];
  const window = planned([{ role: "Tab", children: tabs }]);
  const press = (ref: number, kind: WindowKind = "other") =>
    says({ ...window, kind }, [{ click: ref }]);
  assert.deepStrictEqual(press(1), ["~click 140,110 tab 0 natively else click s1:0"]);
  // Its place may be that of another control, and the hand finds that out.
  assert.deepStrictEqual(press(3), ["~click 980,110 tab 2 natively else click s1:2"]);
  // Without one, the place of a tab beside it says which control it is of.
  assert.deepStrictEqual(press(4), ["~click 140,110 tab 3 hidden natively else click s1:3"]);
  assert.deepStrictEqual(press(5), ["~click 330,110 tab 0 natively else click s1:4"]);
  assert.deepStrictEqual(press(2, "forms"), ["~click 200,110 tab 1"]);
  assert.deepStrictEqual(press(2, "wpf"), ["~click 200,110 ifEditing else click s1:1"]);
});

describe("menus and lists that are open", () => {
  const item = (name: string, y?: number, children?: ReadonlyArray<FakeControl>): FakeControl => ({
    role: "MenuItem",
    name,
    actions: children === undefined ? ["invoke"] : ["invoke", "expand"],
    ...(y === undefined ? { placeless: true } : { frame: { x: 110, y, w: 80, h: 20 } }),
    ...(children === undefined ? {} : { children }),
  });
  /** A File menu, and in it another one, opened as far as `levels` says. */
  const window = (levels: number, kind: WindowKind = "forms") => {
    const inner = item("a.txt", levels > 1 ? 120 : undefined);
    const recent = item("Recent", levels > 0 ? 90 : undefined, [inner]);
    const city: FakeControl = { role: "ComboBox", name: "City", actions: ["expand"] };
    return planned([item("File", 60, [recent]), edit("Name"), city], { kind });
  };
  const refs = { file: 1, recent: 2, name: 4, city: 5 };
  const closes = (planned: PlannedWindow) => closeOpen(planned).map(brief);
  /** Without what the driver does where the hand finds nothing. */
  const byHandIn = (steps: ReadonlyArray<Step>) =>
    steps.map((step) => brief(step).split(" else ")[0]);

  it("take one Escape each, and one more for the bar", () => {
    assert.deepStrictEqual(
      [0, 1, 2].flatMap((levels) => closes(window(levels))),
      ["~closeMenus 150,100 levels 2", "~closeMenus 150,130 levels 3"],
    );
    const context = { role: "ToolBar", name: "contextDropDown", children: [item("Copy", 200)] };
    assert.deepStrictEqual(closes(planned([context], { kind: "forms" })), [
      "~closeMenus 150,210 levels 1",
    ]);
    assert.deepStrictEqual(closes({ ...window(0), menu: "unread" }), ["~closeMenus levels 1"]);
    // Windows closes all of its own at once.
    assert.deepStrictEqual(closes({ ...window(2), menu: "listed" }), ["~closeMenus"]);
    const seoul = { role: "ListItem", name: "Seoul", actions: ["select"] };
    const open = planned([{ role: "ComboBox", name: "City", children: [seoul] }], { kind: "wpf" });
    assert.deepStrictEqual(closes(open), ["~closeMenus 160,70 levels 1"]);
    // In another app its list closes by itself.
    assert.deepStrictEqual(closes({ ...open, kind: "forms" }), []);
  });

  it("are in the way of a step for the window below, and of no other", () => {
    const isBelow = (input: ComputerActionInput, kind?: WindowKind) =>
      isForBelow(window(1, kind), actionOf(input));
    for (const input of [
      { click: refs.name },
      { fill: "Kim", into: refs.name },
      { type: "Kim" },
      { press: "enter", into: refs.name },
      { press: "escape" },
    ]) {
      assert.isTrue(isBelow(input), JSON.stringify(input));
    }
    for (const input of [{ click: refs.file }, { click: refs.recent }, { press: "down enter" }]) {
      assert.isFalse(isBelow(input), JSON.stringify(input));
    }
    assert.isFalse(isBelow({ click: refs.name }, "web"));
  });

  it("get the keys that are for them, and no other window does", () => {
    const closed = window(0);
    const keys = (first: ComputerActionInput, second: ComputerActionInput) => {
      const { end, steps } = plan(closed, [first, second]);
      return [end, byHandIn(steps).at(-1)];
    };
    for (const opens of ["alt+f", "f10", "shift+f10"]) {
      const sent = keys({ press: opens }, { press: "down enter" });
      assert.deepStrictEqual(sent, [2, "~keys down return forMenu"], opens);
    }
    const right = keys({ right_click: refs.name }, { press: "a" });
    assert.deepStrictEqual(right, [2, "~keys a forMenu"]);
    for (const next of [{ press: "escape" }, { press: "f5" }, { press: "a", into: refs.name }]) {
      const [, last] = keys({ press: "alt+f" }, next);
      assert.notInclude(last, "forMenu", JSON.stringify(next));
    }
    // Here nobody but the driver sends keys.
    const page = plan({ ...closed, kind: "web" }, [{ press: "alt+f" }, { press: "enter" }]);
    assert.notInclude(page.steps.map(brief).join(), "forMenu");
  });

  it("get the keys of a later call only while they are open", () => {
    const keys = { press: "down enter" };
    const on = (levels: number, more: Partial<PlannedWindow> = {}) =>
      byHandIn(plan({ ...window(levels), ...more }, [keys]).steps);
    assert.deepStrictEqual(on(0), ["~keys down return"]);
    assert.deepStrictEqual(on(2, { since: "time" }), ["~keys down return forMenu 150,130"]);
    assert.deepStrictEqual(on(0, { menu: "unread" }), ["~keys down return forMenu"]);
    // An Escape before them may have closed the menu that was read.
    const after = byHandIn(plan(window(1), [{ press: "escape" }, keys]).steps);
    assert.deepStrictEqual(after, ["~keys escape", "~keys down return"]);
  });

  it("may be there after a press that opens one", () => {
    const mayOpen = (input: ComputerActionInput, kind?: WindowKind) =>
      mayLeaveOpen(window(0, kind), actionOf(input));
    for (const input of [
      { click: refs.file },
      { click: refs.city },
      { right_click: refs.name },
      { menu: "File > Recent" },
      { press: "alt+f" },
      { press: "f10" },
    ]) {
      assert.isTrue(mayOpen(input), JSON.stringify(input));
    }
    for (const input of [{ click: refs.name }, { press: "tab" }, { fill: "a", into: refs.name }]) {
      assert.isFalse(mayOpen(input), JSON.stringify(input));
    }
    assert.isFalse(mayOpen({ click: refs.file }, "web"));
    assert.isFalse(mayLeaveOpen(window(0), undefined));
  });

  it("are walked on their own, whether a path or a row names the command", () => {
    for (const kind of ["forms", "wpf", "other"] as const) {
      for (const input of [{ menu: "File > Recent" }, { click: refs.recent }]) {
        const batch = plan(window(0, kind), [input]);
        assert.strictEqual(batch.end, 0);
        assert.isUndefined(batch.problem);
      }
    }
    // An item that shows is pressed. A menu of WPF slides open, so there that goes by the item.
    const press = [{ click: refs.recent }];
    assert.deepStrictEqual(says(window(1), press), ["~click 150,100 opens popup"]);
    assert.deepStrictEqual(says(window(1, "wpf"), press), ["click s1:1"]);
  });
});

describe("scrolling", () => {
  const controls: ReadonlyArray<FakeControl> = [
    {
      role: "List",
      name: "Items",
      actions: ["scroll"],
      frame: { x: 100, y: 50, w: 400, h: 600 },
      children: [button("One")],
    },
    { ...button("Outside"), frame: { x: 700, y: 100, w: 80, h: 20 } },
  ];

  it("moves the part around a row, a point, or the largest", () => {
    const window = planned(controls, {
      shown: { width: 400, height: 300 },
      frame: { width: 48, height: 36 },
    });
    const scroll = "scroll down amount 2 s1:0";
    for (const at of [undefined, 2, [20, 20] as const]) {
      const input = { scroll: "down", amount: 2, ...(at === undefined ? {} : { at }) } as const;
      // A tree first goes back to what was just pressed in it.
      assert.deepStrictEqual(says(window, [input]), ["~rest 300,350", scroll]);
      assert.deepStrictEqual(says({ ...window, kind: "web" }, [input]), [scroll]);
      assert.deepStrictEqual(says({ ...window, kind: "wpf" }, [input]), [scroll]);
    }
  });

  it("turns the wheel where nothing says that it scrolls", () => {
    const window = planned(controls, { frame: { width: 48, height: 36 } });
    assert.deepStrictEqual(plan(window, [{ scroll: "up", at: 3 }]).steps, [
      {
        scroll: {
          direction: "up",
          amount: 5,
          delivery_mode: "foreground",
          x: 38.4,
          y: 3.6,
        },
      },
    ]);
    assert.deepStrictEqual(
      plan(planned([text("Drawing")]), [{ scroll: "down", amount: 20 }]).steps,
      [{ scroll: { direction: "down", amount: 50, delivery_mode: "foreground" } }],
    );
  });
});

describe("scrolling to a row", () => {
  const towards = (window: PlannedWindow, name: string) => {
    const step = scrollTowards(
      window.rows,
      window.rows.find((row) => row.name === name)!,
    );
    return step && brief(step);
  };

  it("goes by the place that the row has", () => {
    const field = (y: number, x = 110) => ({ ...edit("Name"), frame: { x, y, w: 80, h: 20 } });
    const to = (...place: Parameters<typeof field>) =>
      towards(planned([list([field(...place)])]), "Name");
    assert.isUndefined(to(120));
    assert.strictEqual(to(230), "scroll down amount 1 s1:0");
    assert.strictEqual(to(640), "scroll down amount 5 s1:0");
    assert.strictEqual(to(-160), "scroll up amount 3 s1:0");
    assert.strictEqual(to(140, 450), "scroll right amount 1 s1:0");
    // Nothing around it scrolls.
    assert.isUndefined(towards(planned([field(2_000)]), "Name"));
  });

  /** Twenty entries, of which five show from `first` on. The others have no place. */
  const cities = (first: number, more: (place: number) => Partial<FakeControl> = () => ({})) =>
    list(
      Array.from({ length: 20 }, (_, index) => {
        const place = index + 1 - first;
        const isShown = place >= 0 && place < 5;
        const own = isShown ? {} : { placeless: true };
        return entry(`City ${index + 1}`, 100 + 20 * place, { ...own, ...more(place) });
      }),
    );

  it("goes by the order of a list where the other entries have no place", () => {
    const window = planned([cities(6)]);
    assert.strictEqual(towards(window, "City 20"), "scroll down amount 2 s1:0");
    assert.strictEqual(towards(window, "City 11"), "scroll down amount 1 s1:0");
    assert.strictEqual(towards(window, "City 5"), "scroll up amount 1 s1:0");
    assert.isUndefined(towards(window, "City 8"));
  });

  it("brings one all into view that is cut off at the edge or lies under the header", () => {
    const pixel = { frame: { x: 110, y: 180, w: 200, h: 1 } };
    const cut = planned([cities(6, (place) => (place === 4 ? pixel : {}))]);
    assert.strictEqual(towards(cut, "City 10"), "scroll down amount 1 s1:0");

    const header = { role: "Header", name: "Names", actions: ["invoke"] };
    const window = planned([{ ...header, frame: { x: 110, y: 100, w: 200, h: 20 } }, cities(6)]);
    assert.strictEqual(towards(window, "City 6"), "scroll up amount 1 s1:1");
    assert.include(plan(window, [{ click: "City 6" }]).problem, "not shown");
    assert.isUndefined(plan(window, [{ click: "City 7" }]).problem);
  });
});

it("knows which field shows that an app is done with emptying a form", () => {
  const window = planned([edit("Name"), edit("City"), button("Add")]);
  const [name, city, add] = [{ into: 1 }, { into: 2 }, { click: 3 }];
  const refill = (...inputs: ReadonlyArray<ComputerActionInput>) => {
    const actions = inputs.map(actionOf);
    return refillOf(window, actions.at(-1)!, actions.slice(0, -1));
  };
  const first = { fill: "Kim", ...name };
  const again = { fill: "Lee", ...name };
  assert.deepStrictEqual(refill(first, add, again), { had: "Kim", by: 3 });
  assert.deepStrictEqual(refill(first, { press: "enter" }, again), { had: "Kim", by: undefined });
  assert.deepStrictEqual(refill(first, { fill: "Seoul", ...city }, add, again)?.had, "Kim");
  // Nothing came in between that could, or another field has shown it already.
  assert.isUndefined(refill(first, again));
  assert.isUndefined(refill(add, again));
  assert.isUndefined(refill(first, add, { fill: "Seoul", ...city }, again));
  // Such a field is looked at first, also in a request that could take all of it.
  const web = { ...window, kind: "web" as const };
  assert.lengthOf(plan(web, [first, { press: "enter", ...name }, again]).actions, 2);
});

it("knows how sure it is that a step opens a window", () => {
  const window = planned(FORM);
  const opens = (input: ComputerActionInput) => opening(window, actionOf(input));
  assert.strictEqual(opens({ click: 4 }), "dialog");
  assert.strictEqual(opens({ menu: "File > Save as..." }), "dialog");
  assert.strictEqual(opens({ click: 1 }), "maybe");
  assert.strictEqual(opens({ press: "ctrl+o" }), "maybe");
  assert.strictEqual(opens({ click: 2 }), "no");
  assert.strictEqual(opens({ press: "tab" }), "no");
  assert.strictEqual(opens({ fill: "a", into: 2 }), "no");
  const choice = planned([{ role: "CheckBox", name: "Paid", actions: ["toggle"] }]);
  assert.strictEqual(opening(choice, actionOf({ click: 1 })), "no");
  assert.strictEqual(opening(choice, actionOf({ double_click: 1 })), "maybe");
});

it("knows after which steps text needs something to go into first", () => {
  const window = planned([
    ...FORM,
    { role: "Button", name: "Bold", actions: ["invoke", "toggle"] },
    { role: "ListItem", name: "Kim", actions: ["select"] },
  ]);
  const brings = (first: ComputerActionInput, second: ComputerActionInput = { type: "a.txt" }) => {
    const [action, next] = Result.getOrThrow(readActions([first, second]));
    return bringsPlaceToType(window, action!, next);
  };
  for (const input of [{ click: 4 }, { press: "ctrl+s" }, { menu: "File > Open..." }]) {
    assert.strictEqual(brings(input), "surely");
  }
  for (const input of [{ click: 1 }, { menu: "File > New" }, { double_click: 6 }]) {
    assert.strictEqual(brings(input), "maybe");
  }
  for (const input of [{ press: "f2" }, { click: 2 }, { click: 5 }, { click: 6 }]) {
    assert.strictEqual(brings(input), "no");
  }
  // Keys may be for a menu that no list of windows tells.
  assert.strictEqual(brings({ click: 1 }, { press: "down enter" }), "no");
  assert.strictEqual(brings({ click: 4 }, { press: "enter" }), "surely");
  assert.strictEqual(brings({ click: 4 }, { type: "Kim", into: 2 }), "no");
});

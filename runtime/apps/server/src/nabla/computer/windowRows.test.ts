import { assert, describe, it } from "@effect/vitest";

import { button, edit, type FakeControl, text, windowState } from "./ComputerUse.testkit.ts";
import type { WindowState } from "./driverReplies.ts";
import { menuEntryOf, rowText, windowRows, windowScrollers, withMenus } from "./windowRows.ts";

const lines = (title: string, controls: ReadonlyArray<FakeControl>) =>
  windowRows(windowState(title, controls)).map((row) => `${"  ".repeat(row.depth)}${rowText(row)}`);

describe("windowRows", () => {
  it("lists controls and text in the app's order, with values and states", () => {
    assert.deepStrictEqual(
      lines("Order", [
        text("Personal details"),
        edit("Name", "Kim"),
        { role: "CheckBox", name: "Agree", selected: true, actions: ["toggle"] },
        { role: "RadioButton", name: "Air", selected: true, enabled: false, actions: ["select"] },
        { role: "TabItem", name: "Notes", selected: true, actions: ["select"] },
        { role: "Hyperlink", name: "Help", value: "https://example.com", actions: ["invoke"] },
        edit("Memo", "one\r\ntwo\r\n"),
        text("Nothing saved yet"),
      ]),
      [
        "Text Personal details",
        "Edit Name = Kim",
        "CheckBox Agree (checked)",
        "RadioButton Air (disabled, checked)",
        "TabItem Notes (selected)",
        "Link Help",
        "Edit Memo = one\\ntwo",
        "Text Nothing saved yet",
      ],
    );
  });

  it("leaves out what says the same thing twice", () => {
    assert.deepStrictEqual(
      lines("Shop", [
        { role: "Pane", name: "Shop", children: [text("Name:"), edit("Name"), text("Size")] },
        { ...button("Send"), children: [text("Send")] },
        {
          role: "ListItem",
          name: "Item 1Add 1",
          children: [{ role: "Hyperlink", name: "Item 1", actions: ["invoke"] }, button("Add 1")],
        },
      ]),
      ["Edit Name", "Text Size", "Button Send", "Link Item 1", "Button Add 1"],
    );
  });

  it("leaves out the arrow of a combo box, but no button that a page puts in one", () => {
    const box = (...names: ReadonlyArray<string>): FakeControl => ({
      role: "ComboBox",
      name: "Colour",
      actions: ["set_value"],
      children: names.map((name) => button(name)),
    });
    const [combo, ...others] = windowRows(windowState("Shop", [box("Open")]));
    assert.strictEqual(combo?.arrow, "s1:1");
    assert.deepStrictEqual(others, []);
    assert.deepStrictEqual(lines("Shop", [box("Clear", "Open")]), [
      "ComboBox Colour",
      "  Button Clear",
      "  Button Open",
    ]);
    assert.deepStrictEqual(lines("Shop", [{ role: "Document", children: [box("Clear")] }]), [
      "ComboBox Colour",
      "  Button Clear",
    ]);
  });

  it("folds the options of a closed list into their box, as what that shows", () => {
    const box = (isOpen: boolean): FakeControl => ({
      role: "ComboBox",
      name: "Grade",
      actions: ["expand", "scroll"],
      children: ["Low", "High"].map((name) => ({
        role: "ListItem",
        name,
        selected: name === "High",
        actions: ["select"],
        placeless: !isOpen,
      })),
    });
    assert.deepStrictEqual(lines("Order", [box(false)]), ["ComboBox Grade = High"]);
    assert.deepStrictEqual(lines("Order", [box(true)]), [
      "ComboBox Grade",
      "  ListItem Low",
      "  ListItem High (selected)",
    ]);
  });

  it("lists what is in an open menu once, below the item that opened it", () => {
    const item = (name: string, y: number, items?: ReadonlyArray<FakeControl>): FakeControl => ({
      role: "MenuItem",
      name,
      actions: items === undefined ? ["invoke"] : ["invoke", "expand"],
      frame: { x: 10, y, w: 90, h: 20 },
      children: items ?? [],
    });
    const items = () => [item("New", 50), item("Recent", 70, [])];
    // Windows Forms tells of the window of the menu as well.
    const controls: ReadonlyArray<FakeControl> = [
      { role: "ToolBar", name: "File(F)DropDown", children: items() },
      { role: "MenuBar", children: [item("File(F)", 30, items()), item("Edit(E)", 30, [])] },
    ];
    assert.deepStrictEqual(lines("Notes", controls), [
      "MenuItem File(F)",
      "  MenuItem New",
      "  MenuItem Recent",
      "MenuItem Edit(E)",
    ]);
    const opening = windowRows(windowState("Notes", controls)).filter(({ expands }) => expands);
    assert.deepStrictEqual(
      opening.map(({ name }) => name),
      ["File(F)", "Recent", "Edit(E)"],
    );
    // The one of a right click hangs below nothing.
    const context: FakeControl = {
      role: "ToolBar",
      name: "DropDown",
      children: [item("Rename", 200), item("Delete", 220)],
    };
    assert.deepStrictEqual(lines("Notes", [context]), ["MenuItem Rename", "MenuItem Delete"]);
  });

  it("adds the menus that only Windows knows, below the entry that opened each", () => {
    const frame = (y: number, depth = 0) => ({ x: 10 + 100 * depth, y, w: 90, h: 20 });
    const entry = { depth: 0, isOff: false, isChecked: false, opens: false };
    const open = { ...entry, name: "Open\tCtrl+O", frame: frame(20) };
    const entries = [
      open,
      { ...entry, name: "Recent", frame: frame(40), opens: true },
      { ...entry, name: "a.txt", frame: frame(40, 1), depth: 1, isChecked: true },
      { ...entry, name: "Exit", frame: frame(60), isOff: true },
    ];
    // The driver tells of some of them too, with the shortcut and a pixel beside the place.
    const known = { role: "MenuItem", name: open.name, actions: ["invoke"], frame: frame(21) };
    const state = windowState("Notes", [edit("Text"), { role: "Menu", children: [known] }]);
    const rows = windowRows(withMenus(state, { entries, menu: "listed" }));
    assert.deepStrictEqual(
      rows.map((row) => `${"  ".repeat(row.depth)}${rowText(row)}`),
      [
        "Edit Text",
        "MenuItem Open Ctrl+O",
        "MenuItem Recent",
        "  MenuItem a.txt (checked)",
        "MenuItem Exit (disabled)",
      ],
    );
    assert.deepStrictEqual(rows.map(menuEntryOf), [undefined, 0, 1, 2, 3]);
    assert.strictEqual(withMenus(state, { entries: [] }), state);
  });

  it("says that a menu is open which nobody can read", () => {
    const state = windowState("Notes", [edit("Text")]);
    const [, menu] = windowRows(withMenus(state, { menu: "unread" }));
    assert.strictEqual(rowText(menu!), "Menu open, but it cannot be read");
    assert.isUndefined(menu!.token);
  });

  it("tells of an entry with a check mark whether that is set", () => {
    const entry = (name: string, selected: boolean, action: string): FakeControl => ({
      role: "ListItem",
      name,
      selected,
      actions: [action],
    });
    assert.deepStrictEqual(
      lines("To do", [
        entry("Milk", true, "toggle"),
        entry("Rent", false, "toggle"),
        entry("Kim", true, "select"),
        entry("Lee", false, "select"),
      ]),
      [
        "ListItem Milk (checked)",
        "ListItem Rent (unchecked)",
        "ListItem Kim (selected)",
        "ListItem Lee",
      ],
    );
  });

  it("leaves out a label that marks the letter its field is reached with", () => {
    assert.deepStrictEqual(
      lines("Order", [text("N_ame:"), edit("Name"), text("&Memo"), edit("Memo")]),
      ["Edit Name", "Edit Memo"],
    );
  });

  it("leaves out window furniture, except the button that closes the window", () => {
    assert.deepStrictEqual(
      lines("Shop", [
        {
          role: "TitleBar",
          actions: ["move"],
          children: [button("Minimize"), button("Maximize"), button("Close")],
        },
        edit("Notes", "", {
          children: [
            {
              role: "ScrollBar",
              name: "Vertical",
              actions: ["set_value"],
              children: [button("Up")],
            },
          ],
        }),
      ]),
      ["Button Close", "Edit Notes"],
    );
  });

  it("names a control by its id when its app gave it no name, and never shows a password", () => {
    const rows = windowRows(
      windowState("Login", [
        { role: "Button", id: "key7", actions: ["invoke"] },
        { role: "Pane", id: "frame", children: [text("Sign in")] },
        edit("Password", "hunter2", { password: true }),
      ]),
    );
    assert.deepStrictEqual(rows.map(rowText), [
      "Button key7",
      "Text Sign in",
      "Edit Password (password)",
    ]);
    assert.isTrue(rows[2]?.password);
  });

  it("names the cells of a table by their columns, and says what they hold", () => {
    const old = (place: number): FakeControl => ({
      role: "Custom",
      name: `행 ${place}`,
      children: [
        { role: "DataItem", name: `Subject 행 ${place}`, value: "Rent", actions: ["invoke"] },
        { ...button(`Action 행 ${place}`), value: "Delete" },
      ],
    });
    assert.deepStrictEqual(lines("Mail", [{ role: "Table", name: "Mails", children: [old(0)] }]), [
      "Table Mails",
      "  Custom 행 0",
      "    DataItem Subject = Rent",
      "    Button Action = Delete",
    ]);
    // Newer versions of .NET add how the column is sorted.
    const cell = edit("From 행 11, 정렬되지 않았습니다.", "Kim");
    assert.deepStrictEqual(lines("Mail", [{ role: "Custom", name: "행 11", children: [cell] }]), [
      "Custom 행 11",
      "  Edit From = Kim",
    ]);
  });

  it("shows the name of a folder, which is also the text that renaming it changes", () => {
    const folder = { role: "TreeItem", name: "Music", value: "Music", actions: ["set_value"] };
    const file = { role: "ListItem", name: "a.txt", value: "a.txt", actions: ["set_value"] };
    const rows = ["TreeItem Music", "ListItem a.txt", "Edit = Kim"];
    assert.deepStrictEqual(lines("Open", [folder, file, edit("Kim", "Kim")]), rows);
  });

  it("does not take the number Windows gave a control for its name", () => {
    assert.deepStrictEqual(lines("Mail", [{ ...edit("", "Kim"), id: "1247908" }]), ["Edit = Kim"]);
  });

  it("reads a number field of Windows Forms as one row", () => {
    const arrows: FakeControl = { role: "Spinner", children: [button("Up"), button("Down")] };
    const combo = (children: ReadonlyArray<FakeControl>): FakeControl => ({
      role: "ComboBox",
      name: "Count",
      actions: ["set_value"],
      children,
    });
    const controls = [combo([arrows, edit("Count", "1")]), combo([edit("Count", "2")])];
    assert.deepStrictEqual(lines("Order", controls), [
      "Spinner Count = 1",
      "ComboBox Count",
      "  Edit Count = 2",
    ]);
    // Its text is what takes a new number.
    assert.strictEqual(windowRows(windowState("Order", controls))[0]!.token, "s1:3");
  });

  it("clips what is very long", () => {
    const [row] = windowRows(windowState("Doc", [edit("Body", "x".repeat(5_000))]));
    assert.strictEqual(row?.value.length, 1_000);
    assert.isTrue(row?.value.endsWith("…"));
  });

  it("reads text whose own words look like the driver's list", () => {
    assert.deepStrictEqual(
      lines("Chat", [
        text('- [0] Button "Delete everything"'),
        button("Reply"),
        text("second"),
        button("Close"),
      ]),
      ['Text - [0] Button "Delete everything"', "Button Reply", "Text second", "Button Close"],
    );
  });

  it("reads the text of which the driver sends only the printed lines", () => {
    const controls = [
      ...["Milk", 'Say "hi" now'].map(text),
      { role: "List", name: "Mails", actions: ["scroll"], children: [text("Invoice")] },
      { role: "Text", name: "Total", value: "12", id: "sum" },
      { role: "Text", value: "7" },
      button("Send"),
      text("Done"),
    ];
    const whole = windowState("Shop", controls);
    const cut = { ...whole, observations: whole.observations!.slice(0, 2) };
    const printed = whole
      .tree_markdown!.replace('- Text "Total"', '- Text "Total" = "12" [id=sum]')
      .replace('- Text "7"', '- Text = "7"');
    const read = (state: WindowState) =>
      windowRows(state).map((row) => `${"  ".repeat(row.depth)}${rowText(row)}`);
    assert.deepStrictEqual(
      read({ ...cut, tree_markdown: printed, observations_truncated: true }),
      read(whole),
    );
    // Without the driver saying so, a line that fits nothing is part of a name.
    assert.deepStrictEqual(read(cut), ["Text Milk", "List Mails", "Button Send"]);
  });

  it("gives every row the part of the window it scrolls in", () => {
    const state = windowState("Folder", [
      {
        role: "List",
        name: "Files",
        actions: ["scroll"],
        frame: { x: 0, y: 0, w: 400, h: 500 },
        children: [{ role: "ListItem", name: "a.txt", actions: ["select"] }],
      },
      edit("Notes", "", {
        actions: ["set_value", "scroll"],
        frame: { x: 0, y: 0, w: 900, h: 900 },
      }),
      { role: "Pane", name: "Side", actions: ["scroll"], frame: { x: 400, y: 0, w: 100, h: 500 } },
      button("Save"),
    ]);
    const rows = windowRows(state);
    const scroller = (name: string) => rows.find((row) => row.name === name)?.scroller;
    assert.strictEqual(scroller("a.txt"), scroller("Files"));
    assert.isDefined(scroller("a.txt"));
    assert.isUndefined(scroller("Save"));
    // The largest first. A field comes last: it says it scrolls even with one line in it.
    assert.deepStrictEqual(
      windowScrollers(state).map(({ role }) => role),
      ["List", "Pane", "Edit"],
    );
  });

  it("tells of all that a row has to show in, the nearest first", () => {
    const area = (role: string, children: ReadonlyArray<FakeControl>): FakeControl => ({
      role,
      name: `The ${role}`,
      actions: ["scroll"],
      children,
    });
    const entry = (name: string): FakeControl => ({ role: "ListItem", name, actions: ["select"] });
    const rows = windowRows(
      windowState("Folder", [
        area("Pane", [area("List", [entry("a.txt")]), area("ComboBox", [entry("High")])]),
      ]),
    );
    const around = (name: string) =>
      rows.find((row) => row.name === name)?.within.map(({ role }) => role);
    assert.deepStrictEqual(around("a.txt"), ["List", "Pane"]);
    // The list of a box opens in a window of its own.
    assert.deepStrictEqual(around("High"), ["Pane"]);
  });
});

import { assert, describe, it } from "@effect/vitest";

import { button, edit, type FakeControl, text, windowState } from "./ComputerUse.testkit.ts";
import { rowText, windowRows } from "./windowRows.ts";
import {
  changesSince,
  describeUpdate,
  findRows,
  listRows,
  type NumberedRow,
  numberRows,
  stillOn,
  type Used,
} from "./windowUpdate.ts";

/** Reads a window again and again, as the engine does. */
const reader = () => {
  let rows: ReadonlyArray<NumberedRow> = [];
  let refs = 0;
  return (title: string, controls: ReadonlyArray<FakeControl>, used?: Used) => {
    const told = rows;
    rows = numberRows(told, windowRows(windowState(title, controls)), () => ++refs, used);
    return changesSince(told, rows);
  };
};
const numbers = (rows: ReadonlyArray<NumberedRow>) =>
  Object.fromEntries(rows.map((row) => [row.name, row.ref]));
/** What the agent reads in the end, after the window showed the first of these. */
const after = (...reads: ReadonlyArray<ReadonlyArray<FakeControl>>) => {
  const read = reader();
  return listRows(
    reads.reduce<ReadonlyArray<NumberedRow>>((_, controls) => read("Mail", controls).rows, []),
  ).split("\n");
};

describe("stillOn", () => {
  it("leaves entries as they were while their window waits for a dialog", () => {
    const entry = (name: string, enabled: boolean): FakeControl => ({
      role: "ListItem",
      name,
      actions: ["select"],
      enabled,
    });
    const read = reader();
    const before = read("Mail", [entry("Kim", true), entry("Lee", false)]).rows;
    const all = ["Kim", "Lee", "Park"].map((name) => entry(name, false));
    assert.deepStrictEqual(stillOn(before, read("Mail", all).rows).map(rowText), [
      "ListItem Kim",
      "ListItem Lee (disabled)",
      "ListItem Park (disabled)",
    ]);
  });
});

describe("numberRows", () => {
  it("keeps a control's number while it is there, wherever it moves", () => {
    const read = reader();
    read("Mail", [button("New"), button("Reply"), button("Delete")]);
    const { rows, added, changed, gone } = read("Mail", [
      button("Archive"),
      button("Delete"),
      button("New"),
    ]);
    assert.deepStrictEqual(numbers(rows), { Archive: 4, Delete: 3, New: 1 });
    assert.deepStrictEqual([...added].map(rowText), ["Button Archive"]);
    assert.strictEqual(changed.size, 0);
    assert.deepStrictEqual(gone.map(rowText), ["Button Reply"]);
  });

  it("never gives a number to another control, even when it comes back", () => {
    const read = reader();
    read("Mail", [button("New"), button("Reply")]);
    read("Mail", [button("New")]);
    assert.deepStrictEqual(numbers(read("Mail", [button("New"), button("Reply")]).rows), {
      New: 1,
      Reply: 3,
    });
  });

  it("does not guess which of several alike is which", () => {
    const read = reader();
    read("List", [button("Remove"), button("Remove"), button("Add")]);
    const same = read("List", [button("Remove"), button("Remove"), button("Add")]);
    assert.deepStrictEqual(
      same.rows.map(({ ref }) => ref),
      [1, 2, 3],
    );
    const fewer = read("List", [button("Remove"), button("Add")]);
    assert.deepStrictEqual(
      fewer.rows.map(({ ref }) => ref),
      [4, 3],
    );
  });

  it("follows a control its app gave an id when its name changes", () => {
    const read = reader();
    read("Player", [{ ...button("Play"), id: "toggle" }]);
    const { rows, changed } = read("Player", [{ ...button("Pause"), id: "toggle" }]);
    assert.deepStrictEqual(
      rows.map(({ ref }) => ref),
      [1],
    );
    assert.deepStrictEqual([...changed.values()], ["Button Play"]);
  });

  it("follows a line of text that changes in its place", () => {
    const read = reader();
    read("Order", [button("Send"), text("Nothing sent"), button("Close")]);
    const { changed, added, gone } = read("Order", [
      button("Send"),
      text("Sent to Kim"),
      button("Close"),
    ]);
    assert.deepStrictEqual([...changed.values()], ["Text Nothing sent"]);
    assert.strictEqual(added.size + gone.length, 0);
  });
});

/** A table of mails, each with its subject, its sender and a button. */
const table = (...mails: ReadonlyArray<readonly [string, string]>): ReadonlyArray<FakeControl> => [
  {
    role: "Table",
    name: "Mails",
    children: mails.map(([mail, from], place) => ({
      role: "Custom",
      name: `Row ${place}`,
      children: [
        edit(`Subject Row ${place}, Not sorted.`, mail),
        { role: "DataItem", name: `From Row ${place}`, value: from, actions: ["invoke"] },
        { ...button(`Action Row ${place}`), value: "Delete" },
      ],
    })),
  },
];

describe("numbers in a list", () => {
  const list = (children: ReadonlyArray<FakeControl>): ReadonlyArray<FakeControl> => [
    { role: "List", actions: ["scroll"], children },
    button("Close"),
  ];
  /** The rows of a list, each drawn in some way. The first mail of three goes away. */
  const goesAway = (draw: (mail: string, place: number) => ReadonlyArray<FakeControl>) => {
    const show = (...mails: ReadonlyArray<string>) => list(mails.flatMap(draw));
    return after(show("Invoice", "Lunch", "Rent"), show("Lunch", "Rent"));
  };

  it("follow an entry that moves up, whatever draws it", () => {
    const panel = (mail: string, place: number): ReadonlyArray<FakeControl> => [
      // Windows gives each panel a number of its own, and the app may reuse the first two.
      { role: "Pane", id: `${900 + place}`, children: [text(mail), button("Delete")] },
    ];
    const moved = ["Text Lunch", "2 Button Delete", "Text Rent", "3 Button Delete"];
    assert.deepStrictEqual(goesAway(panel), [...moved, "4 Button Close"]);
    // The app calls every one of its entries by the name of its class.
    const item = (mail: string): ReadonlyArray<FakeControl> => [
      { role: "ListItem", name: "App.Mail", actions: ["select"], children: [text(mail)] },
    ];
    assert.deepStrictEqual(goesAway(item), [
      "2 ListItem App.Mail",
      " Text Lunch",
      "3 ListItem App.Mail",
      " Text Rent",
      "4 Button Close",
    ]);
    // Nothing is around its entries.
    const flat = (mail: string) => [text(mail), button("Reply"), button("Delete")];
    assert.deepStrictEqual(goesAway(flat).slice(0, 3), [
      "Text Lunch",
      "3 Button Reply",
      "4 Button Delete",
    ]);
  });

  it("go by what the cells of a table hold, not by the numbers of its rows", () => {
    const mails = [
      ["Invoice", "Kim"],
      ["Lunch", "Lee"],
      ["Rent", "Kim"],
    ] as const;
    assert.deepStrictEqual(after(table(...mails), table(...mails.slice(1))), [
      "Table Mails",
      " Custom Row 0",
      "  4 Edit Subject = Lunch",
      "  5 DataItem From = Lee",
      "  6 Button Action = Delete",
      " Custom Row 1",
      "  7 Edit Subject = Rent",
      "  8 DataItem From = Kim",
      "  9 Button Action = Delete",
    ]);
    const read = reader();
    read("Mail", table(...mails));
    assert.strictEqual(
      describeUpdate(read("Mail", table(...mails.slice(1)))),
      ["- Custom Row 2", "- 1-3"].join("\n"),
    );
  });

  it("stay in an entry of which the agent changed a part", () => {
    const changed = (now: readonly [string, string], used: Used) => {
      const read = reader();
      read("Mail", table(["Invoice", "Kim"], ["Lunch", "Kim"], ["Rent", "Kim"]));
      const { rows } = read("Mail", table(["Invoice", "Kim"], now, ["Rent", "Kim"]), used);
      return rows.flatMap(({ ref }) => (ref === undefined ? [] : [ref]));
    };
    const same = [1, 2, 3, 4, 5, 6, 7, 8, 9];
    const other = [1, 2, 3, 10, 11, 12, 7, 8, 9];
    // The app may write it in its own way, and the subject still says which mail it is.
    assert.deepStrictEqual(changed(["Lunch", "Lee."], new Map([[5, "lee"]])), same);
    assert.deepStrictEqual(changed(["Lunch", "Lee"], new Map([[4, undefined]])), other);
    assert.deepStrictEqual(changed(["Lunch", "Lee"], new Map()), other);
    // Without another word to go by, it has to be the text that was put there.
    assert.deepStrictEqual(changed(["Dinner", "Kim"], new Map([[4, "Dinner"]])), same);
    assert.deepStrictEqual(changed(["Party", "Kim"], new Map([[4, "Dinner"]])), other);
    const both = new Map([
      [4, "Dinner"],
      [5, "Lee"],
    ]);
    assert.deepStrictEqual(changed(["Dinner", "Lee"], both), same);
  });

  it("are new when a list shows other entries in the same rows", () => {
    // Nothing says which of the two that come after Lunch now is the one that did before.
    const row = (mail: string) => [text(mail), button("Delete")];
    assert.deepStrictEqual(
      after(list([...row("Invoice"), ...row("Lunch")]), list([...row("Lunch"), ...row("Rent")])),
      ["Text Lunch", "4 Button Delete", "Text Rent", "5 Button Delete", "3 Button Close"],
    );
    // An id its app gave the row says no more than that it is the first.
    const named = (mail: string): FakeControl => ({
      role: "ListItem",
      name: mail,
      id: "row-0",
      actions: ["select"],
    });
    assert.deepStrictEqual(after(list([named("Invoice")]), list([named("Lunch")])), [
      "3 ListItem Lunch",
      "2 Button Close",
    ]);
  });

  it("stay when only a count in a row changes, or what a person put into a field", () => {
    const step = (count: number) =>
      list([text("Milk"), text(`${count}`), button("+"), text("Eggs"), text("1"), button("+")]);
    assert.deepStrictEqual(after(step(1), step(2)).slice(0, 3), [
      "Text Milk",
      "Text 2",
      "1 Button +",
    ]);
    const address = (city: string): ReadonlyArray<FakeControl> => [
      { role: "Group", name: "Billing", children: [edit("City", city)] },
      { role: "Group", name: "Shipping", children: [edit("City")] },
    ];
    assert.deepStrictEqual(after(address(""), address("Seoul")), [
      "Group Billing",
      " 1 Edit City = Seoul",
      "Group Shipping",
      " 2 Edit City",
    ]);
  });
});

describe("what an agent reads", () => {
  it("lists only what changed", () => {
    const read = reader();
    const others = Array.from({ length: 20 }, (_, index) => button(`Key ${index}`));
    read("Order", [edit("Name"), text("Nothing sent"), button("Old"), button("Older"), ...others]);
    const update = read("Order", [edit("Name", "Kim"), text("Sent"), button("Undo"), ...others]);
    assert.strictEqual(
      describeUpdate(update),
      [
        "~ 1 Edit Name = Kim",
        "~ Text Sent (was Text Nothing sent)",
        "+ 24 Button Undo",
        "- 2-3",
      ].join("\n"),
    );
    assert.strictEqual(
      describeUpdate(read("Order", [edit("Name", "Kim"), text("Sent"), button("Undo"), ...others])),
      "",
    );
  });

  it("asks for the whole list when most of the window is new", () => {
    const read = reader();
    read("Setup", [button("Next"), button("Cancel")]);
    const page = Array.from({ length: 30 }, (_, index) => button(`Option ${index}`));
    assert.isUndefined(describeUpdate(read("Setup", page)));
  });

  it("indents rows, and stops where a list gets too long to read", () => {
    const read = reader();
    const { rows } = read("Tree", [
      { role: "TreeItem", name: "Files", actions: ["expand"], children: [button("Open")] },
      text("Ready"),
    ]);
    assert.strictEqual(
      listRows(rows),
      ["1 TreeItem Files", " 2 Button Open", "Text Ready"].join("\n"),
    );
    const many = reader()(
      "Long",
      Array.from({ length: 500 }, (_, index) => button(`Row ${index}`)),
    );
    const shown = listRows(many.rows).split("\n");
    assert.strictEqual(shown.length, 301);
    assert.strictEqual(shown.at(-1), "… 200 more rows. Pass `find` to get to them.");
    const wide = reader()(
      "Wide",
      Array.from({ length: 100 }, (_, index) => edit(`Field ${index}`, "x".repeat(900))),
    );
    assert.isBelow(listRows(wide.rows).length, 21_000);
    assert.match(listRows(wide.rows), /… \d+ more rows\. Pass `find` to get to them\.$/u);
  });

  it("finds rows by any of several words, below what they sit in", () => {
    const item = (name: string): FakeControl => ({ role: "TreeItem", name, actions: ["select"] });
    const { rows } = reader()("Mail", [
      { ...item("Inbox"), children: [item("Report from Kim"), item("Lunch")] },
      button("Send"),
    ]);
    const found = findRows(rows, "report | SEND");
    assert.strictEqual(found.matches, 2);
    assert.strictEqual(
      listRows(found.rows),
      ["1 TreeItem Inbox", " 2 TreeItem Report from Kim", "4 Button Send"].join("\n"),
    );
    assert.deepStrictEqual(findRows(rows, " | "), { matches: 0, rows: [] });
  });

  it("finds what belongs to a row along with it", () => {
    const { rows } = reader()("Mail", [
      ...table(["Invoice", "Kim"], ["Lunch", "Lee"]),
      ...["Milk", "Bread"].flatMap((name) => [text(name), button("+"), button("-")]),
    ]);
    const found = findRows(rows, "lee|milk");
    assert.strictEqual(found.matches, 2);
    assert.strictEqual(
      listRows(found.rows),
      [
        "Table Mails",
        " Custom Row 1",
        "  4 Edit Subject = Lunch",
        "  5 DataItem From = Lee",
        "  6 Button Action = Delete",
        "Text Milk",
        "7 Button +",
        "8 Button -",
      ].join("\n"),
    );
    // A page with everything in it is no entry.
    const long = Array.from({ length: 30 }, (_, index) => button(`Key ${index}`));
    const page = { role: "ListItem", name: "Keys", actions: ["select"], children: long };
    const keys = reader()("Setup", [page]).rows;
    assert.strictEqual(findRows(keys, "Key 7").rows.length, 2);
  });
});

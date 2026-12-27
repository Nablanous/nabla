import { assert, describe, it } from "@effect/vitest";
import * as Result from "effect/Result";

import { button, edit, type FakeControl, text, windowState } from "./ComputerUse.testkit.ts";
import { windowRows } from "./windowRows.ts";
import { findByName, type NameUse } from "./windowTargets.ts";
import { numberRows } from "./windowUpdate.ts";

const rowsOf = (controls: ReadonlyArray<FakeControl>) => {
  let refs = 0;
  return numberRows([], windowRows(windowState("App", controls)), () => ++refs);
};
/** The number of the row that a name stands for, or why there is none. */
const find = (controls: ReadonlyArray<FakeControl>, name: string, use: NameUse = "press") => {
  const found = findByName(rowsOf(controls), name, use);
  return Result.isSuccess(found) ? found.success : found.failure.message;
};
const item = (name: string, children: ReadonlyArray<FakeControl> = []): FakeControl => ({
  role: "ListItem",
  name,
  actions: ["select"],
  children,
});

describe("findByName", () => {
  it("goes by all of a name, without the marks an app adds to it", () => {
    const controls = [
      button("&Save as (A)..."),
      button("Save"),
      button("저장(S)"),
      edit("Email *"),
    ];
    const names = ["save as", "SAVE", "저장", " email"];
    assert.deepStrictEqual(
      names.map((name) => find(controls, name)),
      [1, 2, 3, 4],
    );
    // A calculator has a key of that name, and everywhere else it is a number that came as text.
    assert.strictEqual(find([button("8"), button("7")], "7"), 2);
    assert.strictEqual(find(controls, "3"), 3);
  });

  it("takes a row by all that stands in the list, as an agent may copy it", () => {
    const paid: FakeControl = {
      role: "CheckBox",
      name: "Paid",
      selected: true,
      actions: ["toggle"],
    };
    const controls = [edit("Name"), button("Save"), paid, item("Kim", [button("Save")])];
    assert.strictEqual(find(controls, "Edit Name", "field"), 1);
    assert.strictEqual(find(controls, 'Edit "Name"'), 1);
    assert.strictEqual(find(controls, "checkbox Paid"), 3);
    assert.strictEqual(find(controls, "3 CheckBox Paid (checked)"), 3);
    // Two rows read the same, and only the number says which one it is.
    assert.include(find(controls, "Button Save"), "fits 2 things");
    assert.strictEqual(find(controls, "5 Button Save"), 5);
    assert.include(find(controls, "Edit Phone", "field"), "found no field");
  });

  it("does not press what is only close to a name", () => {
    assert.strictEqual(
      find([button("Delete all"), button("Undo")], "Delete"),
      'found nothing called "Delete". Close to it: 1 Button Delete all.',
    );
    const cancel: FakeControl = { ...button("Cancel subscription"), role: "Hyperlink" };
    assert.include(find([cancel], "Cancel"), "Close to it: 1 Link Cancel subscription.");
    // The number of a row that came as text is not the cell that begins with it.
    assert.strictEqual(find([item("2:30"), item("Late")], "2"), 2);
    const list = [item("Kim Minji, Invoice"), item("Lee, about Kim"), item("소금빵세트")];
    assert.strictEqual(find(list, "Kim"), 1);
    assert.strictEqual(
      find(list, "소금빵"),
      'found nothing called "소금빵". Close to it: 3 ListItem 소금빵세트.',
    );
    assert.strictEqual(find(list, "Park"), 'found nothing called "Park".');
  });

  it("tells the rows that share a name by what is around them", () => {
    const mails = ["Invoice", "Lunch"].map((mail) => item(mail, [button("Delete")]));
    assert.strictEqual(
      find(mails, "Delete"),
      'fits 2 things called "Delete". Use the number of one: 2 Button Delete in "Invoice"; 4 Button Delete in "Lunch".',
    );
    const [first, second] = mails;
    const locked = { ...button("Delete"), enabled: false };
    assert.strictEqual(find([{ ...first!, children: [locked] }, second!], "Delete"), 4);
  });

  it("goes by the text in a control, not by the text in a page or a field", () => {
    const card = item("App.Mail", [text("Kim"), text("Lunch")]);
    assert.strictEqual(find([item("App.Mail", [text("Lee")]), card], "Lunch"), 2);
    const page: FakeControl = { role: "Document", name: "Page", actions: ["text"] };
    assert.include(find([{ ...page, children: [text("Welcome")] }], "Welcome"), "found nothing");
    assert.include(find([edit("Name", "Kim")], "Kim"), "found nothing");
  });

  it("takes the text before a field without a name for its label", () => {
    const field = (id: string): FakeControl => ({ ...edit(""), id });
    const form = [text("Customer"), text("Name"), field("a1"), text("Phone:"), field("a2")];
    assert.strictEqual(find(form, "Name", "field"), 1);
    assert.strictEqual(find(form, "phone", "field"), 2);
    // Which of these labels belongs to which field is not said.
    const columns = [text("Name"), text("Phone"), field("a1"), field("a2")];
    assert.include(find(columns, "Phone", "field"), "found no field");
    assert.strictEqual(
      find([button("Save"), edit("Name")], "Save", "field"),
      'found no field called "Save". 1 Button Save takes no text: click it.',
    );
  });

  it("prefers what an open menu or list shows, a field to its column, and a dialog's own Close", () => {
    const entry = (name: string, children: ReadonlyArray<FakeControl> = []): FakeControl => ({
      role: "MenuItem",
      name,
      actions: ["invoke"],
      children,
    });
    assert.strictEqual(find([button("Open"), entry("File", [entry("Open")])], "Open"), 3);
    const combo: FakeControl = {
      role: "ComboBox",
      name: "Item",
      actions: ["set_value"],
      children: [edit("Item"), item("Bun")],
    };
    assert.strictEqual(find([combo, item("Bun")], "Bun"), 3);
    assert.strictEqual(find([combo], "Item", "field"), 1);
    const column: FakeControl = { role: "HeaderItem", name: "Item", actions: ["invoke"] };
    assert.strictEqual(find([column, edit("Item")], "Item"), 2);
    assert.include(find([column, button("Item")], "Item"), "fits 2 things");
    const titleBar: FakeControl = { role: "TitleBar", children: [button("Close")] };
    assert.strictEqual(find([button("Close"), titleBar], "Close"), 1);
    assert.strictEqual(find([titleBar], "Close"), 1);
  });
});

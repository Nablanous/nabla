import { assert, it } from "@effect/vitest";
import * as Result from "effect/Result";

import { pageLines } from "./pageLines.ts";
import { numberLines } from "./pageNumbers.ts";
import { findTarget, type TargetUse } from "./pageTargets.ts";
import { readPageTree } from "./pageTree.ts";

/** Finds things in a page by their names. The answer is their ref, or what is wrong. */
const finder = (tree: string) => {
  let last = 0;
  const list = numberLines([], pageLines(readPageTree(tree)), () => ++last);
  return (text: string, use: TargetUse = "click") => {
    const found = findTarget(list, text, use);
    return Result.isSuccess(found) ? found.success.ref : found.failure.message;
  };
};

it("finds what has the name, then text that only reads so", () => {
  const find = finder(`
- button "Save" [ref=e1] [box=0,0,50,20]
- button "Cart (2)" [ref=e2] [box=0,50,50,20]
- textbox "Search teas" [ref=e3] [box=0,100,50,20]
- generic [ref=e4] [cursor=pointer] [box=0,150,300,20]: Show more
- paragraph [ref=e5] [box=0,200,300,20]: Read the small print on page 2
- heading "Save money" [level=2] [ref=e6] [box=0,250,300,20]
- paragraph [ref=e7] [box=0,300,300,20]: Money back`);
  assert.strictEqual(find("save"), "e1");
  assert.strictEqual(find("Cart"), "e2");
  assert.strictEqual(find("Search"), "e3");
  assert.strictEqual(find("Show more"), "e4");
  assert.strictEqual(find("small print"), "e5");
  assert.strictEqual(find("Save  money"), "e6");
  // It is no name here, so it is the number.
  assert.strictEqual(find("2"), "e2");
  assert.strictEqual(find("Pay"), 'found nothing called "Pay".');
  assert.strictEqual(
    find("money"),
    'fits 2 things called "money". Give more of the text of one: "h2 Save money"; "Money back".',
  );
});

it("finds an item by all that stands in the list, as an agent may copy it", () => {
  const find = finder(`
- textbox "Name" [ref=e1] [box=0,0,50,20]
- button "Add" [ref=e2] [box=0,50,50,20]
- button "Add" [ref=e3] [box=0,100,50,20]
- checkbox "Gift" [checked] [ref=e4] [box=0,150,50,20]`);
  assert.strictEqual(find("textbox Name", "field"), "e1");
  assert.strictEqual(find('[1 textbox "Name"]', "field"), "e1");
  assert.strictEqual(find("checkbox Gift"), "e4");
  assert.include(find("button Add"), "fits 2 things");
  assert.strictEqual(find("[3 button Add]"), "e3");
});

it("does not click what is only close to a name", () => {
  const find = finder(`
- button "Delete all" [ref=e1] [box=0,0,50,20]
- paragraph [ref=e2] [box=0,50,300,20]: Delete your account below
- link "Cancel subscription" [ref=e3] [box=0,100,50,20]
- heading "More" [level=2] [ref=e4] [box=0,150,300,20]
- link "Oolong from the mountains of Fujian, picked in spring" [ref=e5] [box=0,200,300,20]
- radio "Express, by tomorrow" [ref=e6] [box=0,250,50,20]`);
  assert.strictEqual(
    find("Delete"),
    'found nothing called "Delete". Close to it: [1 button Delete all].',
  );
  assert.strictEqual(
    find("Cancel"),
    'found nothing called "Cancel". Close to it: [2 Cancel subscription].',
  );
  assert.strictEqual(find("Oolong from the mountains"), "e5");
  assert.strictEqual(find("Express"), "e6");
});

it("finds a field by its label, its example or the text before it", () => {
  const find = finder(`
- textbox "Full name *" [ref=e1] [box=0,0,50,20]
- textbox [ref=e2] [box=0,50,50,20]:
  - /placeholder: you@example.com
- paragraph [ref=e3] [box=0,100,300,20]: "Phone:"
- textbox [ref=e4] [box=0,150,50,20]
- checkbox "I agree" [ref=e5] [box=0,200,50,20]`);
  assert.strictEqual(find("full name", "field"), "e1");
  assert.strictEqual(find("you@example.com", "field"), "e2");
  assert.strictEqual(find("Phone", "field"), "e4");
  assert.strictEqual(
    find("name", "field"),
    'found no field called "name". Close to it: [1 textbox Full name *].',
  );
  assert.strictEqual(
    find("I agree", "field"),
    'found no field called "I agree". [4 checkbox I agree] takes no text: click it.',
  );
});

it("takes what a dialog shows before what is behind it, and what is usable first", () => {
  const find = finder(`
- button "Delete" [ref=e1] [box=0,0,50,20]
- button "Next" [disabled] [ref=e2] [box=0,50,50,20]
- button "Next" [ref=e3] [box=0,100,50,20]
- dialog "Sure?" [ref=e4] [box=0,150,300,100]:
  - button "Delete" [ref=e5] [box=0,200,50,20]
- link "Oolong" [ref=e6] [box=0,300,50,20]:
  - /url: /oolong
- link "Oolong" [ref=e7] [box=0,350,50,20]:
  - /url: /oolong`);
  assert.strictEqual(find("Delete"), "e5");
  assert.strictEqual(find("Next"), "e3");
  // Both lead to the same place.
  assert.strictEqual(find("Oolong"), "e6");
});

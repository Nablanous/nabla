import { assert, it } from "@effect/vitest";

import type { PageLine } from "./pageLines.ts";
import { listPage, type PageList } from "./pageList.ts";
import { item, line, makeReader, text } from "./pageList.testkit.ts";

const row = (ref: string, tea: string) => line([text(tea), item(ref, "Buy")]);
/** What the page shows in the end, after it showed the first of these. */
const after = (...pages: ReadonlyArray<ReadonlyArray<PageLine>>) => {
  const read = makeReader();
  return listPage(pages.reduce<PageList>((_, lines) => read(...lines), []));
};

it("keeps a number while the thing is there, and never gives it to another", () => {
  const save = (value: string) => line([item("e1", "Name", { value }), item("e2", "Undo")]);
  assert.strictEqual(after([save("")]), "[1 button Name] [2 button Undo]");
  assert.strictEqual(after([save("")], [save("Kim")]), "[1 button Name = Kim] [2 button Undo]");
  assert.strictEqual(after([save("")], [line([item("e2", "Redo")])]), "[2 button Redo]");
  assert.strictEqual(after([save("")], [], [save("")]), "[3 button Name] [4 button Undo]");
});

it("goes with a row when the page shows it in the elements of another", () => {
  const teas = [row("e1", "Oolong"), row("e2", "Sencha"), row("e3", "Hojicha")];
  const moved = "Sencha [2 button Buy]\nHojicha [3 button Buy]";
  assert.strictEqual(after(teas, [row("e1", "Sencha"), row("e2", "Hojicha")]), moved);
  // Also when the page drew all of them anew.
  assert.strictEqual(after(teas, [row("e7", "Sencha"), row("e8", "Hojicha")]), moved);
  assert.strictEqual(
    after(teas, [row("e1", "Sencha"), row("e2", "Hojicha"), row("e3", "Matcha")]),
    `${moved}\nMatcha [4 button Buy]`,
  );
});

it("knows a line without words of its own by the row it is in", () => {
  const card = (ref: string, tea: string, size: string) => [
    line([text(tea)]),
    line([text(size)]),
    line([item(ref, "Buy")]),
  ];
  assert.strictEqual(
    after(
      [...card("e1", "Oolong", "50 g"), ...card("e2", "Sencha", "50 g")],
      [...card("e1", "Sencha", "50 g"), ...card("e2", "Matcha", "50 g")],
    ),
    "Sencha\n50 g\n[2 button Buy]\nMatcha\n50 g\n[3 button Buy]",
  );
  assert.strictEqual(
    after(
      [...card("e1", "Oolong", "3 left"), ...card("e2", "Sencha", "5 left")],
      [...card("e1", "Oolong", "2 left"), ...card("e2", "Sencha", "5 left")],
    ),
    "Oolong\n2 left\n[1 button Buy]\nSencha\n5 left\n[2 button Buy]",
  );
  // The first card is another tea now, in the same elements.
  assert.strictEqual(
    after(
      [...card("e1", "Oolong", "50 g"), ...card("e2", "Sencha", "50 g")],
      [...card("e1", "Matcha", "50 g"), ...card("e2", "Sencha", "50 g")],
    ),
    "Matcha\n50 g\n[3 button Buy]\nSencha\n50 g\n[2 button Buy]",
  );
});

it("knows a thing again in a line that reads differently", () => {
  const cart = (ref: string, count: number, url?: string) =>
    line([text(`Cart ${count}`), item(ref, "Pay", { url })]);
  assert.strictEqual(after([cart("e1", 0)], [cart("e1", 1)]), "Cart 1 [1 button Pay]");
  // A new element is only known by where it leads.
  assert.strictEqual(after([cart("e1", 0)], [cart("e9", 1)]), "Cart 1 [2 button Pay]");
  assert.strictEqual(
    after([cart("e1", 0, "/pay")], [cart("e9", 1, "/pay")]),
    "Cart 1 [1 button Pay]",
  );
  assert.strictEqual(after([cart("e1", 0, "#")], [cart("e9", 1, "#")]), "Cart 1 [2 button Pay]");
});

it("gives new numbers when nothing says which of the same name it was", () => {
  const buy = (ref: string) => line([item(ref, "Buy")]);
  assert.strictEqual(after([buy("e1"), buy("e2")], [buy("e3")]), "[3 button Buy]");
  assert.strictEqual(
    after([row("e1", "Oolong"), row("e2", "Sencha")], [row("e7", "Matcha")]),
    "Matcha [3 button Buy]",
  );
  // All of it reads the same, so nothing moved.
  assert.strictEqual(
    after([buy("e1"), buy("e2")], [buy("e3"), buy("e4")]),
    "[1 button Buy]\n[2 button Buy]",
  );
});

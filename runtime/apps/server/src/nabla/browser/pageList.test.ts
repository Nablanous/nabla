import { assert, describe, it } from "@effect/vitest";

import { addressName, type PageLine } from "./pageLines.ts";
import { describeChanges, findLines, listPage } from "./pageList.ts";
import { item, line, makeReader, text } from "./pageList.testkit.ts";

describe("listPage", () => {
  it("cuts a long page into parts at its lines", () => {
    const read = makeReader();
    const list = read(
      ...Array.from({ length: 900 }, (_, index) => line([text(`Row ${index} of many rows`)])),
    );
    const first = listPage(list);
    assert.isBelow(Buffer.byteLength(first), 16_200);
    assert.match(first, /^Row 0 of many rows\n/u);
    assert.match(first, /\nPart 1 of 2\. Pass `part`: 2 for more, or `find`\.$/u);
    const second = listPage(list, 2);
    assert.match(second, /\nRow 899 of many rows\nPart 2 of 2\.$/u);
    const rows = `${first}\n${second}`.split("\n").filter((row) => row.startsWith("Row"));
    assert.lengthOf(rows, 900);
    assert.strictEqual(listPage(list, 99), second);
    assert.strictEqual(listPage([]), "The page is empty.");
  });

  it("cuts a line that is longer than a part", () => {
    const read = makeReader();
    const list = read(line([text("word ".repeat(5_000).trim())]));
    const words = [1, 2].flatMap((part) => listPage(list, part).match(/\bword\b/gu) ?? []);
    assert.lengthOf(words, 5_000);
  });
});

describe("findLines", () => {
  const read = makeReader();
  const list = read(
    line([text("Teas")], { kind: "h1" }),
    line([], { kind: "nav", title: "Pages" }),
    line([item("e1", "Oolong", { role: "link", url: "/oolong" })], { depth: 1 }),
    line([item("e2", "Sencha", { role: "link", url: "/sencha" })], { depth: 1 }),
    line([text("Prices")], { kind: "h2" }),
    line([text("Oolong costs 9 €")]),
  );

  it("shows the lines with a word below what they stand in, and where links go", () => {
    assert.strictEqual(
      findLines(list, "OOLONG"),
      `nav Pages:
h1 Teas
 [1 Oolong → /oolong]
h2 Prices
Oolong costs 9 €`,
    );
    assert.strictEqual(
      findLines(list, "costs | sencha"),
      `nav Pages:
h1 Teas
 [2 Sencha → /sencha]
h2 Prices
Oolong costs 9 €`,
    );
    assert.isUndefined(findLines(list, "matcha"));
    assert.isUndefined(findLines(list, " | "));
  });

  it("tells once where a link without a name goes", () => {
    const url = "/teas/oolong?from=home";
    const unnamed = item("e1", addressName(url), { role: "link", url });
    assert.strictEqual(
      findLines(makeReader()(line([unnamed])), "oolong"),
      "[1 → /teas/oolong?from=home]",
    );
  });

  it("tells of a long line only what matches in it", () => {
    const links = Array.from({ length: 80 }, (_, index) =>
      item(`e${index}`, `Article ${index}`, { role: "link", url: `/a/${index}` }),
    );
    assert.strictEqual(
      findLines(makeReader()(line(links)), "article 42"),
      "[43 Article 42 → /a/42]",
    );
  });
});

describe("describeChanges", () => {
  const changes = (before: ReadonlyArray<PageLine>, after: ReadonlyArray<PageLine>) => {
    const read = makeReader();
    return describeChanges(read(...before), read(...after));
  };
  const rest = Array.from({ length: 20 }, (_, index) => line([text(`Row ${index}`)]));

  it("tells what reads differently, what is new and what is gone", () => {
    const name = (value: string) => line([item("e1", "Name", { role: "textbox", value })]);
    assert.strictEqual(
      changes(
        [name(""), line([text("Cart 0")]), ...rest, line([item("e2", "Undo")])],
        [name("Kim"), line([text("Cart 1")]), ...rest, line([text("Saved")], { kind: "status" })],
      ),
      `~ [1 textbox Name = Kim]
~ Cart 1 (was Cart 0)
+ status: Saved
- [2 button Undo]`,
    );
    assert.strictEqual(changes(rest, rest), "");
  });

  it("does not call a thing gone that only moved to another line", () => {
    assert.strictEqual(
      changes(
        [line([item("e1", "Open"), item("e2", "Share")]), ...rest],
        [line([item("e1", "Open")]), line([item("e2", "Share")]), ...rest],
      ),
      "~ [1 button Open]\n+ [2 button Share]",
    );
  });

  it("leaves it to the whole page when most of it is new", () => {
    const other = Array.from({ length: 20 }, (_, index) => line([text(`Other ${index}`)]));
    assert.isUndefined(changes(rest, other));
  });
});

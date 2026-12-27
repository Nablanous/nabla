import { assert, it } from "@effect/vitest";

import { closeTo, nameFitter, pickByName } from "./nameFit.ts";

const itself = (text: string) => text;

it("takes a name for what is written, whatever its case, spaces and marks", () => {
  const same = [
    ["save", "Save"],
    ["파일이름", "파일 이름:"],
    ["Save as...", "&Save as (A)…"],
    ["저장", "저장(S)"],
    ["저장하기", "저장"],
    ["Email", "Email *"],
    ["Copy", "Copy\tCtrl+C"],
    ["굵게", "굵게 (Ctrl+B)"],
    ["Cart", "Cart (3)"],
    ["Cart (3)", "Cart"],
    ["Cart", "Cart 3"],
    ["달항아리", "달항아리 18,000원"],
    ["Next", "Next →"],
    ["Menu", "Menu (☰)"],
    ["R&D", "R&D"],
  ];
  for (const [name, text] of same) {
    assert.include(["whole", "said"], nameFitter(name!)(text!), `${name} for ${text}`);
  }
});

it("does not take what says more, or something else, for the same", () => {
  const others = [
    ["Delete", "Delete all", "begins"],
    ["Save", "Save & close", "begins"],
    ["Zoom", "Zoom +", "begins"],
    ["Kim", "Kim Minji, Invoice", "begins"],
    ["Delete", "Delete 3 older versions", "begins"],
    ["Delete all", "Delete", "near"],
    ["소금빵", "소금빵세트", "near"],
    ["Active", "Inactive", "near"],
    ["Room 101", "Room 102", "near"],
    ["T-shirt (M)", "T-shirt (L)", undefined],
    ["C", "C++", undefined],
    ["12", "12:30", undefined],
    ["1", "1,000", undefined],
    ["Room 1", "Room 1.5", "near"],
    ["*", "**", undefined],
    ["Pay", "", undefined],
  ] as const;
  for (const [name, text, fit] of others) {
    assert.strictEqual(nameFitter(name)(text), fit, `${name} for ${text}`);
  }
});

it("picks an option by its name, or by a beginning that no other has", () => {
  const countries = ["Japan", "Korea, North", "Korea, Republic of", "Inactive"];
  assert.strictEqual(pickByName(countries, "japan", itself), "Japan");
  assert.strictEqual(pickByName(countries, "Korea, Rep", itself), undefined);
  assert.strictEqual(pickByName(countries, "Korea", itself), undefined);
  assert.strictEqual(pickByName(countries, "korea, republic", itself), "Korea, Republic of");
  assert.strictEqual(pickByName(countries, "Active", itself), undefined);
  assert.strictEqual(pickByName(["1", "1"], "1", itself), "1");
  assert.strictEqual(pickByName(["Save as..."], "Save", itself), "Save as...");
  assert.strictEqual(pickByName(["Save as..."], "Save", itself, "command"), undefined);
});

it("puts what is closest to a name first", () => {
  const names = ["Delete all rows", "Undo", "Delete it", "Undelete"];
  assert.deepStrictEqual(
    closeTo(names, "Delete", (name) => [name]),
    ["Undelete", "Delete it", "Delete all rows"],
  );
});

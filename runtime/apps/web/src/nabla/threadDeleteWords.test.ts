import { expect, it } from "vite-plus/test";

import { deletedThreadNote } from "./threadDeleteWords";

it("explains what stays behind when deleting one thread", () => {
  expect(deletedThreadNote()).toBe(
    "You can't restore it. Its text stays in Nabla's data on the computer it ran on.",
  );
  expect(deletedThreadNote(1)).toBe(
    "You can't restore it. Its text stays in Nabla's data on the computer it ran on.",
  );
});

it("uses plural wording when deleting more than one thread", () => {
  expect(deletedThreadNote(2)).toBe(
    "You can't restore them. Their text stays in Nabla's data on the computers they ran on.",
  );
  expect(deletedThreadNote(5)).toBe(
    "You can't restore them. Their text stays in Nabla's data on the computers they ran on.",
  );
});

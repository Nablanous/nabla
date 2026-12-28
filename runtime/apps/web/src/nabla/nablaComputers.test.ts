import { expect, it } from "vite-plus/test";

import { readNablaComputers } from "./nablaComputers";

it("keeps the computers that name an engine, and nothing else of what Nabla says", () => {
  expect(
    readNablaComputers([
      { environmentId: "e-laptop", name: " Laptop ", online: true },
      { environmentId: null, name: "Not seen yet" },
      { environmentId: " ", name: "Blank" },
      { environmentId: "e-nameless", name: " " },
      { environmentId: "e-odd", name: 7 },
      null,
      "e-laptop",
    ]),
  ).toEqual([{ environmentId: "e-laptop", name: "Laptop" }]);
  for (const payload of [null, undefined, {}, "e-laptop"]) {
    expect(readNablaComputers(payload)).toEqual([]);
  }
});

import { assert, describe, it } from "@effect/vitest";

import { checkToolArguments } from "./argumentCheck.ts";

describe("tool argument check", () => {
  it("counts only the arguments' own keys as present", () => {
    for (const key of ["toString", "constructor", "__proto__"]) {
      assert.deepStrictEqual(checkToolArguments({ type: "object", required: [key] }, {}), [
        `arguments.${key}: required`,
      ]);
    }
    assert.deepStrictEqual(
      checkToolArguments({ type: "object", required: ["toString"] }, { toString: "x" }),
      [],
    );
  });
});

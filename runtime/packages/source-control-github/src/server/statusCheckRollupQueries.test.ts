// @effect-diagnostics nodeBuiltinImport:off -- Reads the generated query files as plain text.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";
import { describe, expect, it } from "vite-plus/test";

/** What each `statusCheckRollup{...}` of a generated query asks for, nested selections included. */
function rollupSelections(source: string): ReadonlyArray<string> {
  return source
    .split("statusCheckRollup{")
    .slice(1)
    .map((rest) => {
      let depth = 1;
      const end = [...rest].findIndex((char) => {
        if (char === "{") depth += 1;
        if (char === "}") depth -= 1;
        return depth === 0;
      });
      return rest.slice(0, end);
    });
}

describe("queries that read a commit's checks", () => {
  // Asked for `state` alone, GitHub answers SUCCESS for a commit whose checks still wait while
  // skipped ones of the same name stand beside them. Asked for `contexts` too, it says PENDING.
  it("ask for contexts wherever they ask for the state", () => {
    const asking = NodeFS.readdirSync(import.meta.dirname)
      .filter((name) => name.endsWith(".graphql.ts"))
      .flatMap((name) =>
        rollupSelections(NodeFS.readFileSync(NodePath.join(import.meta.dirname, name), "utf8")).map(
          (asked) => `${name}: ${asked}`,
        ),
      )
      .filter((asked) => /\bstate\b/u.test(asked));

    expect(asking.length).toBeGreaterThanOrEqual(3);
    expect(asking.filter((asked) => !/\bcontexts\b/u.test(asked))).toEqual([]);
  });
});

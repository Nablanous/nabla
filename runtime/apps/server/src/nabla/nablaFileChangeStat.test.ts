import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import { nablaFileChangeStat } from "./nablaFileChangeStat.ts";

type FileChange = Extract<OrchestrationV2TurnItem, { readonly type: "file_change" }>;
const CUT = "\n… cut";
const stat = (over: Partial<FileChange>) =>
  nablaFileChangeStat(
    { type: "file_change", status: "completed", fileName: "a.ts", ...over } as FileChange,
    CUT,
  );
const PATCH = [
  "--- a.ts",
  "+++ a.ts",
  "@@ -1,3 +1,4 @@",
  " one",
  "-two",
  "+2",
  "+2.5",
  " three",
  "@@ -40 +41,0 @@",
  "--- a removed comment",
  "\\ No newline at end of file",
].join("\n");

describe("how much an edit changed", () => {
  it("is counted from its patch, hunk by hunk", () => {
    expect(stat({ diffStr: PATCH })).toEqual({ additions: 2, deletions: 2 });
    expect(stat({ diffStr: PATCH.replaceAll("\n", "\r\n") })).toEqual({
      additions: 2,
      deletions: 2,
    });
  });

  it("is the whole file for one that was created or deleted", () => {
    const whole = (operation: string, diffStr: string) =>
      stat({ diffStr, changes: [{ operation, path: "a.ts" }] });
    expect(whole("add", "one\ntwo\n")).toEqual({ additions: 2, deletions: 0 });
    expect(whole("delete", "one\ntwo")).toEqual({ additions: 0, deletions: 2 });
    expect(whole("update", "one\ntwo")).toBeUndefined();
  });

  it("is not told when it is known already, or cannot be told right", () => {
    const changes = ["a.ts", "b.ts"].map((path) => ({ operation: "update", path }));
    for (const over of [
      {},
      { diffStr: "The file was updated" },
      { diffStr: PATCH, status: "failed" },
      { diffStr: PATCH, additions: 9 },
      { diffStr: PATCH, changes },
      { diffStr: `${PATCH}${CUT}` },
      { diffStr: PATCH.slice(0, PATCH.indexOf("+2.5")) },
    ] as const)
      expect(stat(over)).toBeUndefined();
  });
});

import { RunId } from "@nabla-engine/contracts";
import { expect, it } from "vite-plus/test";

import { ownChangedFiles } from "./ownChanges.logic";

const runId = RunId.make("run-1");
const files = ["style.css", "public/style.css", "public/shop.js", "docs/old.md"].map((path) => ({
  path,
}));
const wrote = (path: string, more: object = {}) => ({
  type: "file_change" as const,
  status: "completed" as const,
  runId,
  fileName: path,
  ...more,
});
const own = (...steps: Parameters<typeof ownChangedFiles>[1][number][]) =>
  ownChangedFiles(files, steps, runId).map((file) => file.path);

it("finds the files a chat's own tools wrote among the ones that changed in the folder", () => {
  expect(own(wrote("C:\\work\\Shop\\public\\style.css"))).toEqual(["public/style.css"]);
  expect(own(wrote("/work/shop/style.css"), wrote("public/shop.js"))).toEqual([
    "style.css",
    "public/shop.js",
  ]);
  const moved = { operation: "move", path: "/work/shop/docs/new.md", oldPath: "docs/old.md" };
  expect(own(wrote("several files", { changes: [moved] }))).toEqual(["docs/old.md"]);
});

it("does not take another turn's work, a refused change or a command for the chat's own", () => {
  expect(own(wrote("style.css", { runId: RunId.make("run-2") }))).toEqual([]);
  expect(own(wrote("style.css", { status: "failed" }))).toEqual([]);
  expect(own({ type: "command_execution", status: "completed", runId })).toEqual([]);
  expect(own(wrote("/work/shop/mystyle.css"))).toEqual([]);
});

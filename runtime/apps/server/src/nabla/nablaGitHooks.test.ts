// @effect-diagnostics nodeBuiltinImport:off - looks at the running program's own file.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

import { describe, expect, it } from "vite-plus/test";

import { NO_HOOKS_PATH, skipsGitHooks } from "./nablaGitHooks.ts";

describe("skipsGitHooks", () => {
  it.each([
    ["checkpoint index", ["-C", "/repo", "-c", "core.fsmonitor=false", "read-tree", "HEAD"]],
    ["checkpoint files", ["-C", "/repo", "-c", "core.safecrlf=false", "add", "-A", "--", "."]],
    ["checkpoint ref", ["-C", "/repo", "update-ref", "refs/nabla-engine/x", "HEAD"]],
    ["restored files", ["-C", "/repo", "restore", "--source", "x", "--worktree", "--", "."]],
    ["background fetch", ["--git-dir", "/repo/.git", "fetch", "--quiet", "--", "origin"]],
    ["background fetch, joined", ["--git-dir=/repo/.git", "fetch", "--quiet", "--", "origin"]],
    ["branch rename", ["branch", "-m", "--", "a", "b"]],
    ["worktree removal", ["worktree", "remove", "--force", "--", "/wt"]],
    ["porcelain diff", ["diff", "commit"]],
  ])("runs no hooks for the engine's own %s", (_, args) => {
    expect(skipsGitHooks(args)).toBe(true);
  });

  it.each([
    ["commit", ["-c", "commit.gpgSign=false", "commit", "-m", "add"]],
    ["push", ["push", "-u", "origin", "main"]],
    ["pull", ["pull", "--ff-only"]],
    ["branch switch", ["checkout", "main"]],
    ["new worktree", ["worktree", "add", "-b", "x", "--", "/wt", "HEAD"]],
    ["cached new worktree", ["hook", "run", "--ignore-missing", "post-checkout"]],
  ])("keeps a person's hooks for their %s", (_, args) => {
    expect(skipsGitHooks(args)).toBe(false);
  });

  // The commit wrapper calls the person's hooks from the folder this command names.
  it.each([[["rev-parse", "--git-path", "hooks"]], [["config", "--get", "core.hooksPath"]]])(
    "leaves the answer of %j alone",
    (args) => {
      expect(skipsGitHooks(args)).toBe(false);
    },
  );

  it("points Git below a file, where nobody can put a hook", () => {
    expect(NodePath.isAbsolute(NO_HOOKS_PATH)).toBe(true);
    expect(NodeFS.statSync(NO_HOOKS_PATH).isFile()).toBe(true);
  });
});

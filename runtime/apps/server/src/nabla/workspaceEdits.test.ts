// @effect-diagnostics nodeBuiltinImport:off - Effect's symlink makes no junctions.
import * as NodeFSP from "node:fs/promises";

import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";

import { editsStayInFolder } from "./workspaceEdits.ts";

const makeFolders = Effect.gen(function* () {
  const files = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const base = yield* files.makeTempDirectoryScoped({ prefix: "nabla-workspace-edits-" });
  const project = path.join(base, "project");
  const outside = path.join(base, "outside");
  yield* files.makeDirectory(path.join(project, "src"), { recursive: true });
  yield* files.makeDirectory(outside);
  yield* files.writeFileString(path.join(project, "src", "a.ts"), "export {};");
  yield* files.writeFileString(path.join(outside, "b.ts"), "export {};");
  const link = (target: string, at: string) =>
    Effect.promise(() => NodeFSP.symlink(target, at, "junction"));
  yield* link(outside, path.join(project, "linked"));
  yield* link(path.join(base, "gone"), path.join(project, "dangling"));
  yield* link(project, path.join(base, "other-name"));
  return { base, project, outside, in: (...parts: Array<string>) => path.join(project, ...parts) };
});

it.effect("takes files that lie in the folder, made or still to be made", () =>
  Effect.gen(function* () {
    const at = yield* makeFolders;
    const path = yield* Path.Path;
    const files = [at.in("src", "a.ts"), at.in("new", "deep", "c.ts"), "src/d.ts"];
    expect(yield* editsStayInFolder(at.project, files)).toBe(true);
    // The folder itself may be opened under another name.
    const otherName = path.join(at.base, "other-name");
    expect(yield* editsStayInFolder(otherName, [path.join(otherName, "src", "a.ts")])).toBe(true);
    expect(yield* editsStayInFolder(otherName, [at.in("src", "a.ts")])).toBe(true);
  }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
);

it.effect("leaves everything else to the person", () =>
  Effect.gen(function* () {
    const at = yield* makeFolders;
    const path = yield* Path.Path;
    const asked: Record<string, ReadonlyArray<string>> = {
      "no known file": [],
      "a file outside": [path.join(at.outside, "b.ts")],
      "a way out": ["../outside/b.ts"],
      "one file outside among others": [at.in("src", "a.ts"), path.join(at.outside, "b.ts")],
      "a folder that starts alike": [`${at.project}-2/a.ts`],
      "through a link that leads out": [at.in("linked", "b.ts")],
      "a new file through that link": [at.in("linked", "new", "c.ts")],
      "a link to nothing": [at.in("dangling", "c.ts")],
      "git's own files": [at.in(".git", "hooks", "pre-commit")],
      "git's file of a worktree": [at.in(".git")],
      "another case": [at.in(".GIT", "config")],
      "another spelling": [at.in(".git::$INDEX_ALLOCATION", "config")],
      "Codex's own settings": [at.in(".codex", "config.toml")],
      "an agent's skills": [at.in("sub", ".agents", "skills", "a", "SKILL.md")],
      "another computer": ["\\\\server\\share\\a.ts"],
      "the folder itself": [at.project],
    };
    for (const [what, files] of Object.entries(asked))
      expect(yield* editsStayInFolder(at.project, files), what).toBe(false);
    expect(yield* editsStayInFolder(null, [at.in("src", "a.ts")])).toBe(false);
    expect(yield* editsStayInFolder(path.join(at.base, "gone"), ["a.ts"])).toBe(false);
  }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
);

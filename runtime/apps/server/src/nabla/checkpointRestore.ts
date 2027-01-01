// @effect-diagnostics nodeBuiltinImport:off - Directory entries identify junctions without a stat per file.
import * as NodeFSP from "node:fs/promises";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";

import { VcsProcessExitError } from "@nabla-engine/contracts";
import * as VcsDriver from "../vcs/VcsDriver.ts";

const operation = "GitVcsDriver.checkpoints.restoreCheckpoint";
const rule = /(?:^|\/)\.gitignore$/i;
const nul = (entries: readonly string[]) => entries.join("\0") + "\0";

const restoreError = (cwd: string) =>
  new VcsProcessExitError({
    operation,
    command: "git restore",
    cwd,
    exitCode: 1,
    detail: "Could not safely prepare the checkpoint workspace.",
  });

// Git for Windows follows junctions. Inspect only directories containing a restore or clean
// candidate, starting from the workspace and never descending through a link.
const inspectFolders = Effect.fn("CheckpointRestore.inspectFolders")(function* (
  cwd: string,
  root: string,
  prefix: string,
  ref: string,
  entries: Iterable<string>,
  snapshot: ReadonlySet<string>,
) {
  const path = yield* Path.Path;
  const folders = new Set([prefix]);
  for (const entry of entries) {
    let end = entry.lastIndexOf("/");
    while (end >= prefix.length && !folders.has(entry.slice(0, end + 1))) {
      folders.add(entry.slice(0, end + 1));
      end = entry.lastIndexOf("/", end - 1);
    }
  }

  return yield* Effect.tryPromise({
    try: async () => {
      const keep: string[] = [];
      const detach: string[] = [];
      const extraRules: string[] = [];
      const newRules: string[] = [];
      // update-ref publishes the loose ref after capture. The commit date only has seconds.
      let published: Promise<number> | undefined;
      const newer = async (entry: string) => {
        published ??= NodeFSP.lstat(ref).then(
          (stat) => stat.mtimeMs,
          () => Infinity,
        );
        const stat = await NodeFSP.lstat(path.join(root, entry));
        return stat.birthtimeMs > 0 && stat.birthtimeMs > (await published);
      };
      const pending = [prefix];
      while (pending.length > 0) {
        await Promise.all(
          pending.splice(0, 32).map(async (folder) => {
            const contents = await NodeFSP.readdir(path.join(root, folder), {
              withFileTypes: true,
            });
            for (const item of contents) {
              const entry = folder + item.name;
              if (item.name.toLowerCase() === ".git") continue;
              if (item.isSymbolicLink()) {
                ((await newer(entry)) ? detach : keep).push(entry);
              } else if (item.isDirectory()) {
                if (folders.has(entry + "/")) pending.push(entry + "/");
              } else if (rule.test(entry) && !snapshot.has(entry)) {
                extraRules.push(entry);
                if (await newer(entry)) newRules.push(entry);
              }
            }
          }),
        );
      }
      return { keep, detach, extraRules, newRules };
    },
    catch: () => restoreError(cwd),
  });
});

export const prepareCheckpointRestore = Effect.fn("CheckpointRestore.prepare")(function* (
  execute: VcsDriver.VcsDriver["Service"]["execute"],
  input: VcsDriver.VcsRestoreCheckpointInput,
  commit: string,
  isCheckpoint: boolean,
  longPaths: readonly string[],
) {
  const { cwd } = input;
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const fail = () => restoreError(cwd);
  const list = (args: string[]) =>
    execute({
      operation,
      cwd,
      args: [...longPaths, ...args],
      maxOutputBytes: VcsDriver.CHECKPOINT_DIFF_MAX_OUTPUT_BYTES,
      outputMode: "error",
    }).pipe(
      Effect.flatMap((result) =>
        result.stdoutTruncated ||
        result.stdoutInvalidUtf8 ||
        result.stderr.includes("warning: could not open directory")
          ? Effect.fail(fail())
          : Effect.succeed(result.stdout),
      ),
    );
  const [location, tree, current, removed] = yield* Effect.all(
    [
      list([
        "rev-parse",
        "--show-toplevel",
        "--show-prefix",
        "--path-format=absolute",
        "--git-path",
        input.checkpointRef,
      ]),
      list(["ls-tree", "-r", "-z", "--name-only", "--full-tree", commit]),
      list([
        "ls-files",
        "--cached",
        "--others",
        "--exclude-standard",
        "--full-name",
        "-t",
        "-z",
        "--",
        ".",
      ]),
      // The first parent records what was tracked but already absent when the turn began.
      isCheckpoint
        ? list([
            "-c",
            "log.showSignature=false",
            "-c",
            "diff.relative=false",
            "log",
            "--no-walk",
            "--format=",
            "--first-parent",
            "-m",
            "--no-renames",
            "--name-only",
            "--diff-filter=D",
            "-z",
            commit,
            "--",
            ".",
          ])
        : Effect.succeed(""),
    ],
    { concurrency: "unbounded" },
  );
  const [root, prefix, ref, end] = location.split("\n");
  if (!root || prefix === undefined || !ref || end !== "") return yield* fail();

  const snapshot = new Set<string>();
  const rules: string[] = [];
  for (const entry of tree.split("\0")) {
    if (!entry) continue;
    if (entry.startsWith(prefix)) snapshot.add(entry);
    if (
      rule.test(entry) &&
      (entry.startsWith(prefix) || prefix.startsWith(entry.slice(0, entry.lastIndexOf("/") + 1)))
    )
      rules.push(entry);
  }
  let tracked = snapshot.size > 0;
  const indexed = new Set<string>();
  const additions = new Set<string>();
  for (const record of current.split("\0")) {
    if (!record) continue;
    const entry = record.slice(2);
    if (!entry.startsWith(prefix)) return yield* fail();
    if (record[0] !== "?") tracked = true;
    if (snapshot.has(entry) || entry.endsWith("/")) continue;
    additions.add(entry);
    if (record[0] !== "?") indexed.add(entry);
  }
  const deleted = removed.split("\0").filter(Boolean);
  const { keep, detach, extraRules, newRules } = yield* inspectFolders(
    cwd,
    root,
    prefix,
    ref,
    [...snapshot, ...additions, ...deleted],
    snapshot,
  );
  const links = [...keep, ...detach];
  const throughLink = (entry: string) =>
    links.some((link) => entry === link || entry.startsWith(link + "/"));
  const protectedLink = (entry: string) =>
    keep.some((link) => entry === link || entry.startsWith(link + "/"));
  const candidates = [...additions].filter((entry) => !throughLink(entry));
  const drop = new Set(
    deleted.filter(
      (entry) => entry.startsWith(prefix) && !throughLink(entry) && !snapshot.has(entry),
    ),
  );
  let cleanEnv: NodeJS.ProcessEnv = {};
  let unstage: string[] = [];

  // A clean in a subfolder still observes the parent's live rules. A new rule can even
  // hide itself from ls-files. Ask Git against just the checkpoint's rules in either case.
  if (candidates.length && (prefix || extraRules.length || indexed.size)) {
    const dir = yield* fs.makeTempDirectoryScoped().pipe(Effect.mapError(fail));
    const work = path.join(dir, "work");
    yield* fs.makeDirectory(work).pipe(Effect.mapError(fail));
    const env = { GIT_INDEX_FILE: path.join(dir, "index") };
    const scratch = (args: string[], stdin?: string) =>
      execute({
        operation,
        cwd: root,
        env,
        args: [
          ...longPaths,
          "-c",
          "core.splitIndex=false",
          "-c",
          "splitIndex.sharedIndexExpire=never",
          "-c",
          "core.sparseCheckout=false",
          ...args,
        ],
        ...(stdin === undefined ? {} : { stdin }),
      });
    yield* scratch(["read-tree", commit]);
    if (rules.length) {
      yield* scratch(
        [
          "checkout-index",
          "--ignore-skip-worktree-bits",
          "--prefix=" + work + "/",
          "-z",
          "--stdin",
        ],
        nul(rules),
      );
    }
    const stdin = nul(candidates);
    const ignored = yield* execute({
      operation,
      cwd: root,
      env,
      args: [...longPaths, "--work-tree=" + work, "check-ignore", "--no-index", "-z", "--stdin"],
      stdin,
      allowNonZeroExit: true,
      maxOutputBytes: Buffer.byteLength(stdin),
      outputMode: "error",
    });
    if (
      ignored.exitCode > 1 ||
      ignored.stdoutTruncated ||
      ignored.stdoutInvalidUtf8 ||
      ignored.stderr
    )
      return yield* fail();
    const preserve = ignored.stdout
      .split("\0")
      .filter((entry) => entry && !drop.has(entry) && !newRules.includes(entry));
    if (preserve.length) {
      // Mark names only in the disposable index, so every clean pass (including -dn)
      // skips them. No personal file contents enter the object store or the real index.
      yield* scratch(
        ["update-index", "-z", "--index-info"],
        preserve.map((entry) => "100644 " + commit + "\t" + entry + "\0").join(""),
      );
      cleanEnv = env;
      unstage = preserve.filter((entry) => indexed.has(entry));
    }
  }
  for (const entry of newRules) {
    // A rule can hide itself from clean even when it was force-added to the index.
    if (!additions.has(entry) || indexed.has(entry)) drop.add(entry);
  }

  const remove = Effect.tryPromise({
    try: async () => {
      for (const entry of detach) await NodeFSP.unlink(path.join(root, entry));
      for (const entry of drop) {
        const file = path.join(root, entry);
        const stat = await NodeFSP.lstat(file).catch((error: NodeJS.ErrnoException) => {
          if (error.code !== "ENOENT" && error.code !== "ENOTDIR") throw error;
          return undefined;
        });
        if (stat?.isFile()) await NodeFSP.unlink(file);
      }
    },
    catch: fail,
  });
  return {
    root,
    tracked,
    snapshot,
    protectedLink,
    hasFiles: [...snapshot].some((entry) => !protectedLink(entry)),
    exclusions: keep.map((entry) => ":(top,literal,exclude)" + entry),
    cleanEnv,
    remove,
    // A final mixed reset would re-track an ignored addition committed during this turn.
    unstage: unstage.length
      ? execute({
          operation,
          cwd: root,
          args: [...longPaths, "update-index", "--force-remove", "-z", "--stdin"],
          stdin: nul(unstage),
        }).pipe(Effect.asVoid)
      : Effect.void,
  };
});

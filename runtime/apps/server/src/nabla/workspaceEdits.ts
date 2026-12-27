// @effect-diagnostics nodeBuiltinImport:off - Effect's realPath keeps Windows short names.
import * as NodeFSP from "node:fs/promises";

import { isNetworkPath } from "@nabla-engine/shared/path";
import * as Effect from "effect/Effect";
import * as Path from "effect/Path";

import { isWithinRoot } from "../workspace/KnownWorkspaces.ts";

// What runs later hangs on these, so Codex's own workspace sandbox leaves them read-only too.
const GUARDED_FOLDERS = new Set([".git", ".codex", ".agents"]);
// `.git::$DATA`, `.git.` and `.git ` open `.git` on Windows.
const OTHER_SPELLING = /:|[. ]$/u;

/** Where a write to `file` lands: links followed, also when the file is still to be made. */
const landingPlace = async (path: Path.Path, file: string) => {
  const missing: Array<string> = [];
  for (let at = file; ; at = path.dirname(at)) {
    const real = await NodeFSP.realpath(at).catch(() => undefined);
    if (real !== undefined) return path.join(real, ...missing);
    const isBrokenLink = await NodeFSP.lstat(at).then(
      () => true,
      () => false,
    );
    if (isBrokenLink || path.dirname(at) === at) return undefined;
    missing.unshift(path.basename(at));
  }
};

/**
 * Whether every file of a change lies in the thread's folder, after links. Auto-accept edits
 * promises that files in the folder change without a question. Codex still asks for each patch where
 * it has no sandbox of its own, as on Windows, and the engine then answers for the person (Nabla
 * D845). Anything unclear is asked.
 */
export const editsStayInFolder = Effect.fn("nabla.editsStayInFolder")(function* (
  folder: string | null,
  files: ReadonlyArray<string>,
) {
  if (folder === null || files.length === 0) return false;
  // Before anything opens a path: Windows signs in to the computer it names.
  if ([folder, ...files].some(isNetworkPath)) return false;
  const path = yield* Path.Path;
  const root = yield* Effect.promise(() => NodeFSP.realpath(folder).catch(() => undefined));
  if (root === undefined) return false;
  for (const file of files) {
    const place = yield* Effect.promise(() => landingPlace(path, path.resolve(folder, file)));
    if (place === undefined || place === root || !isWithinRoot(path, place, root)) return false;
    const parts = path.relative(root, place).split(path.sep);
    if (parts.some((part) => GUARDED_FOLDERS.has(part.toLowerCase()) || OTHER_SPELLING.test(part)))
      return false;
  }
  return true;
});

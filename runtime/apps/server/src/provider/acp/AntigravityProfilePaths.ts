// @effect-diagnostics nodeBuiltinImport:off -- lstat proves no managed component is a link.
import * as NodeFS from "node:fs";
import * as NodeFSP from "node:fs/promises";
import * as NodePath from "node:path";
import { isNetworkPath, stripSlashPrefixedWindowsDrive } from "@nabla-engine/shared/path";

function managedEntry(info: NodeFS.Stats, file: boolean): boolean {
  return !info.isSymbolicLink() && (file ? info.isFile() : info.isDirectory());
}

/**
 * Proves a native runtime entry is at its literal path below the canonical profile: every
 * component exists with the expected type and none is a link. A link could point at another
 * child's transcript or another session's database under the same profile.
 */
export async function antigravityManagedPath(
  profileRoot: string,
  segments: ReadonlyArray<string>,
  kind: "file" | "directory",
): Promise<{ readonly path: string; readonly info: NodeFS.Stats } | undefined> {
  let current = profileRoot;
  let info: NodeFS.Stats | undefined;
  for (const [index, segment] of segments.entries()) {
    current = NodePath.join(current, segment);
    info = await NodeFSP.lstat(current).catch(() => undefined);
    const expectFile = kind === "file" && index === segments.length - 1;
    if (info === undefined || !managedEntry(info, expectFile)) {
      return undefined;
    }
  }
  if (info === undefined) return undefined;
  return (await NodeFSP.realpath(current).catch(() => undefined)) === current
    ? { path: current, info }
    : undefined;
}

/** Permission decisions are synchronous. Only touch paths built from the profile and verified names. */
export function antigravityToolDescriptions(
  profileDirectory: string,
  locations: ReadonlyArray<{ readonly path: string }>,
  inputPaths: ReadonlyArray<string>,
  tools: ReadonlySet<string>,
): boolean {
  if (
    !locations.length ||
    !NodePath.isAbsolute(profileDirectory) ||
    isNetworkPath(profileDirectory)
  ) {
    return false;
  }
  const folder = NodePath.join(profileDirectory, "antigravity-acp", "mcp", "nabla-engine");
  const local = (path: string) =>
    NodePath.sep === "\\" ? stripSlashPrefixedWindowsDrive(path).replaceAll("/", "\\") : path;
  const files = new Set<string>();
  for (const { path } of locations) {
    if (isNetworkPath(path)) return false;
    const file = local(path);
    const name = NodePath.basename(file);
    // Any other file here is not the CLI's description of a tool, and a person must be asked.
    const describes =
      name === "instructions.md" ||
      (name.endsWith(".json") && tools.has(name.slice(0, -".json".length)));
    if (!describes || file !== NodePath.join(folder, name)) return false;
    files.add(file);
  }
  if (inputPaths.some((path) => isNetworkPath(path) || !files.has(local(path)))) return false;

  try {
    // Check parents before following a link: a Windows junction can lead to a network share.
    let current = NodePath.parse(folder).root;
    for (const part of folder.slice(current.length).split(NodePath.sep)) {
      current = NodePath.join(current, part);
      if (!managedEntry(NodeFS.lstatSync(current), false)) return false;
    }
    for (const file of files) {
      const info = NodeFS.lstatSync(file);
      if (
        !managedEntry(info, true) ||
        info.nlink !== 1 ||
        NodeFS.realpathSync.native(file) !== file
      ) {
        return false;
      }
    }
    return true;
  } catch {
    return false;
  }
}

export const antigravityProfileRoot = (profileDirectory: string) =>
  NodeFSP.realpath(profileDirectory).catch(() => undefined);

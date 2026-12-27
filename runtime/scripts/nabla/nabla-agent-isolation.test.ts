// @effect-diagnostics nodeBuiltinImport:off - Reads this checkout's sources.
import * as NodeChildProcess from "node:child_process";
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";
import * as NodeURL from "node:url";

import { describe, expect, it } from "vite-plus/test";

// nabla-agent is not wired into the engine: its review is still open, so nothing outside the
// package may import it, depend on it, or start it by path.
const PACKAGE_NAME = "@nabla-engine/nabla-agent";
const PACKAGE_DIR = "packages/nabla-agent";
const SKIPPED_DIRS = new Set([".git", ".nabla-engine", ".vite-plus", "dist", "node_modules"]);
const CODE = /\.[cm]?[jt]sx?$/;
const QUOTED = /["'`]([^"'`\r\n]+)["'`]/g;

const repoRoot = NodeURL.fileURLToPath(new URL("../..", import.meta.url));
const thisFile = NodePath.relative(repoRoot, NodeURL.fileURLToPath(import.meta.url))
  .split(NodePath.sep)
  .join("/");

const isInPackage = (path: string) => path === PACKAGE_DIR || path.startsWith(`${PACKAGE_DIR}/`);

const reachesPackage = (specifier: string, importer: string) => {
  const value = specifier.replaceAll("\\", "/");
  if (value === PACKAGE_NAME || value.startsWith(`${PACKAGE_NAME}/`)) return true;
  if (value.split("/").some((_, index, parts) => isInPackage(parts.slice(index).join("/")))) {
    return true;
  }
  if (!value.startsWith(".")) return false;
  return isInPackage(NodePath.posix.join(NodePath.posix.dirname(importer), value));
};

const isChecked = (path: string) =>
  (CODE.test(path) || NodePath.posix.basename(path) === "package.json") &&
  path !== thisFile &&
  !isInPackage(path);

const walkedFiles = (dir = ""): Array<string> =>
  NodeFS.readdirSync(NodePath.join(repoRoot, dir), { withFileTypes: true }).flatMap((entry) => {
    const path = dir === "" ? entry.name : `${dir}/${entry.name}`;
    if (entry.isDirectory()) {
      return SKIPPED_DIRS.has(entry.name) || isInPackage(path) ? [] : walkedFiles(path);
    }
    return entry.isFile() && isChecked(path) ? [path] : [];
  });

// Tracked files only: a test run leaves short-lived files in the tree (bundled configs, temp
// scripts) that name the package without being part of the source. Without git, walk the tree.
const checkedFiles = (): Array<string> => {
  const listed = NodeChildProcess.spawnSync("git", ["ls-files", "-z"], {
    cwd: repoRoot,
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
  });
  if (listed.status !== 0 || typeof listed.stdout !== "string") return walkedFiles();
  return listed.stdout
    .split("\0")
    .filter((path) => path !== "" && isChecked(path))
    .filter((path) => NodeFS.existsSync(NodePath.join(repoRoot, path)));
};

const findings = (path: string, text: string) =>
  Array.from(text.includes("nabla-agent") ? text.matchAll(QUOTED) : [], (match) => match[1] ?? "")
    .filter((specifier) => reachesPackage(specifier, path))
    .map((specifier) => `${path}: ${specifier}`);

describe("nabla-agent isolation", () => {
  it("recognizes every way a file can reach the package", () => {
    const importer = "apps/server/src/provider/x.ts";
    expect(reachesPackage(PACKAGE_NAME, importer)).toBe(true);
    expect(reachesPackage(`${PACKAGE_NAME}/src/server.ts`, importer)).toBe(true);
    expect(reachesPackage("../../../../packages/nabla-agent/src/loop.ts", importer)).toBe(true);
    expect(reachesPackage("packages/nabla-agent/src/bin.ts", importer)).toBe(true);
    expect(reachesPackage("C:\\x\\runtime\\packages\\nabla-agent\\src\\bin.ts", importer)).toBe(
      true,
    );
    expect(reachesPackage("../nabla-agent/src/loop.ts", "packages/effect-acp/x.ts")).toBe(true);
    expect(reachesPackage("../nabla-agent/src/loop.ts", "packages/effect-acp/src/x.ts")).toBe(
      false,
    );
    expect(reachesPackage("@nabla-engine/nabla-agents", importer)).toBe(false);
    expect(reachesPackage("nabla-agent-refused", importer)).toBe(false);
    expect(reachesPackage("@nabla-engine/client-runtime/state/nabla-agents", importer)).toBe(false);
    expect(findings("apps/server/a.ts", `import { x } from "${PACKAGE_NAME}";`)).toEqual([
      `apps/server/a.ts: ${PACKAGE_NAME}`,
    ]);
  });

  it("is imported, depended on, or started by no other file in the tree", () => {
    const files = checkedFiles();
    expect(files).toContain("apps/server/package.json");
    expect(files.some(isInPackage)).toBe(false);
    const found = files.flatMap((path) =>
      findings(path, NodeFS.readFileSync(NodePath.join(repoRoot, path), "utf8")),
    );
    expect(found).toEqual([]);
  });
});

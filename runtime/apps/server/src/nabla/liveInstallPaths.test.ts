// @effect-diagnostics nodeBuiltinImport:off - scans the shipped source tree on disk.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

import { describe, expect, it } from "vite-plus/test";

const REPO_ROOT = NodePath.resolve(import.meta.dirname, "../../../..");

/** The engine server, web client and every package they load, as source. */
function shippedRoots(): ReadonlyArray<string> {
  const packages = NodeFS.readdirSync(NodePath.join(REPO_ROOT, "packages"), { withFileTypes: true })
    .filter(
      (entry) =>
        entry.isDirectory() &&
        NodeFS.existsSync(NodePath.join(REPO_ROOT, "packages", entry.name, "src")),
    )
    .map((entry) => `packages/${entry.name}/src`);
  return ["apps/server/src", "apps/web/src", ...packages];
}

/**
 * A folder the live T3 Code install also uses, named in a home, cache or temp path: `~/.t3`, a
 * `~/.<tool>-t3` shadow home, `$HOME/.t3` in a script, or a path joined with `.t3` or `t3code`.
 * Temp folders made with a random suffix (`makeTempDirectory`) cannot collide and are not listed.
 */
const LIVE_INSTALL_PATHS = [
  /~[\\/]\.[\w-]*t3\b/,
  /\$HOME\/\.t3\b/,
  /\bjoin\([^()]*["'](?:\.t3|t3code|\.t3code)["']/,
];

/** Deliberate exceptions, by file, with the reason. */
const ALLOWED: Readonly<Record<string, string>> = {};

const SOURCE_FILE = /\.tsx?$/;
const SKIPPED = /(?:^|\/)(?:node_modules|__fixtures__|fixtures|test)\/|\.test\.tsx?$/;

describe("live-install paths", () => {
  it("names no folder of the live install in a home, cache or temp path", () => {
    const offenders = new Set<string>();
    for (const root of shippedRoots()) {
      for (const entry of NodeFS.readdirSync(NodePath.join(REPO_ROOT, root), {
        recursive: true,
        encoding: "utf8",
      })) {
        const file = `${root}/${entry.replaceAll("\\", "/")}`;
        if (!SOURCE_FILE.test(file) || SKIPPED.test(file)) continue;
        const contents = NodeFS.readFileSync(NodePath.join(REPO_ROOT, file), "utf8");
        if (LIVE_INSTALL_PATHS.some((pattern) => pattern.test(contents))) offenders.add(file);
      }
    }
    // An exception that no longer matches is stale and must go too.
    expect([...offenders].toSorted()).toEqual(Object.keys(ALLOWED).toSorted());
  });
});

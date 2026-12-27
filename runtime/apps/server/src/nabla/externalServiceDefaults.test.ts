// @effect-diagnostics nodeBuiltinImport:off - scans the shipped source tree on disk.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

import { describe, expect, it } from "vite-plus/test";

const REPO_ROOT = NodePath.resolve(import.meta.dirname, "../../../..");

// Everything the engine server and web client ship, as source.
const SHIPPED_ROOTS = [
  "apps/server/src",
  "apps/web/src",
  "apps/web/public",
  "apps/web/index.html",
  "apps/web/vite.config.ts",
  "packages/shared/src",
  "packages/client-runtime/src",
  "packages/contracts/src",
];

const NABLAENGINE_SERVICES = [
  /ingest\.t3\.codes/,
  /app\.t3\.codes/,
  /raw\.githubusercontent\.com\/pingdotgg/,
];

/** Deliberate exceptions, by file, with the reason. */
const ALLOWED: Readonly<Record<string, string>> = {};

const TEXT_FILE = /\.(?:[cm]?[jt]sx?|json|html|css|webmanifest|md)$/;
const SKIPPED =
  /(?:^|\/)(?:node_modules|__fixtures__|testFixtures|fixtures|test|__screenshots__)\/|\.test\.[cm]?[jt]sx?$/;

function shippedFiles(): ReadonlyArray<string> {
  const files: Array<string> = [];
  for (const root of SHIPPED_ROOTS) {
    const absolute = NodePath.join(REPO_ROOT, root);
    if (!NodeFS.existsSync(absolute)) continue;
    const entries = NodeFS.statSync(absolute).isDirectory()
      ? NodeFS.readdirSync(absolute, { recursive: true, encoding: "utf8" }).map((entry) =>
          NodePath.join(root, entry),
        )
      : [root];
    for (const entry of entries) {
      const relative = entry.replaceAll("\\", "/");
      if (!TEXT_FILE.test(relative) || SKIPPED.test(relative)) continue;
      if (NodeFS.statSync(NodePath.join(REPO_ROOT, relative)).isFile()) files.push(relative);
    }
  }
  return files;
}

describe("external service defaults", () => {
  it("leaves no Nabla analytics, hosted app or raw-GitHub default in shipped code", () => {
    const offenders = shippedFiles().filter((file) => {
      const contents = NodeFS.readFileSync(NodePath.join(REPO_ROOT, file), "utf8");
      return NABLAENGINE_SERVICES.some((pattern) => pattern.test(contents));
    });
    // An exception that no longer matches is stale and must go too.
    expect(offenders.toSorted()).toEqual(Object.keys(ALLOWED).toSorted());
  });
});

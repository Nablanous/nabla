// @effect-diagnostics nodeBuiltinImport:off - Reads the recipe's files from this checkout.
import * as NodeCrypto from "node:crypto";
import * as NodeFS from "node:fs";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import * as NodeURL from "node:url";
import * as NodeZlib from "node:zlib";

import { describe, expect, it } from "vite-plus/test";

import {
  applyRewrite,
  buildFindings,
  bundleKeptFindings,
  decodedLayerFiles,
  installedKeptFindings,
  isLeftOut,
  keptFindings,
  leftOutPaths,
  lockfileFindings,
  manifestFindings,
  matchesPackage,
  pnpmStoreEntryName,
  preconditionFindings,
  readRecipe,
  removeDependency,
  runPreconditionRuntimeTests,
} from "./public-tree.ts";
import { archiveProblems, sourceArchive } from "./liberation-source.ts";

const repoRoot = NodeURL.fileURLToPath(new URL("../..", import.meta.url));
const recipe = readRecipe();
const exists = (path: string) => NodeFS.existsSync(NodePath.join(repoRoot, ...path.split("/")));

describe("public tree recipe", () => {
  it("leaves out folders by prefix and files by exact path", () => {
    const leftOut = ["apps/web/src/components/device/models/", "patches/x.patch"];
    expect(isLeftOut("apps/web/src/components/device/models/iphone-duo.glb", leftOut)).toBe(true);
    expect(isLeftOut("apps/web/src/components/device/modelsX/a.glb", leftOut)).toBe(false);
    expect(isLeftOut("patches/x.patch", leftOut)).toBe(true);
    expect(isLeftOut("patches/x.patch.orig", leftOut)).toBe(false);
  });

  it("matches package names and prefixes", () => {
    expect(matchesPackage("@cursor/sdk", ["@cursor/sdk", "@cursor/sdk-*"])).toBe(true);
    expect(matchesPackage("@cursor/sdk-win32-x64", ["@cursor/sdk-*"])).toBe(true);
    expect(matchesPackage("@cursor/sdkx", ["@cursor/sdk"])).toBe(false);
    expect(pnpmStoreEntryName("@cursor+sdk@1.3.1_patch_hash=ab")).toBe("@cursor/sdk");
    expect(pnpmStoreEntryName("@cursor+sdk-win32-x64@1.3.1")).toBe("@cursor/sdk-win32-x64");
    expect(pnpmStoreEntryName("heic-to@1.5.2")).toBe("heic-to");
  });

  it("removes one dependency and keeps the rest of the manifest byte for byte", () => {
    const manifest =
      '{\n  "dependencies": {\n    "a": "1",\n    "b": "2"\n  },\n  "x": [1, 2]\n}\n';
    expect(removeDependency(manifest, "dependencies", "a")).toBe(
      '{\n  "dependencies": {\n    "b": "2"\n  },\n  "x": [1, 2]\n}\n',
    );
    expect(removeDependency(manifest, "dependencies", "b")).toBe(
      '{\n  "dependencies": {\n    "a": "1"\n  },\n  "x": [1, 2]\n}\n',
    );
    expect(() => removeDependency(manifest, "dependencies", "c")).toThrow("no dependencies.c");
  });

  it("refuses a rewrite whose text is missing or repeated", () => {
    const rewrite = { path: "f", from: "a\n", to: "b\n" };
    expect(applyRewrite("x\na\ny\n", rewrite)).toBe("x\nb\ny\n");
    expect(() => applyRewrite("x\n", rewrite)).toThrow("0 times");
    expect(() => applyRewrite("a\na\n", rewrite)).toThrow("2 times");
  });

  it("finds a left-out package anywhere in a lockfile and in manifests", () => {
    const lockfile = [
      "importers:",
      "  apps/server:",
      "    dependencies:",
      "      '@cursor/sdk':",
      "        specifier: 1.3.1",
      "packages:",
      "  heic-to@1.5.2:",
      "  '@cursor/sdk-win32-x64@1.3.1':",
      "snapshots:",
      "  '@cursor/sdk@1.3.1(patch_hash=ab)':",
      "    optionalDependencies:",
      "      '@cursor/sdk-linux-x64': 1.3.1",
      "  zod@4.6.7: {}",
    ].join("\n");
    expect(lockfileFindings(lockfile, ["@cursor/sdk", "@cursor/sdk-*", "heic-to"])).toHaveLength(5);
    expect(lockfileFindings("packages:\n  zod@4.6.7:\n", ["heic-to"])).toEqual([]);
    expect(
      manifestFindings(
        [{ path: "p/package.json", text: '{"devDependencies":{"heic-to":"1"}}' }],
        ["heic-to"],
      ),
    ).toEqual(["p/package.json: devDependencies.heic-to"]);
  });

  it("finds a left-out item in built files by name, by marker and by bytes", () => {
    const file = (path: string, text: string) => ({
      path,
      size: Buffer.byteLength(text),
      read: () => Buffer.from(text),
    });
    const findings = buildFindings(
      [
        file("assets/heic-to-abc.js", "x"),
        file("assets/main.js", "uses libheif"),
        file("assets/renamed.bin", "model bytes"),
        file("assets/ok.js", "fine"),
      ],
      [
        {
          id: "item",
          fileNames: ["heic-to-*.js"],
          contents: ["libheif"],
          hashes: [
            {
              sha256: NodeCrypto.createHash("sha256").update("model bytes").digest("hex"),
              size: Buffer.byteLength("model bytes"),
              from: "models/a.glb",
            },
          ],
        },
      ],
    );
    expect(findings).toEqual([
      "item: assets/heic-to-abc.js (name heic-to-*.js)",
      'item: assets/main.js (holds "libheif")',
      "item: assets/renamed.bin (same bytes as models/a.glb)",
    ]);
  });

  it("checks a layer's Brotli-stored files by the name and bytes they decode to", () => {
    const encoded = (path: string, text: string) => {
      const bytes = NodeZlib.brotliCompressSync(Buffer.from(text));
      return { path, size: bytes.byteLength, read: () => bytes };
    };
    const decoded = decodedLayerFiles([
      encoded("client/assets/heic-to-abc.js.br", "x"),
      encoded("client/assets/main-a1.js.br", "uses libde265"),
      encoded("client/assets/ok-a1.js.br", "fine"),
    ]);
    expect(decoded.map((file) => [file.path, file.size])).toEqual([
      ["client/assets/heic-to-abc.js", 1],
      ["client/assets/main-a1.js", 13],
      ["client/assets/ok-a1.js", 4],
    ]);
    expect(
      buildFindings(decoded, [
        { id: "heic", fileNames: ["heic-to-*.js"], contents: ["libde265"], hashes: [] },
      ]),
    ).toEqual([
      "heic: client/assets/heic-to-abc.js (name heic-to-*.js)",
      'heic: client/assets/main-a1.js (holds "libde265")',
    ]);
  });

  it("requires every kept file's bytes in a build and flags an altered copy by name", () => {
    const file = (path: string, text: string) => ({
      path,
      size: Buffer.byteLength(text),
      read: () => Buffer.from(text),
    });
    const hash = (text: string) => NodeCrypto.createHash("sha256").update(text).digest("hex");
    const kept = [
      {
        id: "fonts",
        title: "fonts",
        files: [
          { path: "pdfjs/LiberationSans-Regular.ttf", size: 5, sha256: hash("gpl-r") },
          { path: "pdfjs/LICENSE_LIBERATION", size: 7, sha256: hash("licence") },
        ],
        fontNames: ["Liberation*.ttf"],
        oflBytes: [hash("ofl")],
      },
    ];
    const shipped = [
      file("assets/LiberationSans-Regular-Ab.ttf", "gpl-r"),
      file("assets/LICENSE_LIBERATION-Cd", "licence"),
      file("assets/LiberationSans-Regular-Ef.ttf", "ofl"),
      file("assets/Inter-Regular.ttf", "other"),
    ];
    expect(keptFindings(shipped, kept, true)).toEqual([]);
    const subset = file("assets/LiberationSans-Regular-Gh.ttf", "gpl-s");
    expect(keptFindings([subset, ...shipped.slice(1)], kept, true)).toEqual([
      "fonts: assets/LiberationSans-Regular-Gh.ttf (a Liberation*.ttf file that is neither the unmodified copy the recipe keeps nor an allowed OFL face)",
      `fonts: no file has the bytes of pdfjs/LiberationSans-Regular.ttf (5 B, sha256 ${hash("gpl-r")})`,
    ]);
    // The source tree need not hold them, but a file named like them there must still be a kept copy.
    expect(keptFindings([subset], kept, false)).toHaveLength(1);
    expect(keptFindings([], kept, false)).toEqual([]);
  });

  it("checks a built web bundle's kept files from its folder, reading a .br as the file it decodes to", () => {
    const hash = (text: string) => NodeCrypto.createHash("sha256").update(text).digest("hex");
    const kept = [
      {
        id: "fonts",
        title: "fonts",
        files: [
          { path: "pdfjs/LiberationSans-Regular.ttf", size: 5, sha256: hash("gpl-r") },
          { path: "pdfjs/LICENSE_LIBERATION", size: 7, sha256: hash("licence") },
        ],
        fontNames: ["Liberation*.ttf"],
        oflBytes: [],
      },
    ];
    const dir = NodeFS.mkdtempSync(NodePath.join(NodeOS.tmpdir(), "nabla-bundle-kept-"));
    const put = (rel: string, bytes: Buffer | string) => {
      NodeFS.mkdirSync(NodePath.dirname(NodePath.join(dir, rel)), { recursive: true });
      NodeFS.writeFileSync(NodePath.join(dir, rel), bytes);
    };
    try {
      put(
        "assets/LiberationSans-Regular-Ab.ttf.br",
        NodeZlib.brotliCompressSync(Buffer.from("gpl-r")),
      );
      put("assets/LICENSE_LIBERATION-Cd", "licence");
      put("index.html", "<!doctype html>");
      expect(bundleKeptFindings(dir, kept)).toEqual([]);
      put("assets/LICENSE_LIBERATION-Cd", "licenc3");
      put(
        "assets/LiberationSans-Regular-Ab.ttf.br",
        NodeZlib.brotliCompressSync(Buffer.from("gpl-s")),
      );
      expect(bundleKeptFindings(dir, kept)).toEqual([
        "fonts: assets/LiberationSans-Regular-Ab.ttf (a Liberation*.ttf file that is neither the unmodified copy the recipe keeps nor an allowed OFL face)",
        `fonts: no file has the bytes of pdfjs/LiberationSans-Regular.ttf (5 B, sha256 ${hash("gpl-r")})`,
        `fonts: no file has the bytes of pdfjs/LICENSE_LIBERATION (7 B, sha256 ${hash("licence")})`,
      ]);
    } finally {
      NodeFS.rmSync(dir, { recursive: true, force: true });
    }
  });

  it("keeps pdfjs-dist's own Liberation Sans bytes and allows the installed OFL faces besides", () => {
    const kept = recipe.kept ?? [];
    const item = kept.find((entry) => entry.id === "pdfjs-liberation-fonts");
    expect(item?.files.map((file) => NodePath.posix.basename(file.path)).sort()).toEqual([
      "LICENSE_LIBERATION",
      "LiberationSans-Bold.ttf",
      "LiberationSans-BoldItalic.ttf",
      "LiberationSans-Italic.ttf",
      "LiberationSans-Regular.ttf",
    ]);
    expect(installedKeptFindings(repoRoot, kept)).toEqual([]);
    const assets = NodePath.join(
      NodeFS.realpathSync(NodePath.join(repoRoot, "apps/web/node_modules/@betteroffice/fonts")),
      "assets",
    );
    const installed = NodeFS.readdirSync(assets)
      .filter((name) => /^Liberation.*.ttf$/u.test(name))
      .map((name) =>
        NodeCrypto.createHash("sha256")
          .update(NodeFS.readFileSync(NodePath.join(assets, name)))
          .digest("hex"),
      );
    expect(installed).toHaveLength(12);
    expect([...(item?.oflBytes ?? [])].sort()).toEqual([...installed].sort());
    const leftOut = recipe.items.flatMap((entry) => entry.build.files.map((file) => file.sha256));
    for (const file of item?.files ?? []) expect(leftOut, file.path).not.toContain(file.sha256);
    expect(recipe.items.map((entry) => entry.id)).not.toContain("pdfjs-liberation-fonts");
  });

  it("checks the font source archive by size and SHA-1", () => {
    const archive = sourceArchive();
    expect(archive).toMatchObject({
      file: "fonts-liberation_1.07.4.orig.tar.gz",
      size: 2_937_949,
      sha1: "4201f3b77fd61608088f96aab9f2dd28388c8e55",
    });
    expect(archive.urls[0]).toMatch(/^https:\/\/deb\.debian\.org\/debian\/pool\//u);
    const bytes = Buffer.from("not the archive");
    expect(archiveProblems(bytes, archive)).toHaveLength(2);
    const fake = {
      ...archive,
      size: bytes.length,
      sha1: NodeCrypto.createHash("sha1").update(bytes).digest("hex"),
    };
    expect(archiveProblems(bytes, fake)).toEqual([]);
  });

  it("refuses a source commit without the login-read gate unless a test waives it", () => {
    const readRepoFile = (path: string) => {
      const full = NodePath.join(repoRoot, ...path.split("/"));
      return NodeFS.existsSync(full) ? NodeFS.readFileSync(full, "utf8") : undefined;
    };
    expect(preconditionFindings(recipe, readRepoFile)).toEqual([]);

    const withIdentify = (identifyText: string) => (path: string) =>
      path === "apps/server/src/telemetry/Identify.ts"
        ? identifyText
        : path === "apps/server/src/nabla/telemetryLoginReads.test.ts"
          ? "getTelemetryIdentityForHome"
          : "export const providerLoginReadsAllowed = () => true; providerLoginReadsAllowed()";

    // Leaving only the import (without the guard call) must fail.
    const importOnly = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        'read(".codex", ".claude.json");',
    );
    expect(preconditionFindings(recipe, importOnly)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts lacks "if (!providerLoginReadsAllowed())"',
    ]);
    expect(preconditionFindings(recipe, importOnly, ["telemetry-identity-login-reads"])).toEqual(
      [],
    );

    // Commenting out the guard call must fail.
    const commentedOut = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "// if (!providerLoginReadsAllowed()) return;\n" +
        'read(".codex", ".claude.json");',
    );
    expect(preconditionFindings(recipe, commentedOut)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts lacks "if (!providerLoginReadsAllowed())"',
    ]);

    // Placing the guard after reading either login file must fail.
    const guardAfterRead = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function readLogins() {\n" +
        '  read(".codex");\n' +
        "  if (!providerLoginReadsAllowed()) return;\n" +
        '  read(".claude.json");\n' +
        "}",
    );
    expect(preconditionFindings(recipe, guardAfterRead)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts checks "if (!providerLoginReadsAllowed())" only after ".codex"',
    ]);

    // Spoofing the guard inside a string literal must fail.
    const stringSpoof = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function readLogins() {\n" +
        '  const fake = "if (!providerLoginReadsAllowed()) return;";\n' +
        '  read(".codex", ".claude.json", fake);\n' +
        "}",
    );
    expect(preconditionFindings(recipe, stringSpoof)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts lacks "if (!providerLoginReadsAllowed())"',
    ]);

    // A guard branch that does not unconditionally exit must fail.
    const nonExitingGuard = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function readLogins() {\n" +
        "  if (!providerLoginReadsAllowed()) { log('disabled'); }\n" +
        '  read(".codex", ".claude.json");\n' +
        "}",
    );
    expect(preconditionFindings(recipe, nonExitingGuard)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts lacks "if (!providerLoginReadsAllowed())"',
    ]);

    // A dead conditional wrapping the guard must not count as dominating the read.
    const deadWrapper = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function readLogins() {\n" +
        "  if (false) { if (!providerLoginReadsAllowed()) return; }\n" +
        '  read(".codex", ".claude.json");\n' +
        "}",
    );
    expect(preconditionFindings(recipe, deadWrapper)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts checks "if (!providerLoginReadsAllowed())" only after ".codex"',
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts checks "if (!providerLoginReadsAllowed())" only after ".claude.json"',
    ]);

    // A guard in a different function does not protect an unguarded reader function.
    const wrongFunction = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function decoy() { if (!providerLoginReadsAllowed()) return; }\n" +
        'function readLogins() { read(".codex", ".claude.json"); }',
    );
    expect(preconditionFindings(recipe, wrongFunction)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts checks "if (!providerLoginReadsAllowed())" only after ".codex"',
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts checks "if (!providerLoginReadsAllowed())" only after ".claude.json"',
    ]);

    // Guarding only one of the two login markers must still fail for the unguarded one.
    const partialGuard = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        'function readCodex() { if (!providerLoginReadsAllowed()) return; read(".codex"); }\n' +
        'function readClaude() { read(".claude.json"); }',
    );
    expect(preconditionFindings(recipe, partialGuard)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts checks "if (!providerLoginReadsAllowed())" only after ".claude.json"',
    ]);

    // Spoofing a call-only precondition inside a string literal must fail.
    const callStringSpoof = (path: string) =>
      path === "apps/server/src/provider/claudeResetCredits.ts"
        ? 'export const note = "providerLoginReadsAllowed()";'
        : withIdentify(
            'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
              'function readLogins() { if (!providerLoginReadsAllowed()) return; read(".codex", ".claude.json"); }',
          )(path);
    expect(preconditionFindings(recipe, callStringSpoof)).toEqual([
      'provider-login-reads-gate: apps/server/src/provider/claudeResetCredits.ts lacks "providerLoginReadsAllowed()"',
    ]);

    // A labeled break inside the guard can fall through to the read and must fail.
    const labeledBreakConsequent = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function readLogins(flag: boolean) {\n" +
        "  if (!providerLoginReadsAllowed()) done: {\n" +
        "    if (flag) break done;\n" +
        "    return;\n" +
        "  }\n" +
        '  read(".codex", ".claude.json");\n' +
        "}",
    );
    expect(preconditionFindings(recipe, labeledBreakConsequent)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts lacks "if (!providerLoginReadsAllowed())"',
    ]);

    const labeledBreakOuter = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function readLogins(flag: boolean) {\n" +
        "  done: {\n" +
        "    if (!providerLoginReadsAllowed()) {\n" +
        "      if (flag) break done;\n" +
        "      return;\n" +
        "    }\n" +
        '    read(".codex", ".claude.json");\n' +
        "  }\n" +
        "}",
    );
    expect(preconditionFindings(recipe, labeledBreakOuter)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts lacks "if (!providerLoginReadsAllowed())"',
    ]);

    // A non-exhaustive branch inside the guard must fail.
    const nonExhaustiveBranch = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function readLogins(flag: boolean) {\n" +
        "  if (!providerLoginReadsAllowed()) {\n" +
        "    if (flag) return;\n" +
        "  }\n" +
        '  read(".codex", ".claude.json");\n' +
        "}",
    );
    expect(preconditionFindings(recipe, nonExhaustiveBranch)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts lacks "if (!providerLoginReadsAllowed())"',
    ]);

    // Shadowing or replacing the imported guard binding must fail.
    const shadowedGuard = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function readLogins(providerLoginReadsAllowed: () => boolean) {\n" +
        "  if (!providerLoginReadsAllowed()) return;\n" +
        '  read(".codex", ".claude.json");\n' +
        "}",
    );
    expect(preconditionFindings(recipe, shadowedGuard)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts lacks "if (!providerLoginReadsAllowed())"',
    ]);

    const unimportedGuard = withIdentify(
      "const providerLoginReadsAllowed = () => true;\n" +
        "function readLogins() {\n" +
        "  if (!providerLoginReadsAllowed()) return;\n" +
        '  read(".codex", ".claude.json");\n' +
        "}",
    );
    expect(preconditionFindings(recipe, unimportedGuard)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts lacks "if (!providerLoginReadsAllowed())"',
    ]);

    // A missing declared login-read marker must fail closed instead of passing vacuously.
    const missingMarker = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function readLogins() {\n" +
        "  if (!providerLoginReadsAllowed()) return;\n" +
        '  const codexDir = "." + "codex";\n' +
        '  read(codexDir, ".claude.json");\n' +
        "}",
    );
    expect(preconditionFindings(recipe, missingMarker)).toEqual([
      'telemetry-identity-login-reads: apps/server/src/telemetry/Identify.ts lacks expected marker ".codex"',
    ]);

    // An exhaustive if/else where both branches unconditionally terminate passes.
    const exhaustiveBranches = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function readLogins(flag: boolean) {\n" +
        "  if (!providerLoginReadsAllowed()) {\n" +
        "    if (flag) return;\n" +
        '    else throw new Error("blocked");\n' +
        "  }\n" +
        '  read(".codex", ".claude.json");\n' +
        "}",
    );
    expect(preconditionFindings(recipe, exhaustiveBranches)).toEqual([]);

    // Placing an early-exit guard before both login file reads passes.
    const guarded = withIdentify(
      'import { providerLoginReadsAllowed } from "@nabla-engine/shared/nablaProviderEnvironment";\n' +
        "function readLogins() {\n" +
        "  if (!providerLoginReadsAllowed()) return;\n" +
        '  read(".codex", ".claude.json");\n' +
        "}",
    );
    expect(preconditionFindings(recipe, guarded)).toEqual([]);

    // Runtime precondition tests fail when the test runner exits non-zero, unless waived.
    expect(
      runPreconditionRuntimeTests(recipe, repoRoot, [], {
        runTest: () => ({ status: 0, output: "ok" }),
      }),
    ).toEqual([]);
    expect(
      runPreconditionRuntimeTests(recipe, repoRoot, [], {
        runTest: () => ({ status: 1, output: "AssertionError: read auth.json" }),
      }),
    ).toEqual([
      "telemetry-identity-login-reads: runtime test apps/server/src/nabla/telemetryLoginReads.test.ts failed (exit 1): AssertionError: read auth.json",
    ]);
    expect(
      runPreconditionRuntimeTests(recipe, repoRoot, ["telemetry-identity-login-reads"], {
        runTest: () => ({ status: 1, output: "should not run" }),
      }),
    ).toEqual([]);

    const ungated = preconditionFindings(recipe, () => undefined);
    expect(ungated).toContain(
      "provider-login-reads-gate: packages/shared/src/nablaProviderEnvironment.ts does not exist",
    );
    expect(ungated.length).toBe(
      (recipe.preconditions ?? []).reduce((sum, entry) => sum + entry.files.length, 0),
    );
  });

  it("records the bytes of every left-out file still on disk here", () => {
    for (const item of recipe.items) {
      for (const file of item.build.files) {
        const path = NodePath.join(repoRoot, ...file.path.split("/"));
        if (!NodeFS.existsSync(path)) continue;
        const bytes = NodeFS.readFileSync(path);
        expect(
          {
            size: bytes.length,
            sha256: NodeCrypto.createHash("sha256").update(bytes).digest("hex"),
          },
          file.path,
        ).toEqual({ size: file.size, sha256: file.sha256 });
      }
    }
  });

  it("matches this checkout, whether it is the fork or the public tree", () => {
    const present = leftOutPaths(recipe)
      .filter((path) => !recipe.upstreamOnly.paths.includes(path))
      .map(exists);
    expect(new Set(present).size, "a partly trimmed tree").toBe(1);
    const fork = present[0] === true;
    const rewrites = [
      ...recipe.items.map((item) => ({
        id: item.id,
        rewrites: item.rewrites,
        dependencies: item.dependencies,
      })),
      { id: "upstream-only", rewrites: recipe.upstreamOnly.rewrites ?? [], dependencies: [] },
    ];
    for (const item of rewrites) {
      for (const rewrite of item.rewrites) {
        const text = NodeFS.readFileSync(
          NodePath.join(repoRoot, ...rewrite.path.split("/")),
          "utf8",
        );
        const count = (needle: string) => text.split(needle).length - 1;
        // The fork holds each rewrite's text once; the public tree holds its replacement instead.
        if (fork) expect(count(rewrite.from), `${item.id}: ${rewrite.path}`).toBe(1);
        else {
          expect(count(rewrite.from), `${item.id}: ${rewrite.path}`).toBe(0);
          if (rewrite.to !== "") expect(count(rewrite.to), `${item.id}: ${rewrite.path}`).toBe(1);
        }
      }
      for (const dependency of item.dependencies) {
        const manifest = JSON.parse(
          NodeFS.readFileSync(NodePath.join(repoRoot, ...dependency.manifest.split("/")), "utf8"),
        ) as Record<string, Record<string, string> | undefined>;
        expect(
          manifest[dependency.field]?.[dependency.name] !== undefined,
          dependency.manifest,
        ).toBe(fork);
      }
    }
  });
});

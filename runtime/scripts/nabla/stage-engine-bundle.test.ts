// @effect-diagnostics nodeBuiltinImport:off - Builds real layer trees on disk, including a junction.
import * as NodeChildProcess from "node:child_process";
import * as NodeFSP from "node:fs/promises";

import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as FileSystem from "effect/FileSystem";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import { cliReleaseChannelOf } from "@nabla-engine/shared/cliRelease";
import { parseSemver, satisfiesSemverRange } from "@nabla-engine/shared/semver";
import serverPackageJson from "../../apps/server/package.json" with { type: "json" };

import { readWorkspaceConfig } from "../build-desktop-artifact.ts";
import {
  buildEngineLayerManifest,
  ENGINE_LAYER_INSTALL_ARGS,
  ENGINE_LAYER_MANIFEST,
  ENGINE_LAYER_NATIVE_MODULES,
  ENGINE_LAYER_NATIVE_PROBE,
  engineBakeEnvironment,
  engineLayerLockfileCheck,
  engineLayerLockfileDrift,
  engineLayerWalkRule,
  engineLayerWalkRules,
  engineLockfileClosure,
  engineSidecarDependencies,
  hashEngineLayer,
  layerNode,
  listEngineLayerPackages,
  type LockedPackage,
  nablaEngineVersion,
  normalizeEngineBasePath,
  parseEngineLockfile,
  pinEngineSidecar,
  pinnedNodeProblem,
  prependToPath,
  renderEngineLayerManifest,
  resolveCheckout,
  walkEngineLayer,
  writeEngineSidecarManifests,
} from "./stage-engine-bundle.ts";

const COMMIT = "062fc4b0901879bc777edb17e698be254d01931e";
// sha256("abc"), the FIPS 180-2 test vector.
const SHA256_ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";

// The shape pnpm 12 writes: its own toolchain lock first, then the workspace's.
const LOCKFILE = `---
lockfileVersion: '9.0'

importers:

  .:
    configDependencies: {}
    packageManagerDependencies:
      pnpm:
        specifier: 12.14.0
        version: 12.14.0

packages:

  pnpm@12.14.0:
    resolution: {integrity: sha512-pnpm}

snapshots:

  pnpm@12.14.0: {}

---
lockfileVersion: '9.0'

importers:

  apps/server:
    dependencies:
      ffi:
        specifier: 1.0.0
        version: 1.0.0
      schema:
        specifier: ^4.6.5
        version: 4.6.7
      sdk:
        specifier: 1.3.1
        version: 1.3.1(patch_hash=abc)(schema@4.6.7)
      speech:
        specifier: 0.4.1
        version: 0.4.1
      tool:
        specifier: workspace:*
        version: link:../../packages/tool

packages:

  ffi-darwin-arm64@1.0.0:
    resolution: {integrity: sha512-ffi-darwin-arm64}
    cpu: [arm64]
    os: [darwin]

  ffi-win32-ia32@1.0.0:
    resolution: {integrity: sha512-ffi-win32-ia32}
    cpu: [x64, ia32]
    os: [win32]

  ffi-win32-x64@1.0.0:
    resolution: {integrity: sha512-ffi-win32-x64}
    cpu: [x64]
    os: [win32]

  ffi@1.0.0:
    resolution: {integrity: sha512-ffi}

  koffi@3.3.6:
    resolution: {integrity: sha512-koffi-3.3.6}

  koffi@3.3.8:
    resolution: {integrity: sha512-koffi-3.3.8}

  not-windows@1.0.0:
    resolution: {integrity: sha512-not-windows}
    os: ['!win32']

  schema@4.6.7:
    resolution: {integrity: sha512-schema}

  sdk@1.3.1:
    resolution: {integrity: sha512-sdk}
    peerDependencies:
      schema: ^4.0.0

  speech@0.4.1:
    resolution: {integrity: sha512-speech}

snapshots:

  ffi-darwin-arm64@1.0.0:
    optional: true

  ffi-win32-ia32@1.0.0:
    optional: true

  ffi-win32-x64@1.0.0:
    optional: true

  ffi@1.0.0:
    optionalDependencies:
      ffi-darwin-arm64: 1.0.0
      ffi-win32-ia32: 1.0.0
      ffi-win32-x64: 1.0.0

  koffi@3.3.6: {}

  koffi@3.3.8: {}

  not-windows@1.0.0: {}

  schema@4.6.7: {}

  sdk@1.3.1(patch_hash=abc)(schema@4.6.7):
    dependencies:
      ffi: 1.0.0
      not-windows: 1.0.0
      schema: 4.6.7

  speech@0.4.1:
    dependencies:
      koffi: 3.3.6
`;

const SIDECAR = {
  ffi: "1.0.0",
  schema: "^4.6.5",
  sdk: "1.3.1",
  speech: "0.4.1",
  // Like fff's platform binary: no importer dependency, reached through another package.
  "ffi-win32-x64": "1.0.0",
};

const locked = (name: string, version: string): LockedPackage => ({
  name,
  version,
  integrity: `sha512-${name}${name === "koffi" ? `-${version}` : ""}`,
});

const LOCKED = [
  locked("ffi", "1.0.0"),
  locked("ffi-win32-ia32", "1.0.0"),
  locked("ffi-win32-x64", "1.0.0"),
  locked("koffi", "3.3.6"),
  locked("schema", "4.6.7"),
  locked("sdk", "1.3.1"),
  locked("speech", "0.4.1"),
];

// The same lockfile on an Apple silicon Mac: its own binary, and what only Windows refuses.
const LOCKED_ON_MAC = [
  locked("ffi", "1.0.0"),
  locked("ffi-darwin-arm64", "1.0.0"),
  locked("koffi", "3.3.6"),
  locked("not-windows", "1.0.0"),
  locked("schema", "4.6.7"),
  locked("sdk", "1.3.1"),
  locked("speech", "0.4.1"),
];

const escapeRegExp = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/gu, "\\$&");

const ruleNamed = (fragment: string) => {
  const rule = engineLayerWalkRules().find((candidate) => candidate.rule.includes(fragment));
  if (rule === undefined) throw new Error(`no walk rule mentions ${fragment}`);
  return rule.rule;
};

const writeTree = Effect.fn("test.writeTree")(function* (
  root: string,
  files: Readonly<Record<string, string>>,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  for (const [relative, content] of Object.entries(files)) {
    const file = path.join(root, ...relative.split("/"));
    yield* fs.makeDirectory(path.dirname(file), { recursive: true });
    yield* fs.writeFileString(file, content);
  }
});

const listTree = Effect.fn("test.listTree")(function* (root: string) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const files: string[] = [];
  for (const entry of yield* fs.readDirectory(root, { recursive: true })) {
    if ((yield* fs.stat(path.join(root, entry))).type === "File") {
      files.push(entry.split(path.sep).join("/"));
    }
  }
  return files.sort();
});

it.describe("the engine version", () => {
  it("is the server manifest version with the fork commit as a prerelease", () => {
    const version = nablaEngineVersion("0.1.9", COMMIT);
    assert.strictEqual(version, `0.1.9-nabla.${COMMIT}`);
    const parsed = parseSemver(version);
    assert.deepStrictEqual(parsed, {
      major: 0,
      minor: 1,
      patch: 9,
      prerelease: ["nabla", COMMIT],
    });
  });

  it("still matches the server's compatibility ranges and stays on the stable track", () => {
    const version = nablaEngineVersion(serverPackageJson.version, COMMIT);
    assert.isTrue(satisfiesSemverRange(version, `>=${serverPackageJson.version}`));
    assert.isTrue(satisfiesSemverRange(version, "^0.1.0"));
    assert.strictEqual(cliReleaseChannelOf(version), "stable");
    // Build metadata would hide the commit from the range parser, so provider advisories would stop matching.
    assert.isFalse(satisfiesSemverRange(`${serverPackageJson.version}+nabla.${COMMIT}`, "^0.1.0"));
  });

  it("fits the 64 characters the server keeps of a client's app version", () => {
    assert.isAtMost(nablaEngineVersion(serverPackageJson.version, COMMIT).length, 64);
  });
});

it.describe("the pinned Node", () => {
  it("accepts only the exact engines.node version", () => {
    assert.isUndefined(pinnedNodeProblem("26.13.1", "26.13.1"));
    const problem = pinnedNodeProblem("24.21.0", "26.13.1");
    assert.include(problem ?? "", "Node 26.13.1");
    assert.include(problem ?? "", "Node 24.21.0");
  });
});

it.describe("the sidecar dependencies", () => {
  const input = {
    serverDependencies: {
      "@anthropic-ai/claude-agent-sdk": "^0.3.321",
      "@ff-labs/fff-node": "0.11.0",
      "@napi-rs/keyring": "^1.3.0",
      effect: "catalog:",
      "node-pty": "^1.2.0-beta.15",
      undici: "catalog:",
      yaml: "catalog:",
    },
    catalog: { effect: "4.1.3", undici: "8.12.4", yaml: "^2.9.0" },
  };
  const externals = {
    "@ff-labs/fff-node": "0.11.0",
    "@napi-rs/keyring": "^1.3.0",
    "node-pty": "^1.2.0-beta.15",
    undici: "8.12.4",
  };

  it("are the runtime externals with fff's Windows x64 binary, catalog references resolved", () => {
    assert.deepStrictEqual(engineSidecarDependencies(input), {
      ...externals,
      "@ff-labs/fff-bin-win32-x64": "0.11.0",
    });
  });

  it("take fff's Apple silicon binary for a Mac layer", () => {
    assert.deepStrictEqual(engineSidecarDependencies({ ...input, target: "darwin-arm64" }), {
      ...externals,
      "@ff-labs/fff-bin-darwin-arm64": "0.11.0",
    });
  });
});

it.layer(NodeServices.layer)("the server's own sidecar dependencies", (it) => {
  it.effect("name every native module the layer check loads", () =>
    Effect.gen(function* () {
      const workspace = yield* readWorkspaceConfig();
      const dependencies = engineSidecarDependencies({
        serverDependencies: serverPackageJson.dependencies,
        catalog: workspace.catalog ?? {},
      });
      // koffi arrives through transcribe-cpp; the others are direct server dependencies.
      for (const name of ENGINE_LAYER_NATIVE_MODULES.filter((module) => module !== "koffi")) {
        assert.property(dependencies, name);
      }
      assert.notProperty(dependencies, "@anthropic-ai/claude-agent-sdk");
    }),
  );
});

it.layer(NodeServices.layer)("the lockfile pin", (it) => {
  it.effect("walks pnpm-lock.yaml from the importer to what pnpm installs on win32-x64", () =>
    Effect.gen(function* () {
      const lockfile = yield* parseEngineLockfile(LOCKFILE);
      const closure = engineLockfileClosure({
        lockfile,
        importer: "apps/server",
        dependencies: Object.keys(SIDECAR),
      });
      assert.deepStrictEqual(closure.problems, []);
      // ffi-win32-ia32 also lists x64; the darwin binary and the !win32 package stay out.
      assert.deepStrictEqual(closure.packages, LOCKED);
    }),
  );

  it.effect("walks it to what pnpm installs on darwin-arm64", () =>
    Effect.gen(function* () {
      const closure = engineLockfileClosure({
        lockfile: yield* parseEngineLockfile(LOCKFILE),
        importer: "apps/server",
        dependencies: ["ffi", "schema", "sdk", "speech", "ffi-darwin-arm64"],
        target: "darwin-arm64",
      });
      assert.deepStrictEqual(closure, { packages: LOCKED_ON_MAC, problems: [] });
      assert.deepStrictEqual(
        pinEngineSidecar({
          dependencies: SIDECAR,
          overrides: {},
          locked: closure.packages,
          target: "darwin-arm64",
        }).problems,
        ["pnpm-lock.yaml installs no ffi-win32-x64 on darwin-arm64"],
      );
    }),
  );

  it.effect("names what the lockfile cannot pin", () =>
    Effect.gen(function* () {
      const lockfile = yield* parseEngineLockfile(LOCKFILE);
      const linked = engineLockfileClosure({
        lockfile,
        importer: "apps/server",
        dependencies: ["tool", "absent"],
      });
      assert.deepStrictEqual(linked.packages, []);
      assert.lengthOf(linked.problems, 2);
      assert.include(linked.problems[0], "link:../../packages/tool");
      assert.include(linked.problems[1], "absent");

      const unlisted = engineLockfileClosure({
        lockfile: yield* parseEngineLockfile(
          LOCKFILE.replace("  koffi@3.3.6:\n    resolution: {integrity: sha512-koffi-3.3.6}\n", ""),
        ),
        importer: "apps/server",
        dependencies: ["speech"],
      });
      assert.deepStrictEqual(unlisted.problems, [
        "pnpm-lock.yaml lists no package koffi@3.3.6, which speech@0.4.1 depends on",
      ]);

      assert.deepStrictEqual(
        engineLockfileClosure({ lockfile, importer: "apps/elsewhere", dependencies: ["ffi"] })
          .problems,
        ["pnpm-lock.yaml has no importer apps/elsewhere"],
      );
    }),
  );

  it("pins the direct dependencies and every reached package to its locked version", () => {
    const pinned = pinEngineSidecar({
      dependencies: SIDECAR,
      overrides: { sdk: "1.3.1", "undici@^8": "8.12.4", "dep>other": "-" },
      locked: LOCKED,
    });
    assert.deepStrictEqual(pinned.problems, []);
    assert.deepStrictEqual(pinned.dependencies, {
      ffi: "1.0.0",
      schema: "4.6.7",
      sdk: "1.3.1",
      speech: "0.4.1",
      "ffi-win32-x64": "1.0.0",
    });
    assert.deepStrictEqual(pinned.overrides, {
      sdk: "1.3.1",
      "undici@^8": "8.12.4",
      "dep>other": "-",
      ffi: "1.0.0",
      "ffi-win32-ia32": "1.0.0",
      "ffi-win32-x64": "1.0.0",
      koffi: "3.3.6",
      schema: "4.6.7",
      speech: "0.4.1",
    });
  });

  it("refuses an override against the lockfile and two versions of one package", () => {
    assert.deepStrictEqual(
      pinEngineSidecar({ dependencies: SIDECAR, overrides: { koffi: "3.3.8" }, locked: LOCKED })
        .problems,
      ["pnpm-workspace.yaml overrides koffi to 3.3.8, but pnpm-lock.yaml has 3.3.6"],
    );
    assert.deepStrictEqual(
      pinEngineSidecar({
        dependencies: SIDECAR,
        overrides: {},
        locked: [...LOCKED, locked("koffi", "3.3.8")],
      }).problems,
      ["pnpm-lock.yaml installs koffi at 3.3.6 and 3.3.8, and one override pins one version"],
    );
    assert.deepStrictEqual(
      pinEngineSidecar({
        dependencies: { ...SIDECAR, "ffi-darwin-arm64": "1.0.0" },
        overrides: {},
        locked: LOCKED,
      }).problems,
      ["pnpm-lock.yaml installs no ffi-darwin-arm64 on win32-x64"],
    );
  });

  it.effect("finds an install that drifted from the lockfile", () =>
    Effect.gen(function* () {
      const record = yield* parseEngineLockfile(LOCKFILE);
      const installed = LOCKED.map(({ name, version }) => ({ name, version }));
      assert.deepStrictEqual(engineLayerLockfileDrift({ installed, record, locked: LOCKED }), []);

      // What a lockfile-free install of transcribe-cpp's koffi ^3.0.2 did on 2026-11-17.
      const drifted = installed.map((entry) =>
        entry.name === "koffi" ? { ...entry, version: "3.3.8" } : entry,
      );
      assert.deepStrictEqual(
        engineLayerLockfileDrift({ installed: drifted, record, locked: LOCKED }),
        ["koffi: the install has 3.3.8, pnpm-lock.yaml has 3.3.6"],
      );
      assert.deepStrictEqual(
        engineLayerLockfileDrift({
          installed: [...installed.filter((entry) => entry.name !== "schema"), drifted[3]!],
          record,
          locked: LOCKED,
        }),
        [
          "koffi: the install has 3.3.6 and 3.3.8, pnpm-lock.yaml has 3.3.6",
          "schema: the install has nothing, pnpm-lock.yaml has 4.6.7",
        ],
      );

      const tampered = yield* parseEngineLockfile(
        LOCKFILE.replace("{integrity: sha512-speech}", "{integrity: sha512-other}"),
      );
      assert.deepStrictEqual(
        engineLayerLockfileDrift({ installed, record: tampered, locked: LOCKED }),
        ["speech@0.4.1: the install recorded sha512-other, pnpm-lock.yaml has sha512-speech"],
      );
    }),
  );
});

it.describe("the walk rules", () => {
  const cases: ReadonlyArray<readonly [string, boolean, string | undefined]> = [
    ["package.json", false, undefined],
    ["pnpm-lock.yaml", false, ruleNamed("install bookkeeping")],
    ["pnpm-workspace.yaml", false, ruleNamed("install bookkeeping")],
    ["patches", true, ruleNamed("install bookkeeping")],
    ["node_modules/.pnpm", true, ruleNamed("install bookkeeping")],
    ["node_modules/.modules.yaml", false, ruleNamed("install bookkeeping")],
    ["apps/server/dist/bin.mjs", false, undefined],
    ["apps/server/dist/bin.mjs.map", false, ruleNamed("source maps")],
    ["apps/server/dist/chunk-a1.mjs.map", false, ruleNamed("source maps")],
    ["node_modules/zod/index.d.ts", false, ruleNamed("type declarations")],
    ["node_modules/zod/index.d.cts", false, ruleNamed("type declarations")],
    ["node_modules/koffi/index.d.mts", false, ruleNamed("type declarations")],
    ["node_modules/zod/index.js", false, undefined],
    ["node_modules/node-pty/prebuilds/win32-x64/conpty.pdb", false, ruleNamed("debug symbols")],
    ["node_modules/node-pty/prebuilds/win32-x64/conpty.node", false, undefined],
    ["node_modules/.bin", true, ruleNamed("package bin links")],
    ["node_modules/@cursor/sdk/node_modules/.bin", true, ruleNamed("package bin links")],
    ["node_modules/node-pty/prebuilds/darwin-arm64", true, ruleNamed("node-pty prebuilds")],
    ["node_modules/node-pty/prebuilds/linux-x64", true, ruleNamed("node-pty prebuilds")],
    ["node_modules/node-pty/prebuilds/win32-arm64", true, ruleNamed("node-pty prebuilds")],
    ["node_modules/node-pty/prebuilds/win32-x64", true, undefined],
    ["node_modules/node-pty/third_party", true, ruleNamed("node-pty build output")],
    ["node_modules/node-pty/build", true, ruleNamed("node-pty build output")],
    ["node_modules/node-pty/lib", true, undefined],
    [
      "node_modules/@transcribe-cpp/win32-x64-cpu-vulkan/ggml-vulkan.dll",
      false,
      ruleNamed("Vulkan speech backend"),
    ],
    ["node_modules/@transcribe-cpp/win32-x64-cpu-vulkan/ggml-cpu-haswell.dll", false, undefined],
    ["node_modules/@transcribe-cpp/win32-x64-cpu-vulkan/licenses", true, undefined],
    ["node_modules/zod/src", true, ruleNamed("zod's TypeScript sources")],
    ["node_modules/zod/v4", true, undefined],
    ["node_modules/playwright-core/lib/vite", true, ruleNamed("Playwright's report")],
    ["node_modules/playwright-core/lib/server", true, undefined],
    ["node_modules/koffi/src/koffi/src/ffi.cc", false, ruleNamed("native build sources")],
    ["node_modules/koffi/vendor/node-addon-api/napi.h", false, ruleNamed("native build sources")],
    ["node_modules/node-pty/binding.gyp", false, ruleNamed("native build sources")],
    ["node_modules/node-addon-api/common.gypi", false, ruleNamed("native build sources")],
    ["node_modules/koffi/src/koffi/index.js", false, undefined],
    ["node_modules/koffi/src", true, undefined],
    ["apps/server/dist/source.c", false, undefined],
    ["node_modules/zod/README.md", false, ruleNamed("package documentation")],
    ["node_modules/koffi/CHANGELOG.md", false, ruleNamed("package documentation")],
    ["node_modules/node-addon-api/LICENSE.md", false, undefined],
    ["node_modules/undici/lib/milo/LICENSE.md", false, undefined],
    ["node_modules/@transcribe-cpp/win32-x64-cpu-vulkan/licenses/ggml.md", false, undefined],
    ["node_modules/undici/docs", true, ruleNamed("package documentation")],
    ["node_modules/koffi/doc", true, ruleNamed("package documentation")],
    ["node_modules/undici/package.json", false, undefined],
    ["node_modules/@yuuang/ffi-rs-win32-ia32-msvc", true, ruleNamed("32-bit Windows")],
    ["node_modules/@yuuang/ffi-rs-win32-x64-msvc", true, undefined],
    [
      "node_modules/@anthropic-ai/claude-agent-sdk-win32-x64",
      true,
      ruleNamed("Claude Agent SDK executables"),
    ],
    ["node_modules/@anthropic-ai/claude-agent-sdk", true, undefined],
    ["node_modules/@cursor/sdk-win32-x64", true, undefined],
  ];
  it.each(cases)("decides %s (directory: %s)", (path, isDirectory, expected) => {
    assert.strictEqual(engineLayerWalkRule(path, isDirectory), expected);
  });

  it("keep node-pty's Apple silicon prebuild in a Mac layer, and no other", () => {
    const prebuild = (name: string) =>
      engineLayerWalkRule(`node_modules/node-pty/prebuilds/${name}`, true, "darwin-arm64");
    assert.isUndefined(prebuild("darwin-arm64"));
    for (const name of ["darwin-x64", "linux-x64", "win32-x64"]) {
      assert.strictEqual(prebuild(name), "node-pty prebuilds other than darwin-arm64");
    }
  });

  it("differ between the targets in that rule alone", () => {
    const [windows, mac] = [engineLayerWalkRules(), engineLayerWalkRules("darwin-arm64")].map(
      (rules) => rules.map((rule) => rule.rule),
    );
    assert.deepStrictEqual(
      mac?.map((rule) => rule.replace("other than darwin-arm64", "other than win32-x64")),
      windows,
    );
  });
});

it.describe("the bake environment", () => {
  it("drops what would reach the build or the checks, whatever its case, and sets the rest", () => {
    const env = engineBakeEnvironment(
      {
        Path: "C:\\Windows",
        HOME: "C:\\Users\\person",
        KEEP: "kept",
        T3CODE_HOME: "C:\\live",
        t3code_port: "3773",
        NABLA_EMBED_SECRET_FILE: "C:\\secret",
        VITE_HTTP_URL: "http://127.0.0.1:3773",
        EXPO_PUBLIC_OTLP_TRACES_TOKEN: "token",
        NODE_OPTIONS: "--inspect",
        node_path: "C:\\elsewhere",
        ELECTRON_RUN_AS_NODE: "1",
        TRANSCRIBE_LIBRARY: "C:\\other.dll",
        UNSET: undefined,
      },
      { APP_VERSION: "0.1.9-nabla.x", home: "C:\\scratch" },
    );
    assert.deepStrictEqual(env, {
      Path: "C:\\Windows",
      KEEP: "kept",
      APP_VERSION: "0.1.9-nabla.x",
      home: "C:\\scratch",
    });
  });

  it("puts a folder first on PATH under the platform's own spelling of PATH", () => {
    assert.deepStrictEqual(prependToPath({ Path: "C:\\a;C:\\b" }, "C:\\node", ";"), {
      Path: "C:\\node;C:\\a;C:\\b",
    });
    assert.deepStrictEqual(prependToPath({}, "C:\\node", ";"), { PATH: "C:\\node" });
  });
});

it.describe("the manifest", () => {
  const input = {
    commit: COMMIT,
    version: nablaEngineVersion("0.1.9", COMMIT),
    dirty: false,
    key: `01234567${"89abcdef"}`,
    node: { version: "26.13.1", sha256: "f".repeat(64) },
    rebrand: { map: "e".repeat(64), check: "pass" as const },
    packages: [
      { path: "node_modules/zod", name: "zod", version: "4.6.7" },
      { path: "node_modules/@cursor/sdk", name: "@cursor/sdk", version: "1.3.1" },
    ],
    files: [
      { path: "server/package.json", sha256: "b".repeat(64), bytes: 10 },
      { path: "node/node.exe", sha256: "a".repeat(64), bytes: 32 },
    ],
  };

  it("orders packages and files and adds them up", () => {
    const manifest = buildEngineLayerManifest(input);
    assert.deepStrictEqual(Object.keys(manifest.files), ["node/node.exe", "server/package.json"]);
    assert.deepStrictEqual(
      manifest.packages.map((entry) => entry.path),
      ["node_modules/@cursor/sdk", "node_modules/zod"],
    );
    assert.deepStrictEqual(manifest.totals, { files: 2, bytes: 42 });
    assert.strictEqual(manifest.platform, "win32-x64");
    assert.deepStrictEqual(manifest.install, [...ENGINE_LAYER_INSTALL_ARGS]);
    assert.deepStrictEqual(
      manifest.walk,
      engineLayerWalkRules().map((rule) => rule.rule),
    );
    assert.deepStrictEqual(manifest.rebrand, { map: "e".repeat(64), check: "pass" });
    assert.deepStrictEqual(manifest.checks.nativeModules, [...ENGINE_LAYER_NATIVE_MODULES]);
    assert.strictEqual(manifest.checks.lockfile, engineLayerLockfileCheck());
    assert.include(
      manifest.checks.lockfile,
      "pnpm-lock.yaml's apps/server resolution for win32-x64",
    );
  });

  it("names the target of a Mac layer and only the native modules the bake itself loaded", () => {
    const manifest = buildEngineLayerManifest({
      ...input,
      target: "darwin-arm64",
      nativeModules: [],
    });
    assert.strictEqual(manifest.platform, "darwin-arm64");
    assert.deepStrictEqual(manifest.checks.nativeModules, []);
    assert.include(manifest.checks.lockfile, "resolution for darwin-arm64");
    assert.include(manifest.walk, "node-pty prebuilds other than darwin-arm64");
    // The same fields in the same order, whatever the target.
    assert.deepStrictEqual(Object.keys(manifest), Object.keys(buildEngineLayerManifest(input)));
  });

  it("renders the same bytes whatever order the bake found things in", () => {
    const shuffled = {
      ...input,
      packages: [...input.packages].reverse(),
      files: [...input.files].reverse(),
    };
    const rendered = renderEngineLayerManifest(buildEngineLayerManifest(input));
    assert.strictEqual(renderEngineLayerManifest(buildEngineLayerManifest(shuffled)), rendered);
    assert.isTrue(rendered.endsWith("}\n"));
  });

  it("records a missing key as null and a dirty checkout as dirty", () => {
    const manifest = buildEngineLayerManifest({ ...input, key: undefined, dirty: true });
    assert.isNull(manifest.key);
    assert.isTrue(manifest.dirty);
    assert.notProperty(manifest, "basePath");
  });

  it("omits basePath for root / and records normalized basePath when non-root", () => {
    const rootManifest = buildEngineLayerManifest({ ...input, basePath: "/" });
    assert.notProperty(rootManifest, "basePath");
    assert.strictEqual(
      renderEngineLayerManifest(rootManifest),
      renderEngineLayerManifest(buildEngineLayerManifest(input)),
    );

    const mountedManifest = buildEngineLayerManifest({ ...input, basePath: "/api/runtime" });
    assert.strictEqual(mountedManifest.basePath, "/api/runtime/");
    assert.include(renderEngineLayerManifest(mountedManifest), '"basePath": "/api/runtime/"');
  });
});

it.describe("the base path option", () => {
  it("normalizes root and sub-path values and rejects unsafe paths", () => {
    assert.strictEqual(normalizeEngineBasePath(undefined), "/");
    assert.strictEqual(normalizeEngineBasePath(""), "/");
    assert.strictEqual(normalizeEngineBasePath("/"), "/");
    assert.strictEqual(normalizeEngineBasePath("/api/runtime"), "/api/runtime/");
    assert.strictEqual(normalizeEngineBasePath("/api/runtime/"), "/api/runtime/");

    for (const unsafe of [
      "api/runtime",
      "/api/../runtime",
      "//evil.example/runtime",
      "/api//runtime",
      "https://evil.example/api/runtime",
      "/api/runtime?x=1",
      "/api/런타임",
      "/api",
      "/ws",
      "/oauth",
    ]) {
      assert.throws(() => normalizeEngineBasePath(unsafe), /Invalid --base-path/u, unsafe);
    }
  });

  it("scrubs inherited NABLA_RUNTIME_BASE_PATH unless set explicitly for the build", () => {
    const env = engineBakeEnvironment(
      { NABLA_RUNTIME_BASE_PATH: "/inherited/" },
      { NABLA_RUNTIME_BASE_PATH: "/api/runtime/" },
    );
    assert.deepStrictEqual(env, { NABLA_RUNTIME_BASE_PATH: "/api/runtime/" });

    const rootEnv = engineBakeEnvironment({ NABLA_RUNTIME_BASE_PATH: "/inherited/" }, {});
    assert.deepStrictEqual(rootEnv, {});
  });
});

it.layer(NodeServices.layer)("the staged layer on disk", (it) => {
  it.effect("walks out what the rules name and keeps the rest", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-walk-" });
      yield* writeTree(root, {
        "package.json": "{}",
        "pnpm-lock.yaml": "lock",
        "patches/node-pty.patch": "patch",
        "node_modules/.modules.yaml": "modules",
        "node_modules/.pnpm/lock.yaml": "lock",
        "node_modules/.bin/vp": "bin",
        "apps/server/dist/bin.mjs": "bin",
        "apps/server/dist/bin.mjs.map": "map",
        "node_modules/zod/index.js": "js",
        "node_modules/zod/index.d.ts": "types",
        "node_modules/node-pty/prebuilds/win32-x64/conpty.node": "addon",
        "node_modules/node-pty/prebuilds/win32-x64/conpty.pdb": "symbols",
        "node_modules/node-pty/prebuilds/darwin-arm64/pty.node": "addon",
        "node_modules/node-pty/prebuilds/win32-x64/conpty/conpty.dll": "dll",
        "node_modules/node-pty/third_party/conpty/1.25/win10-x64/conpty.dll": "dll",
        "node_modules/node-pty/build/Release/conpty/conpty.dll": "dll",
        "node_modules/node-pty/src/win/conpty.cc": "source",
        "node_modules/node-pty/README.md": "readme",
        "node_modules/node-pty/LICENSE": "license",
        "node_modules/node-pty/package.json": "{}",
        "node_modules/@yuuang/ffi-rs-win32-ia32-msvc/ffi-rs.node": "addon",
        "node_modules/@yuuang/ffi-rs-win32-x64-msvc/ffi-rs.node": "addon",
      });
      const removed = yield* walkEngineLayer(root);
      assert.deepStrictEqual(yield* listTree(root), [
        "apps/server/dist/bin.mjs",
        "node_modules/@yuuang/ffi-rs-win32-x64-msvc/ffi-rs.node",
        "node_modules/node-pty/LICENSE",
        "node_modules/node-pty/package.json",
        "node_modules/node-pty/prebuilds/win32-x64/conpty.node",
        "node_modules/node-pty/prebuilds/win32-x64/conpty/conpty.dll",
        "node_modules/zod/index.js",
        "package.json",
      ]);
      assert.deepStrictEqual(removed.map((entry) => entry.path).sort(), [
        "apps/server/dist/bin.mjs.map",
        "node_modules/.bin",
        "node_modules/.modules.yaml",
        "node_modules/.pnpm",
        "node_modules/@yuuang/ffi-rs-win32-ia32-msvc",
        "node_modules/node-pty/README.md",
        "node_modules/node-pty/build",
        "node_modules/node-pty/prebuilds/darwin-arm64",
        "node_modules/node-pty/prebuilds/win32-x64/conpty.pdb",
        "node_modules/node-pty/src/win/conpty.cc",
        "node_modules/node-pty/third_party",
        "node_modules/zod/index.d.ts",
        "patches",
        "pnpm-lock.yaml",
      ]);
    }).pipe(Effect.scoped),
  );

  it.effect("hashes every file but the manifest and refuses a link", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-hash-" });
      yield* writeTree(root, {
        [ENGINE_LAYER_MANIFEST]: "{}",
        "node/node.exe": "abc",
        "server/package.json": "abc",
      });
      const files = yield* hashEngineLayer(root);
      assert.deepStrictEqual(
        [...files].sort((left, right) => (left.path < right.path ? -1 : 1)),
        [
          { path: "node/node.exe", sha256: SHA256_ABC, bytes: 3 },
          { path: "server/package.json", sha256: SHA256_ABC, bytes: 3 },
        ],
      );

      // A junction needs no symlink privilege on Windows and is a link like any other.
      yield* Effect.promise(() =>
        NodeFSP.symlink(path.join(root, "node"), path.join(root, "server", "linked"), "junction"),
      );
      const linked = yield* hashEngineLayer(root).pipe(Effect.exit);
      assert.isTrue(Exit.isFailure(linked));
      const walked = yield* walkEngineLayer(path.join(root, "server")).pipe(Effect.exit);
      assert.isTrue(Exit.isFailure(walked));
    }).pipe(Effect.scoped),
  );

  it.effect(
    "names the Node a layer ships: the running one, or the caller's for another machine",
    () =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-node-" });
        yield* writeTree(root, {
          "node/mine": `...node-v${process.versions.node}-headers...`,
          "node/older": "...node-v1.2.3-headers...",
        });
        const node = (name: string, runsHere: boolean) =>
          layerNode({ bundledNode: path.join(root, "node", name), runsHere });

        const running = yield* node("absent", true);
        assert.strictEqual(running.version, process.versions.node);
        assert.match(running.sha256, /^[0-9a-f]{64}$/u);
        const theirs = yield* node("mine", false);
        assert.strictEqual(theirs.version, process.versions.node);
        assert.notStrictEqual(theirs.sha256, running.sha256);
        for (const refused of [node("mine", true), node("absent", false), node("older", false)]) {
          assert.isTrue(Exit.isFailure(yield* Effect.exit(refused)));
        }
      }).pipe(Effect.scoped),
  );

  it.effect("ships the native probe the bake and Nabla's Mac smoke run", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const repoRoot = yield* path.fromFileUrl(new URL("../..", import.meta.url));
      const probe = yield* fs.readFileString(
        path.join(repoRoot, ...ENGINE_LAYER_NATIVE_PROBE.split("/")),
      );
      // It reports what the manifest lists, in that order.
      assert.deepStrictEqual(
        [...probe.matchAll(/^loaded\.push\("([^"]+)"\);$/gmu)].map((match) => match[1]),
        [...ENGINE_LAYER_NATIVE_MODULES],
      );
    }),
  );

  it.effect("lists installed packages, nested and scoped ones too", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-packages-" });
      yield* writeTree(root, {
        "node_modules/koffi/package.json": '{"name":"koffi","version":"3.3.6"}',
        "node_modules/@cursor/sdk/package.json": '{"name":"@cursor/sdk","version":"1.3.1"}',
        "node_modules/@cursor/sdk/node_modules/zod/package.json":
          '{"name":"zod","version":"3.0.0"}',
        "node_modules/.modules.yaml": "modules",
        "node_modules/no-manifest/index.js": "js",
      });
      const packages = yield* listEngineLayerPackages(root);
      assert.deepStrictEqual(
        [...packages].sort((left, right) => (left.path < right.path ? -1 : 1)),
        [
          { path: "node_modules/@cursor/sdk", name: "@cursor/sdk", version: "1.3.1" },
          {
            path: "node_modules/@cursor/sdk/node_modules/zod",
            name: "zod",
            version: "3.0.0",
          },
          { path: "node_modules/koffi", name: "koffi", version: "3.3.6" },
        ],
      );
    }).pipe(Effect.scoped),
  );

  it.effect("writes the sidecar manifests the Windows desktop sidecar writes, as copies", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-sidecar-" });
      const serverDir = path.join(root, "server");
      const repoRoot = yield* path.fromFileUrl(new URL("../..", import.meta.url));
      const version = nablaEngineVersion(serverPackageJson.version, COMMIT);
      const { dependencies } = yield* writeEngineSidecarManifests({ repoRoot, serverDir, version });

      const packageJson = yield* fs.readFileString(path.join(serverDir, "package.json"));
      assert.include(packageJson, `"version":"${version}"`);
      for (const name of ["node-pty", "@napi-rs/keyring", "@ff-labs/fff-bin-win32-x64"]) {
        assert.property(dependencies, name);
        assert.include(packageJson, `"${name}"`);
      }
      assert.notProperty(dependencies, "effect");

      const workspace = yield* fs.readFileString(path.join(serverDir, "pnpm-workspace.yaml"));
      assert.include(workspace, "nodeLinker: hoisted");
      assert.include(workspace, "packageImportMethod: copy");
      assert.match(workspace, /os:\n\s+- win32/u);
      assert.match(workspace, /cpu:\n\s+- x64/u);
      assert.include(workspace, "node-pty@1.2.0-beta.15: patches/node-pty@1.2.0-beta.15.patch");
      assert.isTrue(
        yield* fs.exists(path.join(serverDir, "patches", "node-pty@1.2.0-beta.15.patch")),
      );
    }).pipe(Effect.scoped),
  );

  it.effect("writes a Mac layer's manifests for Apple silicon, with no install script to run", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-sidecar-mac-" });
      const serverDir = path.join(root, "server");
      const repoRoot = yield* path.fromFileUrl(new URL("../..", import.meta.url));
      const version = nablaEngineVersion(serverPackageJson.version, COMMIT);
      const { dependencies, locked: packages } = yield* writeEngineSidecarManifests({
        repoRoot,
        serverDir,
        version,
        target: "darwin-arm64",
      });
      assert.property(dependencies, "@ff-labs/fff-bin-darwin-arm64");

      const workspace = yield* fs.readFileString(path.join(serverDir, "pnpm-workspace.yaml"));
      assert.match(workspace, /os:\n\s+- darwin/u);
      assert.match(workspace, /cpu:\n\s+- arm64/u);
      const builds = /^allowBuilds:\n((?: {2}.+\n)+)/mu.exec(workspace)?.[1];
      assert.include(builds, "node-pty: false");
      assert.notInclude(builds, "true");

      const names = packages.map((entry) => entry.name);
      assert.strictEqual(new Set(names).size, names.length);
      for (const name of [
        "@ff-labs/fff-bin-darwin-arm64",
        "@koromix/koffi-darwin-arm64",
        "@napi-rs/keyring-darwin-arm64",
        "@transcribe-cpp/darwin-arm64-metal",
        "@yuuang/ffi-rs-darwin-arm64",
      ]) {
        assert.include(names, name);
      }
      assert.isFalse(names.some((name) => /win32|linux|android|freebsd|x64/u.test(name)));
    }).pipe(Effect.scoped),
  );

  it.effect(
    "pins the sidecar to the commit's pnpm-lock.yaml, so the registry cannot move koffi",
    () =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-pin-" });
        const serverDir = path.join(root, "server");
        const repoRoot = yield* path.fromFileUrl(new URL("../..", import.meta.url));
        const version = nablaEngineVersion(serverPackageJson.version, COMMIT);
        const sidecar = yield* writeEngineSidecarManifests({ repoRoot, serverDir, version });

        // transcribe-cpp asks for koffi ^3.0.2; only the lockfile says which one the layer ships.
        const lockText = yield* fs.readFileString(path.join(repoRoot, "pnpm-lock.yaml"));
        const koffi = /^ {2}transcribe-cpp@[^:\n]+:\n {4}dependencies:\n {6}koffi: (\S+)$/mu.exec(
          lockText,
        )?.[1];
        if (koffi === undefined)
          throw new Error("pnpm-lock.yaml no longer locks transcribe-cpp's koffi");
        const workspace = yield* fs.readFileString(path.join(serverDir, "pnpm-workspace.yaml"));
        assert.match(workspace, new RegExp(`^ {2}koffi: ${escapeRegExp(koffi)}$`, "mu"));
        assert.isTrue(
          sidecar.locked.some((entry) => entry.name === "koffi" && entry.version === koffi),
        );

        // Direct dependencies are exact too: no range is left for an install to resolve.
        const packageJson = yield* fs.readFileString(path.join(serverDir, "package.json"));
        for (const [name, spec] of Object.entries(sidecar.dependencies)) {
          assert.match(spec, /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$/u, name);
          assert.include(packageJson, `"${name}":"${spec}"`);
          assert.include(workspace, `${name.startsWith("@") ? `"${name}"` : name}: ${spec}`);
        }
        // Every package the lockfile installs on win32-x64 has exactly one pinned version.
        const names = sidecar.locked.map((entry) => entry.name);
        assert.strictEqual(new Set(names).size, names.length);
        assert.isTrue(names.includes("@koromix/koffi-win32-x64"));
        assert.isFalse(names.some((name) => /darwin|linux|android|freebsd|arm64/u.test(name)));
      }).pipe(Effect.scoped),
  );
});

it.layer(NodeServices.layer)("resolveCheckout (monorepo subdir & verified sourceCommit)", (it) => {
  const git = (cwd: string, args: ReadonlyArray<string>, env: Record<string, string>) => {
    const res = NodeChildProcess.spawnSync("git", args, {
      cwd,
      env,
      encoding: "utf8",
      windowsHide: true,
    });
    if (res.status !== 0) {
      throw new Error(`git ${args.join(" ")} failed: ${res.stderr}`);
    }
    return res.stdout.trim();
  };

  it.effect(
    "keeps HEAD^{commit} while scoping dirty checks in a monorepo subdir and restricts --source-commit to clean standalone roots",
    () =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-checkout-" });
        const env: Record<string, string> = {};
        for (const [key, value] of Object.entries(process.env)) {
          if (value !== undefined && !key.toUpperCase().startsWith("GIT_")) env[key] = value;
        }
        Object.assign(env, {
          GIT_CONFIG_GLOBAL: path.join(root, "no-global-config"),
          GIT_CONFIG_NOSYSTEM: "1",
          GIT_AUTHOR_NAME: "test",
          GIT_AUTHOR_EMAIL: "test@example.invalid",
          GIT_COMMITTER_NAME: "test",
          GIT_COMMITTER_EMAIL: "test@example.invalid",
        });

        git(root, ["init", "-q", "-b", "main"], env);
        const runtimeDir = path.join(root, "runtime");
        yield* writeTree(root, {
          "README.md": "root\n",
          "runtime/package.json": '{"name":"@nabla-engine/root"}\n',
        });
        git(root, ["add", "."], env);
        git(root, ["commit", "-q", "-m", "initial runtime"], env);

        // Unrelated root commit updates HEAD^{commit} (matching desktop/scripts/lib.mjs resolveLocalEnginePin).
        yield* fs.writeFileString(path.join(root, "README.md"), "root v2\n");
        git(root, ["add", "README.md"], env);
        git(root, ["commit", "-q", "-m", "root only"], env);
        const rootCommit = git(root, ["rev-parse", "HEAD"], env);

        // Dirty file outside runtime/ does not taint monorepo subdir dirty check.
        yield* fs.writeFileString(path.join(root, "scratch.txt"), "outside\n");
        const scoped = yield* resolveCheckout(runtimeDir, false);
        assert.deepStrictEqual(scoped, { commit: rootCommit, dirty: false });

        // Standalone root detects root dirty files and refuses --source-commit while dirty.
        const dirtyRoot = yield* Effect.exit(resolveCheckout(root, false));
        assert.isTrue(Exit.isFailure(dirtyRoot));
        const pinned = "b".repeat(40);
        const dirtyPinnedRoot = yield* Effect.exit(
          resolveCheckout(root, true, Option.some(pinned)),
        );
        assert.isTrue(Exit.isFailure(dirtyPinnedRoot));

        yield* fs.remove(path.join(root, "scratch.txt"));
        const cleanRoot = yield* resolveCheckout(root, false);
        assert.deepStrictEqual(cleanRoot, { commit: rootCommit, dirty: false });

        // Verified --source-commit works on a clean standalone repository root.
        const fromArchive = yield* resolveCheckout(root, false, Option.some(pinned));
        assert.deepStrictEqual(fromArchive, { commit: pinned, dirty: false });

        // --source-commit is rejected inside a monorepo subdirectory even when clean.
        const pinnedInSubdir = yield* Effect.exit(
          resolveCheckout(runtimeDir, false, Option.some(pinned)),
        );
        assert.isTrue(Exit.isFailure(pinnedInSubdir));

        // Malformed or whitespace-padded --source-commit is rejected strictly.
        for (const bad of ["NOT-A-VALID-SHA", ` ${pinned}`, `${pinned} `, pinned.toUpperCase()]) {
          const res = yield* Effect.exit(resolveCheckout(root, false, Option.some(bad)));
          assert.isTrue(Exit.isFailure(res), bad);
        }

        // Dirty file inside runtime/ is rejected.
        yield* fs.writeFileString(path.join(runtimeDir, "untracked.txt"), "dirty\n");
        const dirtyScoped = yield* Effect.exit(resolveCheckout(runtimeDir, false));
        assert.isTrue(Exit.isFailure(dirtyScoped));
      }).pipe(Effect.scoped),
  );
});

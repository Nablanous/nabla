#!/usr/bin/env node
// @effect-diagnostics nodeBuiltinImport:off - Hashes the staged layer with node:crypto.
/**
 * Nabla: bakes the chat engine layer that the Nabla desktop app ships as `resources\engine`.
 * docs/nabla/README.md ("Desktop bundle") shows how to run it and docs/nabla/interface.md
 * (section 2a) is the contract with Nabla's `desktop/scripts/stage-engine.mjs`.
 */
import * as NodeCrypto from "node:crypto";

import * as NodeRuntime from "@effect/platform-node/NodeRuntime";
import * as NodeServices from "@effect/platform-node/NodeServices";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Logger from "effect/Logger";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import type { PlatformError } from "effect/PlatformError";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";
import { Command, Flag } from "effect/cli";
import { ChildProcess, ChildProcessSpawner } from "effect/process";

import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { ENGINE_ENV_PREFIX, LIVE_INSTALL_ENV_PREFIX } from "@nabla-engine/shared/nablaIdentity";
import { normalizeViteRuntimeBasePath } from "@nabla-engine/shared/runtimeBasePath";
import { fromYaml } from "@nabla-engine/shared/schemaYaml";
import rootPackageJson from "../../package.json" with { type: "json" };
import serverPackageJson from "../../apps/server/package.json" with { type: "json" };

import {
  ancestorNodeModulesPaths,
  createStagePatchedDependencies,
  createStageWorkspaceConfig,
  readWorkspaceConfig,
  resolveFffNativeDependencies,
  STAGE_INSTALL_ARGS,
} from "../build-desktop-artifact.ts";
import {
  findInlinedExternalPackages,
  selectCliRuntimeExternalDependencies,
  ServerBundleModules,
  serverBundleModulesFile,
} from "../lib/cli-external-packages.ts";
import { resolveCatalogDependencies } from "../lib/resolve-catalog.ts";
import { generateThirdPartyLicenseManifest } from "../lib/third-party-licenses.ts";
import { checkDist, checkTreeAsync } from "./rebrand/check.ts";

/**
 * What a layer is baked for: the packager's name, Node's and pnpm's, and the Node file it carries.
 * A Windows layer is baked on Windows, which loads what it bakes. A Mac layer is baked on any
 * machine: nothing in it is compiled, and what only a Mac can load is checked on a Mac.
 */
export const ENGINE_LAYER_TARGETS = {
  "win32-x64": {
    build: { platform: "win", arch: "x64" },
    host: { platform: "win32", arch: "x64" },
    node: "node.exe",
  },
  "darwin-arm64": {
    build: { platform: "mac", arch: "arm64" },
    host: { platform: "darwin", arch: "arm64" },
    node: "node",
  },
} as const;
export type EngineLayerTarget = keyof typeof ENGINE_LAYER_TARGETS;
const DEFAULT_TARGET: EngineLayerTarget = "win32-x64";
export const ENGINE_LAYER_MANIFEST = ".nabla-engine.json";
export const ENGINE_LAYER_SCHEMA = 1;
export const ENGINE_LAYER_SERVER_DIR = "server";
/** The server bundle's notice list, under the layer's server folder; Nabla's notices bundle quotes it. */
export const ENGINE_LAYER_NOTICE_LIST = "apps/server/dist/third-party-licenses.json";
/**
 * Upstream's sidecar install. It has no lockfile of its own, so the sidecar manifests pin every
 * package to pnpm-lock.yaml (pinEngineSidecar) and the bake compares the result with it;
 * `--prefer-offline` only spares the registry round trips.
 */
export const ENGINE_LAYER_INSTALL_ARGS = [...STAGE_INSTALL_ARGS, "--prefer-offline"] as const;
/** The importer whose locked graph the layer's runtime externals come from. */
const ENGINE_LAYER_LOCKFILE_IMPORTER = "apps/server";
export const engineLayerLockfileCheck = (target: EngineLayerTarget = DEFAULT_TARGET) =>
  `the installed packages are pnpm-lock.yaml's ${ENGINE_LAYER_LOCKFILE_IMPORTER} resolution for ${target}: name, version and integrity`;
export const ENGINE_LAYER_BUILD_ARGS = [
  "run",
  "--no-cache",
  "--filter",
  "@nabla-engine/server",
  "build",
] as const;
/** The bundle inlines everything else, so this is the whole runtime-external closure the server loads natively. */
export const ENGINE_LAYER_NATIVE_MODULES = [
  "node-pty",
  "@napi-rs/keyring",
  "ffi-rs",
  "koffi",
  "@ff-labs/fff-node",
  "transcribe-cpp",
] as const;

const SELF_CHECK_TIMEOUT = Duration.seconds(120);
const NATIVE_CHECK_TIMEOUT = Duration.seconds(60);
/** Effect is always inlined; a bundle without it externalized dependencies the layer does not stage. */
const BUNDLE_SELF_CONTAINED_SENTINEL = "effect";
const COMMAND_OUTPUT_TAIL_LENGTH = 20_000;

/** Prefixes a bake never passes to the build: Vite inlines `VITE_*` into the web, and `loadRepoEnv` reads the rest. */
// Both the live install's prefix and the engine's own: they differ once the rebrand renames the engine.
const SCRUBBED_ENV_PREFIXES = [
  ...new Set([LIVE_INSTALL_ENV_PREFIX, ENGINE_ENV_PREFIX]),
  "NABLA_",
  "VITE_",
  "EXPO_PUBLIC_",
] as const;
// TRANSCRIBE_LIBRARY would point the native check at another speech library than the layer's.
const SCRUBBED_ENV_NAMES = [
  "NODE_OPTIONS",
  "NODE_PATH",
  "ELECTRON_RUN_AS_NODE",
  "TRANSCRIBE_LIBRARY",
] as const;

const RepoRoot = Effect.service(Path.Path).pipe(
  Effect.flatMap((path) => path.fromFileUrl(new URL("../..", import.meta.url))),
);

// The Windows sidecar's pnpm-workspace.yaml (scripts/build-desktop-artifact.ts) plus an import method.
const StageWorkspaceConfig = Schema.Struct({
  supportedArchitectures: Schema.Struct({
    os: Schema.Array(Schema.String),
    cpu: Schema.Array(Schema.String),
    libc: Schema.optional(Schema.Array(Schema.String)),
  }),
  allowBuilds: Schema.optional(Schema.Record(Schema.String, Schema.Boolean)),
  patchedDependencies: Schema.optional(Schema.Record(Schema.String, Schema.String)),
  overrides: Schema.optional(Schema.Record(Schema.String, Schema.String)),
  packageExtensions: Schema.optional(
    Schema.Record(
      Schema.String,
      Schema.Struct({
        peerDependenciesMeta: Schema.Record(
          Schema.String,
          Schema.Struct({ optional: Schema.Boolean }),
        ),
      }),
    ),
  ),
  nodeLinker: Schema.optional(Schema.Literals(["hoisted"])),
  packageImportMethod: Schema.optional(Schema.Literals(["copy"])),
});
const encodeStageWorkspaceConfig = Schema.encodeEffect(fromYaml(StageWorkspaceConfig));
const encodeJsonString = Schema.encodeEffect(Schema.fromJsonString(Schema.Unknown));
const PackageIdentity = Schema.Struct({
  name: Schema.optional(Schema.String),
  version: Schema.optional(Schema.String),
});
const decodePackageIdentity = Schema.decodeUnknownOption(Schema.fromJsonString(PackageIdentity));
const decodeServerBundleModules = Schema.decodeEffect(Schema.fromJsonString(ServerBundleModules));
const decodeLoadedModules = Schema.decodeUnknownOption(
  Schema.fromJsonString(Schema.Array(Schema.String)),
);

// What the bake reads of a pnpm lockfile (v9): the importers' resolved versions, each package's
// platform and integrity, and the resolved graph. Everything else in the file is ignored.
const LockfileImporterDependencies = Schema.Record(
  Schema.String,
  Schema.Struct({ version: Schema.String }),
);
const LockfileDependencies = Schema.Record(Schema.String, Schema.String);
const LockfileDocument = Schema.Struct({
  importers: Schema.optional(
    Schema.Record(
      Schema.String,
      Schema.Struct({
        dependencies: Schema.optional(LockfileImporterDependencies),
        optionalDependencies: Schema.optional(LockfileImporterDependencies),
      }),
    ),
  ),
  packages: Schema.optional(
    Schema.Record(
      Schema.String,
      Schema.Struct({
        resolution: Schema.optional(Schema.Struct({ integrity: Schema.optional(Schema.String) })),
        os: Schema.optional(Schema.Array(Schema.String)),
        cpu: Schema.optional(Schema.Array(Schema.String)),
      }),
    ),
  ),
  snapshots: Schema.optional(
    Schema.Record(
      Schema.String,
      Schema.Struct({
        dependencies: Schema.optional(LockfileDependencies),
        optionalDependencies: Schema.optional(LockfileDependencies),
      }),
    ),
  ),
});
const decodeLockfileDocument = Schema.decodeEffect(fromYaml(LockfileDocument));
type LockfileDocument = typeof LockfileDocument.Type;

export interface EngineLockfile {
  readonly importers: NonNullable<LockfileDocument["importers"]>;
  readonly packages: NonNullable<LockfileDocument["packages"]>;
  readonly snapshots: NonNullable<LockfileDocument["snapshots"]>;
}

/** A package the lockfile installs, with the integrity it locked. */
export interface LockedPackage {
  readonly name: string;
  readonly version: string;
  readonly integrity: string;
}

const EngineBundleRefusalReason = Schema.Literals([
  "node-version",
  "platform",
  "base-path",
  "source-commit",
  "dirty-checkout",
  "engine-version",
  "repo-env-file",
  "rebrand",
  "output-exists",
  "bundled-node",
  "build-output",
  "inlined-externals",
  "lockfile",
  "lockfile-drift",
  "symbolic-link",
]);
export type EngineBundleRefusalReason = typeof EngineBundleRefusalReason.Type;

export class EngineBundleRefusedError extends Schema.TaggedError<EngineBundleRefusedError>()(
  "EngineBundleRefusedError",
  { reason: EngineBundleRefusalReason, detail: Schema.String },
) {
  override get message(): string {
    return `Refusing to bake the engine layer (${this.reason}): ${this.detail}`;
  }
}

export class EngineBundleCommandError extends Schema.TaggedError<EngineBundleCommandError>()(
  "EngineBundleCommandError",
  { label: Schema.String, exitCode: Schema.Number, output: Schema.String },
) {
  override get message(): string {
    return `${this.label} exited with code ${this.exitCode}.${this.output ? `\n${this.output}` : ""}`;
  }
}

export class EngineBundleCheckError extends Schema.TaggedError<EngineBundleCheckError>()(
  "EngineBundleCheckError",
  {
    check: Schema.Literals(["self-contained", "native-modules", "rebrand"]),
    output: Schema.String,
  },
) {
  override get message(): string {
    return `The staged engine layer failed its ${this.check} check:\n${this.output}`;
  }
}

/** Normalizes an optional base path (default "/", or e.g. "/api/runtime/"). */
export function normalizeEngineBasePath(raw: string | undefined): string {
  return normalizeViteRuntimeBasePath(raw, "--base-path");
}

/** The engine version Nabla pins: the server manifest version plus the fork commit as a prerelease. */
export function nablaEngineVersion(serverVersion: string, commit: string): string {
  return `${serverVersion}-nabla.${commit}`;
}

/** Node major, minor and patch must be the fork's pinned `engines.node`, which the layer then ships. */
export function pinnedNodeProblem(actual: string, pinned: string): string | undefined {
  return actual === pinned
    ? undefined
    : `the layer is baked and checked with Node ${pinned} (package.json engines.node); this is Node ${actual}`;
}

/** Runtime externals the bundle loads from disk, plus fff's binary package for the target. */
export function engineSidecarDependencies(input: {
  readonly serverDependencies: Readonly<Record<string, string>>;
  readonly catalog: Readonly<Record<string, string>>;
  readonly target?: EngineLayerTarget;
}): Record<string, string> {
  const { build } = ENGINE_LAYER_TARGETS[input.target ?? DEFAULT_TARGET];
  const resolved = resolveCatalogDependencies(
    { ...input.serverDependencies },
    { ...input.catalog },
    "apps/server",
  );
  const fffNodeVersion = resolved["@ff-labs/fff-node"];
  return {
    ...selectCliRuntimeExternalDependencies(resolved),
    ...(fffNodeVersion === undefined
      ? {}
      : resolveFffNativeDependencies(build.platform, build.arch, fffNodeVersion)),
  };
}

/**
 * Parses a pnpm lockfile. pnpm 12 writes its own toolchain lock as a first YAML document, each
 * document marker on a line of its own, so the bake reads every document.
 */
export const parseEngineLockfile = Effect.fn("stageEngineBundle.parseEngineLockfile")(function* (
  text: string,
) {
  const lockfile: EngineLockfile = { importers: {}, packages: {}, snapshots: {} };
  for (const document of text.split(/^---[ \t]*$/mu)) {
    if (document.trim() === "") continue;
    const decoded = yield* decodeLockfileDocument(document);
    Object.assign(lockfile.importers, decoded.importers);
    Object.assign(lockfile.packages, decoded.packages);
    Object.assign(lockfile.snapshots, decoded.snapshots);
  }
  return lockfile;
});

const readEngineLockfile = Effect.fn("stageEngineBundle.readEngineLockfile")(function* (
  file: string,
  reason: "lockfile" | "lockfile-drift",
) {
  const fs = yield* FileSystem.FileSystem;
  const text = yield* fs.readFileString(file).pipe(
    Effect.mapError(
      (error) =>
        new EngineBundleRefusedError({
          reason,
          detail: `${file} cannot be read: ${error.message}`,
        }),
    ),
  );
  return yield* parseEngineLockfile(text).pipe(
    Effect.mapError(
      (error) =>
        new EngineBundleRefusedError({
          reason,
          detail: `${file} is no pnpm lockfile the bake can read: ${error.message}`,
        }),
    ),
  );
});

const ownValue = <T>(record: Readonly<Record<string, T>> | undefined, key: string) =>
  record !== undefined && Object.hasOwn(record, key) ? record[key] : undefined;

/** pnpm's test of a package's `os` or `cpu` list: the value, `any`, or negations of others only. */
function fitsPlatformList(list: ReadonlyArray<string> | undefined, value: string): boolean {
  if (list === undefined || (list.length === 1 && list[0] === "any")) return true;
  let match = false;
  let negations = 0;
  for (const entry of list) {
    if (entry.startsWith("!")) {
      if (entry.slice(1) === value) return false;
      negations += 1;
    } else if (entry === value) {
      match = true;
    }
  }
  return match || negations === list.length;
}

const byNameAndVersion = (left: LockedPackage, right: LockedPackage) =>
  byPath(left.name, right.name) || byPath(left.version, right.version);

/**
 * The packages pnpm installs on the target for `dependencies` as `pnpm-lock.yaml` resolves them
 * for `importer`, by walking its snapshots, with what keeps the lockfile from saying so. A name
 * the importer does not list (fff's platform binary) must be reached through another package.
 */
export function engineLockfileClosure(input: {
  readonly lockfile: EngineLockfile;
  readonly importer: string;
  readonly dependencies: ReadonlyArray<string>;
  readonly target?: EngineLayerTarget;
}): { readonly packages: ReadonlyArray<LockedPackage>; readonly problems: ReadonlyArray<string> } {
  const { host } = ENGINE_LAYER_TARGETS[input.target ?? DEFAULT_TARGET];
  const importer = ownValue(input.lockfile.importers, input.importer);
  if (importer === undefined) {
    return { packages: [], problems: [`pnpm-lock.yaml has no importer ${input.importer}`] };
  }
  const problems: Array<string> = [];
  const packages = new Map<string, LockedPackage>();
  const visited = new Set<string>();
  const visit = (name: string, value: string, from: string): void => {
    if (value.startsWith("link:") || value.startsWith("file:")) {
      problems.push(
        `pnpm-lock.yaml resolves ${name} for ${from} to ${value}, not to a registry package`,
      );
      return;
    }
    // `1.2.3(peer@4.5.6)`, or an alias `real-name@1.2.3(...)` whose snapshot key is the value.
    const plain = value.split("(", 1)[0] ?? value;
    const alias = plain.indexOf("@", 1);
    const resolved =
      alias > 0
        ? { name: plain.slice(0, alias), version: plain.slice(alias + 1), snapshot: value }
        : { name, version: plain, snapshot: `${name}@${value}` };
    const id = `${resolved.name}@${resolved.version}`;
    const metadata = ownValue(input.lockfile.packages, id);
    if (metadata === undefined) {
      problems.push(`pnpm-lock.yaml lists no package ${id}, which ${from} depends on`);
      return;
    }
    if (
      !fitsPlatformList(metadata.os, host.platform) ||
      !fitsPlatformList(metadata.cpu, host.arch)
    ) {
      return;
    }
    if (visited.has(resolved.snapshot)) return;
    visited.add(resolved.snapshot);
    const integrity = metadata.resolution?.integrity;
    if (integrity === undefined) {
      problems.push(`pnpm-lock.yaml records no integrity for ${id}`);
    } else {
      packages.set(id, { name: resolved.name, version: resolved.version, integrity });
    }
    const snapshot = ownValue(input.lockfile.snapshots, resolved.snapshot);
    if (snapshot === undefined) {
      problems.push(`pnpm-lock.yaml has no snapshot ${resolved.snapshot}`);
      return;
    }
    for (const [child, childValue] of [
      ...Object.entries(snapshot.dependencies ?? {}),
      ...Object.entries(snapshot.optionalDependencies ?? {}),
    ]) {
      visit(child, childValue, id);
    }
  };
  const unlisted: Array<string> = [];
  for (const name of input.dependencies) {
    const entry =
      ownValue(importer.dependencies, name) ?? ownValue(importer.optionalDependencies, name);
    if (entry === undefined) unlisted.push(name);
    else visit(name, entry.version, input.importer);
  }
  for (const name of unlisted) {
    if (![...packages.values()].some((entry) => entry.name === name)) {
      problems.push(`pnpm-lock.yaml resolves no ${name} for ${input.importer}`);
    }
  }
  return { packages: [...packages.values()].sort(byNameAndVersion), problems };
}

/**
 * The sidecar's dependencies at their locked versions, and the root overrides plus an exact one
 * for every package the lockfile installs, so the lockfile-free install resolves nothing anew.
 */
export function pinEngineSidecar(input: {
  readonly dependencies: Readonly<Record<string, string>>;
  readonly overrides: Readonly<Record<string, string>>;
  readonly locked: ReadonlyArray<LockedPackage>;
  readonly target?: EngineLayerTarget;
}): {
  readonly dependencies: Record<string, string>;
  readonly overrides: Record<string, string>;
  readonly problems: ReadonlyArray<string>;
} {
  const target = input.target ?? DEFAULT_TARGET;
  const versions = new Map<string, Array<string>>();
  for (const entry of input.locked) {
    versions.set(entry.name, [...(versions.get(entry.name) ?? []), entry.version]);
  }
  const problems: Array<string> = [];
  const pins = new Map<string, string>();
  for (const name of [...versions.keys()].sort(byPath)) {
    const all = [...(versions.get(name) ?? [])].sort(byPath);
    const version = all[0];
    if (version === undefined) continue;
    if (all.length > 1) {
      problems.push(
        `pnpm-lock.yaml installs ${name} at ${all.join(" and ")}, and one override pins one version`,
      );
      continue;
    }
    const declared = ownValue(input.overrides, name);
    if (declared !== undefined && declared !== version) {
      problems.push(
        `pnpm-workspace.yaml overrides ${name} to ${declared}, but pnpm-lock.yaml has ${version}`,
      );
    }
    pins.set(name, version);
  }
  const dependencies: Record<string, string> = {};
  for (const name of Object.keys(input.dependencies)) {
    const pin = pins.get(name);
    if (pin !== undefined) dependencies[name] = pin;
    else if (!versions.has(name)) problems.push(`pnpm-lock.yaml installs no ${name} on ${target}`);
  }
  return {
    dependencies,
    overrides: { ...input.overrides, ...Object.fromEntries(pins) },
    problems,
  };
}

/**
 * How an install differs from the packages the lockfile locks: another set of versions of a
 * name, or an integrity in the install's own lockfile (`record`) other than the locked one.
 */
export function engineLayerLockfileDrift(input: {
  readonly installed: ReadonlyArray<{ readonly name: string; readonly version: string }>;
  readonly record: EngineLockfile;
  readonly locked: ReadonlyArray<LockedPackage>;
}): ReadonlyArray<string> {
  const versionsByName = (
    entries: ReadonlyArray<{ readonly name: string; readonly version: string }>,
  ) => {
    const byName = new Map<string, Set<string>>();
    for (const entry of entries) {
      byName.set(entry.name, (byName.get(entry.name) ?? new Set<string>()).add(entry.version));
    }
    return byName;
  };
  const installed = versionsByName(input.installed);
  const locked = versionsByName(input.locked);
  const problems: Array<string> = [];
  for (const name of [...new Set([...installed.keys(), ...locked.keys()])].sort(byPath)) {
    const have = [...(installed.get(name) ?? [])].sort(byPath);
    const want = [...(locked.get(name) ?? [])].sort(byPath);
    if (have.join("\n") !== want.join("\n")) {
      problems.push(
        `${name}: the install has ${have.join(" and ") || "nothing"}, pnpm-lock.yaml has ${want.join(" and ") || "nothing"}`,
      );
    }
  }
  for (const entry of input.locked) {
    if (installed.get(entry.name)?.has(entry.version) !== true) continue;
    const id = `${entry.name}@${entry.version}`;
    const recorded = ownValue(input.record.packages, id)?.resolution?.integrity;
    if (recorded !== entry.integrity) {
      problems.push(
        `${id}: the install recorded ${recorded ?? "no integrity"}, pnpm-lock.yaml has ${entry.integrity}`,
      );
    }
  }
  return problems;
}

const INSTALL_BOOKKEEPING = new Set([
  "pnpm-workspace.yaml",
  "pnpm-lock.yaml",
  "patches",
  "node_modules/.pnpm",
  "node_modules/.modules.yaml",
  "node_modules/.pnpm-workspace-state-v1.json",
]);

interface WalkRule {
  readonly rule: string;
  readonly matches: (path: string, isDirectory: boolean) => boolean;
}

const lastSegment = (path: string) => path.slice(path.lastIndexOf("/") + 1);
const inNodeModules = (path: string) => /(?:^|\/)node_modules\//u.test(path);
/** Notice texts the third-party bundle quotes (scripts/build_third_party_bundle.py ENGINE_NOTICE_NAME). */
const ENGINE_NOTICE_NAME = /^(?:licen[cs]e|notice|copying|copyright|authors)/iu;
/** By extension, so koffi's runtime `src/koffi/*.js` stays. */
const NATIVE_BUILD_SOURCE = /\.(?:cc|h|hh|c|cpp|inc|gyp|gypi)$/u;

/** What a layer leaves out, in order. Paths are relative to the staged server directory, with `/`. */
export const engineLayerWalkRules = (
  target: EngineLayerTarget = DEFAULT_TARGET,
): ReadonlyArray<WalkRule> => [
  {
    rule: "install bookkeeping (pnpm-workspace.yaml, pnpm-lock.yaml, patches, node_modules/.pnpm*, .modules.yaml)",
    matches: (path) => INSTALL_BOOKKEEPING.has(path),
  },
  {
    rule: "source maps (*.map)",
    matches: (path, isDirectory) => !isDirectory && path.endsWith(".map"),
  },
  {
    rule: "type declarations (*.d.ts, *.d.cts, *.d.mts)",
    matches: (path, isDirectory) => !isDirectory && /\.d\.[cm]?ts$/u.test(path),
  },
  {
    rule: "debug symbols (*.pdb)",
    matches: (path, isDirectory) => !isDirectory && path.endsWith(".pdb"),
  },
  {
    rule: "package bin links (node_modules/.bin)",
    matches: (path, isDirectory) => isDirectory && /(?:^|\/)node_modules\/\.bin$/u.test(path),
  },
  {
    rule: `node-pty prebuilds other than ${target}`,
    matches: (path, isDirectory) =>
      isDirectory &&
      /(?:^|\/)node_modules\/node-pty\/prebuilds\/[^/]+$/u.test(path) &&
      lastSegment(path) !== target,
  },
  {
    // node-pty loads its addons, and conpty.dll or spawn-helper beside them, from its prebuilds.
    rule: "node-pty build output and vendored conpty (node-pty/build, node-pty/third_party)",
    matches: (path, isDirectory) =>
      isDirectory && /(?:^|\/)node_modules\/node-pty\/(?:build|third_party)$/u.test(path),
  },
  {
    rule: "the Vulkan speech backend (ggml-vulkan.dll); speech runs on the CPU backends",
    matches: (path, isDirectory) =>
      !isDirectory && /(?:^|\/)node_modules\/@transcribe-cpp\/[^/]+\/ggml-vulkan\.dll$/u.test(path),
  },
  {
    rule: "zod's TypeScript sources (zod/src)",
    matches: (path, isDirectory) => isDirectory && /(?:^|\/)node_modules\/zod\/src$/u.test(path),
  },
  {
    rule: "Playwright's report and trace viewer apps (playwright-core/lib/vite)",
    matches: (path, isDirectory) =>
      isDirectory && /(?:^|\/)node_modules\/playwright-core\/lib\/vite$/u.test(path),
  },
  {
    rule: "native build sources (*.c, *.cc, *.cpp, *.h, *.hh, *.inc, *.gyp, *.gypi)",
    matches: (path, isDirectory) =>
      !isDirectory && inNodeModules(path) && NATIVE_BUILD_SOURCE.test(path),
  },
  {
    rule: "package documentation (*.md but notices and licenses/, undici/docs, koffi/doc)",
    matches: (path, isDirectory) =>
      isDirectory
        ? /(?:^|\/)node_modules\/(?:undici\/docs|koffi\/doc)$/u.test(path)
        : inNodeModules(path) &&
          /\.md$/iu.test(path) &&
          !ENGINE_NOTICE_NAME.test(lastSegment(path)) &&
          !/\/licenses\//iu.test(path),
  },
  {
    rule: "ffi-rs for 32-bit Windows (@yuuang/ffi-rs-win32-ia32-msvc)",
    matches: (path, isDirectory) =>
      isDirectory && /(?:^|\/)node_modules\/@yuuang\/ffi-rs-win32-ia32-msvc$/u.test(path),
  },
  {
    rule: "Claude Agent SDK executables (@anthropic-ai/claude-agent-sdk-*); the engine runs the person's claude",
    matches: (path, isDirectory) =>
      isDirectory && /(?:^|\/)node_modules\/@anthropic-ai\/claude-agent-sdk-[^/]+$/u.test(path),
  },
];

/** The rule that leaves `path` out of the layer, if any. */
export function engineLayerWalkRule(
  path: string,
  isDirectory: boolean,
  target: EngineLayerTarget = DEFAULT_TARGET,
): string | undefined {
  return engineLayerWalkRules(target).find((rule) => rule.matches(path, isDirectory))?.rule;
}

const hasPrefix = (name: string, prefixes: ReadonlyArray<string>) => {
  const upper = name.toUpperCase();
  return prefixes.some((prefix) => upper.startsWith(prefix));
};

/** A child's whole environment: the parent's minus what must not reach a bake, then `set`, case-insensitively. */
export function engineBakeEnvironment(
  base: Readonly<Record<string, string | undefined>>,
  set: Readonly<Record<string, string>>,
): Record<string, string> {
  const scrubbedNames = new Set<string>(SCRUBBED_ENV_NAMES);
  const env: Record<string, string> = {};
  for (const [name, value] of Object.entries(base)) {
    if (value === undefined) continue;
    if (hasPrefix(name, SCRUBBED_ENV_PREFIXES) || scrubbedNames.has(name.toUpperCase())) continue;
    env[name] = value;
  }
  for (const [name, value] of Object.entries(set)) {
    for (const existing of Object.keys(env)) {
      if (existing.toUpperCase() === name.toUpperCase()) delete env[existing];
    }
    env[name] = value;
  }
  return env;
}

/** `dir` first on the inherited PATH, under whatever case the platform spells PATH in. */
export function prependToPath(
  base: Readonly<Record<string, string | undefined>>,
  dir: string,
  delimiter: string,
): Record<string, string> {
  const name = Object.keys(base).find((key) => key.toUpperCase() === "PATH") ?? "PATH";
  const current = base[name];
  return { [name]: current ? `${dir}${delimiter}${current}` : dir };
}

export interface EngineLayerPackage {
  readonly path: string;
  readonly name: string;
  readonly version: string;
}

export interface EngineLayerManifest {
  readonly schema: number;
  readonly commit: string;
  readonly version: string;
  readonly dirty: boolean;
  readonly key: string | null;
  readonly basePath?: string;
  readonly platform: string;
  readonly node: { readonly version: string; readonly sha256: string };
  readonly install: ReadonlyArray<string>;
  readonly walk: ReadonlyArray<string>;
  readonly rebrand: {
    readonly map: string;
    readonly check: "pass";
  };
  readonly checks: {
    readonly lockfile: string;
    readonly selfContained: string;
    readonly nativeModules: ReadonlyArray<string>;
  };
  readonly packages: ReadonlyArray<EngineLayerPackage>;
  readonly totals: { readonly files: number; readonly bytes: number };
  readonly files: Readonly<Record<string, string>>;
}

const byPath = (left: string, right: string) => (left < right ? -1 : left > right ? 1 : 0);

/**
 * Field order, package order and file order are fixed, so one commit bakes a byte-identical
 * manifest. `nativeModules` is what the bake itself loaded: nothing, for a layer of another machine.
 */
export function buildEngineLayerManifest(input: {
  readonly target?: EngineLayerTarget;
  readonly nativeModules?: ReadonlyArray<string>;
  readonly commit: string;
  readonly version: string;
  readonly dirty: boolean;
  readonly key: string | undefined;
  readonly basePath?: string;
  readonly node: { readonly version: string; readonly sha256: string };
  readonly rebrand: { readonly map: string; readonly check: "pass" };
  readonly packages: ReadonlyArray<EngineLayerPackage>;
  readonly files: ReadonlyArray<{
    readonly path: string;
    readonly sha256: string;
    readonly bytes: number;
  }>;
}): EngineLayerManifest {
  const target = input.target ?? DEFAULT_TARGET;
  const files = [...input.files].sort((left, right) => byPath(left.path, right.path));
  const normalizedBasePath =
    input.basePath === undefined ? "/" : normalizeEngineBasePath(input.basePath);
  return {
    schema: ENGINE_LAYER_SCHEMA,
    commit: input.commit,
    version: input.version,
    dirty: input.dirty,
    key: input.key ?? null,
    ...(normalizedBasePath === "/" ? {} : { basePath: normalizedBasePath }),
    platform: target,
    node: input.node,
    install: [...ENGINE_LAYER_INSTALL_ARGS],
    walk: engineLayerWalkRules(target).map((rule) => rule.rule),
    rebrand: input.rebrand,
    checks: {
      lockfile: engineLayerLockfileCheck(target),
      selfContained: "node --no-global-search-paths server/apps/server/dist/bin.mjs --version",
      nativeModules: [...(input.nativeModules ?? ENGINE_LAYER_NATIVE_MODULES)],
    },
    packages: [...input.packages].sort((left, right) => byPath(left.path, right.path)),
    totals: {
      files: files.length,
      bytes: files.reduce((total, file) => total + file.bytes, 0),
    },
    files: Object.fromEntries(files.map((file) => [file.path, file.sha256])),
  };
}

/** Two-space JSON with a final newline; the manifest holds only strings, numbers and booleans. */
export function renderEngineLayerManifest(manifest: EngineLayerManifest): string {
  return `${JSON.stringify(manifest, null, 2)}\n`;
}

const sha256 = (bytes: Uint8Array) => NodeCrypto.createHash("sha256").update(bytes).digest("hex");

const toPosix = (relative: string, separator: string) => relative.split(separator).join("/");

const appendTail = (acc: string, chunk: string) => {
  const next = acc + chunk;
  return next.length > COMMAND_OUTPUT_TAIL_LENGTH ? next.slice(-COMMAND_OUTPUT_TAIL_LENGTH) : next;
};

const collectText = <E>(stream: Stream.Stream<Uint8Array, E>) =>
  stream.pipe(
    Stream.decodeText(),
    Stream.runFold(
      () => "",
      (acc: string, chunk: string) => appendTail(acc, chunk),
    ),
  );

/** Runs a step with its output on this terminal. */
const runStep = Effect.fn("stageEngineBundle.runStep")(function* (
  label: string,
  command: string,
  args: ReadonlyArray<string>,
  options: { readonly cwd: string; readonly env: Record<string, string> },
) {
  yield* Effect.log(`[engine-bundle] ${label}`);
  const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
  const child = yield* spawner.spawn(
    ChildProcess.make(command, [...args], {
      cwd: options.cwd,
      env: options.env,
      extendEnv: false,
      stdout: "inherit",
      stderr: "inherit",
    }),
  );
  const exitCode = Number(yield* child.exitCode);
  if (exitCode !== 0) {
    return yield* new EngineBundleCommandError({ label, exitCode, output: "" });
  }
}, Effect.scoped);

/** Runs a check and returns its output; a non-zero exit fails with that output. */
const captureStep = Effect.fn("stageEngineBundle.captureStep")(function* (
  label: string,
  command: string,
  args: ReadonlyArray<string>,
  options: { readonly cwd: string; readonly env: Record<string, string> },
) {
  const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
  const child = yield* spawner.spawn(
    ChildProcess.make(command, [...args], {
      cwd: options.cwd,
      env: options.env,
      extendEnv: false,
      stdout: "pipe",
      stderr: "pipe",
    }),
  );
  const [stdout, stderr, exitCode] = yield* Effect.all(
    [collectText(child.stdout), collectText(child.stderr), child.exitCode.pipe(Effect.map(Number))],
    { concurrency: "unbounded" },
  );
  const output = `${stdout}${stderr}`.trim();
  if (exitCode !== 0) {
    return yield* new EngineBundleCommandError({ label, exitCode, output });
  }
  return output;
}, Effect.scoped);

const gitOutput = Effect.fn("stageEngineBundle.gitOutput")(function* (
  repoRoot: string,
  args: ReadonlyArray<string>,
) {
  return yield* captureStep(`git ${args.join(" ")}`, "git", args, {
    cwd: repoRoot,
    env: engineBakeEnvironment(yield* HostProcess.Environment, {}),
  });
});

const HEX40 = /^[0-9a-f]{40}$/u;

/** HEAD (or verified standalone archive --source-commit) and whether files differ from it. */
export const resolveCheckout = Effect.fn("stageEngineBundle.resolveCheckout")(function* (
  repoRoot: string,
  allowDirty: boolean,
  sourceCommit: Option.Option<string> = Option.none(),
) {
  const prefix = (yield* gitOutput(repoRoot, ["rev-parse", "--show-prefix"])).trim();
  const scoped = prefix !== "";
  if (Option.isSome(sourceCommit)) {
    const pinned = sourceCommit.value;
    if (!HEX40.test(pinned)) {
      return yield* new EngineBundleRefusedError({
        reason: "source-commit",
        detail: `--source-commit must be 40 lowercase hex characters, got "${pinned}"`,
      });
    }
    if (scoped) {
      return yield* new EngineBundleRefusedError({
        reason: "source-commit",
        detail: `--source-commit is only allowed at a standalone repository root (archive checkout), not subdirectory "${prefix}"`,
      });
    }
    const status = (yield* gitOutput(repoRoot, [
      "status",
      "--porcelain",
      "--untracked-files=all",
    ])).trim();
    if (status !== "") {
      return yield* new EngineBundleRefusedError({
        reason: "dirty-checkout",
        detail: `refusing --source-commit ${pinned} on a dirty checkout:\n${status}`,
      });
    }
    return { commit: pinned, dirty: false };
  }
  const commit = (yield* gitOutput(repoRoot, ["rev-parse", "--verify", "HEAD^{commit}"])).trim();
  const statusArgs = scoped
    ? ["status", "--porcelain", "--untracked-files=all", "--", "."]
    : ["status", "--porcelain", "--untracked-files=all"];
  const status = (yield* gitOutput(repoRoot, statusArgs)).trim();
  if (status !== "" && !allowDirty) {
    return yield* new EngineBundleRefusedError({
      reason: "dirty-checkout",
      detail: `the checkout differs from ${commit}, so the manifest could not name what it baked:\n${status}`,
    });
  }
  return { commit, dirty: status !== "" };
});

/** Fails unless the server bundle kept every runtime external out and inlined Effect, as upstream's packager checks. */
const verifyServerBundleBoundary = Effect.fn("stageEngineBundle.verifyServerBundleBoundary")(
  function* (serverDist: string) {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const recordPath = path.join(
      path.dirname(serverDist),
      ...serverBundleModulesFile(path.basename(serverDist)).split("/"),
    );
    const record = yield* fs.readFileString(recordPath).pipe(
      Effect.flatMap(decodeServerBundleModules),
      Effect.mapError(
        (error) =>
          new EngineBundleRefusedError({
            reason: "inlined-externals",
            detail: `the server build left no readable module record at ${recordPath}: ${error.message}`,
          }),
      ),
    );
    const emitted: Array<{ fileName: string; sha256: string }> = [];
    for (const fileName of yield* fs.readDirectory(serverDist)) {
      if (!fileName.endsWith(".mjs")) continue;
      const bytes = yield* fs.readFile(path.join(serverDist, fileName));
      emitted.push({ fileName, sha256: sha256(bytes) });
    }
    const scan = findInlinedExternalPackages(record, emitted);
    if (scan.problems.length > 0) {
      return yield* new EngineBundleRefusedError({
        reason: "inlined-externals",
        detail: `${recordPath} is not this build's: ${scan.problems.join("; ")}`,
      });
    }
    if (scan.inlined.length > 0) {
      return yield* new EngineBundleRefusedError({
        reason: "inlined-externals",
        detail: `the server bundle inlined packages that must stay external: ${scan.inlined.join(", ")}`,
      });
    }
    if (scan.moduleCount === 0 || !scan.inlinedPackages.includes(BUNDLE_SELF_CONTAINED_SENTINEL)) {
      return yield* new EngineBundleRefusedError({
        reason: "inlined-externals",
        detail: `the server bundle records ${scan.moduleCount} modules and ${scan.inlinedPackages.includes(BUNDLE_SELF_CONTAINED_SENTINEL) ? "inlined" : "did not inline"} "${BUNDLE_SELF_CONTAINED_SENTINEL}"; the bundle or its record changed`,
      });
    }
    return record;
  },
);

/** The server bundle's notice list: the server's production closure and every package its chunks inline. */
const writeServerNoticeList = Effect.fn("stageEngineBundle.writeServerNoticeList")(
  function* (input: {
    readonly repoRoot: string;
    readonly serverDir: string;
    readonly record: ServerBundleModules;
  }) {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const manifest = yield* Effect.tryPromise({
      try: () =>
        generateThirdPartyLicenseManifest({
          configFile: path.join(input.repoRoot, "third-party-licenses.config.json"),
          packageManifests: [
            { bundle: "server", path: path.join(input.repoRoot, "apps", "server", "package.json") },
          ],
          bundledModuleIds: Object.values(input.record.chunks).flatMap((chunk) => chunk.moduleIds),
          bundleName: "server",
        }),
      catch: (error) =>
        new EngineBundleCommandError({
          label: "server notice list",
          exitCode: 1,
          output: error instanceof Error ? error.message : String(error),
        }),
    });
    yield* fs.writeFileString(
      path.join(input.serverDir, ...ENGINE_LAYER_NOTICE_LIST.split("/")),
      `${yield* encodeJsonString(manifest)}\n`,
    );
    return manifest.entries.length;
  },
);

/**
 * Writes the sidecar's package.json, pnpm-workspace.yaml and patches the way the Windows desktop
 * sidecar does, pinned to the checkout's pnpm-lock.yaml, and returns the packages it locks.
 * No package of a Mac layer runs its install script: it would build for the machine that bakes.
 */
export const writeEngineSidecarManifests = Effect.fn("stageEngineBundle.writeSidecarManifests")(
  function* (input: {
    readonly repoRoot: string;
    readonly serverDir: string;
    readonly version: string;
    readonly target?: EngineLayerTarget;
  }) {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const target = input.target ?? DEFAULT_TARGET;
    const workspace = yield* readWorkspaceConfig();
    const catalog = workspace.catalog ?? {};
    const allowBuilds = workspace.allowBuilds ?? {};
    const declared = engineSidecarDependencies({
      serverDependencies: serverPackageJson.dependencies,
      catalog,
      target,
    });
    const lockfilePath = path.join(input.repoRoot, "pnpm-lock.yaml");
    const closure = engineLockfileClosure({
      lockfile: yield* readEngineLockfile(lockfilePath, "lockfile"),
      importer: ENGINE_LAYER_LOCKFILE_IMPORTER,
      dependencies: Object.keys(declared),
      target,
    });
    const pinned = pinEngineSidecar({
      dependencies: declared,
      overrides: resolveCatalogDependencies(workspace.overrides ?? {}, catalog, "apps/server"),
      locked: closure.packages,
      target,
    });
    const problems = [...closure.problems, ...pinned.problems];
    if (problems.length > 0) {
      return yield* new EngineBundleRefusedError({
        reason: "lockfile",
        detail: `the runtime externals cannot be pinned to ${lockfilePath}:\n${problems.join("\n")}`,
      });
    }
    const dependencies = pinned.dependencies;
    const patchedDependencies = createStagePatchedDependencies(
      workspace.patchedDependencies ?? {},
      dependencies,
    );
    yield* fs.makeDirectory(input.serverDir, { recursive: true });
    yield* fs.writeFileString(
      path.join(input.serverDir, "package.json"),
      `${yield* encodeJsonString({
        name: "nabla-engine-server",
        version: input.version,
        private: true,
        packageManager: rootPackageJson.packageManager,
        dependencies,
      })}\n`,
    );
    yield* fs.writeFileString(
      path.join(input.serverDir, "pnpm-workspace.yaml"),
      yield* encodeStageWorkspaceConfig({
        ...createStageWorkspaceConfig({
          platform: ENGINE_LAYER_TARGETS[target].build.platform,
          arch: ENGINE_LAYER_TARGETS[target].build.arch,
          allowBuilds:
            target === DEFAULT_TARGET
              ? allowBuilds
              : Object.fromEntries(Object.keys(allowBuilds).map((name) => [name, false])),
          patchedDependencies,
          overrides: pinned.overrides,
        }),
        // An installer cannot carry pnpm's symlinks or junctions; install physical hoisted copies.
        nodeLinker: "hoisted",
        // Copies, not hard links into the person's pnpm store, which a later edit of the layer would change.
        packageImportMethod: "copy",
      }),
    );
    if (Object.keys(patchedDependencies).length > 0) {
      yield* fs.copy(path.join(input.repoRoot, "patches"), path.join(input.serverDir, "patches"));
    }
    return { dependencies, locked: closure.packages };
  },
);

interface WalkedEntry {
  readonly path: string;
  readonly rule: string;
}

/** Removes everything a walk rule names under `root` and returns what it removed. */
export const walkEngineLayer = Effect.fn("stageEngineBundle.walkEngineLayer")(function* (
  root: string,
  target: EngineLayerTarget = DEFAULT_TARGET,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const removed: WalkedEntry[] = [];
  const visit = Effect.fn("stageEngineBundle.walkEngineLayer.visit")(function* (
    relative: string,
  ): Effect.fn.Return<void, EngineBundleRefusedError | PlatformError> {
    const absolute = relative === "" ? root : path.join(root, ...relative.split("/"));
    for (const name of (yield* fs.readDirectory(absolute)).sort()) {
      const entryPath = relative === "" ? name : `${relative}/${name}`;
      const entryAbsolute = path.join(absolute, name);
      if (Option.isSome(yield* fs.readLink(entryAbsolute).pipe(Effect.option))) {
        return yield* new EngineBundleRefusedError({
          reason: "symbolic-link",
          detail: `${entryPath} is a link; the installer cannot carry it`,
        });
      }
      const isDirectory = (yield* fs.stat(entryAbsolute)).type === "Directory";
      const rule = engineLayerWalkRule(entryPath, isDirectory, target);
      if (rule !== undefined) {
        yield* fs.remove(entryAbsolute, { recursive: true, force: true });
        removed.push({ path: entryPath, rule });
      } else if (isDirectory) {
        yield* visit(entryPath);
      }
    }
  });
  yield* visit("");
  return removed;
});

/** Every file under `root` with its size and sha256, except the manifest; links fail the bake. */
export const hashEngineLayer = Effect.fn("stageEngineBundle.hashEngineLayer")(function* (
  root: string,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const files: Array<{ path: string; sha256: string; bytes: number }> = [];
  const visit = Effect.fn("stageEngineBundle.hashEngineLayer.visit")(function* (
    directory: string,
  ): Effect.fn.Return<void, EngineBundleRefusedError | PlatformError> {
    for (const name of yield* fs.readDirectory(directory)) {
      const absolute = path.join(directory, name);
      const relative = toPosix(path.relative(root, absolute), path.sep);
      if (Option.isSome(yield* fs.readLink(absolute).pipe(Effect.option))) {
        return yield* new EngineBundleRefusedError({
          reason: "symbolic-link",
          detail: `${relative} is a link; the installer cannot carry it`,
        });
      }
      const info = yield* fs.stat(absolute);
      if (info.type === "Directory") {
        yield* visit(absolute);
      } else if (relative !== ENGINE_LAYER_MANIFEST) {
        const bytes = yield* fs.readFile(absolute);
        files.push({ path: relative, sha256: sha256(bytes), bytes: bytes.byteLength });
      }
    }
  });
  yield* visit(root);
  return files;
});

/** Each installed package under `node_modules` (nested ones too), by its manifest. */
export const listEngineLayerPackages = Effect.fn("stageEngineBundle.listEngineLayerPackages")(
  function* (serverDir: string) {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const packages: EngineLayerPackage[] = [];
    const readPackage = Effect.fn("stageEngineBundle.readPackage")(function* (
      relative: string,
    ): Effect.fn.Return<void, PlatformError> {
      const directory = path.join(serverDir, ...relative.split("/"));
      const manifest = yield* fs
        .readFileString(path.join(directory, "package.json"))
        .pipe(Effect.option);
      if (Option.isSome(manifest)) {
        const identity = decodePackageIdentity(manifest.value);
        if (Option.isSome(identity) && identity.value.name && identity.value.version) {
          packages.push({
            path: relative,
            name: identity.value.name,
            version: identity.value.version,
          });
        }
      }
      yield* readNodeModules(`${relative}/node_modules`);
    });
    const readNodeModules = Effect.fn("stageEngineBundle.readNodeModules")(function* (
      relative: string,
    ): Effect.fn.Return<void, PlatformError> {
      const directory = path.join(serverDir, ...relative.split("/"));
      const names = yield* fs.readDirectory(directory).pipe(Effect.orElseSucceed(() => []));
      for (const name of names) {
        if (name.startsWith(".")) continue;
        if (name.startsWith("@")) {
          for (const scoped of yield* fs.readDirectory(path.join(directory, name))) {
            yield* readPackage(`${relative}/${name}/${scoped}`);
          }
        } else {
          yield* readPackage(`${relative}/${name}`);
        }
      }
    });
    yield* readNodeModules("node_modules");
    return packages;
  },
);

/** Fails unless the sidecar install is exactly what pnpm-lock.yaml locks, by the install's own lockfile too. */
const verifyLockedInstall = Effect.fn("stageEngineBundle.verifyLockedInstall")(function* (input: {
  readonly serverDir: string;
  readonly locked: ReadonlyArray<LockedPackage>;
  readonly commit: string;
}) {
  const path = yield* Path.Path;
  const drift = engineLayerLockfileDrift({
    installed: yield* listEngineLayerPackages(input.serverDir),
    record: yield* readEngineLockfile(
      path.join(input.serverDir, "pnpm-lock.yaml"),
      "lockfile-drift",
    ),
    locked: input.locked,
  });
  if (drift.length > 0) {
    return yield* new EngineBundleRefusedError({
      reason: "lockfile-drift",
      detail: `the install differs from pnpm-lock.yaml at ${input.commit}:\n${drift.join("\n")}`,
    });
  }
});

/** Run with `--eval` from the server folder: bare imports then resolve from its node_modules alone. */
export const ENGINE_LAYER_NATIVE_PROBE = "scripts/nabla/engine-native-probe.mjs";

/**
 * Copies the server layer into an empty folder with no `node_modules` above it and runs it with
 * the pinned Node, so neither the fork's own `node_modules` nor NODE_PATH can stand in for a
 * package the layer lacks. Then loads each native module from that copy, where the machine can.
 */
const verifyEngineLayer = Effect.fn("stageEngineBundle.verifyEngineLayer")(function* (input: {
  readonly repoRoot: string;
  readonly serverDir: string;
  readonly version: string;
  readonly loadNativeModules: boolean;
}) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const probeRoot = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-layer-check-" });
  const probeServer = path.join(probeRoot, "layer", ENGINE_LAYER_SERVER_DIR);
  yield* fs.makeDirectory(path.dirname(probeServer), { recursive: true });
  yield* fs.copy(input.serverDir, probeServer);
  for (const candidate of ancestorNodeModulesPaths(probeServer, path.sep)) {
    if (yield* fs.exists(candidate)) {
      return yield* new EngineBundleCheckError({
        check: "self-contained",
        output: `${candidate} is visible from the check folder, so bare imports could resolve outside the layer. Point TEMP somewhere without one.`,
      });
    }
  }
  const home = path.join(probeRoot, "home");
  const scratch = path.join(probeRoot, "tmp");
  const fffRoot = path.join(probeRoot, "fff");
  for (const directory of [home, scratch, fffRoot]) {
    yield* fs.makeDirectory(directory, { recursive: true });
  }
  // The probes run with a scratch home and temp folder, so nothing they start reaches the person's.
  const env = engineBakeEnvironment(yield* HostProcess.Environment, {
    NODE_PATH: "",
    HOME: home,
    USERPROFILE: home,
    APPDATA: path.join(home, "AppData", "Roaming"),
    LOCALAPPDATA: path.join(home, "AppData", "Local"),
    TEMP: scratch,
    TMP: scratch,
    TMPDIR: scratch,
  });
  const entry = path.join(probeServer, "apps", "server", "dist", "bin.mjs");
  const versionOutput = yield* captureStep(
    "self-contained check (node bin.mjs --version)",
    process.execPath,
    ["--no-global-search-paths", entry, "--version"],
    { cwd: probeServer, env },
  ).pipe(
    Effect.timeout(SELF_CHECK_TIMEOUT),
    Effect.catchTags({
      TimeoutError: () =>
        Effect.fail(
          new EngineBundleCheckError({
            check: "self-contained",
            output: `bin.mjs --version did not finish within ${Duration.toSeconds(SELF_CHECK_TIMEOUT)}s`,
          }),
        ),
      EngineBundleCommandError: (error) =>
        Effect.fail(new EngineBundleCheckError({ check: "self-contained", output: error.output })),
    }),
  );
  if (!versionOutput.includes(input.version)) {
    return yield* new EngineBundleCheckError({
      check: "self-contained",
      output: `bin.mjs --version printed "${versionOutput}", not ${input.version}`,
    });
  }
  const checked = { versionOutput: versionOutput.split(/\r?\n/u).at(-1) ?? versionOutput };
  if (!input.loadNativeModules) return checked;
  const nativeOutput = yield* captureStep(
    "native module check",
    process.execPath,
    [
      "--no-global-search-paths",
      "--input-type=module",
      "--eval",
      yield* fs.readFileString(path.join(input.repoRoot, ...ENGINE_LAYER_NATIVE_PROBE.split("/"))),
      probeServer,
      fffRoot,
    ],
    { cwd: probeServer, env },
  ).pipe(
    Effect.timeout(NATIVE_CHECK_TIMEOUT),
    Effect.catchTags({
      TimeoutError: () =>
        Effect.fail(
          new EngineBundleCheckError({
            check: "native-modules",
            output: `the native module check did not finish within ${Duration.toSeconds(NATIVE_CHECK_TIMEOUT)}s`,
          }),
        ),
      EngineBundleCommandError: (error) =>
        Effect.fail(new EngineBundleCheckError({ check: "native-modules", output: error.output })),
    }),
  );
  const loaded = decodeLoadedModules(nativeOutput.split(/\r?\n/u).at(-1) ?? "");
  if (Option.isNone(loaded) || loaded.value.join("\n") !== ENGINE_LAYER_NATIVE_MODULES.join("\n")) {
    return yield* new EngineBundleCheckError({ check: "native-modules", output: nativeOutput });
  }
  return checked;
}, Effect.scoped);

/**
 * The Node the manifest names: the one running the bake, which a bundled one must then be. A layer
 * of another machine names the bundled one, which its caller verified and which cannot run here.
 */
export const layerNode = Effect.fn("stageEngineBundle.layerNode")(function* (input: {
  readonly bundledNode: string;
  readonly runsHere: boolean;
}) {
  const fs = yield* FileSystem.FileSystem;
  const version = process.versions.node;
  const bundled = (yield* fs.exists(input.bundledNode))
    ? yield* fs.readFile(input.bundledNode)
    : undefined;
  if (input.runsHere) {
    const running = sha256(yield* fs.readFile(process.execPath));
    if (bundled !== undefined && sha256(bundled) !== running) {
      return yield* new EngineBundleRefusedError({
        reason: "bundled-node",
        detail: `${input.bundledNode} (${sha256(bundled)}) is not the Node running this bake (${running}); the layer must ship the Node that checked it`,
      });
    }
    return { version, sha256: running };
  }
  if (
    bundled === undefined ||
    !Buffer.from(bundled.buffer, bundled.byteOffset, bundled.byteLength).includes(
      `node-v${version}`,
    )
  ) {
    return yield* new EngineBundleRefusedError({
      reason: "bundled-node",
      detail: `${input.bundledNode} ${bundled === undefined ? "is missing" : `is not Node ${version}`}; a layer of another machine ships the Node its caller put there, at the version running this bake`,
    });
  }
  return { version, sha256: sha256(bundled) };
});

export const bakeEngineLayer = Effect.fn("stageEngineBundle.bakeEngineLayer")(function* (input: {
  readonly out: string;
  readonly engineVersion: Option.Option<string>;
  readonly key: Option.Option<string>;
  readonly allowDirty: boolean;
  readonly basePath?: string;
  readonly sourceCommit?: Option.Option<string>;
  readonly target?: EngineLayerTarget;
}) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const repoRoot = yield* RepoRoot;
  const hostPlatform = yield* HostProcess.Platform;
  const hostArchitecture = yield* HostProcess.Architecture;
  const target = input.target ?? DEFAULT_TARGET;
  const { host, node: nodeFile } = ENGINE_LAYER_TARGETS[target];
  const runsHere = hostPlatform === host.platform && hostArchitecture === host.arch;
  const basePath = yield* Effect.try({
    try: () => normalizeEngineBasePath(input.basePath),
    catch: (error) =>
      new EngineBundleRefusedError({
        reason: "base-path",
        detail: error instanceof Error ? error.message : String(error),
      }),
  });

  const nodeProblem = pinnedNodeProblem(process.versions.node, rootPackageJson.engines.node);
  if (nodeProblem !== undefined) {
    return yield* new EngineBundleRefusedError({ reason: "node-version", detail: nodeProblem });
  }
  if (!runsHere && target === "win32-x64") {
    return yield* new EngineBundleRefusedError({
      reason: "platform",
      detail: `a win32-x64 layer is baked where its native checks run; this is ${hostPlatform}-${hostArchitecture}`,
    });
  }
  const checkout = yield* resolveCheckout(
    repoRoot,
    input.allowDirty,
    input.sourceCommit ?? Option.none(),
  );
  const version = nablaEngineVersion(serverPackageJson.version, checkout.commit);
  if (Option.isSome(input.engineVersion) && input.engineVersion.value !== version) {
    return yield* new EngineBundleRefusedError({
      reason: "engine-version",
      detail: `asked for ${input.engineVersion.value}, but ${checkout.commit} bakes ${version}`,
    });
  }
  for (const name of [".env", ".env.local"]) {
    if (yield* fs.exists(path.join(repoRoot, name))) {
      return yield* new EngineBundleRefusedError({
        reason: "repo-env-file",
        detail: `${name} in the checkout would feed the build (scripts/lib/public-config.ts); bake from a clean worktree`,
      });
    }
  }
  const treeRebrand = yield* Effect.promise(() => checkTreeAsync(repoRoot));
  if (!treeRebrand.ok) {
    return yield* new EngineBundleRefusedError({
      reason: "rebrand",
      detail: `the checkout failed the rebrand check:\n${treeRebrand.failures.slice(0, 20).join("\n")}`,
    });
  }
  const rebrandMapSha = sha256(
    yield* fs.readFile(path.join(repoRoot, "scripts", "nabla", "rebrand", "map.json")),
  );

  const out = path.resolve(input.out);
  const serverDir = path.join(out, ENGINE_LAYER_SERVER_DIR);
  const manifestPath = path.join(out, ENGINE_LAYER_MANIFEST);
  for (const existing of [serverDir, manifestPath]) {
    if (yield* fs.exists(existing)) {
      return yield* new EngineBundleRefusedError({
        reason: "output-exists",
        detail: `${existing} already exists; bake into a fresh folder`,
      });
    }
  }
  yield* fs.makeDirectory(out, { recursive: true });
  const bundledNode = path.join(out, "node", nodeFile);
  const node = yield* layerNode({ bundledNode, runsHere });

  const hostEnvironment = yield* HostProcess.Environment;
  // The pinned Node goes first on PATH, so every `node` the build starts is the version that ships.
  const nodeFirst = prependToPath(
    hostEnvironment,
    path.dirname(process.execPath),
    hostPlatform === "win32" ? ";" : ":",
  );
  const env = engineBakeEnvironment(hostEnvironment, {
    ...nodeFirst,
    APP_VERSION: version,
    VP_REMOTE_CACHE: "off",
  });
  const buildEnv =
    basePath === "/"
      ? env
      : engineBakeEnvironment(hostEnvironment, {
          ...nodeFirst,
          APP_VERSION: version,
          VP_REMOTE_CACHE: "off",
          NABLA_RUNTIME_BASE_PATH: basePath,
        });
  const vp = path.join(repoRoot, "node_modules", "vite-plus", "bin", "vp");
  yield* runStep(
    `Building the engine server (${version})`,
    process.execPath,
    [vp, ...ENGINE_LAYER_BUILD_ARGS],
    { cwd: repoRoot, env: buildEnv },
  );
  const serverDist = path.join(repoRoot, "apps", "server", "dist");
  for (const required of ["bin.mjs", "claude-history-worker.mjs"]) {
    if (!(yield* fs.exists(path.join(serverDist, ...required.split("/"))))) {
      return yield* new EngineBundleRefusedError({
        reason: "build-output",
        detail: `the build left no apps/server/dist/${required}`,
      });
    }
  }
  const bundleRecord = yield* verifyServerBundleBoundary(serverDist);

  yield* fs.makeDirectory(path.join(serverDir, "apps", "server"), { recursive: true });
  yield* fs.copy(serverDist, path.join(serverDir, "apps", "server", "dist"));
  const noticed = yield* writeServerNoticeList({ repoRoot, serverDir, record: bundleRecord });
  yield* Effect.log(
    `[engine-bundle] Server notice list: ${noticed} entries (${ENGINE_LAYER_NOTICE_LIST}).`,
  );
  const sidecar = yield* writeEngineSidecarManifests({ repoRoot, serverDir, version, target });
  yield* runStep(
    `Installing the runtime externals (hoisted, ${target}, pinned to pnpm-lock.yaml)`,
    process.execPath,
    [vp, ...ENGINE_LAYER_INSTALL_ARGS],
    { cwd: serverDir, env },
  );
  // Before the walk, which removes the install's lockfile and a few of the packages.
  yield* verifyLockedInstall({ serverDir, locked: sidecar.locked, commit: checkout.commit });
  yield* Effect.log(
    `[engine-bundle] The install is pnpm-lock.yaml's: ${sidecar.locked.length} packages, versions and integrity.`,
  );
  const walked = yield* walkEngineLayer(serverDir, target);
  for (const rule of engineLayerWalkRules(target)) {
    const count = walked.filter((entry) => entry.rule === rule.rule).length;
    yield* Effect.log(`[engine-bundle] Walked out ${count}: ${rule.rule}`);
  }

  const checked = yield* verifyEngineLayer({
    repoRoot,
    serverDir,
    version,
    loadNativeModules: runsHere,
  });
  const nativeModules = runsHere ? ENGINE_LAYER_NATIVE_MODULES : [];
  yield* Effect.log(`[engine-bundle] Self-contained: ${checked.versionOutput}`);
  yield* Effect.log(
    runsHere
      ? `[engine-bundle] Native modules load: ${nativeModules.join(", ")}`
      : `[engine-bundle] Native modules of ${target} do not load on ${hostPlatform}-${hostArchitecture}; run ${ENGINE_LAYER_NATIVE_PROBE} there`,
  );
  const distRebrand = checkDist(out, false);
  if (!distRebrand.ok) {
    return yield* new EngineBundleCheckError({
      check: "rebrand",
      output: distRebrand.failures.slice(0, 50).join("\n"),
    });
  }
  yield* Effect.log(`[engine-bundle] Rebrand dist check: pass (${distRebrand.notes.join("; ")})`);

  const packages = yield* listEngineLayerPackages(serverDir);
  const files = yield* hashEngineLayer(out);
  const manifest = buildEngineLayerManifest({
    target,
    nativeModules,
    commit: checkout.commit,
    version,
    dirty: checkout.dirty,
    key: Option.getOrUndefined(input.key),
    basePath,
    node,
    rebrand: { map: rebrandMapSha, check: "pass" },
    packages,
    files,
  });
  yield* fs.writeFileString(manifestPath, renderEngineLayerManifest(manifest));
  yield* Effect.log(
    `[engine-bundle] Wrote ${manifestPath}: ${manifest.totals.files} files, ${manifest.totals.bytes} bytes, ${packages.length} packages.`,
  );
  return manifest;
});

const command = Command.make(
  "stage-engine-bundle",
  {
    out: Flag.String("out").pipe(
      Flag.withDescription(
        "Engine layer folder (Nabla's resources\\engine). It may hold node\\node.exe (a Mac layer must hold node/node); server\\ and the manifest must not exist.",
      ),
    ),
    target: Flag.Literals("target", ["win32-x64", "darwin-arm64"]).pipe(
      Flag.withDescription(
        "What the layer runs on. A darwin-arm64 layer can be baked on another machine, which then leaves its native modules unchecked.",
      ),
      Flag.withDefault(DEFAULT_TARGET),
    ),
    engineVersion: Flag.String("engine-version").pipe(
      Flag.withDescription("Refuse unless this checkout bakes exactly this engine version."),
      Flag.optional,
    ),
    key: Flag.String("key").pipe(
      Flag.withDescription("The caller's cache key, recorded in the manifest."),
      Flag.optional,
    ),
    allowDirty: Flag.Boolean("allow-dirty").pipe(
      Flag.withDescription("Bake a checkout with changes; the manifest then says dirty: true."),
      Flag.withDefault(false),
    ),
    basePath: Flag.String("base-path").pipe(
      Flag.withDescription(
        "Base path the server answers under (for example /api/runtime/), recorded in the manifest; defaults to /. The layer ships no web.",
      ),
      Flag.withDefault("/"),
    ),
    sourceCommit: Flag.String("source-commit").pipe(
      Flag.withDescription(
        "Verified 40-hex commit SHA for an archive-exported runtime tree; requires a clean checkout.",
      ),
      Flag.optional,
    ),
  },
  (input) => bakeEngineLayer(input).pipe(Effect.asVoid),
).pipe(Command.withDescription("Bake the chat engine layer the Nabla desktop app ships."));

if (import.meta.main) {
  Command.run(command, { version: "0.0.0" }).pipe(
    Effect.provide(Layer.mergeAll(Logger.layer([Logger.consolePretty()]), NodeServices.layer)),
    NodeRuntime.runMain,
  );
}

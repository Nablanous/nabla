import * as Schema from "effect/Schema";

/** Keep bundler externals and staged runtime dependency roots aligned. */
// Filesystem-loaded externals need dependencies outside the bundle.
const CLI_RUNTIME_EXTERNAL_PREFIXES = [
  // Playwright reads package.json and browsers.json beside its runtime modules.
  "playwright-core",
  "node-pty",
  "ffi-rs",
  "@yuuang/",
  "@ff-labs/",
  "transcribe-cpp",
  "@transcribe-cpp/",
  "koffi",
  "@koromix/",
  "@napi-rs/keyring",
  "node-gyp-build",
  "node-addon-api",
  "bufferutil",
  "utf-8-validate",
] as const;

// Exact runtime dependencies kept external to avoid boundary duplication.
const EXACT_RUNTIME_EXTERNAL_DEPENDENCIES = ["zod", "undici"] as const;

export function isRuntimeExternalCliDependency(id: string): boolean {
  return (
    CLI_RUNTIME_EXTERNAL_PREFIXES.some((prefix) => id.startsWith(prefix)) ||
    EXACT_RUNTIME_EXTERNAL_DEPENDENCIES.some((name) => id === name || id.startsWith(`${name}/`))
  );
}

/** Use neverBundle: false from alwaysBundle means no opinion and leaves transitive packages bundled. */
export function isExternalCliDependency(id: string): boolean {
  return isRuntimeExternalCliDependency(id);
}

export function shouldBundleCliDependency(id: string): boolean {
  if (id.startsWith("node:")) return false;
  return !isExternalCliDependency(id);
}

export function selectCliRuntimeExternalDependencies(
  dependencies: Readonly<Record<string, string>>,
): Record<string, string> {
  return Object.fromEntries(
    Object.entries(dependencies).filter(([name]) => isRuntimeExternalCliDependency(name)),
  );
}

/** Each emitted chunk's sha256 and module ids, as the server pack records them (apps/server/vite.config.ts). */
export const ServerBundleModules = Schema.Struct({
  chunks: Schema.Record(
    Schema.String,
    Schema.Struct({ sha256: Schema.String, moduleIds: Schema.Array(Schema.String) }),
  ),
});
export type ServerBundleModules = typeof ServerBundleModules.Type;

/** Where the server pack records `outDirName`'s modules: outside the output, so it never ships. */
export const serverBundleModulesFile = (outDirName: string) => `build/${outDirName}.modules.json`;

/**
 * The packages the server bundle inlined, read from the module ids the bundler recorded rather
 * than from the output text, which minification strips of every marker. `emitted` is the
 * chunk files on disk with their sha256; a record that names other chunks or other bytes
 * belongs to another build.
 */
export function findInlinedExternalPackages(
  record: ServerBundleModules,
  emitted: ReadonlyArray<{ readonly fileName: string; readonly sha256: string }>,
): {
  readonly moduleCount: number;
  readonly inlined: ReadonlyArray<string>;
  readonly inlinedPackages: ReadonlyArray<string>;
  readonly problems: ReadonlyArray<string>;
} {
  const recorded = Object.keys(record.chunks).sort();
  const onDisk = emitted.map((chunk) => chunk.fileName).sort();
  const problems =
    recorded.join("\n") === onDisk.join("\n")
      ? emitted.flatMap((chunk) =>
          record.chunks[chunk.fileName]?.sha256 === chunk.sha256
            ? []
            : [
                `${chunk.fileName} is not the chunk the module record describes (sha256 ${chunk.sha256})`,
              ],
        )
      : [
          `the module record names chunks ${recorded.join(", ") || "(none)"}, but the output holds ${onDisk.join(", ") || "(none)"}`,
        ];
  const packagePattern = /node_modules\/((?:@[^/\s]+\/)?[^/\s]+)\//g;
  let moduleCount = 0;
  const inlined = new Set<string>();
  const inlinedPackages = new Set<string>();
  for (const { moduleIds } of Object.values(record.chunks)) {
    for (const moduleId of moduleIds) {
      moduleCount += 1;
      for (const candidate of moduleId.replaceAll("\\", "/").matchAll(packagePattern)) {
        const name = candidate[1];
        if (name === undefined || name === ".pnpm") continue;
        inlinedPackages.add(name);
        if (isExternalCliDependency(name)) inlined.add(name);
      }
    }
  }
  return {
    moduleCount,
    inlined: [...inlined].sort(),
    inlinedPackages: [...inlinedPackages].sort(),
    problems,
  };
}

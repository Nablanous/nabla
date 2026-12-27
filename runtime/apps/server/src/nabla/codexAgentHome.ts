// @effect-diagnostics-next-line nodeBuiltinImport:off - Effect's symlink has no Windows junction type and lacks utimes for copy-sync fallback.
import * as NodeFSP from "node:fs/promises";

import {
  isNablaInstanceId,
  type ProviderInstanceId,
  type ServerProviderSkill,
} from "@nabla-engine/contracts";
import { writeFileStringAtomically } from "@nabla-engine/shared/atomicWrite";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Digest from "effect/crypto/Digest";
import * as Effect from "effect/Effect";
import * as Hex from "effect/encoding/Hex";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";

import type { CodexHomeLayout } from "../provider/Drivers/CodexHomeLayout.ts";

// Del uses a backend-managed CODEX_HOME (`del-codex`) with its own relay config.toml.
const CODEX_DEL_INSTANCE_ID = "nabla-del";

/** Feature flags forced off/on for specialized Codex agents so only built-ins and overlay MCPs load. */
export const CODEX_AGENT_ISOLATED_FEATURES = {
  apps: false,
  plugins: false,
  remote_plugin: false,
  plugin_sharing: false,
  hooks: false,
  skip_host_skill_discovery: true,
  skill_mcp_dependency_install: false,
} as const;

// Session history and locks stay shared so existing threads resume; config, skills, plugins, hooks,
// rules, and user AGENTS.md are intentionally excluded.
const SHARED_STATE_DIRECTORIES = [
  "sessions",
  "archived_sessions",
  "sqlite",
  "thread-writer-locks",
] as const;

const EXCLUDED_HOME_ENTRIES = [
  "skills",
  "plugins",
  "cache",
  "hooks",
  "hooks.json",
  "rules",
  "AGENTS.md",
  "AGENTS.override.md",
] as const;

const MAX_HOST_SKILL_DEPTH = 4;
const MAX_HOST_SKILL_ENTRIES = 1_024;
let tempFileCounter = 0;

export interface CodexAgentHomeLayout {
  readonly instanceId: ProviderInstanceId;
  readonly isolatedHomePath: string;
  readonly sharedStateHomePath: string;
  readonly sourceAuthHomePath: string;
  readonly continuationKey: string;
}

export type CodexAgentAuthSyncMode = "symlink" | "copy" | "none";

export class CodexAgentHomeError extends Schema.TaggedError<CodexAgentHomeError>()(
  "CodexAgentHomeError",
  {
    instanceId: Schema.String,
    operation: Schema.String,
    path: Schema.String,
    cause: Schema.Defect(),
  },
) {
  override get message(): string {
    return `Codex isolated agent home operation '${this.operation}' failed for '${this.path}'.`;
  }
}

/** True when a Codex instance should run in a dedicated isolated CODEX_HOME. */
export function usesIsolatedCodexAgentHome(instanceId: ProviderInstanceId): boolean {
  return isNablaInstanceId(instanceId) && instanceId !== CODEX_DEL_INSTANCE_ID;
}

/** Specialized agents never expose user-scope Codex skills in the composer. */
export function filterCodexAgentSkills(
  instanceId: ProviderInstanceId,
  skills: ReadonlyArray<ServerProviderSkill>,
): ReadonlyArray<ServerProviderSkill> {
  if (!isNablaInstanceId(instanceId)) return skills;
  return skills.filter((skill) => skill.scope !== "user");
}

/** Hashes the instance ID under stateDir so each specialized Codex agent gets a clean CODEX_HOME. */
export const resolveCodexAgentHomeLayout = Effect.fn("resolveCodexAgentHomeLayout")(
  function* (input: {
    readonly stateDir: string;
    readonly instanceId: ProviderInstanceId;
    readonly baseLayout: CodexHomeLayout;
  }): Effect.fn.Return<CodexAgentHomeLayout, never, Digest.Digest | Path.Path> {
    const digest = yield* Digest.Digest;
    const path = yield* Path.Path;
    const key = Hex.encode(
      yield* digest.digest(Digest.sha256, new TextEncoder().encode(input.instanceId)),
    ).slice(0, 16);
    return {
      instanceId: input.instanceId,
      isolatedHomePath: path.join(input.stateDir, "providers", "codex", "agents", key),
      sharedStateHomePath: input.baseLayout.sharedHomePath,
      sourceAuthHomePath: input.baseLayout.effectiveHomePath ?? input.baseLayout.sharedHomePath,
      continuationKey: input.baseLayout.continuationKey,
    };
  },
);

function errnoCode(cause: unknown): string | undefined {
  if (
    typeof cause === "object" &&
    cause !== null &&
    "code" in cause &&
    typeof cause.code === "string"
  ) {
    return cause.code;
  }
  return undefined;
}

function isSymlinkPermissionError(cause: unknown): boolean {
  const code = errnoCode(cause);
  return code === "EPERM" || code === "EACCES" || code === "ENOTSUP" || code === "EINVAL";
}

/**
 * Finds SKILL.md paths under the real OS home's `.agents/skills` without reading file contents.
 * On Windows, Codex still discovers OS-home `.agents/skills` even when CODEX_HOME is isolated.
 */
export const discoverHostAgentSkillPaths = Effect.fn("discoverHostAgentSkillPaths")(function* (
  userHome: string,
): Effect.fn.Return<ReadonlyArray<string>, never, Path.Path> {
  const path = yield* Path.Path;
  const root = path.join(userHome, ".agents", "skills");
  return yield* Effect.promise(async () => {
    const found = new Set<string>();
    const visitedDirs = new Set<string>();
    let seenEntries = 0;

    const walk = async (directory: string, depth: number): Promise<void> => {
      if (depth > MAX_HOST_SKILL_DEPTH || seenEntries >= MAX_HOST_SKILL_ENTRIES) return;
      let resolvedDir: string;
      try {
        resolvedDir = await NodeFSP.realpath(directory);
      } catch {
        return;
      }
      if (visitedDirs.has(resolvedDir)) return;
      visitedDirs.add(resolvedDir);

      let entries;
      try {
        entries = await NodeFSP.readdir(directory, { withFileTypes: true });
      } catch {
        return;
      }
      for (const entry of entries) {
        if (seenEntries >= MAX_HOST_SKILL_ENTRIES) break;
        seenEntries += 1;
        const fullPath = path.join(directory, entry.name);
        if (entry.isFile() && entry.name.toLowerCase() === "skill.md") {
          found.add(fullPath.replaceAll("\\", "/"));
          continue;
        }
        if (entry.isDirectory() || entry.isSymbolicLink()) {
          await walk(fullPath, depth + 1);
        }
      }
    };

    await walk(root, 0);
    return [...found].toSorted();
  });
});

/** Builds the minimal Nabla-managed config.toml for an isolated specialized Codex agent. */
export function buildCodexAgentConfigToml(hostSkillPaths: ReadonlyArray<string>): string {
  const lines = [
    "# Managed by Nabla for an isolated specialized agent.",
    "check_for_update_on_startup = false",
    "",
    "[features]",
    ...Object.entries(CODEX_AGENT_ISOLATED_FEATURES).map(([key, value]) => `${key} = ${value}`),
    "",
  ];
  for (const skillPath of hostSkillPaths) {
    lines.push("[[skills.config]]", `path = ${JSON.stringify(skillPath)}`, "enabled = false", "");
  }
  return lines.join("\n");
}

const ensureDirectoryLink = Effect.fn("codexAgentHome.ensureDirectoryLink")(function* (input: {
  readonly instanceId: ProviderInstanceId;
  readonly targetPath: string;
  readonly linkPath: string;
  readonly platform: NodeJS.Platform;
  readonly replaceableLocalLocks?: boolean;
}): Effect.fn.Return<void, CodexAgentHomeError, FileSystem.FileSystem | Path.Path> {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const wrap = (operation: string, target: string) => (cause: unknown) =>
    new CodexAgentHomeError({ instanceId: input.instanceId, operation, path: target, cause });

  yield* fs
    .makeDirectory(input.targetPath, { recursive: true })
    .pipe(Effect.mapError(wrap("makeDirectory", input.targetPath)));

  const linkKind = yield* Effect.tryPromise({
    try: async () => {
      try {
        const target = await NodeFSP.readlink(input.linkPath);
        return {
          kind: "symlink" as const,
          resolved: path.resolve(path.dirname(input.linkPath), target),
        };
      } catch (error) {
        const code = errnoCode(error);
        if (code === "ENOENT") return { kind: "missing" as const };
        if (code === "EINVAL" || code === "UNKNOWN") return { kind: "notSymlink" as const };
        throw error;
      }
    },
    catch: wrap("readlink", input.linkPath),
  });

  const normalizedTarget = path.resolve(input.targetPath);
  if (linkKind.kind === "symlink") {
    if (linkKind.resolved === normalizedTarget) return;
    yield* fs.remove(input.linkPath).pipe(Effect.mapError(wrap("remove", input.linkPath)));
  } else if (linkKind.kind === "notSymlink") {
    if (input.replaceableLocalLocks) {
      const names = yield* fs
        .readDirectory(input.linkPath)
        .pipe(Effect.orElseSucceed((): ReadonlyArray<string> => []));
      if (names.some((name) => name.endsWith(".lock") && name !== ".coordination.lock")) {
        return;
      }
      yield* fs
        .remove(input.linkPath, { recursive: true })
        .pipe(Effect.mapError(wrap("remove", input.linkPath)));
    } else {
      return;
    }
  }

  yield* Effect.tryPromise({
    try: () =>
      NodeFSP.symlink(
        normalizedTarget,
        input.linkPath,
        input.platform === "win32" ? "junction" : "dir",
      ),
    catch: wrap("symlink", input.linkPath),
  });
});

const removeStaleSymlink = Effect.fn("codexAgentHome.removeStaleSymlink")(function* (
  entryPath: string,
): Effect.fn.Return<void, never, FileSystem.FileSystem> {
  const fs = yield* FileSystem.FileSystem;
  const isSymlink = yield* Effect.tryPromise({
    try: async () => {
      await NodeFSP.readlink(entryPath);
      return true;
    },
    catch: () => false,
  }).pipe(Effect.orElseSucceed(() => false));
  if (isSymlink) {
    yield* fs.remove(entryPath).pipe(Effect.ignore);
  }
});

const tryLinkFile = (instanceId: ProviderInstanceId, sourcePath: string, linkPath: string) =>
  Effect.tryPromise({
    try: async () => {
      try {
        const existing = await NodeFSP.readlink(linkPath);
        if (existing === sourcePath) return true;
      } catch (error) {
        const code = errnoCode(error);
        if (code !== "ENOENT" && code !== "EINVAL" && code !== "UNKNOWN") {
          throw error;
        }
      }
      tempFileCounter += 1;
      const tempLink = `${linkPath}.${process.pid}.${tempFileCounter}.link.tmp`;
      try {
        await NodeFSP.symlink(sourcePath, tempLink, "file");
      } catch (error) {
        await NodeFSP.unlink(tempLink).catch(() => undefined);
        throw error;
      }
      try {
        await NodeFSP.rename(tempLink, linkPath);
      } catch {
        await NodeFSP.unlink(linkPath).catch(() => undefined);
        try {
          await NodeFSP.rename(tempLink, linkPath);
        } catch (retryError) {
          await NodeFSP.unlink(tempLink).catch(() => undefined);
          throw retryError;
        }
      }
      return true;
    },
    catch: (cause) =>
      new CodexAgentHomeError({ instanceId, operation: "symlink", path: linkPath, cause }),
  });

async function copyFileAtomically(
  path: Path.Path,
  sourcePath: string,
  targetPath: string,
): Promise<void> {
  const [bytes, stats] = await Promise.all([
    NodeFSP.readFile(sourcePath),
    NodeFSP.stat(sourcePath),
  ]);
  tempFileCounter += 1;
  const tempPath = `${targetPath}.${process.pid}.${tempFileCounter}.tmp`;
  await NodeFSP.mkdir(path.dirname(targetPath), { recursive: true }).catch(() => undefined);
  await NodeFSP.writeFile(tempPath, bytes, { mode: 0o600 });
  try {
    await NodeFSP.rename(tempPath, targetPath);
  } catch (error) {
    await NodeFSP.unlink(tempPath).catch(() => undefined);
    throw error;
  }
  await NodeFSP.utimes(targetPath, stats.atime, stats.mtime).catch(() => undefined);
}

/**
 * Shares auth.json (and auth.lock) between the account home and isolated agent home.
 * Uses a file symlink when the platform permits it, and falls back to mtime-aware bidirectional
 * atomic copy sync on Windows hosts without symlink privilege.
 */
export const syncCodexAgentAuth = Effect.fn("syncCodexAgentAuth")(function* (
  layout: CodexAgentHomeLayout,
): Effect.fn.Return<CodexAgentAuthSyncMode, CodexAgentHomeError, Path.Path> {
  const path = yield* Path.Path;
  const sourceAuth = path.resolve(layout.sourceAuthHomePath, "auth.json");
  const isolatedAuth = path.resolve(layout.isolatedHomePath, "auth.json");
  const sourceLock = path.resolve(layout.sourceAuthHomePath, "auth.lock");
  const isolatedLock = path.resolve(layout.isolatedHomePath, "auth.lock");
  const wrap = (operation: string, target: string) => (cause: unknown) =>
    new CodexAgentHomeError({ instanceId: layout.instanceId, operation, path: target, cause });

  const sourceStats = yield* Effect.tryPromise({
    try: () => NodeFSP.stat(sourceAuth),
    catch: () => undefined,
  }).pipe(Effect.orElseSucceed(() => undefined));

  if (sourceStats === undefined) {
    yield* Effect.tryPromise({
      try: () => NodeFSP.unlink(isolatedAuth),
      catch: () => undefined,
    }).pipe(Effect.ignore);
    yield* Effect.tryPromise({
      try: () => NodeFSP.unlink(isolatedLock),
      catch: () => undefined,
    }).pipe(Effect.ignore);
    return "none";
  }

  // Already symlinked directly to sourceAuth.
  const existingLinkTarget = yield* Effect.tryPromise({
    try: async () => path.resolve(path.dirname(isolatedAuth), await NodeFSP.readlink(isolatedAuth)),
    catch: () => undefined,
  }).pipe(Effect.orElseSucceed(() => undefined));
  if (existingLinkTarget === sourceAuth) {
    return "symlink";
  }

  // Preserve any newer token refresh from a previous copy-mode run before relinking.
  const isolatedStats = yield* Effect.tryPromise({
    try: () => NodeFSP.stat(isolatedAuth),
    catch: () => undefined,
  }).pipe(Effect.orElseSucceed(() => undefined));

  if (isolatedStats !== undefined && isolatedStats.mtimeMs > sourceStats.mtimeMs) {
    yield* Effect.tryPromise({
      try: () => copyFileAtomically(path, isolatedAuth, sourceAuth),
      catch: wrap("syncAuthWriteBack", sourceAuth),
    });
  }

  const linked = yield* tryLinkFile(layout.instanceId, sourceAuth, isolatedAuth).pipe(
    Effect.catchIf(
      (error) => isSymlinkPermissionError(error.cause),
      () => Effect.succeed(false),
    ),
  );
  if (linked) {
    // Share auth.lock when auth.json is symlinked so Codex serializes token refreshes.
    yield* tryLinkFile(layout.instanceId, sourceLock, isolatedLock).pipe(Effect.ignore);
    return "symlink";
  }

  // Symlinks are restricted (e.g. Windows without Developer Mode): copy the newer auth.json.
  const needsCopyToIsolated =
    isolatedStats === undefined ||
    isolatedStats.mtimeMs < sourceStats.mtimeMs ||
    (isolatedStats.mtimeMs === sourceStats.mtimeMs && isolatedStats.size !== sourceStats.size);
  if (needsCopyToIsolated) {
    yield* Effect.tryPromise({
      try: () => copyFileAtomically(path, sourceAuth, isolatedAuth),
      catch: wrap("syncAuthCopy", isolatedAuth),
    });
  }
  return "copy";
});

/** Prepares the isolated CODEX_HOME: shared session dirs, shared auth, clean config.toml. */
export const materializeCodexAgentHome = Effect.fn("materializeCodexAgentHome")(function* (
  layout: CodexAgentHomeLayout,
  options?: { readonly platform?: NodeJS.Platform; readonly userHome?: string },
): Effect.fn.Return<
  { readonly authMode: CodexAgentAuthSyncMode },
  CodexAgentHomeError,
  FileSystem.FileSystem | Path.Path
> {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const platform = options?.platform ?? (yield* HostProcess.Platform);
  const userHome = options?.userHome ?? (yield* HostProcess.HomeDirectory);
  const wrap = (operation: string, target: string) => (cause: unknown) =>
    new CodexAgentHomeError({ instanceId: layout.instanceId, operation, path: target, cause });

  yield* fs
    .makeDirectory(layout.isolatedHomePath, { recursive: true, mode: 0o700 })
    .pipe(Effect.mapError(wrap("makeDirectory", layout.isolatedHomePath)));
  if (platform !== "win32") {
    yield* fs.chmod(layout.isolatedHomePath, 0o700).pipe(Effect.ignore);
  }

  for (const entryName of EXCLUDED_HOME_ENTRIES) {
    yield* removeStaleSymlink(path.join(layout.isolatedHomePath, entryName));
  }

  for (const directory of SHARED_STATE_DIRECTORIES) {
    yield* ensureDirectoryLink({
      instanceId: layout.instanceId,
      targetPath: path.join(layout.sharedStateHomePath, directory),
      linkPath: path.join(layout.isolatedHomePath, directory),
      platform,
      replaceableLocalLocks: directory === "thread-writer-locks",
    });
  }

  const authMode = yield* syncCodexAgentAuth(layout);

  const hostSkillPaths = yield* discoverHostAgentSkillPaths(userHome);
  const configText = buildCodexAgentConfigToml(hostSkillPaths);
  const configPath = path.join(layout.isolatedHomePath, "config.toml");
  const existingConfig = yield* fs
    .readFileString(configPath)
    .pipe(Effect.orElseSucceed(() => undefined));
  if (existingConfig !== configText) {
    yield* writeFileStringAtomically({ filePath: configPath, contents: configText }).pipe(
      Effect.mapError(wrap("writeConfig", configPath)),
    );
  }

  return { authMode };
});

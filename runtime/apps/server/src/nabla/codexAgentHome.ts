// @effect-diagnostics-next-line nodeBuiltinImport:off - Effect's symlink has no Windows junction type and lacks utimes for copy-sync fallback.
import * as NodeFSP from "node:fs/promises";
// @effect-diagnostics-next-line nodeBuiltinImport:off - The copy fallback waits inside one file-system promise.
import * as NodeTimersPromises from "node:timers/promises";

import {
  isNablaInstanceId,
  type ProviderInstanceId,
  type ServerProviderSkill,
} from "@nabla-engine/contracts";
import { isWindowsRenameLock, writeFileStringAtomically } from "@nabla-engine/shared/atomicWrite";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Digest from "effect/crypto/Digest";
import * as Effect from "effect/Effect";
import * as Hex from "effect/encoding/Hex";
import * as FileSystem from "effect/FileSystem";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as PlatformError from "effect/PlatformError";
import * as Schedule from "effect/Schedule";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";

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
  readonly sharedWindowsHome?: { readonly legacyHome: string };
  readonly sharedStateHomePath: string;
  readonly sourceAuthHomePath: string;
  readonly continuationKey: string;
}

export type CodexAgentAuthSyncMode = "symlink" | "shared" | "copy" | "none";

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

// Codex 0.179 rejects hard-linked auth.json on Windows. Only the two stable lock
// files can be hard-linked. A common clean agent home keeps atomic replacements
// visible to every agent without exposing the account's config, hooks or skills.
async function useSharedWindowsHome(
  path: Path.Path,
  account: string,
  common: string,
): Promise<boolean> {
  if (sharedWindowsHomes.has(common)) return true;
  const parent = path.dirname(common);
  await NodeFSP.mkdir(parent, { recursive: true, mode: 0o700 });
  const probe = path.join(parent, `.link-${process.pid}-${++tempFileCounter}`);
  try {
    await NodeFSP.symlink(path.join(parent, "probe"), probe, "file");
  } catch (error) {
    if (!isSymlinkPermissionError(error)) throw error;
    if (!(await linkWindowsLocks(path, account, common))) return false;
    sharedWindowsHomes.add(common);
    return true;
  }
  await NodeFSP.unlink(probe);
  return false;
}

async function linkWindowsLocks(path: Path.Path, account: string, common: string) {
  await NodeFSP.mkdir(account, { recursive: true, mode: 0o700 });
  await NodeFSP.mkdir(common, { recursive: true, mode: 0o700 });
  if (!(await NodeFSP.lstat(common)).isDirectory()) return false;
  for (const name of ["auth.lock", "auth.json.lock"]) {
    const source = path.join(account, name);
    const target = path.join(common, name);
    const handle = await NodeFSP.open(source, "a", 0o600);
    await handle.close();
    try {
      await NodeFSP.link(source, target);
    } catch (error) {
      if (errnoCode(error) !== "EEXIST") throw error;
      const owner = await NodeFSP.stat(source, { bigint: true });
      const agent = await NodeFSP.lstat(target, { bigint: true });
      if (agent.isFile() && owner.dev === agent.dev && owner.ino === agent.ino) continue;
      await NodeFSP.unlink(target);
      await NodeFSP.link(source, target);
    }
  }
  return true;
}

const homeLock = Semaphore.makeUnsafe(1);
// The driver and adapter resolve independently. Only pin successfully linked homes.
const sharedWindowsHomes = new Set<string>();

function isWindowsFileBusy({ cause }: CodexAgentHomeError) {
  if (PlatformError.isPlatformError(cause)) return isWindowsRenameLock(cause);
  const code = errnoCode(cause);
  return code === "EBUSY" || code === "EPERM" || code === "EACCES";
}

const withHomeLock = <A, R>(operation: Effect.Effect<A, CodexAgentHomeError, R>) =>
  Effect.retry(homeLock.withPermit(operation), {
    while: isWindowsFileBusy,
    times: 3,
    schedule: Schedule.spaced("30 millis"),
  });

/** Agent homes are isolated from the account's configuration and keyed under stateDir. */
export const resolveCodexAgentHomeLayout = Effect.fn("resolveCodexAgentHomeLayout")(
  function* (input: {
    readonly stateDir: string;
    readonly instanceId: ProviderInstanceId;
    readonly baseLayout: CodexHomeLayout;
  }): Effect.fn.Return<CodexAgentHomeLayout, never, Digest.Digest | Path.Path> {
    const digest = yield* Digest.Digest;
    const path = yield* Path.Path;
    const key = (value: string) =>
      digest
        .digest(Digest.sha256, new TextEncoder().encode(value))
        .pipe(Effect.map((bytes) => Hex.encode(bytes).slice(0, 16)));
    const parent = path.join(input.stateDir, "providers", "codex", "agents");
    const sharedStateHomePath = input.baseLayout.sharedHomePath;
    const sourceAuthHomePath = input.baseLayout.effectiveHomePath ?? sharedStateHomePath;
    const layout = {
      instanceId: input.instanceId,
      isolatedHomePath: path.join(parent, yield* key(input.instanceId)),
      sharedStateHomePath,
      sourceAuthHomePath,
      continuationKey: input.baseLayout.continuationKey,
    };
    if ((yield* HostProcess.Platform) !== "win32") return layout;

    const accountKey = yield* key(`${sourceAuthHomePath}\0${sharedStateHomePath}`);
    const common = path.join(parent, `shared-${accountKey}`);
    const shared = yield* Effect.tryPromise({
      try: () => useSharedWindowsHome(path, sourceAuthHomePath, common),
      catch: (cause) =>
        new CodexAgentHomeError({
          instanceId: input.instanceId,
          operation: "linkWindowsLocks",
          path: common,
          cause,
        }),
    }).pipe(
      withHomeLock,
      Effect.orElseSucceed(() => false),
    );
    return shared
      ? {
          ...layout,
          isolatedHomePath: common,
          sharedWindowsHome: { legacyHome: layout.isolatedHomePath },
        }
      : layout;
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

async function fileVersion(file: string, followLink = false): Promise<string | undefined> {
  try {
    const info = await (followLink ? NodeFSP.stat : NodeFSP.lstat)(file, { bigint: true });
    if (!info.isFile()) throw new Error("Expected a regular Codex sign-in file.");
    return `${info.dev}:${info.ino}:${info.mtimeNs}:${info.size}`;
  } catch (error) {
    if (errnoCode(error) === "ENOENT") return undefined;
    throw error;
  }
}

const decodeRefresh = Schema.decodeUnknownOption(
  Schema.fromJsonString(
    Schema.Struct({
      tokens: Schema.optional(
        Schema.NullOr(Schema.Struct({ account_id: Schema.optional(Schema.NullOr(Schema.String)) })),
      ),
      last_refresh: Schema.optional(Schema.NullOr(Schema.String)),
    }),
  ),
);

/** Which copy holds the valid sign-in. `unchangedOwner`: the account file is still the one the agents were given. */
async function newestSignIn(
  source: string,
  agent: string,
  unchangedOwner: boolean,
): Promise<"account" | "agent" | "writing"> {
  const owner = decodeRefresh(await NodeFSP.readFile(source, "utf8"));
  const candidate = decodeRefresh(await NodeFSP.readFile(agent, "utf8"));
  // Codex before 0.167 rewrites auth.json in place, so a half-written file says nothing yet.
  if (Option.isNone(owner) || Option.isNone(candidate)) return "writing";
  const current = owner.value;
  const next = candidate.value;
  const account = current.tokens?.account_id?.trim() || undefined;
  if (!current.tokens !== !next.tokens) return "account";
  if (account !== (next.tokens?.account_id?.trim() || undefined)) return "account";
  if (current.last_refresh && next.last_refresh) {
    const newer = Date.parse(next.last_refresh) > Date.parse(current.last_refresh);
    // Without an account id only the stamp ties the refresh to this login.
    return newer && (account !== undefined || unchangedOwner) ? "agent" : "account";
  }
  return unchangedOwner ? "agent" : "account";
}

async function copyWindowsAuth(
  source: string,
  agent: string,
  ownerVersion: string,
  agentVersion: string | undefined,
  writeBack: boolean,
) {
  const from = writeBack ? agent : source;
  // Only the account may be a symlink. Rename beside its target to preserve the link.
  const to = writeBack ? await NodeFSP.realpath(source) : agent;
  const temp = `${to}.${process.pid}.${++tempFileCounter}.tmp`;
  await NodeFSP.copyFile(from, temp, NodeFSP.constants.COPYFILE_EXCL);
  try {
    const version = await fileVersion(temp);
    if (
      (await fileVersion(agent)) !== agentVersion ||
      (await fileVersion(source, true)) !== ownerVersion
    ) {
      return undefined;
    }
    await NodeFSP.rename(temp, to);
    return version;
  } finally {
    await NodeFSP.unlink(temp).catch(() => undefined);
  }
}

async function retireLegacyAuth(source: string, legacy: string, old: string) {
  if (!(await NodeFSP.lstat(legacy)).isDirectory()) return;
  // Never follow a legacy link into another account.
  if ((await NodeFSP.lstat(old)).isFile()) {
    const version = await fileVersion(old);
    if (!version) return;
    const ownerVersion = await fileVersion(source, true);
    // The account link itself may still point at this file.
    if (
      ownerVersion === version &&
      (await NodeFSP.realpath(source)) === (await NodeFSP.realpath(old))
    )
      return;
    if (ownerVersion && (await newestSignIn(source, old, false)) === "agent") {
      if (!(await copyWindowsAuth(source, old, ownerVersion, version, true))) return;
    }
    if ((await fileVersion(old)) !== version) return;
  }
  await NodeFSP.unlink(old);
}

// The stamp contains file identities only. A failed stamp or account rewrite
// needs a same-account refresh comparison before either copy is replaced.
async function syncWindowsAuth(source: string, agent: string): Promise<CodexAgentAuthSyncMode> {
  const stamp = `${agent}.sync`;
  const previous = (await fileVersion(stamp)) ? await NodeFSP.readFile(stamp, "utf8") : "";
  for (let attempt = 0; attempt < 3; attempt++) {
    const ownerVersion = await fileVersion(source, true);
    const agentVersion = await fileVersion(agent);
    if (!ownerVersion) {
      if (agentVersion) await NodeFSP.unlink(agent);
      if (previous) await NodeFSP.unlink(stamp);
      return "none";
    }
    if (agentVersion && previous === `${ownerVersion} ${agentVersion}`) return "shared";

    const newest = agentVersion
      ? await newestSignIn(source, agent, previous.startsWith(`${ownerVersion} `))
      : "account";
    if (newest === "writing" && attempt < 2) {
      await NodeTimersPromises.setTimeout(25);
      continue;
    }
    // A file that stays unreadable is replaced by the account's.
    const writeBack = newest === "agent";
    const version = await copyWindowsAuth(source, agent, ownerVersion, agentVersion, writeBack);
    if (!version) continue;
    const next = writeBack ? `${version} ${agentVersion}` : `${ownerVersion} ${version}`;
    const stampTemp = `${stamp}.${process.pid}.${++tempFileCounter}.tmp`;
    try {
      await NodeFSP.writeFile(stampTemp, next, { mode: 0o600, flag: "wx" });
      await NodeFSP.rename(stampTemp, stamp);
    } finally {
      await NodeFSP.unlink(stampTemp).catch(() => undefined);
    }
    return "shared";
  }
  throw new Error("Codex sign-in changed repeatedly during synchronization.");
}

/** Prefer file symlinks. Keep per-agent copies only where sharing is unavailable. */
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

  if (layout.sharedWindowsHome) {
    return yield* Effect.tryPromise({
      try: () => syncWindowsAuth(sourceAuth, isolatedAuth),
      catch: wrap("syncWindowsAuth", isolatedAuth),
    }).pipe(withHomeLock);
  }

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

const prepareHome = Effect.fn("codexAgentHome.prepareHome")(function* (
  layout: CodexAgentHomeLayout,
  platform: NodeJS.Platform,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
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

  const legacy = layout.sharedWindowsHome?.legacyHome;
  if (legacy && path.relative(layout.sourceAuthHomePath, legacy) !== "") {
    const source = path.join(layout.sourceAuthHomePath, "auth.json");
    yield* Effect.tryPromise({
      try: () => retireLegacyAuth(source, legacy, path.join(legacy, "auth.json")),
      catch: wrap("removeLegacyAuth", legacy),
    }).pipe(
      Effect.catchIf(
        (error) => errnoCode(error.cause) === "ENOENT",
        () => Effect.void,
      ),
      Effect.catchIf(isWindowsFileBusy, () =>
        Effect.logWarning(
          "Codex's old sign-in copy is busy. Cleanup will retry on the next start.",
        ),
      ),
    );
  }
});

const writeConfig = Effect.fn("codexAgentHome.writeConfig")(function* (
  layout: CodexAgentHomeLayout,
  configText: string,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const configPath = path.join(layout.isolatedHomePath, "config.toml");
  const wrap = (operation: string) => (cause: unknown) =>
    new CodexAgentHomeError({ instanceId: layout.instanceId, operation, path: configPath, cause });
  const existingConfig = yield* fs.readFileString(configPath).pipe(
    Effect.catchIf(
      (error) => !layout.sharedWindowsHome || error.reason._tag === "NotFound",
      () => Effect.undefined,
    ),
    Effect.mapError(wrap("readConfig")),
  );
  if (existingConfig !== configText) {
    yield* writeFileStringAtomically({ filePath: configPath, contents: configText }).pipe(
      Effect.mapError(wrap("writeConfig")),
    );
  }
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
  const platform = options?.platform ?? (yield* HostProcess.Platform);
  const userHome = options?.userHome ?? (yield* HostProcess.HomeDirectory);
  const prepare = prepareHome(layout, platform);
  if (layout.sharedWindowsHome) {
    const skills = yield* discoverHostAgentSkillPaths(userHome);
    const configure = writeConfig(layout, buildCodexAgentConfigToml(skills));
    yield* withHomeLock(prepare.pipe(Effect.andThen(configure)));
    // File watchers also call auth sync. It takes the same non-reentrant lock.
    return { authMode: yield* syncCodexAgentAuth(layout) };
  }

  yield* prepare;
  const authMode = yield* syncCodexAgentAuth(layout);
  const skills = yield* discoverHostAgentSkillPaths(userHome);
  yield* writeConfig(layout, buildCodexAgentConfigToml(skills));
  return { authMode };
});

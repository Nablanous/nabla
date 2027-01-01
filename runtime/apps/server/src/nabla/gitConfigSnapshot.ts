import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Semaphore from "effect/Semaphore";
import * as HostProcess from "@nabla-engine/shared/HostProcess";

import type * as GitVcsDriver from "../vcs/GitVcsDriver.ts";

// Allowlist only: never run `git config --list`, which would expose credentials such as http.*.extraheader.
const GIT_CONFIG_SNAPSHOT_PATTERN =
  "^(status\\.showuntrackedfiles|remote\\.pushdefault|branch\\.autosetupmerge|remote\\..+\\.url|branch\\..+\\.(nabla-engine-merge-base-ref|nabla-engine-merge-base|gh-merge-base|remote|merge|pushremote))$";

const ALLOWED_SNAPSHOT_KEY_RE = new RegExp(GIT_CONFIG_SNAPSHOT_PATTERN);

type GitExecute = GitVcsDriver.GitVcsDriver["Service"]["execute"];

interface GitConfigValuePair {
  readonly first: string;
  last: string;
}

interface CwdSnapshotEntry {
  readonly mutex: Semaphore.Semaphore;
  loaded: boolean;
  values: ReadonlyMap<string, GitConfigValuePair> | null;
}

interface GitConfigSnapshotState {
  readonly load: (
    cwd: string,
    execute: GitExecute,
  ) => Effect.Effect<ReadonlyMap<string, GitConfigValuePair> | null>;
  readonly invalidate: () => void;
}

const GitConfigSnapshot = Context.Reference<GitConfigSnapshotState | null>(
  "@nabla-engine/server/nabla/GitConfigSnapshot",
  {
    defaultValue: () => null,
  },
);

function normalizeConfigKey(key: string): string | null {
  const firstDot = key.indexOf(".");
  const lastDot = key.lastIndexOf(".");
  if (firstDot <= 0 || lastDot === key.length - 1) return null;
  const section = key.slice(0, firstDot).toLowerCase();
  const variable = key.slice(lastDot + 1).toLowerCase();
  if (firstDot === lastDot) return `${section}.${variable}`;
  const subsection = key.slice(firstDot + 1, lastDot);
  return subsection.length > 0 ? `${section}.${subsection}.${variable}` : null;
}

function normalizeCwdKey(cwd: string, isWindows: boolean): string {
  const normalized = isWindows ? cwd.replaceAll("/", "\\").toLowerCase() : cwd;
  return normalized.length > 1 ? normalized.replace(/[\\/]+$/, "") : normalized;
}

function parseGitConfigNullOutput(stdout: string): ReadonlyMap<string, GitConfigValuePair> | null {
  const values = new Map<string, GitConfigValuePair>();
  if (stdout.length === 0) return values;
  // Every `--null` record ends with NUL; a missing terminator means incomplete output.
  if (!stdout.endsWith("\0")) return null;
  for (const entry of stdout.slice(0, -1).split("\0")) {
    const newlineIndex = entry.indexOf("\n");
    const rawKey = newlineIndex === -1 ? entry : entry.slice(0, newlineIndex);
    const rawValue = newlineIndex === -1 ? "" : entry.slice(newlineIndex + 1);
    const normalizedKey = normalizeConfigKey(rawKey);
    if (normalizedKey === null || !ALLOWED_SNAPSHOT_KEY_RE.test(normalizedKey)) continue;
    const existing = values.get(normalizedKey);
    if (existing === undefined) {
      values.set(normalizedKey, { first: rawValue, last: rawValue });
    } else {
      existing.last = rawValue;
    }
  }
  return values;
}

function makeGitConfigSnapshot(
  parent: GitConfigSnapshotState | null = null,
): GitConfigSnapshotState {
  let invalidated = false;
  const entries = new Map<string, CwdSnapshotEntry>();

  const invalidate = () => {
    invalidated = true;
    entries.clear();
    parent?.invalidate();
  };

  // Reuses one config read per cwd within a status pass; tracing stays on git.execute.
  const load = Effect.fnUntraced(function* (cwd: string, execute: GitExecute) {
    if (invalidated) return null;
    const isWindows = yield* HostProcess.isWindows;
    const cwdKey = normalizeCwdKey(cwd, isWindows);
    let entry = entries.get(cwdKey);
    if (entry === undefined) {
      entry = {
        mutex: Semaphore.makeUnsafe(1),
        loaded: false,
        values: null,
      };
      entries.set(cwdKey, entry);
    }
    if (entry.loaded) return invalidated ? null : entry.values;

    return yield* entry.mutex.withPermits(1)(
      Effect.gen(function* () {
        if (invalidated) return null;
        if (entry.loaded) return entry.values;
        const result = yield* execute({
          operation: "GitConfigSnapshot.load",
          cwd,
          args: ["config", "--null", "--get-regexp", GIT_CONFIG_SNAPSHOT_PATTERN],
          allowNonZeroExit: true,
          appendTruncationMarker: true,
        }).pipe(Effect.catchTags({ GitCommandError: () => Effect.succeed(null) }));
        if (invalidated) return null;
        let parsed: ReadonlyMap<string, GitConfigValuePair> | null = null;
        if (result !== null && !result.stdoutTruncated) {
          if (result.exitCode === 1) {
            parsed = result.stdout.length === 0 ? new Map<string, GitConfigValuePair>() : null;
          } else if (result.exitCode === 0) {
            parsed = parseGitConfigNullOutput(result.stdout);
          }
        }
        entry.loaded = true;
        entry.values = parsed;
        return parsed;
      }),
    );
  });

  return { load, invalidate };
}

export const withGitConfigSnapshot = <A, E, R>(
  effect: Effect.Effect<A, E, R>,
): Effect.Effect<A, E, R> =>
  Effect.flatMap(GitConfigSnapshot, (parent) =>
    Effect.provideService(effect, GitConfigSnapshot, makeGitConfigSnapshot(parent)),
  );

export const invalidateGitConfigSnapshot: Effect.Effect<void> = Effect.map(
  GitConfigSnapshot,
  (snapshot) => {
    snapshot?.invalidate();
  },
);

// Wraps an existing config read so tracing stays on the caller's git operation.
const readSnapshotValue = Effect.fnUntraced(function* <E, R>(
  cwd: string,
  key: string,
  execute: GitExecute,
  fallback: Effect.Effect<string | null, E, R>,
  select: (pair: GitConfigValuePair) => string | null,
) {
  const snapshot = yield* GitConfigSnapshot;
  if (snapshot === null) return yield* fallback;
  const normalizedKey = normalizeConfigKey(key);
  if (normalizedKey === null || !ALLOWED_SNAPSHOT_KEY_RE.test(normalizedKey)) {
    return yield* fallback;
  }
  const values = yield* snapshot.load(cwd, execute);
  if (values === null) return yield* fallback;
  const pair = values.get(normalizedKey);
  return pair === undefined ? null : select(pair);
});

export const readGitConfigLastValue = <E, R>(
  cwd: string,
  key: string,
  execute: GitExecute,
  fallback: Effect.Effect<string | null, E, R>,
): Effect.Effect<string | null, E, R> =>
  readSnapshotValue(cwd, key, execute, fallback, (pair) => {
    const trimmed = pair.last.trim();
    return trimmed.length > 0 ? trimmed : null;
  });

export const readGitConfigFirstValue = <E, R>(
  cwd: string,
  key: string,
  execute: GitExecute,
  fallback: Effect.Effect<string | null, E, R>,
): Effect.Effect<string | null, E, R> =>
  readSnapshotValue(cwd, key, execute, fallback, (pair) => {
    const firstLine = pair.first.split("\n", 1)[0]?.trim() ?? "";
    return firstLine.length > 0 ? firstLine : null;
  });

#!/usr/bin/env node
// @effect-diagnostics nodeBuiltinImport:off globalTimers:off globalDate:off - Supervises the dev server with fs watchers, timers, the clock, a child process and signals, before any Effect runtime.
/**
 * Nabla: `apps/server`'s dev script runs the server through this in place of `node --watch`. It
 * watches the same paths, but restarts the server only when a file is added or removed or its size
 * or modification time changes, so a plain read never restarts it (docs/nabla/README.md).
 */
import * as NodeChildProcess from "node:child_process";
import * as NodeFS from "node:fs";
import * as NodeNet from "node:net";
import * as NodePath from "node:path";
import * as NodeUtil from "node:util";

/** `node --watch` waits as long for changes to settle. */
export const DEV_WATCH_DEBOUNCE_MS = 200;
/** As long as Nabla's supervisor gives the engine to stop on its own before it ends the process tree. */
export const DEV_WATCH_STOP_GRACE_MS = 5_000;
/**
 * A server that fails sooner than this after it started failed to start. A fresh dev home takes
 * about 30 s to come up on Windows.
 */
export const DEV_WATCH_STARTUP_WINDOW_MS = 60_000;
/**
 * The waits before each new start of a server that failed to start, about a minute in all. A stale
 * `server-runtime.json` whose pid Windows gave to another live process would make the server refuse
 * to start for as long as that process lives; the watcher sets such a record aside before each
 * start (`DevWatchRuntimeRecord`), so these waits cover what else can pass.
 */
export const DEV_WATCH_RETRY_DELAYS_MS: ReadonlyArray<number> = [
  1_000, 2_000, 4_000, 8_000, 15_000, 30_000,
];
const GRACEFUL_TERMINATION_NOTICE_MS = 500;

const COLOR = { blue: "\u001b[34m", green: "\u001b[32m", red: "\u001b[31m" } as const;
const DEFAULT_COLOR = "\u001b[39m";
const CLEAR_SCREEN = "\u001bc";

const USAGE =
  "Usage: node scripts/nabla/dev-watch.ts --watch-path=<path>... [--watch-preserve-output] <script> [args...]";

export type WatchedKind = "file" | "directory" | "link" | "other";

/**
 * What a restart compares. The access time is not part of it: libuv's Windows watcher reports its
 * updates too, and reading a file updates it there.
 */
export interface WatchedEntry {
  readonly kind: WatchedKind;
  readonly size: number;
  readonly mtimeMs: number;
}

export interface WatchRoot {
  readonly path: string;
  readonly directory: boolean;
}

export const watchedEntry = (stats: NodeFS.Stats): WatchedEntry => {
  // A directory's own size and times follow its entries, which are compared one by one.
  if (stats.isDirectory()) return { kind: "directory", size: 0, mtimeMs: 0 };
  return {
    kind: stats.isFile() ? "file" : stats.isSymbolicLink() ? "link" : "other",
    size: stats.size,
    mtimeMs: stats.mtimeMs,
  };
};

/** Anything but a directory: what the server could load, or a link to it. */
const isFileLike = (entry: WatchedEntry | undefined): boolean =>
  entry !== undefined && entry.kind !== "directory";

export const sameEntry = (a: WatchedEntry | undefined, b: WatchedEntry | undefined): boolean =>
  a === b ||
  (a !== undefined &&
    b !== undefined &&
    a.kind === b.kind &&
    a.size === b.size &&
    a.mtimeMs === b.mtimeMs);

/**
 * Folders of `node_modules` that hold tool state the server never loads: Vite's and Vitest's caches
 * and bundled configs, which every test run writes (`.vite`, `.vite-temp`), other tools' caches
 * (`.cache`) and the package managers' command shims (`.bin`). Any other folder there may be code.
 */
const TOOL_STATE_FOLDERS: ReadonlySet<string> = new Set([".bin", ".cache", ".vite", ".vite-temp"]);

export const isToolState = (relativePath: string): boolean => {
  const segments = relativePath.split(/[\\/]/u);
  return segments.some(
    (segment, index) =>
      index > 0 && TOOL_STATE_FOLDERS.has(segment) && segments[index - 1] === "node_modules",
  );
};

/** Whether `path` is `directory` itself or lies below it. */
const isWithin = (path: string, directory: string): boolean =>
  path === directory || path.startsWith(directory + NodePath.sep);

const readEntry = (path: string, followLink = false): WatchedEntry | undefined => {
  try {
    const stats = followLink
      ? NodeFS.statSync(path, { throwIfNoEntry: false })
      : NodeFS.lstatSync(path, { throwIfNoEntry: false });
    return stats === undefined ? undefined : watchedEntry(stats);
  } catch {
    // Unreadable, such as a Windows file pending deletion (EPERM): the server cannot load it either.
    return undefined;
  }
};

const readNames = (directory: string): ReadonlyArray<string> => {
  try {
    return NodeFS.readdirSync(directory);
  } catch {
    return [];
  }
};

/** The entry at `path` and, for a directory, every entry below it; links are not followed. */
const readTree = (path: string, followLink: boolean): Map<string, WatchedEntry> => {
  const tree = new Map<string, WatchedEntry>();
  const visit = (entryPath: string, entry: WatchedEntry | undefined) => {
    if (entry === undefined) return;
    tree.set(entryPath, entry);
    if (entry.kind !== "directory") return;
    const inNodeModules = NodePath.basename(entryPath) === "node_modules";
    for (const name of readNames(entryPath)) {
      if (inNodeModules && TOOL_STATE_FOLDERS.has(name)) continue;
      const childPath = NodePath.join(entryPath, name);
      visit(childPath, readEntry(childPath));
    }
  };
  visit(path, readEntry(path, followLink));
  return tree;
};

/** Every entry under the watched paths, as last seen, so an event can be checked for a real change. */
export class WatchedTree {
  readonly #entries = new Map<string, WatchedEntry>();
  /** A watched path that is a link stands for its target, as `fs.watch` watches the target. */
  readonly #roots: ReadonlySet<string>;

  constructor(roots: ReadonlyArray<WatchRoot>) {
    this.#roots = new Set(roots.map((root) => root.path));
    for (const root of roots) this.#refresh(root.path, []);
  }

  /**
   * Reads each path again and returns the files and links added or removed, or whose size,
   * modification time or kind changed. An event for a directory reads all below it again: one
   * moved or swapped in raises events only for itself, never for its files. That walk compares
   * files only, so listing a directory (an event on Windows too) changes nothing.
   */
  update(paths: Iterable<string>): Array<string> {
    const changed: Array<string> = [];
    const refreshed: Array<string> = [];
    // Sorted, so a directory comes before the paths below it, which reading it again covers.
    for (const path of Array.from(paths).toSorted()) {
      if (refreshed.some((directory) => isWithin(path, directory))) continue;
      const before = this.#entries.get(path);
      const after = readEntry(path, this.#roots.has(path));
      if (before?.kind === "directory" || after?.kind === "directory") {
        this.#refresh(path, changed);
        refreshed.push(path);
      } else if (!sameEntry(before, after)) {
        if (after === undefined) this.#entries.delete(path);
        else this.#entries.set(path, after);
        changed.push(path);
      }
    }
    return changed;
  }

  /** Reads a whole root again, for when the OS dropped its events (`fs.watch` gives no file name). */
  rescan(root: WatchRoot): Array<string> {
    const changed: Array<string> = [];
    this.#refresh(root.path, changed);
    return changed;
  }

  #refresh(path: string, changed: Array<string>): void {
    const before = this.#take(path);
    const after = readTree(path, this.#roots.has(path));
    for (const entryPath of new Set([...before.keys(), ...after.keys()])) {
      const previous = before.get(entryPath);
      const current = after.get(entryPath);
      if (current !== undefined) this.#entries.set(entryPath, current);
      if ((isFileLike(previous) || isFileLike(current)) && !sameEntry(previous, current)) {
        changed.push(entryPath);
      }
    }
  }

  /** Removes and returns the entry at `path` and every entry below it. */
  #take(path: string): Map<string, WatchedEntry> {
    const taken = new Map<string, WatchedEntry>();
    for (const [entryPath, entry] of this.#entries) {
      if (isWithin(entryPath, path)) taken.set(entryPath, entry);
    }
    for (const entryPath of taken.keys()) this.#entries.delete(entryPath);
    return taken;
  }
}

/** The part of a child process the supervisor uses; Node's `ChildProcess` has it. */
export interface DevWatchChild {
  readonly pid?: number | undefined;
  kill(signal?: NodeJS.Signals): boolean;
  once(event: "exit", listener: (code: number | null, signal: NodeJS.Signals | null) => void): this;
  once(event: "error", listener: (error: Error) => void): this;
}

/**
 * The server's runtime record in the dev home (`<home>/userdata/server-runtime.json`). A server
 * ended at once (`taskkill /F`, SIGKILL) leaves it behind, and while its pid belongs to another live
 * process the server's start check takes that process for a running server and refuses to start.
 * The ownership lock (`server-owner.sqlite`), not this record, keeps two servers off one home.
 */
export interface DevWatchRuntimeRecord {
  /** A server the watcher started has exited: drop the record if it names that pid. Says what it did. */
  readonly forget: (pid: number) => string | undefined;
  /** Before a start: set aside a record whose server cannot be serving. Says what it did. */
  readonly setAsideStale: () => Promise<string | undefined>;
}

export interface DevWatchOptions {
  readonly command: string;
  readonly args: ReadonlyArray<string>;
  /** How messages name the server, as `node --watch` names its script. */
  readonly label: string;
  readonly platform: NodeJS.Platform;
  readonly colors: boolean;
  readonly clearScreen: boolean;
  readonly spawn: (command: string, args: ReadonlyArray<string>) => DevWatchChild;
  /** Ends a process and every process below it; false when that failed. */
  readonly endTree: (pid: number) => Promise<boolean>;
  /** `node --watch`'s messages (stdout). */
  readonly write: (text: string) => void;
  /** Why no server is running: how it exited, and each new start after a failed one (stderr). */
  readonly writeError: (text: string) => void;
  /** Every line of both, without colors, plus each server's pid, for a log file. */
  readonly record?: ((line: string) => void) | undefined;
  /** Keeps the server's runtime record from blocking a start, when the dev runner names the home. */
  readonly runtimeRecord?: DevWatchRuntimeRecord | undefined;
  readonly debounceMs?: number;
  readonly stopGraceMs?: number;
  readonly startupWindowMs?: number;
  readonly retryDelaysMs?: ReadonlyArray<number>;
}

const seconds = (ms: number): string => `${Number((ms / 1000).toFixed(1))} s`;

const describeExit = (code: number | null, signal: NodeJS.Signals | null): string =>
  signal !== null ? `was ended by ${signal}` : `exited with code ${code ?? "unknown"}`;

/**
 * Runs the server and restarts it when a watched file really changed, with `node --watch`'s
 * messages. A server that fails to start is started again after a growing wait, a few times; one
 * that exits after it came up waits for a change, as under `node --watch`. Either way stderr says
 * why no server is running.
 */
export class DevWatch {
  readonly #tree: WatchedTree;
  readonly #options: DevWatchOptions;
  readonly #debounceMs: number;
  readonly #stopGraceMs: number;
  readonly #startupWindowMs: number;
  readonly #retryDelaysMs: ReadonlyArray<number>;
  readonly #pendingPaths = new Set<string>();
  readonly #pendingRoots = new Set<WatchRoot>();
  #timer: ReturnType<typeof setTimeout> | undefined;
  #retryTimer: ReturnType<typeof setTimeout> | undefined;
  /** A start waiting for the runtime record check; a change or shutdown drops it. */
  #pendingStart: symbol | undefined;
  /** New starts since the last start that a change made, each after one that failed to start. */
  #retries = 0;
  #child: DevWatchChild | undefined;
  #exited: Promise<number | null> = Promise.resolve(null);
  #restarting = false;
  #closing = false;

  constructor(tree: WatchedTree, options: DevWatchOptions) {
    this.#tree = tree;
    this.#options = options;
    this.#debounceMs = options.debounceMs ?? DEV_WATCH_DEBOUNCE_MS;
    this.#stopGraceMs = options.stopGraceMs ?? DEV_WATCH_STOP_GRACE_MS;
    this.#startupWindowMs = options.startupWindowMs ?? DEV_WATCH_STARTUP_WINDOW_MS;
    this.#retryDelaysMs = options.retryDelaysMs ?? DEV_WATCH_RETRY_DELAYS_MS;
  }

  start(): void {
    this.#launch();
  }

  /** Something happened at `path`; it is checked once events settle. */
  notice(path: string): void {
    this.#queue(() => this.#pendingPaths.add(path));
  }

  /** The watcher of `root` lost track of what happened under it. */
  noticeRoot(root: WatchRoot): void {
    this.#queue(() => this.#pendingRoots.add(root));
  }

  /**
   * Stops watching and ends the server, then resolves the code to exit with: the server's, as
   * `node --watch` does. A second call ends the server's process tree at once.
   */
  async shutdown(signal?: NodeJS.Signals): Promise<number> {
    const again = this.#closing;
    this.#closing = true;
    clearTimeout(this.#timer);
    clearTimeout(this.#retryTimer);
    this.#pendingStart = undefined;
    this.#pendingPaths.clear();
    this.#pendingRoots.clear();
    const child = this.#child;
    if (child === undefined) return (await this.#exited) ?? 0;
    if (again) {
      await this.#endNow(child);
    } else if (this.#options.platform === "win32") {
      // Ctrl+C and Ctrl+Break reach every process on the console, so the server may be stopping already.
      const ownStop = signal === "SIGINT" || signal === "SIGBREAK";
      if (!ownStop || !(await this.#exitsWithin(this.#stopGraceMs))) await this.#endNow(child);
    } else {
      // A hangup would end the server without its cleanup, so it gets SIGTERM, as the dev runner does.
      child.kill(signal === undefined || signal === "SIGHUP" ? "SIGTERM" : signal);
      if (!(await this.#exitsWithin(this.#stopGraceMs))) child.kill("SIGKILL");
    }
    return (await this.#exited) ?? 0;
  }

  #queue(add: () => void): void {
    if (this.#closing) return;
    add();
    clearTimeout(this.#timer);
    this.#timer = setTimeout(() => this.#settle(), this.#debounceMs);
  }

  #settle(): void {
    this.#timer = undefined;
    const changed = this.#tree.update(this.#pendingPaths);
    for (const root of this.#pendingRoots) changed.push(...this.#tree.rescan(root));
    this.#pendingPaths.clear();
    this.#pendingRoots.clear();
    // A restart under way starts the new server after this change, so it already covers it.
    const trigger = changed[0];
    if (trigger !== undefined) void this.#restart(trigger);
  }

  async #restart(trigger: string): Promise<void> {
    if (this.#restarting || this.#closing) return;
    this.#restarting = true;
    // A change starts the server at once, with every new start after a failure available again.
    clearTimeout(this.#retryTimer);
    this.#retryTimer = undefined;
    this.#pendingStart = undefined;
    this.#retries = 0;
    try {
      if (this.#options.clearScreen) this.#options.write(CLEAR_SCREEN);
      this.#say("blue", `Change detected in ${NodeUtil.inspect(trigger)}`);
      this.#say("green", `Restarting ${this.#options.label}`);
      const child = this.#child;
      if (child !== undefined) {
        let slow = false;
        // Only SIGTERM lets the server stop gracefully; taskkill alone takes about half a second.
        const notice =
          this.#options.platform === "win32"
            ? undefined
            : setTimeout(() => {
                slow = true;
                this.#say("blue", "Waiting for graceful termination...");
              }, GRACEFUL_TERMINATION_NOTICE_MS);
        await this.#stop(child);
        clearTimeout(notice);
        if (slow) {
          if (this.#options.clearScreen) this.#options.write(CLEAR_SCREEN);
          this.#say("green", `Gracefully restarted ${this.#options.label}`);
        }
      }
      if (!this.#closing) this.#startChild();
    } finally {
      this.#restarting = false;
    }
  }

  /**
   * Windows has no signal that lets the server stop on its own, so its tree ends at once, as
   * `node --watch` ends the server there. Its ordinary children and terminals end with it either
   * way; ending the tree also ends the helpers it started detached, which would outlive it.
   */
  async #stop(child: DevWatchChild): Promise<void> {
    if (this.#options.platform === "win32") {
      await this.#endNow(child);
      return;
    }
    child.kill("SIGTERM");
    if (!(await this.#exitsWithin(this.#stopGraceMs))) child.kill("SIGKILL");
    await this.#exited;
  }

  async #endNow(child: DevWatchChild): Promise<void> {
    if (this.#options.platform !== "win32") {
      child.kill("SIGKILL");
    } else if (child.pid === undefined || !(await this.#options.endTree(child.pid))) {
      // As Effect's own kill does when taskkill fails: end at least the server itself.
      child.kill();
    }
    await this.#exited;
  }

  #exitsWithin(ms: number): Promise<boolean> {
    return new Promise((resolve) => {
      const timer = setTimeout(() => resolve(false), ms);
      void this.#exited.then(() => {
        clearTimeout(timer);
        resolve(true);
      });
    });
  }

  /** Starts the server once a stale runtime record, if any, is set aside. */
  #launch(): void {
    const runtimeRecord = this.#options.runtimeRecord;
    if (runtimeRecord === undefined) {
      this.#startChild();
      return;
    }
    const start = Symbol("start");
    this.#pendingStart = start;
    void runtimeRecord
      .setAsideStale()
      .catch(() => undefined)
      .then((note) => {
        if (this.#pendingStart !== start) return;
        this.#pendingStart = undefined;
        if (note !== undefined) this.#say("blue", note, "error");
        this.#startChild();
      });
  }

  #startChild(): void {
    const startedAt = Date.now();
    const child = this.#options.spawn(this.#options.command, this.#options.args);
    this.#child = child;
    if (child.pid !== undefined) {
      this.#options.record?.(`Started ${this.#options.label} (pid ${child.pid})`);
    }
    this.#exited = new Promise((resolve) => {
      let settled = false;
      const finish = (code: number | null, how: string, failed: boolean) => {
        if (settled) return;
        settled = true;
        if (this.#child === child) this.#child = undefined;
        // Before the next start can write its own: an exited server's record only blocks that start.
        if (child.pid !== undefined) {
          const forgotten = this.#options.runtimeRecord?.forget(child.pid);
          if (forgotten !== undefined) this.#options.record?.(forgotten);
        }
        if (this.#restarting || this.#closing) {
          this.#options.record?.(`Stopped ${this.#options.label}: it ${how}`);
        } else {
          this.#exitedOnItsOwn(how, failed, Date.now() - startedAt);
        }
        resolve(code);
      };
      child.once("exit", (code, signal) =>
        finish(code, describeExit(code, signal), code !== 0 || signal !== null),
      );
      child.once("error", (error) => {
        // Only a failed spawn ends without an exit event.
        if (child.pid !== undefined) return;
        finish(1, `could not be started (${error.message})`, true);
      });
    });
  }

  /** The server ended without being asked: start it again if it failed to start, else wait. */
  #exitedOnItsOwn(how: string, failed: boolean, ranMs: number): void {
    const label = this.#options.label;
    const exit = `it ${how} ${seconds(ranMs)} after it started`;
    const delay = this.#retryDelaysMs[this.#retries];
    if (failed && ranMs < this.#startupWindowMs && delay !== undefined) {
      this.#retries += 1;
      this.#say(
        "red",
        `No server is running: ${label} failed to start (${exit}). Starting it again in ${seconds(delay)} (retry ${this.#retries} of ${this.#retryDelaysMs.length}).`,
        "error",
      );
      // A change (#restart) and shutdown clear this timer, so it fires only while no server runs.
      this.#retryTimer = setTimeout(() => {
        this.#retryTimer = undefined;
        this.#launch();
      }, delay);
      return;
    }
    const gaveUp =
      failed && ranMs < this.#startupWindowMs
        ? ` It failed to start ${this.#retries + 1} times in a row.`
        : "";
    this.#retries = 0;
    this.#say(
      failed ? "red" : "blue",
      `${failed ? "Failed" : "Completed"} running ${label} (${exit}).${gaveUp} No server is running. Waiting for file changes before restarting...`,
      "error",
    );
  }

  #say(color: keyof typeof COLOR, text: string, stream: "output" | "error" = "output"): void {
    const write = stream === "error" ? this.#options.writeError : this.#options.write;
    write(this.#options.colors ? `${COLOR[color]}${text}${DEFAULT_COLOR}\n` : `${text}\n`);
    this.#options.record?.(text);
  }
}

export interface DevWatchArgs {
  readonly watchPaths: ReadonlyArray<string>;
  readonly preserveOutput: boolean;
  readonly script: string;
  readonly scriptArgs: ReadonlyArray<string>;
}

/** `node --watch`'s watch options, then the script and its own arguments, which are passed on as given. */
export const parseDevWatchArgs = (
  argv: ReadonlyArray<string>,
): DevWatchArgs | { readonly problem: string } => {
  const watchPaths: Array<string> = [];
  let preserveOutput = false;
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index]!;
    if (arg === "--watch-path") {
      const value = argv[index + 1];
      if (value === undefined) return { problem: "--watch-path needs a path." };
      watchPaths.push(value);
      index += 1;
    } else if (arg.startsWith("--watch-path=")) {
      watchPaths.push(arg.slice("--watch-path=".length));
    } else if (arg === "--watch-preserve-output") {
      preserveOutput = true;
    } else if (arg.startsWith("-")) {
      return { problem: `Unknown option ${arg}.` };
    } else if (watchPaths.length === 0) {
      return { problem: "Give at least one --watch-path." };
    } else {
      return { watchPaths, preserveOutput, script: arg, scriptArgs: argv.slice(index + 1) };
    }
  }
  return { problem: "Give the script to run." };
};

/** How `node --watch` names the server in its messages: the script and its arguments as given. */
export const commandLabel = (args: DevWatchArgs): string =>
  NodeUtil.inspect([args.script, ...args.scriptArgs].join(" "));

/**
 * The watcher's log beside the server's own logs, when the dev runner names the home. The dev
 * runner starts `vp` in a console of its own that nobody sees, so stderr alone reaches no one.
 */
export const devWatchLogPath = (home: string | undefined): string | undefined =>
  home === undefined || home.trim() === ""
    ? undefined
    : NodePath.join(home, "userdata", "logs", "dev-watch.log");

/** The server's runtime record in the dev home: the home is explicit, so its state is `userdata`. */
export const serverRuntimeRecordPath = (home: string | undefined): string | undefined =>
  home === undefined || home.trim() === ""
    ? undefined
    : NodePath.join(home, "userdata", "server-runtime.json");

/** Where a stale runtime record goes, kept for a look rather than deleted. */
export const staleRecordPath = (file: string): string => `${file}.stale`;

interface RuntimeRecordFields {
  readonly pid: number;
  readonly host: string;
  readonly port: number;
}

/** The record's pid and where its server listens, or nothing if it is missing or unreadable. */
const readRuntimeRecord = (file: string): RuntimeRecordFields | undefined => {
  let value: unknown;
  try {
    value = JSON.parse(NodeFS.readFileSync(file, "utf8"));
  } catch {
    return undefined;
  }
  if (typeof value !== "object" || value === null) return undefined;
  const { pid, port, origin } = value as Record<string, unknown>;
  if (typeof pid !== "number" || !Number.isInteger(pid) || pid <= 0) return undefined;
  let host = "127.0.0.1";
  try {
    // The server writes 127.0.0.1 there for a wildcard host.
    if (typeof origin === "string") host = new URL(origin).hostname.replace(/^\[(.*)\]$/u, "$1");
  } catch {
    // An origin that does not parse leaves the loopback address.
  }
  return { pid, host, port: typeof port === "number" ? port : 0 };
};

/** As the server's own check: signal 0 only probes, and EPERM still means alive. */
const isProcessAlive = (pid: number): boolean => {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error instanceof Error && "code" in error && error.code === "EPERM";
  }
};

/** Whether anything accepts a connection at `host:port` within `timeoutMs`. */
export const acceptsConnections = (
  host: string,
  port: number,
  timeoutMs = 1_000,
): Promise<boolean> =>
  new Promise((resolve) => {
    if (!Number.isInteger(port) || port <= 0 || port > 65_535) {
      resolve(false);
      return;
    }
    const socket = NodeNet.connect({ host, port });
    const done = (accepted: boolean) => {
      socket.destroy();
      resolve(accepted);
    };
    socket.setTimeout(timeoutMs, () => done(false));
    socket.once("connect", () => done(true));
    socket.once("error", () => done(false));
  });

/**
 * Keeps the runtime record at `file` from blocking a start. A server writes it only once it
 * listens, so a record whose pid is alive while nothing accepts connections at its address names a
 * process that is not its server: a dead server's pid that another process got. A record whose pid
 * is dead the server ignores on its own, so it is left as it is.
 */
export const fileRuntimeRecord = (file: string): DevWatchRuntimeRecord => ({
  forget: (pid) => {
    if (readRuntimeRecord(file)?.pid !== pid) return undefined;
    try {
      NodeFS.rmSync(file, { force: true });
    } catch {
      return undefined;
    }
    return `Removed ${file}: it named pid ${pid}, a server that has exited.`;
  },
  setAsideStale: async () => {
    const record = readRuntimeRecord(file);
    if (record === undefined || !isProcessAlive(record.pid)) return undefined;
    if (await acceptsConnections(record.host, record.port)) return undefined;
    const stale = staleRecordPath(file);
    try {
      NodeFS.renameSync(file, stale);
    } catch {
      return undefined;
    }
    return `Set ${file} aside as ${NodePath.basename(stale)}: it names pid ${record.pid}, a live process, but nothing accepts connections at ${record.host}:${record.port}, so that process is not its server.`;
  },
});

/** Appends each line with its time; a line that cannot be written is dropped. */
export const appendLogLine =
  (file: string) =>
  (line: string): void => {
    try {
      NodeFS.mkdirSync(NodePath.dirname(file), { recursive: true });
      NodeFS.appendFileSync(file, `${new Date().toISOString()} ${line}\n`);
    } catch {
      // The watcher keeps the server running whether or not its log can be written.
    }
  };

/** `taskkill /T` ends the process and everything it started, as Effect's own process kill does on Windows. */
export const endProcessTree = (pid: number): Promise<boolean> =>
  new Promise((resolve) => {
    NodeChildProcess.execFile(
      "taskkill",
      ["/pid", String(pid), "/T", "/F"],
      { windowsHide: true },
      (error) => resolve(error === null),
    );
  });

const watchRoot = (
  root: WatchRoot,
  onPath: (path: string) => void,
  onLost: () => void,
): NodeFS.FSWatcher => {
  if (root.directory) {
    return NodeFS.watch(root.path, { recursive: true }, (_event, filename) => {
      if (filename === null) onLost();
      else if (!isToolState(filename)) onPath(NodePath.join(root.path, filename));
    });
  }
  // The folder, not the file: a file watch stops at the first atomic save on Linux.
  const name = NodePath.basename(root.path);
  return NodeFS.watch(NodePath.dirname(root.path), (_event, filename) => {
    if (filename === null || filename === name) onPath(root.path);
  });
};

const main = (): void => {
  const fail = (message: string) => {
    process.stderr.write(`${message}\n`);
    process.exit(1);
  };
  const parsed = parseDevWatchArgs(process.argv.slice(2));
  if ("problem" in parsed) return fail(`${parsed.problem}\n${USAGE}`);
  // oxlint-disable-next-line engine/no-global-process-runtime -- Standalone dev script with no Effect runtime; tests pass the platform explicitly.
  const platform = process.platform;
  const roots: Array<WatchRoot> = [];
  for (const watchPath of parsed.watchPaths) {
    const path = NodePath.resolve(watchPath);
    const stats = NodeFS.statSync(path, { throwIfNoEntry: false });
    if (stats === undefined) return fail(`Cannot watch ${path}: it does not exist.`);
    roots.push({ path, directory: stats.isDirectory() });
  }
  const script = NodePath.resolve(parsed.script);
  const colors = process.stderr.isTTY === true && process.stderr.hasColors();
  // The dev runner hands the home over in NABLAENGINE_HOME.
  const logPath = devWatchLogPath(process.env.NABLAENGINE_HOME);
  const record = logPath === undefined ? undefined : appendLogLine(logPath);
  const recordPath = serverRuntimeRecordPath(process.env.NABLAENGINE_HOME);
  record?.(
    `Watching ${parsed.watchPaths.join(", ")} for ${commandLabel(parsed)} (pid ${process.pid})`,
  );

  let devWatch: DevWatch | undefined;
  const watchers = roots.map((root) =>
    watchRoot(
      root,
      (path) => devWatch?.notice(path),
      () => devWatch?.noticeRoot(root),
    ),
  );
  const stop = (signal?: NodeJS.Signals) => {
    for (const watcher of watchers) watcher.close();
    return devWatch!.shutdown(signal);
  };
  // Indexed after the watchers start, so a change made meanwhile still raises an event.
  devWatch = new DevWatch(new WatchedTree(roots), {
    command: process.execPath,
    args: [...process.execArgv, script, ...parsed.scriptArgs],
    label: commandLabel(parsed),
    platform,
    colors,
    clearScreen: colors && !parsed.preserveOutput,
    spawn: (command, args) => NodeChildProcess.spawn(command, [...args], { stdio: "inherit" }),
    endTree: endProcessTree,
    write: (text) => process.stdout.write(text),
    writeError: (text) => process.stderr.write(text),
    record,
    runtimeRecord: recordPath === undefined ? undefined : fileRuntimeRecord(recordPath),
  });
  for (const watcher of watchers) {
    watcher.on("error", (error) => {
      process.stderr.write(`Stopped watching: ${error.message}\n`);
      record?.(`Stopped watching: ${error.message}`);
      void stop().then(() => process.exit(1));
    });
  }
  const signals: Array<NodeJS.Signals> = ["SIGINT", "SIGTERM", "SIGHUP"];
  if (platform === "win32") signals.push("SIGBREAK");
  for (const signal of signals) {
    process.on(signal, () => {
      void stop(signal).then((code) => process.exit(code));
    });
  }
  devWatch.start();
};

if (import.meta.main) main();

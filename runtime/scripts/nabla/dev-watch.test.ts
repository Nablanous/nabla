// @effect-diagnostics nodeBuiltinImport:off - Builds real trees on disk and ends a real process tree.
import * as NodeChildProcess from "node:child_process";
import * as NodeEvents from "node:events";
import * as NodeFS from "node:fs";
import * as NodeNet from "node:net";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import * as NodeUtil from "node:util";

import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import serverPackageJson from "../../apps/server/package.json" with { type: "json" };

import {
  acceptsConnections,
  commandLabel,
  DevWatch,
  type DevWatchChild,
  devWatchLogPath,
  type DevWatchRuntimeRecord,
  endProcessTree,
  fileRuntimeRecord,
  isToolState,
  parseDevWatchArgs,
  serverRuntimeRecordPath,
  staleRecordPath,
  WatchedTree,
} from "./dev-watch.ts";

// Whole seconds, so writing the same times again reproduces the modification time exactly.
const T0 = 1_790_000_000;
const AN_HOUR = 3_600;

const temporaryRoots: Array<string> = [];
const helperPids: Array<number> = [];

const isRunning = (pid: number) => {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
};

afterEach(() => {
  vi.useRealTimers();
  for (const root of temporaryRoots.splice(0)) {
    NodeFS.rmSync(root, { recursive: true, force: true });
  }
  for (const pid of helperPids.splice(0)) {
    if (isRunning(pid)) process.kill(pid);
  }
});

const makeRoot = () => {
  const root = NodeFS.mkdtempSync(NodePath.join(NodeOS.tmpdir(), "nabla-dev-watch-"));
  temporaryRoots.push(root);
  return root;
};

const write = (path: string, content: string, mtime = T0) => {
  NodeFS.mkdirSync(NodePath.dirname(path), { recursive: true });
  NodeFS.writeFileSync(path, content);
  NodeFS.utimesSync(path, mtime, mtime);
};

const sorted = (paths: ReadonlyArray<string>) => paths.toSorted();

describe("WatchedTree", () => {
  it("compares size and modification time, never the access time a read updates", () => {
    const root = makeRoot();
    const file = NodePath.join(root, "src", "a.ts");
    write(file, "export const a = 1;\n");
    const tree = new WatchedTree([{ path: root, directory: true }]);

    NodeFS.readFileSync(file);
    NodeFS.utimesSync(file, T0 + 2 * AN_HOUR, T0);
    expect(tree.update([file, NodePath.dirname(file)])).toEqual([]);

    NodeFS.writeFileSync(file, "export const a = 2;\n");
    expect(tree.update([file])).toEqual([file]);
    expect(tree.update([file])).toEqual([]);

    write(file, "export const a = 22;\n");
    expect(tree.update([file])).toEqual([file]);
    NodeFS.utimesSync(file, T0, T0 + 1);
    expect(tree.update([file])).toEqual([file]);
  });

  it("reports added and removed files, but not one that came and went between checks", () => {
    const root = makeRoot();
    const tree = new WatchedTree([{ path: root, directory: true }]);
    const added = NodePath.join(root, "added.ts");
    write(added, "1");
    expect(tree.update([added])).toEqual([added]);

    const scratch = NodePath.join(root, "added.ts.swp");
    write(scratch, "1");
    NodeFS.rmSync(scratch);
    expect(tree.update([scratch])).toEqual([]);

    NodeFS.rmSync(added);
    expect(tree.update([added])).toEqual([added]);
  });

  it("reports a directory's files when it appears, moves or goes away, and nothing for an empty one", () => {
    const root = makeRoot();
    const tree = new WatchedTree([{ path: root, directory: true }]);
    const feature = NodePath.join(root, "feature");
    const moved = NodePath.join(root, "moved");
    const filesIn = (directory: string) =>
      ["a.ts", NodePath.join("nested", "b.ts")].map((name) => NodePath.join(directory, name));
    for (const file of filesIn(feature)) write(file, "x");

    expect(sorted(tree.update([feature]))).toEqual(sorted(filesIn(feature)));
    expect(tree.update([feature])).toEqual([]);

    NodeFS.renameSync(feature, moved);
    expect(sorted(tree.update([feature, moved]))).toEqual(
      sorted([...filesIn(feature), ...filesIn(moved)]),
    );

    const empty = NodePath.join(root, "empty");
    NodeFS.mkdirSync(empty);
    expect(tree.update([empty])).toEqual([]);

    NodeFS.rmSync(moved, { recursive: true });
    expect(sorted(tree.update([moved]))).toEqual(sorted(filesIn(moved)));
  });

  it("reads a directory again when another of the same name replaces it, so a later read is no change", () => {
    const root = makeRoot();
    const outside = makeRoot();
    const feature = NodePath.join(root, "feature");
    const a = NodePath.join(feature, "a.ts");
    const b = NodePath.join(feature, "b.ts");
    write(a, "export const a = 1;\n");
    const tree = new WatchedTree([{ path: root, directory: true }]);

    // Only the directory raises events, for its move out and for the other's move in.
    const replacement = NodePath.join(outside, "feature");
    write(NodePath.join(replacement, "a.ts"), "export const a = 'replaced';\n");
    write(NodePath.join(replacement, "b.ts"), "export const b = 1;\n");
    NodeFS.renameSync(feature, NodePath.join(outside, "old"));
    NodeFS.renameSync(replacement, feature);
    expect(sorted(tree.update([feature]))).toEqual([a, b]);

    NodeFS.readFileSync(a);
    NodeFS.utimesSync(a, T0 + 2 * AN_HOUR, T0);
    expect(tree.update([a, b, feature])).toEqual([]);
  });

  it("reads a directory again that comes back with files edited while it was outside the watched paths", () => {
    const root = makeRoot();
    const feature = NodePath.join(root, "feature");
    const file = NodePath.join(feature, "a.ts");
    write(file, "export const a = 1;\n");
    const tree = new WatchedTree([{ path: root, directory: true }]);

    // The same directory, so its identity cannot tell; only its files can.
    const away = NodePath.join(makeRoot(), "feature");
    NodeFS.renameSync(feature, away);
    write(NodePath.join(away, "a.ts"), "export const a = 22;\n", T0 + 1);
    NodeFS.renameSync(away, feature);
    expect(tree.update([feature])).toEqual([file]);
  });

  it("treats a file replaced by a directory, or a directory by a file, as a change", () => {
    const root = makeRoot();
    const path = NodePath.join(root, "shape");
    write(path, "x");
    const tree = new WatchedTree([{ path: root, directory: true }]);

    NodeFS.rmSync(path);
    NodeFS.mkdirSync(path);
    expect(tree.update([path])).toEqual([path]);

    NodeFS.rmdirSync(path);
    write(path, "x");
    expect(tree.update([path])).toEqual([path]);
  });

  it("leaves out the tool state folders of node_modules, but not the rest of node_modules", () => {
    expect(isToolState(NodePath.join("shared", "node_modules", ".vite", "vitest", "r.json"))).toBe(
      true,
    );
    expect(
      isToolState("client-runtime/node_modules/.vite-temp/vite.config.ts.timestamp-1.mjs"),
    ).toBe(true);
    expect(isToolState(NodePath.join("contracts", "node_modules", ".bin", "tsc.CMD"))).toBe(true);
    expect(
      isToolState(NodePath.join("contracts", "node_modules", ".cache", "tool", "a.json")),
    ).toBe(true);
    expect(isToolState(NodePath.join("shared", "node_modules", "effect", "package.json"))).toBe(
      false,
    );
    // Another dot folder there may hold code the server loads, such as Prisma's generated client.
    expect(isToolState(NodePath.join("db", "node_modules", ".prisma", "client", "index.js"))).toBe(
      false,
    );
    expect(isToolState(NodePath.join("shared", "src", ".hidden.ts"))).toBe(false);
    expect(isToolState(NodePath.join(".github", "workflow.yml"))).toBe(false);

    const root = makeRoot();
    const results = NodePath.join(root, "shared", "node_modules", ".vite", "vitest", "r.json");
    const dependency = NodePath.join(root, "shared", "node_modules", "dependency", "index.js");
    const generated = NodePath.join(
      root,
      "shared",
      "node_modules",
      ".prisma",
      "client",
      "index.js",
    );
    write(results, "{}");
    write(dependency, "1");
    write(generated, "1");
    const tree = new WatchedTree([{ path: root, directory: true }]);

    write(results, '{"passed":true}', T0 + 5);
    write(dependency, "22", T0 + 5);
    write(generated, "22", T0 + 5);
    expect(sorted(tree.rescan({ path: root, directory: true }))).toEqual(
      sorted([dependency, generated]),
    );
  });

  it("reads a watched path that is a link as its target, as fs.watch watches the target", () => {
    const target = makeRoot();
    const file = NodePath.join(target, "a.ts");
    write(file, "1");
    const link = NodePath.join(makeRoot(), "linked");
    NodeFS.symlinkSync(target, link, "junction");
    const root = { path: link, directory: true };
    const tree = new WatchedTree([root]);

    expect(tree.update([link])).toEqual([]);
    expect(tree.rescan(root)).toEqual([]);
    write(file, "22", T0 + 1);
    expect(tree.update([NodePath.join(link, "a.ts")])).toEqual([NodePath.join(link, "a.ts")]);
  });

  it("follows a watched file through an atomic save", () => {
    const root = makeRoot();
    const manifest = NodePath.join(root, "package.json");
    write(manifest, "{}");
    const tree = new WatchedTree([{ path: manifest, directory: false }]);
    expect(tree.update([manifest])).toEqual([]);

    write(`${manifest}.tmp`, '{"name":"nabla-engine"}', T0 + 1);
    NodeFS.renameSync(`${manifest}.tmp`, manifest);
    expect(tree.update([manifest])).toEqual([manifest]);
  });
});

class FakeChild extends NodeEvents.EventEmitter implements DevWatchChild {
  readonly pid: number | undefined;
  readonly signals: Array<NodeJS.Signals | undefined> = [];
  onKill: ((signal: NodeJS.Signals | undefined) => void) | undefined;

  constructor(pid: number | undefined) {
    super();
    this.pid = pid;
  }

  kill(signal?: NodeJS.Signals): boolean {
    this.signals.push(signal);
    this.onKill?.(signal);
    return true;
  }

  exit(code: number | null, signal: NodeJS.Signals | null = null): void {
    this.emit("exit", code, signal);
  }
}

const startWatch = (
  platform: NodeJS.Platform,
  colors = false,
  runtimeRecord?: DevWatchRuntimeRecord,
) => {
  vi.useFakeTimers();
  const root = makeRoot();
  const file = NodePath.join(root, "a.ts");
  write(file, "export const a = 1;\n");
  const children: Array<FakeChild> = [];
  const output: Array<string> = [];
  const errors: Array<string> = [];
  const records: Array<string> = [];
  const spawnWaiters: Array<(child: FakeChild) => void> = [];
  // taskkill ends the server, which then reports its exit like any killed process (code 1).
  const endTree = vi.fn(async (pid: number) => {
    children.find((child) => child.pid === pid)?.exit(1);
    return true;
  });
  const spawn = vi.fn((_command: string, _args: ReadonlyArray<string>) => {
    const child = new FakeChild(100 + children.length);
    children.push(child);
    spawnWaiters.shift()?.(child);
    return child;
  });
  const watch = new DevWatch(new WatchedTree([{ path: root, directory: true }]), {
    command: "node",
    args: ["src/bin.ts"],
    label: "'src/bin.ts'",
    platform,
    colors,
    clearScreen: colors,
    spawn,
    endTree,
    write: (text) => output.push(text),
    writeError: (text) => errors.push(text),
    record: (line) => records.push(line),
    runtimeRecord,
  });
  watch.start();
  const nextSpawn = () => new Promise<FakeChild>((resolve) => spawnWaiters.push(resolve));
  const edit = () => NodeFS.writeFileSync(file, `export const a = ${children.length + 1};\n`);
  return { root, file, children, output, errors, records, endTree, spawn, watch, nextSpawn, edit };
};

const retryLine = (exit: string, delay: string, retry: number) =>
  `No server is running: 'src/bin.ts' failed to start (it ${exit} after it started). Starting it again in ${delay} (retry ${retry} of 6).\n`;

const restartLines = (file: string) => [
  `Change detected in ${NodeUtil.inspect(file)}\n`,
  "Restarting 'src/bin.ts'\n",
];

describe("DevWatch", () => {
  it("never restarts the server for a read, and restarts it once for an edit", async () => {
    const { file, children, output, endTree, spawn, watch, nextSpawn, edit } = startWatch("win32");
    expect(spawn).toHaveBeenCalledWith("node", ["src/bin.ts"]);

    NodeFS.readFileSync(file);
    NodeFS.utimesSync(file, T0 + 2 * AN_HOUR, T0);
    watch.notice(file);
    watch.notice(NodePath.dirname(file));
    await vi.advanceTimersByTimeAsync(1_000);
    expect(spawn).toHaveBeenCalledTimes(1);
    expect(endTree).not.toHaveBeenCalled();
    expect(output).toEqual([]);

    const restarted = nextSpawn();
    edit();
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(150);
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(150);
    expect(spawn).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(50);
    expect(await restarted).toBe(children[1]);
    expect(endTree).toHaveBeenCalledTimes(1);
    expect(endTree).toHaveBeenCalledWith(100);
    expect(output).toEqual(restartLines(file));

    await vi.advanceTimersByTimeAsync(1_000);
    expect(spawn).toHaveBeenCalledTimes(2);
  });

  it("ends the server alone on Windows when its tree cannot be ended", async () => {
    const { children, endTree, watch, nextSpawn, edit, file } = startWatch("win32");
    endTree.mockResolvedValueOnce(false);
    children[0]!.onKill = () => children[0]!.exit(1);
    const restarted = nextSpawn();
    edit();
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(200);
    await restarted;
    expect(children[0]!.signals).toEqual([undefined]);
  });

  it("does not call a Windows tree kill graceful, however long it takes", async () => {
    const { children, output, endTree, watch, nextSpawn, edit, file } = startWatch("win32");
    let finishKill = () => {};
    endTree.mockImplementationOnce(
      (pid) =>
        new Promise<boolean>((resolve) => {
          finishKill = () => {
            children.find((child) => child.pid === pid)?.exit(1);
            resolve(true);
          };
        }),
    );
    const restarted = nextSpawn();
    edit();
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(200 + 1_000);
    finishKill();
    expect(await restarted).toBe(children[1]);
    expect(output).toEqual(restartLines(file));
  });

  it("elsewhere asks the server to stop and kills it after the grace period", async () => {
    const { children, output, watch, nextSpawn, edit, file } = startWatch("linux");
    const restarted = nextSpawn();
    edit();
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(200);
    expect(children[0]!.signals).toEqual(["SIGTERM"]);

    await vi.advanceTimersByTimeAsync(500);
    expect(output).toEqual([...restartLines(file), "Waiting for graceful termination...\n"]);
    await vi.advanceTimersByTimeAsync(4_500);
    expect(children[0]!.signals).toEqual(["SIGTERM", "SIGKILL"]);

    children[0]!.exit(null, "SIGKILL");
    expect(await restarted).toBe(children[1]);
    expect(output.at(-1)).toBe("Gracefully restarted 'src/bin.ts'\n");
  });

  it("colors its lines and clears the screen before a restart on a color terminal, as node --watch does", async () => {
    const { output, watch, nextSpawn, edit, file } = startWatch("win32", true);
    const restarted = nextSpawn();
    edit();
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(200);
    await restarted;
    expect(output).toEqual([
      "\u001bc",
      `\u001b[34mChange detected in ${NodeUtil.inspect(file)}\u001b[39m\n`,
      "\u001b[32mRestarting 'src/bin.ts'\u001b[39m\n",
    ]);
  });

  it("keeps waiting for a change when the server exits after it came up, as node --watch does, and says so on stderr", async () => {
    const { children, output, errors, spawn, endTree, watch, nextSpawn, edit, file } =
      startWatch("win32");
    await vi.advanceTimersByTimeAsync(90_000);
    children[0]!.exit(1);
    expect(errors).toEqual([
      "Failed running 'src/bin.ts' (it exited with code 1 90 s after it started). No server is running. Waiting for file changes before restarting...\n",
    ]);
    expect(output).toEqual([]);
    await vi.advanceTimersByTimeAsync(120_000);
    expect(spawn).toHaveBeenCalledTimes(1);

    const restarted = nextSpawn();
    edit();
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(200);
    expect(await restarted).toBe(children[1]);
    expect(endTree).not.toHaveBeenCalled();

    children[1]!.exit(0);
    expect(errors.at(-1)).toBe(
      "Completed running 'src/bin.ts' (it exited with code 0 0 s after it started). No server is running. Waiting for file changes before restarting...\n",
    );
    await vi.advanceTimersByTimeAsync(120_000);
    expect(spawn).toHaveBeenCalledTimes(2);
  });

  it("starts a server that failed to start again after a growing wait, then waits for a change", async () => {
    const { children, errors, spawn, watch, nextSpawn, edit, file } = startWatch("win32");
    await vi.advanceTimersByTimeAsync(800);
    children[0]!.exit(1);
    expect(errors).toEqual([retryLine("exited with code 1 0.8 s", "1 s", 1)]);
    await vi.advanceTimersByTimeAsync(999);
    expect(spawn).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(spawn).toHaveBeenCalledTimes(2);

    const waits = [2_000, 4_000, 8_000, 15_000, 30_000];
    for (const [index, wait] of waits.entries()) {
      children.at(-1)!.exit(3);
      expect(errors.at(-1)).toBe(
        retryLine("exited with code 3 0 s", `${wait / 1000} s`, index + 2),
      );
      await vi.advanceTimersByTimeAsync(wait);
      expect(spawn).toHaveBeenCalledTimes(index + 3);
    }
    children.at(-1)!.exit(3);
    expect(errors.at(-1)).toBe(
      "Failed running 'src/bin.ts' (it exited with code 3 0 s after it started). It failed to start 7 times in a row. No server is running. Waiting for file changes before restarting...\n",
    );
    await vi.advanceTimersByTimeAsync(600_000);
    expect(spawn).toHaveBeenCalledTimes(7);

    // A change starts it at once, with the new starts available again.
    const restarted = nextSpawn();
    edit();
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(200);
    await restarted;
    children.at(-1)!.exit(1);
    expect(errors.at(-1)).toBe(retryLine("exited with code 1 0 s", "1 s", 1));
  });

  it("names the signal that ended a server and a spawn that failed, and starts either again", async () => {
    const ended = startWatch("linux");
    ended.children[0]!.exit(null, "SIGKILL");
    expect(ended.errors).toEqual([retryLine("was ended by SIGKILL 0 s", "1 s", 1)]);

    const unspawned = startWatch("win32");
    const broken = new FakeChild(undefined);
    unspawned.spawn.mockImplementationOnce(() => broken);
    unspawned.children[0]!.exit(1);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(unspawned.spawn).toHaveBeenCalledTimes(2);
    expect(unspawned.records).not.toContain("Started 'src/bin.ts' (pid undefined)");
    broken.emit("error", new Error("spawn node ENOENT"));
    expect(unspawned.errors.at(-1)).toBe(
      retryLine("could not be started (spawn node ENOENT) 0 s", "2 s", 2),
    );
    await vi.advanceTimersByTimeAsync(2_000);
    expect(unspawned.spawn).toHaveBeenCalledTimes(3);
  });

  it("starts the server at once for a change while a new start waits, only once, and counts afresh", async () => {
    const { children, errors, spawn, watch, nextSpawn, edit, file } = startWatch("win32");
    children[0]!.exit(1);
    const restarted = nextSpawn();
    edit();
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(200);
    expect(await restarted).toBe(children[1]);
    expect(vi.getTimerCount()).toBe(0);
    children[1]!.exit(1);
    expect(errors.at(-1)).toBe(retryLine("exited with code 1 0 s", "1 s", 1));
    await vi.advanceTimersByTimeAsync(10_000);
    expect(spawn).toHaveBeenCalledTimes(3);
  });

  it("starts nothing while a new start waits once it shuts down, and exits with the server's code", async () => {
    const { children, spawn, watch } = startWatch("win32");
    children[0]!.exit(4);
    expect(await watch.shutdown("SIGINT")).toBe(4);
    expect(vi.getTimerCount()).toBe(0);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(spawn).toHaveBeenCalledTimes(1);
  });

  it("records every server's pid and how it ended, for the log beside the server's own", async () => {
    const { children, records, watch, nextSpawn, edit, file } = startWatch("win32");
    const restarted = nextSpawn();
    edit();
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(200);
    await restarted;
    children[1]!.exit(1);
    expect(records).toEqual([
      "Started 'src/bin.ts' (pid 100)",
      `Change detected in ${NodeUtil.inspect(file)}`,
      "Restarting 'src/bin.ts'",
      "Stopped 'src/bin.ts': it exited with code 1",
      "Started 'src/bin.ts' (pid 101)",
      retryLine("exited with code 1 0 s", "1 s", 1).trimEnd(),
    ]);
  });

  it("restarts when a rescan of a root whose events were dropped finds a change", async () => {
    const { root, children, watch, nextSpawn, edit } = startWatch("win32");
    const restarted = nextSpawn();
    edit();
    watch.noticeRoot({ path: root, directory: true });
    await vi.advanceTimersByTimeAsync(200);
    expect(await restarted).toBe(children[1]);
  });

  it("lets the server stop on its own after Ctrl+C on Windows, and exits with its code", async () => {
    const { children, endTree, watch } = startWatch("win32");
    const stopped = watch.shutdown("SIGINT");
    await vi.advanceTimersByTimeAsync(1_000);
    expect(endTree).not.toHaveBeenCalled();

    children[0]!.exit(0);
    expect(await stopped).toBe(0);
    expect(endTree).not.toHaveBeenCalled();
  });

  it("ends the server's tree when it does not stop within the grace period, or at a second Ctrl+C", async () => {
    const slow = startWatch("win32");
    const stopped = slow.watch.shutdown("SIGINT");
    await vi.advanceTimersByTimeAsync(4_999);
    expect(slow.endTree).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(await stopped).toBe(1);
    expect(slow.endTree).toHaveBeenCalledWith(100);

    const impatient = startWatch("win32");
    void impatient.watch.shutdown("SIGINT");
    expect(await impatient.watch.shutdown("SIGINT")).toBe(1);
    expect(impatient.endTree).toHaveBeenCalledTimes(1);
  });

  it("forwards a signal to the server elsewhere, a hangup as SIGTERM", async () => {
    const terminated = startWatch("linux");
    const stopped = terminated.watch.shutdown("SIGINT");
    expect(terminated.children[0]!.signals).toEqual(["SIGINT"]);
    terminated.children[0]!.exit(null, "SIGINT");
    expect(await stopped).toBe(0);

    const hungUp = startWatch("linux");
    void hungUp.watch.shutdown("SIGHUP");
    expect(hungUp.children[0]!.signals).toEqual(["SIGTERM"]);
  });

  it("starts nothing for a change after shutdown", async () => {
    const { spawn, watch, edit, file } = startWatch("win32");
    expect(await watch.shutdown("SIGTERM")).toBe(1);
    edit();
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(spawn).toHaveBeenCalledTimes(1);
  });
});

describe("DevWatch with the server's runtime record", () => {
  const fakeRecord = () => {
    const checks: Array<(note: string | undefined) => void> = [];
    const runtimeRecord = {
      forget: vi.fn((pid: number): string | undefined => `forgot ${pid}`),
      setAsideStale: vi.fn(
        () => new Promise<string | undefined>((resolve) => checks.push(resolve)),
      ),
    };
    return { runtimeRecord, checks };
  };

  it("checks the record before the first start and before each new start, and says what it set aside", async () => {
    const { runtimeRecord, checks } = fakeRecord();
    const { children, errors, records, spawn } = startWatch("win32", false, runtimeRecord);
    expect(runtimeRecord.setAsideStale).toHaveBeenCalledTimes(1);
    expect(spawn).not.toHaveBeenCalled();
    checks.shift()!("Set the record aside");
    await vi.advanceTimersByTimeAsync(0);
    expect(spawn).toHaveBeenCalledTimes(1);
    expect(errors).toEqual(["Set the record aside\n"]);

    children[0]!.exit(1);
    expect(runtimeRecord.forget).toHaveBeenCalledWith(100);
    expect(records).toContain("forgot 100");
    await vi.advanceTimersByTimeAsync(1_000);
    expect(runtimeRecord.setAsideStale).toHaveBeenCalledTimes(2);
    expect(spawn).toHaveBeenCalledTimes(1);
    checks.shift()!(undefined);
    await vi.advanceTimersByTimeAsync(0);
    expect(spawn).toHaveBeenCalledTimes(2);
    expect(errors).toHaveLength(2);
  });

  it("forgets the record of a server it ended for a change, before the next one starts", async () => {
    const { runtimeRecord, checks } = fakeRecord();
    const { children, records, spawn, watch, nextSpawn, edit, file } = startWatch(
      "win32",
      false,
      runtimeRecord,
    );
    checks.shift()!(undefined);
    await vi.advanceTimersByTimeAsync(0);
    const restarted = nextSpawn();
    edit();
    watch.notice(file);
    await vi.advanceTimersByTimeAsync(200);
    expect(await restarted).toBe(children[1]);
    // A change starts the server at once: the server it ended left nothing to check.
    expect(runtimeRecord.setAsideStale).toHaveBeenCalledTimes(1);
    expect(runtimeRecord.forget.mock.calls).toEqual([[100]]);
    expect(records.indexOf("forgot 100")).toBeLessThan(
      records.indexOf("Started 'src/bin.ts' (pid 101)"),
    );
    expect(spawn).toHaveBeenCalledTimes(2);
  });

  it("drops a start that waits for the check when a change starts the server or it shuts down", async () => {
    const changed = fakeRecord();
    const during = startWatch("win32", false, changed.runtimeRecord);
    const restarted = during.nextSpawn();
    during.edit();
    during.watch.notice(during.file);
    await vi.advanceTimersByTimeAsync(200);
    expect(await restarted).toBe(during.children[0]);
    changed.checks.shift()!(undefined);
    await vi.advanceTimersByTimeAsync(0);
    expect(during.spawn).toHaveBeenCalledTimes(1);

    const stopped = fakeRecord();
    const closing = startWatch("win32", false, stopped.runtimeRecord);
    expect(await closing.watch.shutdown("SIGINT")).toBe(0);
    stopped.checks.shift()!(undefined);
    await vi.advanceTimersByTimeAsync(0);
    expect(closing.spawn).not.toHaveBeenCalled();
  });
});

describe("fileRuntimeRecord", () => {
  /** A port nothing listens on: one the OS just gave out and took back. */
  const closedPort = async () => {
    const server = NodeNet.createServer();
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    const { port } = server.address() as NodeNet.AddressInfo;
    await new Promise<void>((resolve) => server.close(() => resolve()));
    return port;
  };

  const exitedPid = async () => {
    const child = NodeChildProcess.spawn(process.execPath, ["-e", ""], { stdio: "ignore" });
    await new Promise<void>((resolve) => child.once("exit", () => resolve()));
    return child.pid!;
  };

  const writeRecord = (file: string, pid: number, port: number) => {
    NodeFS.mkdirSync(NodePath.dirname(file), { recursive: true });
    NodeFS.writeFileSync(
      file,
      `${JSON.stringify({ version: 1, pid, port, origin: `http://127.0.0.1:${port}`, startedAt: "2026-11-18T00:00:00.000Z" })}\n`,
    );
  };

  it("names the record in the dev home, as the server does with an explicit home", () => {
    expect(serverRuntimeRecordPath(undefined)).toBeUndefined();
    expect(serverRuntimeRecordPath(" ")).toBeUndefined();
    expect(serverRuntimeRecordPath("home")).toBe(
      NodePath.join("home", "userdata", "server-runtime.json"),
    );
  });

  it("removes the record of a server that exited, and no other server's", () => {
    const file = NodePath.join(makeRoot(), "userdata", "server-runtime.json");
    const record = fileRuntimeRecord(file);
    expect(record.forget(4242)).toBeUndefined();
    writeRecord(file, 4242, 44_991);
    expect(record.forget(4243)).toBeUndefined();
    expect(NodeFS.existsSync(file)).toBe(true);
    expect(record.forget(4242)).toBe(
      `Removed ${file}: it named pid 4242, a server that has exited.`,
    );
    expect(NodeFS.existsSync(file)).toBe(false);
  });

  it("sets aside a record whose pid is alive while nothing listens at its address", async () => {
    const file = NodePath.join(makeRoot(), "userdata", "server-runtime.json");
    const port = await closedPort();
    // This test's own process stands in for the process that got a dead server's pid.
    writeRecord(file, process.pid, port);
    expect(await fileRuntimeRecord(file).setAsideStale()).toBe(
      `Set ${file} aside as server-runtime.json.stale: it names pid ${process.pid}, a live process, but nothing accepts connections at 127.0.0.1:${port}, so that process is not its server.`,
    );
    expect(NodeFS.existsSync(file)).toBe(false);
    expect(JSON.parse(NodeFS.readFileSync(staleRecordPath(file), "utf8")).pid).toBe(process.pid);
  });

  it("keeps a record whose server listens, one whose pid is dead, and an unreadable one", async () => {
    const file = NodePath.join(makeRoot(), "userdata", "server-runtime.json");
    const record = fileRuntimeRecord(file);
    expect(await record.setAsideStale()).toBeUndefined();

    const server = NodeNet.createServer();
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    try {
      writeRecord(file, process.pid, (server.address() as NodeNet.AddressInfo).port);
      expect(await record.setAsideStale()).toBeUndefined();
      expect(NodeFS.existsSync(file)).toBe(true);
    } finally {
      await new Promise<void>((resolve) => server.close(() => resolve()));
    }

    writeRecord(file, await exitedPid(), await closedPort());
    expect(await record.setAsideStale()).toBeUndefined();
    expect(NodeFS.existsSync(file)).toBe(true);

    NodeFS.writeFileSync(file, "{");
    expect(await record.setAsideStale()).toBeUndefined();
    expect(NodeFS.existsSync(staleRecordPath(file))).toBe(false);
  });

  it("finds a listener by address and port, and nothing at a port that cannot exist", async () => {
    expect(await acceptsConnections("127.0.0.1", await closedPort())).toBe(false);
    expect(await acceptsConnections("127.0.0.1", 0)).toBe(false);
    expect(await acceptsConnections("127.0.0.1", 70_000)).toBe(false);
  });
});

describe("parseDevWatchArgs", () => {
  it("takes node --watch's watch options and passes the script's own arguments on as given", () => {
    expect(
      parseDevWatchArgs([
        "--watch-path",
        "src",
        "--watch-preserve-output",
        "src/bin.ts",
        "--port",
        "44873",
        "--watch-path=ignored",
      ]),
    ).toEqual({
      watchPaths: ["src"],
      preserveOutput: true,
      script: "src/bin.ts",
      scriptArgs: ["--port", "44873", "--watch-path=ignored"],
    });
    expect(parseDevWatchArgs(["src/bin.ts"])).toEqual({
      problem: "Give at least one --watch-path.",
    });
    expect(parseDevWatchArgs(["--watch-path=src"])).toEqual({ problem: "Give the script to run." });
    expect(parseDevWatchArgs(["--watch-path"])).toEqual({ problem: "--watch-path needs a path." });
    expect(parseDevWatchArgs(["--watch-path=src", "--inspect", "src/bin.ts"])).toEqual({
      problem: "Unknown option --inspect.",
    });
  });

  it("names the server by its script and arguments as given, as node --watch does", () => {
    const args = { watchPaths: ["src"], preserveOutput: false, script: "src/bin.ts" };
    expect(commandLabel({ ...args, scriptArgs: [] })).toBe("'src/bin.ts'");
    expect(commandLabel({ ...args, scriptArgs: ["--port", "44873"] })).toBe(
      "'src/bin.ts --port 44873'",
    );
  });

  it("is what apps/server's dev script runs, on the paths node --watch watched", () => {
    const [node, watcher, ...args] = serverPackageJson.scripts.dev.split(" ");
    expect(node).toBe("node");
    expect(NodePath.resolve(import.meta.dirname, "../../apps/server", watcher!)).toBe(
      NodePath.join(import.meta.dirname, "dev-watch.ts"),
    );
    expect(parseDevWatchArgs(args)).toEqual({
      watchPaths: ["src", "../../packages", "package.json"],
      preserveOutput: false,
      script: "src/bin.ts",
      scriptArgs: [],
    });
  });
});

// A detached helper leaves the job object Node puts its children in, so only a tree kill ends it.
const SERVER_WITH_DETACHED_HELPER = `
const { spawn } = require("node:child_process");
const helper = spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)"], {
  detached: true,
  stdio: ["ignore", "inherit", "ignore"],
});
process.stdout.write(helper.pid + "\\n");
setInterval(() => {}, 1000);
`;

// Fails its first start, as a server does that finds a stale record naming a live pid.
const SERVER_FAILING_ONCE = `
import * as NodeFS from "node:fs";
const marker = new URL("./failed-once", import.meta.url);
if (!NodeFS.existsSync(marker)) {
  NodeFS.writeFileSync(marker, "");
  process.stderr.write("A server is already running for this home.\\n");
  process.exit(3);
}
process.stdout.write("up\\n");
setInterval(() => {}, 1000);
`;

// Refuses to start, as the server's start check does, while its record names a live pid.
const SERVER_CHECKING_ITS_RECORD = `
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";
const file = NodePath.join(process.env.NABLAENGINE_HOME, "userdata", "server-runtime.json");
let pid = 0;
try { pid = JSON.parse(NodeFS.readFileSync(file, "utf8")).pid; } catch {}
let alive = false;
try { process.kill(pid, 0); alive = pid > 0; } catch {}
if (alive) {
  process.stderr.write("A Nabla chat engine is already running (pid " + pid + ").\\n");
  process.exit(1);
}
process.stdout.write("up\\n");
setInterval(() => {}, 1000);
`;

describe("dev-watch.ts", () => {
  it("sets aside a record naming a live pid that serves nothing, so the first start succeeds", async () => {
    const root = makeRoot();
    NodeFS.mkdirSync(NodePath.join(root, "src"));
    NodeFS.writeFileSync(NodePath.join(root, "server.mjs"), SERVER_CHECKING_ITS_RECORD);
    const home = NodePath.join(root, "home");
    const recordFile = serverRuntimeRecordPath(home)!;
    // This test's own process holds the pid; the port is one nothing listens on.
    const probe = NodeNet.createServer();
    await new Promise<void>((resolve) => probe.listen(0, "127.0.0.1", resolve));
    const { port } = probe.address() as NodeNet.AddressInfo;
    await new Promise<void>((resolve) => probe.close(() => resolve()));
    NodeFS.mkdirSync(NodePath.dirname(recordFile), { recursive: true });
    NodeFS.writeFileSync(
      recordFile,
      JSON.stringify({ version: 1, pid: process.pid, port, origin: `http://127.0.0.1:${port}` }),
    );
    const watcher = NodeChildProcess.spawn(
      process.execPath,
      [NodePath.join(import.meta.dirname, "dev-watch.ts"), "--watch-path=src", "server.mjs"],
      {
        cwd: root,
        env: { ...process.env, NABLAENGINE_HOME: home },
        stdio: ["ignore", "pipe", "pipe"],
      },
    );
    let stderr = "";
    watcher.stderr!.on("data", (chunk: Buffer) => (stderr += String(chunk)));
    const closed = new Promise<void>((resolve) => watcher.once("close", () => resolve()));
    try {
      await new Promise<void>((resolve) =>
        watcher.stdout!.on("data", (chunk: Buffer) => String(chunk).includes("up") && resolve()),
      );
      expect(stderr).toContain(`Set ${recordFile} aside as server-runtime.json.stale`);
      expect(stderr).not.toContain("already running");
      expect(stderr).not.toContain("No server is running");
      expect(NodeFS.existsSync(staleRecordPath(recordFile))).toBe(true);
      const log = NodeFS.readFileSync(devWatchLogPath(home)!, "utf8");
      expect(log).toContain(`Set ${recordFile} aside`);
      expect(log.match(/ Started 'server\.mjs' \(pid \d+\)$/gmu)).toHaveLength(1);
    } finally {
      if (HostProcess.Platform.defaultValue() === "win32") await endProcessTree(watcher.pid!);
      else watcher.kill("SIGTERM");
      await closed;
    }
  });

  it("starts a server that failed to start again, says why on stderr and logs it in the dev home", async () => {
    const root = makeRoot();
    NodeFS.mkdirSync(NodePath.join(root, "src"));
    NodeFS.writeFileSync(NodePath.join(root, "server.mjs"), SERVER_FAILING_ONCE);
    const home = NodePath.join(root, "home");
    const watcher = NodeChildProcess.spawn(
      process.execPath,
      [NodePath.join(import.meta.dirname, "dev-watch.ts"), "--watch-path=src", "server.mjs"],
      {
        cwd: root,
        env: { ...process.env, NABLAENGINE_HOME: home },
        stdio: ["ignore", "pipe", "pipe"],
      },
    );
    let stderr = "";
    watcher.stderr!.on("data", (chunk: Buffer) => (stderr += String(chunk)));
    const closed = new Promise<void>((resolve) => watcher.once("close", () => resolve()));
    try {
      await new Promise<void>((resolve) =>
        watcher.stdout!.on("data", (chunk: Buffer) => String(chunk).includes("up") && resolve()),
      );
      expect(stderr).toContain("A server is already running for this home.");
      expect(stderr).toContain(
        "No server is running: 'server.mjs' failed to start (it exited with code 3 ",
      );
      expect(stderr).toContain("Starting it again in 1 s (retry 1 of 6).");
      const log = NodeFS.readFileSync(devWatchLogPath(home)!, "utf8");
      expect(log).toMatch(/^\S+ Watching src for 'server\.mjs' \(pid \d+\)$/mu);
      expect(log.match(/ Started 'server\.mjs' \(pid \d+\)$/gmu)).toHaveLength(2);
      expect(log).toContain("Starting it again in 1 s (retry 1 of 6).");
    } finally {
      if (HostProcess.Platform.defaultValue() === "win32") await endProcessTree(watcher.pid!);
      else watcher.kill("SIGTERM");
      await closed;
    }
  });

  it("logs nowhere without a dev home", () => {
    expect(devWatchLogPath(undefined)).toBeUndefined();
    expect(devWatchLogPath(" ")).toBeUndefined();
    expect(devWatchLogPath("home")).toBe(
      NodePath.join("home", "userdata", "logs", "dev-watch.log"),
    );
  });
});

describe("endProcessTree", () => {
  it.skipIf(HostProcess.Platform.defaultValue() !== "win32")(
    "ends the server and the helpers it started on Windows, detached ones included",
    async () => {
      const server = NodeChildProcess.spawn(process.execPath, ["-e", SERVER_WITH_DETACHED_HELPER], {
        stdio: ["ignore", "pipe", "ignore"],
      });
      const output = server.stdout!;
      const line = await new Promise<Buffer>((resolve) => output.once("data", resolve));
      const helperPid = Number(String(line).trim());
      helperPids.push(helperPid);
      expect(isRunning(helperPid)).toBe(true);

      // Both processes hold the pipe, so it closes only once both have ended.
      const closed = new Promise<void>((resolve) => output.resume().once("close", () => resolve()));
      expect(await endProcessTree(server.pid!)).toBe(true);
      await closed;
      expect(isRunning(helperPid)).toBe(false);
    },
  );
});

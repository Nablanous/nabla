import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as PlatformError from "effect/PlatformError";
import * as Queue from "effect/Queue";
import * as TestClock from "effect/testing/TestClock";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, describe, it } from "@effect/vitest";

import { makeSessionStore, type SavedSession } from "./sessionStore.ts";

const record = (turns: number): SavedSession => ({
  version: 2,
  sessionId: "session-1",
  cwd: "/work",
  meta: {},
  history: Array.from({ length: turns }, (_, index) => ({ role: "user", content: `${index}` })),
});

/** A store over a disk whose renames wait for `release`; `landed` lists what reached the file. */
const makeHeldStore = Effect.gen(function* () {
  const fileSystem = yield* FileSystem.FileSystem;
  const stateDir = yield* fileSystem.makeTempDirectoryScoped();
  const reached = yield* Queue.unbounded<void>();
  const release = yield* Queue.unbounded<void>();
  const landed: Array<number> = [];
  /** While set, a rename that was let through fails, the way a full or lost disk refuses it. */
  const disk = { refuses: false };
  const held: FileSystem.FileSystem = {
    ...fileSystem,
    rename: (from, to) =>
      Effect.gen(function* () {
        const saved = JSON.parse(yield* fileSystem.readFileString(from)) as SavedSession;
        yield* Queue.offer(reached, undefined);
        yield* Queue.take(release);
        if (disk.refuses) {
          return yield* PlatformError.systemError({
            _tag: "NotFound",
            module: "FileSystem",
            method: "rename",
          });
        }
        yield* fileSystem.rename(from, to);
        landed.push(saved.history.length);
      }),
  };
  const store = yield* makeSessionStore(stateDir).pipe(
    Effect.provideService(FileSystem.FileSystem, held),
  );
  return {
    store,
    stateDir,
    landed,
    disk,
    /** The next write has reached its rename. */
    reached: Queue.take(reached),
    /** Lets one rename through. */
    release: Queue.offer(release, undefined),
  };
});

/** Starts `effect` and runs it up to its first wait, so what it queued is queued on return. */
const begin = <A, E>(effect: Effect.Effect<A, E>) =>
  Effect.forkChild(effect, { startImmediately: true });

describe("session store", () => {
  it.effect("writes one snapshot at a time, the newest next, and never an older one after it", () =>
    Effect.gen(function* () {
      const { store, landed, reached, release, stateDir } = yield* makeHeldStore;
      const first = yield* begin(store.save(record(1)));
      yield* reached;
      // Two more snapshots while the first write is stuck: the older of them is never written.
      const second = yield* begin(store.save(record(2)));
      const third = yield* begin(store.save(record(3)));
      assert.deepStrictEqual(landed, []);

      yield* release;
      yield* Fiber.join(first);
      assert.deepStrictEqual(landed, [1]);
      // Both later saves end with the newest snapshot on disk.
      yield* reached;
      yield* release;
      yield* Fiber.join(second);
      yield* Fiber.join(third);
      assert.deepStrictEqual(landed, [1, 3]);

      // Nothing stays behind: no temporary file, and a later save starts a new writer.
      const path = yield* Path.Path;
      const fileSystem = yield* FileSystem.FileSystem;
      assert.deepStrictEqual(yield* fileSystem.readDirectory(stateDir), ["session-1.json"]);
      const fourth = yield* begin(store.save(record(4)));
      yield* reached;
      yield* release;
      yield* Fiber.join(fourth);
      const saved = JSON.parse(
        yield* fileSystem.readFileString(path.join(stateDir, "session-1.json")),
      ) as SavedSession;
      assert.strictEqual(saved.history.length, 4);
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("keeps writing after a caller's deadline, and serves a later save in order", () =>
    Effect.gen(function* () {
      const { store, landed, reached, release } = yield* makeHeldStore;
      const waited = yield* begin(store.save(record(1)).pipe(Effect.timeoutOption("10 seconds")));
      yield* reached;
      yield* TestClock.adjust("10 seconds");
      // The caller stopped waiting; the write itself was not cut.
      assert.isTrue((yield* Fiber.join(waited))._tag === "None");
      const later = yield* begin(store.save(record(2)));
      yield* release;
      yield* reached;
      yield* release;
      yield* Fiber.join(later);
      assert.deepStrictEqual(landed, [1, 2]);
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("reads the newest snapshot it was given, also one the disk has not taken yet", () =>
    Effect.gen(function* () {
      const { store, reached, release } = yield* makeHeldStore;
      const first = yield* begin(store.save(record(1)));
      yield* reached;
      yield* release;
      yield* Fiber.join(first);
      // On disk: one message. A newer snapshot is stuck in its write, and one newer still waits.
      const second = yield* begin(store.save(record(2)));
      yield* reached;
      const third = yield* begin(store.save(record(3)));
      // A session closed now and resumed must continue from the newest, not from the file.
      assert.strictEqual((yield* store.load("session-1")).history.length, 3);

      yield* release;
      yield* reached;
      yield* release;
      yield* Fiber.join(second);
      yield* Fiber.join(third);
      assert.strictEqual((yield* store.load("session-1")).history.length, 3);
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("refuses to read a session whose newest snapshot the disk refused", () =>
    Effect.gen(function* () {
      const { store, disk, reached, release } = yield* makeHeldStore;
      const first = yield* begin(store.save(record(1)));
      yield* reached;
      yield* release;
      yield* Fiber.join(first);

      disk.refuses = true;
      const second = yield* begin(Effect.exit(store.save(record(2))));
      yield* reached;
      yield* release;
      assert.strictEqual((yield* Fiber.join(second))._tag, "Failure");
      // The file holds one message and the session had two: reading it would go back in time.
      const read = yield* Effect.flip(store.load("session-1"));
      assert.strictEqual(read._tag, "SessionSaveLost");

      // The next snapshot to land makes the file the newest again.
      disk.refuses = false;
      const third = yield* begin(store.save(record(3)));
      yield* reached;
      yield* release;
      yield* Fiber.join(third);
      assert.strictEqual((yield* store.load("session-1")).history.length, 3);
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("removes a discarded session's file when its write lands after all", () =>
    Effect.gen(function* () {
      const { store, stateDir, reached, release } = yield* makeHeldStore;
      const fileSystem = yield* FileSystem.FileSystem;
      // The write is stuck in its rename when the session is given up, and a newer snapshot waits.
      const first = yield* begin(Effect.exit(store.save(record(1))));
      yield* reached;
      const second = yield* begin(Effect.exit(store.save(record(2))));
      yield* store.discard("session-1");
      // The snapshot that was still waiting is never written.
      assert.strictEqual((yield* Fiber.join(second))._tag, "Failure");

      yield* release;
      yield* Fiber.join(first);
      assert.deepStrictEqual(yield* fileSystem.readDirectory(stateDir), []);
      assert.strictEqual((yield* Effect.exit(store.load("session-1")))._tag, "Failure");
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("reads a format 1 file's history without its settings, and no file of another id", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const stateDir = yield* fileSystem.makeTempDirectoryScoped();
      const store = yield* makeSessionStore(stateDir);
      // As the second review's agent wrote it: the same version, a policy of strings.
      yield* fileSystem.writeFileString(
        path.join(stateDir, "old.json"),
        JSON.stringify({
          version: 1,
          sessionId: "old",
          cwd: "/work",
          model: "qwen3:4b",
          meta: { toolPolicy: { allow: ["cad__extrude"] } },
          history: [{ role: "user", content: "Hello" }],
          allowAlways: ["cad"],
        }),
      );
      assert.deepStrictEqual(yield* store.load("old"), {
        meta: undefined,
        model: "qwen3:4b",
        history: [{ role: "user", content: "Hello" }],
      });

      yield* store.save({ ...record(1), sessionId: "new", meta: { contextSize: 16384 } });
      assert.deepStrictEqual((yield* store.load("new")).meta, { contextSize: 16384 });
      // A file whose content names another session is not that session.
      yield* fileSystem.copyFile(
        path.join(stateDir, "new.json"),
        path.join(stateDir, "other.json"),
      );
      const misnamed = yield* Effect.exit(store.load("other"));
      assert.strictEqual(misnamed._tag, "Failure");
      assert.strictEqual((yield* Effect.exit(store.load("absent")))._tag, "Failure");
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );
});

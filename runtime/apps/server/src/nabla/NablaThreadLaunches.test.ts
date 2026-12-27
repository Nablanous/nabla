import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import { ThreadId } from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import { describe } from "vite-plus/test";

import * as ServerConfig from "../config.ts";
import * as NablaThreadLaunches from "./NablaThreadLaunches.ts";

const task = ThreadId.make("0d6c2a8e-1b2c-4d3e-8f4a-5b6c7d8e9f01");
const launched = ThreadId.make("mcp:launch:0123abcd%3Aodd");

/** A fresh service over the same state folder, as after an engine restart. */
const start = (stateDir: string) =>
  Layer.build(
    NablaThreadLaunches.layer.pipe(
      Layer.provide(
        Layer.succeed(ServerConfig.ServerConfig, {
          stateDir,
        } as ServerConfig.ServerConfig["Service"]),
      ),
    ),
  ).pipe(Effect.map((context) => Context.get(context, NablaThreadLaunches.NablaThreadLaunches)));

describe("NablaThreadLaunches", () => {
  it.effect("keeps the launching thread across a restart, and the first record stands", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const stateDir = yield* fileSystem.makeTempDirectoryScoped({ prefix: "nabla-launches-" });

      const first = yield* start(stateDir);
      expect(yield* first.lookup(launched)).toEqual({ _tag: "none" });
      yield* first.record(launched, task);
      // A retry of the same launch from another thread changes nothing.
      yield* first.record(launched, ThreadId.make("thread-other"));
      expect(yield* first.lookup(launched)).toEqual({ _tag: "launched", launchedByThreadId: task });

      const restarted = yield* start(stateDir);
      expect(yield* restarted.lookup(launched)).toEqual({
        _tag: "launched",
        launchedByThreadId: task,
      });
      yield* restarted.record(launched, ThreadId.make("thread-other"));
      expect(yield* (yield* start(stateDir)).lookup(launched)).toEqual({
        _tag: "launched",
        launchedByThreadId: task,
      });

      // One file per thread, named by the id's digest, holding no more than the two ids.
      const directory = path.join(stateDir, NablaThreadLaunches.LAUNCH_DIRECTORY);
      const [file] = yield* fileSystem.readDirectory(directory);
      expect(file).toMatch(/^[0-9a-f]{64}\.json$/u);
      expect(JSON.parse(yield* fileSystem.readFileString(path.join(directory, file!)))).toEqual({
        version: 1,
        threadId: launched,
        launchedByThreadId: task,
      });
    }).pipe(Effect.scoped, Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
  );

  it.effect("reads a damaged record as unreadable, never as no launch", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const stateDir = yield* fileSystem.makeTempDirectoryScoped({ prefix: "nabla-launches-" });
      const service = yield* start(stateDir);
      yield* service.record(launched, task);
      const directory = path.join(stateDir, NablaThreadLaunches.LAUNCH_DIRECTORY);
      const [file] = yield* fileSystem.readDirectory(directory);
      yield* fileSystem.writeFileString(path.join(directory, file!), "{not json");

      expect(yield* (yield* start(stateDir)).lookup(launched)).toEqual({ _tag: "unreadable" });
    }).pipe(Effect.scoped, Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
  );

  it.effect("fails a record it cannot write", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const stateDir = yield* fileSystem.makeTempDirectoryScoped({ prefix: "nabla-launches-" });
      // A file where the records folder would go.
      yield* fileSystem.writeFileString(
        path.join(stateDir, NablaThreadLaunches.LAUNCH_DIRECTORY),
        "",
      );
      const error = yield* (yield* start(stateDir)).record(launched, task).pipe(Effect.flip);
      expect(error).toMatchObject({ _tag: "NablaThreadLaunchRecordError", threadId: launched });
    }).pipe(Effect.scoped, Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
  );
});

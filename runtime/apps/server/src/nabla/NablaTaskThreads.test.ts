import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import { ThreadId } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as PlatformError from "effect/PlatformError";
import { HttpClient } from "effect/http";
import { describe } from "vite-plus/test";

import * as ServerConfig from "../config.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";
import * as NablaRuntime from "./runtime.ts";

const taskThread = ThreadId.make("0d6c2a8e-1b2c-4d3e-8f4a-000000000001");
const personThread = ThreadId.make("0d6c2a8e-1b2c-4d3e-8f4a-000000000002");

describe("NablaTaskThreads", () => {
  it.effect("marks a delegated task's thread in the state folder, where a restart finds it", () =>
    Effect.gen(function* () {
      const first = yield* NablaTaskThreads.make;
      expect(yield* first.isTaskThread(taskThread)).toBe(false);
      yield* first.mark(taskThread);
      // Marking again is a no-op, as a replayed create does.
      yield* first.mark(taskThread);
      expect(yield* first.isTaskThread(taskThread)).toBe(true);
      expect(yield* first.isTaskThread(personThread)).toBe(false);

      // Another instance over the same folder, as after an engine restart.
      const restarted = yield* NablaTaskThreads.make;
      expect(yield* restarted.isTaskThread(taskThread)).toBe(true);
      expect(yield* restarted.isTaskThread(personThread)).toBe(false);

      const { stateDir } = yield* ServerConfig.ServerConfig;
      const path = yield* Path.Path;
      const fileSystem = yield* FileSystem.FileSystem;
      const markers = yield* fileSystem.readDirectory(
        path.join(stateDir, NablaTaskThreads.MARKER_DIRECTORY),
      );
      // The file name is a digest, never the id itself.
      expect(markers).toHaveLength(1);
      expect(markers[0]).toMatch(/^[0-9a-f]{64}\.json$/u);
    }).pipe(
      Effect.provide(
        ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-nabla-task-threads-" }).pipe(
          Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
        ),
      ),
    ),
  );

  it.effect("counts a thread whose mark cannot be read as a task's", () =>
    Effect.gen(function* () {
      const taskThreads = yield* NablaTaskThreads.make;
      expect(yield* taskThreads.isTaskThread(personThread)).toBe(true);
    }).pipe(
      Effect.provide(
        Layer.mergeAll(
          FileSystem.layerNoop({
            exists: (path) =>
              Effect.fail(
                PlatformError.systemError({
                  _tag: "PermissionDenied",
                  module: "FileSystem",
                  method: "exists",
                  pathOrDescriptor: path,
                }),
              ),
          }),
          Path.layer,
          NodeCrypto.layer,
          Layer.succeed(ServerConfig.ServerConfig, {
            stateDir: "/engine-state",
          } as ServerConfig.ServerConfig["Service"]),
        ),
      ),
    ),
  );

  // The session manager and the thread tools read the marks optionally, so a server that lost
  // them would hand every delegated task's thread the full MCP grant.
  it.effect("comes with the Nabla services the server runs below its runtime", () =>
    Effect.gen(function* () {
      const marks = yield* Effect.serviceOption(NablaTaskThreads.NablaTaskThreads);
      expect(Option.isSome(marks)).toBe(true);
    }).pipe(
      Effect.provide(
        NablaRuntime.layerServices.pipe(
          Layer.provide(
            Layer.mergeAll(
              Layer.succeed(
                HttpClient.HttpClient,
                HttpClient.make(() => Effect.never),
              ),
              ServerConfig.layerTest(process.cwd(), {
                prefix: "nabla-engine-nabla-task-threads-",
              }).pipe(Layer.provideMerge(NodeServices.layer)),
              NodeCrypto.layer,
            ),
          ),
        ),
      ),
    ),
  );
});

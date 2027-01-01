import * as NodeServices from "@effect/platform-node/NodeServices";
import { it } from "@effect/vitest";
import {
  AGENT_PROCESS_PRIORITY,
  setAgentProcessPrioritySetterForTest,
} from "@nabla-engine/shared/nablaProcessPriority";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Sink from "effect/Sink";
import * as Stream from "effect/Stream";
import * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";
import { afterEach, describe, expect } from "vite-plus/test";

import * as OpenCodeRuntime from "./OpenCodeRuntime.ts";
import { OpenCodeServerLedger } from "./OpenCodeServerLedger.ts";

describe("OpenCodeRuntime process priority", () => {
  let restorePriority: (() => void) | undefined;

  afterEach(() => {
    restorePriority?.();
    restorePriority = undefined;
  });

  it.effect(
    "lowers the spawned pid in startOpenCodeServerProcess, ignores refusal, and skips probes",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          const calls: Array<{ pid: number; priority: number }> = [];
          restorePriority = setAgentProcessPrioritySetterForTest((pid, priority) => {
            calls.push({ pid, priority });
            throw Object.assign(new Error("EPERM"), { code: "EPERM" });
          });

          const encoder = new TextEncoder();
          let nextPid = 46006;
          const spawner = ChildProcessSpawner.make(() => {
            const pid = nextPid++;
            const isServer = pid === 46006;
            return Effect.succeed(
              ChildProcessSpawner.makeHandle({
                pid: ChildProcessSpawner.ProcessId(pid),
                exitCode: isServer ? Effect.never : Effect.succeed(ChildProcessSpawner.ExitCode(0)),
                isRunning: Effect.succeed(isServer),
                kill: () => Effect.void,
                stdin: Sink.drain,
                stdout: Stream.make(
                  encoder.encode(
                    isServer ? "opencode server listening on http://127.0.0.1:4096\n" : "1.14.19\n",
                  ),
                ),
                stderr: Stream.empty,
                all: Stream.empty,
                getInputFd: () => Sink.drain,
                getOutputFd: () => Stream.empty,
                unref: Effect.succeed(Effect.void),
              }),
            );
          });

          const runtimeLayer = OpenCodeRuntime.layer.pipe(
            Layer.provide(Layer.succeed(ChildProcessSpawner.ChildProcessSpawner, spawner)),
            Layer.provide(
              Layer.succeed(OpenCodeServerLedger, { track: () => Effect.succeed(Effect.void) }),
            ),
            Layer.provide(NodeServices.layer),
          );

          const runtime = yield* OpenCodeRuntime.OpenCodeRuntime.pipe(Effect.provide(runtimeLayer));
          const server = yield* runtime.startOpenCodeServerProcess({
            binaryPath: "opencode",
            directory: process.cwd(),
            port: 4096,
            verify: () => Effect.succeed("1.14.19"),
          });
          expect(server.url).toBe("http://127.0.0.1:4096");
          expect(calls).toEqual([{ pid: 46006, priority: AGENT_PROCESS_PRIORITY }]);

          // Probe command (`--version` etc.) must not call lowerAgentProcessPriority.
          const probe = yield* runtime.runOpenCodeCommand({
            binaryPath: "opencode",
            args: ["--version"],
          });
          expect(probe.stdout.trim()).toBe("1.14.19");
          expect(calls).toEqual([{ pid: 46006, priority: AGENT_PROCESS_PRIORITY }]);
        }),
      ),
  );
});

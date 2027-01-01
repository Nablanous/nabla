import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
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

import * as AcpSessionRuntime from "./AcpSessionRuntime.ts";
import { makeAcpClientTerminals } from "./clientTerminals.ts";

function fakeHandle(pid: number) {
  return ChildProcessSpawner.makeHandle({
    pid: ChildProcessSpawner.ProcessId(pid),
    exitCode: Effect.succeed(ChildProcessSpawner.ExitCode(0)),
    isRunning: Effect.succeed(false),
    kill: () => Effect.void,
    stdin: Sink.drain,
    stdout: Stream.empty,
    stderr: Stream.empty,
    all: Stream.empty,
    getInputFd: () => Sink.drain,
    getOutputFd: () => Stream.empty,
    unref: Effect.succeed(Effect.void),
  });
}

describe("provider-acp process priority", () => {
  let restorePriority: (() => void) | undefined;

  afterEach(() => {
    restorePriority?.();
    restorePriority = undefined;
  });

  it.effect("lowers the spawned pid in AcpSessionRuntime and ignores refusal", () =>
    Effect.scoped(
      Effect.gen(function* () {
        const calls: Array<{ pid: number; priority: number }> = [];
        restorePriority = setAgentProcessPrioritySetterForTest((pid, priority) => {
          calls.push({ pid, priority });
          throw Object.assign(new Error("EPERM"), { code: "EPERM" });
        });

        yield* AcpSessionRuntime.make({
          spawn: {
            command: "acp-agent",
            args: [],
            shell: false,
          },
          cwd: process.cwd(),
          clientInfo: { name: "nabla-test", version: "0.0.0" },
          mcpServers: [],
        }).pipe(
          Effect.provideService(
            ChildProcessSpawner.ChildProcessSpawner,
            ChildProcessSpawner.make(() => Effect.succeed(fakeHandle(45005))),
          ),
        );

        expect(calls).toEqual([{ pid: 45005, priority: AGENT_PROCESS_PRIORITY }]);
      }),
    ).pipe(Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
  );

  it.effect("lowers the spawned pid in ACP agent clientTerminals.create", () =>
    Effect.scoped(
      Effect.gen(function* () {
        const calls: Array<{ pid: number; priority: number }> = [];
        restorePriority = setAgentProcessPrioritySetterForTest((pid, priority) => {
          calls.push({ pid, priority });
        });

        const terminals = yield* makeAcpClientTerminals({ defaultCwd: process.cwd() }).pipe(
          Effect.provideService(
            ChildProcessSpawner.ChildProcessSpawner,
            ChildProcessSpawner.make(() => Effect.succeed(fakeHandle(45006))),
          ),
        );
        yield* Effect.addFinalizer(() => terminals.disposeAll);
        const created = yield* terminals.create({ sessionId: "session", command: "fixture" });
        yield* terminals.waitForExit({ sessionId: "session", terminalId: created.terminalId });

        expect(calls).toEqual([{ pid: 45006, priority: AGENT_PROCESS_PRIORITY }]);
      }),
    ).pipe(Effect.provide(Layer.mergeAll(NodeServices.layer))),
  );
});

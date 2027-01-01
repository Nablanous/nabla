// @effect-diagnostics nodeBuiltinImport:off - spies on Node child_process and OS priority constants.
import * as ClaudeSdk from "@anthropic-ai/claude-agent-sdk";
import * as NodeChildProcess from "node:child_process";
import * as NodeEvents from "node:events";
import * as NodeOS from "node:os";
import * as NodeStream from "node:stream";
import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { it } from "@effect/vitest";
import { ProviderInstanceId, ProviderSessionId, ThreadId } from "@nabla-engine/contracts";
import { ProviderEventLoggers } from "@nabla-engine/provider-core/server/ProviderEventLoggers";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import {
  AGENT_PROCESS_PRIORITY,
  setAgentProcessPrioritySetterForTest,
} from "@nabla-engine/shared/nablaProcessPriority";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Sink from "effect/Sink";
import * as Stream from "effect/Stream";
import * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";
import { afterEach, describe, expect, vi } from "vite-plus/test";

import {
  ClaudeAgentSdkQueryRunner,
  layerQueryRunner,
  spawnClaudeProcessGroup,
} from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import {
  CodexAppServerClientFactory,
  layerAppServerClientFactory,
} from "../orchestration-v2/Adapters/CodexAdapterV2.ts";
import * as PortScanner from "../preview/PortScanner.ts";
import * as SpawnWorker from "../process/SpawnWorker.ts";
import { execWorkspaceWriteTool } from "../provider/Drivers/LocalModelAdapterV2.ts";

vi.mock("@anthropic-ai/claude-agent-sdk", { spy: true });
vi.mock("node:child_process", { spy: true });

function makeFakeNodeChild(pid: number | undefined) {
  const child = Object.assign(new NodeEvents.EventEmitter(), {
    pid,
    exitCode: null as number | null,
    signalCode: null as NodeJS.Signals | null,
    killed: false,
    stdin: new NodeStream.PassThrough(),
    stdout: new NodeStream.PassThrough(),
    stderr: new NodeStream.PassThrough(),
    stdio: [
      new NodeStream.PassThrough(),
      new NodeStream.PassThrough(),
      new NodeStream.PassThrough(),
      new NodeStream.PassThrough(),
      new NodeStream.PassThrough(),
    ],
    kill: vi.fn(() => true),
    ref: vi.fn(),
    unref: vi.fn(),
  });
  return child;
}

describe("agent subprocess priority", () => {
  let restorePriority: (() => void) | undefined;

  afterEach(() => {
    restorePriority?.();
    restorePriority = undefined;
    vi.restoreAllMocks();
  });

  it("lowers the spawned pid in ClaudeAdapterV2 POSIX branch and ignores refusal", () => {
    const calls: Array<{ pid: number; priority: number }> = [];
    restorePriority = setAgentProcessPrioritySetterForTest((pid, priority) => {
      calls.push({ pid, priority });
      throw Object.assign(new Error("EPERM"), { code: "EPERM" });
    });

    const fakeChild = makeFakeNodeChild(41001);
    vi.spyOn(NodeChildProcess, "spawn").mockReturnValue(
      fakeChild as unknown as NodeChildProcess.ChildProcess,
    );

    const spawned = spawnClaudeProcessGroup({
      command: "claude",
      args: ["--version"],
      cwd: "/tmp",
      env: {},
      signal: new AbortController().signal,
    });

    expect(spawned.pid).toBe(41001);
    expect(calls).toEqual([{ pid: 41001, priority: AGENT_PROCESS_PRIORITY }]);
  });

  it.effect("lowers the spawned pid in ClaudeAdapterV2 Windows branch once spawn reports pid", () =>
    Effect.scoped(
      Effect.gen(function* () {
        const calls: Array<{ pid: number; priority: number }> = [];
        restorePriority = setAgentProcessPrioritySetterForTest((pid, priority) => {
          calls.push({ pid, priority });
        });

        const fakeWorkerChild = makeFakeNodeChild(undefined);
        vi.spyOn(SpawnWorker, "spawnPiped").mockReturnValue(
          fakeWorkerChild as unknown as ReturnType<typeof SpawnWorker.spawnPiped>,
        );
        vi.spyOn(ClaudeSdk, "query").mockImplementation((params) => {
          const spawn = params.options?.spawnClaudeCodeProcess;
          expect(spawn).toBeTypeOf("function");
          spawn!({
            command: "claude.exe",
            args: [],
            cwd: "C:\\repo",
            env: {},
            signal: new AbortController().signal,
          });
          fakeWorkerChild.pid = 42002;
          fakeWorkerChild.emit("spawn");
          return {
            [Symbol.asyncIterator]: () => ({
              next: async () => ({ done: true as const, value: undefined }),
            }),
            close: () => {},
          } as unknown as ReturnType<typeof ClaudeSdk.query>;
        });

        const runner = yield* ClaudeAgentSdkQueryRunner;
        yield* runner.open({
          options: {
            model: "claude-sonnet-4-6",
            tools: { type: "preset", preset: "claude_code" },
            permissionMode: "default",
            sessionId: "00000000-0000-4000-8000-000000000001",
          },
          threadId: ThreadId.make("thread-win-priority"),
          providerSessionId: ProviderSessionId.make("session-win-priority"),
        });

        expect(calls).toEqual([{ pid: 42002, priority: AGENT_PROCESS_PRIORITY }]);
      }).pipe(
        Effect.provide(
          layerQueryRunner.pipe(
            Layer.provide(PortScanner.layerTest),
            Layer.provide(
              Layer.succeed(ProviderEventLoggers, { native: undefined, canonical: undefined }),
            ),
            Layer.provide(Layer.succeed(HostProcess.Platform, "win32")),
          ),
        ),
      ),
    ).pipe(Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
  );

  it.effect("lowers the spawned pid in CodexAdapterV2 and ignores refusal", () =>
    Effect.scoped(
      Effect.gen(function* () {
        const calls: Array<{ pid: number; priority: number }> = [];
        restorePriority = setAgentProcessPrioritySetterForTest((pid, priority) => {
          calls.push({ pid, priority });
          throw Object.assign(new Error("EACCES"), { code: "EACCES" });
        });

        const handle = ChildProcessSpawner.makeHandle({
          pid: ChildProcessSpawner.ProcessId(43003),
          exitCode: Effect.never,
          isRunning: Effect.succeed(true),
          kill: () => Effect.void,
          stdin: Sink.drain,
          stdout: Stream.empty,
          stderr: Stream.empty,
          all: Stream.empty,
          getInputFd: () => Sink.drain,
          getOutputFd: () => Stream.empty,
          unref: Effect.succeed(Effect.void),
        });
        const factory = yield* CodexAppServerClientFactory;
        yield* factory.open({
          instanceId: ProviderInstanceId.make("codex"),
          threadId: ThreadId.make("thread-codex-priority"),
          providerSessionId: ProviderSessionId.make("session-codex-priority"),
          runtimePolicy: {
            runtimeMode: "approval-required",
            interactionMode: "default",
            cwd: process.cwd(),
          },
          settings: {
            enabled: true,
            binaryPath: "codex",
            homePath: "",
            shadowHomePath: "",
            launchArgs: "",
            customModels: [],
          },
          environment: {},
        });

        expect(calls).toEqual([{ pid: 43003, priority: AGENT_PROCESS_PRIORITY }]);
        expect(handle.pid).toBe(43003);
      }).pipe(
        Effect.provide(
          layerAppServerClientFactory.pipe(
            Layer.provide(
              Layer.succeed(
                ChildProcessSpawner.ChildProcessSpawner,
                ChildProcessSpawner.make(() =>
                  Effect.succeed(
                    ChildProcessSpawner.makeHandle({
                      pid: ChildProcessSpawner.ProcessId(43003),
                      exitCode: Effect.never,
                      isRunning: Effect.succeed(true),
                      kill: () => Effect.void,
                      stdin: Sink.drain,
                      stdout: Stream.empty,
                      stderr: Stream.empty,
                      all: Stream.empty,
                      getInputFd: () => Sink.drain,
                      getOutputFd: () => Stream.empty,
                      unref: Effect.succeed(Effect.void),
                    }),
                  ),
                ),
              ),
            ),
            Layer.provide(PortScanner.layerTest),
            Layer.provide(
              Layer.succeed(ProviderEventLoggers, { native: undefined, canonical: undefined }),
            ),
          ),
        ),
      ),
    ),
  );

  it("lowers the spawned pid in LocalModelAdapterV2 run_command and ignores refusal", async () => {
    const calls: Array<{ pid: number; priority: number }> = [];
    restorePriority = setAgentProcessPrioritySetterForTest((pid, priority) => {
      calls.push({ pid, priority });
      throw Object.assign(new Error("EPERM"), { code: "EPERM" });
    });

    const fakeChild = makeFakeNodeChild(44004);
    vi.spyOn(NodeChildProcess, "spawn").mockImplementation(() => {
      queueMicrotask(() => {
        fakeChild.stdout.end("priority-ok\n");
        fakeChild.emit("close", 0);
      });
      return fakeChild as unknown as NodeChildProcess.ChildProcess;
    });

    const result = await execWorkspaceWriteTool(
      NodeOS.tmpdir(),
      "run_command",
      { command: "echo priority-ok" },
      new AbortController().signal,
    );

    expect(result.ok).toBe(true);
    expect(result.output).toContain("priority-ok");
    expect(calls).toEqual([{ pid: 44004, priority: AGENT_PROCESS_PRIORITY }]);
  });
});

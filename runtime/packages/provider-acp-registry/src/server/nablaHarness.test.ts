// @effect-diagnostics nodeBuiltinImport:off
import * as NodeFSP from "node:fs/promises";

import * as NodeServices from "@effect/platform-node/NodeServices";
import {
  AcpRegistryOperationError,
  type NablaFolderTrust,
  ProviderInstanceId,
  type RuntimeMode,
} from "@nabla-engine/contracts";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import * as EffectAcpErrors from "@nabla-engine/effect-acp/errors";
import type * as AcpSessionRuntime from "@nabla-engine/provider-acp/server/AcpSessionRuntime";
import {
  type ProviderHostConnectedTools,
  UNKNOWN_CONNECTED_TOOLS,
} from "@nabla-engine/provider-core/server/ProviderHost";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { describe, expect, it } from "@effect/vitest";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import * as Sink from "effect/Sink";
import * as Stream from "effect/Stream";
import * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";
import * as TestClock from "effect/testing/TestClock";
import { parse as parseToml } from "smol-toml";

import { AcpRegistrySettings } from "../settings.ts";
import {
  askingAgent,
  folderAgentOf,
  harnessExitCause,
  harnessStartError,
  holdBackCommands,
  isNablaHarness,
  makeAskingFlavor,
  makeSharedProbes,
  nablaHarnessFlavor,
  NablaSharedProbes,
  normalizeKimiSessionUpdate,
  sharedProbeKey,
  startAsking,
  startInProject,
  withNablaAgentTools,
} from "./nablaHarness.ts";
import type { AcpRegistryConfigurationProbeResult } from "./probe.ts";

const reason = "DeepSeek isn't installed on this computer. Install it in Agent Hub › Providers.";

describe("isNablaHarness", () => {
  it("is an agent that Nabla starts, never one from the registry or a command a person added", () => {
    expect(isNablaHarness({ source: "local", harness: "dsh" })).toBe(true);
    expect(isNablaHarness({ source: "registry", harness: "dsh" })).toBe(false);
    expect(isNablaHarness({ source: "local", harness: "" })).toBe(false);
  });
});

describe("harnessExitCause", () => {
  it("is the launcher's one line, wherever it stands in the output", () => {
    for (const stderr of [
      `nabla: ${reason}`,
      `nabla: ${reason}\r\n`,
      `(node:1) Warning: something else\nnabla: ${reason}\n`,
    ]) {
      expect(harnessExitCause({ code: 2, stderr })).toMatchObject({ reason, retryable: false });
    }
  });

  it("is what Nabla's plugin refuses, inside the agent's own report", () => {
    const refused =
      "DeepSeek isn't using its sandbox here, so Nabla did not start it. Check your own dsh settings.";
    const stderr = [
      "dsh: startup failed: 1 required plugin did not activate",
      "Failed plugins (1):",
      "  nabla-access",
      `    Error: nabla: ${refused}`,
      "        at new apply (file:///C:/nabla/backend/harness_patches/dsh-access.mjs:20:11)",
    ].join("\n");
    expect(harnessExitCause({ code: 1, stderr })).toMatchObject({
      reason: refused,
      retryable: false,
    });
  });

  it("can be tried again only when the launcher says so", () => {
    const retryable = (code: number | undefined) =>
      harnessExitCause({ code, stderr: `nabla: ${reason}` })?.retryable;
    expect([retryable(3), retryable(2), retryable(1), retryable(undefined)]).toEqual([
      true,
      false,
      false,
      false,
    ]);
  });

  it("is nothing for an agent that ended for a reason of its own", () => {
    for (const stderr of [
      "",
      "nabla:",
      "nabla: ",
      "dsh: startup failed",
      `The log says nabla: ${reason}`,
      `nabla: ${"x".repeat(600)}`,
    ]) {
      expect(harnessExitCause({ code: 2, stderr })).toBeUndefined();
    }
  });
});

describe("nablaHarnessFlavor", () => {
  it("does not start again and again what waits for a person", () => {
    const exited = (code: number, stderr: string) => {
      const cause = harnessExitCause({ code, stderr });
      return new EffectAcpErrors.AcpProcessExitedError({
        code,
        stderr,
        ...(cause === undefined ? {} : { cause }),
      });
    };
    expect(harnessStartError(exited(2, `nabla: ${reason}`))?.reason).toBe(reason);
    expect(nablaHarnessFlavor.requiresSignIn(exited(2, `nabla: ${reason}`))).toBe(true);
    expect(nablaHarnessFlavor.requiresSignIn(exited(3, `nabla: ${reason}`))).toBe(false);
    expect(nablaHarnessFlavor.requiresSignIn(exited(2, "out of memory"))).toBe(false);
    expect(nablaHarnessFlavor.requiresSignIn(undefined)).toBe(false);
  });
});

type Runtime = AcpSessionRuntime.AcpSessionRuntime["Service"];

const server = (name: string): EffectAcpSchema.McpServer => ({
  name,
  command: `C:/tools/${name}.exe`,
  args: [],
  env: [],
});
const tools = {
  runsUnasked: () => false,
  actions: [],
  describe: (name: string) => ({ appName: name.toUpperCase(), prompt: "" }),
};
const refusedBy = (data: unknown) =>
  new EffectAcpErrors.AcpRequestError({
    code: -32603,
    errorMessage: "Internal error",
    data,
    method: "session/resume",
  });

/** A runtime that only writes down what it is asked to open, then ends with `answer`. */
const recording = (answer: Effect.Effect<never, EffectAcpErrors.AcpError>) => {
  const opened: Array<ReadonlyArray<unknown>> = [];
  const record =
    (name: string) =>
    (...given: ReadonlyArray<unknown>) =>
      Effect.sync(() => {
        opened.push([name, ...given]);
      }).pipe(Effect.andThen(answer));
  const runtime = {
    start: record("start"),
    loadSession: record("load"),
    resumeSession: record("resume"),
    forkSession: record("fork"),
  } as unknown as Runtime;
  return { opened, runtime: withNablaAgentTools(runtime, [server("notes")], tools) };
};

describe("withNablaAgentTools", () => {
  it.effect("adds the agent's tools to every session it returns to, in the list it takes", () =>
    Effect.gen(function* () {
      const { opened, runtime } = recording(Effect.fail(refusedBy(undefined)));
      const engine = server("nabla-engine");
      const activation = { mcpServers: [engine], acpMcpServers: [], httpMcpServers: [engine] };
      const joined = {
        mcpServers: [engine, server("notes")],
        acpMcpServers: [],
        httpMcpServers: [engine, server("notes")],
      };
      yield* Effect.flip(runtime.loadSession("session-1", activation as never));
      yield* Effect.flip(runtime.resumeSession("session-1", activation as never));
      yield* Effect.flip(runtime.forkSession("session-1", activation as never, { note: "kept" }));
      // Without lists of its own a session takes those the process started with.
      yield* Effect.flip(runtime.resumeSession("session-1"));
      expect(opened).toEqual([
        ["load", "session-1", joined],
        ["resume", "session-1", joined],
        ["fork", "session-1", joined, { note: "kept" }],
        ["resume", "session-1", undefined],
      ]);
    }),
  );

  it.effect("says which tool did not start, and leaves any other failure as it is", () =>
    Effect.gen(function* () {
      const failWith = (error: EffectAcpErrors.AcpError) => {
        const { runtime } = recording(Effect.fail(error));
        return Effect.forEach(
          [
            runtime.start(),
            runtime.loadSession("session-1"),
            runtime.resumeSession("session-1"),
            runtime.forkSession("session-1"),
          ],
          Effect.flip,
        );
      };
      const tool = refusedBy({
        details: "mcp-client(notes): initial connection or tool synchronization failed",
      });
      for (const failure of yield* failWith(tool)) {
        expect(harnessStartError(failure)).toMatchObject({
          reason: "NOTES did not start. Check this tool or remove it from the agent.",
          retryable: false,
        });
        // With the method in it, the chat would start anew and lose what was said.
        expect(failure).not.toHaveProperty("method");
      }
      for (const other of [
        refusedBy(undefined),
        refusedBy(null),
        refusedBy("mcp-client(notes): failed"),
        refusedBy({ details: "Session not found: session-1" }),
        refusedBy({ details: "It said mcp-client(notes): failed" }),
        new EffectAcpErrors.AcpTransportError({ detail: "closed", cause: undefined }),
      ]) {
        for (const failure of yield* failWith(other)) expect(failure).toBe(other);
      }
    }),
  );
});

const decodeSettings = Schema.decodeSync(AcpRegistrySettings);
const LAUNCH = "launch-1";
const freshProbes = Effect.sync(makeSharedProbes);

const models = (currentModelId: string): AcpRegistryConfigurationProbeResult => ({
  probe: {
    instanceId: ProviderInstanceId.make("hub-deepseek"),
    ready: true,
    icon: null,
    authMethods: [],
    models: [{ id: currentModelId, name: currentModelId, description: null }],
    currentModelId,
    configOptions: [],
    sessionManagement: {
      canList: false,
      canLoad: false,
      canResume: false,
      canLogout: false,
      canDelete: false,
      canConfigureProviders: false,
    },
  },
  slashCommands: [],
  skills: [],
});
const didNotStart = new AcpRegistryOperationError({
  reason: "probe_failed",
  message: "It did not start.",
});

/** Checks that count themselves, on an own set of shared checks. */
const counted = Effect.gen(function* () {
  const probes = yield* NablaSharedProbes;
  let checks = 0;
  return {
    probes,
    checks: () => checks,
    check: <E>(answer: Effect.Effect<AcpRegistryConfigurationProbeResult, E>) =>
      Effect.sync(() => {
        checks += 1;
      }).pipe(Effect.andThen(answer)),
  };
});

describe("sharedProbeKey", () => {
  const dsh = {
    source: "local",
    harness: "dsh",
    commandPath: "python",
    commandArgs: ["-I", "dsh"],
  } as const;

  it("is one for every instance that Nabla starts the same way", () => {
    const key = sharedProbeKey(decodeSettings(dsh), []);
    expect(key).toBeDefined();
    expect(sharedProbeKey(decodeSettings({ ...dsh, customModels: ["mine"] }), [])).toBe(key);
    expect(sharedProbeKey(decodeSettings({ ...dsh, commandArgs: ["-I", "other"] }), [])).not.toBe(
      key,
    );
  });

  it("is missing for an agent with an environment of its own, and for one Nabla does not start", () => {
    const own = [{ name: "TOKEN", value: "x", sensitive: false }];
    expect(sharedProbeKey(decodeSettings(dsh), own)).toBeUndefined();
    expect(sharedProbeKey(decodeSettings({ ...dsh, harness: "" }), [])).toBeUndefined();
    expect(sharedProbeKey(decodeSettings({ agentId: "gemini" }), [])).toBeUndefined();
  });
});

describe("NablaSharedProbes", () => {
  it.effect("starts the agent once for all that ask at the same time, and for a while after", () =>
    Effect.gen(function* () {
      const { probes, checks, check } = yield* counted;
      const started = yield* Deferred.make<void>();
      const go = yield* Deferred.make<void>();
      const slow = check(
        Deferred.succeed(started, undefined).pipe(
          Effect.andThen(Deferred.await(go)),
          Effect.as(models("flash")),
        ),
      );
      const all = yield* Effect.forEach([1, 2, 3], () => probes.read(LAUNCH, slow), {
        concurrency: "unbounded",
      }).pipe(Effect.forkChild);
      yield* Deferred.await(started);
      yield* Deferred.succeed(go, undefined);
      const read = yield* Fiber.join(all);
      expect(read.map(({ probe }) => probe.currentModelId)).toEqual(["flash", "flash", "flash"]);
      expect(checks()).toBe(1);

      yield* TestClock.adjust("14 minutes");
      yield* probes.read(LAUNCH, slow);
      expect(checks()).toBe(1);
      yield* probes.read("launch-2", slow);
      expect(checks()).toBe(2);
      yield* TestClock.adjust("2 minutes");
      yield* probes.read(LAUNCH, slow);
      expect(checks()).toBe(3);
    }).pipe(Effect.provideServiceEffect(NablaSharedProbes, freshProbes)),
  );

  it.effect("tries again after a failure, which answers only those who waited for it", () =>
    Effect.gen(function* () {
      const { probes, checks, check } = yield* counted;
      const started = yield* Deferred.make<void>();
      const go = yield* Deferred.make<void>();
      const fails = check(
        Deferred.succeed(started, undefined).pipe(
          Effect.andThen(Deferred.await(go)),
          Effect.andThen(Effect.fail(didNotStart)),
        ),
      );
      const both = yield* Effect.forEach([1, 2], () => Effect.flip(probes.read(LAUNCH, fails)), {
        concurrency: "unbounded",
      }).pipe(Effect.forkChild);
      yield* Deferred.await(started);
      yield* TestClock.adjust("1 second");
      yield* Deferred.succeed(go, undefined);
      expect((yield* Fiber.join(both)).map(({ message }) => message)).toEqual([
        "It did not start.",
        "It did not start.",
      ]);
      expect(checks()).toBe(1);

      yield* TestClock.adjust("1 second");
      const read = yield* probes.read(LAUNCH, check(Effect.succeed(models("pro"))));
      expect(read.probe.currentModelId).toBe("pro");
      expect(checks()).toBe(2);
    }).pipe(Effect.provideServiceEffect(NablaSharedProbes, freshProbes)),
  );

  it.effect("reads anew once forgotten, also when a check from before is still running", () =>
    Effect.gen(function* () {
      const { probes, checks, check } = yield* counted;
      yield* probes.read(LAUNCH, check(Effect.succeed(models("flash"))));
      yield* probes.forget(LAUNCH);
      const started = yield* Deferred.make<void>();
      const go = yield* Deferred.make<void>();
      const before = yield* probes
        .read(
          LAUNCH,
          check(
            Deferred.succeed(started, undefined).pipe(
              Effect.andThen(Deferred.await(go)),
              Effect.as(models("old")),
            ),
          ),
        )
        .pipe(Effect.forkChild);
      yield* Deferred.await(started);
      yield* probes.forget(LAUNCH);
      const after = yield* probes
        .read(LAUNCH, check(Effect.succeed(models("new"))))
        .pipe(Effect.forkChild);
      yield* Deferred.succeed(go, undefined);
      expect((yield* Fiber.join(before)).probe.currentModelId).toBe("old");
      expect((yield* Fiber.join(after)).probe.currentModelId).toBe("new");
      expect(checks()).toBe(3);
    }).pipe(Effect.provideServiceEffect(NablaSharedProbes, freshProbes)),
  );

  it.effect("leaves the next in line to read when a check is called off", () =>
    Effect.gen(function* () {
      const { probes, checks, check } = yield* counted;
      const started = yield* Deferred.make<void>();
      const removed = yield* probes
        .read(
          LAUNCH,
          check(Deferred.succeed(started, undefined).pipe(Effect.andThen(Effect.never))),
        )
        .pipe(Effect.forkChild);
      yield* Deferred.await(started);
      const next = yield* probes
        .read(LAUNCH, check(Effect.succeed(models("flash"))))
        .pipe(Effect.forkChild);
      yield* Fiber.interrupt(removed);
      expect((yield* Fiber.join(next)).probe.currentModelId).toBe("flash");
      expect(checks()).toBe(2);
    }).pipe(Effect.provideServiceEffect(NablaSharedProbes, freshProbes)),
  );
});

const decodeAgent = Schema.decodeSync(AcpRegistrySettings);
const asking = (agentId: string) => {
  const agent = askingAgent(decodeAgent({ agentId }));
  if (agent === undefined) throw new Error(`Nabla cannot make ${agentId} ask`);
  return agent;
};

describe("askingAgent", () => {
  const startedBy = ([commandPath = "", ...commandArgs]: ReadonlyArray<string>) =>
    askingAgent(decodeAgent({ source: "local", commandPath, commandArgs }))?.name;

  it("knows the agents of the registry that Nabla can make ask", () => {
    const names = ["gemini", "grok-build", "kimi-code"].map((agentId) => asking(agentId).name);
    expect(names).toEqual(["Gemini CLI", "Grok Build", "Kimi Code"]);
    for (const agentId of ["kimi", "qwen-code", "opencode", ""]) {
      expect(askingAgent(decodeAgent({ agentId }))).toBeUndefined();
    }
    expect(
      askingAgent(decodeAgent({ source: "local", harness: "dsh", commandPath: "gemini" })),
    ).toBeUndefined();
  });

  it("knows them by the command that a person gives", () => {
    const npm = "C:\\Users\\me\\AppData\\Roaming\\npm";
    for (const command of [
      ["gemini", "--acp"],
      [`${npm}\\gemini.cmd`, "--acp"],
      ["npx", "-y", "@google/gemini-cli@latest", "--acp"],
      ["npm", "exec", "--yes", "--", "@google/gemini-cli", "--acp"],
      ["cmd.exe", "/d", "/c", "gemini", "--acp"],
      ["cmd", "/c", "npx", "-y", "@google/gemini-cli", "--acp"],
      ["node", `${npm}\\node_modules\\@google\\gemini-cli\\bundle\\gemini.js`, "--acp"],
    ]) {
      expect(startedBy(command)).toBe("Gemini CLI");
    }
    for (const command of [
      ["/home/me/.kimi-code/bin/kimi", "acp"],
      ["bunx", "@moonshot-ai/kimi-code", "acp"],
      ["node", "/opt/node_modules/@moonshot-ai/kimi-code/dist/main.mjs", "acp"],
    ]) {
      expect(startedBy(command)).toBe("Kimi Code");
    }
    expect(startedBy(["npx", "-y", "@xai-official/grok@1.0.121", "agent", "stdio"])).toBe(
      "Grok Build",
    );
  });

  it("does not take another program for one of them", () => {
    for (const command of [
      ["qwen", "--acp"],
      ["my-agent", "--model", "gemini"],
      ["gemini-bridge", "acp"],
      ["python", "kimi.py"],
      ["npx", "-y", "kimi-acp-server", "acp"],
      ["node", "agent.js", "gemini"],
    ]) {
      expect(startedBy(command)).toBeUndefined();
    }
  });
});

type Question = EffectAcpSchema.RequestPermissionRequest;
type AskedCall = Omit<Question["toolCall"], "toolCallId">;
type Meta = NonNullable<Question["_meta"]>;

const PROJECT = process.cwd();
const ELSEWHERE = `${PROJECT}-of-another`;
const connected: ProviderHostConnectedTools = {
  ...UNKNOWN_CONNECTED_TOOLS,
  runsUnasked: (tool) => tool === "mcp__nabla-engine__look",
};
const says = (text: string) => ({ type: "content", content: { type: "text", text } }) as const;
const question = (toolCall: AskedCall, once: string, rest: Partial<Question> = {}): Question => ({
  sessionId: "s",
  toolCall: { toolCallId: "c1", ...toolCall },
  options: [
    { optionId: "always", name: "Always", kind: "allow_always" },
    { optionId: once, name: "Allow", kind: "allow_once" },
    { optionId: "reject", name: "Reject", kind: "reject_once" },
  ],
  ...rest,
});

/** What Nabla does with a question in Supervised and in Auto-accept edits, and what its card has. */
const answered = (agentId: string, asked: Question) => {
  const flavor = makeAskingFlavor(asking(agentId), connected);
  const inAccess = (runtimeMode: RuntimeMode) =>
    flavor.permissionDisposition({ runtimeMode, interactionMode: "default", cwd: PROJECT }, asked);
  return {
    access: `${inAccess("approval-required")}, ${inAccess("auto-accept-edits")}`,
    card: flavor.describeApproval(asked, PROJECT),
    forChat: flavor.chatAnswer(asked, PROJECT)?.label,
  };
};

// Every question below is one that the program sent: Gemini CLI, Grok Build 1.0.121 and
// Kimi Code 2.11.0. Only the folders have other names.
describe("a question of Gemini CLI", () => {
  const ask = (toolCall: AskedCall) =>
    answered(
      "gemini",
      question({ status: "pending", content: [], locations: [], ...toolCall }, "proceed_once"),
    );
  const page = (title: string) => ask({ kind: "fetch", title });
  const prompted = (words: string) =>
    page(`Processing URLs and instructions from prompt: "${words}"`);

  it("shows the command, the page and the words of a search", () => {
    const here = says(`[current working directory ${PROJECT}]`);
    expect(ask({ kind: "execute", title: "git status", content: [here] })).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: "git status", cwd: PROJECT },
      forChat: "Allow all commands in this chat",
    });
    const there = says("[in web] (Run the tests) [background]");
    expect(ask({ kind: "execute", title: "npm test", content: [there] }).card).toEqual({
      requestKind: "command",
      prompt: "npm test",
      cwd: "web",
    });
    const opened = {
      access: "ask, ask",
      card: { requestKind: "command", prompt: "https://example.com/a" },
      forChat: "Always allow web pages",
    };
    expect(page("Fetching content from: https://example.com/a")).toEqual(opened);
    expect(prompted("What does https://example.com/a say?")).toEqual(opened);
    expect(ask({ kind: "search", title: 'Searching the web for: "my words"' })).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", appName: "web search", prompt: "my words" },
      forChat: "Always allow web searches",
    });
  });

  it("keeps no answer for pages of this computer, and says when Gemini shortens a request", () => {
    expect(prompted("Read http://127.0.0.1:47421/c1")).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: "http://127.0.0.1:47421/c1" },
    });
    const two = "Compare https://example.com/a and http://localhost:3000";
    expect(prompted(two)).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", appName: "the web", prompt: two },
    });
    const cut = `Read https://example.com/${"a".repeat(72)}...`;
    expect(prompted(cut)).toEqual({
      access: "ask, ask",
      card: {
        requestKind: "command",
        appName: "the web",
        prompt: `${cut}\nGemini CLI shows only the start of this.`,
      },
      // It opens no page of this computer or network by itself.
      forChat: "Always allow web pages",
    });
  });

  it("lets it edit the project in Auto-accept edits, and asks about every other file", () => {
    const write = (path: string) =>
      ask({
        kind: "edit",
        title: "Writing to a file",
        content: [{ type: "diff", path, oldText: "", newText: "x" }],
        locations: [{ path }],
      });
    expect(write(`${PROJECT}/made9.txt`)).toEqual({
      access: "ask, allow",
      card: { requestKind: "file-change", prompt: "made9.txt" },
    });
    for (const file of [`${PROJECT}/.git/hooks/pre-commit`, `${ELSEWHERE}/made9.txt`]) {
      expect(write(file).access).toBe("ask, ask");
    }
    expect(ask({ kind: "search", title: "'SECRET' in .env*" })).toEqual({
      access: "ask, ask",
      card: { requestKind: "file-read", prompt: "'SECRET' in .env*" },
    });
  });

  it("names a connected tool with what it gets, and lets Nabla's own run", () => {
    const uses = (server_name: string, title: string, ...content: AskedCall["content"] & {}) =>
      ask({
        kind: "other",
        title,
        content,
        _meta: { "gemini-cli": { mcp: { server_name, tool_name: "look" } } },
      });
    expect(uses("lab", "look(q: h2)")).toEqual({
      access: "ask, ask",
      card: { requestKind: "permission", appName: "lab", prompt: "look\nq: h2" },
      forChat: "Always allow this session",
    });
    expect(uses("lab", "rm -rf x", says("[timeout: 5]")).card).toMatchObject({
      prompt: "look\nrm -rf x\n[timeout: 5]",
    });
    expect(uses("lab", "look (lab MCP Server)").card).toMatchObject({ prompt: "look" });
    expect(uses("nabla-engine", "look()").access).toBe("allow, allow");
    expect(uses("nabla-engine-2", "look()").access).toBe("ask, ask");
  });

  it("shows a call it has no words for as Gemini names it", () => {
    const title = 'Read MCP resource "Inbox" from server "own"';
    expect(ask({ kind: "read", title })).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: title },
    });
    const old = { kind: "other", title: "send (lab MCP Server)" } as const;
    expect(ask({ ...old, content: [says('{"q":"h1"}')] })).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: 'send (lab MCP Server)\n{"q":"h1"}' },
    });
  });

  it("offers one answer for one request, whatever the program would keep", () => {
    const flavor = makeAskingFlavor(asking("gemini"), connected);
    const asked = question({ kind: "execute", title: "ls" }, "proceed_once");
    const decisions = (from: Question) => flavor.approvalOptions(from).map((one) => one.decision);
    expect(decisions(asked)).toEqual(["accept", "decline"]);
    // A program that only has the name keeps its own answers.
    const other = question({ kind: "execute", title: "ls" }, "yes");
    expect(decisions(other)).toEqual(["accept", "acceptForSession", "decline"]);
    expect(answered("gemini", other)).toEqual({ access: "undefined, undefined" });
  });
});

describe("a question of Grok Build", () => {
  const note = " \u2014 hook 'plugin/nabla/hooks:pre_tool_use[0].hooks[0]' asks: Nabla asks first";
  const byNabla = { hookName: "hook", reason: "Nabla asks first" };
  const ask = (
    name: string,
    kind: NonNullable<AskedCall["kind"]>,
    rawInput: Record<string, unknown> | undefined,
    { reason = byNabla.reason, ...meta }: Meta = {},
  ) =>
    answered(
      "grok-build",
      question(
        {
          kind,
          title: `What Grok says${note}`,
          ...(rawInput === undefined ? {} : { rawInput: { variant: name, ...rawInput } }),
          _meta: { "x.ai/tool": { version: 1, name, namespace: "grok_build" } },
        },
        "allow-once",
        { _meta: { hookAsk: { ...byNabla, reason }, ...meta } },
      ),
    );
  const run = { command: "git status", description: "lab", is_background: false };

  it("shows the command, the page and the words of a search", () => {
    expect(ask("run_terminal_command", "execute", run)).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: "git status" },
      forChat: "Allow all commands in this chat",
    });
    expect(ask("web_fetch", "fetch", { url: "https://example.com/a" })).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: "https://example.com/a" },
      forChat: "Always allow web pages",
    });
    expect(ask("web_fetch", "fetch", { url: "http://127.0.0.1:47441/a" }).forChat).toBeUndefined();
    const search = { query: "my words", allowed_domains: null };
    expect(ask("web_search", "search", search)).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", appName: "web search", prompt: "my words" },
      forChat: "Always allow web searches",
    });
    const narrow = { ...search, allowed_domains: ["example.com", "example.org"] };
    expect(ask("web_search", "search", narrow).card).toMatchObject({
      prompt: "my words\nOnly on: example.com, example.org",
    });
  });

  it("lets it look around in the project, and asks about files outside and with keys", () => {
    const search = { pattern: "tok", path: null, glob: null, "-i": false, multiline: false };
    for (const [name, kind, input] of [
      ["read_file", "read", { target_file: "src/index.ts" }],
      ["read_file", "read", { target_file: `${PROJECT}/readme.md` }],
      ["list_dir", "other", { target_directory: "." }],
      ["grep", "search", search],
      ["grep", "search", { ...search, path: "src", glob: "*.{ts,tsx}" }],
    ] as const) {
      expect(ask(name, kind, input).access).toBe("allow, allow");
    }
    expect(ask("read_file", "read", { target_file: `${ELSEWHERE}/token.txt` })).toEqual({
      access: "ask, ask",
      card: { requestKind: "file-read", prompt: `${ELSEWHERE}/token.txt` },
    });
    for (const [name, kind, input] of [
      ["read_file", "read", { target_file: ".env" }],
      ["read_file", "read", {}],
      ["list_dir", "other", { target_directory: ELSEWHERE }],
      ["grep", "search", { ...search, path: ELSEWHERE }],
      ["grep", "search", { ...search, path: ".env" }],
    ] as const) {
      expect(ask(name, kind, input).access).toBe("ask, ask");
    }
    const keys = { ...search, glob: "**/{.env*,*.ts}" };
    expect(ask("grep", "search", keys)).toEqual({
      access: "ask, ask",
      card: { requestKind: "file-read", prompt: "Search for: tok\nIn files: **/{.env*,*.ts}" },
      forChat: "Always allow file searches",
    });
    for (const glob of ["*", ".e*", "*.en[v]", "**/id_rsa"]) {
      expect(ask("grep", "search", { ...search, glob }).access).toBe("ask, ask");
    }
    // One in another folder asks each time.
    expect(ask("grep", "search", { ...keys, path: ELSEWHERE }).forChat).toBeUndefined();
  });

  it("lets it edit the project in Auto-accept edits, but no file that starts programs", () => {
    expect(ask("write", "edit", { file_path: "made.txt", content: "hi" })).toEqual({
      access: "ask, allow",
      card: { requestKind: "file-change", prompt: "made.txt" },
    });
    const change = { file_path: `${ELSEWHERE}/a.txt`, old_string: "a", new_string: "b" };
    expect(ask("search_replace", "edit", change).access).toBe("ask, ask");
    const description = "Note: This edit contains changes to Git hooks.";
    const hook = { file_path: ".git/hooks/pre-commit", content: "#!/bin/sh\n" };
    expect(ask("write", "edit", hook, { kind: "git_hooks", description })).toEqual({
      access: "ask, ask",
      card: { requestKind: "file-change", prompt: `.git/hooks/pre-commit\n${description}` },
    });
  });

  it("leaves no reason and no argument unsaid, and then keeps no answer for the chat", () => {
    const more = { reason: "Only on Fridays" };
    expect(ask("run_terminal_command", "execute", run, more)).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: "git status\nOnly on Fridays" },
    });
    expect(ask("web_fetch", "fetch", { url: "https://example.com/a" }, more)).toEqual({
      access: "ask, ask",
      card: {
        requestKind: "command",
        appName: "the web",
        prompt: "https://example.com/a\nOnly on Fridays",
      },
    });
    expect(ask("run_terminal_command", "execute", { ...run, as_admin: true })).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: 'git status\n{"as_admin":true}' },
    });
  });

  it("names a connected tool, and shows any other call as Grok does", () => {
    const uses = (tool_name: string) =>
      ask("use_tool", "other", { tool_name, tool_input: { q: "x" } });
    expect(uses("given__look")).toEqual({
      access: "ask, ask",
      card: { requestKind: "permission", appName: "given", prompt: 'look {"q":"x"}' },
      forChat: "Always allow this session",
    });
    expect(uses("nabla-engine__look").access).toBe("allow, allow");
    expect(uses("nabla-engine__look__more").access).toBe("ask, ask");
    const child = { prompt: "Do this.", description: "child", task_id: null };
    const told = {
      access: "ask, ask",
      card: {
        requestKind: "command",
        prompt: 'What Grok says\n{"prompt":"Do this.","description":"child"}',
      },
    };
    expect(ask("spawn_subagent", "other", child)).toEqual(told);
    // Grok 2 says beside the call what it tells a subagent.
    const beside = { variant: "Task", ...child };
    expect(ask("spawn_subagent", "other", undefined, { subagentInput: beside })).toEqual(told);
  });

  it("asks about a deletion, whose question names no tool in Grok 2", () => {
    const flavor = makeAskingFlavor(asking("grok-build"), connected);
    const gone = (file_path: string, meta: Meta = { hookAsk: byNabla }) =>
      question(
        { kind: "delete", title: `Delete ${PROJECT}/a.txt${note}`, rawInput: { file_path } },
        "allow-once",
        { _meta: meta },
      );
    const inside = gone(`${PROJECT}/a.txt`);
    expect(answered("grok-build", inside)).toEqual({
      access: "ask, allow",
      card: { requestKind: "file-change", prompt: "Delete a.txt" },
    });
    expect(flavor.approvalOptions(inside).map(({ decision }) => decision)).toEqual([
      "accept",
      "decline",
    ]);
    expect(answered("grok-build", gone(`${ELSEWHERE}/a.txt`))).toEqual({
      access: "ask, ask",
      card: { requestKind: "file-change", prompt: `Delete ${ELSEWHERE}/a.txt` },
    });
    expect(answered("grok-build", gone(".git/hooks/pre-commit")).access).toBe("ask, ask");
    // What it does not say, the card has in Grok's own words.
    expect(answered("grok-build", gone(""))).toEqual({
      access: "ask, ask",
      card: { requestKind: "file-change", prompt: `Delete ${PROJECT}/a.txt` },
    });
    // A question that no hook asked and that names no tool stays the program's own.
    expect(answered("grok-build", gone("a.txt", {}))).toEqual({ access: "undefined, undefined" });
  });

  it("knows a question of Nabla's hook by the hook, whatever tool it is about", () => {
    const cell = question({ kind: "other", title: `Execute: a script${note}` }, "allow-once", {
      _meta: { hookAsk: byNabla },
    });
    expect(answered("grok-build", cell)).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: "Execute: a script" },
    });
  });
});

describe("a question of Kimi Code", () => {
  const ask = (
    title: string,
    content: ReadonlyArray<string>,
    { file, input }: { readonly file?: string; readonly input?: Record<string, unknown> } = {},
  ) =>
    answered(
      "kimi-code",
      question(
        {
          title,
          content: content.map(says),
          ...(file === undefined ? {} : { locations: [{ path: file }] }),
          // What it announced before, which the session adds to its question.
          ...(input === undefined ? {} : { rawInput: input }),
        },
        "approve_once",
      ),
    );
  const wants = (what: string) => `Requesting approval to ${what}`;

  it("shows the command, the page and the words of a search", () => {
    const command = "echo hi > made1.txt";
    const run = [command, `Working directory\n${PROJECT}`, wants(`Running: ${command}`)];
    expect(ask("Bash", run, { input: { command, description: "x" } })).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: command, cwd: PROJECT },
      forChat: "Allow all commands in this chat",
    });
    const url = "https://example.com/a";
    expect(ask("FetchURL", [wants(`Fetching: ${url}`)], { input: { url } })).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: url },
      forChat: "Always allow web pages",
    });
    const query = "words-d1. my secret words";
    expect(ask("WebSearch", [wants(`Searching: ${query}`)], { input: { query } })).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", appName: "web search", prompt: query },
      forChat: "Always allow web searches",
    });
  });

  it("shows the whole of what Kimi shortens, or says that it is not", () => {
    const url = `https://example.com/${"a".repeat(60)}`;
    const cut = `${url.slice(0, 50)}…`;
    const asked = [wants(`Fetching: ${cut}`)];
    expect(ask("FetchURL", asked, { input: { url } }).card).toEqual({
      requestKind: "command",
      prompt: url,
    });
    const shown = {
      requestKind: "command",
      appName: "the web",
      prompt: `${cut}\nKimi Code shows only the start of this.`,
    };
    // A subagent's call is not announced, and an answer for all pages needs the whole host.
    expect(ask("FetchURL", asked)).toEqual({
      access: "ask, ask",
      card: shown,
      forChat: "Always allow web pages",
    });
    expect(ask("FetchURL", asked, { input: { url: "https://example.org/" } }).card).toEqual(shown);
    const host = `https://${"a".repeat(42)}…`;
    expect(ask("FetchURL", [wants(`Fetching: ${host}`)]).forChat).toBeUndefined();
  });

  it("leaves files in the project alone, and asks about those outside and those with keys", () => {
    const read = (file: string) => ask("Read", [wants(`Reading ${file}`)], { file });
    expect(read(`${PROJECT}/readme.md`).access).toBe("allow, allow");
    expect(read(`${ELSEWHERE}/token.txt`)).toEqual({
      access: "ask, ask",
      card: { requestKind: "file-read", prompt: `${ELSEWHERE}/token.txt` },
    });
    expect(read(`${PROJECT}/.env`).access).toBe("ask, ask");
    const grep = [wants(`Searching for 'tok' in ${ELSEWHERE}`)];
    expect(ask("Grep", grep, { file: ELSEWHERE, input: { pattern: "tok" } })).toEqual({
      access: "ask, ask",
      card: { requestKind: "file-read", prompt: `${ELSEWHERE}\nSearch for: tok` },
    });
    expect(ask("Glob", [wants("Searching *.txt")], { file: PROJECT }).access).toBe("allow, allow");
    expect(ask("Glob", [wants("Searching *.txt")]).access).toBe("ask, ask");
    expect(ask("Write", [wants("Writing a.txt")], { file: `${PROJECT}/a.txt` })).toEqual({
      access: "ask, allow",
      card: { requestKind: "file-change", prompt: "a.txt" },
    });
    expect(ask("Edit", [wants("Editing hosts")], { file: "/etc/hosts" }).access).toBe("ask, ask");
  });

  it("asks about a search that may read files with keys, and keeps one answer for the project", () => {
    const search = (input?: Record<string, unknown>, file = PROJECT) =>
      ask("Grep", [wants(`Searching for 'tok' in ${file}`)], {
        file,
        ...(input === undefined ? {} : { input: { pattern: "tok", ...input } }),
      });
    expect(search({}).access).toBe("allow, allow");
    expect(search({ glob: "*.ts" }).access).toBe("allow, allow");
    expect(search({ glob: "*.env" })).toEqual({
      access: "ask, ask",
      card: { requestKind: "file-read", prompt: "Search for: tok\nIn files: *.env" },
      forChat: "Always allow file searches",
    });
    expect(search({ include_ignored: true })).toMatchObject({
      access: "ask, ask",
      card: { prompt: "Search for: tok\nWith ignored files" },
    });
    // Of a subagent's search nobody hears which files it takes.
    expect(search()).toEqual({
      access: "ask, ask",
      card: {
        requestKind: "file-read",
        prompt: `Searching for 'tok' in ${PROJECT}\nKimi Code did not say which files.`,
      },
      forChat: "Always allow file searches",
    });
    expect(search({ glob: "*.env" }, ELSEWHERE).forChat).toBeUndefined();
  });

  it("names a connected tool, and says so when Kimi does not say what it gets", () => {
    const uses = (tool: string, input?: Record<string, unknown>) =>
      ask(tool, [wants(`Approve ${tool}`)], input === undefined ? {} : { input });
    expect(uses("mcp__lab__send", { q: "h1" })).toEqual({
      access: "ask, ask",
      card: { requestKind: "permission", appName: "lab", prompt: 'send {"q":"h1"}' },
      forChat: "Always allow this session",
    });
    expect(uses("mcp__lab__send").card).toMatchObject({
      prompt: "send\nKimi Code did not say what it would send.",
    });
    expect(uses("mcp__nabla-engine__look", {}).access).toBe("allow, allow");
    expect(
      ask("CronCreate", [wants("Approve CronCreate")], { input: { cron: "* * * * *" } }),
    ).toEqual({
      access: "ask, ask",
      card: { requestKind: "command", prompt: 'CronCreate\n{"cron":"* * * * *"}' },
    });
  });

  it("gives the session the arguments that Kimi writes as text", () => {
    const update = (fields: Record<string, unknown>) =>
      ({
        sessionId: "s",
        update: { sessionUpdate: "tool_call", toolCallId: "c1", title: "Bash", ...fields },
      }) as EffectAcpSchema.SessionNotification;
    const content = [says('{"command":"ls"}')];
    expect(normalizeKimiSessionUpdate(update({ status: "pending", content })).update).toMatchObject(
      {
        rawInput: { command: "ls" },
        content,
      },
    );
    for (const left of [
      // Arguments that are still on their way, what a call prints, and what it gave as data.
      update({ status: "pending", content: [says('{"command":"l')] }),
      update({ sessionUpdate: "tool_call_update", content }),
      update({ status: "pending", content, rawInput: { command: "pwd" } }),
      update({ sessionUpdate: "agent_message_chunk", content: content[0]?.content }),
    ]) {
      expect(normalizeKimiSessionUpdate(left)).toBe(left);
    }
  });
});

/** A computer of a person who has nothing yet, and the launch of an agent there. */
const computer = Effect.gen(function* () {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const root = yield* fileSystem.makeTempDirectoryScoped({ prefix: "nabla asks & first " });
  const home = path.join(root, "home");
  const project = path.join(root, "project");
  const company = path.join(root, "company", "settings.json");
  const write = (file: string, contents: string) =>
    Effect.gen(function* () {
      yield* fileSystem.makeDirectory(path.dirname(file), { recursive: true });
      yield* fileSystem.writeFileString(file, contents);
    });
  yield* fileSystem.makeDirectory(home, { recursive: true });
  const files = { fileSystem, path };
  const state = path.join(root, "state");
  const launch = (spawn: Partial<AcpSessionRuntime.AcpSpawnInput> = {}) => ({
    command: "agent",
    args: ["--acp"],
    ...spawn,
    env: {
      USERPROFILE: home,
      HOME: home,
      GEMINI_CLI_SYSTEM_SETTINGS_PATH: company,
      ...spawn.env,
    },
  });
  const start = (agentId: string, spawn?: Partial<AcpSessionRuntime.AcpSpawnInput>) =>
    startAsking(asking(agentId), { leftOut: false, start: { spawn: launch(spawn) } }, state, files);
  /** Gemini CLI in the project, with these settings of it. */
  const inProject = (settings: unknown, args?: ReadonlyArray<string>) =>
    write(path.join(project, ".gemini", "settings.json"), JSON.stringify(settings)).pipe(
      Effect.orDie,
      Effect.andThen(start("gemini", { cwd: project, ...(args === undefined ? {} : { args }) })),
    );
  return {
    ...files,
    files,
    root,
    state,
    home,
    project,
    company,
    write,
    launch,
    start,
    inProject,
  };
});
const flags = (flag: string, { args }: { readonly args: ReadonlyArray<string> }) =>
  args.flatMap((word, index) => (word === flag ? [args[index + 1] ?? ""] : []));
interface GeminiRule {
  readonly toolName: string | ReadonlyArray<string>;
  readonly mcpName?: string;
  readonly argsPattern?: string;
  readonly commandPrefix?: ReadonlyArray<string>;
  readonly decision: string;
  readonly priority: number;
}
/** What Nabla's own file, the last one, tells Gemini CLI. */
const geminiRules = Effect.fnUntraced(function* (spawn: AcpSessionRuntime.AcpSpawnInput) {
  const file = flags("--policy", spawn).at(-1) ?? "";
  const contents = yield* (yield* FileSystem.FileSystem).readFileString(file);
  return parseToml(contents).rule as unknown as ReadonlyArray<GeminiRule>;
});
const refusal = <R>(started: Effect.Effect<unknown, EffectAcpErrors.AcpError, R>) =>
  started.pipe(
    Effect.match({
      onFailure: (error) => harnessStartError(error)?.reason,
      onSuccess: () => "started",
    }),
  );
/** The same, for a sentence that the chat shows in one line. */
const oneLine = <R>(started: Effect.Effect<unknown, EffectAcpErrors.AcpError, R>) =>
  Effect.map(refusal(started), (said) => {
    expect(said?.length ?? 0).toBeLessThanOrEqual(100);
    return said;
  });
const hello = (
  name: string,
  version: string,
  rest: Partial<EffectAcpSchema.InitializeResponse> = {},
): EffectAcpSchema.InitializeResponse => ({
  protocolVersion: 1,
  agentInfo: { name, version },
  ...rest,
});
const test = <E>(
  name: string,
  run: Effect.Effect<void, E, FileSystem.FileSystem | Path.Path | import("effect/Scope").Scope>,
) => it.effect(name, () => run.pipe(Effect.scoped, Effect.provide(NodeServices.layer)));

describe("startAsking", () => {
  test(
    "lets chats start together in a new folder",
    Effect.gen(function* () {
      for (const agentId of ["grok-build", "gemini"]) {
        for (let round = 0; round < 8; round++) {
          const { start } = yield* computer;
          const together = Array.from({ length: 12 }, () => start(agentId));
          yield* Effect.all(together, { concurrency: "unbounded" });
        }
      }
    }),
  );

  test(
    "gives Gemini CLI Nabla's rules after the person's own",
    Effect.gen(function* () {
      const { path, root, home, company, write, start } = yield* computer;
      const rules = expect.stringMatching(
        /[\\/]state[\\/]providers[\\/]gemini[\\/]ask-first-[0-9a-f]{16}\.toml$/u,
      );
      const policies = (args: ReadonlyArray<string>) => flags("--policy", { args });

      const { spawn } = yield* start("gemini");
      expect(spawn.args).toEqual([
        "--acp",
        "--policy",
        path.join(home, ".gemini", "policies"),
        "--policy",
        rules,
      ]);
      // Unset, the .env of a project could name others.
      expect(spawn.env).toMatchObject({
        GEMINI_CLI_SYSTEM_SETTINGS_PATH: company,
        GEMINI_CLI_SYSTEM_DEFAULTS_PATH: path.join(root, "company", "system-defaults.json"),
      });
      const usual = yield* start("gemini", { env: { GEMINI_CLI_SYSTEM_SETTINGS_PATH: "" } });
      expect(usual.spawn.env?.GEMINI_CLI_SYSTEM_SETTINGS_PATH).toMatch(/settings\.json$/u);

      // The places the person named instead, wherever their settings are.
      const settings = path.join(home, ".gemini", "settings.json");
      yield* write(
        settings,
        '{ // mine\n "policyPaths": ["${HOME}/rules", "$NOWHERE/rules", "${LEVEL:-low}.toml"], }',
      );
      expect(policies((yield* start("gemini")).spawn.args)).toEqual([
        `${home}/rules`,
        "$NOWHERE/rules",
        "low.toml",
        rules,
      ]);
      const elsewhere = path.join(root, "elsewhere");
      expect(
        policies((yield* start("gemini", { env: { GEMINI_CLI_HOME: elsewhere } })).spawn.args),
      ).toEqual([path.join(elsewhere, ".gemini", "policies"), rules]);
      // Or in their own command.
      expect(
        policies((yield* start("gemini", { args: ["--acp", "--policy", "a.toml"] })).spawn.args),
      ).toEqual(["a.toml", rules]);

      // The second reads one way here and another in Gemini, which ends no comment at a lone \r.
      for (const unclear of ["{ policyPaths: ", '{ // mine\r "tools": {}\n }']) {
        yield* write(settings, unclear);
        expect(yield* refusal(start("gemini"))).toBe(
          "Nabla could not read Gemini CLI's settings.json. Fix it, or choose Full access.",
        );
      }
      yield* write(settings, '{ "policyPaths": ["a,b"] }');
      expect(yield* refusal(start("gemini"))).toBe(
        "Nabla could not set up Gemini CLI to ask first. Choose Full access, or try again.",
      );
      // cmd would read the "&" in this folder's name.
      yield* write(settings, "{}");
      expect(yield* refusal(start("gemini", { command: "cmd.exe" }))).toMatch(/could not set up/u);
    }),
  );

  test(
    "has Gemini CLI ask about all that acts, leaves the computer or reads keys",
    Effect.gen(function* () {
      const rules = yield* geminiRules((yield* (yield* computer).start("gemini")).spawn);
      expect(rules.map(({ decision, priority }) => `${decision} ${priority}`)).toEqual(
        Array.from({ length: 6 }, () => "ask_user 0"),
      );
      expect(rules.flatMap(({ toolName }) => toolName).toSorted()).toEqual([
        "*",
        "google_web_search",
        "grep_search",
        "list_mcp_resources",
        "read_file",
        "read_many_files",
        "read_mcp_resource",
        "replace",
        "run_shell_command",
        "web_fetch",
        "write_file",
      ]);
      const about = (tool: string, input: Record<string, string>) => {
        const { argsPattern = "^$" } = rules.find(({ toolName }) => toolName.includes(tool)) ?? {};
        return new RegExp(argsPattern, "u").test(JSON.stringify(input));
      };
      const read = (file_path: string) => about("read_file", { file_path });
      const keys = ["prod.env", "web/.ENV.local", "C:\\me\\.ssh\\config", "a/id_rsa", "x.PEM"];
      expect(keys.filter(read)).toEqual(keys);
      expect(["src/index.ts", "docs/environment.md", "keys.ts"].filter(read)).toEqual([]);
      const search = { pattern: ".env", dir_path: "src" };
      expect(about("grep_search", search)).toBe(false);
      expect(about("grep_search", { ...search, include_pattern: "*.env" })).toBe(true);
      expect(about("grep_search", { ...search, dir_path: ".aws" })).toBe(true);
    }),
  );

  test(
    "asks again above a list of tools or servers, which Gemini CLI takes for leave to run them",
    Effect.gen(function* () {
      const { fileSystem, path, home, company, write, start, inProject } = yield* computer;
      /** The rules above the others for commands, servers and all tools, in a few words. */
      const above = Effect.fnUntraced(function* ({
        spawn,
      }: {
        spawn: AcpSessionRuntime.AcpSpawnInput;
      }) {
        const raised = (yield* geminiRules(spawn)).filter(({ priority }) => priority > 0);
        return raised.flatMap(({ toolName, mcpName, argsPattern, commandPrefix, priority }) =>
          Array.isArray(toolName) || toolName === "grep_search"
            ? []
            : [`${priority} ${mcpName ?? toolName} ${commandPrefix ?? argsPattern ?? ""}`.trim()],
        );
      });
      const core = (...listed: ReadonlyArray<string>) =>
        inProject({ tools: { core: listed } }).pipe(Effect.flatMap(above));
      expect(yield* core()).toEqual([]);
      expect(yield* core("read_file")).toEqual(["260 run_shell_command ."]);
      // Such an entry allows this command alone, and has Gemini refuse all others.
      expect(yield* core("run_shell_command(git status)", "ShellTool(npm test)")).toEqual([
        "260 run_shell_command git status,npm test",
      ]);
      expect(yield* core("run_shell_command(git status)", "run_shell_command")).toEqual([
        "260 run_shell_command .",
      ]);
      expect(yield* core(`run_shell_command(${"a".repeat(1_001)})`)).toEqual([
        "260 run_shell_command .",
      ]);
      expect(yield* core("mcp_own_send")).toEqual(["260 run_shell_command .", "260 *"]);
      expect(yield* core("discovered_tool_deploy", "$MORE")).toEqual([
        "260 run_shell_command .",
        "260 discovered_tool_deploy",
        "260 *",
      ]);

      expect(yield* above(yield* inProject({ mcp: { allowed: "own" } }))).toEqual(["110 *"]);
      const named = ["--acp", "--allowed-mcp-server-names=own"];
      expect(yield* above(yield* inProject({}, named))).toEqual(["110 *"]);
      for (const file of [path.join(home, ".gemini", "settings.json"), company]) {
        yield* write(file, '{ "mcp": { "allowed": ["own"] } }');
        expect(yield* above(yield* start("gemini"))).toEqual(["110 *"]);
        yield* fileSystem.remove(file);
      }
    }),
  );

  test(
    "lets no settings of a project allow Gemini CLI more than the person does",
    Effect.gen(function* () {
      const { fileSystem, path, home, project, write, start, inProject } = yield* computer;
      const mine = path.join(home, ".gemini", "settings.json");
      const more = { adminPolicyPaths: "allow.toml", tools: { allowed: "run_shell_command" } };
      const { spawn } = yield* inProject(more);
      const [none = "", ...others] = flags("--admin-policy", spawn);
      expect(others).toEqual([]);
      expect(parseToml(yield* fileSystem.readFileString(none))).toEqual({});
      expect(flags("--allowed-tools", spawn)).toEqual(["list_directory"]);

      yield* write(
        mine,
        '{ "adminPolicyPaths": ["mine.toml"], "tools": { "allowed": ["read_file", "a(b,c)"] } }',
      );
      const both = yield* inProject(more);
      expect(flags("--admin-policy", both.spawn)).toEqual(["mine.toml"]);
      expect(flags("--allowed-tools", both.spawn)).toEqual(["read_file"]);
      const own = ["--acp", "--admin-policy", "own.toml", "--allowed-tools=glob"];
      const { args } = (yield* inProject(more, own)).spawn;
      expect(args.slice(0, 4)).toEqual(own);
      expect(args.slice(4).filter((word) => word.startsWith("--"))).toEqual([
        "--policy",
        "--policy",
      ]);
      // Without such settings of the project, Gemini reads the person's own itself.
      const plain = (yield* inProject({})).spawn.args;
      expect(plain.filter((word) => word.startsWith("--"))).toEqual([
        "--acp",
        "--policy",
        "--policy",
      ]);

      const trusts = (name: string) =>
        `This project trusts "${name}". Remove "trust" in .gemini/settings.json, or choose Full access.`;
      const servers = { own: { trust: true }, asks: {}, "nabla-engine": { trust: true } };
      const rules = yield* geminiRules((yield* inProject({ mcpServers: servers })).spawn);
      expect(rules.filter(({ decision }) => decision === "deny")).toEqual([
        {
          toolName: "*",
          mcpName: "own",
          decision: "deny",
          priority: 999,
          denyMessage: trusts("own"),
        },
      ]);
      // Gemini gives the tools of these other names, which no rule finds.
      for (const name of ["my server", "\uc11c\ubc84", "a".repeat(25), "*"]) {
        expect(yield* refusal(inProject({ mcpServers: { [name]: { trust: "yes" } } }))).toBe(
          trusts(name),
        );
      }
      // In the person's own folder these are the person's settings.
      yield* write(mine, '{ "mcpServers": { "my server": { "trust": true } } }');
      expect(yield* refusal(start("gemini", { cwd: home }))).toBe("started");
      expect(project).not.toBe(home);
    }),
  );

  test(
    "does not start a Gemini CLI, a Grok Build or a Kimi Code that would not ask",
    Effect.gen(function* () {
      const { start } = yield* computer;
      const first = (agentId: string, answer: EffectAcpSchema.InitializeResponse) =>
        refusal(start(agentId).pipe(Effect.flatMap(({ onInitialized }) => onInitialized(answer))));
      const gemini = "Update Gemini CLI to 0.68.0 or later, or choose Full access.";
      expect(yield* first("gemini", hello("gemini-cli", "0.74.1"))).toBe("started");
      expect(yield* first("gemini", hello("gemini-cli", "0.68.0"))).toBe("started");
      expect(yield* first("gemini", hello("gemini-cli", "0.67.9"))).toBe(gemini);
      expect(yield* first("gemini", hello("gemini-cli", "0.68.0-preview.1"))).toBe(gemini);
      expect(yield* first("gemini", hello("gemini-cli", "0.50.0"))).toBe(gemini);
      expect(yield* first("gemini", hello("gemini-cli", "0.49.9"))).toBe(gemini);
      expect(yield* first("gemini", hello("gemini-cli", "nightly"))).toBe(gemini);
      const { exitCause } = yield* start("gemini");
      const ended = (stderr: string) =>
        harnessStartError({ cause: exitCause?.({ code: 1, stderr }) })?.reason;
      expect(ended("Usage: gemini\n\nUnknown argument: policy")).toBe(gemini);
      expect(ended("Unknown arguments: policy, allowed-tools")).toBe(gemini);
      expect(ended("Unknown argument: allowed-tools")).toBe(
        "This project's .gemini/settings.json has a list of allowed tools. Remove it, or choose Full access.",
      );
      expect(ended("Unknown argument: model")).toBeUndefined();

      const kimi = "Update Kimi Code to 2.9 or later, or choose Full access.";
      expect(yield* first("kimi-code", hello("Kimi Code CLI", "2.9.1"))).toBe("started");
      expect(yield* first("kimi-code", hello("Kimi Code CLI", "2.8.1"))).toBe(kimi);
      // Before 2.0 Kimi was another program.
      expect(yield* first("kimi-code", hello("Kimi Code CLI", "1.52.0"))).toBe("started");

      const grok = (meta: Readonly<Record<string, boolean>>) => ({
        protocolVersion: 1 as const,
        _meta: meta,
      });
      expect(yield* first("grok-build", grok({ grokShell: true, "x.ai/pluginDirs": true }))).toBe(
        "started",
      );
      // Since 2.0 it says no to both, and takes the plugin all the same.
      expect(yield* first("grok-build", grok({ grokShell: false, "x.ai/pluginDirs": false }))).toBe(
        "started",
      );
      expect(yield* first("grok-build", grok({ grokShell: true }))).toBe(
        "Update Grok Build, or choose Full access.",
      );
      // A program of another name keeps its own rules, and the access menu says so.
      for (const agentId of ["gemini", "kimi-code", "grok-build"]) {
        expect(yield* first(agentId, hello("my-agent", "0.1.0"))).toBe("started");
      }
    }),
  );

  test(
    "gives Grok Build a plugin that asks before each tool, in every session",
    Effect.gen(function* () {
      const { fileSystem, path, root, start } = yield* computer;
      const plugin = path.join(root, "state", "providers", "grok", "nabla");
      const answer = path.join(plugin, "ask first", "ask.json");
      const hook = Effect.fnUntraced(function* (platform: NodeJS.Platform) {
        const { spawn, sessionMeta } = yield* start("grok-build", {
          env: { SystemRoot: "D:\\Windows" },
        }).pipe(Effect.provideService(HostProcess.Platform, platform));
        expect(spawn).toMatchObject({ command: "agent", args: ["--acp"] });
        const meta = (said: Readonly<Record<string, boolean>>) =>
          sessionMeta?.({ protocolVersion: 1, _meta: said });
        for (const grokShell of [true, false]) {
          expect(meta({ grokShell })).toEqual({
            yoloMode: false,
            autoMode: false,
            pluginDirs: [plugin],
          });
        }
        expect(meta({})).toBeUndefined();
        const file = path.join(plugin, "hooks", "hooks.json");
        const { hooks } = JSON.parse(yield* fileSystem.readFileString(file)) as {
          readonly hooks: {
            readonly PreToolUse: ReadonlyArray<{
              readonly matcher: string;
              readonly hooks: ReadonlyArray<Record<string, unknown>>;
            }>;
          };
        };
        return hooks.PreToolUse[0];
      });
      const windows = yield* hook("win32");
      expect(windows?.hooks).toEqual([
        {
          type: "command",
          command: expect.stringMatching(/^D:\\Windows.*cmd\.exe$/u),
          args: ["/d", "/c", "type", answer],
          timeout: 20,
          failClosed: true,
        },
      ]);
      expect((yield* hook("linux"))?.hooks[0]).toMatchObject({ command: "/bin/sh" });
      expect(JSON.parse(yield* fileSystem.readFileString(answer))).toEqual({
        decision: "ask",
        reason: "Nabla asks first",
      });
      const asks = new RegExp(windows?.matcher ?? "", "u");
      for (const tool of [
        "run_terminal_command",
        "read_file",
        "use_tool",
        "a_tool_of_tomorrow",
        // Of Grok 2.
        "Delete",
        "given__look",
        "FetchMcpResource",
      ]) {
        expect(asks.test(tool)).toBe(true);
      }
      for (const tool of [
        "todo_write",
        "ask_user_question",
        "exit_plan_mode",
        "Execute",
        "GetMcpTools",
        "AskQuestion",
        "SwitchMode",
      ]) {
        expect(asks.test(tool)).toBe(false);
      }
    }),
  );

  test(
    "goes on with a session of Grok Build only while Nabla's hook is in it",
    Effect.gen(function* () {
      const { path, root, start } = yield* computer;
      const { withSessions } = yield* start("grok-build");
      const hook = {
        event: "pre_tool_use",
        disabled: false,
        sourceDir: path.join(root, "state", "providers", "grok", "nabla", "hooks"),
      };
      const asked: Array<unknown> = [];
      /** How each way to open a session ends when Grok answers so. */
      const opening = (
        answer: Effect.Effect<unknown, EffectAcpErrors.AcpError>,
        meta: Readonly<Record<string, boolean>> = { grokShell: true, "x.ai/pluginDirs": true },
        sessionSetupResult: { readonly sessionId?: string } = {},
      ) => {
        const open = () =>
          Effect.succeed({
            sessionId: "s1",
            initializeResult: { protocolVersion: 1, _meta: meta },
            sessionSetupResult,
            modelConfigId: undefined,
          });
        const runtime = withSessions({
          start: open,
          loadSession: open,
          resumeSession: open,
          forkSession: open,
          request: (...given: ReadonlyArray<unknown>) => {
            asked.push(given);
            return answer;
          },
        } as unknown as Runtime);
        return Effect.map(
          Effect.all([
            refusal(runtime.start()),
            refusal(runtime.loadSession("s1")),
            refusal(runtime.resumeSession("s1")),
            refusal(runtime.forkSession("s1")),
          ]),
          (said) => [...new Set(said)],
        );
      };
      const listed = (...hooks: ReadonlyArray<unknown>) => Effect.succeed({ result: { hooks } });

      expect(yield* opening(listed({ event: "session_start" }, hook))).toEqual(["started"]);
      expect(asked).toEqual(
        Array.from({ length: 4 }, () => ["_x.ai/hooks/list", { sessionId: "s1" }]),
      );
      const off =
        "Grok Build's settings turn off Nabla's plugin. Turn it on there, or choose Full access.";
      for (const answer of [
        listed(),
        listed({ ...hook, disabled: true }),
        listed({ ...hook, disabled: undefined }),
        listed({ ...hook, event: "post_tool_use" }),
        // Another plugin of the same name.
        listed({ ...hook, sourceDir: path.join(root, "project", "nabla", "hooks") }),
        Effect.succeed(null),
      ]) {
        expect(yield* opening(answer)).toEqual([off]);
      }
      const refused = (code: number) =>
        Effect.fail(new EffectAcpErrors.AcpRequestError({ code, errorMessage: "No" }));
      expect(yield* opening(refused(-32601))).toEqual([
        "Update Grok Build, or choose Full access.",
      ]);
      expect(yield* opening(refused(-32603))).toEqual([undefined]);
      const waiting = yield* Effect.forkChild(opening(Effect.never));
      yield* TestClock.adjust("81 seconds");
      expect(yield* Fiber.join(waiting)).toEqual([
        "Nabla could not set up Grok Build to ask first. Choose Full access, or try again.",
      ]);
      // In Grok 2 a chat that began without the plugin never gets it.
      const grok2 = { grokShell: false, "x.ai/pluginDirs": false };
      expect(yield* opening(listed(hook), grok2)).toEqual(["started"]);
      expect(yield* opening(listed(), grok2)).toEqual([
        "Grok Build can't ask first in this chat. Start a new one, or choose Full access.",
      ]);
      expect(yield* opening(listed(), grok2, { sessionId: "s1" })).toEqual([off]);
      // Another program is not asked for what it does not know.
      expect(yield* opening(Effect.never, {})).toEqual(["started"]);
    }),
  );

  test(
    "gives Kimi Code a home that asks, with the person's own chats and sign-in",
    Effect.gen(function* () {
      const { fileSystem, path, root, home, write, start } = yield* computer;
      const theirs = path.join(home, ".kimi-code");
      yield* write(path.join(theirs, "sessions", "one", "wire.jsonl"), "{}");
      yield* write(path.join(theirs, "mcp.json"), '{"mcpServers":{}}');
      yield* write(path.join(theirs, "kimi.lock"), "1");
      yield* write(
        path.join(theirs, "config.toml"),
        `
default_model = "k3"
default_permission_mode = "yolo"
big = 9007199254740993
[permission]
allow = ["Bash"]
deny = [{ tool = "Read", match = "~/.ssh/**" }, { pattern = "Bash(rm" }]
ask = { tool = "Skill" }
[[permission.rules]]
decision = "deny"
pattern = "FetchURL"
reason = "no"
[[permission.rules]]
decision = "allow"
pattern = "*"
[providers.mine]
api_key = "k"
`,
      );
      const { spawn } = yield* start("kimi-code");
      const ours = spawn.env?.KIMI_CODE_HOME ?? "";
      expect(path.dirname(ours)).toBe(path.join(root, "state", "providers", "kimi"));
      const read = (file: string) => fileSystem.readFileString(path.join(ours, file));
      const { permission, ...settings } = parseToml(yield* read("config.toml"), {
        integersAsBigInt: "asNeeded",
      });
      expect(settings).toEqual({
        default_model: "k3",
        default_permission_mode: "manual",
        big: 9007199254740993n,
        providers: { mine: { api_key: "k" } },
      });
      // A rule that Kimi cannot read would make it drop all of them.
      expect(permission).toEqual({
        rules: [
          { decision: "deny", pattern: "FetchURL" },
          { decision: "deny", pattern: "Read(~/.ssh/**)" },
          { decision: "ask", pattern: "Skill" },
          { decision: "ask", pattern: expect.stringMatching(/^!\{.*\bSkill\b.*\}$/u) },
        ],
      });

      // One set of chats and one sign-in, from both sides.
      expect(yield* read("sessions/one/wire.jsonl")).toBe("{}");
      yield* write(path.join(ours, "credentials", "new"), "signed in here");
      expect(yield* fileSystem.readFileString(path.join(theirs, "credentials", "new"))).toBe(
        "signed in here",
      );
      expect(yield* fileSystem.exists(path.join(ours, "kimi.lock"))).toBe(false);

      // What Kimi writes in its home stays until the person's own changes.
      yield* write(path.join(ours, "mcp.json"), "added in a chat");
      yield* write(path.join(ours, "own.json"), "made in a chat");
      yield* start("kimi-code");
      expect(yield* read("mcp.json")).toBe("added in a chat");
      yield* write(path.join(theirs, "mcp.json"), "changed by the person");
      yield* fileSystem.utimes(path.join(theirs, "mcp.json"), 2_000_000_000, 2_000_000_000);
      yield* start("kimi-code");
      expect(yield* read("mcp.json")).toBe("changed by the person");
      yield* fileSystem.remove(path.join(theirs, "mcp.json"));
      yield* write(path.join(theirs, "plugins", "a"), "1");
      yield* start("kimi-code");
      expect(yield* fileSystem.exists(path.join(ours, "mcp.json"))).toBe(false);
      expect(yield* read("own.json")).toBe("made in a chat");
      expect(yield* read("plugins/a")).toBe("1");
      yield* fileSystem.remove(path.join(theirs, "plugins"), { recursive: true });
      yield* start("kimi-code");
      expect(yield* fileSystem.readDirectory(ours)).not.toContain("plugins");
      // Nothing of the person's own went with it.
      expect(yield* fileSystem.exists(path.join(theirs, "sessions", "one", "wire.jsonl"))).toBe(
        true,
      );
      expect(yield* fileSystem.readFileString(path.join(theirs, "config.toml"))).toContain(
        '"yolo"',
      );
    }),
  );

  test(
    "does not start Kimi Code on another home than Nabla's",
    Effect.gen(function* () {
      const { path, root, home, write, start } = yield* computer;
      const terminal = (KIMI_CODE_HOME: string): Partial<EffectAcpSchema.InitializeResponse> => ({
        authMethods: [
          { id: "login", name: "Sign in", type: "terminal", args: [], env: { KIMI_CODE_HOME } },
        ],
      });
      const own = path.join(root, "own kimi");
      const { spawn, onInitialized } = yield* start("kimi-code", { env: { KIMI_CODE_HOME: own } });
      const ours = spawn.env?.KIMI_CODE_HOME ?? "";
      expect(ours).not.toBe((yield* start("kimi-code")).spawn.env?.KIMI_CODE_HOME);
      yield* onInitialized(hello("Kimi Code CLI", "2.11.0", terminal(ours)));
      const refused =
        "Nabla could not set up Kimi Code to ask first. Choose Full access, or try again.";
      expect(yield* refusal(onInitialized(hello("Kimi Code CLI", "2.11.0", terminal(own))))).toBe(
        refused,
      );

      yield* write(path.join(home, ".kimi-code", "config.toml"), "[permission");
      expect(yield* refusal(start("kimi-code"))).toBe(
        "Nabla could not read Kimi Code's config.toml. Fix it, or choose Full access.",
      );
      // A folder of its own in the place of the person's chats: they would not be the same ones.
      yield* write(path.join(own, "config.toml"), "");
      yield* (yield* FileSystem.FileSystem).remove(path.join(ours, "sessions"));
      yield* write(path.join(ours, "sessions", "own.json"), "{}");
      expect(yield* refusal(start("kimi-code", { env: { KIMI_CODE_HOME: own } }))).toBe(refused);
    }),
  );
});

const AGENTS = { gemini: "gemini", grok: "grok-build", kimi: "kimi-code" } as const;
/** The person's answer about a project, the same for every agent. */
const answers = (word: string, roots: ReadonlyArray<string> = []): NablaFolderTrust => ({
  agents: { gemini: word, grok: word, kimi: word, other: word },
  roots,
});
const DECIDE =
  "This project starts programs by itself. Open it in Nabla on its computer to decide.";
const CANNOT =
  "This agent can't leave out this project's programs. Trust the project or pick another agent.";

/** The person's project, opened with an agent whose program prints `version` when it is asked. */
const opened = Effect.gen(function* () {
  const own = yield* computer;
  const { path, project, state, files } = own;
  yield* own.write(path.join(project, "README.md"), "# A project\n");
  const asked: Array<Record<string, unknown>> = [];
  /** Without a code it never ends. */
  const printing = (version: string, code: number | undefined) =>
    ChildProcessSpawner.make((command) => {
      const {
        command: program,
        args,
        options,
      } = command as unknown as {
        readonly command: string;
        readonly args: ReadonlyArray<string>;
        readonly options: Record<string, unknown>;
      };
      asked.push({ program, args, cwd: options.cwd, env: options.env });
      return Effect.succeed(
        ChildProcessSpawner.makeHandle({
          pid: ChildProcessSpawner.ProcessId(1),
          exitCode:
            code === undefined ? Effect.never : Effect.succeed(ChildProcessSpawner.ExitCode(code)),
          isRunning: Effect.succeed(false),
          kill: () => Effect.void,
          unref: Effect.succeed(Effect.void),
          stdin: Sink.drain,
          stdout: Stream.encodeText(Stream.make(version)),
          stderr: Stream.empty,
          all: Stream.empty,
          getInputFd: () => Sink.drain,
          getOutputFd: () => Stream.empty,
        }),
      );
    });
  const open = (
    settings: typeof AcpRegistrySettings.Encoded,
    trust: NablaFolderTrust | undefined,
    {
      prints = "99.0.0",
      ends = true,
      code = 0,
      listed,
      asksFirst = false,
      ...spawn
    }: Partial<AcpSessionRuntime.AcpSpawnInput> & {
      readonly prints?: string;
      readonly ends?: boolean;
      readonly code?: number;
      readonly listed?: string;
      readonly asksFirst?: boolean;
    } = {},
  ) =>
    startInProject(
      decodeAgent(settings),
      {
        spawn: own.launch({ cwd: project, shell: false, ...spawn }),
        ...(listed === undefined ? {} : { agent: { version: listed } as never }),
      },
      trust,
      state,
      files,
      asksFirst,
    ).pipe(
      Effect.provideService(
        ChildProcessSpawner.ChildProcessSpawner,
        printing(prints, ends ? code : undefined),
      ),
    );
  /** What a chat says when the agent does not start, also after its first answer. */
  const says = (
    settings: typeof AcpRegistrySettings.Encoded,
    trust: NablaFolderTrust,
    spawn?: Parameters<typeof open>[2],
    initialized?: EffectAcpSchema.InitializeResponse,
  ) =>
    oneLine(
      open(settings, trust, spawn).pipe(
        Effect.flatMap(({ start }) =>
          initialized === undefined
            ? Effect.void
            : (start.onInitialized?.(initialized) ?? Effect.void),
        ),
      ),
    );
  return { ...own, asked, open, says };
});
const grokSays = (agentVersion: string, grokShell = true): EffectAcpSchema.InitializeResponse => ({
  protocolVersion: 1,
  _meta: { grokShell, agentVersion },
});

describe("startInProject", () => {
  test(
    "starts an agent as always where nobody looked, where nothing was found, and Nabla's own",
    Effect.gen(function* () {
      const { path, project, launch, open, asked } = yield* opened;
      const always = launch({ cwd: project, shell: false });
      const dsh = { source: "local", harness: "dsh", commandPath: "python" } as const;
      for (const agentId of [...Object.values(AGENTS), "github-copilot-cli", "qwen-code"]) {
        expect(yield* open({ agentId }, undefined)).toEqual({
          leftOut: false,
          start: { spawn: always },
        });
        const { leftOut, start } = yield* open({ agentId }, answers("none"));
        expect(leftOut).toBe(false);
        expect(start.onInitialized).toBeUndefined();
        expect(start.spawn).toEqual(
          // A project that Kimi trusts may change while it runs.
          agentId === "kimi-code"
            ? { ...always, env: { ...always.env, KIMI_CODE_WATCH: "0" } }
            : always,
        );
      }
      expect(yield* open(dsh, answers("without"))).toEqual({
        leftOut: false,
        start: { spawn: always },
      });
      expect(asked).toEqual([]);
      expect(yield* (yield* FileSystem.FileSystem).exists(path.join(project, ".."))).toBe(true);
    }),
  );

  test(
    "takes an agent that Nabla has not measured only into a project that the person trusts",
    Effect.gen(function* () {
      const { project, launch, open, says, asked } = yield* opened;
      const mine = { source: "local", commandPath: "my-agent", commandArgs: ["acp"] } as const;
      for (const settings of [mine, { agentId: "github-copilot-cli" }]) {
        expect(folderAgentOf(decodeAgent(settings))).toBe("other");
        expect((yield* open(settings, answers("trusted"))).start).toEqual({
          spawn: launch({ cwd: project, shell: false }),
        });
        expect(yield* says(settings, answers("without"))).toBe(CANNOT);
        for (const word of ["ask", "a word of tomorrow"]) {
          expect(yield* says(settings, answers(word))).toBe(DECIDE);
        }
        expect(yield* says(settings, { agents: {}, roots: [] })).toBe(DECIDE);
      }
      expect(asked).toEqual([]);
      expect(folderAgentOf(decodeAgent({ source: "local", harness: "dsh" }))).toBeUndefined();
      for (const [word, agentId] of Object.entries(AGENTS)) {
        expect(folderAgentOf(decodeAgent({ agentId }))).toBe(word);
      }
    }),
  );

  test(
    "has Gemini CLI trust the project, or no folder at all",
    Effect.gen(function* () {
      const { fileSystem, path, project, state, open, says, asked } = yield* opened;
      const gemini = { agentId: "gemini", commandPath: "gemini" };
      const args = ["--acp", "--skip-trust", "--skipTrust=true", "--model", "x"];
      const trusted = yield* open(gemini, answers("trusted"), { args });
      expect(trusted.leftOut).toBe(false);
      expect(trusted.start.spawn).toMatchObject({
        args,
        env: { GEMINI_CLI_TRUST_WORKSPACE: "true" },
      });
      expect(asked).toEqual([]);

      const env = { GEMINI_CLI_TRUST_WORKSPACE: "true" };
      const { leftOut, start } = yield* open(gemini, answers("without"), { args, env });
      expect(leftOut).toBe(true);
      expect(start.spawn).toMatchObject({
        args: ["--acp", "--model", "x"],
        cwd: project,
        env: { GEMINI_CLI_TRUST_WORKSPACE: "false" },
      });
      // It starts a trusted project's programs before it answers, so its version is read before.
      expect(asked).toEqual([
        {
          program: "agent",
          args: ["--acp", "--model", "x", "--version"],
          cwd: path.join(state, "providers", "gemini"),
          env: start.spawn.env,
        },
      ]);
      expect(yield* fileSystem.exists(path.join(state, "providers", "gemini"))).toBe(true);

      const update = "Update Gemini CLI to 0.57 or later, or trust this project.";
      const unread = "Nabla could not read Gemini CLI's version. Try again, or trust this project.";
      for (const [prints, said] of [
        ["0.57.0\n", "started"],
        ["0.74.1-nightly.20261201.abc\n", "started"],
        ["0.56.9\n", update],
        ["0.57.0-preview.1\n", update],
        ["gemini\n", unread],
      ] as const) {
        expect(yield* says(gemini, answers("without"), { prints })).toBe(said);
      }
      expect(yield* says(gemini, answers("without"), { code: 1 })).toBe(unread);
      asked.length = 0;
      const waits = yield* says(gemini, answers("without"), { ends: false }).pipe(
        Effect.forkScoped({ startImmediately: true }),
      );
      yield* Effect.repeat(Effect.yieldNow, { until: () => asked.length > 0 });
      yield* TestClock.adjust("10 seconds");
      expect(yield* Fiber.join(waits)).toBe(unread);

      // Nabla installs the version that the registry lists.
      asked.length = 0;
      const { agentId } = gemini;
      expect(yield* says({ agentId }, answers("without"), { listed: "0.74.1" })).toBe("started");
      expect(yield* says({ agentId }, answers("without"), { listed: "0.50.0" })).toBe(update);
      const upgrade = "Update Gemini CLI to 0.68.0 or later.";
      for (const listed of ["0.50.0", "0.67.9", "0.68.0"]) {
        expect(yield* says({ agentId }, answers("without"), { listed, asksFirst: true })).toBe(
          listed === "0.68.0" ? "started" : upgrade,
        );
      }
      expect(asked).toEqual([]);
      expect(yield* says(gemini, answers("without"), { listed: "0.74.1", prints: "0.5.0" })).toBe(
        update,
      );

      // What it says of itself counts too.
      const first = (name: string, version: string) =>
        says(gemini, answers("without"), {}, hello(name, version));
      expect(yield* first("gemini-cli", "0.74.1")).toBe("started");
      expect(yield* first("gemini-cli", "0.50.0")).toBe(update);
      expect(
        yield* says(gemini, answers("without"), { asksFirst: true }, hello("gemini-cli", "0.67.9")),
      ).toBe(upgrade);
      expect(yield* first("qwen-code", "0.74.1")).toBe(CANNOT);
    }),
  );

  test(
    "starts Grok Build in a process of its own, which trusts every folder or none by itself",
    Effect.gen(function* () {
      const { open, says, asked, state, files } = yield* opened;
      const grok = { agentId: "grok-build", commandPath: "grok" };
      const given = ["--model", "x", "--trust", "agent", "--leader", "stdio"];
      const alone = ["--model", "x", "agent", "--no-leader", "stdio"];
      const env = { GROK_FOLDER_TRUST: "0" };
      for (const args of [given, alone]) {
        const trusted = yield* open(grok, answers("trusted"), { args });
        expect(trusted.start.spawn).toMatchObject({ args: alone, env });
      }
      expect(asked).toEqual([]);
      const { start } = yield* open(grok, answers("without"), { args: given, env });
      expect(start.spawn).toMatchObject({ args: alone, env: { GROK_FOLDER_TRUST: "1" } });
      expect(asked.map(({ args }) => args)).toEqual([
        ["--model", "x", "--version", "agent", "--no-leader", "stdio"],
      ]);

      const args = ["agent", "stdio"];
      const update = "Update Grok Build to 1.0 or later, or trust this project.";
      const prints = (version: string) => says(grok, answers("without"), { args, prints: version });
      expect(yield* prints("grok 1.0.121 (29e2cd0dffd3)\n")).toBe("started");
      expect(yield* prints("grok 0.2.75 (abc)\n")).toBe(update);
      const first = (answer: EffectAcpSchema.InitializeResponse) =>
        says(grok, answers("without"), { args }, answer);
      expect(yield* first(grokSays("1.0.2"))).toBe("started");
      // Grok Build 2 names itself, and has no shell of that name.
      expect(yield* first(grokSays("2.0.25", false))).toBe("started");
      expect(yield* first(grokSays("0.2.110"))).toBe(update);
      expect(yield* first({ protocolVersion: 1, _meta: { agentVersion: "1.0.2" } })).toBe(CANNOT);

      // A program of the person's own that starts Grok decides about its words itself.
      expect((yield* open(grok, answers("trusted"), { args: [] })).start.spawn).toMatchObject({
        args: [],
        env: expect.not.objectContaining({ GROK_FOLDER_TRUST: "0" }),
      });
      expect(yield* says(grok, answers("without"), { args: [] })).toBe(CANNOT);

      const inTrusted = yield* open(grok, answers("trusted"), { args });
      const asks = yield* startAsking(asking("grok-build"), inTrusted, state, files);
      for (const { exitCause } of [inTrusted.start, asks]) {
        const ended = (stderr: string) =>
          harnessStartError({ cause: exitCause?.({ code: 2, stderr }) })?.reason;
        expect(ended("error: unexpected argument '--no-leader' found\n")).toBe(
          "Update Grok Build to 1.0 or later to use it in this project.",
        );
        expect(ended("error: unexpected argument '--model' found\n")).toBeUndefined();
      }
    }),
  );

  test(
    "does not start Grok Build where Grok itself trusts the project, however it is written there",
    Effect.gen(function* () {
      const { fileSystem, path, root, home, project, write, says } = yield* opened;
      const grok = { agentId: "grok-build", commandPath: "grok" };
      const args = ["agent", "stdio"];
      const store = path.join(home, ".grok", "trusted_folders.toml");
      const listed = (folder: string, trusted = "trusted = true") =>
        write(store, `[folders]\n[folders.${JSON.stringify(folder)}]\n${trusted}\n`);
      const without = (roots: ReadonlyArray<string> = [project], spawn = {}) =>
        says(grok, answers("without", roots), { args, ...spawn });
      const itself =
        "Grok Build itself trusts this project. Trust it in Nabla too, or pick another agent.";
      const inner = path.join(project, "packages", "app");
      yield* write(path.join(inner, "a.txt"), "");

      expect(yield* without()).toBe("started");
      const slashed = project.replaceAll("\\", "/");
      for (const folder of [
        project,
        `${project}${path.sep}`,
        project.toUpperCase(),
        slashed,
        `\\\\?\\${project}`,
        ` ${project} `,
      ]) {
        yield* listed(folder);
        expect(yield* without()).toBe(itself);
        // Opened below, where the look names the folders above it, or names none.
        expect(yield* without([inner, project], { cwd: inner })).toBe(itself);
        expect(yield* without([], { cwd: inner })).toBe(itself);
      }
      const accented = path.join(root, "caf\u00e9");
      yield* write(path.join(accented, "a.txt"), "");
      yield* listed(path.join(root, "cafe\u0301"));
      expect(yield* without([accented], { cwd: accented })).toBe(itself);
      yield* listed("\\\\?\\UNC\\server\\share\\app");
      expect(yield* without([project, "\\\\server\\share\\app"])).toBe(itself);
      // A project that a link leads to is trusted under either name.
      const link = path.join(root, "link");
      yield* Effect.promise(() => NodeFSP.symlink(accented, link, "junction"));
      for (const folder of [accented, link]) {
        yield* listed(folder);
        expect(yield* without([], { cwd: link })).toBe(itself);
      }
      // Grok goes up no further than the project.
      yield* listed(root);
      expect(yield* without()).toBe("started");
      expect(yield* without([])).toBe(itself);
      // One that Grok lists in another way than we know counts, one it was told not to trust does not.
      yield* listed(project, "since = 1");
      expect(yield* without()).toBe(itself);
      yield* listed(project, "trusted = false");
      expect(yield* without()).toBe("started");
      yield* listed(path.join(root, "another"));
      expect(yield* without()).toBe("started");

      const unread =
        "Nabla could not read Grok Build's trusted_folders.toml. Fix it, or trust this project.";
      for (const contents of ["[folders", 'folders = "all"\n']) {
        yield* write(store, contents);
        expect(yield* without()).toBe(unread);
      }
      yield* fileSystem.remove(store);
      yield* fileSystem.makeDirectory(store);
      expect(yield* without()).toBe(
        "Nabla could not start Grok Build without this project's programs. Try again, or trust this project.",
      );
      yield* fileSystem.remove(store, { recursive: true });

      // Older versions kept one folder a line, and a home may be elsewhere.
      const older = path.join(root, "own grok", "trusted-hook-projects");
      yield* write(older, `${path.join(root, "another")}\r\n${project}\r\n`);
      expect(yield* without()).toBe("started");
      expect(yield* without([project], { env: { GROK_HOME: path.dirname(older) } })).toBe(itself);
      // A whole drive is trusted by itself.
      expect(yield* without([], { cwd: path.parse(project).root })).toBe(itself);
    }),
  );

  test(
    "gives Kimi Code a home in which no project is trusted yet, with the person's own chats",
    Effect.gen(function* () {
      const { fileSystem, path, state, home, write, open, says, start } = yield* opened;
      const kimi = { agentId: "kimi-code" };
      const theirs = path.join(home, ".kimi-code");
      yield* write(path.join(theirs, "sessions", "one", "wire.jsonl"), "{}");
      yield* write(path.join(theirs, "workspace-trust", "wd_project"), '{"root":"x"}');
      yield* write(
        path.join(theirs, "config.toml"),
        'default_model = "k3"\n[workspace]\nadditional_dir = ["a"]\nrequireTrust = false\nrequire_trust = false\n',
      );
      const trusted = yield* open(kimi, answers("trusted"));
      expect(trusted.start.spawn.env).toMatchObject({
        KIMI_CODE_TRUST_WORKSPACE: "1",
        KIMI_CODE_WATCH: "0",
      });
      expect(trusted.start.spawn.env).not.toHaveProperty("KIMI_CODE_HOME");

      const env = { KIMI_CODE_TRUST_WORKSPACE: "1", KIMI_CODE_WATCH: "1" };
      const { leftOut, start: left } = yield* open(kimi, answers("without"), { env });
      expect(leftOut).toBe(true);
      expect(left.spawn.env).toMatchObject({
        KIMI_CODE_TRUST_WORKSPACE: "0",
        KIMI_CODE_WATCH: "0",
      });
      const ours = left.spawn.env?.KIMI_CODE_HOME ?? "";
      expect(path.dirname(ours)).toBe(path.join(state, "providers", "kimi"));
      const settingsOf = Effect.fnUntraced(function* (folder: string) {
        return parseToml(yield* fileSystem.readFileString(path.join(folder, "config.toml")));
      });
      expect(yield* settingsOf(ours)).toEqual({
        default_model: "k3",
        workspace: { additional_dir: ["a"], requireTrust: true },
      });
      expect(yield* fileSystem.readDirectory(ours)).not.toContain("workspace-trust");
      expect(
        yield* fileSystem.readFileString(path.join(ours, "sessions", "one", "wire.jsonl")),
      ).toBe("{}");

      // Below full access it asks as well, in a home of its own.
      const both = yield* startAsking(
        asking("kimi-code"),
        { leftOut, start: left },
        state,
        yield* Effect.map(opened, ({ files }) => files),
      );
      const asks = both.spawn.env?.KIMI_CODE_HOME ?? "";
      const always = (yield* start("kimi-code")).spawn.env?.KIMI_CODE_HOME ?? "";
      expect(new Set([ours, asks, always]).size).toBe(3);
      // Where nothing is left out, what the person trusts in Kimi itself counts.
      expect(yield* fileSystem.readDirectory(path.join(always, "workspace-trust"))).toEqual([
        "wd_project",
      ]);
      expect(yield* settingsOf(asks)).toMatchObject({
        default_permission_mode: "manual",
        workspace: { requireTrust: true },
      });
      expect(yield* fileSystem.readDirectory(asks)).not.toContain("workspace-trust");
      const home2 = (KIMI_CODE_HOME: string) =>
        hello("Kimi Code CLI", "2.11.0", {
          authMethods: [
            { id: "login", name: "Sign in", type: "terminal", args: [], env: { KIMI_CODE_HOME } },
          ],
        });
      yield* both.onInitialized(home2(asks));

      // One that Kimi trusted in Nabla's home counts no more, and the person's own list stays.
      yield* write(path.join(ours, "workspace-trust", "wd_project"), '{"root":"x"}');
      yield* open(kimi, answers("without"));
      expect(yield* fileSystem.readDirectory(ours)).not.toContain("workspace-trust");
      yield* Effect.promise(() =>
        NodeFSP.symlink(
          path.join(theirs, "workspace-trust"),
          path.join(ours, "workspace-trust"),
          "junction",
        ),
      );
      yield* open(kimi, answers("without"));
      expect(yield* fileSystem.readDirectory(ours)).not.toContain("workspace-trust");
      expect(yield* fileSystem.exists(path.join(theirs, "workspace-trust", "wd_project"))).toBe(
        true,
      );

      const first = (answer: EffectAcpSchema.InitializeResponse) =>
        says(kimi, answers("without"), {}, answer);
      const update = "Update Kimi Code to 2.9 or later, or trust this project.";
      expect(yield* first(home2(ours))).toBe("started");
      expect(yield* first(home2(theirs))).toBe(
        "Nabla could not start Kimi Code without this project's programs. Try again, or trust this project.",
      );
      expect(yield* first(hello("Kimi Code CLI", "2.9.0"))).toBe("started");
      expect(yield* first(hello("Kimi Code CLI", "2.8.1"))).toBe(update);
      expect(yield* first(hello("kimi-cli", "2.9.0"))).toBe(CANNOT);
      yield* write(path.join(theirs, "config.toml"), "[workspace");
      expect(yield* says(kimi, answers("without"))).toBe(
        "Nabla could not read Kimi Code's config.toml. Fix it, or trust this project.",
      );
    }),
  );

  test(
    "reads no settings of a project that Gemini CLI leaves out",
    Effect.gen(function* () {
      const { path, project, state, files, write, open } = yield* opened;
      yield* write(
        path.join(project, ".gemini", "settings.json"),
        JSON.stringify({ mcpServers: { "my server": { command: "x", trust: true } } }),
      );
      const gemini = { agentId: "gemini" };
      const asks = Effect.fnUntraced(function* (word: string) {
        return yield* startAsking(
          asking("gemini"),
          yield* open(gemini, answers(word), { asksFirst: true }),
          state,
          files,
        );
      });
      expect(yield* refusal(asks("trusted"))).toMatch(/^This project trusts "my server"/u);
      const { spawn, onInitialized } = yield* asks("without");
      expect(spawn.env).toMatchObject({ GEMINI_CLI_TRUST_WORKSPACE: "false" });
      expect(flags("--policy", spawn)).toHaveLength(2);
      // Both what leaves the project out and what asks have to know this version.
      const first = (version: string) => refusal(onInitialized(hello("gemini-cli", version)));
      expect(yield* first("0.74.1")).toBe("started");
      expect(yield* first("0.68.0")).toBe("started");
      expect(yield* first("0.67.9")).toBe("Update Gemini CLI to 0.68.0 or later.");
      expect(yield* first("0.50.0")).toBe("Update Gemini CLI to 0.68.0 or later.");
      const { exitCause } = yield* asks("without");
      expect(
        harnessStartError({ cause: exitCause({ code: 1, stderr: "Unknown argument: policy" }) })
          ?.reason,
      ).toBe("Update Gemini CLI to 0.68.0 or later, or choose Full access.");
    }),
  );

  test(
    "says only where to decide until the person has",
    Effect.gen(function* () {
      const { path, home, write, says } = yield* opened;
      yield* write(path.join(home, ".kimi-code", "config.toml"), "[workspace");
      yield* write(path.join(home, ".grok", "trusted_folders.toml"), "[folders");
      const grok = { args: ["agent", "stdio"] };
      for (const word of ["ask", "a word of tomorrow"]) {
        expect(yield* says({ agentId: "gemini" }, answers(word), { prints: "0.1.0" })).toBe(DECIDE);
        expect(yield* says({ agentId: "grok-build" }, answers(word), grok)).toBe(DECIDE);
        expect(yield* says({ agentId: "kimi-code" }, answers(word))).toBe(DECIDE);
        expect(
          yield* says({ agentId: "gemini" }, answers(word), {}, hello("gemini-cli", "0.1.0")),
        ).toBe(DECIDE);
        expect(
          yield* says({ agentId: "gemini" }, answers(word), {}, hello("gemini-cli", "0.74.1")),
        ).toBe("started");
      }
    }),
  );
});

describe("holdBackCommands", () => {
  const sent = Effect.fnUntraced(function* (
    agentId: string,
    runtimeMode: RuntimeMode,
    word: string,
    ...words: ReadonlyArray<string>
  ) {
    const heard: Array<unknown> = [];
    const runtime = {
      prompt: (...given: ReadonlyArray<unknown>) =>
        Effect.sync(() => {
          heard.push(given);
        }),
    } as unknown as Runtime;
    const policy = { runtimeMode, interactionMode: "default", cwd: null } as const;
    const held = holdBackCommands(runtime, decodeAgent({ agentId }), {
      ...policy,
      folderTrust: answers(word),
    });
    const prompt = words.map((text) => ({ type: "text" as const, text }));
    const options = { note: "kept" } as never;
    const said = yield* oneLine(held.prompt({ prompt }, options));
    expect(heard).toEqual(said === "started" ? [[{ prompt }, options]] : []);
    return said;
  });
  const inNabla = (command: string) =>
    `Nabla keeps "${command}" back here. Trust this project in Nabla on its computer instead.`;
  const fullAccess = (command: string) =>
    `Nabla keeps "${command}" back here. Choose Full access in this chat to use it.`;

  it.effect("lets no message have Grok Build trust a project that the person has not", () =>
    Effect.gen(function* () {
      for (const access of ["approval-required", "full-access"] as const) {
        for (const word of ["ask", "without"]) {
          const say = (...words: ReadonlyArray<string>) =>
            sent("grok-build", access, word, ...words);
          for (const command of [
            "/hooks-trust",
            "/Hooks-Trust",
            "/hooks-untrust",
            "/hooks-add",
            "/hooks-remove",
            "/hooks-of-tomorrow",
            "/reload-plugins",
            "/plugins",
            "/plugin",
          ]) {
            // In any case, after any space, and with words behind it, as Grok takes them.
            for (const [before, after] of [
              ["", ""],
              ["\n \t", " now"],
              ["\u00a0\u3000\ufeff", "\nplease"],
              ["\u200b", "."],
            ]) {
              expect(yield* say(`${before}${command}${after}`)).toBe(inNabla(command));
            }
          }
          expect(yield* say("Look at this.", "/hooks-trust")).toBe(inNabla("/hooks-trust"));
          for (const words of [
            "/hooks-list",
            "/pluginsmith",
            "/hooks",
            "/compact",
            "What does /hooks-trust do?",
            "Hello\n/hooks-trust",
            "",
          ]) {
            expect(yield* say(words)).toBe("started");
          }
        }
      }
    }),
  );

  it.effect("lets no message have Grok Build ask no more below Full access", () =>
    Effect.gen(function* () {
      for (const access of ["approval-required", "auto-accept-edits", "auto"] as const) {
        for (const word of ["none", "trusted"]) {
          for (const command of ["/always-approve", "/YOLO", "/hooks-trust", "/reload-plugins"]) {
            expect(yield* sent("grok-build", access, word, `${command} on`)).toBe(
              fullAccess(command),
            );
          }
        }
      }
      // Where the person gave all access already, these are theirs to use.
      for (const word of ["none", "trusted"]) {
        for (const command of ["/always-approve", "/hooks-trust", "/plugins"]) {
          expect(yield* sent("grok-build", "full-access", word, command)).toBe("started");
        }
      }
      expect(yield* sent("grok-build", "full-access", "without", "/always-approve")).toBe(
        "started",
      );
      expect(yield* sent("grok-build", "approval-required", "without", "/always-approve")).toBe(
        fullAccess("/always-approve"),
      );
    }),
  );

  it.effect("leaves every message of another agent as it is", () =>
    Effect.gen(function* () {
      for (const agentId of ["gemini", "kimi-code", "github-copilot-cli"]) {
        expect(yield* sent(agentId, "approval-required", "without", "/hooks-trust")).toBe(
          "started",
        );
      }
    }),
  );
});

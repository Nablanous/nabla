import * as NodeServices from "@effect/platform-node/NodeServices";
import {
  AcpRegistryOperationError,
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
import * as TestClock from "effect/testing/TestClock";
import { parse as parseToml } from "smol-toml";

import { AcpRegistrySettings } from "../settings.ts";
import {
  askingAgent,
  harnessExitCause,
  harnessStartError,
  isNablaHarness,
  makeAskingFlavor,
  makeSharedProbes,
  nablaHarnessFlavor,
  NablaSharedProbes,
  normalizeKimiSessionUpdate,
  sharedProbeKey,
  startAsking,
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

// Every question below is one that the program sent: Gemini CLI 0.74.1 and 0.50.0, Grok Build
// 1.0.121 and Kimi Code 2.11.0. Only the folders have other names.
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

describe("startAsking", () => {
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
    const start = (agentId: string, spawn: Partial<AcpSessionRuntime.AcpSpawnInput> = {}) =>
      startAsking(
        asking(agentId),
        {
          command: "agent",
          args: ["--acp"],
          ...spawn,
          env: {
            USERPROFILE: home,
            HOME: home,
            GEMINI_CLI_SYSTEM_SETTINGS_PATH: company,
            ...spawn.env,
          },
        },
        path.join(root, "state"),
        { fileSystem, path },
      );
    /** Gemini CLI in the project, with these settings of it. */
    const inProject = (settings: unknown, args?: ReadonlyArray<string>) =>
      write(path.join(project, ".gemini", "settings.json"), JSON.stringify(settings)).pipe(
        Effect.orDie,
        Effect.andThen(start("gemini", { cwd: project, ...(args === undefined ? {} : { args }) })),
      );
    return { fileSystem, path, root, home, project, company, write, start, inProject };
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
      const gemini = "Update Gemini CLI to 0.50 or later, or choose Full access.";
      expect(yield* first("gemini", hello("gemini-cli", "0.74.1"))).toBe("started");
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

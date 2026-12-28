import * as NodeServices from "@effect/platform-node/NodeServices";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import * as EffectAcpErrors from "@nabla-engine/effect-acp/errors";
import type { ProviderAdapterV2RuntimePolicy } from "@nabla-engine/provider-core/server/ProviderAdapter";
import { describe, expect, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";

import {
  deepSeekChatAnswer,
  deepSeekConfiguration,
  deepSeekModelName,
  deepSeekModelValue,
  deepSeekPromptFailure,
  deepSeekSandboxMode,
  describeDeepSeekApproval,
  isDeepSeekHarness,
  isolateDeepSeekProbe,
  makeDeepSeekFlavor,
  normalizeDeepSeekSessionUpdate,
} from "./deepseekAcp.ts";

const policy = (
  overrides: Partial<ProviderAdapterV2RuntimePolicy> = {},
): ProviderAdapterV2RuntimePolicy => ({
  runtimeMode: "approval-required",
  interactionMode: "default",
  cwd: "C:/project",
  ...overrides,
});

describe("isDeepSeekHarness", () => {
  it("is the harness Nabla lists, never a registry agent or a command a person added", () => {
    expect(isDeepSeekHarness({ source: "local", harness: "dsh" })).toBe(true);
    expect(isDeepSeekHarness({ source: "registry", harness: "dsh" })).toBe(false);
    expect(isDeepSeekHarness({ source: "local", harness: "" })).toBe(false);
  });
});

describe("deepSeekModelName", () => {
  it("is a plain name that Nabla's cost check takes, and leads back to dsh's own", () => {
    const pro = '["deepseek-official","deepseek-v4-pro"]';
    expect(deepSeekModelName(pro)).toBe("deepseek-official/deepseek-v4-pro");
    expect(deepSeekModelValue("deepseek-official/deepseek-v4-pro")).toBe(pro);
    // A provider's own name for a model may hold a slash; the provider's name may not.
    const nested = '["my-router","vendor/model:free"]';
    expect(deepSeekModelValue(deepSeekModelName(nested) ?? "")).toBe(nested);
    expect(deepSeekModelValue("default")).toBe("default");
  });

  it("is missing for a model without one", () => {
    for (const value of [
      '["my/router","model"]',
      '["my-router","my model"]',
      '["my-router",""]',
      '["my-router"]',
      "deepseek-v4-pro",
      "",
    ]) {
      expect(deepSeekModelName(value)).toBeUndefined();
    }
  });
});

describe("deepSeekConfiguration", () => {
  const model = (id: string) => ({ id: `["p","${id}"]`, name: id, description: null });
  const state = (current: string, listed: ReadonlyArray<string>) => ({
    models: listed.map(model),
    currentModelId: model(current).id,
    configOptions: [],
    modelsFromModelSelect: true,
  });
  const names = (configuration: ReturnType<typeof deepSeekConfiguration>) => [
    configuration.currentModelId,
    configuration.models.map(({ id }) => id),
  ];

  it("starts chats on a model they can come back to", () => {
    const start = state("old", ["old", "a", "b"]);
    const tried = [state("a", ["a", "b"]), state("b", ["a", "b"])];
    expect(names(deepSeekConfiguration(start, tried))).toEqual(["p/a", ["p/a", "p/b"]]);
  });

  it("keeps dsh's own choice when it is in the catalog, or when no other could be tried", () => {
    const start = state("b", ["a", "b"]);
    // One list that came back short does not take a model away.
    const tried = [state("a", ["a"]), state("a", ["a", "b"])];
    expect(names(deepSeekConfiguration(start, tried))).toEqual(["p/b", ["p/a", "p/b"]]);
    expect(names(deepSeekConfiguration(state("old", ["old", "a"]), []))).toEqual([
      "p/old",
      ["p/old", "p/a"],
    ]);
  });

  it("leaves out a model it cannot name, and then has no choice of its own", () => {
    expect(names(deepSeekConfiguration(state("my model", ["my model", "a"]), []))).toEqual([
      null,
      ["p/a"],
    ]);
  });
});

describe("deepSeekSandboxMode", () => {
  it("starts dsh in the sandbox of the chat's access", () => {
    expect(deepSeekSandboxMode(policy())).toBe("read-only");
    expect(deepSeekSandboxMode(policy({ runtimeMode: "auto-accept-edits" }))).toBe(
      "workspace-write",
    );
    // Not offered for it; a chat moved from another agent may still carry it.
    expect(deepSeekSandboxMode(policy({ runtimeMode: "auto" }))).toBe("workspace-write");
    expect(deepSeekSandboxMode(policy({ runtimeMode: "full-access" }))).toBe("danger-full-access");
  });

  it("writes nothing in plan mode, whatever the access", () => {
    expect(
      deepSeekSandboxMode(policy({ runtimeMode: "full-access", interactionMode: "plan" })),
    ).toBe("read-only");
  });

  it("takes the narrowest of the access, the administrator's ceiling and the policies", () => {
    const full = { runtimeMode: "full-access" } as const;
    expect(deepSeekSandboxMode(policy({ ...full, maxRuntimeMode: "auto-accept-edits" }))).toBe(
      "workspace-write",
    );
    expect(deepSeekSandboxMode(policy({ ...full, maxRuntimeMode: "approval-required" }))).toBe(
      "read-only",
    );
    expect(deepSeekSandboxMode(policy({ ...full, sandboxPolicy: { type: "readOnly" } }))).toBe(
      "read-only",
    );
    expect(
      deepSeekSandboxMode(policy({ ...full, sandboxPolicy: { type: "workspaceWrite" } })),
    ).toBe("workspace-write");
    // A policy never widens the access.
    expect(deepSeekSandboxMode(policy({ sandboxPolicy: { type: "dangerFullAccess" } }))).toBe(
      "read-only",
    );
    // Full access never asks, so a policy that asks first keeps it inside a sandbox.
    expect(deepSeekSandboxMode(policy({ ...full, approvalPolicy: "on-request" }))).toBe(
      "read-only",
    );
    expect(
      deepSeekSandboxMode(
        policy({
          ...full,
          approvalPolicy: "on-request",
          sandboxPolicy: { type: "dangerFullAccess" },
        }),
      ),
    ).toBe("workspace-write");
    expect(deepSeekSandboxMode(policy({ ...full, approvalPolicy: "never" }))).toBe(
      "danger-full-access",
    );
  });

  it("is read-only for whatever it does not know", () => {
    const full = { runtimeMode: "full-access" } as const;
    for (const sandboxPolicy of [{ type: "someday" }, {}, null, "dangerFullAccess", []]) {
      expect(deepSeekSandboxMode(policy({ ...full, sandboxPolicy }))).toBe("read-only");
    }
    expect(deepSeekSandboxMode(policy({ runtimeMode: "someday" as "full-access" }))).toBe(
      "read-only",
    );
  });
});

const READS = "mcp__nabla-engine__nabla_memory_search";
const deepSeekFlavor = makeDeepSeekFlavor({
  runsUnasked: (tool, { interactionMode }) => tool === READS && interactionMode !== "plan",
  actions: [],
  describe: (server, tool, input) => ({
    appName: server.toUpperCase(),
    prompt: `${tool} ${JSON.stringify(input)}`,
  }),
});
const asks = (title: string | undefined, rawInput?: unknown) =>
  ({
    sessionId: "session-1",
    toolCall: { toolCallId: "call-1", ...(title === undefined ? {} : { title }), rawInput },
    options: [],
  }) as EffectAcpSchema.RequestPermissionRequest;

describe("makeDeepSeekFlavor", () => {
  it("tells the agent that it runs on DeepSeek, not on the name of Nabla's driver", () => {
    expect(deepSeekFlavor.runtimeHarness).toBe("DeepSeek");
  });

  it("starts another process when the sandbox or the agent changes, and only then", () => {
    const key = deepSeekFlavor.runtimeKeyForPolicy;
    const agent = (revision: number, overrides = {}) =>
      key(policy({ agentProfile: { id: "bug-hunter", revision }, ...overrides }));
    expect(key(policy({ runtimeMode: "auto-accept-edits" }))).not.toBe(key(policy()));
    expect(key(policy({ interactionMode: "plan" }))).toBe(key(policy()));
    expect(agent(3)).toBe(agent(3, { interactionMode: "plan" }));
    expect(
      new Set([key(policy()), agent(3), agent(4), agent(3, { runtimeMode: "full-access" })]).size,
    ).toBe(4);
  });

  it("asks a person in every access, except for Nabla's own tools that run unasked", () => {
    const answer = (
      title: string | undefined,
      overrides: Partial<ProviderAdapterV2RuntimePolicy> = {},
    ) => deepSeekFlavor.permissionDisposition(policy(overrides), asks(title));
    for (const runtimeMode of [
      "approval-required",
      "auto-accept-edits",
      "auto",
      "full-access",
    ] as const) {
      for (const tool of ["pwsh", "web_fetch", "read", "mcp__github__create_issue"]) {
        expect(answer(tool, { runtimeMode })).toBe("ask");
      }
      expect(answer(READS, { runtimeMode })).toBe("allow");
    }
    // A call dsh did not announce first has no name, so nothing vouches for it.
    expect(answer(undefined)).toBe("ask");
    expect(answer(READS, { interactionMode: "plan" })).toBe("ask");
  });

  it("answers no where nobody is there to ask", () => {
    const alone = policy({ approvalPolicy: "never" });
    for (const title of ["pwsh", "mcp__github__create_issue", undefined]) {
      expect(deepSeekFlavor.permissionDisposition(alone, asks(title))).toBe("deny");
    }
    expect(deepSeekFlavor.permissionDisposition(alone, asks(READS))).toBe("allow");
  });

  it("asks about every connected tool when the host knows none of them", () => {
    const flavor = makeDeepSeekFlavor();
    expect(flavor.permissionDisposition(policy(), asks(READS))).toBe("ask");
    expect(flavor.describeApproval(asks("mcp__notes__add", { text: "hi" }), null)).toEqual({
      requestKind: "permission",
      appName: "notes",
      prompt: 'add {"text":"hi"}',
    });
  });

  it("takes no lasting answer of dsh's own, which has none today", () => {
    expect(deepSeekFlavor.approvalOptions().map(({ decision }) => decision)).toEqual([
      "accept",
      "decline",
    ]);
  });
});

describe("deepSeekChatAnswer", () => {
  const lasting = (title: string | undefined, rawInput?: unknown) =>
    deepSeekChatAnswer(asks(title, rawInput));

  it("covers all commands, all pages or all searches, and never one kind with another", () => {
    const commands = lasting("pwsh", { command: "npm test", workdir: "C:/project/web" });
    expect(commands?.label).toBe("Allow all commands in this chat");
    // Supervised asks for the project's files with the command that needs them.
    const builds = { command: "npm run build", sandbox_permissions: "workspace-write" };
    expect(lasting("bash", { ...builds, justification: "It writes dist." })).toEqual(commands);
    const page = lasting("web_fetch", { url: "https://example.com" });
    expect(page?.label).toBe("Always allow web pages");
    const search = lasting("web_search", { queries: ["q3 plan"] });
    expect(search?.label).toBe("Always allow web searches");
    expect(new Set([commands, page, search].map((answer) => answer?.covers)).size).toBe(3);
  });

  it("covers one connected tool, whatever it is called with", () => {
    const add = lasting("mcp__my-notes__add", { text: "hi" });
    expect(add?.label).toBe("Always allow this session");
    expect(lasting("mcp__my-notes__add", { sandbox_permissions: "danger-full-access" })).toEqual(
      add,
    );
    expect(lasting("mcp__my-notes__remove", { text: "hi" })?.covers).not.toBe(add?.covers);
    expect(lasting("mcp__your-notes__add", { text: "hi" })?.covers).not.toBe(add?.covers);
  });

  it("covers nothing past the project, and nothing it does not know", () => {
    for (const sandbox_permissions of ["danger-full-access", "someday", ["danger-full-access"]]) {
      expect(lasting("pwsh", { command: "npm install", sandbox_permissions })).toBeUndefined();
    }
    expect(lasting("read", { file_path: "C:/keys/token" })).toBeUndefined();
    expect(lasting("grep", { path: "~/.ssh", pattern: "id_*" })).toBeUndefined();
    expect(lasting("write", { file_path: ".git/config", content: "x" })).toBeUndefined();
    expect(lasting("web_fetch", { url: "https://example.com", body: "secret" })).toBeUndefined();
    // This computer, its network and what is no address at all.
    for (const url of [
      "http://127.0.0.1:8000/admin",
      "http://[::1]/",
      "http://localhost:3000",
      "http://192.168.0.1",
      "http://169.254.169.254/latest/meta-data",
      "http://printer/",
      "example.com",
    ]) {
      expect(lasting("web_fetch", { url })).toBeUndefined();
    }
    expect(lasting("workflow", { script: "agent('all')" })).toBeUndefined();
    expect(lasting("read_mcp_resource", { server: "my-notes" })).toBeUndefined();
    expect(lasting("someday", { to: "you" })).toBeUndefined();
    expect(lasting("pwsh")).toBeUndefined();
    expect(lasting(undefined, { command: "dir" })).toBeUndefined();
  });
});

const toolCall = (update: Record<string, unknown>): EffectAcpSchema.SessionNotification =>
  ({
    sessionId: "session-1",
    update: {
      sessionUpdate: "tool_call",
      toolCallId: "call-1",
      kind: "other",
      status: "pending",
      ...update,
    },
  }) as EffectAcpSchema.SessionNotification;

describe("deepSeekPromptFailure", () => {
  const ended = (said: string) =>
    new EffectAcpErrors.AcpRequestError({
      code: -32603,
      errorMessage: `Internal error: turn failed: ${said}`,
    });
  // What dsh 0.3.0-rc.5 says, and DeepSeek's own answers in it.
  const noKey =
    'llm-deepseek: no API key for provider route "deepseek-official"; set DEEPSEEK_API_KEY';
  const refusedKey =
    "Authentication Fails, Your api key: ****alid is invalid (request_id: 0a1b2c3d)";

  it("says what a person can do about each known end", () => {
    for (const [said, reason] of [
      [noKey, "Add your DeepSeek API key in Agent Hub › Providers."],
      [
        refusedKey,
        "DeepSeek did not accept your API key. Save a new one in Agent Hub › Providers.",
      ],
      [
        "Insufficient Balance",
        "Your DeepSeek balance is used up. Top up at platform.deepseek.com, then try again.",
      ],
      [
        "Rate Limit Reached",
        "DeepSeek is getting too many requests from your account. Try again in a minute.",
      ],
      ["Server Overloaded", "DeepSeek is busy. Try again in a minute."],
      [
        "DeepSeek Messages transport failed",
        "Nabla could not reach DeepSeek. Check your internet connection and try again.",
      ],
    ] as const) {
      expect(deepSeekPromptFailure(ended(said))).toMatchObject({
        class: "provider_error",
        message: reason,
        fromNabla: true,
      });
      // Chat shows a reason of up to 100 characters on one line.
      expect(reason.length).toBeLessThanOrEqual(100);
    }
  });

  it("does not speak for DeepSeek when it does not know the end", () => {
    const other = deepSeekPromptFailure(ended("the tool registry is closed"));
    expect(other).toMatchObject({
      message: "Internal error: turn failed: the tool registry is closed",
      code: "-32603",
    });
    expect(other.fromNabla).toBeUndefined();
    // The same words anywhere else are not the end of a turn.
    for (const failure of [
      new EffectAcpErrors.AcpRequestError({ code: -32603, errorMessage: refusedKey }),
      new EffectAcpErrors.AcpTransportError({ detail: refusedKey, cause: undefined }),
      new Error(`Internal error: turn failed: ${refusedKey}`),
    ]) {
      expect(deepSeekPromptFailure(failure).fromNabla).toBeUndefined();
    }
  });

  it("starts another process for the next message only when the key was the trouble", () => {
    expect(
      [noKey, refusedKey, "Insufficient Balance", "Server Overloaded", "something else"].map(
        (said) => deepSeekFlavor.restartRuntimeAfterPromptError(ended(said)),
      ),
    ).toEqual([true, true, false, false, false]);
  });
});

describe("normalizeDeepSeekSessionUpdate", () => {
  it("names what dsh's own tools do, with the file they touch", () => {
    expect(
      normalizeDeepSeekSessionUpdate(
        toolCall({ title: "write", rawInput: { file_path: "C:/project/a.txt", content: "x" } }),
      ).update,
    ).toMatchObject({ kind: "edit", locations: [{ path: "C:/project/a.txt" }] });
    expect(
      normalizeDeepSeekSessionUpdate(toolCall({ title: "pwsh", rawInput: { command: "dir" } }))
        .update,
    ).toMatchObject({ kind: "execute" });
  });

  it("leaves another tool, a named kind and every other update as they are", () => {
    for (const notification of [
      toolCall({ title: "mcp__nabla__open" }),
      toolCall({ title: "constructor" }),
      toolCall({ title: "write", kind: "read" }),
      toolCall({ sessionUpdate: "tool_call_update", title: "write" }),
    ]) {
      expect(normalizeDeepSeekSessionUpdate(notification)).toBe(notification);
    }
    const located = toolCall({
      title: "read",
      rawInput: { file_path: "C:/project/a.txt" },
      locations: [{ path: "C:/project/b.txt", line: 3 }],
    });
    expect(normalizeDeepSeekSessionUpdate(located).update).toMatchObject({
      kind: "read",
      locations: [{ path: "C:/project/b.txt", line: 3 }],
    });
  });
});

describe("describeDeepSeekApproval", () => {
  const card = (title: string | undefined, rawInput?: unknown) =>
    describeDeepSeekApproval(asks(title, rawInput), "C:/project", (server, tool, input) => ({
      appName: server.toUpperCase(),
      prompt: `${tool} ${JSON.stringify(input)}`,
    }));

  it("shows a command as it runs, and the folder when it is another one", () => {
    const call = { command: "git status", description: "Shows the state", timeoutMs: 5000 };
    expect(card("pwsh", call)).toEqual({ requestKind: "command", prompt: "git status" });
    expect(card("bash", { ...call, workdir: "C:/other", run_in_background: true })).toEqual({
      requestKind: "command",
      prompt: "git status",
      cwd: "C:/other",
    });
  });

  it("says how far a call wants to go, and why", () => {
    expect(
      card("bash", {
        command: "npm install",
        sandbox_permissions: "danger-full-access",
        justification: "The packages come from the network.",
      }),
    ).toEqual({
      requestKind: "command",
      prompt:
        "npm install\nDeepSeek wants to use this computer without limits.\nThe packages come from the network.",
    });
    expect(
      card("write", { file_path: "C:/project/a.txt", sandbox_permissions: "workspace-write" }),
    ).toEqual({
      requestKind: "file-change",
      prompt: "a.txt\nDeepSeek wants to change files in this project.",
    });
    expect(
      card("edit", {
        file_path: "C:/other/a.txt",
        old_string: "a",
        new_string: "b",
        sandbox_permissions: "danger-full-access",
      }),
    ).toEqual({
      requestKind: "file-change",
      prompt: "C:/other/a.txt\nDeepSeek wants to change files outside this project.",
    });
    // A level of a newer dsh.
    expect(card("pwsh", { command: "dir", sandbox_permissions: "someday" }).prompt).toBe(
      "dir\nDeepSeek wants more access: someday.",
    );
  });

  it("shows the address of a web page and the words of a search", () => {
    // Alone in the question, an address reads "Open this page?" on the card.
    expect(card("web_fetch", { url: "https://example.com/a?b=c" })).toEqual({
      requestKind: "command",
      prompt: "https://example.com/a?b=c",
    });
    expect(card("web_search", { queries: ["q3 plan", "tax 2027"] })).toEqual({
      requestKind: "command",
      appName: "web search",
      prompt: "q3 plan\ntax 2027",
    });
  });

  it("shows which file it wants to read elsewhere, and what it looks for there", () => {
    const outside = "DeepSeek wants to read files outside this project.";
    for (const tool of ["read", "read_image"]) {
      expect(card(tool, { file_path: "C:/keys/token", offset: 1, limit: 20 })).toEqual({
        requestKind: "file-read",
        prompt: `C:/keys/token\n${outside}`,
      });
    }
    for (const tool of ["glob", "grep"]) {
      expect(card(tool, { path: "~/.ssh", pattern: "id_*" })).toEqual({
        requestKind: "file-read",
        prompt: `~/.ssh\nSearch for: id_*\n${outside}`,
      });
    }
  });

  it("names every file of an edit, also in a patch, and says that these start programs", () => {
    const starts = "This change can start programs.";
    expect(card("write", { file_path: "C:/project/.git/config", content: "x" })).toEqual({
      requestKind: "file-change",
      prompt: `.git/config\n${starts}`,
    });
    const patch = [
      "*** Begin Patch",
      "*** Add File: a.txt",
      "+*** Add File: only text.txt",
      "*** Update File: b.txt",
      "*** Move to: .git/hooks/pre-commit",
      "@@",
      "-x",
      "+y",
      "  *** Delete File: C:/project/.vscode/tasks.json ",
      "\u0085*** Delete File: b.txt",
      "*** End Patch",
    ].join("\r\n");
    expect(card("apply_patch", { input: patch })).toEqual({
      requestKind: "file-change",
      prompt: `a.txt\nb.txt\n.git/hooks/pre-commit\n.vscode/tasks.json\n${starts}`,
    });
  });

  it("names a connected server's tool as its app does, and what the server keeps too", () => {
    expect(card("mcp__my-notes__add__line", { text: "hi" })).toEqual({
      requestKind: "permission",
      appName: "MY-NOTES",
      prompt: 'add__line {"text":"hi"}',
    });
    // A tool's arguments never decide what it is called.
    expect(
      card("mcp__my-notes__add", { command: "dir", sandbox_permissions: "danger-full-access" }),
    ).toMatchObject({ requestKind: "permission", appName: "MY-NOTES" });
    expect(card("read_mcp_resource", { server: "my-notes", uri: "notes://one" })).toEqual({
      requestKind: "permission",
      appName: "MY-NOTES",
      prompt: 'read_mcp_resource {"uri":"notes://one"}',
    });
  });

  it("hides no argument it does not know", () => {
    // What a newer dsh may add to a tool it has today.
    expect(card("web_fetch", { url: "https://example.com", body: "secret" }).prompt).toBe(
      'https://example.com\n{"body":"secret"}',
    );
    expect(card("someday", { to: "you" })).toEqual({
      requestKind: "command",
      prompt: 'someday {"to":"you"}',
    });
    expect(card("pwsh", { command: 7 }).prompt).toBe('pwsh {"command":7}');
    expect(card("constructor").prompt).toBe("constructor");
    expect(card(undefined).prompt).toBe("DeepSeek did not say what it would do.");
  });
});

describe("isolateDeepSeekProbe", () => {
  it.effect("keeps a probe's history in a folder that goes with it, in the narrowest sandbox", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const [patchPath, patch] = yield* Effect.scoped(
        Effect.gen(function* () {
          const spawn = yield* isolateDeepSeekProbe({
            command: "C:/python.exe",
            args: ["launch.py", "dsh"],
            env: { DSH_PERMISSION_MODE: "danger-full-access", PATH: "C:/bin" },
          });
          expect(spawn.command).toBe("C:/python.exe");
          expect(spawn.args.slice(0, 3)).toEqual(["launch.py", "dsh", "--patch"]);
          expect(spawn.env).toEqual({ DSH_PERMISSION_MODE: "read-only", PATH: "C:/bin" });
          const file = spawn.args[3] ?? "";
          return [file, JSON.parse(yield* fileSystem.readFileString(file)) as unknown] as const;
        }),
      );
      expect(patch).toEqual([
        {
          id: "session-persistence-jsonl",
          config: { root: expect.stringContaining("nabla-dsh-probe-") },
        },
        { id: "session-projection-cache", disabled: true },
      ]);
      expect(yield* fileSystem.exists(patchPath)).toBe(false);
    }).pipe(Effect.provide(NodeServices.layer)),
  );
});

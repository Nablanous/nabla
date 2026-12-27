import * as NodeServices from "@effect/platform-node/NodeServices";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import type { ProviderAdapterV2RuntimePolicy } from "@nabla-engine/provider-core/server/ProviderAdapter";
import { describe, expect, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";

import {
  deepSeekConfiguration,
  deepSeekFlavor,
  deepSeekModelName,
  deepSeekModelValue,
  deepSeekSandboxMode,
  describeDeepSeekApproval,
  isDeepSeekHarness,
  isolateDeepSeekProbe,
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

describe("deepSeekFlavor", () => {
  it("starts another process when the sandbox changes, and only then", () => {
    const key = deepSeekFlavor.runtimeKeyForPolicy;
    expect(key(policy({ runtimeMode: "auto-accept-edits" }))).not.toBe(key(policy()));
    expect(key(policy({ interactionMode: "plan" }))).toBe(key(policy()));
  });

  it("asks a person in every access, and answers nothing by itself", () => {
    for (const runtimeMode of [
      "approval-required",
      "auto-accept-edits",
      "auto",
      "full-access",
    ] as const) {
      expect(deepSeekFlavor.permissionDisposition(policy({ runtimeMode }))).toBe("ask");
    }
    expect(deepSeekFlavor.permissionDisposition(policy({ approvalPolicy: "never" }))).toBe("deny");
  });

  it("offers no lasting answer, since dsh asks again the next time", () => {
    expect(deepSeekFlavor.approvalOptions().map(({ decision }) => decision)).toEqual([
      "accept",
      "decline",
    ]);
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
  const request = (rawInput: unknown) =>
    ({
      sessionId: "session-1",
      toolCall: { toolCallId: "call-1", title: "bash", rawInput },
      options: [],
    }) as EffectAcpSchema.RequestPermissionRequest;

  it("says what it wants to do, how far and why", () => {
    expect(
      describeDeepSeekApproval(
        request({
          command: "npm install",
          sandbox_permissions: "danger-full-access",
          justification: "The packages come from the network.",
        }),
      ),
    ).toEqual({
      requestKind: "command",
      prompt:
        "npm install\nDeepSeek wants to use this computer without limits.\nThe packages come from the network.",
    });
    expect(
      describeDeepSeekApproval(
        request({ file_path: "C:/project/a.txt", sandbox_permissions: "workspace-write" }),
      ),
    ).toEqual({
      requestKind: "file-change",
      prompt: "C:/project/a.txt\nDeepSeek wants to change files in this project.",
    });
  });

  it("leaves a request it does not know to the general wording", () => {
    expect(describeDeepSeekApproval(request({ command: "dir" }))).toBeUndefined();
    expect(describeDeepSeekApproval(request("dir"))).toBeUndefined();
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

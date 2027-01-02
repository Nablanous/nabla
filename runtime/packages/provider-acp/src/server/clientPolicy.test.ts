// @effect-diagnostics nodeBuiltinImport:off
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, describe, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import * as NodeFS from "node:fs";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";

import {
  acpApprovalOptions,
  acpPathIsWithinRoot,
  acpClientExecuteDisposition,
  acpMcpToolApprovalElicitationDisposition,
  acpPermissionDisposition,
  describeAcpApproval,
  editNeedsApproval,
  makeAcpClientPolicyGrants,
  type AcpRuntimePolicy,
} from "./clientPolicy.ts";

function permissionRequest(
  kind: NonNullable<EffectAcpSchema.RequestPermissionRequest["toolCall"]["kind"]>,
  locations?: ReadonlyArray<EffectAcpSchema.ToolCallLocation>,
): EffectAcpSchema.RequestPermissionRequest {
  return {
    options: [],
    sessionId: "permission-session",
    toolCall: {
      kind,
      ...(locations === undefined ? {} : { locations }),
      toolCallId: "permission-tool-call",
    },
  };
}

it("checks Windows project boundaries before opening a file", () => {
  const windows = NodePath.win32;
  const inside = (root: string, file: string) =>
    acpPathIsWithinRoot(windows.resolve(root, file), root, windows);
  const share = "\\\\server\\share\\proj";
  assert.isFalse(inside("C:\\proj", "\\\\server\\share\\x.ts"));
  assert.isTrue(inside(share, "\\\\server\\share\\proj\\x.ts"));
  assert.isFalse(inside(share, "\\\\other\\share\\proj\\x.ts"));
  assert.isFalse(inside(share, "\\\\server\\share\\proj2\\x.ts"));
});

describe("acpPermissionDisposition", () => {
  const cwd = NodePath.resolve(process.cwd(), "acp-permission-workspace");
  const writableRoot = NodePath.resolve(process.cwd(), "acp-additional-writable-root");
  const policy: AcpRuntimePolicy = {
    runtimeMode: "full-access",
    cwd,
    approvalPolicy: "never",
    sandboxPolicy: {
      type: "workspaceWrite",
      writableRoots: [writableRoot],
      networkAccess: false,
    },
  };

  it("auto-allows mutations only when every location is in cwd or an additional writable root", () => {
    assert.equal(
      acpPermissionDisposition(policy, permissionRequest("edit", [{ path: "src/index.ts" }])),
      "allow",
    );
    assert.equal(
      acpPermissionDisposition(
        policy,
        permissionRequest("delete", [{ path: NodePath.join(writableRoot, "generated.ts") }]),
      ),
      "allow",
    );
    assert.equal(
      acpPermissionDisposition(
        policy,
        permissionRequest("move", [
          { path: NodePath.join(cwd, "from.ts") },
          { path: NodePath.join(writableRoot, "to.ts") },
        ]),
      ),
      "allow",
    );
  });

  it("denies missing or out-of-root mutation locations", () => {
    const outside = NodePath.resolve(process.cwd(), "outside-acp-permission-workspace", "file.ts");
    assert.equal(acpPermissionDisposition(policy, permissionRequest("edit")), "deny");
    assert.equal(
      acpPermissionDisposition(policy, permissionRequest("delete", [{ path: "../escape.ts" }])),
      "deny",
    );
    assert.equal(
      acpPermissionDisposition(
        policy,
        permissionRequest("move", [{ path: NodePath.join(cwd, "inside.ts") }, { path: outside }]),
      ),
      "deny",
    );
  });

  it("keeps non-mutating workspace permissions and denials unchanged", () => {
    assert.equal(acpPermissionDisposition(policy, permissionRequest("read")), "allow");
    assert.equal(acpPermissionDisposition(policy, permissionRequest("execute")), "deny");
  });

  it("auto-accept-edits approves changes to files of the project and asks for the rest", () => {
    const autoAcceptEdits: AcpRuntimePolicy = { runtimeMode: "auto-accept-edits", cwd };
    for (const kind of ["edit", "delete", "move"] as const) {
      const change = permissionRequest(kind, [{ path: "src/index.ts" }]);
      assert.equal(acpPermissionDisposition(autoAcceptEdits, change), "allow");
      // Nobody can tell where a change without a file goes.
      assert.equal(acpPermissionDisposition(autoAcceptEdits, permissionRequest(kind)), "ask");
    }
    for (const kind of ["execute", "fetch", "other", "think"] as const) {
      assert.equal(acpPermissionDisposition(autoAcceptEdits, permissionRequest(kind)), "ask");
    }
    assert.equal(
      acpPermissionDisposition(
        { ...autoAcceptEdits, approvalPolicy: "on-request" },
        permissionRequest("edit"),
      ),
      "ask",
    );
  });

  it("auto-accept-edits asks about edits outside the project and files that start programs", () => {
    const autoAcceptEdits: AcpRuntimePolicy = { runtimeMode: "auto-accept-edits", cwd };
    const outside = NodePath.resolve(cwd, "..", "acp-permission-workspace-2", "file.ts");
    const decide = (toolCall: object, tracked?: Record<string, unknown>) =>
      acpPermissionDisposition(
        autoAcceptEdits,
        {
          options: [],
          sessionId: "permission-session",
          toolCall: { kind: "edit", toolCallId: "permission-tool-call", ...toolCall },
        },
        tracked,
      );
    assert.equal(decide({ locations: [{ path: "src/index.ts" }] }), "allow");
    assert.equal(decide({ locations: [{ path: NodePath.join(cwd, "src", "new.ts") }] }), "allow");
    for (const path of [
      ".git/config",
      NodePath.join(cwd, ".git", "hooks", "pre-commit"),
      ".claude/settings.json",
      "../escape.ts",
      outside,
      "~/notes.md",
      "file:///etc/hosts",
      "\\\\server.invalid\\share\\file.ts",
    ]) {
      assert.equal(decide({ locations: [{ path }] }), "ask", path);
      assert.equal(decide({ locations: [{ path: "src/index.ts" }, { path }] }), "ask", path);
      // Agents name the file in different places, or only in the call the request points at.
      const diff = { type: "diff", path, newText: "" };
      const moved = { type: "diff", changes: [{ oldPath: path, path: "src/index.ts" }] };
      for (const named of [
        { locations: [], content: [diff] },
        { content: [moved] },
        { rawInput: { file_path: path } },
      ]) {
        assert.equal(decide(named), "ask", path);
        assert.equal(decide({}, named), "ask", path);
      }
    }
    const request = permissionRequest("edit", [{ path: ".git/config" }]);
    assert.equal(acpPermissionDisposition({ runtimeMode: "full-access", cwd }, request), "allow");
    assert.equal(acpPermissionDisposition({ ...autoAcceptEdits, cwd: null }, request), "ask");
  });

  it("auto-accept-edits asks when a link or a Windows name opens a guarded file", () => {
    const root = NodeFS.mkdtempSync(NodePath.join(NodeOS.tmpdir(), "acp-guarded-"));
    try {
      const workspace = NodePath.join(root, "workspace");
      NodeFS.mkdirSync(NodePath.join(workspace, ".git"), { recursive: true });
      NodeFS.mkdirSync(NodePath.join(root, "elsewhere"));
      // A directory junction on Windows (no privilege needed), a directory symlink elsewhere.
      const link = (target: string, name: string) =>
        NodeFS.symlinkSync(NodePath.join(root, target), NodePath.join(workspace, name), "junction");
      link("workspace/.git", "docs");
      link("elsewhere", "out");
      // A repository without a work folder may have any name: `HEAD` tells what its `config` is.
      NodeFS.mkdirSync(NodePath.join(workspace, "fixtures", "repo"), { recursive: true });
      NodeFS.writeFileSync(NodePath.join(workspace, "fixtures", "repo", "HEAD"), "ref: main");
      const onWindows = NodePath.sep === "\\";
      for (const path of ["readme.md", "fixtures/config", "fixtures/repo/config.toml"]) {
        assert.isFalse(editNeedsApproval(workspace, path), path);
      }
      for (const path of [
        "fixtures/repo/config",
        NodePath.join(workspace, "fixtures", "repo", "config.worktree"),
        "docs/config",
        "docs/new-file",
        NodePath.join(workspace, "docs", "config"),
        "out/file.ts",
        ...(onWindows ? ["GIT~1/config", ".git::$INDEX_ALLOCATION/new-file"] : []),
      ]) {
        assert.isTrue(editNeedsApproval(workspace, path), path);
      }
    } finally {
      NodeFS.rmSync(root, { recursive: true, force: true });
    }
  });

  const asking = [
    { ...policy, approvalPolicy: "on-request" },
    { ...policy, approvalPolicy: "on-request", sandboxPolicy: { type: "readOnly" } },
    { runtimeMode: "approval-required", cwd },
    { runtimeMode: "auto-accept-edits", cwd },
  ] satisfies ReadonlyArray<AcpRuntimePolicy>;

  it("answers a read of the project itself, and leaves every other read to the person", () => {
    const outside = NodePath.resolve(cwd, "..", "acp-permission-workspace-2", "token.txt");
    for (const runtimePolicy of asking) {
      const decide = (toolCall: object, tracked?: Record<string, unknown>) =>
        acpPermissionDisposition(
          runtimePolicy,
          {
            options: [],
            sessionId: "permission-session",
            toolCall: { toolCallId: "permission-tool-call", ...toolCall },
          },
          tracked,
        );
      // Gemini starts an agent on another computer with this kind.
      assert.equal(decide({ kind: "think", title: "Ask the remote agent" }), "ask");
      for (const kind of ["read", "search"] as const) {
        for (const path of ["src/index.ts", NodePath.join(cwd, "src"), ".env.example"]) {
          assert.equal(decide({ kind, locations: [{ path }] }), "allow", path);
        }
        // Without a file it may be a web search, or the person's mail in a connected app.
        assert.equal(decide({ kind }), "ask");
        assert.equal(decide({ kind, title: 'Searching the web for: "words"' }), "ask");
        for (const path of [
          outside,
          "../acp-permission-workspace-2/token.txt",
          "~/.ssh/id_ed25519",
          "file:///etc/hosts",
          "\\\\server.invalid\\share\\token.txt",
          ".env",
          "config/.env.local",
          "prod.env",
        ]) {
          const named = { locations: [{ path: "src/index.ts" }, { path }] };
          assert.equal(decide({ kind, ...named }), "ask", path);
          assert.equal(decide({ kind }, named), "ask", path);
          // Kimi names it in the JSON text of the call it announced.
          const text = JSON.stringify({ path });
          const announced = [{ type: "content", content: { type: "text", text } }];
          assert.equal(decide({ kind }, { content: announced }), "ask", path);
        }
        const command = { path: "src/index.ts", command: "cat src/index.ts | sh" };
        assert.equal(decide({ kind, rawInput: command }), "ask");
        // A search of the whole project names no file, only what to look for.
        for (const rawInput of [
          { pattern: "TODO|FIXME" },
          { pattern: 'from "\\.\\./', glob: "*.{ts,tsx}", output_mode: "content", "-i": true },
        ]) {
          assert.equal(decide({ kind, rawInput }), "allow", JSON.stringify(rawInput));
        }
        // One narrowed to files with keys reads them, whatever place the agent names for it.
        const here = { kind, locations: [{ path: "src" }] };
        assert.equal(decide({ ...here, rawInput: { pattern: "KEY", glob: "*.ts" } }), "allow");
        for (const rawInput of [
          { pattern: "KEY", glob: "**/*" },
          { pattern: "KEY", include: ".e*" },
        ]) {
          assert.equal(decide({ kind, rawInput }), "ask", JSON.stringify(rawInput));
          assert.equal(decide({ ...here, rawInput }), "ask", JSON.stringify(rawInput));
          assert.equal(decide(here, { rawInput }), "ask", JSON.stringify(rawInput));
        }
        for (const rawInput of [
          {},
          { query: "words" },
          // The model writes the arguments, and may add one to a search of the web.
          { query: "words", pattern: "x" },
          { query: "words", path: "src/index.ts" },
          { Url: "https://example.com/", path: "src/index.ts" },
          { ServerName: "mail", Uri: "inbox", path: "src/index.ts" },
          { Action: "read_url", Target: "*", path: "src/index.ts" },
          { requests: [{ url: "https://example.com/" }], path: "src/index.ts" },
          { pattern: "../**/*.txt" },
          { pattern: `${outside}*` },
          { pattern: "KEY", glob: ".env" },
          { pattern: "KEY", directory: NodePath.dirname(outside) },
          { pattern: "KEY", root: "~" },
        ]) {
          assert.equal(decide({ kind, rawInput }), "ask", JSON.stringify(rawInput));
        }
      }
      for (const kind of ["execute", "fetch", "other"] as const) {
        assert.equal(decide({ kind }), "ask");
      }
    }
    const request = permissionRequest("read", [{ path: outside }]);
    assert.equal(acpPermissionDisposition({ runtimeMode: "full-access", cwd }, request), "allow");
    assert.equal(acpPermissionDisposition(policy, request), "allow");
  });

  it("asks before every change under on-request approval", () => {
    for (const runtimePolicy of asking.slice(0, 3)) {
      for (const kind of ["edit", "delete", "move"] as const) {
        assert.equal(acpPermissionDisposition(runtimePolicy, permissionRequest(kind)), "ask");
      }
    }
  });

  it.effect("denies mutations through workspace symlinks that escape the writable roots", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const workspace = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-acp-permission-workspace-",
      });
      const outside = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-acp-permission-outside-",
      });
      const outsideFile = path.join(outside, "existing.ts");
      yield* fileSystem.writeFileString(outsideFile, "outside");
      yield* fileSystem.symlink(outsideFile, path.join(workspace, "linked-file.ts"));
      yield* fileSystem.symlink(outside, path.join(workspace, "linked-directory"));

      const realPolicy: AcpRuntimePolicy = {
        runtimeMode: "full-access",
        cwd: workspace,
        approvalPolicy: "never",
        sandboxPolicy: {
          type: "workspaceWrite",
          writableRoots: [],
          networkAccess: false,
        },
      };

      assert.equal(
        acpPermissionDisposition(
          realPolicy,
          permissionRequest("edit", [{ path: "linked-file.ts" }]),
        ),
        "deny",
      );
      assert.equal(
        acpPermissionDisposition(
          realPolicy,
          permissionRequest("edit", [{ path: "linked-directory/new-file.ts" }]),
        ),
        "deny",
        "a missing leaf below an escaping directory symlink must not be auto-approved",
      );
      assert.equal(
        acpPermissionDisposition(
          realPolicy,
          permissionRequest("edit", [{ path: "linked-directory/../escaped-file.ts" }]),
        ),
        "deny",
        "physical symlink traversal must be resolved before parent segments",
      );
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("allows existing and new files beneath canonical writable roots", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const workspace = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-acp-permission-workspace-",
      });
      const workspaceLinkParent = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-acp-permission-link-parent-",
      });
      const workspaceLink = path.join(workspaceLinkParent, "workspace-link");
      yield* fileSystem.makeDirectory(path.join(workspace, "src"), { recursive: true });
      yield* fileSystem.writeFileString(path.join(workspace, "src", "existing.ts"), "existing");
      yield* fileSystem.symlink(workspace, workspaceLink);

      const realPolicy: AcpRuntimePolicy = {
        runtimeMode: "full-access",
        cwd: workspaceLink,
        approvalPolicy: "never",
        sandboxPolicy: {
          type: "workspaceWrite",
          writableRoots: [],
          networkAccess: false,
        },
      };

      assert.equal(
        acpPermissionDisposition(
          realPolicy,
          permissionRequest("edit", [{ path: "src/existing.ts" }]),
        ),
        "allow",
      );
      assert.equal(
        acpPermissionDisposition(
          realPolicy,
          permissionRequest("edit", [{ path: "src/generated/new-file.ts" }]),
        ),
        "allow",
        "non-existent descendants of a real in-root ancestor remain writable",
      );
    }).pipe(Effect.provide(NodeServices.layer)),
  );
});

describe("describeAcpApproval", () => {
  const cwd = NodePath.resolve(process.cwd(), "acp-permission-workspace");
  const outside = NodePath.resolve(cwd, "..", "outside", "token.txt");
  const words = (text: string) => ({ type: "content", content: { type: "text", text } });
  const describedAs = (toolCall: object, tracked?: Record<string, unknown>) =>
    describeAcpApproval(
      { options: [], sessionId: "session", toolCall: { toolCallId: "call", ...toolCall } },
      cwd,
      tracked,
    );

  it("says what Kimi would do, which its title leaves out", () => {
    // Kimi Code 2.11.0 announces a call with its arguments as text and asks with the tool's name.
    const asked = (title: string, kind: string, input: object, toolCall: object = {}) =>
      describedAs({ title, ...toolCall }, { title, kind, content: [words(JSON.stringify(input))] });
    assert.deepEqual(asked("Bash", "execute", { command: "echo hi > a.txt", description: "x" }), {
      requestKind: "command",
      prompt: "echo hi > a.txt",
    });
    assert.deepEqual(asked("FetchURL", "other", { url: "https://example.com/a" }), {
      requestKind: "command",
      prompt: "https://example.com/a",
    });
    assert.deepEqual(asked("WebSearch", "fetch", { query: "my words" }), {
      requestKind: "command",
      prompt: 'WebSearch\n{"query":"my words"}',
    });
    assert.deepEqual(asked("mcp__lab__send", "other", { q: "h1" }), {
      requestKind: "command",
      prompt: 'mcp__lab__send\n{"q":"h1"}',
    });
    const file = { locations: [{ path: outside }] };
    assert.deepEqual(asked("Read", "read", { path: outside }, file), {
      requestKind: "file-read",
      prompt: `Read\n${outside}`,
    });
    assert.deepEqual(asked("Write", "edit", { path: "src/a.txt", content: "x" }), {
      requestKind: "file-change",
      prompt: "Write\nsrc/a.txt",
    });
    // A long call is announced cut short, so its text is no JSON any more.
    assert.deepEqual(
      describedAs({ title: "Bash", content: [words("echo long")] }, { kind: "execute" }),
      { requestKind: "command", prompt: "Bash\necho long" },
    );
  });

  it("keeps a title that says it all, and adds what it leaves out", () => {
    // Gemini CLI 0.74.1
    assert.deepEqual(
      describedAs({ kind: "search", title: 'Searching the web for: "words"', locations: [] }),
      { requestKind: "command", prompt: 'Searching the web for: "words"' },
    );
    assert.deepEqual(
      describedAs({
        kind: "edit",
        title: "Writing to .vscode\\tasks.json",
        locations: [{ path: NodePath.join(cwd, ".vscode", "tasks.json") }],
      }),
      { requestKind: "file-change", prompt: "Writing to .vscode\\tasks.json" },
    );
    // Grok Build 1.0.121
    assert.deepEqual(
      describedAs({
        kind: "fetch",
        title: "Fetch: https://example.com/lab",
        rawInput: { variant: "WebFetch", url: "https://example.com/lab" },
      }),
      { requestKind: "command", prompt: "https://example.com/lab" },
    );
    assert.deepEqual(
      describedAs({
        kind: "search",
        title: "tok_",
        rawInput: { variant: "Grep", pattern: "tok_", path: outside },
      }),
      { requestKind: "file-read", prompt: `tok_\n${outside}` },
    );
    assert.deepEqual(
      describedAs({ kind: "read", title: "View", rawInput: { command: "view", path: outside } }),
      { requestKind: "command", prompt: `view\n${outside}` },
    );
    assert.deepEqual(
      describedAs({
        kind: "switch_mode",
        title: "Ready to code?",
        rawInput: { plan: "1. Write it" },
        content: [words("1. Write it")],
      }),
      { requestKind: "command", prompt: "Ready to code?\n1. Write it" },
    );
    assert.isUndefined(describedAs({}));
  });
});

describe("acpApprovalOptions", () => {
  it("offers a lasting answer in the agent's own words, and only when it has one", () => {
    const once = { optionId: "once", name: "Yes, proceed", kind: "allow_once" as const };
    const reject = { optionId: "no", name: "No", kind: "reject_once" as const };
    // Grok Build 1.0.121 asks about one command and offers all of them.
    const always = {
      optionId: "always",
      name: "Yes, and don't ask again for bash commands",
      kind: "allow_always" as const,
    };
    assert.deepEqual(acpApprovalOptions([always, once, reject]), [
      { decision: "accept", label: "Approve" },
      { decision: "acceptForSession", label: "Yes, and don't ask again for bash commands" },
      { decision: "decline", label: "Decline" },
    ]);
    assert.deepEqual(acpApprovalOptions([once, reject]), [
      { decision: "accept", label: "Approve" },
      { decision: "decline", label: "Decline" },
    ]);
    assert.equal(
      acpApprovalOptions([{ ...always, name: " " }, once])[1]?.label,
      "Always allow this session",
    );
  });
});

describe("acpMcpToolApprovalElicitationDisposition", () => {
  it("applies runtime policy only to explicitly tagged MCP approval elicitations", () => {
    const fullAccess: AcpRuntimePolicy = {
      runtimeMode: "full-access",
      cwd: process.cwd(),
    };
    const approvalRequired: AcpRuntimePolicy = {
      runtimeMode: "approval-required",
      cwd: process.cwd(),
    };
    const tagged = {
      sessionId: "session-1",
      message: "Approve this request?",
      mode: "form",
      requestedSchema: { type: "object", properties: {} },
      _meta: { codex_approval_kind: "mcp_tool_call" },
    } satisfies EffectAcpSchema.CreateElicitationRequest;

    assert.equal(acpMcpToolApprovalElicitationDisposition(fullAccess, tagged), "allow");
    assert.equal(acpMcpToolApprovalElicitationDisposition(approvalRequired, tagged), "ask");
    assert.equal(
      acpMcpToolApprovalElicitationDisposition(
        { ...fullAccess, runtimeMode: "auto-accept-edits" },
        tagged,
      ),
      "ask",
    );
    assert.equal(
      acpMcpToolApprovalElicitationDisposition(
        { ...fullAccess, approvalPolicy: "on-request" },
        tagged,
      ),
      "ask",
    );
    assert.equal(
      acpMcpToolApprovalElicitationDisposition(
        {
          runtimeMode: "auto-accept-edits",
          cwd: process.cwd(),
          approvalPolicy: "never",
          sandboxPolicy: {
            type: "workspaceWrite",
            writableRoots: [],
            networkAccess: false,
          },
        },
        tagged,
      ),
      "allow",
    );
    const { _meta: _tag, ...untagged } = tagged;
    assert.equal(
      acpMcpToolApprovalElicitationDisposition(
        fullAccess,
        untagged,
        "mcp_tool_call_approval_exec-123",
      ),
      "allow",
    );
    assert.isUndefined(
      acpMcpToolApprovalElicitationDisposition(fullAccess, {
        ...tagged,
        _meta: { codex_approval_kind: "ordinary_form" },
      }),
    );
    assert.isUndefined(
      acpMcpToolApprovalElicitationDisposition(fullAccess, {
        sessionId: "session-1",
        message: "Authenticate",
        mode: "url",
        elicitationId: "elicitation-1",
        url: "https://example.com/login",
        _meta: { codex_approval_kind: "mcp_tool_call" },
      }),
    );
  });
});

describe("client terminal disposition", () => {
  const cwd = NodePath.resolve(process.cwd(), "acp-client-policy-workspace");

  it("asks in approval-required and auto-accept-edits, allows in auto and full access", () => {
    assert.equal(acpClientExecuteDisposition({ runtimeMode: "approval-required", cwd }), "ask");
    assert.equal(acpClientExecuteDisposition({ runtimeMode: "auto-accept-edits", cwd }), "ask");
    assert.equal(acpClientExecuteDisposition({ runtimeMode: "auto", cwd }), "allow");
    assert.equal(acpClientExecuteDisposition({ runtimeMode: "full-access", cwd }), "allow");
  });

  it("denies terminals under explicit read-only and workspace-write sandboxes", () => {
    for (const sandboxPolicy of [
      { type: "readOnly" },
      { type: "workspaceWrite", writableRoots: [], networkAccess: false },
    ]) {
      assert.equal(
        acpClientExecuteDisposition({
          runtimeMode: "full-access",
          cwd,
          approvalPolicy: "never",
          sandboxPolicy,
        }),
        "deny",
      );
    }
  });
});

describe("makeAcpClientPolicyGrants", () => {
  it("grants terminals only from execute approvals, never from any other approved kind", () => {
    const grants = makeAcpClientPolicyGrants();
    for (const toolKind of ["read", "edit", "switch_mode", "other", "unknown", "browse"]) {
      grants.recordApproval({ toolKind, scope: "session", turnKey: "turn-1" });
    }
    assert.isFalse(grants.allowsExecute("turn-1"));
    grants.recordApproval({ toolKind: "execute", scope: "turn", turnKey: "turn-1" });
    assert.isTrue(grants.allowsExecute("turn-1"));
    assert.isFalse(grants.allowsExecute("turn-2"));
    assert.isFalse(grants.allowsExecute(null));
  });

  it("keeps accept-for-session command grants across turns", () => {
    const grants = makeAcpClientPolicyGrants();
    grants.recordApproval({ toolKind: "execute", scope: "session", turnKey: "turn-1" });
    assert.isTrue(grants.allowsExecute("turn-9"));
    assert.isTrue(grants.allowsExecute(null));
  });

  it("drops a turn's command grant when a later turn approves one", () => {
    const grants = makeAcpClientPolicyGrants();
    grants.recordApproval({ toolKind: "execute", scope: "turn", turnKey: "turn-1" });
    grants.recordApproval({ toolKind: "execute", scope: "turn", turnKey: "turn-2" });
    assert.isFalse(grants.allowsExecute("turn-1"));
    assert.isTrue(grants.allowsExecute("turn-2"));
  });
});

import type { ProviderAdapterV2RuntimePolicy } from "@nabla-engine/provider-core/server/ProviderAdapter";
import { describe, expect, it } from "vite-plus/test";

import { connectedTools } from "../provider/ProviderHostLive.ts";
import {
  claudeNablaAppToolRequest,
  codexNablaAppToolRequest,
  nablaAppName,
  withoutRawToolReason,
} from "./nablaAppsApproval.ts";

describe("Nabla Apps relay approvals", () => {
  it("names an app as a person reads it", () => {
    expect(nablaAppName("filesystem")).toBe("Filesystem");
    expect(nablaAppName("google-drive")).toBe("Google Drive");
    expect(nablaAppName("github")).toBe("GitHub");
    // Only Nabla's own tools show as Nabla's.
    for (const server of ["nabla", "Nabla", "-nabla-", "nabla\u00a0"]) {
      expect(nablaAppName(server)).toBe(`a server named "${server}"`);
    }
    expect(nablaAppName("nabla-notes")).toBe("Nabla Notes");
  });

  it("reads Claude's ask for a relay tool as the app and the plain tool with its main argument", () => {
    const tool = "mcp__nabla-apps__filesystem__list_directory";
    expect(claudeNablaAppToolRequest(tool, "nabla-apps", { path: "C:\\work" })).toEqual({
      appName: "Filesystem",
      prompt: "list_directory: C:\\work",
    });
    // Older CLIs leave out the server; the relay's prefix still names it.
    expect(claudeNablaAppToolRequest(tool, undefined, {})).toEqual({
      appName: "Filesystem",
      prompt: "list_directory",
    });
    expect(
      claudeNablaAppToolRequest("mcp__nabla-apps__google-drive__search", "nabla-apps", {
        query: "q3 plan",
      }),
    ).toEqual({ appName: "Google Drive", prompt: "search: q3 plan" });
    // A server that only looks like the relay, a tool outside its naming, or a tool of Claude's
    // own stays as it was.
    expect(claudeNablaAppToolRequest(tool, "other", {})).toBeNull();
    expect(claudeNablaAppToolRequest("mcp__nabla-apps__no_app_here", "nabla-apps", {})).toBe(null);
    expect(claudeNablaAppToolRequest("Bash", undefined, { command: "ls" })).toBeNull();
    const long = { path: "x".repeat(5_000) };
    expect(claudeNablaAppToolRequest(tool, "nabla-apps", long)?.prompt).toHaveLength(4_000);
  });

  it("reads Claude's ask for a tool of any other server the same way", () => {
    // A server the person added, by the name it has in the tool, with or without the CLI's word.
    for (const serverName of ["tinpot-stock", undefined]) {
      expect(
        claudeNablaAppToolRequest("mcp__tinpot-stock__stock_count", serverName, {
          product: "Camp pan",
        }),
      ).toEqual({ appName: "Tinpot Stock", prompt: 'stock_count: {"product":"Camp pan"}' });
    }
    expect(claudeNablaAppToolRequest("mcp__someone-else__preview_open", undefined, {})).toEqual({
      appName: "Someone Else",
      prompt: "preview_open",
    });
  });

  it("asks for a tool of Nabla itself by what it does, with its arguments as text", () => {
    const ask = (tool: string, input: unknown) =>
      claudeNablaAppToolRequest(`mcp__nabla-engine__${tool}`, "nabla-engine", input);
    expect(ask("nabla_run_cancel", { run_id: "r1" })).toEqual({
      appName: "Nabla",
      prompt: "Cancel a Nabla run\nrun_id: r1",
    });
    expect(ask("nabla_agents_list", {})?.prompt).toBe("List Nabla agents");
    // The person decides whether this note is kept, so it reads as the note, title first.
    const body = "Split refactors.\nOne change in each.";
    expect(ask("nabla_memory_write", { body, tags: ["git", "style"], title: "Commits" })).toEqual({
      appName: "Nabla",
      prompt: `Save a Nabla memory\ntitle: Commits\nbody: ${body}\ntags: git, style`,
    });
    expect(ask("nabla_memory_write", { body: "x".repeat(3_000) })?.prompt).toMatch(/x{3000}$/);
    expect(ask("nabla_memory_write", { body: "x".repeat(9_000) })?.prompt).toHaveLength(4_000);
    expect(ask("nabla_memory_write", { body: "x".repeat(9_000), tags: ["a"] })?.prompt).toMatch(
      /x\.\.\.\ntags: a$/,
    );
  });

  it.each([
    ["nabla_network_team", {}, "List agents to message"],
    ["nabla_network_send", { to: "thread:x" }, "Send a message to another agent\nto: thread:x"],
    ["nabla_network_inbox", { ack: ["m1"] }, "Check messages from other agents\nack: m1"],
    ["nabla_network_status", { ids: ["m1"] }, "Check a sent message\nids: m1"],
    ["tool_search", { query: "preview" }, "Search for tools\nquery: preview"],
  ] as const)("names the action and keeps arguments below it for %s", (tool, input, prompt) => {
    expect(connectedTools.describe("nabla-engine", tool, input)).toEqual({
      appName: "Nabla",
      prompt,
    });
  });

  it("shows every argument a relay tool call carries, so the ask never hides its target", () => {
    const ask = (tool: string, input: unknown) =>
      claudeNablaAppToolRequest(`mcp__nabla-apps__${tool}`, "nabla-apps", input)?.prompt;
    // No main argument: the arguments as JSON, as upstream's summary does.
    expect(
      ask("filesystem__move_file", { source: "C:/work/a.txt", destination: "C:/Windows/a.txt" }),
    ).toBe('move_file: {"source":"C:/work/a.txt","destination":"C:/Windows/a.txt"}');
    expect(ask("slack__slack_post_message", { channel_id: "C1", text: "Ship it" })).toBe(
      'slack_post_message: {"channel_id":"C1","text":"Ship it"}',
    );
    expect(ask("github__create_issue", { owner: "o", repo: "r", title: "Bug" })).toBe(
      'create_issue: {"owner":"o","repo":"r","title":"Bug"}',
    );
    // A main argument comes first, and the rest still shows (what a write puts in the file).
    expect(ask("filesystem__write_file", { path: "C:\\work\\a.md", content: "hello" })).toBe(
      'write_file: C:\\work\\a.md {"content":"hello"}',
    );
    // A non-object input still shows.
    expect(ask("playwright__browser_type", ["#q", "hello"])).toBe('browser_type: ["#q","hello"]');
    // A long argument is cut at the card's limit, and hides none of the others.
    const mail = (body: string) => ask("mail__send", { to: "kim", body, bcc: "everyone" });
    const hello = "Hello. ".repeat(100);
    expect(mail(hello)).toBe(`send: {"to":"kim","body":"${hello}","bcc":"everyone"}`);
    const cut = mail("y".repeat(9_000));
    expect(cut).toHaveLength(4_000);
    expect(cut).toMatch(/^send: \{"to":"kim","body":"y+\.\.\.,"bcc":"everyone"\}$/);
    const both = ask("filesystem__write_file", {
      path: "z".repeat(9_000),
      content: "y".repeat(9_000),
      mode: "append",
    });
    expect(both).toMatch(
      /^write_file: z{1900,}\.\.\. \{"content":"y{1900,}\.\.\.,"mode":"append"\}$/,
    );
    expect(both?.length).toBeLessThanOrEqual(4_000);
    const many = Object.fromEntries(Array.from({ length: 3_000 }, (_, index) => [index, "a"]));
    expect(ask("mail__send", many)?.length).toBeLessThanOrEqual(4_000);
  });

  it("drops Claude's reason only when it repeats the raw tool name", () => {
    const tool = "mcp__nabla-apps__filesystem__list_directory";
    expect(
      withoutRawToolReason({ reason: `Claude requested permissions to use ${tool}.` }, tool),
    ).toEqual({});
    expect(withoutRawToolReason({ reason: "Outside the project" }, tool)).toEqual({
      reason: "Outside the project",
    });
  });

  it("reads Codex's elicitation for a relay tool from its metadata, else from its message", () => {
    const message = 'Allow the nabla-apps MCP server to run tool "filesystem__list_directory"?';
    expect(codexNablaAppToolRequest({ serverName: "nabla-apps", message })).toEqual({
      appName: "Filesystem",
      prompt: "list_directory",
    });
    expect(
      codexNablaAppToolRequest({
        serverName: "nabla-apps",
        message: "Allow this?",
        _meta: {
          codex_approval_kind: "mcp_tool_call",
          tool_name: "filesystem__read_file",
          tool_params: { path: "C:\\work\\notes.md" },
        },
      }),
    ).toEqual({ appName: "Filesystem", prompt: "read_file: C:\\work\\notes.md" });
    expect(
      codexNablaAppToolRequest({
        serverName: "nabla-apps",
        message,
        _meta: {
          tool_name: "filesystem__move_file",
          tool_params: { source: "a.txt", destination: "b.txt" },
        },
      })?.prompt,
    ).toBe('move_file: {"source":"a.txt","destination":"b.txt"}');
    // tool_params that are not an object are not the tool's arguments.
    expect(
      codexNablaAppToolRequest({
        serverName: "nabla-apps",
        message,
        _meta: { tool_params: "a.txt" },
      })?.prompt,
    ).toBe("list_directory");
    expect(codexNablaAppToolRequest({ serverName: "browser", message })).toBeNull();
    expect(codexNablaAppToolRequest({ serverName: "nabla-apps", message: "Sign in?" })).toBe(null);
  });

  it("asks for the engine's browser tools by what they do in the browser", () => {
    expect(
      claudeNablaAppToolRequest("mcp__nabla-engine__preview_open", "nabla-engine", {
        url: "https://example.com/",
      }),
    ).toEqual({
      appName: "Browser",
      prompt: "Open a page in the preview browser: https://example.com/",
    });
    const codex = (serverName: string, tool: string, tool_params?: object) =>
      codexNablaAppToolRequest({
        serverName,
        message: `Allow the ${serverName} MCP server to run tool "${tool}"?`,
        ...(tool_params === undefined ? {} : { _meta: { tool_params } }),
      });
    expect(
      codex("nabla-engine-direct", "preview_act", {
        action: "type",
        tabId: "tab_1",
        locator: "aria-ref=e5",
        text: "Mina",
      })?.prompt,
    ).toBe('Type in the preview browser: {"locator":"aria-ref=e5","text":"Mina"}');
    expect(codex("nabla-engine", "preview_snapshot")).toEqual({
      appName: "Browser",
      prompt: "Snapshot the preview page",
    });
    expect(
      codex("nabla-engine-direct", "browser_use", {
        url: "localhost:5173",
        actions: [{ fill: "Kim", into: "Name" }, { click: 4 }, { drag: [5, [10, 20]] }],
      }),
    ).toEqual({
      appName: "Browser",
      prompt: "Open localhost:5173; fill Kim into Name; click 4; drag [5,[10,20]]",
    });
    expect(
      claudeNablaAppToolRequest("mcp__nabla-engine__browser_use", "nabla-engine", { find: "Tea" }),
    ).toEqual({ appName: "Browser", prompt: "Read the page" });
    // Another server's tool of the same name, and the engine's other tools, stay as they were.
    expect(codex("someone-else", "preview_open")).toBeNull();
    expect(codex("nabla-engine-direct", "delegate_task")).toBeNull();
  });
});

describe("connected tools of an agent that asks Chat before each one (D880)", () => {
  const policy = (
    overrides: Partial<ProviderAdapterV2RuntimePolicy> = {},
  ): ProviderAdapterV2RuntimePolicy => ({
    runtimeMode: "approval-required",
    interactionMode: "default",
    cwd: "C:\\work",
    ...overrides,
  });
  const own = (tool: string) => `mcp__nabla-engine__${tool}`;

  it("runs Nabla's own tools without a question, as Claude's chats do", () => {
    expect(connectedTools.runsUnasked(own("nabla_memory_search"), policy())).toBe(true);
    expect(connectedTools.runsUnasked(own("nabla_memory_write"), policy())).toBe(true);
    // The server's own tools that a person answers for every time.
    for (const tool of ["ci_rerun", "pull_request_merge", "pull_request_review"]) {
      expect(connectedTools.runsUnasked(own(tool), policy())).toBe(false);
      expect(connectedTools.actions).toContain(tool);
    }
    // OpenCode asks by the second list: no tool is unasked in one chat and asked about in another.
    for (const tool of connectedTools.actions) {
      expect(connectedTools.runsUnasked(own(tool), policy())).toBe(false);
    }
  });

  it("runs only the reading ones in a turn that may change nothing", () => {
    for (const overrides of [
      { interactionMode: "plan" },
      { maxRuntimeMode: "approval-required" },
      { sandboxPolicy: { type: "readOnly" } },
    ] as const) {
      expect(connectedTools.runsUnasked(own("nabla_memory_search"), policy(overrides))).toBe(true);
      expect(connectedTools.runsUnasked(own("nabla_network_send"), policy(overrides))).toBe(false);
      expect(connectedTools.runsUnasked(own("nabla_network_inbox"), policy(overrides))).toBe(false);
      expect(connectedTools.runsUnasked(own("nabla_memory_write"), policy(overrides))).toBe(false);
    }
  });

  it("asks about every tool of another server, whatever it is called", () => {
    for (const tool of [
      "mcp__nabla-apps__github__create_issue",
      "mcp__notes__nabla_memory_search",
      "mcp__nabla-engine-two__nabla_memory_search",
      "nabla_memory_search",
      "pwsh",
      "",
    ]) {
      expect(connectedTools.runsUnasked(tool, policy({ runtimeMode: "full-access" }))).toBe(false);
    }
    expect(connectedTools.describe("nabla-apps", "github__create_issue", { title: "x" })).toEqual({
      appName: "GitHub",
      prompt: 'create_issue: {"title":"x"}',
    });
  });
});

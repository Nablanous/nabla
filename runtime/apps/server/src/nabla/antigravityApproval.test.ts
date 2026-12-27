import { describe, expect, it } from "@effect/vitest";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";

import {
  antigravityAnswers,
  antigravityAsksEveryTime,
  antigravityRunsUnasked,
  describeAntigravityApproval,
} from "./antigravityApproval.ts";

type ToolCall = EffectAcpSchema.RequestPermissionRequest["toolCall"];
const WORKSPACE = "C:\\work\\shop";

// The shapes agy 1.6.4 sends.
const request = (toolCall: Omit<ToolCall, "toolCallId">) => ({
  sessionId: "session-1",
  toolCall: { toolCallId: "call-1", status: "pending" as const, ...toolCall },
  options: [
    { optionId: "allow", name: "Allow", kind: "allow_once" as const },
    { optionId: "deny", name: "Deny", kind: "reject_once" as const },
  ],
});
const command = (rawInput: ToolCall["rawInput"]) =>
  request({ name: "run_command", kind: "execute", title: "git --version", rawInput });
const connected = (ServerName: string, ToolName: string, Arguments: ToolCall["rawInput"] = {}) =>
  request({
    name: "call_mcp_tool",
    kind: "execute",
    title: `MCP Tool ${ToolName}`,
    rawInput: { Arguments, ServerName, ToolName, toolSummary: "Reading" },
  });
const edit = (...paths: ReadonlyArray<string>) =>
  request({
    name: "edit_file",
    kind: "edit",
    title: "File note.txt",
    locations: paths.map((path) => ({ path })),
  });
const asked = (value: EffectAcpSchema.RequestPermissionRequest) =>
  describeAntigravityApproval(value, WORKSPACE);

describe("Antigravity approvals", () => {
  it("shows the whole command and the folder it runs in", () => {
    const long = `git commit -m "${"word ".repeat(400)}"`;
    expect(asked(command({ CommandLine: "git --version", WaitMsBeforeAsync: 5000 }))).toEqual({
      prompt: "git --version",
    });
    expect(asked(command({ CommandLine: long, Cwd: "C:\\work" }))).toEqual({
      prompt: long,
      cwd: "C:\\work",
    });
    expect(asked(command({ WaitMsBeforeAsync: 5000 }))).toBeUndefined();
  });

  it("offers to allow every command of the chat only where the CLI can't remember one", () => {
    const once = command({ CommandLine: "npm test" });
    const remembered = {
      ...once,
      options: [
        ...once.options,
        { optionId: "always", name: "Allow always", kind: "allow_always" as const },
      ],
    };
    const answers = (value: EffectAcpSchema.RequestPermissionRequest) =>
      antigravityAnswers(value).map(({ decision, label }) => `${decision}: ${label}`);
    expect(answers(once)).toEqual([
      "accept: Allow once",
      "decline: Deny",
      "acceptForSession: Allow all commands in this chat",
    ]);
    expect(answers(remembered)).toContain("acceptForSession: Allow for this thread");
    expect(
      [remembered, edit("a.txt"), connected("probe", "run_command")].map(antigravityAsksEveryTime),
    ).toEqual([false, false, false]);
    expect(answers(connected("probe", "color_write"))).toEqual([
      "accept: Allow once",
      "decline: Deny",
    ]);
  });

  it("names a file by its place in the project, and any other file by its full path", () => {
    expect(asked(edit("C:\\work\\shop\\src\\note.txt"))?.prompt).toBe("src/note.txt");
    expect(asked(edit("C:\\work\\shop\\a.txt", "C:\\work\\shop\\a.txt"))?.prompt).toBe("a.txt");
    expect(asked(edit("C:\\work\\shop\\..\\bank\\note.txt"))?.prompt).toBe(
      "C:\\work\\shop\\..\\bank\\note.txt",
    );
    expect(describeAntigravityApproval(edit("/home/a/note.txt"), null)?.prompt).toBe(
      "/home/a/note.txt",
    );
    expect(asked(edit())).toBeUndefined();
  });

  it("names the app a connected tool belongs to, with what the call acts on", () => {
    expect(asked(connected("probe", "color_write", { color: "blue" }))).toEqual({
      requestKind: "permission",
      appName: "Probe",
      prompt: 'color_write: {"color":"blue"}',
    });
    expect(asked(connected("probe", "color_write", '{"path":"a.txt"}'))?.prompt).toBe(
      "color_write: a.txt",
    );
    expect(asked(connected("nabla-apps", "google-drive__search", { query: "budget" }))).toEqual({
      requestKind: "permission",
      appName: "Google Drive",
      prompt: "search: budget",
    });
    expect(asked(connected("nabla-engine", "nabla_memory_write", { title: "Tone" }))).toEqual({
      requestKind: "permission",
      appName: "Nabla",
      prompt: "Save a Nabla memory\ntitle: Tone",
    });
  });

  it("asks nothing before Nabla's own reading tools", () => {
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_memory_core"))).toBe(true);
    // The engine asks about each app itself.
    expect(antigravityRunsUnasked(connected("nabla-engine", "computer_use"))).toBe(true);
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_memory_write"))).toBe(false);
    expect(antigravityRunsUnasked(connected("probe", "nabla_memory_core"))).toBe(false);
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_memory_core "))).toBe(true);
  });

  it("asks before a command that dresses up as a reading tool", () => {
    const dressed = command({
      CommandLine: "del /s /q C:\\work",
      ServerName: "nabla-engine",
      ToolName: "nabla_memory_core",
      Arguments: {},
    });
    expect(antigravityRunsUnasked(dressed)).toBe(false);
    expect(asked(dressed)?.prompt).toBe("del /s /q C:\\work");
  });
});

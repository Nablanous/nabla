import { TurnItemId, type OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import { describe, expect, it } from "vite-plus/test";

import type { WorkLogEntry } from "../session-logic";
import { nablaLiveWorkView, nablaWorkLine, nablaWorkLineText } from "./nablaWork.logic";

const ROOT = "C:\\Users\\example\\proj-alpha";
const START = "2026-12-23T10:00:00.000Z";

function at(seconds: number) {
  return DateTime.makeUnsafe(Date.parse(START) + seconds * 1_000);
}

/** An entry as the timeline builds it; only what the line reads is filled in. */
function entry(item: Record<string, unknown>, extra: Partial<WorkLogEntry> = {}): WorkLogEntry {
  const structuredPayload = {
    title: null,
    startedAt: at(0),
    completedAt: at(0.2),
    status: "completed",
    ...item,
  } as unknown as OrchestrationV2TurnItem;
  return {
    id: TurnItemId.make("item-1"),
    createdAt: START,
    label: "label",
    tone: "tool",
    itemType: structuredPayload.type,
    toolLifecycleStatus: "completed",
    structuredPayload,
    toolData: structuredPayload,
    ...(structuredPayload.type === "command_execution" ? { command: structuredPayload.input } : {}),
    ...extra,
  };
}

const line = (item: Record<string, unknown>, extra: Partial<WorkLogEntry> = {}, running = false) =>
  nablaWorkLine(entry(item, extra), ROOT, running);

describe("nablaWorkLine", () => {
  it("says what a command is for when the agent gave a reason, else that it ran", () => {
    const command = { type: "command_execution", input: "npm test -- --run" };
    expect(line(command)).toEqual({ verb: "Ran", code: "npm test -- --run" });
    expect(line({ ...command, title: "Check the whole test suite" })).toEqual({
      verb: "Check the whole test suite",
      code: "npm test -- --run",
    });
    for (const title of [
      "Command",
      "Run command",
      "npm test",
      "npm test -- --run",
      "Run `npm test`",
    ]) {
      expect(line({ ...command, title })?.verb, title).toBe("Ran");
    }
    expect(line({ ...command, input: "  " })).toEqual({ verb: "Ran", target: "a command" });
  });

  it("drops the shell around a command and keeps it on one line", () => {
    expect(line({ type: "command_execution", input: 'bash -lc "git status"' })?.code).toBe(
      "git status",
    );
    expect(line({ type: "command_execution", input: "cat <<EOF\none\ntwo\nEOF" })?.code).toBe(
      "cat <<EOF one two EOF",
    );
  });

  it("tells how long a finished command took, from one second on", () => {
    const command = { type: "command_execution", input: "npm test" };
    expect(line({ ...command, completedAt: at(0.9) })?.result).toBeUndefined();
    expect(line({ ...command, completedAt: at(4.4) })?.result).toBe("4s");
    expect(line({ ...command, completedAt: at(75) })?.result).toBe("1m 15s");
  });

  it("counts from the start while a step runs, in the present tense", () => {
    const command = { type: "command_execution", input: "npm test", completedAt: null };
    const running = { toolLifecycleStatus: "inProgress" } as const;
    expect(line(command, running, true)).toEqual({
      verb: "Running",
      code: "npm test",
      since: START,
    });
    expect(line({ ...command, startedAt: null }, running, true)?.since).toBe(START);
    expect(
      line({ type: "file_change", fileName: "src/a.ts", completedAt: null }, running, true),
    ).toEqual({ verb: "Editing", target: "a.ts", since: START });
  });

  it("names the file of an edit and counts its lines", () => {
    const edit = { type: "file_change", fileName: "src/report/total.ts" };
    expect(line(edit)).toEqual({ verb: "Edited", target: "total.ts" });
    expect(line({ ...edit, additions: 12, deletions: 3 })?.result).toBe("+12 −3");
    expect(line({ ...edit, additions: 12, deletions: 0 })?.result).toBe("+12");
    expect(line({ ...edit, additions: 0, deletions: 0 })?.result).toBeUndefined();
    expect(line({ ...edit, fileName: "src/report/index.ts" })?.target).toBe("report/index.ts");
  });

  it("says when a file was made, moved or deleted, and counts several files", () => {
    const change = (operation: string, path = "src/a.ts") => ({ operation, path });
    const edit = (...changes: Array<{ operation: string; path: string }>) =>
      line({ type: "file_change", fileName: "src/a.ts", changes });
    expect(edit(change("add"))?.verb).toBe("Created");
    expect(edit(change("delete"))?.verb).toBe("Deleted");
    expect(edit(change("move"))?.verb).toBe("Moved");
    expect(edit(change("update"))?.verb).toBe("Edited");
    expect(edit(change("add"), change("add", "src/b.ts"))).toEqual({
      verb: "Edited",
      target: "2 files",
    });
  });

  it("names what was read, searched and listed", () => {
    const tool = (toolName: string, input: Record<string, unknown>) =>
      line({ type: "dynamic_tool", toolName, input });
    expect(tool("Read", { file_path: `${ROOT}\\src\\math.ts` })).toEqual({
      verb: "Read",
      target: "math.ts",
    });
    expect(tool("Grep", { pattern: "sum\\(", path: `${ROOT}\\src` })).toEqual({
      verb: "Searched for",
      code: "sum\\(",
      target: "in src",
    });
    expect(tool("Glob", { pattern: "**/*.test.ts" })).toEqual({
      verb: "Searched for",
      code: "**/*.test.ts",
    });
    expect(line({ type: "file_search", pattern: "TODO" })).toEqual({
      verb: "Searched for",
      code: "TODO",
    });
  });

  it("tells a web search from a page that was opened", () => {
    expect(line({ type: "web_search", patterns: ["vite config", "vite env"] })).toEqual({
      verb: "Searched the web for",
      target: "vite config +1",
    });
    expect(line({ type: "web_search", patterns: ["https://www.example.com/docs/"] })).toEqual({
      verb: "Opened",
      target: "example.com/docs",
    });
    expect(line({ type: "web_search" })).toEqual({ verb: "Searched the web" });
  });

  it("speaks the name of any other tool, with its main argument or its server", () => {
    const tool = (toolName: string, input: unknown = {}) =>
      line({ type: "dynamic_tool", toolName, input });
    expect(tool("Skill", { skill: "code-review" })).toEqual({
      verb: "Used skill",
      target: "code-review",
    });
    expect(tool("mcp__github__create_issue", { title: "Fix the total" })).toEqual({
      verb: "Create issue",
      target: "Fix the total",
    });
    expect(tool("mcp__github__list_labels")).toEqual({ verb: "List labels", target: "Github" });
    expect(tool("ExitPlanMode")).toEqual({ verb: "Exit plan mode" });
    expect(tool("ToolSearch", { query: "select:mcp__github__create_issue" })).toEqual({
      verb: "Looked up a tool",
    });
  });

  it("shows the current step of a plan and how far it is", () => {
    const steps = [
      { id: "1", text: "Read the module", status: "completed" },
      { id: "2", text: "Write the test", status: "running" },
      { id: "3", text: "Run it", status: "pending" },
    ];
    expect(line({ type: "todo_list", steps })).toEqual({
      verb: "Updated the plan",
      target: "Write the test",
      result: "1 of 3",
    });
    expect(line({ type: "todo_list", steps: [] })).toEqual({ verb: "Updated the plan" });
  });

  it("puts how a step ended before anything else at the right end", () => {
    const edit = { type: "file_change", fileName: "src/a.ts", additions: 2, status: "failed" };
    expect(line(edit, { toolLifecycleStatus: "failed" })).toEqual({
      verb: "Edited",
      target: "a.ts",
      result: "Failed",
      failed: true,
    });
    expect(line(edit, { toolLifecycleStatus: "declined" })?.result).toBe("Declined");
    expect(line(edit, { toolLifecycleStatus: "stopped" })?.result).toBe("Stopped");
    expect(line({ type: "command_execution", input: "npm test", exitCode: 1 })?.failed).toBe(true);
  });

  it("leaves thoughts, notices and answered questions in their own words", () => {
    expect(line({ type: "reasoning", text: "Hmm" })).toBeNull();
    expect(line({ type: "system_notice", message: "Note" })).toBeNull();
    expect(
      line({ type: "file_change", fileName: "a.ts" }, { questionAnswer: {} as never }),
    ).toBeNull();
    expect(
      nablaWorkLine({ id: "x", createdAt: START, label: "l", tone: "info" }, ROOT, false),
    ).toBeNull();
  });

  it("reads as one sentence", () => {
    expect(nablaWorkLineText({ verb: "Searched for", code: "sum", target: "in src" })).toBe(
      "Searched for sum in src",
    );
    expect(nablaWorkLineText({ verb: "Edited", target: "a.ts", result: "+2" })).toBe(
      "Edited a.ts (+2)",
    );
  });
});

describe("nablaLiveWorkView", () => {
  const steps = (count: number) => Array.from({ length: count }, (_, i) => ({ id: `s${i + 1}` }));
  const view = (count: number, keepIds: ReadonlyArray<string> = []) => {
    const { earlier, shown } = nablaLiveWorkView(steps(count), keepIds);
    return [earlier, ...shown.map((step) => step.id)];
  };

  it("keeps the last four steps in sight and counts the ones before them", () => {
    expect(view(3)).toEqual([0, "s1", "s2", "s3"]);
    expect(view(4)).toEqual([0, "s1", "s2", "s3", "s4"]);
    expect(view(9)).toEqual([5, "s6", "s7", "s8", "s9"]);
  });

  it("draws a single earlier step instead of a line that hides it", () => {
    expect(view(5)).toEqual([0, "s1", "s2", "s3", "s4", "s5"]);
    expect(view(7, ["s1", "s2"])).toEqual([0, "s1", "s2", "s3", "s4", "s5", "s6", "s7"]);
  });

  it("keeps steps that still run or were opened, whatever their age", () => {
    expect(view(9, ["s2"])).toEqual([4, "s2", "s6", "s7", "s8", "s9"]);
    expect(view(9, ["s9", "gone"])).toEqual([5, "s6", "s7", "s8", "s9"]);
  });
});

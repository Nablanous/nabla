import { describe, expect, it } from "vite-plus/test";

import { summarizeEngineToolCalls, type EngineToolSummaryCall } from "./engineToolSummary.ts";

function completed(input: unknown, output?: unknown): EngineToolSummaryCall {
  return { input, output, outcome: "completed" };
}

describe("summarizeEngineToolCalls", () => {
  it("labels problem reports without claiming they were sent", () => {
    expect(summarizeEngineToolCalls("nabla-report-problem", [completed({})]).label).toBe(
      "Reported 1 Nabla problem",
    );
    expect(summarizeEngineToolCalls("nabla-reports-list", [completed({})]).label).toBe(
      "Listed problem reports 1 time",
    );
    expect(summarizeEngineToolCalls("nabla-report-read", [completed({})]).label).toBe(
      "Read 1 problem report",
    );
    expect(summarizeEngineToolCalls("nabla-report-update", [completed({})]).label).toBe(
      "Updated 1 problem report",
    );
  });

  it("counts distinct saved skills separately from lookups", () => {
    const save = completed({ id: "review" });
    expect(summarizeEngineToolCalls("nabla-skills-save", [save, save]).label).toBe(
      "Saved 1 Nabla skill",
    );
  });

  it.each([
    ["nabla-network-team", "Listed available agents 2 times"],
    ["nabla-network-send", "Sent 2 messages to other agents"],
    ["nabla-network-inbox", "Checked messages from other agents 2 times"],
    ["nabla-network-status", "Checked sent messages 2 times"],
    ["tool-search", "Searched for tools 2 times"],
  ] as const)("counts completed calls separately from failures for %s", (action, label) => {
    expect(
      summarizeEngineToolCalls(action, [
        completed({}),
        completed({}),
        { input: {}, output: undefined, outcome: "failed" },
      ]),
    ).toEqual({ label, failedCount: 1 });
  });

  it("distinguishes a project restore from a deletion and a replay from a save", () => {
    const deleted = completed({ id: "p1" });
    const restored = completed({ id: "p2", restore: true });
    expect(summarizeEngineToolCalls("nabla-org-project-delete", [deleted, restored]).label).toBe(
      "Deleted 1 project, restored 1 project",
    );
    expect(
      summarizeEngineToolCalls("nabla-org-project-save", [completed({}, { existing: true })]).label,
    ).toBe("Found 1 existing project");
    expect(
      summarizeEngineToolCalls("nabla-org-project-move", [
        completed({}, { threadId: "a", projectId: "b" }),
      ]).label,
    ).toBe("Moved 1 chat to a project");
  });

  it("distinguishes to-do changes from existing and refused replies", () => {
    const add = (state: string) =>
      summarizeEngineToolCalls("nabla-org-todo-add", [completed({}, { state })]);
    expect(add("added").label).toBe("Added 1 to-do");
    expect(add("existing").label).toBe("Found 1 existing to-do");
    expect(add("refused")).toEqual({ label: "Tried to add 1 to-do", failedCount: 0 });
  });

  it("says a chat carries on from the last one", () => {
    expect(summarizeEngineToolCalls("nabla-last-chat", [completed({})])).toEqual({
      label: "Continued the last chat",
      failedCount: 0,
    });
  });

  it("names the one Studio tool that ran, and counts several", () => {
    const label = (...calls: EngineToolSummaryCall[]) =>
      summarizeEngineToolCalls("nabla-tools-call", calls).label;
    const sorter = completed({ id: "sorter" }, { studioTool: "Ticket sorter" });
    const tagger = completed({ id: "tag", studioTool: "Tagger" }, "#issue");
    expect(label(sorter)).toBe("Ran Ticket sorter");
    expect(label(sorter, sorter)).toBe("Ran Ticket sorter");
    expect(label(tagger)).toBe("Ran Tagger");
    expect(label(sorter, tagger, tagger)).toBe("Ran 2 Studio tools");
    expect(label(completed({ id: "tag" }, "#issue"))).toBe("Ran 1 Studio tool");
    expect(label({ ...tagger, outcome: "failed" })).toBe("Tried to run Tagger");
  });

  it("reads provider result envelopes without treating JSON in the message as result data", () => {
    const result = { messageId: "message-1", threadId: "actual-thread" };
    const json = JSON.stringify(result);
    const outputs = [
      result,
      { structuredContent: result },
      [{ type: "text", text: json }],
      { content: [{ text: { text: json } }], isError: false },
      json,
    ];
    const calls = outputs.map((output) =>
      completed(
        {
          toolName: "engine_thread_send",
          args: { threadId: "input-thread", message: '{"threadId":"fake"}' },
        },
        output,
      ),
    );
    expect(summarizeEngineToolCalls("thread-send", calls).label).toBe("Sent 1 message to 1 thread");
    expect(
      summarizeEngineToolCalls("thread-send", [
        completed({ toolName: "engine_thread_send", args: { threadId: "input-thread" } }),
        completed({ threadId: "input-thread" }),
      ]).label,
    ).toBe("Sent 2 messages to 1 thread");
  });

  it("counts the pull requests batch link and unlink calls changed", () => {
    const urls = ["https://github.com/o/r/pull/1", "https://github.com/o/r/pull/1", "not-a-pr"];
    const links = completed({ urls }, { linkedCount: 1 });
    expect(summarizeEngineToolCalls("link-pr", [links, completed({ number: 3 })]).label).toBe(
      "Linked 2 pull requests",
    );
    expect(summarizeEngineToolCalls("link-pr", [completed({ urls }, {})]).label).toBe(
      "Linked pull requests",
    );
    const batch = completed({ states: ["merged"] }, { unlinkedCount: 2 });
    expect(summarizeEngineToolCalls("unlink-pr", [batch, completed({ number: 3 })]).label).toBe(
      "Unlinked 3 pull requests",
    );
    const uncounted = completed({ states: ["merged"] }, { isError: false });
    expect(summarizeEngineToolCalls("unlink-pr", [uncounted]).label).toBe("Unlinked pull requests");
  });

  it("names the one app that computer use worked in", () => {
    const paint = [completed({ app: "Paint" }), completed({ actions: [{ click: 4 }] })];
    expect(summarizeEngineToolCalls("computer", paint).label).toBe("Used Paint");
    expect(
      summarizeEngineToolCalls("computer", [
        completed({ app: "C:/Work/bin/Report.exe" }),
        completed({ app: "Report" }),
      ]).label,
    ).toBe("Used Report");
    expect(
      summarizeEngineToolCalls("computer", [...paint, completed({ app: "Excel" })]).label,
    ).toBe("Used apps 3 times");
  });

  it("excludes failed and unfinished sends even if the provider reports completed", () => {
    const calls: EngineToolSummaryCall[] = [
      completed({ threadId: "success" }, { messageId: "ok", threadId: "success" }),
      completed(
        { threadId: "failed" },
        { isError: true, structuredContent: { threadId: "failed" } },
      ),
      completed({ threadId: "failed" }, [
        { type: "text", text: JSON.stringify({ _tag: "OrchestratorMcpFailure" }) },
      ]),
      { input: { threadId: "cancelled" }, output: undefined, outcome: "unfinished" },
    ];
    expect(summarizeEngineToolCalls("thread-send", calls)).toEqual({
      label: "Sent 1 message to 1 thread",
      failedCount: 2,
    });
    expect(summarizeEngineToolCalls("thread-send", [calls[1]!])).toEqual({
      label: "Tried to send 1 message to 1 thread",
      failedCount: 1,
    });
  });

  it("does not confuse a child's failure or wait timeout with failure of the orchestration call", () => {
    const failedChild = { taskId: "task-1", status: "failed", summary: "command not found" };
    expect(
      summarizeEngineToolCalls("delegate", [
        completed({}, failedChild),
        completed({}, failedChild),
      ]),
    ).toEqual({
      label: "Delegated 1 task",
      failedCount: 0,
    });
    expect(
      summarizeEngineToolCalls(
        "task-status",
        Array.from({ length: 4 }, () => completed({ taskId: "task-1" }, failedChild)),
      ).label,
    ).toBe("Checked task status 4 times");
    expect(
      summarizeEngineToolCalls("thread-wait", [
        completed({ threadId: "thread-1" }, { threadId: "thread-1", timedOut: true }),
      ]),
    ).toEqual({
      label: "Waited on 1 thread",
      failedCount: 0,
    });
  });

  it("summarizes organization notices by total notice count outside Nabla", () => {
    expect(
      summarizeEngineToolCalls("nabla-org-notices", [
        completed({ count: 2 }, { notices: [{ id: "om_1" }, { id: "om_2" }] }),
      ]).label,
    ).toBe("Read 2 notices");
    expect(
      summarizeEngineToolCalls("nabla-org-notices", [completed({ count: 1 }, {})]).label,
    ).toBe("Read 1 notice");
  });
});

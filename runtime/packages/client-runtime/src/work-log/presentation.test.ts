import { describe, expect, it } from "vite-plus/test";

import { ThreadId, TurnItemId, type OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";

import {
  liveThoughtLine,
  resolveWorkEntryToolPresentation,
  toolItemForDisplay,
  type WorkLogPresentationEntry,
  workEntriesViewedImagePaths,
  workEntryIndicatesToolFailure,
  workEntryDisplayIndicatesToolFailure,
} from "./presentation.js";

function commandItem(
  fields: Partial<Extract<OrchestrationV2TurnItem, { type: "command_execution" }>> = {},
): OrchestrationV2TurnItem {
  return {
    id: TurnItemId.make("command"),
    threadId: ThreadId.make("thread"),
    runId: null,
    nodeId: null,
    providerThreadId: null,
    providerTurnId: null,
    nativeItemRef: null,
    parentItemId: null,
    ordinal: 1,
    status: "completed",
    title: null,
    startedAt: null,
    completedAt: null,
    updatedAt: DateTime.makeUnsafe("2026-09-08T00:00:00.000Z"),
    type: "command_execution",
    input: 'rg "command not found"',
    ...fields,
  };
}

describe("liveThoughtLine", () => {
  it("keeps link and image labels in a heading without consuming adjacent text", () => {
    expect(liveThoughtLine("**[Start](a)![image](b) and [finish](c)**\nNext line")).toBe(
      "Startimage and finish",
    );
  });

  it("preserves the remaining text when a target never closes", () => {
    const tail = "[partial](".repeat(10_000);
    expect(liveThoughtLine("[done](a) " + tail)).toBe("done " + tail);
  });
});

describe("workEntryIndicatesToolFailure", () => {
  const base = {
    id: "w1",
    createdAt: "2026-01-01T00:00:00.000Z",
    label: "Read",
  };

  it.each([
    [{ exitCode: 2 }, true],
    [{ output: "sh: missing-command: command not found" }, true],
    [{ output: `${"x".repeat(32_768)} command not found` }, false],
  ] as const)(
    "preserves command failure state after removing displayed output: %j",
    (fields, failed) => {
      const structuredPayload = commandItem(fields);
      const entry: WorkLogPresentationEntry = {
        ...base,
        tone: "tool",
        itemType: "command_execution",
        toolLifecycleStatus: "completed",
        structuredPayload,
      };
      expect(workEntryDisplayIndicatesToolFailure(entry)).toBe(failed);
      expect(JSON.stringify(toolItemForDisplay(structuredPayload))).not.toContain('"output":');
    },
  );

  it.each([
    "logs/app.log:12: Error: ENOENT: no such file or directory",
    "fixtures/ci.txt:3: Process exited with exit code 2",
  ])("trusts a zero exit code over failure text in the output and command: %s", (output) => {
    const entry: WorkLogPresentationEntry = {
      ...base,
      tone: "tool",
      itemType: "command_execution",
      toolLifecycleStatus: "completed",
      command: 'rg -n "ENOENT|exit code" logs fixtures',
      structuredPayload: commandItem({ output, exitCode: 0, outputIndicatesFailure: true }),
    };
    expect(workEntryIndicatesToolFailure(entry)).toBe(false);
    expect(workEntryDisplayIndicatesToolFailure(entry)).toBe(false);
  });

  it("ignores failure phrases in reasoning text", () => {
    const entry: WorkLogPresentationEntry = {
      ...base,
      label: "Thinking",
      tone: "thinking",
      itemType: "reasoning",
      toolLifecycleStatus: "completed",
      detail: "That exit code 2 is just from listing the deleted directory, which is expected.",
    };
    expect(workEntryIndicatesToolFailure(entry)).toBe(false);
    expect(workEntryDisplayIndicatesToolFailure(entry)).toBe(false);
  });

  it("does not treat error text in a command as rendered failure", () => {
    const entry = {
      ...base,
      label: "Ran command",
      tone: "tool",
      toolLifecycleStatus: "completed",
      command: 'rg "file not found"',
      detail: "Found 3 matches",
    } satisfies WorkLogPresentationEntry;

    expect(workEntryDisplayIndicatesToolFailure(entry)).toBe(false);

    expect(workEntryIndicatesToolFailure(entry)).toBe(true);
    expect(workEntryDisplayIndicatesToolFailure({ ...entry, detail: "File not found" })).toBe(true);
  });
});

describe("workEntriesViewedImagePaths", () => {
  it("shows an image once the read that opened it has ended well", () => {
    const read = (
      name: string,
      toolLifecycleStatus?: NonNullable<WorkLogPresentationEntry["toolLifecycleStatus"]>,
    ): WorkLogPresentationEntry => ({
      id: name,
      createdAt: "2026-12-25T00:00:00.000Z",
      label: `Read ${name}`,
      tone: "tool",
      itemType: "dynamic_tool",
      viewedImagePath: `/repo/${name}`,
      ...(toolLifecycleStatus === undefined ? {} : { toolLifecycleStatus }),
    });
    const shown = (...entries: WorkLogPresentationEntry[]) => workEntriesViewedImagePaths(entries);
    // The file may be written by a program that has not ended either.
    expect(
      shown(read("a.png", "inProgress"), read("b.png", "failed"), read("c.png", "stopped")),
    ).toEqual([]);
    expect(shown(read("a.png", "failed"), read("a.png", "completed"), read("old.png"))).toEqual([
      "/repo/a.png",
      "/repo/old.png",
    ]);
  });
});

describe("resolveWorkEntryToolPresentation", () => {
  it("shows returned MCP errors as failures even in the live activity row", () => {
    const entry: WorkLogPresentationEntry = {
      id: "clone",
      createdAt: "2026-09-19T00:00:00.000Z",
      tone: "tool",
      label: "Nabla-engine.engine_project_clone",
      toolLifecycleStatus: "inProgress",
      itemType: "dynamic_tool",
      toolData: { output: { isError: true } },
    };
    expect(resolveWorkEntryToolPresentation(entry)?.displayName).toBe(
      "Failed to clone a repository",
    );
    expect(workEntryDisplayIndicatesToolFailure(entry)).toBe(true);
    const childFailure = {
      ...entry,
      label: "Nabla-engine.task_status",
      toolLifecycleStatus: "completed" as const,
      toolData: { output: { taskId: "child", status: "failed", summary: "command not found" } },
    };
    expect(workEntryDisplayIndicatesToolFailure(childFailure)).toBe(false);
  });
  it.each([
    "mcp__nabla-engine__preview_click",
    "mcp__nabla_engine__preview_click",
    "mcp__nabla-engine__preview_click",
    "Nabla-engine.preview_click",
    "nabla-engine · preview_click completed",
    "nabla_engine/preview_click",
    "preview_click",
  ])("recognizes browser tool names across providers: %s", (label) => {
    expect(resolveWorkEntryToolPresentation({ label })).toEqual({
      displayName: "Clicking in the preview browser",
      icon: "browser",
    });
  });

  it("uses structured MCP identity when the provider supplies a custom title", () => {
    expect(
      resolveWorkEntryToolPresentation({
        label: "Tool call complete",
        toolTitle: "Inspect the current page",
        toolData: {
          server: "nabla-engine",
          tool: "preview_snapshot",
          result: { title: "Example" },
        },
      }),
    ).toEqual({ displayName: "Taking a snapshot of the preview page", icon: "browser" });
  });

  it("uses the summary's state only when the provider omitted a lifecycle status", () => {
    const entry = { label: "Nabla-engine.preview_click" };
    expect(resolveWorkEntryToolPresentation(entry, "inProgress")?.displayName).toBe(
      "Clicking in the preview browser",
    );
    expect(resolveWorkEntryToolPresentation(entry, "completed")?.displayName).toBe(
      "Clicked in the preview browser",
    );
    expect(
      resolveWorkEntryToolPresentation({ ...entry, toolLifecycleStatus: "completed" }, "inProgress")
        ?.displayName,
    ).toBe("Clicked in the preview browser");
    expect(
      resolveWorkEntryToolPresentation({ ...entry, toolLifecycleStatus: "failed" }, "completed")
        ?.displayName,
    ).toBe("Failed to click in the preview browser");
  });

  it("names a linked change request with its host's term", () => {
    expect(
      resolveWorkEntryToolPresentation({
        label: "Nabla-engine.link_pull_request",
        toolLifecycleStatus: "completed",
        toolData: { arguments: { url: "https://github.com/acme/web/pull/7" } },
      })?.displayName,
    ).toMatch(/ PR #7$/);
  });

  it.each([
    ["inProgress", { studioTool: "Ticket sorter" }, undefined, "Running Ticket sorter"],
    ["completed", {}, { studioTool: "Ticket sorter" }, "Ran Ticket sorter"],
    ["failed", { studioTool: "Ticket sorter" }, "Off", "Failed to run Ticket sorter"],
    ["completed", {}, "SHIP-3", "Ran a Studio tool"],
  ] as const)("names the Studio tool of a call (%s)", (status, named, output, label) => {
    expect(
      resolveWorkEntryToolPresentation({
        label: "nabla-engine.nabla_tools_call",
        toolLifecycleStatus: status,
        toolData: { input: { id: "ticket_sorter", ...named }, output },
      })?.displayName,
    ).toBe(label);
  });

  it.each([
    ["nabla_network_team", "Listing", "Listed", "list", "agents to message"],
    ["nabla_network_send", "Sending", "Sent", "send", "a message to another agent"],
    ["nabla_network_inbox", "Checking", "Checked", "check", "messages from other agents"],
    ["nabla_network_status", "Checking", "Checked", "check", "a sent message"],
    ["tool_search", "Searching", "Searched", "search", "for tools"],
  ])("shows the progress and outcome of %s", (name, running, done, action, detail) => {
    const label = `mcp__nabla-engine__${name}`;
    const row = (toolLifecycleStatus: "inProgress" | "completed" | "failed") =>
      resolveWorkEntryToolPresentation({ label, toolLifecycleStatus })?.displayName;
    expect(row("inProgress")).toBe(`${running} ${detail}`);
    expect(row("completed")).toBe(`${done} ${detail}`);
    expect(row("failed")).toBe(`Failed to ${action} ${detail}`);
  });

  it("names the app that computer use worked in", () => {
    const row = (input: unknown) =>
      resolveWorkEntryToolPresentation({
        label: "mcp__nabla-engine__computer_use",
        toolLifecycleStatus: "completed",
        toolData: { input },
      });
    expect(row({ app: " Paint " })).toEqual({ displayName: "Used Paint", icon: "computer" });
    expect(row({ app: "C:\\Work\\bin\\Report.exe" })?.displayName).toBe("Used Report");
    expect(row({ app: "Sales 12/3 - Excel" })?.displayName).toBe("Used Sales 12/3 - Excel");
    expect(row({ actions: [{ click: 4 }] })?.displayName).toBe("Used an app");
  });

  it("does not brand unknown tools or another server's matching tool name", () => {
    for (const label of [
      "mcp__github__preview_click",
      "nabla-engine.unknown_tool",
      "nabla-engine.toString",
      "Search files",
    ]) {
      expect(resolveWorkEntryToolPresentation({ label })).toBeNull();
    }
    expect(
      resolveWorkEntryToolPresentation({
        label: "preview_click",
        toolData: { server: "another-server", tool: "preview_click" },
      }),
    ).toBeNull();
  });
});

import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import { compactDynamicToolOutput } from "@nabla-engine/shared/toolOutput";
import { expect, it, vi } from "vite-plus/test";

import { makeTestNablaHost } from "../../../test/nablaHost";
import { setNablaHost } from "../native/host";
import { reportCardOf } from "./reportCard.logic";

it("only a successful, completed report from the engine locates a hosted card", () => {
  const id = "rep_" + "0".repeat(26);
  const report = { id, title: "Do not display", status: "sent" };
  const output = [{ type: "text", text: JSON.stringify({ report }) }];
  const item = (extra: object = {}) =>
    ({
      type: "dynamic_tool",
      status: "completed",
      threadId: "here",
      toolName: "mcp__nabla-engine__nabla_report_problem",
      input: { report },
      output,
      ...extra,
    }) as unknown as OrchestrationV2TurnItem;
  expect(reportCardOf(item())).toBeUndefined();
  const follow = vi.fn();
  setNablaHost(makeTestNablaHost({ reports: { follow } }));
  try {
    expect(reportCardOf(item())).toBe(id);
    expect(reportCardOf(item({ output: compactDynamicToolOutput(output) }))).toBe(id);
    for (const extra of [
      { status: "running" },
      { status: "failed" },
      { toolName: "mcp__other__nabla_report_problem" },
      { output: {} },
      { output: { report: { id: "../other" } } },
      { output: { isError: true, structuredContent: { report } } },
    ])
      expect(reportCardOf(item(extra))).toBeUndefined();
    expect(follow).not.toHaveBeenCalled();
  } finally {
    setNablaHost(null);
  }
});

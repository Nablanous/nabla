import { isNablaBuildToolName, ThreadId, TurnItemId } from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import { describe, expect, it } from "vite-plus/test";
import {
  MAX_TOOL_OUTPUT_IMAGES,
  MAX_TOOL_OUTPUT_IMAGE_BASE64_LENGTH,
  toolOutputImages,
} from "@nabla-engine/shared/toolOutput";

import {
  openCodeCodeModeCalls,
  openCodeLifecycleEvidence,
  openCodeToolOutput,
  openCodeToolTurnItem,
} from "./toolItems.ts";

describe("openCodeToolOutput", () => {
  it("preserves inline raster file content and leaves other files unserved", () => {
    const output = openCodeToolOutput("Preview complete", [
      { uri: "https://example.com/preview.png", mime: "image/png" },
      { uri: "file:///tmp/preview.png", mime: "image/png" },
      { uri: "data:image/svg+xml;base64,AAAA", mime: "image/svg+xml" },
      { uri: "data:image/png;base64,AAAA", mime: "image/jpeg" },
      { uri: "data:image/png;base64,", mime: "image/png" },
      { uri: "data:image/png;base64,iVBORw0KGgo=", mime: "image/png" },
    ]);
    expect(toolOutputImages(output)).toEqual([{ mimeType: "image/png", data: "iVBORw0KGgo=" }]);
    expect(output).toEqual({
      content: [
        { type: "text", text: "Preview complete" },
        { type: "image", mimeType: "image/png", data: "iVBORw0KGgo=" },
      ],
    });
    expect(openCodeToolOutput("Text result")).toBe("Text result");
    const oversized = "A".repeat(MAX_TOOL_OUTPUT_IMAGE_BASE64_LENGTH + 4);
    const bounded = openCodeToolOutput(
      "Preview complete",
      Array.from({ length: MAX_TOOL_OUTPUT_IMAGES + 2 }, (_, index) => ({
        uri: `data:image/png;base64,${index === 0 ? oversized : "AQ=="}`,
        mime: "image/png",
      })),
    );
    expect(typeof bounded === "object" ? bounded.content.length : 0).toBe(
      MAX_TOOL_OUTPUT_IMAGES + 1,
    );
    const images = toolOutputImages(bounded);
    expect(images[0]?.data?.length).toBe(oversized.length);
    expect(images[1]?.data).toBe("AQ==");
  });
});

describe("openCodeToolTurnItem", () => {
  it.each([
    {
      name: "deletion",
      toolName: "edit",
      input: { oldString: "old\n", newString: "", newText: "fallback" },
      expected: { oldStr: "old\n", newStr: "" },
    },
    {
      name: "whitespace replacement",
      toolName: "edit",
      input: { oldString: " \t", newString: "\n\t" },
      expected: { oldStr: " \t", newStr: "\n\t" },
    },
    {
      name: "empty write",
      toolName: "write",
      input: { content: "" },
      expected: { newStr: "" },
    },
  ])("preserves exact file content for $name", ({ toolName, input, expected }) => {
    const item = openCodeToolTurnItem(
      {
        id: TurnItemId.make("tool-item"),
        threadId: ThreadId.make("thread"),
        runId: null,
        nodeId: null,
        providerThreadId: null,
        providerTurnId: null,
        nativeItemRef: null,
        parentItemId: null,
        ordinal: 0,
        status: "completed",
        title: toolName,
        startedAt: null,
        completedAt: null,
        updatedAt: DateTime.makeUnsafe("2026-11-04T00:00:00Z"),
      },
      {
        name: toolName,
        input: { filePath: "src/index.ts", ...input },
        output: undefined,
        completedMetadata: undefined,
      },
    );
    expect(item).toMatchObject({ type: "file_change", fileName: "src/index.ts", ...expected });
  });
});

describe("openCodeLifecycleEvidence", () => {
  it("classifies Code Mode execute wrappers strictly by explicit nested toolCalls", () => {
    expect(
      openCodeLifecycleEvidence({
        name: "execute",
        status: "completed",
        completedMetadata: undefined,
      }),
    ).toMatchObject({ classification: "unknown", executed: false });

    expect(
      openCodeLifecycleEvidence({
        name: "execute",
        status: "completed",
        completedMetadata: { toolCalls: [] },
      }),
    ).toMatchObject({ classification: "non_substantive" });

    expect(
      openCodeLifecycleEvidence({
        name: "execute",
        status: "completed",
        completedMetadata: {
          toolCalls: [
            { tool: "search", status: "completed" },
            { tool: "nabla-engine.nabla_memory_write", status: "completed" },
          ],
        },
      }),
    ).toMatchObject({ classification: "non_substantive" });

    expect(
      openCodeLifecycleEvidence({
        name: "execute",
        status: "completed",
        completedMetadata: {
          toolCalls: [{ tool: "bash", status: "completed" }],
        },
      }),
    ).toMatchObject({ classification: "substantive", executed: true });
  });

  it("requires affirmative persisted entry shape for nabla_memory_write and respects executed/unprovenOrigin", () => {
    expect(
      openCodeLifecycleEvidence({
        name: "nabla-engine.nabla_memory_write",
        status: "completed",
        output: "Saved memory summary.",
      }),
    ).toMatchObject({ classification: "non_substantive", executed: false });

    expect(
      openCodeLifecycleEvidence({
        name: "nabla-engine.nabla_memory_write",
        status: "completed",
        output: "{}",
      }),
    ).toMatchObject({ classification: "non_substantive", executed: false });

    expect(
      openCodeLifecycleEvidence({
        name: "nabla-engine.nabla_memory_write",
        status: "completed",
        output: JSON.stringify({ entry: { id: "mem_opencode_1" } }),
      }),
    ).toMatchObject({ classification: "memory_write_succeeded", executed: true });

    for (const name of [
      "nabla_memory_write",
      "mcp__other_service__nabla_memory_write",
      "other-service.nabla_memory_write",
    ]) {
      expect(
        openCodeLifecycleEvidence({
          name,
          status: "completed",
          output: JSON.stringify({ entry: { id: "other" } }),
        }).classification,
      ).toBe("non_substantive");
    }
    expect(
      openCodeLifecycleEvidence({
        name: "nabla-engine-exact-thread_nabla_memory_write",
        configuredEngineServer: "nabla-engine-exact-thread",
        status: "completed",
        output: JSON.stringify({ entry: { id: "saved" } }),
      }),
    ).toMatchObject({
      classification: "memory_write_succeeded",
      rawToolName: "nabla-engine.nabla_memory_write",
    });

    expect(
      openCodeLifecycleEvidence({
        name: "bash",
        status: "completed",
        executed: false,
      }),
    ).toMatchObject({ classification: "non_substantive", executed: false });

    expect(
      openCodeLifecycleEvidence({
        name: "bash",
        status: "completed",
        unprovenOrigin: true,
      }),
    ).toMatchObject({ unprovenOrigin: true, classification: "unknown" });

    for (const nonWork of [
      "ToolSearch",
      "AskUserQuestion",
      "ExitPlanMode",
      "EnterPlanMode",
      "todowrite",
      "think",
      "tool",
      "mcp_tool",
      "other",
      "unknown",
    ]) {
      expect(openCodeLifecycleEvidence({ name: nonWork, status: "completed" }).classification).toBe(
        "non_substantive",
      );
    }
    expect(
      openCodeLifecycleEvidence({ name: "Action required", status: "completed" }).classification,
    ).toBe("unknown");
  });
});

describe("openCodeCodeModeCalls", () => {
  it("finds the builder cards a script showed through the thread's own server", () => {
    const input = { team: "bracket_team" };
    const toolCalls = [
      { tool: "engine.nabla_build_summary", status: "error", input },
      { tool: "other.nabla_build_summary", status: "completed", input },
      { tool: "engine.nabla_teams_list", status: "completed", input },
      { tool: "engine.nabla_build_summary", status: "completed", input },
    ];
    expect(openCodeCodeModeCalls({ toolCalls }, "engine", isNablaBuildToolName)).toEqual([
      { index: 3, toolName: "nabla_build_summary", input },
    ]);
  });
});

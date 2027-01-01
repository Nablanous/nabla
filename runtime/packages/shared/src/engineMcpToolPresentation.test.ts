import { describe, expect, it } from "vite-plus/test";

import {
  LEGACY_ENGINE_MCP_SERVER_ALIASES,
  LEGACY_ENGINE_TOOL_PREFIX,
  NABLAENGINE_MCP_TOOL_NAMES,
  parseQualifiedMcpToolName,
  resolveEngineMcpSummaryAction,
  resolveEngineMcpToolDefinition,
  resolveEngineMcpToolPresentation,
} from "./engineMcpToolPresentation.ts";

it("preserves separators inside tool names and rejects incomplete or multiline labels", () => {
  expect(parseQualifiedMcpToolName("MCP__a__b__c")).toEqual({ server: "a", tool: "b__c" });
  expect(parseQualifiedMcpToolName("mcp__a__")).toBeNull();
  expect(parseQualifiedMcpToolName("mcp__a__b\nc")).toBeNull();
});

describe("resolveEngineMcpToolPresentation", () => {
  it("recognizes every Nabla tool across provider prefixes and completion suffixes", () => {
    for (const tool of NABLAENGINE_MCP_TOOL_NAMES) {
      const presentation = resolveEngineMcpToolPresentation(tool);
      for (const prefix of [
        "mcp__nabla-engine__",
        "mcp__nabla_engine__",
        "mcp__nabla-engine__",
        "Nabla-engine.",
        "nabla-engine.",
        "nabla-engine-direct.",
        "mcp__nabla_engine_direct__",
        "nabla_engine/",
        "nabla-engine:",
        "mcp_nabla-engine_",
        "Nabla ",
        "nabla-engine · ",
      ]) {
        expect(resolveEngineMcpToolPresentation(`${prefix}${tool} completed`), tool).toEqual(
          presentation,
        );
      }
      expect(resolveEngineMcpToolPresentation(`mcp__another-server__${tool}`), tool).toBeNull();
    }
  });

  it("matches OpenCode 2's per-thread server names, whose thread ids hold underscores", () => {
    expect(
      resolveEngineMcpToolPresentation("nabla-engine-thread_opencode2-adapter_delegate_task")
        ?.displayName,
    ).toBe("Delegate a child task");
    expect(
      resolveEngineMcpToolPresentation("nabla-engine-thread_opencode2-adapter_not_a_tool"),
    ).toBeNull();
  });
});

describe("resolveEngineMcpToolDefinition", () => {
  it("labels an action tool call as the action it ran", () => {
    expect(
      resolveEngineMcpToolDefinition("mcp__nabla-engine__preview_act", { action: "type" })?.labels,
    ).toEqual(resolveEngineMcpToolDefinition("preview_type")?.labels);
    expect(
      resolveEngineMcpToolDefinition("engine_thread_transfer", { action: "fork" })?.displayName,
    ).toBe(resolveEngineMcpToolDefinition("engine_thread_fork")?.displayName);
    expect(resolveEngineMcpToolDefinition("preview_act", { action: "unknown" })?.labels[2]).toBe(
      "Used",
    );
  });

  it("labels a browser call by the site it opened, or by what it did in the page", () => {
    const row = (input: unknown) =>
      resolveEngineMcpToolDefinition("mcp__nabla-engine__browser_use", input)?.labels.slice(2);
    const actions = [{ click: 4 }];
    expect(row({ url: "https://example.com/a?b=1", actions })).toEqual(["Opened", "example.com"]);
    expect(row({ url: "localhost:5173/visit" })).toEqual(["Opened", "localhost:5173"]);
    expect(row({ actions })).toEqual(["Used", "the browser"]);
    expect(row({ url: "not an address", actions })).toEqual(["Used", "the browser"]);
    expect(row({ find: "Tea" })).toEqual(["Read", "the page"]);
    expect(row(undefined)).toEqual(["Read", "the page"]);
  });
});

describe("resolveEngineMcpSummaryAction", () => {
  it("names the row of a chat that carries on from the last one", () => {
    expect(resolveEngineMcpToolPresentation("nabla_last_chat")?.displayName).toBe(
      "Continue the last chat",
    );
    expect(resolveEngineMcpSummaryAction("nabla_last_chat", {})).toBe("nabla-last-chat");
  });

  it("summarizes an action tool by the action each call ran", () => {
    expect(
      resolveEngineMcpSummaryAction("mcp__nabla-engine__engine_queue", { action: "list" }),
    ).toBe("queue-list");
    expect(resolveEngineMcpSummaryAction("engine_queue", { action: "edit" })).toBe("queue-edit");
    expect(resolveEngineMcpSummaryAction("engine_thread_transfer", { action: "status" })).toBe(
      "thread-transfers",
    );
    expect(resolveEngineMcpSummaryAction("engine_thread_configure", {})).toBe(
      "thread-configuration",
    );
    expect(resolveEngineMcpSummaryAction("schedule_task", { scheduledTaskId: "task-1" })).toBe(
      "schedule-update",
    );
    expect(resolveEngineMcpSummaryAction("delegate_task", { task: "x" })).toBe("delegate");
  });

  it("recognizes legacy pre-rename MCP server aliases and tool prefixes", () => {
    const expectedRead = resolveEngineMcpToolPresentation("engine_thread_read");
    expect(expectedRead).not.toBeNull();
    for (const alias of LEGACY_ENGINE_MCP_SERVER_ALIASES) {
      expect(
        resolveEngineMcpToolPresentation(`mcp__${alias}__${LEGACY_ENGINE_TOOL_PREFIX}thread_read`),
        alias,
      ).toEqual(expectedRead);
      expect(
        resolveEngineMcpToolPresentation(`${alias}.${LEGACY_ENGINE_TOOL_PREFIX}thread_read`),
        alias,
      ).toEqual(expectedRead);
    }
    expect(
      resolveEngineMcpSummaryAction(`${LEGACY_ENGINE_TOOL_PREFIX}queue`, { action: "list" }),
    ).toBe("queue-list");
    for (const suffix of ["workflow", "mcp_servers_read", "mcp_server_update"]) {
      const action = resolveEngineMcpSummaryAction(`engine_${suffix}`, {});
      expect(action).not.toBeNull();
      expect(resolveEngineMcpSummaryAction(`${LEGACY_ENGINE_TOOL_PREFIX}${suffix}`, {})).toBe(
        action,
      );
    }
  });

  it("formats nabla_org_notices with the notice count for outside-Nabla work rows", () => {
    expect(resolveEngineMcpToolDefinition("nabla_org_notices", { count: 1 })?.displayName).toBe(
      "Read 1 notice",
    );
    expect(resolveEngineMcpToolDefinition("nabla_org_notices", { count: 2 })?.displayName).toBe(
      "Read 2 notices",
    );
    expect(resolveEngineMcpToolDefinition("nabla_org_notices")?.displayName).toBe("Read notices");
  });
});

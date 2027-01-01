import { resolveEngineMcpToolDefinition } from "@nabla-engine/shared/engineMcpToolPresentation";
import { expect, it } from "vite-plus/test";

import { claudeAllowedTools } from "../mcp/claudeAllowedTools.ts";
import { ActionToolkit } from "../mcp/toolkits/actions/tools.ts";

it("has a presentation for every tool the engine serves", () => {
  const tools = new Set([
    ...claudeAllowedTools.map((name) => name.replace(/^mcp__nabla-engine__/, "")),
    ...Object.keys(ActionToolkit.tools),
  ]);
  expect(tools.size).toBeGreaterThanOrEqual(150);
  expect([...tools].filter((name) => resolveEngineMcpToolDefinition(name) === null)).toEqual([]);
});

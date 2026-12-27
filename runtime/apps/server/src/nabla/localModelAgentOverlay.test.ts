import type { NablaOverlay } from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import { LOCAL_MODEL_REASONS } from "../provider/Drivers/LocalModelFailure.ts";
import {
  localModelAgentPrompt,
  localModelOverlayRefusal,
  localModelStudioFunctions,
  studioArguments,
  studioCallOf,
} from "./localModelAgentOverlay.ts";

const parameters = {
  type: "object",
  properties: { input: { type: "string" } },
  required: ["input"],
};
const tool = (id: string) => ({ id, description: `Runs ${id}.`, parameters });
const overlay = (fields: Partial<NablaOverlay> = {}): NablaOverlay => ({
  agentId: "writer",
  revision: 1,
  instructions: "Write plainly.",
  mcpServers: {},
  allowedTools: [],
  disallowedTools: [],
  additionalDirectories: [],
  model: "ep_0123456789abcdef",
  effort: null,
  runtimeModeCeiling: null,
  refusal: null,
  ...fields,
});

describe("localModelOverlayRefusal", () => {
  it("starts an agent only with every part Nabla gave it", () => {
    const ready = { supportsTools: true, nablaTools: true };
    const server = { type: "stdio" as const, command: "node", args: [], env: {} };
    expect(localModelOverlayRefusal(overlay(), { supportsTools: false, nablaTools: false })).toBe(
      undefined,
    );
    expect(localModelOverlayRefusal(overlay({ tools: [tool("tag")] }), ready)).toBeUndefined();
    expect(localModelOverlayRefusal(overlay({ mcpServers: { notion: server } }), ready)).toBe(
      LOCAL_MODEL_REASONS.connectedApps,
    );
    const withTool = overlay({ tools: [tool("tag")] });
    expect(localModelOverlayRefusal(withTool, { ...ready, supportsTools: false })).toBe(
      LOCAL_MODEL_REASONS.toolsUnsupported,
    );
    expect(localModelOverlayRefusal(withTool, { ...ready, nablaTools: false })).toBe(
      LOCAL_MODEL_REASONS.toolsNotReady,
    );
  });
});

describe("localModelAgentPrompt", () => {
  it("adds only the folder and the mode to the agent's own words", () => {
    const folder = "C:/work/repo";
    expect(localModelAgentPrompt(overlay(), undefined)).toEqual(["Write plainly."]);
    expect(localModelAgentPrompt(overlay(), { folder, planMode: false })).toEqual([
      "Write plainly.",
      "Your file tools work in the folder C:/work/repo.",
    ]);
    expect(localModelAgentPrompt(overlay(), { folder, planMode: true })[1]).toBe(
      "Your file tools work in the folder C:/work/repo. This is Plan mode, so change nothing.",
    );
  });
});

describe("localModelStudioFunctions", () => {
  it("names a function after its tool, and never over a workspace tool or another one", () => {
    const functions = localModelStudioFunctions(
      [tool("tag"), tool("read_file"), tool("read_file_")],
      new Set(["read_file"]),
    );
    expect([...functions].map(([name, { id }]) => [name, id])).toEqual([
      ["tag", "tag"],
      ["read_file_", "read_file"],
      ["read_file__", "read_file_"],
    ]);
    expect(functions.get("tag")!.spec).toEqual({
      type: "function",
      function: { name: "tag", description: "Runs tag.", parameters },
    });
  });
});

describe("studioCallOf", () => {
  it("sends the path of a file apart, for the engine to read", () => {
    const properties = {
      srt: { type: "string", format: "path" },
      fps: { type: "number" },
    };
    const longestCue = { ...tool("longest_cue"), parameters: { type: "object", properties } };
    const [found] = localModelStudioFunctions([longestCue, tool("tag")], new Set()).values();
    expect(studioCallOf(found!, { srt: "cut/a.srt", fps: 25 })).toEqual({
      id: "longest_cue",
      arguments: { fps: "25" },
      files: { srt: "cut/a.srt" },
    });
    expect(studioCallOf(found!, { fps: 25 })).toEqual({
      id: "longest_cue",
      arguments: { fps: "25" },
    });
  });
});

describe("studioArguments", () => {
  it("sends text as it is and anything else as its JSON", () => {
    expect(
      studioArguments({ input: "A", count: 3, on: true, rows: [{ id: 1 }], none: null }),
    ).toEqual({ input: "A", count: "3", on: "true", rows: '[{"id":1}]' });
  });
});

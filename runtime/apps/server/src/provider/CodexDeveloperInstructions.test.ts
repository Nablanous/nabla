import * as NodeAssert from "node:assert/strict";

import { NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS } from "@nabla-engine/provider-core/server/orchestrationInstructions";
import {
  NABLA_MEMORY_INSTRUCTIONS,
  NABLA_MEMORY_READ_ONLY_INSTRUCTIONS,
} from "@nabla-engine/provider-core/server/runtimeInstructions";
import { describe, it } from "vite-plus/test";

import {
  buildCodexAdditionalContext,
  CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES,
} from "./CodexDeveloperInstructions.ts";

describe("buildCodexAdditionalContext", () => {
  describe.each([
    { model: "custom-model", modelName: "Custom 🦊 Model", reasoningEffort: "xhigh" },
  ])("with runtime $model", (runtime) => {
    it.each([undefined, { browser: true, device: true, memory: true }])(
      "keeps every entry within Codex's per-entry cap with tools %j",
      (availability) => {
        const context = buildCodexAdditionalContext(runtime, availability);

        for (const [key, entry] of Object.entries(context)) {
          // Codex counts ceil(UTF-8 bytes / 4) tokens, excluding keys and wrappers.
          const bytes = Buffer.byteLength(entry.value, "utf8");
          const limit = CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES;
          NodeAssert.ok(
            bytes <= limit,
            `${key}: ${bytes} UTF-8 bytes exceeds Codex's ${limit}-byte per-entry cap by ${bytes - limit} bytes; split the instructions into separate entries to avoid silent truncation`,
          );
        }
      },
    );
  });
});

describe("Codex runtime context", () => {
  it("flattens multiline metadata into single-line runtime info", () => {
    const instructions = runtimeInstructions({
      model: "gpt\n5.3\ncodex",
      reasoningEffort: " high\neffort ",
    });

    NodeAssert.match(instructions, /as gpt 5\.3 codex with high effort reasoning effort/);
    NodeAssert.doesNotMatch(instructions, /<runtime_info>[^<]*\n/);
  });
});

describe("Codex orchestration context", () => {
  it("prefers matching specialists before the native subagent default", () => {
    const orchestration = Object.entries(buildCodexAdditionalContext({ model: "gpt-6.1-sol" }))
      .filter(([key]) => key.startsWith("nabla_engine_orchestration_"))
      .map(([, entry]) => entry.value)
      .join("\n");

    NodeAssert.ok(orchestration.includes("nabla-capability"));
    NodeAssert.ok(orchestration.includes("nabla_skills_save"));
    NodeAssert.ok(orchestration.includes("nabla_tools_save"));
    NodeAssert.ok(orchestration.includes("prefer a Nabla specialist"));
    NodeAssert.ok(orchestration.includes("use your native tool when the child uses your provider"));
    NodeAssert.ok(orchestration.includes("`run_in_background:false`"));
    NodeAssert.ok(orchestration.includes("A native type on another provider's model"));
    NodeAssert.ok(
      orchestration.includes("Background agent: `delegate_task`, never a background `Agent`."),
    );
    NodeAssert.ok(
      orchestration.includes("Every new delegate review or re-check is a new `delegate_task`"),
    );
    NodeAssert.ok(orchestration.includes("never a `engine_thread_send`"));
    NodeAssert.ok(!orchestration.includes("inheritedOptions"));
    NodeAssert.ok(!orchestration.includes("Prefer native"));
    // The ACP terminal fallback is ACP-only; Codex agents never need it.
    NodeAssert.ok(!orchestration.includes("acp-mcp-call"));
  });

  it("distinguishes persistent Agent Hub registration from native subagents while preserving nabla_agents_list delegation", () => {
    const orchestration = Object.entries(buildCodexAdditionalContext({ model: "gpt-6.1-sol" }))
      .filter(([key]) => key.startsWith("nabla_engine_orchestration_"))
      .map(([, entry]) => entry.value)
      .join("\n");

    NodeAssert.ok(orchestration.includes("Creating a new Nabla agent or team (or workflow)"));
    NodeAssert.ok(orchestration.includes("persistent Nabla registration in Agent Hub"));
    NodeAssert.ok(orchestration.includes('"agent 하나 만들어줘"'));
    NodeAssert.ok(orchestration.includes('"helper라는 이름의 Nabla agent를 등록해줘"'));
    NodeAssert.ok(orchestration.includes("never a temporary native subagent"));
    NodeAssert.ok(orchestration.includes("`build_agent`"));
    NodeAssert.ok(orchestration.includes("`nabla_build_agent`"));
    NodeAssert.ok(orchestration.includes("`nabla_skills_read`"));
    NodeAssert.ok(
      !orchestration.includes(
        "standard Chat has no tool to create or register persistent Nabla agents or teams",
      ),
    );
    NodeAssert.ok(orchestration.includes("spawn_agent"));
    NodeAssert.ok(orchestration.includes('"서브에이전트 만들어줘"'));
    NodeAssert.ok(orchestration.includes('"helper 만들어줘"'));
    NodeAssert.ok(orchestration.includes('"이 작업을 나눠서 맡겨"'));
    NodeAssert.ok(orchestration.includes("never pretend one was created"));
    NodeAssert.ok(orchestration.includes("nabla_build_ask"));
    NodeAssert.ok(orchestration.includes("조사"));
    NodeAssert.ok(!orchestration.includes("point them to Agent Hub"));
    NodeAssert.ok(orchestration.includes("Agent Hub → `Providers` → `Personal agents`"));
    // Existing specialized-agent delegation rule remains unchanged.
    NodeAssert.ok(orchestration.includes("nabla_agents_list"));
    NodeAssert.ok(orchestration.includes("Reach one only with `delegate_task`"));
    // Every orchestration entry stays below Codex's per-entry truncation cap.
    for (const [key, entry] of Object.entries(
      buildCodexAdditionalContext({ model: "gpt-6.1-sol" }),
    )) {
      if (!key.startsWith("nabla_engine_orchestration_")) continue;
      NodeAssert.ok(
        Buffer.byteLength(entry.value, "utf8") <= CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES,
        `${key} exceeds Codex byte limit`,
      );
    }
  });

  it("routes skill and eval bundles to compound staging and CLI-then-Studio review within the per-entry byte cap", () => {
    const entries = Object.entries(buildCodexAdditionalContext({ model: "gpt-6.1-sol" })).filter(
      ([key]) => key.startsWith("nabla_engine_orchestration_"),
    );
    const skillEntry = entries.find(([, entry]) =>
      entry.value.includes("Saving a reusable Nabla skill with evals"),
    );
    NodeAssert.ok(skillEntry, "Expected a Codex orchestration entry for Nabla skills");
    const [, entry] = skillEntry;
    NodeAssert.ok(
      Buffer.byteLength(entry.value, "utf8") <= CODEX_ADDITIONAL_CONTEXT_VALUE_MAX_BYTES,
    );
    NodeAssert.ok(
      entry.value.includes(
        "With `propose_skill_with_evals`, stage a pending proposal only (no immediate `save_skill` or `save_eval`)",
      ),
    );
    NodeAssert.ok(entry.value.includes("Studio › Skills > Pending proposals"));
    NodeAssert.ok(entry.value.includes("`nabla skills propose <file>`"));
    NodeAssert.ok(
      !entry.value.includes(
        "If this session has a Nabla skill-authoring tool, use it and report registered IDs only after an approved save",
      ),
    );
    NodeAssert.ok(
      !entry.value.includes(
        "point the user to Studio › Skills or Del (Nabla's design assistant) to save it",
      ),
    );
  });
});

describe("Codex memory context", () => {
  it("adds the memory block as its own entry only for a session linked to Nabla", () => {
    const memory = (linked: boolean, readOnly = false) =>
      buildCodexAdditionalContext(
        { model: "gpt-6.1-sol" },
        { browser: true, device: false, memory: linked, memoryReadOnly: readOnly },
      ).nabla_engine_memory?.value;

    NodeAssert.equal(memory(true), NABLA_MEMORY_INSTRUCTIONS);
    NodeAssert.equal(memory(true, true), NABLA_MEMORY_READ_ONLY_INSTRUCTIONS);
    NodeAssert.ok(!memory(true, true)?.includes("nabla_memory_write"));
    NodeAssert.equal(memory(false), undefined);
    NodeAssert.equal(
      buildCodexAdditionalContext({ model: "gpt-6.1-sol" }).nabla_engine_memory,
      undefined,
    );
  });
});

describe("Codex browser context", () => {
  it("keeps Computer Use off web pages only while the shared browser is available", () => {
    const tools = (browser: boolean) =>
      buildCodexAdditionalContext({ model: "gpt-6.1-sol" }, { browser, device: true })
        .nabla_engine_tools?.value ?? "";

    NodeAssert.ok(tools(true).includes("Codex's own Computer Use (`cua_repl`)"));
    NodeAssert.ok(!tools(false).includes("cua_repl"));
  });
});

describe("Codex device context", () => {
  it("adds the shared device block only when the session holds device access", () => {
    const tools = (device: boolean) =>
      buildCodexAdditionalContext({ model: "gpt-6.1-sol" }, { browser: true, device })
        .nabla_engine_tools?.value ?? "";

    NodeAssert.ok(tools(true).includes(NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS));
    NodeAssert.ok(!tools(true).includes("ToolSearch"));
    NodeAssert.ok(!tools(false).includes("## Nabla devices"));
  });
});

function runtimeInstructions(runtime: Parameters<typeof buildCodexAdditionalContext>[0]) {
  return buildCodexAdditionalContext(runtime).nabla_engine_runtime!.value;
}

import { assert, describe, it } from "@effect/vitest";

import {
  NABLA_CAPABILITY_INSTRUCTIONS,
  NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS,
  NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS_WITH_TOOL_SEARCH,
  NABLAENGINE_ORCHESTRATION_INSTRUCTIONS,
  engineAcpPromptWithInstructions,
  engineOrchestrationPrompt,
  engineOrchestrationSystemPrompt,
} from "./orchestrationInstructions.ts";
import {
  NABLA_MEMORY_INSTRUCTIONS,
  NABLA_MEMORY_READ_ONLY_INSTRUCTIONS,
} from "./runtimeInstructions.ts";

describe("Nabla device instructions", () => {
  it("route device work through device_open and give Claude the line that loads the tools", () => {
    for (const intent of ["`device_list`", "`device_open`", "`agent-device`", "ssh", "`hostId`"]) {
      assert.include(NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS, intent);
    }
    assert.notInclude(NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS, "ToolSearch");
    const loadLine =
      " Load them with ToolSearch `select:mcp__nabla-engine__device_list,mcp__nabla-engine__device_open,mcp__nabla-engine__device_screenshot,mcp__nabla-engine__device_close`.";
    assert.include(NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS_WITH_TOOL_SEARCH, loadLine);
    assert.equal(
      NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS_WITH_TOOL_SEARCH.replace(loadLine, ""),
      NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS,
    );
  });

  it("open the app before the returned command's snapshots, screenshots and input", () => {
    assert.include(
      NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS,
      "its snapshots, screenshots and input need `open <app>` first,",
    );
  });

  it("keep the failure rule from taking over or closing a session another thread holds", () => {
    // agent-device's DEVICE_IN_USE advice is to rerun with the owner's --session or close it first.
    assert.include(
      NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS,
      "follow its advice once, but never reuse or close another session; if it still fails,",
    );
  });

  it("reach OpenCode and Cursor only when the session holds device access", () => {
    assert.include(
      engineOrchestrationSystemPrompt(true, true),
      NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS,
    );
    assert.notInclude(engineOrchestrationSystemPrompt(true, false), "## Nabla devices");
    assert.notInclude(engineOrchestrationSystemPrompt(false, true), "## Nabla devices");

    const firstRun = (hasDeviceTools: boolean) =>
      engineOrchestrationPrompt({
        prompt: "Check the login screen.",
        hasEngineMcp: true,
        hasDeviceTools,
        orchestrationDelivered: false,
        deviceInstructionsDelivered: false,
      });
    assert.include(firstRun(true), NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS);
    assert.notInclude(firstRun(false), "## Nabla devices");

    const laterRun = (deviceInstructionsDelivered: boolean) =>
      engineOrchestrationPrompt({
        prompt: "Check the login screen.",
        hasEngineMcp: true,
        hasDeviceTools: true,
        orchestrationDelivered: true,
        deviceInstructionsDelivered,
      });
    assert.include(laterRun(false), NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS);
    assert.notInclude(laterRun(false), NABLAENGINE_ORCHESTRATION_INSTRUCTIONS.trim());
    assert.equal(laterRun(true), "Check the login screen.");
  });

  it("reach ACP agents again when device access changes mid-thread", () => {
    const state = {
      interactionMode: "default",
      hasEngineMcp: true,
      hasDeviceTools: false,
    } as const;
    const withDevices = engineAcpPromptWithInstructions({
      prompt: "Check the login screen.",
      state: { ...state, hasDeviceTools: true },
      previousState: state,
    });
    assert.include(withDevices, NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS);
    assert.equal(
      engineAcpPromptWithInstructions({ prompt: "Again.", state, previousState: state }),
      "Again.",
    );
    assert.notInclude(
      engineAcpPromptWithInstructions({ prompt: "Hi.", state }),
      "## Nabla devices",
    );
  });
});

describe("Nabla memory instructions", () => {
  it("reach a session linked to Nabla, and no other", () => {
    assert.include(engineOrchestrationSystemPrompt(true, false, true), NABLA_MEMORY_INSTRUCTIONS);
    assert.notInclude(engineOrchestrationSystemPrompt(true, false) ?? "", "<nabla_memory>");
    assert.notInclude(engineOrchestrationSystemPrompt(false, false, true), "<nabla_memory>");
    // The orchestration text names the memory tools only through the memory block.
    assert.notInclude(NABLAENGINE_ORCHESTRATION_INSTRUCTIONS, "nabla_memory_");
  });

  it("refreshes ACP memory instructions when effective memory access changes, while staying once-per-session for unrelated device changes", () => {
    const writableState = {
      interactionMode: "default",
      hasEngineMcp: true,
      hasDeviceTools: false,
      hasNablaMemory: true,
    } as const;
    assert.include(
      engineAcpPromptWithInstructions({ prompt: "Hi.", state: writableState }),
      NABLA_MEMORY_INSTRUCTIONS,
    );
    assert.equal(
      engineAcpPromptWithInstructions({
        prompt: "Again.",
        state: writableState,
        previousState: writableState,
      }),
      "Again.",
    );

    // Unrelated device toggle keeps memory instructions once-per-session.
    const deviceChanged = engineAcpPromptWithInstructions({
      prompt: "Check device.",
      state: { ...writableState, hasDeviceTools: true },
      previousState: writableState,
    });
    assert.include(deviceChanged, "<nabla_engine_instructions>");
    assert.notInclude(deviceChanged, "<nabla_memory>");

    // Default -> Plan resends read-only memory block superseding the earlier writable block.
    const planState = { ...writableState, interactionMode: "plan" } as const;
    const toPlan = engineAcpPromptWithInstructions({
      prompt: "Plan it.",
      state: planState,
      previousState: writableState,
    });
    assert.include(toPlan, "<nabla_memory>");
    assert.include(toPlan, "replaces any earlier <nabla_memory> instructions");
    assert.include(toPlan, "`nabla_memory_search` then `nabla_memory_read`");
    assert.notInclude(toPlan, "nabla_memory_write");
    assert.notInclude(toPlan, "nabla_memory_forget");

    // Plan -> Default resends writable memory block superseding the earlier read-only block.
    const toDefault = engineAcpPromptWithInstructions({
      prompt: "Now implement it.",
      state: writableState,
      previousState: planState,
    });
    assert.include(toDefault, "<nabla_memory>");
    assert.include(toDefault, "replaces any earlier <nabla_memory> instructions");
    assert.include(toDefault, "`nabla_memory_write`");

    // Effective access flip independent of interactionMode (e.g. specialized read-only agent ceiling).
    const ceilingReadOnlyState = { ...writableState, nablaMemoryReadOnly: true } as const;
    const toCeilingReadOnly = engineAcpPromptWithInstructions({
      prompt: "Inspect safely.",
      state: ceilingReadOnlyState,
      previousState: writableState,
    });
    assert.include(toCeilingReadOnly, "<nabla_memory>");
    assert.include(toCeilingReadOnly, "replaces any earlier <nabla_memory> instructions");
    assert.notInclude(toCeilingReadOnly, "nabla_memory_write");

    const fromCeilingReadOnly = engineAcpPromptWithInstructions({
      prompt: "Back to writable.",
      state: { ...writableState, nablaMemoryReadOnly: false },
      previousState: ceilingReadOnlyState,
    });
    assert.include(fromCeilingReadOnly, "<nabla_memory>");
    assert.include(fromCeilingReadOnly, "replaces any earlier <nabla_memory> instructions");
    assert.include(fromCeilingReadOnly, "`nabla_memory_write`");

    assert.include(
      engineAcpPromptWithInstructions({
        prompt: "Linked now.",
        state: writableState,
        previousState: { ...writableState, hasNablaMemory: false },
      }),
      NABLA_MEMORY_INSTRUCTIONS,
    );
    const unlinked = engineAcpPromptWithInstructions({
      prompt: "Hi.",
      state: { ...writableState, hasNablaMemory: false },
      previousState: writableState,
    });
    assert.notInclude(unlinked, "<nabla_memory>");
    assert.include(unlinked, "<user_request>");
  });
});

describe("Nabla persistent agent creation instructions", () => {
  const requestDisambiguationCases = [
    {
      request: "agent 하나 만들어줘",
      expectedRoute: "persistent Agent Hub registration",
      requiredPhrases: [
        "Creating a new Nabla agent or team (or workflow)",
        '"agent 하나 만들어줘"',
        "persistent Nabla registration in Agent Hub",
        "never a temporary native subagent",
        "read `build_agent`, `build_team`, or `build_workflow` with `nabla_skills_read` first",
        "`nabla_build_agent`",
        "nothing is saved until the user clicks `Create`",
        "one short plain sentence without technical terms",
        "nabla_apps_list",
        "nabla_agent_kit",
        "nabla_skills_search",
        "조사",
      ],
    },
    {
      request: "서브에이전트 만들어줘",
      expectedRoute: "temporary native subagent",
      requiredPhrases: [
        "Use a native subagent only when the user explicitly asks for a temporary subagent or helper for the current task without registering a Nabla agent",
        '"서브에이전트 만들어줘"',
      ],
    },
    {
      request: "helper 만들어줘",
      expectedRoute: "temporary native subagent",
      requiredPhrases: [
        "Use a native subagent only when the user explicitly asks for a temporary subagent or helper for the current task without registering a Nabla agent",
        '"helper 만들어줘"',
      ],
    },
    {
      request: "helper라는 이름의 Nabla agent를 등록해줘",
      expectedRoute: "persistent Agent Hub registration",
      requiredPhrases: [
        'even when named "helper" as in "helper라는 이름의 Nabla agent를 등록해줘"',
        "persistent Nabla registration in Agent Hub",
        "never a temporary native subagent",
      ],
    },
  ] as const;

  const assertAgentCreationRules = (instructions: string) => {
    for (const testCase of requestDisambiguationCases) {
      for (const phrase of testCase.requiredPhrases) {
        assert.include(
          instructions,
          phrase,
          `Missing disambiguation rule for "${testCase.request}" (${testCase.expectedRoute})`,
        );
      }
    }
    // Additional Korean/English keywords and tool-absence fallback
    assert.include(instructions, '"에이전트 만들어줘"');
    assert.include(instructions, '"등록해줘"');
    assert.include(instructions, '"이 작업을 나눠서 맡겨"');
    assert.include(instructions, "spawn_agent");
    assert.include(instructions, "never pretend one was created");
    assert.include(instructions, "ask a brief clarifying question");
    assert.notInclude(instructions, "point them to Agent Hub");
    assert.include(instructions, "nabla_build_ask");
    assert.include(instructions, "tool_search");
    // External bots are routed separately from New agent / New team / Del
    assert.notInclude(instructions, "Creating a new Nabla agent, team, or bot");
    assert.notInclude(
      instructions,
      "standard Chat has no tool to create or register persistent Nabla agents or teams",
    );
    assert.include(
      instructions,
      "For connecting an external bot, standard Chat has no creation or connection tool: never substitute a native subagent or pretend it was created, and direct the user to Agent Hub → `Providers` → `Personal agents`.",
    );
    // Existing specialized-agent delegation rule remains intact
    assert.include(instructions, "nabla_agents_list");
    assert.include(instructions, "Reach one only with `delegate_task`");
  };

  it("maps each persistent-vs-subagent Korean request pattern unambiguously in shared instructions", () => {
    assertAgentCreationRules(NABLAENGINE_ORCHESTRATION_INSTRUCTIONS);
  });

  it("delivers the agent-creation distinction through ACP and OpenCode helpers when engine MCP is active", () => {
    for (const testCase of requestDisambiguationCases) {
      const acpPrompt = engineAcpPromptWithInstructions({
        prompt: testCase.request,
        state: {
          interactionMode: "default",
          hasEngineMcp: true,
          hasDeviceTools: false,
        },
      });
      assertAgentCreationRules(acpPrompt);
      assert.include(acpPrompt, "acp-mcp-call nabla_skills_read");
      assert.include(acpPrompt, `<user_request>\n${testCase.request}\n</user_request>`);
    }

    const openCodePrompt = engineOrchestrationSystemPrompt(true, false);
    assert.isDefined(openCodePrompt);
    assertAgentCreationRules(openCodePrompt!);
    assert.equal(engineOrchestrationSystemPrompt(false, false), NABLA_CAPABILITY_INSTRUCTIONS);

    const promptPrepended = engineOrchestrationPrompt({
      prompt: "지금 여기서 agent 하나 만들어줘",
      hasEngineMcp: true,
      hasDeviceTools: false,
      orchestrationDelivered: false,
      deviceInstructionsDelivered: false,
    });
    assertAgentCreationRules(promptPrepended);
  });
});

describe("Nabla skill-save and ordinary-coding guidance", () => {
  const assertCompoundSkillGuidance = (text: string) => {
    for (const phrase of [
      "Saving a reusable Nabla skill with evals",
      "nabla_skills_save",
      "nabla_tools_save",
      "Nabla Studio skill",
      "observable Checks, plus ≥1 eval definition",
      "loose `SKILL.md`",
      "With `propose_skill_with_evals`, stage a pending proposal only (no immediate `save_skill` or `save_eval`)",
      "Studio › Skills > Pending proposals",
      "`nabla skills propose <file>` (run it only if writable CLI access and task permit; never in Plan or read-only mode)",
      "Never claim saved before an approval receipt or tested without an eval run.",
    ]) {
      assert.include(text, phrase);
    }
    for (const forbidden of [
      "If this session has a Nabla skill-authoring tool, use it and report registered IDs only after an approved save",
      "point the user to Studio › Skills or Del (Nabla's design assistant) to save it",
    ]) {
      assert.notInclude(text, forbidden);
    }
  };

  it("exempts Nabla memory and skills from ordinary coding tasks and routes reusable skill-save requests across shared, ACP, and OpenCode surfaces", () => {
    assert.notInclude(
      NABLAENGINE_ORCHESTRATION_INSTRUCTIONS,
      "Ordinary coding tasks need no Nabla tools.",
    );
    assert.include(
      NABLAENGINE_ORCHESTRATION_INSTRUCTIONS,
      "Ordinary coding tasks need no Nabla orchestration tools",
    );
    assert.include(NABLAENGINE_ORCHESTRATION_INSTRUCTIONS, "still check Nabla memory and skills");
    assertCompoundSkillGuidance(NABLAENGINE_ORCHESTRATION_INSTRUCTIONS);

    // ACP (Default and Plan modes) with engine MCP enabled
    for (const interactionMode of ["default", "plan"] as const) {
      const acp = engineAcpPromptWithInstructions({
        prompt: "Save this workflow as a reusable Nabla skill.",
        state: {
          interactionMode,
          hasEngineMcp: true,
          hasDeviceTools: false,
          hasNablaMemory: true,
        },
      });
      assertCompoundSkillGuidance(acp);
    }

    // OpenCode (system prompt and prompt-carried helper)
    const openCodeSystem = engineOrchestrationSystemPrompt(true, false);
    assert.isDefined(openCodeSystem);
    assertCompoundSkillGuidance(openCodeSystem!);
    assert.notInclude(engineOrchestrationSystemPrompt(false, false), "nabla_memory_search");

    const openCodePrompt = engineOrchestrationPrompt({
      prompt: "Save this workflow as a reusable Nabla skill.",
      hasEngineMcp: true,
      hasDeviceTools: false,
      orchestrationDelivered: false,
      deviceInstructionsDelivered: false,
    });
    assertCompoundSkillGuidance(openCodePrompt);
  });

  it("omits memory write advice in read-only Plan mode across ACP and OpenCode helpers", () => {
    const acpPlan = engineAcpPromptWithInstructions({
      prompt: "Inspect prior decisions.",
      state: {
        interactionMode: "plan",
        hasEngineMcp: true,
        hasDeviceTools: false,
        hasNablaMemory: true,
      },
    });
    assert.include(acpPlan, NABLA_MEMORY_READ_ONLY_INSTRUCTIONS);
    assert.include(acpPlan, "nabla-capability");
    assert.notInclude(acpPlan, "nabla_memory_write");

    const openCodeReadOnly = engineOrchestrationSystemPrompt(true, false, true, true);
    assert.isDefined(openCodeReadOnly);
    assert.include(openCodeReadOnly!, NABLA_MEMORY_READ_ONLY_INSTRUCTIONS);
    assert.notInclude(openCodeReadOnly!, "nabla_memory_write");

    const promptReadOnly = engineOrchestrationPrompt({
      prompt: "Plan the change.",
      hasEngineMcp: true,
      hasDeviceTools: false,
      hasNablaMemory: true,
      nablaMemoryReadOnly: true,
      orchestrationDelivered: false,
      deviceInstructionsDelivered: false,
    });
    assert.include(promptReadOnly, NABLA_MEMORY_READ_ONLY_INSTRUCTIONS);
    assert.notInclude(promptReadOnly, "nabla_memory_write");
  });

  it("emits only changed ACP sections when mode, device access, or memory changes mid-session", () => {
    const baseState = {
      interactionMode: "default",
      hasEngineMcp: true,
      hasDeviceTools: false,
      hasNablaMemory: true,
      nablaMemoryReadOnly: false,
    } as const;

    const toPlan = engineAcpPromptWithInstructions({
      prompt: "Plan the refactor.",
      state: { ...baseState, interactionMode: "plan" },
      previousState: baseState,
    });
    assert.include(toPlan, "## Nabla interaction mode: Plan");
    assert.include(toPlan, "replaces any earlier <nabla_memory> instructions");
    assert.notInclude(toPlan, "## Nabla browser");
    assert.notInclude(toPlan, "## Nabla orchestration");
    assert.notInclude(toPlan, "ACP fallback:");

    const withDevices = engineAcpPromptWithInstructions({
      prompt: "Open simulator.",
      state: { ...baseState, hasDeviceTools: true },
      previousState: baseState,
    });
    assert.include(withDevices, NABLAENGINE_DEVICE_TOOL_INSTRUCTIONS);
    assert.notInclude(withDevices, "## Nabla interaction mode:");
    assert.notInclude(withDevices, "## Nabla orchestration");
    assert.notInclude(withDevices, "ACP fallback:");

    const removedDevices = engineAcpPromptWithInstructions({
      prompt: "Continue coding.",
      state: baseState,
      previousState: { ...baseState, hasDeviceTools: true },
    });
    assert.equal(removedDevices, "Continue coding.");
  });
});

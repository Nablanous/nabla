import { assert, it } from "@effect/vitest";
import {
  NABLA_CAPABILITY_INSTRUCTIONS,
  NABLA_STUDIO_SAVE_TOOLS,
  NABLA_STUDIO_TOOL_GUIDE,
} from "./capabilityInstructions.ts";
import { nablaCapabilityOf } from "@nabla-engine/contracts";
import {
  NABLAENGINE_ORCHESTRATION_SECTIONS,
  engineAcpPromptWithInstructions,
  engineOrchestrationPrompt,
  engineOrchestrationSystemPrompt,
} from "./orchestrationInstructions.ts";

it("selects the advertised Studio save tool independently for each kind", () => {
  assert.deepEqual(NABLA_STUDIO_SAVE_TOOLS, {
    skill: "nabla_skills_save",
    tool: "nabla_tools_save",
  });
  assert.include(NABLAENGINE_ORCHESTRATION_SECTIONS, NABLA_CAPABILITY_INSTRUCTIONS);
  for (const text of [
    "스킬은 nabla_skills_save(instructions)",
    "툴은 nabla_tools_save(operation)",
    "target_agent_id",
    "baseVersion",
    "nabla_tools_search",
    "nabla_tools_read",
    "nabla_tools_call",
    "tool_search",
    "해당 저장 툴이 미노출일 때만",
    "nabla-capability",
  ]) {
    assert.include(NABLA_CAPABILITY_INSTRUCTIONS, text);
  }
  for (const name of Object.values(NABLA_STUDIO_SAVE_TOOLS)) {
    assert.include(NABLA_STUDIO_TOOL_GUIDE, name);
  }
  assert.include(NABLA_STUDIO_TOOL_GUIDE, "Only if that tool is absent");
  assert.include(NABLA_STUDIO_TOOL_GUIDE, "build_capability");
});

it("saves a procedure worth using again without being asked, and nothing else without a card", () => {
  const rule = NABLA_CAPABILITY_INSTRUCTIONS.split("\n").find((line) =>
    line.startsWith("스킬 저장만 카드가 없다"),
  );
  for (const text of [
    "청하지 않아도 저장한다",
    "nabla_skills_search",
    "nabla_skills_save",
    "Studio › Skills에 있다고 말한다",
    "이 대화에서만 쓸 것은 저장하지 않고",
    "에이전트에는 청할 때만 붙인다",
    "nabla_build_tools 카드까지다",
  ]) {
    assert.include(rule, text);
  }
  assert.include(
    NABLA_CAPABILITY_INSTRUCTIONS,
    "스킬 저장 말고는 사람의 카드 승인 없이는 실행 금지",
  );
  assert.include(NABLA_STUDIO_TOOL_GUIDE, "nabla_tools_save comes after card approval");
});

it("keeps investigation, authorization, and launch separate on both paths", () => {
  for (const text of [
    "추가 조사를 해봐도 될까요?",
    "파일·내부 설정 직접 수정 금지",
    "거절·오류·읽기 전용 제한을 우회하지 않는다",
    "사람의 카드 승인",
    "바로 사용해보실까요?",
  ]) {
    assert.include(NABLA_CAPABILITY_INSTRUCTIONS, text);
  }
});

it("gives each harness the same seven proposal rules once, including without MCP", () => {
  for (const key of [
    "agent_create",
    "team_create",
    "workflow_create",
    "tool_add",
    "skill_add",
    "plugin_add",
    "app_connect",
    "pending",
    "running",
    "succeeded",
    "failed",
    "declined",
    "글로만",
    "토큰·비밀값",
    "권한 부족·버전 충돌",
    "승인 없이는 실행 금지",
  ])
    assert.include(NABLA_CAPABILITY_INSTRUCTIONS, key);
  for (const hasEngineMcp of [true, false]) {
    const state = { hasEngineMcp, hasDeviceTools: false, interactionMode: "default" as const };
    for (const text of [
      engineAcpPromptWithInstructions({ prompt: "Build", state }),
      engineOrchestrationSystemPrompt(hasEngineMcp, false),
      engineOrchestrationPrompt({
        ...state,
        prompt: "Build",
        orchestrationDelivered: false,
        deviceInstructionsDelivered: false,
      }),
    ])
      assert.lengthOf(text.split(NABLA_CAPABILITY_INSTRUCTIONS), 2);
  }
  const example = NABLA_CAPABILITY_INSTRUCTIONS.split("\n").find((line) => line.startsWith("{"));
  assert.isDefined(
    nablaCapabilityOf({
      role: "assistant",
      completed: true,
      text: ["```nabla-capability", example, "```"].join("\n"),
    }),
  );
});

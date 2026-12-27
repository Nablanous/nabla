import {
  NABLA_BUILD_INPUTS,
  NABLA_CAPABILITY_ITEM_KINDS,
  decodeNablaCapabilityActionCard,
  isNablaCapabilityText,
  nablaCapabilityOf,
  nablaStudioAction,
  teamToolArguments,
  type NablaBuildCapabilityInput,
  type NablaBuildWorkflowInput,
  type NablaCapabilityActionCard,
  type NablaThreadItem,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";

import { resolveEngineMcpToolId } from "./engineMcpToolPresentation.ts";
import { compactDynamicToolOutput } from "./toolOutput.ts";

// 표시 데이터만 만든다. 원본 제안, 승인, 실행은 서로 다른 경계다.
function pending(view: Omit<NablaCapabilityActionCard, "status" | "result" | "error_message">) {
  return decodeNablaCapabilityActionCard({ ...view, status: "pending" });
}

export function proposalItemAction(
  item: NablaBuildCapabilityInput["items"][number],
  exposed: ReadonlySet<string> | undefined,
): NablaCapabilityActionCard["action"] {
  if (item.kind === "skill" || item.kind === "tool") {
    // v1 레시피를 Studio 저장 인자로 바꾸거나, 노출된 툴의 대체 승인으로 쓰지 않는다.
    return nablaStudioAction(item.kind, exposed) === "capability" ? "capability" : "unsupported";
  }
  if (item.kind === "app" || item.provider === "app") return "connect_app";
  return item.provider === "mcp" ? "capability" : "unsupported";
}

// 검토 전에는 제안된 전체 목록, 검토 후에는 사용자가 선택한 항목만 투영한다.
export function proposalCards(
  { agent, items, model, effort }: NablaBuildCapabilityInput,
  exposed: ReadonlySet<string> | undefined,
  target?: string,
): ReadonlyArray<NablaCapabilityActionCard> {
  // 새 에이전트는 묶음 승인이다. 등록 전에 앱 연결 버튼을 따로 내지 않는다.
  if (agent) {
    const apps = items
      .filter((item) => item.kind === "app" || item.provider === "app")
      .map((item) => item.id);
    const blocked = items.some((item) => proposalItemAction(item, exposed) === "unsupported");
    return [
      pending({
        id: agent.id,
        kind: "agent_create",
        mode: "create",
        title: agent.name,
        icon: "bot",
        action: blocked ? "unsupported" : "capability",
        ...(apps.length ? { requires: { apps } } : {}),
        ...(model ? { model } : {}),
        ...(effort ? { effort } : {}),
      }),
    ];
  }
  return items.map((item) => {
    const targetId = target ?? item.target_agent_id;
    return pending({
      id: item.id,
      kind: NABLA_CAPABILITY_ITEM_KINDS[item.kind],
      mode: item.mode,
      title: item.title,
      subtitle: item.description,
      icon: item.icon,
      ...(targetId ? { target_agent_id: targetId } : {}),
      ...(item.target_agent_name ? { target_agent_name: item.target_agent_name } : {}),
      action: proposalItemAction(item, exposed),
    });
  });
}

export function nablaCapabilityMessageOf(
  message: Parameters<typeof nablaCapabilityOf>[0],
  exposed: ReadonlySet<string> | undefined,
): Pick<NablaThreadItem, "suggestion" | "capabilityCards"> {
  const suggestion = nablaCapabilityOf(message);
  if (!suggestion) return {};
  try {
    return { suggestion, capabilityCards: proposalCards(suggestion, exposed) };
  } catch {
    // 유효하지 않은 카드는 원문이나 오류를 노출하지 않고 일반 대화로 둔다.
    return {};
  }
}

const isInput = Schema.is(Schema.Record(Schema.String, Schema.Unknown));
const buildCall = <T extends keyof typeof NABLA_BUILD_INPUTS>(tool: T) =>
  Schema.Struct({ tool: Schema.Literal(tool), input: NABLA_BUILD_INPUTS[tool] });
const decodeBuild = Schema.decodeUnknownOption(
  Schema.toCodecJson(
    Schema.Union([
      buildCall("nabla_build_agent"),
      buildCall("nabla_build_team"),
      buildCall("nabla_build_workflow"),
    ]),
  ),
  { onExcessProperty: "error" },
);

// 실시간 대화와 헤드리스 조회가 같은 완료된 빌더 호출을 읽는다. 배치는 호스트만 정한다.
export function nablaBuilderCardsOf(
  item: Pick<
    Extract<OrchestrationV2TurnItem, { type: "dynamic_tool" }>,
    "status" | "toolName" | "input" | "output" | "outputOmitted"
  >,
  apiAgent?: (id: string) => boolean,
): ReadonlyArray<NablaCapabilityActionCard> {
  if (item.status !== "completed" || item.outputOmitted) return [];
  const tool = resolveEngineMcpToolId(item.toolName);
  if (!tool?.startsWith("nabla_build_") || !isInput(item.input)) return [];
  if (compactDynamicToolOutput(item.output)?.isError) return [];
  const call = decodeBuild({ tool, input: teamToolArguments(tool, item.input) });
  if (call._tag === "None" || !isNablaCapabilityText(JSON.stringify(call.value.input))) return [];
  try {
    const { tool: name, input } = call.value;
    if (name === "nabla_build_agent") {
      return input.agents.map((agent) =>
        pending({
          id: agent.id,
          title: agent.name,
          kind: "agent_create",
          mode: "create",
          icon: agent.profileIcon ?? "bot",
          ...(agent.profileColor ? { color: agent.profileColor } : {}),
          ...(agent.profileHead ? { head: agent.profileHead } : {}),
          ...(agent.model ? { model: agent.model } : {}),
          ...(agent.effort ? { effort: agent.effort } : {}),
          action: apiAgent?.(agent.id) ? "register_api_agent" : "register_agent",
        }),
      );
    }
    const workflow = (value: NablaBuildWorkflowInput) =>
      pending({
        id: value.id,
        title: value.name,
        icon: "workflow",
        kind: "workflow_create",
        mode: "create",
        action: "save_structure",
      });
    if (name === "nabla_build_workflow") return [workflow(input)];
    return [
      pending({
        id: input.id,
        title: input.name,
        icon: "users",
        kind: "team_create",
        mode: "create",
        action: "save_structure",
      }),
      ...(input.workflow ? [workflow(input.workflow)] : []),
    ];
  } catch {
    return [];
  }
}

export function nablaCapabilityTurnOf(
  item: OrchestrationV2TurnItem,
  exposed: ReadonlySet<string> | undefined,
  apiAgent?: (id: string) => boolean,
): Pick<NablaThreadItem, "suggestion" | "capabilityCards"> {
  if (item.status !== "completed") return {};
  if (item.type === "assistant_message") {
    if (item.streaming || item.textOmitted || (item.phase && item.phase !== "final_answer"))
      return {};
    return nablaCapabilityMessageOf(
      { role: "assistant", completed: true, text: item.text },
      exposed,
    );
  }
  if (item.type !== "dynamic_tool" || item.toolNonExecutionKind) return {};
  const capabilityCards = nablaBuilderCardsOf(item, apiAgent);
  return capabilityCards.length ? { capabilityCards } : {};
}

import type { NablaBuildTeamInput, NablaBuildWorkflowInput } from "@nabla-engine/contracts";
import {
  bindCapabilityAction,
  nablaCapabilityActions,
  type CapabilityHost,
} from "@nabla-engine/shared/nablaCapabilityActions";

import { stepsInOrder } from "./buildCard.logic";
import type { AgentModel, NablaBuilder } from "./builderHost";

type Agent = Parameters<NablaBuilder["saveAgent"]>[0];

// 기존 빌더와 한 줄 카드가 같은 검토본과 저장 경로를 쓴다.
export async function registerAgent(
  builder: NablaBuilder,
  ...args: Parameters<NablaBuilder["saveAgent"]>
) {
  const receipt = await builder.saveAgent(...args);
  if (receipt.agentId !== args[0].id) throw new Error("Couldn't verify the new agent");
  return receipt;
}

export function saveTeam(
  builder: NablaBuilder,
  team: NablaBuildTeamInput,
  opens: ReadonlyArray<string> = [],
) {
  const { workflow: _workflow, ...dynamic } = team;
  return builder.saveTeam({ ...dynamic, mode: "dynamic" }, opens);
}

export const plannedWorkflow = (workflow: NablaBuildWorkflowInput) => ({
  ...workflow,
  mode: "workflow" as const,
  steps: stepsInOrder(workflow.steps),
});

// 로컬 채팅에서만 호스트를 넘긴다. 도구 목록과 권한은 누르는 순간에도 다시 확인한다.
export function createBuilderActions(
  builder: NablaBuilder,
  session: Pick<CapabilityHost, "canWrite" | "exposed" | "openAgent" | "saveStudio" | "threadId">,
) {
  const actions = nablaCapabilityActions({
    ...session,
    apps: builder.apps,
    ...(builder.decideCapability
      ? { post: (_path, decision) => builder.decideCapability!(decision) }
      : {}),
  });
  return {
    ...actions,
    agent(input: Agent, place: AgentModel) {
      const [agent, model] = structuredClone([input, place] as const);
      const api = model.kind === "api";
      return bindCapabilityAction(
        session,
        {
          id: agent.id,
          title: agent.name,
          kind: "agent_create",
          mode: "create",
          icon: agent.profileIcon ?? "bot",
          ...(agent.profileColor ? { color: agent.profileColor } : {}),
          ...(agent.profileHead ? { head: agent.profileHead } : {}),
          ...(model.model ? { model: model.model } : {}),
          ...(model.effort ? { effort: model.effort } : {}),
          action: api ? "register_api_agent" : "register_agent",
        },
        async () => {
          const { agentId, instanceId, defaultProjectId, chatAvailable } = await registerAgent(
            builder,
            agent,
            model,
          );
          return {
            status: "succeeded",
            result: {
              id: agentId,
              agentId,
              defaultProjectId,
              ...(!api && chatAvailable && instanceId === "nabla-" + agentId
                ? { launch: { action: "openAgent" as const, agentId, instanceId } }
                : {}),
            },
          };
        },
      );
    },
    team(input: NablaBuildTeamInput) {
      const team = structuredClone(input);
      return bindCapabilityAction(
        session,
        {
          id: team.id,
          title: team.name,
          icon: "users",
          kind: "team_create",
          mode: "create",
          action: "save_structure",
        },
        async () => {
          await saveTeam(builder, team);
          return { status: "succeeded", result: { id: team.id } };
        },
      );
    },
    workflow(input: NablaBuildWorkflowInput) {
      const workflow = plannedWorkflow(structuredClone(input));
      return bindCapabilityAction(
        session,
        {
          id: workflow.id,
          title: workflow.name,
          icon: "workflow",
          kind: "workflow_create",
          mode: "create",
          action: "save_structure",
        },
        async () => {
          await builder.saveWorkflow(workflow);
          return { status: "succeeded", result: { id: workflow.id } };
        },
      );
    },
  };
}

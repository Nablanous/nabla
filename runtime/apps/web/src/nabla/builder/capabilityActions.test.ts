import { expect, it, vi } from "vite-plus/test";
import { createBuilderActions } from "./capabilityActions";
import type { NablaBuilder } from "./builderHost";

function setup() {
  const saveAgent = vi.fn<NablaBuilder["saveAgent"]>(async ({ id }) => ({
    agentId: id,
    instanceId: "nabla-" + id,
    defaultProjectId: null,
    chatAvailable: true,
  }));
  const saveTeam = vi.fn<NablaBuilder["saveTeam"]>(async () => {});
  const saveWorkflow = vi.fn<NablaBuilder["saveWorkflow"]>(async () => {});
  const openAgent = vi.fn();
  const builder = { saveAgent, saveTeam, saveWorkflow, apps: {} } as unknown as NablaBuilder;
  const actions = createBuilderActions(builder, {
    canWrite: () => true,
    exposed: () => new Set(),
    openAgent,
  });
  return { actions, saveAgent, saveTeam, saveWorkflow, openAgent };
}
const agent = {
  id: "review",
  name: "Reviewer",
  description: "Review drafts.",
  instructions: "Check structure.",
  items: [],
};
const model = { base: "base", model: "default", effort: "high" };
it("binds registration to the reviewed model and opens only a verified chat-capable receipt", async () => {
  const h = setup();
  const input = { ...agent };
  const card = h.actions.agent(input, model);
  input.name = "Changed";
  expect(card.current()).toMatchObject({
    kind: "agent_create",
    action: "register_agent",
    model: "default",
    effort: "high",
  });
  expect(card.tryNow()).toBe(false);
  await Promise.all([card.approve(), card.approve()]);
  expect(h.saveAgent).toHaveBeenCalledExactlyOnceWith(agent, model);
  expect(card.current().result).toMatchObject({
    agentId: "review",
    launch: { agentId: "review", instanceId: "nabla-review" },
  });
  expect(h.openAgent).not.toHaveBeenCalled();
  expect(card.tryNow()).toBe(true);
  expect(h.openAgent).toHaveBeenCalledExactlyOnceWith("review");
  const api = h.actions.agent(agent, { ...model, kind: "api" });
  expect((await api.approve()).action).toBe("register_api_agent");
  expect(api.tryNow()).toBe(false);
  h.saveAgent.mockResolvedValueOnce({
    agentId: "other",
    instanceId: null,
    chatAvailable: false,
    defaultProjectId: null,
  });
  expect((await h.actions.agent(agent, model).approve()).status).toBe("failed");
});
it("keeps the dynamic team and workflow approvals independent and orders the steps", async () => {
  const h = setup();
  const workflow = {
    id: "check",
    name: "Check",
    description: "Review drafts",
    steps: [
      { id: "one", name: "Draft", agent: "writer", task: "Write" },
      { id: "two", name: "Review", agent: "review", task: "Review" },
    ],
  };
  const team = {
    id: "editors",
    name: "Editors",
    goal: "Edit",
    lead: "review",
    members: [
      { agent: "writer", role: "Write" },
      { agent: "review", role: "Edit" },
    ],
  };
  const dynamic = h.actions.team({ ...team, workflow });
  const flow = h.actions.workflow(workflow);
  expect(h.saveTeam).not.toHaveBeenCalled();
  expect((await dynamic.approve()).result?.id).toBe("editors");
  expect(h.saveTeam).toHaveBeenCalledExactlyOnceWith({ ...team, mode: "dynamic" }, []);
  expect(h.saveWorkflow).not.toHaveBeenCalled();
  expect((await flow.approve()).result?.id).toBe("check");
  expect(h.saveWorkflow.mock.calls[0]?.[0].steps.map((s) => s.after)).toEqual([[], ["one"]]);
});

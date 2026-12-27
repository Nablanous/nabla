import { NABLA_STUDIO_SAVE_TOOLS, decodeNablaCapabilityActionCard } from "@nabla-engine/contracts";
import { expect, it } from "vite-plus/test";
import { nablaBuilderCardsOf, nablaCapabilityMessageOf } from "./nablaCapabilityCards.ts";

const item = {
  id: "notes",
  title: "Notes",
  icon: "book",
  description: "Check notes.",
  mode: "attach",
  target_agent_id: "editor",
  status: "pending",
};
const message = (items: unknown[], extra = {}) => ({
  role: "assistant",
  completed: true,
  text: [
    "```nabla-capability",
    JSON.stringify({
      version: 1,
      type: "capability_suggestion",
      id: "plan",
      question: "Add?",
      reason: "Review",
      items,
      ...extra,
    }),
    "```",
  ].join("\n"),
});

const agent = {
  id: "editor",
  name: "Editor",
  description: "Review.",
  instructions: "Check spelling.",
};
const part = {
  id: "notion",
  kind: "app",
  mode: "attach",
  title: "Notion",
  description: "Reads the notes.",
  icon: "notion",
  step: "Read the notes",
  reason: "You mentioned it",
};
const workflow = {
  id: "check",
  name: "Check",
  description: "Check text.",
  steps: [{ id: "review", name: "Review", agent: "editor", task: "Inspect notes." }],
};
const team = {
  id: "desk",
  name: "Desk",
  lead: "editor",
  goal: "Publish.",
  members: [
    { agent: "editor", role: "Review" },
    { agent: "writer", role: "Write" },
  ],
};
const build = (toolName: string, input: unknown) => ({
  toolName,
  input,
  status: "completed" as const,
  output: { shown: true, next: "Wait." },
});

it.each([
  [
    "mcp__nabla-engine__nabla_build_agent",
    { agents: [{ ...agent, items: [part] }] },
    "agent_create",
    "register_agent",
  ],
  ["nabla-engine.nabla_build_team", team, "team_create", "save_structure"],
  ["nabla_build_workflow", workflow, "workflow_create", "save_structure"],
] as const)("projects a validated %s without its payload", (name, input, kind, action) => {
  const cards = nablaBuilderCardsOf(build(name, input));
  expect(cards).toHaveLength(1);
  expect(decodeNablaCapabilityActionCard(cards[0])).toMatchObject({
    action,
    kind,
    status: "pending",
    mode: "create",
  });
  expect(JSON.stringify(cards)).not.toMatch(/instructions|steps|members|output|endpoint/u);
});

it("separates nested workflow approval and uses only host placement for API registration", () => {
  expect(
    nablaBuilderCardsOf(build("nabla_build_team", { ...team, workflow })).map((c) => c.kind),
  ).toEqual(["team_create", "workflow_create"]);
  const agents = [agent, { ...agent, id: "writer" }];
  expect(
    nablaBuilderCardsOf(build("nabla_build_agent", { agents }), (id) => id === "writer").map(
      (c) => c.action,
    ),
  ).toEqual(["register_agent", "register_api_agent"]);
});

it.each([
  ["tool", undefined, "tool_add", "capability"],
  ["skill", undefined, "skill_add", "capability"],
  ["plugin", "mcp", "plugin_add", "capability"],
  ["plugin", "app", "plugin_add", "connect_app"],
  ["plugin", "manual", "plugin_add", "unsupported"],
  ["oss_program", "manual", "plugin_add", "unsupported"],
  ["app", undefined, "app_connect", "connect_app"],
] as const)("routes %s via %s from a complete proposal", (kind, provider, cardKind, action) => {
  const result = nablaCapabilityMessageOf(message([{ ...item, kind, provider }]), new Set());
  const { description, ...fields } = item;
  expect(result.capabilityCards).toStrictEqual([
    {
      ...fields,
      subtitle: description,
      action,
      kind: cardKind,
    },
  ]);
});

it("keeps new agent connections bundled until registration and explicit consent", () => {
  const proposal = message([{ ...item, kind: "app" }], { agent });
  expect(nablaCapabilityMessageOf(proposal, new Set()).capabilityCards).toEqual([
    {
      id: "editor",
      title: "Editor",
      kind: "agent_create",
      icon: "bot",
      mode: "create",
      action: "capability",
      status: "pending",
      requires: { apps: ["notes"] },
    },
  ]);
});

it("never offers an approval fallback for an exposed or unknown save tool", () => {
  const proposal = message([
    { ...item, kind: "skill" },
    { ...item, kind: "tool", id: "read" },
  ]);
  const actions = (exposed?: ReadonlySet<string>) =>
    nablaCapabilityMessageOf(proposal, exposed).capabilityCards?.map((c) => c.action);
  expect(actions()).toEqual(["unsupported", "unsupported"]);
  expect(actions(new Set([NABLA_STUDIO_SAVE_TOOLS.skill]))).toEqual(["unsupported", "capability"]);
  expect(actions(new Set([NABLA_STUDIO_SAVE_TOOLS.tool]))).toEqual(["capability", "unsupported"]);
  expect(actions(new Set(Object.values(NABLA_STUDIO_SAVE_TOOLS)))).toEqual([
    "unsupported",
    "unsupported",
  ]);
  const bundled = message([{ ...item, kind: "skill" }], { agent });
  expect(
    nablaCapabilityMessageOf(bundled, new Set([NABLA_STUDIO_SAVE_TOOLS.skill])).capabilityCards?.[0]
      ?.action,
  ).toBe("unsupported");
});

it("drops incomplete, forged, credential-bearing and unsuccessful inputs", () => {
  const request = { ...item, kind: "app" };
  const proposal = message([request]);
  for (const invalid of [
    { ...proposal, role: "user" },
    { ...proposal, completed: false },
    message([request], { action: "register_agent" }),
    message([request], { token: "omitted" }),
    ...[
      { action: "other" },
      { password: "omitted" },
      { status: "succeeded" },
      { title: "Authorization: omitted" },
      { description: "https://example.invalid" },
    ].map((patch) => message([{ ...request, ...patch }])),
  ])
    expect(nablaCapabilityMessageOf(invalid, new Set())).toEqual({});
  const call = build("nabla_build_agent", { agents: [agent] });
  for (const invalid of [
    { ...call, status: "running" as const },
    { ...call, outputOmitted: true },
    { ...call, toolName: "mcp__other__nabla_build_agent" },
    { ...call, output: { isError: true } },
    ...[
      { action: "register_api_agent" },
      { apiKey: "omitted" },
      { instructions: "token=omitted" },
    ].map((patch) => build("nabla_build_agent", { agents: [{ ...agent, ...patch }] })),
  ])
    expect(nablaBuilderCardsOf(invalid)).toEqual([]);
});

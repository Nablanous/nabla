import { NABLA_STUDIO_SAVE_TOOLS } from "./nabla.ts";
import { expect, it } from "@effect/vitest";
import * as Schema from "effect/Schema";
import {
  nablaCapabilityOf,
  decodeNablaCapabilityActionCard,
  NABLA_CAPABILITY_CONNECTION_STATUS,
  NABLA_CAPABILITY_ITEM_KINDS,
  NABLA_CAPABILITY_ITEM_STATUS,
  nablaStudioAction,
  NablaCapabilityDecision,
  NablaCapabilityResult,
} from "./nablaCapability.ts";

const valid = Schema.is(NablaCapabilityDecision);
const isResult = Schema.is(NablaCapabilityResult);

const item = {
  id: "deduplicate",
  title: "Deduplicate",
  description: "Keep first occurrences.",
  icon: "layers",
  kind: "tool",
  mode: "create",
  status: "pending",
  template: "unique_lines",
};
const card = {
  version: 1,
  type: "capability_suggestion",
  id: "proposal",
  question: "Add it?",
  reason: "Repeated imports",
  items: [item],
};
const message = (value: unknown) => ({
  role: "assistant",
  completed: true,
  text: ["```nabla-capability", JSON.stringify(value), "```"].join("\n"),
});

it("accepts only complete pending assistant proposals, never quotes or arbitrary commands", () => {
  expect(nablaCapabilityOf(message(card))).toEqual(card);
  const said = { ...item, step: "Clean the list", reason: "Same steps every time" };
  expect(nablaCapabilityOf(message({ ...card, items: [said] }))?.items).toEqual([said]);
  expect(nablaCapabilityOf({ ...message(card), completed: false })).toBeUndefined();
  expect(nablaCapabilityOf({ ...message(card), role: "user" })).toBeUndefined();
  expect(
    nablaCapabilityOf({ ...message(card), text: "Example " + message(card).text }),
  ).toBeUndefined();
  for (const bad of [
    { ...card, version: 2 },
    { ...card, reason: "Authorization: omitted" },
    { ...card, items: [item, item] },
    ...[
      { status: "applied" },
      { command: "no" },
      { template: undefined },
      { icon: "../file" },
      { step: "x".repeat(41) },
      { reason: "x".repeat(49) },
      { kind: "app" },
      { id: "../x" },
    ].map((change) => ({ ...card, items: [{ ...item, ...change }] })),
  ])
    expect(nablaCapabilityOf(message(bad))).toBeUndefined();
});

it("normalizes fallback skill tools and line arrays while keeping safety boundaries strict", () => {
  const skillItem = (skill: Record<string, unknown>) => ({
    ...card,
    items: [
      {
        id: "organize_notes",
        title: "Organize notes",
        description: "Turn messy notes into action items.",
        icon: "list-checks",
        kind: "skill",
        mode: "create",
        status: "pending",
        skill,
      },
    ],
  });
  const baseSkill = {
    whenToUse: "When notes need organizing.",
    tools: [],
    task: "Summarize notes.",
    procedure: ["1. Read.", "2. List tasks."],
    checks: ["- No invented dates."],
  };

  const normalized = nablaCapabilityOf(message(skillItem(baseSkill)));
  expect(normalized?.items[0]?.skill).toEqual({
    whenToUse: "When notes need organizing.",
    tools: "none",
    task: "Summarize notes.",
    procedure: "1. Read.\n2. List tasks.",
    checks: "- No invented dates.",
  });
  expect(
    nablaCapabilityOf(message(skillItem({ ...baseSkill, tools: ["shell", "web"] })))?.items[0]
      ?.skill?.tools,
  ).toBe("shell, web");
  expect(
    nablaCapabilityOf(message(skillItem({ ...baseSkill, tools: "   " })))?.items[0]?.skill?.tools,
  ).toBe("none");

  for (const badSkill of [
    { ...baseSkill, tools: [123] },
    { ...baseSkill, tools: ["shell\nweb"] },
    { ...baseSkill, tools: ["token=sk-secret-value"] },
    { ...baseSkill, procedure: [] },
    { ...baseSkill, checks: ["   "] },
  ]) {
    expect(nablaCapabilityOf(message(skillItem(badSkill)))).toBeUndefined();
  }
});

it("binds explicit selections and targets and returns a separate launch action", () => {
  const decision = {
    threadId: "t",
    messageId: "m",
    suggestion: card,
    action: "accept",
    selected_ids: [item.id],
    target_agent_id: "cad",
  };
  expect(valid(decision)).toBe(true);
  expect(valid({ ...decision, selected_ids: ["missing"] })).toBe(false);
  expect(valid({ ...decision, target_agent_id: undefined })).toBe(false);
  expect(valid({ ...decision, action: "dismiss" })).toBe(false);
  expect(valid({ threadId: "t", messageId: "m", suggestion: card, action: "dismiss" })).toBe(true);
  expect(
    isResult({
      version: 1,
      id: "proposal",
      status: "applied",
      items: [{ id: item.id, status: "applied" }],
      agentId: "cad",
      profile_icon: "wrench",
      profile_color: "blue",
      profile_head: "helmet",
      launch: { action: "openAgent", agentId: "cad", instanceId: "nabla-cad" },
    }),
  ).toBe(true);
});

it("routes each Studio kind only when its own save tool is exposed", () => {
  const { skill, tool } = NABLA_STUDIO_SAVE_TOOLS;
  expect(NABLA_CAPABILITY_ITEM_KINDS.skill).toBe("skill_add");
  expect(NABLA_CAPABILITY_ITEM_KINDS.tool).toBe("tool_add");
  for (const kind of ["tool", "skill"] as const) {
    expect(nablaStudioAction(kind, undefined)).toBe("unsupported");
    expect(nablaStudioAction(kind, new Set())).toBe("capability");
    expect(nablaStudioAction(kind, new Set([skill, tool]))).toBe(NABLA_STUDIO_SAVE_TOOLS[kind]);
  }
  expect(nablaStudioAction("skill", new Set([tool]))).toBe("capability");
  expect(nablaStudioAction("tool", new Set([tool]))).toBe(tool);
  expect(NABLA_CAPABILITY_CONNECTION_STATUS.connected).toBe("succeeded");
  expect(NABLA_CAPABILITY_CONNECTION_STATUS.needs_sign_in).toBe("running");
  expect(NABLA_CAPABILITY_ITEM_STATUS.dismissed).toBe("declined");
});

it("validates seven action kinds and rejects arbitrary endpoints, credentials and mismatched results", () => {
  const common = { id: "files", title: "Files", icon: "folder", status: "pending" };
  for (const [kind, action] of [
    ["agent_create", "register_agent"],
    ["team_create", "save_structure"],
    ["workflow_create", "save_structure"],
    ["tool_add", NABLA_STUDIO_SAVE_TOOLS.tool],
    ["skill_add", NABLA_STUDIO_SAVE_TOOLS.skill],
    ["plugin_add", "capability"],
    ["app_connect", "connect_app"],
  ] as const) {
    const value = { ...common, kind, action, mode: kind.endsWith("_create") ? "create" : "attach" };
    expect(decodeNablaCapabilityActionCard(value)).toEqual(value);
    for (const status of ["running", "succeeded", "failed", "declined"]) {
      const state = {
        ...value,
        status,
        ...(status === "failed" ? { error_message: "Try again." } : {}),
      };
      expect(decodeNablaCapabilityActionCard(state)).toEqual(state);
    }
  }
  const app = { ...common, kind: "app_connect", mode: "attach", action: "connect_app" };
  for (const patch of [
    { action: "register_agent" },
    { action: "https://example.invalid" },
    { status: "accepted" },
    { mode: "create" },
    { status: "failed" },
    { result: { id: "files" } },
    { token: "unexpected" },
    { requires: { credentials: "unexpected" } },
    { status: "failed", error_message: "Authorization: omitted" },
    {
      status: "succeeded",
      result: {
        id: "files",
        launch: { action: "openAgent", agentId: "other", instanceId: "nabla-other" },
      },
    },
  ])
    expect(() => decodeNablaCapabilityActionCard({ ...app, ...patch })).toThrow();
});

import * as Schema from "effect/Schema";
import * as SchemaTransformation from "effect/SchemaTransformation";
import * as Struct from "effect/Struct";

import {
  isNablaLabelText,
  NablaMcpToolSaveInput,
  NablaDecisionDefinition,
  NablaProfileIcon,
  NablaProfileColor,
  NablaProfileHead,
  type NablaToolCheckRequest,
} from "./nabla.ts";
import { RuntimeMode } from "./providerPolicy.ts";

// Inputs of the `nabla_build_*` MCP tools (interface section 10). The server checks them and the
// chat card is drawn from them, so the person's click saves exactly what the call said.

// Every agent session carries the tools' JSON schemas, and a filter is checked without being in them.
const line = (maximum: number) =>
  Schema.String.check(
    Schema.isMaxLength(maximum),
    Schema.makeFilter((value) => isNablaLabelText(value, maximum), {
      expected: "one line of text",
    }),
  );
const text = (maximum: number) =>
  Schema.String.check(
    Schema.isMaxLength(maximum),
    Schema.makeFilter((value) => value.trim().length > 0, { expected: "text" }),
  );

// A model often writes `crate-level-builder`. Refusing it makes the model send the whole plan again.
const NewId = Schema.String.pipe(
  Schema.decodeTo(
    Schema.String.check(Schema.isPattern(/^[a-z][a-z0-9_]{0,31}$/u)),
    SchemaTransformation.transform({
      decode: (value) =>
        value
          .trim()
          .toLowerCase()
          .replace(/[\s-]+/gu, "_"),
      encode: (value) => value,
    }),
  ),
).annotate({ description: "snake_case, 32 characters at most." });
const Icon = line(24);

/** An agent's id, or the instance id `nabla_agents_list` gives for it: `nabla-` and the agent's id. */
const AgentId = line(64).pipe(
  Schema.decodeTo(
    Schema.String,
    SchemaTransformation.transform({
      decode: (value) => value.replace(/^nabla-/u, ""),
      encode: (value) => value,
    }),
  ),
);

export const NablaBuildAskInput = Schema.Struct({
  question: line(120),
  description: Schema.optional(line(240)).annotate({
    description: "Short plain sentence explaining why this choice matters.",
  }),
  choices: Schema.optional(
    Schema.Array(
      Schema.Struct({
        label: line(48),
        icon: Icon.annotate({
          description: "Noun like search, zap, plug or wrench.",
        }),
        description: Schema.optional(line(160)).annotate({
          description: "Short plain sentence explaining this option.",
        }),
        badge: Schema.optional(line(24)).annotate({
          description: "Rare short tag like Recommended.",
        }),
      }),
    ).check(Schema.isMaxLength(8)),
  ),
  multiple: Schema.optional(Schema.Boolean),
  agentPicker: Schema.optional(Schema.Boolean),
});
export type NablaBuildAskInput = typeof NablaBuildAskInput.Type;

export const NablaBuildSkill = Schema.Struct({
  name: NewId,
  title: line(40),
  icon: Icon,
  description: line(200),
  whenToUse: line(300),
  tools: line(200).annotate({ description: "What it works with, like shell, web or Fusion." }),
  task: text(1_000),
  procedure: text(5_000),
  checks: text(1_000),
});
export type NablaBuildSkill = typeof NablaBuildSkill.Type;

// New code has a card of its own (`NablaBuildTool`), so an agent's plan never waits on its tests.
const tool = NablaMcpToolSaveInput.fields;
const newTool = Schema.Struct({
  id: tool.id,
  name: tool.name,
  description: tool.description,
  icon: tool.icon,
  operation: tool.operation,
  expression: tool.expression,
  serverId: tool.serverId,
  toolName: tool.toolName,
  model: tool.model,
});

const buildToolFields = {
  id: NewId,
  name: line(40),
  description: line(200),
  baseVersion: Schema.optional(line(64)).annotate({
    description: "The saved tool's `version`, to change that tool. Default: a new tool.",
  }),
};
const codeTool = Schema.Struct({
  ...buildToolFields,
  code: text(12_000),
  tests: Schema.Array(
    Schema.Struct({
      about: line(200),
      arguments: Schema.Record(Schema.String, Schema.Unknown),
      expect: Schema.optional(Schema.Unknown),
      contains: Schema.optional(line(300)),
      error: Schema.optional(line(300)),
      tolerance: Schema.optional(Schema.Finite),
    }),
  ).check(Schema.isMinLength(2), Schema.isMaxLength(12)),
});
export const NablaBuildTool = Schema.Union([
  codeTool,
  Schema.Struct({ ...buildToolFields, decision: NablaDecisionDefinition }),
]);
export type NablaBuildTool = typeof NablaBuildTool.Type;

/** What Studio saves for a tool from a card. */
export function studioToolOf(input: NablaBuildTool): NablaToolCheckRequest {
  const { id, name, description, baseVersion } = input;
  const fields = { id, name, description, ...(baseVersion === undefined ? {} : { baseVersion }) };
  return "decision" in input
    ? { ...fields, operation: "decision", decision: input.decision }
    : { ...fields, operation: "script", expression: input.code, tests: input.tests };
}

export const NablaBuildToolsInput = Schema.Struct({
  question: line(120),
  targetId: Schema.optional(AgentId).annotate({
    description: "A specialized agent that gets them. Any agent in Chat can call a saved tool.",
  }),
  tools: Schema.Array(NablaBuildTool).check(Schema.isMinLength(1), Schema.isMaxLength(6)),
});
export type NablaBuildToolsInput = typeof NablaBuildToolsInput.Type;

// 모델은 제안만 한다. 대상, 선택, 승인과 처리 결과는 카드가 현재 세션에서 다시 정한다.
const itemFields = {
  id: line(64),
  kind: Schema.Literals(["tool", "skill", "plugin", "app", "oss_program"]),
  mode: Schema.Literals(["attach", "create"]),
  title: line(64),
  description: line(160),
  icon: line(40),
  step: Schema.optional(line(40)).annotate({
    description: "The part of the job it does, in 2 to 4 words: Read the code.",
  }),
  reason: Schema.optional(line(48)).annotate({
    description: "Why it was picked, in 2 to 5 words: You mentioned it.",
  }),
  via: Schema.optional(Schema.Literals(["mcp", "app"])),
  template: Schema.optional(text(1200)),
};
export const NablaBuildItem = Schema.Struct({
  ...itemFields,
  selected: Schema.optional(Schema.Boolean),
  target_agent_id: Schema.optional(NewId),
});
export type NablaBuildItem = typeof NablaBuildItem.Type;

export const NablaProposalItem = Schema.Struct({
  ...itemFields,
  target_agent_id: NewId,
  target_agent_name: line(40),
  model: Schema.NullOr(line(128)),
  effort: Schema.NullOr(line(16)),
  selectable: Schema.Boolean,
  selected: Schema.Boolean,
  status: Schema.Literals(["pending", "accepted", "dismissed", "applied", "failed"]),
  error_message: Schema.optional(Schema.String),
});
export type NablaProposalItem = typeof NablaProposalItem.Type;

export const NablaAgentRegistration = Schema.Struct({
  agentId: NewId,
  instanceId: Schema.NullOr(Schema.String),
  defaultProjectId: Schema.NullOr(Schema.String),
  chatAvailable: Schema.Boolean,
});
export type NablaAgentRegistration = typeof NablaAgentRegistration.Type;

export const NablaBuildAgent = Schema.Struct({
  profileIcon: Schema.optional(NablaProfileIcon),
  profileColor: Schema.optional(NablaProfileColor),
  profileHead: Schema.optional(NablaProfileHead),
  effort: Schema.optional(line(16)),
  items: Schema.optional(Schema.Array(NablaBuildItem).check(Schema.isMaxLength(24))),
  id: NewId,
  name: line(40),
  description: line(300),
  instructions: text(8_000),
  researchSummary: Schema.optional(line(480)).annotate({
    description: "Opt-in findings for review only.",
  }),
  provider: Schema.optional(line(32)).annotate({
    description:
      "From the kit's `setup`, or the id the person asked for (e.g. claude, codex, antigravity for Gemini on their plan, deepseek, openrouter, xai, anthropic, openai, google, sakana).",
  }),
  model: Schema.optional(line(128)).annotate({
    description: "Exact model name to save. Default: this chat's model.",
  }),
  modelReason: Schema.optional(line(240)).annotate({
    description: "Why this model and effort, for the person.",
  }),
  access: Schema.optional(Schema.Literals(["read", "edits"])).annotate({
    description:
      "read (default) changes nothing, but on antigravity it asks before each change. edits changes files, and asks before commands.",
  }),
  runtimeMode: Schema.optional(RuntimeMode).annotate({
    description: "Initial permission ceiling. Defaults from access.",
  }),
  skills: Schema.optional(Schema.Array(line(64))).annotate({
    description: "Saved skills to attach, by name. Up to 3 with `newSkills`.",
  }),
  newSkills: Schema.optional(Schema.Array(NablaBuildSkill)),
  newTools: Schema.optional(Schema.Array(newTool)).annotate({
    description:
      "Save these tools in Studio and attach them to the new agent. For MCP include its server in tools.",
  }),
  tools: Schema.optional(Schema.Array(line(64))).annotate({
    description: "MCP server ids the `build_agent` skill lists.",
  }),
  apps: Schema.optional(Schema.Array(Schema.Struct({ id: line(64), name: line(40) }))).annotate({
    description: "Selected `nabla_apps_list` ids and names only.",
  }),
  check: Schema.optional(
    Schema.Struct({
      by: Schema.Literals(["tool", "program", "project", "skill", "again", "person"]),
      title: line(64),
      how: text(1_000),
      id: Schema.optional(line(64)),
    }),
  ).annotate({
    description:
      "How it checks its result before handing it over. By person: `title` says why nothing else can.",
  }),
  leftOut: Schema.optional(Schema.Array(line(64)).check(Schema.isMaxLength(5))).annotate({
    description: "The person's installed skills that fit this job and that it will not have.",
  }),
});
export type NablaBuildAgent = typeof NablaBuildAgent.Type;

export const AGENT_INSTRUCTIONS_MAX = 8_000;
const HANDOVER_HEADING = "## Before you hand it over";

/**
 * The saved instructions for a new agent: appends `check.how` under `## Before you hand it over`
 * unless only a person can check. Pure and idempotent so Details, save, away cards and matchesAgent
 * always see the exact same text.
 */
export function agentInstructions(agent: Pick<NablaBuildAgent, "instructions" | "check">): string {
  const { instructions, check } = agent;
  if (check === undefined || check.by === "person") return instructions;
  const suffix = `\n\n${HANDOVER_HEADING}\n${check.how.trim()}`;
  const trimmed = instructions.trimEnd();
  return trimmed.endsWith(suffix) ? trimmed : `${trimmed}${suffix}`;
}

/** Whether `check` refers to this card item (ready tools may omit the `studio_tool_` prefix). */
export function checkMatchesItem(
  check: NonNullable<NablaBuildAgent["check"]>,
  item: Pick<NablaBuildItem, "id" | "kind">,
): boolean {
  if (check.id === undefined) return false;
  if (check.by === "tool") {
    return item.kind === "tool" && (item.id === check.id || item.id === `studio_tool_${check.id}`);
  }
  if (check.by === "skill") {
    return item.kind === "skill" && item.id === check.id;
  }
  if (check.by === "program") {
    return (
      item.id === check.id ||
      (item.kind === "skill" && item.id === `use_${check.id.replaceAll("-", "_")}`)
    );
  }
  return false;
}

export const proposalKey = (item: Pick<NablaBuildItem, "id" | "kind">) => `${item.kind}:${item.id}`;

export const proposalBinding = (item: NablaBuildItem) =>
  item.kind === "app"
    ? "app"
    : item.kind === "skill"
      ? "skill"
      : item.kind === "tool"
        ? item.mode === "create"
          ? "custom"
          : item.id.startsWith("studio_tool_")
            ? "library"
            : "mcp"
        : item.via;

// 기존 카드의 배열을 계속 읽되, 같은 대상으로 들어온 설명은 새 항목에서 가져온다.
export function buildItemsFor(agent: NablaBuildAgent): ReadonlyArray<NablaBuildItem> {
  const items: NablaBuildItem[] = [...(agent.items ?? [])];
  const add = (item: NablaBuildItem) => {
    if (!items.some((entry) => proposalKey(entry) === proposalKey(item))) items.push(item);
  };
  for (const skill of agent.newSkills ?? [])
    add({
      id: skill.name,
      kind: "skill",
      mode: "create",
      title: skill.title,
      description: skill.description.slice(0, 160),
      icon: skill.icon,
    });
  for (const tool of agent.newTools ?? [])
    add({
      id: tool.id,
      kind: "tool",
      mode: "create",
      title: tool.name.slice(0, 64),
      description: tool.description.slice(0, 160),
      icon: tool.icon ?? "wrench",
    });
  for (const name of agent.skills ?? [])
    add({
      id: name,
      kind: "skill",
      mode: "attach",
      title: name.replaceAll("_", " "),
      description: "Saved skill",
      icon: "book",
    });
  for (const id of agent.tools ?? [])
    add({ id, kind: "tool", mode: "attach", title: id, description: "MCP server", icon: "wrench" });
  for (const app of agent.apps ?? [])
    add({
      id: app.id,
      kind: "app",
      mode: "attach",
      title: app.name,
      description: "Connect app",
      icon: "plug",
    });
  return items;
}

export function selectedAgent(
  agent: NablaBuildAgent,
  items: ReadonlyArray<NablaBuildItem>,
): NablaBuildAgent {
  const active = items.filter((item) => item.selected !== false);
  const created = active.filter((item) => item.kind === "skill" && item.mode === "create");
  return {
    ...agent,
    instructions: agentInstructions(agent),
    items,
    newSkills: (agent.newSkills ?? []).filter((skill) =>
      created.some(({ id }) => id === skill.name),
    ),
    newTools: (agent.newTools ?? []).filter((tool) =>
      active.some((item) => item.kind === "tool" && item.mode === "create" && item.id === tool.id),
    ),
    skills: active
      .filter((item) => item.kind === "skill" && item.mode === "attach")
      .map(({ id }) => id),
    tools: active.filter((item) => proposalBinding(item) === "mcp").map(({ id }) => id),
    apps: active
      .filter((item) => proposalBinding(item) === "app")
      .map(({ id, title }) => ({ id, name: title })),
  };
}

export const NablaBuildAgentInput = Schema.Struct({
  agents: Schema.Array(NablaBuildAgent).check(Schema.isMinLength(1), Schema.isMaxLength(6)),
});
export type NablaBuildAgentInput = typeof NablaBuildAgentInput.Type;

export const NablaBuildStep = Schema.Struct({
  id: NewId,
  agent: AgentId,
  name: line(48),
  task: text(4_000),
  decision: Schema.optional(
    Schema.Struct({
      tool: line(128),
      version: Schema.String.check(Schema.isPattern(/^[0-9a-f]{64}$/u)),
      input: Schema.Literals(["query", "handoff"]),
      equals: Schema.optional(line(128)),
    }),
  ).annotate({
    description:
      "Call the saved Decision tool attached to this agent instead of prompting it. Copy its version from nabla_tools_read. For a choice, equals is the yes option.",
  }),
  when: Schema.optional(Schema.Literals(["yes", "no", "unsure"])).annotate({
    description: "Run on this answer from the single Decision step in after. Defaults to yes.",
  }),
  after: Schema.optional(Schema.Array(line(32))).annotate({
    description: "Earlier step ids whose answers it gets. Default: the step before it.",
  }),
  sendBack: Schema.optional(
    Schema.Struct({
      to: line(32),
      rounds: Schema.optional(Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: 3 }))),
    }),
  ).annotate({
    description:
      "This step checks the earlier step `to`: until it passes, `to` works again with the feedback, at most `rounds` times (default 2).",
  }),
  approval: Schema.optional(line(200)).annotate({
    description: "What to ask the person before this step runs.",
  }),
});
export type NablaBuildStep = typeof NablaBuildStep.Type;

export const NablaBuildWorkflowInput = Schema.Struct({
  mode: Schema.optional(Schema.Literal("workflow")).annotate({
    description: "Workflow with ordered steps.",
  }),
  id: NewId,
  name: line(60),
  description: line(300),
  steps: Schema.Array(NablaBuildStep).check(Schema.isMinLength(1), Schema.isMaxLength(12)),
});
export type NablaBuildWorkflowInput = typeof NablaBuildWorkflowInput.Type;

export const NablaBuildTeamInput = Schema.Struct({
  mode: Schema.optional(Schema.Literal("dynamic")).annotate({
    description: "Dynamic team. Use nabla_build_workflow for a Workflow.",
  }),
  id: NewId,
  name: line(60),
  goal: line(300),
  lead: AgentId,
  members: Schema.Array(
    Schema.Struct({ agent: AgentId, role: line(48), task: Schema.optional(text(4_000)) }),
  )
    .check(Schema.isMinLength(2), Schema.isMaxLength(8))
    .annotate({ description: "The lead too." }),
  workflow: Schema.optional(NablaBuildWorkflowInput),
});
export type NablaBuildTeamInput = typeof NablaBuildTeamInput.Type;

export const NablaChangeAgentsInput = Schema.Struct({
  changes: Schema.Array(
    Schema.Struct({
      id: AgentId,
      action: Schema.Literals(["edit", "remove"]),
      name: Schema.optional(line(80)),
      description: Schema.optional(Schema.String.check(Schema.isMaxLength(300))),
      instructions: Schema.optional(Schema.String.check(Schema.isMaxLength(8000))),
      model: Schema.optional(line(160)),
      effort: Schema.optional(Schema.String.check(Schema.isMaxLength(24))),
      skills: Schema.optional(Schema.Array(line(67)).check(Schema.isMaxLength(3))),
    }),
  ).check(Schema.isMaxLength(20)),
  teams: Schema.optional(
    Schema.Array(NablaBuildTeamInput.mapFields(Struct.omit(["mode", "workflow"]))).check(
      Schema.isMinLength(1),
      Schema.isMaxLength(8),
    ),
  ).annotate({ description: "Dynamic teams to create with the changes." }),
});
export type NablaChangeAgentsInput = typeof NablaChangeAgentsInput.Type;

export const NablaBuildEval = Schema.Struct({
  id: NewId,
  name: line(40),
  icon: Icon,
  description: line(200),
  criteria: Schema.Array(line(200)).check(Schema.isMinLength(1), Schema.isMaxLength(8)),
});
export type NablaBuildEval = typeof NablaBuildEval.Type;

export const NablaBuildEvalsInput = Schema.Struct({
  question: line(120),
  target: Schema.Literals(["agent", "workflow"]).annotate({
    description: "For a team without a workflow, its lead agent.",
  }),
  targetId: AgentId.annotate({ description: "That agent's or workflow's own id." }),
  evals: Schema.Array(NablaBuildEval).check(Schema.isMinLength(1), Schema.isMaxLength(8)),
});
export type NablaBuildEvalsInput = typeof NablaBuildEvalsInput.Type;

export const NablaBuildSummaryInput = Schema.Struct({
  team: line(64),
  workflow: Schema.optional(line(64)),
});
export type NablaBuildSummaryInput = typeof NablaBuildSummaryInput.Type;

/** Pieces of a swarm's work, when the plan already lists them. */
const SwarmPieces = Schema.Array(line(600)).check(Schema.isMaxLength(200));

/** Someone made for one swarm. Nothing of it is saved; Nabla says which agent runs it. */
export const NablaBuildSpecialist = Schema.Struct({
  name: line(40),
  does: line(160),
  instructions: text(4_000).annotate({
    description: "How this expert works, to which standard, and what it checks itself.",
  }),
  skills: Schema.optional(Schema.Array(line(64)).check(Schema.isMaxLength(3))),
  agent: Schema.optional(AgentId),
  model: Schema.optional(line(128)).annotate({
    description: "With `effort`: only what the person named for this expert.",
  }),
  effort: Schema.optional(line(16)),
  pieces: Schema.optional(SwarmPieces).annotate({
    description: "Its own part of a list. With a list it gets nothing else.",
  }),
});
export type NablaBuildSpecialist = typeof NablaBuildSpecialist.Type;

/** What the person wants one agent to run on in this swarm. Nabla knows a model by its name too. */
export const NablaBuildSwarmChoice = Schema.Struct({
  agent: AgentId,
  model: Schema.optional(line(128)),
  effort: Schema.optional(line(16)),
  only: Schema.optional(Schema.Literals(["pieces", "lead"])).annotate({
    description: "`lead` also makes it split and merge the work. Default: all it does.",
  }),
});
export type NablaBuildSwarmChoice = typeof NablaBuildSwarmChoice.Type;

export const NablaBuildSwarmInput = Schema.Struct({
  question: line(120).annotate({ description: "Whether to go ahead with this goal." }),
  title: line(60),
  goal: text(8_000).annotate({
    description:
      "What to make, from what and within which limits. The workers read this, not the chat.",
  }),
  doneWhen: Schema.Array(line(300)).check(Schema.isMinLength(1), Schema.isMaxLength(8)).annotate({
    description: "What another model can check at the end, such as a command that passes.",
  }),
  pieces: Schema.optional(SwarmPieces).annotate({
    description: "Only when the work is a list you already have. Default: the swarm splits it.",
  }),
  specialists: Schema.optional(Schema.Array(NablaBuildSpecialist).check(Schema.isMaxLength(8))),
  tools: Schema.optional(Schema.Array(line(64)).check(Schema.isMaxLength(6))).annotate({
    description: "Ids of saved code tools that every agent of the swarm gets.",
  }),
  agents: Schema.optional(Schema.Array(AgentId).check(Schema.isMaxLength(32))).annotate({
    description: "Kit `swarm.agents` ids to check first. Default: those that join.",
  }),
  chosen: Schema.optional(
    Schema.Array(NablaBuildSwarmChoice).check(Schema.isMaxLength(32)),
  ).annotate({
    description: "The models and efforts the person named, in their words. Never your own pick.",
  }),
  atOnce: Schema.optional(
    Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: 1_000 })),
  ).annotate({ description: "The most agents at once, if the person named a number." }),
  access: Schema.optional(Schema.Literals(["read", "edits", "full"])).annotate({
    description: "read also browses the web. Default: this chat's.",
  }),
  checkPieces: Schema.optional(Schema.Boolean).annotate({
    description: "A second agent checks every piece.",
  }),
});
export type NablaBuildSwarmInput = typeof NablaBuildSwarmInput.Type;

/** One task of a test, with the one way its answer is checked. */
export const NablaBuildTask = Schema.Struct({
  id: NewId,
  task: text(8_000),
  answer: Schema.optional(
    Schema.Array(line(500)).check(Schema.isMinLength(1), Schema.isMaxLength(12)),
  ).annotate({ description: "The right answer, and other ways to write it." }),
  number: Schema.optional(
    Schema.Struct({
      equals: Schema.Finite,
      within: Schema.optional(Schema.Finite.check(Schema.isGreaterThanOrEqualTo(0))),
    }),
  ),
  tool: Schema.optional(
    Schema.Struct({
      id: line(64),
      answerAs: line(64),
      given: Schema.optional(Schema.Record(Schema.String, Schema.Unknown)),
      expect: Schema.Unknown,
    }),
  ).annotate({
    description:
      "A saved code tool that gets the answer as its input `answerAs` has to return `expect`.",
  }),
  points: Schema.optional(
    Schema.Array(line(400)).check(Schema.isMinLength(1), Schema.isMaxLength(6)),
  ).annotate({ description: "What another model checks. Only where nothing else can." }),
  source: Schema.optional(line(500)).annotate({
    description: "Where the expected answer comes from.",
  }),
});
export type NablaBuildTask = typeof NablaBuildTask.Type;

/** What an agent is compared with: itself with other settings, or its work on another agent. */
export const NablaBuildSetup = Schema.Struct({
  agent: Schema.optional(AgentId),
  model: Schema.optional(line(128)),
  effort: Schema.optional(line(16)),
  plain: Schema.optional(Schema.Boolean),
});
export type NablaBuildSetup = typeof NablaBuildSetup.Type;

export const NablaBuildTestInput = Schema.Struct({
  question: line(120),
  agent: AgentId.annotate({ description: "Who is tested." }),
  name: line(60),
  evalId: line(64).annotate({
    description: "The saved eval to run. With `tasks`, the id to save them under.",
  }),
  description: Schema.optional(line(200)).annotate({
    description: "What the `tasks` measure.",
  }),
  tasks: Schema.optional(
    Schema.Array(NablaBuildTask).check(Schema.isMinLength(1), Schema.isMaxLength(40)),
  ),
  baseVersion: Schema.optional(Schema.Int).annotate({
    description: "The saved eval's `version`, to change its `tasks`. Default: a new eval.",
  }),
  compare: Schema.optional(Schema.Array(NablaBuildSetup).check(Schema.isMaxLength(5))).annotate({
    description:
      "What the person wants it compared with: another installed `agent`, `model` or `effort`, or `plain` for the agent without its instructions. Default: what Nabla suggests.",
  }),
  stakes: Schema.optional(Schema.Literals(["critical", "balanced", "economy"])),
  fields: Schema.optional(Schema.Array(line(32)).check(Schema.isMaxLength(3))),
  repeat: Schema.optional(Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: 5 }))).annotate({
    description: "How often each task is asked. Default: 1.",
  }),
  access: Schema.optional(Schema.Literals(["read", "edits", "full"])).annotate({
    description: "What the tasks need. read (default) also browses the web.",
  }),
});
export type NablaBuildTestInput = typeof NablaBuildTestInput.Type;

/** The card's words come from Nabla: the agent only says what to connect. */
export const NablaBuildProviderInput = Schema.Struct({
  provider: line(64).annotate({
    description: "Its name, such as DeepSeek, Grok Build or Qwen Code.",
  }),
});
export type NablaBuildProviderInput = typeof NablaBuildProviderInput.Type;

export const NABLA_BUILD_INPUTS = {
  nabla_build_ask: NablaBuildAskInput,
  nabla_build_agent: NablaBuildAgentInput,
  nabla_change_agents: NablaChangeAgentsInput,
  nabla_build_team: NablaBuildTeamInput,
  nabla_build_workflow: NablaBuildWorkflowInput,
  nabla_build_tools: NablaBuildToolsInput,
  nabla_build_evals: NablaBuildEvalsInput,
  nabla_build_summary: NablaBuildSummaryInput,
  nabla_build_swarm: NablaBuildSwarmInput,
  nabla_build_test: NablaBuildTestInput,
  nabla_build_provider: NablaBuildProviderInput,
} as const;
export type NablaBuildToolName = keyof typeof NABLA_BUILD_INPUTS;

export const isNablaBuildToolName = (name: string): name is NablaBuildToolName =>
  Object.hasOwn(NABLA_BUILD_INPUTS, name);

export const NablaBuildCardResult = Schema.Struct({
  shown: Schema.Literal(true),
  next: Schema.String,
});
export type NablaBuildCardResult = typeof NablaBuildCardResult.Type;

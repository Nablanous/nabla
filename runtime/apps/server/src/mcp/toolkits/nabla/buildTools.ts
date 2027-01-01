import {
  AGENT_INSTRUCTIONS_MAX,
  agentInstructions,
  checkMatchesItem,
  isNablaTeam,
  NABLA_HARNESS_DRIVER,
  McpCapabilityUnavailableError,
  buildItemsFor,
  proposalBinding,
  proposalKey,
  selectedAgent,
  NABLA_BUILD_INPUTS,
  type NablaBuildAgentInput,
  type NablaChangeAgentsInput,
  type NablaBuildItem,
  type NablaBuildAskInput,
  NablaBuildCardResult,
  type NablaBuildEvalsInput,
  type NablaBuildProviderInput,
  type NablaBuildTeamInput,
  type NablaBuildToolsInput,
  type NablaBuildStep,
  type NablaBuildSummaryInput,
  type NablaBuildSwarmInput,
  type NablaBuildTask,
  type NablaBuildTestInput,
  type NablaBuildWorkflowInput,
  type NablaConnectable,
  type NablaEngineAgent,
  type NablaInstalledAgent,
  NABLA_KIT_STEP_MAX_LENGTH,
  NablaMcpFailure,
  type NablaTool,
  OrchestratorMcpFailure,
  studioToolOf,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Schema from "effect/Schema";
import { McpSchema, Tool } from "effect/ai";

import * as NablaControlPlane from "../../../nabla/NablaControlPlane.ts";
import * as NablaTaskThreads from "../../../nabla/NablaTaskThreads.ts";
import { checkedStatus } from "../../../nabla/providerCheck.ts";
import * as ThreadManagementService from "../../../orchestration-v2/ThreadManagementService.ts";
import * as ProviderRegistry from "../../../provider/ProviderRegistry.ts";
import * as McpInvocationContext from "../../McpInvocationContext.ts";
import * as McpToolAccess from "../../McpToolAccess.ts";

export const NO_READER_MESSAGE =
  "Builder cards show only in a thread a person chats in. Tell the agent that gave you this work what to build.";

const MAX_AGENT_SKILLS = 3;
// Matches NABLA_APPS_MAX_LIMIT in packages/contracts/src/nabla.ts.
const NABLA_APPS_MAX_LIMIT = 50;
const ANSWER_NEXT =
  "End your turn now with one short sentence at most: no table, notes or `send_to_user`, because the person reads the card. Their answer arrives as the next message.";
const SAVE_NEXT = `${ANSWER_NEXT} In it ✓ marks what was created and connected, and ✕ what was left out or went wrong. Answer it with the skill's next step, not a report.`;
const START_NEXT = `${ANSWER_NEXT} Once the person starts it, it works by itself and its result comes back to this chat, so never poll it.`;
const CONNECT_NEXT = `${ANSWER_NEXT} ✓ means that it is connected and works. On the card the person installs it and signs in or gives Nabla its key, so ask for none of that here.`;
const SUMMARY_NEXT =
  "The card is your report on this work. End your turn now with one short sentence, and repeat nothing the card shows.";

const buildInputs = {
  ...NABLA_BUILD_INPUTS,
  nabla_build_squad: NABLA_BUILD_INPUTS.nabla_build_team,
};
const buildTool = <Name extends keyof typeof buildInputs>(
  name: Name,
  title: string,
  description: string,
) =>
  Tool.make(name, {
    description,
    parameters: buildInputs[name],
    success: NablaBuildCardResult,
    failure: Schema.Union([OrchestratorMcpFailure, McpCapabilityUnavailableError, NablaMcpFailure]),
    failureMode: "return",
    dependencies: [
      McpInvocationContext.McpInvocationContext,
      ThreadManagementService.ThreadManagementService,
      NablaControlPlane.NablaControlPlane,
      ProviderRegistry.ProviderRegistry,
    ],
  })
    .annotate(Tool.Title, title)
    // Only the person's click on the card saves, so plan mode and read-only sandboxes may show one.
    .annotate(Tool.Readonly, true)
    .annotate(Tool.Destructive, false)
    .annotate(Tool.Idempotent, false)
    .annotate(Tool.OpenWorld, false)
    .annotate(McpSchema.EnabledWhen, McpInvocationContext.hiddenFromOutsideClients);

export const BUILD_TOOLS = [
  buildTool("nabla_build_squad", "Build a Nabla team", "Deprecated. Use nabla_build_team."),
  buildTool(
    "nabla_build_ask",
    "Ask with choices",
    "Ask with option cards, or agentPicker for teams. Add a short `description` for why you are asking and concise choice `description`s in plain language (no middle-dot lists or paths). Before agent design, ask whether to research tools, apps, and best practices first or build quickly right away, then ask about integrations.",
  ),
  buildTool(
    "nabla_build_agent",
    "Build Nabla agents",
    "Propose agents for Agent Hub. First read `build_agent` with `nabla_skills_read`. Only the person’s Create click saves them.",
  ),
  buildTool(
    "nabla_change_agents",
    "Change saved agents",
    "Propose edits, removals and new teams together. Use saved agent ids. Send only changed fields for edits, the full list for skills. Only the person's click applies them.",
  ),
  buildTool(
    "nabla_build_team",
    "Build a Nabla team",
    "Show a card that creates a Dynamic team, and optionally a separate Workflow, from agents that exist when the person approves it. Read the `build_team` skill with `nabla_skills_read` first. For multiple teams use `nabla_change_agents`.",
  ),
  buildTool(
    "nabla_build_workflow",
    "Build a Nabla workflow",
    "Show a card that creates a Nabla workflow, steps that agents do in order, when the person approves it. Read the `build_workflow` skill with `nabla_skills_read` first.",
  ),
  buildTool(
    "nabla_build_tools",
    "Make small tools",
    "Propose a tool for approval. For text classification or scoring, send decision with examples and the provider and model from the build_tools skill. Otherwise send code with tests. Read build_tools with nabla_skills_read first. Nothing runs here.",
  ),
  buildTool(
    "nabla_build_evals",
    "Build Nabla evals",
    "Ask the person which evals to create for an agent or workflow you built. The ones they pick are created and attached.",
  ),
  buildTool(
    "nabla_build_summary",
    "Show a Nabla team",
    "Show a saved team's models, agents and workflow as a card. End a team build with it.",
  ),
  buildTool(
    "nabla_build_swarm",
    "Start a Nabla swarm",
    "Show a goal and the agents for it as a card the person starts, edits or declines: a swarm splits one big job among many agents at once. First read `build_swarm` with `nabla_skills_read`. Only the person's Start click runs it.",
  ),
  buildTool(
    "nabla_build_test",
    "Test a Nabla agent",
    "Ask the person whether to test an agent: it and other models or harnesses answer the same tasks, and the answers are graded. First read `build_tests` with `nabla_skills_read`. Only the person's Start click runs it.",
  ),
  buildTool(
    "nabla_build_provider",
    "Connect a provider",
    "Connect a provider or coding agent to Nabla, such as DeepSeek, Grok Build or Qwen Code, with a card: the person's press installs it, and they sign in or give Nabla its key there. Never install one or ask for its key yourself.",
  ),
] as const;

const repeatedProblem = (what: string, values: ReadonlyArray<string>) => {
  const value = values.find((each, index) => values.indexOf(each) !== index);
  return value === undefined ? undefined : `Two ${what} \`${value}\`.`;
};

/** Whether every answer is used, and no step runs on work whose check failed. */
const flowProblem = (steps: ReadonlyArray<NablaBuildStep>) => {
  const checks = new Set(steps.filter(({ sendBack }) => sendBack).map(({ id }) => id));
  // Each step with every step it waits for, directly or through others.
  const decisions = new Set(steps.filter((step) => step.decision).map((step) => step.id));
  const branches = new Set<string>();
  const upTo = new Map<string, ReadonlySet<string>>();
  const used = new Set<string>();
  for (const [index, { id, after, sendBack, approval, decision, when }] of steps.entries()) {
    const previous = steps[index - 1];
    const waitsFor = after ?? (previous ? [previous.id] : []);
    const gated = waitsFor.some((from) => decisions.has(from));
    if (gated && waitsFor.length !== 1) return "Wait for only the Decision step on this branch.";
    if (!gated && when) return "A route requires a Decision step in after.";
    if (decision?.input === "handoff" && !waitsFor.length)
      return "A handoff needs an earlier step.";
    if (sendBack && (decision || decisions.has(sendBack.to))) {
      return "A Decision cannot check work or be the target of sendBack.";
    }
    if (gated) branches.add(id);
    const before = new Set(waitsFor.flatMap((from) => [...(upTo.get(from) ?? [])]));
    upTo.set(id, new Set([...before, id]));
    for (const from of waitsFor) used.add(from);
    if (sendBack && !before.has(sendBack.to)) {
      return `Step \`${id}\` sends work back to \`${sendBack.to}\`, which is not an earlier step it waits for.`;
    }
    if (sendBack && checks.has(sendBack.to)) {
      return `Step \`${id}\` sends work back to \`${sendBack.to}\`, which only checks. Send it back to the step that does the work.`;
    }
    if (approval !== undefined && waitsFor.length === 0) {
      return `Nothing comes before step \`${id}\`, so the person has nothing to approve. Put \`approval\` on a later step.`;
    }
    // A step runs when any of its ways in is open, so one beside the check lets unchecked work past.
    for (const check of before) {
      const beside = checks.has(check) && waitsFor.find((from) => !upTo.get(from)?.has(check));
      if (beside) {
        return `Step \`${id}\` would run even if the check \`${check}\` fails, because it also waits for \`${beside}\`. A check hands on the checked work, so wait for the check alone, and put a second check after the first.`;
      }
    }
  }
  const lost = steps.slice(0, -1).find(({ id }) => !used.has(id) && !branches.has(id));
  return (
    lost &&
    `No later step waits for \`${lost.id}\`, so its answer is lost. Add it to the \`after\` of a later step, or make it the last step.`
  );
};

const stepsProblem = (steps: ReadonlyArray<NablaBuildStep>) => {
  const known = new Set<string>();
  for (const step of steps) {
    const unknown = step.after?.find((id) => !known.has(id));
    if (unknown !== undefined) {
      return `Step \`${step.id}\` waits for \`${unknown}\`, which is not an earlier step.`;
    }
    known.add(step.id);
  }
  return (
    repeatedProblem(
      "steps share the id",
      steps.map((step) => step.id),
    ) ?? flowProblem(steps)
  );
};

const teamProblem = ({ lead, members, workflow }: NablaBuildTeamInput) => {
  const agents = members.map((member) => member.agent);
  if (!agents.includes(lead)) return `\`lead\` must be one of \`members\`, and ${lead} is not.`;
  return (
    repeatedProblem("members are", agents) ??
    (workflow === undefined ? undefined : stepsProblem(workflow.steps))
  );
};

/** Whether each member has work of its own, and knows what it is. */
const sharesProblem = ({ lead, members }: NablaBuildTeamInput) => {
  for (const part of ["role", "task"] as const) {
    const holder = new Map<string, string>();
    for (const member of members) {
      const share = member[part]?.trim().toLowerCase();
      if (share === undefined) continue;
      const other = holder.get(share);
      if (other !== undefined) {
        return `\`${other}\` and \`${member.agent}\` have the same ${part}. Give each member its own part of the work.`;
      }
      holder.set(share, member.agent);
    }
  }
  const untold = members.find(({ agent, task }) => agent !== lead && task === undefined);
  return untold && `Say in \`task\` what \`${untold.agent}\` gets, does and hands back.`;
};

type KnownAgent = NablaEngineAgent | NablaInstalledAgent;

/** Asked each time: the engine's own list can be older than the agents the last card created. */
const knownAgents = Effect.fn("NablaToolkit.knownAgents")(function* () {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  return yield* controlPlane.listAgents().pipe(
    Effect.map(({ agents, installed }) => {
      const usable = [...agents.filter((agent) => !isNablaTeam(agent)), ...installed];
      return new Map(usable.map((agent): [string, KnownAgent] => [agent.agentId, agent]));
    }),
    Effect.orElseSucceed(() => undefined),
  );
});

/**
 * Why a lead in Chat could not hand this agent work, unless the person has nothing to change.
 */
const memberRefusal = (agent: KnownAgent) => {
  const { refusal } = agent;
  // Chat has no engine for it, such as an agent on an API key. It works when Nabla runs the team.
  const teamsOnly = "baseDriver" in agent && agent.baseDriver === null;
  if (teamsOnly || refusal?.code === "unsupported_base") return undefined;
  // A sign-in that Nabla is checking settles by itself.
  if (!("delegatable" in agent) && refusal?.code === "account_unverified") return undefined;
  return refusal?.message;
};

/**
 * Why this agent can lead the team nowhere. Its other refusals are about Chat: Nabla can still run
 * the team with it, and the team has a Use in chat switch of its own.
 */
const leadRefusal = (agent: KnownAgent) => {
  const { refusal } = agent;
  if (refusal === null) return undefined;
  // `disabled` while its Use in chat is on means that the agent itself is off.
  const off = refusal.code === "disabled" && "enabled" in agent && agent.enabled;
  return off || ["not_installed", "signed_out"].includes(refusal.code)
    ? refusal.message
    : undefined;
};

/** Whether every agent of a team can do its part. */
const membersProblem = (
  { lead, members }: NablaBuildTeamInput,
  known: ReadonlyMap<string, KnownAgent>,
) => {
  for (const { agent: id } of members) {
    const agent = known.get(id);
    if (agent === undefined) continue;
    if ("builtIn" in agent && agent.builtIn) {
      return `\`${id}\` is Nabla's own assistant and joins no team. Choose another agent.`;
    }
    const reason = id === lead ? leadRefusal(agent) : memberRefusal(agent);
    if (reason !== undefined) {
      const cannot = id === lead ? "cannot lead the team" : "cannot take work from the lead";
      return `\`${id}\` ${cannot}. ${reason} Ask the person to change that, or choose another agent.`;
    }
  }
  return undefined;
};

interface NamedAgent {
  readonly agent: string;
}

const missingProblem = (
  known: ReadonlyMap<string, KnownAgent> | undefined,
  wanted: ReadonlyArray<NamedAgent>,
) => {
  const missing = known && wanted.find(({ agent }) => !known.has(agent));
  if (!missing) return undefined;
  // An agent in Chat knows itself by the name of its instance, such as `claudeAgent`.
  const meant = known.values().find(({ instanceId }) => instanceId === missing.agent);
  if (meant) return `The id of \`${missing.agent}\` in Nabla is \`${meant.agentId}\`. Use that.`;
  return `Nabla has no agent \`${missing.agent}\`. Use an id from \`nabla_agents_list\`, or build the agent first.`;
};

/**
 * Whether in Chat only a person gives it work: DeepSeek, which Nabla starts itself, or an agent on
 * it. A workflow, a swarm and a test run on Nabla's own server, so they can use it.
 */
const onlyPersonStarts = (agent: KnownAgent | undefined) =>
  agent !== undefined &&
  ("driver" in agent ? agent.driver === NABLA_HARNESS_DRIVER : agent.harness != null);

/** Checks `workers` only when the plan is fine by itself, and the rest only when all of them exist. */
const planProblem = Effect.fn("NablaToolkit.planProblem")(function* (
  problem: string | undefined,
  workers: ReadonlyArray<NamedAgent>,
  team?: NablaBuildTeamInput,
) {
  if (problem !== undefined) return problem;
  return workersProblem(yield* knownAgents(), workers, team);
});

const workersProblem = (
  known: ReadonlyMap<string, KnownAgent> | undefined,
  workers: ReadonlyArray<NamedAgent>,
  team?: NablaBuildTeamInput,
) => {
  const closed = team && workers.find(({ agent }) => onlyPersonStarts(known?.get(agent)));
  return (
    missingProblem(known, workers) ??
    (closed &&
      `In Chat only the person gives \`${closed.agent}\` work for now, so no team can use it there. Make a workflow with \`nabla_build_workflow\`, whose steps can use it, or choose another agent.`) ??
    (team && (sharesProblem(team) ?? (known && membersProblem(team, known))))
  );
};

const changesProblem = Effect.fn("NablaToolkit.changesProblem")(function* ({
  changes,
  teams = [],
}: NablaChangeAgentsInput) {
  if (!changes.length && !teams.length) return "Send at least one agent change or new team.";
  const repeated =
    repeatedProblem(
      "changes target",
      changes.map(({ id }) => id),
    ) ??
    repeatedProblem(
      "teams share the id",
      teams.map(({ id }) => id),
    );
  if (repeated) return repeated;
  const invalid = changes.some(
    ({ action, id: _id, ...fields }) =>
      (action === "edit") !== Object.values(fields).some((value) => value !== undefined),
  );
  if (invalid) return "Send changed fields only for edits.";
  if (!teams.length) return undefined;

  const removed = new Set(changes.filter(({ action }) => action === "remove").map(({ id }) => id));
  const known = yield* knownAgents();
  for (const team of teams) {
    const member = team.members.find(({ agent }) => removed.has(agent));
    if (member) {
      return `Team \`${team.id}\` includes \`${member.agent}\`, which this card removes. Choose another agent.`;
    }
    const problem = teamProblem(team) ?? workersProblem(known, team.members, team);
    if (problem) return `Team \`${team.id}\`: ${problem}`;
  }
  return undefined;
});

/** Whether the agent that something is made for exists. It does no work here, so any agent will do. */
const targetProblem = Effect.fn("NablaToolkit.targetProblem")(function* (
  targetId: string | undefined,
) {
  return targetId === undefined
    ? undefined
    : missingProblem(yield* knownAgents(), [{ agent: targetId }]);
});

/** Nabla keeps an app that can change things away from an agent that only reads. */
const appsProblem = Effect.fn("NablaToolkit.appsProblem")(function* (
  agents: NablaBuildAgentInput["agents"],
) {
  const uses = agents
    .filter((agent) =>
      agent.runtimeMode !== undefined
        ? agent.runtimeMode === "approval-required"
        : agent.access !== "edits",
    )
    .flatMap((agent) => (agent.apps ?? []).map((app) => ({ ...app, agent: agent.name })));
  if (uses.length === 0) return undefined;
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const { apps } = yield* controlPlane
    .appsList({ limit: NABLA_APPS_MAX_LIMIT })
    .pipe(Effect.orElseSucceed(() => ({ apps: [] })));
  const editing = apps.filter((app) => app.available && !app.readOnlySupported);
  const use = uses.find(({ id }) => editing.some((app) => app.id === id));
  return use && `${use.agent} uses ${use.name}, so it needs \`access: "edits"\`.`;
});

/** Nabla attaches only the apps and MCP servers it has ready. Asked once for the whole card. */
const attachProblem = Effect.fn("NablaToolkit.attachProblem")(function* (
  agents: NablaBuildAgentInput["agents"],
) {
  const uses = agents.flatMap(({ name, apps = [], tools = [] }) => [
    ...apps.map(({ id }) => ({ agent: name, id, kind: "app" as const })),
    ...tools.map((id) => ({ agent: name, id, kind: "MCP server" as const })),
  ]);
  if (uses.length === 0) return undefined;
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const work = agents.map(({ description }) => description.slice(0, NABLA_KIT_STEP_MAX_LENGTH));
  const ready = yield* controlPlane.agentKit({ work }).pipe(
    Effect.map(({ attachable }) => attachable),
    Effect.orElseSucceed(() => undefined),
  );
  const use =
    ready &&
    uses.find(({ id, kind }) => !(kind === "app" ? ready.apps : ready.servers).includes(id));
  return (
    use &&
    `${use.agent} uses the ${use.kind} \`${use.id}\`, which Nabla cannot attach. Use ids from \`nabla_agent_kit\`.`
  );
});

/** Nabla attaches only skills from the person's library. A search that fails stops no plan. */
const isInLibrary = Effect.fn("NablaToolkit.isInLibrary")(function* (name: string) {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  return yield* controlPlane.skillsSearch({ query: name, limit: 1 }).pipe(
    Effect.map(({ skills }) => skills[0]?.name === name),
    Effect.orElseSucceed(() => true),
  );
});

function templateProblem(item: NablaBuildItem) {
  const fields =
    /\{\{([a-z][a-z0-9_]{0,31})(?:\|(?:upper|lower|length|words|slug|hashtags))?\}\}/gu;
  const template = item.template ?? "";
  const inputs = new Set([...template.matchAll(fields)].map((match) => match[1]));
  if (
    !/^[a-z][a-z0-9_]{0,31}$/u.test(item.id) ||
    inputs.size === 0 ||
    inputs.size > 12 ||
    /\{\{|\}\}/u.test(template.replace(fields, ""))
  )
    return "Give each custom tool an id and a template with named inputs.";
  return undefined;
}

const notShownYet = (problems: ReadonlyArray<string>) =>
  problems.length === 0
    ? undefined
    : `No card is shown yet. Fix this and call again:\n${problems.join("\n")}`;

/**
 * Saving an agent refuses keys, addresses and folders in its words. After the person's click that
 * is only a failed row, so the agent hears it before there is a card.
 */
const wordsProblem = Effect.fn("NablaToolkit.wordsProblem")(function* (
  agents: NablaBuildAgentInput["agents"],
) {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const { problems } = yield* (
    controlPlane
      .agentsCheck({
        agents: agents.map(({ name, description, instructions, newSkills = [] }) => ({
          name,
          description,
          instructions,
          skills: newSkills.map(
            ({ title, description, whenToUse, tools, task, procedure, checks }) => ({
              title,
              text: [title, description, whenToUse, tools, task, procedure, checks].join("\n"),
            }),
          ),
        })),
      })
      // Creating checks it again, so a check that fails stops no card.
      .pipe(Effect.orElseSucceed(() => ({ problems: [] })))
  );
  return notShownYet(problems);
});

/**
 * New tools go to nobody, or to a specialized agent. Nabla reads their code without running it, so
 * the agent fixes it before the person sees a card.
 */
const toolsProblem = Effect.fn("NablaToolkit.toolsProblem")(function* ({
  tools,
  targetId,
}: NablaBuildToolsInput) {
  const twice = repeatedProblem(
    "tools share the id",
    tools.map(({ id }) => id),
  );
  if (twice !== undefined) return twice;
  const target = targetId === undefined ? undefined : (yield* knownAgents())?.get(targetId);
  if (target !== undefined && (!("delegatable" in target) || target.builtIn)) {
    return `\`${targetId}\` is no specialized agent, so tools can't be attached to it. Leave out \`targetId\`: every agent in Chat can call a saved tool.`;
  }
  const unknown = yield* targetProblem(targetId);
  if (unknown !== undefined) return unknown;
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const found = yield* Effect.forEach(
    tools,
    (tool) =>
      controlPlane.toolsCheck(studioToolOf(tool)).pipe(
        Effect.map(({ problems }) => problems.map((problem) => `${tool.name}: ${problem}`)),
        // A Decision card must verify its destination and example text before showing them.
        Effect.orElseSucceed(() =>
          "decision" in tool ? ["Could not check the Decision tool. Try again."] : [],
        ),
      ),
    { concurrency: 3 },
  );
  return notShownYet(found.flat());
});

const agentsProblem = Effect.fn("NablaToolkit.agentsProblem")(function* ({
  agents,
}: NablaBuildAgentInput) {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const taken = yield* knownAgents();
  const planned = new Set<string>();
  const plannedTools = new Set<string>();
  const expanded: Array<NablaBuildAgentInput["agents"][number]> = [];
  const issues: Array<string> = [];
  const note = (message: string | undefined) => {
    if (message !== undefined && !issues.includes(message)) issues.push(message);
  };
  for (const input of agents) {
    for (const tool of input.newTools ?? []) {
      if (
        plannedTools.has(tool.id) ||
        input.items?.some((item) => item.kind === "tool" && item.id === tool.id) ||
        input.tools?.includes(tool.id)
      ) {
        note(`Tool ${tool.id} is defined more than once.`);
        break;
      }
      plannedTools.add(tool.id);
    }
    const items = buildItemsFor(input);
    if (input.check === undefined) {
      note(
        `${input.name}: Add \`check\` ({ by, title, how, id? }) for how it checks its result before handing it over; if only a person can check, use \`by: "person"\` and state why in \`title\`.`,
      );
    } else {
      if (
        (input.check.by === "tool" || input.check.by === "skill") &&
        !items.some((item) => checkMatchesItem(input.check!, item))
      ) {
        note(
          `${input.name}: \`check\` with \`by: "${input.check.by}"\` must name an \`id\` that is in \`items\`${input.check.id ? ` (\`${input.check.id}\` is not)` : ""}.`,
        );
      }
      const totalLength = agentInstructions(input).length;
      if (totalLength > AGENT_INSTRUCTIONS_MAX) {
        note(
          `${input.name}: \`instructions\` plus \`check.how\` is ${totalLength} characters; keep them within ${AGENT_INSTRUCTIONS_MAX} characters.`,
        );
      }
    }
    const duplicate =
      repeatedProblem(
        "apps share the id",
        (input.apps ?? []).map(({ id }) => id),
      ) ??
      repeatedProblem("items share the id", items.map(proposalKey)) ??
      repeatedProblem(
        "skills share the name",
        (input.newSkills ?? []).map(({ name }) => name),
      ) ??
      repeatedProblem(
        "integrations share the id",
        items.map((item) => `${proposalBinding(item)}:${item.id}`),
      );
    note(duplicate);
    const custom = items.filter(
      (item) => proposalBinding(item) === "custom" || proposalBinding(item) === "library",
    );
    const servers = items.filter((item) => proposalBinding(item) === "mcp");
    if (
      custom.length > 6 ||
      custom.length + servers.length > 16 ||
      custom.some((tool) => servers.some((server) => server.id === "studio_" + tool.id))
    ) {
      note("Choose up to six new tools and sixteen distinct tools and MCP servers in total.");
    }
    for (const item of items) {
      if (item.target_agent_id !== undefined && item.target_agent_id !== input.id) {
        note("Choose the same target agent for every item.");
        break;
      }
      if (!proposalBinding(item) || (item.via && item.via !== proposalBinding(item))) {
        note("Choose an app or MCP server for each integration.");
        break;
      }
      if (item.mode === "create" && item.kind !== "tool" && item.kind !== "skill") {
        note("Attach integrations from the catalog.");
        break;
      }
      if (
        item.kind === "skill" &&
        (item.mode === "create") !==
          Boolean(input.newSkills?.some((skill) => skill.name === item.id))
      ) {
        note("Match each new skill with its full definition in newSkills.");
        break;
      }
      if (proposalBinding(item) === "custom") {
        if (input.newTools?.some((tool) => tool.id === item.id)) continue;
        const issue = templateProblem(item);
        if (issue) {
          note(issue);
          break;
        }
      } else if (item.template !== undefined) {
        note("Only a new tool takes a template.");
        break;
      }
    }
    const agent = selectedAgent(
      input,
      items.map((item) => ({ ...item, selected: true })),
    );
    expanded.push(agent);
    for (const tool of agent.newTools ?? []) {
      if (tool.operation === "mcp") {
        if (
          !tool.serverId ||
          !tool.toolName ||
          tool.expression ||
          !agent.tools?.includes(tool.serverId)
        ) {
          note(`Include a registered server from ${agent.name}'s tools and the MCP tool name.`);
          break;
        }
      } else if (tool.operation === "model") {
        if (!tool.model || tool.serverId || tool.toolName) {
          note(`Name the local model for ${tool.name}, such as \`ollama:qwen3:4b\`.`);
          break;
        }
      } else if (
        !tool.expression?.trim() ||
        tool.serverId ||
        tool.toolName ||
        tool.model ||
        (tool.operation === "json_pointer" && !tool.expression.startsWith("/"))
      ) {
        note(`Check the expression for ${tool.name}.`);
        break;
      }
    }
    if ((agent.skills?.length ?? 0) + (agent.newSkills?.length ?? 0) > MAX_AGENT_SKILLS) {
      note(`${agent.name} has more than ${MAX_AGENT_SKILLS} skills.`);
    }
    if (taken?.has(agent.id)) {
      note(
        `An agent with the id \`${agent.id}\` exists. Use nabla_change_agents to edit it, or pick another id.`,
      );
    }
    for (const { name } of agent.newSkills ?? []) {
      if (yield* controlPlane.skillsRead({ name }).pipe(Effect.isSuccess)) {
        note(`A skill \`${name}\` exists. Attach it with \`skills\`, or pick another name.`);
        break;
      }
      planned.add(name);
    }
    for (const name of agent.skills ?? []) {
      if (!planned.has(name) && !(yield* isInLibrary(name))) {
        note(
          `Nabla has no skill \`${name}\` to attach. Use one from \`nabla_skills_search\`, or write it in \`newSkills\`.`,
        );
        break;
      }
    }
  }
  const ids = agents.map((agent) => agent.id);
  note(repeatedProblem("agents share the id", ids));
  note(yield* appsProblem(expanded));
  note(yield* attachProblem(expanded));
  const words = yield* wordsProblem(expanded);
  if (issues.length === 0) return words;
  if (words !== undefined) {
    for (const line of words.split("\n").slice(1)) note(line);
  }
  return issues.join("\n");
});

/** A saved tool, `null` if there is none. A read that fails for another reason stops no plan. */
const savedTool = Effect.fn("NablaToolkit.savedTool")(function* (id: string) {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  return yield* controlPlane.toolsRead({ id }).pipe(
    Effect.catchTags({
      NablaControlPlaneHttpError: ({ status }) => Effect.succeed(status === 404 ? null : undefined),
    }),
    Effect.orElseSucceed(() => undefined),
  );
});

const MOST_PIECES = 200;

/** A list is handed out as it stands: no one splits the goal, so a specialist it skips would idle. */
function piecesProblem({ pieces = [], specialists = [] }: NablaBuildSwarmInput) {
  const listed = specialists.reduce((sum, { pieces: own = [] }) => sum + own.length, pieces.length);
  if (listed === 0) return undefined;
  if (listed > MOST_PIECES) {
    return `This lists ${listed} pieces, and a card takes ${MOST_PIECES}. Say in \`goal\` where the list is and leave out every \`pieces\`: the swarm splits it.`;
  }
  const idle = specialists.find(({ pieces: own = [] }) => own.length === 0);
  return (
    idle &&
    `${idle.name} would get nothing to do: with a list, a specialist does only its own \`pieces\`. Move them there, or leave this specialist out.`
  );
}

/** Whether each model the person named says for whom it is. Which ones exist, the card says. */
const choicesProblem = ({ agents, chosen = [] }: NablaBuildSwarmInput) => {
  const empty = chosen.find(
    ({ model, effort, only }) => model === undefined && effort === undefined && only !== "lead",
  );
  if (empty) {
    return `\`chosen\` names no model or effort for \`${empty.agent}\`. Leave it out to let Nabla pick.`;
  }
  const outside =
    agents && chosen.find(({ agent, only }) => only !== "lead" && !agents.includes(agent));
  if (outside) {
    return `\`${outside.agent}\` is in \`chosen\` but not in \`agents\`.`;
  }
  if (chosen.filter(({ only }) => only === "lead").length > 1) return "Only one agent leads.";
  return repeatedProblem(
    "choices for",
    chosen.map(({ agent, only }) => (only === undefined ? agent : `${agent} (${only})`)),
  );
};

/** Nobody in a swarm loses a skill or tool it was told to rely on, and all of them exist. */
const swarmProblem = Effect.fn("NablaToolkit.swarmProblem")(function* (
  input: NablaBuildSwarmInput,
) {
  const { agents = [], chosen = [], specialists = [], tools = [] } = input;
  const plain =
    repeatedProblem(
      "specialists are called",
      specialists.map(({ name }) => name.trim().toLowerCase()),
    ) ??
    choicesProblem(input) ??
    piecesProblem(input);
  if (plain !== undefined) return plain;
  for (const { name, skills = [] } of specialists) {
    for (const skill of skills) {
      if (!(yield* isInLibrary(skill))) {
        return `${name} uses the skill \`${skill}\`, which Nabla does not have. Use one from \`nabla_skills_search\`, or put it in \`instructions\`.`;
      }
    }
  }
  for (const id of tools) {
    const saved = yield* savedTool(id);
    if (saved === null) {
      return `There is no saved tool \`${id}\`. Use an id from \`nabla_tools_search\`, or make the tool first with \`nabla_build_tools\`.`;
    }
    if (saved !== undefined && saved.operation !== "script") {
      return `\`${id}\` is not a tool made of code, so a swarm can't be given it. Leave it out of \`tools\`.`;
    }
  }
  const named = [...chosen, ...specialists].flatMap(({ agent }) => agent ?? []);
  return yield* planProblem(
    undefined,
    [...agents, ...named].map((agent) => ({ agent })),
  );
});

/** A saved eval, `null` if there is no finished one. A read that fails otherwise stops no plan. */
const savedEval = Effect.fn("NablaToolkit.savedEval")(function* (evalId: string) {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  return yield* controlPlane.evalsRead({ evalId }).pipe(
    Effect.catchTags({
      NablaControlPlaneHttpError: ({ status }) => Effect.succeed(status === 404 ? null : undefined),
    }),
    Effect.orElseSucceed(() => undefined),
  );
});

/** Whether the saved eval a test names, or the one its tasks are saved as, is what the plan says. */
const evalProblem = Effect.fn("NablaToolkit.evalProblem")(function* ({
  evalId,
  tasks,
  description,
  baseVersion,
}: NablaBuildTestInput) {
  const saved = yield* savedEval(evalId);
  if (tasks === undefined) {
    if (saved === null) {
      return `There is no saved eval \`${evalId}\`. Use an id from \`nabla_evals_search\`, or write its \`tasks\`.`;
    }
    return saved && saved.kind !== "tasks"
      ? `\`${evalId}\` has no tasks to run. Write \`tasks\` and save them under another id.`
      : undefined;
  }
  if (description === undefined) return "Say in `description` what the tasks measure.";
  if (baseVersion === undefined) {
    return saved
      ? `An eval \`${evalId}\` exists. Leave out \`tasks\` to run it as it is, send its \`version\` as \`baseVersion\` to change it, or pick another id.`
      : undefined;
  }
  if (saved === null) {
    return `There is no saved eval \`${evalId}\` to change. Leave out \`baseVersion\` to save a new one.`;
  }
  return saved?.version !== undefined && saved.version !== baseVersion
    ? `\`${evalId}\` is at version ${saved.version} now. Read it again with \`nabla_evals_read\` before you change it.`
    : undefined;
});

/** Why a saved tool can't judge an answer the way a task says. */
function checkerProblem(
  { id, operation, inputs }: NablaTool,
  { answerAs, given = {} }: NonNullable<NablaBuildTask["tool"]>,
) {
  if (operation !== "script") {
    return `\`${id}\` is not a tool made of code, so it can't check an answer.`;
  }
  if (inputs === undefined) return undefined;
  const names = inputs.map(({ name }) => name);
  const unknown = [answerAs, ...Object.keys(given)].find((name) => !names.includes(name));
  if (unknown !== undefined) {
    return `\`${id}\` has no input \`${unknown}\`. It takes ${names.map((name) => `\`${name}\``).join(", ")}.`;
  }
  if (Object.hasOwn(given, answerAs)) {
    return `The answer goes into \`${answerAs}\`, so leave it out of \`given\`.`;
  }
  const missing = inputs.find(
    ({ name, required }) => required && name !== answerAs && !Object.hasOwn(given, name),
  );
  return missing && `\`${id}\` also needs \`${missing.name}\` in \`given\`.`;
}

/** Whether a whole number in it was too long for JSON to keep every digit. */
const lostDigits = (value: unknown): boolean =>
  typeof value === "number"
    ? Number.isInteger(value) && !Number.isSafeInteger(value)
    : typeof value === "object" && value !== null && Object.values(value).some(lostDigits);

/** Each task can be graded in one way, and everything the test names exists. */
const testProblem = Effect.fn("NablaToolkit.testProblem")(function* (input: NablaBuildTestInput) {
  const { agent, compare = [], tasks = [] } = input;
  const twice = repeatedProblem(
    "tasks share the id",
    tasks.map(({ id }) => id),
  );
  if (twice !== undefined) return twice;
  const unclear = tasks.find(
    ({ answer, number, tool, points }) =>
      [answer, number, tool, points].filter((way) => way !== undefined).length !== 1,
  );
  if (unclear !== undefined) {
    return `Task \`${unclear.id}\` needs exactly one of \`answer\`, \`number\`, \`tool\` and \`points\`.`;
  }
  const long = tasks.find(({ number, tool }) =>
    lostDigits([number?.within === undefined ? number?.equals : null, tool?.given, tool?.expect]),
  );
  if (long !== undefined) {
    return `Task \`${long.id}\` has a whole number too long to keep every digit. Write it as text, in \`answer\` if it is the answer.`;
  }
  if (compare.some((setup) => !setup.agent && !setup.model && !setup.effort && !setup.plain)) {
    return "Give each of `compare` an `agent`, a `model` or an `effort`, or `plain: true`.";
  }
  const checkers = new Map<string, NablaTool | undefined>();
  for (const { id, tool } of tasks) {
    if (tool === undefined) continue;
    const saved = checkers.has(tool.id) ? checkers.get(tool.id) : yield* savedTool(tool.id);
    if (saved === null) {
      return `There is no saved tool \`${tool.id}\` to check answers with. Use an id from \`nabla_tools_search\`, or make the tool first with \`nabla_build_tools\`.`;
    }
    checkers.set(tool.id, saved);
    const unusable = saved && checkerProblem(saved, tool);
    if (unusable) return `Task \`${id}\`: ${unusable}`;
  }
  const named = compare.flatMap((setup) => (setup.agent === undefined ? [] : [setup.agent]));
  return (
    (yield* evalProblem(input)) ??
    (yield* planProblem(
      undefined,
      [agent, ...named].map((id) => ({ agent: id })),
    ))
  );
});

/** People and models write one name in many ways: `Qwen Code`, `qwen-code`. */
const nameKey = (name: string) => name.toLowerCase().replace(/[^a-z0-9]/gu, "");

/** Routines are left out: which of them can run it, only its own agent row says. */
const WORKS_IN: Record<NonNullable<NablaConnectable["worksIn"]>, string> = {
  chat: "Chat and teams",
  chat_only: "Chat",
  teams: "teams",
  terminal: "teams, in a terminal",
};

/** Why there is nothing to press: Nabla can't connect it, or it works already. */
const providerProblem = Effect.fn("NablaToolkit.providerProblem")(function* ({
  provider,
}: NablaBuildProviderInput) {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const { connectable, installed } = yield* (
    controlPlane
      .listAgents()
      // The card looks for itself, so a list that can't be read keeps no card away.
      .pipe(Effect.orElseSucceed(() => ({ connectable: undefined, installed: undefined })))
  );
  if (connectable === undefined) return undefined;
  const wanted = nameKey(provider);
  // Nothing is left of a name in another script, such as `딥시크`.
  const found =
    wanted === ""
      ? undefined
      : connectable.find(({ id, name, also, agentId }) =>
          [id, name, ...also, agentId ?? id].some((known) => nameKey(known) === wanted),
        );
  if (found === undefined) {
    return `Nabla can't connect \`${provider}\`. It can connect ${connectable.map(({ name }) => name).join(", ")}. The person adds a model API's key in Agent Hub › Providers.`;
  }
  if (!found.connected) return undefined;
  if (found.worksIn === "chat" || found.worksIn === "chat_only") {
    const instanceId = installed?.find((agent) => agent.agentId === found.agentId)?.instanceId;
    const providers = yield* (yield* ProviderRegistry.ProviderRegistry).getProviders;
    const inChat = providers.find((candidate) => candidate.instanceId === instanceId);
    // All of it is set up, but it did not start here: the card says why.
    if (checkedStatus(inChat) !== "ready") return undefined;
  }
  const where = found.worksIn === null ? "" : ` and works in ${WORKS_IN[found.worksIn]}`;
  return `${found.name} is connected already${where}. The person changes its account or key in Agent Hub › Providers.`;
});

const showCard = Effect.fn("NablaToolkit.showBuildCard")(function* (
  findProblem: Effect.Effect<
    string | undefined,
    never,
    NablaControlPlane.NablaControlPlane | ProviderRegistry.ProviderRegistry
  >,
  next: string = SAVE_NEXT,
) {
  const scope = yield* McpInvocationContext.requireMcpCapability("nabla");
  const { thread } = yield* McpInvocationContext.requireThreadScope(scope, "This Nabla tool");
  if (thread.subagent === true || NablaTaskThreads.holdsOnlyNabla(scope.capabilities)) {
    return yield* new NablaMcpFailure({ code: "forbidden", message: NO_READER_MESSAGE });
  }
  const problem = yield* findProblem;
  if (problem !== undefined) {
    return yield* new NablaMcpFailure({ code: "invalid_request", message: problem });
  }
  return { shown: true as const, next };
});

const buildTeam = McpToolAccess.actsAsCaller((input: NablaBuildTeamInput) =>
  showCard(
    planProblem(teamProblem(input), [...input.members, ...(input.workflow?.steps ?? [])], input),
  ),
);

export const buildHandlers = {
  nabla_build_ask: McpToolAccess.actsAsCaller(({ choices, agentPicker }: NablaBuildAskInput) => {
    const list = choices ?? [];
    if (agentPicker !== true && list.length < 2) {
      return showCard(Effect.succeed("Give at least two choices."), ANSWER_NEXT);
    }
    const labels = list.map((choice) => choice.label);
    return showCard(
      Effect.succeed(repeatedProblem("choices share the label", labels)),
      ANSWER_NEXT,
    );
  }),
  nabla_build_agent: McpToolAccess.actsAsCaller((input: NablaBuildAgentInput) =>
    showCard(agentsProblem(input)),
  ),
  nabla_change_agents: McpToolAccess.actsAsCaller((input: NablaChangeAgentsInput) =>
    showCard(changesProblem(input), input.teams ? SAVE_NEXT : ANSWER_NEXT),
  ),
  nabla_build_team: buildTeam,
  nabla_build_squad: buildTeam,
  nabla_build_workflow: McpToolAccess.actsAsCaller((input: NablaBuildWorkflowInput) =>
    showCard(planProblem(stepsProblem(input.steps), input.steps)),
  ),
  nabla_build_tools: McpToolAccess.actsAsCaller((input: NablaBuildToolsInput) =>
    showCard(toolsProblem(input)),
  ),
  nabla_build_evals: McpToolAccess.actsAsCaller(
    ({ evals, target, targetId }: NablaBuildEvalsInput) => {
      const ids = evals.map((item) => item.id);
      const names = evals.map((item) => item.name);
      const repeated =
        repeatedProblem("evals share the id", ids) ??
        repeatedProblem("evals share the name", names);
      return showCard(
        repeated === undefined
          ? targetProblem(target === "agent" ? targetId : undefined)
          : Effect.succeed(repeated),
      );
    },
  ),
  nabla_build_summary: McpToolAccess.actsAsCaller((_: NablaBuildSummaryInput) =>
    showCard(Effect.undefined, SUMMARY_NEXT),
  ),
  nabla_build_swarm: McpToolAccess.actsAsCaller((input: NablaBuildSwarmInput) =>
    showCard(swarmProblem(input), START_NEXT),
  ),
  nabla_build_test: McpToolAccess.actsAsCaller((input: NablaBuildTestInput) =>
    showCard(testProblem(input), START_NEXT),
  ),
  nabla_build_provider: McpToolAccess.actsAsCaller((input: NablaBuildProviderInput) =>
    showCard(providerProblem(input), CONNECT_NEXT),
  ),
};

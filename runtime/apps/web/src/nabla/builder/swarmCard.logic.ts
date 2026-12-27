import type { NablaBuildSwarmInput } from "@nabla-engine/contracts";

import { outcomeText } from "./buildCard.logic";
import type {
  SwarmAccess,
  SwarmAgent,
  SwarmChoice,
  SwarmCrew,
  SwarmOrder,
  SwarmRun,
} from "./builderHost";

/** What the person changed in a swarm's plan before starting it. */
export interface SwarmEdits {
  /** Both texts while they are typed; the plan changes once the person is done. */
  readonly draft?: SwarmDraft | undefined;
  readonly goal?: string;
  readonly doneWhen?: ReadonlyArray<string>;
  readonly access?: SwarmAccess;
  /** Every model and effort they want, once they changed one. */
  readonly chosen?: ReadonlyArray<SwarmChoice>;
  /** Whether its cost waits for the person in the Inbox. */
  readonly approval?: boolean;
}

export interface SwarmDraft {
  readonly goal: string;
  /** One point a line. */
  readonly doneWhen: string;
}

/** The points a person typed, without the list marks some put in front. */
export const pointsIn = (text: string): ReadonlyArray<string> =>
  text
    .split("\n")
    .map((line) => line.replace(/^\s*(?:[-*•]|\d{1,2}[.)])\s+/u, "").trim())
    .filter((line) => line !== "");

/** The plan as it stands, with what is being typed only once it is `settled`. */
export const planOf = (input: NablaBuildSwarmInput, edits: SwarmEdits) => ({
  goal: edits.goal ?? input.goal,
  doneWhen: edits.doneWhen ?? input.doneWhen,
});

/** A model and an effort, each undefined where Nabla picks it. */
export interface SwarmPick {
  readonly model: string | undefined;
  readonly effort: string | undefined;
}

const isFor = (agent: string, only: SwarmChoice["only"]) => (choice: SwarmChoice) =>
  choice.agent === agent && choice.only === only;

/** What the person wants this agent's pieces to run on; undefined while Nabla picks. */
export const choiceFor = (chosen: ReadonlyArray<SwarmChoice>, agent: string) =>
  chosen.find(isFor(agent, "pieces")) ?? chosen.find(isFor(agent, undefined));

/** The choices once this agent's pieces run on `pick`. What it leads on stays as it was chosen. */
export function choose(
  chosen: ReadonlyArray<SwarmChoice>,
  agent: string,
  { model, effort }: SwarmPick,
): ReadonlyArray<SwarmChoice> {
  const before = choiceFor(chosen, agent);
  const others = chosen.filter((choice) => choice !== before);
  if (model === undefined && effort === undefined) return others;
  const only = before ? before.only : chosen.some(isFor(agent, "lead")) ? "pieces" : undefined;
  return [
    ...others,
    {
      agent,
      ...(model === undefined ? {} : { model }),
      ...(effort === undefined ? {} : { effort }),
      ...(only === undefined ? {} : { only }),
    },
  ];
}

/**
 * What an agent's row says it runs on, and what its menus offer. A choice that Nabla has not
 * answered yet, or that it refused, reads as the person or the menu named it.
 */
export function runsOn(agent: SwarmAgent, choice: SwarmChoice | undefined, answered: boolean) {
  const asked = answered ? undefined : choice;
  const { models = [], modelId } = agent;
  const option = models.find(({ id }) => id === (asked?.model ?? modelId));
  return {
    models,
    model: asked?.model === undefined ? agent.model : (option?.name ?? asked.model),
    modelId: asked?.model ?? modelId ?? null,
    efforts: option?.efforts ?? [],
    effort: asked?.effort ?? (option?.efforts.length === 0 ? null : agent.effort),
  };
}

/** The choice once the person picks a model, or gives that back. An effort it doesn't take goes. */
export function pickModel(
  now: ReturnType<typeof runsOn>,
  choice: SwarmChoice | undefined,
  model: string | undefined,
): SwarmPick {
  const efforts = now.models.find(({ id }) => id === model)?.efforts;
  const effort = choice?.effort === undefined ? null : now.effort;
  const fits = effort !== null && (efforts === undefined || efforts.includes(effort));
  return { model, effort: fits ? effort : undefined };
}

/** The edits once the person is done typing. */
export function settled({ draft, ...edits }: SwarmEdits): SwarmEdits {
  if (draft === undefined) return edits;
  return { ...edits, goal: draft.goal.trim(), doneWhen: pointsIn(draft.doneWhen) };
}

/** How the card keeps a specialist among the picked agents: no agent's id has a colon. */
export const expertPick = (name: string) => `expert:${name}`;

/** The same for an agent that only leads. */
export const leadPick = (agent: string) => `lead:${agent}`;

/** The agent the person named to lead, unless it takes pieces as well. */
export function onlyLeads(crew: SwarmCrew | null, plan: NablaBuildSwarmInput): string | undefined {
  const lead = plan.chosen?.find(({ only }) => only === "lead")?.agent;
  const works = plan.agents?.length
    ? plan.agents.some((id) => id === lead)
    : crew?.agents.some(({ id, joins }) => id === lead && joins);
  return works ? undefined : lead;
}

/** Who takes part until the person says otherwise. */
export function firstPicks(
  crew: SwarmCrew | null,
  plan: NablaBuildSwarmInput,
): ReadonlySet<string> {
  const lead = onlyLeads(crew, plan);
  return new Set([
    ...(crew?.joined ?? []).map((id) => (id === lead ? leadPick(id) : id)),
    ...(plan.specialists ?? []).map(({ name }) => expertPick(name)),
  ]);
}

export const agentsIn = (picked: ReadonlySet<string>): ReadonlyArray<string> =>
  [...picked].filter((id) => !id.includes(":")).toSorted();

/** What the person wants whoever takes part to run on. */
export const choicesIn = (
  input: NablaBuildSwarmInput,
  edits: SwarmEdits,
  picked: ReadonlySet<string>,
): ReadonlyArray<SwarmChoice> =>
  (edits.chosen ?? input.chosen ?? []).filter(
    ({ agent, only }) => picked.has(agent) || (only === "lead" && picked.has(leadPick(agent))),
  );

/**
 * The agents the card shows at once and those it folds away: whoever the plan or the person takes
 * stays in sight, also after a press that leaves them out.
 */
export function shownAgents(
  { agents }: SwarmCrew,
  plan: NablaBuildSwarmInput,
  picked: ReadonlySet<string>,
) {
  const main = agents.filter(
    ({ id, joins }) =>
      picked.has(id) ||
      plan.chosen?.some(({ agent }) => agent === id) ||
      (plan.agents?.includes(id) ?? joins),
  );
  return main.length === 0
    ? { main: agents, rest: [] }
    : { main, rest: agents.filter((agent) => !main.includes(agent)) };
}

export function orderOf(
  input: NablaBuildSwarmInput,
  edits: SwarmEdits,
  picked: ReadonlySet<string>,
  access: SwarmAccess,
): SwarmOrder {
  const { title, tools, checkPieces, atOnce } = input;
  const chosen = choicesIn(input, edits, picked);
  const experts = input.specialists ?? [];
  const specialists = experts.filter(({ name }) => picked.has(expertPick(name)));
  // Whoever is free does the pieces of a specialist the person left out.
  const pieces = [
    ...(input.pieces ?? []),
    ...experts.flatMap((expert) => (specialists.includes(expert) ? [] : (expert.pieces ?? []))),
  ];
  return {
    title,
    ...planOf(input, edits),
    agents: agentsIn(picked),
    access,
    ...(chosen.length === 0 ? {} : { chosen }),
    ...(atOnce === undefined ? {} : { atOnce }),
    ...(pieces.length === 0 ? {} : { pieces }),
    ...(specialists.length === 0 ? {} : { specialists }),
    ...(tools === undefined ? {} : { tools }),
    ...(checkPieces === undefined ? {} : { checkPieces }),
  };
}

/** The card's answer once its swarm runs: the title for the person, the rest for the agent. */
export function startedText(runId: string, order: SwarmOrder, input: NablaBuildSwarmInput) {
  const points = order.doneWhen.join(" | ");
  const names = order.specialists?.map(({ name }) => name) ?? [];
  const chosen = order.chosen?.map(({ agent, model, effort, only }) =>
    [agent, model, effort && `${effort} effort`, only && `for ${only}`].filter(Boolean).join(" "),
  );
  return [
    outcomeText([order.title]),
    `The person started it: run ${runId}, access ${order.access}, agents ${order.agents.join(", ")}` +
      (names.length === 0 ? "." : `, specialists ${names.join(", ")}.`),
    ...(chosen === undefined ? [] : [`What the person chose: ${chosen.join("; ")}.`]),
    ...(order.goal === input.goal ? [] : [`They changed the goal: ${order.goal}`]),
    ...(points === input.doneWhen.join(" | ")
      ? []
      : [`They changed what has to be true at the end: ${points || "nothing"}`]),
    "It works by itself, and its result comes back to this chat. Never poll it. Say in one short sentence that it runs, then end your turn.",
  ].join("\n");
}

const REACH: ReadonlyArray<SwarmAccess> = ["read", "edits", "full"];

export const isWider = (access: SwarmAccess, than: SwarmAccess) =>
  REACH.indexOf(access) > REACH.indexOf(than);

/** Where a swarm stands, for the word on its card: done only if everything it was to do is true. */
export function standing({ status, paused, points }: SwarmRun) {
  switch (status) {
    case "running":
      return paused ? "paused" : "running";
    case "completed":
      return points.every(({ state }) => state === "met") ? "met" : "finished";
    case "usage_limited":
      return "limited";
    default:
      return status;
  }
}

import { ProviderDriverKind, type OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import { resolveEngineMcpToolId } from "@nabla-engine/shared/engineMcpToolPresentation";
import { compactDynamicToolOutput } from "@nabla-engine/shared/toolOutput";

import { readNablaHost } from "../native/host";
import type { NablaCrewAgent } from "./crew.logic";

/** Asked for, under way, over, or closed before it began. */
export type NablaTeamRunState =
  | "asked"
  | "starting"
  | "running"
  | "done"
  | "failed"
  | "stopped"
  | "closed";

export type NablaTeamRunAgentState =
  | "idle"
  | "queued"
  | "running"
  | "waiting"
  | "done"
  | "failed"
  | "usage_limited"
  | "stopped"
  | "skipped";

/** One step of the run, by who takes it. */
export interface NablaTeamRunAgent {
  readonly id: string;
  readonly title: string;
  readonly name: string;
  /** Null for a step the person takes. */
  readonly agentId: string | null;
  /** The harness a specialized agent runs on; null for a base agent, whose face is its logo. */
  readonly driverKind: ProviderDriverKind | null;
  readonly state: NablaTeamRunAgentState;
  /** What it does now; empty unless it works. */
  readonly now: string;
  /** How long its earlier turns took, and since when the present one runs. */
  readonly seconds: number;
  readonly since: number | null;
}

/** A team run asked for from the chat, as Nabla follows it (interface 6, `teamRuns`). */
export interface NablaTeamRun {
  readonly state: NablaTeamRunState;
  /** Why it closed before it began. */
  readonly word: string;
  readonly team: string;
  /** Its record in Nabla; null before it starts and after it is deleted. */
  readonly runId: string | null;
  readonly agents: ReadonlyArray<NablaTeamRunAgent>;
}

const RUN_STATES: ReadonlySet<unknown> = new Set<NablaTeamRunState>([
  "asked",
  "starting",
  "running",
  "done",
  "failed",
  "stopped",
  "closed",
]);
const AGENT_STATES: ReadonlySet<unknown> = new Set<NablaTeamRunAgentState>([
  "idle",
  "queued",
  "running",
  "waiting",
  "done",
  "failed",
  "usage_limited",
  "stopped",
  "skipped",
]);
const MOST_AGENTS = 200;

type Raw = { readonly [key: string]: unknown };
const isRecord = (value: unknown): value is Raw =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const text = (value: unknown, most: number) =>
  typeof value === "string" ? value.trim().slice(0, most) : "";
const id = (value: unknown) => text(value, 200) || null;

function readAgent(raw: unknown): ReadonlyArray<NablaTeamRunAgent> {
  if (!isRecord(raw)) return [];
  const step = id(raw.id);
  const name = text(raw.name, 120) || text(raw.title, 120);
  if (step === null || name === "" || !AGENT_STATES.has(raw.state)) return [];
  const { seconds, since } = raw;
  const driver = id(raw.driver);
  return [
    {
      id: step,
      title: text(raw.title, 120) || name,
      name,
      agentId: id(raw.agentId),
      driverKind: driver === null ? null : ProviderDriverKind.make(driver),
      state: raw.state as NablaTeamRunAgentState,
      now: text(raw.now, 300),
      seconds: typeof seconds === "number" && seconds > 0 && Number.isFinite(seconds) ? seconds : 0,
      since: typeof since === "number" && Number.isFinite(since) ? since : null,
    },
  ];
}

/** What Nabla says of a request; null while it has not read it, and for what is not one of its. */
export function readNablaTeamRun(input: unknown): NablaTeamRun | null {
  if (!isRecord(input) || !RUN_STATES.has(input.state)) return null;
  return {
    state: input.state as NablaTeamRunState,
    word: text(input.word, 40),
    team: text(input.team, 120),
    runId: id(input.runId),
    agents: Array.isArray(input.agents)
      ? input.agents.slice(0, MOST_AGENTS).flatMap(readAgent)
      : [],
  };
}

/** The team run a chat agent asked for with this call; undefined where nothing follows such runs. */
export function teamRunRequestOf(item: OrchestrationV2TurnItem): string | undefined {
  if (item.type !== "dynamic_tool" || item.status !== "completed") return undefined;
  if (resolveEngineMcpToolId(item.toolName) !== "nabla_team_run") return undefined;
  if (readNablaHost()?.teamRuns == null) return undefined;
  const output = compactDynamicToolOutput(item.output);
  return output?.isError === true ? undefined : output?.requestId;
}

/** The words on the head of a card. */
export function teamRunHead({ state, team }: Pick<NablaTeamRun, "state" | "team">): string {
  if (state === "asked") return `${team || "The team"} waits for your approval`;
  const name = team || "the team";
  if (state === "closed") return `Asked for ${name}`;
  if (state === "starting") return `Starting ${name}`;
  return `${state === "running" ? "Working" : "Worked"} with ${name}`;
}

const ENDS = { failed: "Failed", stopped: "Stopped" } as const;

/** How a run ended, unless the line of the agent it ended at says it; empty while all is well. */
export function teamRunWord({ state, word, agents }: NablaTeamRun): string {
  if (state === "closed") return word;
  if (state !== "failed" && state !== "stopped") return "";
  return agents.some((agent) => agent.state === state) ? "" : ENDS[state];
}

const TELLING: ReadonlySet<NablaTeamRunAgentState> = new Set([
  "running",
  "waiting",
  "failed",
  "usage_limited",
]);

/** Whether an agent's line says more than that its turn is over or yet to come. */
export const teamRunAgentTells = ({ state }: Pick<NablaTeamRunAgent, "state">): boolean =>
  TELLING.has(state);

/** How long an agent worked, as the clock of an agent's row reads it. */
export function teamRunClock(
  agent: Pick<NablaTeamRunAgent, "seconds" | "since">,
): Pick<NablaCrewAgent, "status" | "startedAt" | "completedAt"> {
  const spent = agent.seconds * 1000;
  const iso = (ms: number) => new Date(ms).toISOString();
  return agent.since === null
    ? { status: "completed", startedAt: iso(0), completedAt: iso(spent) }
    : { status: "running", startedAt: iso(agent.since - spent), completedAt: null };
}

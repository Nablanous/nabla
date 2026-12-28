import {
  isNablaTeam,
  NABLA_HARNESS_DRIVER,
  type NablaEngineAgent,
  type NablaInstalledAgent,
} from "@nabla-engine/contracts";

import { nablaAgentLook, type NablaAgentLook } from "../agentNames";
import type { BuilderBase } from "./builderHost";

export interface TeamPickerCandidate extends Partial<NablaAgentLook> {
  readonly id: string;
  readonly name: string;
  readonly description: string;
  readonly driver: string | null;
  readonly modelName: string | null;
  readonly kind: "specialized" | "base";
  /** Chat can't hand it work until the person changes that in Agent Hub, so it can only lead. */
  readonly leadsOnly?: boolean;
}

const AGENT_PREFIX = "agent:";
const LEAD_PREFIX = "lead:";
const CHOICE_PREFIX = "choice:";

export const agentPickKey = (agentId: string) => `${AGENT_PREFIX}${agentId}`;
export const leadPickKey = (agentId: string) => `${LEAD_PREFIX}${agentId}`;
export const choicePickKey = (label: string) => `${CHOICE_PREFIX}${label}`;

/**
 * What an agent can do in a team, as the engine checks the plan it goes into (`buildTools.ts`): do a
 * member's work, only lead, or neither because it is off or can't start.
 */
function partFor(agent: NablaEngineAgent): "member" | "lead" | null {
  const { refusal } = agent;
  // In Chat only a person starts an agent on a coding agent that Nabla runs, such as DeepSeek.
  if (agent.builtIn || agent.harness) return null;
  if (refusal !== null) {
    // `disabled` while its Use in chat is on means that the agent itself is off.
    const off = refusal.code === "disabled" && agent.enabled;
    if (off || refusal.code === "not_installed" || refusal.code === "signed_out") return null;
  }
  // Chat has no engine for it, such as an agent on an API key: Nabla runs its team.
  if (agent.baseDriver === null || refusal?.code === "unsupported_base") return "member";
  // One that takes no work yet does once the person approves the team.
  return refusal === null ? "member" : "lead";
}

/**
 * The agents a person can pick for a team: specialized ones first, then the installed ones that are
 * ready. A team, Del and an agent that can't start are not among them.
 */
export function buildTeamPickerCandidates(
  agents: ReadonlyArray<NablaEngineAgent>,
  installed: ReadonlyArray<NablaInstalledAgent>,
  bases: ReadonlyArray<BuilderBase> | null,
  modelName: (driver: string | null, model: string | null) => string,
): ReadonlyArray<TeamPickerCandidate> {
  const out: Array<TeamPickerCandidate> = [];
  const seen = new Set<string>();

  for (const agent of agents) {
    if (isNablaTeam(agent) || agent.agentId === "del" || seen.has(agent.agentId)) continue;
    seen.add(agent.agentId);
    const part = partFor(agent);
    if (part === null) continue;
    out.push({
      id: agent.agentId,
      name: agent.name,
      description: agent.description,
      driver: agent.baseDriver,
      modelName: agent.modelLabel ?? modelName(agent.baseDriver, agent.model),
      kind: "specialized",
      ...(part === "lead" ? { leadsOnly: true } : {}),
      ...nablaAgentLook(agent),
    });
  }

  for (const agent of installed) {
    // An agent that Chat runs through its harness takes no work from a lead yet.
    if (agent.driver === NABLA_HARNESS_DRIVER) continue;
    // A sign-in that Nabla is still checking settles by itself.
    const refused = agent.refusal !== null && agent.refusal.code !== "account_unverified";
    if (refused || agent.agentId === "del" || seen.has(agent.agentId)) continue;
    seen.add(agent.agentId);
    const matchingBase = bases?.find((base) => base.id === agent.agentId);
    out.push({
      id: agent.agentId,
      name: agent.name || agent.agentId,
      description: "Base provider",
      driver: agent.driver,
      modelName: matchingBase?.models[0]?.name ?? null,
      kind: "base",
    });
  }

  for (const base of bases ?? []) {
    if (base.kind === "api" || base.personOnly === true) continue;
    if (!base.ready || base.disabled === true || seen.has(base.id)) continue;
    seen.add(base.id);
    out.push({
      id: base.id,
      name: base.name,
      description: "Base provider",
      driver: base.driver,
      modelName: base.models[0]?.name ?? null,
      kind: "base",
    });
  }

  return out;
}

/** Splits picker candidates into Specialized agents and Base providers while preserving order. */
export function groupTeamPickerCandidates(candidates: ReadonlyArray<TeamPickerCandidate>): {
  readonly specialized: ReadonlyArray<TeamPickerCandidate>;
  readonly providers: ReadonlyArray<TeamPickerCandidate>;
} {
  const specialized: Array<TeamPickerCandidate> = [];
  const providers: Array<TeamPickerCandidate> = [];
  for (const candidate of candidates) {
    if (candidate.kind === "specialized") specialized.push(candidate);
    else providers.push(candidate);
  }
  return { specialized, providers };
}

export function extractTeamPickerSelection(picked: ReadonlySet<string>): {
  readonly agentIds: ReadonlySet<string>;
  readonly leadId: string | null;
  readonly choiceLabels: ReadonlySet<string>;
} {
  const agentIds = new Set<string>();
  const choiceLabels = new Set<string>();
  let leadId: string | null = null;
  for (const entry of picked) {
    if (entry.startsWith(AGENT_PREFIX)) {
      agentIds.add(entry.slice(AGENT_PREFIX.length));
    } else if (entry.startsWith(LEAD_PREFIX) && leadId === null) {
      leadId = entry.slice(LEAD_PREFIX.length);
    } else if (entry.startsWith(CHOICE_PREFIX)) {
      choiceLabels.add(entry.slice(CHOICE_PREFIX.length));
    }
  }
  if (leadId !== null && !agentIds.has(leadId)) {
    leadId = null;
  }
  return { agentIds, leadId, choiceLabels };
}

export function toggleTeamPickerAgent(
  picked: ReadonlySet<string>,
  agentId: string,
  multiple: boolean,
): ReadonlySet<string> {
  const key = agentPickKey(agentId);
  const next = new Set(picked);
  if (!multiple) {
    for (const entry of next) {
      if (entry.startsWith(AGENT_PREFIX) || entry.startsWith(LEAD_PREFIX)) {
        next.delete(entry);
      }
    }
    if (!picked.has(key)) next.add(key);
    return next;
  }
  if (next.delete(key)) {
    next.delete(leadPickKey(agentId));
  } else {
    next.add(key);
  }
  return next;
}

export function toggleTeamPickerLead(
  picked: ReadonlySet<string>,
  agentId: string,
): ReadonlySet<string> {
  const next = new Set(picked);
  const target = leadPickKey(agentId);
  const wasLead = next.has(target);
  for (const entry of next) {
    if (entry.startsWith(LEAD_PREFIX)) next.delete(entry);
  }
  if (!wasLead) {
    next.add(agentPickKey(agentId));
    next.add(target);
  }
  return next;
}

export function toggleTeamPickerChoice(
  picked: ReadonlySet<string>,
  label: string,
): ReadonlySet<string> {
  const next = new Set(picked);
  const key = choicePickKey(label);
  if (!next.delete(key)) next.add(key);
  return next;
}

const formatAgentRef = (agent: TeamPickerCandidate) =>
  agent.name.toLowerCase() === agent.id.toLowerCase() ? agent.name : `${agent.name} (${agent.id})`;

/** Formats the picker's selection into a readable chat reply carrying exact agent IDs. */
export function formatTeamPickerReply(
  candidates: ReadonlyArray<TeamPickerCandidate>,
  choiceLabels: ReadonlyArray<string>,
  picked: ReadonlySet<string>,
): string {
  const selection = extractTeamPickerSelection(picked);
  const selectedAgents = candidates.filter((candidate) => selection.agentIds.has(candidate.id));
  const selectedChoices = choiceLabels.filter((label) => selection.choiceLabels.has(label));
  const parts: Array<string> = [];

  if (selectedAgents.length > 0) {
    parts.push(`Members: ${selectedAgents.map(formatAgentRef).join(", ")}`);
    const lead =
      selection.leadId === null
        ? undefined
        : selectedAgents.find((agent) => agent.id === selection.leadId);
    if (lead !== undefined) {
      parts.push(`Lead: ${formatAgentRef(lead)}`);
    }
  }
  if (selectedChoices.length > 0) {
    parts.push(
      parts.length > 0 ? `Also: ${selectedChoices.join(", ")}` : selectedChoices.join(", "),
    );
  }
  return parts.join(" · ");
}

/** Restores picked agents, lead, and extra choices from a persisted reply string. */
export function parseTeamPickerReply(
  reply: string,
  candidates: ReadonlyArray<TeamPickerCandidate>,
  choiceLabels: ReadonlyArray<string>,
): ReadonlySet<string> {
  const picked = new Set<string>();
  const segments = reply.split(" · ");
  for (const segment of segments) {
    if (segment.startsWith("Members: ")) {
      const body = segment.slice("Members: ".length);
      for (const candidate of candidates) {
        const ref = formatAgentRef(candidate);
        if (
          body === ref ||
          body.startsWith(`${ref}, `) ||
          body.includes(`, ${ref}, `) ||
          body.endsWith(`, ${ref}`)
        ) {
          picked.add(agentPickKey(candidate.id));
        }
      }
    } else if (segment.startsWith("Lead: ")) {
      const body = segment.slice("Lead: ".length);
      const lead = candidates.find((candidate) => formatAgentRef(candidate) === body);
      if (lead !== undefined) {
        picked.add(agentPickKey(lead.id));
        picked.add(leadPickKey(lead.id));
      }
    } else {
      const body = segment.startsWith("Also: ") ? segment.slice("Also: ".length) : segment;
      for (const label of choiceLabels) {
        if (
          body === label ||
          body.startsWith(`${label}, `) ||
          body.includes(`, ${label}, `) ||
          body.endsWith(`, ${label}`)
        ) {
          picked.add(choicePickKey(label));
        }
      }
    }
  }
  return picked;
}

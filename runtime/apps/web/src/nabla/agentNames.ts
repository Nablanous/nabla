import {
  type HandoffEndpoints,
  type ModelSwitchChange,
  resolveHandoffEndpoints,
} from "@nabla-engine/client-runtime/handoff";
import { resolveThreadProviderStack } from "@nabla-engine/client-runtime/state/models";
import type { EnvironmentThreadShell } from "@nabla-engine/client-runtime/state/shell";
import {
  defaultInstanceIdForDriver,
  type EnvironmentId,
  findNablaAgent,
  isNablaInstanceId,
  isNablaTeam,
  NABLA_HARNESS_DRIVER,
  ProviderDriverKind,
  type ModelSelection,
  type NablaEngineAgent,
  type OrchestrationV2ModelSwitch,
  type ProviderInstanceId,
  type ServerProvider,
  type ServerProviderModel,
} from "@nabla-engine/contracts";
import { formatModelSlugName, unlistedModelName } from "@nabla-engine/shared/model";

import { getTriggerDisplayModelName } from "../components/chat/providerIconUtils";
import type { ComposerThreadDraftState } from "../composerDraftStore";
import { deriveProviderInstanceEntries, NO_PROVIDER_MODEL_SELECTION } from "../providerInstances";
import { isNablaDelAgent } from "./nablaTimeline.logic";
import { unlistedModelLabel } from "./unlistedModel";

const NABLA_INSTANCE_PREFIX = "nabla-";
// Interface 4.1: the bases agents run on; any other arrives refused, never registered.
const AGENT_BASE_DRIVERS: ReadonlySet<string> = new Set([
  "claudeAgent",
  "codex",
  "antigravity",
  "localModel",
  NABLA_HARNESS_DRIVER,
]);

/** The face Nabla picked for an agent, null for one with a photo. Any name may be new to this build. */
export interface NablaAgentLook {
  readonly profileIcon: string | null;
  readonly profileColor: string | null;
  readonly profileHead: string | null;
}

/** One face in a team's picture: the look of an agent, and the coding agent whose logo stands in. */
export interface NablaTeamMemberFace extends NablaAgentLook {
  readonly agentId: string;
  readonly driver: string | null;
}

/** A `nabla-*` instance as the engine web shows it: its face, its name and its base's logo. */
export interface NablaAgentIdentity extends NablaAgentLook {
  readonly agentId: string;
  /** The computer it is on, whose agent of that id it is (Nabla D886). Unset: this one's. */
  readonly environmentId?: EnvironmentId;
  readonly name: string;
  /** Its harness. Null when neither the instance nor the agent list names the base: no logo shows. */
  readonly driverKind: ProviderDriverKind | null;
  /** The coding agent behind `NABLA_HARNESS_DRIVER`, by its id in Nabla's catalog, for its logo. */
  readonly harness?: string | null;
  /** A team shows its agents' faces in one picture, and Del has a mark of its own. */
  readonly kind: "agent" | "team" | "del";
  /** A team's id in Nabla, which its picture is drawn from. */
  readonly teamId?: string;
  /** What its picture is drawn from on the person's other computers, which have no such team. */
  readonly faces?: ReadonlyArray<NablaTeamMemberFace>;
  /** Present on the lead shown in place of a team in Chat. */
  readonly teamName?: string;
}

interface InstanceEntry {
  readonly displayName: string;
  readonly driverKind: ProviderDriverKind;
}

const listedAgent = (agents: ReadonlyArray<NablaEngineAgent>, instanceId: ProviderInstanceId) =>
  findNablaAgent(agents, "instanceId", instanceId);

/** An agent row's face: the open keys first, which carry the names the closed ones do not know. */
export const nablaAgentLook = (
  agent:
    | Pick<
        NablaEngineAgent,
        "profile_icon" | "profile_color" | "profile_head" | "profileIcon" | "profileColor"
      >
    | undefined,
): NablaAgentLook => ({
  profileIcon: agent?.profile_icon ?? agent?.profileIcon ?? null,
  profileColor: agent?.profile_color ?? agent?.profileColor ?? null,
  profileHead: agent?.profile_head ?? null,
});

/**
 * A deleted agent's id in words, all that is left of its name: `desk_helper` reads `Desk helper`. A
 * deleted team's reads the same way, without the mark its row carries (`teamAgentIds`).
 */
function wordsOfId(id: string): string {
  const words = id
    .replace(/^(?:team|squad)--/, "")
    .replaceAll(/[_-]+/g, " ")
    .trim();
  return words === "" ? id : `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

/**
 * The name the engine web gives a `nabla-*` instance (interface 12c), null for a basic one: the
 * registered entry's, which the registry takes from the agent, else the agent's in the agent list,
 * which still lists an agent turned off or refused, else its id in words. The placeholder a draft holds
 * until an agent is known has the prefix too, and stands for none.
 */
export function nablaAgentNameForInstance(
  instanceId: ProviderInstanceId,
  entry: { readonly displayName: string } | null | undefined,
  agents: ReadonlyArray<NablaEngineAgent> = [],
): string | null {
  if (!isNablaInstanceId(instanceId) || instanceId === NO_PROVIDER_MODEL_SELECTION.instanceId) {
    return null;
  }
  if (entry != null) return entry.displayName;
  const agent = listedAgent(agents, instanceId);
  return agent === undefined
    ? wordsOfId(instanceId.slice(NABLA_INSTANCE_PREFIX.length))
    : agent.name.trim() || agent.agentId;
}

/**
 * The agent a `nabla-*` instance runs: its name, base driver and face; null for a basic instance.
 * `agents` is the list of the computer it is on, and `environmentId` that computer.
 */
export function nablaAgentIdentity(
  instanceId: ProviderInstanceId,
  entry: InstanceEntry | null | undefined,
  agents: ReadonlyArray<NablaEngineAgent> = [],
  environmentId?: EnvironmentId,
): NablaAgentIdentity | null {
  const name = nablaAgentNameForInstance(instanceId, entry, agents);
  if (name === null) return null;
  const agent = listedAgent(agents, instanceId);
  const base = agent?.baseDriver ?? null;
  const team = agent !== undefined && isNablaTeam(agent);
  return {
    agentId: agent?.agentId ?? instanceId.slice(NABLA_INSTANCE_PREFIX.length),
    ...(environmentId === undefined ? {} : { environmentId }),
    name,
    driverKind:
      entry?.driverKind ??
      (base !== null && AGENT_BASE_DRIVERS.has(base) ? ProviderDriverKind.make(base) : null),
    ...(agent?.harness ? { harness: agent.harness } : {}),
    kind: isNablaDelAgent(instanceId, agent) ? "del" : team ? "team" : "agent",
    ...(team && agent.teamId ? { teamId: agent.teamId } : {}),
    ...(team && agent.faces?.length
      ? {
          faces: agent.faces.map((face) => ({
            agentId: face.agentId,
            driver: face.harness ?? null,
            ...nablaAgentLook(face),
          })),
        }
      : {}),
    ...nablaAgentLook(agent),
  };
}

/**
 * The agent that speaks for a team: the one its row names as its lead. Null while the list has no
 * such agent, and where two go by that name.
 */
export function nablaTeamLead(
  team: Pick<NablaAgentIdentity, "agentId" | "environmentId">,
  agents: ReadonlyArray<NablaEngineAgent>,
): NablaAgentIdentity | null {
  const name = findNablaAgent(agents, "agentId", team.agentId)?.leadName;
  if (name == null) return null;
  const [lead, twin] = agents.filter((agent) => !isNablaTeam(agent) && agent.name === name);
  return lead === undefined || twin !== undefined
    ? null
    : nablaAgentIdentity(lead.instanceId, null, agents, team.environmentId);
}

/** A chat names the agent answering for a team only when its lead resolves unambiguously. */
export function nablaChatAgent(
  instanceId: ProviderInstanceId,
  entry: InstanceEntry | null | undefined,
  agents: ReadonlyArray<NablaEngineAgent> = [],
  environmentId?: EnvironmentId,
): NablaAgentIdentity | null {
  const agent = nablaAgentIdentity(instanceId, entry, agents, environmentId);
  if (agent?.kind !== "team") return agent;
  const lead = nablaTeamLead(agent, agents);
  return lead === null ? agent : { ...lead, teamName: agent.name };
}

/** `text` says nothing that `name` has not said: `Nabla Engine` under `Nabla Engine Lead`. */
function repeatsName(text: string, name: string): boolean {
  const words = (value: string) => value.trim().toLocaleLowerCase().split(/\s+/);
  const said = words(name);
  return words(text).every((word, index) => word === said[index]);
}

/** The title a row shows below its agent: none where it only repeats the agent's name. */
export function nablaRowTitle(title: string, agentName: string): string | null {
  return repeatsName(title, agentName) ? null : title;
}

/** The team a row names last: none where the title or the agent's name says it already. */
export function nablaRowTeam(
  team: string | undefined,
  title: string,
  agentName: string,
): string | null {
  return team && team !== title && !repeatsName(team, agentName) ? team : null;
}

/** A row's mark for its height: three lines, or fewer where one has nothing to add. */
export function nablaRowLines(hasTitle: boolean, hasNote: boolean) {
  if (hasTitle && hasNote) return {};
  return hasTitle || hasNote ? { "data-nabla-two-lines": "" } : { "data-nabla-one-line": "" };
}

type AgentThread = Pick<
  EnvironmentThreadShell,
  "environmentId" | "providerInstanceHistory" | "modelSelection" | "runtime"
>;

/**
 * The agent a thread's sidebar row names: the one on its provider stack's current instance.
 * `entries` and `agents` are those of the thread's own computer.
 */
export function nablaThreadAgent(
  thread: AgentThread,
  entries: ReadonlyMap<string, InstanceEntry> | undefined,
  agents: ReadonlyArray<NablaEngineAgent> | undefined,
): NablaAgentIdentity | null {
  const stack = resolveThreadProviderStack(thread);
  const current = stack[stack.length - 1]!;
  return nablaChatAgent(current, entries?.get(current), agents, thread.environmentId);
}

/**
 * `nablaThreadAgent`'s name alone, for a row's accessible name. A row reads it apart from the
 * agent it draws: the React Compiler treats whatever a call receives as changed by it, so handing
 * the drawn agent to a call after the row's hooks would rebuild its marks on every render.
 */
export function nablaThreadAgentName(
  thread: AgentThread,
  entries: ReadonlyMap<string, InstanceEntry>,
  agents: ReadonlyArray<NablaEngineAgent> | undefined,
): string | undefined {
  const agent = nablaThreadAgent(thread, entries, agents);
  return agent?.teamName ? `${agent.name}, leads ${agent.teamName}` : agent?.name;
}

/** `<agent> · <model>`, or the agent alone when the model is not known. */
export function nablaAgentModelLabel(agentName: string, modelLabel: string | null): string {
  return modelLabel === null ? agentName : `${agentName} · ${modelLabel}`;
}

/**
 * A model of an agent whose instance is gone, named as its base's default instance names it (an
 * agent runs its base's models), else as any model that no provider lists.
 */
export function nablaGoneAgentModelName(
  agent: Pick<NablaAgentIdentity, "driverKind">,
  model: string,
  entries: Iterable<{
    readonly instanceId: string;
    readonly models: ReadonlyArray<ServerProviderModel>;
  }>,
): string {
  if (agent.driverKind === null) return unlistedModelLabel(model, null);
  const baseInstanceId = defaultInstanceIdForDriver(agent.driverKind);
  for (const entry of entries) {
    if (entry.instanceId !== baseInstanceId) continue;
    const listed = entry.models.find((candidate) => candidate.slug === model);
    if (listed) return getTriggerDisplayModelName(listed, agent.driverKind);
  }
  return unlistedModelLabel(model, agent.driverKind);
}

/** The agent a sidebar draft row names: the one its composer picked, if it picked an agent. */
export function nablaDraftAgent(
  composer: Pick<ComposerThreadDraftState, "activeProvider" | "modelSelectionByProvider">,
  entries: ReadonlyMap<string, InstanceEntry> | undefined,
  agents: ReadonlyArray<NablaEngineAgent> | undefined,
  environmentId?: EnvironmentId,
): NablaAgentIdentity | null {
  const selection =
    composer.activeProvider === null
      ? undefined
      : composer.modelSelectionByProvider[composer.activeProvider];
  return selection === undefined
    ? null
    : nablaChatAgent(
        selection.instanceId,
        entries?.get(selection.instanceId),
        agents,
        environmentId,
      );
}

/**
 * A model switch to or from an agent (interface 12c), which shows even when only the instance
 * changed: an agent side by the agent's name, a basic side by its model, each with its effort
 * when the effort changed. Null when the instance stayed or neither side is an agent.
 */
export function nablaAgentSwitchLabel(
  { from, to }: OrchestrationV2ModelSwitch,
  providers: ReadonlyArray<ServerProvider>,
  agents: ReadonlyArray<NablaEngineAgent>,
  change: ModelSwitchChange | null,
): string | null {
  if (from.instanceId === to.instanceId) return null;
  if (!isNablaInstanceId(from.instanceId) && !isNablaInstanceId(to.instanceId)) return null;
  const entries = deriveProviderInstanceEntries(providers);
  const describe = (selection: ModelSelection, effort: string | undefined) => {
    const entry = entries.find((candidate) => candidate.instanceId === selection.instanceId);
    const model = entry?.models.find((candidate) => candidate.slug === selection.model);
    const name =
      nablaAgentNameForInstance(selection.instanceId, entry, agents) ??
      (model
        ? getTriggerDisplayModelName(model, entry?.driverKind)
        : unlistedModelLabel(selection.model, entry?.driverKind));
    return [name, effort].filter(Boolean).join(" ");
  };
  return `${describe(from, change?.effort?.from)} → ${describe(to, change?.effort?.to)}`;
}

/**
 * The provider that lists a model an agent ran before its model changed or it moved to another
 * company's CLI (Nabla D848). Undefined while the agent's own instance lists the model, or is gone.
 */
export function nablaFormerProvider(
  providers: ReadonlyArray<ServerProvider>,
  { instanceId, model }: Pick<ModelSelection, "instanceId" | "model">,
): ServerProvider | undefined {
  if (!isNablaInstanceId(instanceId)) return undefined;
  const lists = ({ models }: ServerProvider) => models.some(({ slug }) => slug === model);
  const own = providers.find((candidate) => candidate.instanceId === instanceId);
  return own === undefined || lists(own) ? undefined : providers.find(lists);
}

/** A model switch within one agent, its former side on the provider that still lists that model. */
export function nablaMovedModelSwitch(
  modelSwitch: OrchestrationV2ModelSwitch,
  providers: ReadonlyArray<ServerProvider>,
): OrchestrationV2ModelSwitch {
  const { from, to } = modelSwitch;
  const former = nablaFormerProvider(providers, from);
  return former === undefined || from.instanceId !== to.instanceId
    ? modelSwitch
    : { from: { ...from, instanceId: former.instanceId }, to };
}

/**
 * The ends of a handoff. The engine records every model whose history went over; an agent that moved
 * (Nabla D848) came from the one it ran last, as far as the runs before are loaded.
 */
export function nablaHandoffEndpoints(
  ...[item, runs]: Parameters<typeof resolveHandoffEndpoints>
): HandoffEndpoints {
  const all = resolveHandoffEndpoints(item, runs);
  const { instanceId } = all.to;
  if (!isNablaInstanceId(instanceId) || all.from.some((end) => end.instanceId !== instanceId)) {
    return all;
  }
  const last = resolveHandoffEndpoints({ ...item, fromModelSelections: undefined }, runs);
  return last.from.some(({ model }) => model) ? last : all;
}

/**
 * The row of a chat that went on with an agent that moved (Nabla D848): its models, such as
 * `GPT-6.3 Astra → Claude Opus 5.6`, empty when they stayed the same. Null for a handoff between two.
 */
export function nablaMoveLabel(
  { from, to }: HandoffEndpoints,
  providers: ReadonlyArray<ServerProvider>,
): string | null {
  const { instanceId } = to;
  if (!isNablaInstanceId(instanceId) || from.length === 0) return null;
  if (from.some((endpoint) => endpoint.instanceId !== instanceId)) return null;
  const nameOf = (model: string) => {
    const provider =
      nablaFormerProvider(providers, { instanceId, model }) ??
      providers.find((candidate) => candidate.instanceId === instanceId);
    const listed = provider?.models.find(({ slug }) => slug === model);
    return listed?.name ?? formatModelSlugName(unlistedModelName(model));
  };
  const before = new Set(from.flatMap(({ model }) => (model && model !== to.model ? [model] : [])));
  if (before.size === 0 || !to.model) return "";
  return `${[...before].map(nameOf).join(", ")} → ${nameOf(to.model)}`;
}

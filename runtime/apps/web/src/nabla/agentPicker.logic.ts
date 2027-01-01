import {
  isReasoningSelect,
  selectableProviderOptionChoices,
} from "@nabla-engine/client-runtime/model-traits";
import {
  defaultInstanceIdForDriver,
  isNablaInstanceId,
  isNablaLabelText,
  findNablaAgent,
  isNablaTeam,
  isProviderDriverKind,
  NABLA_MODEL_LABEL_MAX,
  isRuntimeModeAbove,
  ProviderDriverKind,
  type ManagedPolicySummary,
  type ModelSelection,
  type NablaEngineAgent,
  type ProviderInstanceId,
  type ProviderOptionDescriptor,
  type ProviderOptionSelection,
  type RuntimeMode,
  type ServerProvider,
} from "@nabla-engine/contracts";
import {
  createModelSelection,
  isAllowedAgentModel,
  resolveSelectableModel,
} from "@nabla-engine/shared/model";
import { normalizeSearchQuery, scoreQueryMatch } from "@nabla-engine/shared/searchRanking";

import { modelPickerModelKey } from "../components/chat/modelPickerKeys";
import { getTriggerDisplayModelName, type ModelEsque } from "../components/chat/providerIconUtils";
import { isProviderInstancePickerReady, type ProviderInstanceEntry } from "../providerInstances";
import { getProviderModelCapabilities } from "../providerModels";
import { nablaTeamLead } from "./agentNames";
import { isFixedNablaAgent } from "./nablaComposer.logic";

/** A pick the composer applies through its provider and model selection. */
export interface AgentPickerSelection {
  readonly instanceId: ProviderInstanceId;
  /** Empty lets the instance's default model stand in, as Nabla's `model: null` means. */
  readonly model: string;
}

type NablaAgentsTab = "nabla:agents";
/** The model picker's Agents tab. Its ":" can never be in a provider instance id. */
export const NABLA_AGENTS_TAB: NablaAgentsTab = "nabla:agents";
export const NABLA_AGENTS_TAB_LABEL = "Agents";
/** The model picker rail's tabs that are no provider: Favorites, and the Agents tab. */
export type PickerTab = "favorites" | NablaAgentsTab;

/** Whether a rail tab is Favorites or the Agents tab rather than a provider instance. */
export function isPickerTab(tab: ProviderInstanceId | PickerTab): tab is PickerTab {
  return tab === "favorites" || tab === NABLA_AGENTS_TAB;
}

const agentLabel = (agent: NablaEngineAgent) => agent.name.trim() || agent.agentId;
const setBy = (agent: NablaEngineAgent) => `Set by ${agentLabel(agent)}`;

/** The agent a selection runs, when its instance is one of Nabla's. */
export function selectedAgent(
  agents: ReadonlyArray<NablaEngineAgent>,
  instanceId: ProviderInstanceId,
): NablaEngineAgent | null {
  if (!isNablaInstanceId(instanceId)) return null;
  return findNablaAgent(agents, "instanceId", instanceId) ?? null;
}

/** Picking an agent selects its instance and the model Nabla binds it to. */
export function agentSelection(agent: NablaEngineAgent): AgentPickerSelection {
  return { instanceId: agent.instanceId, model: agent.model ?? "" };
}

// Codex's standard service tier; the server sends it for every agent turn too.
const STANDARD_SERVICE_TIER = "default";

/** An agent runs at standard speed: a service tier's `default`, or Fast mode off. */
function agentSpeedOptions(
  descriptors: ReadonlyArray<ProviderOptionDescriptor>,
): ReadonlyArray<ProviderOptionSelection> {
  return descriptors.flatMap((descriptor): ReadonlyArray<ProviderOptionSelection> => {
    if (descriptor.id === "fastMode" && descriptor.type === "boolean") {
      return [{ id: descriptor.id, value: false }];
    }
    return descriptor.id === "serviceTier" &&
      descriptor.type === "select" &&
      descriptor.options.some((option) => option.id === STANDARD_SERVICE_TIER)
      ? [{ id: descriptor.id, value: STANDARD_SERVICE_TIER }]
      : [];
  });
}

/**
 * The options a pick of `agent` writes in place of remembered ones: its effort as the model's
 * reasoning level, and standard speed. With no effort, or one the model does not offer, the
 * model's default level applies.
 */
export function agentModelOptions(
  agent: NablaEngineAgent,
  descriptors: ReadonlyArray<ProviderOptionDescriptor>,
): ReadonlyArray<ProviderOptionSelection> {
  const reasoning = descriptors.find(isReasoningSelect);
  const effort = agent.effort;
  return [
    ...(effort !== null &&
    reasoning !== undefined &&
    selectableProviderOptionChoices(reasoning).some((choice) => choice.id === effort)
      ? [{ id: reasoning.id, value: effort }]
      : []),
    ...agentSpeedOptions(descriptors),
  ];
}

/**
 * The model of `options` a pick selects: the `bound` one, else the instance's default, as the
 * composer resolves a pick that names no model it lists.
 */
function resolveAgentModel<Option extends ModelEsque>(
  bound: string | null,
  driverKind: ProviderDriverKind,
  options: ReadonlyArray<Option>,
): Option | undefined {
  const slug = resolveSelectableModel(driverKind, bound, options);
  return (
    options.find((option) => option.slug === slug) ??
    options.find((option) => option.isDefault) ??
    options[0]
  );
}

/**
 * What a pick of `agent` selects on its instance: the model it runs among `options` (its
 * instance's), with its effort and standard speed for that model. A missing model resolves to the
 * instance's default before the options are read, so the effort still applies.
 */
export function agentPickSelection(
  agent: NablaEngineAgent,
  entry: Pick<ProviderInstanceEntry, "driverKind" | "models">,
  options: ReadonlyArray<ModelEsque>,
): { readonly model: string; readonly modelOptions: ReadonlyArray<ProviderOptionSelection> } {
  const model =
    resolveAgentModel(agent.model, entry.driverKind, options)?.slug ?? agent.model ?? "";
  return {
    model,
    modelOptions: agentModelOptions(
      agent,
      getProviderModelCapabilities(entry.models, model, entry.driverKind).optionDescriptors ?? [],
    ),
  };
}

/**
 * What a chat's stored selection runs now. An agent has one model, which Nabla can change, also to
 * another company's: a chat that still names the former one goes on as a fresh pick of the agent
 * would. Any other selection, and one whose instance the engine has not moved yet, stays the same.
 */
export function agentSelectionNow<Selection extends ModelSelection | null | undefined>(
  selection: Selection,
  agents: ReadonlyArray<NablaEngineAgent>,
  providers: ReadonlyArray<Pick<ServerProvider, "instanceId" | "driver" | "models">>,
): Selection | ModelSelection {
  if (!selection) return selection;
  const agent = selectedAgent(agents, selection.instanceId);
  const provider = providers.find((candidate) => candidate.instanceId === selection.instanceId);
  if (
    agent === null ||
    agent.model === null ||
    provider?.driver !== agent.baseDriver ||
    isAllowedAgentModel(agent.allowedModels, selection.model)
  ) {
    return selection;
  }
  const { models, driver } = provider;
  const { model, modelOptions } = agentPickSelection(agent, { driverKind: driver, models }, models);
  return createModelSelection(selection.instanceId, model, modelOptions);
}

/** `agentSelectionNow` for every pick a composer's draft holds; the same draft when none changes. */
export function agentDraftNow<
  Draft extends { readonly modelSelectionByProvider: Partial<Record<string, ModelSelection>> },
>(
  draft: Draft,
  agents: ReadonlyArray<NablaEngineAgent>,
  providers: Parameters<typeof agentSelectionNow>[2],
): Draft {
  const now = Object.entries(draft.modelSelectionByProvider).map(
    ([key, selection]) => [key, agentSelectionNow(selection, agents, providers)] as const,
  );
  return now.every(([key, selection]) => selection === draft.modelSelectionByProvider[key])
    ? draft
    : { ...draft, modelSelectionByProvider: Object.fromEntries(now) };
}

/**
 * The runtime mode a pick leaves, and the mode remembered from before the first agent. Onto an
 * agent the mode steps down to its ceiling, and a pick from a basic model remembers the mode it
 * left; back on a basic model the remembered mode returns, else the project's default.
 */
export function agentPickModes(input: {
  /** The instance the composer was on before the pick. */
  readonly from: ProviderInstanceId;
  /** The agent picked, or null for a basic model. */
  readonly to: NablaEngineAgent | null;
  readonly runtimeMode: RuntimeMode;
  readonly runtimeModes: ReadonlyArray<RuntimeMode>;
  readonly remembered: RuntimeMode | undefined;
  readonly defaultRuntimeMode: RuntimeMode | undefined;
}): { readonly runtimeMode: RuntimeMode; readonly remembered: RuntimeMode | undefined } {
  const fromAgent = isNablaInstanceId(input.from);
  if (input.to !== null) {
    return {
      runtimeMode: clampRuntimeModeToAgent(input.runtimeMode, input.to, input.runtimeModes),
      remembered: fromAgent ? input.remembered : input.runtimeMode,
    };
  }
  if (!fromAgent) return { runtimeMode: input.runtimeMode, remembered: input.remembered };
  return {
    runtimeMode: input.remembered ?? input.defaultRuntimeMode ?? input.runtimeMode,
    remembered: undefined,
  };
}

/** What the Agents tab shows of an agent besides its name and logo. */
export interface ModelPickerAgent {
  readonly leadName?: string | undefined;
  readonly agent: NablaEngineAgent;
  /**
   * The base model a pick runs: the agent row's `modelLabel` when Nabla sends one, else its short
   * name, else the raw slug when the engine lists no such model.
   */
  readonly modelLabel: string | null;
  /** Why the agent cannot be picked here; null when it can. */
  readonly unavailableReason: string | null;
  /** The short word the row ends with when it cannot be picked (D697), from the same cause. */
  readonly unavailableWord: AgentUnavailableWord | null;
  /**
   * Whether the selection runs this agent: the first listed on the selected instance, as
   * everywhere else (`selectedAgent`). By instance, not model: Nabla may have rebound it since.
   */
  readonly selected: boolean;
}

/** What an Agents tab row that cannot be picked ends with; the full reason is its tooltip. */
export type AgentUnavailableWord =
  | "Off"
  | "Not in Chat"
  | "Unavailable"
  | "Limited"
  | "Not ready"
  | "Locked";

interface AgentUnavailable {
  readonly word: AgentUnavailableWord;
  readonly reason: string;
}

/** An Agents tab row as the picker's list holds it, keyed by the agent's instance and slug. */
export interface ModelPickerAgentItem {
  /**
   * The model a pick selects. A row the engine never registers selects none, and its slug names
   * that row alone, so its key matches no model's and no other row's.
   */
  readonly slug: string;
  readonly name: string;
  readonly instanceId: ProviderInstanceId;
  /** The base model's driver, for its logo. */
  readonly driverKind: ProviderDriverKind;
  readonly instanceDisplayName: string;
  readonly nablaAgent: ModelPickerAgent;
}

const NOT_IN_CHAT = "Not available in chat yet.";
const USE_IN_CHAT_OFF = "Turn on Use in chat for this agent in Agent Hub to use it in chat.";
// An agent Nabla could not place on any driver: the logo falls back to the agent's initials.
const NO_BASE_DRIVER = ProviderDriverKind.make("unconfigured");

/**
 * The model name Nabla's agent list gives the row (interface 4.1, optional), read again with the
 * contract's own check (`isNablaLabelText`), else none, and the row names its model.
 */
function listedModelLabel(agent: { readonly modelLabel?: unknown }): string | null {
  const label = agent.modelLabel;
  return typeof label === "string" && isNablaLabelText(label, NABLA_MODEL_LABEL_MAX) ? label : null;
}

/** The engine registers only these (section 8): no other agent has an instance to pick. */
const isRegistrable = (agent: NablaEngineAgent) => agent.enabled && agent.refusal === null;

/**
 * The slug of a row the engine never registers: its place in the list and its id, which no model
 * has. Nabla refuses every agent whose instance id another agent shares (instance_conflict), so
 * those rows would otherwise get the same key, and the list would show one of them twice.
 */
const unregisteredRowSlug = (agent: NablaEngineAgent, index: number) =>
  `nabla-agent:${index}:${agent.agentId}`;

interface ProviderLock {
  readonly lockedProvider: ProviderDriverKind | null;
  readonly lockedContinuationGroupKey?: string | null | undefined;
}

const refused = (message: string): AgentUnavailable => ({
  word: "Off",
  reason: message.trim() || NOT_IN_CHAT,
});
const NOT_IN_CHAT_ROW: AgentUnavailable = { word: "Not in Chat", reason: NOT_IN_CHAT };

function agentUnavailable(
  agent: NablaEngineAgent,
  entry: ProviderInstanceEntry | undefined,
  lock: ProviderLock,
): AgentUnavailable | null {
  if (agent.refusal !== null) return refused(agent.refusal.message);
  if (!agent.enabled) return { word: "Off", reason: USE_IN_CHAT_OFF };
  return instanceUnavailable(agentLabel(agent), entry, lock);
}

/** Why a row on `entry` cannot be picked: no such instance in chat, not ready, or a locked thread. */
function instanceUnavailable(
  name: string,
  entry: ProviderInstanceEntry | undefined,
  lock: ProviderLock,
): AgentUnavailable | null {
  if (entry === undefined || !entry.enabled) return NOT_IN_CHAT_ROW;
  if (!isProviderInstancePickerReady(entry)) {
    const word =
      entry.status === "error"
        ? "Unavailable"
        : entry.status === "warning"
          ? "Limited"
          : "Not ready";
    const message = entry.snapshot.message?.trim();
    return { word, reason: message ? `${word}. ${message}` : `${word}.` };
  }
  const locked =
    lock.lockedProvider !== null &&
    (entry.driverKind !== lock.lockedProvider ||
      (Boolean(lock.lockedContinuationGroupKey) &&
        entry.continuationGroupKey !== lock.lockedContinuationGroupKey));
  return locked
    ? {
        word: "Locked",
        reason: `${name} is unavailable in this thread. Start a new thread to switch providers.`,
      }
    : null;
}

/** Del, the built-in design assistant, leads the Agents tab (D697). */
const isDel = (agent: NablaEngineAgent) => agent.builtIn && agent.agentId === "del";

type AgentRow = { readonly nablaAgent?: ModelPickerAgent | undefined };
const isTeamRow = (item: AgentRow) =>
  item.nablaAgent !== undefined && isNablaTeam(item.nablaAgent.agent);

/** The heading over the first row of the Agents tab's agents, and of its teams (D840). */
export interface AgentSectionHeading {
  readonly label: "Agents" | "Teams";
  /** How many rows the section shows. */
  readonly count: number;
  /** Whether another section stands above it. */
  readonly follows: boolean;
}

/**
 * The headings of `shown`, by the row each stands on. A tab that `listed` no team on is agents
 * only, as its rail button says, so it has none.
 */
export function agentSectionHeadings<Item extends AgentRow>(
  shown: ReadonlyArray<Item>,
  listed: ReadonlyArray<AgentRow>,
): ReadonlyMap<Item, AgentSectionHeading> {
  const headings = new Map<Item, AgentSectionHeading>();
  if (!listed.some(isTeamRow)) return headings;
  const teams = shown.filter(isTeamRow).length;
  for (const [index, item] of shown.entries()) {
    const team = isTeamRow(item);
    const previous = shown[index - 1];
    if (previous !== undefined && isTeamRow(previous) === team) continue;
    headings.set(item, {
      label: team ? "Teams" : "Agents",
      count: team ? teams : shown.length - teams,
      follows: index > 0,
    });
  }
  return headings;
}

/** How many agents a team has, when Nabla says. */
export function teamSize(agent: NablaEngineAgent): string | null {
  const count = isNablaTeam(agent) ? agent.memberCount : null;
  if (typeof count !== "number" || count <= 0) return null;
  return `${count} ${count === 1 ? "agent" : "agents"}`;
}

/** What a team's row tells on hover beside its size: who answers, and how the team works. */
export function teamHint(listed: Pick<ModelPickerAgent, "agent" | "leadName">): string | null {
  const { agent, leadName } = listed;
  if (!isNablaTeam(agent)) return null;
  const mode = agent.mode == null ? null : agent.mode === "dynamic" ? "Dynamic" : "Workflow";
  return [leadName ? `${leadName} answers` : null, mode].filter(Boolean).join(" · ") || null;
}

/**
 * The Agents tab's rows: Del first, then every other agent Nabla lists, in its order, on the model
 * a pick would select. One that cannot run is listed with why: its refusal, Use in chat off, no
 * instance in chat yet, an instance that is not ready, or a thread locked to another provider.
 */
export function modelPickerAgentItems(input: {
  readonly agents: ReadonlyArray<NablaEngineAgent> | undefined;
  /** The instance the composer's selection is on. */
  readonly activeInstanceId: ProviderInstanceId;
  readonly instanceEntries: ReadonlyArray<ProviderInstanceEntry>;
  readonly modelOptionsByInstance: ReadonlyMap<ProviderInstanceId, ReadonlyArray<ModelEsque>>;
  readonly lockedProvider: ProviderDriverKind | null;
  readonly lockedContinuationGroupKey?: string | null | undefined;
}): ReadonlyArray<ModelPickerAgentItem> {
  const agents = input.agents ?? [];
  const picked = selectedAgent(agents, input.activeInstanceId);
  const items = agents.map((agent, index) => {
    const entry = input.instanceEntries.find(
      (candidate) => candidate.instanceId === agent.instanceId,
    );
    const baseDriver = isProviderDriverKind(agent.baseDriver) ? agent.baseDriver : null;
    const driverKind = entry?.driverKind ?? baseDriver ?? NO_BASE_DRIVER;
    // Until the engine registers it, the base driver's own instance names the model.
    const optionsInstanceId =
      entry?.instanceId ?? (baseDriver === null ? null : defaultInstanceIdForDriver(baseDriver));
    const options =
      optionsInstanceId === null ? [] : (input.modelOptionsByInstance.get(optionsInstanceId) ?? []);
    const model = resolveAgentModel(agent.model, driverKind, options);
    const name = agentLabel(agent);
    const unavailable = agentUnavailable(agent, entry, input);
    return {
      slug: isRegistrable(agent)
        ? (model?.slug ?? agent.model ?? "")
        : unregisteredRowSlug(agent, index),
      name,
      instanceId: agent.instanceId,
      driverKind,
      instanceDisplayName: name,
      nablaAgent: {
        agent,
        leadName: isNablaTeam(agent) ? nablaTeamLead(agent, agents)?.name : undefined,
        modelLabel:
          listedModelLabel(agent) ??
          (model === undefined ? agent.model : getTriggerDisplayModelName(model, driverKind)),
        unavailableReason: unavailable?.reason ?? null,
        unavailableWord: unavailable?.word ?? null,
        selected: agent === picked,
      },
    };
  });
  return [
    ...items.filter((item) => isDel(item.nablaAgent.agent)),
    ...items.filter((item) => !isDel(item.nablaAgent.agent) && !isTeamRow(item)),
    ...items.filter(isTeamRow),
  ];
}

/**
 * The picker's disabled-model reason, with each Agents tab row's own reason first, looked up by
 * row: refused agents can share an instance. `items` is undefined in a picker without the tab.
 * With the tab, an agent's instance that no row shows (Nabla's list has not named it yet) offers
 * no model, since a pick would run the agent without its settings.
 */
export function withAgentDisabledReasons(
  modelDisabledReason:
    | ((instanceId: ProviderInstanceId, model: string) => string | null)
    | undefined,
  items:
    | ReadonlyArray<{
        readonly instanceId: ProviderInstanceId;
        readonly slug: string;
        readonly nablaAgent?: ModelPickerAgent | undefined;
      }>
    | undefined,
): ((instanceId: ProviderInstanceId, model: string) => string | null) | undefined {
  if (items === undefined) return modelDisabledReason;
  const reasons = new Map(
    items.map(
      (item) =>
        [
          modelPickerModelKey(item.instanceId, item.slug),
          item.nablaAgent?.unavailableReason ?? null,
        ] as const,
    ),
  );
  const listed = new Set(items.map((item) => item.instanceId));
  return (instanceId, model) =>
    reasons.get(modelPickerModelKey(instanceId, model)) ??
    (isNablaInstanceId(instanceId) && !listed.has(instanceId) ? NOT_IN_CHAT : null) ??
    modelDisabledReason?.(instanceId, model) ??
    null;
}

function scoreAgentSearchToken(field: string, token: string, base: number, fuzzy: boolean) {
  return scoreQueryMatch({
    value: field,
    query: token,
    exactBase: base,
    prefixBase: base + 2,
    boundaryBase: base + 4,
    includesBase: base + 6,
    ...(fuzzy && token.length >= 3 ? { fuzzyBase: base + 100 } : {}),
    ignorePosition: true,
  });
}

/**
 * The Agents tab's search: agents whose name or description holds every word, names first. Only
 * a name matches loosely; a description is a sentence, where loose matches find nearly anything.
 * Agents and teams stay apart, and the section with the best match leads, so Enter picks it.
 */
export function searchModelPickerAgents<
  Item extends { readonly name: string; readonly nablaAgent?: ModelPickerAgent | undefined },
>(items: ReadonlyArray<Item>, query: string): Item[] {
  const tokens = normalizeSearchQuery(query)
    .split(/\s+/u)
    .filter((token) => token.length > 0);
  if (tokens.length === 0) return [...items];
  const ranked = items.flatMap((item, order) => {
    const name = normalizeSearchQuery(item.name);
    const listed = item.nablaAgent?.agent;
    // Nabla: a team is found by its lead too.
    const description = normalizeSearchQuery(
      [listed?.description ?? "", listed?.leadName ?? ""].filter(Boolean).join(" "),
    );
    let score = 0;
    for (const token of tokens) {
      const best = Math.min(
        scoreAgentSearchToken(name, token, 0, true) ?? Number.POSITIVE_INFINITY,
        scoreAgentSearchToken(description, token, 10, false) ?? Number.POSITIVE_INFINITY,
      );
      if (best === Number.POSITIVE_INFINITY) return [];
      score += best;
    }
    return [{ item, score, order }];
  });
  const matches = ranked
    .sort((a, b) => a.score - b.score || a.order - b.order)
    .map(({ item }) => item);
  const teamsLead = matches[0] !== undefined && isTeamRow(matches[0]);
  return [
    ...matches.filter((item) => isTeamRow(item) === teamsLead),
    ...matches.filter((item) => isTeamRow(item) !== teamsLead),
  ];
}

/**
 * The options the composer shows while `agent` is picked: the stored ones at standard speed,
 * so an older pick never reads as Fast where the owner's config makes Fast the default.
 */
export function withAgentSpeed(
  options: ReadonlyArray<ProviderOptionSelection> | undefined,
  descriptors: ReadonlyArray<ProviderOptionDescriptor>,
  agent: NablaEngineAgent | null,
): ReadonlyArray<ProviderOptionSelection> | undefined {
  if (agent === null) return options;
  const speed = agentSpeedOptions(descriptors);
  const pinned = new Set(speed.map((option) => option.id));
  return [...(options ?? []).filter((option) => !pinned.has(option.id)), ...speed];
}

/** Only fixed built-in agents (such as Del) lock effort; other specialized agents allow changing it. */
export function agentEffortLock(agent: NablaEngineAgent | null): string | null {
  return agent !== null && isFixedNablaAgent(agent) ? setBy(agent) : null;
}

/** Every specialized agent runs at standard speed, so speed stays locked while one is picked. */
export function agentSpeedLock(agent: NablaEngineAgent | null): string | null {
  return agent === null ? null : setBy(agent);
}

/**
 * The administrator's ceiling joined by the picked agent's, whichever is lower. The composer then
 * disables the modes above it, flags a thread already above it and offers the way down, as it does
 * for a managed ceiling ("Code reviewer limits threads to Auto-accept edits.").
 */
export function withAgentModeCeiling(
  policy: ManagedPolicySummary | undefined,
  agent: NablaEngineAgent | null,
): ManagedPolicySummary | undefined {
  const ceiling = agent?.runtimeModeCeiling ?? null;
  if (agent === null || ceiling === null) return policy;
  const managed = policy?.limits?.maxRuntimeMode;
  if (managed !== undefined && !isRuntimeModeAbove(managed, ceiling)) return policy;
  return {
    lockedSettings: policy?.lockedSettings ?? [],
    ...(policy?.supportUrl === undefined ? {} : { supportUrl: policy.supportUrl }),
    organization: agentLabel(agent),
    limits: { ...policy?.limits, maxRuntimeMode: ceiling },
  };
}

/** The mode a pick of `agent` leaves: `mode`, or the broadest of `modes` its ceiling allows. */
export function clampRuntimeModeToAgent(
  mode: RuntimeMode,
  agent: NablaEngineAgent,
  modes: ReadonlyArray<RuntimeMode>,
): RuntimeMode {
  const ceiling = agent.runtimeModeCeiling ?? undefined;
  if (!isRuntimeModeAbove(mode, ceiling)) return mode;
  return modes.findLast((candidate) => !isRuntimeModeAbove(candidate, ceiling)) ?? mode;
}

/**
 * The model picker lists basic instances only. A picker without the Agents tab (Settings) passes
 * its selection as `activeInstanceId`, so an agent stays in view while it is the selection.
 */
export function modelPickerInstanceEntries<
  Entry extends { readonly instanceId: ProviderInstanceId },
>(
  entries: ReadonlyArray<Entry>,
  activeInstanceId: ProviderInstanceId | null,
): ReadonlyArray<Entry> {
  return entries.some(
    (entry) => isNablaInstanceId(entry.instanceId) && entry.instanceId !== activeInstanceId,
  )
    ? entries.filter(
        (entry) => !isNablaInstanceId(entry.instanceId) || entry.instanceId === activeInstanceId,
      )
    : entries;
}

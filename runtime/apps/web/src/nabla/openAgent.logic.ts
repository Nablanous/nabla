import { parseScopedProjectKey, scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import {
  canonicalTeamAgent,
  findNablaAgent,
  isNablaTeam,
  type EnvironmentId,
  type ModelSelection,
  type NablaEngineAgent,
  type ProjectId,
  RuntimeMode,
  type ScopedProjectRef,
  type ServerProvider,
  type ServerSettings,
} from "@nabla-engine/contracts";

import type { DraftId } from "../composerDraftStore";
import { getProviderModelCapabilities } from "../providerModels";
import {
  getDefaultProviderInstanceModel,
  type ProviderInstanceEntry,
  providerInstanceEntriesFor,
  resolveSelectableProviderInstanceEntry,
} from "../providerInstances";
import { agentModelOptions, agentSelection, clampRuntimeModeToAgent } from "./agentPicker.logic";
import { basicEntries } from "./engineDefaults.logic";

export const AGENT_NOT_AVAILABLE = "This agent is not available in chat.";
export const NO_PROJECT_FOR_AGENT = "Add a project to chat with this agent.";

/** What the engine has loaded that opening an agent needs. */
export interface NablaAgentOpenContext {
  readonly agents: ReadonlyArray<NablaEngineAgent>;
  readonly providers: ReadonlyArray<ServerProvider>;
  readonly settings: ServerSettings;
}

export interface NablaAgentOpenerDeps {
  /**
   * The engine's agents and providers: the first loaded context `ready` accepts, else the last
   * one loaded when the wait ran out; null when none loaded in time. `listed` says whether a
   * context lists the agent for chat, so a caller may stop waiting for one it does not.
   */
  readonly loadContext: (
    ready: (context: NablaAgentOpenContext) => boolean,
    listed: (context: NablaAgentOpenContext) => boolean,
  ) => Promise<NablaAgentOpenContext | null>;
  /** The asking chat's project, else the most recently used one, else the first in the sidebar. */
  readonly defaultProject: () => ScopedProjectRef | null;
  /** Opens a new draft in the project, as New thread does, unless `stillWanted` has turned false. */
  readonly openDraft: (
    projectRef: ScopedProjectRef,
    stillWanted: () => boolean,
  ) => Promise<{ readonly draftId: DraftId } | null>;
  /** The mode a send from the draft uses: the composer's pick, else the project's default. */
  readonly draftRuntimeMode: (draftId: DraftId) => RuntimeMode | null;
  /** Picks the agent on the draft; a runtime mode is that mode, lowered to the agent's ceiling. */
  readonly selectAgent: (
    draftId: DraftId,
    selection: ModelSelection,
    runtimeMode: RuntimeMode | null,
  ) => void;
  readonly focusComposer: () => void;
  readonly notify: (title: string) => void;
  /** Takes this request's turn in the Chat's one order (`takeChatRequest`): is it still newest? */
  readonly takeRequest: () => () => boolean;
}

/** Agent Hub names an agent by its id, and may name a team by its instance id. */
const namedAgent = (agents: ReadonlyArray<NablaEngineAgent>, ref: string) =>
  findNablaAgent(agents, "agentId", ref) ?? findNablaAgent(agents, "instanceId", ref);

/** Whether an agent's row is one for chat: on, and not refused. */
const isForChat = (agent: NablaEngineAgent) => agent.enabled && agent.refusal === null;

/** Whether the engine lists the agent for chat; its instance may still be registering. */
export function listsAgentForChat(
  agentId: string,
  context: Pick<NablaAgentOpenContext, "agents">,
): boolean {
  const agent = namedAgent(context.agents, agentId);
  return agent !== undefined && isForChat(agent);
}

/** An agent and the selection that a pick of it makes on the model picker's Agents tab. */
export interface NablaAgentDraftPick {
  readonly agent: NablaEngineAgent;
  readonly selection: ModelSelection;
}

function agentPick(
  agent: NablaEngineAgent,
  entry: ProviderInstanceEntry,
  providers: ReadonlyArray<ServerProvider>,
): NablaAgentDraftPick {
  const picked = agentSelection(agent);
  const model = picked.model || getDefaultProviderInstanceModel(providers, agent.instanceId) || "";
  const options = agentModelOptions(
    agent,
    getProviderModelCapabilities(entry.models, model, entry.driverKind).optionDescriptors ?? [],
  );
  return {
    agent,
    selection:
      options.length > 0
        ? { instanceId: agent.instanceId, model, options: [...options] }
        : { instanceId: agent.instanceId, model },
  };
}

/** Upstream's own test of an instance a new thread can start on: on, available and not failing. */
const canStart = (entry: ProviderInstanceEntry) =>
  resolveSelectableProviderInstanceEntry([entry], undefined) !== undefined;

const projectEntries = (context: NablaAgentOpenContext, projectRef: ScopedProjectRef | null) =>
  providerInstanceEntriesFor(context.providers, context.settings, projectRef?.projectId ?? null);

/**
 * The selection a pick of the agent makes on the model picker's Agents tab (interface 12), when
 * the agent is listed for chat and its instance is registered and can run in the project; else null.
 */
function agentDraftSelection(
  agentId: string,
  context: NablaAgentOpenContext,
  projectRef: ScopedProjectRef | null,
): NablaAgentDraftPick | null {
  const listed = namedAgent(context.agents, agentId);
  const agent = listed && canonicalTeamAgent(listed);
  if (agent === undefined || !isForChat(agent)) return null;
  const entry = projectEntries(context, projectRef).find(
    (candidate) => candidate.instanceId === agent.instanceId,
  );
  return entry === undefined || !canStart(entry)
    ? null
    : agentPick(agent, entry, context.providers);
}

/**
 * The agent a new draft starts on while no basic provider is turned on (interface 12): the first
 * Nabla lists that can run, else the first that chat has, whose status then says why it cannot
 * run. Never a built-in agent or a team, which a person picks for what they do. "wait" means
 * that the only listed agents are still registering; null, that there is none to start on.
 */
export function agentDraftStart(
  context: NablaAgentOpenContext,
  projectRef: ScopedProjectRef | null,
): NablaAgentDraftPick | "wait" | null {
  const entries = projectEntries(context, projectRef);
  if (basicEntries(entries).some((entry) => entry.enabled)) return null;
  const agents = context.agents.filter(
    (agent) => isForChat(agent) && !agent.builtIn && !isNablaTeam(agent),
  );
  const registered = agents.flatMap((agent) => {
    const entry = entries.find((candidate) => candidate.instanceId === agent.instanceId);
    return entry === undefined ? [] : [{ agent, entry }];
  });
  const start =
    registered.find(({ entry }) => canStart(entry)) ??
    registered.find(({ entry }) => entry.enabled && entry.isAvailable);
  if (start !== undefined) return agentPick(start.agent, start.entry, context.providers);
  return registered.length < agents.length ? "wait" : null;
}

/** The mode a pick of the agent gives a draft that would send with `mode`; null when it stays. */
export function loweredMode(mode: RuntimeMode | null, agent: NablaEngineAgent): RuntimeMode | null {
  if (mode === null) return null;
  const lowered = clampRuntimeModeToAgent(mode, agent, RuntimeMode.literals);
  return lowered === mode ? null : lowered;
}

/**
 * The projects the opener picks from: those of the environment whose agent list it checks, which is
 * the only one that has the agent, so a last project used elsewhere counts as none.
 */
export function engineProjectCandidates<Project extends { readonly environmentId: EnvironmentId }>(
  projects: ReadonlyArray<Project>,
  environmentId: EnvironmentId,
  lastUsedProjectKey: string | null,
): { readonly projects: ReadonlyArray<Project>; readonly lastUsedProjectKey: string | null } {
  return {
    projects: projects.filter((project) => project.environmentId === environmentId),
    lastUsedProjectKey:
      lastUsedProjectKey !== null &&
      parseScopedProjectKey(lastUsedProjectKey)?.environmentId === environmentId
        ? lastUsedProjectKey
        : null,
  };
}

/** The project of the chat a request comes from, when the opener can pick it; else null. */
export function chatProjectRef(
  projects: ReadonlyArray<{ readonly environmentId: EnvironmentId; readonly id: ProjectId }>,
  chat: { readonly environmentId: EnvironmentId; readonly projectId: ProjectId } | null,
): ScopedProjectRef | null {
  const project =
    chat &&
    projects.find(
      ({ environmentId, id }) => environmentId === chat.environmentId && id === chat.projectId,
    );
  return project ? scopeProjectRef(project.environmentId, project.id) : null;
}

/**
 * Waits up to `loadMs` for the engine's context to load, then up to `agentMs` more for a loaded
 * context `ready` accepts. Settles with that context, else with the last one loaded (null when
 * none loaded), and stops listening either way. A loaded context `keepWaiting` rejects settles
 * it at once: the agent will not become ready by waiting.
 */
export function waitForOpenContext(input: {
  readonly subscribe: (listener: (context: NablaAgentOpenContext | null) => void) => () => void;
  readonly ready: (context: NablaAgentOpenContext) => boolean;
  readonly keepWaiting?: (context: NablaAgentOpenContext) => boolean;
  readonly loadMs: number;
  readonly agentMs: number;
}): Promise<NablaAgentOpenContext | null> {
  return new Promise((resolve) => {
    let settled = false;
    let last: NablaAgentOpenContext | null = null;
    let unsubscribe: (() => void) | undefined;
    let timeout: ReturnType<typeof setTimeout> | undefined;
    const finish = (context: NablaAgentOpenContext | null) => {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      unsubscribe?.();
      resolve(context);
    };
    timeout = setTimeout(() => finish(last), input.loadMs);
    unsubscribe = input.subscribe((context) => {
      if (context === null || settled) return;
      if (last === null) {
        clearTimeout(timeout);
        timeout = setTimeout(() => finish(last), input.agentMs);
      }
      last = context;
      if (input.ready(context) || input.keepWaiting?.(context) === false) finish(context);
    });
    // An immediate answer settles before `subscribe` returns its disposer.
    if (settled) unsubscribe();
  });
}

/**
 * Opens a new draft on the Nabla agent Agent Hub or a chat's card names (interface 6): in the
 * `defaultProject`, on the agent's instance as the model picker's Agents tab picks it, with the
 * composer focused. When the agent cannot run here it says so and changes nothing. A newer request that
 * moves the Chat, a computer Connect opens (again) included, replaces one until its draft shows.
 */
export function makeNablaAgentOpener(deps: NablaAgentOpenerDeps) {
  return async (agentId: string): Promise<void> => {
    const current = deps.takeRequest();
    // Agent Hub offers Chat from Nabla's own state; the engine learns of an agent just created or
    // turned on at its next poll of Nabla's list, so the opener waits for this agent to run here.
    const context = await deps.loadContext(
      (candidate) => agentDraftSelection(agentId, candidate, deps.defaultProject()) !== null,
      (candidate) => listsAgentForChat(agentId, candidate),
    );
    if (!current()) return;
    const projectRef = deps.defaultProject();
    const target = context === null ? null : agentDraftSelection(agentId, context, projectRef);
    if (target === null) return deps.notify(AGENT_NOT_AVAILABLE);
    if (projectRef === null) return deps.notify(NO_PROJECT_FOR_AGENT);
    const opened = await deps.openDraft(projectRef, current);
    if (opened === null || !current()) return;
    const mode = loweredMode(deps.draftRuntimeMode(opened.draftId), target.agent);
    deps.selectAgent(opened.draftId, target.selection, mode);
    deps.focusComposer();
  };
}

import {
  defaultInstanceIdForDriver,
  findNablaAgent,
  isNablaHarness,
  isNablaHubInstanceId,
  isNablaInstanceId,
  isProviderAvailable,
  isRuntimeModeAbove,
  type ModelSelection,
  NABLA_HARNESS_DRIVER,
  type NablaEngineAgent,
  OrchestratorMcpFailure,
  type OrchestrationV2ThreadProjection,
  type OrchestrationV2ThreadShell,
  type OrchestratorMcpRuntimeMode,
  type OrchestratorMcpTarget,
  type ProviderInstanceId,
  type ProviderOptionDescriptor,
  type ProviderOptionSelection,
  type RunId,
  RuntimeMode,
  type ScheduledTask,
  type ServerProvider,
  type ThreadId,
} from "@nabla-engine/contracts";
import {
  currentModelSlug,
  getProviderOptionDescriptors,
  isAllowedAgentModel,
} from "@nabla-engine/shared/model";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";

import * as DelegatedTaskModes from "../mcp/delegatedTaskModes.ts";
import { readThread, unavailable } from "../mcp/threadAccess.ts";
import * as ThreadManagementService from "../orchestration-v2/ThreadManagementService.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import { isEffortOption, ownSelection } from "./agentSelection.ts";
import { accountNames, type Closed, type ClosedFor, NablaAccountRoom } from "./NablaAccountRoom.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import { NablaNextPlan } from "./NablaNextPlan.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";
import * as NablaThreadLaunches from "./NablaThreadLaunches.ts";

/**
 * The selection a child or launched thread inherits. A Nabla agent hands down the account it runs
 * on, never itself: agents reach an agent only by naming it (interface section 8). Where no
 * instance of the user's is on that account, its base driver's default instance takes the child.
 */
export const inheritedSelection = (
  selection: ModelSelection,
  providers: ReadonlyArray<ServerProvider>,
): ModelSelection => {
  if (!isNablaInstanceId(selection.instanceId)) return selection;
  const agent = providers.find((provider) => provider.instanceId === selection.instanceId);
  // A harness has no default instance, and nothing on it takes a child's work: its own name refuses.
  if (agent === undefined || agent.driver === NABLA_HARNESS_DRIVER) return selection;
  const usual = defaultInstanceIdForDriver(agent.driver);
  const accountOf = accountNames(providers);
  const onItsAccount = providers.filter(
    (provider) =>
      provider.enabled &&
      !isNablaInstanceId(provider.instanceId) &&
      accountOf(provider) === accountOf(agent),
  );
  const instance =
    onItsAccount.find((provider) => provider.instanceId === usual) ?? onItsAccount[0];
  return { ...selection, instanceId: instance?.instanceId ?? usual };
};

/** The agents that speak ACP have options of their own, and one may end their questions (`yolo`). */
const hasOwnOptions = ({ driver }: Pick<ServerProvider, "driver">) =>
  driver === "acpRegistry" || driver === "antigravity";

const agentDefaults = (agent: NablaEngineAgent, provider: ServerProvider) => {
  const own = ownSelection(agent, provider.instanceId, provider.models);
  return own && { ...own, model: currentModelSlug(provider.models, own.model) };
};

const allowedAgentModels = (
  agent: Pick<NablaEngineAgent, "allowedModels">,
  models: ServerProvider["models"],
): ReadonlyArray<string> => [
  ...new Set(agent.allowedModels.map((entry) => currentModelSlug(models, entry))),
];

/** The options of `model` that an agent caller may choose: of an ACP agent only the effort. */
export const optionsForAgents = (
  provider: ServerProvider,
  model: ServerProvider["models"][number],
  own?: ModelSelection,
): ReadonlyArray<ProviderOptionDescriptor> => {
  const descriptors =
    own?.model === model.slug && own.options && model.capabilities
      ? getProviderOptionDescriptors({ caps: model.capabilities, selections: own.options })
      : (model.capabilities?.optionDescriptors ?? []);
  return descriptors.filter(
    ({ id }) => !hasOwnOptions(provider) || isEffortOption(provider.models, model.slug, id),
  );
};

/**
 * What an agent caller's selection becomes. A registered agent runs only on its allowed models,
 * and an ACP agent's own options are the user's to choose: what `current` holds for the same
 * agent stays, and any other value is refused.
 */
export const selectionForAgents = Effect.fn("NablaDelegation.selectionForAgents")(function* (
  requested: ModelSelection,
  current: ModelSelection | undefined,
  providers?: ReadonlyArray<ServerProvider>,
  optionsOmitted = requested.options === undefined,
): Effect.fn.Return<ModelSelection, OrchestratorMcpFailure> {
  const registry = yield* Effect.serviceOption(ProviderRegistry.ProviderRegistry);
  const known =
    providers ?? (Option.isNone(registry) ? undefined : yield* registry.value.getProviders);
  const { instanceId, model } = requested;
  const provider = known?.find((candidate) => candidate.instanceId === instanceId);
  const models = provider?.models ?? [];
  const agent = Option.getOrUndefined(yield* listedAgent(instanceId));
  if (agent !== undefined && agent.allowedModels.length > 0) {
    const allowed = allowedAgentModels(agent, models);
    if (!isAllowedAgentModel(allowed, currentModelSlug(models, model))) {
      const choice = allowed.length === 1 ? "that model" : "one of those models";
      return yield* new OrchestratorMcpFailure({
        code: "invalid_request",
        message: `Agent "${agent.name}" (${instanceId}) runs only on ${allowed.join(", ")}, not ${model}. Name ${choice}, or give the work to another target.`,
      });
    }
  }
  if (provider === undefined) return requested;
  const isEffort = ({ id }: ProviderOptionSelection) => isEffortOption(models, model, id);
  // A delegation may already carry inherited options even when the caller supplied none.
  const own = optionsOmitted && agent !== undefined ? agentDefaults(agent, provider) : undefined;
  const selection =
    own?.options && own.model === currentModelSlug(models, model)
      ? {
          instanceId,
          model,
          options: [
            ...(requested.options ?? []).filter((option) => !isEffort(option)),
            ...own.options,
          ],
        }
      : requested;
  if (!hasOwnOptions(provider)) return selection;
  const chosen =
    current?.instanceId === requested.instanceId
      ? (current.options ?? []).filter((option) => !isEffort(option))
      : [];
  const other = (selection.options ?? []).find(
    (option) =>
      !isEffort(option) &&
      !chosen.some(({ id, value }) => id === option.id && value === option.value),
  );
  if (other !== undefined) {
    return yield* new OrchestratorMcpFailure({
      code: "invalid_request",
      message: `Only the user can choose ${other.id} for ${provider.displayName ?? provider.instanceId}. Pass the model and its effort alone.`,
    });
  }
  const options = [...chosen, ...(selection.options ?? []).filter(isEffort)];
  return { instanceId, model, ...(options.length === 0 ? {} : { options }) };
});

const isNablaListed = (instanceId: ProviderInstanceId) =>
  isNablaHubInstanceId(instanceId) || isNablaInstanceId(instanceId);

const refuseHarness = Effect.fn("NablaDelegation.refuseHarness")(function* (
  instanceId: ProviderInstanceId,
  userOnly: string,
  next = "",
) {
  if (!isNablaListed(instanceId)) return;
  const registry = yield* Effect.serviceOption(ProviderRegistry.ProviderRegistry);
  if (Option.isNone(registry)) return;
  const harness = (yield* registry.value.getProviders).find(
    (provider) => provider.instanceId === instanceId && isNablaHarness(provider),
  );
  if (harness === undefined) return;
  return yield* new OrchestratorMcpFailure({
    code: "invalid_request",
    message: `${harness.displayName ?? "This agent"} (${instanceId}) does not take delegated work because it bills the user’s API key. Only the user can ${userOnly}.${next}`,
  });
});

/**
 * The agent an agent caller names as a target, when it is a Nabla agent that takes delegated
 * work; invalid_request when it does not, naming what only the user can do with it.
 */
export const delegationTargetAgent = Effect.fn("NablaDelegation.delegationTargetAgent")(function* (
  instanceId: ProviderInstanceId,
  userOnly = "start it",
  notDelegatableMessage?: (name: string) => string,
): Effect.fn.Return<Option.Option<NablaEngineAgent>, OrchestratorMcpFailure> {
  yield* refuseHarness(instanceId, userOnly);
  if (!isNablaInstanceId(instanceId)) return Option.none();
  // Only Nabla's composition provides the directory; others never hold nabla-* instances.
  const directory = yield* Effect.serviceOption(NablaAgentDirectory.NablaAgentDirectory);
  if (Option.isNone(directory)) return Option.none();
  const agent = yield* directory.value.lookup(instanceId);
  if (Option.isNone(agent)) {
    return yield* new OrchestratorMcpFailure({
      code: "invalid_request",
      message: `${instanceId} is not a Nabla agent this engine knows, so it cannot take delegated work.`,
    });
  }
  const { name, enabled, refusal, delegatable } = agent.value;
  if (!enabled || refusal !== null) {
    return yield* new OrchestratorMcpFailure({
      code: "invalid_request",
      message: `Agent "${name}" (${instanceId}) cannot run here: ${refusal?.message ?? "it is turned off in Nabla."}`,
    });
  }
  if (!delegatable) {
    return yield* new OrchestratorMcpFailure({
      code: "invalid_request",
      message:
        notDelegatableMessage?.(name) ??
        `Agent "${name}" (${instanceId}) does not take delegated work. Only the user can ${userOnly}.`,
    });
  }
  return agent;
});

/**
 * The instances to offer a lead: without the teams and agents that `delegationTargetAgent` refuses,
 * and with the one model each of Nabla's agents runs on.
 */
export const delegationTargets = Effect.fn("NablaDelegation.delegationTargets")(function* (
  providers: ReadonlyArray<ServerProvider>,
): Effect.fn.Return<
  ReadonlyArray<{
    readonly provider: ServerProvider;
    readonly own?: ModelSelection;
    readonly description?: string;
  }>
> {
  const directory = yield* Effect.serviceOption(NablaAgentDirectory.NablaAgentDirectory);
  if (Option.isNone(directory)) return providers.map((provider) => ({ provider }));
  const { agents } = yield* directory.value.snapshot;
  return providers.flatMap((provider) => {
    if (isNablaHarness(provider)) return [];
    if (!isNablaInstanceId(provider.instanceId)) return [{ provider }];
    const agent = findNablaAgent(agents, "instanceId", provider.instanceId);
    if (!agent?.enabled || agent.refusal !== null || !agent.delegatable) return [];
    const allowed = allowedAgentModels(agent, provider.models);
    const scoped =
      allowed.length === 0
        ? provider
        : {
            ...provider,
            models: provider.models.filter((model) => isAllowedAgentModel(allowed, model.slug)),
          };
    const own = agentDefaults(agent, scoped);
    return [{ provider: scoped, description: agent.description, ...(own === null ? {} : { own }) }];
  });
});

/** An instance of the user's that can run and has room for some model. */
const hasRoom = (provider: ServerProvider, closedFor: ClosedFor) =>
  !isNablaInstanceId(provider.instanceId) &&
  !isNablaHarness(provider) &&
  provider.enabled &&
  provider.installed &&
  isProviderAvailable(provider) &&
  provider.status !== "error" &&
  provider.status !== "disabled" &&
  provider.auth.status !== "unauthenticated" &&
  provider.models.some(({ slug }) => closedFor(provider, slug) === undefined);

const closedReason = ({ why, until }: Closed) => {
  const time = until === null ? null : DateTime.formatIso(DateTime.makeUnsafe(until));
  if (why === "limit") {
    return `Its account has used up its plan${time === null ? "" : ` until ${time}`}.`;
  }
  return `Its provider turned this account away at its last run. ${
    time === null
      ? "It opens again once a run on it completes or its usage can be read."
      : `It can be tried again at ${time}.`
  }`;
};

/**
 * Refuses a child for an account that is closed (D906), and names the accounts that have room.
 * Nothing moves by itself: which account pays for the work is for the caller to say.
 */
export const refuseClosed = Effect.fn("NablaDelegation.refuseClosed")(function* (
  { instanceId, model }: Pick<ModelSelection, "instanceId" | "model">,
  providers: ReadonlyArray<ServerProvider>,
): Effect.fn.Return<void, OrchestratorMcpFailure> {
  const closedFor = yield* (yield* NablaAccountRoom).closedFor;
  const provider = providers.find((candidate) => candidate.instanceId === instanceId);
  const closed = provider && closedFor(provider, model);
  if (provider === undefined || closed === undefined) return;
  const open = providers
    .filter((candidate) => hasRoom(candidate, closedFor))
    .map((candidate) =>
      candidate === provider
        ? `${instanceId} with another model`
        : `${candidate.instanceId} (${candidate.displayName ?? candidate.driver})`,
    );
  const elsewhere = isNablaInstanceId(instanceId)
    ? "Only the user can give this agent another account, in Agent Hub."
    : open.length === 0
      ? "No other account has room now."
      : `With room now: ${open.join(", ")}.`;
  return yield* new OrchestratorMcpFailure({
    code: "provider_unavailable",
    message: `${provider.displayName ?? provider.driver} (${instanceId}) cannot take work on ${model} now. ${closedReason(closed)} ${elsewhere}`,
  });
});

/**
 * The same for the tools that take a selection as it is. It looks at the account again before it
 * refuses, and leaves a thread alone that is there already.
 */
export const requireRoom = Effect.fn("NablaDelegation.requireRoom")(function* (
  selection: ModelSelection,
  current?: ModelSelection,
): Effect.fn.Return<void, OrchestratorMcpFailure> {
  const { instanceId, model } = selection;
  if (current?.instanceId === instanceId && current.model === model) return;
  const registry = yield* Effect.serviceOption(ProviderRegistry.ProviderRegistry);
  if (Option.isNone(registry)) return;
  yield* refuseClosed(selection, yield* registry.value.getProviders).pipe(
    Effect.catch(() =>
      Effect.flatMap(registry.value.refreshInstance(instanceId), (providers) =>
        refuseClosed(selection, providers),
      ),
    ),
  );
});

/** A driver alone goes to an account with room, as long as there is one. */
export const withRoom = Effect.fn("NablaDelegation.withRoom")(function* (
  candidates: ReadonlyArray<ServerProvider>,
  modelOn: (candidate: ServerProvider) => string | undefined,
) {
  const closedFor = yield* (yield* NablaAccountRoom).closedFor;
  const open = candidates.filter(
    (candidate) => closedFor(candidate, modelOn(candidate) ?? "") === undefined,
  );
  return open.length === 0 ? candidates : open;
});

/** What a lead reads of a closed account: that it takes no work, or which models it has room for. */
export const closedConstraints = Effect.fn("NablaDelegation.closedConstraints")(function* (
  providers: ReadonlyArray<ServerProvider>,
) {
  const closedFor = yield* (yield* NablaAccountRoom).closedFor;
  const roomElsewhere = providers.some((provider) => hasRoom(provider, closedFor));
  return (provider: ServerProvider, own?: ModelSelection) => {
    const listed = own === undefined ? provider.models.map(({ slug }) => slug) : [own.model];
    const models = listed.length === 0 ? [""] : listed;
    const closed = models.flatMap((model) => {
      const stop = closedFor(provider, model);
      return stop === undefined ? [] : [{ model, reason: closedReason(stop) }];
    });
    const byReason = [...Map.groupBy(closed, ({ reason }) => reason)];
    const constraints = byReason.map(([reason, rows]) =>
      rows.length === models.length
        ? reason
        : `Not on ${rows.map(({ model }) => model).join(", ")}: ${reason}`,
    );
    if (closed.length < models.length) return { closed: false, constraints };
    // `moveToRoom` asks Nabla first, so an agent is out of reach only when no account has room.
    return isNablaInstanceId(provider.instanceId) && roomElsewhere
      ? {
          closed: false,
          constraints: [...constraints, "Delegating to it asks Nabla to move it to one with room."],
        }
      : { closed: true, constraints };
  };
});

/** The broadest mode Nabla lets an agent's turns run at (interface 4.3), when it sets one. */
const modeCeiling = (instanceId: ProviderInstanceId, agent: Option.Option<NablaEngineAgent>) => {
  if (Option.isNone(agent)) return undefined;
  const { name, runtimeModeCeiling: mode } = agent.value;
  return mode === null
    ? undefined
    : { mode, statement: `Agent "${name}" (${instanceId}) runs with at most ${mode} access` };
};

const listedAgent = Effect.fn("NablaDelegation.listedAgent")(function* (
  instanceId: ProviderInstanceId,
) {
  if (!isNablaInstanceId(instanceId)) return Option.none<NablaEngineAgent>();
  const directory = yield* Effect.serviceOption(NablaAgentDirectory.NablaAgentDirectory);
  return Option.isNone(directory) ? Option.none() : yield* directory.value.lookup(instanceId);
});

/**
 * The mode a delegated, created or launched thread runs at (`delegatedTaskModes`). On a Nabla
 * agent it stays within the agent's ceiling, since Nabla refuses every turn above it: an inherited
 * mode steps down to the ceiling, and a broader requested one is refused.
 */
export const resolveRuntimeMode = Effect.fn("NablaDelegation.resolveRuntimeMode")(function* (
  parentMode: RuntimeMode,
  requested: OrchestratorMcpRuntimeMode | undefined,
  target: {
    readonly modelSelection: ModelSelection;
    readonly supportedRuntimeModes: ReadonlyArray<RuntimeMode> | undefined;
  },
) {
  const instanceId = target.modelSelection.instanceId;
  const ceiling = modeCeiling(instanceId, yield* listedAgent(instanceId));
  if (ceiling === undefined) {
    return yield* DelegatedTaskModes.resolveRuntimeMode(parentMode, requested, target);
  }
  if (
    requested !== undefined &&
    requested !== "inherit" &&
    isRuntimeModeAbove(requested, ceiling.mode)
  ) {
    return yield* new OrchestratorMcpFailure({
      code: "invalid_request",
      message: `${ceiling.statement}, not ${requested}. Omit runtimeMode, or pass ${ceiling.mode} or a narrower mode.`,
    });
  }
  const offered =
    target.supportedRuntimeModes === undefined || target.supportedRuntimeModes.length === 0
      ? RuntimeMode.literals
      : target.supportedRuntimeModes;
  return yield* DelegatedTaskModes.resolveRuntimeMode(parentMode, requested, {
    ...target,
    supportedRuntimeModes: offered.filter((mode) => !isRuntimeModeAbove(mode, ceiling.mode)),
  });
});

// Without Nabla's composition no instance is a Nabla agent, so these checks read nothing.
const nablaComposition = Effect.serviceOption(NablaAgentDirectory.NablaAgentDirectory).pipe(
  Effect.map(Option.isSome),
);

/**
 * A thread Nabla's thread API made for a delegated task runs work a person approved for one
 * connection (interface 4.3), so MCP callers may not put words into it or change who runs it:
 * only the user can, in the Chat tab. Without the task thread marks no thread is a task's.
 */
const refuseTaskThread = Effect.fn("NablaDelegation.refuseTaskThread")(function* (
  threadId: ThreadId,
  userOnly: string,
) {
  const taskThreads = yield* Effect.serviceOption(NablaTaskThreads.NablaTaskThreads);
  if (Option.isNone(taskThreads) || !(yield* taskThreads.value.isTaskThread(threadId))) return;
  return yield* new OrchestratorMcpFailure({
    code: "invalid_request",
    message: `Thread ${threadId} runs a task Nabla delegated. Only the user can ${userOnly}.`,
  });
});

/**
 * engine_thread_configure: an agent moves a thread onto a Nabla agent only when that one takes
 * delegated work and allows the thread's mode. The thread may be a person's, so its mode stays.
 * A delegated task's thread keeps the agent and account a person approved.
 */
export const threadMoveTarget = Effect.fn("NablaDelegation.threadMoveTarget")(function* (
  instanceId: ProviderInstanceId,
  threadId: ThreadId | undefined,
) {
  if (!(yield* nablaComposition)) return;
  const { projection } = yield* readThread(threadId);
  yield* refuseTaskThread(projection.thread.id, "change its model");
  const ceiling = modeCeiling(instanceId, yield* delegationTargetAgent(instanceId));
  if (ceiling === undefined) return;
  const mode = projection.thread.runtimeMode;
  if (isRuntimeModeAbove(mode, ceiling.mode)) {
    return yield* new OrchestratorMcpFailure({
      code: "invalid_request",
      message: `${ceiling.statement}, and this thread runs with ${mode}. Only the user can lower a thread's mode.`,
    });
  }
});

const instancesOf = (
  records: ReadonlyArray<Pick<OrchestrationV2ThreadShell, "providerInstanceId" | "modelSelection">>,
) => records.flatMap((record) => [record.providerInstanceId, record.modelSelection.instanceId]);

const refuseUserOnlyAgents = (
  instanceIds: ReadonlyArray<ProviderInstanceId>,
  userOnly: string,
  notDelegatableMessage?: (name: string) => string,
) =>
  Effect.forEach(
    new Set(instanceIds),
    (instanceId) => delegationTargetAgent(instanceId, userOnly, notDelegatableMessage),
    {
      discard: true,
    },
  );

/**
 * An edited or promoted queued message keeps its id and attribution, which admission allows, so
 * MCP callers may not touch one in a delegated task's thread, one stamped `(system, server)` (only
 * Nabla's and the engine's notices are), or one reaching an agent that takes no delegated work
 * (interface section 8). Cancel and reorder stay open.
 */
export const queuedMessageTarget = Effect.fn("NablaDelegation.queuedMessageTarget")(function* (
  threadId: ThreadId | undefined,
  runIds: ReadonlyArray<RunId>,
) {
  if (!(yield* nablaComposition)) return;
  const { threads, projection } = yield* readThread(threadId, ["runs"], { runIds });
  yield* refuseTaskThread(projection.thread.id, "edit or promote its queued messages");
  // The words that move are the queued run's; a promotion's target run keeps its own.
  const queued = projection.runs.filter((run) => run.status === "queued");
  const messages =
    queued.length === 0
      ? new Map()
      : yield* threads
          .getMessagesById(
            projection.thread.id,
            queued.map((run) => run.userMessageId),
          )
          .pipe(Effect.mapError(unavailable));
  const engineOwn = queued.find((run) => {
    const message = messages.get(run.userMessageId);
    return message?.createdBy === "system" && message.creationSource === "server";
  });
  if (engineOwn !== undefined) {
    return yield* new OrchestratorMcpFailure({
      code: "invalid_request",
      message: `Queued run ${engineOwn.id} holds a message Nabla or the engine sent. Agents cannot edit or promote it.`,
    });
  }
  yield* refuseUserOnlyAgents(
    instancesOf([projection.thread, ...projection.runs]),
    "edit or promote its queued messages",
  );
});

/**
 * An MCP answer feeds the waiting turn unadmitted, or arrives as the person's own message, so it
 * is refused in a delegated task's thread, and where the thread or a live run is on an agent that
 * does not take delegated work.
 */
export const pendingRequestTarget = Effect.fn("NablaDelegation.pendingRequestTarget")(function* (
  threadId: ThreadId | undefined,
) {
  if (!(yield* nablaComposition)) return;
  const { projection } = yield* readThread(threadId, ["runs"], {
    runStatuses: ThreadManagementService.ACTIVE_RUN_STATUSES,
  });
  yield* refuseTaskThread(projection.thread.id, "answer its questions");
  yield* refuseUserOnlyAgents(
    instancesOf([projection.thread, ...projection.runs]),
    "answer its questions",
  );
});

/**
 * Merged-back context reaches the target thread's agent with the next message, so MCP callers may
 * not merge into a delegated task's thread, or a thread on an agent that does not take delegated
 * work.
 */
export const mergeBackTarget = Effect.fn("NablaDelegation.mergeBackTarget")(function* (
  threadId: ThreadId,
) {
  if (!(yield* nablaComposition)) return;
  const { projection } = yield* readThread(threadId);
  yield* refuseTaskThread(projection.thread.id, "merge context into it");
  yield* refuseUserOnlyAgents(instancesOf([projection.thread]), "merge context into its threads");
});

/**
 * A scheduled task delivers as whoever made it, so agents may not create, change or run one that
 * reaches an agent that does not take delegated work: by its stored selection, which seeds the
 * threads it launches, by its bound thread, or by `rebound`, the thread an update would bind.
 * Nor one bound, or to be bound, to a delegated task's thread, whatever agent that thread runs.
 */
export const scheduledTaskTarget = Effect.fn("NablaDelegation.scheduledTaskTarget")(function* (
  task: Pick<ScheduledTask, "modelSelection" | "threadId">,
  rebound: ThreadId | null = task.threadId,
  operation: "create" | "changeOrRun" = "changeOrRun",
) {
  if (!(yield* nablaComposition)) return;
  const threads = yield* ThreadManagementService.ThreadManagementService;
  const bound = new Set([task.threadId, rebound].filter((threadId) => threadId !== null));
  yield* Effect.forEach(
    bound,
    (threadId) => refuseTaskThread(threadId, "change or run a scheduled task bound to it"),
    { discard: true },
  );
  const shells = yield* Effect.forEach(bound, (threadId) =>
    threads.getThreadShell(threadId).pipe(Effect.mapError(unavailable)),
  );
  yield* refuseUserOnlyAgents(
    [task.modelSelection.instanceId, ...instancesOf(shells.filter((shell) => shell !== null))],
    operation === "create"
      ? "schedule work for it"
      : "change or run a scheduled task that reaches it",
    operation === "create"
      ? (name) =>
          `Nothing was scheduled. "${name}" requires a person to start it. Choose another agent.`
      : undefined,
  );
});

/**
 * Only an in-thread caller schedules the parent agent. External clients use the project default.
 */
export const scheduledTaskCreation = Effect.fn("NablaDelegation.scheduledTaskCreation")(function* (
  parent: Pick<OrchestrationV2ThreadProjection, "thread"> | undefined,
  bindToCurrentThread: boolean,
) {
  if (parent === undefined) return null;
  const threadId = bindToCurrentThread ? parent.thread.id : null;
  yield* scheduledTaskTarget(
    { modelSelection: parent.thread.modelSelection, threadId },
    threadId,
    "create",
  );
  return threadId;
});

/**
 * An agent whose account is closed moves before its work starts, where Nabla would move it once its
 * turn had ended at the limit (interface 4.14). Returns the instances as they are after the move.
 */
const moveToRoom = Effect.fn("NablaDelegation.moveToRoom")(function* (
  agent: NablaEngineAgent,
  requestedModel: string | undefined,
  { parent, providers }: DelegationTargetInput,
) {
  const provider = providers.find(({ instanceId }) => instanceId === agent.instanceId);
  const registry = yield* Effect.serviceOption(ProviderRegistry.ProviderRegistry);
  if (provider === undefined || Option.isNone(registry)) return undefined;
  const closedFor = yield* (yield* NablaAccountRoom).closedFor;
  const model = requestedModel ?? agent.model ?? provider.models[0]?.slug ?? "";
  const closed = closedFor(provider, model);
  if (closed === undefined) return undefined;
  const moved = yield* (yield* NablaNextPlan).moveAgent({ agent, closed, thread: parent.thread });
  return moved ? yield* registry.value.refreshInstance(agent.instanceId) : undefined;
});

interface DelegationTargetInput {
  readonly parent: Pick<OrchestrationV2ThreadProjection, "thread">;
  readonly target: OrchestratorMcpTarget | undefined;
  readonly providers: ReadonlyArray<ServerProvider>;
  readonly skipProjectEnablementFilter?: boolean;
}

/**
 * OrchestratorMcpService's target request under interface section 8: a child of an agent
 * inherits its base instance, a driver alone never resolves to an agent, and a named agent must
 * take delegated work, on its bound model unless the request names an allowed one.
 */
export const delegationTarget = Effect.fn("NablaDelegation.delegationTarget")(function* (
  input: DelegationTargetInput,
): Effect.fn.Return<DelegationTargetInput, OrchestratorMcpFailure> {
  const target = input.target;
  if (target?.providerInstanceId !== undefined) {
    let agent = yield* delegationTargetAgent(target.providerInstanceId);
    let providers = input.providers;
    if (Option.isSome(agent) && target.model !== undefined) {
      yield* selectionForAgents(
        { instanceId: target.providerInstanceId, model: target.model },
        undefined,
        providers,
        false,
      );
    }
    if (Option.isSome(agent) && input.skipProjectEnablementFilter !== true) {
      const moved = yield* moveToRoom(agent.value, target.model, input);
      if (moved !== undefined) {
        providers = moved;
        // Another account may bring another model.
        agent = yield* delegationTargetAgent(target.providerInstanceId);
      }
    }
    const model = Option.isSome(agent) ? agent.value.model : null;
    return model === null || target.model !== undefined
      ? { ...input, providers }
      : { ...input, providers, target: { ...target, model } };
  }
  const thread = input.parent.thread;
  // A child inherits its parent's instance, and a harness does not take that work either.
  if (target?.driverKind === undefined) {
    yield* refuseHarness(
      thread.modelSelection.instanceId,
      "start it",
      " Name another agent as the target.",
    );
  }
  return {
    ...input,
    parent: {
      ...input.parent,
      thread: {
        ...thread,
        modelSelection: inheritedSelection(thread.modelSelection, input.providers),
      },
    },
    providers: input.providers.filter(
      (provider) => !isNablaInstanceId(provider.instanceId) && !isNablaHarness(provider),
    ),
  };
});

/**
 * engine_thread_launch and create_threads: the orchestrator makes the new thread a root of its own, so
 * the launching thread is recorded first, for the cost door's lineage (interface 4.3). A launch
 * whose record cannot be written does not happen. Without the records nothing is recorded.
 */
export const recordLaunch = Effect.fn("NablaDelegation.recordLaunch")(function* (
  threadId: ThreadId,
  launchedByThreadId: ThreadId | undefined,
) {
  if (launchedByThreadId === undefined) return;
  const launches = yield* Effect.serviceOption(NablaThreadLaunches.NablaThreadLaunches);
  if (Option.isNone(launches)) return;
  yield* launches.value.record(threadId, launchedByThreadId).pipe(
    Effect.mapError(
      (error) =>
        new OrchestratorMcpFailure({
          code: "orchestration_error",
          message: `${error.message} No thread was created.`,
        }),
    ),
  );
});

/** engine_thread_launch: a thread an agent launches without a model runs on its base instance. */
export const inheritedLaunchSelection = Effect.fn("NablaDelegation.inheritedLaunchSelection")(
  function* (selection: ModelSelection | undefined) {
    if (selection === undefined || !isNablaInstanceId(selection.instanceId)) return selection;
    const providers = yield* (yield* ProviderRegistry.ProviderRegistry).getProviders;
    return inheritedSelection(selection, providers);
  },
);

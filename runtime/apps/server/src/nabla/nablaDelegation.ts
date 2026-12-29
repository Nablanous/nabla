import {
  defaultInstanceIdForDriver,
  findNablaAgent,
  isNablaHarness,
  isNablaHubInstanceId,
  isNablaInstanceId,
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
import { currentModelSlug, getProviderOptionDescriptors } from "@nabla-engine/shared/model";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";

import * as DelegatedTaskModes from "../mcp/delegatedTaskModes.ts";
import { readThread, unavailable } from "../mcp/threadAccess.ts";
import * as ThreadManagementService from "../orchestration-v2/ThreadManagementService.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import { isEffortOption, ownSelection } from "./agentSelection.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";
import * as NablaThreadLaunches from "./NablaThreadLaunches.ts";

/**
 * The selection a child or launched thread inherits. A Nabla agent hands down its base driver's
 * default instance, never itself: agents reach an agent only by naming it (interface section 8).
 */
export const inheritedSelection = (
  selection: ModelSelection,
  providers: ReadonlyArray<Pick<ServerProvider, "instanceId" | "driver">>,
): ModelSelection => {
  if (!isNablaInstanceId(selection.instanceId)) return selection;
  const driver = providers.find((provider) => provider.instanceId === selection.instanceId)?.driver;
  // A harness has no default instance, and nothing on it takes a child's work: its own name refuses.
  return driver === undefined || driver === NABLA_HARNESS_DRIVER
    ? selection
    : { ...selection, instanceId: defaultInstanceIdForDriver(driver) };
};

/** The agents that speak ACP have options of their own, and one may end their questions (`yolo`). */
const hasOwnOptions = ({ driver }: Pick<ServerProvider, "driver">) =>
  driver === "acpRegistry" || driver === "antigravity";

const agentDefaults = (agent: NablaEngineAgent, provider: ServerProvider) => {
  const own = ownSelection(agent, provider.instanceId, provider.models);
  return own && { ...own, model: currentModelSlug(provider.models, own.model) };
};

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
 * What an agent caller's selection becomes. An ACP agent's own options are the user's to choose:
 * what `current` holds for the same agent stays, and any other value is refused.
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
  const provider = known?.find(({ instanceId }) => instanceId === requested.instanceId);
  if (provider === undefined) return requested;
  const { instanceId, model } = requested;
  const isEffort = ({ id }: ProviderOptionSelection) => isEffortOption(provider.models, model, id);
  // A delegation may already carry inherited options even when the caller supplied none.
  const agent = optionsOmitted ? Option.getOrUndefined(yield* listedAgent(instanceId)) : undefined;
  const own = agent && agentDefaults(agent, provider);
  const selection =
    own?.options && own.model === currentModelSlug(provider.models, model)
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
    message: `${harness.displayName ?? "This agent"} (${instanceId}) does not take delegated work yet. Only the user can ${userOnly}.${next}`,
  });
});

/**
 * The agent an agent caller names as a target, when it is a Nabla agent that takes delegated
 * work; invalid_request when it does not, naming what only the user can do with it.
 */
export const delegationTargetAgent = Effect.fn("NablaDelegation.delegationTargetAgent")(function* (
  instanceId: ProviderInstanceId,
  userOnly = "start it",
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
      message: `Agent "${name}" (${instanceId}) does not take delegated work. Only the user can ${userOnly}.`,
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
  ReadonlyArray<{ readonly provider: ServerProvider; readonly own?: ModelSelection }>
> {
  const directory = yield* Effect.serviceOption(NablaAgentDirectory.NablaAgentDirectory);
  if (Option.isNone(directory)) return providers.map((provider) => ({ provider }));
  const { agents } = yield* directory.value.snapshot;
  return providers.flatMap((provider) => {
    if (isNablaHarness(provider)) return [];
    if (!isNablaInstanceId(provider.instanceId)) return [{ provider }];
    const agent = findNablaAgent(agents, "instanceId", provider.instanceId);
    if (agent?.delegatable !== true) return [];
    const own = agentDefaults(agent, provider);
    return [own === null ? { provider } : { provider, own }];
  });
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

const refuseUserOnlyAgents = (instanceIds: ReadonlyArray<ProviderInstanceId>, userOnly: string) =>
  Effect.forEach(
    new Set(instanceIds),
    (instanceId) => delegationTargetAgent(instanceId, userOnly),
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
 * A scheduled task delivers as whoever made it, so MCP callers may not change or run one that
 * reaches an agent that does not take delegated work: by its stored selection, which seeds the
 * threads it launches, by its bound thread, or by `rebound`, the thread an update would bind.
 * Nor one bound, or to be bound, to a delegated task's thread, whatever agent that thread runs.
 */
export const scheduledTaskTarget = Effect.fn("NablaDelegation.scheduledTaskTarget")(function* (
  task: Pick<ScheduledTask, "modelSelection" | "threadId">,
  rebound: ThreadId | null = task.threadId,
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
    "change or run a scheduled task that reaches it",
  );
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
 * take delegated work, on its bound model unless the request names one.
 */
export const delegationTarget = Effect.fn("NablaDelegation.delegationTarget")(function* (
  input: DelegationTargetInput,
): Effect.fn.Return<DelegationTargetInput, OrchestratorMcpFailure> {
  const target = input.target;
  if (target?.providerInstanceId !== undefined) {
    const agent = yield* delegationTargetAgent(target.providerInstanceId);
    const model = Option.isSome(agent) ? agent.value.model : null;
    return model === null || target.model !== undefined
      ? input
      : { ...input, target: { ...target, model } };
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

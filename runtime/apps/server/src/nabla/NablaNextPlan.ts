/**
 * A turn that ends at its plan's limit or an account refusal goes on with the next plan
 * (interface 4.14). Nabla names the place. This brings an agent's instance there and writes the
 * one message that continues the chat.
 */
import {
  CommandId,
  isNablaInstanceId,
  MessageId,
  type ModelSelection,
  type NablaEngineAgent,
  type OrchestrationV2AppThread,
  type OrchestrationV2Command,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2ProviderFailure,
  type OrchestrationV2Run,
  type ProviderInstanceConfigMap,
  resolveProjectProviderInstanceEnabled,
  type RunId,
  type ServerProvider,
  type ServerSettings,
  type ServerSettingsError,
  type ThreadId,
} from "@nabla-engine/contracts";
import type { ProviderInstance } from "@nabla-engine/provider-core/server/driver";
import { resolveEngineMcpToolId } from "@nabla-engine/shared/engineMcpToolPresentation";
import {
  latestExecutedRun,
  latestRootProviderFailure,
} from "@nabla-engine/shared/orchestrationV2ThreadError";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Schedule from "effect/Schedule";

import { isNativeMaintenanceCommand } from "../orchestration-v2/CommandPolicy.ts";
import {
  awaitingProviderThreadId,
  cancelledRosterTaskWork,
  cancelledTurnItemWork,
  mergeRestartCancelledBackgroundWork,
  restartCancelledBackgroundWorkNote,
} from "../orchestration-v2/RestartBackgroundNote.ts";
import type * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import type { ProviderSessionManagerV2Shape } from "../orchestration-v2/ProviderSessionManager.ts";
import * as ProviderInstanceRegistry from "../provider/ProviderInstanceRegistry.ts";
import * as ProviderInstanceRegistryMutator from "../provider/ProviderInstanceRegistryMutator.ts";
import * as ServerSettingsService from "../serverSettings.ts";
import { ownSelection } from "./agentSelection.ts";
import { type Closed, whyOf } from "./NablaAccountRoom.ts";
import { selectionEffort } from "./nablaAdmissionLineage.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentRegistry from "./NablaAgentRegistry.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";

type Message = Extract<OrchestrationV2Command, { readonly type: "message.dispatch" }>;
/** The caller's projection store. */
type Chats = Pick<ProjectionStore.ProjectionStoreV2["Service"], "getThreadRecords">;
interface EndedRun {
  readonly chats: Chats;
  readonly sessions?: Pick<ProviderSessionManagerV2Shape, "openedAccountVersion">;
  readonly threadId: ThreadId;
  readonly run: OrchestrationV2Run;
}

const nextPlanMessageId = (source: RunId) => MessageId.make(`message:next-plan:${source}`);

/** The reset timer also names the failed run, but only a move sends this server message. */
export const isNextPlanRun = (run: OrchestrationV2Run): boolean =>
  run.usageLimitContinuationOfRunId !== undefined &&
  run.userMessageId === nextPlanMessageId(run.usageLimitContinuationOfRunId);

const CONTINUE_PROMPT =
  "Continue where you left off. Your last turn stopped at a usage limit, so check what it already did before you repeat an action that changes something.";
const REFUSED_CONTINUE_PROMPT =
  "Continue where you left off. Your last turn stopped because the provider turned the account away, so check what it already did before you repeat an action that changes something.";
/** What Nabla reads of the request. */
const MAX_TEXT_CHARS = 4_000;
/** A new instance lists its models after its first check, and the effort is one of its options. */
const MODELS_TIMEOUT = Duration.seconds(5);
/** The reaction to a failed run starts within this; later nobody comes for it any more. */
const REACTION_WINDOW = Duration.seconds(30);
const MAX_DECIDED = 256;
/** Options that spend a plan faster or bill beyond it; no one asked for them on the next one. */
const SPEED_OPTIONS: ReadonlySet<string> = new Set(["fastMode", "serviceTier"]);

/** A message that continues a chat on the next plan; the one a reset sends names no model. */
export const isNextPlan = (
  command: Pick<
    Message,
    "usageLimitContinuationOfRunId" | "modelSelection" | "createdBy" | "creationSource"
  >,
): boolean =>
  command.usageLimitContinuationOfRunId !== undefined &&
  command.modelSelection !== undefined &&
  command.createdBy === "agent" &&
  command.creationSource === "server";

/**
 * The run whose work `run` took over right after a limit. A run that starts when the limit resets
 * is new work: whoever waited for the first one has long heard that it failed.
 */
export const tookOverFrom = (
  run: Pick<OrchestrationV2Run, "usageLimitContinuationOfRunId" | "requestedAt">,
  runs: ReadonlyArray<OrchestrationV2Run>,
): OrchestrationV2Run | undefined => {
  const source = runs.find((candidate) => candidate.id === run.usageLimitContinuationOfRunId);
  return source?.completedAt != null &&
    DateTime.toEpochMillis(run.requestedAt) - DateTime.toEpochMillis(source.completedAt) <
      Duration.toMillis(REACTION_WINDOW) * 2
    ? source
    : undefined;
};

/** The run whose work `run` goes on with: one a restart cut, or one a limit ended just before. */
export const continuedRunId = (
  run: OrchestrationV2Run,
  runs: ReadonlyArray<OrchestrationV2Run>,
): RunId | undefined => run.restartContinuationOfRunId ?? tookOverFrom(run, runs)?.id;

/** The messages queued for the plan or model that is full; they go on with the chat. */
export const waitingForLimit = (
  chat: {
    readonly runs: ReadonlyArray<OrchestrationV2Run>;
    readonly messages: ReadonlyArray<OrchestrationV2ConversationMessage>;
  },
  source: OrchestrationV2Run,
  next: ModelSelection,
): ReadonlyArray<OrchestrationV2ConversationMessage> => {
  const waiting = new Set(
    chat.runs
      .filter(
        (run) =>
          run.status === "queued" &&
          run.providerInstanceId === source.providerInstanceId &&
          (next.instanceId !== source.providerInstanceId ||
            run.modelSelection.model === source.modelSelection.model),
      )
      .map((run) => run.userMessageId),
  );
  return chat.messages.filter((message) => waiting.has(message.id));
};

/** The latest executed run when a plan limit or account refusal ended it, and why. */
export const blockedRun = (
  runs: ReadonlyArray<OrchestrationV2Run>,
  turnItems: Parameters<typeof latestRootProviderFailure>[1],
):
  | {
      readonly run: OrchestrationV2Run;
      readonly failure: OrchestrationV2ProviderFailure;
      readonly why: Closed["why"];
    }
  | undefined => {
  const executed = latestExecutedRun(runs);
  if (executed?.status !== "failed") return undefined;
  const failure = latestRootProviderFailure(executed, turnItems);
  if (failure === null) return undefined;
  const why = whyOf(failure);
  return why === undefined ? undefined : { run: executed, failure, why };
};

export class NablaNextPlan extends Context.Reference<{
  /**
   * Sends the message that continues the chat, when its run ended at a limit or refusal and Nabla
   * names a place. Holds `isAsking` meanwhile, so that nobody takes the failure for the result.
   */
  readonly goOn: <E, R>(
    ended: EndedRun & { readonly send: (message: Message) => Effect.Effect<unknown, E, R> },
  ) => Effect.Effect<void, never, R>;
  /** Apply the settings just written by a list read before the next turn can start. */
  readonly reconcileInstances: Effect.Effect<void, ServerSettingsError>;
  readonly isAsking: (runId: RunId) => boolean;
  /** Ends what `goOn` is doing for a chat that someone stops. */
  readonly stop: (threadId: ThreadId) => void;
  /** Whether a failed run may still go on, also for who reads it before `goOn` has started. */
  readonly mayGoOn: (ended: EndedRun) => Effect.Effect<boolean>;
  /** Asks Nabla to put an agent on another account while its own is closed, before a child starts. */
  readonly moveAgent: (asked: {
    readonly agent: NablaEngineAgent;
    readonly closed: Closed;
    /** The thread that asks for the agent. */
    readonly thread: Pick<OrchestrationV2AppThread, "id" | "runtimeMode" | "interactionMode">;
  }) => Effect.Effect<boolean>;
}>("@nabla-engine/server/nabla/NablaNextPlan", {
  defaultValue: () => ({
    goOn: () => Effect.void,
    reconcileInstances: Effect.void,
    isAsking: () => false,
    stop: () => undefined,
    mayGoOn: () => Effect.succeed(false),
    moveAgent: () => Effect.succeed(false),
  }),
}) {}

const readBlocked = Effect.fn("NablaNextPlan.readBlocked")(function* ({
  chats,
  threadId,
  run,
}: EndedRun) {
  if (run.status !== "failed") return undefined;
  const { thread, runs, turnItems } = yield* chats.getThreadRecords(
    threadId,
    ["runs", "turnItems"],
    { turnItemRunIds: [run.id], turnItemTypes: ["error"] },
  );
  const blocked = blockedRun(runs, turnItems);
  if (
    blocked?.run.id !== run.id ||
    thread.archivedAt !== null ||
    thread.deletedAt !== null ||
    thread.settledOverride === "settled"
  ) {
    return undefined;
  }
  const resetAt =
    blocked.why === "refused"
      ? null
      : Option.getOrNull(
          Option.map(DateTime.make(blocked.failure.resetAt ?? ""), DateTime.formatIso),
        );
  return { thread, runs, why: blocked.why, resetAt };
});

/** The request the chat was on, past the messages that only continued it, and whose CLI ran it. */
const readRequest = Effect.fn("NablaNextPlan.readRequest")(function* (
  { chats, threadId, run }: EndedRun,
  runs: ReadonlyArray<OrchestrationV2Run>,
) {
  let asked = run;
  for (const _ of runs) {
    const before = runs.find((candidate) => candidate.id === asked.usageLimitContinuationOfRunId);
    if (before === undefined) break;
    asked = before;
  }
  const { messages, providerThreads } = yield* chats.getThreadRecords(
    threadId,
    ["messages", "providerThreads"],
    {
      messageIds: [asked.userMessageId],
      providerThreadIds: run.providerThreadId === null ? [] : [run.providerThreadId],
    },
  );
  const message = messages.find((candidate) => candidate.id === asked.userMessageId);
  return message === undefined || isNativeMaintenanceCommand(message)
    ? undefined
    : {
        message,
        driver: providerThreads[0]?.driver,
        sessionId: providerThreads[0]?.providerSessionId,
      };
});

/** Read just before dispatch: the switch can detach the former CLI before turn start. */
const backgroundNote = Effect.fn("NablaNextPlan.backgroundNote")(function* (
  { chats, threadId, run }: EndedRun,
  runs: ReadonlyArray<OrchestrationV2Run>,
) {
  if (run.providerThreadId === null) return "";
  const { providerThreads, turnItems } = yield* chats.getThreadRecords(
    threadId,
    ["providerThreads", "turnItems"],
    {
      turnItemTypes: ["command_execution", "dynamic_tool", "subagent"],
      turnItemStatuses: ["pending", "running", "waiting"],
    },
  );
  const source = providerThreads.find((thread) => thread.id === run.providerThreadId);
  if (source === undefined) return "";
  const recorded = new Set<string>();
  const items = turnItems.flatMap((item) => {
    if (
      (item.type === "subagent" && item.origin === "app_owned") ||
      (item.type === "dynamic_tool" && resolveEngineMcpToolId(item.toolName) === "delegate_task") ||
      awaitingProviderThreadId(item, runs) !== source.id
    )
      return [];
    const child =
      item.providerThreadId === source.id
        ? undefined
        : providerThreads.find((thread) => thread.id === item.providerThreadId);
    const work = cancelledTurnItemWork(item, child?.nativeThreadRef?.nativeId ?? undefined);
    if (work === undefined) return [];
    if (item.nativeItemRef?.nativeId != null) recorded.add(item.nativeItemRef.nativeId);
    return [work];
  });
  const tasks = (source.pendingBackgroundTasks ?? []).filter(
    (task) =>
      !recorded.has(task.taskId) &&
      !(task.parentTaskId !== undefined && recorded.has(task.parentTaskId)),
  );
  const work = mergeRestartCancelledBackgroundWork(items, tasks.map(cancelledRosterTaskWork));
  return work.length === 0 ? "" : restartCancelledBackgroundWorkNote(work);
});

const listsModel = (models: ServerProvider["models"], model: string) =>
  models.some((row) => row.slug === model || row.aliases?.includes(model));

/** The instance's models, once they hold the one the chat goes on with. */
const readModels = (instance: ProviderInstance, model: string | null) =>
  instance.snapshot.getSnapshot.pipe(
    Effect.map((snapshot) => snapshot.models),
    Effect.repeat({
      until: (models) => model === null || listsModel(models, model),
      schedule: Schedule.spaced("250 millis"),
    }),
    Effect.timeoutOption(MODELS_TIMEOUT),
    Effect.flatMap(
      Option.match({
        onNone: () => Effect.map(instance.snapshot.getSnapshot, (snapshot) => snapshot.models),
        onSome: Effect.succeed,
      }),
    ),
  );

const nameOf = (models: ServerProvider["models"], model: string) =>
  models.find((row) => row.slug === model || row.aliases?.includes(model))?.name ?? model;

const make = Effect.fn("NablaNextPlan.make")(function* (
  derive: (settings: ServerSettings) => ProviderInstanceConfigMap,
) {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
  const agents = yield* NablaAgentRegistry.NablaAgentRegistry;
  const instances = yield* ProviderInstanceRegistry.ProviderInstanceRegistry;
  const mutator = yield* ProviderInstanceRegistryMutator.ProviderInstanceRegistryMutator;
  const serverSettings = yield* ServerSettingsService.ServerSettingsService;
  const startedAt = yield* DateTime.now;
  const asking = new Map<RunId, ThreadId>();
  const decided = new Set<RunId>();

  // The settings watcher moves an agent's instance in its own time. A turn that starts before it
  // did would run on the full plan again, and Nabla would take the next one for full.
  const reconcileInstances = serverSettings.getSettings.pipe(
    Effect.flatMap((settings) => mutator.reconcile(derive(settings))),
  );
  const moveInstances = Effect.andThen(agents.sync, reconcileInstances);

  const continuation = Effect.fn("NablaNextPlan.continuation")(function* (ended: EndedRun) {
    const { threadId, run } = ended;
    const blocked = yield* readBlocked(ended);
    if (blocked === undefined) return undefined;
    const refused = blocked.why === "refused";
    const request = yield* readRequest(ended, blocked.runs);
    if (request === undefined) return undefined;
    const former = yield* instances.getInstance(run.providerInstanceId);
    const formerModels = former === undefined ? [] : (yield* former.snapshot.getSnapshot).models;
    const agent = isNablaInstanceId(run.providerInstanceId)
      ? Option.getOrNull(yield* directory.lookup(run.providerInstanceId))
      : null;
    const accountVersion =
      agent === null ||
      request.sessionId == null ||
      ended.sessions?.openedAccountVersion === undefined
        ? undefined
        : yield* ended.sessions.openedAccountVersion(request.sessionId);
    const { next, from, to, why } = yield* controlPlane.nextPlan({
      threadId,
      instanceId: agent?.instanceId ?? run.providerInstanceId,
      agentId: agent?.agentId ?? null,
      ...(accountVersion === undefined ? {} : { accountVersion }),
      model: run.modelSelection.model,
      effort: selectionEffort(run.modelSelection),
      startedAt: DateTime.formatIso(run.startedAt ?? run.requestedAt),
      resetAt: blocked.resetAt,
      ...(refused ? { refused: true } : {}),
      text: request.message.text.slice(0, MAX_TEXT_CHARS),
      runtimeMode: blocked.thread.runtimeMode,
      interactionMode: blocked.thread.interactionMode,
    });
    if (next === null) {
      yield* Effect.logInfo(
        refused
          ? "A turn whose account was turned away stays where it is"
          : "A turn at its plan's limit stays where it is",
        { threadId, why },
      );
      return undefined;
    }
    if (agent !== null) yield* moveInstances;
    // A saved team's older chats run on its former instance id, which moves along.
    const instanceId = agent === null ? next.instanceId : run.providerInstanceId;
    const settings = yield* serverSettings.getSettings;
    const instance = yield* instances.getInstance(instanceId);
    if (
      instance?.enabled !== true ||
      !resolveProjectProviderInstanceEnabled(settings, blocked.thread.projectId, instanceId)
    ) {
      return undefined;
    }
    const models = yield* readModels(instance, next.model);
    const sameCompany = request.driver === instance.driverKind;
    const selection: ModelSelection | null =
      sameCompany && next.model === run.modelSelection.model
        ? {
            ...run.modelSelection,
            instanceId,
            ...(run.modelSelection.options === undefined
              ? {}
              : { options: run.modelSelection.options.filter(({ id }) => !SPEED_OPTIONS.has(id)) }),
          }
        : ownSelection(next, instanceId, models);
    if (selection === null) return undefined;
    const note =
      agent === null && instanceId === run.providerInstanceId
        ? ""
        : yield* backgroundNote(ended, blocked.runs);
    const continuePrompt = refused ? REFUSED_CONTINUE_PROMPT : CONTINUE_PROMPT;
    const prompt = note === "" ? continuePrompt : `${note}\n\n${continuePrompt}`;
    const suffix = agent === null ? "" : refused ? " for now" : " until the limit resets";
    const model = `${nameOf(models, selection.model)}${suffix}`;
    const summary = refused
      ? from !== null && from === to
        ? `${from} turned ${nameOf(formerModels, run.modelSelection.model)} away. It goes on with ${model}.`
        : `${from ?? "This plan"} turned this account away. ${to ?? "The next one"} goes on with ${model}.`
      : from === to
        ? `${from ?? "This plan"} is at its limit for ${nameOf(formerModels, run.modelSelection.model)}. It goes on with ${model}.`
        : `${from ?? "This plan"} is at its limit. ${to ?? "The next one"} goes on with ${model}.`;
    return {
      type: "message.dispatch",
      commandId: CommandId.make(`command:next-plan:${run.id}`),
      messageId: nextPlanMessageId(run.id),
      threadId,
      usageLimitContinuationOfRunId: run.id,
      modelSelection: selection,
      // Another company's CLI is handed the history as text, without what was attached to it.
      ...(sameCompany
        ? { text: prompt, attachments: [] }
        : {
            text: `${prompt}\n\nThe request you were on:\n\n${request.message.text}`,
            attachments: request.message.attachments,
            ...(request.message.context === undefined ? {} : { context: request.message.context }),
          }),
      notification: {
        source: { kind: "system" },
        outcome: "updated",
        summary,
        detail: continuePrompt,
      },
      dispatchMode: { type: "start_immediately" },
      createdBy: "agent",
      creationSource: "server",
    } satisfies Message;
  });

  const decide = (runId: RunId) => {
    asking.delete(runId);
    decided.add(runId);
    for (const oldest of decided) {
      if (decided.size <= MAX_DECIDED) break;
      decided.delete(oldest);
    }
  };

  return NablaNextPlan.of({
    reconcileInstances,
    goOn: Effect.fn("NablaNextPlan.goOn")(function* ({ send, ...ended }) {
      const { threadId, run } = ended;
      if (run.status !== "failed" || decided.has(run.id)) return;
      asking.set(run.id, threadId);
      yield* continuation(ended).pipe(
        Effect.flatMap((message) => (message === undefined ? Effect.void : send(message))),
        Effect.catchCause((cause) =>
          Effect.logWarning("Could not go on with the next plan", {
            threadId,
            runId: run.id,
            cause,
          }),
        ),
        Effect.ensuring(Effect.sync(() => decide(run.id))),
      );
    }),
    isAsking: (runId) => asking.has(runId),
    stop: (threadId) => {
      for (const [runId, askedFor] of asking) if (askedFor === threadId) decide(runId);
    },
    mayGoOn: Effect.fn("NablaNextPlan.mayGoOn")(function* (ended) {
      const { run } = ended;
      if (asking.has(run.id)) return true;
      if (run.status !== "failed" || run.completedAt === null || decided.has(run.id)) return false;
      const now = yield* DateTime.now;
      // What ended before this server started gets no reaction.
      if (
        DateTime.isLessThan(run.completedAt, startedAt) ||
        DateTime.isLessThan(run.completedAt, DateTime.subtractDuration(now, REACTION_WINDOW))
      ) {
        return false;
      }
      const blocked = yield* readBlocked(ended).pipe(Effect.orElseSucceed(() => undefined));
      return blocked !== undefined && !decided.has(run.id);
    }),
    moveAgent: Effect.fn("NablaNextPlan.moveAgent")(
      function* ({ agent, closed, thread }) {
        const { next, why } = yield* controlPlane.nextPlan({
          threadId: thread.id,
          instanceId: agent.instanceId,
          agentId: agent.agentId,
          model: agent.model,
          effort: agent.effort,
          startedAt: DateTime.formatIso(yield* DateTime.now),
          resetAt:
            closed.why === "refused" || closed.until === null
              ? null
              : DateTime.formatIso(DateTime.makeUnsafe(closed.until)),
          ...(closed.why === "refused" ? { refused: true } : {}),
          text: "",
          runtimeMode: thread.runtimeMode,
          interactionMode: thread.interactionMode,
        });
        if (next === null) {
          yield* Effect.logInfo("An agent on a closed account stays there", {
            agentId: agent.agentId,
            why,
          });
          return false;
        }
        yield* moveInstances;
        return true;
      },
      Effect.catchCause((cause) =>
        Effect.logWarning("Could not move an agent off a closed account", { cause }).pipe(
          Effect.as(false),
        ),
      ),
    ),
  });
});

/**
 * `derive` reads the live instances out of the settings. It is handed in: importing it here would
 * lead from the orchestrator back to itself. Without Nabla every turn stays where it is.
 */
export const layer = (derive: (settings: ServerSettings) => ProviderInstanceConfigMap) =>
  Layer.effect(
    NablaNextPlan,
    Effect.gen(function* () {
      const { configured } = yield* NablaConfig.NablaConfig;
      return configured ? yield* make(derive) : yield* NablaNextPlan;
    }),
  );

import {
  canonicalTeamAgent,
  findNablaAgent,
  AttachmentCreateUploadUrlInput,
  type ChatAttachment,
  CommandId,
  EnvironmentId,
  isNablaLabelText,
  nablaNetworkMessageText,
  nablaProfile,
  nablaRoutineTaskId,
  MessageId,
  NABLA_ACTIVE_THREADS_MAX,
  NABLA_NETWORK_ENVIRONMENT_ID,
  NABLA_THREAD_FINAL_TEXT_MAX,
  NABLA_THREAD_PROJECT_TITLE_MAX,
  type NablaActiveThread,
  type NablaActiveThreadsResponse,
  NABLA_THREAD_LIST_DEFAULT,
  NABLA_THREAD_LIST_MAX,
  NABLA_THREAD_REQUEST_DETAIL_MAX,
  NABLA_THREAD_WAIT_MAX_MS,
  type NablaEngineAgent,
  type NablaOpenThread,
  type NablaOpenThreadsResponse,
  type NablaReason,
  type NablaThreadAgentSendRequest,
  NablaThreadArchiveRequest,
  type NablaThreadArchiveResponse,
  NablaThreadSettleRequest,
  type NablaThreadSettleResponse,
  NablaThreadCountsRequest,
  type NablaThreadCountsResponse,
  type NablaThreadLookupResponse,
  type NablaThreadOutsideAgent,
  type NablaThreadListResponse,
  type NablaThreadShellRow,
  NablaThreadCreateRequest,
  type NablaThreadCreateResponse,
  type NablaThreadInterruptResponse,
  NablaThreadInterruptRequest,
  type NablaThreadItem,
  type NablaThreadPendingRequest,
  NablaThreadRequestAnswer,
  type NablaThreadRequestAnswerKind,
  type NablaThreadRequestAnswerResponse,
  type NablaThreadRun,
  type NablaThreadRunSendRequest,
  NablaThreadSendRequest,
  type NablaThreadSender,
  type NablaThreadSendResponse,
  type NablaThreadStatus,
  type NablaThreadStatusEntry,
  NablaThreadStatusRequest,
  type NablaThreadStatusResponse,
  type NablaThreadTarget,
  type NablaThreadTargetResolution,
  NablaThreadTargetsRequest,
  type NablaThreadTargetsResponse,
  type NablaThreadView,
  type NablaThreadWaitResponse,
  type NablaThreadWorkspace,
  type NablaThreadWorkspaceStrategy,
  type OrchestrationV2ConversationMessage,
  type OrchestratorMcpFailure,
  type OrchestrationV2Run,
  type OrchestrationV2RuntimeRequest,
  type OrchestrationV2ThreadProjection,
  type OrchestrationV2ThreadShell,
  type OrchestrationV2TurnItem,
  PROVIDER_SEND_TURN_MAX_FILE_BYTES,
  PROVIDER_SEND_TURN_SUPPORTED_IMAGE_MIME_TYPES,
  ProjectId,
  RunId,
  RuntimeRequestId,
  type ServerProvider,
  type ServerSettings as ServerSettingsValue,
  ThreadId,
  isListedThreadLineage,
  isNablaInstanceId,
  isRuntimeModeAbove,
} from "@nabla-engine/contracts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { isAllowedAgentModel } from "@nabla-engine/shared/model";
import { nablaCapabilityTurnOf } from "@nabla-engine/shared/nablaCapabilityCards";
import { backgroundWorkHoldsCompletion } from "@nabla-engine/shared/orchestrationV2PendingBackgroundWork";
import { resolveProjectSettings } from "@nabla-engine/shared/projectSettings";
import { visibleThreadPullRequests } from "@nabla-engine/shared/threadPullRequests";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import type * as SecureRandom from "effect/crypto/SecureRandom";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import type * as Scope from "effect/Scope";
import { HttpRouter, HttpServerRequest, type HttpServerResponse, Multipart } from "effect/http";

import type * as AssetSigner from "../assets/AssetSigner.ts";
import * as AttachmentUpload from "../assets/AttachmentUpload.ts";
import type * as ServerConfig from "../config.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as GitWorkflow from "../git/GitWorkflowService.ts";
import type { McpInvocationScope } from "../mcp/McpInvocationContext.ts";
import { interactionModeRank } from "../mcp/delegatedTaskModes.ts";
import * as OrchestratorMcp from "../mcp/OrchestratorMcpService.ts";
import { NablaToolkit } from "../mcp/toolkits/nabla/tools.ts";
import * as CommandReceiptStore from "../orchestration-v2/CommandReceiptStore.ts";
import * as Orchestrator from "../orchestration-v2/Orchestrator.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ProviderRuntimeRecovery from "../orchestration-v2/ProviderRuntimeRecoveryService.ts";
import * as ThreadLaunch from "../orchestration-v2/ThreadLaunchService.ts";
import * as ThreadManagement from "../orchestration-v2/ThreadManagementService.ts";
import * as ThreadMessageIntake from "../orchestration-v2/ThreadMessageIntake.ts";
import {
  isSnoozed,
  threadHasQueuedTurnStart,
} from "../orchestration-v2/ThreadSettlementService.ts";
import { userFacingDispatchErrorMessage } from "../orchestration-v2/UserFacingErrors.ts";
import { sanitizeWireProviderFailure } from "../orchestration-v2/WireProjection.ts";
import * as ManagedProjectFolders from "../project/ManagedProjectFolders.ts";
import * as ProjectService from "../project/ProjectService.ts";
import type * as DocumentText from "../provider/DocumentText.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as GitVcsDriver from "../vcs/GitVcsDriver.ts";
import { defaultModel, effortOptions } from "./agentSelection.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import { allowedModelNames } from "./NablaAgentOverlayResolver.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";
import { NABLA_ACTIVE_THREADS_ROUTE } from "./corsFreeRoutes.ts";
import * as NablaHttp from "./http.ts";
import { selectionEffort } from "./nablaAdmissionLineage.ts";

// Interface 6a. Nabla runs its conversations as engine threads through these routes: its
// terminal chat (sender `person`) and the tasks it delegates (sender `nabla`). It also hands one
// agent's words to another's thread (sender `agent`). The engine stores nothing about the caller;
// Nabla keeps its own record of the threads and messages it made.

/** A refusal the thread API answers with: its HTTP status and an interface 6a error code. */
export class NablaThreadApiError extends Schema.TaggedError<NablaThreadApiError>()(
  "NablaThreadApiError",
  {
    status: Schema.Number,
    code: Schema.String,
    message: Schema.String,
    hint: Schema.optional(Schema.String),
    cause: Schema.optional(Schema.Defect()),
  },
) {}

const isNablaThreadApiError = Schema.is(NablaThreadApiError);

const refuse = (status: number, code: string, message: string, hint?: string) =>
  new NablaThreadApiError({ status, code, message, ...(hint === undefined ? {} : { hint }) });

const engineError = (cause: unknown) =>
  new NablaThreadApiError({
    status: 500,
    code: "engine_error",
    message: "The engine could not complete this request.",
    cause,
  });

const threadNotFound = (threadId: string) =>
  refuse(404, "thread_not_found", `The engine has no thread ${threadId}.`);

/** A Routine speaks for the owner. The words of a delegated task are Nabla's, and never a Routine's. */
const checkRoutineSender = (
  sender: NablaThreadSender,
  routine: { readonly id: string } | undefined,
) =>
  routine === undefined || sender === "person"
    ? Effect.void
    : refuse(400, "invalid_request", "Only a person's message can come from a Routine.");

export interface NablaThreadReadQuery {
  readonly afterPosition?: number | undefined;
  readonly limit: number;
  readonly maxCharsPerItem: number;
  readonly runLimit: number;
  readonly view: "messages" | "activity";
}

export interface NablaThreadWaitQuery {
  readonly runId?: string | undefined;
  readonly timeoutMs: number;
}

export interface NablaThreadUpload {
  readonly name: string;
  readonly mimeType: string;
  readonly bytes: Uint8Array;
}

export interface NablaThreadListQuery {
  readonly workspaceRoot: string;
  readonly limit: number;
}

/** What the thread API does, without HTTP; the routes below check the caller first. */
export class NablaThreadApi extends Context.Service<
  NablaThreadApi,
  {
    readonly targets: (
      request: NablaThreadTargetsRequest,
    ) => Effect.Effect<NablaThreadTargetsResponse, NablaThreadApiError>;
    readonly create: (
      request: NablaThreadCreateRequest,
    ) => Effect.Effect<NablaThreadCreateResponse, NablaThreadApiError>;
    readonly send: (
      threadId: string,
      request: NablaThreadSendRequest,
    ) => Effect.Effect<NablaThreadSendResponse, NablaThreadApiError>;
    readonly read: (
      threadId: string,
      query: NablaThreadReadQuery,
    ) => Effect.Effect<NablaThreadView, NablaThreadApiError>;
    readonly status: (
      request: NablaThreadStatusRequest,
    ) => Effect.Effect<NablaThreadStatusResponse, NablaThreadApiError>;
    readonly wait: (
      threadId: string,
      query: NablaThreadWaitQuery,
    ) => Effect.Effect<NablaThreadWaitResponse, NablaThreadApiError>;
    readonly interrupt: (
      threadId: string,
      request: NablaThreadInterruptRequest,
    ) => Effect.Effect<NablaThreadInterruptResponse, NablaThreadApiError>;
    readonly answer: (
      threadId: string,
      requestId: string,
      request: NablaThreadRequestAnswer,
    ) => Effect.Effect<NablaThreadRequestAnswerResponse, NablaThreadApiError>;
    readonly upload: (
      file: NablaThreadUpload,
    ) => Effect.Effect<{ readonly attachment: ChatAttachment }, NablaThreadApiError>;
    /** A project folder's threads, active and archived, as shells without message text. */
    readonly counts: (
      request: NablaThreadCountsRequest,
    ) => Effect.Effect<NablaThreadCountsResponse, NablaThreadApiError>;
    readonly lookup: (
      threadId: string,
      roots: readonly string[],
    ) => Effect.Effect<NablaThreadLookupResponse["thread"], NablaThreadApiError>;
    readonly list: (
      query: NablaThreadListQuery,
    ) => Effect.Effect<NablaThreadListResponse, NablaThreadApiError>;
    /** The threads other agents may message, in every project. */
    readonly open: (limit: number) => Effect.Effect<NablaOpenThreadsResponse, NablaThreadApiError>;
    /** Archives a thread or restores it, as the engine web's Archive and Restore do. */
    readonly archive: (
      threadId: string,
      request: NablaThreadArchiveRequest,
    ) => Effect.Effect<NablaThreadArchiveResponse, NablaThreadApiError>;
    /** Settles an idle thread that a person is not holding; otherwise leaves it untouched. */
    readonly settle: (
      threadId: string,
      request: NablaThreadSettleRequest,
    ) => Effect.Effect<NablaThreadSettleResponse, NablaThreadApiError>;
    /** Every thread whose run is starting or running, or that waits for a person. */
    readonly active: () => Effect.Effect<NablaActiveThreadsResponse, NablaThreadApiError>;
  }
>()("@nabla-engine/server/nabla/NablaThreadApi") {}

// The threads Nabla makes and the messages it sends carry the engine's own words (interface 4.3
// cannot gain a "Nabla" one): the owner's typed words read as a person's, Nabla's as the
// engine's, a run's result as a background wake. No pair passes the cost door where a person's
// own would not.
const PROVENANCE = {
  person: { createdBy: "user", creationSource: "server" },
  nabla: { createdBy: "system", creationSource: "server" },
  agent: { createdBy: "agent", creationSource: "mcp" },
  run: { createdBy: "agent", creationSource: "server" },
} as const satisfies Record<
  NablaThreadSendRequest["sender"],
  ThreadManagement.ThreadManagementProvenance
>;

/** Reads and waits go through the agents' thread tools, as one outside client with full access. */
const NABLA_CLIENT = {
  sessionId: "nabla-control-plane",
  label: "Nabla",
  access: "full-access",
} as const;

const STATUS_RUN_LIMIT = 20;
/** Nabla waits 20 s for a create; a remote slower than this leaves the local branch as the base. */
const REMOTE_BASE_WAIT = "12 seconds";

const cutCodePoints = (text: string, max: number) => {
  const points = Array.from(text);
  return points.length <= max
    ? { text, truncated: false }
    : { text: points.slice(0, max).join(""), truncated: true };
};

const isoOrNull = (value: DateTime.Utc | null) =>
  value === null ? null : DateTime.formatIso(value);

const configuredHome = (settings: ServerSettingsValue, instanceId: string) => {
  const instance = Object.hasOwn(settings.providerInstances, instanceId)
    ? settings.providerInstances[instanceId as keyof typeof settings.providerInstances]
    : undefined;
  const config = instance?.config;
  const value =
    config !== null && typeof config === "object" && !Array.isArray(config)
      ? (config as Record<string, unknown>).homePath
      : undefined;
  return typeof value === "string" && value.trim().length > 0 ? value.trim() : null;
};

// One account folder however it is written: either separator, no trailing one, and on Windows
// any letter case.
const homeKey = (home: string | null, windows: boolean) => {
  if (home === null) return null;
  const normalized = home.trim().replaceAll("\\", "/").replace(/\/+$/u, "");
  return windows ? normalized.toLowerCase() : normalized;
};

const agentName = (agent: NablaEngineAgent) => agent.name.trim() || agent.agentId;

/** `ThreadCreate.projectTitle` as the engine takes it: trimmed and showable, else none. */
export const projectTitleOf = (value: string | null | undefined): string | undefined => {
  const title = value?.trim();
  return title !== undefined && isNablaLabelText(title, NABLA_THREAD_PROJECT_TITLE_MAX)
    ? title
    : undefined;
};

type ResolvedTarget =
  | {
      readonly _tag: "resolved";
      readonly provider: ServerProvider;
      readonly agent: NablaEngineAgent | null;
    }
  | { readonly _tag: "refused"; readonly error: NablaThreadApiError };

interface TargetContext {
  readonly providers: ReadonlyArray<ServerProvider>;
  readonly settings: ServerSettingsValue;
  readonly agents: ReadonlyArray<NablaEngineAgent>;
  readonly windows: boolean;
}

const refusedTarget = (status: number, code: string, message: string, hint?: string) =>
  ({ _tag: "refused", error: refuse(status, code, message, hint) }) as const;

/** Interface 6a target resolution: an agent's instance, or a basic one on the named account. */
const resolveTarget = (target: NablaThreadTarget, context: TargetContext): ResolvedTarget => {
  if ("agentId" in target) {
    const listed = findNablaAgent(context.agents, "agentId", target.agentId);
    const agent = listed && canonicalTeamAgent(listed);
    if (agent === undefined) {
      return refusedTarget(
        404,
        "agent_unavailable",
        `Nabla lists no agent "${target.agentId}" for chat.`,
        "unknown_agent",
      );
    }
    if (agent.refusal !== null) {
      return refusedTarget(404, "agent_unavailable", agent.refusal.message, agent.refusal.code);
    }
    if (!agent.enabled) {
      return refusedTarget(
        404,
        "agent_unavailable",
        `Turn on Use in chat for ${agentName(agent)} in Agent Hub to use it in chat.`,
        "disabled",
      );
    }
    const provider = context.providers.find(
      (candidate) => candidate.instanceId === agent.instanceId && candidate.enabled,
    );
    // The engine registers an agent's instance after it reads Nabla's list.
    return provider === undefined
      ? refusedTarget(
          404,
          "agent_unavailable",
          `${agentName(agent)} is not registered in chat yet. Try again in a few seconds.`,
          "not_registered",
        )
      : { _tag: "resolved", provider, agent };
  }
  const wanted = homeKey(target.homePath, context.windows);
  const candidates = context.providers.filter(
    (candidate) =>
      candidate.driver === target.driver &&
      candidate.enabled &&
      !isNablaInstanceId(candidate.instanceId) &&
      homeKey(configuredHome(context.settings, candidate.instanceId), context.windows) === wanted,
  );
  // A driver's default instance has the driver's own id (`defaultInstanceIdForDriver`).
  const provider =
    candidates.find((candidate) => candidate.instanceId === target.driver) ??
    candidates.toSorted((left, right) => (left.instanceId < right.instanceId ? -1 : 1))[0];
  // Never another account: a thread on the wrong home would run as someone else.
  return provider === undefined
    ? refusedTarget(
        409,
        "no_matching_instance",
        target.homePath === null
          ? `No enabled ${target.driver} instance runs on the default account here.`
          : `No enabled ${target.driver} instance runs on the account at ${target.homePath} here.`,
      )
    : { _tag: "resolved", provider, agent: null };
};

/** The model and the effort option a thread starts with (interface 6a model and effort). */
const resolveSelection = Effect.fn("NablaThreadApi.resolveSelection")(function* (
  resolved: Extract<ResolvedTarget, { readonly _tag: "resolved" }>,
  requested: { readonly model: string | null; readonly effort: string | null },
) {
  const { provider, agent } = resolved;
  let model: string;
  if (agent !== null) {
    const bound = requested.model ?? agent.model ?? defaultModel(provider.models);
    if (bound === null) {
      return yield* refuse(
        400,
        "model_not_allowed",
        `${agentName(agent)} has no model in chat. Name one.`,
      );
    }
    if (!isAllowedAgentModel(agent.allowedModels, bound)) {
      return yield* refuse(
        400,
        "model_not_allowed",
        `${agentName(agent)} runs only on ${allowedModelNames(agent)}.`,
      );
    }
    // The agent sets its effort as it sets its model; the picker locks both.
    if (requested.effort !== null && requested.effort !== agent.effort) {
      return yield* refuse(
        400,
        "effort_not_allowed",
        agent.effort === null
          ? `${agentName(agent)} runs at its model's default effort.`
          : `${agentName(agent)} runs at effort ${agent.effort}.`,
      );
    }
    model = bound;
  } else {
    const named = requested.model ?? defaultModel(provider.models);
    if (named === null) {
      return yield* refuse(
        400,
        "model_not_allowed",
        `${provider.instanceId} advertises no model. Name one.`,
      );
    }
    const advertised: Effect.Effect<void, OrchestratorMcpFailure> =
      OrchestratorMcp.requireAdvertisedModel(provider, named);
    yield* advertised.pipe(
      Effect.mapError((failure) => refuse(400, "model_not_allowed", failure.message)),
    );
    model = named;
  }
  const effort = agent === null ? requested.effort : agent.effort;
  // An agent's effort the model does not offer leaves the model's default, as the picker does.
  const options = effortOptions(provider.models, model, effort);
  if (effort !== null && options === undefined && agent === null) {
    return yield* refuse(
      400,
      "effort_not_allowed",
      `Model ${model} on ${provider.instanceId} offers no effort "${effort}".`,
    );
  }
  return {
    instanceId: provider.instanceId,
    model,
    ...(options === undefined ? {} : { options }),
  };
});

const decodeUploadInput = Schema.decodeUnknownEffect(AttachmentCreateUploadUrlInput);

const isAboveCeilingError = Schema.is(Orchestrator.OrchestratorRuntimeModeAboveCeilingError);
const isCommandIdConflictError = Schema.is(Orchestrator.OrchestratorCommandIdConflictError);
const isThreadExistsError = Schema.is(Orchestrator.OrchestratorThreadAlreadyExistsError);
const isPreviouslyRejectedError = Schema.is(
  Orchestrator.OrchestratorCommandPreviouslyRejectedError,
);
const isCommandRejectedError = Schema.is(Orchestrator.OrchestratorCommandRejectedError);
const isDispatchError = Schema.is(Orchestrator.OrchestratorDispatchError);

const isSettleRefusal = (error: unknown) =>
  isPreviouslyRejectedError(error) ||
  isCommandRejectedError(error) ||
  (isDispatchError(error) && typeof error.cause === "string");

const commandReused = (commandId: string) =>
  refuse(
    409,
    "command_reused",
    `Command ${commandId} was already used for another command or thread.`,
    "Derive a new commandId for each step.",
  );

/** The orchestrator's refusals that say what the caller did; anything else is the engine's. */
const dispatchRefusal = (error: unknown, commandId: string): NablaThreadApiError | undefined => {
  if (isAboveCeilingError(error)) {
    return refuse(400, "runtime_mode_above_ceiling", error.message);
  }
  if (isCommandIdConflictError(error)) return commandReused(commandId);
  if (isThreadExistsError(error)) {
    return refuse(409, "thread_exists", "A thread with this id already exists.");
  }
  if (isPreviouslyRejectedError(error)) return refuse(409, "command_rejected", error.message);
  if (isCommandRejectedError(error)) {
    return refuse(
      409,
      "command_rejected",
      userFacingDispatchErrorMessage(error) ?? "The engine refused this command.",
    );
  }
  return undefined;
};

const threadManagementRefusal = (error: { readonly _tag: string; readonly message: string }) => {
  switch (error._tag) {
    case "ThreadManagementThreadNotFoundError":
      return refuse(404, "thread_not_found", error.message);
    case "ThreadManagementRunNotFoundError":
      return refuse(404, "run_not_found", error.message);
    case "ThreadManagementThreadArchivedError":
      return refuse(409, "thread_archived", error.message);
    case "ThreadManagementNoSteerableRunError":
      return refuse(409, "thread_not_steerable", error.message);
    case "ThreadManagementThreadNotInterruptibleError":
      return refuse(409, "thread_not_interruptible", error.message);
    case "ThreadManagementWorktreeRestoreError":
      return refuse(422, "workspace_unusable", error.message);
    case "ThreadManagementProviderInstanceDisabledError":
      return refuse(409, "instance_disabled", error.message);
    case "AttachmentClaimError":
      return refuse(400, "attachment_unusable", error.message);
    default:
      return undefined;
  }
};

const failureFor =
  (commandId: string) =>
  (error: { readonly _tag: string; readonly message: string }): NablaThreadApiError =>
    threadManagementRefusal(error) ??
    dispatchRefusal(error, commandId) ??
    (error._tag === "ThreadLaunchError"
      ? (dispatchRefusal((error as ThreadLaunch.ThreadLaunchError).cause, commandId) ??
        engineError(error))
      : engineError(error));

const mcpRefusal = (failure: OrchestratorMcpFailure) =>
  failure.code === "thread_not_found"
    ? refuse(404, "thread_not_found", failure.message)
    : failure.code === "run_not_found"
      ? refuse(404, "run_not_found", failure.message)
      : engineError(failure);

const answerKindOf = (request: OrchestrationV2RuntimeRequest): NablaThreadRequestAnswerKind => {
  // A request whose turn cannot take an answer any more is the engine UI's to explain.
  if (request.status !== "pending" || request.responseCapability.type === "not_resumable") {
    return "none";
  }
  switch (request.kind) {
    case "command":
    case "file-read":
    case "file-change":
    case "mcp-elicitation":
    case "permission":
      return "approve";
    case "user_input":
      return "questions";
    default:
      return "none";
  }
};

/** The command comes first, so a long text loses the agent's reason and not the command. */
const approvalDetail = (
  item: Extract<OrchestrationV2TurnItem, { readonly type: "approval_request" }>,
) => [item.prompt, item.reason && `Reason: ${item.reason}`].filter(Boolean).join("\n");

const REQUEST_TITLES: Record<string, string> = {
  command: "Command approval",
  "file-read": "File read approval",
  "file-change": "File change approval",
  permission: "App permission approval",
  "mcp-elicitation": "App access approval",
  user_input: "Question",
  dynamic_tool_call: "Tool call",
  auth_refresh: "Sign-in needed",
};

/** `runtime-request.delivery.fail` leaves the turn item looked up here. */
const undeliveredRequests = ({
  runs,
  runtimeRequests,
  turnItems,
}: Pick<OrchestrationV2ThreadProjection, "runs" | "runtimeRequests" | "turnItems">) => {
  const runId = ThreadManagement.latestActiveRun({ runs })?.id;
  if (runId === undefined) return [];
  const failed = new Set<string>();
  for (const item of turnItems) {
    if (item.runId === runId) failed.add(item.id);
  }
  return runtimeRequests.filter((request) =>
    failed.has(`turn-item:runtime-request-delivery-failure:${request.id}`),
  );
};

const problemOf = (
  run: OrchestrationV2Run,
  turnItems: ReadonlyArray<OrchestrationV2TurnItem>,
): string | null => {
  if (run.status !== "failed") return null;
  const last = turnItems.findLast((item) => item.type === "error" && item.runId === run.id);
  return last?.type === "error" ? sanitizeWireProviderFailure(last.failure).message : null;
};

const pendingRequestView = (
  request: OrchestrationV2RuntimeRequest,
  item: OrchestrationV2TurnItem | undefined,
): NablaThreadPendingRequest => {
  const title =
    item?.type === "user_input_request"
      ? (item.questions[0]?.header ?? REQUEST_TITLES.user_input!)
      : (item?.title ?? REQUEST_TITLES[request.kind] ?? request.kind);
  const detail =
    item?.type === "approval_request"
      ? approvalDetail(item)
      : item?.type === "user_input_request"
        ? item.questions.map((question) => question.question).join("\n")
        : "";
  const answer = answerKindOf(request);
  return {
    requestId: request.id,
    runId: item?.runId ?? null,
    kind: request.kind,
    status: request.status === "pending" ? "pending" : "undelivered",
    title,
    ...(item?.type === "approval_request" && item.appName?.trim()
      ? { appName: item.appName.trim() }
      : {}),
    detail: cutCodePoints(detail, NABLA_THREAD_REQUEST_DETAIL_MAX).truncated
      ? `${cutCodePoints(detail, NABLA_THREAD_REQUEST_DETAIL_MAX - 1).text}…`
      : detail,
    createdAt: DateTime.formatIso(request.createdAt),
    answer,
    questions:
      answer === "questions" &&
      item?.type === "user_input_request" &&
      !item.questions.some(({ options }) => options.some(({ preview }) => preview))
        ? item.questions.map(({ id, header, question, multiSelect, options }) => ({
            id,
            header,
            question,
            multiSelect: multiSelect ?? false,
            options: options.map(({ label, description, value }) => ({
              value: value ?? label,
              label,
              description,
            })),
          }))
        : [],
  };
};

const requestViewFor = (items: ReadonlyArray<OrchestrationV2TurnItem>) => {
  const byRequest = new Map<RuntimeRequestId, OrchestrationV2TurnItem>();
  for (const item of items) {
    if (
      (item.type === "approval_request" || item.type === "user_input_request") &&
      !byRequest.has(item.requestId)
    ) {
      byRequest.set(item.requestId, item);
    }
  }
  return (request: OrchestrationV2RuntimeRequest) =>
    pendingRequestView(request, byRequest.get(request.id));
};

const oldestFirst = (requests: ReadonlyArray<NablaThreadPendingRequest>) =>
  requests.toSorted((left, right) =>
    left.createdAt < right.createdAt ? -1 : left.createdAt > right.createdAt ? 1 : 0,
  );

/** The latest message, run start or run end of a thread, else when it was made. */
const lastActivityOf = (shell: OrchestrationV2ThreadShell) =>
  [
    shell.latestVisibleMessage?.updatedAt,
    shell.latestUserMessageAt,
    shell.latestRunStartedAt,
    shell.latestRunCompletedAt,
    shell.activityRunStartedAt,
  ].reduce<DateTime.Utc>(
    (latest, value) =>
      value != null && DateTime.toEpochMillis(value) > DateTime.toEpochMillis(latest)
        ? value
        : latest,
    shell.createdAt,
  );

/** As the status batch reads a thread: awaited background work keeps a finished turn waiting. */
const shellStatus = (shell: OrchestrationV2ThreadShell): NablaThreadStatus =>
  shell.activeRunId === null &&
  shell.status !== "failed" &&
  backgroundWorkHoldsCompletion(shell.pendingBackgroundTasks ?? [])
    ? "waiting"
    : shell.status;

/** A `waiting` run closes its checkpoint or background work; only a pending request asks a person. */
const WORKING_STATUSES: ReadonlySet<NablaThreadStatus> = new Set([
  "preparing",
  "queued",
  "starting",
  "running",
  "waiting",
]);

/** The newest activity first, then the thread id, so a page reads the same on every call. */
const byActivity = (
  left: { readonly row: NablaThreadShellRow; readonly at: number },
  right: { readonly row: NablaThreadShellRow; readonly at: number },
) =>
  right.at - left.at ||
  (left.row.threadId < right.row.threadId ? -1 : left.row.threadId > right.row.threadId ? 1 : 0);

// 헤드리스 조회에는 현재 브라우저의 도구 목록이 없다. 엔진에도 없는 저장 툴만
// 미노출로 확정하고, 등록된 툴은 검색 전이거나 호출에 실패해도 대체하지 않는다.
const registeredTools = new Set(Object.keys(NablaToolkit.tools));

/** The run's last assistant message: its turn item order, the message record's full text. */
const finalTextOf = (
  run: OrchestrationV2Run,
  items: ReadonlyArray<OrchestrationV2TurnItem>,
  messages: ReadonlyArray<OrchestrationV2ConversationMessage>,
) => {
  const byId = new Map(messages.map((message) => [message.id, message]));
  const fromItems = items
    .filter(
      (item): item is Extract<OrchestrationV2TurnItem, { readonly type: "assistant_message" }> =>
        item.runId === run.id && item.type === "assistant_message",
    )
    .toSorted((left, right) => right.ordinal - left.ordinal)
    .map((item) => byId.get(item.messageId)?.text ?? item.text)
    .find((text) => text.trim().length > 0);
  const text =
    fromItems ??
    messages
      .filter(
        (message) =>
          message.role === "assistant" &&
          message.runId === run.id &&
          message.text.trim().length > 0,
      )
      .toSorted(
        (left, right) =>
          DateTime.toEpochMillis(right.updatedAt) - DateTime.toEpochMillis(left.updatedAt),
      )[0]?.text;
  return text === undefined
    ? { finalText: null, finalTextTruncated: false }
    : (({ text: cut, truncated }) => ({ finalText: cut, finalTextTruncated: truncated }))(
        cutCodePoints(text, NABLA_THREAD_FINAL_TEXT_MAX),
      );
};

const make = Effect.gen(function* () {
  const threads = yield* ThreadManagement.ThreadManagementService;
  const projections = yield* ProjectionStore.ProjectionStoreV2;
  const recovery = yield* ProviderRuntimeRecovery.ProviderRuntimeRecoveryService;
  const launches = yield* ThreadLaunch.ThreadLaunchService;
  const orchestratorMcp = yield* OrchestratorMcp.OrchestratorMcpService;
  const projects = yield* ProjectService.ProjectService;
  const providerRegistry = yield* ProviderRegistry.ProviderRegistry;
  const settingsService = yield* ServerSettings.ServerSettingsService;
  const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const taskThreads = yield* NablaTaskThreads.NablaTaskThreads;
  const receipts = yield* CommandReceiptStore.CommandReceiptStoreV2;
  const environment = yield* ServerEnvironment.ServerEnvironmentIdentity;
  const managedFolders = yield* ManagedProjectFolders.ManagedProjectFolders;
  const git = yield* GitVcsDriver.GitVcsDriver;
  const gitWorkflow = yield* GitWorkflow.GitWorkflowService;
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const windows = (yield* HostProcess.Platform) === "win32";
  // The id the health route reports (interface 6), so Nabla knows which start answered.
  const engineInstance = Option.match(yield* Effect.serviceOption(NablaConfig.NablaConfig), {
    onNone: () => null,
    onSome: (config) => config.engineInstance ?? null,
  });
  // What the thread intake reads, as the WebSocket dispatch hands it.
  const intake = yield* Effect.context<
    | ThreadManagement.ThreadManagementService
    | ThreadLaunch.ThreadLaunchService
    | FileSystem.FileSystem
    | ServerConfig.ServerConfig
    | ServerSettings.ServerSettingsService
    | DocumentText.DocumentText
  >();
  const uploads = yield* Effect.context<
    | ServerConfig.ServerConfig
    | AssetSigner.AssetSigner
    | SecureRandom.SecureRandom
    | FileSystem.FileSystem
    | Path.Path
    | DocumentText.DocumentText
  >();

  const scope = Effect.gen(function* () {
    return {
      environmentId: yield* environment.getEnvironmentId,
      capabilities: new Set(["orchestration" as const]),
      issuedAt: yield* Clock.currentTimeMillis,
      requestNamespace: NABLA_CLIENT.sessionId,
      thread: undefined,
      client: NABLA_CLIENT,
    } satisfies McpInvocationScope;
  });

  const agentMap = Effect.map(
    directory.snapshot,
    ({ agents }) =>
      new Map<string, NablaEngineAgent>(
        agents
          .flatMap(NablaAgentDirectory.agentInstances)
          .map((agent) => [agent.instanceId, agent]),
      ),
  );

  const targetContext = Effect.gen(function* () {
    const [providers, settings, snapshot] = yield* Effect.all([
      providerRegistry.getProviders,
      settingsService.getSettings.pipe(Effect.mapError(engineError)),
      directory.snapshot,
    ]);
    return { providers, settings, agents: snapshot.agents, windows } satisfies TargetContext;
  });

  const liveShell = Effect.fn("NablaThreadApi.liveShell")(function* (threadId: ThreadId) {
    const shell = yield* threads.getThreadShell(threadId).pipe(Effect.mapError(engineError));
    if (shell === null || shell.deletedAt !== null) return yield* threadNotFound(threadId);
    return shell;
  });

  /**
   * True when this command was accepted before, so the call replays it. A command id the engine
   * used for another kind of command or another thread is refused, never replayed.
   */
  const acceptedBefore = Effect.fn("NablaThreadApi.acceptedBefore")(function* (
    commandId: CommandId,
    threadId: ThreadId,
    commandType: string,
  ) {
    const receipt = yield* receipts.getByCommandId(commandId).pipe(Effect.mapError(engineError));
    if (Option.isNone(receipt)) return false;
    if (receipt.value.threadId !== threadId || receipt.value.commandType !== commandType) {
      return yield* commandReused(commandId);
    }
    if (receipt.value.status === "rejected") {
      return yield* refuse(
        409,
        "command_rejected",
        receipt.value.error ?? "The engine refused this command before.",
      );
    }
    return true;
  });

  const folderName = (folder: string) => path.basename(folder) || folder;

  /**
   * Gives a project the name Nabla's Workspace shows, while it still carries only its folder's
   * name: a title a person set is never replaced. A failed rename leaves the folder's name.
   */
  const adoptProjectTitle = Effect.fn("NablaThreadApi.adoptProjectTitle")(function* (
    project: { readonly id: ProjectId; readonly title: string; readonly workspaceRoot: string },
    projectTitle: string | undefined,
    commandId: CommandId,
  ) {
    if (projectTitle === undefined || project.title === projectTitle) return;
    // The folder's name, or its whole path, is the engine's own fallback, never a person's choice.
    const folder = project.workspaceRoot;
    if (project.title !== folderName(folder) && project.title !== folder) return;
    yield* projects
      .update({
        commandId: CommandId.make(`${commandId}:project-title`),
        projectId: project.id,
        title: projectTitle,
      })
      .pipe(
        Effect.catch((error) =>
          Effect.logWarning("Could not give a project the name Nabla shows for it.", {
            projectId: project.id,
            error: error.message,
          }),
        ),
      );
  });

  /**
   * Whether a new checkout of the folder's branch starts from its remote, as the composer's does:
   * the setting is on, the remote answered in time, and it has every commit the branch has. A
   * branch with commits of its own stays the base, so no agent works on a copy that lacks them.
   */
  const startsFromRemote = Effect.fn("NablaThreadApi.startsFromRemote")(
    function* (projectId: ProjectId, folder: string, branch: string) {
      const settings = yield* settingsService.getSettings;
      if (!resolveProjectSettings(settings, projectId).settings.newWorktreesStartFromOrigin) {
        return false;
      }
      const base = yield* gitWorkflow.fetchWorktreeBaseCommit({ cwd: folder, refName: branch });
      if (base === null) return false;
      const { exitCode } = yield* git.execute({
        operation: "NablaThreadApi.startsFromRemote",
        cwd: folder,
        args: ["merge-base", "--is-ancestor", "HEAD", base.commitSha],
        allowNonZeroExit: true,
      });
      return exitCode === 0;
    },
    Effect.timeout(REMOTE_BASE_WAIT),
    Effect.orElseSucceed(() => false),
  );

  const resolveWorkspace = Effect.fn("NablaThreadApi.resolveWorkspace")(function* (
    workspace: NablaThreadWorkspace,
    strategy: NablaThreadWorkspaceStrategy,
    commandId: CommandId,
    projectTitle: string | undefined,
  ) {
    if ("scratch" in workspace) {
      const scratch = yield* managedFolders.ensureScratchProject.pipe(
        Effect.mapError((error) => refuse(422, "workspace_unusable", error.message)),
      );
      // Scratch has no repository; every thread works in its one shared folder.
      return {
        projectId: scratch.projectId,
        strategy: { type: "root" } as ThreadLaunch.ThreadLaunchWorkspaceStrategy,
      };
    }
    const folder = workspace.path;
    const unusable = (message: string) => refuse(422, "workspace_unusable", message);
    if (!path.isAbsolute(folder)) {
      return yield* unusable(`The workspace ${folder} is not an absolute path.`);
    }
    const info = yield* fileSystem.stat(folder).pipe(Effect.option);
    if (Option.isNone(info) || info.value.type !== "Directory") {
      return yield* unusable(`The folder ${folder} does not exist.`);
    }
    const real = (candidate: string) =>
      fileSystem.realPath(candidate).pipe(Effect.orElseSucceed(() => candidate));
    const located = yield* Effect.gen(function* () {
      const root = yield* projects.getByWorkspaceRoot(folder);
      if (Option.isSome(root)) return { project: root.value, worktreePath: null };
      // A linked worktree of a project's repository works there, not as a project of its own.
      const worktrees = yield* git
        .listWorktreePaths(folder)
        .pipe(Effect.orElseSucceed((): ReadonlyArray<string> => []));
      const [main, ...linked] = worktrees;
      const self = yield* real(folder);
      if (main !== undefined && (yield* real(main)) !== self) {
        const isLinked = (yield* Effect.forEach(linked, real)).includes(self);
        const mainProject = isLinked ? yield* projects.getByWorkspaceRoot(main) : Option.none();
        if (Option.isSome(mainProject)) return { project: mainProject.value, worktreePath: folder };
      }
      // A refused worktree launch would leave the folder behind as a project.
      if (
        strategy === "worktree" &&
        (yield* gitWorkflow.repositoryRoot(folder).pipe(Effect.orElseSucceed(() => null))) === null
      ) {
        return yield* unusable(
          `The folder ${folder} is not in a Git repository, so it has no branch to check out. No thread was created.`,
        );
      }
      const projectCommandId = CommandId.make(`${commandId}:project`);
      const created = yield* projects
        .bootstrap({
          commandId: projectCommandId,
          projectId: ProjectId.make(projectCommandId),
          title: projectTitle ?? folderName(folder),
          workspaceRoot: folder,
        })
        .pipe(
          Effect.map(({ project }) => Option.some(project)),
          // Another call registered the folder meanwhile.
          Effect.catchTags({ ProjectConflictError: () => projects.getByWorkspaceRoot(folder) }),
        );
      if (Option.isNone(created)) {
        return yield* unusable(`The folder ${folder} could not be added as a project.`);
      }
      return { project: created.value, worktreePath: null };
    }).pipe(
      Effect.catchTags({
        ProjectOperationError: (error) => Effect.fail(engineError(error)),
        ProjectInvalidError: (error) => Effect.fail(unusable(error.message)),
        ProjectNotFoundError: (error) => Effect.fail(unusable(error.message)),
        ProjectNotEmptyError: (error) => Effect.fail(unusable(error.message)),
      }),
    );
    yield* adoptProjectTitle(located.project, projectTitle, commandId);
    if (strategy === "worktree") {
      // A new checkout from the folder's current branch; the person's working tree stays as is.
      // Without one, its own commit: the launch reads `HEAD` in the project root, which a
      // linked worktree does not share.
      const branch = yield* gitWorkflow
        .currentBranch(folder)
        .pipe(Effect.orElseSucceed(() => null));
      const baseRef =
        branch ??
        (yield* git.resolveCommit({ cwd: folder, revision: "HEAD" }).pipe(
          Effect.map(({ commitSha }) => commitSha),
          Effect.orElseSucceed(() => "HEAD"),
        ));
      return {
        projectId: located.project.id,
        strategy: {
          type: "worktree",
          baseRef,
          startFromOrigin:
            branch !== null && (yield* startsFromRemote(located.project.id, folder, branch)),
        } as ThreadLaunch.ThreadLaunchWorkspaceStrategy,
      };
    }
    return {
      projectId: located.project.id,
      strategy: (located.worktreePath === null
        ? { type: "root" }
        : {
            type: "existing_worktree",
            worktreePath: located.worktreePath,
          }) as ThreadLaunch.ThreadLaunchWorkspaceStrategy,
    };
  });

  /**
   * A thread that carries a delegated task's words is marked before they reach it, so none of its
   * sessions holds more than the nabla_* tools and other agents' MCP calls leave it alone. A thread
   * that cannot be marked never gets them.
   */
  const markTaskThread = (threadId: ThreadId) =>
    taskThreads.mark(threadId).pipe(Effect.mapError(engineError));

  const launch = (input: ThreadLaunch.ThreadLaunchInput) =>
    ThreadMessageIntake.launchThread(input).pipe(
      Effect.provide(intake),
      Effect.mapError(failureFor(input.commandId)),
    );

  const latestStatus = (runs: ReadonlyArray<OrchestrationV2Run>) => {
    const projection = { runs };
    return (
      ThreadManagement.latestActiveRun(projection)?.status ??
      ThreadManagement.latestRun(projection)?.status ??
      "idle"
    );
  };

  /** `engine_thread_send`'s rule: a recipient never runs above its sender. */
  const checkNotAboveSender = (
    target: Pick<OrchestrationV2ThreadShell, "runtimeMode" | "interactionMode">,
    limits: Pick<OrchestrationV2ThreadShell, "runtimeMode" | "interactionMode">,
  ) =>
    isRuntimeModeAbove(target.runtimeMode, limits.runtimeMode) ||
    interactionModeRank(target.interactionMode) > interactionModeRank(limits.interactionMode)
      ? refuse(
          409,
          "thread_above_sender",
          `This thread runs in ${target.runtimeMode}/${target.interactionMode}, above its sender's ${limits.runtimeMode}/${limits.interactionMode}.`,
        )
      : Effect.void;

  const linkedSenderOf = (from: NablaThreadOutsideAgent) => ({
    environmentId: EnvironmentId.make(NABLA_NETWORK_ENVIRONMENT_ID),
    threadId: ThreadId.make(from.address),
    title: from.name,
  });

  /** The thread's first message: the caller's own, or the words of an agent that opens it. */
  const firstMessage = (
    message: NonNullable<NablaThreadCreateRequest["message"]>,
  ): ThreadLaunch.ThreadLaunchInitialMessage =>
    "from" in message
      ? {
          messageId: MessageId.make(message.messageId),
          text: nablaNetworkMessageText({
            from: message.from.address,
            id: message.networkMessageId,
            words: message.words,
          }),
          attachments: [],
          linkedSender: linkedSenderOf(message.from),
          writtenBy: PROVENANCE.agent,
        }
      : {
          messageId: MessageId.make(message.messageId),
          text: message.text,
          attachments: message.attachments ?? [],
          ...(message.routine === undefined
            ? {}
            : { scheduledTaskId: nablaRoutineTaskId(message.routine.id) }),
        };

  const create: NablaThreadApi["Service"]["create"] = Effect.fn("NablaThreadApi.create")(
    function* (request) {
      if (request.message !== null && "text" in request.message) {
        yield* checkRoutineSender(request.sender, request.message.routine);
      }
      const commandId = CommandId.make(request.commandId);
      const threadId = ThreadId.make(request.threadId);
      const provenance = PROVENANCE[request.sender];
      const initialMessage = request.message === null ? undefined : firstMessage(request.message);
      let replaying = yield* acceptedBefore(commandId, threadId, "thread.create");
      const existing = replaying
        ? null
        : yield* threads.getThreadShell(threadId).pipe(Effect.mapError(engineError));
      if (existing !== null) {
        // The first call with this command may have committed since its receipt was read.
        replaying = yield* acceptedBefore(commandId, threadId, "thread.create");
        if (!replaying) {
          return yield* refuse(409, "thread_exists", "A thread with this id already exists.");
        }
      }
      let input: ThreadLaunch.ThreadLaunchInput;
      if (replaying) {
        // A retry replays what was accepted; the checks a new launch needs no longer apply.
        const shell = yield* liveShell(threadId);
        input = {
          commandId,
          threadId,
          projectId: shell.projectId,
          title: shell.title,
          modelSelection: shell.modelSelection,
          runtimeMode: shell.runtimeMode,
          interactionMode: shell.interactionMode,
          workspaceStrategy: { type: "root" },
          ...(initialMessage === undefined ? {} : { initialMessage }),
          ...provenance,
        };
      } else {
        const target =
          "destination" in request.target ? request.target.destination : request.target;
        const resolved = resolveTarget(target, yield* targetContext);
        if (resolved._tag === "refused") {
          if ("destination" in request.target) {
            return yield* refuse(
              409,
              "account_changed",
              "The account changed. Select an agent again.",
            );
          }
          return yield* resolved.error;
        }
        const ceiling = resolved.agent?.runtimeModeCeiling ?? undefined;
        // Never lowered: the person approved this mode, so the thread runs in it or not at all.
        if (isRuntimeModeAbove(request.runtimeMode, ceiling)) {
          return yield* refuse(
            400,
            "runtime_mode_above_ceiling",
            `${resolved.agent === null ? resolved.provider.instanceId : agentName(resolved.agent)} runs at most in ${ceiling}.`,
            ceiling,
          );
        }
        const supported = resolved.provider.supportedRuntimeModes;
        if (supported !== undefined && !supported.includes(request.runtimeMode)) {
          return yield* refuse(
            400,
            "runtime_mode_unsupported",
            `${resolved.provider.instanceId} does not run in ${request.runtimeMode}.`,
          );
        }
        if (request.message !== null && "from" in request.message) {
          yield* checkNotAboveSender(request, request.message.from);
        }
        const modelSelection = yield* resolveSelection(resolved, request);
        const workspace = yield* resolveWorkspace(
          request.workspace,
          request.workspaceStrategy,
          commandId,
          projectTitleOf(request.projectTitle),
        );
        // A base that starts from its remote was fetched just now.
        if (workspace.strategy.type === "worktree" && workspace.strategy.startFromOrigin !== true) {
          const strategy = workspace.strategy;
          yield* launches
            .checkWorktreeBase({
              commandId,
              projectId: workspace.projectId,
              workspaceStrategy: strategy,
            })
            .pipe(
              Effect.mapError((error) =>
                refuse(422, "workspace_unusable", `${error.message} No thread was created.`),
              ),
            );
        }
        input = {
          commandId,
          threadId,
          projectId: workspace.projectId,
          title: request.title,
          ...(request.generateTitle === true && initialMessage !== undefined
            ? { generateTitle: true }
            : {}),
          modelSelection,
          runtimeMode: request.runtimeMode,
          interactionMode: request.interactionMode,
          workspaceStrategy: workspace.strategy,
          ...(initialMessage === undefined ? {} : { initialMessage }),
          ...provenance,
        };
      }
      if (request.sender === "nabla") yield* markTaskThread(threadId);
      if (!replaying && "destination" in request.target) {
        const { destination, rosterId, accountVersion } = request.target;
        const changed = refuse(
          409,
          "account_changed",
          "The account changed. Select an agent again.",
        );
        // 폴더 준비 중 계정이 바뀔 수 있다. 등록 캐시와 제어면의 최신 목록이 모두 같은 계정이어야 한다.
        const live = yield* controlPlane.listAgents().pipe(Effect.mapError(() => changed));
        const current = resolveTarget(destination, yield* targetContext);
        const row = ("agentId" in destination ? live.agents : live.installed).find(
          (item) => item.agentId === rosterId,
        );
        if (
          current._tag === "refused" ||
          current.provider.instanceId !== input.modelSelection.instanceId ||
          row?.instanceId !== input.modelSelection.instanceId ||
          row.refusal !== null ||
          row.accountVersion !== accountVersion ||
          (current.agent !== null &&
            (current.agent.agentId !== rosterId ||
              current.agent.accountVersion !== accountVersion ||
              current.agent.baseDriver !== current.provider.driver))
        ) {
          return yield* changed;
        }
      }
      const result = yield* launch(input);
      const thread = result.projection.thread;
      const run =
        initialMessage === undefined
          ? undefined
          : result.projection.runs.find(
              (candidate) => candidate.userMessageId === initialMessage.messageId,
            );
      return {
        threadId: thread.id,
        projectId: thread.projectId,
        ...nablaProfile((yield* agentMap).get(thread.modelSelection.instanceId)),
        instanceId: thread.modelSelection.instanceId,
        model: thread.modelSelection.model,
        runtimeMode: thread.runtimeMode,
        interactionMode: thread.interactionMode,
        runId: run?.id ?? null,
        status: run?.status ?? latestStatus(result.projection.runs),
        replayed: result.resumed,
      } satisfies NablaThreadCreateResponse;
    },
  );

  /**
   * Who an agent's message is from, once it may act in `target`: `engine_thread_send`'s rule, a
   * recipient never runs above its sender. An answer is let through, because the recipient asked.
   */
  const agentSender = Effect.fn("NablaThreadApi.agentSender")(function* (
    target: OrchestrationV2ThreadShell,
    { from, answer }: NablaThreadAgentSendRequest,
  ) {
    if (!isListedThreadLineage(target.lineage) || (yield* taskThreads.isTaskThread(target.id))) {
      return yield* refuse(
        409,
        "thread_reserved",
        "This thread takes no messages from other agents.",
      );
    }
    let limits: Pick<OrchestrationV2ThreadShell, "runtimeMode" | "interactionMode">;
    if ("threadId" in from) {
      const senderId = ThreadId.make(from.threadId);
      if (senderId === target.id) {
        return yield* refuse(400, "invalid_request", "A thread cannot send itself a message.");
      }
      const sender = yield* threads.getThreadShell(senderId).pipe(Effect.mapError(engineError));
      // A connection steers its delegated task, so that thread starts no other one.
      if (
        sender === null ||
        sender.deletedAt !== null ||
        (yield* taskThreads.isTaskThread(senderId))
      ) {
        return yield* refuse(
          409,
          "sender_unavailable",
          "The sending thread cannot start work in another one.",
        );
      }
      limits = sender;
    } else {
      limits = from;
    }
    if (answer !== true) yield* checkNotAboveSender(target, limits);
    return "threadId" in from
      ? { senderThreadId: ThreadId.make(from.threadId) }
      : { linkedSender: linkedSenderOf(from) };
  });

  /** `sendToThread` carries no notice, so a run's result goes in as the engine's own wakes do. */
  const sendRunResult = Effect.fn("NablaThreadApi.sendRunResult")(function* (
    threadId: ThreadId,
    request: NablaThreadRunSendRequest,
  ) {
    const commandId = CommandId.make(request.commandId);
    const messageId = MessageId.make(request.messageId);
    if (request.text.trim().length === 0) {
      return yield* refuse(400, "invalid_request", "A run's result needs text.");
    }
    const accepted = yield* acceptedBefore(commandId, threadId, "message.dispatch");
    const shell = yield* liveShell(threadId);
    if (!accepted && shell.archivedAt !== null) {
      return yield* refuse(409, "thread_archived", `Thread ${threadId} is archived.`);
    }
    yield* ThreadMessageIntake.dispatchCommand({
      type: "message.dispatch",
      commandId,
      threadId,
      messageId,
      text: request.text,
      attachments: [],
      notification: { source: { kind: "background_task" }, ...request.notice },
      dispatchMode: { type: "queue_after_active" },
      ...PROVENANCE.run,
    }).pipe(Effect.provide(intake), Effect.mapError(failureFor(commandId)));
    const { runs } = yield* threads
      .getThreadRecords(threadId, ["runs"])
      .pipe(Effect.mapError(engineError));
    const run = runs.find((candidate) => candidate.userMessageId === messageId);
    if (run === undefined) return yield* engineError(`No run took message ${messageId}.`);
    return {
      messageId,
      runId: run.id,
      status: run.status,
      delivery: run.status === "queued" ? "queued" : "started",
      replayed: accepted,
    } satisfies NablaThreadSendResponse;
  });

  const send: NablaThreadApi["Service"]["send"] = Effect.fn("NablaThreadApi.send")(
    function* (rawThreadId, request) {
      if (request.sender === "run") {
        return yield* sendRunResult(ThreadId.make(rawThreadId), request);
      }
      const commandId = CommandId.make(request.commandId);
      const threadId = ThreadId.make(rawThreadId);
      const attachments = request.sender === "agent" ? [] : (request.attachments ?? []);
      const routine = request.sender === "agent" ? undefined : request.routine;
      if (request.text.trim().length === 0 && attachments.length === 0) {
        return yield* refuse(400, "invalid_request", "A message needs text or an attachment.");
      }
      if (request.sender !== "agent") yield* checkRoutineSender(request.sender, routine);
      const accepted = yield* acceptedBefore(commandId, threadId, "message.dispatch");
      const shell = yield* liveShell(threadId);
      // A replay answers as the first call did, whatever became of the sender since.
      const sender =
        request.sender === "agent" && !accepted ? yield* agentSender(shell, request) : {};
      if (request.sender === "nabla") yield* markTaskThread(threadId);
      const result = yield* ThreadMessageIntake.sendToThread({
        projectId: shell.projectId,
        commandId,
        threadId,
        messageId: MessageId.make(request.messageId),
        text:
          request.sender === "agent"
            ? nablaNetworkMessageText({
                from:
                  "threadId" in request.from
                    ? `thread:${request.from.threadId}`
                    : request.from.address,
                id: request.networkMessageId,
                inReplyTo: request.inReplyTo,
                words: request.text,
              })
            : request.text,
        attachments,
        mode: request.mode,
        ...(routine === undefined
          ? {}
          : {
              scheduledTaskId: nablaRoutineTaskId(routine.id),
              freshContext: routine.freshSession === true,
            }),
        ...sender,
        ...PROVENANCE[request.sender],
      }).pipe(Effect.provide(intake), Effect.mapError(failureFor(commandId)));
      return {
        messageId: result.message.id,
        runId: result.run.id,
        status: result.run.status,
        delivery: result.delivery,
        replayed: result.dispatch.replayed === true,
      } satisfies NablaThreadSendResponse;
    },
  );

  /**
   * What waits for a person in work these threads gave to other agents, by the thread that gave it.
   * The member's own thread asks, and nobody looks there: a Routine that leads a team would stand
   * still without a word (Nabla D823).
   */
  const delegatedRequests = Effect.fn("NablaThreadApi.delegatedRequests")(function* (
    threadIds: ReadonlyArray<ThreadId>,
  ) {
    const rows = yield* projections
      .getDelegatedRequests({ threadIds })
      .pipe(Effect.mapError(engineError));
    const agents = yield* agentMap;
    const byOwner = new Map<ThreadId, Array<NablaThreadPendingRequest>>();
    for (const row of rows) {
      const waiting = byOwner.get(row.ownerThreadId) ?? [];
      waiting.push({
        ...pendingRequestView(row.request, row.item),
        member: {
          instanceId: row.providerInstanceId,
          name: agents.get(row.providerInstanceId)?.name ?? null,
        },
      });
      byOwner.set(row.ownerThreadId, waiting);
    }
    return byOwner;
  });

  const read: NablaThreadApi["Service"]["read"] = Effect.fn("NablaThreadApi.read")(
    function* (rawThreadId, query) {
      const threadId = ThreadId.make(rawThreadId);
      const proposals = new Map<number, ReturnType<typeof nablaCapabilityTurnOf>>();
      const page = yield* orchestratorMcp
        .readThread(
          yield* scope,
          {
            threadId,
            view: query.view,
            limit: query.limit,
            maxCharsPerItem: query.maxCharsPerItem,
            runLimit: query.runLimit,
            ...(query.afterPosition === undefined ? {} : { afterPosition: query.afterPosition }),
          },
          (position, item) => {
            const proposal = nablaCapabilityTurnOf(item, registeredTools);
            if (proposal.capabilityCards) proposals.set(position, proposal);
          },
        )
        .pipe(Effect.mapError(mcpRefusal));
      const records = yield* threads
        .getThreadRecords(threadId, ["runs", "runtimeRequests", "turnItems"], {
          turnItemTypes: ["error"],
        })
        .pipe(Effect.mapError(engineError));
      const runs = records.runs
        .toSorted((left, right) => right.ordinal - left.ordinal)
        .slice(0, query.runLimit);
      const runIds = runs.map((run) => run.id);
      const answers =
        runIds.length === 0
          ? { messages: [], turnItems: [] }
          : yield* threads
              .getThreadRecords(threadId, ["messages", "turnItems"], {
                messageRoles: ["user", "assistant"],
                messageRunIds: runIds,
                turnItemRunIds: runIds,
                turnItemTypes: ["assistant_message"],
              })
              .pipe(Effect.mapError(engineError));
      const undelivered = undeliveredRequests(records);
      // Oldest first, as a person meets them.
      const pending = records.runtimeRequests
        .filter((request) => request.status === "pending")
        .toSorted(
          (left, right) =>
            DateTime.toEpochMillis(left.createdAt) - DateTime.toEpochMillis(right.createdAt) ||
            (left.id < right.id ? -1 : left.id > right.id ? 1 : 0),
        );
      const shown = [...pending, ...undelivered];
      const requestItems =
        shown.length === 0
          ? []
          : (yield* threads
              .getThreadRecords(threadId, ["turnItems"], {
                turnItemRequestIds: shown.map((request) => request.id),
                turnItemTypes: ["approval_request", "user_input_request"],
              })
              .pipe(Effect.mapError(engineError))).turnItems;
      const requestView = requestViewFor(requestItems);
      const delegated = (yield* delegatedRequests([threadId])).get(threadId) ?? [];
      const project = yield* projects
        .getById(page.thread.projectId)
        .pipe(Effect.orElseSucceed(() => Option.none()));
      const thread = page.thread;
      return {
        thread: {
          threadId: thread.threadId,
          projectId: thread.projectId,
          title: thread.title,
          workspacePath: thread.worktreePath ?? Option.getOrUndefined(project)?.workspaceRoot ?? "",
          ...nablaProfile((yield* agentMap).get(thread.providerInstanceId)),
          instanceId: thread.providerInstanceId,
          model: thread.model,
          effort: selectionEffort(records.thread.modelSelection),
          runtimeMode: thread.runtimeMode,
          interactionMode: thread.interactionMode,
          status: thread.status,
          latestRunId: thread.latestRunId ?? null,
          activeRunId: thread.activeRunId ?? null,
          pendingRequestCount: (thread.pendingRequestCount ?? 0) + delegated.length,
          archived: thread.archived ?? false,
          updatedAt: thread.updatedAt,
        },
        runs: runs.map((run): NablaThreadRun => ({
          runId: run.id,
          ordinal: run.ordinal,
          status: run.status,
          userMessageId: run.userMessageId,
          createdBy:
            answers.messages.find((message) => message.id === run.userMessageId)?.createdBy ?? null,
          startedAt: isoOrNull(run.startedAt),
          completedAt: isoOrNull(run.completedAt),
          ...finalTextOf(run, answers.turnItems, answers.messages),
          problem: problemOf(run, records.turnItems),
        })),
        items: page.items.map((item): NablaThreadItem => {
          return {
            ...proposals.get(item.position),
            position: item.position,
            runId: item.runId ?? null,
            messageId: item.messageId ?? null,
            type: item.type,
            createdBy: item.createdBy ?? null,
            creationSource: item.creationSource ?? null,
            status: item.status ?? "completed",
            text: item.text,
            textTruncated: item.textTruncated ?? false,
          };
        }),
        nextPosition:
          page.nextPosition ??
          (query.afterPosition !== undefined && query.afterPosition >= 0
            ? query.afterPosition
            : null),
        hasMore: page.hasMore,
        pendingRequests: oldestFirst([...pending.map(requestView), ...delegated]),
        undeliveredAnswers: undelivered.map(requestView),
      } satisfies NablaThreadView;
    },
  );

  const status: NablaThreadApi["Service"]["status"] = Effect.fn("NablaThreadApi.status")(
    function* (request) {
      const ids = [...new Set(request.threadIds)].map((id) => ThreadId.make(id));
      const rows = yield* projections
        .getThreadStatuses({ threadIds: ids, runLimit: STATUS_RUN_LIMIT })
        .pipe(Effect.mapError(engineError));
      const agents = yield* agentMap;
      const delegatedOf = yield* delegatedRequests(ids);
      const entries: Array<NablaThreadStatusEntry> = [];
      const missing: Array<string> = [];
      for (const threadId of ids) {
        const row = rows.get(threadId);
        if (row === undefined) {
          missing.push(threadId);
          continue;
        }
        const requestView = requestViewFor(row.requestItems);
        const delegated = delegatedOf.get(threadId) ?? [];
        entries.push({
          ...nablaProfile(agents.get(row.providerInstanceId)),
          threadId,
          status: row.status,
          latestRunId: row.latestRunId,
          activeRunId: row.activeRunId,
          pendingRequestCount: row.pendingRequestCount + delegated.length,
          undeliveredAnswerCount: row.undelivered.length,
          pendingRequests: oldestFirst([...row.pending.map(requestView), ...delegated]),
          undeliveredAnswers: row.undelivered.map(requestView),
          runs: row.runs,
        });
      }
      return {
        threads: entries,
        missing,
      } satisfies NablaThreadStatusResponse;
    },
  );

  const pendingCount = (threadId: ThreadId) =>
    Effect.all([
      threads.getThreadRecords(threadId, ["runtimeRequests"]).pipe(Effect.mapError(engineError)),
      delegatedRequests([threadId]),
    ]).pipe(
      Effect.map(
        ([{ runtimeRequests }, delegated]) =>
          runtimeRequests.filter((request) => request.status === "pending").length +
          (delegated.get(threadId)?.length ?? 0),
      ),
    );

  const wait: NablaThreadApi["Service"]["wait"] = Effect.fn("NablaThreadApi.wait")(
    function* (rawThreadId, query) {
      const threadId = ThreadId.make(rawThreadId);
      const result = yield* orchestratorMcp
        .waitForThread(yield* scope, {
          threadId,
          ...(query.runId === undefined ? {} : { runId: RunId.make(query.runId) }),
          timeoutMs: Math.min(NABLA_THREAD_WAIT_MAX_MS, Math.max(1, query.timeoutMs)),
        })
        .pipe(Effect.mapError(mcpRefusal));
      return {
        threadId: result.threadId,
        runId: result.runId,
        status: result.status,
        timedOut: result.timedOut,
        pendingRequestCount: yield* pendingCount(threadId),
      } satisfies NablaThreadWaitResponse;
    },
  );

  const interrupt: NablaThreadApi["Service"]["interrupt"] = Effect.fn("NablaThreadApi.interrupt")(
    function* (rawThreadId, request) {
      const commandId = CommandId.make(request.commandId);
      const threadId = ThreadId.make(rawThreadId);
      const stop = request.stop === true;
      const replaying = yield* acceptedBefore(
        commandId,
        threadId,
        stop ? "thread.stop" : "run.interrupt",
      );
      const shell = yield* liveShell(threadId);
      if (stop) {
        // A caller that names a run may end only that one. Another turn, such as a person's own,
        // may have begun since the caller looked.
        if (!replaying && request.runId !== undefined && shell.activeRunId !== request.runId) {
          return yield* refuse(
            409,
            "thread_not_interruptible",
            `Run ${request.runId} is not the one running.`,
          );
        }
        // The thread's Stop button: its running turn, its queue and every task it delegated.
        const stopped = yield* ThreadMessageIntake.dispatchCommand({
          type: "thread.stop",
          commandId,
          threadId,
          ...(request.reason === undefined ? {} : { reason: request.reason }),
        }).pipe(Effect.provide(intake), Effect.mapError(failureFor(commandId)));
        // The run this stop interrupted, from its own events, so a retry names the same run.
        const interrupted = stopped.storedEvents.find(
          ({ event }) =>
            (event.type === "run.updated" && event.payload.status === "interrupted") ||
            (event.type === "turn-item.updated" &&
              event.payload.type === "run_interrupt_request" &&
              event.payload.providerTurnId !== null),
        )?.event.runId;
        return {
          runId: interrupted ?? null,
          status: interrupted === undefined ? "no_active_run" : "interrupt_requested",
        } satisfies NablaThreadInterruptResponse;
      }
      const result = yield* threads
        .interruptThread({
          projectId: shell.projectId,
          commandId,
          threadId,
          ...(request.runId === undefined ? {} : { runId: RunId.make(request.runId) }),
          ...(request.reason === undefined ? {} : { reason: request.reason }),
        })
        .pipe(Effect.mapError(failureFor(commandId)));
      switch (result.type) {
        case "no_active_run":
          return { runId: null, status: "no_active_run" } satisfies NablaThreadInterruptResponse;
        case "already_terminal":
          return { runId: result.run.id, status: result.run.status };
        case "interrupt_requested":
          return { runId: result.run.id, status: "interrupt_requested" };
      }
    },
  );

  const answer: NablaThreadApi["Service"]["answer"] = Effect.fn("NablaThreadApi.answer")(
    function* (rawThreadId, rawRequestId, request) {
      const commandId = CommandId.make(request.commandId);
      const requestId = RuntimeRequestId.make(rawRequestId);
      const askedAt = ThreadId.make(rawThreadId);
      const [delegated] = yield* projections
        .getDelegatedRequests({ threadIds: [askedAt], requestId })
        .pipe(Effect.mapError(engineError));
      const threadId = delegated?.threadId ?? askedAt;
      const replaying = yield* acceptedBefore(commandId, threadId, "runtime-request.respond");
      yield* liveShell(threadId);
      const findRequest = threads.getThreadRecords(threadId, ["runtimeRequests"]).pipe(
        Effect.map(({ runtimeRequests }) =>
          runtimeRequests.find((candidate) => candidate.id === requestId),
        ),
        Effect.mapError(engineError),
      );
      const runtimeRequest = yield* findRequest;
      if (runtimeRequest === undefined) {
        return yield* refuse(
          404,
          "request_not_found",
          `Thread ${threadId} has no request ${requestId}.`,
        );
      }
      if (replaying) return { requestId, status: runtimeRequest.status };
      // Whoever answers first wins; the engine's own screen may have answered already.
      if (runtimeRequest.status !== "pending") {
        return yield* refuse(409, "request_not_pending", "This request is no longer waiting.");
      }
      const kind = answerKindOf(runtimeRequest);
      if (kind === "none") {
        return yield* refuse(
          409,
          "request_not_answerable",
          "This request can only be answered in the chat.",
        );
      }
      if (kind === "approve" && (request.decision === undefined || request.answers !== undefined)) {
        return yield* refuse(
          400,
          "invalid_request",
          "An approval takes a decision and no answers.",
        );
      }
      if (
        kind === "questions" &&
        (request.answers === undefined || request.decision !== undefined)
      ) {
        return yield* refuse(400, "invalid_request", "A question takes answers and no decision.");
      }
      // Only a live approval that asks for it takes a note, and only with a decline.
      if (
        request.feedback !== undefined &&
        (request.decision !== "decline" ||
          runtimeRequest.responseCapability.type !== "live" ||
          runtimeRequest.responseCapability.supportsFeedback !== true ||
          request.feedback.trim().length === 0)
      ) {
        return yield* refuse(
          400,
          "invalid_request",
          "Feedback goes only with a decline, on an approval that takes it.",
        );
      }
      const dispatched = yield* ThreadMessageIntake.dispatchCommand({
        type: "runtime-request.respond",
        commandId,
        threadId,
        requestId,
        ...(request.decision === undefined ? {} : { decision: request.decision }),
        ...(request.feedback === undefined ? {} : { feedback: request.feedback }),
        ...(request.answers === undefined ? {} : { answers: request.answers }),
      }).pipe(Effect.provide(intake), Effect.result);
      if (dispatched._tag === "Failure") {
        // The engine's own screen can answer between the check above and this dispatch.
        const now = yield* findRequest;
        return yield* now !== undefined && now.status !== "pending"
          ? refuse(409, "request_not_pending", "This request is no longer waiting.")
          : failureFor(commandId)(dispatched.failure);
      }
      const answered = yield* findRequest;
      return { requestId, status: answered?.status ?? "resolved" };
    },
  );

  const upload: NablaThreadApi["Service"]["upload"] = Effect.fn("NablaThreadApi.upload")(
    function* (file) {
      const type = (
        PROVIDER_SEND_TURN_SUPPORTED_IMAGE_MIME_TYPES as ReadonlyArray<string>
      ).includes(file.mimeType)
        ? "image"
        : "file";
      const unusable = (message: string) => refuse(400, "attachment_unusable", message);
      const input = yield* decodeUploadInput({
        type,
        name: file.name,
        mimeType: file.mimeType,
        sizeBytes: file.bytes.byteLength,
      }).pipe(Effect.mapError((error) => unusable(error.message)));
      const stored = yield* Effect.gen(function* () {
        const issued = yield* AttachmentUpload.issueAttachmentUploadUrl(input);
        const token = issued.relativeUrl.slice(
          AttachmentUpload.ATTACHMENT_UPLOAD_ROUTE_PREFIX.length + 1,
        );
        const claims = yield* AttachmentUpload.validateAttachmentUploadToken(token);
        if (claims === null) return yield* engineError("The upload was not signed.");
        const result = yield* AttachmentUpload.storeAttachmentUpload(claims, file.bytes);
        if (!result.ok) {
          return yield* result.status >= 500 ? engineError(result.detail) : unusable(result.detail);
        }
        return claims;
      }).pipe(
        Effect.provide(uploads),
        Effect.catchTags({
          AttachmentUploadSigningKeyError: (error) => Effect.fail(engineError(error)),
        }),
      );
      const attachment: ChatAttachment = {
        type: stored.type,
        id: stored.attachmentId,
        name: stored.name,
        mimeType: stored.mimeType,
        sizeBytes: stored.sizeBytes,
      } as ChatAttachment;
      return { attachment };
    },
  );

  const targets: NablaThreadApi["Service"]["targets"] = Effect.fn("NablaThreadApi.targets")(
    function* (request) {
      const context = yield* targetContext;
      return {
        targets: request.targets.map((target): NablaThreadTargetResolution => {
          const resolved = resolveTarget(target, context);
          if (resolved._tag === "refused") {
            return {
              target,
              instanceId: null,
              model: null,
              runtimeModeCeiling: null,
              refusal: {
                code: resolved.error.code,
                message: resolved.error.message,
                hint: resolved.error.hint ?? null,
              } satisfies NablaReason,
            };
          }
          return {
            target,
            ...nablaProfile(resolved.agent),
            instanceId: resolved.provider.instanceId,
            model: resolved.agent?.model ?? defaultModel(resolved.provider.models),
            runtimeModeCeiling: resolved.agent?.runtimeModeCeiling ?? null,
            refusal: null,
          };
        }),
      } satisfies NablaThreadTargetsResponse;
    },
  );

  /**
   * The project at a folder and the worktree its threads must work in, found as a create finds
   * them: a registered project's root lists all of its threads, a linked worktree of one only the
   * threads working there, any other folder none.
   */
  const projectOfFolder = Effect.fn("NablaThreadApi.projectOfFolder")(function* (folder: string) {
    const info = yield* fileSystem.stat(folder).pipe(Effect.option);
    if (Option.isNone(info) || info.value.type !== "Directory") return undefined;
    const real = (candidate: string) =>
      fileSystem.realPath(candidate).pipe(Effect.orElseSucceed(() => candidate));
    const root = yield* projects.getByWorkspaceRoot(folder).pipe(Effect.mapError(engineError));
    if (Option.isSome(root)) return { project: root.value, worktreeKeys: undefined };
    const [main, ...linked] = yield* git
      .listWorktreePaths(folder)
      .pipe(Effect.orElseSucceed((): ReadonlyArray<string> => []));
    const self = yield* real(folder);
    if (main === undefined || (yield* real(main)) === self) return undefined;
    if (!(yield* Effect.forEach(linked, real)).includes(self)) return undefined;
    const mainProject = yield* projects.getByWorkspaceRoot(main).pipe(Effect.mapError(engineError));
    if (Option.isNone(mainProject)) return undefined;
    return {
      project: mainProject.value,
      worktreeKeys: new Set([homeKey(folder, windows), homeKey(self, windows)]),
    };
  });

  type Located = NonNullable<Effect.Success<ReturnType<typeof projectOfFolder>>>;
  const belongs = (shell: OrchestrationV2ThreadShell, folder: Located) =>
    shell.projectId === folder.project.id &&
    shell.deletedAt === null &&
    isListedThreadLineage(shell.lineage) &&
    (folder.worktreeKeys === undefined ||
      (shell.worktreePath !== null &&
        folder.worktreeKeys.has(homeKey(shell.worktreePath, windows))));

  const describeShells = Effect.gen(function* () {
    const [providers, agents] = yield* Effect.all([providerRegistry.getProviders, agentMap]);
    const drivers = new Map(providers.map((entry) => [entry.instanceId, entry.driver]));
    return (shell: OrchestrationV2ThreadShell, workspaceRoot: string) => {
      const at = lastActivityOf(shell);
      const row: NablaThreadShellRow = {
        threadId: shell.id,
        projectId: shell.projectId,
        title: shell.title,
        workspacePath: shell.worktreePath ?? workspaceRoot,
        projectPath: workspaceRoot,
        instanceId: shell.providerInstanceId,
        driver: drivers.get(shell.providerInstanceId) ?? null,
        ...nablaProfile(agents.get(shell.providerInstanceId)),
        agentId: agents.get(shell.providerInstanceId)?.agentId ?? null,
        model: shell.modelSelection.model,
        status: shellStatus(shell),
        latestRunId: shell.latestRunId,
        activeRunId: shell.activeRunId,
        pendingRequest: shell.pendingRuntimeRequest !== null,
        archived: shell.archivedAt !== null,
        mergedPullRequests: visibleThreadPullRequests(shell.pullRequests ?? []).flatMap(
          ({ host, repository, number, snapshot }) =>
            snapshot?.state === "merged" && snapshot.mergedAt
              ? [{ host, repository, number, mergedAt: snapshot.mergedAt }]
              : [],
        ),
        createdBy: shell.createdBy,
        creationSource: shell.creationSource,
        createdAt: DateTime.formatIso(shell.createdAt),
        lastActivityAt: DateTime.formatIso(at),
      };
      return { row, at: DateTime.toEpochMillis(at) };
    };
  });

  const lookup: NablaThreadApi["Service"]["lookup"] = Effect.fn("NablaThreadApi.lookup")(
    function* (threadId, roots) {
      const shell = yield* threads
        .getThreadShell(ThreadId.make(threadId))
        .pipe(Effect.mapError(engineError));
      if (shell === null) return null;
      for (const root of roots) {
        const folder = yield* projectOfFolder(root);
        if (folder && belongs(shell, folder)) {
          return (yield* describeShells)(shell, folder.project.workspaceRoot).row;
        }
      }
      return null;
    },
  );

  const counts: NablaThreadApi["Service"]["counts"] = Effect.fn("NablaThreadApi.counts")(
    function* ({ groups }) {
      const folders = yield* Effect.forEach(
        [...new Set(groups.flat())],
        (root) => projectOfFolder(root).pipe(Effect.map((folder) => [root, folder] as const)),
        { concurrency: 8 },
      );
      const byRoot = new Map(folders);
      const targets = new Map<ProjectId, Map<number, Located[]>>();
      const totals = groups.map((roots, index) => {
        for (const root of roots) {
          const folder = byRoot.get(root);
          if (!folder) continue;
          const id = folder.project.id;
          const projects = targets.get(id) ?? new Map<number, Located[]>();
          targets.set(id, projects);
          projects.set(index, [...(projects.get(index) ?? []), folder]);
        }
        return { total: 0, working: 0, waiting: 0, lastActivityAt: null as string | null };
      });
      if (targets.size === 0) return { counts: totals };
      const active = yield* threads
        .getShellSnapshot({ location: "active" })
        .pipe(Effect.mapError(engineError));
      for (const shell of active.threads) {
        const projects = targets.get(shell.projectId);
        if (!projects || shell.archivedAt !== null) continue;
        for (const [index, matches] of projects) {
          if (!matches.some((folder) => belongs(shell, folder))) continue;
          const count = totals[index]!;
          const status = shellStatus(shell);
          count.total++;
          if (shell.pendingRuntimeRequest !== null) count.waiting++;
          else if (WORKING_STATUSES.has(status)) count.working++;
          const at = DateTime.formatIso(lastActivityOf(shell));
          if (count.lastActivityAt === null || count.lastActivityAt < at) count.lastActivityAt = at;
        }
      }
      return { counts: totals };
    },
  );

  const list: NablaThreadApi["Service"]["list"] = Effect.fn("NablaThreadApi.list")(
    function* (query) {
      const empty = {
        workspaceRoot: query.workspaceRoot,
        projectId: null,
        threads: [],
        archivedThreads: [],
        truncated: false,
      } satisfies NablaThreadListResponse;
      const located = yield* projectOfFolder(query.workspaceRoot);
      if (located === undefined) return empty;
      const { project } = located;
      const [active, archived, describe] = yield* Effect.all([
        threads
          .getShellSnapshot({ location: "active", projectId: project.id })
          .pipe(Effect.mapError(engineError)),
        threads
          .getShellSnapshot({ location: "archive", projectId: project.id })
          .pipe(Effect.mapError(engineError)),
        describeShells,
      ]);
      const rows = (shells: ReadonlyArray<OrchestrationV2ThreadShell>) =>
        shells
          .filter((shell) => belongs(shell, located))
          .map((shell) => describe(shell, project.workspaceRoot))
          .toSorted(byActivity)
          .map(({ row }) => row);
      const activeRows = rows(active.threads).filter((row) => !row.archived);
      const archivedShells = new Map(
        [...archived.threads, ...archived.archivedThreads].map((shell) => [shell.id, shell]),
      );
      const archivedRows = rows([...archivedShells.values()]).filter((row) => row.archived);
      return {
        workspaceRoot: query.workspaceRoot,
        projectId: project.id,
        threads: activeRows.slice(0, query.limit),
        archivedThreads: archivedRows.slice(0, query.limit),
        truncated: activeRows.length > query.limit || archivedRows.length > query.limit,
      } satisfies NablaThreadListResponse;
    },
  );

  const open: NablaThreadApi["Service"]["open"] = Effect.fn("NablaThreadApi.open")(
    function* (limit) {
      const [active, describe] = yield* Effect.all([
        threads.getShellSnapshot({ location: "active" }).pipe(Effect.mapError(engineError)),
        describeShells,
      ]);
      const candidates = active.threads
        .filter(
          (shell) =>
            shell.deletedAt === null &&
            shell.archivedAt === null &&
            isListedThreadLineage(shell.lineage),
        )
        .map((shell) => ({ shell, ...describe(shell, "") }))
        .toSorted(byActivity);
      const roots = new Map<ProjectId, string>();
      const rows: NablaOpenThread[] = [];
      for (const { shell, row } of candidates) {
        if (yield* taskThreads.isTaskThread(shell.id)) continue;
        if (rows.length === limit) return { threads: rows, truncated: true };
        let root = roots.get(shell.projectId);
        if (root === undefined) {
          const project = yield* projects
            .getById(shell.projectId)
            .pipe(Effect.orElseSucceed(() => Option.none()));
          root = Option.getOrUndefined(project)?.workspaceRoot ?? "";
          roots.set(shell.projectId, root);
        }
        rows.push({
          ...row,
          workspacePath: shell.worktreePath ?? root,
          projectPath: root,
          runtimeMode: shell.runtimeMode,
          interactionMode: shell.interactionMode,
        });
      }
      return { threads: rows, truncated: false };
    },
  );

  const archive: NablaThreadApi["Service"]["archive"] = Effect.fn("NablaThreadApi.archive")(
    function* (rawThreadId, request) {
      const commandId = CommandId.make(request.commandId);
      const threadId = ThreadId.make(rawThreadId);
      const type = request.archived ? "thread.archive" : "thread.unarchive";
      const replayed = yield* acceptedBefore(commandId, threadId, type);
      const shell = yield* liveShell(threadId);
      // Already so: nothing to do, as the engine web's button would not offer it.
      if (replayed || (shell.archivedAt !== null) === request.archived) {
        return {
          threadId: rawThreadId,
          archived: shell.archivedAt !== null,
          replayed,
        } satisfies NablaThreadArchiveResponse;
      }
      yield* ThreadMessageIntake.dispatchCommand({ type, commandId, threadId }).pipe(
        Effect.provide(intake),
        Effect.mapError(failureFor(commandId)),
      );
      return {
        threadId: rawThreadId,
        archived: request.archived,
        replayed: false,
      } satisfies NablaThreadArchiveResponse;
    },
  );

  const isSettled = (shell: Pick<OrchestrationV2ThreadShell, "settledOverride" | "settledAt">) =>
    shell.settledOverride === "settled" || shell.settledAt !== null;

  const settle: NablaThreadApi["Service"]["settle"] = Effect.fn("NablaThreadApi.settle")(
    function* (rawThreadId, request) {
      const commandId = CommandId.make(request.commandId);
      const threadId = ThreadId.make(rawThreadId);
      const receipt = yield* receipts.getByCommandId(commandId).pipe(Effect.mapError(engineError));
      if (Option.isSome(receipt)) {
        if (receipt.value.threadId !== threadId || receipt.value.commandType !== "thread.settle") {
          return yield* commandReused(commandId);
        }
        const shell = yield* liveShell(threadId);
        return {
          threadId: rawThreadId,
          settled: receipt.value.status === "accepted" && isSettled(shell),
          replayed: true,
        } satisfies NablaThreadSettleResponse;
      }
      const shell = yield* liveShell(threadId);
      const nowMs = yield* Clock.currentTimeMillis;
      if (
        shell.archivedAt !== null ||
        isSettled(shell) ||
        // A person brought it back from Settled and nothing ran in it since.
        shell.settledOverride === "active" ||
        shell.pinnedAt != null ||
        isSnoozed(shell, nowMs) ||
        shell.activeRunId !== null ||
        shell.activityRunStatus != null ||
        WORKING_STATUSES.has(shellStatus(shell)) ||
        threadHasQueuedTurnStart(shell, nowMs) ||
        shell.pendingRuntimeRequest !== null ||
        (shell.pendingGuestMessageCount ?? 0) > 0
      ) {
        return {
          threadId: rawThreadId,
          settled: false,
          replayed: false,
        } satisfies NablaThreadSettleResponse;
      }
      const [{ runs, runtimeRequests }, delegated] = yield* Effect.all([
        threads
          .getThreadRecords(threadId, ["runs", "runtimeRequests"])
          .pipe(Effect.mapError(engineError)),
        delegatedRequests([threadId]),
      ]);
      if (
        runs.some((run) => WORKING_STATUSES.has(run.status)) ||
        runtimeRequests.some((item) => item.status === "pending") ||
        (delegated.get(threadId)?.length ?? 0) > 0
      ) {
        return {
          threadId: rawThreadId,
          settled: false,
          replayed: false,
        } satisfies NablaThreadSettleResponse;
      }
      const latestRun = runs.reduce<OrchestrationV2Run | undefined>(
        (latest, run) => (latest === undefined || run.ordinal > latest.ordinal ? run : latest),
        undefined,
      );
      const dispatched = yield* ThreadMessageIntake.dispatchCommand({
        type: "thread.settle",
        commandId,
        threadId,
        ...(latestRun === undefined ? {} : { expectedLatestRunId: latestRun.id }),
      }).pipe(Effect.provide(intake), Effect.result);
      if (dispatched._tag === "Failure") {
        if (isSettleRefusal(dispatched.failure)) {
          yield* liveShell(threadId);
          return {
            threadId: rawThreadId,
            settled: false,
            replayed: false,
          } satisfies NablaThreadSettleResponse;
        }
        return yield* failureFor(commandId)(dispatched.failure);
      }
      return {
        threadId: rawThreadId,
        settled: true,
        replayed: dispatched.success.replayed === true,
      } satisfies NablaThreadSettleResponse;
    },
  );

  const active: NablaThreadApi["Service"]["active"] = Effect.fn("NablaThreadApi.active")(
    function* () {
      const rows = yield* projections
        .getThreadStatuses({ activeLimit: NABLA_ACTIVE_THREADS_MAX + 1 })
        .pipe(Effect.mapError(engineError));
      const agents = yield* agentMap;
      const qualifying = [...rows.values()];
      const listed = qualifying.slice(0, NABLA_ACTIVE_THREADS_MAX);
      const goingOn = yield* recovery.goingOnAfterRestart(listed.map((row) => row.threadId));
      return {
        instanceId: engineInstance,
        threads: listed.map((row): NablaActiveThread => ({
          ...nablaProfile(agents.get(row.providerInstanceId)),
          threadId: row.threadId,
          activeRunId: row.activeRunId,
          status: row.status,
          pendingRequestCount: row.pendingRequestCount,
          resumes: goingOn.has(row.threadId),
        })),
        truncated: qualifying.length > NABLA_ACTIVE_THREADS_MAX,
      } satisfies NablaActiveThreadsResponse;
    },
  );

  return NablaThreadApi.of({
    targets,
    create,
    send,
    read,
    status,
    wait,
    interrupt,
    answer,
    upload,
    counts,
    lookup,
    list,
    open,
    archive,
    settle,
    active,
  });
});

export const layer = Layer.effect(NablaThreadApi, make);

// HTTP. Every route answers only a direct loopback peer that presents the embed secret.

const THREADS_ROUTE = "/api/nabla/threads";
const READ_LIMIT_DEFAULT = 50;
const READ_LIMIT_MAX = 100;
const ITEM_CHARS_DEFAULT = 4_000;
const ITEM_CHARS_MAX = 20_000;
const RUN_LIMIT_DEFAULT = 10;
const RUN_LIMIT_MAX = 50;
// The parser stops a request with too many parts or bytes before it reaches the disk; the
// service checks the exact limits and types.
const UPLOAD_LIMITS = Multipart.limitsServices({
  maxParts: 2,
  maxFileSize: PROVIDER_SEND_TURN_MAX_FILE_BYTES,
  maxTotalSize: PROVIDER_SEND_TURN_MAX_FILE_BYTES + 64 * 1024,
  fieldMimeTypes: [],
});

const refusalResponse = (error: NablaThreadApiError) =>
  (error.status >= 500
    ? Effect.logError("The Nabla thread API failed.", { code: error.code, cause: error.cause })
    : Effect.void
  ).pipe(Effect.as(NablaHttp.errorResponse(error.status, error.code, error.message, error.hint)));

const badQuery = (message: string) => refuse(400, "invalid_request", message);

const WORKSPACE_ROOT_MAX = 4_096;
// A POSIX path or a Windows drive path, whichever host the engine runs on: Nabla sends the folder
// as its own platform writes it. A UNC or device path (`\\host\share`, `//host/share`, `\\?\`,
// `\\.\`) is refused: Nabla keeps no project on one (4.3), and reading it would make the engine
// open a network share, which on Windows can hand that host the person's credentials.
const isAbsoluteFolder = (value: string) =>
  (value.startsWith("/") && !value.startsWith("//")) || /^[A-Za-z]:[\\/]/u.test(value);

/** A whole-number query parameter within `[min, max]`, or the default when it is absent. */
const intParam = (
  params: URLSearchParams,
  name: string,
  range: { readonly min: number; readonly max: number; readonly fallback?: number },
) => {
  const raw = params.get(name);
  if (raw === null || raw === "") return Effect.succeed(range.fallback);
  const value = Number(raw);
  return Number.isInteger(value) && value >= range.min && value <= range.max
    ? Effect.succeed(value)
    : Effect.fail(badQuery(`${name} must be a whole number from ${range.min} to ${range.max}.`));
};

const searchParams = (request: HttpServerRequest.HttpServerRequest) =>
  new URL(request.url, "http://127.0.0.1").searchParams;

const pathParam = (name: string) =>
  HttpRouter.params.pipe(
    Effect.flatMap((params) => {
      const value = params[name]?.trim();
      return value === undefined || value.length === 0 || value.length > 512
        ? Effect.fail(badQuery(`The path needs a ${name}.`))
        : Effect.succeed(value);
    }),
  );

/** Checks the caller, then answers with what `handle` returns, or its refusal. */
const route = (
  method: "GET" | "POST",
  routePath: `${typeof THREADS_ROUTE}${string}` | "/api/nabla/targets" | "/api/nabla/attachments",
  handle: (
    request: HttpServerRequest.HttpServerRequest,
  ) => Effect.Effect<
    { readonly body: unknown; readonly status?: number },
    NablaThreadApiError | HttpServerResponse.HttpServerResponse,
    NablaThreadApi | HttpRouter.RouteContext | Scope.Scope | FileSystem.FileSystem | Path.Path
  >,
  options?: { readonly uninterruptible?: boolean },
) =>
  HttpRouter.add(
    method,
    routePath,
    Effect.gen(function* () {
      const request = yield* HttpServerRequest.HttpServerRequest;
      const refused = yield* NablaHttp.embedSecretRefusal(request);
      if (refused !== undefined) return refused;
      const outcome = yield* handle(request).pipe(Effect.result);
      if (outcome._tag === "Success") {
        return NablaHttp.jsonResponse(outcome.success.body, outcome.success.status ?? 200);
      }
      const failure = outcome.failure;
      return isNablaThreadApiError(failure) ? yield* refusalResponse(failure) : failure;
    }).pipe(Effect.scoped),
    // A write Nabla gave up on still completes, so its retry replays it.
    options?.uninterruptible === true ? { uninterruptible: true } : undefined,
  );

const writes = { uninterruptible: true } as const;

/** The interface 6a routes; they call `NablaThreadApi`. */
export const layerRoutes = Layer.mergeAll(
  // Before the `/:threadId` read; it takes only the embed secret and carries no CORS headers.
  HttpRouter.add(
    "GET",
    NABLA_ACTIVE_THREADS_ROUTE,
    Effect.gen(function* () {
      const refused = yield* NablaHttp.embedSecretOnlyRefusal(
        yield* HttpServerRequest.HttpServerRequest,
      );
      if (refused !== undefined) return refused;
      const outcome = yield* NablaThreadApi.use((api) => api.active()).pipe(Effect.result);
      return outcome._tag === "Success"
        ? NablaHttp.jsonResponse(outcome.success)
        : yield* refusalResponse(outcome.failure);
    }),
  ),
  route("POST", "/api/nabla/targets", (request) =>
    NablaHttp.decodeJsonBody(NablaThreadTargetsRequest, request).pipe(
      Effect.flatMap((body) => NablaThreadApi.use((api) => api.targets(body))),
      Effect.map((body) => ({ body })),
    ),
  ),
  route(
    "POST",
    THREADS_ROUTE,
    (request) =>
      NablaHttp.decodeJsonBody(NablaThreadCreateRequest, request).pipe(
        Effect.flatMap((body) => NablaThreadApi.use((api) => api.create(body))),
        // A replay answers as the first call did, with `replayed: true` (Nabla design 4.2).
        Effect.map((body) => ({ body, status: 201 })),
      ),
    writes,
  ),
  route("POST", `${THREADS_ROUTE}/counts`, (request) =>
    Effect.gen(function* () {
      const body = yield* NablaHttp.decodeJsonBody(NablaThreadCountsRequest, request);
      if (!body.groups.every((roots) => roots.every(isAbsoluteFolder))) {
        return yield* badQuery("workspaceRoot must be an absolute folder path.");
      }
      return { body: yield* NablaThreadApi.use((api) => api.counts(body)) };
    }),
  ),
  route("GET", `${THREADS_ROUTE}/:threadId/lookup`, (request) =>
    Effect.gen(function* () {
      const threadId = yield* pathParam("threadId");
      const roots = searchParams(request).getAll("workspaceRoot");
      if (
        !roots.length ||
        roots.length > 128 ||
        !roots.every((root) => root.length <= WORKSPACE_ROOT_MAX && isAbsoluteFolder(root))
      ) {
        return yield* badQuery("workspaceRoot must be an absolute folder path.");
      }
      const thread = yield* NablaThreadApi.use((api) => api.lookup(threadId, roots));
      return { body: { thread } };
    }),
  ),
  // Before the `/:threadId` read.
  route("GET", `${THREADS_ROUTE}/open`, (request) =>
    Effect.gen(function* () {
      const limit = (yield* intParam(searchParams(request), "limit", {
        min: 1,
        max: NABLA_THREAD_LIST_MAX,
        fallback: NABLA_THREAD_LIST_DEFAULT,
      }))!;
      return { body: yield* NablaThreadApi.use((api) => api.open(limit)) };
    }),
  ),
  route("GET", THREADS_ROUTE, (request) =>
    Effect.gen(function* () {
      const params = searchParams(request);
      const workspaceRoot = params.get("workspaceRoot")?.trim() ?? "";
      if (
        workspaceRoot.length === 0 ||
        workspaceRoot.length > WORKSPACE_ROOT_MAX ||
        !isAbsoluteFolder(workspaceRoot)
      ) {
        return yield* badQuery("workspaceRoot must be an absolute folder path.");
      }
      const limit = (yield* intParam(params, "limit", {
        min: 1,
        max: NABLA_THREAD_LIST_MAX,
        fallback: NABLA_THREAD_LIST_DEFAULT,
      }))!;
      return { body: yield* NablaThreadApi.use((api) => api.list({ workspaceRoot, limit })) };
    }),
  ),
  route(
    "POST",
    `${THREADS_ROUTE}/:threadId/archive`,
    (request) =>
      Effect.gen(function* () {
        const threadId = yield* pathParam("threadId");
        const body = yield* NablaHttp.decodeJsonBody(NablaThreadArchiveRequest, request);
        return { body: yield* NablaThreadApi.use((api) => api.archive(threadId, body)) };
      }),
    writes,
  ),
  route(
    "POST",
    `${THREADS_ROUTE}/:threadId/settle`,
    (request) =>
      Effect.gen(function* () {
        const threadId = yield* pathParam("threadId");
        const body = yield* NablaHttp.decodeJsonBody(NablaThreadSettleRequest, request);
        return { body: yield* NablaThreadApi.use((api) => api.settle(threadId, body)) };
      }),
    writes,
  ),
  route("POST", `${THREADS_ROUTE}/status`, (request) =>
    NablaHttp.decodeJsonBody(NablaThreadStatusRequest, request).pipe(
      Effect.flatMap((body) => NablaThreadApi.use((api) => api.status(body))),
      Effect.map((body) => ({ body })),
    ),
  ),
  route("GET", `${THREADS_ROUTE}/:threadId`, (request) =>
    Effect.gen(function* () {
      const threadId = yield* pathParam("threadId");
      const params = searchParams(request);
      const view = params.get("view") ?? "messages";
      if (view !== "messages" && view !== "activity") {
        return yield* badQuery("view must be messages or activity.");
      }
      const query: NablaThreadReadQuery = {
        afterPosition: yield* intParam(params, "afterPosition", {
          min: -1,
          max: Number.MAX_SAFE_INTEGER,
        }),
        limit: (yield* intParam(params, "limit", {
          min: 1,
          max: READ_LIMIT_MAX,
          fallback: READ_LIMIT_DEFAULT,
        }))!,
        maxCharsPerItem: (yield* intParam(params, "maxCharsPerItem", {
          min: 1,
          max: ITEM_CHARS_MAX,
          fallback: ITEM_CHARS_DEFAULT,
        }))!,
        runLimit: (yield* intParam(params, "runLimit", {
          min: 1,
          max: RUN_LIMIT_MAX,
          fallback: RUN_LIMIT_DEFAULT,
        }))!,
        view,
      };
      return { body: yield* NablaThreadApi.use((api) => api.read(threadId, query)) };
    }),
  ),
  route(
    "POST",
    `${THREADS_ROUTE}/:threadId/messages`,
    (request) =>
      Effect.gen(function* () {
        const threadId = yield* pathParam("threadId");
        const body = yield* NablaHttp.decodeJsonBody(NablaThreadSendRequest, request);
        return { body: yield* NablaThreadApi.use((api) => api.send(threadId, body)) };
      }),
    writes,
  ),
  route("GET", `${THREADS_ROUTE}/:threadId/wait`, (request) =>
    Effect.gen(function* () {
      const threadId = yield* pathParam("threadId");
      const params = searchParams(request);
      const runId = params.get("runId")?.trim();
      const timeoutMs = (yield* intParam(params, "timeoutMs", {
        min: 1,
        max: NABLA_THREAD_WAIT_MAX_MS,
        fallback: NABLA_THREAD_WAIT_MAX_MS,
      }))!;
      return {
        body: yield* NablaThreadApi.use((api) =>
          api.wait(threadId, { ...(runId ? { runId } : {}), timeoutMs }),
        ),
      };
    }),
  ),
  route(
    "POST",
    `${THREADS_ROUTE}/:threadId/interrupt`,
    (request) =>
      Effect.gen(function* () {
        const threadId = yield* pathParam("threadId");
        const body = yield* NablaHttp.decodeJsonBody(NablaThreadInterruptRequest, request);
        return { body: yield* NablaThreadApi.use((api) => api.interrupt(threadId, body)) };
      }),
    writes,
  ),
  route(
    "POST",
    `${THREADS_ROUTE}/:threadId/requests/:requestId`,
    (request) =>
      Effect.gen(function* () {
        const threadId = yield* pathParam("threadId");
        const requestId = yield* pathParam("requestId");
        const body = yield* NablaHttp.decodeJsonBody(NablaThreadRequestAnswer, request);
        return {
          body: yield* NablaThreadApi.use((api) => api.answer(threadId, requestId, body)),
        };
      }),
    writes,
  ),
  route(
    "POST",
    "/api/nabla/attachments",
    (request) =>
      Effect.gen(function* () {
        if (!request.headers["content-type"]?.startsWith("multipart/form-data")) {
          return yield* refuse(400, "invalid_request", "Send one file as multipart/form-data.");
        }
        const parts = yield* request.multipart.pipe(
          Effect.provideContext(UPLOAD_LIMITS),
          Effect.mapError((error) =>
            refuse(
              400,
              "attachment_unusable",
              error.reason._tag === "TooManyParts"
                ? "Send one file at a time."
                : error.reason._tag === "Parse"
                  ? "The form could not be read."
                  : "The file is larger than the engine takes.",
            ),
          ),
        );
        const files = Object.values(parts).flatMap((value) =>
          Array.isArray(value) ? value.filter(Multipart.isPersistedFile) : [],
        );
        const [file] = files;
        if (file === undefined || files.length > 1) {
          return yield* refuse(400, "invalid_request", "Send exactly one file.");
        }
        const fileSystem = yield* FileSystem.FileSystem;
        const bytes = yield* fileSystem
          .readFile(file.path)
          .pipe(Effect.mapError((cause) => engineError(cause)));
        return {
          body: yield* NablaThreadApi.use((api) =>
            api.upload({ name: file.name, mimeType: file.contentType, bytes }),
          ),
          status: 201,
        };
      }),
    writes,
  ),
);

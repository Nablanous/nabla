import {
  NablaAdmissionDecision,
  type NablaAdmissionRequest,
  type NablaAgentKitRequest,
  NablaAgentKitResponse,
  type NablaAgentsCheckRequest,
  NablaAgentsCheckResponse,
  NablaAgentsResponse,
  type NablaAppsListRequest,
  NablaAppsResponse,
  type NablaNetworkInboxRequest,
  NablaNetworkInboxResponse,
  type NablaNetworkSendRequest,
  NablaNetworkSendResponse,
  type NablaNetworkStatusRequest,
  NablaNetworkStatusResponse,
  type NablaNetworkTeamRequest,
  NablaNetworkTeamResponse,
  type NablaNextPlanRequest,
  NablaNextPlanResponse,
  NablaEngineAgent,
  NablaEngineRow,
  type NablaEnginesResponse,
  NablaErrorBody,
  NablaEvalDetail,
  type NablaEvalRef,
  type NablaEvalsSearchRequest,
  NablaEvalsSearchResponse,
  type NablaInboxSubmitRequest,
  NablaInboxSubmitResponse,
  NablaConnectable,
  NablaInstalledAgent,
  NablaInstanceId,
  isNablaHubInstanceId,
  isNablaInstanceId,
  NABLA_HARNESS_DRIVER,
  NABLA_SECOND_ACCOUNT_DRIVERS,
  type NablaMemoryAskRequest,
  NablaMemoryAskResponse,
  type NablaMemoryCaptureRequest,
  NablaMemoryCaptureResponse,
  type NablaMemoryCoreRequest,
  NablaMemoryCoreResponse,
  type NablaMemoryEntryRef,
  NablaMemoryEntryResponse,
  NablaMemoryForgetResponse,
  type NablaMemoryStartRequest,
  NablaMemoryStartResponse,
  type NablaMemorySearchRequest,
  NablaMemorySearchResponse,
  type NablaMemoryWriteRequest,
  type NablaOrgCallerRef,
  type NablaOrgClaimReleaseRef,
  NablaOrgClaimReleaseResponse,
  type NablaOrgClaimRequest,
  NablaOrgClaimResponse,
  type NablaOrgClaimsRequest,
  NablaOrgClaimsResponse,
  type NablaOrgMessageSendRequest,
  NablaOrgMessageSendResponse,
  NablaOrgSessionsResponse,
  NablaOrgThreadsResponse,
  NablaOverlay,
  type NablaOverlayRequest,
  type NablaRoutineCreateRequest,
  NablaRoutineMutationResponse,
  type NablaRoutineProposalsRequest,
  NablaRoutineProposalsResponse,
  NablaRoutineReadResponse,
  type NablaRoutineRef,
  type NablaRoutinesListRequest,
  NablaRoutinesResponse,
  type NablaRoutineUpdateRequest,
  NablaRunCancelResponse,
  type NablaRunRef,
  type NablaRunRequestRef,
  NablaRunRequestState,
  type NablaRunsListRequest,
  NablaRunsListResponse,
  NablaRunState,
  NablaSkill,
  type NablaSkillRef,
  type NablaSkillSaveRequest,
  NablaSkillSaveResponse,
  NablaTool,
  type NablaToolRef,
  NablaToolsSearchResponse,
  type NablaToolCheckRequest,
  NablaToolCheckResponse,
  type NablaToolSaveRequest,
  NablaToolSaveResponse,
  type NablaToolCallRequest,
  NablaToolCallResponse,
  type NablaSkillsSearchRequest,
  NablaSkillsSearchResponse,
  NablaSpendStatusResponse,
  type NablaTeamRunRequest,
  NablaTeamRunRequestReceipt,
  teamAgentIds,
  NablaTeamsResponse,
  type NablaTasksListRequest,
  NablaTasksResponse,
  type NablaUsageReport,
  NablaUsageReportReceipt,
  ProviderDriverKind,
  ProviderInstanceId,
  TrimmedNonEmptyString,
} from "@nabla-engine/contracts";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- ids map synchronously, as the engine derives them.
import * as NodeCrypto from "node:crypto";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";
import * as SchemaIssue from "effect/SchemaIssue";
import { FetchHttpClient, Headers, HttpClient, HttpClientRequest } from "effect/http";

import * as NablaConfig from "./NablaConfig.ts";
import * as NablaLoopbackPeer from "./NablaLoopbackPeer.ts";

const CONNECTION_KEY_HEADER = "x-nabla-connection-key";
const REQUEST_TIMEOUT = Duration.seconds(5);
// Nabla files a team run request through its Task checks, which took about 6 s on a first call;
// a retry of the same pending request returns the same requestId, so waiting longer is safe.
const TEAM_RUN_REQUEST_TIMEOUT = Duration.seconds(20);
const NETWORK_INBOX_TIMEOUT = Duration.seconds(35);
// Nabla reads how much is left of every plan first, and a turn that just ended has nobody waiting.
const NEXT_PLAN_TIMEOUT = Duration.seconds(20);
// A tool may ask a local model, which Nabla gives five minutes; its own refusal should arrive first.
const TOOL_CALL_TIMEOUT = Duration.seconds(320);
const requestTimeout = (operation: NablaControlPlaneOperation) => {
  switch (operation) {
    case "teamRunRequest":
      return TEAM_RUN_REQUEST_TIMEOUT;
    case "networkInbox":
      return NETWORK_INBOX_TIMEOUT;
    case "toolsCall":
      return TOOL_CALL_TIMEOUT;
    case "nextPlan":
      return NEXT_PLAN_TIMEOUT;
    default:
      return REQUEST_TIMEOUT;
  }
};
// Nabla's error text reaches logs, models and the UI; keep it bounded.
const MAX_ERROR_TEXT_LENGTH = 1_000;

const NablaControlPlaneOperation = Schema.Literals([
  "listAgents",
  "listEngines",
  "overlay",
  "admit",
  "memorySearch",
  "memoryRead",
  "memoryAsk",
  "memoryWrite",
  "memoryForget",
  "memoryCapture",
  "memoryStart",
  "nextPlan",
  "skillsSearch",
  "skillsRead",
  "skillsSave",
  "toolsSearch",
  "toolsRead",
  "toolsSave",
  "toolsCheck",
  "toolsCall",
  "inboxSubmit",
  "teamsList",
  "teamRunRequest",
  "runRequestStatus",
  "runStatus",
  "runCancel",
  "usageReport",
  "orgThreads",
  "orgSessions",
  "orgMessageSend",
  "orgClaims",
  "orgClaim",
  "orgClaimRelease",
  "memoryCore",
  "evalsSearch",
  "evalsRead",
  "routinesList",
  "routineRead",
  "routineCreate",
  "routineUpdate",
  "routineProposals",
  "tasksList",
  "spendStatus",
  "runsList",
  "appsList",
  "agentKit",
  "agentsCheck",
  "networkTeam",
  "networkSend",
  "networkInbox",
  "networkStatus",
]);
type NablaControlPlaneOperation = typeof NablaControlPlaneOperation.Type;

const bounded = (text: string) =>
  text.length > MAX_ERROR_TEXT_LENGTH ? `${text.slice(0, MAX_ERROR_TEXT_LENGTH)}…` : text;

export class NablaControlPlaneNotConfiguredError extends Schema.TaggedError<NablaControlPlaneNotConfiguredError>()(
  "NablaControlPlaneNotConfiguredError",
  {
    reason: Schema.Literals([
      "url_unset",
      "key_file_unset",
      "key_file_unreadable",
      "key_file_empty",
    ]),
    cause: Schema.optional(Schema.Defect()),
  },
) {
  override get message(): string {
    switch (this.reason) {
      case "url_unset":
        return "NABLA_CONTROL_PLANE_URL is not set.";
      case "key_file_unset":
        return "NABLA_CONNECTION_KEY_FILE is not set.";
      case "key_file_unreadable":
        return "The Nabla connection key file could not be read.";
      case "key_file_empty":
        return "The Nabla connection key file is empty.";
    }
  }
}

/**
 * The request never reached an answer. `cause` is the transport's own failure, never the
 * client error: that one holds the request, and the request holds the connection key.
 */
export class NablaControlPlaneUnreachableError extends Schema.TaggedError<NablaControlPlaneUnreachableError>()(
  "NablaControlPlaneUnreachableError",
  {
    operation: NablaControlPlaneOperation,
    /** `peer_unverified`: the process on Nabla's port is not this user's, so nothing was sent. */
    reason: Schema.Literals(["timeout", "transport", "peer_unverified"]),
    cause: Schema.optional(Schema.Defect()),
  },
) {
  override get message(): string {
    switch (this.reason) {
      case "timeout":
        return `Nabla did not answer ${this.operation} within ${Duration.format(requestTimeout(this.operation))}.`;
      case "transport":
        return `Nabla could not be reached for ${this.operation}.`;
      case "peer_unverified":
        return "The process on Nabla's loopback port does not belong to this computer user, so the engine sent it nothing.";
    }
  }
}

/** Nabla answered with a 3xx, 4xx or 5xx status. */
export class NablaControlPlaneHttpError extends Schema.TaggedError<NablaControlPlaneHttpError>()(
  "NablaControlPlaneHttpError",
  {
    operation: NablaControlPlaneOperation,
    status: Schema.Number,
    code: Schema.String,
    message: Schema.String,
    hint: Schema.optional(Schema.String),
  },
) {
  static fromResponse(
    operation: NablaControlPlaneOperation,
    status: number,
    body: string,
  ): NablaControlPlaneHttpError {
    return Option.match(decodeErrorBody(body), {
      onNone: () =>
        new NablaControlPlaneHttpError({
          operation,
          status,
          code: "http_error",
          message: `Nabla answered ${operation} with HTTP ${status}.`,
        }),
      onSome: ({ error }) =>
        new NablaControlPlaneHttpError({
          operation,
          status,
          code: bounded(error.code),
          message: bounded(error.message),
          ...(error.hint ? { hint: bounded(error.hint) } : {}),
        }),
    });
  }
}

export class NablaControlPlaneDecodeError extends Schema.TaggedError<NablaControlPlaneDecodeError>()(
  "NablaControlPlaneDecodeError",
  {
    operation: NablaControlPlaneOperation,
    status: Schema.Number,
    cause: Schema.Defect(),
  },
) {
  override get message(): string {
    return `Nabla answered ${this.operation} in a shape this engine does not understand.`;
  }
}

export type NablaControlPlaneError =
  | NablaControlPlaneNotConfiguredError
  | NablaControlPlaneUnreachableError
  | NablaControlPlaneHttpError
  | NablaControlPlaneDecodeError;

/** Nabla's engine API (interface section 4), called with this engine's connection key. */
export class NablaControlPlane extends Context.Service<
  NablaControlPlane,
  {
    readonly listAgents: () => Effect.Effect<NablaAgentsResponse, NablaControlPlaneError>;
    /** Interface 4.8: the engines Nabla switches on for Chat. */
    readonly listEngines: () => Effect.Effect<NablaEnginesResponse, NablaControlPlaneError>;
    readonly overlay: (
      request: NablaOverlayRequest,
    ) => Effect.Effect<NablaOverlay, NablaControlPlaneError>;
    readonly admit: (
      request: NablaAdmissionRequest,
    ) => Effect.Effect<NablaAdmissionDecision, NablaControlPlaneError>;
    readonly memorySearch: (
      request: NablaMemorySearchRequest,
    ) => Effect.Effect<NablaMemorySearchResponse, NablaControlPlaneError>;
    readonly memoryRead: (
      request: NablaMemoryEntryRef,
    ) => Effect.Effect<NablaMemoryEntryResponse, NablaControlPlaneError>;
    readonly memoryAsk: (
      request: NablaMemoryAskRequest,
    ) => Effect.Effect<NablaMemoryAskResponse, NablaControlPlaneError>;
    readonly memoryWrite: (
      request: NablaMemoryWriteRequest,
    ) => Effect.Effect<NablaMemoryEntryResponse, NablaControlPlaneError>;
    readonly memoryForget: (
      request: NablaMemoryEntryRef,
    ) => Effect.Effect<NablaMemoryForgetResponse, NablaControlPlaneError>;
    readonly memoryCapture: (
      request: NablaMemoryCaptureRequest,
    ) => Effect.Effect<NablaMemoryCaptureResponse, NablaControlPlaneError>;
    /** Interface 4.13: what a new conversation is told, and whether it may carry on the last one. */
    readonly memoryStart: (
      request: NablaMemoryStartRequest,
    ) => Effect.Effect<NablaMemoryStartResponse, NablaControlPlaneError>;
    /** Interface 4.14: where a turn that ended at its plan's limit goes on. */
    readonly nextPlan: (
      request: NablaNextPlanRequest,
    ) => Effect.Effect<NablaNextPlanResponse, NablaControlPlaneError>;
    readonly skillsSearch: (
      request: NablaSkillsSearchRequest,
    ) => Effect.Effect<NablaSkillsSearchResponse, NablaControlPlaneError>;
    readonly skillsRead: (
      request: NablaSkillRef,
    ) => Effect.Effect<NablaSkill, NablaControlPlaneError>;
    readonly skillsSave: (
      request: NablaSkillSaveRequest,
    ) => Effect.Effect<NablaSkillSaveResponse, NablaControlPlaneError>;
    readonly toolsSearch: (
      request: NablaSkillsSearchRequest,
    ) => Effect.Effect<NablaToolsSearchResponse, NablaControlPlaneError>;
    readonly toolsRead: (request: NablaToolRef) => Effect.Effect<NablaTool, NablaControlPlaneError>;
    readonly toolsSave: (
      request: NablaToolSaveRequest,
    ) => Effect.Effect<NablaToolSaveResponse, NablaControlPlaneError>;
    /** Reads the code of a new tool and says what to fix. Nothing is run or saved. */
    readonly toolsCheck: (
      request: NablaToolCheckRequest,
    ) => Effect.Effect<NablaToolCheckResponse, NablaControlPlaneError>;
    readonly toolsCall: (
      request: NablaToolCallRequest,
    ) => Effect.Effect<NablaToolCallResponse, NablaControlPlaneError>;
    readonly inboxSubmit: (
      request: NablaInboxSubmitRequest,
    ) => Effect.Effect<NablaInboxSubmitResponse, NablaControlPlaneError>;
    readonly teamsList: () => Effect.Effect<NablaTeamsResponse, NablaControlPlaneError>;
    /** Files a run request for a person to approve in the Inbox; it never starts a run. */
    readonly teamRunRequest: (
      request: NablaTeamRunRequest,
    ) => Effect.Effect<NablaTeamRunRequestReceipt, NablaControlPlaneError>;
    readonly runRequestStatus: (
      request: NablaRunRequestRef,
    ) => Effect.Effect<NablaRunRequestState, NablaControlPlaneError>;
    readonly runStatus: (
      request: NablaRunRef,
    ) => Effect.Effect<NablaRunState, NablaControlPlaneError>;
    readonly runCancel: (
      request: NablaRunRef,
    ) => Effect.Effect<NablaRunCancelResponse, NablaControlPlaneError>;
    /** One ended provider turn's token counts (interface 4.3b); never its content. */
    readonly usageReport: (
      request: NablaUsageReport,
    ) => Effect.Effect<NablaUsageReportReceipt, NablaControlPlaneError>;
    /** Interface 4.9: organization session thread ids for tool visibility. */
    readonly orgThreads: () => Effect.Effect<NablaOrgThreadsResponse, NablaControlPlaneError>;
    readonly orgSessions: (
      request: NablaOrgCallerRef,
    ) => Effect.Effect<NablaOrgSessionsResponse, NablaControlPlaneError>;
    readonly orgMessageSend: (
      request: NablaOrgMessageSendRequest,
    ) => Effect.Effect<NablaOrgMessageSendResponse, NablaControlPlaneError>;
    readonly orgClaims: (
      request: NablaOrgClaimsRequest,
    ) => Effect.Effect<NablaOrgClaimsResponse, NablaControlPlaneError>;
    readonly orgClaim: (
      request: NablaOrgClaimRequest,
    ) => Effect.Effect<NablaOrgClaimResponse, NablaControlPlaneError>;
    readonly orgClaimRelease: (
      request: NablaOrgClaimReleaseRef,
    ) => Effect.Effect<NablaOrgClaimReleaseResponse, NablaControlPlaneError>;
    readonly memoryCore: (
      request: NablaMemoryCoreRequest,
    ) => Effect.Effect<NablaMemoryCoreResponse, NablaControlPlaneError>;
    readonly evalsSearch: (
      request: NablaEvalsSearchRequest,
    ) => Effect.Effect<NablaEvalsSearchResponse, NablaControlPlaneError>;
    readonly evalsRead: (
      request: NablaEvalRef,
    ) => Effect.Effect<NablaEvalDetail, NablaControlPlaneError>;
    readonly routinesList: (
      request: NablaRoutinesListRequest,
    ) => Effect.Effect<NablaRoutinesResponse, NablaControlPlaneError>;
    readonly routineRead: (
      request: NablaRoutineRef,
    ) => Effect.Effect<NablaRoutineReadResponse, NablaControlPlaneError>;
    readonly routineCreate: (
      request: NablaRoutineCreateRequest,
    ) => Effect.Effect<NablaRoutineMutationResponse, NablaControlPlaneError>;
    readonly routineUpdate: (
      request: NablaRoutineUpdateRequest,
    ) => Effect.Effect<NablaRoutineMutationResponse, NablaControlPlaneError>;
    readonly routineProposals: (
      request: NablaRoutineProposalsRequest,
    ) => Effect.Effect<NablaRoutineProposalsResponse, NablaControlPlaneError>;
    readonly tasksList: (
      request: NablaTasksListRequest,
    ) => Effect.Effect<NablaTasksResponse, NablaControlPlaneError>;
    readonly spendStatus: () => Effect.Effect<NablaSpendStatusResponse, NablaControlPlaneError>;
    readonly runsList: (
      request: NablaRunsListRequest,
    ) => Effect.Effect<NablaRunsListResponse, NablaControlPlaneError>;
    readonly appsList: (
      request: NablaAppsListRequest,
    ) => Effect.Effect<NablaAppsResponse, NablaControlPlaneError>;
    readonly agentKit: (
      request: NablaAgentKitRequest,
    ) => Effect.Effect<NablaAgentKitResponse, NablaControlPlaneError>;
    /** Reads the words of new agents and says what saving them would refuse. Nothing is saved. */
    readonly agentsCheck: (
      request: NablaAgentsCheckRequest,
    ) => Effect.Effect<NablaAgentsCheckResponse, NablaControlPlaneError>;
    readonly networkTeam: (
      request: NablaNetworkTeamRequest,
    ) => Effect.Effect<NablaNetworkTeamResponse, NablaControlPlaneError>;
    readonly networkSend: (
      request: NablaNetworkSendRequest,
    ) => Effect.Effect<NablaNetworkSendResponse, NablaControlPlaneError>;
    readonly networkInbox: (
      request: NablaNetworkInboxRequest,
    ) => Effect.Effect<NablaNetworkInboxResponse, NablaControlPlaneError>;
    readonly networkStatus: (
      request: NablaNetworkStatusRequest,
    ) => Effect.Effect<NablaNetworkStatusResponse, NablaControlPlaneError>;
  }
>()("@nabla-engine/server/nabla/NablaControlPlane") {}

const decodeErrorBody = Schema.decodeUnknownOption(Schema.fromJsonString(NablaErrorBody));
const decodeAgentRows = Schema.decodeUnknownEffect(
  Schema.fromJsonString(
    Schema.Struct({
      revision: NablaAgentsResponse.fields.revision,
      agents: Schema.Array(Schema.Unknown),
      installed: Schema.Array(Schema.Unknown).pipe(
        Schema.withDecodingDefaultKey(Effect.succeed([])),
      ),
      connectable: Schema.optionalKey(Schema.Array(Schema.Unknown)),
    }),
  ),
);
const decodeInstanceIds = Schema.decodeUnknownEffect(
  Schema.Array(Schema.Struct({ instanceId: NablaInstanceId })),
);
const decodeAgent = Schema.decodeUnknownOption(NablaEngineAgent);
const decodeInstalledAgent = Schema.decodeUnknownOption(NablaInstalledAgent);
const decodeConnectable = Schema.decodeUnknownOption(NablaConnectable);

/**
 * Interface 4.1: one row whose `instanceId` is not a Nabla one rejects the list, since it could
 * land on the user's own instance. Any other row the engine cannot read is left out, so it is not
 * registered and cannot freeze every other agent at its last listed flags. The rows of `installed`
 * and `connectable` that the engine cannot read are left out too; they are only shown.
 */
const decodeAgents = (body: string) =>
  decodeAgentRows(body).pipe(
    Effect.flatMap(({ revision, agents, installed, connectable }) =>
      decodeInstanceIds(agents).pipe(
        Effect.map((ids) => {
          const rows = ids.map(({ instanceId }, index) => ({
            instanceId,
            agent: decodeAgent(agents[index]),
          }));
          // 별칭 자리에 다른 에이전트가 있으면 그 팀을 등록하지 않는다. 읽지 못한 행의 ID도 예약한다.
          const reserved = new Set(ids.map(({ instanceId }) => instanceId));
          const listed = rows.flatMap(({ agent }) => Option.toArray(agent));
          const safe = new Set(
            listed.filter((agent) => {
              if (agent.kind !== "team") return true;
              const pair = teamAgentIds(agent);
              return (
                pair !== undefined &&
                !reserved.has(
                  agent.instanceId === pair.instanceId ? pair.legacyInstanceId : pair.instanceId,
                )
              );
            }),
          );
          return {
            revision,
            agents: [...safe],
            installed: installed.flatMap((row) => Option.toArray(decodeInstalledAgent(row))),
            ...(connectable && {
              connectable: connectable.flatMap((row) => Option.toArray(decodeConnectable(row))),
            }),
            unreadable: rows.flatMap(({ instanceId, agent }) =>
              Option.isNone(agent) || !safe.has(agent.value) ? [instanceId] : [],
            ),
          };
        }),
      ),
    ),
  );

const decodeEngineRows = Schema.decodeUnknownEffect(
  Schema.fromJsonString(
    Schema.Struct({
      revision: TrimmedNonEmptyString,
      engines: Schema.Array(Schema.Unknown),
      keepAwake: Schema.NullOr(Schema.Boolean),
    }),
  ),
);
// What decides which instance a row writes; a row that cannot be read this far rejects the list.
const decodeEngineKeys = Schema.decodeUnknownEffect(
  Schema.Array(
    Schema.Struct({
      instanceId: ProviderInstanceId,
      driver: ProviderDriverKind,
      account: NablaEngineRow.fields.account,
    }),
  ),
);
const decodeEngine = Schema.decodeUnknownOption(NablaEngineRow);

/** Why a row would land on an instance it does not name; undefined when it cannot. */
const engineKeyProblem = (row: {
  readonly instanceId: string;
  readonly driver: string;
  readonly account: string;
}): string | undefined => {
  if (isNablaInstanceId(row.instanceId)) return "names a Nabla agent's instance";
  switch (row.account) {
    case "default":
      return row.instanceId === row.driver ? undefined : "is not its driver's default instance";
    case "second":
      return isNablaHubInstanceId(row.instanceId) ? undefined : "is a second account without hub-";
    case "harness":
      return isNablaHubInstanceId(row.instanceId) && row.driver === NABLA_HARNESS_DRIVER
        ? undefined
        : "is a harness without hub- or on another driver";
    default:
      return isNablaHubInstanceId(row.instanceId) ? "is an added instance with hub-" : undefined;
  }
};

/**
 * Interface 4.8: a row whose `instanceId`, `driver` or `account` cannot be read, is a Nabla agent's,
 * does not match its account or repeats another row's `instanceId` rejects the whole list, since it
 * could switch the wrong instance. Any other row the engine cannot read is left out, as are a second
 * account the driver cannot have and a harness without an id or a way to start it.
 */
const decodeEngines = (body: string) =>
  decodeEngineRows(body).pipe(
    Effect.flatMap(({ revision, engines, keepAwake }) =>
      decodeEngineKeys(engines).pipe(
        Effect.flatMap((keys) => {
          const seen = new Set<string>();
          for (const key of keys) {
            const problem =
              engineKeyProblem(key) ?? (seen.has(key.instanceId) ? "is listed twice" : undefined);
            if (problem !== undefined) {
              return Effect.fail(
                new Schema.SchemaError(
                  new SchemaIssue.InvalidValue({ message: `Engine ${key.instanceId} ${problem}.` }),
                ),
              );
            }
            seen.add(key.instanceId);
          }
          const rows = keys.map(({ instanceId }, index) => {
            const row = decodeEngine(engines[index]);
            return {
              instanceId,
              row: Option.filter(row, (engine) =>
                engine.account === "harness"
                  ? engine.harness != null && engine.launch != null
                  : engine.account !== "second" ||
                    (engine.homePath !== null &&
                      NABLA_SECOND_ACCOUNT_DRIVERS.includes(engine.driver)),
              ),
            };
          });
          return Effect.succeed({
            revision,
            keepAwake,
            engines: rows.flatMap(({ row }) => Option.toArray(row)),
            unreadable: rows.flatMap(({ instanceId, row }) =>
              Option.isNone(row) ? [instanceId] : [],
            ),
          });
        }),
      ),
    ),
  );
const decodeOverlay = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaOverlay));
const decodeAdmission = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaAdmissionDecision));
const decodeMemorySearch = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaMemorySearchResponse),
);
const decodeMemoryEntry = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaMemoryEntryResponse),
);
const decodeMemoryForget = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaMemoryForgetResponse),
);
const decodeMemoryAsk = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaMemoryAskResponse));
const decodeMemoryCapture = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaMemoryCaptureResponse),
);
const decodeMemoryStart = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaMemoryStartResponse),
);
const decodeNextPlan = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaNextPlanResponse));
const decodeSkillsSearch = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaSkillsSearchResponse),
);
const decodeSkill = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaSkill));
const decodeSkillSave = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaSkillSaveResponse));
const decodeToolsSearch = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaToolsSearchResponse),
);
const decodeTool = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaTool));
const decodeToolSave = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaToolSaveResponse));
const decodeToolCheck = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaToolCheckResponse));
const decodeToolCall = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaToolCallResponse));
const decodeInboxSubmit = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaInboxSubmitResponse),
);
const decodeTeams = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaTeamsResponse));
const decodeTeamRunReceipt = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaTeamRunRequestReceipt),
);
const decodeRunRequestState = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaRunRequestState),
);
const decodeRunState = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaRunState));
const decodeRunCancel = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaRunCancelResponse));
const decodeUsageReceipt = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaUsageReportReceipt),
);
const decodeOrgThreads = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaOrgThreadsResponse));
const decodeOrgSessions = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaOrgSessionsResponse),
);
const decodeOrgMessageSend = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaOrgMessageSendResponse),
);
const decodeOrgClaims = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaOrgClaimsResponse));
const decodeOrgClaim = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaOrgClaimResponse));
const decodeOrgClaimRelease = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaOrgClaimReleaseResponse),
);
const decodeMemoryCore = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaMemoryCoreResponse));
const decodeEvalsSearch = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaEvalsSearchResponse),
);
const decodeEvalDetail = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaEvalDetail));
const decodeRoutines = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaRoutinesResponse));
const decodeRoutineRead = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaRoutineReadResponse),
);
const decodeRoutineMutation = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaRoutineMutationResponse),
);
const decodeRoutineProposals = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaRoutineProposalsResponse),
);
const decodeTasks = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaTasksResponse));
const decodeSpendStatus = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaSpendStatusResponse),
);
const decodeRunsList = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaRunsListResponse));
const decodeApps = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaAppsResponse));
const decodeAgentKit = Schema.decodeUnknownEffect(Schema.fromJsonString(NablaAgentKitResponse));
const decodeAgentsCheck = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaAgentsCheckResponse),
);
const decodeNetworkTeam = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaNetworkTeamResponse),
);
const decodeNetworkSend = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaNetworkSendResponse),
);
const decodeNetworkInbox = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaNetworkInboxResponse),
);
const decodeNetworkStatus = Schema.decodeUnknownEffect(
  Schema.fromJsonString(NablaNetworkStatusResponse),
);

// Interface 4.3: the thread, run and attempt ids Nabla takes.
const NABLA_ID_CHARACTERS = /^[A-Za-z0-9][A-Za-z0-9_.:%-]*$/u;
const MAX_THREAD_ID_LENGTH = 153;
const MAX_RUN_ID_LENGTH = 512;

/**
 * An engine id as Nabla takes it: unchanged when it fits, else `h-` (which starts no engine id) and
 * its SHA-256 in base 36, the same on every route. A delegated child's ids hold the key its caller
 * chose. Lowercase letters and digits stay readable in Nabla's audit, which masks long hex runs.
 */
const wireId = (id: string, maxLength: number) =>
  id.length <= maxLength && NABLA_ID_CHARACTERS.test(id)
    ? id
    : `h-${BigInt(`0x${NodeCrypto.createHash("sha256").update(id).digest("hex")}`).toString(36)}`;
const wireThreadId = (threadId: string) => wireId(threadId, MAX_THREAD_ID_LENGTH);
const wireNullable = (id: string | null, maxLength: number) =>
  id === null ? null : wireId(id, maxLength);
const withWireThreadId = <Request extends { readonly threadId: string }>(request: Request) => ({
  ...request,
  threadId: wireThreadId(request.threadId),
});

// URL parsing would resolve `.` or `..` into another Nabla route; callers validate ids first.
const pathSegment = (value: string) =>
  value === "" || value === "." || value === ".."
    ? Effect.die(new Error("A Nabla id cannot be empty, '.' or '..'."))
    : Effect.succeed(encodeURIComponent(value));

const make = Effect.gen(function* () {
  const config = yield* NablaConfig.NablaConfig;
  const fileSystem = yield* FileSystem.FileSystem;
  const httpClient = yield* HttpClient.HttpClient;
  const peer = yield* NablaLoopbackPeer.NablaLoopbackPeer;
  // Node's fetch takes undici's `dispatcher`; @types/node names an older undici's Dispatcher type.
  const requestInit = {
    redirect: "manual",
    dispatcher: peer.dispatcher,
  } as unknown as RequestInit;
  const routePrefix = `/api/connections/${config.connectionId}/engine`;
  // The registry polls the same list, so a left-out agent is logged when that set changes.
  const lastUnreadable = yield* Ref.make("");
  const lastUnreadableEngines = yield* Ref.make("");

  // Read on every call so a rotated key applies at once; the value stays in this request.
  const connectionKey = (keyFile: string) =>
    fileSystem.readFileString(keyFile).pipe(
      Effect.mapError(
        (cause) =>
          new NablaControlPlaneNotConfiguredError({ reason: "key_file_unreadable", cause }),
      ),
      Effect.map((content) => content.trim()),
      Effect.filterOrFail(
        (key) => key.length > 0,
        () => new NablaControlPlaneNotConfiguredError({ reason: "key_file_empty" }),
      ),
    );

  // Untraced: each public operation below owns the span for its call.
  const send = Effect.fnUntraced(
    function* <A>(
      operation: NablaControlPlaneOperation,
      request: HttpClientRequest.HttpClientRequest,
      decode: (body: string) => Effect.Effect<A, Schema.SchemaError>,
    ) {
      if (config.controlPlaneUrl === undefined) {
        return yield* new NablaControlPlaneNotConfiguredError({ reason: "url_unset" });
      }
      if (config.connectionKeyFile === undefined) {
        return yield* new NablaControlPlaneNotConfiguredError({ reason: "key_file_unset" });
      }
      const key = yield* connectionKey(config.connectionKeyFile);
      const response = yield* httpClient.execute(
        request.pipe(
          HttpClientRequest.prependUrl(`${config.controlPlaneUrl}${routePrefix}`),
          HttpClientRequest.acceptJson,
          HttpClientRequest.setHeader(CONNECTION_KEY_HEADER, key),
        ),
      );
      const body = yield* response.text;
      if (response.status < 200 || response.status >= 300) {
        return yield* NablaControlPlaneHttpError.fromResponse(operation, response.status, body);
      }
      return yield* decode(body).pipe(
        Effect.mapError(
          (cause) =>
            new NablaControlPlaneDecodeError({ operation, status: response.status, cause }),
        ),
      );
    },
    (effect, operation) => Effect.timeout(effect, requestTimeout(operation)),
    (effect, operation) =>
      Effect.catchTags(effect, {
        TimeoutError: () =>
          Effect.fail(new NablaControlPlaneUnreachableError({ operation, reason: "timeout" })),
        HttpClientError: (error) => {
          const cause = "cause" in error.reason ? error.reason.cause : undefined;
          return Effect.fail(
            new NablaControlPlaneUnreachableError({
              operation,
              reason: NablaLoopbackPeer.isPeerNotVerified(cause) ? "peer_unverified" : "transport",
              ...(cause !== undefined ? { cause } : {}),
            }),
          );
        },
      }),
    // A followed redirect would carry the connection key to the redirect's target. Every
    // connection is checked to reach this user's process before the key is written to it.
    Effect.provideService(FetchHttpClient.RequestInit, requestInit),
    Effect.updateService(Headers.CurrentRedactedNames, (names) => [
      ...names,
      CONNECTION_KEY_HEADER,
    ]),
  );

  const postJson = (path: string, body: unknown) =>
    HttpClientRequest.post(path).pipe(HttpClientRequest.bodyJsonUnsafe(body));
  const putJson = (path: string, body: unknown) =>
    HttpClientRequest.put(path).pipe(HttpClientRequest.bodyJsonUnsafe(body));

  return NablaControlPlane.of({
    listAgents: Effect.fn("NablaControlPlane.listAgents")(function* () {
      const { unreadable, ...listed } = yield* send(
        "listAgents",
        HttpClientRequest.get("/agents"),
        decodeAgents,
      );
      const key = unreadable.join(" ");
      if ((yield* Ref.getAndSet(lastUnreadable, key)) !== key && unreadable.length > 0) {
        yield* Effect.logWarning("Left out Nabla agents this engine cannot read", {
          instanceIds: unreadable,
        });
      }
      return listed;
    }),
    listEngines: Effect.fn("NablaControlPlane.listEngines")(function* () {
      const { unreadable, ...listed } = yield* send(
        "listEngines",
        HttpClientRequest.get("/engines"),
        decodeEngines,
      );
      const key = unreadable.join(" ");
      if ((yield* Ref.getAndSet(lastUnreadableEngines, key)) !== key && unreadable.length > 0) {
        yield* Effect.logWarning("Left out Nabla engines this engine cannot read", {
          instanceIds: unreadable,
        });
      }
      return listed;
    }),
    overlay: Effect.fn("NablaControlPlane.overlay")(function (request) {
      return send("overlay", postJson("/overlay", withWireThreadId(request)), decodeOverlay);
    }),
    admit: Effect.fn("NablaControlPlane.admit")(function (request) {
      const body: NablaAdmissionRequest = {
        ...request,
        threadId: wireNullable(request.threadId, MAX_THREAD_ID_LENGTH),
        runId: wireNullable(request.runId, MAX_RUN_ID_LENGTH),
        attemptId: wireNullable(request.attemptId, MAX_RUN_ID_LENGTH),
        parentThreadId: wireNullable(request.parentThreadId, MAX_THREAD_ID_LENGTH),
        lineage:
          request.lineage === null
            ? null
            : {
                ...request.lineage,
                rootThreadId: wireNullable(request.lineage.rootThreadId, MAX_THREAD_ID_LENGTH),
                ancestors: request.lineage.ancestors.map(wireThreadId),
                launchedByThreadId: wireNullable(
                  request.lineage.launchedByThreadId,
                  MAX_THREAD_ID_LENGTH,
                ),
              },
        delegatedFromThreadId: wireNullable(request.delegatedFromThreadId, MAX_THREAD_ID_LENGTH),
      };
      return send("admit", postJson("/admit", body), decodeAdmission);
    }),
    memorySearch: Effect.fn("NablaControlPlane.memorySearch")(function (request) {
      return send(
        "memorySearch",
        postJson("/memory/search", withWireThreadId(request)),
        decodeMemorySearch,
      );
    }),
    memoryRead: Effect.fn("NablaControlPlane.memoryRead")(function* ({
      entryId,
      threadId,
      agentId,
    }) {
      const request = HttpClientRequest.get(`/memory/${yield* pathSegment(entryId)}`).pipe(
        HttpClientRequest.setUrlParams({ threadId: wireThreadId(threadId), agentId }),
      );
      return yield* send("memoryRead", request, decodeMemoryEntry);
    }),
    memoryAsk: Effect.fn("NablaControlPlane.memoryAsk")(function* ({ entryId, ...request }) {
      return yield* send(
        "memoryAsk",
        postJson(`/memory/${yield* pathSegment(entryId)}/ask`, withWireThreadId(request)),
        decodeMemoryAsk,
      );
    }),
    memoryWrite: Effect.fn("NablaControlPlane.memoryWrite")(function (request) {
      return send("memoryWrite", postJson("/memory", withWireThreadId(request)), decodeMemoryEntry);
    }),
    memoryForget: Effect.fn("NablaControlPlane.memoryForget")(function* ({
      entryId,
      threadId,
      agentId,
    }) {
      const request = HttpClientRequest.delete(`/memory/${yield* pathSegment(entryId)}`).pipe(
        HttpClientRequest.setUrlParams({ threadId: wireThreadId(threadId), agentId }),
      );
      return yield* send("memoryForget", request, decodeMemoryForget);
    }),
    memoryCapture: Effect.fn("NablaControlPlane.memoryCapture")(function (request) {
      return send(
        "memoryCapture",
        postJson("/memory/capture", {
          ...withWireThreadId(request),
          turnId: wireId(request.turnId, MAX_RUN_ID_LENGTH),
        }),
        decodeMemoryCapture,
      );
    }),
    memoryStart: Effect.fn("NablaControlPlane.memoryStart")(function (request) {
      const { previousThreadId: previous } = request;
      return send(
        "memoryStart",
        postJson("/memory/start", {
          ...withWireThreadId(request),
          ...(previous === undefined ? {} : { previousThreadId: wireThreadId(previous) }),
        }),
        decodeMemoryStart,
      );
    }),
    nextPlan: Effect.fn("NablaControlPlane.nextPlan")(function (request) {
      return send("nextPlan", postJson("/next-plan", withWireThreadId(request)), decodeNextPlan);
    }),
    skillsSearch: Effect.fn("NablaControlPlane.skillsSearch")(function (request) {
      return send("skillsSearch", postJson("/skills/search", request), decodeSkillsSearch);
    }),
    skillsRead: Effect.fn("NablaControlPlane.skillsRead")(function* ({ name }) {
      return yield* send(
        "skillsRead",
        HttpClientRequest.get(`/skills/${yield* pathSegment(name)}`),
        decodeSkill,
      );
    }),
    skillsSave: Effect.fn("NablaControlPlane.skillsSave")(function (request) {
      return send("skillsSave", postJson("/skills", withWireThreadId(request)), decodeSkillSave);
    }),
    toolsSearch: Effect.fn("NablaControlPlane.toolsSearch")(function (request) {
      return send("toolsSearch", postJson("/tools/search", request), decodeToolsSearch);
    }),
    toolsRead: Effect.fn("NablaControlPlane.toolsRead")(function* ({ id }) {
      return yield* send(
        "toolsRead",
        HttpClientRequest.get(`/tools/${yield* pathSegment(id)}`),
        decodeTool,
      );
    }),
    toolsSave: Effect.fn("NablaControlPlane.toolsSave")(function (request) {
      return send("toolsSave", postJson("/tools", withWireThreadId(request)), decodeToolSave);
    }),
    toolsCheck: Effect.fn("NablaControlPlane.toolsCheck")(function (request) {
      return send("toolsCheck", postJson("/tools", { ...request, check: true }), decodeToolCheck);
    }),
    toolsCall: Effect.fn("NablaControlPlane.toolsCall")(function (request) {
      return send("toolsCall", postJson("/tools/call", withWireThreadId(request)), decodeToolCall);
    }),
    inboxSubmit: Effect.fn("NablaControlPlane.inboxSubmit")(function (request) {
      return send("inboxSubmit", postJson("/inbox", withWireThreadId(request)), decodeInboxSubmit);
    }),
    teamsList: Effect.fn("NablaControlPlane.teamsList")(function () {
      return send("teamsList", HttpClientRequest.get("/teams"), decodeTeams);
    }),
    teamRunRequest: Effect.fn("NablaControlPlane.teamRunRequest")(function* ({ teamId, ...body }) {
      return yield* send(
        "teamRunRequest",
        postJson(`/teams/${yield* pathSegment(teamId)}/run-requests`, withWireThreadId(body)),
        decodeTeamRunReceipt,
      );
    }),
    runRequestStatus: Effect.fn("NablaControlPlane.runRequestStatus")(function* ({
      requestId,
      threadId,
      agentId,
    }) {
      const request = HttpClientRequest.get(`/run-requests/${yield* pathSegment(requestId)}`).pipe(
        HttpClientRequest.setUrlParams({ threadId: wireThreadId(threadId), agentId }),
      );
      return yield* send("runRequestStatus", request, decodeRunRequestState);
    }),
    // `runId` here is a team run Nabla named, never an engine run.
    runStatus: Effect.fn("NablaControlPlane.runStatus")(function* ({ runId, threadId, agentId }) {
      const request = HttpClientRequest.get(`/runs/${yield* pathSegment(runId)}`).pipe(
        HttpClientRequest.setUrlParams({ threadId: wireThreadId(threadId), agentId }),
      );
      return yield* send("runStatus", request, decodeRunState);
    }),
    runCancel: Effect.fn("NablaControlPlane.runCancel")(function* ({ runId, threadId, agentId }) {
      return yield* send(
        "runCancel",
        postJson(`/runs/${yield* pathSegment(runId)}/cancel`, {
          threadId: wireThreadId(threadId),
          agentId,
        }),
        decodeRunCancel,
      );
    }),
    // The same ids the door saw (4.3), so Nabla joins a turn's counts to its admission.
    usageReport: Effect.fn("NablaControlPlane.usageReport")(function (request) {
      const body: NablaUsageReport = {
        ...request,
        threadId: wireThreadId(request.threadId),
        runId: wireNullable(request.runId, MAX_RUN_ID_LENGTH),
        attemptId: wireNullable(request.attemptId, MAX_RUN_ID_LENGTH),
        providerTurnId: wireId(request.providerTurnId, MAX_RUN_ID_LENGTH),
        parentThreadId: wireNullable(request.parentThreadId, MAX_THREAD_ID_LENGTH),
      };
      return send("usageReport", postJson("/usage", body), decodeUsageReceipt);
    }),
    orgThreads: Effect.fn("NablaControlPlane.orgThreads")(function () {
      return send("orgThreads", HttpClientRequest.get("/org/threads"), decodeOrgThreads);
    }),
    orgSessions: Effect.fn("NablaControlPlane.orgSessions")(function ({ threadId, agentId }) {
      const request = HttpClientRequest.get("/org/sessions").pipe(
        HttpClientRequest.setUrlParams({ threadId: wireThreadId(threadId), agentId }),
      );
      return send("orgSessions", request, decodeOrgSessions);
    }),
    orgMessageSend: Effect.fn("NablaControlPlane.orgMessageSend")(function (request) {
      return send(
        "orgMessageSend",
        postJson("/org/messages", withWireThreadId(request)),
        decodeOrgMessageSend,
      );
    }),
    orgClaims: Effect.fn("NablaControlPlane.orgClaims")(function ({
      threadId,
      agentId,
      path,
      taskRef,
    }) {
      const request = HttpClientRequest.get("/org/claims").pipe(
        HttpClientRequest.setUrlParams({
          threadId: wireThreadId(threadId),
          agentId,
          ...(path === undefined ? {} : { path }),
          ...(taskRef === undefined ? {} : { taskRef }),
        }),
      );
      return send("orgClaims", request, decodeOrgClaims);
    }),
    orgClaim: Effect.fn("NablaControlPlane.orgClaim")(function (request) {
      return send("orgClaim", postJson("/org/claims", withWireThreadId(request)), decodeOrgClaim);
    }),
    orgClaimRelease: Effect.fn("NablaControlPlane.orgClaimRelease")(function* ({
      claimId,
      threadId,
      agentId,
    }) {
      const request = HttpClientRequest.delete(`/org/claims/${yield* pathSegment(claimId)}`).pipe(
        HttpClientRequest.setUrlParams({ threadId: wireThreadId(threadId), agentId }),
      );
      return yield* send("orgClaimRelease", request, decodeOrgClaimRelease);
    }),
    memoryCore: Effect.fn("NablaControlPlane.memoryCore")(function ({ threadId, agentId }) {
      const request = HttpClientRequest.get("/memory-core").pipe(
        HttpClientRequest.setUrlParams({ threadId: wireThreadId(threadId), agentId }),
      );
      return send("memoryCore", request, decodeMemoryCore);
    }),
    evalsSearch: Effect.fn("NablaControlPlane.evalsSearch")(function (request) {
      return send("evalsSearch", postJson("/evals/search", request), decodeEvalsSearch);
    }),
    evalsRead: Effect.fn("NablaControlPlane.evalsRead")(function* ({ evalId }) {
      return yield* send(
        "evalsRead",
        HttpClientRequest.get(`/evals/${yield* pathSegment(evalId)}`),
        decodeEvalDetail,
      );
    }),
    routinesList: Effect.fn("NablaControlPlane.routinesList")(function ({ mode, enabled }) {
      const request = HttpClientRequest.get("/routines").pipe(
        HttpClientRequest.setUrlParams({
          ...(mode === undefined ? {} : { mode }),
          ...(enabled === undefined ? {} : { enabled: enabled ? "true" : "false" }),
        }),
      );
      return send("routinesList", request, decodeRoutines);
    }),
    routineRead: Effect.fn("NablaControlPlane.routineRead")(function* ({ routineId }) {
      return yield* send(
        "routineRead",
        HttpClientRequest.get(`/routines/${yield* pathSegment(routineId)}`),
        decodeRoutineRead,
      );
    }),
    routineCreate: Effect.fn("NablaControlPlane.routineCreate")(function (request) {
      return send(
        "routineCreate",
        postJson("/routines", withWireThreadId(request)),
        decodeRoutineMutation,
      );
    }),
    routineUpdate: Effect.fn("NablaControlPlane.routineUpdate")(function* ({ routineId, ...body }) {
      return yield* send(
        "routineUpdate",
        putJson(`/routines/${yield* pathSegment(routineId)}`, withWireThreadId(body)),
        decodeRoutineMutation,
      );
    }),
    routineProposals: Effect.fn("NablaControlPlane.routineProposals")(function ({
      routineId,
      status,
      limit,
    }) {
      const request = HttpClientRequest.get("/routines/proposals").pipe(
        HttpClientRequest.setUrlParams({
          ...(routineId === undefined ? {} : { routineId }),
          ...(status === undefined ? {} : { status }),
          ...(limit === undefined ? {} : { limit: String(limit) }),
        }),
      );
      return send("routineProposals", request, decodeRoutineProposals);
    }),
    tasksList: Effect.fn("NablaControlPlane.tasksList")(function ({
      threadId,
      agentId,
      phase,
      status,
      kind,
      manager,
      executor,
      limit,
    }) {
      const request = HttpClientRequest.get("/tasks").pipe(
        HttpClientRequest.setUrlParams({
          threadId: wireThreadId(threadId),
          agentId,
          ...(phase === undefined ? {} : { phase }),
          ...(status === undefined ? {} : { status }),
          ...(kind === undefined ? {} : { kind }),
          ...(manager === undefined ? {} : { manager }),
          ...(executor === undefined ? {} : { executor }),
          ...(limit === undefined ? {} : { limit: String(limit) }),
        }),
      );
      return send("tasksList", request, decodeTasks);
    }),
    spendStatus: Effect.fn("NablaControlPlane.spendStatus")(function () {
      return send("spendStatus", HttpClientRequest.get("/spend"), decodeSpendStatus);
    }),
    runsList: Effect.fn("NablaControlPlane.runsList")(function ({ threadId, agentId, limit }) {
      const request = HttpClientRequest.get("/runs").pipe(
        HttpClientRequest.setUrlParams({
          threadId: wireThreadId(threadId),
          agentId,
          ...(limit === undefined ? {} : { limit: String(limit) }),
        }),
      );
      return send("runsList", request, decodeRunsList);
    }),
    appsList: Effect.fn("NablaControlPlane.appsList")(function ({
      agentId,
      query,
      category,
      limit,
    }) {
      const request = HttpClientRequest.get("/apps").pipe(
        HttpClientRequest.setUrlParams({
          ...(agentId === undefined ? {} : { agentId }),
          ...(query === undefined ? {} : { query }),
          ...(category === undefined ? {} : { category }),
          ...(limit === undefined ? {} : { limit: String(limit) }),
        }),
      );
      return send("appsList", request, decodeApps);
    }),
    agentKit: Effect.fn("NablaControlPlane.agentKit")(function (request) {
      return send("agentKit", postJson("/agents/kit", request), decodeAgentKit);
    }),
    agentsCheck: Effect.fn("NablaControlPlane.agentsCheck")(function (request) {
      return send(
        "agentsCheck",
        postJson("/agents/kit", { ...request, check: true }),
        decodeAgentsCheck,
      );
    }),
    networkTeam: Effect.fn("NablaControlPlane.networkTeam")(function ({
      threadId,
      agentId,
      threadTitle,
      filter,
    }) {
      const request = HttpClientRequest.get("/network/team").pipe(
        HttpClientRequest.setUrlParams({
          threadId: wireThreadId(threadId),
          agentId,
          ...(threadTitle ? { threadTitle } : {}),
          ...(filter ? { filter } : {}),
        }),
      );
      return send("networkTeam", request, decodeNetworkTeam);
    }),
    networkSend: Effect.fn("NablaControlPlane.networkSend")(function (request) {
      return send(
        "networkSend",
        postJson("/network/messages", withWireThreadId(request)),
        decodeNetworkSend,
      );
    }),
    networkInbox: Effect.fn("NablaControlPlane.networkInbox")(function (request) {
      return send(
        "networkInbox",
        postJson("/network/inbox", withWireThreadId(request)),
        decodeNetworkInbox,
      );
    }),
    networkStatus: Effect.fn("NablaControlPlane.networkStatus")(function ({
      threadId,
      agentId,
      ids,
    }) {
      const request = HttpClientRequest.get("/network/messages").pipe(
        HttpClientRequest.setUrlParams({
          threadId: wireThreadId(threadId),
          agentId,
          ids: ids.join(","),
        }),
      );
      return send("networkStatus", request, decodeNetworkStatus);
    }),
  });
});

/** The control plane with the host's peer check; `layerWithoutPeer` takes the check from outside. */
export const layerWithoutPeer = Layer.effect(NablaControlPlane, make);
export const layer = layerWithoutPeer.pipe(Layer.provide(NablaLoopbackPeer.layer));

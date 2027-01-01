import * as Schema from "effect/Schema";
import * as Struct from "effect/Struct";

import { NonNegativeInt, TrimmedNonEmptyString } from "./baseSchemas.ts";
import {
  NABLA_KIT_MAX_FIELDS,
  NABLA_KIT_MAX_STEPS,
  NABLA_KIT_STEP_MAX_LENGTH,
  NablaAgentKitResponse,
  NablaKitRole,
  NablaKitStakes,
  NablaProfileFields,
  NablaAppsResponse,
  NablaNetworkInboxResponse,
  NablaNetworkSendResponse,
  NablaNetworkStatusResponse,
  NablaNetworkTeamResponse,
  NablaEvalDetail,
  NablaEvalSummary,
  NablaInboxQuestionFields,
  NablaInstanceId,
  NablaLockedMemory,
  NablaMemoryCategory,
  NablaMemoryCoreBlock,
  NablaMemoryEntry,
  NablaMemoryKind,
  NablaOrgClaim,
  NablaOrgClaimsResponse,
  NablaOrgClaimReleaseResponse,
  NablaOrgProjectsRequest,
  NablaOrgProjectsResponse,
  NablaOrgProjectCreateRequest,
  NablaOrgProjectCreateResponse,
  NablaOrgProjectUpdateRequest,
  NablaOrgProjectRef,
  NablaOrgProjectResponse,
  NablaOrgProjectMoveRequest,
  NablaOrgProjectMoveResponse,
  NablaOrgTodo,
  NablaOrgTodosRequest,
  NablaOrgTodosResponse,
  NablaOrgTodoAddRequest,
  NablaOrgTodoAddResponse,
  NablaOrgTodoUpdateRequest,
  NablaOrgTodoUpdateResponse,
  NablaOrgMessageKind,
  NablaOrgMessageSendResponse,
  NablaOrgRequestId,
  NablaOrgSessionsResponse,
  NablaRoutineConversation,
  NablaRoutineDetail,
  NablaRoutineEveryMinutes,
  NablaRoutineLimitsInput,
  NablaRoutineMissedPolicy,
  NablaRoutineMode,
  NablaRoutineNotifyWhen,
  NablaRoutinePermission,
  NablaRoutineProposal,
  NablaRoutineProposalStatus,
  NablaRoutineRequested,
  NablaRoutineRest,
  NablaRoutineRunsIn,
  NablaRoutineSaved,
  NablaRoutineTriggerKind,
  NablaRoutineWebhook,
  NablaRoutinesResponse,
  NablaRunRequestState,
  NablaRunState,
  NablaRunStatus,
  NablaRunsListResponse,
  NablaSkillSummary,
  NablaSpendStatusResponse,
  NablaTeam,
  NablaTeamPermission,
  NablaTaskBoardItem,
  NablaTaskKind,
  NablaTaskPhase,
  NablaTaskStatus,
  NablaTasksCounts,
} from "./nabla.ts";
import { clampedPositiveInt } from "./orchestratorMcp.ts";
import { RuntimeMode } from "./providerPolicy.ts";

// Schemas of the `nabla_*` MCP tools (interface section 10). They call Nabla as the calling thread.

const SEARCH_MAX_LIMIT = 20;

/**
 * A `nabla_*` tool call Nabla refused, or that could not reach Nabla. `agent_unknown`: the caller
 * runs on a `nabla-*` instance this engine does not list, so it cannot act as any agent.
 */
export class NablaMcpFailure extends Schema.TaggedError<NablaMcpFailure>()("NablaMcpFailure", {
  code: Schema.Literals([
    "invalid_request",
    "not_found",
    "not_in_organization",
    "forbidden",
    "agent_unknown",
    "nabla_unavailable",
  ]),
  message: Schema.String,
  hint: Schema.optionalKey(Schema.String),
}) {}

const SearchLimit = Schema.optional(clampedPositiveInt(SEARCH_MAX_LIMIT)).annotate({
  description: `Max ${SEARCH_MAX_LIMIT}. Default 10.`,
});

// Ids stay plain strings here: the handler checks them with Nabla's path rules, so a bad one is
// a typed tool failure instead of an argument error.

const NablaMcpAgent = Schema.Struct({
  ...NablaProfileFields,
  instanceId: NablaInstanceId,
  name: Schema.String,
  description: Schema.String,
  /** The model the agent is bound to; null leaves it to the instance. */
  model: Schema.NullOr(TrimmedNonEmptyString),
  /** The broadest runtime mode its threads run at; null for no limit. */
  runtimeModeCeiling: Schema.NullOr(RuntimeMode),
  delegatable: Schema.Boolean,
  available: Schema.Boolean,
  reason: Schema.optionalKey(Schema.String),
});
export type NablaMcpAgent = typeof NablaMcpAgent.Type;

export const NablaMcpAgentsListResult = Schema.Struct({ agents: Schema.Array(NablaMcpAgent) });
export type NablaMcpAgentsListResult = typeof NablaMcpAgentsListResult.Type;

export const NablaMcpMemorySearchInput = Schema.Struct({
  query: Schema.String,
  category: Schema.optional(NablaMemoryCategory),
  limit: SearchLimit,
});
export type NablaMcpMemorySearchInput = typeof NablaMcpMemorySearchInput.Type;

/** One row of the list an agent picks from. `nabla_memory_read` answers the whole entry. */
export const NablaMcpMemoryRow = NablaMemoryEntry.mapFields(
  ({ createdAt: _createdAt, source, tags, ...fields }) => ({
    ...fields,
    tags: Schema.optionalKey(tags),
    /** Only on an owner's note (`kind: "note"`): its file. */
    source: Schema.optionalKey(source),
  }),
);
export type NablaMcpMemoryRow = typeof NablaMcpMemoryRow.Type;

export const NablaMcpMemorySearchResult = Schema.Struct({
  entries: Schema.Array(NablaMcpMemoryRow),
  locked: Schema.optional(Schema.Array(NablaLockedMemory)),
  note: Schema.String,
});
export type NablaMcpMemorySearchResult = typeof NablaMcpMemorySearchResult.Type;

export const NablaMcpMemoryEntryInput = Schema.Struct({
  entryId: Schema.String.annotate({ description: "An entry `id` from Nabla memory." }),
});
export type NablaMcpMemoryEntryInput = typeof NablaMcpMemoryEntryInput.Type;

export const NablaMcpMemoryReadInput = Schema.Struct({
  ...NablaMcpMemoryEntryInput.fields,
  reason: Schema.optional(TrimmedNonEmptyString).annotate({
    description:
      "Only for a locked memory: why your task needs it, in one or two sentences. A person reads this and decides.",
  }),
});
export type NablaMcpMemoryReadInput = typeof NablaMcpMemoryReadInput.Type;

/** `entry`, or `locked` while a person has not allowed it. */
export const NablaMcpMemoryReadResult = Schema.Struct({
  entry: Schema.optional(NablaMemoryEntry),
  locked: Schema.optional(
    Schema.Struct({ ...NablaLockedMemory.fields, state: Schema.Literals(["waiting", "refused"]) }),
  ),
  note: Schema.String,
});
export type NablaMcpMemoryReadResult = typeof NablaMcpMemoryReadResult.Type;

export const NablaMcpMemoryWriteInput = Schema.Struct({
  title: TrimmedNonEmptyString,
  body: TrimmedNonEmptyString,
  category: NablaMemoryCategory.pipe(
    Schema.annotateKey({
      description:
        "decision: what was chosen and why. fact: what is true, preferences included. procedure: how something is done.",
      messageMissingKey: "Choose category: decision, fact, or procedure.",
    }),
  ),
  tags: Schema.optional(Schema.Array(TrimmedNonEmptyString)),
  kind: Schema.optional(NablaMemoryKind).annotate({
    description:
      "Default: where this thread works (the team's workspace, else the project), or personal outside a project. personal: about the user. task: only this thread. agent: private to you.",
  }),
  replaces: Schema.optional(TrimmedNonEmptyString).annotate({
    description:
      "The id of a memory this one corrects or updates. That one leaves the search results.",
  }),
});
export type NablaMcpMemoryWriteInput = typeof NablaMcpMemoryWriteInput.Type;

export const NablaMcpMemoryWriteResult = Schema.Struct({
  entry: NablaMemoryEntry,
  replaces: Schema.optionalKey(TrimmedNonEmptyString),
});
export type NablaMcpMemoryWriteResult = typeof NablaMcpMemoryWriteResult.Type;

export const NablaMcpMemoryForgetResult = Schema.Struct({
  entryId: TrimmedNonEmptyString,
  forgotten: Schema.Literal(true),
});
export type NablaMcpMemoryForgetResult = typeof NablaMcpMemoryForgetResult.Type;

export const NablaMcpSkillsSearchInput = Schema.Struct({
  query: Schema.String,
  limit: SearchLimit,
});
export type NablaMcpSkillsSearchInput = typeof NablaMcpSkillsSearchInput.Type;

export const NablaMcpSkillsSearchResult = Schema.Struct({
  skills: Schema.Array(NablaSkillSummary),
});
export type NablaMcpSkillsSearchResult = typeof NablaMcpSkillsSearchResult.Type;

export const NablaMcpSkillReadInput = Schema.Struct({
  name: Schema.String.annotate({ description: "A skill `name` from `nabla_skills_search`." }),
});
export type NablaMcpSkillReadInput = typeof NablaMcpSkillReadInput.Type;

export const NablaMcpInboxSubmitInput = Schema.Struct({
  ...NablaInboxQuestionFields,
  title: TrimmedNonEmptyString,
  body: Schema.String,
  // A plain string keeps the pattern and description in the schema agents see.
  reportKey: Schema.String.check(
    Schema.isMaxLength(128),
    Schema.isPattern(/^[A-Za-z0-9._:-]+$/u),
  ).annotate({
    description: "New key per report. Reuse only to retry.",
  }),
});
export type NablaMcpInboxSubmitInput = typeof NablaMcpInboxSubmitInput.Type;

export const NABLA_REPORT_AREAS = [
  "chat",
  "agents",
  "teams",
  "routines",
  "workspace",
  "inbox",
  "studio",
  "apps",
  "browser",
  "computer_use",
  "computers",
  "memory",
  "labs",
  "settings",
  "install",
  "update",
  "other",
] as const;
export const NABLA_REPORT_LIMITS = {
  title: 120,
  happened: 600,
  expected: 300,
  step: 160,
  workaround: 300,
} as const;
const reportText = (field: keyof typeof NABLA_REPORT_LIMITS) =>
  Schema.String.check(Schema.isMaxCodePoints(NABLA_REPORT_LIMITS[field]));
export const NablaMcpReportProblemInput = Schema.Struct({
  kind: Schema.Literals(["bug", "missing"]),
  area: Schema.Literals(NABLA_REPORT_AREAS),
  severity: Schema.Literals(["blocks", "slows", "minor"]),
  title: reportText("title").check(Schema.isMinLength(1)),
  happened: reportText("happened").check(Schema.isMinLength(1)),
  expected: Schema.optionalKey(reportText("expected")),
  steps: Schema.optionalKey(Schema.Array(reportText("step")).check(Schema.isMaxLength(6))),
  workaround: Schema.optionalKey(reportText("workaround")),
  tool: Schema.optionalKey(Schema.String),
  code: Schema.optionalKey(Schema.String),
});
export type NablaMcpReportProblemInput = typeof NablaMcpReportProblemInput.Type;
export const NablaReportSettings = Schema.Struct({
  reports: Schema.Literals(["ask", "auto", "off"]),
  review: Schema.optionalKey(Schema.Boolean),
});
export type NablaReportRequest = NablaMcpReportProblemInput & {
  readonly by: "agent";
  readonly excerpt?: string;
  readonly expected: string;
  readonly thread_id: string;
  readonly agent: { readonly provider: string; readonly model: string };
};
export const NablaReportReceipt = Schema.Struct({
  id: TrimmedNonEmptyString,
  status: Schema.Literals(["waiting", "queued", "sent", "not_sent"]),
});
export const NablaMcpReportProblemResult = Schema.Struct({
  report: Schema.Struct({ ...NablaReportReceipt.fields, title: reportText("title") }),
  next: Schema.String,
});

export const NablaReportState = Schema.Literals([
  "new",
  "needs_person",
  "planned",
  "fixed",
  "closed",
]);
export const NablaReportKind = Schema.Literals(["bug", "missing"]);
export const NablaReportSeverity = Schema.Literals(["blocks", "slows", "minor"]);
export const NablaReportActor = Schema.Literals(["agent", "person"]);
export const NablaReportOs = Schema.Literals(["windows", "macos", "linux"]);
export const NablaReportVerdict = Schema.Literals(["accept", "ask_person", "decline"]);
export const NABLA_REPORT_WHY_BY_VERDICT: Readonly<
  Record<typeof NablaReportVerdict.Type, ReadonlySet<string>>
> = {
  accept: new Set(["reproduced", "known_issue"]),
  ask_person: new Set(["wish", "touches_protection", "suspicious", "cannot_check"]),
  decline: new Set(["not_reproduced", "as_designed", "not_ours"]),
};
export const NablaReportTriage = Schema.Struct({
  area: Schema.Literals(NABLA_REPORT_AREAS),
  severity: NablaReportSeverity,
  summary: Schema.String,
  steps: Schema.Array(Schema.String),
  same_as: Schema.NullOr(Schema.String),
  suspicious: Schema.Boolean,
});
export const NablaReportReview = Schema.Struct({
  verdict: NablaReportVerdict,
  why: Schema.String,
  by: NablaReportActor,
  at: Schema.String,
  version: Schema.NullOr(Schema.String),
  note: Schema.String,
});
export const NablaReportQueueReviewItem = Schema.Struct({
  id: Schema.String,
  receipt: Schema.String,
  version: Schema.NullOr(Schema.String),
  accounts: Schema.NullOr(Schema.Number),
  received_at: Schema.NullOr(Schema.String),
});
export const NablaReportQueueAcceptedItem = Schema.Struct({
  id: Schema.String,
  receipt: Schema.String,
  version: Schema.NullOr(Schema.String),
  accounts: Schema.NullOr(Schema.Number),
  triage: Schema.NullOr(NablaReportTriage),
  review: NablaReportReview,
});
export const NablaReportQueuePlannedItem = Schema.Struct({
  id: Schema.String,
  receipt: Schema.String,
  issue: Schema.Number,
});
export const NablaReportsQueue = Schema.Struct({
  review: Schema.Array(NablaReportQueueReviewItem),
  accepted: Schema.Array(NablaReportQueueAcceptedItem),
  planned: Schema.Array(NablaReportQueuePlannedItem),
});
export type NablaReportsQueue = typeof NablaReportsQueue.Type;
export const NablaFilteredReport = Schema.Struct({
  id: Schema.String,
  receipt: Schema.String,
  received_at: Schema.NullOr(Schema.String),
  state: Schema.NullOr(NablaReportState),
  kind: Schema.NullOr(NablaReportKind),
  by: Schema.NullOr(NablaReportActor),
  os: Schema.NullOr(NablaReportOs),
  area: Schema.NullOr(Schema.Literals(NABLA_REPORT_AREAS)),
  severity: Schema.NullOr(NablaReportSeverity),
  version: Schema.NullOr(Schema.String),
  fixed_in: Schema.NullOr(Schema.String),
  issue: Schema.NullOr(Schema.Number),
  computers: Schema.NullOr(Schema.Number),
  accounts: Schema.NullOr(Schema.Number),
  triage: Schema.NullOr(NablaReportTriage),
  review: Schema.NullOr(NablaReportReview),
});
export type NablaFilteredReport = typeof NablaFilteredReport.Type;
export type NablaReportUpdateBody =
  | {
      readonly receipt: string;
      readonly review: {
        readonly verdict: typeof NablaReportVerdict.Type;
        readonly why: string;
        readonly note?: string;
      };
    }
  | { readonly receipt: string; readonly state: "planned"; readonly issue: number }
  | { readonly receipt: string; readonly state: "fixed"; readonly fixed_in: string };
export const NablaReportUpdateResult = Schema.Struct({
  id: Schema.String,
  receipt: Schema.String,
  state: Schema.NullOr(NablaReportState),
  issue: Schema.NullOr(Schema.Number),
  fixed_in: Schema.NullOr(Schema.String),
  review: Schema.NullOr(NablaReportReview),
});
export type NablaReportUpdateResult = typeof NablaReportUpdateResult.Type;

export const NablaMcpReportsListResult = Schema.Struct({
  ...NablaReportsQueue.fields,
  note: Schema.String,
});
export type NablaMcpReportsListResult = typeof NablaMcpReportsListResult.Type;
export const NablaMcpReportReadInput = Schema.Struct({
  id: Schema.String,
});
export type NablaMcpReportReadInput = typeof NablaMcpReportReadInput.Type;
export const NablaMcpReportReadResult = Schema.Struct({
  report: NablaFilteredReport,
  note: Schema.String,
});
export type NablaMcpReportReadResult = typeof NablaMcpReportReadResult.Type;
export const NablaMcpReportUpdateInput = Schema.Struct({
  id: Schema.String,
  receipt: Schema.String,
  verdict: Schema.optionalKey(NablaReportVerdict),
  why: Schema.optionalKey(Schema.String).annotate({
    description:
      "accept: reproduced|known_issue; ask_person: wish|touches_protection|suspicious|cannot_check; decline: not_reproduced|as_designed|not_ours.",
  }),
  note: Schema.optionalKey(Schema.String.check(Schema.isMaxCodePoints(160))),
  issue: Schema.optionalKey(Schema.Int.check(Schema.isGreaterThan(0))),
  fixed_in: Schema.optionalKey(TrimmedNonEmptyString),
});
export type NablaMcpReportUpdateInput = typeof NablaMcpReportUpdateInput.Type;
export const NablaMcpReportUpdateResult = NablaReportUpdateResult;
export type NablaMcpReportUpdateResult = typeof NablaMcpReportUpdateResult.Type;

export const NablaMcpTeamsListResult = Schema.Struct({ teams: Schema.Array(NablaTeam) });
export type NablaMcpTeamsListResult = typeof NablaMcpTeamsListResult.Type;

export const NablaMcpTeamRunInput = Schema.Struct({
  teamId: Schema.String.annotate({ description: "A team `id` from `nabla_teams_list`." }),
  // Nabla's `query`. The tool says `task`, as delegate_task does, so it needs no description.
  task: TrimmedNonEmptyString,
  workspace: Schema.optional(Schema.String).annotate({
    description: "Absolute folder the team works in. Omit for none.",
  }),
  permission: Schema.optional(NablaTeamPermission).annotate({
    description:
      "Default plan: read-only, answers with a plan. research: read-only, with web search. edits: may change files in `workspace`. full: no limits. Ask for the least the work needs.",
  }),
});
export type NablaMcpTeamRunInput = typeof NablaMcpTeamRunInput.Type;

export const NablaMcpTeamRunResult = Schema.Struct({
  requestId: TrimmedNonEmptyString,
  status: Schema.Literal("pending_approval"),
  approveIn: TrimmedNonEmptyString,
  next: Schema.String,
});
export type NablaMcpTeamRunResult = typeof NablaMcpTeamRunResult.Type;

export const NablaMcpRunStatusInput = Schema.Struct({
  requestId: Schema.optional(Schema.String).annotate({
    description: "From `nabla_team_run`.",
  }),
  runId: Schema.optional(Schema.String).annotate({
    description:
      "From an approved request or the card of a swarm or test. Give `requestId` or `runId`, not both.",
  }),
});
export type NablaMcpRunStatusInput = typeof NablaMcpRunStatusInput.Type;

/** `request` when asked by `requestId`, `run` when asked by `runId`. */
export const NablaMcpRunStatusResult = Schema.Struct({
  request: Schema.optionalKey(NablaRunRequestState),
  run: Schema.optionalKey(NablaRunState),
  next: Schema.String,
});
export type NablaMcpRunStatusResult = typeof NablaMcpRunStatusResult.Type;

export const NablaMcpRunCancelInput = Schema.Struct({
  runId: Schema.String.annotate({
    description: "From `nabla_run_status` or the card of a swarm or test.",
  }),
});
export type NablaMcpRunCancelInput = typeof NablaMcpRunCancelInput.Type;

export const NablaMcpRunCancelResult = Schema.Struct({
  runId: TrimmedNonEmptyString,
  status: NablaRunStatus,
});
export type NablaMcpRunCancelResult = typeof NablaMcpRunCancelResult.Type;

// Organization tools (interface 4.9 and 10). Visible only in organization project threads.

export const NablaMcpOrgSessionsResult = Schema.Struct({
  ...NablaOrgSessionsResponse.fields,
  notices: Schema.optionalKey(Schema.String),
});
export type NablaMcpOrgSessionsResult = typeof NablaMcpOrgSessionsResult.Type;

export const NablaMcpOrgMessageSendInput = Schema.Struct({
  kind: NablaOrgMessageKind,
  to: TrimmedNonEmptyString.annotate({
    description:
      "Target session address (`thread:<id>` or `shared:<sid>`) from `nabla_org_sessions`.",
  }),
  text: TrimmedNonEmptyString.annotate({ description: "At most 8 KB, a `tell` at most 2 KB." }),
  about: Schema.optional(Schema.String).annotate({
    description: "`tell`: its subject (64 chars). A later one replaces it while unread.",
  }),
  waitMinutes: Schema.optional(Schema.Number).annotate({
    description: "`ask`: 5 to 1440, else 60.",
  }),
  otherwise: Schema.optional(Schema.String).annotate({
    description: "`ask` needs it: what you do without an answer (200 chars).",
  }),
  replyTo: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "The message `id` you reply to. `answer` needs it.",
  }),
  requestId: NablaOrgRequestId.annotate({
    description: "Your idempotency key (1-64 of A-Z, a-z, 0-9, _, -). Reuse it only to retry.",
  }),
});
export type NablaMcpOrgMessageSendInput = typeof NablaMcpOrgMessageSendInput.Type;

export const NablaMcpOrgMessageSendResult = NablaOrgMessageSendResponse;
export type NablaMcpOrgMessageSendResult = typeof NablaMcpOrgMessageSendResult.Type;

export const NablaMcpOrgClaimsInput = Schema.Struct({
  path: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "Optional project-relative POSIX path pattern to filter claims.",
  }),
  taskRef: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "Optional task ref to filter claims.",
  }),
});
export type NablaMcpOrgClaimsInput = typeof NablaMcpOrgClaimsInput.Type;

export const NablaMcpOrgClaimsResult = Schema.Struct({
  ...NablaOrgClaimsResponse.fields,
  notices: Schema.optionalKey(Schema.String),
});
export type NablaMcpOrgClaimsResult = typeof NablaMcpOrgClaimsResult.Type;

export const NablaMcpOrgClaimInput = Schema.Struct({
  taskRef: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "Task ref to claim. Give `taskRef`, `paths`, or both.",
  }),
  paths: Schema.optional(Schema.Array(TrimmedNonEmptyString)).annotate({
    description:
      "Up to 20 project-relative POSIX path patterns (`*` and `**` allowed; no `..`, leading `/` or drive letter).",
  }),
  note: Schema.String.annotate({
    description: "Short note (at most 200 characters) of what you are doing.",
  }),
  requestId: NablaOrgRequestId.annotate({
    description:
      "Your own idempotency key for this claim (1-64 chars of A-Z, a-z, 0-9, _, -). Reuse only to retry the same claim.",
  }),
});
export type NablaMcpOrgClaimInput = typeof NablaMcpOrgClaimInput.Type;

export const NablaMcpOrgClaimResult = Schema.Union([
  Schema.Struct({
    state: Schema.Literal("claimed"),
    claim: NablaOrgClaim,
    notices: Schema.optionalKey(Schema.String),
  }),
  Schema.Struct({
    state: Schema.Literal("claimed_by_other"),
    heldBy: Schema.Array(NablaOrgClaim),
    note: Schema.String,
    notices: Schema.optionalKey(Schema.String),
  }),
]);
export type NablaMcpOrgClaimResult = typeof NablaMcpOrgClaimResult.Type;

export const NablaMcpOrgClaimReleaseInput = Schema.Struct({
  claimId: Schema.String.annotate({
    description: "A claim `id` from `nabla_org_claim` or `nabla_org_claims`.",
  }),
});
export type NablaMcpOrgClaimReleaseInput = typeof NablaMcpOrgClaimReleaseInput.Type;

export const NablaMcpOrgClaimReleaseResult = NablaOrgClaimReleaseResponse;
export type NablaMcpOrgClaimReleaseResult = typeof NablaMcpOrgClaimReleaseResult.Type;

/** One row of the list an agent picks from. Reading by `id`, or starting it, answers the whole to-do. */
export const NablaMcpOrgTodoRow = Schema.Struct({
  id: NablaOrgTodo.schema.fields.id,
  title: NablaOrgTodo.schema.fields.title,
  state: NablaOrgTodo.schema.fields.state,
  /** The team's id. */
  team: Schema.NullOr(Schema.String),
  /** How many `doneWhen` lines the to-do has. */
  steps: NonNegativeInt,
  revision: NablaOrgTodo.schema.fields.revision,
  session: Schema.optionalKey(Schema.Struct({ address: Schema.String, mine: Schema.Boolean })),
  links: Schema.optionalKey(NablaOrgTodo.schema.fields.links),
  wordsOfOthers: Schema.optionalKey(Schema.Literal(true)),
});
export type NablaMcpOrgTodoRow = typeof NablaMcpOrgTodoRow.Type;

export const NablaMcpOrgTodosInput = Schema.Struct({
  id: Schema.optionalKey(Schema.String).annotate({ description: "Read this to-do in full." }),
  team: NablaOrgTodosRequest.fields.team.annotate({
    description: "Team id, 'mine' for your team, or omit for the whole project.",
  }),
  state: NablaOrgTodosRequest.fields.state.annotate({ description: "Defaults to open." }),
});
export type NablaMcpOrgTodosInput = typeof NablaMcpOrgTodosInput.Type;
export const NablaMcpOrgTodosResult = Schema.Union([
  Schema.Struct({ todo: NablaOrgTodo }),
  Schema.Struct({
    team: NablaOrgTodosResponse.schema.fields.team,
    total: NonNegativeInt,
    todos: Schema.Array(NablaMcpOrgTodoRow),
  }),
]);
export type NablaMcpOrgTodosResult = typeof NablaMcpOrgTodosResult.Type;

const TODO_TITLE = { description: "At most 200 characters." };
const TODO_DONE_WHEN = { description: "At most 10 lines of 200 characters." };

export const NablaMcpOrgTodoAddInput = Schema.Struct({
  title: Schema.String.annotate(TODO_TITLE),
  doneWhen: Schema.optionalKey(Schema.Array(Schema.String)).annotate(TODO_DONE_WHEN),
  team: Schema.optionalKey(Schema.String),
  links: Schema.optionalKey(Schema.Array(Schema.String)),
  at: Schema.optionalKey(NablaOrgTodoAddRequest.fields.at),
  requestId: Schema.String.annotate({ description: "Reuse only to retry the same addition." }),
});
export type NablaMcpOrgTodoAddInput = typeof NablaMcpOrgTodoAddInput.Type;
export const NablaMcpOrgTodoAddResult = NablaOrgTodoAddResponse;
export type NablaMcpOrgTodoAddResult = typeof NablaMcpOrgTodoAddResult.Type;

export const NablaMcpOrgTodoUpdateInput = NablaOrgTodoUpdateRequest.mapFields(
  ({ threadId: _threadId, agentId: _agentId, ...fields }) => ({
    ...fields,
    baseRevision: fields.baseRevision.annotate({
      description: "The revision you read. Review the current row on stale_revision.",
    }),
    title: fields.title.annotate(TODO_TITLE),
    doneWhen: fields.doneWhen.annotate(TODO_DONE_WHEN),
    team: fields.team.annotate({ description: "Team id or 'none' to clear it." }),
    before: fields.before.annotate({ description: "Another to-do id or 'end'." }),
  }),
);
export type NablaMcpOrgTodoUpdateInput = typeof NablaMcpOrgTodoUpdateInput.Type;
export const NablaMcpOrgTodoUpdateResult = Schema.Union([
  NablaOrgTodoUpdateResponse,
  Schema.Struct({ state: Schema.Literal("updated"), todo: NablaMcpOrgTodoRow }),
]);
export type NablaMcpOrgTodoUpdateResult = typeof NablaMcpOrgTodoUpdateResult.Type;

export const NablaMcpOrgProjectsInput = Schema.Struct({
  deleted: NablaOrgProjectsRequest.fields.deleted.annotate({
    description: "Include deleted projects.",
  }),
});
export type NablaMcpOrgProjectsInput = typeof NablaMcpOrgProjectsInput.Type;
export const NablaMcpOrgProjectsResult = NablaOrgProjectsResponse;
export type NablaMcpOrgProjectsResult = typeof NablaMcpOrgProjectsResult.Type;

export const NablaMcpOrgProjectSaveInput = Schema.Struct({
  id: Schema.optionalKey(NablaOrgProjectRef.fields.id),
  baseRevision: Schema.optionalKey(NablaOrgProjectUpdateRequest.fields.baseRevision),
  name: NablaOrgProjectUpdateRequest.fields.name,
  goal: NablaOrgProjectUpdateRequest.fields.goal,
  team: NablaOrgProjectUpdateRequest.fields.team.annotate({
    description: "Team id or null to clear it.",
  }),
  parentId: NablaOrgProjectCreateRequest.fields.parentId.annotate({
    description: "Registered project id. Defaults to the one for this chat's folder.",
  }),
  requestId: Schema.optionalKey(NablaOrgProjectCreateRequest.fields.requestId).annotate({
    description: "Reuse only to retry the same creation.",
  }),
});
export type NablaMcpOrgProjectSaveInput = typeof NablaMcpOrgProjectSaveInput.Type;
export const NablaMcpOrgProjectSaveResult = Schema.Union([
  NablaOrgProjectCreateResponse,
  NablaOrgProjectResponse,
]);
export type NablaMcpOrgProjectSaveResult = typeof NablaMcpOrgProjectSaveResult.Type;

export const NablaMcpOrgProjectDeleteInput = Schema.Struct({
  id: NablaOrgProjectRef.fields.id,
  restore: Schema.optionalKey(Schema.Boolean),
});
export type NablaMcpOrgProjectDeleteInput = typeof NablaMcpOrgProjectDeleteInput.Type;
export const NablaMcpOrgProjectDeleteResult = NablaOrgProjectResponse;
export type NablaMcpOrgProjectDeleteResult = typeof NablaMcpOrgProjectDeleteResult.Type;

export const NablaMcpOrgProjectMoveInput = Schema.Struct({
  id: NablaOrgProjectRef.fields.id,
  threadId: Schema.optionalKey(NablaOrgProjectMoveRequest.fields.targetThreadId),
});
export type NablaMcpOrgProjectMoveInput = typeof NablaMcpOrgProjectMoveInput.Type;
export const NablaMcpOrgProjectMoveResult = NablaOrgProjectMoveResponse;
export type NablaMcpOrgProjectMoveResult = typeof NablaMcpOrgProjectMoveResult.Type;

export const NablaMcpOrgProjectStartInput = Schema.Struct({
  projectId: NablaOrgProjectRef.fields.id,
  agent: Schema.optionalKey(TrimmedNonEmptyString).annotate({
    description:
      "Delegatable instanceId from nabla_agents_list. Omit to inherit your base provider.",
  }),
  text: TrimmedNonEmptyString.check(Schema.isMaxLength(120000)),
  requestId: NablaOrgRequestId,
});
export type NablaMcpOrgProjectStartInput = typeof NablaMcpOrgProjectStartInput.Type;
export const NablaMcpOrgProjectStartResult = Schema.Struct({
  threadId: Schema.String,
  link: Schema.optional(Schema.String),
  runId: Schema.NullOr(Schema.String),
  placed: Schema.Boolean,
  note: Schema.optionalKey(Schema.String),
});

// Platform read tools (interface 4.10 and 10).

const EVAL_SEARCH_MAX_LIMIT = 50;
const PROPOSALS_MAX_LIMIT = 50;
const TASKS_MAX_LIMIT = 30;
const RUNS_MAX_LIMIT = 30;
const APPS_MAX_LIMIT = 50;

export const NablaMcpMemoryCoreResult = Schema.Struct({
  enabled: Schema.Boolean,
  blocks: Schema.Array(NablaMemoryCoreBlock),
  note: Schema.String,
});
export type NablaMcpMemoryCoreResult = typeof NablaMcpMemoryCoreResult.Type;

export const NablaMcpEvalsSearchInput = Schema.Struct({
  query: Schema.optional(Schema.String).annotate({
    description: "Optional search text matching eval id, name, description or tags.",
  }),
  limit: Schema.optional(clampedPositiveInt(EVAL_SEARCH_MAX_LIMIT)).annotate({
    description: `Max ${EVAL_SEARCH_MAX_LIMIT}. Default 10.`,
  }),
});
export type NablaMcpEvalsSearchInput = typeof NablaMcpEvalsSearchInput.Type;

export const NablaMcpEvalsSearchResult = Schema.Struct({
  evals: Schema.Array(NablaEvalSummary),
});
export type NablaMcpEvalsSearchResult = typeof NablaMcpEvalsSearchResult.Type;

export const NablaMcpEvalReadInput = Schema.Struct({
  evalId: Schema.String.annotate({ description: "An eval `id` from `nabla_evals_search`." }),
});
export type NablaMcpEvalReadInput = typeof NablaMcpEvalReadInput.Type;

export const NablaMcpEvalReadResult = NablaEvalDetail;
export type NablaMcpEvalReadResult = typeof NablaMcpEvalReadResult.Type;

export const NablaMcpRoutinesListInput = Schema.Struct({
  mode: Schema.optional(NablaRoutineMode).annotate({
    description: "Optional team routine mode filter: research, maintain, or build.",
  }),
  enabled: Schema.optional(Schema.Boolean).annotate({
    description: "Optional filter for enabled or paused routines.",
  }),
});
export type NablaMcpRoutinesListInput = typeof NablaMcpRoutinesListInput.Type;

export const NablaMcpRoutinesListResult = NablaRoutinesResponse;
export type NablaMcpRoutinesListResult = typeof NablaMcpRoutinesListResult.Type;

export const NablaMcpRoutineReadInput = Schema.Struct({
  routineId: Schema.String.annotate({ description: "A routine `id` from `nabla_routines_list`." }),
});
export type NablaMcpRoutineReadInput = typeof NablaMcpRoutineReadInput.Type;

export const NablaMcpRoutineReadResult = Schema.Struct({
  routine: NablaRoutineDetail,
  note: Schema.String,
});
export type NablaMcpRoutineReadResult = typeof NablaMcpRoutineReadResult.Type;

const RoutineLimits = Schema.optional(NablaRoutineLimitsInput).annotate({
  description: "`runtimeSeconds` defaults to 1 hour (max 24 hours).",
});

export const NablaMcpRoutineCreateInput = Schema.Struct({
  name: TrimmedNonEmptyString.annotate({
    description: "Short display name shown in Nabla's Routines tab.",
  }),
  task: TrimmedNonEmptyString.annotate({
    description: "Self-contained instructions executed on each run.",
  }),
  id: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "Optional lowercase routine id; auto-generated from `name` when omitted.",
  }),
  description: Schema.optional(Schema.String).annotate({
    description: "Optional one-line summary shown in Routines.",
  }),
  cron: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "Five-field cron, e.g. `0 9 * * 1-5`. Use `cron`, `everyMinutes` or `onceAt`.",
  }),
  everyMinutes: Schema.optional(NablaRoutineEveryMinutes).annotate({
    description: "Minutes between runs, from when enabled.",
  }),
  onceAt: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "One-time ISO 8601 timestamp with UTC offset, e.g. `2026-11-02T09:00:00+09:00`.",
  }),
  triggerKind: Schema.optional(NablaRoutineTriggerKind).annotate({
    description:
      "Default `schedule`. `webhook`: a request from another service runs it. Use `on_event` only for team routines.",
  }),
  webhook: Schema.optional(NablaRoutineWebhook).annotate({
    description:
      'Which requests run a `webhook` routine. `filters` must all match, e.g. `{path:"body.action",op:"equals",value:"opened"}` (`in` takes `values`). `dedupeKey`, e.g. `{{headers.x-github-delivery}}`, skips repeats. `combine` makes one run of requests with the same `key` within `seconds`. The task can use `{{body.path}}`, `{{headers.name}}`, `{{query.name}}` and `{{body}}`. The user copies the address and sets a signature in Nabla Routines.',
  }),
  timezone: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "IANA timezone such as `Asia/Seoul`. Defaults to host timezone.",
  }),
  missed: Schema.optional(NablaRoutineMissedPolicy).annotate({
    description: "Missed run policy: `latest` (default) or `skip`.",
  }),
  agentId: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "Registered agent id (e.g. `claude`, `codex`). Omit for default.",
  }),
  teamId: Schema.optional(TrimmedNonEmptyString).annotate({
    description:
      "The user's Agent Team, by its name or id. Give `agentId` or `teamId`, not both. With `chat`, its lead gets the task and knows the members.",
  }),
  mode: Schema.optional(NablaRoutineMode).annotate({
    description: "For a team without `chat`: `research` (default), `maintain`, or `build`.",
  }),
  projectId: Schema.optional(TrimmedNonEmptyString).annotate({
    description:
      "The project it works in: its name, folder or id. Omit for this chat's project. `maintain` and `build` teams need one.",
  }),
  runsIn: Schema.optional(NablaRoutineRunsIn).annotate({
    description:
      "`report` (default): reads and searches, then saves a report. `chat`: the agent, or the team through its lead, works in a Chat thread, where it can edit files and run commands, and the user can answer and continue it.",
  }),
  turnOn: Schema.optional(Schema.Boolean),
  permission: Schema.optional(NablaRoutinePermission).annotate({
    description:
      "With `chat`, `plan` reads only, `ask` asks before edits and commands, `edits` (default) allows edits. Request `auto` with user approval.",
  }),
  conversation: Schema.optional(NablaRoutineConversation).annotate({
    description:
      "With `chat`. `new` (default): a new thread each run. `same`: one thread that goes on. `fresh`: one thread, each run without the earlier ones.",
  }),
  worktree: Schema.optional(Schema.Boolean).annotate({
    description:
      "With `chat` and `projectId`: work in a new Git worktree, not in the project folder.",
  }),
  model: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "With `chat`: a model of this agent. Omit for the agent's own.",
  }),
  effort: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "With `chat`: an effort of that model. Omit for its default.",
  }),
  notify: Schema.optional(NablaRoutineNotifyWhen).annotate({
    description: "`changed` (default), `every_run`, or `never`.",
  }),
  network: Schema.optional(Schema.Boolean).annotate({
    description: "Allow network access to a routine that saves a report (default false).",
  }),
  limits: RoutineLimits,
});
export type NablaMcpRoutineCreateInput = typeof NablaMcpRoutineCreateInput.Type;

export const NablaMcpRoutineUpdateInput = Schema.Struct({
  routineId: Schema.String.annotate({
    description: "Existing routine `id` from `nabla_routines_list`.",
  }),
  name: Schema.optional(TrimmedNonEmptyString),
  description: Schema.optional(Schema.String),
  task: Schema.optional(TrimmedNonEmptyString),
  cron: Schema.optional(TrimmedNonEmptyString),
  everyMinutes: Schema.optional(NablaRoutineEveryMinutes),
  onceAt: Schema.optional(TrimmedNonEmptyString),
  triggerKind: Schema.optional(NablaRoutineTriggerKind),
  webhook: Schema.optional(NablaRoutineWebhook),
  timezone: Schema.optional(TrimmedNonEmptyString),
  missed: Schema.optional(NablaRoutineMissedPolicy),
  agentId: Schema.optional(TrimmedNonEmptyString),
  teamId: Schema.optional(TrimmedNonEmptyString),
  mode: Schema.optional(NablaRoutineMode),
  projectId: Schema.optional(Schema.String),
  runsIn: Schema.optional(NablaRoutineRunsIn),
  turnOn: Schema.optional(Schema.Boolean),
  turnOff: Schema.optional(Schema.String),
  rest: Schema.optional(NablaRoutineRest),
  permission: Schema.optional(NablaRoutinePermission),
  conversation: Schema.optional(NablaRoutineConversation),
  worktree: Schema.optional(Schema.Boolean),
  model: Schema.optional(Schema.String),
  effort: Schema.optional(Schema.String),
  notify: Schema.optional(NablaRoutineNotifyWhen),
  network: Schema.optional(Schema.Boolean),
  limits: RoutineLimits,
});
export type NablaMcpRoutineUpdateInput = typeof NablaMcpRoutineUpdateInput.Type;

export const NablaMcpRoutineMutationResult = Schema.Union([
  Schema.Struct({ ...NablaRoutineSaved.fields, next: Schema.String }),
  NablaRoutineRequested,
]);
export type NablaMcpRoutineMutationResult = typeof NablaMcpRoutineMutationResult.Type;

export const NablaMcpRoutineProposalsInput = Schema.Struct({
  routineId: Schema.optional(Schema.String).annotate({
    description: "Optional routine `id` from `nabla_routines_list`.",
  }),
  status: Schema.optional(NablaRoutineProposalStatus).annotate({
    description: "Optional proposal status filter (for example pending or approved).",
  }),
  limit: Schema.optional(clampedPositiveInt(PROPOSALS_MAX_LIMIT)).annotate({
    description: `Max ${PROPOSALS_MAX_LIMIT}. Default 20.`,
  }),
});
export type NablaMcpRoutineProposalsInput = typeof NablaMcpRoutineProposalsInput.Type;

export const NablaMcpRoutineProposalsResult = Schema.Struct({
  proposals: Schema.Array(NablaRoutineProposal),
  note: Schema.String,
});
export type NablaMcpRoutineProposalsResult = typeof NablaMcpRoutineProposalsResult.Type;

export const NablaMcpTasksListInput = Schema.Struct({
  phase: Schema.optional(NablaTaskPhase).annotate({
    description: "Optional phase filter: in_progress or done.",
  }),
  status: Schema.optional(NablaTaskStatus).annotate({
    description: "Optional status filter such as waiting, running, failed, or done.",
  }),
  kind: Schema.optional(NablaTaskKind).annotate({
    description: "Optional kind filter: all, personal, or team.",
  }),
  manager: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "Filter by personal_agent:<id>, agent:<id>, or unassigned.",
  }),
  executor: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "Filter by agent:<id>, team:<id>, model:<id>, or none.",
  }),
  limit: Schema.optional(clampedPositiveInt(TASKS_MAX_LIMIT)).annotate({
    description: `Max ${TASKS_MAX_LIMIT}. Default 15.`,
  }),
});
export type NablaMcpTasksListInput = typeof NablaMcpTasksListInput.Type;

export const NablaMcpTasksListResult = Schema.Struct({
  items: Schema.Array(NablaTaskBoardItem),
  counts: NablaTasksCounts,
  note: Schema.String,
});
export type NablaMcpTasksListResult = typeof NablaMcpTasksListResult.Type;

export const NablaMcpSpendStatusResult = NablaSpendStatusResponse;
export type NablaMcpSpendStatusResult = typeof NablaMcpSpendStatusResult.Type;

export const NablaMcpRunsListInput = Schema.Struct({
  limit: Schema.optional(clampedPositiveInt(RUNS_MAX_LIMIT)).annotate({
    description: `Max ${RUNS_MAX_LIMIT}. Default 10.`,
  }),
});
export type NablaMcpRunsListInput = typeof NablaMcpRunsListInput.Type;

export const NablaMcpRunsListResult = NablaRunsListResponse;
export type NablaMcpRunsListResult = typeof NablaMcpRunsListResult.Type;

export const NablaMcpAppsListInput = Schema.Struct({
  agentId: Schema.optional(Schema.String).annotate({
    description:
      "Optional specialized Nabla agent id to include connection status for. Defaults to the current specialized agent when omitted.",
  }),
  query: Schema.optional(Schema.String).annotate({
    description: "Optional search text matching app id, name, or description.",
  }),
  category: Schema.optional(Schema.String).annotate({
    description: "Optional app catalog category filter.",
  }),
  limit: Schema.optional(clampedPositiveInt(APPS_MAX_LIMIT)).annotate({
    description: `Default and max ${APPS_MAX_LIMIT}.`,
  }),
});
export type NablaMcpAppsListInput = typeof NablaMcpAppsListInput.Type;

export const NablaMcpAppsListResult = Schema.Struct({
  /** Where to look for what is no service, for an agent that has such a tool. */
  note: Schema.optionalKey(Schema.String),
  ...NablaAppsResponse.fields,
});
export type NablaMcpAppsListResult = typeof NablaMcpAppsListResult.Type;

export const NablaMcpAgentKitInput = Schema.Struct({
  work: Schema.Array(Schema.String.check(Schema.isMaxLength(NABLA_KIT_STEP_MAX_LENGTH)))
    .check(Schema.isMinLength(1), Schema.isMaxLength(NABLA_KIT_MAX_STEPS))
    .annotate({
      description:
        "The job as plain steps, one sentence each, in the person's words. Keep the names of services.",
    }),
  access: Schema.optional(Schema.Literals(["read", "edits"])).annotate({
    description: "edits only after the person agreed to it.",
  }),
  agentId: Schema.optional(Schema.String).annotate({
    description: "The specialized agent you are improving; omit it for a new one.",
  }),
  role: Schema.optional(NablaKitRole).annotate({
    description: "The place it takes. Default: agent, on its own.",
  }),
  stakes: Schema.optional(NablaKitStakes).annotate({
    description: "Only when the person says mistakes are costly or wants to save usage.",
  }),
  fields: Schema.optional(
    Schema.Array(Schema.String).check(Schema.isMaxLength(NABLA_KIT_MAX_FIELDS)),
  ).annotate({
    description: "Up to three skills the job takes. Guessed from the steps without it.",
  }),
  apartFrom: Schema.optional(Schema.String).annotate({
    description: "The agent id or model whose work a reviewer checks.",
  }),
  swarm: Schema.optional(Schema.Boolean).annotate({
    description: "Also list the agents a swarm can use now, their usage left and its limits.",
  }),
});
export type NablaMcpAgentKitInput = typeof NablaMcpAgentKitInput.Type;

export const NablaMcpAgentKitResult = NablaAgentKitResponse.mapFields(Struct.omit(["attachable"]));
export type NablaMcpAgentKitResult = typeof NablaMcpAgentKitResult.Type;

// Internal coding-thread Nabla Network messaging tools (interface 4.11).

export const NablaMcpNetworkTeamInput = Schema.Struct({
  filter: Schema.optional(Schema.String).annotate({
    description: "Optional text filter.",
  }),
});
export type NablaMcpNetworkTeamInput = typeof NablaMcpNetworkTeamInput.Type;

export const NablaMcpNetworkTeamResult = NablaNetworkTeamResponse;
export type NablaMcpNetworkTeamResult = typeof NablaMcpNetworkTeamResult.Type;

export const NablaMcpNetworkSendInput = Schema.Struct({
  to: TrimmedNonEmptyString.annotate({
    description:
      "One string: addresses (`thread:<id>`, `pa:<id>`, `chat:<sid>`) or names (a thread title, `Claude Duet`, `Dots`), comma-separated, up to 8.",
  }),
  message: TrimmedNonEmptyString.annotate({
    description: "Message text (max 8 KB). No secrets.",
  }),
  requestId: NablaOrgRequestId.annotate({
    description: "Idempotency key (1-64 chars of A-Za-z0-9_-).",
  }),
  replyTo: Schema.optional(TrimmedNonEmptyString).annotate({
    description: "Id of the message you are answering.",
  }),
});
export type NablaMcpNetworkSendInput = typeof NablaMcpNetworkSendInput.Type;

export const NablaMcpNetworkSendResult = NablaNetworkSendResponse;
export type NablaMcpNetworkSendResult = typeof NablaMcpNetworkSendResult.Type;

export const NablaMcpNetworkInboxInput = Schema.Struct({
  ack: Schema.optional(Schema.Array(TrimmedNonEmptyString)).annotate({
    description: "Message ids from a prior `nabla_network_inbox` call to mark read.",
  }),
  waitSecs: Schema.optional(
    Schema.Int.check(Schema.isBetween({ minimum: 0, maximum: 30 })),
  ).annotate({
    description: "Optional wait up to 30 seconds for new messages.",
  }),
});
export type NablaMcpNetworkInboxInput = typeof NablaMcpNetworkInboxInput.Type;

export const NablaMcpNetworkInboxResult = NablaNetworkInboxResponse;
export type NablaMcpNetworkInboxResult = typeof NablaMcpNetworkInboxResult.Type;

export const NablaMcpNetworkStatusInput = Schema.Struct({
  ids: Schema.Array(TrimmedNonEmptyString).annotate({
    description: "1 to 50 message ids from `nabla_network_send`.",
  }),
});
export type NablaMcpNetworkStatusInput = typeof NablaMcpNetworkStatusInput.Type;

export const NablaMcpNetworkStatusResult = NablaNetworkStatusResponse;
export type NablaMcpNetworkStatusResult = typeof NablaMcpNetworkStatusResult.Type;

// 예전 대화에 남은 도구 호출에만 적용한다. 도구 목록과 검색에는 새 이름만 싣는다.
export const LEGACY_NABLA_TEAM_TOOLS: ReadonlyMap<string, string> = new Map([
  ["nabla_squads_list", "nabla_teams_list"],
  ["nabla_squad_run", "nabla_team_run"],
  ["nabla_build_squad", "nabla_build_team"],
]);

export function teamToolArguments(
  name: string,
  input: Record<string, unknown>,
): Record<string, unknown> {
  switch (name) {
    case "nabla_build_team":
    case "nabla_build_squad": {
      const workflow = input.workflow;
      return {
        ...input,
        ...(input.mode === "team" ? { mode: "dynamic" } : {}),
        ...(workflow &&
        typeof workflow === "object" &&
        "mode" in workflow &&
        workflow.mode === "fixed"
          ? { workflow: { ...workflow, mode: "workflow" } }
          : {}),
      };
    }
    case "nabla_build_workflow":
      return input.mode === "fixed" ? { ...input, mode: "workflow" } : input;
    case "nabla_build_summary": {
      if (!Object.hasOwn(input, "squad")) return input;
      const { squad, ...rest } = input;
      return { team: squad, ...rest };
    }
    case "nabla_team_run":
    case "nabla_squad_run":
    case "nabla_routine_create":
    case "nabla_routine_update": {
      if (!Object.hasOwn(input, "squadId")) return input;
      const { squadId, ...rest } = input;
      return { teamId: squadId, ...rest };
    }
    case "nabla_memory_read":
    case "nabla_memory_forget": {
      if (!Object.hasOwn(input, "id")) return input;
      const { id, ...rest } = input;
      return { entryId: id, ...rest };
    }
    case "nabla_tasks_list": {
      const result = { ...input };
      if (result.kind === "squad") result.kind = "team";
      for (const key of ["manager", "executor"]) {
        const ref = result[key];
        if (typeof ref === "string" && ref.startsWith("squad:"))
          result[key] = `team:${ref.slice(6)}`;
      }
      return result;
    }
    default:
      return input;
  }
}

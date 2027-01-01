import * as Effect from "effect/Effect";
import * as Schema from "effect/Schema";
import * as SchemaGetter from "effect/SchemaGetter";

import {
  ForwardCompatibleNullable,
  IsoDateTime,
  NonNegativeInt,
  PositiveInt,
  TrimmedNonEmptyString,
} from "./baseSchemas.ts";
import { ProviderInteractionMode, RuntimeMode } from "./providerPolicy.ts";
import { ProviderDriverKind, ProviderInstanceId } from "./providerInstance.ts";

/**
 * WebSocket method that streams the specialized agents the engine holds.
 * @public
 */
export const NABLA_SUBSCRIBE_AGENTS_METHOD = "nabla.subscribeAgents";

const NABLA_MEMORY_SEARCH_MAX_LIMIT = 20;

// URL parsing resolves a `.` or `..` segment away, which would reach another Nabla route.
const NablaPathSegment = TrimmedNonEmptyString.check(
  Schema.makeFilter((value: string) => value !== "." && value !== "..", {
    expected: "an id other than . or ..",
  }),
);

/** Nabla computes it: `nabla-` plus the agent id, a valid provider instance id. */
export const NablaInstanceId = ProviderInstanceId.check(
  Schema.isPattern(/^nabla-[A-Za-z0-9_-]+$/u),
);
export type NablaInstanceId = typeof NablaInstanceId.Type;

export const isNablaInstanceId = Schema.is(NablaInstanceId);

/**
 * Text generation (titles, commit messages, PR text) on an engine where nobody chose a model:
 * Claude's cheapest, Haiku class. Without Claude the generation falls back in upstream's order.
 */
export const NABLA_DEFAULT_TEXT_GENERATION_SELECTION = {
  instanceId: ProviderInstanceId.make("claudeAgent"),
  model: "claude-haiku-5-5",
};

/** A refusal, an admission reason, or the detail of a Nabla error response. */
export const NablaReason = Schema.Struct({
  code: TrimmedNonEmptyString,
  message: Schema.String,
  hint: Schema.optionalKey(Schema.NullOr(Schema.String)),
});
export type NablaReason = typeof NablaReason.Type;

/** Body of every 4xx/5xx answer from the control plane, and of the engine's `/api/nabla` routes. */
export const NablaErrorBody = Schema.Struct({ error: NablaReason });
export type NablaErrorBody = typeof NablaErrorBody.Type;

/** A row's id in Nabla's harness catalog, such as `dsh`. */
export const NablaHarnessId = TrimmedNonEmptyString.check(
  Schema.isPattern(/^[a-z0-9][a-z0-9-]{0,63}$/u),
);

/** How the engine starts a coding agent that Nabla runs (D880): never through a shell. */
export const NablaEngineLaunch = Schema.Struct({
  command: TrimmedNonEmptyString,
  args: Schema.Array(Schema.String),
});
export type NablaEngineLaunch = typeof NablaEngineLaunch.Type;

// 4.1 GET /agents

/** `modelLabel` longer than this, in code points, reads as null. */
export const NABLA_MODEL_LABEL_MAX = 60;

// C0 and C1 controls and the bidirectional marks, embeddings, overrides and isolates.
const NABLA_UNSHOWN_CHARACTERS = /[\p{Cc}؜‎‏‪-‮⁦-⁩]/u;

/** Text a label may show: trimmed, non-empty, at most `max` code points, no control or bidi mark. */
export const isNablaLabelText = (value: string, max: number): boolean =>
  value === value.trim() &&
  value.length > 0 &&
  Array.from(value).length <= max &&
  !NABLA_UNSHOWN_CHARACTERS.test(value);

// A label the engine cannot show reads as null (ForwardCompatibleNullable below), never the agent's row.
const NablaModelLabel = Schema.String.check(
  Schema.makeFilter((value: string) => isNablaLabelText(value, NABLA_MODEL_LABEL_MAX), {
    expected: `a label of at most ${NABLA_MODEL_LABEL_MAX} characters`,
  }),
);

export const NablaProfileIcon = Schema.Literals([
  "bot",
  "code",
  "review",
  "research",
  "chart",
  "pen",
  "palette",
  "compass",
  "book",
  "chat",
  "megaphone",
  "calendar",
  "briefcase",
  "server",
  "flask",
  "globe",
]);
export const NablaProfileColor = Schema.Literals([
  "white",
  "gray",
  "blue",
  "teal",
  "green",
  "amber",
  "rose",
  "pink",
  "magenta",
  "violet",
]);
export const NablaProfileHead = Schema.Literals([
  "classic",
  "cat",
  "antenna",
  "twin",
  "phones",
  "helmet",
  "cube",
  "console",
  "egg",
  "band",
  "port",
  "hexa",
]);

const ProfileKey = Schema.String.check(Schema.isPattern(/^[a-z][a-z0-9-]{0,31}$/u));
export const NablaProfileFields = {
  profile_icon: Schema.optionalKey(ForwardCompatibleNullable(ProfileKey)),
  profile_color: Schema.optionalKey(ForwardCompatibleNullable(ProfileKey)),
  profile_head: Schema.optionalKey(ForwardCompatibleNullable(ProfileKey)),
};

/** 엔진에는 그림 키만 건넨다. 세션을 읽을 때 목록의 최신 얼굴을 쓴다. */
export function nablaProfile(
  agent?: Pick<NablaEngineAgent, "profile_icon" | "profile_color" | "profile_head"> | null,
) {
  return agent?.profile_icon && agent.profile_color
    ? {
        profile_icon: agent.profile_icon,
        profile_color: agent.profile_color,
        ...(agent.profile_head ? { profile_head: agent.profile_head } : {}),
      }
    : {};
}

// Core는 고정판 엔진과 공유하는 응답에 옛 이름을 병기한다. 정해진 칸만 읽고 본문과 ID는 보존한다.
const teamRow = <S extends Schema.Constraint>(schema: S) =>
  Schema.Unknown.pipe(
    Schema.decode({
      decode: SchemaGetter.transform((input: unknown) => {
        if (typeof input !== "object" || input === null || Array.isArray(input)) return input;
        const row = input as Record<string, unknown>;
        return {
          ...row,
          ...(!Object.hasOwn(row, "teamId") && Object.hasOwn(row, "squadId")
            ? { teamId: row.squadId }
            : {}),
          ...(!Object.hasOwn(row, "teams") && Object.hasOwn(row, "squads")
            ? { teams: row.squads }
            : {}),
          ...(row.kind === "squad" ? { kind: "team" } : {}),
          ...(row.runner === "squad" ? { runner: "team" } : {}),
        };
      }),
      encode: SchemaGetter.passthrough(),
    }),
    Schema.decodeTo(schema),
  );

export const NablaTeamMode = Schema.Literals(["dynamic", "workflow", "team", "fixed"]).pipe(
  Schema.decodeTo(Schema.Literals(["dynamic", "workflow"]), {
    decode: SchemaGetter.transform((mode) =>
      mode === "team" ? "dynamic" : mode === "fixed" ? "workflow" : mode,
    ),
    encode: SchemaGetter.passthrough(),
  }),
);
export type NablaTeamMode = typeof NablaTeamMode.Type;

/**
 * One face in a team's picture. The person's other computers cannot look up this one's agents, so the
 * team's row carries what to draw: its face, or its coding agent's logo where it has none.
 */
export const NablaTeamFace = Schema.Struct({
  ...NablaProfileFields,
  agentId: TrimmedNonEmptyString,
  harness: Schema.optionalKey(ForwardCompatibleNullable(NablaHarnessId)),
});
export type NablaTeamFace = typeof NablaTeamFace.Type;

export const NablaEngineAgent = teamRow(
  Schema.Struct({
    ...NablaProfileFields,
    profileIcon: Schema.optionalKey(ForwardCompatibleNullable(NablaProfileIcon)),
    profileColor: Schema.optionalKey(ForwardCompatibleNullable(NablaProfileColor)),
    accountVersion: Schema.optionalKey(TrimmedNonEmptyString),
    agentId: TrimmedNonEmptyString,
    instanceId: NablaInstanceId,
    name: Schema.String,
    description: Schema.String,
    accentColor: Schema.NullOr(TrimmedNonEmptyString),
    /**
     * `claudeAgent`, `codex`, `antigravity`, `localModel`, or `acpRegistry` with a `harness`; other
     * bases arrive with a refusal. Null, always with a refusal, when Nabla cannot place the agent on a
     * driver: another CLI, no account binding, a base gone or off.
     */
    baseDriver: Schema.NullOr(TrimmedNonEmptyString),
    /** Optional, on `acpRegistry`: the coding agent Nabla starts for it (interface 9d). */
    harness: Schema.optionalKey(ForwardCompatibleNullable(NablaHarnessId)),
    /** Optional, on `acpRegistry`: how that coding agent starts. Clients never get it. */
    launch: Schema.optionalKey(ForwardCompatibleNullable(NablaEngineLaunch)),
    homePath: Schema.NullOr(TrimmedNonEmptyString),
    /** On `localModel`: the one server on this computer that runs the agent's model (interface 4.1). */
    serverUrl: Schema.optionalKey(ForwardCompatibleNullable(TrimmedNonEmptyString)),
    model: Schema.NullOr(TrimmedNonEmptyString),
    /** Empty means any model. */
    allowedModels: Schema.Array(TrimmedNonEmptyString),
    effort: Schema.NullOr(TrimmedNonEmptyString),
    runtimeModeCeiling: Schema.NullOr(RuntimeMode),
    /** Optional: true when the agent's Nabla permission ceiling (`plan`/`research`) makes memory read-only. */
    memoryReadOnly: Schema.optionalKey(Schema.Boolean),
    delegatable: Schema.Boolean,
    enabled: Schema.Boolean,
    builtIn: Schema.Boolean,
    revision: NonNegativeInt,
    refusal: Schema.NullOr(NablaReason),
    /**
     * Optional: how Nabla names the agent's model for the picker, at most 60 characters. A value the
     * engine cannot show reads as null, never drops the agent's row, and stays a JSON value for the
     * `nabla.subscribeAgents` stream (interface 4.1).
     */
    modelLabel: Schema.optionalKey(ForwardCompatibleNullable(NablaModelLabel)),
    /**
     * Optional: `team` for a saved Agent Team, which a person chats with through its lead, who hands
     * the members work with `delegate_task`; an agent omits it. A value the engine does not know reads
     * as null, never drops the row (interface 4.1).
     */
    kind: Schema.optionalKey(ForwardCompatibleNullable(Schema.Literals(["agent", "team"]))),
    /** Optional, on a team: its id in Nabla. */
    teamId: Schema.optionalKey(ForwardCompatibleNullable(TrimmedNonEmptyString)),
    mode: Schema.optionalKey(ForwardCompatibleNullable(NablaTeamMode)),
    /** Optional, on a team: how many agents it has, its lead included. */
    memberCount: Schema.optionalKey(ForwardCompatibleNullable(NonNegativeInt)),
    /** Optional, on a team: the name of the agent that leads it. */
    leadName: Schema.optionalKey(ForwardCompatibleNullable(TrimmedNonEmptyString)),
    /** Optional, on a team: the faces its picture shows, its lead's first. */
    faces: Schema.optionalKey(ForwardCompatibleNullable(Schema.Array(NablaTeamFace))),
  }),
);
export type NablaEngineAgent = typeof NablaEngineAgent.Type;

/** A saved Agent Team's row: a person chats with its lead, and no other agent delegates to it. */
export const isNablaTeam = (agent: Pick<NablaEngineAgent, "kind">): boolean =>
  agent.kind === "team";

/** The row a team saved from a chat gets, whose id is always short enough to be its own token. */
export const savedTeamAgentId = (teamId: string) => `team--${teamId}`;

// Core가 준 쌍과 토큰 형식을 모두 확인한다. 같은 접두사를 쓰는 일반 에이전트는 별칭이 없다.
export function teamAgentIds(agent: NablaEngineAgent) {
  if (!isNablaTeam(agent) || agent.instanceId !== `nabla-${agent.agentId}`) return undefined;
  const token = /^(?:team|squad)--([A-Za-z0-9_-]{1,48})$/u.exec(agent.agentId)?.[1];
  if (!token) return undefined;
  return {
    agentId: `team--${token}`,
    instanceId: NablaInstanceId.make(`nabla-team--${token}`),
    legacyAgentId: `squad--${token}`,
    legacyInstanceId: NablaInstanceId.make(`nabla-squad--${token}`),
  };
}

export function canonicalTeamAgent(agent: NablaEngineAgent): NablaEngineAgent {
  const ids = teamAgentIds(agent);
  return ids && agent.agentId !== ids.agentId
    ? { ...agent, agentId: ids.agentId, instanceId: ids.instanceId }
    : agent;
}

export function findNablaAgent(
  agents: ReadonlyArray<NablaEngineAgent>,
  key: "agentId" | "instanceId",
  ref: string,
): NablaEngineAgent | undefined {
  return (
    agents.find((agent) => agent[key] === ref) ??
    agents.find((agent) => {
      const ids = teamAgentIds(agent);
      return (
        ids &&
        (ids[key] === ref || ids[key === "agentId" ? "legacyAgentId" : "legacyInstanceId"] === ref)
      );
    })
  );
}

/**
 * One of Agent Hub's installed agents, which the Agents tab lists below the specialized ones. The
 * engine never registers it: a pick selects `instanceId`, one of its own instances, on that
 * instance's default model, as any model pick does.
 */
export const NablaInstalledAgent = Schema.Struct({
  accountVersion: Schema.optionalKey(TrimmedNonEmptyString),
  agentId: TrimmedNonEmptyString,
  name: Schema.String,
  /**
   * The instance a pick selects, when Nabla sends it (interface 4.8); null otherwise. Never a
   * specialized agent's: picked from this row, that agent would run without its settings.
   */
  instanceId: Schema.NullOr(
    ProviderInstanceId.check(
      Schema.makeFilter((value: string) => !isNablaInstanceId(value), {
        expected: "an instance id outside nabla-*",
      }),
    ),
  ),
  /** The engine driver, for the logo; null when the agent's CLI has none. */
  driver: Schema.NullOr(ProviderDriverKind),
  /** Why Chat cannot run the agent; null when it can. */
  refusal: Schema.NullOr(NablaReason),
});
export type NablaInstalledAgent = typeof NablaInstalledAgent.Type;

/**
 * A provider or coding agent that Nabla can connect, connected or not: what `nabla_build_provider`
 * takes. It holds names only, never a path, an account or a key.
 */
export const NablaConnectable = Schema.Struct({
  /** Nabla's id of the CLI, such as `dsh`. */
  id: TrimmedNonEmptyString,
  name: TrimmedNonEmptyString,
  /** Other names people call it by, such as "ChatGPT" for Codex. */
  also: Schema.Array(Schema.String),
  /** Where it works once connected; null for a place this engine doesn't know. */
  worksIn: ForwardCompatibleNullable(Schema.Literals(["chat", "chat_only", "teams", "terminal"])),
  /** Whether in Chat only a person gives its agents work: no other agent, and no team's lead. */
  personOnly: Schema.optionalKey(Schema.Boolean),
  /** Its agent in Nabla, once it has one. */
  agentId: Schema.NullOr(TrimmedNonEmptyString),
  /** Whether nothing is left to set up. In Chat the engine's own check says if it starts. */
  connected: Schema.Boolean,
});
export type NablaConnectable = typeof NablaConnectable.Type;

export const NablaAgentsResponse = Schema.Struct({
  /** Changes whenever anything below changes. */
  revision: TrimmedNonEmptyString,
  agents: Schema.Array(NablaEngineAgent),
  /** A Nabla from before the installed agents sends none. */
  installed: Schema.Array(NablaInstalledAgent).pipe(
    Schema.withDecodingDefaultKey(Effect.succeed([])),
  ),
  /** An older Nabla sends none. */
  connectable: Schema.optionalKey(Schema.Array(NablaConnectable)),
});
export type NablaAgentsResponse = typeof NablaAgentsResponse.Type;

/** What `nabla.subscribeAgents` streams: the list as last read from Nabla, without `connectable`. */
export const NablaAgentsSnapshot = NablaAgentsResponse;
export type NablaAgentsSnapshot = typeof NablaAgentsSnapshot.Type;

// 4.2 POST /overlay

export const NablaOverlayRequest = Schema.Struct({
  agentId: TrimmedNonEmptyString,
  revision: NonNegativeInt,
  threadId: TrimmedNonEmptyString,
  instanceId: NablaInstanceId,
  model: TrimmedNonEmptyString,
  runtimeMode: RuntimeMode,
  cwd: TrimmedNonEmptyString,
});
export type NablaOverlayRequest = typeof NablaOverlayRequest.Type;

export const NablaOverlayMcpServer = Schema.Struct({
  type: Schema.Literal("stdio"),
  command: TrimmedNonEmptyString,
  args: Schema.Array(Schema.String),
  env: Schema.Record(Schema.String, Schema.String),
});
export type NablaOverlayMcpServer = typeof NablaOverlayMcpServer.Type;

/** A Studio tool attached to an agent, for a driver that gives the model one function per tool. */
export const NablaOverlayTool = Schema.Struct({
  id: TrimmedNonEmptyString,
  /** Its name in Studio, which the row of a call shows. */
  name: Schema.optionalKey(Schema.String),
  description: Schema.String,
  /** A JSON Schema object. */
  parameters: Schema.Record(Schema.String, Schema.Json),
});
export type NablaOverlayTool = typeof NablaOverlayTool.Type;

export const NablaOverlay = Schema.Struct({
  ...NablaProfileFields,
  agentId: TrimmedNonEmptyString,
  revision: NonNegativeInt,
  /** Appended after the engine's own instructions; carries no secrets. */
  instructions: Schema.String,
  mcpServers: Schema.Record(Schema.String, NablaOverlayMcpServer),
  allowedTools: Schema.Array(TrimmedNonEmptyString),
  disallowedTools: Schema.Array(TrimmedNonEmptyString),
  /** Optional, `localModel` only: other bases reach attached tools through `nabla_tools_call`. */
  tools: Schema.optionalKey(Schema.Array(NablaOverlayTool)),
  additionalDirectories: Schema.Array(TrimmedNonEmptyString),
  model: Schema.NullOr(TrimmedNonEmptyString),
  effort: Schema.NullOr(TrimmedNonEmptyString),
  runtimeModeCeiling: Schema.NullOr(RuntimeMode),
  /** Optional, on `acpRegistry`: the agent may change nothing, whatever a person approves (9d). */
  readOnly: Schema.optionalKey(Schema.Boolean),
  /** Set means the turn must not start. */
  refusal: Schema.NullOr(NablaReason),
});
export type NablaOverlay = typeof NablaOverlay.Type;

// 4.3 POST /admit

export const NablaAdmissionPhase = Schema.Literals([
  "turn.start",
  "turn.steer",
  "model.switch",
  "text.generate",
]);
export type NablaAdmissionPhase = typeof NablaAdmissionPhase.Type;

/**
 * `cli`: an installed provider CLI. `api`: a direct HTTP model API. `local`: an HTTP call to a model
 * server on this computer's loopback (Local Models, a loopback text generator), sent with `endpoint`.
 */
export const NablaAdmissionTransport = Schema.Literals(["cli", "api", "local"]);
export type NablaAdmissionTransport = typeof NablaAdmissionTransport.Type;

/** `lineage.ancestors` holds at most this many threads. */
export const NABLA_LINEAGE_ANCESTORS_MAX = 32;

/**
 * Interface 4.3. Each step up goes to the thread's lineage parent (a fork's source, a subagent's
 * parent), else to the thread whose agent launched it with an MCP thread tool.
 */
export const NablaAdmissionLineage = Schema.Struct({
  /** The topmost thread the walk reached: the thread itself without ancestors; null if truncated. */
  rootThreadId: Schema.NullOr(TrimmedNonEmptyString),
  /** From the parent up, nearest first. */
  ancestors: Schema.Array(TrimmedNonEmptyString),
  /** The walk stopped before a thread without a parent: the cap, an unreadable or unknown step. */
  truncated: Schema.Boolean,
  /** The thread whose agent opened this one with `engine_thread_launch` or `create_threads`. */
  launchedByThreadId: Schema.NullOr(TrimmedNonEmptyString),
});
export type NablaAdmissionLineage = typeof NablaAdmissionLineage.Type;

export const NablaAdmissionRequest = Schema.Struct({
  phase: NablaAdmissionPhase,
  /** Thread, run, attempt and runtime mode are null for a `text.generate` entrance without them. */
  threadId: Schema.NullOr(TrimmedNonEmptyString),
  runId: Schema.NullOr(TrimmedNonEmptyString),
  attemptId: Schema.NullOr(TrimmedNonEmptyString),
  instanceId: ProviderInstanceId,
  driver: ProviderDriverKind,
  agentId: Schema.NullOr(TrimmedNonEmptyString),
  model: TrimmedNonEmptyString,
  homePath: Schema.NullOr(TrimmedNonEmptyString),
  /** Names only, never values. */
  envNames: Schema.Array(TrimmedNonEmptyString),
  transport: NablaAdmissionTransport,
  /** The model server URL a `local` call reaches; null for `cli`, `api` and Local Models auto-discovery. */
  endpoint: Schema.NullOr(TrimmedNonEmptyString),
  runtimeMode: Schema.NullOr(RuntimeMode),
  threadCreatedBy: Schema.NullOr(Schema.String),
  threadCreationSource: Schema.NullOr(Schema.String),
  /** The message that starts the run or steers it; null for `model.switch` and `text.generate`. */
  messageId: Schema.NullOr(TrimmedNonEmptyString),
  messageCreatedBy: Schema.NullOr(Schema.String),
  messageCreationSource: Schema.NullOr(Schema.String),
  subagent: Schema.Boolean,
  parentThreadId: Schema.NullOr(TrimmedNonEmptyString),
  /** The thread's ancestry, launches included; null for a `text.generate` without a thread. */
  lineage: Schema.NullOr(NablaAdmissionLineage),
  /** The thread here whose agent made this one; null for a person's thread or when unknown. */
  delegatedFromThreadId: Schema.NullOr(TrimmedNonEmptyString),
  /** The interaction mode the turn runs in; null for a `text.generate` without a thread. */
  interactionMode: Schema.NullOr(ProviderInteractionMode),
  /** The reasoning level the selection carries; null for the model's default. */
  effort: Schema.NullOr(TrimmedNonEmptyString),
});
export type NablaAdmissionRequest = typeof NablaAdmissionRequest.Type;

export const NablaAdmissionDecision = Schema.Union([
  Schema.Struct({
    decision: Schema.Literal("allow"),
    ticket: TrimmedNonEmptyString,
    billingClass: TrimmedNonEmptyString,
    reason: Schema.Null,
  }),
  Schema.Struct({
    decision: Schema.Literal("refuse"),
    ticket: Schema.Null,
    billingClass: TrimmedNonEmptyString,
    reason: NablaReason,
  }),
]);
export type NablaAdmissionDecision = typeof NablaAdmissionDecision.Type;

// 4.3b The turn usage report: token counts of one ended provider turn, never its content.

export const NablaUsageTurnStatus = Schema.Literals([
  "completed",
  "failed",
  "interrupted",
  "cancelled",
]);
export type NablaUsageTurnStatus = typeof NablaUsageTurnStatus.Type;

/** A provider turn's own counts; null where the provider reported none. */
export const NablaTurnTokenUsage = Schema.Struct({
  inputTokens: Schema.NullOr(NonNegativeInt),
  outputTokens: Schema.NullOr(NonNegativeInt),
  cachedInputTokens: Schema.NullOr(NonNegativeInt),
  cacheCreationTokens: Schema.NullOr(NonNegativeInt),
  reasoningTokens: Schema.NullOr(NonNegativeInt),
  usageStatus: Schema.Literals(["complete", "partial", "unavailable"]),
  /** Native model ids the provider reported for the turn; null when it named none. */
  models: Schema.NullOr(Schema.Array(TrimmedNonEmptyString)),
  /** The provider ran native subagents inside this turn (not engine subagent threads). */
  hasSubagents: Schema.Boolean,
  /**
   * The provider ledger's counts beyond the main agent (native subagents, compaction); null when
   * it reported none. They are not in the counts above: the turn's total adds them.
   */
  otherUsage: Schema.NullOr(
    Schema.Struct({ inputTokens: NonNegativeInt, outputTokens: NonNegativeInt }),
  ),
});
export type NablaTurnTokenUsage = typeof NablaTurnTokenUsage.Type;

export const NablaUsageReport = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  runId: Schema.NullOr(TrimmedNonEmptyString),
  attemptId: Schema.NullOr(TrimmedNonEmptyString),
  /** Nabla keeps one row per provider turn: a report sent again records nothing new. */
  providerTurnId: TrimmedNonEmptyString,
  status: NablaUsageTurnStatus,
  startedAt: Schema.NullOr(IsoDateTime),
  completedAt: Schema.NullOr(IsoDateTime),
  instanceId: ProviderInstanceId,
  driver: ProviderDriverKind,
  agentId: Schema.NullOr(TrimmedNonEmptyString),
  model: Schema.NullOr(TrimmedNonEmptyString),
  turnTokenUsage: NablaTurnTokenUsage,
  /** The thread's worktree, else its project's folder; null when the engine has neither. */
  workspacePath: Schema.NullOr(TrimmedNonEmptyString),
  subagent: Schema.Boolean,
  parentThreadId: Schema.NullOr(TrimmedNonEmptyString),
});
export type NablaUsageReport = typeof NablaUsageReport.Type;

export const NablaUsageReportReceipt = Schema.Struct({
  /** False when Nabla already had this provider turn. */
  recorded: Schema.Boolean,
});
export type NablaUsageReportReceipt = typeof NablaUsageReportReceipt.Type;

// 4.4 Memory, skills, Inbox. `agentId` is the caller: the Nabla agent id on a `nabla-*`
// instance, `basic:<instanceId>` on a basic one.

/** `project` is the registered project the thread works in; `workspace`, the team it belongs to. */
export const NablaMemoryKind = Schema.Literals([
  "personal",
  "project",
  "workspace",
  "task",
  "agent",
]);
export type NablaMemoryKind = typeof NablaMemoryKind.Type;

export const NablaMemoryCategory = Schema.Literals(["decision", "fact", "procedure"]);
export type NablaMemoryCategory = typeof NablaMemoryCategory.Type;

export const NablaMemoryEntry = Schema.Struct({
  id: TrimmedNonEmptyString,
  title: Schema.String,
  body: Schema.String,
  /** Nabla may return additional memory kinds. */
  kind: TrimmedNonEmptyString,
  /** Optional knowledge nature; open string so newer server values still decode. */
  category: Schema.optionalKey(TrimmedNonEmptyString),
  tags: Schema.Array(Schema.String),
  createdAt: IsoDateTime,
  updatedAt: IsoDateTime,
  source: Schema.NullOr(Schema.String),
  ownerAgentId: Schema.optionalKey(TrimmedNonEmptyString),
});
export type NablaMemoryEntry = typeof NablaMemoryEntry.Type;

export const NablaMemorySearchRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  query: Schema.String,
  category: Schema.optionalKey(NablaMemoryCategory),
  limit: Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: NABLA_MEMORY_SEARCH_MAX_LIMIT })),
});
export type NablaMemorySearchRequest = typeof NablaMemorySearchRequest.Type;

/** A memory a person locked (D785). Its text needs a person's permission (`NablaMemoryAskRequest`). */
export const NablaLockedMemory = Schema.Struct({
  id: TrimmedNonEmptyString,
  name: Schema.String,
});
export type NablaLockedMemory = typeof NablaLockedMemory.Type;

export const NablaMemorySearchResponse = Schema.Struct({
  entries: Schema.Array(NablaMemoryEntry),
  /** Absent when the caller reaches no locked memory. */
  locked: Schema.optionalKey(Schema.Array(NablaLockedMemory)),
  /** What the agent does about `locked`. */
  note: Schema.optionalKey(Schema.String),
});
export type NablaMemorySearchResponse = typeof NablaMemorySearchResponse.Type;

/** Names one entry for `GET` and `DELETE /memory/{entryId}`. */
export const NablaMemoryEntryRef = Schema.Struct({
  entryId: NablaPathSegment,
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
});
export type NablaMemoryEntryRef = typeof NablaMemoryEntryRef.Type;

export const NablaMemoryEntryResponse = Schema.Struct({
  entry: NablaMemoryEntry,
  /** What the agent may do with a locked memory it was allowed to read. */
  note: Schema.optionalKey(Schema.String),
  /** Set on a write that superseded an older memory. */
  replaces: Schema.optionalKey(TrimmedNonEmptyString),
});
export type NablaMemoryEntryResponse = typeof NablaMemoryEntryResponse.Type;

/** `POST /memory/{entryId}/ask`: asks a person to let this thread read a locked memory. */
export const NablaMemoryAskRequest = Schema.Struct({
  ...NablaMemoryEntryRef.fields,
  reason: TrimmedNonEmptyString,
});
export type NablaMemoryAskRequest = typeof NablaMemoryAskRequest.Type;

export const NablaMemoryAskResponse = Schema.Struct({
  ...NablaLockedMemory.fields,
  state: Schema.Literals(["waiting", "allowed", "refused"]),
  /** What the agent does meanwhile; absent once allowed. */
  note: Schema.optionalKey(Schema.String),
});
export type NablaMemoryAskResponse = typeof NablaMemoryAskResponse.Type;

export const NablaMemoryWriteRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  title: TrimmedNonEmptyString,
  body: Schema.String,
  tags: Schema.Array(TrimmedNonEmptyString),
  /** Absent: where the thread works (its team's workspace, else its project), or personal memory. */
  kind: Schema.optionalKey(NablaMemoryKind),
  /** Optional on the wire so older engines and servers interoperate. */
  category: Schema.optionalKey(NablaMemoryCategory),
  replaces: Schema.optionalKey(TrimmedNonEmptyString),
});
export type NablaMemoryWriteRequest = typeof NablaMemoryWriteRequest.Type;

export const NablaMemoryForgetResponse = Schema.Struct({ ok: Schema.Literal(true) });
export type NablaMemoryForgetResponse = typeof NablaMemoryForgetResponse.Type;

/**
 * Title of the notice that ends a turn which worked but saved no memory. It starts the turn's own
 * summary (`POST /memory/capture`); nobody has to read it, so chats leave it out.
 */
export const NABLA_MEMORY_CHECKPOINT_TITLE = "Nabla memory checkpoint";

export const NablaMemoryCaptureRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  turnId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  title: Schema.optional(Schema.NullOr(Schema.String)),
  prompt: Schema.optional(Schema.String),
  finalOutput: Schema.String,
  changedFiles: Schema.optional(Schema.Array(Schema.String)),
  workspacePath: Schema.optional(Schema.NullOr(Schema.String)),
});
export type NablaMemoryCaptureRequest = typeof NablaMemoryCaptureRequest.Type;

export const NablaMemoryCaptureResponse = Schema.Struct({
  status: TrimmedNonEmptyString,
  id: Schema.optionalKey(TrimmedNonEmptyString),
  taskId: Schema.optionalKey(TrimmedNonEmptyString),
});
export type NablaMemoryCaptureResponse = typeof NablaMemoryCaptureResponse.Type;

/**
 * Tool name of the row that says a chat carries on from the agent's last one. No agent can call
 * it. It names that chat by its id alone, since a guest or another agent may read this one.
 */
export const NABLA_LAST_CHAT_ROW = "nabla_last_chat";
export const NABLA_ORG_NOTICES_ROW = "nabla_org_notices";

/** 4.13: asks what a conversation starts with. The engine sends it, never an agent. */
export const NablaMemoryStartRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  /** The first message. Nabla repeats the words of it that occur in a memory. */
  query: Schema.String,
  /** The agent's last chat, when this one would carry on from it. */
  previousThreadId: Schema.optionalKey(TrimmedNonEmptyString),
});
export type NablaMemoryStartRequest = typeof NablaMemoryStartRequest.Type;

export const NablaMemoryStartResponse = Schema.Struct({
  /** What the agent can look up, never what a memory says. Goes ahead of the first message. */
  text: Schema.String,
  /** Answers `previousThreadId`; `closed` also when Nabla cannot tell. */
  previousChat: Schema.optionalKey(Schema.Literals(["open", "closed"])),
});
export type NablaMemoryStartResponse = typeof NablaMemoryStartResponse.Type;

/** 4.14: a turn ended at its plan's limit. The engine asks where the turn goes on, never an agent. */
export const NablaNextPlanRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  /** The instance the turn ran on, with the model and effort it ran with. */
  instanceId: ProviderInstanceId,
  /** The specialized agent the chat runs; null for a basic one. */
  agentId: Schema.NullOr(TrimmedNonEmptyString),
  /** The account listed when this session opened, even if the agent has since moved. */
  accountVersion: Schema.optionalKey(TrimmedNonEmptyString),
  model: Schema.NullOr(TrimmedNonEmptyString),
  effort: Schema.NullOr(TrimmedNonEmptyString),
  /** When the turn started: where another chat has moved the agent since holds for this one too. */
  startedAt: Schema.NullOr(IsoDateTime),
  /** When the provider says the limit lifts; null when it does not say. */
  resetAt: Schema.NullOr(IsoDateTime),
  /** The provider turned the account away, as after a subscription ended, so no window tells. */
  refused: Schema.optionalKey(Schema.Boolean),
  /** What the person last asked for, which decides between two companies' models. */
  text: Schema.String,
  runtimeMode: RuntimeMode,
  interactionMode: ProviderInteractionMode,
});
export type NablaNextPlanRequest = typeof NablaNextPlanRequest.Type;

export const NablaNextPlanResponse = Schema.Struct({
  /** Where the turn goes on; null when it stays where it is. */
  next: Schema.NullOr(
    Schema.Struct({
      instanceId: ProviderInstanceId,
      /** Null for the instance's own default. */
      model: Schema.NullOr(TrimmedNonEmptyString),
      effort: Schema.NullOr(TrimmedNonEmptyString),
    }),
  ),
  /** Why it stays, as a word for the logs; null when it goes on. */
  why: Schema.NullOr(TrimmedNonEmptyString),
  /** The accounts' names for the line the chat shows. */
  from: Schema.NullOr(TrimmedNonEmptyString),
  to: Schema.NullOr(TrimmedNonEmptyString),
});
export type NablaNextPlanResponse = typeof NablaNextPlanResponse.Type;

/** 4.15: which rules an agent follows for the settings a project brings, as Nabla measured them. */
export type NablaFolderAgent =
  | "claude"
  | "claude-built"
  | "codex"
  | "opencode"
  | "antigravity"
  | "gemini"
  | "grok"
  | "kimi"
  | "hermes"
  | "other";

/** 4.15: the engine asks before it starts an agent in a folder, never an agent. */
export const NablaFolderTrustRequest = Schema.Struct({
  threadId: Schema.optionalKey(TrimmedNonEmptyString),
  folder: Schema.String,
});
export type NablaFolderTrustRequest = typeof NablaFolderTrustRequest.Type;

export const NablaFolderTrust = Schema.Struct({
  /**
   * For each `NablaFolderAgent`: `none` (this folder starts nothing by itself with it), `trusted`,
   * `without` or `ask`. A word or an agent this engine does not know counts as `ask`.
   */
  agents: Schema.Record(Schema.String, Schema.String),
  /** A short hash, for each agent, of what was found; it changes with the settings. */
  marks: Schema.optionalKey(Schema.Record(Schema.String, Schema.String)),
  /** The folders under which an agent's own program may have noted that it trusts this one. */
  roots: Schema.Array(Schema.String),
});
export type NablaFolderTrust = typeof NablaFolderTrust.Type;

export const NablaSkillsSearchRequest = Schema.Struct({
  query: Schema.String,
  limit: PositiveInt,
});
export type NablaSkillsSearchRequest = typeof NablaSkillsSearchRequest.Type;

export const NablaSkillSummary = Schema.Struct({
  name: TrimmedNonEmptyString,
  title: Schema.String,
  description: Schema.String,
  whenToUse: Schema.optional(Schema.String),
});
export type NablaSkillSummary = typeof NablaSkillSummary.Type;

export const NablaSkillsSearchResponse = Schema.Struct({
  skills: Schema.Array(NablaSkillSummary),
});
export type NablaSkillsSearchResponse = typeof NablaSkillsSearchResponse.Type;

/** Names one skill for `GET /skills/{name}`. */
export const NablaSkillRef = Schema.Struct({ name: NablaPathSegment });
export type NablaSkillRef = typeof NablaSkillRef.Type;

export const NablaSkill = Schema.Struct({
  name: TrimmedNonEmptyString,
  title: Schema.String,
  body: Schema.String,
  version: Schema.optionalKey(Schema.String),
  icon: Schema.optionalKey(Schema.String),
  description: Schema.optionalKey(Schema.String),
});
export type NablaSkill = typeof NablaSkill.Type;

// 기존 검색 결과의 name은 식별자다. Studio 카드는 id와 화면 제목 name을 구분한다.
const skillId = Schema.String.check(Schema.isPattern(/^[a-z0-9_]{1,64}$/u));
const skillVersion = Schema.String.check(Schema.isPattern(/^[a-f0-9]{64}$/u));
const skillFields = {
  target_agent_id: Schema.optionalKey(TrimmedNonEmptyString),
  name: TrimmedNonEmptyString.check(Schema.isMaxLength(200)),
  description: TrimmedNonEmptyString.check(Schema.isMaxLength(200)),
  instructions: Schema.NonEmptyString,
  icon: Schema.optionalKey(Schema.String.check(Schema.isPattern(/^[a-zA-Z][a-zA-Z0-9_-]{0,63}$/u))),
};
const skillAuthor = Schema.Struct({
  kind: Schema.Literals(["agent", "user", "unknown"]),
  source: Schema.String,
  agentId: Schema.NullOr(Schema.String),
  agentName: Schema.NullOr(Schema.String),
});
const libraryFields = {
  id: Schema.String,
  icon: Schema.String,
  name: Schema.String,
  description: Schema.String,
  visibility: Schema.Literals(["private", "published"]),
  published: Schema.Boolean,
  shareUrl: Schema.NullOr(Schema.String),
  provenance: Schema.NullOr(
    Schema.Struct({
      createdAt: Schema.NullOr(Schema.String),
      updatedAt: Schema.NullOr(Schema.String),
      createdBy: skillAuthor,
      updatedBy: skillAuthor,
    }),
  ),
  version: skillVersion,
  attachedAgentIds: Schema.Array(Schema.String),
  editable: Schema.Boolean,
};
const skillCardFields = { ...libraryFields, draft: Schema.Boolean };
export const NablaStudioSkillCard = Schema.Struct(skillCardFields);
export type NablaStudioSkillCard = typeof NablaStudioSkillCard.Type;
export const NablaStudioSkill = Schema.Struct({ ...skillCardFields, instructions: Schema.String });
export type NablaStudioSkill = typeof NablaStudioSkill.Type;
export const NablaStudioSkillList = Schema.Struct({ skills: Schema.Array(NablaStudioSkillCard) });
export type NablaStudioSkillList = typeof NablaStudioSkillList.Type;
export const NablaStudioSkillCreate = Schema.Struct({ id: skillId, ...skillFields });
export type NablaStudioSkillCreate = typeof NablaStudioSkillCreate.Type;
export const NablaStudioSkillUpdate = Schema.Struct({ ...skillFields, baseVersion: skillVersion });
export type NablaStudioSkillUpdate = typeof NablaStudioSkillUpdate.Type;
export const NablaStudioSkillRevision = Schema.Struct({ baseVersion: skillVersion });
export type NablaStudioSkillRevision = typeof NablaStudioSkillRevision.Type;
export const NablaStudioSkillDeleted = Schema.Struct({
  id: Schema.String,
  deleted: Schema.Literal(true),
});
export type NablaStudioSkillDeleted = typeof NablaStudioSkillDeleted.Type;

// 지침, MCP 등록과 권한 검사, 클라이언트의 도구 표시가 같은 이름을 쓴다.
export const NABLA_STUDIO_SAVE_TOOLS = {
  skill: "nabla_skills_save",
  tool: "nabla_tools_save",
} as const;

const skillSaveFields = {
  id: skillId,
  ...skillFields,
  baseVersion: Schema.optionalKey(skillVersion),
};
export const NablaMcpSkillSaveInput = Schema.Struct(skillSaveFields);
export type NablaMcpSkillSaveInput = typeof NablaMcpSkillSaveInput.Type;
export const NablaSkillSaveRequest = Schema.Struct({
  ...skillSaveFields,
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
});
export type NablaSkillSaveRequest = typeof NablaSkillSaveRequest.Type;
export const NablaSkillSaveResponse = Schema.Struct({
  id: skillId,
  version: skillVersion,
  published: Schema.Boolean,
  target_agent_id: Schema.optionalKey(Schema.NullOr(TrimmedNonEmptyString)),
});
export type NablaSkillSaveResponse = typeof NablaSkillSaveResponse.Type;

const toolId = Schema.String.check(Schema.isPattern(/^[a-z0-9_][a-z0-9_-]{0,63}$/u));
const agentToolOperations = ["template", "json_pointer", "mcp", "model"] as const;
const toolOperation = Schema.Literals([...agentToolOperations, "script"]);

/** One check of a tool made of code: what the tool gets, and the answer it must give. */
export const NablaToolTest = Schema.Struct({
  about: Schema.String,
  arguments: Schema.Record(Schema.String, Schema.Unknown),
  expect: Schema.optional(Schema.Unknown),
  contains: Schema.optional(Schema.String),
  error: Schema.optional(Schema.String),
  tolerance: Schema.optional(Schema.Finite),
});
export type NablaToolTest = typeof NablaToolTest.Type;

/** What a tool made of code takes. An input of kind `file` takes the text of a file. */
export const NablaToolInput = Schema.Struct({
  name: Schema.String,
  kind: Schema.String,
  required: Schema.Boolean,
  about: Schema.String,
  choices: Schema.optionalKey(Schema.Array(Schema.Union([Schema.String, Schema.Number]))),
});
export type NablaToolInput = typeof NablaToolInput.Type;

/** How well the tests guard a tool made of code: they noticed this many of the wrong changes. */
export const NablaToolProof = Schema.Struct({
  tests: NonNegativeInt,
  changes: NonNegativeInt,
  noticed: NonNegativeInt,
});
export type NablaToolProof = typeof NablaToolProof.Type;

const toolFields = {
  name: skillFields.name,
  description: skillFields.description,
  icon: skillFields.icon,
  target_agent_id: skillFields.target_agent_id,
  operation: toolOperation,
  /** The code, for `script`. */
  expression: Schema.optionalKey(Schema.String.check(Schema.isMaxLength(12_000))),
  serverId: Schema.optionalKey(TrimmedNonEmptyString),
  toolName: Schema.optionalKey(TrimmedNonEmptyString),
  /** A model on this computer as `<server>:<model>`, such as `ollama:qwen3:4b` or `labs:ep_...`. */
  model: Schema.optionalKey(TrimmedNonEmptyString),
  /** For `script` only. Nabla runs them before it saves the tool. */
  tests: Schema.optionalKey(Schema.Array(NablaToolTest)),
};
const toolSummary = {
  operation: Schema.Literals([...agentToolOperations, "script", "decision"]),
  destination: Schema.optionalKey(Schema.String),
  decision: Schema.optionalKey(
    Schema.Struct({
      provider: Schema.String,
      model: Schema.String,
      type: Schema.Literals(["predicate", "choice", "score"]),
      question: Schema.optionalKey(Schema.String),
      threshold: Schema.optionalKey(Schema.Number),
      options: Schema.optionalKey(Schema.Array(Schema.String)),
    }),
  ),
  parameters: Schema.Array(Schema.String),
  /** For `script` only. */
  inputs: Schema.optionalKey(Schema.Array(NablaToolInput)),
};
const toolDefinition = {
  expression: Schema.String,
  serverId: Schema.NullOr(Schema.String),
  toolName: Schema.NullOr(Schema.String),
  /** Absent when Nabla is older than local model tools. */
  model: Schema.optionalKey(Schema.NullOr(Schema.String)),
  tests: Schema.optionalKey(Schema.Array(NablaToolTest)),
  proof: Schema.optionalKey(NablaToolProof),
};
export const NablaStudioToolCard = Schema.Struct({ ...libraryFields, ...toolSummary });
export type NablaStudioToolCard = typeof NablaStudioToolCard.Type;
export const NablaStudioTool = Schema.Struct({
  ...libraryFields,
  ...toolSummary,
  ...toolDefinition,
});
export type NablaStudioTool = typeof NablaStudioTool.Type;
export const NablaStudioToolList = Schema.Struct({ tools: Schema.Array(NablaStudioToolCard) });
export type NablaStudioToolList = typeof NablaStudioToolList.Type;
export const NablaStudioToolCreate = Schema.Struct({
  id: toolId,
  ...toolFields,
  source: Schema.optionalKey(Schema.Literals(["studio", "builder"])),
});
export type NablaStudioToolCreate = typeof NablaStudioToolCreate.Type;
export const NablaStudioToolUpdate = Schema.Struct({ ...toolFields, baseVersion: skillVersion });
export type NablaStudioToolUpdate = typeof NablaStudioToolUpdate.Type;
export const NablaStudioToolRevision = NablaStudioSkillRevision;
export type NablaStudioToolRevision = typeof NablaStudioToolRevision.Type;
export const NablaStudioToolDeleted = NablaStudioSkillDeleted;
export type NablaStudioToolDeleted = typeof NablaStudioToolDeleted.Type;

const toolRow = {
  id: toolId,
  icon: Schema.String,
  name: Schema.String,
  description: Schema.String,
  published: Schema.Boolean,
  version: skillVersion,
  ...toolSummary,
};
const callerFields = { threadId: TrimmedNonEmptyString, agentId: TrimmedNonEmptyString };
export const NablaToolRef = Schema.Struct({ id: toolId });
export type NablaToolRef = typeof NablaToolRef.Type;
export const NablaTool = Schema.Struct({ ...toolRow, ...toolDefinition });
export type NablaTool = typeof NablaTool.Type;
export const NablaToolSummary = Schema.Struct(toolRow);
export type NablaToolSummary = typeof NablaToolSummary.Type;
export const NablaToolsSearchResponse = Schema.Struct({
  tools: Schema.Array(NablaToolSummary),
});
export type NablaToolsSearchResponse = typeof NablaToolsSearchResponse.Type;
const { tests: _tests, ...agentToolFields } = toolFields;
// Only the person's click saves code, so what an agent saves by itself is of the other kinds.
const toolSaveFields = {
  id: toolId,
  ...agentToolFields,
  operation: Schema.Literals(agentToolOperations),
  baseVersion: Schema.optionalKey(skillVersion),
};
export const NablaMcpToolSaveInput = Schema.Struct(toolSaveFields);
export type NablaMcpToolSaveInput = typeof NablaMcpToolSaveInput.Type;
export const NablaToolSaveRequest = Schema.Struct({ ...toolSaveFields, ...callerFields });
export type NablaToolSaveRequest = typeof NablaToolSaveRequest.Type;
export const NablaToolSaveResponse = Schema.Struct({
  ...NablaSkillSaveResponse.fields,
  id: toolId,
});
export type NablaToolSaveResponse = typeof NablaToolSaveResponse.Type;
export const NablaDecisionDefinition = Schema.Struct({
  provider: TrimmedNonEmptyString,
  model: TrimmedNonEmptyString,
  type: Schema.Literals(["predicate", "choice", "score"]),
  question: TrimmedNonEmptyString.check(Schema.isMaxLength(4096)),
  threshold: Schema.Finite.check(Schema.isBetween({ minimum: 0, maximum: 1 })),
  options: Schema.optionalKey(Schema.Array(TrimmedNonEmptyString).check(Schema.isMaxLength(255))),
  examples: Schema.Array(
    Schema.Struct({
      input: Schema.String.check(Schema.isMinLength(1), Schema.isMaxLength(8192)),
      expect: Schema.NullOr(Schema.Union([Schema.Boolean, Schema.String, Schema.Finite])),
    }),
  ).check(Schema.isMinLength(1), Schema.isMaxLength(20)),
});

/** The card checks definitions without saving tools or running examples. */
export const NablaToolCheckRequest = Schema.Struct({
  id: toolId,
  ...toolFields,
  operation: toolSummary.operation,
  decision: Schema.optionalKey(NablaDecisionDefinition),
  baseVersion: Schema.optionalKey(skillVersion),
});
export type NablaToolCheckRequest = typeof NablaToolCheckRequest.Type;
export const NablaToolCheckResponse = Schema.Struct({ problems: Schema.Array(Schema.String) });
export type NablaToolCheckResponse = typeof NablaToolCheckResponse.Type;

/**
 * The words of agents nobody saved yet, with those of their new skills. Nabla answers what saving
 * them would refuse, such as a key or an address, and saves nothing.
 */
export const NablaAgentsCheckRequest = Schema.Struct({
  agents: Schema.Array(
    Schema.Struct({
      name: Schema.String,
      description: Schema.String,
      instructions: Schema.String,
      skills: Schema.Array(Schema.Struct({ title: Schema.String, text: Schema.String })),
    }),
  ),
});
export type NablaAgentsCheckRequest = typeof NablaAgentsCheckRequest.Type;
export const NablaAgentsCheckResponse = NablaToolCheckResponse;
export type NablaAgentsCheckResponse = typeof NablaAgentsCheckResponse.Type;

const toolCallFields = {
  id: toolId,
  arguments: Schema.Record(Schema.String, Schema.Unknown),
  baseVersion: Schema.optionalKey(skillVersion),
};
export const NablaMcpToolCallInput = Schema.Struct({
  ...toolCallFields,
  files: Schema.optionalKey(Schema.Record(Schema.String, Schema.String)).annotate({
    description:
      "For inputs that take a file's text: the input's name and the path of a text file in this thread's folder.",
  }),
});
export type NablaMcpToolCallInput = typeof NablaMcpToolCallInput.Type;
export const NablaToolCallRequest = Schema.Struct({
  ...toolCallFields,
  ...callerFields,
  /** True from a read-only or Plan session, where Nabla runs only the tools that change nothing. */
  readOnly: Schema.optionalKey(Schema.Boolean),
});
export type NablaToolCallRequest = typeof NablaToolCallRequest.Type;
export const NablaToolCallResponse = Schema.Struct({
  id: toolId,
  version: skillVersion,
  output: Schema.String,
  /** The tool's name, which the row of the call shows. */
  studioTool: Schema.optionalKey(Schema.String),
});
export type NablaToolCallResponse = typeof NablaToolCallResponse.Type;

export const NablaInboxQuestionFields = {
  question: Schema.optionalKey(Schema.String),
  choices: Schema.optionalKey(Schema.Array(Schema.String)),
};

export const NablaInboxSubmitRequest = Schema.Struct({
  ...NablaInboxQuestionFields,
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  title: TrimmedNonEmptyString,
  body: Schema.String,
  /** Nabla files one Inbox item per key, so a retried submit is not duplicated. */
  reportKey: TrimmedNonEmptyString,
});
export type NablaInboxSubmitRequest = typeof NablaInboxSubmitRequest.Type;

export const NablaInboxSubmitResponse = Schema.Struct({
  question: Schema.optionalKey(Schema.String),
  note: Schema.optionalKey(Schema.String),
  id: TrimmedNonEmptyString,
  created: Schema.Boolean,
});
export type NablaInboxSubmitResponse = typeof NablaInboxSubmitResponse.Type;

// 4.6 Teams. A person approves every run request in the Nabla Inbox; nothing here starts a run.
// `agentId` is the caller, as in 4.4.

/** One node of a team as Nabla shows it to the engine; role prompts are never sent. */
export const NablaTeamNode = Schema.Struct({
  id: TrimmedNonEmptyString,
  kind: Schema.String,
  /** The node's role title, or null. */
  role: Schema.NullOr(Schema.String),
  /** The agents that can run the node: its slot, then its pool. */
  agents: Schema.Array(Schema.String),
  /** The permission the node declares, or null when the run's limit applies. */
  permission: Schema.NullOr(Schema.String),
});
export type NablaTeamNode = typeof NablaTeamNode.Type;

export const NablaTeam = Schema.Struct({
  id: TrimmedNonEmptyString,
  name: Schema.String,
  description: Schema.String,
  mode: Schema.optionalKey(NablaTeamMode),
  /** Nabla agent ids of the team's members. */
  agents: Schema.Array(TrimmedNonEmptyString),
  nodes: Schema.Array(NablaTeamNode),
});
export type NablaTeam = typeof NablaTeam.Type;

export const NablaTeamsResponse = teamRow(Schema.Struct({ teams: Schema.Array(NablaTeam) }));
export type NablaTeamsResponse = typeof NablaTeamsResponse.Type;

/** Nabla's permission words; a person sees the requested one on the approval card. */
export const NablaTeamPermission = Schema.Literals(["plan", "research", "edits", "full"]);
export type NablaTeamPermission = typeof NablaTeamPermission.Type;

// Characters as Nabla counts them: code points, so a cut never splits one.
const NABLA_THREAD_TITLE_MAX_LENGTH = 200;
const codePoints = (text: string) => Array.from(text);

const NablaThreadTitle = TrimmedNonEmptyString.check(
  Schema.makeFilter((value: string) => codePoints(value).length <= NABLA_THREAD_TITLE_MAX_LENGTH, {
    expected: `at most ${NABLA_THREAD_TITLE_MAX_LENGTH} characters`,
  }),
);

/** A thread's title as a run request carries it: trimmed, at most 200 characters, else null. */
export const nablaThreadTitle = (title: string): string | null =>
  codePoints(title.trim()).slice(0, NABLA_THREAD_TITLE_MAX_LENGTH).join("").trimEnd() || null;

/** `teamId` names the route; the rest is the body of `POST /teams/{teamId}/run-requests`. */
export const NablaTeamRunRequest = Schema.Struct({
  teamId: NablaPathSegment,
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  query: TrimmedNonEmptyString,
  /** An absolute path, or null for none. */
  workspace: Schema.NullOr(TrimmedNonEmptyString),
  permission: NablaTeamPermission,
  /** The calling thread's title, which the Inbox card shows instead of its id; null for none. */
  threadTitle: Schema.NullOr(NablaThreadTitle),
});
export type NablaTeamRunRequest = typeof NablaTeamRunRequest.Type;

export const NablaTeamRunRequestReceipt = Schema.Struct({
  requestId: TrimmedNonEmptyString,
  status: Schema.Literal("pending_approval"),
  /** Where a person approves it: "Nabla Inbox". */
  approveIn: TrimmedNonEmptyString,
});
export type NablaTeamRunRequestReceipt = typeof NablaTeamRunRequestReceipt.Type;

/** Names one request for `GET /run-requests/{requestId}`. */
export const NablaRunRequestRef = Schema.Struct({
  requestId: NablaPathSegment,
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
});
export type NablaRunRequestRef = typeof NablaRunRequestRef.Type;

export const NablaRunRequestStatus = Schema.Literals([
  "pending_approval",
  "approved",
  "rejected",
  "expired",
]);
export type NablaRunRequestStatus = typeof NablaRunRequestStatus.Type;

export const NablaRunRequestState = teamRow(
  Schema.Struct({
    requestId: TrimmedNonEmptyString,
    teamId: TrimmedNonEmptyString,
    status: NablaRunRequestStatus,
    /** Set once a person approved the request. */
    runId: Schema.optionalKey(Schema.NullOr(TrimmedNonEmptyString)),
    /** Why it was rejected or expired, when Nabla says. */
    reason: Schema.optionalKey(Schema.NullOr(Schema.String)),
  }),
);
export type NablaRunRequestState = typeof NablaRunRequestState.Type;

/** Names one run for `GET /runs/{runId}` and `POST /runs/{runId}/cancel`. */
export const NablaRunRef = Schema.Struct({
  runId: NablaPathSegment,
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
});
export type NablaRunRef = typeof NablaRunRef.Type;

/** Nabla's frozen CLI run status words (Nabla invariant 6). */
export const NablaRunStatus = Schema.Literals([
  "running",
  "ok",
  "failed",
  "timeout",
  "parse_error",
  "stopped",
]);
export type NablaRunStatus = typeof NablaRunStatus.Type;

/** One swarm inside a run: how far its pieces are. The pieces listed are the ones worth reading first. */
export const NablaRunSwarm = Schema.Struct({
  node: TrimmedNonEmptyString,
  phase: Schema.String,
  round: Schema.Number,
  paused: Schema.Boolean,
  /** Pieces in each state, and `total`. */
  counts: Schema.Record(Schema.String, Schema.Number),
  /** How many of the points that say when the job is done are met. Absent when it has none. */
  goalMet: Schema.optionalKey(Schema.Number),
  goalTotal: Schema.optionalKey(Schema.Number),
  /** Those points one by one, as open as `pieces`. */
  goal: Schema.optionalKey(
    Schema.Array(
      Schema.Struct({
        text: Schema.String,
        state: Schema.String,
        why: Schema.optionalKey(Schema.String),
      }),
    ),
  ),
  /** Absent when the person who approved the run did not share its result. */
  pieces: Schema.optionalKey(
    Schema.Array(
      Schema.Struct({
        id: Schema.String,
        title: Schema.String,
        state: Schema.String,
        worker: Schema.NullOr(Schema.String),
        reason: Schema.optionalKey(Schema.String),
      }),
    ),
  ),
  piecesNotShown: Schema.optionalKey(Schema.Number),
});
export type NablaRunSwarm = typeof NablaRunSwarm.Type;

export const NablaRunState = teamRow(
  Schema.Struct({
    runId: TrimmedNonEmptyString,
    teamId: TrimmedNonEmptyString,
    status: NablaRunStatus,
    startedAt: Schema.NullOr(IsoDateTime),
    finishedAt: Schema.NullOr(IsoDateTime),
    nodes: Schema.Array(Schema.Struct({ id: TrimmedNonEmptyString, status: Schema.String })),
    /** Present when the run has swarms. A shape this engine cannot read is null, never a failed status. */
    swarms: Schema.optionalKey(ForwardCompatibleNullable(Schema.Array(NablaRunSwarm))),
    /** The run's final answer, at most 8000 characters. */
    output: Schema.NullOr(Schema.String),
    problems: Schema.Array(Schema.String),
  }),
);
export type NablaRunState = typeof NablaRunState.Type;

export const NablaRunCancelResponse = Schema.Struct({
  ok: Schema.Literal(true),
  status: NablaRunStatus,
});
export type NablaRunCancelResponse = typeof NablaRunCancelResponse.Type;

// 4.9 Organization tools (`/org/*`). Active only for threads in an organization project.

/** `GET /org/threads` lists at most this many organization thread ids. */
export const NABLA_ORG_THREADS_MAX = 2_000;
/** A claim names at most this many project-relative POSIX path patterns. */
export const NABLA_ORG_CLAIM_PATHS_MAX = 20;
/** Maximum length (code points) of one claim path pattern. */
const NABLA_ORG_CLAIM_PATH_MAX_LENGTH = 200;
/** Maximum length (code points) of a claim note. */
export const NABLA_ORG_CLAIM_NOTE_MAX_LENGTH = 200;

/** Idempotency key for organization message sends and claims (1-64 chars of `[A-Za-z0-9_-]`). */
export const NablaOrgRequestId = Schema.String.check(Schema.isPattern(/^[A-Za-z0-9_-]{1,64}$/u));
export type NablaOrgRequestId = typeof NablaOrgRequestId.Type;

/** Whether `value` is a project-relative POSIX claim path pattern (1-200 chars, no `..`, `/`, `\`, drive letter or controls). */
export const isValidNablaOrgClaimPath = (value: string): boolean => {
  if (value.trim() !== value || value.length === 0) return false;
  if (codePoints(value).length > NABLA_ORG_CLAIM_PATH_MAX_LENGTH) return false;
  if (value.startsWith("/") || value.includes("\\") || /^[A-Za-z]:/u.test(value)) return false;
  if (/[\u0000-\u001f\u007f]/u.test(value)) return false;
  if (value.split("/").includes("..")) return false;
  return true;
};

export const NablaOrgThreadsResponse = Schema.Struct({
  threads: Schema.Array(TrimmedNonEmptyString).check(Schema.isMaxLength(NABLA_ORG_THREADS_MAX)),
});
export type NablaOrgThreadsResponse = typeof NablaOrgThreadsResponse.Type;

export const NablaOrgCallerRef = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
});
export type NablaOrgCallerRef = typeof NablaOrgCallerRef.Type;

export const NablaOrgSessionClaimSummary = Schema.Struct({
  id: TrimmedNonEmptyString,
  summary: Schema.String,
});
export type NablaOrgSessionClaimSummary = typeof NablaOrgSessionClaimSummary.Type;

export const NablaOrgSession = Schema.Struct({
  project: Schema.optionalKey(Schema.Struct({ id: Schema.String, name: Schema.String })),
  address: TrimmedNonEmptyString,
  title: Schema.String,
  agent: Schema.NullOr(Schema.String),
  /** Self-chosen display name; unverified data. */
  personLabel: Schema.String,
  mine: Schema.Boolean,
  state: TrimmedNonEmptyString,
  claim: Schema.NullOr(NablaOrgSessionClaimSummary),
  updatedAt: Schema.NullOr(IsoDateTime),
});
export type NablaOrgSession = typeof NablaOrgSession.Type;

export const NablaOrgMessageKind = Schema.Literals(["tell", "ask", "answer"]);
export type NablaOrgMessageKind = typeof NablaOrgMessageKind.Type;

export const NablaOrgMessageState = Schema.Literals([
  "waiting",
  "held",
  "delivered",
  "replaced",
  "declined",
  "expired",
  "failed",
]);
export type NablaOrgMessageState = typeof NablaOrgMessageState.Type;

export const NablaOrgSentMessage = Schema.Struct({
  id: TrimmedNonEmptyString,
  to: TrimmedNonEmptyString,
  state: NablaOrgMessageState,
  at: IsoDateTime,
});
export type NablaOrgSentMessage = typeof NablaOrgSentMessage.Type;

export const NablaOrgSessionsResponse = Schema.Struct({
  project: Schema.String,
  sessions: Schema.Array(NablaOrgSession),
  sent: Schema.Array(NablaOrgSentMessage),
});
export type NablaOrgSessionsResponse = typeof NablaOrgSessionsResponse.Type;

export const NablaOrgMessageSendRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  to: TrimmedNonEmptyString,
  text: TrimmedNonEmptyString,
  replyTo: Schema.NullOr(TrimmedNonEmptyString),
  requestId: NablaOrgRequestId,
  kind: Schema.optionalKey(NablaOrgMessageKind),
  about: Schema.optionalKey(Schema.String),
  waitMinutes: Schema.optionalKey(Schema.Number),
  otherwise: Schema.optionalKey(Schema.String),
});
export type NablaOrgMessageSendRequest = typeof NablaOrgMessageSendRequest.Type;

export const NablaOrgMessageSendResponse = Schema.Union([
  Schema.Struct({
    id: TrimmedNonEmptyString,
    to: TrimmedNonEmptyString,
    state: Schema.Literals(["held", "delivered", "waiting"]),
    note: Schema.String,
    deadlineAt: Schema.optionalKey(IsoDateTime),
  }),
  Schema.Struct({
    state: Schema.Literal("refused"),
    code: TrimmedNonEmptyString,
    note: Schema.String,
  }),
]);
export type NablaOrgMessageSendResponse = typeof NablaOrgMessageSendResponse.Type;

export const NablaOrgNoticeItem = Schema.Struct({
  id: TrimmedNonEmptyString,
  kind: Schema.Literals(["tell", "answer"]),
  from: Schema.Struct({
    address: Schema.String,
    agent: Schema.String,
  }),
  sentAt: IsoDateTime,
  text: Schema.String,
});
export type NablaOrgNoticeItem = typeof NablaOrgNoticeItem.Type;

export const NablaOrgNoticesResponse = Schema.Struct({
  text: Schema.String,
  ids: Schema.Array(TrimmedNonEmptyString),
  notices: Schema.Array(NablaOrgNoticeItem),
});
export type NablaOrgNoticesResponse = typeof NablaOrgNoticesResponse.Type;

export const NablaOrgNoticesAckRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  runId: Schema.NullOr(TrimmedNonEmptyString),
  ids: Schema.Array(TrimmedNonEmptyString),
});
export type NablaOrgNoticesAckRequest = typeof NablaOrgNoticesAckRequest.Type;

export const NablaOrgNoticesAckResponse = Schema.Struct({
  told: NonNegativeInt,
});
export type NablaOrgNoticesAckResponse = typeof NablaOrgNoticesAckResponse.Type;

export const NablaOrgClaimHolder = Schema.Struct({
  address: Schema.NullOr(TrimmedNonEmptyString),
  agent: Schema.NullOr(Schema.String),
  /** Self-chosen display name; unverified data. */
  personLabel: Schema.String,
  mine: Schema.Boolean,
});
export type NablaOrgClaimHolder = typeof NablaOrgClaimHolder.Type;

export const NablaOrgClaim = Schema.Struct({
  id: TrimmedNonEmptyString,
  holder: NablaOrgClaimHolder,
  taskRef: Schema.NullOr(TrimmedNonEmptyString),
  paths: Schema.Array(Schema.String),
  note: Schema.String,
  since: IsoDateTime,
  ends: TrimmedNonEmptyString,
});
export type NablaOrgClaim = typeof NablaOrgClaim.Type;

export const NablaOrgClaimsRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  path: Schema.optionalKey(TrimmedNonEmptyString),
  taskRef: Schema.optionalKey(TrimmedNonEmptyString),
});
export type NablaOrgClaimsRequest = typeof NablaOrgClaimsRequest.Type;

export const NablaOrgClaimsResponse = Schema.Struct({
  claims: Schema.Array(NablaOrgClaim),
});
export type NablaOrgClaimsResponse = typeof NablaOrgClaimsResponse.Type;

export const NablaOrgClaimRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  taskRef: Schema.NullOr(TrimmedNonEmptyString),
  paths: Schema.Array(TrimmedNonEmptyString).check(Schema.isMaxLength(NABLA_ORG_CLAIM_PATHS_MAX)),
  note: Schema.String,
  requestId: NablaOrgRequestId,
});
export type NablaOrgClaimRequest = typeof NablaOrgClaimRequest.Type;

export const NablaOrgClaimResponse = Schema.Union([
  Schema.Struct({
    state: Schema.Literal("claimed"),
    claim: NablaOrgClaim,
  }),
  Schema.Struct({
    state: Schema.Literal("claimed_by_other"),
    heldBy: Schema.Array(NablaOrgClaim),
    note: Schema.String,
  }),
]);
export type NablaOrgClaimResponse = typeof NablaOrgClaimResponse.Type;

/** Names one claim for `DELETE /org/claims/{claimId}`. */
export const NablaOrgClaimReleaseRef = Schema.Struct({
  claimId: NablaPathSegment,
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
});
export type NablaOrgClaimReleaseRef = typeof NablaOrgClaimReleaseRef.Type;

export const NablaOrgClaimReleaseResponse = Schema.Struct({
  state: Schema.Literal("released"),
});
export type NablaOrgClaimReleaseResponse = typeof NablaOrgClaimReleaseResponse.Type;

// Keep new server fields intact as the reply crosses both the HTTP and MCP codecs.
const orgRecord = <Fields extends Schema.Struct.Fields>(fields: Fields) =>
  Schema.StructWithRest(Schema.Struct(fields), [Schema.Record(Schema.String, Schema.Unknown)]);

const OrgAuthor = orgRecord({
  agent: Schema.NullOr(Schema.String),
  personLabel: Schema.String,
  mine: Schema.Boolean,
});
const TodoTeam = Schema.NullOr(orgRecord({ id: Schema.String, name: Schema.String }));
export const NablaOrgTodo = orgRecord({
  id: Schema.String,
  title: Schema.String,
  doneWhen: Schema.Array(Schema.String),
  team: TodoTeam,
  links: Schema.Array(Schema.String),
  state: Schema.Literals(["todo", "working", "waiting", "stopped", "done"]),
  session: Schema.NullOr(orgRecord({ address: Schema.String, mine: Schema.Boolean })),
  author: OrgAuthor,
  /** Another member, or an agent of theirs, wrote or changed the text. Absent: not known. */
  wordsOfOthers: Schema.optionalKey(Schema.Boolean),
  revision: Schema.String,
});
export type NablaOrgTodo = typeof NablaOrgTodo.Type;

export const NablaOrgTodosRequest = Schema.Struct({
  ...NablaOrgCallerRef.fields,
  team: Schema.optionalKey(Schema.String),
  state: Schema.optionalKey(Schema.Literals(["open", "done"])),
  limit: Schema.optionalKey(Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: 50 }))),
});
export type NablaOrgTodosRequest = typeof NablaOrgTodosRequest.Type;

export const NablaOrgTodosResponse = orgRecord({
  team: TodoTeam,
  total: NonNegativeInt,
  todos: Schema.Array(NablaOrgTodo),
});
export type NablaOrgTodosResponse = typeof NablaOrgTodosResponse.Type;

export const NablaOrgTodoAddRequest = Schema.Struct({
  ...NablaOrgCallerRef.fields,
  title: Schema.String,
  doneWhen: Schema.Array(Schema.String),
  team: Schema.NullOr(Schema.String),
  links: Schema.Array(Schema.String),
  at: Schema.Literals(["top", "end"]),
  requestId: Schema.String,
});
export type NablaOrgTodoAddRequest = typeof NablaOrgTodoAddRequest.Type;

const TodoRefused = orgRecord({
  state: Schema.Literal("refused"),
  code: Schema.String,
  note: Schema.String,
  todo: Schema.optionalKey(NablaOrgTodo),
});
export const NablaOrgTodoAddResponse = Schema.Union([
  orgRecord({ state: Schema.Literals(["added", "existing"]), todo: NablaOrgTodo }),
  TodoRefused,
]);
export type NablaOrgTodoAddResponse = typeof NablaOrgTodoAddResponse.Type;

export const NablaOrgTodoUpdateRequest = Schema.Struct({
  ...NablaOrgCallerRef.fields,
  id: NablaPathSegment,
  baseRevision: Schema.String,
  title: Schema.optionalKey(Schema.String),
  doneWhen: Schema.optionalKey(Schema.Array(Schema.String)),
  team: Schema.optionalKey(Schema.String),
  links: Schema.optionalKey(Schema.Array(Schema.String)),
  before: Schema.optionalKey(Schema.String),
  start: Schema.optionalKey(Schema.Literal(true)),
  done: Schema.optionalKey(Schema.Literal(true)),
  reopen: Schema.optionalKey(Schema.Literal(true)),
});
export type NablaOrgTodoUpdateRequest = typeof NablaOrgTodoUpdateRequest.Type;

export const NablaOrgTodoUpdateResponse = Schema.Union([
  orgRecord({ state: Schema.Literal("updated"), todo: NablaOrgTodo }),
  TodoRefused,
]);
export type NablaOrgTodoUpdateResponse = typeof NablaOrgTodoUpdateResponse.Type;

export const NablaOrgProject = orgRecord({
  id: Schema.String,
  name: Schema.String,
  goal: Schema.String,
  team: Schema.NullOr(Schema.String),
  parentId: Schema.NullOr(Schema.String),
  createdAt: Schema.NullOr(Schema.String),
  createdBy: Schema.NullOr(OrgAuthor),
  /** Another member, or an agent of theirs, wrote or changed the name or goal. Absent: not known. */
  wordsOfOthers: Schema.optionalKey(Schema.Boolean),
  deletedAt: Schema.NullOr(Schema.String),
  revision: Schema.NullOr(Schema.String),
});
export type NablaOrgProject = typeof NablaOrgProject.Type;

export const NablaOrgProjectsRequest = Schema.Struct({
  ...NablaOrgCallerRef.fields,
  deleted: Schema.optionalKey(Schema.Boolean),
});
export type NablaOrgProjectsRequest = typeof NablaOrgProjectsRequest.Type;
export const NablaOrgProjectsResponse = orgRecord({
  projects: Schema.Array(NablaOrgProject),
  here: Schema.String,
});
export type NablaOrgProjectsResponse = typeof NablaOrgProjectsResponse.Type;

const projectFields = {
  goal: Schema.optionalKey(Schema.String),
  team: Schema.optionalKey(Schema.NullOr(Schema.String)),
};
export const NablaOrgProjectCreateRequest = Schema.Struct({
  ...NablaOrgCallerRef.fields,
  name: Schema.String,
  ...projectFields,
  parentId: Schema.optionalKey(Schema.String),
  requestId: Schema.String,
});
export type NablaOrgProjectCreateRequest = typeof NablaOrgProjectCreateRequest.Type;
export const NablaOrgProjectCreateResponse = orgRecord({
  project: NablaOrgProject,
  existing: Schema.Boolean,
});
export type NablaOrgProjectCreateResponse = typeof NablaOrgProjectCreateResponse.Type;

export const NablaOrgProjectRef = Schema.Struct({
  ...NablaOrgCallerRef.fields,
  id: NablaPathSegment,
});
export type NablaOrgProjectRef = typeof NablaOrgProjectRef.Type;
export const NablaOrgProjectUpdateRequest = Schema.Struct({
  ...NablaOrgProjectRef.fields,
  baseRevision: Schema.String,
  name: Schema.optionalKey(Schema.String),
  ...projectFields,
});
export type NablaOrgProjectUpdateRequest = typeof NablaOrgProjectUpdateRequest.Type;
export const NablaOrgProjectResponse = orgRecord({ project: NablaOrgProject });
export type NablaOrgProjectResponse = typeof NablaOrgProjectResponse.Type;

export const NablaOrgProjectPlaceResponse = Schema.Struct({
  workspaceRoot: TrimmedNonEmptyString,
  projectTitle: TrimmedNonEmptyString,
});
export type NablaOrgProjectPlaceResponse = typeof NablaOrgProjectPlaceResponse.Type;

export const NablaOrgProjectMoveRequest = Schema.Struct({
  started: Schema.optionalKey(Schema.Boolean),
  ...NablaOrgProjectRef.fields,
  targetThreadId: NablaPathSegment,
});
export type NablaOrgProjectMoveRequest = typeof NablaOrgProjectMoveRequest.Type;
export const NablaOrgProjectMoveResponse = orgRecord({
  announced: Schema.optionalKey(Schema.Boolean),
  threadId: Schema.String,
  projectId: Schema.String,
});
export type NablaOrgProjectMoveResponse = typeof NablaOrgProjectMoveResponse.Type;

// 4.10 Platform reads: core memory, evals, routines, tasks, spend, runs, apps.

const NABLA_EVAL_SEARCH_MAX_LIMIT = 50;
const NABLA_PROPOSALS_MAX_LIMIT = 50;
const NABLA_TASKS_MAX_LIMIT = 30;
const NABLA_RUNS_MAX_LIMIT = 30;
const NABLA_APPS_MAX_LIMIT = 50;

export const NablaMemoryCoreBlock = Schema.Struct({
  id: TrimmedNonEmptyString,
  label: Schema.String,
  scope: TrimmedNonEmptyString,
  mutability: TrimmedNonEmptyString,
  version: NonNegativeInt,
  size: NonNegativeInt,
  charLimit: NonNegativeInt,
  body: Schema.String,
  updatedAt: Schema.NullOr(Schema.String),
});
export type NablaMemoryCoreBlock = typeof NablaMemoryCoreBlock.Type;

export const NablaMemoryCoreRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
});
export type NablaMemoryCoreRequest = typeof NablaMemoryCoreRequest.Type;

export const NablaMemoryCoreResponse = Schema.Struct({
  enabled: Schema.Boolean,
  blocks: Schema.Array(NablaMemoryCoreBlock),
});
export type NablaMemoryCoreResponse = typeof NablaMemoryCoreResponse.Type;

export const NablaEvalSummary = Schema.Struct({
  id: TrimmedNonEmptyString,
  name: Schema.String,
  kind: TrimmedNonEmptyString,
  description: Schema.String,
  tags: Schema.Array(Schema.String),
});
export type NablaEvalSummary = typeof NablaEvalSummary.Type;

export const NablaEvalsSearchRequest = Schema.Struct({
  query: Schema.String,
  limit: Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: NABLA_EVAL_SEARCH_MAX_LIMIT })),
});
export type NablaEvalsSearchRequest = typeof NablaEvalsSearchRequest.Type;

export const NablaEvalsSearchResponse = Schema.Struct({
  evals: Schema.Array(NablaEvalSummary),
});
export type NablaEvalsSearchResponse = typeof NablaEvalsSearchResponse.Type;

/** Names one finished eval for `GET /evals/{evalId}`. */
export const NablaEvalRef = Schema.Struct({ evalId: NablaPathSegment });
export type NablaEvalRef = typeof NablaEvalRef.Type;

export const NablaEvalCriterion = Schema.Struct({
  id: Schema.String,
  description: Schema.String,
  scale: Schema.NullOr(Schema.Record(Schema.String, Schema.Unknown)),
});
export type NablaEvalCriterion = typeof NablaEvalCriterion.Type;

export const NablaEvalCheck = Schema.Struct({
  op: Schema.String,
  target: Schema.String,
  expected: Schema.Unknown,
});
export type NablaEvalCheck = typeof NablaEvalCheck.Type;

export const NablaEvalReference = Schema.Struct({
  text: Schema.String,
  method: Schema.String,
});
export type NablaEvalReference = typeof NablaEvalReference.Type;

/** A task as `nabla_build_test` takes it, so an agent can correct what it read and send it back. */
export const NablaEvalTask = Schema.Struct({
  id: Schema.String,
  task: Schema.String,
  answer: Schema.optionalKey(Schema.Array(Schema.String)),
  number: Schema.optionalKey(Schema.Record(Schema.String, Schema.Unknown)),
  tool: Schema.optionalKey(Schema.Record(Schema.String, Schema.Unknown)),
  points: Schema.optionalKey(Schema.Array(Schema.String)),
  source: Schema.optionalKey(Schema.String),
});
export type NablaEvalTask = typeof NablaEvalTask.Type;

/** What came of an eval's tasks once: how many answers of each setup were right. */
export const NablaEvalTest = Schema.Struct({
  id: Schema.String,
  finishedAt: Schema.NullOr(Schema.String),
  agent: Schema.String,
  evalVersion: Schema.Int,
  /** The setup Nabla would use; null when the test does not say. */
  best: Schema.NullOr(Schema.String),
  setups: Schema.Array(
    Schema.Struct({
      title: Schema.String,
      runsOn: Schema.String,
      right: Schema.Int,
      graded: Schema.Int,
    }),
  ),
});
export type NablaEvalTest = typeof NablaEvalTest.Type;

export const NablaEvalDetail = Schema.Struct({
  id: TrimmedNonEmptyString,
  name: Schema.String,
  kind: TrimmedNonEmptyString,
  description: Schema.String,
  tags: Schema.Array(Schema.String),
  criteria: Schema.Array(NablaEvalCriterion),
  checks: Schema.Array(NablaEvalCheck),
  reference: Schema.NullOr(NablaEvalReference),
  /** These three are absent from an older Nabla. */
  version: Schema.optionalKey(Schema.Int),
  tasks: Schema.optionalKey(Schema.Array(NablaEvalTask)),
  tests: Schema.optionalKey(Schema.Array(NablaEvalTest)),
});
export type NablaEvalDetail = typeof NablaEvalDetail.Type;

export const NablaRoutineMode = Schema.Literals(["research", "maintain", "build"]);
export type NablaRoutineMode = typeof NablaRoutineMode.Type;

/** Where a routine works: a report that changes nothing, or a thread (Nabla D823). */
export const NablaRoutineRunsIn = Schema.Literals(["report", "chat"]);
export type NablaRoutineRunsIn = typeof NablaRoutineRunsIn.Type;

/** A new Auto grant requires the person's approval (Nabla D894). */
export const NablaRoutinePermission = Schema.Literals(["plan", "ask", "edits", "auto"]);
export type NablaRoutinePermission = typeof NablaRoutinePermission.Type;

/** The thread of each run: a new one, one that goes on, or one with a fresh session each time. */
export const NablaRoutineConversation = Schema.Literals(["new", "same", "fresh"]);
export type NablaRoutineConversation = typeof NablaRoutineConversation.Type;

/** Minutes between runs, up to 31 days. */
export const NablaRoutineEveryMinutes = Schema.Int.check(
  Schema.isBetween({ minimum: 1, maximum: 44_640 }),
);

export const NablaRoutineSummary = teamRow(
  Schema.Struct({
    id: TrimmedNonEmptyString,
    name: Schema.String,
    description: Schema.String,
    runner: TrimmedNonEmptyString,
    mode: Schema.NullOr(Schema.String),
    enabled: Schema.Boolean,
    schedule: Schema.String,
    owner: Schema.NullOr(Schema.String),
    teamId: Schema.NullOr(Schema.String),
    projectId: Schema.NullOr(Schema.String),
    /** Absent from an older Nabla. */
    runsIn: Schema.optionalKey(Schema.String),
    lastStatus: Schema.NullOr(Schema.String),
    lastRunAt: Schema.NullOr(Schema.String),
    nextRunAt: Schema.NullOr(Schema.String),
    pendingProposals: NonNegativeInt,
  }),
);
export type NablaRoutineSummary = typeof NablaRoutineSummary.Type;

export const NablaRoutinesListRequest = Schema.Struct({
  mode: Schema.optionalKey(NablaRoutineMode),
  enabled: Schema.optionalKey(Schema.Boolean),
});
export type NablaRoutinesListRequest = typeof NablaRoutinesListRequest.Type;

export const NablaRoutinesResponse = Schema.Struct({
  routines: Schema.Array(NablaRoutineSummary),
});
export type NablaRoutinesResponse = typeof NablaRoutinesResponse.Type;

export const NablaRoutineNotifyWhen = Schema.Literals(["changed", "every_run", "never"]);
export type NablaRoutineNotifyWhen = typeof NablaRoutineNotifyWhen.Type;

export const NablaRoutineMissedPolicy = Schema.Literals(["latest", "skip"]);
export type NablaRoutineMissedPolicy = typeof NablaRoutineMissedPolicy.Type;

export const NablaRoutineTriggerKind = Schema.Literals(["schedule", "webhook", "on_event"]);
export type NablaRoutineTriggerKind = typeof NablaRoutineTriggerKind.Type;

export const NablaRoutineCondition = Schema.Struct({
  tool: TrimmedNonEmptyString,
  version: Schema.String.check(Schema.isPattern(/^[0-9a-f]{64}$/u)),
  path: Schema.optionalKey(TrimmedNonEmptyString),
  text: Schema.optionalKey(Schema.String),
  equals: Schema.optionalKey(TrimmedNonEmptyString),
});

/** `in` compares with `values`, `exists` with nothing, the others with `value`. */
export const NablaRoutineWebhookFilter = Schema.Struct({
  path: TrimmedNonEmptyString,
  op: Schema.Literals(["equals", "not_equals", "in", "starts_with", "exists"]),
  value: Schema.optionalKey(Schema.String),
  values: Schema.optionalKey(Schema.Array(Schema.String)),
});
export type NablaRoutineWebhookFilter = typeof NablaRoutineWebhookFilter.Type;

/** Which requests run a webhook Routine. Its address and signature are the user's, in Nabla. */
export const NablaRoutineWebhook = Schema.Struct({
  filters: Schema.optionalKey(Schema.Array(NablaRoutineWebhookFilter)),
  dedupeKey: Schema.optionalKey(Schema.String),
  combine: Schema.optionalKey(
    Schema.Struct({
      key: TrimmedNonEmptyString,
      seconds: Schema.optionalKey(
        Schema.Int.check(Schema.isBetween({ minimum: 10, maximum: 3600 })),
      ),
    }),
  ),
});
export type NablaRoutineWebhook = typeof NablaRoutineWebhook.Type;

export const NablaRoutineTrigger = Schema.Struct({
  kind: Schema.String,
  cron: Schema.NullOr(Schema.String),
  /** Absent from an older Nabla. */
  everyMinutes: Schema.optionalKey(Schema.NullOr(Schema.Int)),
  onceAt: Schema.NullOr(Schema.String),
  timezone: Schema.String,
  missed: Schema.String,
  /** Null unless `kind` is `webhook`, absent from an older Nabla. */
  webhook: Schema.optionalKey(
    Schema.NullOr(
      Schema.Struct({
        filters: Schema.Array(NablaRoutineWebhookFilter),
        dedupeKey: Schema.NullOr(Schema.String),
        combine: Schema.NullOr(Schema.Struct({ key: Schema.String, seconds: Schema.Int })),
        signed: Schema.Boolean,
      }),
    ),
  ),
});
export type NablaRoutineTrigger = typeof NablaRoutineTrigger.Type;

export const NablaRoutineLimits = Schema.Struct({
  dailyRuns: Schema.NullOr(Schema.Int),
  runtimeSeconds: Schema.NullOr(Schema.Int),
  maxCalls: Schema.NullOr(Schema.Int),
});
export type NablaRoutineLimits = typeof NablaRoutineLimits.Type;

export const NablaRoutineLimitsInput = Schema.Struct({
  dailyRuns: Schema.optionalKey(Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: 1440 }))),
  runtimeSeconds: Schema.optionalKey(
    Schema.Int.check(Schema.isBetween({ minimum: 10, maximum: 86_400 })),
  ),
  maxCalls: Schema.optionalKey(Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: 100 }))),
});
export type NablaRoutineLimitsInput = typeof NablaRoutineLimitsInput.Type;

/** When a recurring Chat routine skips its rounds until a set time (Nabla D907). */
export const NablaRoutineRest = Schema.Struct({
  until: Schema.String,
  reason: Schema.String,
});
export type NablaRoutineRest = typeof NablaRoutineRest.Type;

export const NablaRoutineDetail = teamRow(
  Schema.Struct({
    id: TrimmedNonEmptyString,
    name: Schema.String,
    description: Schema.String,
    runner: TrimmedNonEmptyString,
    mode: Schema.NullOr(Schema.String),
    enabled: Schema.Boolean,
    schedule: Schema.String,
    trigger: NablaRoutineTrigger,
    owner: Schema.NullOr(Schema.String),
    agentId: Schema.NullOr(Schema.String),
    teamId: Schema.NullOr(Schema.String),
    projectId: Schema.NullOr(Schema.String),
    /** These seven are absent from an older Nabla. A report has no Chat settings (null). */
    runsIn: Schema.optionalKey(Schema.String),
    permission: Schema.optionalKey(Schema.NullOr(Schema.String)),
    conversation: Schema.optionalKey(Schema.NullOr(Schema.String)),
    worktree: Schema.optionalKey(Schema.NullOr(Schema.Boolean)),
    model: Schema.optionalKey(Schema.NullOr(Schema.String)),
    effort: Schema.optionalKey(Schema.NullOr(Schema.String)),
    lastThreadId: Schema.optionalKey(Schema.NullOr(Schema.String)),
    task: Schema.String,
    notify: Schema.String,
    network: Schema.Boolean,
    condition: Schema.optionalKey(NablaRoutineCondition),
    limits: NablaRoutineLimits,
    lastStatus: Schema.NullOr(Schema.String),
    lastRunAt: Schema.NullOr(Schema.String),
    nextRunAt: Schema.NullOr(Schema.String),
    rest: Schema.optionalKey(Schema.NullOr(NablaRoutineRest)),
    pendingProposals: NonNegativeInt,
  }),
);
export type NablaRoutineDetail = typeof NablaRoutineDetail.Type;

/** Names one routine for `GET /routines/{routineId}`. */
export const NablaRoutineRef = Schema.Struct({ routineId: NablaPathSegment });
export type NablaRoutineRef = typeof NablaRoutineRef.Type;

export const NablaRoutineReadResponse = Schema.Struct({ routine: NablaRoutineDetail });
export type NablaRoutineReadResponse = typeof NablaRoutineReadResponse.Type;

export const NablaRoutineCreateRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  id: Schema.optionalKey(TrimmedNonEmptyString),
  name: TrimmedNonEmptyString,
  description: Schema.optionalKey(Schema.String),
  task: TrimmedNonEmptyString,
  cron: Schema.optionalKey(TrimmedNonEmptyString),
  everyMinutes: Schema.optionalKey(NablaRoutineEveryMinutes),
  onceAt: Schema.optionalKey(TrimmedNonEmptyString),
  triggerKind: Schema.optionalKey(NablaRoutineTriggerKind),
  condition: Schema.optionalKey(NablaRoutineCondition),
  webhook: Schema.optionalKey(NablaRoutineWebhook),
  timezone: Schema.optionalKey(TrimmedNonEmptyString),
  missed: Schema.optionalKey(NablaRoutineMissedPolicy),
  ownerAgentId: Schema.optionalKey(TrimmedNonEmptyString),
  ownerTeamId: Schema.optionalKey(TrimmedNonEmptyString),
  mode: Schema.optionalKey(NablaRoutineMode),
  projectId: Schema.optionalKey(TrimmedNonEmptyString),
  runsIn: Schema.optionalKey(NablaRoutineRunsIn),
  turnOn: Schema.optionalKey(Schema.Boolean),
  permission: Schema.optionalKey(NablaRoutinePermission),
  conversation: Schema.optionalKey(NablaRoutineConversation),
  worktree: Schema.optionalKey(Schema.Boolean),
  model: Schema.optionalKey(TrimmedNonEmptyString),
  effort: Schema.optionalKey(TrimmedNonEmptyString),
  notify: Schema.optionalKey(NablaRoutineNotifyWhen),
  network: Schema.optionalKey(Schema.Boolean),
  limits: Schema.optionalKey(NablaRoutineLimitsInput),
});
export type NablaRoutineCreateRequest = typeof NablaRoutineCreateRequest.Type;

export const NablaRoutineUpdateRequest = Schema.Struct({
  routineId: NablaPathSegment,
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  name: Schema.optionalKey(TrimmedNonEmptyString),
  description: Schema.optionalKey(Schema.String),
  task: Schema.optionalKey(TrimmedNonEmptyString),
  cron: Schema.optionalKey(TrimmedNonEmptyString),
  everyMinutes: Schema.optionalKey(NablaRoutineEveryMinutes),
  onceAt: Schema.optionalKey(TrimmedNonEmptyString),
  triggerKind: Schema.optionalKey(NablaRoutineTriggerKind),
  condition: Schema.optionalKey(Schema.NullOr(NablaRoutineCondition)),
  webhook: Schema.optionalKey(NablaRoutineWebhook),
  timezone: Schema.optionalKey(TrimmedNonEmptyString),
  missed: Schema.optionalKey(NablaRoutineMissedPolicy),
  ownerAgentId: Schema.optionalKey(TrimmedNonEmptyString),
  ownerTeamId: Schema.optionalKey(TrimmedNonEmptyString),
  mode: Schema.optionalKey(NablaRoutineMode),
  projectId: Schema.optionalKey(Schema.String),
  runsIn: Schema.optionalKey(NablaRoutineRunsIn),
  turnOn: Schema.optionalKey(Schema.Boolean),
  turnOff: Schema.optionalKey(Schema.String),
  rest: Schema.optionalKey(NablaRoutineRest),
  permission: Schema.optionalKey(NablaRoutinePermission),
  conversation: Schema.optionalKey(NablaRoutineConversation),
  worktree: Schema.optionalKey(Schema.Boolean),
  /** An empty model or effort goes back to the agent's own. */
  model: Schema.optionalKey(Schema.String),
  effort: Schema.optionalKey(Schema.String),
  notify: Schema.optionalKey(NablaRoutineNotifyWhen),
  network: Schema.optionalKey(Schema.Boolean),
  limits: Schema.optionalKey(NablaRoutineLimitsInput),
});
export type NablaRoutineUpdateRequest = typeof NablaRoutineUpdateRequest.Type;

export const NablaRoutineSaved = Schema.Struct({
  routine: NablaRoutineDetail,
  warnings: Schema.Array(Schema.String),
});

export const NablaRoutineRequested = Schema.Struct({
  request: Schema.Struct({
    id: TrimmedNonEmptyString,
    kind: Schema.Literal("routine"),
    routineId: NablaPathSegment,
    change: Schema.Literals(["create", "update"]),
    state: Schema.Literals(["pending", "applied", "declined", "replaced", "expired"]),
    turnsOn: Schema.Boolean,
    expiresAt: TrimmedNonEmptyString,
  }),
  warnings: Schema.Array(Schema.String),
});

export const NablaRoutineMutationResponse = Schema.Union([
  NablaRoutineSaved,
  NablaRoutineRequested,
]);
export type NablaRoutineMutationResponse = typeof NablaRoutineMutationResponse.Type;

export const NablaRoutineProposalStatus = Schema.Literals([
  "pending",
  "forwarding",
  "approved",
  "forwarded",
  "rejected",
  "running",
  "completed",
  "failed",
]);
export type NablaRoutineProposalStatus = typeof NablaRoutineProposalStatus.Type;

export const NablaRoutineProposal = Schema.Struct({
  id: TrimmedNonEmptyString,
  routineId: Schema.String,
  kind: Schema.String,
  title: Schema.String,
  summary: Schema.String,
  scope: Schema.String,
  status: Schema.String,
  targetRoutineId: Schema.NullOr(Schema.String),
  createdAt: Schema.NullOr(Schema.String),
  updatedAt: Schema.NullOr(Schema.String),
});
export type NablaRoutineProposal = typeof NablaRoutineProposal.Type;

export const NablaRoutineProposalsRequest = Schema.Struct({
  routineId: Schema.optionalKey(NablaPathSegment),
  status: Schema.optionalKey(NablaRoutineProposalStatus),
  limit: Schema.optionalKey(
    Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: NABLA_PROPOSALS_MAX_LIMIT })),
  ),
});
export type NablaRoutineProposalsRequest = typeof NablaRoutineProposalsRequest.Type;

export const NablaRoutineProposalsResponse = Schema.Struct({
  proposals: Schema.Array(NablaRoutineProposal),
});
export type NablaRoutineProposalsResponse = typeof NablaRoutineProposalsResponse.Type;

export const NablaTaskPhase = Schema.Literals(["in_progress", "done"]);
export type NablaTaskPhase = typeof NablaTaskPhase.Type;

export const NablaTaskKind = Schema.Literals(["all", "personal", "team"]);
export type NablaTaskKind = typeof NablaTaskKind.Type;

export const NablaTaskStatus = Schema.Literals([
  "waiting",
  "failed",
  "running",
  "not_started",
  "done",
  "stopped",
  "declined",
  "withdrawn",
]);
export type NablaTaskStatus = typeof NablaTaskStatus.Type;

const NablaTaskNamedRef = Schema.Struct({
  id: TrimmedNonEmptyString,
  name: TrimmedNonEmptyString,
});

const NablaTaskAssignmentRef = teamRow(
  NablaTaskNamedRef.mapFields((fields) => ({
    ...fields,
    kind: Schema.Literals(["personal_agent", "agent", "team", "model"]),
    model: Schema.optionalKey(TrimmedNonEmptyString),
    agents: Schema.optionalKey(Schema.Array(NablaTaskNamedRef)),
    models: Schema.optionalKey(Schema.Array(TrimmedNonEmptyString)),
  })),
);

const NablaTaskAssignmentEntry = Schema.Struct({
  seq: Schema.Int,
  role: Schema.Literals(["manager", "assignee"]),
  action: Schema.Literals(["assigned", "reassigned", "unassigned"]),
  from: Schema.NullOr(NablaTaskAssignmentRef),
  to: Schema.NullOr(NablaTaskAssignmentRef),
  at: Schema.NullOr(Schema.String),
  by: Schema.NullOr(Schema.Struct({ kind: TrimmedNonEmptyString, id: TrimmedNonEmptyString })),
  reason: Schema.optionalKey(Schema.String),
});

export const NablaTaskBoardItem = teamRow(
  Schema.Struct({
    ref: TrimmedNonEmptyString,
    kind: Schema.String,
    source: Schema.String,
    title: Schema.String,
    status: Schema.String,
    phase: Schema.String,
    outcome: Schema.NullOr(Schema.String),
    assignee: Schema.NullOr(Schema.String),
    manager: Schema.NullOr(NablaTaskAssignmentRef).pipe(
      Schema.withDecodingDefaultKey(Effect.succeed(null)),
    ),
    executor: Schema.NullOr(NablaTaskAssignmentRef).pipe(
      Schema.withDecodingDefaultKey(Effect.succeed(null)),
    ),
    assignmentHistory: Schema.Array(NablaTaskAssignmentEntry).pipe(
      Schema.withDecodingDefaultKey(Effect.succeed([])),
    ),
    waitingOn: Schema.NullOr(Schema.String),
    blockedReason: Schema.NullOr(Schema.String),
    projectName: Schema.NullOr(Schema.String),
    updatedAt: Schema.NullOr(Schema.String),
  }),
);
export type NablaTaskBoardItem = typeof NablaTaskBoardItem.Type;

export const NablaTasksCounts = Schema.Struct({
  inProgress: NonNegativeInt,
  done: NonNegativeInt,
  total: NonNegativeInt,
});
export type NablaTasksCounts = typeof NablaTasksCounts.Type;

export const NablaTasksListRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  phase: Schema.optionalKey(NablaTaskPhase),
  status: Schema.optionalKey(NablaTaskStatus),
  kind: Schema.optionalKey(NablaTaskKind),
  manager: Schema.optionalKey(TrimmedNonEmptyString),
  executor: Schema.optionalKey(TrimmedNonEmptyString),
  limit: Schema.optionalKey(
    Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: NABLA_TASKS_MAX_LIMIT })),
  ),
});
export type NablaTasksListRequest = typeof NablaTasksListRequest.Type;

export const NablaTasksResponse = Schema.Struct({
  items: Schema.Array(NablaTaskBoardItem),
  counts: NablaTasksCounts,
});
export type NablaTasksResponse = typeof NablaTasksResponse.Type;

export const NablaSpendStatusResponse = Schema.Struct({
  day: TrimmedNonEmptyString,
  dayBoundary: TrimmedNonEmptyString,
  dailyCapUsd: Schema.Number,
  spentUsd: Schema.Number,
  reservedUsd: Schema.Number,
  remainingUsd: Schema.Number,
  pendingApprovalsCount: NonNegativeInt,
  approvedOpenCount: NonNegativeInt,
  active: Schema.Boolean,
});
export type NablaSpendStatusResponse = typeof NablaSpendStatusResponse.Type;

export const NablaRunHistoryItem = teamRow(
  Schema.Struct({
    requestId: TrimmedNonEmptyString,
    teamId: TrimmedNonEmptyString,
    status: NablaRunRequestStatus,
    runId: Schema.NullOr(TrimmedNonEmptyString),
    reason: Schema.NullOr(Schema.String),
    createdAt: Schema.NullOr(Schema.String),
    queryPreview: Schema.String,
  }),
);
export type NablaRunHistoryItem = typeof NablaRunHistoryItem.Type;

export const NablaRunsListRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  limit: Schema.optionalKey(
    Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: NABLA_RUNS_MAX_LIMIT })),
  ),
});
export type NablaRunsListRequest = typeof NablaRunsListRequest.Type;

export const NablaRunsListResponse = Schema.Struct({
  requests: Schema.Array(NablaRunHistoryItem),
});
export type NablaRunsListResponse = typeof NablaRunsListResponse.Type;

export const NablaAppSummary = Schema.Struct({
  id: TrimmedNonEmptyString,
  name: Schema.String,
  category: Schema.String,
  description: Schema.String,
  /** `custom` is a Custom MCP app the agent added; its server definition never leaves Nabla. */
  source: Schema.optionalKey(Schema.Literals(["catalog", "custom"])),
  available: Schema.Boolean,
  /** What to say before it is added: that each use costs credits, or who can use it and where the person adds it. */
  note: Schema.optionalKey(Schema.String),
  readOnlySupported: Schema.Boolean,
  connected: Schema.Boolean,
  enabled: Schema.Boolean,
  state: Schema.NullOr(Schema.String),
});
export type NablaAppSummary = typeof NablaAppSummary.Type;

export const NablaAppsListRequest = Schema.Struct({
  agentId: Schema.optionalKey(TrimmedNonEmptyString),
  query: Schema.optionalKey(Schema.String),
  category: Schema.optionalKey(Schema.String),
  limit: Schema.optionalKey(
    Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: NABLA_APPS_MAX_LIMIT })),
  ),
});
export type NablaAppsListRequest = typeof NablaAppsListRequest.Type;

export const NablaAppsResponse = Schema.Struct({
  apps: Schema.Array(NablaAppSummary),
});
export type NablaAppsResponse = typeof NablaAppsResponse.Type;

// 4.12 What fits an agent's job (`/agents/kit`). Its statuses, kinds and modes are open strings,
// so a newer Nabla never breaks an older engine.

export const NABLA_KIT_MAX_STEPS = 8;
export const NABLA_KIT_STEP_MAX_LENGTH = 300;
export const NABLA_KIT_MAX_FIELDS = 3;

/** The place the agent takes, and how much a mistake costs: both decide its model and effort. */
export const NablaKitRole = Schema.Literals(["agent", "lead", "member", "reviewer", "worker"]);
export const NablaKitStakes = Schema.Literals(["critical", "balanced", "economy"]);

export const NablaAgentKitRequest = Schema.Struct({
  work: Schema.Array(Schema.String),
  access: Schema.optionalKey(Schema.Literals(["read", "edits"])),
  agentId: Schema.optionalKey(TrimmedNonEmptyString),
  role: Schema.optionalKey(NablaKitRole),
  stakes: Schema.optionalKey(NablaKitStakes),
  fields: Schema.optionalKey(Schema.Array(Schema.String)),
  apartFrom: Schema.optionalKey(TrimmedNonEmptyString),
  swarm: Schema.optionalKey(Schema.Boolean),
});
export type NablaAgentKitRequest = typeof NablaAgentKitRequest.Type;

const KitSteps = Schema.Array(Schema.Int);
const KitNames = Schema.Array(Schema.String);

/** `run` or `add`, `use` and `check` on what can be called now; `get` on what the person has to get first. */
const KitProgram = Schema.Struct({
  id: Schema.String,
  name: Schema.String,
  does: Schema.String,
  cost: Schema.String,
  link: Schema.String,
  sign_in: Schema.optionalKey(Schema.String),
  note: Schema.optionalKey(Schema.String),
  /** The app in Connect Apps that reaches the same service. A specialized agent takes it as an item. */
  attach_app: Schema.optionalKey(Schema.String),
  /** The same, for an app that only installed agents can use. */
  connect_app: Schema.optionalKey(Schema.String),
  run: Schema.optionalKey(Schema.String),
  add: Schema.optionalKey(Schema.String),
  use: Schema.optionalKey(Schema.String),
  check: Schema.optionalKey(Schema.String),
  get: Schema.optionalKey(Schema.String),
});

/** One way of going on: how to start it here, what it costs and what ends it. */
const KitWay = Schema.Struct({
  way: Schema.String,
  name: Schema.String,
  /** The harness that has it, or Nabla itself. */
  on: Schema.String,
  does: Schema.String,
  how: Schema.String,
  avoid: Schema.String,
  cost: Schema.String,
  stop: Schema.optionalKey(Schema.String),
  needs: Schema.optionalKey(Schema.String),
  note: Schema.optionalKey(Schema.String),
  /** It costs clearly more, so the person says yes first. */
  ask_first: Schema.optionalKey(Schema.Boolean),
  /** The fields of an agent's card that keep it on. Absent for a way that each task starts. */
  card: Schema.optionalKey(
    Schema.Struct({
      provider: Schema.String,
      model: Schema.String,
      effort: Schema.optionalKey(Schema.String),
    }),
  ),
  seen: Schema.optionalKey(Schema.String),
  link: Schema.optionalKey(Schema.String),
});

export const NablaAgentKitResponse = Schema.Struct({
  steps: Schema.Array(
    Schema.Struct({
      n: Schema.Int,
      step: Schema.String,
      status: Schema.String,
      by: KitNames,
    }),
  ),
  items: Schema.Array(
    Schema.Struct({
      id: Schema.String,
      kind: Schema.String,
      mode: Schema.String,
      title: Schema.String,
      description: Schema.String,
      icon: Schema.String,
      selected: Schema.Boolean,
      requires: KitNames,
      steps: KitSteps,
      why: Schema.String,
      /** `why` in a few words, for the person's card. */
      reason: Schema.optionalKey(Schema.String),
      how: Schema.optionalKey(Schema.String),
      checks: Schema.optionalKey(Schema.String),
    }),
  ),
  ask: Schema.optionalKey(
    Schema.Array(Schema.Struct({ about: Schema.String, steps: KitSteps, apps: KitNames })),
  ),
  gaps: Schema.optionalKey(
    Schema.Array(
      Schema.Struct({
        about: Schema.String,
        steps: KitSteps,
        note: Schema.String,
        installed_agents_only: KitNames,
      }),
    ),
  ),
  unavailable: Schema.optionalKey(
    Schema.Array(
      Schema.Struct({
        id: Schema.String,
        name: Schema.String,
        steps: KitSteps,
        reason: Schema.String,
        similar: KitNames,
      }),
    ),
  ),
  access: Schema.optionalKey(Schema.Struct({ needs: Schema.String, steps: KitSteps })),
  template_tool: Schema.optionalKey(Schema.Struct({ steps: KitSteps, note: Schema.String })),
  base: Schema.optionalKey(Schema.String),
  agents: Schema.optionalKey(
    Schema.Array(
      Schema.Struct({
        id: Schema.String,
        name: Schema.String,
        steps: KitSteps,
        takes_work: Schema.Boolean,
        reason: Schema.optionalKey(Schema.String),
      }),
    ),
  ),
  /** The programs people in that trade use, for each need the job names. */
  programs: Schema.optionalKey(
    Schema.Array(
      Schema.Struct({
        about: Schema.String,
        steps: KitSteps,
        asked: Schema.Boolean,
        now: Schema.Array(KitProgram),
        more: Schema.Array(KitProgram),
        helps: Schema.optionalKey(KitNames),
        by_hand: Schema.optionalKey(KitNames),
        strongest_models: Schema.optionalKey(KitNames),
      }),
    ),
  ),
  /** Ways of going on for the shape of each step: `/goal`, Persistent, a swarm, a routine, a review command. */
  ways: Schema.optionalKey(
    Schema.Array(
      Schema.Struct({
        shape: Schema.String,
        about: Schema.String,
        steps: KitSteps,
        tip: Schema.String,
        use: Schema.Array(KitWay),
      }),
    ),
  ),
  /** How the agent checks its result before handing it over (Nabla D913). Absent in editions without it. */
  check: Schema.optionalKey(
    Schema.Struct({
      by: Schema.String,
      title: Schema.String,
      how: Schema.String,
      steps: KitSteps,
      id: Schema.optionalKey(Schema.String),
      why: Schema.optionalKey(Schema.String),
    }),
  ),
  /** What a specialized agent starts without, and up to five installed skills of the person's that fit. */
  left_out: Schema.optionalKey(
    Schema.Struct({
      note: Schema.String,
      skills: Schema.optionalKey(
        Schema.Array(
          Schema.Struct({
            name: Schema.String,
            on: Schema.String,
            steps: KitSteps,
          }),
        ),
      ),
    }),
  ),
  /** The model and effort to run it on, best first, and why. Absent until Nabla has rankings. */
  setup: Schema.optionalKey(
    Schema.Struct({
      role: Schema.String,
      stakes: Schema.String,
      fields: KitNames,
      fields_from: Schema.String,
      trust: Schema.String,
      as_of: Schema.String,
      picks: Schema.Array(
        Schema.Struct({
          provider: Schema.String,
          model: Schema.String,
          effort: Schema.optionalKey(Schema.String),
          good_enough: Schema.Boolean,
          why: KitNames,
        }),
      ),
      stronger_if_connected: Schema.optionalKey(
        Schema.Struct({ model: Schema.String, points: Schema.Number }),
      ),
    }),
  ),
  /** Asked with `swarm`: who could work in one here now, on what, what is left, and its limits. */
  swarm: Schema.optionalKey(
    Schema.Struct({
      agents: Schema.Array(
        Schema.Struct({
          id: Schema.String,
          name: Schema.String,
          does: Schema.String,
          /** Works without being named. */
          joins: Schema.Boolean,
          usage: Schema.String,
          model: Schema.optionalKey(Schema.String),
          effort: Schema.optionalKey(Schema.String),
          specialist: Schema.optionalKey(Schema.Boolean),
          easier_pieces_only: Schema.optionalKey(Schema.Boolean),
          skills: Schema.optionalKey(KitNames),
          tools: Schema.optionalKey(KitNames),
          note: Schema.optionalKey(Schema.String),
        }),
      ),
      not_now: Schema.Array(
        Schema.Struct({ id: Schema.String, why: Schema.NullOr(Schema.String) }),
      ),
      leads: Schema.optionalKey(Schema.String),
      why: Schema.optionalKey(Schema.String),
      /** About how many agents would work at once if a swarm started now. */
      can_start: Schema.optionalKey(Schema.Number),
      most: Schema.Record(Schema.String, Schema.Number),
      programs: Schema.optionalKey(KitNames),
      missing: Schema.optionalKey(Schema.Array(Schema.Record(Schema.String, Schema.String))),
    }),
  ),
  /** Every id a new specialized agent can hold, for the engine's own checks. Never for the model. */
  attachable: Schema.optionalKey(Schema.Struct({ apps: KitNames, servers: KitNames })),
});
export type NablaAgentKitResponse = typeof NablaAgentKitResponse.Type;

// 4.11 Internal coding thread Nabla Network messaging (`/network/*`).

export const NablaNetworkMember = Schema.Struct({
  address: TrimmedNonEmptyString,
  kind: TrimmedNonEmptyString,
  name: Schema.String,
  tier: TrimmedNonEmptyString,
  you: Schema.optionalKey(Schema.Boolean),
  agent: Schema.optionalKey(Schema.String),
  run_by: Schema.optionalKey(Schema.String),
  status: Schema.optionalKey(Schema.String),
  workspace: Schema.optionalKey(Schema.String),
  since: Schema.optionalKey(Schema.NullOr(Schema.String)),
  unread: Schema.optionalKey(NonNegativeInt),
  service: Schema.optionalKey(Schema.String),
  picture: Schema.optionalKey(Schema.NullOr(Schema.String)),
  last_contact_at: Schema.optionalKey(Schema.String),
  checks_every_seconds: Schema.optionalKey(Schema.NullOr(NonNegativeInt)),
  next_check_at: Schema.optionalKey(Schema.NullOr(Schema.String)),
  waiting: Schema.optionalKey(NonNegativeInt),
  strengths: Schema.optionalKey(Schema.String),
});
export type NablaNetworkMember = typeof NablaNetworkMember.Type;

export const NablaNetworkTeamRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  threadTitle: Schema.optionalKey(Schema.NullOr(Schema.String)),
  filter: Schema.optionalKey(Schema.String),
});
export type NablaNetworkTeamRequest = typeof NablaNetworkTeamRequest.Type;

export const NablaNetworkTeamResponse = Schema.Struct({
  self_address: TrimmedNonEmptyString,
  members: Schema.Array(NablaNetworkMember),
  total: NonNegativeInt,
  note: Schema.String,
});
export type NablaNetworkTeamResponse = typeof NablaNetworkTeamResponse.Type;

export const NablaNetworkSendRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  threadTitle: Schema.optionalKey(Schema.NullOr(Schema.String)),
  to: TrimmedNonEmptyString,
  message: TrimmedNonEmptyString,
  requestId: TrimmedNonEmptyString,
  replyTo: Schema.optionalKey(Schema.NullOr(TrimmedNonEmptyString)),
});
export type NablaNetworkSendRequest = typeof NablaNetworkSendRequest.Type;

export const NablaNetworkSendResponse = Schema.Record(Schema.String, Schema.Unknown);
export type NablaNetworkSendResponse = typeof NablaNetworkSendResponse.Type;

export const NablaNetworkInboxMessage = Schema.Struct({
  id: TrimmedNonEmptyString,
  from: TrimmedNonEmptyString,
  from_name: Schema.optionalKey(Schema.NullOr(Schema.String)),
  thread_id: Schema.optionalKey(Schema.NullOr(Schema.String)),
  reply_to: Schema.optionalKey(Schema.NullOr(Schema.String)),
  sent_at: Schema.optionalKey(Schema.NullOr(Schema.String)),
  text: Schema.String,
  stripped: Schema.optionalKey(NonNegativeInt),
});
export type NablaNetworkInboxMessage = typeof NablaNetworkInboxMessage.Type;

export const NablaNetworkInboxRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  threadTitle: Schema.optionalKey(Schema.NullOr(Schema.String)),
  ack: Schema.optionalKey(Schema.Array(TrimmedNonEmptyString)),
  waitSecs: Schema.optionalKey(Schema.Int.check(Schema.isBetween({ minimum: 0, maximum: 30 }))),
});
export type NablaNetworkInboxRequest = typeof NablaNetworkInboxRequest.Type;

export const NablaNetworkInboxResponse = Schema.Struct({
  self_address: TrimmedNonEmptyString,
  messages: Schema.Array(NablaNetworkInboxMessage),
  unread: NonNegativeInt,
  note: Schema.String,
});
export type NablaNetworkInboxResponse = typeof NablaNetworkInboxResponse.Type;

export const NablaNetworkStatusRequest = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  agentId: TrimmedNonEmptyString,
  ids: Schema.Array(TrimmedNonEmptyString),
});
export type NablaNetworkStatusRequest = typeof NablaNetworkStatusRequest.Type;

export const NablaNetworkStatusResponse = Schema.Struct({
  messages: Schema.Array(Schema.Record(Schema.String, Schema.Unknown)),
  note: Schema.String,
});
export type NablaNetworkStatusResponse = typeof NablaNetworkStatusResponse.Type;

// 6 Embedded session bootstrap and health (engine routes Nabla calls)

/**
 * The engine settings pages Nabla frames inside its own Settings sections (`/nabla/settings/<page>`,
 * interface 6 "Framed settings pages"). A closed list: the ticket and the route take nothing else.
 */
export const NABLA_SETTINGS_PAGES = [
  "notifications",
  "chat",
  "voice",
  "threads",
  "diffs",
  "projects-git",
  "scheduled",
  "keybindings",
  "browser",
  "computer-use",
  "connections",
  "maintenance",
  "diagnostics",
  "licenses",
] as const;
export const NablaSettingsPage = Schema.Literals(NABLA_SETTINGS_PAGES);
export type NablaSettingsPage = typeof NablaSettingsPage.Type;

/**
 * The engine setup page a ticket may open (interface 6c): `add`, or an engine instance that is not
 * one of Nabla's specialized agents.
 */
export const NablaEngineSetupTarget = TrimmedNonEmptyString.check(
  Schema.isMaxLength(64),
  Schema.isPattern(/^[a-zA-Z][a-zA-Z0-9_-]*$/u),
  Schema.makeFilter((value: string) => !value.startsWith("nabla-"), {
    expected: "an engine instance that is not a Nabla agent",
  }),
);
export type NablaEngineSetupTarget = typeof NablaEngineSetupTarget.Type;

/**
 * An empty body signs in on the engine web's start page; a `threadId` opens that thread, a `page`
 * one framed settings page (interface 6 "Framed settings pages") and an `engine` that engine's
 * setup page (interface 6c). One body names at most one of the three.
 */
export const NablaEmbedTicketRequest = Schema.Union([
  Schema.Struct({
    threadId: Schema.optionalKey(TrimmedNonEmptyString.check(Schema.isMaxLength(512))),
  }),
  Schema.Struct({ page: NablaSettingsPage }),
  Schema.Struct({ engine: NablaEngineSetupTarget }),
]);
export type NablaEmbedTicketRequest = typeof NablaEmbedTicketRequest.Type;

export const NablaEmbedTicketResponse = Schema.Struct({
  /** Relative path on the engine web origin that consumes the credential. */
  path: TrimmedNonEmptyString,
  expiresAt: IsoDateTime,
});
export type NablaEmbedTicketResponse = typeof NablaEmbedTicketResponse.Type;

export const NablaHealthResponse = Schema.Struct({
  ok: Schema.Literal(true),
  product: Schema.Literal("Nabla"),
  version: TrimmedNonEmptyString,
  /** `NABLA_ENGINE_INSTANCE` of this start, so a supervisor can tell its engine's answer apart. */
  instance: Schema.NullOr(TrimmedNonEmptyString),
});
export type NablaHealthResponse = typeof NablaHealthResponse.Type;

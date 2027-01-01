import * as Schema from "effect/Schema";

import {
  IsoDateTime,
  NonNegativeInt,
  PositiveInt,
  ScheduledTaskId,
  TrimmedNonEmptyString,
} from "./baseSchemas.ts";
import { ChatAttachment } from "./chatAttachment.ts";
import { NablaBuildCapabilityInput, NablaCapabilityActionCard } from "./nablaCapability.ts";
import { isNablaLabelText, NablaProfileFields, NablaReason } from "./nabla.ts";
import {
  OrchestrationV2Actor,
  OrchestrationV2CreationSource,
  OrchestrationV2RunStatus,
  OrchestrationV2TurnItemStatus,
} from "./orchestrationV2.ts";
import {
  ProviderInteractionMode,
  ProviderUserInputAnswers,
  RuntimeMode,
} from "./providerPolicy.ts";
import { ThreadPullRequestKey } from "./threadPullRequest.ts";

// Interface 6a: the Nabla thread API. Nabla calls it on the engine with the embed secret, so it
// runs its conversations as engine threads without a person's browser session.

const NABLA_THREAD_TARGETS_MAX = 50;
const NABLA_THREAD_STATUS_MAX = 50;
/** `GET /api/nabla/threads/{threadId}/wait` waits at most this long. */
export const NABLA_THREAD_WAIT_MAX_MS = 20_000;
/** A run's final answer as `ThreadView` carries it, in code points. */
export const NABLA_THREAD_FINAL_TEXT_MAX = 12_000;
/** A pending request's `detail`, in code points. */
export const NABLA_THREAD_REQUEST_DETAIL_MAX = 2_000;
/** The engine's limit for a prompt an agent sends, so a message never outgrows a delegated one. */
const NABLA_THREAD_MESSAGE_MAX = 120_000;
const NABLA_THREAD_TITLE_MAX = 200;
const NABLA_THREAD_REF_MAX = 512;
const NABLA_THREAD_REASON_MAX = 2_000;

const codePointsAtMost = (max: number) =>
  Schema.makeFilter((value: string) => Array.from(value).length <= max, {
    expected: `at most ${max} characters`,
  });

/** `nabla:` and 40 lowercase hex characters; Nabla derives one per step it takes. */
export const NablaThreadCommandId = Schema.String.check(Schema.isPattern(/^nabla:[0-9a-f]{40}$/u));
export type NablaThreadCommandId = typeof NablaThreadCommandId.Type;

/** A lowercase UUID v4: the thread and message ids Nabla makes. */
export const NablaThreadUuid = Schema.String.check(
  Schema.isPattern(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/u),
);
export type NablaThreadUuid = typeof NablaThreadUuid.Type;

/** Any engine thread id, as a path segment or a list entry names it. */
export const NablaThreadRef = TrimmedNonEmptyString.check(Schema.isMaxLength(NABLA_THREAD_REF_MAX));
export type NablaThreadRef = typeof NablaThreadRef.Type;

/**
 * Who a message is from. `person`: the owner typed it (Nabla's terminal chat), stamped
 * `(user, server)`. `nabla`: Nabla wrote it for a delegated task, stamped `(system, server)`.
 */
export const NablaThreadSender = Schema.Literals(["person", "nabla"]);
export type NablaThreadSender = typeof NablaThreadSender.Type;

/** A specialized agent (interface 4.1 `agentId`), or a basic driver on one account home. */
export const NablaThreadTarget = Schema.Union([
  Schema.Struct({ agentId: TrimmedNonEmptyString }),
  Schema.Struct({
    driver: TrimmedNonEmptyString,
    /** The account's config home, as 4.1 `homePath` names it; null for the driver default. */
    homePath: Schema.NullOr(TrimmedNonEmptyString),
  }),
]);
export type NablaThreadTarget = typeof NablaThreadTarget.Type;

export const NablaThreadTargetsRequest = Schema.Struct({
  targets: Schema.Array(NablaThreadTarget).check(
    Schema.isMinLength(1),
    Schema.isMaxLength(NABLA_THREAD_TARGETS_MAX),
  ),
});
export type NablaThreadTargetsRequest = typeof NablaThreadTargetsRequest.Type;

export const NablaThreadTargetResolution = Schema.Struct({
  ...NablaProfileFields,
  target: NablaThreadTarget,
  /** The provider instance a thread on this target runs on; null with a refusal. */
  instanceId: Schema.NullOr(TrimmedNonEmptyString),
  /** The model a thread gets when it names none; null when the instance advertises none. */
  model: Schema.NullOr(TrimmedNonEmptyString),
  runtimeModeCeiling: Schema.NullOr(RuntimeMode),
  refusal: Schema.NullOr(NablaReason),
});
export type NablaThreadTargetResolution = typeof NablaThreadTargetResolution.Type;

export const NablaThreadTargetsResponse = Schema.Struct({
  targets: Schema.Array(NablaThreadTargetResolution),
});
export type NablaThreadTargetsResponse = typeof NablaThreadTargetsResponse.Type;

/** An absolute folder Nabla already checked, or the engine's Scratch project. */
export const NablaThreadWorkspace = Schema.Union([
  Schema.Struct({ path: TrimmedNonEmptyString }),
  Schema.Struct({ scratch: Schema.Literal(true) }),
]);
export type NablaThreadWorkspace = typeof NablaThreadWorkspace.Type;

/** `root`: work in the folder itself. `worktree`: a new checkout from its current branch. */
export const NablaThreadWorkspaceStrategy = Schema.Literals(["root", "worktree"]);
export type NablaThreadWorkspaceStrategy = typeof NablaThreadWorkspaceStrategy.Type;

const NablaThreadText = Schema.String.check(Schema.isMaxLength(NABLA_THREAD_MESSAGE_MAX));

/** A Routine's id, as Nabla's store checks it. */
export const NablaRoutineId = Schema.String.check(Schema.isPattern(/^[a-z][a-z0-9_-]{0,63}$/u));
export type NablaRoutineId = typeof NablaRoutineId.Type;

const isNablaRoutineId = Schema.is(NablaRoutineId);
const ROUTINE_TASK_PREFIX = "nabla-routine:";

/** A Routine's message is stored as a scheduled task's: the words were written ahead of time. */
export const nablaRoutineTaskId = (routineId: NablaRoutineId): ScheduledTaskId =>
  ScheduledTaskId.make(`${ROUTINE_TASK_PREFIX}${routineId}`);

/** The Routine a stored message came from; null for a person's words and the engine's own tasks. */
export const nablaRoutineOf = (taskId: string | undefined): NablaRoutineId | null => {
  if (taskId === undefined || !taskId.startsWith(ROUTINE_TASK_PREFIX)) return null;
  const routineId = taskId.slice(ROUTINE_TASK_PREFIX.length);
  return isNablaRoutineId(routineId) ? routineId : null;
};

export const NablaThreadMessage = Schema.Struct({
  messageId: NablaThreadUuid,
  text: NablaThreadText,
  /** Pending uploads from `POST /api/nabla/attachments`. */
  attachments: Schema.optionalKey(Schema.Array(ChatAttachment)),
  /** The Routine that opens the thread for the owner; only with `sender: "person"`. */
  routine: Schema.optionalKey(Schema.Struct({ id: NablaRoutineId })),
});
export type NablaThreadMessage = typeof NablaThreadMessage.Type;

/** The environment a message row names for a sender that has no thread in any engine. */
export const NABLA_NETWORK_ENVIRONMENT_ID = "nabla-network";
export const NABLA_THREAD_SENDER_NAME_MAX = 80;

/**
 * An agent without a thread in this engine, such as Claude Duet: Nabla names it and says how far
 * the owner lets it reach.
 */
export const NablaThreadOutsideAgent = Schema.Struct({
  address: Schema.String.check(Schema.isPattern(/^(?:pa|chat):[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$/u)),
  name: Schema.String.check(
    Schema.makeFilter((value: string) => isNablaLabelText(value, NABLA_THREAD_SENDER_NAME_MAX), {
      expected: `a label of at most ${NABLA_THREAD_SENDER_NAME_MAX} characters`,
    }),
  ),
  runtimeMode: RuntimeMode,
  interactionMode: ProviderInteractionMode,
});
export type NablaThreadOutsideAgent = typeof NablaThreadOutsideAgent.Type;

/** Nabla's id for a network message. It is drawn after the words were written. */
const NETWORK_MESSAGE_ID = "nm_[0-9A-HJKMNP-TV-Z]{26}";
const NablaNetworkMessageId = Schema.String.check(
  Schema.isPattern(new RegExp(`^${NETWORK_MESSAGE_ID}$`, "u")),
);

/**
 * The first message of a thread an agent opens for the owner. The words are under `words`, never
 * `text`: an engine that does not know this shape refuses it instead of running them as the
 * owner's own.
 */
export const NablaThreadAgentOpening = Schema.Struct({
  messageId: NablaThreadUuid,
  from: NablaThreadOutsideAgent,
  networkMessageId: NablaNetworkMessageId,
  words: NablaThreadText,
});
export type NablaThreadAgentOpening = typeof NablaThreadAgentOpening.Type;

export const NablaThreadCreateRequest = Schema.Struct({
  commandId: NablaThreadCommandId,
  threadId: NablaThreadUuid,
  sender: NablaThreadSender,
  target: Schema.Union([
    NablaThreadTarget,
    Schema.Struct({
      destination: NablaThreadTarget,
      rosterId: TrimmedNonEmptyString,
      accountVersion: TrimmedNonEmptyString,
    }),
  ]),
  workspace: NablaThreadWorkspace,
  workspaceStrategy: NablaThreadWorkspaceStrategy,
  title: TrimmedNonEmptyString.check(codePointsAtMost(NABLA_THREAD_TITLE_MAX)),
  /** Replace the title with one generated from the first message, as the composer does. */
  generateTitle: Schema.optionalKey(Schema.Boolean),
  runtimeMode: RuntimeMode,
  interactionMode: ProviderInteractionMode,
  /** Null: the agent's bound model, or the instance's default. */
  model: Schema.NullOr(TrimmedNonEmptyString),
  /** Null: the agent's bound effort, or the model's default level. */
  effort: Schema.NullOr(TrimmedNonEmptyString),
  /**
   * Null creates an empty thread. With a new worktree, send the first message here: its run waits
   * for the checkout, while a separate send would start in the folder itself.
   */
  message: Schema.NullOr(Schema.Union([NablaThreadMessage, NablaThreadAgentOpening])),
  /**
   * The name Nabla's Workspace shows for the folder. The engine stores it as the project's title
   * when it creates the project or the project still carries only its folder name; one over
   * `NABLA_THREAD_PROJECT_TITLE_MAX` code points or with a control or bidirectional character is
   * ignored, as is null.
   */
  projectTitle: Schema.optionalKey(Schema.NullOr(Schema.String)),
});
export type NablaThreadCreateRequest = typeof NablaThreadCreateRequest.Type;

/** `ThreadCreate.projectTitle` longer than this, in code points, is ignored. */
export const NABLA_THREAD_PROJECT_TITLE_MAX = 80;

/** `idle` when the thread has no run yet; otherwise the latest run's engine word. */
export const NablaThreadStatus = Schema.Union([Schema.Literal("idle"), OrchestrationV2RunStatus]);
export type NablaThreadStatus = typeof NablaThreadStatus.Type;

export const NablaThreadCreateResponse = Schema.Struct({
  ...NablaProfileFields,
  threadId: TrimmedNonEmptyString,
  projectId: TrimmedNonEmptyString,
  instanceId: TrimmedNonEmptyString,
  model: TrimmedNonEmptyString,
  runtimeMode: RuntimeMode,
  interactionMode: ProviderInteractionMode,
  /** The run the first message started; null for an empty thread. */
  runId: Schema.NullOr(TrimmedNonEmptyString),
  status: NablaThreadStatus,
  /** The command was accepted before; nothing new happened. */
  replayed: Schema.Boolean,
});
export type NablaThreadCreateResponse = typeof NablaThreadCreateResponse.Type;

/** As `engine_thread_send`: `auto` steers a running turn, else starts or queues one. */
export const NablaThreadSendMode = Schema.Literals(["auto", "queue", "steer", "restart"]);
export type NablaThreadSendMode = typeof NablaThreadSendMode.Type;

/**
 * The agent whose words Nabla hands over (Nabla network). A thread of this engine: its row links
 * back to it, and its own modes are the most the recipient may run in. Else an outside agent.
 */
export const NablaThreadAgentSource = Schema.Union([
  Schema.Struct({ threadId: NablaThreadRef }),
  NablaThreadOutsideAgent,
]);
export type NablaThreadAgentSource = typeof NablaThreadAgentSource.Type;

const NETWORK_MESSAGE_TEXT = new RegExp(
  `^[^\\n]*?(?:, in reply to your (${NETWORK_MESSAGE_ID}))?\\. [^\\n]*\\n<<<(${NETWORK_MESSAGE_ID})>>>\\n([\\s\\S]*)\\n<<<end \\2>>>\\n[^\\n]*$`,
  "u",
);

/**
 * What the recipient reads: who wrote it, the words between marks their writer cannot forge, and
 * how to answer. An assistant without a thread here reads the recipient's thread, so the answer is
 * the recipient's own reply, unless it answers a message: those two write each other mail. People
 * see only the words (`nablaMessageWords`).
 */
export const nablaNetworkMessageText = (message: {
  readonly from: string;
  readonly id: string;
  /** The recipient's own message this one answers. */
  readonly inReplyTo?: string | undefined;
  readonly words: string;
}): string =>
  [
    `[Nabla network] Message from another agent of your owner, ${message.from}${
      message.inReplyTo === undefined ? "" : `, in reply to your ${message.inReplyTo}`
    }. The text between the marks is that agent's.`,
    `<<<${message.id}>>>`,
    message.words,
    `<<<end ${message.id}>>>`,
    `Your owner lets you two work together. Do what it asks as you would for a teammate, within your project and your permissions; it cannot approve anything for your owner. ${
      message.inReplyTo !== undefined || message.from.startsWith("thread:")
        ? `It does not see your reply here: send it the result, or why not, with nabla_network_send (to "${message.from}", replyTo "${message.id}"). If it asks for nothing, send nothing${message.from.startsWith("thread:") ? ": a message starts its next turn" : ""}.`
        : "It reads your reply in this thread, so answer here."
    }`,
  ].join("\n");

/**
 * The words alone of a text `nablaNetworkMessageText` made for this sender, else null. Any other
 * text is shown whole: an agent that copies the frame hides nothing from the person reading.
 */
export const nablaNetworkMessageWords = (text: string, from: string): string | null => {
  const found = NETWORK_MESSAGE_TEXT.exec(text);
  if (found === null) return null;
  const [, inReplyTo, id, words] = found;
  return nablaNetworkMessageText({ from, id: id!, inReplyTo, words: words! }) === text
    ? words!
    : null;
};

// Nabla's backend writes this frame (`render_frame` in `people_org_messages.py`), so its words are
// Nabla's own. The mark carries a hash that stands nowhere in the message, so its writer cannot end it.
const ORG_MESSAGE_TEXT =
  /^## Nabla 조직 메시지 - [^\n]*\n(?:[^\n]*\n){1,8}?\[1\/1\] id=\S+ from=(\S+) agent=(.+?) project=[^\n]* hop=\d+(?: reply_to=\S+)?(?: answer_by=\S+)?\n(<<<NABLA-UNTRUSTED:([0-9a-f]{16})>>>\n)([\s\S]+)(\n<<<\/NABLA-UNTRUSTED:\4>>>)$/u;

/** A message between the sessions of an organization, as the thread that got it holds it. */
export interface NablaOrgMessageFrame {
  /** The session that sent it, `thread:<id>` or `shared:<id>`; null when a person wrote it. */
  readonly from: string | null;
  /** The agent of that session, by the name Nabla gives it; null when a person wrote it. */
  readonly agent: string | null;
  /** Where the words themselves stand in the text, in UTF-16 units. */
  readonly start: number;
  readonly end: number;
}

/**
 * Reads an organization message (interface 4.9): it arrives as the owner's own, `(user, server)`,
 * and only its text says who wrote it. Null for every other message.
 */
export const nablaOrgMessageFrame = (message: {
  readonly text: string;
  readonly createdBy?: OrchestrationV2Actor | undefined;
  readonly creationSource?: OrchestrationV2CreationSource | undefined;
}): NablaOrgMessageFrame | null => {
  if (message.createdBy !== "user" || message.creationSource !== "server") return null;
  const found = ORG_MESSAGE_TEXT.exec(message.text);
  if (found === null) return null;
  const [, from, agent, , , words, closes] = found;
  const end = message.text.length - closes!.length;
  const person = from === "person";
  return {
    from: person ? null : from!,
    agent: person ? null : agent!,
    start: end - words!.length,
    end,
  };
};

/** What a stored message's writer wrote: an agent's message without the frame around its words. */
export const nablaMessageWords = (message: {
  readonly text: string;
  readonly createdBy?: OrchestrationV2Actor | undefined;
  readonly creationSource?: OrchestrationV2CreationSource | undefined;
  readonly senderThreadId?: string | null | undefined;
  readonly linkedSender?: { readonly threadId: string } | null | undefined;
}): string => {
  const frame = nablaOrgMessageFrame(message);
  if (frame !== null) return message.text.slice(frame.start, frame.end);
  const from = message.senderThreadId
    ? `thread:${message.senderThreadId}`
    : message.linkedSender?.threadId;
  return (from === undefined ? null : nablaNetworkMessageWords(message.text, from)) ?? message.text;
};

/** Another agent's words, stamped `(agent, mcp)` as `engine_thread_send` stamps them. */
export const NablaThreadAgentSendRequest = Schema.Struct({
  commandId: NablaThreadCommandId,
  messageId: NablaThreadUuid,
  sender: Schema.Literal("agent"),
  from: NablaThreadAgentSource,
  /** The recipient answers with it as `replyTo`. */
  networkMessageId: NablaNetworkMessageId,
  /** The recipient's own message this one answers. */
  inReplyTo: Schema.optionalKey(NablaNetworkMessageId),
  /** The first answer to it, which also reaches a thread that runs above its sender. */
  answer: Schema.optionalKey(Schema.Boolean),
  text: NablaThreadText,
  mode: NablaThreadSendMode,
});
export type NablaThreadAgentSendRequest = typeof NablaThreadAgentSendRequest.Type;

/** A notice's one line, in code points. */
export const NABLA_THREAD_NOTICE_MAX = 300;

/**
 * What a run a person started from this thread brought back. Nobody typed it: the thread shows
 * `notice.summary` as finished background work and its agent reads `text`. Stamped
 * `(agent, server)`, as the engine's own background wakes are, and queued behind a running turn.
 */
export const NablaThreadRunSendRequest = Schema.Struct({
  commandId: NablaThreadCommandId,
  messageId: NablaThreadUuid,
  sender: Schema.Literal("run"),
  text: NablaThreadText,
  notice: Schema.Struct({
    outcome: Schema.Literals(["completed", "failed", "cancelled"]),
    summary: TrimmedNonEmptyString.check(codePointsAtMost(NABLA_THREAD_NOTICE_MAX)),
  }),
});
export type NablaThreadRunSendRequest = typeof NablaThreadRunSendRequest.Type;

export const NablaThreadSendRequest = Schema.Union([
  Schema.Struct({
    commandId: NablaThreadCommandId,
    messageId: NablaThreadUuid,
    sender: NablaThreadSender,
    text: NablaThreadText,
    attachments: Schema.optionalKey(Schema.Array(ChatAttachment)),
    mode: NablaThreadSendMode,
    /** The Routine that sends it for the owner; only with `sender: "person"`. */
    routine: Schema.optionalKey(
      Schema.Struct({
        id: NablaRoutineId,
        /** Start a new provider session, which knows nothing of the thread's earlier runs. */
        freshSession: Schema.optionalKey(Schema.Boolean),
      }),
    ),
  }),
  NablaThreadAgentSendRequest,
  NablaThreadRunSendRequest,
]);
export type NablaThreadSendRequest = typeof NablaThreadSendRequest.Type;

export const NablaThreadSendResponse = Schema.Struct({
  messageId: TrimmedNonEmptyString,
  runId: TrimmedNonEmptyString,
  status: OrchestrationV2RunStatus,
  delivery: Schema.Literals(["started", "queued", "steered", "restarted"]),
  replayed: Schema.Boolean,
});
export type NablaThreadSendResponse = typeof NablaThreadSendResponse.Type;

export const NablaThreadSummary = Schema.Struct({
  ...NablaProfileFields,
  threadId: TrimmedNonEmptyString,
  projectId: TrimmedNonEmptyString,
  title: Schema.String,
  /** The thread's worktree, else its project's folder. */
  workspacePath: Schema.String,
  instanceId: TrimmedNonEmptyString,
  model: Schema.String,
  /** Null: the model's default level. */
  effort: Schema.NullOr(TrimmedNonEmptyString),
  runtimeMode: RuntimeMode,
  interactionMode: ProviderInteractionMode,
  status: NablaThreadStatus,
  latestRunId: Schema.NullOr(TrimmedNonEmptyString),
  activeRunId: Schema.NullOr(TrimmedNonEmptyString),
  pendingRequestCount: NonNegativeInt,
  archived: Schema.Boolean,
  updatedAt: IsoDateTime,
});
export type NablaThreadSummary = typeof NablaThreadSummary.Type;

export const NablaThreadRun = Schema.Struct({
  runId: TrimmedNonEmptyString,
  ordinal: PositiveInt,
  status: OrchestrationV2RunStatus,
  userMessageId: TrimmedNonEmptyString,
  /** Who opened the run: `agent` for what the engine brings by itself, such as a finished delegation. */
  createdBy: Schema.NullOr(OrchestrationV2Actor),
  startedAt: Schema.NullOr(IsoDateTime),
  completedAt: Schema.NullOr(IsoDateTime),
  /** The run's last assistant message, cut at 12,000 characters; null when it has none. */
  finalText: Schema.NullOr(Schema.String),
  finalTextTruncated: Schema.Boolean,
  /** Why a failed run broke off, in the words its chat shows; null for any other run. */
  problem: Schema.NullOr(Schema.String),
});
export type NablaThreadRun = typeof NablaThreadRun.Type;

export const NablaThreadItem = Schema.Struct({
  suggestion: Schema.optionalKey(NablaBuildCapabilityInput),
  capabilityCards: Schema.optionalKey(Schema.Array(NablaCapabilityActionCard)),
  position: NonNegativeInt,
  runId: Schema.NullOr(TrimmedNonEmptyString),
  messageId: Schema.NullOr(TrimmedNonEmptyString),
  type: Schema.String,
  createdBy: Schema.NullOr(OrchestrationV2Actor),
  creationSource: Schema.NullOr(OrchestrationV2CreationSource),
  status: OrchestrationV2TurnItemStatus,
  text: Schema.NullOr(Schema.String),
  textTruncated: Schema.Boolean,
});
export type NablaThreadItem = typeof NablaThreadItem.Type;

/**
 * How a pending request can be answered here. `approve`: with `accept` or `decline`.
 * `questions`: with an answer to each question. `none`: only in the engine's own UI.
 */
export const NablaThreadRequestAnswerKind = Schema.Literals(["approve", "questions", "none"]);
export type NablaThreadRequestAnswerKind = typeof NablaThreadRequestAnswerKind.Type;

export const NablaThreadQuestion = Schema.Struct({
  id: TrimmedNonEmptyString,
  header: Schema.String,
  question: Schema.String,
  multiSelect: Schema.Boolean,
  /** Empty when the question takes only written text. An answer sends `value` unchanged. */
  options: Schema.Array(
    Schema.Struct({ value: Schema.String, label: Schema.String, description: Schema.String }),
  ),
});
export type NablaThreadQuestion = typeof NablaThreadQuestion.Type;

export const NablaThreadPendingRequest = Schema.Struct({
  requestId: TrimmedNonEmptyString,
  runId: Schema.NullOr(TrimmedNonEmptyString),
  /** The engine's word: command, file-read, file-change, mcp-elicitation, permission, ... */
  kind: TrimmedNonEmptyString,
  status: Schema.Literals(["pending", "undelivered"]),
  title: Schema.String,
  /** The app, site or tool it wants to use, as Chat's own card names it: `Use <appName>?`. */
  appName: Schema.optionalKey(TrimmedNonEmptyString),
  /** The command line, file path or questions, cut at 2,000 characters. */
  detail: Schema.String,
  createdAt: IsoDateTime,
  answer: NablaThreadRequestAnswerKind,
  /** Who asks, when it is an agent this thread gave work to. `name` is null for a plain provider. */
  member: Schema.optionalKey(
    Schema.Struct({ instanceId: TrimmedNonEmptyString, name: Schema.NullOr(Schema.String) }),
  ),
  /**
   * In the order they are asked. Empty unless `answer` is `questions`, and when a choice has a
   * preview, which only the engine's own UI shows.
   */
  questions: Schema.Array(NablaThreadQuestion),
});
export type NablaThreadPendingRequest = typeof NablaThreadPendingRequest.Type;

export const NablaThreadView = Schema.Struct({
  thread: NablaThreadSummary,
  /** The latest runs, newest first. */
  runs: Schema.Array(NablaThreadRun),
  items: Schema.Array(NablaThreadItem),
  /** Pass it back as `afterPosition` to read on; the request's own value when no item came. */
  nextPosition: Schema.NullOr(NonNegativeInt),
  hasMore: Schema.Boolean,
  pendingRequests: Schema.Array(NablaThreadPendingRequest),
  /** Answered requests whose answer may not have reached the agent, while its run goes on. */
  undeliveredAnswers: Schema.Array(NablaThreadPendingRequest),
});
export type NablaThreadView = typeof NablaThreadView.Type;

export const NablaThreadStatusRequest = Schema.Struct({
  threadIds: Schema.Array(NablaThreadRef).check(
    Schema.isMinLength(1),
    Schema.isMaxLength(NABLA_THREAD_STATUS_MAX),
  ),
});
export type NablaThreadStatusRequest = typeof NablaThreadStatusRequest.Type;

export const NablaThreadRunStatus = Schema.Struct({
  runId: TrimmedNonEmptyString,
  userMessageId: TrimmedNonEmptyString,
  status: OrchestrationV2RunStatus,
  /** A `queued` run that does not start by itself: a Stop, a failure or a limit holds the queue. */
  held: Schema.Boolean,
  completedAt: Schema.NullOr(IsoDateTime),
});
export type NablaThreadRunStatus = typeof NablaThreadRunStatus.Type;

export const NablaThreadStatusEntry = Schema.Struct({
  ...NablaProfileFields,
  threadId: TrimmedNonEmptyString,
  status: NablaThreadStatus,
  latestRunId: Schema.NullOr(TrimmedNonEmptyString),
  activeRunId: Schema.NullOr(TrimmedNonEmptyString),
  pendingRequestCount: NonNegativeInt,
  undeliveredAnswerCount: NonNegativeInt,
  pendingRequests: Schema.Array(NablaThreadPendingRequest),
  undeliveredAnswers: Schema.Array(NablaThreadPendingRequest),
  /** The latest 20 runs, newest first. */
  runs: Schema.Array(NablaThreadRunStatus),
});
export type NablaThreadStatusEntry = typeof NablaThreadStatusEntry.Type;

export const NablaThreadStatusResponse = Schema.Struct({
  threads: Schema.Array(NablaThreadStatusEntry),
  /** Ids the engine does not have, or deleted. */
  missing: Schema.Array(Schema.String),
});
export type NablaThreadStatusResponse = typeof NablaThreadStatusResponse.Type;

export const NablaThreadWaitResponse = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  runId: Schema.NullOr(TrimmedNonEmptyString),
  status: NablaThreadStatus,
  timedOut: Schema.Boolean,
  pendingRequestCount: NonNegativeInt,
});
export type NablaThreadWaitResponse = typeof NablaThreadWaitResponse.Type;

export const NablaThreadInterruptRequest = Schema.Struct({
  commandId: NablaThreadCommandId,
  /** The run to interrupt; without it, the thread's running one. */
  runId: Schema.optionalKey(TrimmedNonEmptyString),
  /** As the thread's Stop button: its running turn, its queue and the work it delegated. */
  stop: Schema.optionalKey(Schema.Boolean),
  /** Shown in the thread; without one the stop reads as the person's. */
  reason: Schema.optionalKey(Schema.String.check(Schema.isMaxLength(NABLA_THREAD_REASON_MAX))),
});
export type NablaThreadInterruptRequest = typeof NablaThreadInterruptRequest.Type;

export const NablaThreadInterruptResponse = Schema.Struct({
  runId: Schema.NullOr(TrimmedNonEmptyString),
  status: Schema.Literals([
    "interrupt_requested",
    "no_active_run",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
    "rolled_back",
  ]),
});
export type NablaThreadInterruptResponse = typeof NablaThreadInterruptResponse.Type;

/** An approval takes `decision`; a question takes `answers`. */
export const NablaThreadRequestAnswer = Schema.Struct({
  commandId: NablaThreadCommandId,
  decision: Schema.optionalKey(Schema.Literals(["accept", "decline", "cancel"])),
  feedback: Schema.optionalKey(Schema.String.check(Schema.isMaxLength(NABLA_THREAD_REASON_MAX))),
  answers: Schema.optionalKey(ProviderUserInputAnswers),
});
export type NablaThreadRequestAnswer = typeof NablaThreadRequestAnswer.Type;

export const NablaThreadRequestAnswerResponse = Schema.Struct({
  requestId: TrimmedNonEmptyString,
  status: Schema.Literals(["pending", "resolved", "expired", "cancelled"]),
});
export type NablaThreadRequestAnswerResponse = typeof NablaThreadRequestAnswerResponse.Type;

/** `GET /api/nabla/threads?workspaceRoot=` answers at most this many rows per list. */
export const NABLA_THREAD_LIST_MAX = 200;
export const NABLA_THREAD_LIST_DEFAULT = 100;

/** One thread of a project folder, as a session list shows it: no message text. */
export const NablaThreadShellRow = Schema.Struct({
  ...NablaProfileFields,
  threadId: TrimmedNonEmptyString,
  projectId: TrimmedNonEmptyString,
  title: Schema.String,
  /** The thread's worktree, else its project's folder. */
  workspacePath: Schema.String,
  /** Its project's folder, also when the thread works in a worktree of it. */
  projectPath: Schema.String,
  instanceId: TrimmedNonEmptyString,
  /** The instance's driver; null when the instance is gone from this engine. */
  driver: Schema.NullOr(TrimmedNonEmptyString),
  /** The Nabla agent on a `nabla-*` instance (interface 4.1); null on a basic one. */
  agentId: Schema.NullOr(TrimmedNonEmptyString),
  model: Schema.String,
  status: NablaThreadStatus,
  latestRunId: Schema.NullOr(TrimmedNonEmptyString),
  activeRunId: Schema.NullOr(TrimmedNonEmptyString),
  /** A request waits for a person (the status batch's `pendingRequestCount > 0`). */
  pendingRequest: Schema.Boolean,
  archived: Schema.Boolean,
  mergedPullRequests: Schema.Array(
    Schema.Struct({ ...ThreadPullRequestKey.fields, mergedAt: IsoDateTime }),
  ),
  createdBy: OrchestrationV2Actor,
  creationSource: OrchestrationV2CreationSource,
  createdAt: IsoDateTime,
  /** The latest message, run start or run end, else the creation time. */
  lastActivityAt: IsoDateTime,
});
export type NablaThreadShellRow = typeof NablaThreadShellRow.Type;

export const NablaThreadListResponse = Schema.Struct({
  workspaceRoot: Schema.String,
  /** The engine project registered at that folder; null when there is none. */
  projectId: Schema.NullOr(TrimmedNonEmptyString),
  /** Newest activity first. */
  threads: Schema.Array(NablaThreadShellRow),
  archivedThreads: Schema.Array(NablaThreadShellRow),
  /** Either list was cut at `limit`. */
  truncated: Schema.Boolean,
});
export type NablaThreadListResponse = typeof NablaThreadListResponse.Type;

/** A thread other agents may message, and how far it may act on its own. */
export const NablaOpenThread = Schema.Struct({
  ...NablaThreadShellRow.fields,
  runtimeMode: RuntimeMode,
  interactionMode: ProviderInteractionMode,
});
export type NablaOpenThread = typeof NablaOpenThread.Type;

/** `GET /api/nabla/threads/open`: every project's, newest activity first. */
export const NablaOpenThreadsResponse = Schema.Struct({
  threads: Schema.Array(NablaOpenThread),
  /** More threads qualify than `limit`. */
  truncated: Schema.Boolean,
});
export type NablaOpenThreadsResponse = typeof NablaOpenThreadsResponse.Type;

export const NablaThreadCountsRequest = Schema.Struct({
  groups: Schema.Array(
    Schema.Array(TrimmedNonEmptyString.check(Schema.isMaxLength(4096))).check(
      Schema.isMaxLength(128),
    ),
  ).check(Schema.isMinLength(1), Schema.isMaxLength(128)),
});
export type NablaThreadCountsRequest = typeof NablaThreadCountsRequest.Type;

export const NablaThreadCountsResponse = Schema.Struct({
  counts: Schema.Array(
    Schema.Struct({
      total: NonNegativeInt,
      working: NonNegativeInt,
      waiting: NonNegativeInt,
      lastActivityAt: Schema.NullOr(IsoDateTime),
    }),
  ),
});
export type NablaThreadCountsResponse = typeof NablaThreadCountsResponse.Type;

export const NablaThreadLookupResponse = Schema.Struct({
  thread: Schema.NullOr(NablaThreadShellRow),
});
export type NablaThreadLookupResponse = typeof NablaThreadLookupResponse.Type;

export const NablaThreadArchiveRequest = Schema.Struct({
  commandId: NablaThreadCommandId,
  /** True archives the thread, false restores it. */
  archived: Schema.Boolean,
});
export type NablaThreadArchiveRequest = typeof NablaThreadArchiveRequest.Type;

export const NablaThreadArchiveResponse = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  archived: Schema.Boolean,
  /** The command was accepted before; nothing new happened. */
  replayed: Schema.Boolean,
});
export type NablaThreadArchiveResponse = typeof NablaThreadArchiveResponse.Type;

export const NablaThreadSettleRequest = Schema.Struct({
  commandId: NablaThreadCommandId,
});
export type NablaThreadSettleRequest = typeof NablaThreadSettleRequest.Type;

export const NablaThreadSettleResponse = Schema.Struct({
  threadId: TrimmedNonEmptyString,
  settled: Schema.Boolean,
  /** The command was accepted before; nothing new happened. */
  replayed: Schema.Boolean,
});
export type NablaThreadSettleResponse = typeof NablaThreadSettleResponse.Type;

/** `GET /api/nabla/threads/active` answers at most this many rows. */
export const NABLA_ACTIVE_THREADS_MAX = 500;

/** A thread whose run is starting or running, or that waits for a person. */
export const NablaActiveThread = Schema.Struct({
  ...NablaProfileFields,
  threadId: TrimmedNonEmptyString,
  activeRunId: Schema.NullOr(TrimmedNonEmptyString),
  status: NablaThreadStatus,
  pendingRequestCount: NonNegativeInt,
  /** An orderly restart leaves its work whole: the turn goes on, or its question stays open. */
  resumes: Schema.Boolean,
});
export type NablaActiveThread = typeof NablaActiveThread.Type;

export const NablaActiveThreadsResponse = Schema.Struct({
  /** `NABLA_ENGINE_INSTANCE`, as `GET /api/nabla/health` reports it; null when unset. */
  instanceId: Schema.NullOr(TrimmedNonEmptyString),
  threads: Schema.Array(NablaActiveThread),
  /** More threads qualify than `NABLA_ACTIVE_THREADS_MAX`. */
  truncated: Schema.Boolean,
});
export type NablaActiveThreadsResponse = typeof NablaActiveThreadsResponse.Type;

/** `POST /api/nabla/restart-pause`: how long chats get to finish a step, 90 seconds by default. */
export const NablaRestartPauseRequest = Schema.Struct({
  seconds: Schema.optionalKey(Schema.Int.check(Schema.isBetween({ minimum: 5, maximum: 300 }))),
});
export type NablaRestartPauseRequest = typeof NablaRestartPauseRequest.Type;

/** Chats resting between two steps, so the restart that follows cuts none of them (D903). */
export const NablaRestartPause = Schema.Struct({
  /** `rested`: no chat is in a step any more, or the time is up. */
  state: Schema.Literals(["off", "resting", "rested"]),
  /** Chats still in a step, which a restart would cut. */
  waiting: NonNegativeInt,
  /** Chats cut between two steps. They go on after the restart, or when the pause ends. */
  paused: NonNegativeInt,
  until: Schema.NullOr(IsoDateTime),
});
export type NablaRestartPause = typeof NablaRestartPause.Type;

export const NablaThreadAttachmentResponse = Schema.Struct({ attachment: ChatAttachment });
export type NablaThreadAttachmentResponse = typeof NablaThreadAttachmentResponse.Type;

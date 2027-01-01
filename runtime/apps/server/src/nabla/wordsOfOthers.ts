import {
  isCompactionCommandMessage,
  type NodeId,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  type OrchestrationV2Subagent,
  type OrchestrationV2TurnItem,
  parseGoalCommand,
  type RunId,
  type ThreadId,
} from "@nabla-engine/contracts";
import { isSlashCommand } from "@nabla-engine/shared/composerTrigger";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";

import type * as Orchestrator from "../orchestration-v2/Orchestrator.ts";
import type * as ThreadManagementService from "../orchestration-v2/ThreadManagementService.ts";

type Threads = Pick<ThreadManagementService.ThreadManagementService["Service"], "getThreadRecords">;

/**
 * Whether the person wrote this in the chat itself. Nabla's server also writes as "user", for a
 * Routine or for someone else in an organization.
 */
export const writtenByPerson = ({
  createdBy,
  creationSource,
  scheduledTaskId,
  context,
}: Pick<
  OrchestrationV2ConversationMessage,
  "createdBy" | "creationSource" | "scheduledTaskId" | "context"
>): boolean =>
  createdBy === "user" &&
  (creationSource === "web" || creationSource === "mobile") &&
  scheduledTaskId === undefined &&
  context?.guest === undefined &&
  context?.editedByAgent !== true;

/** The delegated tasks a notice speaks of. */
export const tasksIn = ({
  notification,
}: OrchestrationV2ConversationMessage): ReadonlyArray<NodeId> =>
  notification?.source.kind === "delegated_task" ? notification.source.taskIds : [];

/** The run that handed out the work a notice speaks of. */
export const handedOutIn = (
  subagents: ReadonlyArray<OrchestrationV2Subagent>,
  notice: OrchestrationV2ConversationMessage,
): RunId | null => {
  if (notice.delegatedCompletion !== undefined) return notice.delegatedCompletion.parentRunId;
  const taskIds = tasksIn(notice);
  return subagents.find((task) => taskIds.includes(task.id))?.runId ?? null;
};

/**
 * Whether someone else's words are in it. A run that goes on by itself after a limit or a restart
 * starts with Nabla's own, and the run it goes on with is looked at too.
 */
const bringsOthers = (message: OrchestrationV2ConversationMessage, run: OrchestrationV2Run) =>
  !writtenByPerson(message) &&
  !isCompactionCommandMessage(message) &&
  !(
    message.id === run.userMessageId &&
    (run.usageLimitContinuationOfRunId ?? run.restartContinuationOfRunId) !== undefined
  );

/** Runs that can leave a message no model has read. The queued ones wait for a turn of their own. */
const UNFINISHED = [
  "failed",
  "interrupted",
  "cancelled",
  "preparing",
  "starting",
  "running",
  "waiting",
] as const satisfies ReadonlyArray<OrchestrationV2Run["status"]>;

/**
 * What a model leaves behind once it works, inside a turn of its provider. An answer alone does not
 * count: a provider at its limit says so in an assistant message, and no model has read anything
 * then. Nor do the engine's own lines, such as the one about preparing the folder.
 */
const WORK = [
  "reasoning",
  "command_execution",
  "file_change",
  "file_search",
  "web_search",
  "dynamic_tool",
  "subagent",
  "todo_list",
  "proposed_plan",
] as const satisfies ReadonlyArray<OrchestrationV2TurnItem["type"]>;

/**
 * What another chat took along of this one. A fork, and a merge of one, end at a run. A side chat is
 * told all of it, as it was when the side chat was opened. What happens here later is in neither.
 */
interface Part {
  readonly through?: RunId | undefined;
  readonly until?: DateTime.Utc;
}

/** Whether it had happened when the part was taken. */
const hadHappened = (at: DateTime.Utc | null, { until }: Part): boolean =>
  until === undefined || (at !== null && !DateTime.isGreaterThan(at, until));

const hadCompleted = (run: OrchestrationV2Run, part: Part): boolean =>
  run.status === "completed" && hadHappened(run.completedAt, part);

/** Last ended first, and what has not ended before that. */
const latestFirst = (left: OrchestrationV2Run, right: OrchestrationV2Run): number => {
  const [leftEnd, rightEnd] = [left, right].map(({ completedAt }) =>
    completedAt === null ? Infinity : DateTime.toEpochMillis(completedAt),
  ) as [number, number];
  return leftEnd === rightEnd ? right.ordinal - left.ordinal : rightEnd > leftEnd ? 1 : -1;
};

/** Whether a turn left someone else's words unread, and whether a model answered in it. */
const readRun = Effect.fn("wordsOfOthers.readRun")(function* (
  threads: Threads,
  threadId: ThreadId,
  run: OrchestrationV2Run,
  part: Part,
) {
  const completed = hadCompleted(run, part);
  const { messages } = yield* threads.getThreadRecords(threadId, ["messages"], {
    messageRunIds: [run.id],
    messageRoles: ["user"],
  });
  const request = messages.find((message) => message.id === run.userMessageId);
  // A provider ends some of its own commands, such as /context, without a model.
  const isAnswer = completed && request !== undefined && !isSlashCommand(request);
  const { turnItems } = isAnswer
    ? { turnItems: [] }
    : yield* threads.getThreadRecords(threadId, ["turnItems"], {
        turnItemRunIds: [run.id],
        turnItemTypes: ["user_message", ...WORK],
      });
  // Taken out of the queue before it started, so it is not part of the conversation. A message has
  // no line of its own while it waits there.
  const neverSent =
    run.status === "cancelled" &&
    run.startedAt === null &&
    !turnItems.some(
      (item) =>
        item.type === "user_message" &&
        item.messageId === run.userMessageId &&
        item.inputIntent !== "queued_turn",
    );
  const worked =
    isAnswer ||
    turnItems.some(
      (item) =>
        item.type !== "user_message" &&
        item.providerTurnId !== null &&
        hadHappened(item.startedAt, part),
    );
  return {
    unread:
      !completed &&
      !neverSent &&
      // One that joined a turn which then stopped may not have reached the model in time.
      messages.some(
        (message) => bringsOthers(message, run) && !(worked && message.id === run.userMessageId),
      ),
    // Compacting, and a goal, leave what came before them to the turn after.
    answered:
      worked &&
      request !== undefined &&
      !isCompactionCommandMessage(request) &&
      parseGoalCommand(request) === null,
  };
});

const areUnreadIn: (
  threads: Threads,
  threadId: ThreadId,
  activeRunId: RunId | null,
  part: Part,
  path: ReadonlyArray<ThreadId>,
) => Effect.Effect<boolean, Orchestrator.OrchestratorV2Error> = Effect.fn(
  "wordsOfOthers.areUnreadIn",
)(function* (threads, threadId, activeRunId, part, path) {
  const isPart = part.through !== undefined || part.until !== undefined;
  const found = yield* threads.getThreadRecords(
    threadId,
    ["runs", "contextTransfers"],
    isPart ? {} : { runStatuses: UNFINISHED },
  );
  const { contextTransfers } = found;
  const last = found.runs.find((run) => run.id === part.through);
  // Nothing tells what came along.
  if (part.through !== undefined && last === undefined) return true;
  const cameAlong = (run: OrchestrationV2Run) =>
    run.status !== "queued" &&
    run.status !== "rolled_back" &&
    (last === undefined || run.ordinal <= last.ordinal);

  // What this chat got from the one it was forked from, or from a fork that was merged back.
  const chats = [...path, threadId];
  const isSideChat = found.thread.lineage.sideChat === true;
  const brought: Array<DateTime.Utc> = [];
  for (const transfer of contextTransfers) {
    const { createdAt, sourcePoint, sourceThreadId, targetThreadId, type } = transfer;
    if (targetThreadId !== threadId || (type !== "fork" && type !== "merge_back")) continue;
    if (chats.includes(sourceThreadId)) continue;
    const taken =
      type === "fork" && isSideChat ? { until: createdAt } : { through: sourcePoint.runId };
    if (yield* areUnreadIn(threads, sourceThreadId, null, taken, chats)) brought.push(createdAt);
  }
  const unfinished = found.runs.filter((run) => cameAlong(run) && !hadCompleted(run, part));
  const { messages } = yield* threads.getThreadRecords(threadId, ["messages"], {
    messageRunIds: unfinished.map((run) => run.id),
    messageRoles: ["user"],
  });
  const withOthers = unfinished.filter((run) =>
    messages.some((message) => message.runId === run.id && bringsOthers(message, run)),
  );
  // Nearly every chat ends here, without reading all of its runs.
  if (withOthers.length === 0 && brought.length === 0) return false;

  const { runs } = isPart ? found : yield* threads.getThreadRecords(threadId, ["runs"]);
  const past = runs.filter(cameAlong).toSorted(latestFirst);
  const known = new Map<RunId, Effect.Success<ReturnType<typeof readRun>>>();
  const read = Effect.fn("wordsOfOthers.read")(function* (run: OrchestrationV2Run) {
    const state = known.get(run.id) ?? (yield* readRun(threads, threadId, run, part));
    known.set(run.id, state);
    return state;
  });
  const isAnswered = Effect.fn("wordsOfOthers.isAnswered")(function* (
    since: ReadonlyArray<OrchestrationV2Run>,
  ) {
    for (const run of since) {
      if (run.completedAt === null || !hadHappened(run.completedAt, part)) continue;
      if ((yield* read(run)).answered) return true;
    }
    return false;
  });

  const session = past.find((run) => run.id === activeRunId)?.providerThreadId ?? null;
  const inSession = session === null ? [] : past.filter((run) => run.providerThreadId === session);
  // A switch of provider, or a session that was lost, hands over what the chat's other sessions
  // hold. What this one answered before that says nothing about it.
  const handedOver = inSession.findIndex((run) =>
    contextTransfers.some(
      ({ targetRunId, type }) => type === "provider_handoff" && targetRunId === run.id,
    ),
  );
  const own = handedOver === -1 ? inSession : inSession.slice(0, handedOver + 1);

  for (const run of withOthers) {
    const since = past
      .slice(
        0,
        past.findIndex(({ id }) => id === run.id),
      )
      .filter(
        (later) =>
          own.includes(later) ||
          (run.providerThreadId !== null && later.providerThreadId === run.providerThreadId),
      );
    if (!(yield* isAnswered(since)) && (yield* read(run)).unread) return true;
  }
  for (const createdAt of brought) {
    const since = own.filter(
      (run) => !DateTime.isLessThan(run.startedAt ?? run.requestedAt, createdAt),
    );
    if (!(yield* isAnswered(since))) return true;
  }
  return false;
});

/**
 * Whether the turn `activeRunId` is the first to read someone else's words, which a turn that failed
 * or was stopped left in the conversation. A Routine's round and another provider have a session of
 * their own, so an answer counts in the session that got the words or in the one this turn goes on.
 */
export const hasUnreadWordsOfOthers = (threads: Threads, threadId: ThreadId, activeRunId: RunId) =>
  areUnreadIn(threads, threadId, activeRunId, {}, []);

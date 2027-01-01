/**
 * A turn beside the conversation (`@nabla-engine/shared/nablaSideWakes`) becomes its session's last
 * turn, the thread's last turn, and the last use of its provider session. Every other turn chooses
 * its session, and the history it is handed, from this view, so a side turn leaves no trace on it.
 */
import type {
  OrchestrationV2ProviderThread,
  OrchestrationV2Run,
  OrchestrationV2ThreadProjection,
  OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import { latestExecutedRun } from "@nabla-engine/shared/orchestrationV2ThreadError";
import * as DateTime from "effect/DateTime";

type Viewed = Pick<OrchestrationV2ThreadProjection, "runs" | "providerThreads"> &
  Partial<Pick<OrchestrationV2ThreadProjection, "providerSessions">>;

const isBeside = (run: OrchestrationV2Run): boolean => run.besideConversation === true;

/** The thread as if no side turn ever ran. Without one, the given object itself. */
export function withoutSideWakes<Projection extends Viewed>(projection: Projection): Projection {
  if (!projection.runs.some(isBeside)) return projection;
  const runsIn = (sessions: ReadonlyArray<OrchestrationV2ProviderThread>) =>
    projection.runs.filter((run) =>
      sessions.some((session) => session.id === run.providerThreadId),
    );
  const lastOfConversation = (runs: ReadonlyArray<OrchestrationV2Run>) =>
    latestExecutedRun(runs.filter((run) => !isBeside(run)));
  return {
    ...projection,
    runs: projection.runs.filter((run) => !isBeside(run)),
    providerThreads: projection.providerThreads.map((session) => {
      const runs = runsIn([session]);
      return runs.some((run) => isBeside(run) && run.ordinal === session.lastRunOrdinal)
        ? { ...session, lastRunOrdinal: lastOfConversation(runs)?.ordinal ?? null }
        : session;
    }),
    // The session updated last counts as the current one, which a change of account closes.
    ...(projection.providerSessions === undefined
      ? {}
      : {
          providerSessions: projection.providerSessions.map((process) => {
            const runs = runsIn(
              projection.providerThreads.filter(
                (session) => session.providerSessionId === process.id,
              ),
            );
            const latest = latestExecutedRun(runs);
            return latest === null || !isBeside(latest)
              ? process
              : {
                  ...process,
                  updatedAt: lastOfConversation(runs)?.completedAt ?? DateTime.makeUnsafe(0),
                };
          }),
        }),
  };
}

/**
 * The runs a handoff tells of. Someone who spoke to a running side turn said it in this thread, so
 * the next CLI hears of that turn too. Its own first message does not count: that is the wake.
 */
export function handoffRuns({
  runs,
  turnItems,
}: Pick<OrchestrationV2ThreadProjection, "runs" | "turnItems">): ReadonlyArray<OrchestrationV2Run> {
  if (!runs.some(isBeside)) return runs;
  return runs.filter(
    (run) =>
      !isBeside(run) ||
      turnItems.some(
        (item) =>
          item.type === "user_message" &&
          item.runId === run.id &&
          item.messageId !== run.userMessageId,
      ),
  );
}

/** The items of a handoff that tells of `handoffRuns`, and of the side turn that it is `about`. */
export function handoffItems(
  runs: ReadonlyArray<OrchestrationV2Run>,
  turnItems: ReadonlyArray<OrchestrationV2TurnItem>,
  about?: Pick<OrchestrationV2Run, "id">,
): ReadonlyArray<OrchestrationV2TurnItem> {
  const told = handoffRuns({ runs, turnItems });
  if (told === runs) return turnItems;
  const untold = runs.filter((run) => !told.includes(run) && run.id !== about?.id);
  return turnItems.filter(({ runId }) => !untold.some(({ id }) => id === runId));
}

/** The runs without the side turns that ended: one holds the thread up only while it runs. */
export const withoutEndedSideWakes = (
  runs: ReadonlyArray<OrchestrationV2Run>,
): ReadonlyArray<OrchestrationV2Run> =>
  runs.some(isBeside) ? runs.filter((run) => !isBeside(run) || run.completedAt === null) : runs;

const isWake = ({
  notification,
  wakeProviderThreadId,
}: OrchestrationV2ThreadProjection["messages"][number]): boolean =>
  notification !== undefined && wakeProviderThreadId !== undefined;

/** Whether a session has woken in itself, so that work can be left where the last turn did not run. */
export const hasWokenSession = ({
  messages,
}: Pick<OrchestrationV2ThreadProjection, "messages">): boolean => messages.some(isWake);

/**
 * Whether a session's own wake runs here, in the conversation or beside it, or what follows one:
 * its continuation and the results of its tasks.
 */
export const followsWake = (
  run: OrchestrationV2Run,
  projection: Pick<OrchestrationV2ThreadProjection, "runs" | "messages">,
): boolean => {
  const message = projection.messages.find(({ id }) => id === run.userMessageId);
  if (isBeside(run) || (message !== undefined && isWake(message))) return true;
  const sourceId =
    run.restartContinuationOfRunId ??
    run.manualContinuationOfRunId ??
    run.usageLimitContinuationOfRunId ??
    message?.delegatedCompletion?.parentRunId;
  const source = projection.runs.find(({ id }) => id === sourceId);
  return source !== undefined && source.ordinal < run.ordinal && followsWake(source, projection);
};

/**
 * The sessions whose background work Stop ends: the active one. Once a session has woken the active
 * row no longer follows the work, so every session of the conversation counts.
 */
export const backgroundWorkScope = ({
  thread,
  messages,
  providerThreads,
}: Pick<OrchestrationV2ThreadProjection, "thread" | "messages" | "providerThreads">) =>
  hasWokenSession({ messages })
    ? {
        providerThreads: providerThreads.filter((session) => session.ownerNodeId === null),
        activeProviderThreadId: null,
      }
    : { providerThreads, activeProviderThreadId: thread.activeProviderThreadId };

/** The sessions that have background work left, once one has woken. */
export const backgroundWorkHolders = (
  projection: Parameters<typeof backgroundWorkScope>[0],
): ReadonlyArray<OrchestrationV2ProviderThread> =>
  hasWokenSession(projection)
    ? backgroundWorkScope(projection).providerThreads.filter(
        ({ pendingBackgroundTasks }) => (pendingBackgroundTasks?.length ?? 0) > 0,
      )
    : [];

/** Rows of one native conversation: an account switch can leave it on more than one. */
export const sameNativeConversation = (
  left: Pick<OrchestrationV2ProviderThread, "id" | "nativeThreadRef">,
  right: Pick<OrchestrationV2ProviderThread, "id" | "nativeThreadRef">,
): boolean =>
  left.id === right.id ||
  (left.nativeThreadRef?.nativeId != null &&
    left.nativeThreadRef.nativeId === right.nativeThreadRef?.nativeId &&
    left.nativeThreadRef.driver === right.nativeThreadRef.driver);

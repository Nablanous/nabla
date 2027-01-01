import {
  isLiveSubagentShell,
  isOrchestrationV2WorkActive,
  nablaRoutineOf,
  type OrchestrationV2Subagent,
  type ThreadId,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import type { ProjectionStoreV2 } from "../orchestration-v2/ProjectionStore.ts";

const EARLY_IDLE_MS = 5 * 60_000;

type MemberTask = Pick<OrchestrationV2Subagent, "origin" | "status" | "completionDelivery">;

export function resultsDelivered(tasks: ReadonlyArray<MemberTask>): boolean {
  return (
    tasks.length > 0 &&
    tasks.every((task) => {
      if (task.status === "idle" || isOrchestrationV2WorkActive(task.status)) return false;
      const state = task.completionDelivery?.state;
      return (
        task.origin === "provider_native" ||
        state === "delivered" ||
        state === "acknowledged" ||
        state === "disposed"
      );
    })
  );
}

const canReleaseEarly = Effect.fn("idleSession.canReleaseEarly")(function* (
  store: ProjectionStoreV2["Service"],
  threadId: ThreadId,
) {
  const shell = yield* store.getThreadShell(threadId);
  if (shell === null || isLiveSubagentShell(shell)) return false;
  // The shell can omit held or silent turns, and a delegated task can outlive its run.
  const { thread, runs, subagents } = yield* store.getThreadRecords(
    threadId,
    ["runs", "subagents"],
    {
      runStatuses: ["preparing", "queued", "starting", "running", "waiting"],
      includeLatestRun: true,
      omitSettledSubagents: true,
    },
  );
  if (
    runs.some((run) => run.completedAt === null) ||
    subagents.some((task) => isOrchestrationV2WorkActive(task.status))
  )
    return false;

  const { parentThreadId, relationshipToParent } = thread.lineage;
  if (relationshipToParent === "subagent" && parentThreadId !== null) {
    const parent = yield* store.getThreadRecords(parentThreadId, ["subagents"], {
      subagentChildThreadIds: [threadId],
    });
    return resultsDelivered(parent.subagents);
  }
  const messageId = runs.at(-1)?.userMessageId;
  if (messageId == null) return false;
  const messages = yield* store.getMessagesById(threadId, [messageId]);
  return nablaRoutineOf(messages.get(messageId)?.scheduledTaskId) !== null;
});

// Check at expiry, after the terminal event and its projection have caught up.
// New activity cancels this sleep and the reads together with the idle fiber.
export const waitForIdleSession = Effect.fn("idleSession.waitForIdleSession")(function* (
  store: ProjectionStoreV2["Service"],
  threads: ReadonlySet<ThreadId>,
  timeoutMs: number,
  hasPendingBackgroundWork?: Effect.Effect<boolean>,
) {
  if (timeoutMs <= EARLY_IDLE_MS || threads.size === 0) return yield* Effect.sleep(timeoutMs);
  yield* Effect.sleep(EARLY_IDLE_MS);
  // Keep the ordinary first probe and its pin budget for a busy or unreadable runtime.
  if (
    hasPendingBackgroundWork &&
    (yield* hasPendingBackgroundWork.pipe(Effect.catchCause(() => Effect.succeed(true))))
  ) {
    return yield* Effect.sleep(timeoutMs - EARLY_IDLE_MS);
  }
  for (const id of threads) {
    if (!(yield* canReleaseEarly(store, id).pipe(Effect.orElseSucceed(() => false)))) {
      return yield* Effect.sleep(timeoutMs - EARLY_IDLE_MS);
    }
  }
});

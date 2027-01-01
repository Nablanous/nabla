/**
 * A session wakes by itself when its background work ends, and goes on in a turn of its own. When
 * the conversation is in another session by then, that turn runs beside it (`besideConversation`),
 * and the conversation goes on as if it had never run.
 */
import type { OrchestrationV2ProviderThread, OrchestrationV2Run } from "@nabla-engine/contracts";

import { latestExecutedRun } from "./orchestrationV2ThreadError.ts";

type Session = Pick<OrchestrationV2ProviderThread, "id" | "lastRunOrdinal">;

/**
 * Whether a session's news is that of a turn beside the conversation, so that the thread's active
 * session stays where the conversation is. News from before that turn carries an earlier ordinal;
 * the session's next turn of the conversation carries a later one.
 */
export const isBesideConversation = (
  session: Session,
  runs: ReadonlyArray<
    Pick<OrchestrationV2Run, "providerThreadId" | "ordinal" | "besideConversation">
  >,
): boolean =>
  runs.some(
    (run) =>
      run.besideConversation === true &&
      run.providerThreadId === session.id &&
      run.ordinal >= (session.lastRunOrdinal ?? 0),
  );

/** The conversation's own last turn. A queued start that failed never reached its session. */
export const latestConversationRun = ({
  runs,
  providerThreads,
}: {
  readonly runs: ReadonlyArray<OrchestrationV2Run>;
  readonly providerThreads: ReadonlyArray<Session>;
}): OrchestrationV2Run | null =>
  latestExecutedRun(
    runs.filter(
      (run) =>
        run.besideConversation !== true &&
        run.status !== "rolled_back" &&
        (run.startedAt !== null ||
          providerThreads.some(
            (session) =>
              session.id === run.providerThreadId && session.lastRunOrdinal === run.ordinal,
          )),
    ),
  );

import type { RunId, ThreadId } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";

import type { CallingTurn } from "../../../nabla/callingTurn.ts";
import { hasUnreadWordsOfOthers, writtenByPerson } from "../../../nabla/wordsOfOthers.ts";
import * as ThreadManagementService from "../../../orchestration-v2/ThreadManagementService.ts";
import type { McpThreadInvocationScope } from "../../McpInvocationContext.ts";
import { isLiveCallerShell, unavailable } from "../../threadAccess.ts";

// Resume can deliver an earlier message that never reached the provider. Read only the
// named runs, including every user message steered into each of them, and then whether an earlier
// turn left words of someone else that this one is the first to read.
const sentByPerson = Effect.fn("callingTurn.sentByPerson")(function* (
  threads: ThreadManagementService.ThreadManagementService["Service"],
  threadId: ThreadId,
  activeRunId: RunId,
) {
  const visited = new Set<RunId>();
  let id = activeRunId;
  while (!visited.has(id)) {
    visited.add(id);
    const { runs, messages } = yield* threads.getThreadRecords(threadId, ["runs", "messages"], {
      runIds: [id],
      messageRunIds: [id],
      messageRoles: ["user"],
    });
    const run = runs.find((candidate) => candidate.id === id);
    if (!run || !messages.some((message) => message.id === run.userMessageId)) return false;
    if (!messages.every(writtenByPerson)) return false;
    if (run.manualContinuationOfRunId === undefined) {
      return !(yield* hasUnreadWordsOfOthers(threads, threadId, activeRunId));
    }
    id = run.manualContinuationOfRunId;
  }
  return false;
});

/** The turn that calls a tool now, which goes on until it ends or another one takes over. */
export const callingTurn = Effect.fn("callingTurn")(function* ({
  thread: { nablaMemoryReadOnly, providerInstanceId, threadId },
}: McpThreadInvocationScope) {
  const threads = yield* ThreadManagementService.ThreadManagementService;
  const shell = yield* threads.getThreadShell(threadId).pipe(Effect.mapError(unavailable));
  const run = shell?.activeRunId ?? null;
  const turn = {
    readOnly: shell?.interactionMode === "plan" || nablaMemoryReadOnly === true,
    isRunning: threads.getThreadShell(threadId).pipe(
      Effect.map(
        (now) =>
          isLiveCallerShell(now, providerInstanceId) && (now?.activeRunId === run || run === null),
      ),
      // A read that fails says nothing about the person's Stop.
      Effect.orElseSucceed(() => true),
    ),
  } satisfies CallingTurn;
  // Nabla's server also writes as "user", for a Routine or someone else in an organization. Only
  // what came from the chat itself is the person's, and only computer_use needs to know.
  const fullAccessForPerson =
    shell?.runtimeMode === "full-access" &&
    run !== null &&
    isLiveCallerShell(shell, providerInstanceId)
      ? sentByPerson(threads, threadId, run).pipe(Effect.orElseSucceed(() => false))
      : Effect.succeed(false);
  return { ...turn, fullAccessForPerson };
});

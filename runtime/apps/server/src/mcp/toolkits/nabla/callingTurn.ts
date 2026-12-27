import * as Effect from "effect/Effect";

import type { CallingTurn } from "../../../nabla/callingTurn.ts";
import * as ThreadManagementService from "../../../orchestration-v2/ThreadManagementService.ts";
import type { McpThreadInvocationScope } from "../../McpInvocationContext.ts";
import { isLiveCallerShell, unavailable } from "../../threadAccess.ts";

/** The turn that calls a tool now, which goes on until it ends or another one takes over. */
export const callingTurn = Effect.fn("callingTurn")(function* ({
  thread: { nablaMemoryReadOnly, providerInstanceId, threadId },
}: McpThreadInvocationScope) {
  const threads = yield* ThreadManagementService.ThreadManagementService;
  const shell = yield* threads.getThreadShell(threadId).pipe(Effect.mapError(unavailable));
  const run = shell?.activeRunId ?? null;
  return {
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
});

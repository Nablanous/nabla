import type { RunId } from "@nabla-engine/contracts";
import type * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";

// Longer than a start takes to reach the door; past it the title runs, admitted on its own.
const DECISION_WAIT = "30 seconds";

/**
 * False when the cost door refused the run a thread's first message started, so its title is not
 * worth a model call. True when the start was admitted, when the message has no run, and when no
 * decision came in time: the title's own `text.generate` admission still applies then.
 */
export const firstTurnAdmitted = (
  admission: {
    readonly turnStartDecision: (
      runId: RunId,
      timeout: Duration.Input,
    ) => Effect.Effect<boolean | undefined>;
  },
  runId: RunId | null | undefined,
): Effect.Effect<boolean> =>
  runId === null || runId === undefined
    ? Effect.succeed(true)
    : admission
        .turnStartDecision(runId, DECISION_WAIT)
        .pipe(Effect.map((admitted) => admitted !== false));

import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";

/**
 * Until Nabla has answered once the engine has no list to keep, so it asks again this soon. A busy
 * computer makes the first reads time out, and a person may already wait for an agent.
 */
export const FIRST_ANSWER_RETRY = Duration.seconds(2);
/** Quick tries before the normal interval: a Nabla that does not offer the list never answers. */
export const FIRST_ANSWER_TRIES = 15;

/** Reads a list of Nabla's now and on every interval, and sooner until Nabla has answered once. */
export const pollNablaList = Effect.fn("pollNablaList")(function* (input: {
  readonly sync: Effect.Effect<void>;
  readonly answered: Effect.Effect<boolean>;
  readonly interval: Duration.Duration;
}): Effect.fn.Return<never> {
  let quickTries = 0;
  while (true) {
    yield* input.sync;
    const soon = quickTries < FIRST_ANSWER_TRIES && !(yield* input.answered);
    if (soon) quickTries += 1;
    yield* Effect.sleep(soon ? Duration.min(FIRST_ANSWER_RETRY, input.interval) : input.interval);
  }
});

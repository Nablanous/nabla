import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as TestClock from "effect/testing/TestClock";

/** Runs an effect to its end on the test's own clock, which stands still otherwise. */
export const finish = Effect.fn("test.finish")(function* <A, E, R>(effect: Effect.Effect<A, E, R>) {
  const fiber = yield* Effect.forkChild(effect);
  while (fiber.pollUnsafe() === undefined) yield* TestClock.adjust("50 millis");
  return yield* Fiber.join(fiber);
});

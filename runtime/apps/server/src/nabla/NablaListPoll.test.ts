import { expect, it } from "@effect/vitest";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as TestClock from "effect/testing/TestClock";
import { describe } from "vite-plus/test";

import { FIRST_ANSWER_TRIES, pollNablaList } from "./NablaListPoll.ts";

const INTERVAL = Duration.seconds(10);

const makeNabla = () => {
  const nabla = { reads: 0, answersFrom: Number.POSITIVE_INFINITY };
  return {
    nabla,
    poll: pollNablaList({
      sync: Effect.sync(() => {
        nabla.reads += 1;
      }),
      answered: Effect.sync(() => nabla.reads >= nabla.answersFrom),
      interval: INTERVAL,
    }),
  };
};

describe("pollNablaList", () => {
  it.effect("asks again within seconds until Nabla has answered once, then on the interval", () =>
    Effect.gen(function* () {
      const { nabla, poll } = makeNabla();
      nabla.answersFrom = 3;
      yield* Effect.forkScoped(poll);
      yield* TestClock.adjust(Duration.zero);
      expect(nabla.reads).toBe(1);
      yield* TestClock.adjust(Duration.seconds(2));
      expect(nabla.reads).toBe(2);
      yield* TestClock.adjust(Duration.seconds(2));
      expect(nabla.reads).toBe(3);

      yield* TestClock.adjust(Duration.seconds(9));
      expect(nabla.reads).toBe(3);
      yield* TestClock.adjust(Duration.seconds(1));
      expect(nabla.reads).toBe(4);
      yield* TestClock.adjust(INTERVAL);
      expect(nabla.reads).toBe(5);
    }),
  );

  it.effect("goes back to the interval for a Nabla that never answers", () =>
    Effect.gen(function* () {
      const { nabla, poll } = makeNabla();
      yield* Effect.forkScoped(poll);
      yield* TestClock.adjust(Duration.seconds(2 * FIRST_ANSWER_TRIES));
      expect(nabla.reads).toBe(FIRST_ANSWER_TRIES + 1);
      yield* TestClock.adjust(Duration.seconds(9));
      expect(nabla.reads).toBe(FIRST_ANSWER_TRIES + 1);
      yield* TestClock.adjust(Duration.seconds(1));
      expect(nabla.reads).toBe(FIRST_ANSWER_TRIES + 2);
    }),
  );
});

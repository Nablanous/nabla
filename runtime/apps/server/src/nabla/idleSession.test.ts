import { assert, it } from "@effect/vitest";
import {
  ThreadId,
  type OrchestrationV2DelegatedCompletionTaskDeliveryState,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import { TestClock } from "effect/testing";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import { resultsDelivered, waitForIdleSession } from "./idleSession.ts";

it("requires a result for every assignment to the member", () => {
  const task = (state: OrchestrationV2DelegatedCompletionTaskDeliveryState) => ({
    origin: "app_owned" as const,
    status: "completed" as const,
    completionDelivery: { state, observedByRunId: null },
  });
  const done = task("delivered");
  assert.isFalse(resultsDelivered([]));
  assert.isTrue(resultsDelivered([done, task("disposed"), task("acknowledged")]));
  assert.isFalse(resultsDelivered([done, task("pending")]));
  assert.isFalse(resultsDelivered([task("claimed"), done]));
  assert.isFalse(resultsDelivered([{ ...done, status: "running" }]));
  assert.isFalse(resultsDelivered([{ origin: "app_owned", status: "completed" }]));
  assert.isTrue(resultsDelivered([{ origin: "provider_native", status: "completed" }]));
});

it.effect("keeps the full timeout for an unreadable attachment", () =>
  Effect.gen(function* () {
    const store = yield* ProjectionStore.ProjectionStoreV2;
    const waiter = yield* waitForIdleSession(
      store,
      new Set([ThreadId.make("missing")]),
      30 * 60_000,
    ).pipe(Effect.forkChild);
    yield* TestClock.adjust("29 minutes");
    assert.isUndefined(waiter.pollUnsafe());
    yield* TestClock.adjust("1 minute");
    yield* Fiber.join(waiter);
  }).pipe(Effect.provide(ProjectionStore.layer.pipe(Layer.provide(SqlitePersistence.layerMemory)))),
);

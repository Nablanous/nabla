import { expect, it } from "@effect/vitest";
import { ServerNpmReleaseError } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Result from "effect/Result";

import * as NpmRelease from "./npmRelease.ts";

// Nabla: public npm release lookups are disabled; the engine updates through the Nabla app.
it.effect.each(["latest", "nightly", "0.1.5-nightly.20261030.1", "../other", ""])(
  "refuses release lookup without touching npm or the network: %s",
  (spec) =>
    Effect.gen(function* () {
      const service = yield* NpmRelease.make();
      const found = yield* service.get({ spec }).pipe(Effect.result);
      expect(Result.isFailure(found)).toBe(true);
      if (Result.isFailure(found)) {
        expect(found.failure).toBeInstanceOf(ServerNpmReleaseError);
        expect(found.failure.message).toContain("Nabla app");
      }
    }),
);

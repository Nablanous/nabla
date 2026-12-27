import { describe, expect, it } from "@effect/vitest";
import { takeNablaEngineEnvironment } from "@nabla-engine/shared/nablaProviderEnvironment";
import * as ConfigProvider from "effect/ConfigProvider";
import * as Effect from "effect/Effect";

import { spaFrameHeadersConfig } from "./frameAncestors.ts";

const headersFor = (env: Record<string, string>) =>
  spaFrameHeadersConfig.pipe(Effect.provide(ConfigProvider.layer(ConfigProvider.fromEnv({ env }))));

describe("spaFrameHeadersConfig", () => {
  it.effect("lets only Nabla's frontend origins frame the app by default", () =>
    Effect.gen(function* () {
      expect(yield* headersFor({})).toEqual({
        "Content-Security-Policy": "frame-ancestors http://127.0.0.1:5273 http://localhost:5273",
      });
    }),
  );

  it.effect("takes NABLA_FRAME_ANCESTORS and drops anything that is not an origin", () =>
    Effect.gen(function* () {
      expect(
        yield* headersFor({
          NABLA_FRAME_ANCESTORS: "http://127.0.0.1:6000 * 'self' https://x.test/",
        }),
      ).toEqual({
        "Content-Security-Policy": "frame-ancestors http://127.0.0.1:6000 https://x.test",
      });
    }),
  );

  it.effect("reads the allowlist the server took out of process.env at entry", () =>
    Effect.gen(function* () {
      takeNablaEngineEnvironment({ NABLA_FRAME_ANCESTORS: "http://127.0.0.1:6000" });
      expect(yield* headersFor({})).toEqual({
        "Content-Security-Policy": "frame-ancestors http://127.0.0.1:6000",
      });
    }).pipe(Effect.ensuring(Effect.sync(() => takeNablaEngineEnvironment({})))),
  );

  it.effect("denies every origin when the allowlist is empty", () =>
    Effect.gen(function* () {
      for (const value of ["'none'", "  ", "not-an-origin"]) {
        expect(yield* headersFor({ NABLA_FRAME_ANCESTORS: value })).toEqual({
          "Content-Security-Policy": "frame-ancestors 'none'",
          "X-Frame-Options": "DENY",
        });
      }
    }),
  );
});

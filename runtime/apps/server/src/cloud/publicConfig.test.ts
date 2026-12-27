import { assert, it } from "@effect/vitest";
import * as ConfigProvider from "effect/ConfigProvider";
import * as Effect from "effect/Effect";
import * as Result from "effect/Result";

import {
  cloudCliOAuthConfig,
  hasCloudPublicConfig,
  hostedAppUrlConfig,
  makeCloudCliOAuthConfig,
  makeRelayUrlConfig,
  resolveRelayClientTracingConfig,
} from "./publicConfig.ts";

const provideEnv = (env: Readonly<Record<string, string>>) =>
  Effect.provide(ConfigProvider.layer(ConfigProvider.fromEnv({ env })));

it.effect("rejects an insecure runtime relay URL override", () =>
  makeRelayUrlConfig("https://embedded.example.test").pipe(
    provideEnv({ NABLAENGINE_RELAY_URL: "http://runtime.example.test" }),
    Effect.flip,
  ),
);

it.effect("rejects malformed or insecure hosted app URLs", () =>
  Effect.gen(function* () {
    for (const value of [
      "app.nabla-engine.invalid",
      "http://app.nabla-engine.invalid",
      "https://app.nabla-engine.invalid/nested",
      "https://app.nabla-engine.invalid?alias=true",
    ]) {
      const result = yield* hostedAppUrlConfig.pipe(
        provideEnv({ NABLAENGINE_HOSTED_APP_URL: value }),
        Effect.result,
      );
      assert.isTrue(Result.isFailure(result), value);
    }
  }),
);

it.effect("disables Clerk OAuth config even when runtime env or fallbacks are supplied", () =>
  Effect.gen(function* () {
    assert.isFalse(hasCloudPublicConfig);
    const clerkEnv = {
      NABLAENGINE_CLERK_PUBLISHABLE_KEY: `pk_test_${Buffer.from("clerk.example.test$").toString("base64")}`,
      NABLAENGINE_CLERK_CLI_OAUTH_CLIENT_ID: "oauth_client_runtime",
    };

    const fromDefault = yield* cloudCliOAuthConfig.pipe(provideEnv(clerkEnv), Effect.result);
    assert.isTrue(Result.isFailure(fromDefault));

    const fromFallback = yield* makeCloudCliOAuthConfig({
      clerkPublishableKeyFallback: clerkEnv.NABLAENGINE_CLERK_PUBLISHABLE_KEY,
      clerkCliOAuthClientIdFallback: "oauth_client_embedded",
    }).pipe(provideEnv(clerkEnv), Effect.result);
    assert.isTrue(Result.isFailure(fromFallback));
  }),
);

it("product opt-out disables relay tracing with either built-in or runtime credentials", () => {
  const fallback = {
    tracesUrl: "https://embedded.example.test/v1/traces",
    tracesDataset: "embedded-dataset",
    tracesToken: "embedded-token",
  };
  const env = {
    NABLAENGINE_TELEMETRY_ENABLED: "false",
    NABLAENGINE_OTEL_SDK_DISABLED: "false",
  };

  assert.equal(resolveRelayClientTracingConfig(env, fallback), null);
  assert.equal(
    resolveRelayClientTracingConfig(
      {
        ...env,
        NABLAENGINE_RELAY_CLIENT_OTLP_TRACES_URL: "https://runtime.example.test/v1/traces",
        NABLAENGINE_RELAY_CLIENT_OTLP_TRACES_DATASET: "runtime-dataset",
        NABLAENGINE_RELAY_CLIENT_OTLP_TRACES_TOKEN: "runtime-token",
      },
      fallback,
    ),
    null,
  );
});

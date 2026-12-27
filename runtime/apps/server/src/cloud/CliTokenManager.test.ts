import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import * as ConfigProvider from "effect/ConfigProvider";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as HttpClient from "effect/http/HttpClient";
import * as HttpClientResponse from "effect/http/HttpClientResponse";

import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as ExternalLauncher from "../process/externalLauncher.ts";
import * as CliTokenManager from "./CliTokenManager.ts";

const TEST_ENV = {
  NABLAENGINE_CLERK_PUBLISHABLE_KEY: `pk_test_${Buffer.from("clerk.example.test$").toString("base64")}`,
  NABLAENGINE_CLERK_CLI_OAUTH_CLIENT_ID: "oauth_client_test",
  NABLAENGINE_HOSTED_APP_URL: "https://hosted.example.test",
};

const provideTestEnv = Effect.provide(
  ConfigProvider.layer(ConfigProvider.fromEnv({ env: TEST_ENV })),
);

const expiredStoredToken = new TextEncoder().encode(
  JSON.stringify({ accessToken: "expired", refreshToken: "refresh-token-1", expiresAtEpochMs: 0 }),
);

const provideManager = (
  requests: Array<string>,
  secrets = Layer.mock(ServerSecretStore.ServerSecretStore)({
    get: () => Effect.succeedSome(expiredStoredToken),
  }),
) =>
  Effect.provide(
    CliTokenManager.layer.pipe(
      Layer.provide(
        Layer.mergeAll(
          Layer.succeed(
            HttpClient.HttpClient,
            HttpClient.make((request) =>
              Effect.sync(() => {
                requests.push(request.url);
                return HttpClientResponse.fromWeb(request, new Response("{}", { status: 200 }));
              }),
            ),
          ),
          secrets,
          Layer.mock(ExternalLauncher.ExternalLauncher)({}),
          NodeServices.layer,
          NodeCrypto.layer,
        ),
      ),
      Layer.provideMerge(ConfigProvider.layer(ConfigProvider.fromEnv({ env: TEST_ENV }))),
    ),
  );

it.effect("refuses to refresh expired stored credentials via Clerk OAuth and emits no HTTP requests", () =>
  Effect.gen(function* () {
    const requests: Array<string> = [];
    const error = yield* Effect.gen(function* () {
      const manager = yield* CliTokenManager.CloudCliTokenManager;
      return yield* manager.getExisting.pipe(Effect.flip);
    }).pipe(provideManager(requests));

    assert.instanceOf(error, CliTokenManager.CloudCliCredentialRefreshError);
    assert.deepEqual(requests, []);
  }),
);

it.effect("refuses interactive Clerk OAuth login even when runtime Clerk env vars are set", () =>
  Effect.gen(function* () {
    const requests: Array<string> = [];
    const secrets = Layer.mock(ServerSecretStore.ServerSecretStore)({
      get: () => Effect.succeedNone,
    });
    const error = yield* Effect.gen(function* () {
      const manager = yield* CliTokenManager.CloudCliTokenManager;
      return yield* manager.get.pipe(Effect.flip);
    }).pipe(provideManager(requests, secrets));

    assert.instanceOf(error, CliTokenManager.CloudCliAuthorizationError);
    assert.deepEqual(requests, []);
  }),
);

it.effect("refuses Clerk device authorization login even when runtime Clerk env vars are set", () =>
  Effect.gen(function* () {
    const requests: Array<string> = [];
    const error = yield* CliTokenManager.deviceAuthorizationLogin(() => Effect.void).pipe(
      Effect.provide(
        Layer.mergeAll(
          Layer.succeed(
            HttpClient.HttpClient,
            HttpClient.make((request) =>
              Effect.sync(() => {
                requests.push(request.url);
                return HttpClientResponse.fromWeb(request, new Response("{}", { status: 200 }));
              }),
            ),
          ),
          NodeServices.layer,
          NodeCrypto.layer,
        ),
      ),
      provideTestEnv,
      Effect.flip,
    );

    assert.equal(error._tag, "ConfigError");
    assert.deepEqual(requests, []);
  }),
);

it.effect("still returns empty when no stored credentials exist without touching Clerk OAuth", () =>
  Effect.gen(function* () {
    const requests: Array<string> = [];
    const secrets = Layer.mock(ServerSecretStore.ServerSecretStore)({
      get: () => Effect.succeedNone,
    });
    const existing = yield* Effect.gen(function* () {
      const manager = yield* CliTokenManager.CloudCliTokenManager;
      return yield* manager.getExisting;
    }).pipe(provideManager(requests, secrets));

    assert.isTrue(Option.isNone(existing));
    assert.deepEqual(requests, []);
  }),
);

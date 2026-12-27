import { assert, it } from "@effect/vitest";
import { ProviderInstanceId } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";

import {
  validateAntigravityCallbackUrl,
  validateAntigravityCodeSubmission,
} from "./antigravityCallback.ts";
import { ANTIGRAVITY_CLI_OAUTH_CALLBACK_URI } from "./antigravityAuthSupport.ts";

const instanceId = ProviderInstanceId.make("antigravity-callback-test");
const pending = { redirectUri: "http://127.0.0.1:51234/", state: "owned-state" };

it.effect("accepts the exact owned Google callback and an explicit Google denial", () =>
  Effect.gen(function* () {
    for (const response of ["code=example-code", "error=access_denied"]) {
      const callback = `http://127.0.0.1:51234/?state=owned-state&${response}&iss=https%3A%2F%2Faccounts.google.com`;
      const parsed = yield* validateAntigravityCallbackUrl(instanceId, pending, callback);
      assert.equal(parsed.toString(), callback);
    }
  }),
);

it.effect("rejects different targets, credentials, fragments, and duplicate OAuth fields", () =>
  Effect.gen(function* () {
    const callbacks = [
      "https://127.0.0.1:51234/?state=owned-state&code=x",
      "http://localhost:51234/?state=owned-state&code=x",
      "http://127.0.0.2:51234/?state=owned-state&code=x",
      "http://127.0.0.1:51235/?state=owned-state&code=x",
      "http://127.0.0.1:51234/other?state=owned-state&code=x",
      "http://user:password@127.0.0.1:51234/?state=owned-state&code=x",
      "http://127.0.0.1:51234/?state=owned-state&code=x#fragment",
      "http://127.0.0.1:51234/?state=wrong-state&code=x",
      "http://127.0.0.1:51234/?state=owned-state&state=owned-state&code=x",
      "http://127.0.0.1:51234/?state=owned-state&code=x&code=y",
      "http://127.0.0.1:51234/?state=owned-state&code=x&error=access_denied",
      "http://127.0.0.1:51234/?state=owned-state&error=access_denied&error=other",
      "http://127.0.0.1:51234/?state=owned-state&code=",
      "http://127.0.0.1:51234/?state=owned-state&iss=https%3A%2F%2Faccounts.google.com",
      "http://127.0.0.1:51234/?state=owned-state&code=x&iss=https%3A%2F%2Fexample.com",
      "http://127.0.0.1:51234/?state=owned-state&code=x&iss=https%3A%2F%2Faccounts.google.com&iss=https%3A%2F%2Faccounts.google.com",
    ];
    for (const callback of callbacks) {
      const result = yield* validateAntigravityCallbackUrl(instanceId, pending, callback).pipe(
        Effect.exit,
      );
      assert.isTrue(Exit.isFailure(result), callback);
    }
  }),
);

it.effect("accepts raw authorization codes and matching antigravity.google callback URLs", () =>
  Effect.gen(function* () {
    const cliPending = { redirectUri: ANTIGRAVITY_CLI_OAUTH_CALLBACK_URI, state: "cli-state" };
    assert.equal(
      yield* validateAntigravityCodeSubmission(instanceId, cliPending, "  4/0A-example_code  "),
      "4/0A-example_code",
    );
    const fullUrl =
      "https://antigravity.google/oauth-callback?state=cli-state&code=4%2F0A-example&iss=https%3A%2F%2Faccounts.google.com";
    assert.equal(
      yield* validateAntigravityCodeSubmission(instanceId, cliPending, fullUrl),
      fullUrl,
    );
  }),
);

it.effect("rejects invalid CLI code submissions, mismatched callback URLs, and denials", () =>
  Effect.gen(function* () {
    const cliPending = { redirectUri: ANTIGRAVITY_CLI_OAUTH_CALLBACK_URI, state: "cli-state" };
    for (const bad of [
      "",
      "   ",
      "code\ninjected",
      "code with spaces",
      "http://antigravity.google/oauth-callback?state=cli-state&code=x",
      "https://evil.example/oauth-callback?state=cli-state&code=x",
      "https://antigravity.google/other?state=cli-state&code=x",
      "https://antigravity.google/oauth-callback?state=wrong&code=x",
      "https://antigravity.google/oauth-callback?state=cli-state&error=access_denied",
      "https://antigravity.google/oauth-callback?state=cli-state&code=x&iss=https%3A%2F%2Fevil.example",
      "https://antigravity.google/oauth-callback?state=cli-state&code=x#frag",
    ]) {
      const result = yield* validateAntigravityCodeSubmission(instanceId, cliPending, bad).pipe(
        Effect.exit,
      );
      assert.isTrue(Exit.isFailure(result), bad);
    }
  }),
);

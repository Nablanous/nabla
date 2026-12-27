// @effect-diagnostics nodeBuiltinImport:off - node:http sends the one-shot loopback callback with no proxy, redirect handling, or response logging.
import * as NodeHttp from "node:http";

import { ProviderSetupError, type ProviderInstanceId } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";

import { ANTIGRAVITY_CLI_OAUTH_CALLBACK_URI } from "./antigravityAuthSupport.ts";

export interface AntigravityPendingCallback {
  readonly redirectUri: string;
  readonly state: string;
}

export const validateAntigravityCallbackUrl = Effect.fn("validateAntigravityCallbackUrl")(
  function* (
    instanceId: ProviderInstanceId,
    pending: AntigravityPendingCallback,
    callbackUrl: string,
  ) {
    const invalid = (detail: string) =>
      new ProviderSetupError({ instanceId, operation: "complete", detail });
    if (callbackUrl.length > 16_384) {
      return yield* invalid("The sign-in response URL is too long.");
    }
    const callback = yield* Effect.try({
      try: () => new URL(callbackUrl),
      catch: () => invalid("Paste the complete redirect URL from the Google sign-in page."),
    });
    const expected = new URL(pending.redirectUri);
    if (
      callback.protocol !== "http:" ||
      callback.hostname !== "127.0.0.1" ||
      callback.origin !== expected.origin ||
      callback.pathname !== expected.pathname ||
      callback.username !== "" ||
      callback.password !== "" ||
      callback.hash !== ""
    ) {
      return yield* invalid("This redirect URL does not belong to the current sign-in.");
    }
    const states = callback.searchParams.getAll("state");
    if (states.length !== 1 || states[0] !== pending.state) {
      return yield* invalid("This redirect URL does not belong to the current sign-in.");
    }
    const codes = callback.searchParams.getAll("code");
    const errors = callback.searchParams.getAll("error");
    if (
      !(
        (codes.length === 1 && Boolean(codes[0]) && errors.length === 0) ||
        (errors.length === 1 && Boolean(errors[0]) && codes.length === 0)
      )
    ) {
      return yield* invalid("The redirect URL must contain one Google sign-in response.");
    }
    const issuers = callback.searchParams.getAll("iss");
    if (
      issuers.length > 1 ||
      (issuers.length === 1 && issuers[0] !== "https://accounts.google.com")
    ) {
      return yield* invalid("The redirect URL is not a Google sign-in response.");
    }
    return callback;
  },
);

const RAW_AUTH_CODE_PATTERN = /^[\x21-\x7e]{1,2048}$/;
const CONTROL_OR_WHITESPACE_PATTERN = /[\x00-\x20\x7f\s]/;

/**
 * Validates either a raw Google authorization code or the full
 * `https://antigravity.google/oauth-callback` landing URL pasted into the
 * `agy acp --login` flow. Never logs or returns raw user text in errors.
 */
export const validateAntigravityCodeSubmission = Effect.fn("validateAntigravityCodeSubmission")(
  function* (
    instanceId: ProviderInstanceId,
    pending: AntigravityPendingCallback,
    submitted: string,
  ) {
    const invalid = (detail: string) =>
      new ProviderSetupError({ instanceId, operation: "complete", detail });
    const trimmed = submitted.trim();
    if (trimmed.length === 0) {
      return yield* invalid("Paste the authorization code or landing URL from Google sign-in.");
    }
    if (trimmed.length > 16_384) {
      return yield* invalid("The sign-in response is too long.");
    }
    if (CONTROL_OR_WHITESPACE_PATTERN.test(trimmed)) {
      return yield* invalid("Paste only the authorization code or landing URL without spaces.");
    }
    if (pending.redirectUri !== ANTIGRAVITY_CLI_OAUTH_CALLBACK_URI) {
      return yield* invalid("This sign-in flow does not accept a pasted authorization code.");
    }
    if (trimmed.includes("://")) {
      const callback = yield* Effect.try({
        try: () => new URL(trimmed),
        catch: () => invalid("Paste the authorization code or complete landing URL from Google."),
      });
      const expected = new URL(pending.redirectUri);
      if (
        callback.protocol !== expected.protocol ||
        callback.hostname !== expected.hostname ||
        callback.port !== expected.port ||
        callback.pathname !== expected.pathname ||
        callback.username !== "" ||
        callback.password !== "" ||
        callback.hash !== ""
      ) {
        return yield* invalid("This landing URL does not belong to the current sign-in.");
      }
      const states = callback.searchParams.getAll("state");
      if (states.length !== 1 || states[0] !== pending.state) {
        return yield* invalid("This landing URL does not belong to the current sign-in.");
      }
      const codes = callback.searchParams.getAll("code");
      const errors = callback.searchParams.getAll("error");
      if (errors.length === 1 && Boolean(errors[0]) && codes.length === 0) {
        return yield* invalid(
          /access_denied|denied/i.test(errors[0]!)
            ? "Google sign-in was not approved. Start sign-in again."
            : "Google sign-in failed. Start sign-in again.",
        );
      }
      if (codes.length !== 1 || !codes[0] || errors.length !== 0) {
        return yield* invalid("The landing URL must contain one Google authorization code.");
      }
      const issuers = callback.searchParams.getAll("iss");
      if (
        issuers.length > 1 ||
        (issuers.length === 1 && issuers[0] !== "https://accounts.google.com")
      ) {
        return yield* invalid("The landing URL is not a Google sign-in response.");
      }
      return callback.toString();
    }
    if (!RAW_AUTH_CODE_PATTERN.test(trimmed)) {
      return yield* invalid("Paste the authorization code or complete landing URL from Google.");
    }
    return trimmed;
  },
);

export const forwardAntigravityCallback = (
  instanceId: ProviderInstanceId,
  callback: URL,
): Effect.Effect<void, ProviderSetupError> =>
  Effect.callback<void, ProviderSetupError>((resume) => {
    const failed = () =>
      new ProviderSetupError({
        instanceId,
        operation: "complete",
        detail: "Could not deliver the sign-in response. Start sign-in again.",
      });
    let response: NodeHttp.IncomingMessage | undefined;
    const request = NodeHttp.request(
      {
        protocol: "http:",
        hostname: callback.hostname,
        port: callback.port,
        path: `${callback.pathname}${callback.search}`,
        method: "GET",
        agent: false,
      },
      (incoming) => {
        response = incoming;
        incoming.once("error", () => resume(Effect.fail(failed())));
        incoming.once("end", () => {
          const status = incoming.statusCode ?? 0;
          resume(status >= 200 && status < 300 ? Effect.void : Effect.fail(failed()));
        });
        incoming.resume();
      },
    );
    request.once("error", () => resume(Effect.fail(failed())));
    request.end();
    return Effect.sync(() => {
      request.destroy();
      response?.destroy();
    });
  }).pipe(
    Effect.timeoutOrElse({
      duration: "10 seconds",
      orElse: () =>
        Effect.fail(
          new ProviderSetupError({
            instanceId,
            operation: "complete",
            detail: "The sign-in response timed out. Start sign-in again.",
          }),
        ),
    }),
  );

import {
  EnvironmentAuthInvalidError,
  EnvironmentInternalError,
  EnvironmentScopeRequiredError,
  type AuthBrowserSessionResult,
  type AuthCreatePairingCredentialInput,
  type AuthSessionState,
  type DesktopBridge,
} from "@nabla-engine/contracts";
import { createBrowserHistory } from "@tanstack/react-router";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import { HttpClientError, HttpClientRequest } from "effect/http";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import { installEnvironmentHttpTest } from "../test/environmentHttpTest";
import { __setPrimaryHttpRunnerForTests } from "./lib/runtime";

type TestWindow = {
  location: URL;
  history: {
    state: unknown;
    replaceState: (_data: unknown, _unused: string, url?: string) => void;
  };
  desktopBridge?: DesktopBridge;
};

const LOOPBACK_AUTH = {
  policy: "loopback-browser",
  bootstrapMethods: ["one-time-token"],
  sessionMethods: ["browser-session-cookie"],
  sessionCookieName: "nabla_engine_session",
} as const;

const DESKTOP_AUTH = {
  policy: "desktop-managed-local",
  bootstrapMethods: ["desktop-bootstrap"],
  sessionMethods: ["browser-session-cookie"],
  sessionCookieName: "nabla_engine_session",
} as const;

const SESSION_EXPIRES_AT = DateTime.makeUnsafe("2026-04-05T00:00:00.000Z");
const unauthenticatedSession = (auth: AuthSessionState["auth"]): AuthSessionState => ({
  authenticated: false,
  auth,
});

const authenticatedSession = (auth: AuthSessionState["auth"]): AuthSessionState => ({
  authenticated: true,
  auth,
  sessionMethod: "browser-session-cookie",
  expiresAt: SESSION_EXPIRES_AT,
});

const browserSession = (scopes: AuthBrowserSessionResult["scopes"]): AuthBrowserSessionResult => ({
  authenticated: true,
  scopes,
  sessionMethod: "browser-session-cookie",
  expiresAt: SESSION_EXPIRES_AT,
});

function installTestBrowser(url: string) {
  const testWindow: TestWindow = {
    location: new URL(url),
    history: {
      state: null,
      replaceState: (data, _unused, nextUrl) => {
        testWindow.history.state = data;
        if (nextUrl !== undefined) {
          testWindow.location = new URL(nextUrl, testWindow.location.href);
        }
      },
    },
  };

  vi.stubGlobal("window", testWindow);
  vi.stubGlobal("document", { title: "Nabla" });

  return testWindow;
}

function sequence<A>(...values: ReadonlyArray<A>) {
  let index = 0;
  return () => values[Math.min(index++, values.length - 1)]!;
}

function createSignal() {
  let resolve = () => {};
  const promise = new Promise<void>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

let disposeHttpTest: (() => Promise<void>) | undefined;

async function installAuthApi(input: {
  readonly session?: () => AuthSessionState;
  readonly browserSession?: (
    credential: string,
  ) => Effect.Effect<AuthBrowserSessionResult, EnvironmentAuthInvalidError>;
  readonly pairingCredential?: (payload: AuthCreatePairingCredentialInput) => Effect.Effect<{
    readonly id: string;
    readonly credential: string;
    readonly label?: string;
    readonly expiresAt: DateTime.Utc;
  }>;
}) {
  const testApi = await installEnvironmentHttpTest({
    ...(input.session ? { session: () => Effect.succeed(input.session!()) } : {}),
    ...(input.browserSession
      ? { browserSession: (payload) => input.browserSession!(payload.credential) }
      : {}),
    ...(input.pairingCredential
      ? { pairingCredential: (payload) => input.pairingCredential!(payload) }
      : {}),
  });
  disposeHttpTest = testApi.dispose;
  return testApi;
}

describe("resolveInitialServerAuthGateState", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    installTestBrowser("http://localhost/");
  });

  afterEach(async () => {
    await disposeHttpTest?.();
    disposeHttpTest = undefined;
    const { __resetServerAuthBootstrapForTests } = await import("./environments/primary");
    __resetServerAuthBootstrapForTests();
    __setPrimaryHttpRunnerForTests();
    vi.unstubAllEnvs();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("reuses an in-flight silent bootstrap attempt", async () => {
    const nextSession = sequence(
      unauthenticatedSession(DESKTOP_AUTH),
      authenticatedSession(DESKTOP_AUTH),
    );
    const testApi = await installAuthApi({
      session: nextSession,
      browserSession: () => Effect.succeed(browserSession(["orchestration:read", "access:write"])),
    });

    const testWindow = installTestBrowser("http://localhost/");
    testWindow.desktopBridge = {
      getLocalEnvironmentBootstraps: () => [
        {
          id: "primary",
          label: "Windows",
          httpBaseUrl: "http://localhost:3773",
          wsBaseUrl: "ws://localhost:3773",
          bootstrapToken: "desktop-bootstrap-token",
        },
      ],
    } as unknown as DesktopBridge;

    const { resolveInitialServerAuthGateState } = await import("./environments/primary");

    await Promise.all([resolveInitialServerAuthGateState(), resolveInitialServerAuthGateState()]);

    expect(testApi.calls.session).toBe(2);
    expect(testApi.calls.browserSession).toEqual([{ credential: "desktop-bootstrap-token" }]);
  });

  it("retries the desktop bootstrap while the backend is still unreachable", async () => {
    const nextSession = sequence(
      unauthenticatedSession(DESKTOP_AUTH),
      authenticatedSession(DESKTOP_AUTH),
    );
    const testApi = await installAuthApi({
      session: nextSession,
      browserSession: () => Effect.succeed(browserSession(["orchestration:read", "access:write"])),
    });
    // What FetchHttpClient yields when nothing listens on the backend port.
    const connectionRefused = new HttpClientError.HttpClientError({
      reason: new HttpClientError.TransportError({
        request: HttpClientRequest.get("http://localhost:3773/api/auth/session"),
        cause: new TypeError("Failed to fetch"),
      }),
    });
    let unreachableAttempts = 1;
    __setPrimaryHttpRunnerForTests((effect) => {
      if (unreachableAttempts > 0) {
        unreachableAttempts -= 1;
        return Promise.reject(connectionRefused);
      }
      return testApi.run(effect);
    });

    const testWindow = installTestBrowser("http://localhost/");
    testWindow.desktopBridge = {
      getLocalEnvironmentBootstraps: () => [
        {
          id: "primary",
          label: "Local",
          httpBaseUrl: "http://localhost:3773",
          wsBaseUrl: "ws://localhost:3773",
          bootstrapToken: "desktop-bootstrap-token",
        },
      ],
    } as unknown as DesktopBridge;

    const { resolveInitialServerAuthGateState } = await import("./environments/primary");

    vi.useFakeTimers({ toFake: ["setTimeout", "Date"] });
    await Promise.all([
      expect(resolveInitialServerAuthGateState()).resolves.toEqual({ status: "authenticated" }),
      vi.advanceTimersByTimeAsync(1_000),
    ]);
    expect(testApi.calls.browserSession).toEqual([{ credential: "desktop-bootstrap-token" }]);
  });

  it("takes a pairing token from the location hash and strips it immediately", async () => {
    const testWindow = installTestBrowser("http://localhost/#token=pairing-token");
    const { takePairingTokenFromUrl } = await import("./environments/primary");

    expect(takePairingTokenFromUrl()).toBe("pairing-token");
    expect(testWindow.location.hash).toBe("");
    expect(testWindow.location.searchParams.get("token")).toBeNull();
  });

  it.each([
    { suffix: "#token=replacement-token", cached: false },
    { suffix: "#token=replacement-token", cached: true },
    { suffix: "?token=replacement-token", cached: true },
    { suffix: "/#token=replacement-token", cached: true },
  ])(
    "re-pairs an authenticated browser with $suffix when cached=$cached",
    async ({ suffix, cached }) => {
      let scopes: AuthBrowserSessionResult["scopes"] = ["orchestration:read"];
      const testApi = await installAuthApi({
        session: () => ({ ...authenticatedSession(LOOPBACK_AUTH), scopes }),
        browserSession: () =>
          Effect.sync(() => {
            scopes = ["orchestration:read", "orchestration:operate"];
            return browserSession(scopes);
          }),
      });
      const testWindow = installTestBrowser("http://localhost/");
      const {
        resolveInitialServerAuthGateState,
        submitServerAuthCredential,
        takePairingTokenFromUrl,
      } = await import("./environments/primary");
      const { fetchSessionState } = await import("./environments/primary/auth");

      if (cached) {
        await expect(resolveInitialServerAuthGateState()).resolves.toEqual({
          status: "authenticated",
        });
      }

      testWindow.location = new URL(`http://localhost/pair${suffix}`);
      await expect(resolveInitialServerAuthGateState()).resolves.toEqual({
        status: "requires-auth",
        auth: LOOPBACK_AUTH,
      });
      expect(testApi.calls.browserSession).toEqual([]);

      const token = takePairingTokenFromUrl();
      expect(token).toBe("replacement-token");
      await submitServerAuthCredential(token!);

      expect(testApi.calls.browserSession).toEqual([{ credential: "replacement-token" }]);
      await expect(fetchSessionState()).resolves.toMatchObject({
        authenticated: true,
        scopes: ["orchestration:read", "orchestration:operate"],
      });
      await expect(resolveInitialServerAuthGateState()).resolves.toEqual({
        status: "authenticated",
      });
    },
  );

  it.each([false, true])(
    "keeps rejected replacement pairing open when cached=%s",
    async (cached) => {
      const existingSession = {
        ...authenticatedSession(LOOPBACK_AUTH),
        scopes: ["orchestration:read"] as const,
      };
      const exchangeStarted = createSignal();
      const finishExchange = createSignal();
      const testApi = await installAuthApi({
        session: () => existingSession,
        browserSession: () =>
          Effect.gen(function* () {
            exchangeStarted.resolve();
            yield* Effect.promise(() => finishExchange.promise);
            return yield* new EnvironmentAuthInvalidError({
              code: "auth_invalid",
              reason: "invalid_credential",
              traceId: "trace-invalid-replacement",
            });
          }),
      });
      const testWindow = installTestBrowser("http://localhost/");
      const {
        resolveInitialServerAuthGateState,
        submitServerAuthCredential,
        takePairingTokenFromUrl,
      } = await import("./environments/primary");
      const { fetchSessionState } = await import("./environments/primary/auth");
      if (cached) {
        await resolveInitialServerAuthGateState();
      }
      testWindow.location = new URL("http://localhost/pair#token=invalid-replacement");
      const history = createBrowserHistory({
        window: {
          get location() {
            return testWindow.location;
          },
          history: testWindow.history,
          addEventListener() {},
          removeEventListener() {},
        },
      });
      const gateLoads: Array<ReturnType<typeof resolveInitialServerAuthGateState>> = [];
      const unsubscribe = history.subscribe(() => {
        gateLoads.push(resolveInitialServerAuthGateState());
      });
      try {
        const requiresAuth = { status: "requires-auth", auth: LOOPBACK_AUTH };
        await expect(resolveInitialServerAuthGateState()).resolves.toEqual(requiresAuth);

        // Token removal synchronously reloads the TanStack auth gate via replaceState.
        const pairingHistoryState = history.location.state;
        const token = takePairingTokenFromUrl();
        expect(history.location.state).toEqual(pairingHistoryState);
        expect(gateLoads).toHaveLength(1);
        await expect(gateLoads[0]).resolves.toEqual(requiresAuth);
        const rejected = expect(submitServerAuthCredential(token!)).rejects.toMatchObject({
          _tag: "PrimaryEnvironmentPairingCredentialRejectedError",
          message: "Invalid pairing token. Check the token and try again.",
        });
        await exchangeStarted.promise;
        await expect(resolveInitialServerAuthGateState()).resolves.toEqual(requiresAuth);
        finishExchange.resolve();
        await rejected;
        await expect(resolveInitialServerAuthGateState()).resolves.toEqual(requiresAuth);
        expect(testApi.calls.browserSession).toEqual([{ credential: "invalid-replacement" }]);
        await expect(fetchSessionState()).resolves.toEqual(existingSession);

        testWindow.history.replaceState({}, "", "/");
        await expect(gateLoads[1]).resolves.toEqual({ status: "authenticated" });
        testWindow.history.replaceState({}, "", "/pair");
        await expect(gateLoads[2]).resolves.toEqual({ status: "authenticated" });
      } finally {
        finishExchange.resolve();
        unsubscribe();
        history.destroy();
      }
    },
  );

  it("makes later callers wait for a URL token that arrives during bootstrap", async () => {
    let releaseExchange!: () => void;
    const exchangeRelease = new Promise<void>((resolve) => {
      releaseExchange = resolve;
    });
    let markExchangeStarted!: () => void;
    const exchangeStarted = new Promise<void>((resolve) => {
      markExchangeStarted = resolve;
    });
    const nextSession = sequence(
      authenticatedSession(LOOPBACK_AUTH),
      authenticatedSession(LOOPBACK_AUTH),
    );
    const testApi = await installAuthApi({
      session: nextSession,
      browserSession: () => {
        markExchangeStarted();
        return Effect.promise(() => exchangeRelease).pipe(
          Effect.andThen(
            Effect.fail(
              new EnvironmentAuthInvalidError({
                code: "auth_invalid",
                reason: "invalid_credential",
                traceId: "trace-rejected-queued-credential",
              }),
            ),
          ),
        );
      },
    });
    const testWindow = installTestBrowser("http://localhost/");
    const { resolveInitialServerAuthGateState } = await import("./environments/primary");

    const initialBootstrap = resolveInitialServerAuthGateState();
    testWindow.location = new URL("http://localhost/#token=reusable-token");
    const explicitPairing = resolveInitialServerAuthGateState();
    const laterCaller = resolveInitialServerAuthGateState();
    let laterCallerSettled = false;
    void laterCaller.then(() => {
      laterCallerSettled = true;
    });

    try {
      await expect(initialBootstrap).resolves.toEqual({ status: "authenticated" });
      await exchangeStarted;
      expect(laterCallerSettled).toBe(false);
    } finally {
      releaseExchange();
    }

    const rejectedState = {
      status: "requires-auth",
      auth: LOOPBACK_AUTH,
      errorMessage: "Invalid pairing token. Check the token and try again.",
    } as const;
    await expect(explicitPairing).resolves.toEqual(rejectedState);
    await expect(laterCaller).resolves.toEqual(rejectedState);
    expect(testApi.calls.browserSession).toEqual([{ credential: "reusable-token" }]);
    expect(testApi.calls.session).toBe(2);
  });

  it("reports a rejected URL token without caching false success", async () => {
    const cause = new EnvironmentAuthInvalidError({
      code: "auth_invalid",
      reason: "invalid_credential",
      traceId: "trace-invalid-url-credential",
    });
    const nextSession = sequence(
      authenticatedSession(LOOPBACK_AUTH),
      unauthenticatedSession(LOOPBACK_AUTH),
    );
    const testApi = await installAuthApi({
      session: nextSession,
      browserSession: () => Effect.fail(cause),
    });
    installTestBrowser("http://localhost/#token=rejected-token");
    const { resolveInitialServerAuthGateState } = await import("./environments/primary");

    await expect(resolveInitialServerAuthGateState()).resolves.toEqual({
      status: "requires-auth",
      auth: LOOPBACK_AUTH,
      errorMessage: "Invalid pairing token. Check the token and try again.",
    });
    await expect(resolveInitialServerAuthGateState()).resolves.toEqual({
      status: "requires-auth",
      auth: LOOPBACK_AUTH,
    });
    expect(testApi.calls.browserSession).toEqual([{ credential: "rejected-token" }]);
  });

  it("keeps raw HTTP and operation error text out of errorMessage on server failure", async () => {
    const testApi = await installAuthApi({
      session: () => unauthenticatedSession(LOOPBACK_AUTH),
    });
    let calls = 0;
    __setPrimaryHttpRunnerForTests((effect) => {
      calls += 1;
      if (calls === 2) {
        return Promise.reject(
          new EnvironmentInternalError({
            code: "internal_error",
            reason: "bootstrap_validation_failed",
            traceId: "trace-bootstrap-500",
          }),
        );
      }
      return testApi.run(effect);
    });
    installTestBrowser("http://localhost/#token=server-error-token");
    const { PAIRING_ERROR_MESSAGES, resolveInitialServerAuthGateState } =
      await import("./environments/primary");

    const gate = await resolveInitialServerAuthGateState();
    expect(gate).toEqual({
      status: "requires-auth",
      auth: LOOPBACK_AUTH,
      errorMessage: PAIRING_ERROR_MESSAGES.requestFailed,
      errorDetail:
        "Primary environment request failed during exchange-bootstrap-credential (HTTP 500).",
    });
    if (gate.status === "requires-auth") {
      expect(gate.errorMessage).not.toContain("exchange-bootstrap-credential");
      expect(gate.errorMessage).not.toContain("HTTP 500");
      expect(gate.errorMessage).not.toContain("trace-bootstrap-500");
    }
  });

  it("maps forbidden pairing errors to human copy and folds raw text into errorDetail", async () => {
    const testApi = await installAuthApi({
      session: () => unauthenticatedSession(LOOPBACK_AUTH),
    });
    let calls = 0;
    __setPrimaryHttpRunnerForTests((effect) => {
      calls += 1;
      if (calls === 2) {
        return Promise.reject(
          new EnvironmentScopeRequiredError({
            code: "insufficient_scope",
            requiredScope: "access:write",
            traceId: "trace-bootstrap-403",
          }),
        );
      }
      return testApi.run(effect);
    });
    installTestBrowser("http://localhost/#token=forbidden-token");
    const { PAIRING_ERROR_MESSAGES, resolveInitialServerAuthGateState } =
      await import("./environments/primary");

    const gate = await resolveInitialServerAuthGateState();
    expect(gate).toEqual({
      status: "requires-auth",
      auth: LOOPBACK_AUTH,
      errorMessage: PAIRING_ERROR_MESSAGES.credentialForbidden,
      errorDetail:
        "Primary environment request failed during exchange-bootstrap-credential (HTTP 403).",
    });
    if (gate.status === "requires-auth") {
      expect(gate.errorMessage).not.toContain("HTTP 403");
      expect(gate.errorMessage).not.toContain("exchange-bootstrap-credential");
    }
  });

  it("maps session-establish timeouts without exposing bootstrap jargon on the main line", async () => {
    await installAuthApi({
      session: () => unauthenticatedSession(LOOPBACK_AUTH),
      browserSession: () => Effect.succeed(browserSession(["orchestration:read"])),
    });
    installTestBrowser("http://localhost/#token=slow-cookie-token");
    const { PAIRING_ERROR_MESSAGES, resolveInitialServerAuthGateState } =
      await import("./environments/primary");

    vi.useFakeTimers({ toFake: ["setTimeout", "Date"] });
    const pendingGate = resolveInitialServerAuthGateState();
    await vi.advanceTimersByTimeAsync(2_500);
    const gate = await pendingGate;

    expect(gate).toEqual({
      status: "requires-auth",
      auth: LOOPBACK_AUTH,
      errorMessage: PAIRING_ERROR_MESSAGES.timeout,
      errorDetail: "Timed out waiting for authenticated session after bootstrap.",
    });
    if (gate.status === "requires-auth") {
      expect(gate.errorMessage?.toLowerCase()).not.toContain("bootstrap");
    }
  });
});

describe("describePrimaryAuthError", () => {
  it("never lets exception messages, RPC/auth error bodies, or stack strings reach message", async () => {
    const {
      describePrimaryAuthError,
      PAIRING_ERROR_MESSAGES,
      PrimaryEnvironmentPairingCredentialRejectedError,
      PrimaryEnvironmentRequestError,
    } = await import("./environments/primary");
    const {
      PrimaryEnvironmentAuthSessionTimeoutError,
      PrimaryEnvironmentPairingCredentialRequiredError,
    } = await import("./environments/primary/auth");

    const allowedMessages = new Set<string>(Object.values(PAIRING_ERROR_MESSAGES));
    const rawInputs: ReadonlyArray<{ readonly error: unknown; readonly rawMarker: string }> = [
      {
        error: new PrimaryEnvironmentRequestError({
          operation: "exchange-bootstrap-credential",
          status: 500,
          cause: new Error("ECONNRESET"),
        }),
        rawMarker: "exchange-bootstrap-credential",
      },
      {
        error: new PrimaryEnvironmentRequestError({
          operation: "fetch-session-state",
          status: 500,
          cause: new HttpClientError.HttpClientError({
            reason: new HttpClientError.TransportError({
              request: HttpClientRequest.get("http://localhost:3773/api/auth/session"),
              cause: new TypeError("Failed to fetch"),
            }),
          }),
        }),
        rawMarker: "fetch-session-state",
      },
      {
        error: new PrimaryEnvironmentAuthSessionTimeoutError({
          timeoutMs: 2_000,
          elapsedMs: 2_010,
        }),
        rawMarker: "bootstrap",
      },
      {
        error: new Error("TypeError: Cannot read properties of undefined (reading 'credential')"),
        rawMarker: "Cannot read properties",
      },
      {
        error: new Error('{"code":"auth_invalid","reason":"jwt_bad_sig","traceId":"tr-99"}'),
        rawMarker: "jwt_bad_sig",
      },
      {
        error: {
          code: "auth_invalid",
          reason: "token_expired",
          traceId: "tr-obj-42",
          token: "secret-should-never-appear",
        },
        rawMarker: "token_expired",
      },
      {
        error:
          "Error: RPC failure\n    at exchangeBootstrapCredential (auth.ts:224:11)\n    at bootstrap (auth.ts:332:5)",
        rawMarker: "at exchangeBootstrapCredential",
      },
      {
        error: new TypeError("Failed to fetch http://127.0.0.1:43773/pair#token=TOPSECRET"),
        rawMarker: "Failed to fetch",
      },
    ];

    for (const { error, rawMarker } of rawInputs) {
      const presentation = describePrimaryAuthError(error);
      expect(allowedMessages.has(presentation.message)).toBe(true);
      expect(presentation.message).not.toContain(rawMarker);
      expect(presentation.message).not.toContain("TOPSECRET");
      expect(presentation.message).not.toContain("secret-should-never-appear");
      expect(presentation.detail).toBeTruthy();
      expect(presentation.detail).not.toContain("TOPSECRET");
      expect(presentation.detail).not.toContain("secret-should-never-appear");
    }

    expect(
      describePrimaryAuthError(
        new PrimaryEnvironmentPairingCredentialRejectedError({ providedLength: 8, cause: null }),
      ),
    ).toEqual({ message: PAIRING_ERROR_MESSAGES.credentialRejected });
    expect(
      describePrimaryAuthError(
        new PrimaryEnvironmentPairingCredentialRequiredError({ providedLength: 0 }),
      ),
    ).toEqual({ message: PAIRING_ERROR_MESSAGES.credentialRequired });
  });
});

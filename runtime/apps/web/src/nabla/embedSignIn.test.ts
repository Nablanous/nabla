import type { AuthSessionState } from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import { expect, it, vi } from "vite-plus/test";

import { installEnvironmentHttpTest } from "../../test/environmentHttpTest";

const AUTH = {
  policy: "loopback-browser",
  bootstrapMethods: ["one-time-token"],
  sessionMethods: ["browser-session-cookie"],
  sessionCookieName: "nabla_engine_session",
} as const;
const EXPIRES_AT = DateTime.makeUnsafe("2026-11-16T12:00:00.000Z");

function installTestBrowser(url: string) {
  const testWindow = {
    location: new URL(url),
    history: {
      state: null as unknown,
      replaceState: (data: unknown, _unused: string, nextUrl?: string) => {
        testWindow.history.state = data;
        if (nextUrl !== undefined) testWindow.location = new URL(nextUrl, testWindow.location.href);
      },
    },
  };
  vi.stubGlobal("window", testWindow);
  vi.stubGlobal("document", { title: "Nabla" });
  return testWindow;
}

// The engine's embed ticket is `/#token=<credential>`; Nabla's Chat tab opens it in an iframe.
it("signs the Chat tab in from the embed ticket path and strips the credential", async () => {
  const testWindow = installTestBrowser("http://127.0.0.1:43733/#token=embed-credential");
  const sessions: Array<AuthSessionState> = [
    { authenticated: false, auth: AUTH },
    {
      authenticated: true,
      auth: AUTH,
      sessionMethod: "browser-session-cookie",
      expiresAt: EXPIRES_AT,
    },
  ];
  const testApi = await installEnvironmentHttpTest({
    session: () => Effect.succeed(sessions.length > 1 ? sessions.shift()! : sessions[0]!),
    browserSession: () =>
      Effect.succeed({
        authenticated: true,
        scopes: ["orchestration:read", "orchestration:operate"],
        sessionMethod: "browser-session-cookie",
        expiresAt: EXPIRES_AT,
      }),
  });
  const { __resetServerAuthBootstrapForTests, resolveInitialServerAuthGateState } =
    await import("../environments/primary");

  try {
    await expect(resolveInitialServerAuthGateState()).resolves.toEqual({
      status: "authenticated",
    });
    expect(testApi.calls.browserSession).toEqual([{ credential: "embed-credential" }]);
    expect(testWindow.location.href).toBe("http://127.0.0.1:43733/");
  } finally {
    __resetServerAuthBootstrapForTests();
    await testApi.dispose();
    vi.unstubAllGlobals();
  }
});

it("signs in from an embed ticket under /api/runtime/ and preserves the base path when stripping the token", async () => {
  vi.stubEnv("BASE_URL", "/api/runtime/");
  const testWindow = installTestBrowser(
    "http://127.0.0.1:5173/api/runtime/#token=mounted-embed-credential",
  );
  const sessions: Array<AuthSessionState> = [
    { authenticated: false, auth: AUTH },
    {
      authenticated: true,
      auth: AUTH,
      sessionMethod: "browser-session-cookie",
      expiresAt: EXPIRES_AT,
    },
  ];
  const testApi = await installEnvironmentHttpTest({
    session: () => Effect.succeed(sessions.length > 1 ? sessions.shift()! : sessions[0]!),
    browserSession: () =>
      Effect.succeed({
        authenticated: true,
        scopes: ["orchestration:read", "orchestration:operate"],
        sessionMethod: "browser-session-cookie",
        expiresAt: EXPIRES_AT,
      }),
  });
  const { __resetServerAuthBootstrapForTests, resolveInitialServerAuthGateState } =
    await import("../environments/primary");

  try {
    await expect(resolveInitialServerAuthGateState()).resolves.toEqual({
      status: "authenticated",
    });
    expect(testApi.calls.browserSession).toEqual([{ credential: "mounted-embed-credential" }]);
    expect(testWindow.location.href).toBe("http://127.0.0.1:5173/api/runtime/");
  } finally {
    __resetServerAuthBootstrapForTests();
    await testApi.dispose();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  }
});

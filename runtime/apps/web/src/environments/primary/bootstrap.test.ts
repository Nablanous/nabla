import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import { readPrimaryEnvironmentTarget, resolvePrimaryEnvironmentHttpUrl } from ".";

function installTestBrowser(url: string) {
  vi.stubGlobal("window", {
    location: new URL(url),
    history: {
      replaceState: vi.fn(),
    },
  });
}

describe("environmentBootstrap", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    installTestBrowser("http://localhost/");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("uses https descriptor urls when the primary environment uses wss", () => {
    vi.stubEnv("VITE_HTTP_URL", "https://remote.example.com");
    vi.stubEnv("VITE_WS_URL", "wss://remote.example.com");

    expect(resolvePrimaryEnvironmentHttpUrl("/.well-known/nabla-engine/environment")).toBe(
      "https://remote.example.com/.well-known/nabla-engine/environment",
    );
  });

  it("keeps an uppercase wss scheme secure when deriving the http url", () => {
    vi.stubEnv("VITE_WS_URL", "WSS://remote.example.com");

    expect(readPrimaryEnvironmentTarget()?.target).toEqual({
      httpBaseUrl: "https://remote.example.com/",
      wsBaseUrl: "wss://remote.example.com/",
    });
  });

  it("keeps an uppercase https scheme secure when deriving the websocket url", () => {
    vi.stubEnv("VITE_HTTP_URL", "HTTPS://remote.example.com");

    expect(readPrimaryEnvironmentTarget()?.target).toEqual({
      httpBaseUrl: "https://remote.example.com/",
      wsBaseUrl: "wss://remote.example.com/",
    });
  });

  it("uses the vite proxy for desktop-managed loopback descriptor requests during local dev", () => {
    vi.stubEnv("VITE_DEV_SERVER_URL", "http://127.0.0.1:5733");
    vi.stubGlobal("window", {
      location: new URL("http://127.0.0.1:5733/"),
      history: {
        replaceState: vi.fn(),
      },
      desktopBridge: {
        getLocalEnvironmentEnabled: () => true,
        getLocalEnvironmentBootstraps: () => [
          {
            id: "primary",
            label: "Windows",
            httpBaseUrl: "http://127.0.0.1:3773",
            wsBaseUrl: "ws://127.0.0.1:3773",
            bootstrapToken: "desktop-bootstrap-token",
          },
        ],
      },
    });

    expect(resolvePrimaryEnvironmentHttpUrl("/.well-known/nabla-engine/environment")).toBe(
      "http://127.0.0.1:5733/.well-known/nabla-engine/environment",
    );
  });

  it("resolves window-origin primary target and HTTP URLs at root /", () => {
    vi.stubEnv("BASE_URL", "/");
    installTestBrowser("https://app.example.com/settings/general");

    expect(readPrimaryEnvironmentTarget()).toEqual({
      source: "window-origin",
      target: {
        httpBaseUrl: "https://app.example.com/",
        wsBaseUrl: "wss://app.example.com/",
      },
    });
    expect(resolvePrimaryEnvironmentHttpUrl("/")).toBe("https://app.example.com/");
    expect(resolvePrimaryEnvironmentHttpUrl("/api/auth/session")).toBe(
      "https://app.example.com/api/auth/session",
    );
  });

  it("attaches non-root runtime base path to window-origin target and HTTP URLs", () => {
    vi.stubEnv("BASE_URL", "/api/runtime/");
    installTestBrowser("https://app.example.com/api/runtime/nabla/settings/chat");

    expect(readPrimaryEnvironmentTarget()).toEqual({
      source: "window-origin",
      target: {
        httpBaseUrl: "https://app.example.com/api/runtime",
        wsBaseUrl: "wss://app.example.com/api/runtime/ws",
      },
    });
    expect(resolvePrimaryEnvironmentHttpUrl("/")).toBe("https://app.example.com/api/runtime/");
    expect(resolvePrimaryEnvironmentHttpUrl("/.well-known/nabla-engine/environment")).toBe(
      "https://app.example.com/api/runtime/.well-known/nabla-engine/environment",
    );
    expect(resolvePrimaryEnvironmentHttpUrl("/api/auth/session", { check: "1" })).toBe(
      "https://app.example.com/api/runtime/api/auth/session?check=1",
    );
  });

  it("preserves non-root base pathnames on configured primary targets", () => {
    vi.stubEnv("VITE_HTTP_URL", "https://remote.example.com/api/runtime/");

    expect(readPrimaryEnvironmentTarget()?.target).toEqual({
      httpBaseUrl: "https://remote.example.com/api/runtime",
      wsBaseUrl: "wss://remote.example.com/api/runtime/ws",
    });
    expect(resolvePrimaryEnvironmentHttpUrl("/api/observability/v1/traces")).toBe(
      "https://remote.example.com/api/runtime/api/observability/v1/traces",
    );
  });

  it("excludes explicit WebSocket upgrade paths when deriving HTTP base URL from VITE_WS_URL only", () => {
    vi.stubEnv("BASE_URL", "/");
    vi.stubEnv("VITE_WS_URL", "wss://engine.example.invalid/ws");

    expect(readPrimaryEnvironmentTarget()?.target).toEqual({
      httpBaseUrl: "https://engine.example.invalid/",
      wsBaseUrl: "wss://engine.example.invalid/ws",
    });
    expect(resolvePrimaryEnvironmentHttpUrl("/api/auth/session")).toBe(
      "https://engine.example.invalid/api/auth/session",
    );

    vi.stubEnv("VITE_WS_URL", "wss://engine.example.invalid/socket");
    expect(readPrimaryEnvironmentTarget()?.target).toEqual({
      httpBaseUrl: "https://engine.example.invalid/",
      wsBaseUrl: "wss://engine.example.invalid/socket",
    });
    expect(resolvePrimaryEnvironmentHttpUrl("/api/auth/session")).toBe(
      "https://engine.example.invalid/api/auth/session",
    );

    vi.stubEnv("VITE_WS_URL", "wss://engine.example.invalid/api/runtime/ws");
    expect(readPrimaryEnvironmentTarget()?.target).toEqual({
      httpBaseUrl: "https://engine.example.invalid/api/runtime",
      wsBaseUrl: "wss://engine.example.invalid/api/runtime/ws",
    });
    expect(resolvePrimaryEnvironmentHttpUrl("/api/auth/session")).toBe(
      "https://engine.example.invalid/api/runtime/api/auth/session",
    );

    vi.stubEnv("BASE_URL", "/api/runtime/");
    vi.stubEnv("VITE_WS_URL", "wss://engine.example.invalid/api/runtime/socket");
    expect(readPrimaryEnvironmentTarget()?.target).toEqual({
      httpBaseUrl: "https://engine.example.invalid/api/runtime",
      wsBaseUrl: "wss://engine.example.invalid/api/runtime/socket",
    });

    vi.stubEnv("BASE_URL", "/");
    vi.stubEnv("VITE_HTTP_URL", "https://engine.example.invalid/socket");
    vi.stubEnv("VITE_WS_URL", "wss://engine.example.invalid/socket");
    expect(readPrimaryEnvironmentTarget()?.target).toEqual({
      httpBaseUrl: "https://engine.example.invalid/socket",
      wsBaseUrl: "wss://engine.example.invalid/socket",
    });
    expect(resolvePrimaryEnvironmentHttpUrl("/api/auth/session")).toBe(
      "https://engine.example.invalid/socket/api/auth/session",
    );

    vi.stubEnv("VITE_WS_URL", "wss://engine.example.invalid/socket/");
    expect(readPrimaryEnvironmentTarget()?.target).toEqual({
      httpBaseUrl: "https://engine.example.invalid/socket",
      wsBaseUrl: "wss://engine.example.invalid/socket/",
    });
  });
});

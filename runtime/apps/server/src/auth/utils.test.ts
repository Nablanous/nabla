import { describe, expect, it } from "vite-plus/test";

import {
  deriveAuthClientMetadata,
  LEGACY_SESSION_COOKIE_NAME,
  receivedLegacySessionCookieNames,
  resolveLegacySessionCookieName,
  resolveSessionCookieName,
} from "./utils.ts";

describe("deriveAuthClientMetadata", () => {
  it("labels Electron user agents as Electron instead of Chrome", () => {
    const metadata = deriveAuthClientMetadata({
      request: {
        headers: {
          "user-agent":
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) nabla-engine/0.0.15 Chrome/136.0.7103.93 Electron/36.3.2 Safari/537.36",
        },
        source: {
          remoteAddress: "::ffff:127.0.0.1",
        },
      } as never,
    });

    expect(metadata).toMatchObject({
      browser: "Electron",
      deviceType: "desktop",
      ipAddress: "127.0.0.1",
      os: "macOS",
    });
  });

  it("records the forwarded client address of a request proxied by Tailscale Serve", () => {
    const metadata = deriveAuthClientMetadata({
      request: {
        headers: {
          "x-forwarded-for": "100.64.0.2",
          "x-forwarded-host": "host-a.tailnet-name.ts.net",
          "x-forwarded-proto": "https",
        },
        source: { remoteAddress: "127.0.0.1" },
      } as never,
    });

    expect(metadata.ipAddress).toBe("100.64.0.2");

    const direct = deriveAuthClientMetadata({
      request: {
        headers: { "x-forwarded-for": "100.64.0.2" },
        source: { remoteAddress: "192.168.1.20" },
      } as never,
    });
    expect(direct.ipAddress).toBe("192.168.1.20");
  });

  it.each([
    [
      "Edge on Android",
      "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Mobile Safari/537.36 EdgA/129.0.0.0",
      "Edge",
    ],
    [
      "Edge on iOS",
      "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 EdgiOS/129.0.2792.84 Mobile/15E148 Safari/605.1.15",
      "Edge",
    ],
    [
      "Firefox on iOS",
      "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) FxiOS/131.0 Mobile/15E148 Safari/605.1.15",
      "Firefox",
    ],
    [
      "Opera on iOS",
      "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 OPiOS/5.0.0 Mobile/15E148 Safari/605.1.15",
      "Opera",
    ],
  ])("labels %s by its own browser token", (_name, userAgent, browser) => {
    const metadata = deriveAuthClientMetadata({
      request: { headers: { "user-agent": userAgent }, source: {} } as never,
    });

    expect(metadata.browser).toBe(browser);
  });

  it("applies client-presented display identity without replacing transport metadata", () => {
    const metadata = deriveAuthClientMetadata({
      request: {
        headers: {
          "user-agent":
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/136.0.7103.93 Electron/36.3.2 Safari/537.36",
        },
        source: {
          remoteAddress: "::ffff:192.168.213.72",
        },
      } as never,
      presented: {
        label: "Nabla Mobile",
        deviceType: "mobile",
        os: "iOS",
      },
    });

    expect(metadata).toMatchObject({
      label: "Nabla Mobile",
      browser: "Electron",
      deviceType: "mobile",
      ipAddress: "192.168.213.72",
      os: "iOS",
    });
    expect(metadata.userAgent).toContain("Electron/36.3.2");
  });
});

describe("session cookie isolation", () => {
  it("isolates loopback web servers by port and server state", () => {
    const first = resolveSessionCookieName({
      mode: "web",
      port: 5775,
      host: "127.0.0.1",
      instanceKey: "/tmp/nabla-engine-agent-one",
      environmentId: "environment-one",
      development: true,
    });
    const second = resolveSessionCookieName({
      mode: "web",
      port: 5775,
      host: "127.0.0.1",
      instanceKey: "/tmp/nabla-engine-agent-two",
      environmentId: "environment-two",
      development: true,
    });

    expect(first).toMatch(/^nabla_engine_session_5775_[a-f0-9]{12}$/);
    expect(second).toMatch(/^nabla_engine_session_5775_[a-f0-9]{12}$/);
    expect(first).not.toBe(second);
  });

  // regression: #8085 isolate remote web session cookies
  it("isolates remote web servers by server state", () => {
    const first = resolveSessionCookieName({
      mode: "web",
      port: 3773,
      host: "192.168.1.50",
      instanceKey: "/srv/nabla-engine-one",
      environmentId: "environment-one",
      development: false,
    });
    const second = resolveSessionCookieName({
      mode: "web",
      port: 5775,
      host: "192.168.1.50",
      instanceKey: "/srv/nabla-engine-two",
      environmentId: "environment-two",
      development: false,
    });

    expect(first).toMatch(/^nabla_engine_session_[a-f0-9]{12}$/);
    expect(second).toMatch(/^nabla_engine_session_[a-f0-9]{12}$/);
    expect(first).not.toBe(second);
  });

  it("keeps a remote web server cookie stable across port changes", () => {
    const first = resolveSessionCookieName({
      mode: "web",
      port: 8080,
      host: "0.0.0.0",
      instanceKey: "/srv/nabla-engine",
      environmentId: "environment-one",
      development: false,
    });
    const second = resolveSessionCookieName({
      mode: "web",
      port: 9090,
      host: "app.example.com",
      instanceKey: "/srv/nabla-engine",
      environmentId: "environment-one",
      development: false,
    });

    expect(first).toBe(second);
  });

  it("expires only this instance's own legacy session cookie and never touches live-install cookies", () => {
    const loopbackInput = {
      mode: "web" as const,
      port: 43773,
      host: "127.0.0.1",
      instanceKey: "/tmp/nabla-engine-resident",
      environmentId: "environment-resident",
      development: false,
    };
    const loopbackCookie = {
      cookieName: resolveSessionCookieName(loopbackInput),
      legacyCookieName: resolveLegacySessionCookieName(loopbackInput),
    };
    const ownLoopbackLegacy = loopbackCookie.cookieName.replace(
      "nabla_engine_session",
      LEGACY_SESSION_COOKIE_NAME,
    );
    const liveInstallDesktopCookie = `${LEGACY_SESSION_COOKIE_NAME}_3773`;
    const liveInstallWebCookie = `${LEGACY_SESSION_COOKIE_NAME}_3773_abcdef012345`;
    const otherInstanceCookie = `${LEGACY_SESSION_COOKIE_NAME}_43773_000000000000`;
    const incomingLoopback = [
      LEGACY_SESSION_COOKIE_NAME,
      liveInstallDesktopCookie,
      liveInstallWebCookie,
      otherInstanceCookie,
      ownLoopbackLegacy,
      loopbackCookie.cookieName,
      "other_cookie",
    ];
    expect(
      receivedLegacySessionCookieNames(
        incomingLoopback,
        loopbackCookie,
        LEGACY_SESSION_COOKIE_NAME,
      ),
    ).toEqual([]);
    expect(
      receivedLegacySessionCookieNames(incomingLoopback, loopbackCookie, "nabla_engine_session"),
    ).toEqual([ownLoopbackLegacy]);

    // Desktop instances share localhost across ports: only expire this port's cookie, never 3773.
    const desktopCookie = {
      cookieName: resolveSessionCookieName({ ...loopbackInput, mode: "desktop" }),
      legacyCookieName: resolveLegacySessionCookieName({ ...loopbackInput, mode: "desktop" }),
    };
    expect(
      receivedLegacySessionCookieNames(
        [
          LEGACY_SESSION_COOKIE_NAME,
          liveInstallDesktopCookie,
          `${LEGACY_SESSION_COOKIE_NAME}_43773`,
        ],
        desktopCookie,
        "nabla_engine_session",
      ),
    ).toEqual([`${LEGACY_SESSION_COOKIE_NAME}_43773`]);

    // Remote non-dev web instances also used the un-suffixed legacy cookie; other port cookies stay untouched.
    const remoteInput = { ...loopbackInput, host: "app.example.com" };
    const remoteCookie = {
      cookieName: resolveSessionCookieName(remoteInput),
      legacyCookieName: resolveLegacySessionCookieName(remoteInput),
    };
    const ownRemoteLegacy = remoteCookie.cookieName.replace(
      "nabla_engine_session",
      LEGACY_SESSION_COOKIE_NAME,
    );
    expect(
      receivedLegacySessionCookieNames(
        [
          LEGACY_SESSION_COOKIE_NAME,
          liveInstallDesktopCookie,
          liveInstallWebCookie,
          ownRemoteLegacy,
          `${LEGACY_SESSION_COOKIE_NAME}_999999999999`,
        ],
        remoteCookie,
        "nabla_engine_session",
      ),
    ).toEqual([LEGACY_SESSION_COOKIE_NAME, ownRemoteLegacy]);
  });
});

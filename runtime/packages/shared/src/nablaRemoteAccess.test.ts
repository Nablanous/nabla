import { describe, expect, it } from "vite-plus/test";

import {
  classifyNablaRemoteMode,
  isConnectAllowedRequest,
  isLoopbackAddress,
  isPrivateNetworkAddress,
  isPrivateOrLoopbackNetworkAddress,
  isProxiedRequest,
  keepLaunchRemoteNames,
  NABLA_CONNECT_COOKIE_REFUSED_BODY,
  NABLA_CONNECT_PATH_REFUSED_BODY,
  NABLA_CONNECT_TUNNEL_INVALID_BODY,
  type NablaRemoteAccess,
  type NablaRemoteRequest,
  nablaRefusalBody,
  nablaRemoteRefusal,
  parseNablaRemoteAccess,
  singleConnectTunnelHeader,
  X_NABLA_CONNECT_TUNNEL_HEADER,
} from "./nablaRemoteAccess.ts";

const REMOTE = "https://my-pc.my-tailnet.ts.net:8444";
const SHELL = "https://my-pc.my-tailnet.ts.net:8443";
const OWNER = "synthetic-owner@example.com";
const OTHER = "synthetic-other@example.com";
const STRANGER = "synthetic-stranger@example.com";
const ANCESTORS = `http://127.0.0.1:5273 http://localhost:5273 ${SHELL}`;
const SECRET_FILE = "/synthetic/embed.secret";

const optedIn = {
  origin: REMOTE,
  logins: `${OWNER} ${OTHER}`,
  frameAncestors: ANCESTORS,
  embedSecretFile: SECRET_FILE,
};

const access = (): NablaRemoteAccess => {
  const parsed = parseNablaRemoteAccess(optedIn);
  if (parsed.access === undefined) throw new Error("expected remote access to be on");
  return parsed.access;
};

/** What `tailscale serve` sends for a browser of the owner's on another device. */
const serveHeaders = (
  overrides: Record<string, string | ReadonlyArray<string> | undefined> = {},
) => ({
  host: "my-pc.my-tailnet.ts.net:8444",
  "x-forwarded-for": "100.101.102.103",
  "x-forwarded-host": "my-pc.my-tailnet.ts.net:8444",
  "x-forwarded-proto": "https",
  "tailscale-user-login": OWNER,
  "tailscale-user-name": "Synthetic Owner",
  "tailscale-user-profile-pic": "https://example.com/synthetic.png",
  ...overrides,
});

const request = (overrides: Partial<NablaRemoteRequest> = {}): NablaRemoteRequest => ({
  method: "GET",
  path: "/api/auth/session",
  upgrade: false,
  peerAddress: "127.0.0.1",
  headers: serveHeaders(),
  ...overrides,
});

const refusal = (overrides: Partial<NablaRemoteRequest> = {}) =>
  nablaRemoteRefusal(request(overrides), access());

describe("remote access settings", () => {
  it("stay off unless both an origin and a login are set", () => {
    const off = { access: undefined, loginsEmpty: false };
    expect(
      parseNablaRemoteAccess({
        origin: undefined,
        logins: undefined,
        frameAncestors: undefined,
        embedSecretFile: undefined,
      }),
    ).toEqual(off);
    expect(parseNablaRemoteAccess({ ...optedIn, origin: " ", logins: "" })).toEqual(off);
    for (const logins of [undefined, "", "   "]) {
      expect(parseNablaRemoteAccess({ ...optedIn, logins }), String(logins)).toEqual({
        access: undefined,
        loginsEmpty: true,
      });
    }
  });

  it("read the origin, the logins and the shell origins when on", () => {
    expect(parseNablaRemoteAccess({ ...optedIn, origin: `${REMOTE}/` })).toEqual({
      access: {
        origin: REMOTE,
        host: "my-pc.my-tailnet.ts.net:8444",
        hostname: "my-pc.my-tailnet.ts.net",
        logins: new Set([OWNER, OTHER]),
        shellOrigins: ["http://127.0.0.1:5273", "http://localhost:5273", SHELL],
      },
      loginsEmpty: false,
    });
  });

  it("refuse what is not an https origin on a tailnet host name", () => {
    for (const origin of [
      "http://my-pc.my-tailnet.ts.net:8444",
      "https://127.0.0.1:8444",
      "https://localhost",
      "https://app.localhost:8444",
      "https://[::1]:8444",
      "https://100.101.102.103:8444",
      `${REMOTE}/chat`,
      `${REMOTE}/?x=1`,
      `${REMOTE}?`,
      `${REMOTE}#top`,
      "https://user:synthetic@my-pc.my-tailnet.ts.net:8444",
      "https://*.my-tailnet.ts.net:8444",
      "https://my-pc.my-tailnet.ts.net.:8444",
      "https://my-pc:8444",
      "https://my-pc.my-tailnet.ts.net:443",
      "my-pc.my-tailnet.ts.net:8444",
    ]) {
      expect(parseNablaRemoteAccess({ ...optedIn, origin }), origin).toEqual({
        problem: "invalid_remote_origin",
      });
    }
  });

  it("refuse logins without an origin, and logins that are not name@domain", () => {
    expect(parseNablaRemoteAccess({ ...optedIn, origin: undefined })).toEqual({
      problem: "remote_origin_missing",
    });
    for (const logins of [
      "synthetic-owner",
      "synthetic owner@example.com",
      `${OWNER},${OTHER}`,
      `${OWNER}, ${OTHER}`,
      "synthetic@owner@example.com",
    ]) {
      expect(parseNablaRemoteAccess({ ...optedIn, logins }), logins).toEqual({
        problem: "invalid_remote_login",
      });
    }
  });

  it("need the embed secret and a shell origin on the same host with another port", () => {
    expect(parseNablaRemoteAccess({ ...optedIn, embedSecretFile: " " })).toEqual({
      problem: "remote_needs_embed_secret",
    });
    for (const frameAncestors of [
      undefined,
      "",
      "http://127.0.0.1:5273 http://localhost:5273",
      REMOTE,
      "http://my-pc.my-tailnet.ts.net:8443",
      "https://other-pc.my-tailnet.ts.net:8443",
      "https://evil-my-pc.my-tailnet.ts.net:8443",
    ]) {
      expect(
        parseNablaRemoteAccess({ ...optedIn, frameAncestors }),
        String(frameAncestors),
      ).toEqual({ problem: "remote_needs_frame_ancestor" });
    }
    // The shell on the default HTTPS port is another port of the same host.
    expect(
      parseNablaRemoteAccess({ ...optedIn, frameAncestors: "https://my-pc.my-tailnet.ts.net" })
        .access?.shellOrigins,
    ).toEqual(["https://my-pc.my-tailnet.ts.net"]);
  });

  it("drop remote names that only a .env added, in any case", () => {
    const merged: Record<string, string | undefined> = {
      PATH: "/usr/bin",
      NABLA_REMOTE_ORIGIN: REMOTE,
      nabla_remote_logins: OWNER,
      NABLA_FRAME_ANCESTORS: ANCESTORS,
    };
    keepLaunchRemoteNames(merged, { PATH: "/usr/bin" });
    expect(merged).toEqual({ PATH: "/usr/bin", NABLA_FRAME_ANCESTORS: ANCESTORS });

    const launched: Record<string, string | undefined> = {
      NABLA_REMOTE_ORIGIN: REMOTE,
      NABLA_REMOTE_LOGINS: OWNER,
    };
    keepLaunchRemoteNames(launched, { Nabla_Remote_Origin: REMOTE, NABLA_REMOTE_LOGINS: OWNER });
    expect(launched).toEqual({ NABLA_REMOTE_ORIGIN: REMOTE, NABLA_REMOTE_LOGINS: OWNER });
  });
});

describe("proxied requests", () => {
  it("carry a forwarding or tunnel marker", () => {
    for (const name of [
      "forwarded",
      "x-forwarded-for",
      "x-forwarded-host",
      "x-forwarded-proto",
      "x-forwarded-port",
      "x-real-ip",
      "cf-connecting-ip",
      "cf-ray",
      "cf-visitor",
      "via",
      "x-original-url",
      "tailscale-user-login",
      "tailscale-funnel-request",
      "ngrok-trace-id",
    ]) {
      expect(isProxiedRequest({ host: "127.0.0.1:43733", [name]: "synthetic" }), name).toBe(true);
    }
    expect(
      isProxiedRequest({ host: "127.0.0.1:43733", "X-Forwarded-For": "100.101.102.103" }),
    ).toBe(true);
    expect(
      isProxiedRequest({
        host: "127.0.0.1:43733",
        origin: "http://127.0.0.1:43733",
        cookie: "synthetic",
        "x-forwarded-for": undefined,
      }),
    ).toBe(false);
  });

  it("are all refused while remote access is off, whatever they carry", () => {
    for (const login of [OWNER, STRANGER]) {
      const proxied = request({ headers: serveHeaders({ "tailscale-user-login": login }) });
      expect(nablaRemoteRefusal(proxied, undefined), login).toBe("remote_off");
    }
    for (const name of [
      "forwarded",
      "x-forwarded-for",
      "X-Forwarded-Host",
      "x-forwarded-proto",
      "x-forwarded-port",
      "x-real-ip",
      "cf-connecting-ip",
      "cf-ray",
      "via",
      "x-original-url",
      "tailscale-user-login",
      "tailscale-funnel-request",
      "ngrok-trace-id",
    ]) {
      const proxied = request({ headers: { host: "127.0.0.1:43773", [name]: "synthetic" } });
      expect(nablaRemoteRefusal(proxied, undefined), name).toBe("remote_off");
    }
    for (const overrides of [
      { method: "OPTIONS" },
      { method: "POST", path: "/api/auth/browser-session" },
      { path: "/ws?wsTicket=synthetic", upgrade: true },
    ]) {
      expect(nablaRemoteRefusal(request(overrides), undefined), JSON.stringify(overrides)).toBe(
        "remote_off",
      );
    }
  });

  it("pass as before when not proxied, whether remote access is on or off", () => {
    const direct = request({
      method: "POST",
      path: "/api/nabla/embed-ticket",
      headers: {
        host: "127.0.0.1:43773",
        origin: "http://127.0.0.1:43733",
        "x-nabla-embed-secret": "synthetic-secret",
        "x-forwarded-for": undefined,
      },
    });
    expect(nablaRemoteRefusal(direct, undefined)).toBeUndefined();
    expect(nablaRemoteRefusal(direct, access())).toBeUndefined();
    expect(
      nablaRemoteRefusal(
        request({ path: "/ws", upgrade: true, headers: { host: "127.0.0.1:43733" } }),
        undefined,
      ),
    ).toBeUndefined();
  });

  it("refuse a peer that is not loopback in either mode, proxied or not", () => {
    for (const mode of [undefined, access()]) {
      const label = mode === undefined ? "off" : "on";
      for (const peerAddress of [
        undefined,
        "100.101.102.103",
        "fd7a:115c:a1e0::1",
        "192.168.1.20",
        "::ffff:10.0.0.5",
        "fe80::1",
        "128.0.0.1",
      ]) {
        // A direct request, one that names this machine as its host, and the tailscale serve shape.
        for (const headers of [
          { host: "100.94.0.1:43773" },
          { host: "127.0.0.1:43733" },
          serveHeaders({ origin: REMOTE }),
        ]) {
          for (const overrides of [
            {},
            { method: "POST", path: "/oauth/token" },
            { path: "/ws", upgrade: true },
          ]) {
            expect(
              nablaRemoteRefusal(request({ ...overrides, peerAddress, headers }), mode),
              `${label} ${String(peerAddress)} ${JSON.stringify(headers)} ${JSON.stringify(overrides)}`,
            ).toBe("not_loopback_peer");
          }
        }
      }
      for (const peerAddress of ["127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1"]) {
        expect(
          nablaRemoteRefusal(request({ peerAddress, headers: { host: "127.0.0.1:43733" } }), mode),
          `${label} ${peerAddress}`,
        ).toBeUndefined();
      }
    }
  });

  it("answer loopback_only while off and remote_refused while on, whatever the reason", () => {
    expect(nablaRefusalBody(undefined)).toEqual({
      error: {
        code: "loopback_only",
        message: "This route only answers requests made directly from this machine.",
      },
      detail: "This route only answers requests made directly from this machine.",
    });
    expect(nablaRefusalBody(access())).toEqual({
      error: {
        code: "remote_refused",
        message: "This engine does not accept this remote request.",
      },
      detail: "This engine does not accept this remote request.",
    });
  });

  it("let the tailscale serve shape through for a listed login", () => {
    expect(refusal()).toBeUndefined();
    expect(refusal({ path: "/" })).toBeUndefined();
    expect(refusal({ headers: serveHeaders({ "tailscale-user-login": OTHER }) })).toBeUndefined();
    expect(refusal({ headers: serveHeaders({ "tailscale-headers-info": "synthetic" }) })).toBe(
      undefined,
    );
    expect(
      refusal({
        method: "POST",
        path: "/api/auth/browser-session",
        headers: serveHeaders({ origin: REMOTE }),
      }),
    ).toBeUndefined();
    expect(
      refusal({
        path: "/ws?wsTicket=synthetic",
        upgrade: true,
        headers: serveHeaders({ origin: REMOTE }),
      }),
    ).toBeUndefined();
    expect(
      refusal({
        peerAddress: "::ffff:127.0.0.1",
        headers: serveHeaders({ "x-forwarded-for": "fd7a:115c:a1e0::1" }),
      }),
    ).toBeUndefined();
    expect(refusal({ path: "/api/nablax" })).toBeUndefined();
  });

  it("refuse Funnel and any other proxy in the path", () => {
    expect(refusal({ headers: serveHeaders({ "tailscale-funnel-request": "?1" }) })).toBe("funnel");
    for (const name of [
      "forwarded",
      "x-real-ip",
      "via",
      "cf-connecting-ip",
      "cf-ray",
      "ngrok-trace-id",
      "x-original-host",
      "x-forwarded-port",
      "x-forwarded-server",
      "tailscale-app-capabilities",
    ]) {
      expect(refusal({ headers: serveHeaders({ [name]: "synthetic" }) }), name).toBe(
        "foreign_proxy",
      );
    }
  });

  it("refuse a login that is missing, repeated, unlisted or differs in case", () => {
    for (const login of [
      undefined,
      "",
      STRANGER,
      "Synthetic-Owner@example.com",
      `${OWNER}, ${OTHER}`,
      `${OWNER},${OWNER}`,
      [OWNER, OWNER],
      "synthetic-owner",
    ]) {
      expect(
        refusal({ headers: serveHeaders({ "tailscale-user-login": login }) }),
        String(login),
      ).toBe("login");
    }
    expect(refusal({ headers: serveHeaders({ "tailscale-user-login": ` ${OWNER} ` }) })).toBe(
      undefined,
    );
  });

  it("refuse forwarding headers that tailscale serve would not send", () => {
    const cases = [
      [{ "x-forwarded-for": undefined }, "forwarded_for"],
      [{ "x-forwarded-for": "203.0.113.9" }, "forwarded_for"],
      [{ "x-forwarded-for": "100.128.0.1" }, "forwarded_for"],
      [{ "x-forwarded-for": "100.101.102.103, 100.101.102.104" }, "forwarded_for"],
      [{ "x-forwarded-for": "fd7a:115c:a1e1::1" }, "forwarded_for"],
      [{ "x-forwarded-for": "100.101.102.103:41000" }, "forwarded_for"],
      [{ "x-forwarded-proto": undefined }, "forwarded_proto"],
      [{ "x-forwarded-proto": "http" }, "forwarded_proto"],
      [{ "x-forwarded-proto": "https, https" }, "forwarded_proto"],
      [{ "x-forwarded-host": undefined }, "forwarded_host"],
      [{ "x-forwarded-host": "my-pc.my-tailnet.ts.net:8443" }, "forwarded_host"],
      [{ "x-forwarded-host": "my-pc.my-tailnet.ts.net" }, "forwarded_host"],
      [{ "x-forwarded-host": "other-pc.my-tailnet.ts.net:8444" }, "forwarded_host"],
      [{ "x-forwarded-host": "evil-my-pc.my-tailnet.ts.net:8444" }, "forwarded_host"],
      [{ "x-forwarded-host": "my-pc.my-tailnet.ts.net:8444.evil" }, "forwarded_host"],
    ] as const;
    for (const [headers, reason] of cases) {
      expect(refusal({ headers: serveHeaders(headers) }), JSON.stringify(headers)).toBe(reason);
    }
    expect(
      refusal({ headers: serveHeaders({ "x-forwarded-host": "MY-PC.my-tailnet.ts.net:8444" }) }),
    ).toBeUndefined();
  });

  it("refuse an Origin other than the remote origin, and a missing one where it is needed", () => {
    for (const origin of [
      "http://my-pc.my-tailnet.ts.net:8444",
      SHELL,
      "https://my-pc.my-tailnet.ts.net",
      "https://other-pc.my-tailnet.ts.net:8444",
      "https://evil-my-pc.my-tailnet.ts.net:8444",
      "https://my-pc.my-tailnet.ts.net:8444.evil",
      "https://my-pc.my-tailnet.ts.net:84440",
      `${REMOTE}/`,
      "null",
      `${REMOTE}, ${REMOTE}`,
    ]) {
      expect(refusal({ method: "POST", headers: serveHeaders({ origin }) }), origin).toBe("origin");
      expect(refusal({ headers: serveHeaders({ origin }) }), origin).toBe("origin");
    }
    expect(refusal({ method: "POST" })).toBe("origin");
    expect(refusal({ method: "OPTIONS" })).toBe("origin");
    expect(refusal({ path: "/ws", upgrade: true })).toBe("origin");
    expect(refusal({ path: "/", upgrade: true })).toBe("origin");
    expect(refusal({ method: "HEAD" })).toBeUndefined();
  });

  it("refuse an Authorization header", () => {
    expect(refusal({ headers: serveHeaders({ authorization: "Bearer synthetic-token" }) })).toBe(
      "authorization",
    );
  });

  it("refuse the routes that mint or hand out credentials, in every spelling", () => {
    for (const path of [
      "/oauth",
      "/oauth/token",
      "/OAuth/Token",
      "/mcp",
      "/mcp?x=1",
      "/api/nabla",
      "/api/nabla/health",
      "/api/nabla/embed-ticket",
      "/API/NABLA/embed-ticket",
      "/api/%6eabla/embed-ticket",
      "/api%2Fnabla%2Fembed-ticket",
      "//api/nabla/health",
      "/api/nabla;x/health",
      "/api/connect/x",
      "/api/nabla-engine-connect",
      "/api/nabla-engine-connect/mint-credential",
      "/api/nabla-engine-connect/health",
      "/API/NABLA-ENGINE-CONNECT/mint-credential",
      "/api/nabla-engine%2Dconnect/mint-credential",
      "/api%2Fnabla-engine-connect%2Fmint-credential",
      "//api/nabla-engine-connect/mint-credential",
      "/api/nabla-engine-connect;x/mint-credential",
      "/api/guest/redeem",
      "/api/hooks/hook/synthetic-token",
      "/api/auth/pairing-token",
      "/api/auth/connect-devices/x",
      "/connect-agent",
      "/approve-agent?code=synthetic",
      "/.well-known/oauth-authorization-server",
      "/.well-known/OAUTH-protected-resource",
      "/api/%E0%A4%A",
      "http://my-pc.my-tailnet.ts.net:8444/oauth/token",
      "*",
    ]) {
      expect(refusal({ path }), path).toBe("path");
    }
    for (const path of [
      "/api/nablax",
      "/api/nabla-engine-connectx",
      "/api/auth/session",
      "/api/auth/browser-session",
      "/.well-known/nabla-engine/environment",
      "/oauthx",
    ]) {
      expect(refusal({ path }), path).toBeUndefined();
    }
  });
});

describe("Nabla Connect 4-mode gate (D684)", () => {
  it("classifies private non-loopback network addresses strictly", () => {
    for (const allowed of [
      "10.0.0.1",
      "10.255.255.254",
      "172.16.0.1",
      "172.31.255.254",
      "192.168.0.1",
      "192.168.255.254",
      "100.64.0.1",
      "100.127.255.254",
      "::ffff:10.0.0.5",
      "::ffff:172.16.4.2",
      "::ffff:192.168.1.20",
      "::ffff:100.101.102.103",
      "::ffff:c0a8:0114",
      "0:0:0:0:0:ffff:10.0.0.5",
      "0000:0000:0000:0000:0000:ffff:100.64.0.1",
      "0:0:0:0:0:ffff:c0a8:0114",
      "fc00::1",
      "fd7a:115c:a1e0::1",
      "[fd12:3456:789a::1]",
    ]) {
      expect(isPrivateNetworkAddress(allowed), allowed).toBe(true);
      expect(isPrivateOrLoopbackNetworkAddress(allowed), `orLoopback ${allowed}`).toBe(true);
    }
    for (const loopback of [
      "127.0.0.1",
      "127.0.0.2",
      "::1",
      "0:0:0:0:0:0:0:1",
      "::ffff:127.0.0.1",
      "0:0:0:0:0:ffff:127.0.0.1",
      "::ffff:7f00:0001",
    ]) {
      expect(isLoopbackAddress(loopback), loopback).toBe(true);
      expect(isPrivateNetworkAddress(loopback), `non-private ${loopback}`).toBe(false);
      expect(isPrivateOrLoopbackNetworkAddress(loopback), `orLoopback ${loopback}`).toBe(true);
    }
    for (const rejected of [
      undefined,
      "",
      "169.254.0.1",
      "169.254.169.254",
      "::ffff:169.254.169.254",
      "0:0:0:0:0:ffff:169.254.169.254",
      "fe80::1",
      "fe80::1%eth0",
      "febf::1",
      "0.0.0.0",
      "::",
      "172.15.255.255",
      "172.32.0.1",
      "100.63.255.255",
      "100.128.0.1",
      "8.8.8.8",
      "203.0.113.10",
      "0:0:0:0:0:ffff:203.0.113.10",
      "198.51.100.5",
      "224.0.0.1",
      "ff02::1",
      "2001:4860:4860::8888",
      "not-an-ip",
    ]) {
      expect(isPrivateNetworkAddress(rejected), String(rejected)).toBe(false);
      expect(isPrivateOrLoopbackNetworkAddress(rejected), `orLoopback ${String(rejected)}`).toBe(
        false,
      );
    }
  });

  it("classifies all 4 access modes and rejects untrusted peers", () => {
    expect(
      classifyNablaRemoteMode({ peerAddress: "127.0.0.1", headers: { host: "127.0.0.1:43773" } }),
    ).toBe("direct_local");
    expect(classifyNablaRemoteMode({ peerAddress: "127.0.0.1", headers: serveHeaders() })).toBe(
      "tailscale_remote_browser",
    );
    expect(
      classifyNablaRemoteMode({
        peerAddress: "127.0.0.1",
        headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: "synthetic-secret" },
      }),
    ).toBe("connect_tunneled");
    // Tunnel header takes precedence over proxy headers so Mode 3 cannot downgrade to Mode 2.
    expect(
      classifyNablaRemoteMode({
        peerAddress: "127.0.0.1",
        headers: { ...serveHeaders(), [X_NABLA_CONNECT_TUNNEL_HEADER]: "synthetic-secret" },
      }),
    ).toBe("connect_tunneled");
    expect(classifyNablaRemoteMode({ peerAddress: "192.168.1.20", headers: {} }, "off")).toBe(
      "untrusted_peer",
    );
    expect(classifyNablaRemoteMode({ peerAddress: "192.168.1.20", headers: {} }, "private")).toBe(
      "connect_direct_private",
    );
    expect(
      classifyNablaRemoteMode({ peerAddress: "169.254.169.254", headers: {} }, "private"),
    ).toBe("untrusted_peer");
    expect(classifyNablaRemoteMode({ peerAddress: "203.0.113.9", headers: {} }, "private")).toBe(
      "untrusted_peer",
    );
  });

  it("never falls back to Mode 1 when x-nabla-connect-tunnel is present without a valid secret", () => {
    expect(isProxiedRequest({ [X_NABLA_CONNECT_TUNNEL_HEADER]: "any" })).toBe(true);
    expect(singleConnectTunnelHeader({ [X_NABLA_CONNECT_TUNNEL_HEADER]: " secret " })).toBe(
      "secret",
    );
    expect(singleConnectTunnelHeader({ [X_NABLA_CONNECT_TUNNEL_HEADER]: "" })).toBeUndefined();
    expect(singleConnectTunnelHeader({ [X_NABLA_CONNECT_TUNNEL_HEADER]: "a, b" })).toBeUndefined();
    expect(
      singleConnectTunnelHeader({ [X_NABLA_CONNECT_TUNNEL_HEADER]: ["a", "b"] }),
    ).toBeUndefined();

    for (const connect of [undefined, {}, { tunnelSecretValid: false }] as const) {
      expect(
        nablaRemoteRefusal(
          request({
            method: "GET",
            path: "/.well-known/nabla-engine/environment",
            headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: "wrong-or-unverified" },
          }),
          undefined,
          connect,
        ),
        JSON.stringify(connect),
      ).toBe("connect_tunnel_invalid");
      expect(
        nablaRemoteRefusal(
          request({
            method: "GET",
            path: "/api/nabla/health",
            headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: "" },
          }),
          undefined,
          connect,
        ),
        `empty header ${JSON.stringify(connect)}`,
      ).toBe("connect_tunnel_invalid");
    }
  });

  it("enforces the Mode 3 & Mode 4 strict path allowlist, blocklist, and cookie refusal", () => {
    const allowedRequests: ReadonlyArray<readonly [string, string]> = [
      ["GET", "/.well-known/nabla-engine/environment"],
      ["GET", "/.well-known/oauth-protected-resource"],
      ["GET", "/.well-known/oauth-protected-resource/mcp"],
      ["GET", "/.well-known/oauth-authorization-server"],
      ["POST", "/oauth/token"],
      ["POST", "/oauth/mcp/register"],
      ["GET", "/oauth/mcp/authorize?client_id=test"],
      ["POST", "/oauth/mcp/approval"],
      ["POST", "/oauth/mcp/decision"],
      ["POST", "/oauth/mcp/token"],
      ["GET", "/api/auth/session"],
      ["POST", "/api/auth/websocket-ticket"],
      ["POST", "/api/auth/websocket-ticket/rpc"],
      ["POST", "/api/auth/websocket-ticket/media"],
      ["POST", "/api/auth/clients/revoke"],
      ["POST", "/api/auth/clients/revoke-others"],
      ["POST", "/api/auth/pairing-token"],
      ["POST", "/api/auth/pairing-links/revoke"],
      ["GET", "/ws?wsTicket=tok&orchestrationProtocol=2"],
      ["POST", "/mcp"],
      ["GET", "/mcp"],
      ["DELETE", "/mcp"],
      ["GET", "/api/orchestration/shell?omitIdleSubagents=1"],
      ["GET", "/api/orchestration/threads/thread%3A1"],
      ["GET", "/api/orchestration/threads/thread%3A1/transcript"],
      ["GET", "/api/orchestration/threads/thread%3A1/bounded"],
      ["GET", "/api/orchestration/threads/thread%3A1/history?cursor=c1"],
      ["GET", "/api/projects"],
      ["POST", "/api/projects/mutate"],
      ["POST", "/api/pull-requests/diff"],
      ["POST", "/api/attachments/upload/tok123"],
      ["GET", "/api/assets/tok123/Study%20guide.pdf"],
      ["OPTIONS", "/oauth/token"],
    ];

    const refusedRequests: ReadonlyArray<readonly [string, string]> = [
      ["GET", "/"],
      ["GET", "/pair"],
      ["GET", "/pair#token=abc"],
      ["GET", "/settings"],
      ["GET", "/settings/connect"],
      ["GET", "/index.html"],
      ["GET", "/api/nabla"],
      ["GET", "/api/nabla/health"],
      ["POST", "/api/nabla/embed-ticket"],
      ["GET", "/api/nabla/connect-info"],
      ["POST", "/api/nabla/connect-pairing-credential"],
      ["GET", "/api/nabla/peer-links"],
      ["GET", "/API/NABLA/health"],
      ["GET", "/api/%6eabla/health"],
      ["GET", "//api/nabla/health"],
      ["GET", "/api/connect"],
      ["GET", "/api/connect/link-state"],
      ["POST", "/api/nabla-engine-connect/mint-credential"],
      ["GET", "/api/guest/redeem"],
      ["POST", "/api/hooks/hook1/tok1"],
      ["GET", "/connect-agent"],
      ["GET", "/approve-agent"],
      ["POST", "/api/auth/bootstrap"],
      ["POST", "/api/auth/bootstrap/bearer"],
      ["POST", "/api/auth/browser-session"],
      ["POST", "/api/auth/connect-devices/approve"],
      ["POST", "/api/auth/connect-devices/revoke"],
      // Unregistered routes / broad prefixes / wrong methods must never reach static UI fallback.
      ["GET", "/api/environment/descriptor"],
      ["POST", "/api/environment/descriptor"],
      ["POST", "/oauth/register"],
      ["POST", "/oauth/decision"],
      ["GET", "/oauth/authorize?client_id=test"],
      ["GET", "/api/auth/clients"],
      ["DELETE", "/api/auth/clients/s1"],
      ["POST", "/api/auth/websocket-ticket/other"],
      ["GET", "/api/orchestration/threads/thread1/unknown"],
      ["GET", "/api/orchestration/threads/a%2Fb/bounded"],
      ["GET", "/api/attachments/upload/tok123"],
      ["POST", "/api/attachments/other/tok123"],
      ["POST", "/api/attachments/upload/a/b"],
      ["GET", "/api/attachments/"],
      ["GET", "/api/assets/"],
      ["GET", "/api/assets/only-token"],
      ["GET", "/api/assets/tok123/"],
      ["GET", "/api/server/status"],
      ["GET", "/api/server/"],
      // Case-variant and percent-encoded static route segments must never bypass case-sensitive routing.
      ["GET", "/API/auth/session"],
      ["GET", "/api/Auth/Session"],
      ["GET", "/api/auth/%73ession"],
      ["GET", "/.well-known/NABLA-ENGINE/environment"],
      ["POST", "/OAuth/Token"],
      ["GET", "/api/orchestration/THREADS/t1/bounded"],
      ["GET", "/WS"],
      ["POST", "/MCP"],
      // Traversal / syntax smuggling
      ["GET", "/api/assets/../nabla/health"],
      ["GET", "/api/assets/%2e%2e/nabla/health"],
      ["GET", "/api/assets/%252e%252e/nabla/health"],
      ["GET", "/api/assets/tok;x/file.png"],
      ["GET", "//api/assets/tok/file.png"],
      ["POST", "/.well-known/nabla-engine/environment"],
      ["GET", "/ws/extra"],
      ["GET", "/mcp/extra"],
      ["GET", "/api/unknown"],
    ];

    for (const [method, path] of allowedRequests) {
      expect(isConnectAllowedRequest(method, path), `${method} ${path}`).toBe(true);
      expect(
        nablaRemoteRefusal(
          request({
            method,
            path,
            peerAddress: "127.0.0.1",
            headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: "valid-secret" },
          }),
          undefined,
          { tunnelSecretValid: true },
        ),
        `mode3 ${method} ${path}`,
      ).toBeUndefined();
      expect(
        nablaRemoteRefusal(
          request({ method, path, peerAddress: "100.101.102.103", headers: {} }),
          undefined,
          { directMode: "private" },
        ),
        `mode4 ${method} ${path}`,
      ).toBeUndefined();
    }

    for (const [method, path] of refusedRequests) {
      expect(isConnectAllowedRequest(method, path), `${method} ${path}`).toBe(false);
      expect(
        nablaRemoteRefusal(
          request({
            method,
            path,
            peerAddress: "127.0.0.1",
            headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: "valid-secret" },
          }),
          undefined,
          { tunnelSecretValid: true },
        ),
        `mode3 refused ${method} ${path}`,
      ).toBe("connect_path_refused");
      expect(
        nablaRemoteRefusal(
          request({ method, path, peerAddress: "192.168.1.25", headers: {} }),
          undefined,
          { directMode: "private" },
        ),
        `mode4 refused ${method} ${path}`,
      ).toBe("connect_path_refused");
    }

    // Cookie authentication is strictly refused on both Mode 3 and Mode 4.
    expect(
      nablaRemoteRefusal(
        request({
          method: "GET",
          path: "/api/auth/session",
          peerAddress: "127.0.0.1",
          headers: {
            [X_NABLA_CONNECT_TUNNEL_HEADER]: "valid-secret",
            cookie: "nabla_engine_session=abc",
          },
        }),
        undefined,
        { tunnelSecretValid: true },
      ),
    ).toBe("connect_cookie_refused");
    expect(
      nablaRemoteRefusal(
        request({
          method: "GET",
          path: "/api/auth/session",
          peerAddress: "10.0.0.5",
          headers: { cookie: "nabla_engine_session=abc" },
        }),
        undefined,
        { directMode: "private" },
      ),
    ).toBe("connect_cookie_refused");

    // Mode 4 rejects public & link-local peers even when directMode === "private".
    for (const badPeer of ["203.0.113.10", "169.254.169.254", "fe80::1", undefined]) {
      expect(
        nablaRemoteRefusal(
          request({
            method: "GET",
            path: "/.well-known/nabla-engine/environment",
            peerAddress: badPeer,
            headers: {},
          }),
          undefined,
          { directMode: "private" },
        ),
        String(badPeer),
      ).toBe("not_loopback_peer");
    }

    // Error bodies map each Connect refusal reason to its specific 403 error code.
    expect(nablaRefusalBody(undefined, "connect_tunnel_invalid")).toEqual(
      NABLA_CONNECT_TUNNEL_INVALID_BODY,
    );
    expect(nablaRefusalBody(undefined, "connect_path_refused")).toEqual(
      NABLA_CONNECT_PATH_REFUSED_BODY,
    );
    expect(nablaRefusalBody(undefined, "connect_cookie_refused")).toEqual(
      NABLA_CONNECT_COOKIE_REFUSED_BODY,
    );
  });

  it("enforces REFUSED_PATHS on single-origin runtime proxy requests and blocks proxy headers on Mode 4", () => {
    for (const blockedPath of [
      "/api/nabla/embed-ticket",
      "/api/connect/relay-config",
      "/api/connect/unlink",
      "/oauth/token",
      "/.well-known/oauth-protected-resource/mcp",
      "/mcp",
      "/api/auth/pairing-token",
      "/api/auth/connect-devices",
      "/api/guest/session",
      "/api/hooks/run",
      "/connect-agent",
      "/approve-agent",
    ]) {
      expect(
        nablaRemoteRefusal(
          request({
            method: "POST",
            path: blockedPath,
            peerAddress: "127.0.0.1",
            headers: {
              "x-nabla-runtime-base-url": "https://my-pc.my-tailnet.ts.net:8443/api/runtime",
              "x-nabla-runtime-remote": "1",
            },
          }),
          undefined,
        ),
        blockedPath,
      ).toBe("path");
    }

    // Normal runtime UI / RPC / auth routes remain allowed over single-origin loopback proxy.
    for (const allowedPath of [
      "/",
      "/api/auth/session",
      "/api/auth/bootstrap",
      "/api/auth/websocket-ticket/rpc",
      "/ws",
      "/.well-known/nabla-engine/environment",
    ]) {
      expect(
        nablaRemoteRefusal(
          request({
            method: "GET",
            path: allowedPath,
            peerAddress: "127.0.0.1",
            headers: {
              "x-nabla-runtime-base-url": "https://my-pc.my-tailnet.ts.net:8443/api/runtime",
              "x-nabla-runtime-remote": "1",
            },
          }),
          undefined,
        ),
        allowedPath,
      ).toBeUndefined();
    }

    // X-Nabla-Runtime-Remote without X-Nabla-Runtime-Base-Url is refused.
    expect(
      nablaRemoteRefusal(
        request({
          method: "GET",
          path: "/api/auth/session",
          peerAddress: "127.0.0.1",
          headers: { "x-nabla-runtime-remote": "1" },
        }),
        undefined,
      ),
    ).toBe("foreign_proxy");

    // Mode 4 (LAN/private direct) rejects X-Forwarded-Proto and other proxy headers.
    expect(
      nablaRemoteRefusal(
        request({
          method: "POST",
          path: "/api/auth/websocket-ticket/rpc",
          peerAddress: "192.168.1.50",
          headers: { "x-forwarded-proto": "https" },
        }),
        undefined,
        { directMode: "private" },
      ),
    ).toBe("foreign_proxy");
  });
});

// @effect-diagnostics nodeBuiltinImport:off - Drives the gate with Node's own request, socket and server shapes.
import * as NodeEvents from "node:events";
import * as NodeFS from "node:fs";
import * as NodeHttp from "node:http";
import type * as NodeNet from "node:net";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import { createServer } from "vite-plus";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import {
  keepLaunchRemoteNames,
  type NablaRemoteAccess,
} from "@nabla-engine/shared/nablaRemoteAccess";
import { loadRepoEnv } from "../lib/public-config.ts";
import {
  makeNablaRemoteGate,
  nablaDevAllowedHosts,
  nablaDevShellOriginsDefine,
  nablaDevWebLogPath,
  nablaRemoteGatePlugin,
  readNablaRemoteDevAccess,
} from "./vite-remote-gate.ts";

const REMOTE = "https://my-pc.my-tailnet.ts.net:8444";
const SHELL = "https://my-pc.my-tailnet.ts.net:8443";
const OWNER = "synthetic-owner@example.com";
const STRANGER = "synthetic-stranger@example.com";
const ANCESTORS = `http://127.0.0.1:5273 http://localhost:5273 ${SHELL}`;
const REFUSED_BODY = {
  error: { code: "remote_refused", message: "This engine does not accept this remote request." },
  detail: "This engine does not accept this remote request.",
};
const LOOPBACK_ONLY_MESSAGE = "This route only answers requests made directly from this machine.";
const LOOPBACK_ONLY_BODY = {
  error: { code: "loopback_only", message: LOOPBACK_ONLY_MESSAGE },
  detail: LOOPBACK_ONLY_MESSAGE,
};
const REFUSED_UPGRADE = "HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n";

const remoteEnvironment = {
  NABLA_REMOTE_ORIGIN: REMOTE,
  NABLA_REMOTE_LOGINS: OWNER,
  NABLA_FRAME_ANCESTORS: ANCESTORS,
  NABLA_EMBED_SECRET_FILE: "/synthetic/embed.secret",
};

const temporaryDirectories: string[] = [];
afterEach(() => {
  for (const directory of temporaryDirectories.splice(0)) {
    NodeFS.rmSync(directory, { recursive: true, force: true });
  }
});

const access = () => {
  const remote = readNablaRemoteDevAccess(remoteEnvironment);
  if (remote === undefined) throw new Error("expected remote access to be on");
  return remote;
};

const serveHeaders = (login = OWNER) => ({
  host: "my-pc.my-tailnet.ts.net:8444",
  "x-forwarded-for": "100.101.102.103",
  "x-forwarded-host": "my-pc.my-tailnet.ts.net:8444",
  "x-forwarded-proto": "https",
  "tailscale-user-login": login,
});

const incoming = (
  headers: Record<string, string>,
  url = "/",
  socket: { readonly remoteAddress: string | undefined } = { remoteAddress: "127.0.0.1" },
) => ({ method: "GET", url, headers, socket }) as never;

function response() {
  const headers = new Map<string, string>();
  const state = { statusCode: 200, body: undefined as string | undefined };
  return {
    state,
    headers,
    target: {
      set statusCode(value: number) {
        state.statusCode = value;
      },
      setHeader: (name: string, value: string) => headers.set(name.toLowerCase(), value),
      end: (body?: string) => {
        state.body = body;
      },
    } as never,
  };
}

const socket = () => ({ end: vi.fn(), destroy: vi.fn() });

/**
 * A dev server with an HMR-like `upgrade` listener and a CORS-like middleware that Vite added
 * before the plugin ran. `middlewares` lists what the plugin added, in stack order.
 */
function devServer() {
  const httpServer = new NodeEvents.EventEmitter();
  const hmr = vi.fn();
  httpServer.on("upgrade", hmr);
  const viteCors = vi.fn();
  const stack: Array<{ route: string; handle: unknown }> = [{ route: "", handle: viteCors }];
  const warn = vi.fn();
  return {
    httpServer,
    hmr,
    stack,
    viteCors,
    get middlewares() {
      return stack.map((item) => item.handle).filter((handle) => handle !== viteCors);
    },
    warn,
    server: {
      httpServer,
      middlewares: { stack, use: (handle: unknown) => stack.push({ route: "", handle }) },
      config: { logger: { warn } },
    } as never,
  };
}

const configure = (plugin: ReturnType<typeof nablaRemoteGatePlugin>, server: never) =>
  (plugin.configureServer as (server: never) => void)(server);

const temporaryHome = () => {
  const home = NodeFS.mkdtempSync(NodePath.join(NodeOS.tmpdir(), "nabla-remote-gate-home-"));
  temporaryDirectories.push(home);
  return home;
};

describe("the dev web's remote gate", () => {
  it("refuses every proxied request and upgrade while remote access is off", () => {
    expect(readNablaRemoteDevAccess({})).toBeUndefined();
    expect(readNablaRemoteDevAccess({ NABLA_REMOTE_ORIGIN: REMOTE })).toBeUndefined();
    const dev = devServer();
    const plugin = nablaRemoteGatePlugin(undefined);
    expect(plugin.apply).toBe("serve");
    configure(plugin, dev.server);
    expect(dev.middlewares).toHaveLength(1);
    const middleware = dev.middlewares[0] as ReturnType<typeof makeNablaRemoteGate>["middleware"];

    for (const headers of [
      serveHeaders(),
      serveHeaders(STRANGER),
      { host: "127.0.0.1:43733", "x-forwarded-for": "127.0.0.1" },
      { host: "127.0.0.1:43733", via: "1.1 synthetic-proxy" },
    ]) {
      for (const url of ["/", "/src/main.tsx", "/api/auth/session", "/@fs/synthetic"]) {
        const refused = response();
        const next = vi.fn();
        middleware(incoming(headers, url), refused.target, next);
        expect(next, url).not.toHaveBeenCalled();
        expect(refused.state.statusCode, url).toBe(403);
        expect(refused.headers.get("cache-control"), url).toBe("no-store");
        expect(refused.headers.has("set-cookie"), url).toBe(false);
        expect(refused.headers.has("content-security-policy"), url).toBe(false);
        expect(JSON.parse(refused.state.body ?? ""), url).toEqual(LOOPBACK_ONLY_BODY);
      }
    }
    // Made on this machine: on to Vite, without frame-ancestors, as before.
    const allowed = response();
    const allowedNext = vi.fn();
    middleware(incoming({ host: "127.0.0.1:43733" }), allowed.target, allowedNext);
    expect(allowedNext).toHaveBeenCalledOnce();
    expect(allowed.headers.has("content-security-policy")).toBe(false);

    // HMR and the proxy's upgrades: refused before any listener, with origin or without.
    for (const headers of [{ ...serveHeaders(), origin: REMOTE }, serveHeaders(STRANGER)]) {
      const refused = socket();
      expect(dev.httpServer.emit("upgrade", incoming(headers), refused, Buffer.alloc(0))).toBe(
        true,
      );
      expect(refused.end).toHaveBeenCalledWith(REFUSED_UPGRADE);
      expect(refused.destroy).toHaveBeenCalledOnce();
    }
    expect(dev.hmr).not.toHaveBeenCalled();
    const direct = socket();
    dev.httpServer.emit("upgrade", incoming({ host: "127.0.0.1:43733" }), direct);
    expect(dev.hmr).toHaveBeenCalledOnce();
    expect(direct.end).not.toHaveBeenCalled();

    // One warning a minute for the reason, naming nothing from the request.
    expect(dev.warn.mock.calls).toEqual([["[nabla] refused a remote request (remote_off)"]]);
  });

  it("refuses a peer that is not loopback in either mode, proxied or not", () => {
    for (const [remote, body] of [
      [undefined, LOOPBACK_ONLY_BODY],
      [access(), REFUSED_BODY],
    ] as const) {
      const label = remote === undefined ? "off" : "on";
      const dev = devServer();
      configure(nablaRemoteGatePlugin(remote), dev.server);
      const middleware = dev.middlewares[0] as ReturnType<typeof makeNablaRemoteGate>["middleware"];

      // What a dev web bound wider than loopback gets from another device: no forwarding header,
      // and any Host the client likes.
      for (const peer of ["100.101.102.103", "192.168.1.20", undefined]) {
        for (const headers of [
          { host: "127.0.0.1:43733" },
          { host: "192.168.1.10:43733" },
          { ...serveHeaders(), origin: REMOTE },
        ]) {
          for (const url of ["/", "/src/main.tsx", "/@fs/synthetic"]) {
            const refused = response();
            const next = vi.fn();
            middleware(incoming(headers, url, { remoteAddress: peer }), refused.target, next);
            const at = `${label} ${String(peer)} ${headers.host} ${url}`;
            expect(next, at).not.toHaveBeenCalled();
            expect(refused.state.statusCode, at).toBe(403);
            expect(refused.headers.get("cache-control"), at).toBe("no-store");
            expect(refused.headers.has("content-security-policy"), at).toBe(false);
            expect(JSON.parse(refused.state.body ?? ""), at).toEqual(body);
          }
          const refused = socket();
          const upgrade = incoming({ ...headers, origin: REMOTE }, "/", { remoteAddress: peer });
          expect(dev.httpServer.emit("upgrade", upgrade, refused, Buffer.alloc(0)), label).toBe(
            true,
          );
          expect(refused.end, label).toHaveBeenCalledWith(REFUSED_UPGRADE);
          expect(refused.destroy, label).toHaveBeenCalledOnce();
        }
      }
      expect(dev.hmr, label).not.toHaveBeenCalled();
      expect(dev.warn.mock.calls, label).toEqual([
        ["[nabla] refused a remote request (not_loopback_peer)"],
      ]);
    }
  });

  it("writes each refusal reason to the dev web's log beside the server's, once a minute", () => {
    const home = temporaryHome();
    const logFile = nablaDevWebLogPath({ NABLAENGINE_HOME: home });
    expect(logFile).toBe(NodePath.join(home, "userdata", "logs", "dev-web.log"));
    expect(nablaDevWebLogPath({ nablaengine_home: home })).toBe(logFile);
    expect(nablaDevWebLogPath({})).toBeUndefined();
    expect(nablaDevWebLogPath({ NABLAENGINE_HOME: " " })).toBeUndefined();

    const dev = devServer();
    configure(nablaRemoteGatePlugin(undefined, logFile), dev.server);
    const middleware = dev.middlewares[0] as ReturnType<typeof makeNablaRemoteGate>["middleware"];
    middleware(incoming(serveHeaders(STRANGER)), response().target, vi.fn());
    middleware(incoming(serveHeaders(OWNER)), response().target, vi.fn());
    dev.httpServer.emit("upgrade", incoming(serveHeaders(STRANGER)), socket(), Buffer.alloc(0));

    const onDev = devServer();
    configure(nablaRemoteGatePlugin(access(), logFile), onDev.server);
    const onMiddleware = onDev.middlewares[0] as ReturnType<
      typeof makeNablaRemoteGate
    >["middleware"];
    onMiddleware(incoming(serveHeaders(STRANGER)), response().target, vi.fn());

    const lines = NodeFS.readFileSync(logFile!, "utf8").split("\n").filter(Boolean);
    expect(lines).toHaveLength(2);
    expect(lines[0]).toMatch(
      /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z \[nabla\] refused a remote request \(remote_off\)$/u,
    );
    expect(lines[1]).toMatch(/Z \[nabla\] refused a remote request \(login\)$/u);
    const text = lines.join("\n");
    for (const value of [OWNER, STRANGER, "100.101.102.103", "my-pc.my-tailnet.ts.net"]) {
      expect(text).not.toContain(value);
    }
  });

  it("answers a refused request itself and lets an allowed one on with frame-ancestors", () => {
    const warnings: Array<string> = [];
    let now = 0;
    const gate = makeNablaRemoteGate(
      access(),
      (line) => warnings.push(line),
      () => now,
    );

    const refused = response();
    const next = vi.fn();
    gate.middleware(incoming(serveHeaders("synthetic-stranger@example.com")), refused.target, next);
    expect(next).not.toHaveBeenCalled();
    expect(refused.state.statusCode).toBe(403);
    expect(refused.headers.get("cache-control")).toBe("no-store");
    expect(JSON.parse(refused.state.body ?? "")).toEqual(REFUSED_BODY);
    expect(refused.headers.has("content-security-policy")).toBe(false);

    for (const headers of [serveHeaders(), { host: "127.0.0.1:43733" }]) {
      const allowed = response();
      const allowedNext = vi.fn();
      gate.middleware(incoming(headers), allowed.target, allowedNext);
      expect(allowedNext).toHaveBeenCalledOnce();
      expect(allowed.headers.get("content-security-policy")).toBe(`frame-ancestors ${ANCESTORS}`);
    }

    // One line per reason a minute, naming nothing from the request.
    gate.middleware(
      incoming(serveHeaders("synthetic-stranger@example.com")),
      response().target,
      next,
    );
    now = 60_000;
    gate.middleware(
      incoming(serveHeaders("synthetic-stranger@example.com")),
      response().target,
      next,
    );
    expect(warnings).toEqual([
      "[nabla] refused a remote request (login)",
      "[nabla] refused a remote request (login)",
    ]);
  });

  it("goes in front of every middleware Vite installed before the plugin ran", () => {
    for (const remote of [undefined, access()]) {
      const dev = devServer();
      configure(nablaRemoteGatePlugin(remote), dev.server);
      expect(dev.stack.map((item) => item.handle)).toEqual([dev.middlewares[0], dev.viteCors]);
      expect(dev.stack[0]?.route).toBe("");
    }
  });

  it("closes a refused upgrade with a 403 before any other upgrade listener runs", () => {
    const dev = devServer();
    configure(nablaRemoteGatePlugin(access()), dev.server);
    expect(dev.middlewares).toHaveLength(1);

    const refused = socket();
    const stranger = { ...serveHeaders("synthetic-stranger@example.com"), origin: REMOTE };
    expect(dev.httpServer.emit("upgrade", incoming(stranger), refused, Buffer.alloc(0))).toBe(true);
    expect(refused.end).toHaveBeenCalledWith(
      "HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n",
    );
    expect(refused.destroy).toHaveBeenCalledOnce();
    // Without an Origin, an upgrade is refused too.
    dev.httpServer.emit("upgrade", incoming(serveHeaders()), socket(), Buffer.alloc(0));
    expect(dev.hmr).not.toHaveBeenCalled();

    const allowed = socket();
    dev.httpServer.emit("upgrade", incoming({ ...serveHeaders(), origin: REMOTE }), allowed);
    dev.httpServer.emit("upgrade", incoming({ host: "127.0.0.1:43733" }), allowed);
    expect(dev.hmr).toHaveBeenCalledTimes(2);
    expect(allowed.end).not.toHaveBeenCalled();
  });

  it("hands the dev web the exact origins of NABLA_FRAME_ANCESTORS, never to a build", () => {
    const shell = "http://127.0.0.1:44710 http://localhost:44710";
    // Remote access off: the frame ancestors the engine was started with, as listed.
    expect(nablaDevShellOriginsDefine("serve", undefined, { NABLA_FRAME_ANCESTORS: shell })).toBe(
      shell,
    );
    // The environment name is read as the server reads it, whatever its letter case.
    expect(nablaDevShellOriginsDefine("serve", undefined, { nabla_frame_ancestors: shell })).toBe(
      shell,
    );
    // Exact origins only: a wildcard host, a wildcard port, a keyword or a path is dropped.
    expect(
      nablaDevShellOriginsDefine("serve", undefined, {
        NABLA_FRAME_ANCESTORS:
          "http://*.example.com https://* http://127.0.0.1:* * 'self' http://127.0.0.1:44710/x http://127.0.0.1:44711",
      }),
    ).toBe("http://127.0.0.1:44711");
    // Unset, empty or 'none': nothing beyond the fixed list, not the default list again.
    expect(nablaDevShellOriginsDefine("serve", undefined, {})).toBe("");
    expect(nablaDevShellOriginsDefine("serve", undefined, { NABLA_FRAME_ANCESTORS: "" })).toBe("");
    expect(
      nablaDevShellOriginsDefine("serve", undefined, { NABLA_FRAME_ANCESTORS: "'none'" }),
    ).toBe("");
    // A production build never widens: its define is empty whatever the environment says.
    expect(nablaDevShellOriginsDefine("build", undefined, { NABLA_FRAME_ANCESTORS: shell })).toBe(
      "",
    );
  });

  it("allows exactly the remote host, and reads only the launch environment", () => {
    expect(nablaDevAllowedHosts(access())).toEqual(["my-pc.my-tailnet.ts.net"]);
    // Off: no tailnet suffix, so Vite answers only the loopback names it always allows.
    expect(nablaDevAllowedHosts(undefined)).toEqual([]);
    expect(nablaDevShellOriginsDefine("serve", access(), remoteEnvironment)).toBe(ANCESTORS);
    expect(nablaDevShellOriginsDefine("build", access(), remoteEnvironment)).toBe("");
    expect(nablaDevShellOriginsDefine("serve", undefined, {})).toBe("");
    expect(readNablaRemoteDevAccess({ nabla_remote_origin: REMOTE, ...remoteEnvironment })).toEqual(
      access(),
    );
    expect(() =>
      readNablaRemoteDevAccess({ ...remoteEnvironment, NABLA_EMBED_SECRET_FILE: "" }),
    ).toThrow(
      "Remote access needs NABLA_EMBED_SECRET_FILE: remote browsers sign in only with Nabla's tickets.",
    );

    const repoRoot = NodeFS.mkdtempSync(NodePath.join(NodeOS.tmpdir(), "nabla-remote-gate-"));
    temporaryDirectories.push(repoRoot);
    NodeFS.writeFileSync(
      NodePath.join(repoRoot, ".env"),
      Object.entries(remoteEnvironment)
        .map(([name, value]) => `${name}=${value}`)
        .join("\n"),
    );
    const launch = { PATH: "/usr/bin" };
    const merged = loadRepoEnv({ baseEnv: launch, repoRoot });
    expect(merged.NABLA_REMOTE_ORIGIN).toBe(REMOTE);
    // vite.config.ts reads the launch environment; the dev runner drops what `.env` added.
    expect(readNablaRemoteDevAccess(launch)).toBeUndefined();
    keepLaunchRemoteNames(merged, launch);
    expect(readNablaRemoteDevAccess(merged)).toBeUndefined();
  });
});

/** A real Vite dev server (middleware mode) with only the gate plugin, behind a loopback listener. */
async function viteWithGate(remote: NablaRemoteAccess | undefined) {
  const vite = await createServer({
    configFile: false,
    root: temporaryHome(),
    logLevel: "silent",
    appType: "custom",
    optimizeDeps: { noDiscovery: true },
    plugins: [nablaRemoteGatePlugin(remote)],
    server: { middlewareMode: true, allowedHosts: nablaDevAllowedHosts(remote), watch: null },
  });
  const listener = NodeHttp.createServer(vite.middlewares);
  await new Promise<void>((resolve) => listener.listen(0, "127.0.0.1", resolve));
  const { port } = listener.address() as NodeNet.AddressInfo;
  const preflight = (headers: Record<string, string>) =>
    new Promise<{ status: number; headers: NodeHttp.IncomingHttpHeaders; body: string }>(
      (resolve, reject) => {
        const request = NodeHttp.request(
          {
            host: "127.0.0.1",
            port,
            method: "OPTIONS",
            path: "/api/auth/session",
            headers: { "access-control-request-method": "POST", ...headers },
          },
          (answer) => {
            let body = "";
            answer.setEncoding("utf8");
            answer.on("data", (chunk: string) => (body += chunk));
            answer.on("end", () =>
              resolve({ status: answer.statusCode ?? 0, headers: answer.headers, body }),
            );
          },
        );
        request.on("error", reject);
        request.end();
      },
    );
  const close = async () => {
    await new Promise<void>((resolve) => listener.close(() => resolve()));
    await vite.close();
  };
  return { preflight, close };
}

describe("the dev web's remote gate inside a real Vite dev server", () => {
  it("refuses a proxied CORS preflight before Vite's own CORS middleware answers it", async () => {
    for (const [remote, body] of [
      [undefined, LOOPBACK_ONLY_BODY],
      [access(), REFUSED_BODY],
    ] as const) {
      const label = remote === undefined ? "off" : "on";
      const dev = await viteWithGate(remote);
      try {
        for (const headers of [
          { ...serveHeaders(STRANGER), origin: REMOTE },
          { host: "127.0.0.1:43733", "x-forwarded-for": "100.101.102.103", origin: REMOTE },
          { host: "127.0.0.1:43733", "tailscale-user-login": STRANGER, origin: REMOTE },
        ]) {
          const refused = await dev.preflight(headers);
          expect(refused.status, label).toBe(403);
          expect(refused.headers["cache-control"], label).toBe("no-store");
          expect(refused.headers["access-control-allow-methods"], label).toBeUndefined();
          expect(refused.headers["access-control-allow-origin"], label).toBeUndefined();
          expect(JSON.parse(refused.body), label).toEqual(body);
        }
        // Made on this machine: Vite's CORS middleware answers, as before.
        const direct = await dev.preflight({ host: "127.0.0.1:43733", origin: REMOTE });
        expect(direct.status, label).toBe(204);
        expect(direct.headers["access-control-allow-methods"], label).toBeDefined();
        expect(direct.headers["content-security-policy"], label).toBe(
          remote === undefined ? undefined : `frame-ancestors ${ANCESTORS}`,
        );
      } finally {
        await dev.close();
      }
    }
    // While remote access is on, an allowed login's preflight passes the gate to Vite's.
    const on = await viteWithGate(access());
    try {
      const allowed = await on.preflight({ ...serveHeaders(OWNER), origin: REMOTE });
      expect(allowed.status).toBe(204);
      expect(allowed.headers["content-security-policy"]).toBe(`frame-ancestors ${ANCESTORS}`);
    } finally {
      await on.close();
    }
  });
});

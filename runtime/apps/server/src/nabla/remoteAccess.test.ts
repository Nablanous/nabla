// Drives the served routes over a real loopback socket: the gate decides on the TCP peer, repeated
// headers and WebSocket upgrades, which only Node's own client sends as a browser would.
// @effect-diagnostics nodeBuiltinImport:off
import * as NodeHttp from "node:http";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  AuthStandardClientScopes,
  EnvironmentHttpApi,
  GUEST_ROUTE_PREFIX,
} from "@nabla-engine/contracts";
import { REFUSED_PATHS, REFUSED_PATH_PREFIX } from "@nabla-engine/shared/nablaRemoteAccess";
import { getPairingTokenFromUrl } from "@nabla-engine/shared/remote";
import * as ConfigProvider from "effect/ConfigProvider";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Logger from "effect/Logger";
import * as Path from "effect/Path";
import * as Tracer from "effect/Tracer";
import * as Etag from "effect/http/Etag";
import * as HttpPlatform from "effect/http/HttpPlatform";
import * as HttpServer from "effect/http/HttpServer";
import { HttpRouter, HttpServerResponse } from "effect/http";
import * as HttpApi from "effect/http-api/HttpApi";
import * as HttpApiBuilder from "effect/http-api/HttpApiBuilder";
import { describe } from "vite-plus/test";

import * as EnvironmentAuth from "../auth/EnvironmentAuth.ts";
import * as AuthHttp from "../auth/http.ts";
import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as ServerConfig from "../config.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as ServerHttp from "../http.ts";
import { MCP_HTTP_PATH } from "../httpCors.ts";
import { WEBHOOK_ROUTE_PREFIX } from "../scheduledTasks/ScheduledTaskService.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ManagedPolicy from "../policy/ManagedPolicy.ts";
import { NABLA_ACTIVE_THREADS_ROUTE } from "./corsFreeRoutes.ts";
import * as EmbedTicket from "./EmbedTicket.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaRemoteAccess from "./NablaRemoteAccess.ts";
import * as NablaHttp from "./http.ts";

const SECRET = "synthetic-embed-secret-3f9c0a7e5b1d4c2a8e6f0b9d7c5a3e1f";
const REMOTE = "https://my-pc.my-tailnet.ts.net:8444";
const SHELL = "https://my-pc.my-tailnet.ts.net:8443";
const OWNER = "synthetic-owner@example.com";
const STRANGER = "synthetic-stranger@example.com";

class AuthTestApi extends HttpApi.make("environment").add(EnvironmentHttpApi.groups.auth) {}

const remoteEnvironment = {
  NABLA_REMOTE_ORIGIN: REMOTE,
  NABLA_REMOTE_LOGINS: OWNER,
  NABLA_FRAME_ANCESTORS: `http://127.0.0.1:5273 ${SHELL}`,
};

/** What `tailscale serve` adds for the owner's browser on another device. */
const serveHeaders = (overrides: Record<string, string | Array<string> | undefined> = {}) => {
  const headers: Record<string, string | Array<string>> = {};
  for (const [name, value] of Object.entries({
    host: "my-pc.my-tailnet.ts.net:8444",
    "x-forwarded-for": "100.101.102.103",
    "x-forwarded-host": "my-pc.my-tailnet.ts.net:8444",
    "x-forwarded-proto": "https",
    "tailscale-user-login": OWNER,
    "tailscale-user-name": "Synthetic Owner",
    ...overrides,
  })) {
    if (value !== undefined) headers[name] = value;
  }
  return headers;
};

interface Answer {
  readonly status: number;
  readonly headers: NodeHttp.IncomingHttpHeaders;
  readonly body: string;
}

/** One request over a fresh connection; an accepted upgrade answers 101 and is closed at once. */
const send = (
  port: number,
  options: {
    readonly method?: string;
    readonly path: string;
    readonly headers?: Record<string, string | Array<string>>;
    readonly body?: unknown;
  },
) =>
  Effect.promise(
    () =>
      new Promise<Answer>((resolve, reject) => {
        const body = options.body === undefined ? undefined : JSON.stringify(options.body);
        const request = NodeHttp.request(
          {
            host: "127.0.0.1",
            port,
            method: options.method ?? "GET",
            path: options.path,
            agent: false,
            headers: {
              ...(body === undefined ? {} : { "content-type": "application/json" }),
              ...options.headers,
            },
          },
          (response) => {
            let text = "";
            response.setEncoding("utf8");
            response.on("data", (chunk: string) => (text += chunk));
            response.on("end", () =>
              resolve({ status: response.statusCode ?? 0, headers: response.headers, body: text }),
            );
          },
        );
        request.on("upgrade", (response, socket) => {
          socket.destroy();
          resolve({ status: response.statusCode ?? 0, headers: response.headers, body: "" });
        });
        request.on("error", reject);
        request.end(body);
      }),
  );

const upgradeHeaders = {
  connection: "Upgrade",
  upgrade: "websocket",
  "sec-websocket-key": Buffer.from("synthetic-key-12345").toString("base64"),
  "sec-websocket-version": "13",
};

const json = (answer: Answer): unknown => JSON.parse(answer.body);

const expectRefused = (answer: Answer, label: string) => {
  expect(answer.status, label).toBe(403);
  expect(answer.headers["cache-control"], label).toBe("no-store");
  expect(json(answer), label).toEqual({
    error: { code: "remote_refused", message: "This engine does not accept this remote request." },
    detail: "This engine does not accept this remote request.",
  });
};

const LOOPBACK_ONLY_MESSAGE = "This route only answers requests made directly from this machine.";

/** The answer of the section 6 routes, which the gate gives every proxied request while off. */
const expectLoopbackOnly = (answer: Answer, label: string) => {
  expect(answer.status, label).toBe(403);
  expect(answer.headers["cache-control"], label).toBe("no-store");
  expect(answer.headers["set-cookie"], label).toBeUndefined();
  expect(json(answer), label).toEqual({
    error: { code: "loopback_only", message: LOOPBACK_ONLY_MESSAGE },
    detail: LOOPBACK_ONLY_MESSAGE,
  });
};

/**
 * The auth routes, the Nabla routes and a stand-in for `/ws` behind CORS and the remote gate, in
 * the order the server provides them, on a loopback port. Logs and spans are recorded. While
 * `peer.address` is set, new connections report it as their TCP peer, as another device would.
 */
const serve = Effect.fn(function* (environment: Record<string, string>) {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const directory = yield* fileSystem.makeTempDirectoryScoped({
    prefix: "nabla-engine-nabla-remote-",
  });
  const secretFile = path.join(directory, "embed.secret");
  yield* fileSystem.writeFileString(secretFile, SECRET);

  const records: Array<unknown> = [];
  const warnings: Array<unknown> = [];
  const logger = Logger.make(({ logLevel, message }) => {
    records.push(message);
    if (logLevel === "Warn") warnings.push(message);
  });
  const tracer = Tracer.make({
    span: (options) => {
      const span = new Tracer.NativeSpan(options);
      const end = span.end.bind(span);
      span.end = (endTime, exit) => {
        end(endTime, exit);
        records.push({ span: span.name, attributes: Object.fromEntries(span.attributes) });
      };
      return span;
    },
  });
  let wsReached = 0;
  const peer: { address: string | undefined } = { address: undefined };
  const createServer = () => {
    const server = NodeHttp.createServer();
    server.on("connection", (socket) => {
      if (peer.address !== undefined) {
        Object.defineProperty(socket, "remoteAddress", { value: peer.address });
      }
    });
    return server;
  };

  const layerServerConfig = ServerConfig.layerTest(process.cwd(), {
    prefix: "nabla-engine-nabla-remote-",
  });
  const layerConfig = NablaConfig.layer.pipe(
    Layer.provide(
      ConfigProvider.layer(
        ConfigProvider.fromEnv({ env: { NABLA_EMBED_SECRET_FILE: secretFile, ...environment } }),
      ),
    ),
  );
  const layerEnvironmentAuth = EnvironmentAuth.layer.pipe(
    Layer.provide(ManagedPolicy.layerTest()),
    Layer.provide(SqlitePersistence.layerMemory),
    Layer.provideMerge(ServerSecretStore.layer),
    Layer.provideMerge(ServerEnvironment.layerIdentity),
  );
  const layerWs = HttpRouter.add(
    "GET",
    "/ws",
    Effect.sync(() => {
      wsReached += 1;
      return HttpServerResponse.text("reached");
    }),
  );
  const layerApp = Layer.mergeAll(
    HttpApiBuilder.layer(AuthTestApi).pipe(
      Layer.provide(AuthHttp.layer),
      Layer.provide(AuthHttp.layerAuthenticatedAuth),
    ),
    NablaHttp.layer.pipe(HttpRouter.provideRequest(EmbedTicket.layer)),
    layerWs,
  ).pipe(Layer.provide(ServerHttp.layerBrowserApiCors), Layer.provide(NablaRemoteAccess.layerGate));
  const context = yield* Layer.build(
    HttpRouter.serve(layerApp, { disableListenLog: true, disableLogger: true }).pipe(
      Layer.provideMerge(NodeHttpServer.layer(createServer, { port: 0, host: "127.0.0.1" })),
      Layer.provideMerge(NablaRemoteAccess.layer),
      Layer.provideMerge(layerConfig),
      Layer.provideMerge(layerEnvironmentAuth),
      Layer.provideMerge(layerServerConfig),
      Layer.provide(HttpPlatform.layer.pipe(Layer.provideMerge(Etag.layerWeak))),
      Layer.provide(Logger.layer([logger], { mergeWithExisting: false })),
      Layer.provide(Layer.succeed(Tracer.Tracer, tracer)),
    ),
  );
  const address = Context.get(context, HttpServer.HttpServer).address;
  if (address._tag === "UnixPathAddress") return yield* Effect.die("expected a TCP address");
  return {
    port: address.port,
    environmentAuth: Context.get(context, EnvironmentAuth.EnvironmentAuth),
    records,
    warnings,
    wsReached: () => wsReached,
    peer,
  };
});

const pairingCredential = (environmentAuth: EnvironmentAuth.EnvironmentAuth["Service"]) =>
  environmentAuth
    .createPairingLink({
      scopes: AuthStandardClientScopes,
      ttl: Duration.minutes(2),
      label: "synthetic pair",
    })
    .pipe(Effect.map((issued) => issued.credential));

const layerPlatform = Layer.mergeAll(NodeServices.layer, NodeCrypto.layer);

describe("remote browsers (interface 6b)", () => {
  it.effect("are all refused while remote access is off, before CORS, every route and /ws", () =>
    Effect.gen(function* () {
      // Unset, and an origin without logins (an empty allow-list): both are off.
      for (const environment of [{}, { NABLA_REMOTE_ORIGIN: REMOTE }]) {
        const { port, environmentAuth, records, warnings, wsReached } = yield* serve(environment);
        const label = JSON.stringify(environment);
        let refused = 0;
        const refuse = (name: string, options: Parameters<typeof send>[1]) =>
          send(port, options).pipe(
            Effect.map((answer) => {
              expectLoopbackOnly(answer, `${label} ${name}`);
              refused += 1;
            }),
          );

        // The tailscale serve shape of a listed and of a stranger's login, and one marker alone.
        for (const [name, headers] of [
          ["owner", serveHeaders()],
          ["stranger", serveHeaders({ "tailscale-user-login": STRANGER })],
          ["x-forwarded-for alone", { "x-forwarded-for": "127.0.0.1" }],
          ["via alone", { via: "1.1 synthetic-proxy" }],
          ["upper-case name", { "X-Real-IP": "100.101.102.103" }],
        ] as const) {
          yield* refuse(`${name} session`, { path: "/api/auth/session", headers });
          yield* refuse(`${name} page`, { path: "/", headers });
        }
        // The section 6 routes keep their own answer: the gate's is the same.
        for (const [method, path] of [
          ["GET", "/api/nabla/health"],
          ["POST", "/api/nabla/embed-ticket"],
        ] as const) {
          yield* refuse(path, {
            method,
            path,
            headers: { ...serveHeaders(), "x-nabla-embed-secret": SECRET },
          });
        }
        yield* refuse("preflight", {
          method: "OPTIONS",
          path: "/api/auth/session",
          headers: {
            ...serveHeaders({ origin: REMOTE }),
            "access-control-request-method": "GET",
          },
        });
        yield* refuse("upgrade", {
          path: "/ws",
          headers: { ...serveHeaders({ origin: REMOTE }), ...upgradeHeaders },
        });
        // A proxied sign-in is refused before the handler, so the credential stays unspent.
        const credential = yield* pairingCredential(environmentAuth);
        yield* refuse("sign-in", {
          method: "POST",
          path: "/api/auth/browser-session",
          headers: serveHeaders({ origin: REMOTE }),
          body: { credential },
        });
        expect(wsReached(), label).toBe(0);

        // Made directly on this machine: as before.
        const session = yield* send(port, { path: "/api/auth/session" });
        expect(session.status, label).toBe(200);
        expect(json(session), label).toMatchObject({ authenticated: false });
        expect((yield* send(port, { path: "/api/nabla/health" })).status, label).toBe(200);
        const preflight = yield* send(port, {
          method: "OPTIONS",
          path: "/api/auth/session",
          headers: {
            origin: "http://127.0.0.1:43733",
            "access-control-request-method": "GET",
          },
        });
        expect(preflight.status, label).toBe(204);
        const signIn = yield* send(port, {
          method: "POST",
          path: "/api/auth/browser-session",
          body: { credential },
        });
        expect(signIn.status, label).toBe(200);
        expect((yield* send(port, { path: "/ws" })).status, label).toBe(200);
        expect(wsReached(), label).toBe(1);

        // One warning per refusal, naming the reason and nothing from the request.
        expect(warnings, label).toEqual(
          Array.from({ length: refused }, () => [
            "Refused a remote request.",
            { reason: "remote_off" },
          ]),
        );
        const rendered = JSON.stringify(records);
        for (const value of [OWNER, STRANGER, credential, SECRET]) {
          expect(rendered, label).not.toContain(value);
        }
        expect(rendered, label).not.toMatch(/http\.request\.header\./u);
      }
    }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect(
    "refuse a peer that is not loopback in either mode, before CORS, every route and /ws",
    () =>
      Effect.gen(function* () {
        for (const [environment, expectAnswer] of [
          [{}, expectLoopbackOnly],
          [remoteEnvironment, expectRefused],
        ] as const) {
          const { port, environmentAuth, records, warnings, wsReached, peer } =
            yield* serve(environment);
          const label = JSON.stringify(environment);
          const credential = yield* pairingCredential(environmentAuth);
          let refused = 0;
          const refuse = (name: string, options: Parameters<typeof send>[1]) =>
            send(port, options).pipe(
              Effect.map((answer) => {
                expectAnswer(answer, `${label} ${name}`);
                refused += 1;
              }),
            );

          // What a server bound wider than loopback gets from another device: no forwarding header,
          // and any Host the client likes.
          peer.address = "100.101.102.103";
          const local = "http://127.0.0.1:43733";
          yield* refuse("session", { path: "/api/auth/session" });
          yield* refuse("session as this machine", {
            path: "/api/auth/session",
            headers: { host: "127.0.0.1:43773", origin: local },
          });
          yield* refuse("page", { path: "/" });
          yield* refuse("health", { path: "/api/nabla/health" });
          yield* refuse("preflight", {
            method: "OPTIONS",
            path: "/api/auth/session",
            headers: { origin: local, "access-control-request-method": "GET" },
          });
          yield* refuse("upgrade", { path: "/ws", headers: { origin: local, ...upgradeHeaders } });
          yield* refuse("sign-in", {
            method: "POST",
            path: "/api/auth/browser-session",
            headers: { origin: local },
            body: { credential },
          });
          yield* refuse("tailscale serve shape", {
            path: "/api/auth/session",
            headers: serveHeaders(),
          });
          expect(wsReached(), label).toBe(0);

          // From this machine again: the handler never ran, so the credential is unspent.
          peer.address = undefined;
          const signIn = yield* send(port, {
            method: "POST",
            path: "/api/auth/browser-session",
            body: { credential },
          });
          expect(signIn.status, label).toBe(200);

          expect(warnings, label).toEqual(
            Array.from({ length: refused }, () => [
              "Refused a remote request.",
              { reason: "not_loopback_peer" },
            ]),
          );
          const rendered = JSON.stringify(records);
          for (const value of [OWNER, credential, SECRET]) {
            expect(rendered, label).not.toContain(value);
          }
        }
      }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect("let only a listed tailnet login through the gate, before CORS and /ws", () =>
    Effect.gen(function* () {
      const { port, wsReached } = yield* serve(remoteEnvironment);

      const allowed = yield* send(port, { path: "/api/auth/session", headers: serveHeaders() });
      expect(allowed.status).toBe(200);
      expect(json(allowed)).toMatchObject({ authenticated: false });
      // Not proxied: unchanged.
      expect((yield* send(port, { path: "/api/nabla/health" })).status).toBe(200);

      const refusals = [
        ["wrong login", serveHeaders({ "tailscale-user-login": STRANGER })],
        ["missing login", serveHeaders({ "tailscale-user-login": undefined })],
        ["duplicate login", serveHeaders({ "tailscale-user-login": [OWNER, OWNER] })],
        ["funnel", serveHeaders({ "tailscale-funnel-request": "?1" })],
        ["origin mismatch", serveHeaders({ origin: "https://other-pc.my-tailnet.ts.net:8444" })],
      ] as const;
      for (const [label, headers] of refusals) {
        expectRefused(yield* send(port, { path: "/api/auth/session", headers }), label);
      }
      expectRefused(
        yield* send(port, {
          method: "OPTIONS",
          path: "/api/auth/session",
          headers: serveHeaders({
            "tailscale-user-login": STRANGER,
            origin: REMOTE,
            "access-control-request-method": "GET",
          }),
        }),
        "preflight",
      );
      expectRefused(
        yield* send(port, {
          path: "/ws",
          headers: {
            ...serveHeaders({ "tailscale-user-login": STRANGER, origin: REMOTE }),
            ...upgradeHeaders,
          },
        }),
        "upgrade",
      );
      expectRefused(
        yield* send(port, {
          method: "POST",
          path: "/api/nabla/embed-ticket",
          headers: serveHeaders({ origin: REMOTE, "x-nabla-embed-secret": SECRET }),
        }),
        "embed ticket",
      );
      for (const path of [
        "/api/nabla-engine-connect/mint-credential",
        "/API/NABLA-ENGINE-CONNECT/mint-credential",
      ]) {
        expectRefused(
          yield* send(port, {
            method: "POST",
            path,
            headers: serveHeaders({ origin: REMOTE }),
            body: {},
          }),
          path,
        );
      }
      expect(wsReached()).toBe(0);
    }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect("sign a remote browser in only with a ticket Nabla had issued, once", () =>
    Effect.gen(function* () {
      const { port, environmentAuth, records } = yield* serve(remoteEnvironment);
      const remote = serveHeaders({ origin: REMOTE });

      // Nabla's backend asks for the ticket directly, as interface 6 says.
      const ticket = yield* send(port, {
        method: "POST",
        path: "/api/nabla/embed-ticket",
        headers: { "x-nabla-embed-secret": SECRET },
      });
      expect(ticket.status).toBe(200);
      const ticketPath = (json(ticket) as { readonly path: string }).path;
      const credential = getPairingTokenFromUrl(new URL(ticketPath, REMOTE))!;

      const signIn = yield* send(port, {
        method: "POST",
        path: "/api/auth/browser-session",
        headers: remote,
        body: { credential },
      });
      expect(signIn.status).toBe(200);
      const cookie = (signIn.headers["set-cookie"] ?? []).find((value) =>
        value.startsWith("nabla_engine_session_"),
      );
      expect(cookie).toMatch(/;\s*Secure/iu);
      expect(cookie).toMatch(/;\s*HttpOnly/iu);
      const session = yield* send(port, {
        path: "/api/auth/session",
        headers: serveHeaders({ cookie: cookie!.split(";", 1)[0]! }),
      });
      expect(json(session)).toMatchObject({ authenticated: true });

      const replay = yield* send(port, {
        method: "POST",
        path: "/api/auth/browser-session",
        headers: remote,
        body: { credential },
      });
      expect(replay.status).toBe(401);
      expect(json(replay)).toMatchObject({ code: "auth_invalid", reason: "invalid_credential" });

      // A credential Nabla did not issue: refused when proxied, accepted on this machine.
      const paired = yield* pairingCredential(environmentAuth);
      const proxiedPair = yield* send(port, {
        method: "POST",
        path: "/api/auth/browser-session",
        headers: remote,
        body: { credential: paired },
      });
      expect(proxiedPair.status).toBe(401);
      expect(json(proxiedPair)).toMatchObject({ reason: "invalid_credential" });
      const localPair = yield* send(port, {
        method: "POST",
        path: "/api/auth/browser-session",
        body: { credential: paired },
      });
      expect(localPair.status).toBe(200);

      // A refusal and the sign-in are each one line, without the login, a credential or the secret.
      expectRefused(
        yield* send(port, {
          path: "/api/auth/session",
          headers: serveHeaders({ "tailscale-user-login": STRANGER }),
        }),
        "stranger",
      );
      const rendered = JSON.stringify(records);
      for (const value of [OWNER, STRANGER, credential, paired, SECRET]) {
        expect(rendered).not.toContain(value);
      }
      expect(rendered).not.toMatch(/http\.request\.header\./u);
      const lines = records.flatMap((record) => (Array.isArray(record) ? [record[0]] : []));
      expect(
        lines.filter((line) => line === "Signed in a remote browser with a Nabla ticket."),
      ).toHaveLength(1);
      expect(records).toContainEqual(["Refused a remote request.", { reason: "login" }]);
    }).pipe(Effect.provide(layerPlatform)),
  );

  // Nabla (P15): keep the remote deny-list in lockstep with declared server routes so a rename
  // cannot silently orphan a deny-list prefix.
  it("matches every remote deny-list prefix against a declared server route", () => {
    const httpApiPaths: Array<string> = [];
    for (const group of Object.values(EnvironmentHttpApi.groups)) {
      for (const endpoint of Object.values(group.endpoints)) {
        httpApiPaths.push(endpoint.path);
      }
    }
    const declaredRoutes = [
      ...httpApiPaths,
      MCP_HTTP_PATH,
      GUEST_ROUTE_PREFIX,
      WEBHOOK_ROUTE_PREFIX,
      NABLA_ACTIVE_THREADS_ROUTE,
      // Registered directly by apps/server/src/auth/mcpOAuthHttp.ts.
      "/oauth/authorize",
      "/connect-agent",
      "/approve-agent",
    ];
    for (const denied of REFUSED_PATHS) {
      const matched = declaredRoutes.some(
        (route) => route === denied || route.startsWith(`${denied}/`),
      );
      expect(matched, `REFUSED_PATHS entry ${denied} matches no declared route`).toBe(true);
    }
    const prefixMatched = declaredRoutes.some((route) => route.startsWith(REFUSED_PATH_PREFIX));
    expect(
      prefixMatched,
      `REFUSED_PATH_PREFIX ${REFUSED_PATH_PREFIX} matches no declared route`,
    ).toBe(true);
  });
});

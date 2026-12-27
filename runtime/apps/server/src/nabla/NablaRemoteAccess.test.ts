// Drives the 4-mode NablaRemoteAccess gate (D667 + D684) over a real loopback socket to verify
// timing-safe Connect tunnel secret verification, HTTP and /ws upgrade enforcement, Cookie
// rejection on Mode 3/4, Direct Private IP filtering, and zero D667 regression.
// @effect-diagnostics nodeBuiltinImport:off
import * as NodeCrypto from "node:crypto";
import * as NodeHttp from "node:http";

import * as EffectNodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  AuthStandardClientScopes,
  EnvironmentHttpApi,
  EnvironmentId,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import { X_NABLA_CONNECT_TUNNEL_HEADER } from "@nabla-engine/shared/nablaRemoteAccess";
import * as ConfigProvider from "effect/ConfigProvider";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Logger from "effect/Logger";
import * as Path from "effect/Path";
import * as Redacted from "effect/Redacted";
import * as Etag from "effect/http/Etag";
import * as HttpPlatform from "effect/http/HttpPlatform";
import * as HttpServer from "effect/http/HttpServer";
import {
  HttpRouter,
  HttpServerRequest,
  HttpServerRespondable,
  HttpServerResponse,
} from "effect/http";
import * as HttpApi from "effect/http-api/HttpApi";
import * as HttpApiBuilder from "effect/http-api/HttpApiBuilder";
import { describe } from "vite-plus/test";

import * as EnvironmentAuth from "../auth/EnvironmentAuth.ts";
import * as AuthHttp from "../auth/http.ts";
import * as McpOAuth from "../auth/McpOAuth.ts";
import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as EnvironmentKeys from "../cloud/environmentKeys.ts";
import * as ServerConfig from "../config.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as ServerHttp from "../http.ts";
import * as McpHttpServer from "../mcp/McpHttpServer.ts";
import type * as McpInvocationContext from "../mcp/McpInvocationContext.ts";
import * as McpSessionRegistry from "../mcp/McpSessionRegistry.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ManagedPolicy from "../policy/ManagedPolicy.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as EmbedTicket from "./EmbedTicket.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaRemoteAccess from "./NablaRemoteAccess.ts";
import * as NablaHttp from "./http.ts";

const EMBED_SECRET = `test-embed-secret-${"a".repeat(32)}`;
const TUNNEL_SECRET = `test-tunnel-secret-${"b".repeat(32)}`;
const PROVIDER_MCP_TOKEN = `providermcp${"c".repeat(24)}`;
const REMOTE = "https://workstation.my-tailnet.ts.net:8444";
const SHELL = "https://workstation.my-tailnet.ts.net:8443";
const OWNER = "alex@example.com";

class ConnectTestApi extends HttpApi.make("environment")
  .add(EnvironmentHttpApi.groups.metadata)
  .add(EnvironmentHttpApi.groups.auth) {}

interface Answer {
  readonly status: number;
  readonly headers: NodeHttp.IncomingHttpHeaders;
  readonly body: string;
}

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
  "sec-websocket-key": Buffer.from("0123456789abcdef").toString("base64"),
  "sec-websocket-version": "13",
};

const json = (answer: Answer): unknown => JSON.parse(answer.body);

const serve = Effect.fn(function* (options: {
  readonly env?: Record<string, string>;
  readonly tunnelSecretContent?: string | null;
  readonly linkedEnvironmentsEnabled?: boolean;
  readonly authenticateWsRpc?: boolean;
  readonly mountStaticUi?: boolean;
  readonly runtimeBasePath?: string;
}) {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const directory = yield* fileSystem.makeTempDirectoryScoped({
    prefix: "nabla-engine-connect-gate-",
  });
  const embedSecretFile = path.join(directory, "embed.secret");
  yield* fileSystem.writeFileString(embedSecretFile, EMBED_SECRET);
  const tunnelSecretFile = path.join(directory, "tunnel.secret");
  if (options.tunnelSecretContent !== null) {
    yield* fileSystem.writeFileString(
      tunnelSecretFile,
      options.tunnelSecretContent ?? `${TUNNEL_SECRET}\n`,
    );
  }
  const staticDir = path.join(directory, "static");
  if (options.mountStaticUi) {
    yield* fileSystem.makeDirectory(path.join(staticDir, "assets"), { recursive: true });
    yield* fileSystem.writeFileString(
      path.join(staticDir, "index.html"),
      "<!doctype html><title>Nabla Engine UI</title><body>SPA SHELL</body>",
    );
    yield* fileSystem.writeFileString(
      path.join(staticDir, "assets", "app.js"),
      "console.log('ui');",
    );
  }

  const warnings: Array<unknown> = [];
  const logger = Logger.make(({ logLevel, message }) => {
    if (logLevel === "Warn") warnings.push(message);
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

  const env: Record<string, string> = {
    NABLA_EMBED_SECRET_FILE: embedSecretFile,
    ...(options.tunnelSecretContent === null
      ? {}
      : { NABLA_CONNECT_TUNNEL_SECRET_FILE: tunnelSecretFile }),
    ...options.env,
  };

  const layerBaseServerConfig = ServerConfig.layerTest(process.cwd(), {
    prefix: "nabla-engine-connect-gate-",
  });
  const layerServerConfig =
    options.mountStaticUi || options.runtimeBasePath !== undefined
      ? Layer.effect(
          ServerConfig.ServerConfig,
          Effect.map(ServerConfig.ServerConfig, (base) =>
            ServerConfig.ServerConfig.of({
              ...base,
              ...(options.mountStaticUi ? { staticDir } : {}),
              ...(options.runtimeBasePath !== undefined
                ? { runtimeBasePath: options.runtimeBasePath }
                : {}),
            }),
          ),
        ).pipe(Layer.provide(layerBaseServerConfig))
      : layerBaseServerConfig;
  const layerConfig = NablaConfig.layer.pipe(
    Layer.provide(ConfigProvider.layer(ConfigProvider.fromEnv({ env }))),
  );
  const layerSettings = ServerSettings.layerTest({
    linkedEnvironmentsEnabled: options.linkedEnvironmentsEnabled ?? false,
  });
  const layerEnvironmentAuth = Layer.merge(EnvironmentAuth.layer, EnvironmentKeys.layer).pipe(
    Layer.provide(ManagedPolicy.layerTest()),
    Layer.provide(SqlitePersistence.layerMemory),
    Layer.provideMerge(ServerEnvironment.layer),
    Layer.provideMerge(ServerSecretStore.layer),
  );
  const layerWs = HttpRouter.add(
    "GET",
    "/ws",
    Effect.gen(function* () {
      if (options.authenticateWsRpc) {
        const request = yield* HttpServerRequest.HttpServerRequest;
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const session = yield* serverAuth.authenticateWebSocketUpgrade(request, "rpc").pipe(
          Effect.catchIf(EnvironmentAuth.isServerAuthCredentialError, (error) =>
            AuthHttp.failEnvironmentAuthInvalid(
              EnvironmentAuth.serverAuthCredentialReason(error),
              EnvironmentAuth.serverAuthDpopFailureReason(error),
            ),
          ),
          Effect.catchIf(EnvironmentAuth.isServerAuthInternalError, (error) =>
            AuthHttp.failEnvironmentInternal("internal_error", error),
          ),
        );
        wsReached += 1;
        return HttpServerResponse.jsonUnsafe({ ok: true, sessionId: session.sessionId });
      }
      wsReached += 1;
      return HttpServerResponse.text("ws-ok");
    }).pipe(
      Effect.catchTags({
        EnvironmentAuthInvalidError: HttpServerRespondable.toResponse,
        EnvironmentInternalError: HttpServerRespondable.toResponse,
      }),
    ),
  );
  const layerMcpProviderRegistry = Layer.mock(McpSessionRegistry.McpSessionRegistry)({
    resolve: (token) =>
      Effect.succeed(
        token === PROVIDER_MCP_TOKEN
          ? {
              environmentId: EnvironmentId.make("env-test"),
              requestNamespace: "provider:test",
              thread: {
                threadId: ThreadId.make("thread-test"),
                providerSessionId: "provider-session-1",
                providerInstanceId: ProviderInstanceId.make("provider-test"),
              },
              client: undefined,
              capabilities: new Set<McpInvocationContext.McpCapability>(["orchestration"]),
              issuedAt: 1_700_000_000_000,
            }
          : undefined,
      ),
  });
  const layerApp = Layer.mergeAll(
    HttpApiBuilder.layer(ConnectTestApi).pipe(
      Layer.provide(ServerHttp.layerServerEnvironmentHttpApi),
      Layer.provide(AuthHttp.layer),
      Layer.provide(AuthHttp.layerAuthenticatedAuth),
    ),
    NablaHttp.layer.pipe(HttpRouter.provideRequest(EmbedTicket.layer)),
    layerWs,
    McpHttpServer.layerMcpTransport(Layer.empty).pipe(
      Layer.provide(layerMcpProviderRegistry),
      Layer.provide(McpOAuth.layerMcpClientAuthenticator),
    ),
    ...(options.mountStaticUi ? [ServerHttp.layerStaticAndDevRoute] : []),
  ).pipe(Layer.provide(ServerHttp.layerBrowserApiCors), Layer.provide(NablaRemoteAccess.layerGate));

  const context = yield* Layer.build(
    HttpRouter.serve(layerApp, { disableListenLog: true, disableLogger: true }).pipe(
      Layer.provideMerge(NodeHttpServer.layer(createServer, { port: 0, host: "127.0.0.1" })),
      Layer.provideMerge(NablaRemoteAccess.layer),
      Layer.provideMerge(layerConfig),
      Layer.provideMerge(layerSettings),
      Layer.provideMerge(layerEnvironmentAuth),
      Layer.provideMerge(layerServerConfig),
      Layer.provide(HttpPlatform.layer.pipe(Layer.provideMerge(Etag.layerWeak))),
      Layer.provide(Logger.layer([logger], { mergeWithExisting: false })),
    ),
  );
  const address = Context.get(context, HttpServer.HttpServer).address;
  if (address._tag === "UnixPathAddress") return yield* Effect.die("expected a TCP address");
  return {
    port: address.port,
    peer,
    warnings,
    auth: Context.get(context, EnvironmentAuth.EnvironmentAuth),
    signingKey: Context.get(context, EnvironmentKeys.EnvironmentSigningKey),
    settings: Context.get(context, ServerSettings.ServerSettingsService),
    wsReached: () => wsReached,
  };
});

const layerPlatform = Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer);

describe("NablaRemoteAccess 4-mode gate (D684)", () => {
  it.effect(
    "Mode 3 verifies tunnel secret timing-safely, never falls back to Mode 1, enforces allowlist & rejects cookies on HTTP and /ws",
    () =>
      Effect.gen(function* () {
        const { port, warnings, wsReached } = yield* serve({});

        // Valid secret + allowlisted discovery, auth, and /ws upgrade pass.
        const descriptor = yield* send(port, {
          path: "/.well-known/nabla-engine/environment",
          headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET },
        });
        expect(descriptor.status).toBe(200);
        expect(json(descriptor)).toMatchObject({ environmentId: expect.any(String) });

        const session = yield* send(port, {
          path: "/api/auth/session",
          headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET },
        });
        expect(session.status).toBe(200);

        const wsOk = yield* send(port, {
          path: "/ws?wsTicket=synthetic",
          headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET, ...upgradeHeaders },
        });
        expect(wsOk.status).toBe(200);
        expect(wsReached()).toBe(1);

        // Wrong, empty, different-length, or duplicated tunnel header -> 403 connect_tunnel_invalid (never falls back to Mode 1).
        for (const badHeader of [
          "",
          "   ",
          "short",
          `${TUNNEL_SECRET}x`,
          "synthetic-wrong-secret-00000000000000000000000000000000",
          [TUNNEL_SECRET, TUNNEL_SECRET],
          `${TUNNEL_SECRET}, ${TUNNEL_SECRET}`,
        ]) {
          const httpBad = yield* send(port, {
            path: "/.well-known/nabla-engine/environment",
            headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: badHeader },
          });
          expect(httpBad.status, String(badHeader)).toBe(403);
          expect(json(httpBad), String(badHeader)).toMatchObject({
            error: { code: "connect_tunnel_invalid" },
          });

          const wsBad = yield* send(port, {
            path: "/ws",
            headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: badHeader, ...upgradeHeaders },
          });
          expect(wsBad.status, `ws ${String(badHeader)}`).toBe(403);
          expect(json(wsBad), `ws ${String(badHeader)}`).toMatchObject({
            error: { code: "connect_tunnel_invalid" },
          });
        }
        expect(wsReached()).toBe(1);

        // Cookie header on Mode 3 -> 403 connect_cookie_refused on BOTH HTTP and /ws.
        const cookieHttp = yield* send(port, {
          path: "/api/auth/session",
          headers: {
            [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET,
            cookie: "nabla_engine_session=forged",
          },
        });
        expect(cookieHttp.status).toBe(403);
        expect(json(cookieHttp)).toMatchObject({ error: { code: "connect_cookie_refused" } });

        const cookieWs = yield* send(port, {
          path: "/ws?wsTicket=synthetic",
          headers: {
            [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET,
            cookie: "nabla_engine_session=forged",
            ...upgradeHeaders,
          },
        });
        expect(cookieWs.status).toBe(403);
        expect(json(cookieWs)).toMatchObject({ error: { code: "connect_cookie_refused" } });
        expect(wsReached()).toBe(1);

        // Blocklisted & non-allowlisted paths -> 403 connect_path_refused even with valid tunnel secret and embed secret.
        for (const [method, blockedPath] of [
          ["GET", "/api/nabla/health"],
          ["POST", "/api/nabla/embed-ticket"],
          ["GET", "/api/nabla/connect-info"],
          ["POST", "/api/nabla/connect-pairing-credential"],
          ["POST", "/api/auth/browser-session"],
          ["POST", "/api/auth/bootstrap"],
          ["POST", "/api/auth/connect-devices/approve"],
          ["GET", "/api/connect/link-state"],
          ["POST", "/api/nabla-engine-connect/mint-credential"],
          ["GET", "/"],
          ["GET", "/settings"],
          ["GET", "/index.html"],
        ] as const) {
          const refused = yield* send(port, {
            method,
            path: blockedPath,
            headers: {
              [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET,
              "x-nabla-embed-secret": EMBED_SECRET,
            },
          });
          expect(refused.status, `${method} ${blockedPath}`).toBe(403);
          expect(json(refused), `${method} ${blockedPath}`).toMatchObject({
            error: { code: "connect_path_refused" },
          });
        }

        // Mode 1 (Direct Local without tunnel header) remains unchanged.
        const localHealth = yield* send(port, { path: "/api/nabla/health" });
        expect(localHealth.status).toBe(200);

        // Secrets are never written to warning logs.
        const renderedWarnings = JSON.stringify(warnings);
        expect(renderedWarnings).not.toContain(TUNNEL_SECRET);
        expect(renderedWarnings).not.toContain(EMBED_SECRET);
      }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect("Mode 3 refuses with connect_tunnel_invalid when secret file is unset or empty", () =>
    Effect.gen(function* () {
      const unset = yield* serve({ tunnelSecretContent: null });
      const empty = yield* serve({ tunnelSecretContent: "   \n" });

      for (const { port } of [unset, empty]) {
        const response = yield* send(port, {
          path: "/.well-known/nabla-engine/environment",
          headers: { [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET },
        });
        expect(response.status).toBe(403);
        expect(json(response)).toMatchObject({ error: { code: "connect_tunnel_invalid" } });
      }
    }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect(
    "Mode 4 allows private peers only when NABLA_CONNECT_DIRECT_MODE=private, enforcing allowlist & cookie rejection on HTTP and /ws",
    () =>
      Effect.gen(function* () {
        const { port, peer, wsReached } = yield* serve({
          env: { NABLA_CONNECT_DIRECT_MODE: "private" },
        });

        // Private peers (RFC1918, Tailscale CGNAT, IPv6 ULA) allowed on allowlisted paths & /ws.
        for (const privateIp of [
          "192.168.1.42",
          "10.0.0.15",
          "100.101.102.103",
          "fd7a:115c:a1e0::2",
        ]) {
          peer.address = privateIp;
          const desc = yield* send(port, { path: "/.well-known/nabla-engine/environment" });
          expect(desc.status, privateIp).toBe(200);
        }
        peer.address = "100.101.102.103";
        expect(
          (yield* send(port, { path: "/ws?wsTicket=synthetic", headers: upgradeHeaders })).status,
        ).toBe(200);
        expect(wsReached()).toBe(1);

        // Mode 4 refuses Cookie header & non-allowlisted paths on HTTP and /ws.
        const cookieRefused = yield* send(port, {
          path: "/api/auth/session",
          headers: { cookie: "nabla_engine_session=forged" },
        });
        expect(cookieRefused.status).toBe(403);
        expect(json(cookieRefused)).toMatchObject({ error: { code: "connect_cookie_refused" } });

        const cookieWsRefused = yield* send(port, {
          path: "/ws",
          headers: { cookie: "nabla_engine_session=forged", ...upgradeHeaders },
        });
        expect(cookieWsRefused.status).toBe(403);
        expect(json(cookieWsRefused)).toMatchObject({ error: { code: "connect_cookie_refused" } });
        expect(wsReached()).toBe(1);

        const nablaRefused = yield* send(port, {
          path: "/api/nabla/health",
          headers: { "x-nabla-embed-secret": EMBED_SECRET },
        });
        expect(nablaRefused.status).toBe(403);
        expect(json(nablaRefused)).toMatchObject({ error: { code: "connect_path_refused" } });

        // Public & link-local peers are ALWAYS rejected with 403 even when directMode === "private".
        for (const rejectedIp of ["203.0.113.25", "169.254.169.254", "fe80::1"]) {
          peer.address = rejectedIp;
          const refused = yield* send(port, { path: "/.well-known/nabla-engine/environment" });
          expect(refused.status, rejectedIp).toBe(403);
          const wsRefused = yield* send(port, { path: "/ws", headers: upgradeHeaders });
          expect(wsRefused.status, `ws ${rejectedIp}`).toBe(403);
        }
        expect(wsReached()).toBe(1);
      }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect("preserves D667 Mode 2 tailscale serve browser access unchanged", () =>
    Effect.gen(function* () {
      const { port } = yield* serve({
        env: {
          NABLA_REMOTE_ORIGIN: REMOTE,
          NABLA_REMOTE_LOGINS: OWNER,
          NABLA_FRAME_ANCESTORS: `http://127.0.0.1:5273 ${SHELL}`,
        },
      });
      const allowed = yield* send(port, {
        path: "/api/auth/session",
        headers: {
          host: "workstation.my-tailnet.ts.net:8444",
          "x-forwarded-for": "100.101.102.103",
          "x-forwarded-host": "workstation.my-tailnet.ts.net:8444",
          "x-forwarded-proto": "https",
          "tailscale-user-login": OWNER,
        },
      });
      expect(allowed.status).toBe(200);

      const refused = yield* send(port, {
        path: "/api/auth/session",
        headers: {
          host: "workstation.my-tailnet.ts.net:8444",
          "x-forwarded-for": "100.101.102.103",
          "x-forwarded-host": "workstation.my-tailnet.ts.net:8444",
          "x-forwarded-proto": "https",
          "tailscale-user-login": "stranger@example.com",
        },
      });
      expect(refused.status).toBe(403);
      expect(json(refused)).toMatchObject({ error: { code: "remote_refused" } });
    }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect(
    "never falls back to static UI index.html on Mode 3 or Mode 4 for unregistered, case-variant, or unmatched allowlisted paths",
    () =>
      Effect.gen(function* () {
        const { port, peer } = yield* serve({
          env: { NABLA_CONNECT_DIRECT_MODE: "private" },
          mountStaticUi: true,
        });

        // Mode 1 (Direct Local) proves the static UI fallback IS mounted and serves index.html.
        const localSpa = yield* send(port, { path: "/some-spa-route" });
        expect(localSpa.status).toBe(200);
        expect(localSpa.body).toContain("SPA SHELL");

        const checkConnectRefused = (
          label: string,
          path: string,
          headers: Record<string, string>,
        ) =>
          Effect.gen(function* () {
            const response = yield* send(port, { path, headers });
            expect(response.status, `${label} ${path}`).toBe(403);
            expect(response.body, `${label} ${path}`).not.toContain("SPA SHELL");
            expect(json(response), `${label} ${path}`).toMatchObject({
              error: { code: "connect_path_refused" },
            });
          });

        const probePaths = [
          // Unregistered paths under formerly allowed prefixes
          "/api/orchestration/threads/t1/unregistered",
          "/api/attachments/upload/tok123",
          "/api/assets/single-segment",
          "/api/auth/clients",
          "/api/server/status",
          "/oauth/authorize",
          "/api/environment/descriptor",
          // Case-variants of registered routes
          "/API/auth/session",
          "/api/Auth/Session",
          "/.well-known/NABLA-ENGINE/environment",
          "/api/orchestration/THREADS/t1",
          // Allowlisted path whose API group is NOT mounted on ConnectTestApi -> reaches static handler directly!
          "/api/projects",
          "/api/orchestration/shell",
        ];

        // Mode 3 (Connect Tunneled)
        peer.address = undefined;
        for (const candidate of probePaths) {
          yield* checkConnectRefused("mode3", candidate, {
            [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET,
          });
        }

        // Mode 4 (Direct Private)
        peer.address = "100.101.102.103";
        for (const candidate of probePaths) {
          yield* checkConnectRefused("mode4", candidate, {});
        }
      }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect(
    "enforces linkedEnvironmentsEnabled and MCP OAuth Bearer sessions on Mode 3 & Mode 4 /mcp",
    () =>
      Effect.gen(function* () {
        const { port, peer, auth, settings } = yield* serve({
          env: { NABLA_CONNECT_DIRECT_MODE: "private" },
          linkedEnvironmentsEnabled: false,
        });

        const mcpPeerSession = yield* auth.issueMcpClientSession({
          label: "Remote Peer",
          access: "auto",
          peerLink: true,
          client: { deviceType: "bot" },
        });
        const mcpNonPeerSession = yield* auth.issueMcpClientSession({
          label: "Standalone MCP",
          access: "auto",
          peerLink: false,
          client: { deviceType: "bot" },
        });
        const uiBearerSession = yield* auth.issueSession({
          label: "UI Client",
          scopes: AuthStandardClientScopes,
        });

        const mcpInitializeBody = {
          jsonrpc: "2.0",
          id: 1,
          method: "initialize",
          params: {
            protocolVersion: "2025-06-18",
            capabilities: {},
            clientInfo: { name: "test-client", version: "1.0.0" },
          },
        };
        const callMcp = (token: string, extraHeaders: Record<string, string> = {}) =>
          send(port, {
            method: "POST",
            path: "/mcp",
            headers: {
              accept: "application/json, text/event-stream",
              authorization: `Bearer ${token}`,
              ...extraHeaders,
            },
            body: mcpInitializeBody,
          });

        // Mode 1 accepts local provider sessions even while linkedEnvironmentsEnabled === false.
        const localProvider = yield* callMcp(PROVIDER_MCP_TOKEN);
        expect(localProvider.status).toBe(200);

        const device = "dev_" + "a".repeat(26);
        const relayIssuer = `https://relay.example/v1/devices/${device}/engine`;
        const relayHeaders = {
          [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET,
          "x-nabla-connect-mcp-base": relayIssuer,
        };
        const remote = yield* auth.issueMcpClientSession({
          label: "External app",
          access: "read-only",
          peerLink: false,
          relayIssuer,
          client: { deviceType: "bot" },
        });
        expect((yield* callMcp(remote.token, relayHeaders)).status).toBe(200);
        expect((yield* callMcp(remote.token)).status).toBe(401);
        expect(
          (yield* callMcp(remote.token, {
            ...relayHeaders,
            "x-nabla-connect-mcp-base": relayIssuer.replace(device, "dev_" + "b".repeat(26)),
          })).status,
        ).toBe(401);
        const rejected = yield* callMcp(mcpNonPeerSession.token, relayHeaders);
        expect(rejected.status).toBe(401);
        expect(rejected.headers["www-authenticate"]).toContain(
          `https://relay.example/.well-known/oauth-protected-resource/v1/devices/${device}/engine/mcp`,
        );
        expect((yield* callMcp(PROVIDER_MCP_TOKEN, relayHeaders)).status).toBe(401);
        expect(
          (yield* callMcp(remote.token, { "x-nabla-connect-mcp-base": relayIssuer })).status,
        ).toBe(403);
        expect(
          (yield* send(port, { path: "/api/auth/session", headers: relayHeaders })).status,
        ).toBe(403);

        // With linkedEnvironmentsEnabled === false, BOTH Mode 3 and Mode 4 reject /mcp with 403 linked_environments_off
        // for peer MCP OAuth, non-peer MCP OAuth, and provider sessions alike.
        for (const token of [mcpPeerSession.token, mcpNonPeerSession.token, PROVIDER_MCP_TOKEN]) {
          peer.address = undefined;
          const m3Off = yield* callMcp(token, { [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET });
          expect(m3Off.status, "mode3 off").toBe(403);
          expect(json(m3Off)).toMatchObject({ error: "linked_environments_off" });

          peer.address = "192.168.1.44";
          const m4Off = yield* callMcp(token);
          expect(m4Off.status, "mode4 off").toBe(403);
          expect(json(m4Off)).toMatchObject({ error: "linked_environments_off" });
        }

        // Enable linkedEnvironmentsEnabled: Mode 3 & Mode 4 accept MCP OAuth Bearer sessions,
        // while strictly rejecting provider session tokens and non-MCP UI Bearer sessions.
        yield* settings.updateSettings({ linkedEnvironmentsEnabled: true });

        for (const [modeLabel, setupPeer, extraHeaders] of [
          ["mode3", undefined, { [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET }],
          ["mode4", "fd7a:115c:a1e0::2", {}],
        ] as const) {
          peer.address = setupPeer;
          const providerRejected = yield* callMcp(PROVIDER_MCP_TOKEN, extraHeaders);
          expect(providerRejected.status, `${modeLabel} provider`).toBe(401);
          expect(json(providerRejected)).toMatchObject({ error: "invalid_mcp_credential" });

          const uiBearerRejected = yield* callMcp(uiBearerSession.token, extraHeaders);
          expect(uiBearerRejected.status, `${modeLabel} ui bearer`).toBe(401);
          expect(json(uiBearerRejected)).toMatchObject({ error: "invalid_mcp_credential" });

          const mcpPeerAllowed = yield* callMcp(mcpPeerSession.token, extraHeaders);
          expect(mcpPeerAllowed.status, `${modeLabel} mcp peer`).toBe(200);
        }
      }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect(
    "enforces RPC-audience wsTicket on Mode 3 & Mode 4 /ws upgrades while keeping Mode 1 unchanged",
    () =>
      Effect.gen(function* () {
        const { port, peer, auth, wsReached } = yield* serve({
          env: { NABLA_CONNECT_DIRECT_MODE: "private" },
          authenticateWsRpc: true,
        });

        const session = yield* auth.issueSession({
          label: "Remote UI",
          scopes: AuthStandardClientScopes,
        });
        const rpcTicket = yield* auth.issueWebSocketTicket(session, { use: "rpc" });
        const mediaTicket = yield* auth.issueWebSocketTicket(session, { use: "media" });
        const unscopedTicket = yield* auth.issueWebSocketTicket(session);

        // Mode 1 (Direct Local) still accepts raw Bearer header without wsTicket.
        const localBearer = yield* send(port, {
          path: "/ws",
          headers: { authorization: `Bearer ${session.token}`, ...upgradeHeaders },
        });
        expect(localBearer.status).toBe(200);
        expect(wsReached()).toBe(1);

        // Mode 3 & Mode 4 strictly require an RPC-audience wsTicket.
        let expectedAccepted = 1;
        for (const [modeLabel, setupPeer, extraHeaders] of [
          ["mode3", undefined, { [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET }],
          ["mode4", "10.0.0.12", {}],
        ] as const) {
          peer.address = setupPeer;

          // Missing ticket
          const missing = yield* send(port, {
            path: "/ws",
            headers: { ...extraHeaders, ...upgradeHeaders },
          });
          expect(missing.status, `${modeLabel} missing`).toBe(401);

          // Raw Bearer header without wsTicket -> rejected
          const rawBearer = yield* send(port, {
            path: "/ws",
            headers: {
              authorization: `Bearer ${session.token}`,
              ...extraHeaders,
              ...upgradeHeaders,
            },
          });
          expect(rawBearer.status, `${modeLabel} raw bearer`).toBe(401);

          // Media-audience ticket -> rejected
          const mediaRes = yield* send(port, {
            path: `/ws?wsTicket=${encodeURIComponent(Redacted.value(mediaTicket.ticket))}`,
            headers: { ...extraHeaders, ...upgradeHeaders },
          });
          expect(mediaRes.status, `${modeLabel} media ticket`).toBe(401);

          // Unscoped (legacy) ticket -> rejected
          const unscopedRes = yield* send(port, {
            path: `/ws?wsTicket=${encodeURIComponent(Redacted.value(unscopedTicket.ticket))}`,
            headers: { ...extraHeaders, ...upgradeHeaders },
          });
          expect(unscopedRes.status, `${modeLabel} unscoped ticket`).toBe(401);

          // Valid RPC-audience wsTicket -> accepted!
          const rpcRes = yield* send(port, {
            path: `/ws?wsTicket=${encodeURIComponent(Redacted.value(rpcTicket.ticket))}`,
            headers: { ...extraHeaders, ...upgradeHeaders },
          });
          expect(rpcRes.status, `${modeLabel} rpc ticket`).toBe(200);
          expectedAccepted += 1;
          expect(wsReached()).toBe(expectedAccepted);
        }
      }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect(
    "serves cryptographically verified directProof on /.well-known/nabla-engine/environment?challenge=... across Mode 1, Mode 3, and Mode 4",
    () =>
      Effect.gen(function* () {
        const { port, peer, signingKey } = yield* serve({
          env: { NABLA_CONNECT_DIRECT_MODE: "private" },
        });
        const expectedPublicKey = yield* signingKey.getRawPublicKeyBase64Url();

        for (const [modeLabel, setupPeer, extraHeaders] of [
          ["mode1", undefined, {}],
          ["mode3", undefined, { [X_NABLA_CONNECT_TUNNEL_HEADER]: TUNNEL_SECRET }],
          ["mode4", "100.101.102.103", {}],
        ] as const) {
          peer.address = setupPeer;

          // Omitting `challenge` returns the exact existing descriptor schema without `directProof`.
          const plainRes = yield* send(port, {
            path: "/.well-known/nabla-engine/environment",
            headers: extraHeaders,
          });
          expect(plainRes.status, `${modeLabel} plain`).toBe(200);
          const plainBody = json(plainRes) as Record<string, unknown>;
          expect("directProof" in plainBody).toBe(false);
          expect(typeof plainBody.environmentId).toBe("string");

          // Valid `challenge` returns signed `directProof` verified with NodeCrypto.verify.
          const challenge = NodeCrypto.randomBytes(24).toString("base64url");
          const provedRes = yield* send(port, {
            path: `/.well-known/nabla-engine/environment?challenge=${challenge}`,
            headers: extraHeaders,
          });
          expect(provedRes.status, `${modeLabel} proved`).toBe(200);
          expect(provedRes.headers["cache-control"]).toBe("no-store");
          const provedBody = json(provedRes) as {
            readonly environmentId: string;
            readonly directProof: {
              readonly challenge: string;
              readonly publicKey: string;
              readonly signature: string;
            };
          };
          expect(provedBody.directProof.challenge).toBe(challenge);
          expect(provedBody.directProof.publicKey).toBe(expectedPublicKey);
          expect(Buffer.from(provedBody.directProof.publicKey, "base64url").byteLength).toBe(32);
          const sigBuf = Buffer.from(provedBody.directProof.signature, "base64url");
          expect(sigBuf.byteLength).toBe(64);
          const pubKeyObj = NodeCrypto.createPublicKey({
            key: { kty: "OKP", crv: "Ed25519", x: provedBody.directProof.publicKey },
            format: "jwk",
          });
          const verified = NodeCrypto.verify(
            null,
            Buffer.from(`nabla-direct-v1|${provedBody.environmentId}|${challenge}`, "utf8"),
            pubKeyObj,
            sigBuf,
          );
          expect(verified, `${modeLabel} verify`).toBe(true);

          // Invalid challenges are rejected with 400 across all modes.
          for (const badQuery of [
            "challenge=",
            "challenge=too-short",
            `challenge=${"a".repeat(129)}`,
            "challenge=bad!char@1234567890",
            `challenge=${challenge}&challenge=${challenge}`,
          ]) {
            const badRes = yield* send(port, {
              path: `/.well-known/nabla-engine/environment?${badQuery}`,
              headers: extraHeaders,
            });
            expect(badRes.status, `${modeLabel} ${badQuery}`).toBe(400);
          }
        }
      }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect(
    "enforces REFUSED_PATHS and one-time Nabla embed ticket over single-origin remote proxy headers",
    () =>
      Effect.gen(function* () {
        const { port, auth } = yield* serve({ runtimeBasePath: "/api/runtime" });
        const remoteHeaders = {
          "x-nabla-runtime-base-url": `${SHELL}/api/runtime`,
          "x-nabla-runtime-remote": "1",
        };

        // REFUSED_PATHS are blocked even from loopback when carrying single-origin proxy headers.
        for (const blockedPath of [
          "/api/nabla/health",
          "/api/nabla/embed-ticket",
          "/api/connect/link-state",
          "/oauth/token",
          "/mcp",
          "/api/auth/pairing-token",
        ]) {
          const res = yield* send(port, { path: blockedPath, headers: remoteHeaders });
          expect(res.status, blockedPath).toBe(403);
        }

        // X-Nabla-Runtime-Remote without X-Nabla-Runtime-Base-Url is refused.
        const missingBase = yield* send(port, {
          path: "/api/auth/session",
          headers: { "x-nabla-runtime-remote": "1" },
        });
        expect(missingBase.status).toBe(403);

        // Browser sign-in over single-origin remote proxy refuses non-Nabla pairing tokens.
        const regularLink = yield* auth.createPairingLink({
          label: "Direct pairing",
          scopes: AuthStandardClientScopes,
        });
        const nonTicketBootstrap = yield* send(port, {
          method: "POST",
          path: "/api/auth/browser-session",
          headers: remoteHeaders,
          body: { credential: regularLink.credential },
        });
        expect(nonTicketBootstrap.status).toBe(401);

        // Mint a Nabla embed ticket over direct loopback, then redeem it once over remote proxy.
        const ticketRes = yield* send(port, {
          method: "POST",
          path: "/api/nabla/embed-ticket",
          headers: { "x-nabla-embed-secret": EMBED_SECRET },
          body: {},
        });
        expect(ticketRes.status).toBe(200);
        const ticketPath = (json(ticketRes) as { readonly path: string }).path;
        const hashToken = new URL(ticketPath, "http://127.0.0.1:43733").hash.replace(
          /^#token=/u,
          "",
        );
        expect(hashToken.length).toBeGreaterThan(0);

        const remoteSignIn = yield* send(port, {
          method: "POST",
          path: "/api/auth/browser-session",
          headers: remoteHeaders,
          body: { credential: hashToken },
        });
        expect(remoteSignIn.status).toBe(200);
        const matchingSetCookies = remoteSignIn.headers["set-cookie"] ?? [];
        expect(matchingSetCookies.length).toBeGreaterThan(0);
        for (const cookie of matchingSetCookies) {
          expect(cookie).toMatch(/;\s*Secure/i);
        }

        // Mismatched X-Nabla-Runtime-Base-Url mount does NOT promote cookie to Secure.
        const secondTicketRes = yield* send(port, {
          method: "POST",
          path: "/api/nabla/embed-ticket",
          headers: { "x-nabla-embed-secret": EMBED_SECRET },
          body: {},
        });
        expect(secondTicketRes.status).toBe(200);
        const secondToken = new URL(
          (json(secondTicketRes) as { readonly path: string }).path,
          "http://127.0.0.1:43733",
        ).hash.replace(/^#token=/u, "");
        const mismatchedSignIn = yield* send(port, {
          method: "POST",
          path: "/api/auth/browser-session",
          headers: {
            "x-nabla-runtime-base-url": `${SHELL}/wrong-mount`,
            "x-nabla-runtime-remote": "1",
          },
          body: { credential: secondToken },
        });
        expect(mismatchedSignIn.status).toBe(200);
        const mismatchedSetCookies = mismatchedSignIn.headers["set-cookie"] ?? [];
        expect(mismatchedSetCookies.length).toBeGreaterThan(0);
        for (const cookie of mismatchedSetCookies) {
          expect(cookie).not.toMatch(/;\s*Secure/i);
        }

        // Replaying the same ticket is rejected.
        const replay = yield* send(port, {
          method: "POST",
          path: "/api/auth/browser-session",
          headers: remoteHeaders,
          body: { credential: hashToken },
        });
        expect(replay.status).toBe(401);
      }).pipe(Effect.provide(layerPlatform)),
  );
});

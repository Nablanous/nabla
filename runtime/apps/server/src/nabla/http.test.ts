// @effect-diagnostics nodeBuiltinImport:off
import * as NodeCrypto from "node:crypto";
import * as NodeHttp from "node:http";
import * as EffectNodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { WebSocket } from "@effect/platform-node/NodeWS";
import { expect, it } from "@effect/vitest";
import {
  AuthAccessTokenType,
  AuthEnvironmentBootstrapTokenType,
  AuthStandardClientScopes,
  AuthTokenExchangeGrantType,
  EnvironmentHttpApi,
  EnvironmentId,
  type ManagedPolicyDocument,
  MCP_PEER_LINK_SOFTWARE_ID,
  OrchestratorMcpFailure,
  type PeerLink,
  type PeerLinkSummary,
  ServerSettingsError,
} from "@nabla-engine/contracts";
import { isLocalLoopbackHost } from "@nabla-engine/shared/hostClassification";
import { X_NABLA_CONNECT_TUNNEL_HEADER } from "@nabla-engine/shared/nablaRemoteAccess";
import { Tool, Toolkit } from "effect/ai";
import * as Cause from "effect/Cause";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Redacted from "effect/Redacted";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";
import * as SqlClient from "effect/sql/SqlClient";
import {
  FetchHttpClient,
  HttpClient,
  HttpClientRequest,
  HttpRouter,
  HttpServer,
  HttpServerRequest,
  HttpServerRespondable,
  HttpServerResponse,
} from "effect/http";
import * as HttpApi from "effect/http-api/HttpApi";
import * as HttpApiBuilder from "effect/http-api/HttpApiBuilder";
import { RpcGroup, RpcSerialization, RpcServer } from "effect/rpc";
import { describe } from "vite-plus/test";

import packageJson from "../../package.json" with { type: "json" };
import { makeDpopKey } from "../auth/dpop.testkit.ts";
import * as EnvironmentAuth from "../auth/EnvironmentAuth.ts";
import * as AuthHttp from "../auth/http.ts";
import * as McpOAuth from "../auth/McpOAuth.ts";
import * as McpOAuthHttp from "../auth/mcpOAuthHttp.ts";
import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as SessionStore from "../auth/SessionStore.ts";
import * as CloudLink from "../cloud/CloudLink.ts";
import * as EnvironmentKeys from "../cloud/environmentKeys.ts";
import * as ServerConfig from "../config.ts";
import * as DirectEndpoints from "../environment/DirectEndpoints.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as ServerHttp from "../http.ts";
import * as McpHttpServer from "../mcp/McpHttpServer.ts";
import * as McpInvocationContext from "../mcp/McpInvocationContext.ts";
import * as McpSessionRegistry from "../mcp/McpSessionRegistry.ts";
import * as McpToolAccess from "../mcp/McpToolAccess.ts";
import * as PeerLinks from "../peer/PeerLinks.ts";
import * as PeerMcpClient from "../peer/PeerMcpClient.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ManagedPolicy from "../policy/ManagedPolicy.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as EmbedTicket from "./EmbedTicket.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaHttp from "./http.ts";

const requestFrom = (peer: string | undefined, headers: Record<string, string> = {}) =>
  HttpServerRequest.fromWeb(
    new Request("http://127.0.0.1:43773/api/nabla/health", { headers }),
  ).modify({ remoteAddress: Option.fromUndefinedOr(peer) });

const configWith = (engineInstance: string | undefined) =>
  NablaConfig.NablaConfig.of({
    configured: false,
    controlPlaneUrl: undefined,
    connectionId: "chat-engine",
    connectionKeyFile: undefined,
    agentPollInterval: Duration.seconds(10),
    embedSecretFile: undefined,
    frameAncestors: [],
    engineInstance,
  });

/**
 * The routes on a loopback test server, with `issue` standing in for the embed ticket service.
 * The secret check accepts what `issue` would issue for, so both see the same secrets.
 */
const serveRoutes = Effect.fn(function* (
  issue: EmbedTicket.EmbedTicket["Service"]["issue"],
  engineInstance?: string,
) {
  const verifySecret: EmbedTicket.EmbedTicket["Service"]["verifySecret"] = (secret) =>
    issue(secret).pipe(
      Effect.asVoid,
      Effect.catchTags({ NablaEmbedTicketIssueError: () => Effect.void }),
    );
  const services = yield* Layer.build(
    HttpRouter.serve(
      NablaHttp.layer.pipe(
        HttpRouter.provideRequest(
          Layer.mergeAll(
            Layer.succeed(
              EmbedTicket.EmbedTicket,
              EmbedTicket.EmbedTicket.of({ verifySecret, issue }),
            ),
            Layer.succeed(NablaConfig.NablaConfig, configWith(engineInstance)),
          ),
        ),
      ),
      { disableListenLog: true, disableLogger: true },
    ).pipe(Layer.provideMerge(NodeHttpServer.layerTest)),
  );
  return Context.get(services, HttpClient.HttpClient);
});

const postTicket = (headers: Record<string, string>, body?: unknown) =>
  HttpClientRequest.post("/api/nabla/embed-ticket").pipe(
    HttpClientRequest.setHeaders(headers),
    body === undefined ? (request) => request : HttpClientRequest.bodyJsonUnsafe(body),
  );

describe("Nabla routes", () => {
  it("count only a direct loopback peer as this machine", () => {
    for (const peer of ["127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1"]) {
      expect(NablaHttp.isDirectLoopbackRequest(requestFrom(peer)), peer).toBe(true);
    }
    for (const peer of [undefined, "192.168.1.20", "10.0.0.5", "::ffff:10.0.0.5", "fe80::1"]) {
      expect(NablaHttp.isDirectLoopbackRequest(requestFrom(peer)), String(peer)).toBe(false);
    }
    for (const header of [
      "forwarded",
      "x-forwarded-for",
      "x-forwarded-host",
      "x-real-ip",
      X_NABLA_CONNECT_TUNNEL_HEADER,
    ]) {
      const relayed = requestFrom("127.0.0.1", { [header]: "203.0.113.9" });
      expect(NablaHttp.isDirectLoopbackRequest(relayed), header).toBe(false);
    }
  });

  it.effect("answers health with the product, engine version and no instance by default", () =>
    Effect.gen(function* () {
      const client = yield* serveRoutes(() => Effect.die("not called"));

      const response = yield* client.execute(HttpClientRequest.get("/api/nabla/health"));

      expect(response.status).toBe(200);
      expect(response.headers["cache-control"]).toBe("no-store");
      expect(yield* response.json).toEqual({
        ok: true,
        product: "Nabla",
        version: packageJson.version,
        instance: null,
      });
    }),
  );

  it.effect("names the instance the engine was started with on health", () =>
    Effect.gen(function* () {
      const instance = "4f0c2a8e-6b1d-4c3e-9a7f-0d2b5e8c1a36";
      const client = yield* serveRoutes(() => Effect.die("not called"), instance);

      const response = yield* client.execute(HttpClientRequest.get("/api/nabla/health"));

      expect(response.status).toBe(200);
      expect(yield* response.json).toMatchObject({ ok: true, product: "Nabla", instance });
    }),
  );

  it.effect("refuses requests a local proxy relays, before reading the secret", () =>
    Effect.gen(function* () {
      let issued = 0;
      const client = yield* serveRoutes(() =>
        Effect.sync(() => {
          issued += 1;
          return { path: "/#token=never", expiresAt: "1970-01-01T00:02:00.000Z" };
        }),
      );
      const relayed = { "x-forwarded-for": "203.0.113.9" };

      const health = yield* client.execute(
        HttpClientRequest.get("/api/nabla/health").pipe(HttpClientRequest.setHeaders(relayed)),
      );
      const ticket = yield* client.execute(
        postTicket({ ...relayed, "x-nabla-embed-secret": "right-secret" }),
      );

      for (const response of [health, ticket]) {
        expect(response.status).toBe(403);
        expect(yield* response.json).toMatchObject({ error: { code: "loopback_only" } });
      }
      expect(issued).toBe(0);
    }),
  );

  it.effect("maps each embed ticket outcome to its status", () =>
    Effect.gen(function* () {
      const presented: Array<string | undefined> = [];
      const client = yield* serveRoutes((secret) => {
        const value = secret === undefined ? undefined : Redacted.value(secret);
        presented.push(value);
        switch (value) {
          case "right-secret":
            return Effect.succeed({ path: "/#token=abc", expiresAt: "1970-01-01T00:02:00.000Z" });
          case "unconfigured":
            return Effect.fail(
              new EmbedTicket.NablaEmbedUnavailableError({ reason: "secret_file_unset" }),
            );
          case "broken":
            return Effect.fail(
              new EmbedTicket.NablaEmbedTicketIssueError({ cause: new Error("database locked") }),
            );
          default:
            return Effect.fail(
              new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }),
            );
        }
      });

      const issued = yield* client.execute(postTicket({ "x-nabla-embed-secret": "right-secret" }));
      expect(issued.status).toBe(200);
      expect(issued.headers["cache-control"]).toBe("no-store");
      expect(yield* issued.json).toEqual({
        path: "/#token=abc",
        expiresAt: "1970-01-01T00:02:00.000Z",
      });

      const outcomes = [
        [{}, 401, "embed_secret_invalid"],
        [{ "x-nabla-embed-secret": "wrong" }, 401, "embed_secret_invalid"],
        [{ "x-nabla-embed-secret": "unconfigured" }, 503, "embed_not_configured"],
        [{ "x-nabla-embed-secret": "broken" }, 500, "embed_ticket_failed"],
      ] as const;
      for (const [headers, status, code] of outcomes) {
        const response = yield* client.execute(postTicket(headers));
        expect(response.status, code).toBe(status);
        expect(yield* response.json).toMatchObject({ error: { code } });
      }
      expect(presented).toEqual([
        // The route checks the secret, then issues.
        "right-secret",
        "right-secret",
        undefined,
        "wrong",
        "unconfigured",
        "broken",
        "broken",
      ]);
    }),
  );

  it.effect("passes a thread to open, refuses another body, and checks the secret first", () =>
    Effect.gen(function* () {
      const requested: Array<unknown> = [];
      const client = yield* serveRoutes((secret, request) =>
        secret !== undefined && Redacted.value(secret) === "right-secret"
          ? Effect.sync(() => {
              // The stub's secret check calls without a body; the route always passes one.
              if (request !== undefined) requested.push(request);
              return { path: "/env/thread-1#token=abc", expiresAt: "1970-01-01T00:02:00.000Z" };
            })
          : Effect.fail(new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" })),
      );
      const secret = { "x-nabla-embed-secret": "right-secret" };

      const opened = yield* client.execute(postTicket(secret, { threadId: "thread-1" }));
      expect(opened.status).toBe(200);
      expect(yield* opened.json).toMatchObject({ path: "/env/thread-1#token=abc" });
      // Nabla's Chat tab posts no body at all.
      expect((yield* client.execute(postTicket(secret))).status).toBe(200);
      expect(requested.slice(-2)).toEqual([{ threadId: "thread-1" }, {}]);
      // A framed settings page comes from the closed list only, and never with a thread.
      expect((yield* client.execute(postTicket(secret, { page: "maintenance" }))).status).toBe(200);
      expect(requested.at(-1)).toEqual({ page: "maintenance" });

      // An engine's setup page (interface 6c); never a Nabla agent's, never with a thread too.
      const engine = yield* client.execute(postTicket(secret, { engine: "codex" }));
      expect(engine.status).toBe(200);
      expect(requested.at(-1)).toEqual({ engine: "codex" });
      requested.pop();

      for (const body of [
        { threadId: "" },
        { threadId: 7 },
        { thread: "thread-1" },
        { page: "providers" },
        { page: "" },
        { page: "chat", threadId: "thread-1" },
        { page: "chat", extra: true },
        { engine: "nabla-del" },
        { engine: "../settings" },
        { engine: "" },
        { engine: "codex", threadId: "thread-1" },
        { page: "chat", engine: "codex" },
      ]) {
        const refused = yield* client.execute(postTicket(secret, body));
        expect(refused.status, JSON.stringify(body)).toBe(400);
        expect(yield* refused.json).toMatchObject({
          error: { code: "invalid_request" },
          detail: expect.any(String),
        });
      }
      const unauthenticated = yield* client.execute(postTicket({}, { threadId: 7 }));
      expect(unauthenticated.status).toBe(401);
      expect(requested).toHaveLength(3);
    }),
  );
});

const CONNECT_SECRET = "synthetic-connect-embed-secret-0123456789abcdef";

const serveConnectRoutes = Effect.fn(function* (options?: {
  readonly directMode?: "off" | "private";
  readonly linkedEnvironmentsEnabled?: boolean;
  readonly promptSuggestionsEnabled?: boolean;
  readonly managedPolicy?: ManagedPolicyDocument;
  readonly wrapAuth?: (
    inner: EnvironmentAuth.EnvironmentAuth["Service"],
  ) => EnvironmentAuth.EnvironmentAuth["Service"];
  readonly wrapSettings?: (
    inner: ServerSettings.ServerSettingsService["Service"],
  ) => ServerSettings.ServerSettingsService["Service"];
}) {
  const peerLinkStore = new Map<string, PeerLink>();
  const linkCalls: Array<unknown> = [];
  const baseLayerSettings = ServerSettings.layerTest({
    linkedEnvironmentsEnabled: options?.linkedEnvironmentsEnabled ?? false,
    ...(options?.promptSuggestionsEnabled === undefined
      ? {}
      : { promptSuggestionsEnabled: options.promptSuggestionsEnabled }),
  });
  const layerSettings =
    options?.wrapSettings === undefined
      ? baseLayerSettings
      : Layer.effect(
          ServerSettings.ServerSettingsService,
          ServerSettings.ServerSettingsService.pipe(Effect.map(options.wrapSettings)),
        ).pipe(Layer.provide(baseLayerSettings));
  const baseLayerAuth = Layer.merge(EnvironmentAuth.layer, EnvironmentKeys.layer).pipe(
    Layer.provide(ManagedPolicy.layerTest(options?.managedPolicy)),
    Layer.provideMerge(SqlitePersistence.layerMemory),
    Layer.provideMerge(ServerEnvironment.layer),
    Layer.provideMerge(ServerSecretStore.layer),
    Layer.provideMerge(
      ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-connect-http-" }),
    ),
    Layer.provideMerge(Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer)),
  );
  const layerAuth =
    options?.wrapAuth === undefined
      ? baseLayerAuth
      : Layer.effect(
          EnvironmentAuth.EnvironmentAuth,
          EnvironmentAuth.EnvironmentAuth.pipe(Effect.map(options.wrapAuth)),
        ).pipe(Layer.provideMerge(baseLayerAuth));
  const layerEmbedTicket = Layer.succeed(
    EmbedTicket.EmbedTicket,
    EmbedTicket.EmbedTicket.of({
      verifySecret: (secret) =>
        secret !== undefined && Redacted.value(secret) === CONNECT_SECRET
          ? Effect.void
          : Effect.fail(new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" })),
      issue: () => Effect.die("not used"),
    }),
  );
  const layerNablaConfig = Layer.succeed(
    NablaConfig.NablaConfig,
    NablaConfig.NablaConfig.of({
      configured: false,
      controlPlaneUrl: undefined,
      connectionId: "chat-engine",
      connectionKeyFile: undefined,
      agentPollInterval: Duration.seconds(10),
      embedSecretFile: undefined,
      frameAncestors: [],
      engineInstance: undefined,
      connectDirectMode: options?.directMode ?? "off",
    }),
  );
  const layerDirectEndpoints = Layer.succeed(
    DirectEndpoints.DirectEndpoints,
    DirectEndpoints.DirectEndpoints.of({
      resolveAvailable: () =>
        Effect.succeed([{ kind: "lan", httpBaseUrl: "http://192.168.1.50:43773/" }]),
      resolve: () => Effect.succeed([{ kind: "lan", httpBaseUrl: "http://192.168.1.50:43773/" }]),
    }),
  );
  const layerPeerLinks = Layer.effect(
    PeerLinks.PeerLinks,
    Effect.gen(function* () {
      const settings = yield* ServerSettings.ServerSettingsService;
      const enabled = settings.getSettings.pipe(
        Effect.map((current) => current.linkedEnvironmentsEnabled),
        Effect.orElseSucceed(() => false),
      );
      return PeerLinks.PeerLinks.of({
        enabled,
        list: Effect.sync(() =>
          [...peerLinkStore.values()].map((link): PeerLinkSummary => ({
            ...link,
            status: "reachable",
          })),
        ),
        get: (id) => Effect.sync(() => Option.fromUndefinedOr(peerLinkStore.get(id))),
        link: (input, linkOptions) =>
          Effect.gen(function* () {
            linkCalls.push(input);
            const now = yield* DateTime.now;
            const created: PeerLink = {
              environmentId: input.expectedEnvironmentId ?? EnvironmentId.make("env-remote"),
              label: input.expectedLabel ?? "Workstation",
              urls: [input.url],
              access: input.access,
              linkedAt: now,
              expiresAt: DateTime.add(now, { days: 30 }),
              lastReachedAt: now,
              lastError: null,
            };
            const prior = peerLinkStore.get(created.environmentId);
            peerLinkStore.set(created.environmentId, created);
            if (linkOptions?.beforeFinalize !== undefined) {
              const exit = yield* Effect.exit(linkOptions.beforeFinalize(created));
              if (Exit.isFailure(exit)) {
                if (prior !== undefined) {
                  peerLinkStore.set(created.environmentId, prior);
                } else {
                  peerLinkStore.delete(created.environmentId);
                }
                return yield* Effect.failCause(exit.cause);
              }
            }
            return created;
          }),
        unlink: (id) => Effect.sync(() => peerLinkStore.delete(id)),
        resolve: () => Effect.die("not used"),
        recordOutcome: () => Effect.void,
      });
    }),
  );

  const services = yield* Layer.build(
    HttpRouter.serve(
      NablaHttp.layerConnectRoutes.pipe(
        Layer.provide(layerPeerLinks),
        HttpRouter.provideRequest(
          Layer.mergeAll(layerEmbedTicket, layerNablaConfig, layerDirectEndpoints),
        ),
      ),
      { disableListenLog: true, disableLogger: true },
    ).pipe(
      Layer.provideMerge(layerSettings),
      Layer.provideMerge(layerAuth),
      Layer.provideMerge(NodeHttpServer.layerTest),
    ),
  );
  return {
    client: Context.get(services, HttpClient.HttpClient),
    auth: Context.get(services, EnvironmentAuth.EnvironmentAuth),
    signingKey: Context.get(services, EnvironmentKeys.EnvironmentSigningKey),
    settings: Context.get(services, ServerSettings.ServerSettingsService),
    environment: Context.get(services, ServerEnvironment.ServerEnvironment),
    sql: Context.get(services, SqlClient.SqlClient),
    linkCalls,
  };
});

describe("Nabla Connect & PeerLinks control routes (D684)", () => {
  it.effect(
    "refuses tunneled, missing-secret, or cookie-bearing requests via embedSecretOnlyRefusal",
    () =>
      Effect.gen(function* () {
        const { client } = yield* serveConnectRoutes();

        // Tunneled request is refused with 403 loopback_only even with the real embed secret.
        const tunneled = yield* client.execute(
          HttpClientRequest.get("/api/nabla/connect-info").pipe(
            HttpClientRequest.setHeaders({
              "x-nabla-embed-secret": CONNECT_SECRET,
              [X_NABLA_CONNECT_TUNNEL_HEADER]: "synthetic-tunnel-secret",
            }),
          ),
        );
        expect(tunneled.status).toBe(403);
        expect(yield* tunneled.json).toMatchObject({ error: { code: "loopback_only" } });

        // Missing secret, wrong secret, or session cookie -> 401 embed_secret_invalid.
        for (const headers of [
          {},
          { "x-nabla-embed-secret": "wrong" },
          { "x-nabla-embed-secret": CONNECT_SECRET, cookie: "nabla_engine_session=abc" },
          { "x-nabla-embed-secret": CONNECT_SECRET, "x-nabla-connection-key": "k" },
        ] as ReadonlyArray<Record<string, string>>) {
          const response = yield* client.execute(
            HttpClientRequest.get("/api/nabla/connect-info").pipe(
              HttpClientRequest.setHeaders(headers),
            ),
          );
          expect(response.status, JSON.stringify(headers)).toBe(401);
          expect(yield* response.json).toMatchObject({ error: { code: "embed_secret_invalid" } });
        }
      }),
  );

  it.effect(
    "serves connect-info, mints consumable pairing credentials with clamped TTL, and manages clients & peer links",
    () =>
      Effect.gen(function* () {
        const { client, auth, signingKey, settings, environment, linkCalls } =
          yield* serveConnectRoutes({
            directMode: "private",
            linkedEnvironmentsEnabled: false,
          });
        const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };
        const descriptor = yield* environment.getDescriptor;
        const expectedPublicKey = yield* signingKey.getRawPublicKeyBase64Url();

        // 1. GET /api/nabla/connect-info
        const infoRes = yield* client.execute(
          HttpClientRequest.get("/api/nabla/connect-info").pipe(
            HttpClientRequest.setHeaders(authHeaders),
          ),
        );
        expect(infoRes.status).toBe(200);
        expect(yield* infoRes.json).toEqual({
          environmentId: descriptor.environmentId,
          label: descriptor.label,
          directEndpoints: [{ kind: "lan", httpBaseUrl: "http://192.168.1.50:43773/" }],
          linkedEnvironmentsEnabled: false,
          directMode: "private",
          connectProtocolVersion: 1,
          engineSigningPublicKey: expectedPublicKey,
        });
        expect(/^[A-Za-z0-9_-]{43}$/u.test(expectedPublicKey)).toBe(true);
        expect(Buffer.from(expectedPublicKey, "base64url").byteLength).toBe(32);

        // 2. POST /api/nabla/connect-pairing-credential (client + peer roles + TTL clamping 30..300s)
        const beforeShort = yield* Clock.currentTimeMillis;
        const clientCredRes = yield* client.execute(
          HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({ label: "Laptop", ttlSeconds: 5, role: "client" }),
          ),
        );
        expect(clientCredRes.status).toBe(200);
        const clientCred = (yield* clientCredRes.json) as {
          readonly credential: string;
          readonly environmentId: string;
          readonly expiresAt: string;
          readonly label: string;
        };
        expect(clientCred.environmentId).toBe(descriptor.environmentId);
        expect(clientCred.label).toBe("Laptop");
        const shortTtlSec = (Date.parse(clientCred.expiresAt) - beforeShort) / 1000;
        expect(shortTtlSec).toBeGreaterThanOrEqual(25);
        expect(shortTtlSec).toBeLessThanOrEqual(40);

        // Verify EnvironmentAuth exchanges the minted client credential into a bearer access token.
        const exchanged = yield* auth.exchangeBootstrapCredentialForAccessToken(
          clientCred.credential,
          undefined,
          { label: "Laptop", deviceType: "desktop" },
        );
        expect(exchanged.access_token.length).toBeGreaterThan(0);

        const beforeLong = yield* Clock.currentTimeMillis;
        // Default disabled Host refuses role === "peer" with 409 linked_environments_disabled.
        const peerDisabledRes = yield* client.execute(
          HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({ ttlSeconds: 9999, role: "peer" }),
          ),
        );
        expect(peerDisabledRes.status).toBe(409);
        expect(yield* peerDisabledRes.json).toMatchObject({
          error: { code: "linked_environments_disabled" },
        });
        expect((yield* settings.getSettings).linkedEnvironmentsEnabled).toBe(false);

        // Passing enableLinkedEnvironments: true enables Host cleanly and mints the scoped peer credential.
        const peerCredRes = yield* client.execute(
          HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({
              ttlSeconds: 9999,
              role: "peer",
              enableLinkedEnvironments: true,
            }),
          ),
        );
        expect(peerCredRes.status).toBe(200);
        const peerCred = (yield* peerCredRes.json) as {
          readonly credential: string;
          readonly expiresAt: string;
          readonly label: string;
          readonly role: string;
          readonly access: string;
        };
        expect(peerCred.label).toBe("Nabla Connect Peer");
        expect(peerCred.role).toBe("peer");
        expect(peerCred.access).toBe("auto");
        expect((yield* settings.getSettings).linkedEnvironmentsEnabled).toBe(true);
        const longTtlSec = (Date.parse(peerCred.expiresAt) - beforeLong) / 1000;
        expect(longTtlSec).toBeGreaterThanOrEqual(290);
        expect(longTtlSec).toBeLessThanOrEqual(310);

        // Verify PeerLinks MCP OAuth approval consumes the minted peer credential seamlessly.
        expect(
          yield* auth.consumeMcpApprovalCode(peerCred.credential, "auto", { peerLink: true }),
        ).toBe("auto");

        // 3. GET /api/nabla/connect-clients & POST /api/nabla/connect-clients/revoke
        const clientsRes = yield* client.execute(
          HttpClientRequest.get("/api/nabla/connect-clients").pipe(
            HttpClientRequest.setHeaders(authHeaders),
          ),
        );
        expect(clientsRes.status).toBe(200);
        const clientsBody = (yield* clientsRes.json) as {
          readonly clients: ReadonlyArray<{
            readonly clientId: string;
            readonly kind: "device" | "session";
            readonly sessionId: string | null;
            readonly deviceThumbprint: string | null;
          }>;
        };
        expect(clientsBody.clients.length).toBeGreaterThanOrEqual(1);
        const targetClientId = clientsBody.clients[0]!.clientId;
        expect(clientsBody.clients[0]!.kind).toBe("session");

        const revokeRes = yield* client.execute(
          HttpClientRequest.post("/api/nabla/connect-clients/revoke").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({ sessionId: targetClientId }),
          ),
        );
        expect(revokeRes.status).toBe(200);
        expect(yield* revokeRes.json).toEqual({
          ok: true,
          revoked: true,
          kind: "session",
          revokedGrants: 0,
          revokedSessions: 1,
        });

        const revokeAgainRes = yield* client.execute(
          HttpClientRequest.post("/api/nabla/connect-clients/revoke").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({ sessionId: targetClientId }),
          ),
        );
        expect(revokeAgainRes.status).toBe(200);
        expect(yield* revokeAgainRes.json).toEqual({
          ok: true,
          revoked: false,
          kind: "session",
          revokedGrants: 0,
          revokedSessions: 0,
        });

        // Reset linkedEnvironmentsEnabled to false to verify POST /api/nabla/peer-links/link enables on success.
        yield* settings.updateSettings({ linkedEnvironmentsEnabled: false });

        // 4. GET /api/nabla/peer-links, POST /api/nabla/peer-links/link, DELETE /api/nabla/peer-links/:environmentId
        const emptyLinksRes = yield* client.execute(
          HttpClientRequest.get("/api/nabla/peer-links").pipe(
            HttpClientRequest.setHeaders(authHeaders),
          ),
        );
        expect(emptyLinksRes.status).toBe(200);
        expect(yield* emptyLinksRes.json).toEqual({ enabled: false, links: [] });

        const linkRes = yield* client.execute(
          HttpClientRequest.post("/api/nabla/peer-links/link").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({
              origin: "http://127.0.0.1:45678",
              expectedEnvironmentId: "env-workstation",
              label: "Workstation",
              pairingToken: "synthetic-peer-token",
            }),
          ),
        );
        expect(linkRes.status).toBe(200);
        expect(yield* linkRes.json).toMatchObject({
          environmentId: "env-workstation",
          label: "Workstation",
          urls: ["http://127.0.0.1:45678"],
          access: "auto",
        });
        // Auto-enabled linkedEnvironmentsEnabled when linking succeeded.
        expect((yield* settings.getSettings).linkedEnvironmentsEnabled).toBe(true);
        expect(linkCalls).toHaveLength(1);

        const listLinksRes = yield* client.execute(
          HttpClientRequest.get("/api/nabla/peer-links").pipe(
            HttpClientRequest.setHeaders(authHeaders),
          ),
        );
        expect(listLinksRes.status).toBe(200);
        expect(yield* listLinksRes.json).toMatchObject({
          enabled: true,
          links: [{ environmentId: "env-workstation", status: "reachable" }],
        });

        const deleteLinkRes = yield* client.execute(
          HttpClientRequest.delete("/api/nabla/peer-links/env-workstation").pipe(
            HttpClientRequest.setHeaders(authHeaders),
          ),
        );
        expect(deleteLinkRes.status).toBe(200);
        expect(yield* deleteLinkRes.json).toEqual({
          ok: true,
          unlinked: true,
          environmentId: "env-workstation",
        });
      }),
  );

  it.effect(
    "separates Connect device vs session listing & revocation and excludes local browser cookie sessions",
    () =>
      Effect.gen(function* () {
        const { client, auth } = yield* serveConnectRoutes({ linkedEnvironmentsEnabled: true });
        const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };

        // 1. Create non-Connect sessions (local browser cookie, external MCP OAuth, PeerLinks MCP,
        //    and CLI bearer) that MUST NOT appear in Connect clients or be revocable there.
        const localPairing = yield* auth.createPairingLink({
          scopes: AuthStandardClientScopes,
          label: "Local Browser",
        });
        yield* auth.createBrowserSession(localPairing.credential, {
          label: "Local Browser",
          deviceType: "desktop",
        });
        const externalMcp = yield* auth.issueMcpClientSession({
          label: "Third-Party MCP App",
          access: "auto",
          peerLink: false,
          client: { deviceType: "bot" },
        });
        const peerLinkMcp = yield* auth.issueMcpClientSession({
          label: "Nabla · Peer Workstation",
          access: "auto",
          peerLink: true,
          client: { deviceType: "bot" },
        });
        const cliBearer = yield* auth.issueSession({
          label: "CLI Script",
        });
        const browserSession = (yield* auth.listSessions()).find(
          (session) => session.method === "browser-session-cookie",
        );
        expect(browserSession).toBeDefined();

        // 2. Create a trusted Connect device with TWO DPoP sessions bound to the same thumbprint.
        const deviceThumbprint = `thumbprint-${"d".repeat(24)}`;
        const devCred1 = yield* auth.issueConnectCredential({
          proofKeyThumbprint: deviceThumbprint,
          requireApproval: false,
        });
        yield* auth.exchangeBootstrapCredentialForAccessToken(
          devCred1.credential,
          undefined,
          { label: "Work Phone", deviceType: "mobile" },
          { proofKeyThumbprint: deviceThumbprint },
        );
        const devCred2 = yield* auth.issueConnectCredential({
          proofKeyThumbprint: deviceThumbprint,
          requireApproval: false,
        });
        yield* auth.exchangeBootstrapCredentialForAccessToken(
          devCred2.credential,
          undefined,
          { label: "Work Phone", deviceType: "mobile" },
          { proofKeyThumbprint: deviceThumbprint },
        );

        // 3. Create a standalone Connect bearer session.
        const standaloneCredRes = yield* client.execute(
          HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({ label: "Remote Laptop", role: "client" }),
          ),
        );
        const standaloneCred = (yield* standaloneCredRes.json) as { readonly credential: string };
        yield* auth.exchangeBootstrapCredentialForAccessToken(
          standaloneCred.credential,
          undefined,
          { label: "Remote Laptop", deviceType: "desktop" },
        );

        // List Connect clients: ONLY the Connect device and standalone Connect session appear;
        // browser cookie, external MCP OAuth, PeerLinks MCP, and CLI sessions are all excluded.
        const listRes = yield* client.execute(
          HttpClientRequest.get("/api/nabla/connect-clients").pipe(
            HttpClientRequest.setHeaders(authHeaders),
          ),
        );
        expect(listRes.status).toBe(200);
        const listed = (yield* listRes.json) as {
          readonly clients: ReadonlyArray<{
            readonly clientId: string;
            readonly kind: "device" | "session";
            readonly sessionId: string | null;
            readonly deviceThumbprint: string | null;
            readonly label: string | null;
            readonly createdAt: string;
            readonly lastUsedAt: string | null;
            readonly activeSessionIds?: ReadonlyArray<string>;
          }>;
        };
        expect(listed.clients).toHaveLength(2);
        for (const excludedLabel of [
          "Local Browser",
          "Third-Party MCP App",
          "Nabla · Peer Workstation",
          "CLI Script",
        ]) {
          expect(
            listed.clients.some((c) => c.label === excludedLabel),
            excludedLabel,
          ).toBe(false);
        }

        // Revoking non-Connect sessions by either `sessionId` or `clientId` MUST be refused
        // (`revoked: false`, `revokedSessions: 0`) and leave every non-Connect session active.
        for (const nonConnectId of [
          browserSession!.sessionId,
          externalMcp.sessionId,
          peerLinkMcp.sessionId,
          cliBearer.sessionId,
        ]) {
          const bySessionId = yield* client.execute(
            HttpClientRequest.post("/api/nabla/connect-clients/revoke").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ sessionId: nonConnectId }),
            ),
          );
          expect(bySessionId.status).toBe(200);
          expect(yield* bySessionId.json).toEqual({
            ok: true,
            revoked: false,
            kind: "session",
            revokedGrants: 0,
            revokedSessions: 0,
          });

          const byClientId = yield* client.execute(
            HttpClientRequest.post("/api/nabla/connect-clients/revoke").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ clientId: nonConnectId }),
            ),
          );
          expect(byClientId.status).toBe(200);
          expect(yield* byClientId.json).toEqual({
            ok: true,
            revoked: false,
            kind: "unknown",
            revokedGrants: 0,
            revokedSessions: 0,
          });
        }
        const activeIdsAfterNonConnectRevokes = new Set(
          (yield* auth.listSessions()).map((session) => session.sessionId),
        );
        expect(activeIdsAfterNonConnectRevokes.has(browserSession!.sessionId)).toBe(true);
        expect(activeIdsAfterNonConnectRevokes.has(externalMcp.sessionId)).toBe(true);
        expect(activeIdsAfterNonConnectRevokes.has(peerLinkMcp.sessionId)).toBe(true);
        expect(activeIdsAfterNonConnectRevokes.has(cliBearer.sessionId)).toBe(true);
        // External MCP OAuth bearer token still authenticates cleanly on `/mcp`.
        const verifiedMcp = yield* auth.authenticateMcpClient(
          HttpServerRequest.fromWeb(
            new Request("http://127.0.0.1:43773/mcp", {
              headers: { authorization: `Bearer ${externalMcp.token}` },
            }),
          ),
        );
        expect(verifiedMcp.sessionId).toBe(externalMcp.sessionId);

        const deviceEntry = listed.clients.find((c) => c.kind === "device");
        expect(deviceEntry).toMatchObject({
          clientId: deviceThumbprint,
          kind: "device",
          sessionId: null,
          deviceThumbprint,
          label: "Work Phone",
        });
        expect(deviceEntry?.activeSessionIds).toHaveLength(2);

        const sessionEntry = listed.clients.find((c) => c.kind === "session");
        expect(sessionEntry).toMatchObject({
          kind: "session",
          deviceThumbprint: null,
          label: "Remote Laptop",
        });
        expect(sessionEntry?.sessionId).toBe(sessionEntry?.clientId);

        // Device-level revocation kills trust + ALL bound sessions in one call.
        const revokeDevRes = yield* client.execute(
          HttpClientRequest.post("/api/nabla/connect-clients/revoke").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint }),
          ),
        );
        expect(revokeDevRes.status).toBe(200);
        expect(yield* revokeDevRes.json).toEqual({
          ok: true,
          revoked: true,
          kind: "device",
          revokedGrants: 0,
          revokedSessions: 2,
        });
        expect(yield* auth.listConnectDevices()).toEqual([]);

        // Idempotent re-revoke of device returns revoked:false, revokedGrants:0, revokedSessions:0.
        const revokeDevAgain = yield* client.execute(
          HttpClientRequest.post("/api/nabla/connect-clients/revoke").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint }),
          ),
        );
        expect(revokeDevAgain.status).toBe(200);
        expect(yield* revokeDevAgain.json).toEqual({
          ok: true,
          revoked: false,
          kind: "device",
          revokedGrants: 0,
          revokedSessions: 0,
        });

        // Session-level revocation revokes only the standalone session; idempotent re-revoke returns false.
        const revokeSessRes = yield* client.execute(
          HttpClientRequest.post("/api/nabla/connect-clients/revoke").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({ sessionId: sessionEntry!.sessionId }),
          ),
        );
        expect(revokeSessRes.status).toBe(200);
        expect(yield* revokeSessRes.json).toEqual({
          ok: true,
          revoked: true,
          kind: "session",
          revokedGrants: 0,
          revokedSessions: 1,
        });

        // Unknown clientId returns kind:"unknown", revoked:false.
        const unknownRevoke = yield* client.execute(
          HttpClientRequest.post("/api/nabla/connect-clients/revoke").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({ clientId: "nonexistent-id" }),
          ),
        );
        expect(unknownRevoke.status).toBe(200);
        expect(yield* unknownRevoke.json).toEqual({
          ok: true,
          revoked: false,
          kind: "unknown",
          revokedGrants: 0,
          revokedSessions: 0,
        });
      }),
  );

  it.effect(
    "enforces Connect grant purpose (client vs peer) across HTTP auth & MCP OAuth without consuming misused grants",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          class FullAuthApi extends HttpApi.make("environment")
            .add(EnvironmentHttpApi.groups.metadata)
            .add(EnvironmentHttpApi.groups.auth)
            .add(EnvironmentHttpApi.groups.mcpOAuth) {}

          const layerSettings = ServerSettings.layerTest({ linkedEnvironmentsEnabled: true });
          const layerAuth = Layer.merge(EnvironmentAuth.layer, EnvironmentKeys.layer).pipe(
            Layer.provide(ManagedPolicy.layerTest()),
            Layer.provide(SqlitePersistence.layerMemory),
            Layer.provideMerge(ServerEnvironment.layer),
            Layer.provideMerge(ServerSecretStore.layer),
            Layer.provideMerge(
              ServerConfig.layerTest(process.cwd(), { prefix: "nabla-connect-grant-purpose-" }),
            ),
            Layer.provideMerge(Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer)),
          );
          const layerEmbedTicket = Layer.succeed(
            EmbedTicket.EmbedTicket,
            EmbedTicket.EmbedTicket.of({
              verifySecret: (secret) =>
                secret !== undefined && Redacted.value(secret) === CONNECT_SECRET
                  ? Effect.void
                  : Effect.fail(
                      new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }),
                    ),
              issue: () => Effect.die("not used"),
            }),
          );
          const layerNablaConfig = Layer.succeed(
            NablaConfig.NablaConfig,
            NablaConfig.NablaConfig.of({
              configured: false,
              controlPlaneUrl: undefined,
              connectionId: "chat-engine",
              connectionKeyFile: undefined,
              agentPollInterval: Duration.seconds(10),
              embedSecretFile: undefined,
              frameAncestors: [],
              engineInstance: undefined,
            }),
          );
          const layerDirectEndpoints = Layer.succeed(
            DirectEndpoints.DirectEndpoints,
            DirectEndpoints.DirectEndpoints.of({
              resolveAvailable: () => Effect.succeed([]),
              resolve: () => Effect.succeed([]),
            }),
          );
          const layerPeerLinksStub = Layer.succeed(
            PeerLinks.PeerLinks,
            PeerLinks.PeerLinks.of({
              enabled: Effect.succeed(true),
              list: Effect.succeed([]),
              get: () => Effect.succeedNone,
              link: () => Effect.die("not used"),
              unlink: () => Effect.succeed(false),
              resolve: () => Effect.die("not used"),
              recordOutcome: () => Effect.void,
            }),
          );
          const layerRoutes = Layer.mergeAll(
            HttpApiBuilder.layer(FullAuthApi).pipe(
              Layer.provide(ServerHttp.layerServerEnvironmentHttpApi),
              Layer.provide(AuthHttp.layer),
              Layer.provide(
                McpOAuthHttp.layer.pipe(
                  Layer.provide(McpOAuth.layer),
                  Layer.provide(
                    Layer.mock(CloudLink.CloudLink)({
                      linkState: () =>
                        Effect.succeed({
                          linked: false,
                          cloudUserId: null,
                          relayUrl: null,
                          relayIssuer: null,
                          publishAgentActivity: false,
                        }),
                    }),
                  ),
                ),
              ),
              Layer.provide(AuthHttp.layerAuthenticatedAuth),
            ),
            NablaHttp.layerConnectRoutes.pipe(
              Layer.provide(layerPeerLinksStub),
              HttpRouter.provideRequest(
                Layer.mergeAll(layerEmbedTicket, layerNablaConfig, layerDirectEndpoints),
              ),
            ),
          );
          const services = yield* Layer.build(
            HttpRouter.serve(layerRoutes, { disableListenLog: true, disableLogger: true }).pipe(
              Layer.provideMerge(layerSettings),
              Layer.provideMerge(layerAuth),
              Layer.provideMerge(NodeHttpServer.layerTest),
            ),
          );
          const client = Context.get(services, HttpClient.HttpClient);
          const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };

          // Mint one "client" grant and one "peer" grant (default access: "auto").
          const clientGrantRes = yield* client.execute(
            HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ role: "client", label: "Client App" }),
            ),
          );
          expect(clientGrantRes.status).toBe(200);
          const clientGrant = (yield* clientGrantRes.json) as { readonly credential: string };

          const peerGrantRes = yield* client.execute(
            HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ role: "peer", label: "Peer Machine" }),
            ),
          );
          expect(peerGrantRes.status).toBe(200);
          const peerGrant = (yield* peerGrantRes.json) as { readonly credential: string };

          // Register both a PeerLinks MCP OAuth client and a non-peer MCP OAuth client.
          const redirectUri = "http://127.0.0.1/callback";
          const peerClientReg = (yield* (yield* client.execute(
            HttpClientRequest.post("/oauth/mcp/register").pipe(
              HttpClientRequest.bodyJsonUnsafe({
                client_name: "Peer Client",
                redirect_uris: [redirectUri],
                software_id: MCP_PEER_LINK_SOFTWARE_ID,
              }),
            ),
          )).json) as { readonly client_id: string };
          const regularMcpReg = (yield* (yield* client.execute(
            HttpClientRequest.post("/oauth/mcp/register").pipe(
              HttpClientRequest.bodyJsonUnsafe({
                client_name: "Third Party Agent",
                redirect_uris: [redirectUri],
              }),
            ),
          )).json) as { readonly client_id: string };

          const challenge = "a".repeat(43);
          const mcpDecision = (clientId: string, code: string, access: string) =>
            client.execute(
              HttpClientRequest.post("/oauth/mcp/decision").pipe(
                HttpClientRequest.bodyJsonUnsafe({
                  authorization: {
                    response_type: "code",
                    client_id: clientId,
                    redirect_uri: redirectUri,
                    code_challenge: challenge,
                    code_challenge_method: "S256",
                  },
                  decision: { _tag: "pairing-code", access, code },
                }),
              ),
            );
          const oauthTokenExchange = (subjectToken: string) =>
            client.execute(
              HttpClientRequest.post("/oauth/token").pipe(
                HttpClientRequest.bodyUrlParams({
                  grant_type: AuthTokenExchangeGrantType,
                  subject_token: subjectToken,
                  subject_token_type: AuthEnvironmentBootstrapTokenType,
                  requested_token_type: AuthAccessTokenType,
                }),
              ),
            );

          // 1. Misuse "client" grant on PeerLinks MCP OAuth -> 400 AND NOT consumed!
          const clientOnMcp = yield* mcpDecision(
            peerClientReg.client_id,
            clientGrant.credential,
            "auto",
          );
          expect(clientOnMcp.status).toBe(400);

          // 2. Misuse "client" grant on browser cookie session -> rejected AND NOT consumed!
          const clientOnBrowser = yield* client.execute(
            HttpClientRequest.post("/api/auth/browser-session").pipe(
              HttpClientRequest.bodyJsonUnsafe({ credential: clientGrant.credential }),
            ),
          );
          expect(clientOnBrowser.status).toBe(401);

          // Subsequent valid UI bearer exchange on /oauth/token SUCCEEDS because grant was NOT consumed!
          const clientValid = yield* oauthTokenExchange(clientGrant.credential);
          expect(clientValid.status).toBe(200);

          // 3. Misuse "peer" grant on /oauth/token -> 400 AND NOT consumed!
          const peerOnToken = yield* oauthTokenExchange(peerGrant.credential);
          expect(peerOnToken.status).toBe(400);

          // 4. Misuse "peer" grant on browser cookie session -> rejected AND NOT consumed!
          const peerOnBrowser = yield* client.execute(
            HttpClientRequest.post("/api/auth/browser-session").pipe(
              HttpClientRequest.bodyJsonUnsafe({ credential: peerGrant.credential }),
            ),
          );
          expect(peerOnBrowser.status).toBe(401);

          // 5. Misuse "peer" grant on non-peerLink MCP OAuth client -> 400 AND NOT consumed!
          const peerOnNonPeerMcp = yield* mcpDecision(
            regularMcpReg.client_id,
            peerGrant.credential,
            "auto",
          );
          expect(peerOnNonPeerMcp.status).toBe(400);

          // 6. Escalate "peer" grant ("auto") to "full-access" on PeerLinks MCP OAuth -> 400 AND NOT consumed!
          const peerEscalated = yield* mcpDecision(
            peerClientReg.client_id,
            peerGrant.credential,
            "full-access",
          );
          expect(peerEscalated.status).toBe(400);

          // Subsequent valid PeerLinks MCP OAuth approval at "auto" SUCCEEDS because grant was NOT consumed!
          const peerValid = yield* mcpDecision(
            peerClientReg.client_id,
            peerGrant.credential,
            "auto",
          );
          expect(peerValid.status).toBe(200);
          expect(yield* peerValid.json).toMatchObject({
            redirectTo: expect.stringContaining("code="),
          });
        }),
      ),
  );

  it.effect(
    "completes real 2-Engine default-settings Host+Client PeerLinks handshake without orphaned Client setting mutation on failure",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          class EnginePeerApi extends HttpApi.make("environment")
            .add(EnvironmentHttpApi.groups.metadata)
            .add(EnvironmentHttpApi.groups.auth)
            .add(EnvironmentHttpApi.groups.mcpOAuth) {}

          const PingResult = Schema.Struct({ pong: Schema.Literal(true), caller: Schema.String });
          const PingToolkit = Toolkit.make(
            Tool.make("ping", {
              description: "Confirms a live PeerLinks MCP call.",
              success: PingResult,
              failure: OrchestratorMcpFailure,
              failureMode: "return",
              dependencies: [McpInvocationContext.McpInvocationContext],
            }),
          );
          const pingHandlers = McpToolAccess.toLayer(PingToolkit, {
            ping: McpToolAccess.reads(() =>
              McpInvocationContext.McpInvocationContext.pipe(
                Effect.map((scope) => ({
                  pong: true as const,
                  caller: scope.client?.label ?? "unknown",
                })),
              ),
            ),
          });

          const startDefaultEngine = (name: string) =>
            Effect.gen(function* () {
              const serverLayer = Layer.fresh(NodeHttpServer.layerTest);
              const serverCtx = yield* Layer.build(serverLayer);
              const httpServer = Context.get(serverCtx, HttpServer.HttpServer);
              if (httpServer.address._tag === "UnixPathAddress") {
                return yield* Effect.die("expected TCP address");
              }
              const port = httpServer.address.port;
              const origin = `http://127.0.0.1:${port}`;
              const envId = EnvironmentId.make(`env-${name}`);
              const layerEnv = Layer.merge(
                Layer.succeed(ServerEnvironment.ServerEnvironment, {
                  getEnvironmentId: Effect.succeed(envId),
                  getDescriptor: Effect.succeed({
                    environmentId: envId,
                    label: name,
                    platform: { os: "linux" as const, arch: "x64" as const },
                    serverVersion: "0.0.0-test",
                    capabilities: {
                      repositoryIdentity: true,
                      mcpModeLimitHeader: true,
                      linkFence: true,
                    },
                  }),
                }),
                Layer.succeed(ServerEnvironment.ServerEnvironmentIdentity, {
                  getEnvironmentId: Effect.succeed(envId),
                }),
              );
              const coreCtx = yield* Layer.merge(EnvironmentAuth.layer, EnvironmentKeys.layer).pipe(
                Layer.provide(ManagedPolicy.layerTest()),
                Layer.provideMerge(ServerSettings.layerTest({ linkedEnvironmentsEnabled: false })),
                Layer.provideMerge(SqlitePersistence.layerMemory),
                Layer.provideMerge(layerEnv),
                Layer.provideMerge(ServerSecretStore.layer),
                Layer.provideMerge(
                  ServerConfig.layerTest(process.cwd(), {
                    prefix: `nabla-two-engine-${name}-`,
                  }),
                ),
                Layer.provideMerge(Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer)),
                Layer.fresh,
                Layer.build,
              );
              const peerCtx = yield* PeerMcpClient.layer.pipe(
                Layer.provideMerge(
                  PeerLinks.layer.pipe(
                    Layer.provide(Layer.succeed(PeerLinks.LoopbackHost, isLocalLoopbackHost)),
                    Layer.provide(Layer.succeed(HttpServer.HttpServer, httpServer)),
                  ),
                ),
                Layer.provide(FetchHttpClient.layer),
                Layer.provide(Layer.succeedContext(coreCtx)),
                Layer.fresh,
                Layer.build,
              );
              const layerEmbedTicket = Layer.succeed(
                EmbedTicket.EmbedTicket,
                EmbedTicket.EmbedTicket.of({
                  verifySecret: (secret) =>
                    secret !== undefined && Redacted.value(secret) === CONNECT_SECRET
                      ? Effect.void
                      : Effect.fail(
                          new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }),
                        ),
                  issue: () => Effect.die("not used"),
                }),
              );
              const layerNablaConfig = Layer.succeed(
                NablaConfig.NablaConfig,
                NablaConfig.NablaConfig.of({
                  configured: false,
                  controlPlaneUrl: undefined,
                  connectionId: "chat-engine",
                  connectionKeyFile: undefined,
                  agentPollInterval: Duration.seconds(10),
                  embedSecretFile: undefined,
                  frameAncestors: [],
                  engineInstance: undefined,
                }),
              );
              const layerDirectEndpoints = Layer.succeed(
                DirectEndpoints.DirectEndpoints,
                DirectEndpoints.DirectEndpoints.of({
                  resolveAvailable: () => Effect.succeed([]),
                  resolve: () => Effect.succeed([]),
                }),
              );
              const layerRoutes = Layer.mergeAll(
                HttpApiBuilder.layer(EnginePeerApi).pipe(
                  Layer.provide(ServerHttp.layerServerEnvironmentHttpApi),
                  Layer.provide(AuthHttp.layer),
                  Layer.provide(
                    McpOAuthHttp.layer.pipe(
                      Layer.provide(McpOAuth.layer),
                      Layer.provide(
                        Layer.mock(CloudLink.CloudLink)({
                          linkState: () =>
                            Effect.succeed({
                              linked: false,
                              cloudUserId: null,
                              relayUrl: null,
                              relayIssuer: null,
                              publishAgentActivity: false,
                            }),
                        }),
                      ),
                    ),
                  ),
                  Layer.provide(AuthHttp.layerAuthenticatedAuth),
                ),
                McpHttpServer.layerMcpTransport(
                  McpHttpServer.toolkitRegistration(PingToolkit, pingHandlers),
                ).pipe(
                  Layer.provide(
                    Layer.mock(McpSessionRegistry.McpSessionRegistry)({
                      resolve: () => Effect.undefined,
                    }),
                  ),
                  Layer.provide(McpOAuth.layerMcpClientAuthenticator),
                ),
                NablaHttp.layerConnectRoutes.pipe(
                  HttpRouter.provideRequest(
                    Layer.mergeAll(layerEmbedTicket, layerNablaConfig, layerDirectEndpoints),
                  ),
                ),
              ).pipe(
                Layer.provide(Layer.succeedContext(peerCtx)),
                Layer.provide(Layer.succeedContext(coreCtx)),
              );
              yield* HttpRouter.serve(layerRoutes, {
                disableListenLog: true,
                disableLogger: true,
              }).pipe(
                Layer.provide(Layer.succeedContext(serverCtx)),
                Layer.provide(Layer.succeedContext(peerCtx)),
                Layer.provide(Layer.succeedContext(coreCtx)),
                Layer.fresh,
                Layer.build,
              );
              return {
                origin,
                environmentId: envId,
                httpClient: Context.get(serverCtx, HttpClient.HttpClient),
                settings: Context.get(coreCtx, ServerSettings.ServerSettingsService),
                peerMcp: Context.get(peerCtx, PeerMcpClient.PeerMcpClient),
              };
            });

          const hostEngine = yield* startDefaultEngine("host-workstation");
          const clientEngine = yield* startDefaultEngine("client-laptop");
          const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };

          // (a) Default disabled Host returns clean 409 linked_environments_disabled on peer mint.
          const hostDisabledMint = yield* hostEngine.httpClient.execute(
            HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ role: "peer" }),
            ),
          );
          expect(hostDisabledMint.status).toBe(409);
          expect(yield* hostDisabledMint.json).toMatchObject({
            error: { code: "linked_environments_disabled" },
          });
          expect((yield* hostEngine.settings.getSettings).linkedEnvironmentsEnabled).toBe(false);

          // (b) Failed Client link (Host disabled / invalid token / self-link) leaves Client linkedEnvironmentsEnabled === false!
          const failedClientLink = yield* clientEngine.httpClient.execute(
            HttpClientRequest.post("/api/nabla/peer-links/link").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                origin: hostEngine.origin,
                expectedEnvironmentId: hostEngine.environmentId,
                pairingToken: "INVALIDTOKEN",
              }),
            ),
          );
          expect(failedClientLink.status).toBe(403);
          expect((yield* clientEngine.settings.getSettings).linkedEnvironmentsEnabled).toBe(false);

          const selfLinkAttempt = yield* clientEngine.httpClient.execute(
            HttpClientRequest.post("/api/nabla/peer-links/link").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                origin: clientEngine.origin,
                expectedEnvironmentId: clientEngine.environmentId,
                pairingToken: "INVALIDTOKEN",
              }),
            ),
          );
          expect(selfLinkAttempt.status).toBe(400);
          expect((yield* clientEngine.settings.getSettings).linkedEnvironmentsEnabled).toBe(false);

          // (c) Enabling Host via enableLinkedEnvironments: true + full real MCP OAuth PeerLinks.link succeeds end-to-end!
          const hostEnabledMint = yield* hostEngine.httpClient.execute(
            HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "peer",
                enableLinkedEnvironments: true,
              }),
            ),
          );
          expect(hostEnabledMint.status).toBe(200);
          const minted = (yield* hostEnabledMint.json) as { readonly credential: string };
          expect((yield* hostEngine.settings.getSettings).linkedEnvironmentsEnabled).toBe(true);

          const linkedRes = yield* clientEngine.httpClient.execute(
            HttpClientRequest.post("/api/nabla/peer-links/link").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                origin: hostEngine.origin,
                expectedEnvironmentId: hostEngine.environmentId,
                label: "host-workstation",
                pairingToken: minted.credential,
              }),
            ),
          );
          expect(linkedRes.status).toBe(200);
          expect(yield* linkedRes.json).toMatchObject({
            environmentId: hostEngine.environmentId,
            label: "host-workstation",
            urls: [hostEngine.origin],
            access: "auto",
          });
          expect((yield* clientEngine.settings.getSettings).linkedEnvironmentsEnabled).toBe(true);

          // Real MCP call from Client to Host succeeds end-to-end over the distinct loopback port!
          const pinged = yield* clientEngine.peerMcp.call({
            environmentId: hostEngine.environmentId,
            tool: "ping",
            arguments: {},
            limits: { runtimeMode: "auto", interactionMode: "default" },
            success: PingResult,
          });
          expect(pinged).toEqual({ pong: true, caller: "Nabla · client-laptop" });
        }),
      ),
  );

  it.effect(
    "preserves an existing PeerLink row and its original secret when Client settings persistence fails during re-link",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          class EnginePeerApi extends HttpApi.make("environment")
            .add(EnvironmentHttpApi.groups.metadata)
            .add(EnvironmentHttpApi.groups.auth)
            .add(EnvironmentHttpApi.groups.mcpOAuth) {}

          const PingResult = Schema.Struct({ pong: Schema.Literal(true), caller: Schema.String });
          const PingToolkit = Toolkit.make(
            Tool.make("ping", {
              description: "Confirms a live PeerLinks MCP call.",
              success: PingResult,
              failure: OrchestratorMcpFailure,
              failureMode: "return",
              dependencies: [McpInvocationContext.McpInvocationContext],
            }),
          );
          const pingHandlers = McpToolAccess.toLayer(PingToolkit, {
            ping: McpToolAccess.reads(() =>
              McpInvocationContext.McpInvocationContext.pipe(
                Effect.map((scope) => ({
                  pong: true as const,
                  caller: scope.client?.label ?? "unknown",
                })),
              ),
            ),
          });

          const startEngine = (
            name: string,
            options?: { readonly failSettingsUpdate?: Ref.Ref<boolean> },
          ) =>
            Effect.gen(function* () {
              const serverLayer = Layer.fresh(NodeHttpServer.layerTest);
              const serverCtx = yield* Layer.build(serverLayer);
              const httpServer = Context.get(serverCtx, HttpServer.HttpServer);
              if (httpServer.address._tag === "UnixPathAddress") {
                return yield* Effect.die("expected TCP address");
              }
              const port = httpServer.address.port;
              const origin = `http://127.0.0.1:${port}`;
              const envId = EnvironmentId.make(`env-${name}`);
              const layerEnv = Layer.merge(
                Layer.succeed(ServerEnvironment.ServerEnvironment, {
                  getEnvironmentId: Effect.succeed(envId),
                  getDescriptor: Effect.succeed({
                    environmentId: envId,
                    label: name,
                    platform: { os: "linux" as const, arch: "x64" as const },
                    serverVersion: "0.0.0-test",
                    capabilities: {
                      repositoryIdentity: true,
                      mcpModeLimitHeader: true,
                      linkFence: true,
                    },
                  }),
                }),
                Layer.succeed(ServerEnvironment.ServerEnvironmentIdentity, {
                  getEnvironmentId: Effect.succeed(envId),
                }),
              );
              const baseSettingsLayer = ServerSettings.layerTest({
                linkedEnvironmentsEnabled: false,
              });
              const settingsLayer =
                options?.failSettingsUpdate === undefined
                  ? baseSettingsLayer
                  : Layer.effect(
                      ServerSettings.ServerSettingsService,
                      Effect.gen(function* () {
                        const inner = yield* ServerSettings.ServerSettingsService;
                        const failRef = options.failSettingsUpdate!;
                        return ServerSettings.ServerSettingsService.of({
                          ...inner,
                          updateSettings: (patch) =>
                            Ref.get(failRef).pipe(
                              Effect.flatMap((shouldFail) =>
                                shouldFail
                                  ? Effect.fail(
                                      new ServerSettingsError({
                                        settingsPath: "/synthetic/settings.json",
                                        operation: "write-file",
                                        cause: new Error("simulated disk full"),
                                      }),
                                    )
                                  : inner.updateSettings(patch),
                              ),
                            ),
                        });
                      }),
                    ).pipe(Layer.provide(baseSettingsLayer));
              const coreCtx = yield* Layer.merge(EnvironmentAuth.layer, EnvironmentKeys.layer).pipe(
                Layer.provide(ManagedPolicy.layerTest()),
                Layer.provideMerge(settingsLayer),
                Layer.provideMerge(SqlitePersistence.layerMemory),
                Layer.provideMerge(layerEnv),
                Layer.provideMerge(ServerSecretStore.layer),
                Layer.provideMerge(
                  ServerConfig.layerTest(process.cwd(), {
                    prefix: `nabla-preserve-link-${name}-`,
                  }),
                ),
                Layer.provideMerge(Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer)),
                Layer.fresh,
                Layer.build,
              );
              const peerCtx = yield* PeerMcpClient.layer.pipe(
                Layer.provideMerge(
                  PeerLinks.layer.pipe(
                    Layer.provide(Layer.succeed(PeerLinks.LoopbackHost, isLocalLoopbackHost)),
                    Layer.provide(Layer.succeed(HttpServer.HttpServer, httpServer)),
                  ),
                ),
                Layer.provide(FetchHttpClient.layer),
                Layer.provide(Layer.succeedContext(coreCtx)),
                Layer.fresh,
                Layer.build,
              );
              const layerEmbedTicket = Layer.succeed(
                EmbedTicket.EmbedTicket,
                EmbedTicket.EmbedTicket.of({
                  verifySecret: (secret) =>
                    secret !== undefined && Redacted.value(secret) === CONNECT_SECRET
                      ? Effect.void
                      : Effect.fail(
                          new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }),
                        ),
                  issue: () => Effect.die("not used"),
                }),
              );
              const layerNablaConfig = Layer.succeed(
                NablaConfig.NablaConfig,
                NablaConfig.NablaConfig.of({
                  configured: false,
                  controlPlaneUrl: undefined,
                  connectionId: "chat-engine",
                  connectionKeyFile: undefined,
                  agentPollInterval: Duration.seconds(10),
                  embedSecretFile: undefined,
                  frameAncestors: [],
                  engineInstance: undefined,
                }),
              );
              const layerDirectEndpoints = Layer.succeed(
                DirectEndpoints.DirectEndpoints,
                DirectEndpoints.DirectEndpoints.of({
                  resolveAvailable: () => Effect.succeed([]),
                  resolve: () => Effect.succeed([]),
                }),
              );
              const layerRoutes = Layer.mergeAll(
                HttpApiBuilder.layer(EnginePeerApi).pipe(
                  Layer.provide(ServerHttp.layerServerEnvironmentHttpApi),
                  Layer.provide(AuthHttp.layer),
                  Layer.provide(
                    McpOAuthHttp.layer.pipe(
                      Layer.provide(McpOAuth.layer),
                      Layer.provide(
                        Layer.mock(CloudLink.CloudLink)({
                          linkState: () =>
                            Effect.succeed({
                              linked: false,
                              cloudUserId: null,
                              relayUrl: null,
                              relayIssuer: null,
                              publishAgentActivity: false,
                            }),
                        }),
                      ),
                    ),
                  ),
                  Layer.provide(AuthHttp.layerAuthenticatedAuth),
                ),
                McpHttpServer.layerMcpTransport(
                  McpHttpServer.toolkitRegistration(PingToolkit, pingHandlers),
                ).pipe(
                  Layer.provide(
                    Layer.mock(McpSessionRegistry.McpSessionRegistry)({
                      resolve: () => Effect.undefined,
                    }),
                  ),
                  Layer.provide(McpOAuth.layerMcpClientAuthenticator),
                ),
                NablaHttp.layerConnectRoutes.pipe(
                  HttpRouter.provideRequest(
                    Layer.mergeAll(layerEmbedTicket, layerNablaConfig, layerDirectEndpoints),
                  ),
                ),
              ).pipe(
                Layer.provide(Layer.succeedContext(peerCtx)),
                Layer.provide(Layer.succeedContext(coreCtx)),
              );
              yield* HttpRouter.serve(layerRoutes, {
                disableListenLog: true,
                disableLogger: true,
              }).pipe(
                Layer.provide(Layer.succeedContext(serverCtx)),
                Layer.provide(Layer.succeedContext(peerCtx)),
                Layer.provide(Layer.succeedContext(coreCtx)),
                Layer.fresh,
                Layer.build,
              );
              return {
                origin,
                environmentId: envId,
                httpClient: Context.get(serverCtx, HttpClient.HttpClient),
                settings: Context.get(coreCtx, ServerSettings.ServerSettingsService),
                sql: Context.get(coreCtx, SqlClient.SqlClient),
                secrets: Context.get(coreCtx, ServerSecretStore.ServerSecretStore),
                fs: Context.get(coreCtx, FileSystem.FileSystem),
                peerMcp: Context.get(peerCtx, PeerMcpClient.PeerMcpClient),
              };
            });

          const failClientSettings = yield* Ref.make(false);
          const hostEngine = yield* startEngine("host-preserve");
          const clientEngine = yield* startEngine("client-preserve", {
            failSettingsUpdate: failClientSettings,
          });
          const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };

          const mintHostPeerToken = () =>
            hostEngine.httpClient
              .execute(
                HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
                  HttpClientRequest.setHeaders(authHeaders),
                  HttpClientRequest.bodyJsonUnsafe({
                    role: "peer",
                    enableLinkedEnvironments: true,
                  }),
                ),
              )
              .pipe(
                Effect.flatMap((res) => res.json),
                Effect.map((body) => (body as { readonly credential: string }).credential),
              );

          const peerLinkSecretFiles = () =>
            clientEngine.fs
              .readDirectory(clientEngine.secrets.directory!)
              .pipe(
                Effect.map((files) =>
                  files.filter((name) => name.startsWith("peer-link-")).toSorted(),
                ),
              );

          // 1. With no prior link and settings save failing -> 500, 0 DB rows, 0 orphan secrets.
          yield* Ref.set(failClientSettings, true);
          const freshFailRes = yield* clientEngine.httpClient.execute(
            HttpClientRequest.post("/api/nabla/peer-links/link").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                origin: hostEngine.origin,
                expectedEnvironmentId: hostEngine.environmentId,
                pairingToken: yield* mintHostPeerToken(),
              }),
            ),
          );
          expect(freshFailRes.status).toBe(500);
          expect(yield* freshFailRes.json).toMatchObject({
            error: { code: "peer_links_enable_failed" },
          });
          expect(yield* clientEngine.sql`SELECT * FROM peer_environment_links`).toEqual([]);
          expect(yield* peerLinkSecretFiles()).toEqual([]);

          // 2. Establish a working PeerLink initially while settings write succeeds.
          yield* Ref.set(failClientSettings, false);
          const initialRes = yield* clientEngine.httpClient.execute(
            HttpClientRequest.post("/api/nabla/peer-links/link").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                origin: hostEngine.origin,
                expectedEnvironmentId: hostEngine.environmentId,
                pairingToken: yield* mintHostPeerToken(),
                access: "auto",
              }),
            ),
          );
          expect(initialRes.status).toBe(200);
          type PeerLinkDbRow = {
            readonly environment_id: string;
            readonly secret_name: string;
            readonly label: string;
            readonly urls_json: string;
            readonly access: string;
            readonly linked_at: string;
            readonly expires_at: string;
            readonly last_reached_at: string | null;
            readonly last_error: string | null;
            readonly fenced: number;
          };
          const [originalRow] = yield* clientEngine.sql<PeerLinkDbRow>`
            SELECT * FROM peer_environment_links WHERE environment_id = ${hostEngine.environmentId}
          `;
          expect(originalRow).toBeDefined();
          const originalSecretBytes = Array.from(
            Option.getOrThrow(yield* clientEngine.secrets.get(originalRow!.secret_name)),
          );
          expect(yield* peerLinkSecretFiles()).toEqual([`${originalRow!.secret_name}.bin`]);

          // 3. Turn linkedEnvironmentsEnabled off on Client, inject a settings save failure,
          //    and re-link the same Host -> MUST return 500 AND preserve original row + secret!
          yield* clientEngine.settings.updateSettings({ linkedEnvironmentsEnabled: false });
          yield* Ref.set(failClientSettings, true);

          const relinkFailRes = yield* clientEngine.httpClient.execute(
            HttpClientRequest.post("/api/nabla/peer-links/link").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                origin: hostEngine.origin,
                expectedEnvironmentId: hostEngine.environmentId,
                pairingToken: yield* mintHostPeerToken(),
                access: "read-only",
              }),
            ),
          );
          expect(relinkFailRes.status).toBe(500);
          expect(yield* relinkFailRes.json).toMatchObject({
            error: { code: "peer_links_enable_failed" },
          });
          expect((yield* clientEngine.settings.getSettings).linkedEnvironmentsEnabled).toBe(false);

          const rowsAfterFailure = yield* clientEngine.sql<PeerLinkDbRow>`
            SELECT * FROM peer_environment_links WHERE environment_id = ${hostEngine.environmentId}
          `;
          expect(rowsAfterFailure).toEqual([originalRow]);
          const preservedSecretBytes = Array.from(
            Option.getOrThrow(yield* clientEngine.secrets.get(originalRow!.secret_name)),
          );
          expect(preservedSecretBytes).toEqual(originalSecretBytes);
          // The newly written secret from the failed re-link was cleaned up (only the original remains).
          expect(yield* peerLinkSecretFiles()).toEqual([`${originalRow!.secret_name}.bin`]);

          // 4. Recover settings: the preserved original PeerLink & secret still work without re-pairing!
          yield* Ref.set(failClientSettings, false);
          yield* clientEngine.settings.updateSettings({ linkedEnvironmentsEnabled: true });
          const pinged = yield* clientEngine.peerMcp.call({
            environmentId: hostEngine.environmentId,
            tool: "ping",
            arguments: {},
            limits: { runtimeMode: "auto", interactionMode: "default" },
            success: PingResult,
          });
          expect(pinged).toEqual({ pong: true, caller: "Nabla · client-preserve" });
        }),
      ),
  );

  it.live(
    "implements D684 cryptographic binding hooks: connect-info signing key, directProof challenge, and deviceThumbprint grant -> Bearer/MCP session -> live /ws bulk revocation",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          class FullD684Api extends HttpApi.make("environment")
            .add(EnvironmentHttpApi.groups.metadata)
            .add(EnvironmentHttpApi.groups.auth)
            .add(EnvironmentHttpApi.groups.mcpOAuth) {}

          const serverCtx = yield* Layer.build(
            Layer.fresh(
              Layer.merge(
                NodeHttpServer.layer(NodeHttp.createServer, {
                  host: "127.0.0.1",
                  port: 0,
                }),
                FetchHttpClient.layer,
              ),
            ),
          );
          const httpServer = Context.get(serverCtx, HttpServer.HttpServer);
          if (httpServer.address._tag === "UnixPathAddress") {
            return yield* Effect.die("expected TCP address");
          }
          const port = httpServer.address.port;
          const httpBaseUrl = `http://127.0.0.1:${port}`;
          const wsBaseUrl = `ws://127.0.0.1:${port}`;

          const coreCtx = yield* Layer.merge(EnvironmentAuth.layer, EnvironmentKeys.layer).pipe(
            Layer.provide(ManagedPolicy.layerTest()),
            Layer.provideMerge(ServerSettings.layerTest({ linkedEnvironmentsEnabled: true })),
            Layer.provideMerge(SqlitePersistence.layerMemory),
            Layer.provideMerge(ServerEnvironment.layer),
            Layer.provideMerge(ServerSecretStore.layer),
            Layer.provideMerge(
              ServerConfig.layerTest(process.cwd(), { prefix: "nabla-d684-hooks-" }),
            ),
            Layer.provideMerge(Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer)),
            Layer.fresh,
            Layer.build,
          );

          const layerEmbedTicket = Layer.succeed(
            EmbedTicket.EmbedTicket,
            EmbedTicket.EmbedTicket.of({
              verifySecret: (secret) =>
                secret !== undefined && Redacted.value(secret) === CONNECT_SECRET
                  ? Effect.void
                  : Effect.fail(
                      new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }),
                    ),
              issue: () => Effect.die("not used"),
            }),
          );
          const layerNablaConfig = Layer.succeed(
            NablaConfig.NablaConfig,
            NablaConfig.NablaConfig.of({
              configured: false,
              controlPlaneUrl: undefined,
              connectionId: "chat-engine",
              connectionKeyFile: undefined,
              agentPollInterval: Duration.seconds(10),
              embedSecretFile: undefined,
              frameAncestors: [],
              engineInstance: undefined,
              connectDirectMode: "private",
            }),
          );
          const layerDirectEndpoints = Layer.succeed(
            DirectEndpoints.DirectEndpoints,
            DirectEndpoints.DirectEndpoints.of({
              resolveAvailable: () => Effect.succeed([]),
              resolve: () => Effect.succeed([]),
            }),
          );
          const layerPeerLinksStub = Layer.succeed(
            PeerLinks.PeerLinks,
            PeerLinks.PeerLinks.of({
              enabled: Effect.succeed(true),
              list: Effect.succeed([]),
              get: () => Effect.succeedNone,
              link: () => Effect.die("not used"),
              unlink: () => Effect.succeed(false),
              resolve: () => Effect.die("not used"),
              recordOutcome: () => Effect.void,
            }),
          );

          // Mount a real `/ws` RPC WebSocket route wired with `SessionStore.awaitInvalidation`
          // matching `apps/server/src/ws.ts` so we prove live sockets close immediately on revoke.
          const EmptyWsRpcGroup = RpcGroup.make();
          const layerLiveWsRoute = HttpRouter.add(
            "GET",
            "/ws",
            Effect.gen(function* () {
              const request = yield* HttpServerRequest.HttpServerRequest;
              const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
              const sessions = yield* SessionStore.SessionStore;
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
              const rpcWebSocketHttpEffect = yield* Effect.gen(function* () {
                const { protocol, httpEffect } =
                  yield* RpcServer.makeProtocolWithHttpEffectWebsocket;
                yield* RpcServer.make(EmptyWsRpcGroup).pipe(
                  Effect.provideService(RpcServer.Protocol, protocol),
                  Effect.forkScoped,
                );
                return httpEffect;
              }).pipe(
                Effect.provide(
                  EmptyWsRpcGroup.toLayer({}).pipe(Layer.provideMerge(RpcSerialization.layerJson)),
                ),
              );
              return yield* Effect.acquireUseRelease(
                sessions.markConnected(session.sessionId),
                () =>
                  Effect.raceFirst(
                    rpcWebSocketHttpEffect,
                    sessions.awaitInvalidation(session.sessionId, session.proofKeyThumbprint).pipe(
                      Effect.as(HttpServerResponse.empty()),
                      Effect.catchTags({
                        SessionCredentialVerificationError: (error) =>
                          AuthHttp.failEnvironmentInternal("internal_error", error),
                      }),
                    ),
                  ),
                () => sessions.markDisconnected(session.sessionId),
              );
            }).pipe(
              Effect.catchTags({
                EnvironmentAuthInvalidError: HttpServerRespondable.toResponse,
                EnvironmentInternalError: HttpServerRespondable.toResponse,
              }),
            ),
          );

          const layerRoutes = Layer.mergeAll(
            HttpApiBuilder.layer(FullD684Api).pipe(
              Layer.provide(ServerHttp.layerServerEnvironmentHttpApi),
              Layer.provide(AuthHttp.layer),
              Layer.provide(
                McpOAuthHttp.layer.pipe(
                  Layer.provide(McpOAuth.layer),
                  Layer.provide(
                    Layer.mock(CloudLink.CloudLink)({
                      linkState: () =>
                        Effect.succeed({
                          linked: false,
                          cloudUserId: null,
                          relayUrl: null,
                          relayIssuer: null,
                          publishAgentActivity: false,
                        }),
                    }),
                  ),
                ),
              ),
              Layer.provide(AuthHttp.layerAuthenticatedAuth),
            ),
            layerLiveWsRoute,
            NablaHttp.layerConnectRoutes.pipe(
              Layer.provide(layerPeerLinksStub),
              HttpRouter.provideRequest(
                Layer.mergeAll(layerEmbedTicket, layerNablaConfig, layerDirectEndpoints),
              ),
            ),
          ).pipe(Layer.provide(Layer.succeedContext(coreCtx)));

          yield* HttpRouter.serve(layerRoutes, {
            disableListenLog: true,
            disableLogger: true,
          }).pipe(
            Layer.provide(Layer.succeedContext(serverCtx)),
            Layer.provide(Layer.succeedContext(coreCtx)),
            Layer.fresh,
            Layer.build,
          );

          const auth = Context.get(coreCtx, EnvironmentAuth.EnvironmentAuth);
          const sessionsStore = Context.get(coreCtx, SessionStore.SessionStore);
          const client = Context.get(serverCtx, HttpClient.HttpClient);
          const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };

          // ── Hook 1: GET /api/nabla/connect-info ──────────────────────────────────────
          const infoRes = yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/nabla/connect-info`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
            ),
          );
          expect(infoRes.status).toBe(200);
          const infoBody = (yield* infoRes.json) as {
            readonly environmentId: string;
            readonly connectProtocolVersion: number;
            readonly engineSigningPublicKey: string;
          };
          expect(infoBody.connectProtocolVersion).toBe(1);
          expect(/^[A-Za-z0-9_-]{43}$/u.test(infoBody.engineSigningPublicKey)).toBe(true);
          expect(Buffer.from(infoBody.engineSigningPublicKey, "base64url").byteLength).toBe(32);

          // ── Hook 2: GET /.well-known/nabla-engine/environment?challenge=... ──────────
          const plainDescRes = yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/.well-known/nabla-engine/environment`),
          );
          expect(plainDescRes.status).toBe(200);
          const plainDesc = (yield* plainDescRes.json) as Record<string, unknown>;
          expect("directProof" in plainDesc).toBe(false);

          const probeChallenge = NodeCrypto.randomBytes(24).toString("base64url");
          const provedDescRes = yield* client.execute(
            HttpClientRequest.get(
              `${httpBaseUrl}/.well-known/nabla-engine/environment?challenge=${probeChallenge}`,
            ),
          );
          expect(provedDescRes.status).toBe(200);
          const provedDesc = (yield* provedDescRes.json) as {
            readonly environmentId: string;
            readonly directProof: {
              readonly challenge: string;
              readonly publicKey: string;
              readonly signature: string;
            };
          };
          expect(provedDesc.environmentId).toBe(infoBody.environmentId);
          expect(provedDesc.directProof.challenge).toBe(probeChallenge);
          expect(provedDesc.directProof.publicKey).toBe(infoBody.engineSigningPublicKey);
          const sigBuf = Buffer.from(provedDesc.directProof.signature, "base64url");
          expect(sigBuf.byteLength).toBe(64);
          const pubKeyObj = NodeCrypto.createPublicKey({
            key: { kty: "OKP", crv: "Ed25519", x: infoBody.engineSigningPublicKey },
            format: "jwk",
          });
          expect(
            NodeCrypto.verify(
              null,
              Buffer.from(`nabla-direct-v1|${provedDesc.environmentId}|${probeChallenge}`, "utf8"),
              pubKeyObj,
              sigBuf,
            ),
          ).toBe(true);

          for (const badChallenge of ["", "short", "a".repeat(129), "invalid$chars_123456"]) {
            const badRes = yield* client.execute(
              HttpClientRequest.get(
                `${httpBaseUrl}/.well-known/nabla-engine/environment?challenge=${encodeURIComponent(badChallenge)}`,
              ),
            );
            expect(badRes.status, badChallenge).toBe(400);
          }

          // ── Hook 3: Validate invalid deviceThumbprint rejection ──────────────────────
          for (const badThumbprint of ["", "too-short", "a".repeat(129), "bad/thumbprint_123456"]) {
            const badMint = yield* client.execute(
              HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
                HttpClientRequest.setHeaders(authHeaders),
                HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint: badThumbprint }),
              ),
            );
            expect(badMint.status, badThumbprint).toBe(400);
          }

          // ── Hook 3(a): Revoking BEFORE redemption invalidates unconsumed grant ───────
          const preRedeemThumbprint = NodeCrypto.randomBytes(24).toString("base64url");
          const unredeemedRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "client",
                label: "Pending Laptop",
                deviceThumbprint: preRedeemThumbprint,
              }),
            ),
          );
          expect(unredeemedRes.status).toBe(200);
          const unredeemed = (yield* unredeemedRes.json) as { readonly credential: string };

          const preRevokeRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-clients/revoke`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint: preRedeemThumbprint }),
            ),
          );
          expect(preRevokeRes.status).toBe(200);
          expect(yield* preRevokeRes.json).toEqual({
            ok: true,
            revoked: true,
            kind: "device",
            revokedGrants: 1,
            revokedSessions: 0,
          });

          // Attempting to redeem the revoked grant MUST fail.
          const postRevokeExchange = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/token`).pipe(
              HttpClientRequest.bodyUrlParams({
                grant_type: AuthTokenExchangeGrantType,
                subject_token: unredeemed.credential,
                subject_token_type: AuthEnvironmentBootstrapTokenType,
                requested_token_type: AuthAccessTokenType,
              }),
            ),
          );
          expect(postRevokeExchange.status).toBe(401);

          // Idempotent second revoke returns revoked:false, revokedGrants:0, revokedSessions:0.
          const preRevokeAgain = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-clients/revoke`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint: preRedeemThumbprint }),
            ),
          );
          expect(yield* preRevokeAgain.json).toEqual({
            ok: true,
            revoked: false,
            kind: "device",
            revokedGrants: 0,
            revokedSessions: 0,
          });

          // ── Hook 3(a2): One credential is taken back by its id, while no device has used it ──
          const takeBack = (credentialId: string) =>
            client
              .execute(
                HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-clients/revoke`).pipe(
                  HttpClientRequest.setHeaders(authHeaders),
                  HttpClientRequest.bodyJsonUnsafe({ credentialId }),
                ),
              )
              .pipe(Effect.flatMap((response) => response.json));
          const unusedGrantRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint: preRedeemThumbprint }),
            ),
          );
          const unusedGrant = (yield* unusedGrantRes.json) as {
            readonly credential: string;
            readonly credentialId: string;
          };
          expect(yield* takeBack(unusedGrant.credentialId)).toEqual({
            ok: true,
            revoked: true,
            kind: "credential",
            credentialId: unusedGrant.credentialId,
            state: "withdrawn",
            consumedBy: null,
            revokedGrants: 1,
            revokedSessions: 0,
          });
          // A second ask is told it was already taken back, never that a device used it.
          expect(yield* takeBack(unusedGrant.credentialId)).toEqual({
            ok: true,
            revoked: false,
            kind: "credential",
            credentialId: unusedGrant.credentialId,
            state: "already_revoked",
            consumedBy: null,
            revokedGrants: 0,
            revokedSessions: 0,
          });
          const takenBackExchange = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/token`).pipe(
              HttpClientRequest.bodyUrlParams({
                grant_type: AuthTokenExchangeGrantType,
                subject_token: unusedGrant.credential,
                subject_token_type: AuthEnvironmentBootstrapTokenType,
                requested_token_type: AuthAccessTokenType,
              }),
            ),
          );
          expect(takenBackExchange.status).toBe(401);

          // Non-Connect pairing credentials (manual links, startup tokens, MCP approval codes) stay untouched,
          // and empty or mixed identifiers with credentialId/sessionId are rejected with 400.
          const manualPairing = yield* auth.issuePairingCredential({ label: "Manual Browser Link" });
          const startupPairing = yield* auth.issueStartupPairingCredential();
          const mcpApprovalPairing = yield* auth.issuePairingCredential({
            label: "MCP Read Approval",
            access: "read-only",
          });
          for (const nonConnectId of [
            manualPairing.id,
            startupPairing.id,
            mcpApprovalPairing.id,
            "never-issued-credential",
          ]) {
            expect(yield* takeBack(nonConnectId)).toEqual({
              ok: true,
              revoked: false,
              kind: "credential",
              credentialId: nonConnectId,
              state: "not_found",
              consumedBy: null,
              revokedGrants: 0,
              revokedSessions: 0,
            });
          }
          const manualExchangeAfterTakeBack = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/token`).pipe(
              HttpClientRequest.bodyUrlParams({
                grant_type: AuthTokenExchangeGrantType,
                subject_token: manualPairing.credential,
                subject_token_type: AuthEnvironmentBootstrapTokenType,
                requested_token_type: AuthAccessTokenType,
              }),
            ),
          );
          expect(manualExchangeAfterTakeBack.status).toBe(200);

          for (const badBody of [
            { credentialId: "   " },
            { credentialId: "cred-1", deviceThumbprint: preRedeemThumbprint },
            { credentialId: "cred-1", sessionId: "sess-1" },
            { credentialId: "cred-1", clientId: "client-1" },
            { sessionId: "sess-1", clientId: "client-1" },
          ]) {
            const badRevokeRes = yield* client.execute(
              HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-clients/revoke`).pipe(
                HttpClientRequest.setHeaders(authHeaders),
                HttpClientRequest.bodyJsonUnsafe(badBody),
              ),
            );
            expect(badRevokeRes.status, JSON.stringify(badBody)).toBe(400);
          }

          // ── Hook 3(b): Plain Bearer session (NO DPoP!) + live /ws closes on revoke ───
          const bearerThumbprint = NodeCrypto.randomBytes(24).toString("base64url");
          const bearerGrantRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "client",
                label: "Plain Bearer Device",
                deviceThumbprint: bearerThumbprint,
              }),
            ),
          );
          expect(bearerGrantRes.status).toBe(200);
          const bearerGrant = (yield* bearerGrantRes.json) as {
            readonly credential: string;
            readonly credentialId: string;
          };

          const bearerTokenRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/token`).pipe(
              HttpClientRequest.bodyUrlParams({
                grant_type: AuthTokenExchangeGrantType,
                subject_token: bearerGrant.credential,
                subject_token_type: AuthEnvironmentBootstrapTokenType,
                requested_token_type: AuthAccessTokenType,
              }),
            ),
          );
          expect(bearerTokenRes.status).toBe(200);
          const bearerToken = (yield* bearerTokenRes.json) as {
            readonly access_token: string;
            readonly token_type: string;
          };
          expect(bearerToken.token_type).toBe("Bearer");

          // The device has used this credential, so nothing is taken back and the answer names the
          // session it opened, which carries the credential's id.
          expect(yield* takeBack(bearerGrant.credentialId)).toEqual({
            ok: true,
            revoked: false,
            kind: "credential",
            credentialId: bearerGrant.credentialId,
            state: "consumed",
            consumedBy: {
              sessionId: bearerGrant.credentialId,
              active: true,
              deviceThumbprint: bearerThumbprint,
            },
            revokedGrants: 0,
            revokedSessions: 0,
          });
          // That session is no evidence for another credential of the same device.
          const spareGrant = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint: bearerThumbprint }),
            ),
          )).json) as { readonly credentialId: string };
          expect(yield* takeBack(spareGrant.credentialId)).toMatchObject({
            revoked: true,
            credentialId: spareGrant.credentialId,
            state: "withdrawn",
            consumedBy: null,
          });

          // Verify GET /api/auth/session authenticates before revoke.
          const sessionBefore = yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/auth/session`).pipe(
              HttpClientRequest.setHeaders({ authorization: `Bearer ${bearerToken.access_token}` }),
            ),
          );
          expect(sessionBefore.status).toBe(200);
          expect(yield* sessionBefore.json).toMatchObject({
            authenticated: true,
            sessionMethod: "bearer-access-token",
          });

          // Mint RPC wsTicket and open a REAL live WebSocket to /ws.
          const wsTicketRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/auth/websocket-ticket/rpc`).pipe(
              HttpClientRequest.setHeaders({ authorization: `Bearer ${bearerToken.access_token}` }),
            ),
          );
          expect(wsTicketRes.status).toBe(200);
          const wsTicketBody = (yield* wsTicketRes.json) as { readonly ticket: string };

          const socket = yield* Effect.acquireRelease(
            Effect.sync(
              () =>
                new WebSocket(
                  `${wsBaseUrl}/ws?wsTicket=${encodeURIComponent(wsTicketBody.ticket)}`,
                ),
            ),
            (ws) => Effect.sync(() => ws.terminate()),
          );
          yield* Effect.promise(
            () =>
              new Promise<void>((resolve, reject) => {
                socket.once("open", () => resolve());
                socket.once("error", reject);
              }),
          );
          expect(socket.readyState).toBe(WebSocket.OPEN);

          // Confirm GET /api/nabla/connect-clients groups this plain Bearer session under deviceThumbprint.
          const clientsWhileOpenRes = yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/nabla/connect-clients`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
            ),
          );
          expect(clientsWhileOpenRes.status).toBe(200);
          const clientsWhileOpen = (yield* clientsWhileOpenRes.json) as {
            readonly clients: ReadonlyArray<{
              readonly kind: string;
              readonly clientId: string;
              readonly deviceThumbprint: string | null;
              readonly connected: boolean;
              readonly activeSessionIds?: ReadonlyArray<string>;
            }>;
          };
          const bearerDeviceEntry = clientsWhileOpen.clients.find(
            (c) => c.deviceThumbprint === bearerThumbprint,
          );
          expect(bearerDeviceEntry).toMatchObject({
            kind: "device",
            clientId: bearerThumbprint,
            deviceThumbprint: bearerThumbprint,
            connected: true,
          });
          expect(bearerDeviceEntry?.activeSessionIds).toHaveLength(1);

          // Attach close listener BEFORE invoking revoke, then revoke `{ deviceThumbprint }`.
          const socketClosed = yield* Deferred.make<number>();
          socket.once("close", (code) => {
            Deferred.doneUnsafe(socketClosed, Exit.succeed(code));
          });

          const revokeBearerRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-clients/revoke`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint: bearerThumbprint }),
            ),
          );
          expect(revokeBearerRes.status).toBe(200);
          expect(yield* revokeBearerRes.json).toEqual({
            ok: true,
            revoked: true,
            kind: "device",
            revokedGrants: 0,
            revokedSessions: 1,
          });

          // Live WebSocket closes IMMEDIATELY and GET /api/auth/session returns authenticated: false!
          yield* Deferred.await(socketClosed).pipe(Effect.timeout(Duration.seconds(5)));
          expect(socket.readyState).not.toBe(WebSocket.OPEN);

          const sessionAfter = yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/auth/session`).pipe(
              HttpClientRequest.setHeaders({ authorization: `Bearer ${bearerToken.access_token}` }),
            ),
          );
          expect(sessionAfter.status).toBe(200);
          expect(yield* sessionAfter.json).toMatchObject({ authenticated: false });
          expect(yield* takeBack(bearerGrant.credentialId)).toMatchObject({
            state: "consumed",
            consumedBy: { sessionId: bearerGrant.credentialId, active: false },
          });

          // ── Hook 3(c) + (d): PeerLinks MCP OAuth propagation, bulk revoke, and isolation ──
          // Create unrelated local browser cookie session and third-party mcp-client session.
          const localLink = yield* auth.createPairingLink({
            scopes: AuthStandardClientScopes,
            label: "Local Owner Browser",
          });
          const localBrowser = yield* auth.createBrowserSession(localLink.credential, {
            label: "Local Owner Browser",
            deviceType: "desktop",
          });
          const thirdPartyMcp = yield* auth.issueMcpClientSession({
            label: "Unrelated Third-Party MCP",
            access: "auto",
            peerLink: false,
            client: { deviceType: "bot" },
          });

          const peerThumbprint = NodeCrypto.randomBytes(24).toString("base64url");
          // Mint TWO peer grants for the same deviceThumbprint: redeem #1, leave #2 unconsumed.
          const peerGrant1 = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "peer",
                access: "auto",
                label: "Linked Peer Device",
                deviceThumbprint: peerThumbprint,
              }),
            ),
          )).json) as { readonly credential: string };
          const peerGrant2 = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "peer",
                access: "auto",
                label: "Linked Peer Device (Unspent)",
                deviceThumbprint: peerThumbprint,
              }),
            ),
          )).json) as { readonly credential: string };

          // Complete real PeerLinks MCP OAuth handshake (register -> decision -> token) for peerGrant1.
          const redirectUri = "http://127.0.0.1/nabla-peer-callback";
          const peerReg = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/mcp/register`).pipe(
              HttpClientRequest.bodyJsonUnsafe({
                client_name: "Nabla · Peer Laptop",
                redirect_uris: [redirectUri],
                software_id: MCP_PEER_LINK_SOFTWARE_ID,
              }),
            ),
          )).json) as { readonly client_id: string };
          const pkceVerifier = NodeCrypto.randomBytes(32).toString("base64url");
          const pkceChallenge = NodeCrypto.createHash("sha256")
            .update(pkceVerifier)
            .digest("base64url");
          const decisionRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/mcp/decision`).pipe(
              HttpClientRequest.bodyJsonUnsafe({
                authorization: {
                  response_type: "code",
                  client_id: peerReg.client_id,
                  redirect_uri: redirectUri,
                  code_challenge: pkceChallenge,
                  code_challenge_method: "S256",
                },
                decision: { _tag: "pairing-code", access: "auto", code: peerGrant1.credential },
              }),
            ),
          );
          expect(decisionRes.status).toBe(200);
          const decisionBody = (yield* decisionRes.json) as { readonly redirectTo: string };
          const authCode = new URL(decisionBody.redirectTo).searchParams.get("code");
          expect(authCode).toBeTruthy();

          const mcpTokenRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/mcp/token`).pipe(
              HttpClientRequest.bodyUrlParams({
                grant_type: "authorization_code",
                code: authCode!,
                redirect_uri: redirectUri,
                client_id: peerReg.client_id,
                code_verifier: pkceVerifier,
              }),
            ),
          );
          expect(mcpTokenRes.status).toBe(200);
          const peerMcpToken = (yield* mcpTokenRes.json) as { readonly access_token: string };

          // Also verify mid-handshake race protection: revoke between `/oauth/mcp/decision` and `/oauth/mcp/token`.
          const inFlightThumbprint = NodeCrypto.randomBytes(24).toString("base64url");
          const inFlightGrant = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "peer",
                access: "auto",
                deviceThumbprint: inFlightThumbprint,
              }),
            ),
          )).json) as { readonly credential: string };
          const inFlightVerifier = NodeCrypto.randomBytes(32).toString("base64url");
          const inFlightChallenge = NodeCrypto.createHash("sha256")
            .update(inFlightVerifier)
            .digest("base64url");
          const inFlightDecision = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/mcp/decision`).pipe(
              HttpClientRequest.bodyJsonUnsafe({
                authorization: {
                  response_type: "code",
                  client_id: peerReg.client_id,
                  redirect_uri: redirectUri,
                  code_challenge: inFlightChallenge,
                  code_challenge_method: "S256",
                },
                decision: { _tag: "pairing-code", access: "auto", code: inFlightGrant.credential },
              }),
            ),
          )).json) as { readonly redirectTo: string };
          const inFlightCode = new URL(inFlightDecision.redirectTo).searchParams.get("code")!;
          yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-clients/revoke`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint: inFlightThumbprint }),
            ),
          );
          const inFlightTokenRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/mcp/token`).pipe(
              HttpClientRequest.bodyUrlParams({
                grant_type: "authorization_code",
                code: inFlightCode,
                redirect_uri: redirectUri,
                client_id: peerReg.client_id,
                code_verifier: inFlightVerifier,
              }),
            ),
          );
          expect(inFlightTokenRes.status).toBe(400);

          // Verify GET /api/nabla/connect-clients groups the bound PeerLinks MCP session under
          // peerThumbprint while strictly excluding browser cookie and unrelated third-party MCP.
          const clientsWithPeer = (yield* (yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/nabla/connect-clients`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
            ),
          )).json) as {
            readonly clients: ReadonlyArray<{
              readonly kind: string;
              readonly clientId: string;
              readonly deviceThumbprint: string | null;
              readonly label: string | null;
              readonly activeSessionIds?: ReadonlyArray<string>;
            }>;
          };
          expect(clientsWithPeer.clients).toHaveLength(1);
          expect(clientsWithPeer.clients[0]).toMatchObject({
            kind: "device",
            clientId: peerThumbprint,
            deviceThumbprint: peerThumbprint,
          });
          expect(clientsWithPeer.clients[0]?.activeSessionIds).toHaveLength(1);
          expect(
            clientsWithPeer.clients.some(
              (c) => c.label === "Local Owner Browser" || c.label === "Unrelated Third-Party MCP",
            ),
          ).toBe(false);

          // Confirm PeerLinks MCP token authenticates before revoke.
          const mcpAuthBefore = yield* auth.authenticateMcpClient(
            HttpServerRequest.fromWeb(
              new Request(`${httpBaseUrl}/mcp`, {
                headers: { authorization: `Bearer ${peerMcpToken.access_token}` },
              }),
            ),
          );
          expect(mcpAuthBefore.peerLink).toBe(true);

          // Bulk revoke `{ deviceThumbprint: peerThumbprint }` revokes BOTH unconsumed peerGrant2 AND active MCP session!
          const revokePeerRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-clients/revoke`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint: peerThumbprint }),
            ),
          );
          expect(revokePeerRes.status).toBe(200);
          expect(yield* revokePeerRes.json).toEqual({
            ok: true,
            revoked: true,
            kind: "device",
            revokedGrants: 1,
            revokedSessions: 1,
          });

          // 1. Bound PeerLinks MCP session is now rejected.
          const mcpAuthAfter = yield* auth
            .authenticateMcpClient(
              HttpServerRequest.fromWeb(
                new Request(`${httpBaseUrl}/mcp`, {
                  headers: { authorization: `Bearer ${peerMcpToken.access_token}` },
                }),
              ),
            )
            .pipe(Effect.result);
          expect(mcpAuthAfter._tag).toBe("Failure");

          // 2. Unconsumed peerGrant2 can no longer be redeemed.
          const grant2After = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/mcp/decision`).pipe(
              HttpClientRequest.bodyJsonUnsafe({
                authorization: {
                  response_type: "code",
                  client_id: peerReg.client_id,
                  redirect_uri: redirectUri,
                  code_challenge: pkceChallenge,
                  code_challenge_method: "S256",
                },
                decision: { _tag: "pairing-code", access: "auto", code: peerGrant2.credential },
              }),
            ),
          );
          expect(grant2After.status).toBe(400);

          // 3. Unrelated third-party mcp-client session is 100% untouched!
          const thirdPartyAfter = yield* auth.authenticateMcpClient(
            HttpServerRequest.fromWeb(
              new Request(`${httpBaseUrl}/mcp`, {
                headers: { authorization: `Bearer ${thirdPartyMcp.token}` },
              }),
            ),
          );
          expect(thirdPartyAfter.sessionId).toBe(thirdPartyMcp.sessionId);

          // 4. Local browser cookie session is 100% untouched!
          const browserSessionAfter = yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/auth/session`).pipe(
              HttpClientRequest.setHeaders({
                cookie: `${sessionsStore.cookieName}=${localBrowser.sessionToken}`,
              }),
            ),
          );
          expect(browserSessionAfter.status).toBe(200);
          expect(yield* browserSessionAfter.json).toMatchObject({
            authenticated: true,
            sessionMethod: "browser-session-cookie",
          });
        }),
      ),
  );

  it.live(
    "rolls back grants, device trust, sessions, bindings, and revocation epoch atomically when device revocation fails mid-transaction, then closes live /ws on retry",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          class AtomicRevokeApi extends HttpApi.make("environment")
            .add(EnvironmentHttpApi.groups.metadata)
            .add(EnvironmentHttpApi.groups.auth)
            .add(EnvironmentHttpApi.groups.mcpOAuth) {}

          const serverCtx = yield* Layer.build(
            Layer.fresh(
              Layer.merge(
                NodeHttpServer.layer(NodeHttp.createServer, {
                  host: "127.0.0.1",
                  port: 0,
                }),
                FetchHttpClient.layer,
              ),
            ),
          );
          const httpServer = Context.get(serverCtx, HttpServer.HttpServer);
          if (httpServer.address._tag === "UnixPathAddress") {
            return yield* Effect.die("expected TCP address");
          }
          const port = httpServer.address.port;
          const httpBaseUrl = `http://127.0.0.1:${port}`;
          const wsBaseUrl = `ws://127.0.0.1:${port}`;

          const coreCtx = yield* Layer.merge(EnvironmentAuth.layer, EnvironmentKeys.layer).pipe(
            Layer.provide(ManagedPolicy.layerTest()),
            Layer.provideMerge(ServerSettings.layerTest({ linkedEnvironmentsEnabled: true })),
            Layer.provideMerge(SqlitePersistence.layerMemory),
            Layer.provideMerge(ServerEnvironment.layer),
            Layer.provideMerge(ServerSecretStore.layer),
            Layer.provideMerge(
              ServerConfig.layerTest(process.cwd(), { prefix: "nabla-atomic-revoke-" }),
            ),
            Layer.provideMerge(Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer)),
            Layer.fresh,
            Layer.build,
          );

          const layerEmbedTicket = Layer.succeed(
            EmbedTicket.EmbedTicket,
            EmbedTicket.EmbedTicket.of({
              verifySecret: (secret) =>
                secret !== undefined && Redacted.value(secret) === CONNECT_SECRET
                  ? Effect.void
                  : Effect.fail(
                      new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }),
                    ),
              issue: () => Effect.die("not used"),
            }),
          );
          const layerNablaConfig = Layer.succeed(
            NablaConfig.NablaConfig,
            NablaConfig.NablaConfig.of({
              configured: false,
              controlPlaneUrl: undefined,
              connectionId: "chat-engine",
              connectionKeyFile: undefined,
              agentPollInterval: Duration.seconds(10),
              embedSecretFile: undefined,
              frameAncestors: [],
              engineInstance: undefined,
              connectDirectMode: "private",
            }),
          );
          const layerDirectEndpoints = Layer.succeed(
            DirectEndpoints.DirectEndpoints,
            DirectEndpoints.DirectEndpoints.of({
              resolveAvailable: () => Effect.succeed([]),
              resolve: () => Effect.succeed([]),
            }),
          );
          const layerPeerLinksStub = Layer.succeed(
            PeerLinks.PeerLinks,
            PeerLinks.PeerLinks.of({
              enabled: Effect.succeed(true),
              list: Effect.succeed([]),
              get: () => Effect.succeedNone,
              link: () => Effect.die("not used"),
              unlink: () => Effect.succeed(false),
              resolve: () => Effect.die("not used"),
              recordOutcome: () => Effect.void,
            }),
          );

          const EmptyWsRpcGroup = RpcGroup.make();
          const layerLiveWsRoute = HttpRouter.add(
            "GET",
            "/ws",
            Effect.gen(function* () {
              const request = yield* HttpServerRequest.HttpServerRequest;
              const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
              const sessions = yield* SessionStore.SessionStore;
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
              const rpcWebSocketHttpEffect = yield* Effect.gen(function* () {
                const { protocol, httpEffect } =
                  yield* RpcServer.makeProtocolWithHttpEffectWebsocket;
                yield* RpcServer.make(EmptyWsRpcGroup).pipe(
                  Effect.provideService(RpcServer.Protocol, protocol),
                  Effect.forkScoped,
                );
                return httpEffect;
              }).pipe(
                Effect.provide(
                  EmptyWsRpcGroup.toLayer({}).pipe(Layer.provideMerge(RpcSerialization.layerJson)),
                ),
              );
              return yield* Effect.acquireUseRelease(
                sessions.markConnected(session.sessionId),
                () =>
                  Effect.raceFirst(
                    rpcWebSocketHttpEffect,
                    sessions.awaitInvalidation(session.sessionId, session.proofKeyThumbprint).pipe(
                      Effect.as(HttpServerResponse.empty()),
                      Effect.catchTags({
                        SessionCredentialVerificationError: (error) =>
                          AuthHttp.failEnvironmentInternal("internal_error", error),
                      }),
                    ),
                  ),
                () => sessions.markDisconnected(session.sessionId),
              );
            }).pipe(
              Effect.catchTags({
                EnvironmentAuthInvalidError: HttpServerRespondable.toResponse,
                EnvironmentInternalError: HttpServerRespondable.toResponse,
              }),
            ),
          );

          const layerRoutes = Layer.mergeAll(
            HttpApiBuilder.layer(AtomicRevokeApi).pipe(
              Layer.provide(ServerHttp.layerServerEnvironmentHttpApi),
              Layer.provide(AuthHttp.layer),
              Layer.provide(
                McpOAuthHttp.layer.pipe(
                  Layer.provide(McpOAuth.layer),
                  Layer.provide(
                    Layer.mock(CloudLink.CloudLink)({
                      linkState: () =>
                        Effect.succeed({
                          linked: false,
                          cloudUserId: null,
                          relayUrl: null,
                          relayIssuer: null,
                          publishAgentActivity: false,
                        }),
                    }),
                  ),
                ),
              ),
              Layer.provide(AuthHttp.layerAuthenticatedAuth),
            ),
            layerLiveWsRoute,
            NablaHttp.layerConnectRoutes.pipe(
              Layer.provide(layerPeerLinksStub),
              HttpRouter.provideRequest(
                Layer.mergeAll(layerEmbedTicket, layerNablaConfig, layerDirectEndpoints),
              ),
            ),
          ).pipe(Layer.provide(Layer.succeedContext(coreCtx)));

          yield* HttpRouter.serve(layerRoutes, {
            disableListenLog: true,
            disableLogger: true,
          }).pipe(
            Layer.provide(Layer.succeedContext(serverCtx)),
            Layer.provide(Layer.succeedContext(coreCtx)),
            Layer.fresh,
            Layer.build,
          );

          const auth = Context.get(coreCtx, EnvironmentAuth.EnvironmentAuth);
          const sql = Context.get(coreCtx, SqlClient.SqlClient);
          const client = Context.get(serverCtx, HttpClient.HttpClient);
          const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };

          const deviceKey = makeDpopKey();
          const deviceThumbprint = deviceKey.thumbprint;
          const nowSec = DateTime.now.pipe(
            Effect.map((now) => Math.floor(now.epochMilliseconds / 1000)),
          );

          // 1. Trust device via Cloud Connect DPoP exchange.
          const cloudCred = yield* auth.issueConnectCredential({
            proofKeyThumbprint: deviceThumbprint,
            requireApproval: false,
          });
          const cloudTokenRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/token`).pipe(
              HttpClientRequest.setHeaders({
                dpop: deviceKey.sign({
                  method: "POST",
                  url: `${httpBaseUrl}/oauth/token`,
                  token: "",
                  iat: yield* nowSec,
                }),
              }),
              HttpClientRequest.bodyUrlParams({
                grant_type: AuthTokenExchangeGrantType,
                subject_token: cloudCred.credential,
                subject_token_type: AuthEnvironmentBootstrapTokenType,
                requested_token_type: AuthAccessTokenType,
              }),
            ),
          );
          expect(cloudTokenRes.status).toBe(200);
          const cloudToken = (yield* cloudTokenRes.json) as { readonly access_token: string };

          // 2. Mint an unconsumed C1 Connect grant bound to `deviceThumbprint`.
          const unspentGrantRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "client",
                label: "Atomic Test Unspent",
                deviceThumbprint,
              }),
            ),
          );
          expect(unspentGrantRes.status).toBe(200);
          const unspentGrant = (yield* unspentGrantRes.json) as {
            readonly credential: string;
          };

          // 3. Mint & redeem a C1 Bearer session bound to `deviceThumbprint` and open a live `/ws`.
          const bearerGrant = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "client",
                label: "Atomic Test Bearer",
                deviceThumbprint,
              }),
            ),
          )).json) as { readonly credential: string };
          const bearerToken = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/token`).pipe(
              HttpClientRequest.bodyUrlParams({
                grant_type: AuthTokenExchangeGrantType,
                subject_token: bearerGrant.credential,
                subject_token_type: AuthEnvironmentBootstrapTokenType,
                requested_token_type: AuthAccessTokenType,
              }),
            ),
          )).json) as { readonly access_token: string };
          const wsTicketBody = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/auth/websocket-ticket/rpc`).pipe(
              HttpClientRequest.setHeaders({ authorization: `Bearer ${bearerToken.access_token}` }),
            ),
          )).json) as { readonly ticket: string };
          const socket = yield* Effect.acquireRelease(
            Effect.sync(
              () =>
                new WebSocket(
                  `${wsBaseUrl}/ws?wsTicket=${encodeURIComponent(wsTicketBody.ticket)}`,
                ),
            ),
            (ws) => Effect.sync(() => ws.terminate()),
          );
          yield* Effect.promise(
            () =>
              new Promise<void>((resolve, reject) => {
                socket.once("open", () => resolve());
                socket.once("error", reject);
              }),
          );
          expect(socket.readyState).toBe(WebSocket.OPEN);

          // 4. Start an in-flight PeerLinks MCP OAuth PKCE code bound to `deviceThumbprint`
          //    (captures current `revocationEpoch` BEFORE the failed revocation attempt).
          const peerGrant = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "peer",
                access: "auto",
                label: "Atomic Test Peer",
                deviceThumbprint,
              }),
            ),
          )).json) as { readonly credential: string };
          const redirectUri = "http://127.0.0.1/nabla-atomic-callback";
          const peerReg = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/mcp/register`).pipe(
              HttpClientRequest.bodyJsonUnsafe({
                client_name: "Nabla · Atomic Peer",
                redirect_uris: [redirectUri],
                software_id: MCP_PEER_LINK_SOFTWARE_ID,
              }),
            ),
          )).json) as { readonly client_id: string };
          const pkceVerifier = NodeCrypto.randomBytes(32).toString("base64url");
          const pkceChallenge = NodeCrypto.createHash("sha256")
            .update(pkceVerifier)
            .digest("base64url");
          const decisionBody = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/mcp/decision`).pipe(
              HttpClientRequest.bodyJsonUnsafe({
                authorization: {
                  response_type: "code",
                  client_id: peerReg.client_id,
                  redirect_uri: redirectUri,
                  code_challenge: pkceChallenge,
                  code_challenge_method: "S256",
                },
                decision: { _tag: "pairing-code", access: "auto", code: peerGrant.credential },
              }),
            ),
          )).json) as { readonly redirectTo: string };
          const inFlightCode = new URL(decisionBody.redirectTo).searchParams.get("code")!;
          expect(inFlightCode).toBeTruthy();

          // Snapshot pre-failure DB rows.
          const grantBindingsBefore = yield* sql<{ readonly grant_id: string }>`
            SELECT grant_id FROM nabla_connect_grant_bindings
            WHERE device_thumbprint = ${deviceThumbprint}
            ORDER BY grant_id
          `;
          const sessionBindingsBefore = yield* sql<{ readonly session_id: string }>`
            SELECT session_id FROM nabla_connect_session_bindings
            WHERE device_thumbprint = ${deviceThumbprint}
            ORDER BY session_id
          `;
          expect(grantBindingsBefore.length).toBeGreaterThanOrEqual(3);
          expect(sessionBindingsBefore).toHaveLength(1);

          // 5. Inject a REAL mid-transaction SQL failure on `auth_sessions` UPDATE (which executes
          //    AFTER grant revocation and `auth_connect_devices` DELETE inside the single tx).
          yield* sql`
            CREATE TRIGGER fail_session_revoke_mid_tx
            BEFORE UPDATE OF revoked_at ON auth_sessions
            WHEN NEW.revoked_at IS NOT NULL
            BEGIN
              SELECT RAISE(ABORT, 'simulated mid-transaction session revoke failure');
            END
          `;

          const failedRevokeRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-clients/revoke`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint }),
            ),
          );
          expect(failedRevokeRes.status).toBe(500);
          expect(yield* failedRevokeRes.json).toMatchObject({
            error: { code: "connect_client_revoke_failed" },
          });

          // Verify 100% rollback across ALL tables + live /ws + in-memory revocationEpoch!
          const [unspentRowAfterFail] = yield* sql<{ readonly revoked_at: string | null }>`
            SELECT revoked_at FROM auth_pairing_links WHERE credential = ${unspentGrant.credential}
          `;
          expect(unspentRowAfterFail).toBeDefined();
          expect(unspentRowAfterFail?.revoked_at).toBeNull();
          expect(
            (yield* auth.listConnectDevices()).map((device) => device.proofKeyThumbprint),
          ).toEqual([deviceThumbprint]);
          expect(
            yield* sql<{ readonly grant_id: string }>`
              SELECT grant_id FROM nabla_connect_grant_bindings
              WHERE device_thumbprint = ${deviceThumbprint}
              ORDER BY grant_id
            `,
          ).toEqual(grantBindingsBefore);
          expect(
            yield* sql<{ readonly session_id: string }>`
              SELECT session_id FROM nabla_connect_session_bindings
              WHERE device_thumbprint = ${deviceThumbprint}
              ORDER BY session_id
            `,
          ).toEqual(sessionBindingsBefore);
          expect(socket.readyState).toBe(WebSocket.OPEN);

          // Bearer session AND Cloud Connect DPoP session both still authenticate.
          const bearerCheckAfterFail = yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/auth/session`).pipe(
              HttpClientRequest.setHeaders({ authorization: `Bearer ${bearerToken.access_token}` }),
            ),
          );
          expect(yield* bearerCheckAfterFail.json).toMatchObject({ authenticated: true });
          const cloudCheckAfterFail = yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/auth/session`).pipe(
              HttpClientRequest.setHeaders({
                authorization: `DPoP ${cloudToken.access_token}`,
                dpop: deviceKey.sign({
                  method: "GET",
                  url: `${httpBaseUrl}/api/auth/session`,
                  token: cloudToken.access_token,
                  iat: yield* nowSec,
                }),
              }),
            ),
          );
          expect(yield* cloudCheckAfterFail.json).toMatchObject({ authenticated: true });

          // In-memory `revocationEpoch` was NOT incremented on rollback: the in-flight PKCE
          // authorization code STILL exchanges cleanly into a bound PeerLinks MCP session!
          const mcpTokenRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/mcp/token`).pipe(
              HttpClientRequest.bodyUrlParams({
                grant_type: "authorization_code",
                code: inFlightCode,
                redirect_uri: redirectUri,
                client_id: peerReg.client_id,
                code_verifier: pkceVerifier,
              }),
            ),
          );
          expect(mcpTokenRes.status).toBe(200);
          const mcpToken = (yield* mcpTokenRes.json) as { readonly access_token: string };

          // 6. Drop the trigger and retry revoke: succeeds atomically & closes live `/ws`!
          yield* sql`DROP TRIGGER fail_session_revoke_mid_tx`;
          const socketClosed = yield* Deferred.make<number>();
          socket.once("close", (code) => {
            Deferred.doneUnsafe(socketClosed, Exit.succeed(code));
          });

          const retryRevokeRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-clients/revoke`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint }),
            ),
          );
          expect(retryRevokeRes.status).toBe(200);
          expect(yield* retryRevokeRes.json).toEqual({
            ok: true,
            revoked: true,
            kind: "device",
            revokedGrants: 1,
            revokedSessions: 3,
          });

          yield* Deferred.await(socketClosed).pipe(Effect.timeout(Duration.seconds(5)));
          expect(socket.readyState).not.toBe(WebSocket.OPEN);
          expect(yield* auth.listConnectDevices()).toEqual([]);
          expect(
            yield* sql`
              SELECT * FROM nabla_connect_grant_bindings WHERE device_thumbprint = ${deviceThumbprint}
            `,
          ).toEqual([]);
          expect(
            yield* sql`
              SELECT * FROM nabla_connect_session_bindings WHERE device_thumbprint = ${deviceThumbprint}
            `,
          ).toEqual([]);

          const bearerCheckAfterRetry = yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/auth/session`).pipe(
              HttpClientRequest.setHeaders({ authorization: `Bearer ${bearerToken.access_token}` }),
            ),
          );
          expect(yield* bearerCheckAfterRetry.json).toMatchObject({ authenticated: false });
          const cloudCheckAfterRetry = yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/auth/session`).pipe(
              HttpClientRequest.setHeaders({
                authorization: `DPoP ${cloudToken.access_token}`,
                dpop: deviceKey.sign({
                  method: "GET",
                  url: `${httpBaseUrl}/api/auth/session`,
                  token: cloudToken.access_token,
                  iat: yield* nowSec,
                }),
              }),
            ),
          );
          expect(yield* cloudCheckAfterRetry.json).toMatchObject({ authenticated: false });
          const mcpAfterRetry = yield* auth
            .authenticateMcpClient(
              HttpServerRequest.fromWeb(
                new Request(`${httpBaseUrl}/mcp`, {
                  headers: { authorization: `Bearer ${mcpToken.access_token}` },
                }),
              ),
            )
            .pipe(Effect.result);
          expect(mcpAfterRetry._tag).toBe("Failure");
          const unspentAfterRetry = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/oauth/token`).pipe(
              HttpClientRequest.bodyUrlParams({
                grant_type: AuthTokenExchangeGrantType,
                subject_token: unspentGrant.credential,
                subject_token_type: AuthEnvironmentBootstrapTokenType,
                requested_token_type: AuthAccessTokenType,
              }),
            ),
          );
          expect(unspentAfterRetry.status).toBe(401);
        }),
      ),
  );

  it.live(
    "scopes Connect device proof-key revocation strictly to Connect subjects and bindings without revoking a plain pairing DPoP session sharing the same EC P-256 key",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          class SharedDpopApi extends HttpApi.make("environment")
            .add(EnvironmentHttpApi.groups.metadata)
            .add(EnvironmentHttpApi.groups.auth) {}

          const serverCtx = yield* Layer.build(
            Layer.fresh(
              Layer.merge(
                NodeHttpServer.layer(NodeHttp.createServer, {
                  host: "127.0.0.1",
                  port: 0,
                }),
                FetchHttpClient.layer,
              ),
            ),
          );
          const httpServer = Context.get(serverCtx, HttpServer.HttpServer);
          if (httpServer.address._tag === "UnixPathAddress") {
            return yield* Effect.die("expected TCP address");
          }
          const httpBaseUrl = `http://127.0.0.1:${httpServer.address.port}`;

          const coreCtx = yield* Layer.merge(EnvironmentAuth.layer, EnvironmentKeys.layer).pipe(
            Layer.provide(ManagedPolicy.layerTest()),
            Layer.provideMerge(ServerSettings.layerTest({ linkedEnvironmentsEnabled: true })),
            Layer.provideMerge(SqlitePersistence.layerMemory),
            Layer.provideMerge(ServerEnvironment.layer),
            Layer.provideMerge(ServerSecretStore.layer),
            Layer.provideMerge(
              ServerConfig.layerTest(process.cwd(), { prefix: "nabla-dpop-scope-" }),
            ),
            Layer.provideMerge(Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer)),
            Layer.fresh,
            Layer.build,
          );

          const layerEmbedTicket = Layer.succeed(
            EmbedTicket.EmbedTicket,
            EmbedTicket.EmbedTicket.of({
              verifySecret: (secret) =>
                secret !== undefined && Redacted.value(secret) === CONNECT_SECRET
                  ? Effect.void
                  : Effect.fail(
                      new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }),
                    ),
              issue: () => Effect.die("not used"),
            }),
          );
          const layerNablaConfig = Layer.succeed(
            NablaConfig.NablaConfig,
            NablaConfig.NablaConfig.of({
              configured: false,
              controlPlaneUrl: undefined,
              connectionId: "chat-engine",
              connectionKeyFile: undefined,
              agentPollInterval: Duration.seconds(10),
              embedSecretFile: undefined,
              frameAncestors: [],
              engineInstance: undefined,
            }),
          );
          const layerDirectEndpoints = Layer.succeed(
            DirectEndpoints.DirectEndpoints,
            DirectEndpoints.DirectEndpoints.of({
              resolveAvailable: () => Effect.succeed([]),
              resolve: () => Effect.succeed([]),
            }),
          );
          const layerPeerLinksStub = Layer.succeed(
            PeerLinks.PeerLinks,
            PeerLinks.PeerLinks.of({
              enabled: Effect.succeed(true),
              list: Effect.succeed([]),
              get: () => Effect.succeedNone,
              link: () => Effect.die("not used"),
              unlink: () => Effect.succeed(false),
              resolve: () => Effect.die("not used"),
              recordOutcome: () => Effect.void,
            }),
          );

          const layerRoutes = Layer.mergeAll(
            HttpApiBuilder.layer(SharedDpopApi).pipe(
              Layer.provide(ServerHttp.layerServerEnvironmentHttpApi),
              Layer.provide(AuthHttp.layer),
              Layer.provide(AuthHttp.layerAuthenticatedAuth),
            ),
            NablaHttp.layerConnectRoutes.pipe(
              Layer.provide(layerPeerLinksStub),
              HttpRouter.provideRequest(
                Layer.mergeAll(layerEmbedTicket, layerNablaConfig, layerDirectEndpoints),
              ),
            ),
          ).pipe(Layer.provide(Layer.succeedContext(coreCtx)));

          yield* HttpRouter.serve(layerRoutes, {
            disableListenLog: true,
            disableLogger: true,
          }).pipe(
            Layer.provide(Layer.succeedContext(serverCtx)),
            Layer.provide(Layer.succeedContext(coreCtx)),
            Layer.fresh,
            Layer.build,
          );

          const auth = Context.get(coreCtx, EnvironmentAuth.EnvironmentAuth);
          const client = Context.get(serverCtx, HttpClient.HttpClient);
          const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };
          const sharedKey = makeDpopKey();
          const nowSec = DateTime.now.pipe(
            Effect.map((now) => Math.floor(now.epochMilliseconds / 1000)),
          );

          const exchangeWithSharedDpop = (subjectToken: string) =>
            nowSec.pipe(
              Effect.flatMap((iat) =>
                client.execute(
                  HttpClientRequest.post(`${httpBaseUrl}/oauth/token`).pipe(
                    HttpClientRequest.setHeaders({
                      dpop: sharedKey.sign({
                        method: "POST",
                        url: `${httpBaseUrl}/oauth/token`,
                        token: "",
                        iat,
                      }),
                    }),
                    HttpClientRequest.bodyUrlParams({
                      grant_type: AuthTokenExchangeGrantType,
                      subject_token: subjectToken,
                      subject_token_type: AuthEnvironmentBootstrapTokenType,
                      requested_token_type: AuthAccessTokenType,
                    }),
                  ),
                ),
              ),
              Effect.tap((res) => Effect.sync(() => expect(res.status).toBe(200))),
              Effect.flatMap((res) => res.json),
              Effect.map(
                (body) => body as { readonly access_token: string; readonly token_type: string },
              ),
            );

          const checkDpopSession = (accessToken: string) =>
            nowSec.pipe(
              Effect.flatMap((iat) =>
                client.execute(
                  HttpClientRequest.get(`${httpBaseUrl}/api/auth/session`).pipe(
                    HttpClientRequest.setHeaders({
                      authorization: `DPoP ${accessToken}`,
                      dpop: sharedKey.sign({
                        method: "GET",
                        url: `${httpBaseUrl}/api/auth/session`,
                        token: accessToken,
                        iat,
                      }),
                    }),
                  ),
                ),
              ),
              Effect.tap((res) => Effect.sync(() => expect(res.status).toBe(200))),
              Effect.flatMap((res) => res.json),
              Effect.map((body) => body as { readonly authenticated: boolean }),
            );

          // 1. Plain non-Connect pairing DPoP session using `sharedKey`.
          const plainPairing = yield* auth.issuePairingCredential({
            label: "Plain Non-Connect DPoP",
          });
          const plainDpop = yield* exchangeWithSharedDpop(plainPairing.credential);
          expect(plainDpop.token_type).toBe("DPoP");

          // 2. Nabla Connect C1 DPoP session using the EXACT same EC P-256 key.
          const c1Grant = (yield* (yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-pairing-credential`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "client",
                label: "Connect C1 DPoP",
                deviceThumbprint: sharedKey.thumbprint,
              }),
            ),
          )).json) as { readonly credential: string };
          const c1Dpop = yield* exchangeWithSharedDpop(c1Grant.credential);
          expect(c1Dpop.token_type).toBe("DPoP");

          // 3. Cloud Connect DPoP session also using the EXACT same EC P-256 key.
          const cloudCred = yield* auth.issueConnectCredential({
            proofKeyThumbprint: sharedKey.thumbprint,
            requireApproval: false,
          });
          const cloudDpop = yield* exchangeWithSharedDpop(cloudCred.credential);
          expect(cloudDpop.token_type).toBe("DPoP");

          // All three DPoP sessions authenticate before revocation.
          expect((yield* checkDpopSession(plainDpop.access_token)).authenticated).toBe(true);
          expect((yield* checkDpopSession(c1Dpop.access_token)).authenticated).toBe(true);
          expect((yield* checkDpopSession(cloudDpop.access_token)).authenticated).toBe(true);

          // GET /api/nabla/connect-clients lists ONLY the Connect device (2 Connect sessions;
          // plain non-Connect pairing DPoP session is excluded).
          const listedBefore = (yield* (yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/nabla/connect-clients`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
            ),
          )).json) as {
            readonly clients: ReadonlyArray<{
              readonly kind: string;
              readonly deviceThumbprint: string | null;
              readonly activeSessionIds?: ReadonlyArray<string>;
            }>;
          };
          expect(listedBefore.clients).toHaveLength(1);
          expect(listedBefore.clients[0]).toMatchObject({
            kind: "device",
            deviceThumbprint: sharedKey.thumbprint,
          });
          expect(listedBefore.clients[0]?.activeSessionIds).toHaveLength(2);

          // Revoke Connect device by `deviceThumbprint`: MUST revoke ONLY the 2 Connect sessions
          // and leave the plain non-Connect pairing DPoP session `authenticated: true`!
          const revokeRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-clients/revoke`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint: sharedKey.thumbprint }),
            ),
          );
          expect(revokeRes.status).toBe(200);
          expect(yield* revokeRes.json).toEqual({
            ok: true,
            revoked: true,
            kind: "device",
            revokedGrants: 0,
            revokedSessions: 2,
          });

          expect((yield* checkDpopSession(c1Dpop.access_token)).authenticated).toBe(false);
          expect((yield* checkDpopSession(cloudDpop.access_token)).authenticated).toBe(false);
          expect((yield* checkDpopSession(plainDpop.access_token)).authenticated).toBe(true);

          // Connect client listing is now empty, and re-revoking is a no-op that still preserves
          // the plain non-Connect pairing DPoP session.
          const listedAfter = (yield* (yield* client.execute(
            HttpClientRequest.get(`${httpBaseUrl}/api/nabla/connect-clients`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
            ),
          )).json) as { readonly clients: ReadonlyArray<unknown> };
          expect(listedAfter.clients).toEqual([]);

          const revokeAgainRes = yield* client.execute(
            HttpClientRequest.post(`${httpBaseUrl}/api/nabla/connect-clients/revoke`).pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({ deviceThumbprint: sharedKey.thumbprint }),
            ),
          );
          expect(revokeAgainRes.status).toBe(200);
          expect(yield* revokeAgainRes.json).toEqual({
            ok: true,
            revoked: false,
            kind: "device",
            revokedGrants: 0,
            revokedSessions: 0,
          });
          expect((yield* checkDpopSession(plainDpop.access_token)).authenticated).toBe(true);
        }),
      ),
  );

  it.live(
    "completes revocation epoch bump and closes real live /ws socket even when caller fiber is interrupted mid-SQLite-COMMIT",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          const baseSqlCtx = yield* SqlitePersistence.layerMemory.pipe(
            Layer.provideMerge(Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer)),
            Layer.fresh,
            Layer.build,
          );
          const baseSql = Context.get(baseSqlCtx, SqlClient.SqlClient);

          let interceptNextTx = false;
          const commitInFlight = yield* Deferred.make<void>();
          const allowCommitReturn = yield* Deferred.make<void>();

          const wrappedSql: SqlClient.SqlClient = Object.assign(
            (...args: Parameters<SqlClient.SqlClient>) => baseSql(...args),
            baseSql,
            {
              withTransaction: <A, E, R>(effect: Effect.Effect<A, E, R>) => {
                if (!interceptNextTx) {
                  return baseSql.withTransaction(effect);
                }
                interceptNextTx = false;
                // Commit SQLite first, then suspend inside `Effect.uninterruptible` matching
                // `SqlClient.js` COMMIT completion wait while the caller fiber is interrupted.
                return Effect.uninterruptible(
                  Effect.gen(function* () {
                    const committed = yield* baseSql.withTransaction(effect);
                    yield* Deferred.succeed(commitInFlight, undefined);
                    yield* Deferred.await(allowCommitReturn);
                    return committed;
                  }),
                );
              },
            },
          );

          const serverCtx = yield* Layer.build(
            Layer.fresh(
              Layer.merge(
                NodeHttpServer.layer(NodeHttp.createServer, {
                  host: "127.0.0.1",
                  port: 0,
                }),
                FetchHttpClient.layer,
              ),
            ),
          );
          const httpServer = Context.get(serverCtx, HttpServer.HttpServer);
          if (httpServer.address._tag === "UnixPathAddress") {
            return yield* Effect.die("expected TCP address");
          }
          const wsBaseUrl = `ws://127.0.0.1:${httpServer.address.port}`;

          const coreCtx = yield* EnvironmentAuth.layer.pipe(
            Layer.provide(ManagedPolicy.layerTest()),
            Layer.provideMerge(ServerSettings.layerTest({ linkedEnvironmentsEnabled: true })),
            Layer.provideMerge(Layer.succeed(SqlClient.SqlClient, wrappedSql)),
            Layer.provideMerge(ServerEnvironment.layer),
            Layer.provideMerge(ServerSecretStore.layer),
            Layer.provideMerge(
              ServerConfig.layerTest(process.cwd(), { prefix: "nabla-interrupt-revoke-" }),
            ),
            Layer.provideMerge(Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer)),
            Layer.fresh,
            Layer.build,
          );

          const EmptyWsRpcGroup = RpcGroup.make();
          const layerLiveWsRoute = HttpRouter.add(
            "GET",
            "/ws",
            Effect.gen(function* () {
              const request = yield* HttpServerRequest.HttpServerRequest;
              const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
              const sessionStore = yield* SessionStore.SessionStore;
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
              const rpcWebSocketHttpEffect = yield* Effect.gen(function* () {
                const { protocol, httpEffect } =
                  yield* RpcServer.makeProtocolWithHttpEffectWebsocket;
                yield* RpcServer.make(EmptyWsRpcGroup).pipe(
                  Effect.provideService(RpcServer.Protocol, protocol),
                  Effect.forkScoped,
                );
                return httpEffect;
              }).pipe(
                Effect.provide(
                  EmptyWsRpcGroup.toLayer({}).pipe(Layer.provideMerge(RpcSerialization.layerJson)),
                ),
              );
              return yield* Effect.acquireUseRelease(
                sessionStore.markConnected(session.sessionId),
                () =>
                  Effect.raceFirst(
                    rpcWebSocketHttpEffect,
                    sessionStore
                      .awaitInvalidation(session.sessionId, session.proofKeyThumbprint)
                      .pipe(
                        Effect.as(HttpServerResponse.empty()),
                        Effect.catchTags({
                          SessionCredentialVerificationError: (error) =>
                            AuthHttp.failEnvironmentInternal("internal_error", error),
                        }),
                      ),
                  ),
                () => sessionStore.markDisconnected(session.sessionId),
              );
            }).pipe(
              Effect.catchTags({
                EnvironmentAuthInvalidError: HttpServerRespondable.toResponse,
                EnvironmentInternalError: HttpServerRespondable.toResponse,
              }),
            ),
          ).pipe(Layer.provide(Layer.succeedContext(coreCtx)));

          yield* HttpRouter.serve(layerLiveWsRoute, {
            disableListenLog: true,
            disableLogger: true,
          }).pipe(
            Layer.provide(Layer.succeedContext(serverCtx)),
            Layer.provide(Layer.succeedContext(coreCtx)),
            Layer.fresh,
            Layer.build,
          );

          const auth = Context.get(coreCtx, EnvironmentAuth.EnvironmentAuth);
          const sessions = Context.get(coreCtx, SessionStore.SessionStore);
          const deviceKey = makeDpopKey();
          const deviceThumbprint = deviceKey.thumbprint;

          // 1. Issue a Connect Bearer session bound to `deviceThumbprint` and open a real `/ws`.
          const grant = yield* auth.createPairingLink({
            label: "Interrupt Test Client",
            subject: "nabla-connect-client",
            scopes: AuthStandardClientScopes,
            connectDeviceThumbprint: deviceThumbprint,
          });
          const bearerAccess = yield* auth.exchangeBootstrapCredentialForAccessToken(
            grant.credential,
            undefined,
            { deviceType: "desktop" },
          );
          const verifiedBefore = yield* sessions.verify(bearerAccess.access_token);
          const wsTicket = yield* auth.issueWebSocketTicket(verifiedBefore, { use: "rpc" });
          const socket = yield* Effect.acquireRelease(
            Effect.sync(
              () =>
                new WebSocket(
                  `${wsBaseUrl}/ws?wsTicket=${encodeURIComponent(Redacted.value(wsTicket.ticket))}`,
                ),
            ),
            (ws) => Effect.sync(() => ws.terminate()),
          );
          yield* Effect.promise(
            () =>
              new Promise<void>((resolve, reject) => {
                socket.once("open", () => resolve());
                socket.once("error", reject);
              }),
          );
          expect(socket.readyState).toBe(WebSocket.OPEN);

          const socketClosed = yield* Deferred.make<number>();
          socket.once("close", (code) => {
            Deferred.doneUnsafe(socketClosed, Exit.succeed(code));
          });

          // 2. Capture the pre-revocation epoch for an in-flight PeerLinks MCP OAuth PKCE code.
          const peerGrant = yield* auth.createPairingLink({
            label: "Interrupt Test Peer",
            subject: "nabla-connect-peer:auto",
            scopes: AuthStandardClientScopes,
            connectDeviceThumbprint: deviceThumbprint,
            mcpApproval: "auto",
          });
          const preRevokeBinding = yield* auth.consumeMcpApprovalCodeWithBinding(
            peerGrant.credential,
            "auto",
            { peerLink: true },
          );
          expect(preRevokeBinding.connectDeviceThumbprint).toBe(deviceThumbprint);
          expect(preRevokeBinding.connectRevocationEpoch).toBeDefined();

          // 3. Start revocation, wait until SQLite COMMIT is in flight, interrupt the caller
          //    fiber mid-COMMIT, then let COMMIT return.
          interceptNextTx = true;
          const revokeFiber = yield* Effect.forkScoped(
            auth.revokeConnectDeviceDetailed(deviceThumbprint),
          );
          yield* Deferred.await(commitInFlight);

          const interruptFiber = yield* Effect.forkScoped(Fiber.interrupt(revokeFiber));
          yield* Effect.yieldNow;
          yield* Deferred.succeed(allowCommitReturn, undefined);
          yield* Fiber.await(interruptFiber);

          // Caller fiber observes interruption AFTER the uninterruptible commit+notify section.
          const revokeExit = yield* Fiber.await(revokeFiber);
          expect(Exit.isFailure(revokeExit)).toBe(true);
          if (Exit.isFailure(revokeExit)) {
            expect(Cause.hasInterrupts(revokeExit.cause)).toBe(true);
          }

          // 4. Real live `/ws` socket MUST close immediately despite mid-COMMIT interruption!
          const closedCode = yield* Deferred.await(socketClosed).pipe(
            Effect.timeoutOption(Duration.seconds(2)),
          );
          expect(Option.isSome(closedCode)).toBe(true);

          // In-flight MCP OAuth exchange with pre-revocation epoch MUST fail with exact cause!
          const staleMcpExit = yield* Effect.exit(
            auth.issueMcpClientSession({
              label: "Stale Peer",
              access: "auto",
              peerLink: true,
              client: { deviceType: "desktop" },
              connectDeviceThumbprint: deviceThumbprint,
              ...(preRevokeBinding.connectRevocationEpoch === undefined
                ? {}
                : { connectRevocationEpoch: preRevokeBinding.connectRevocationEpoch }),
            }),
          );
          expect(Exit.isFailure(staleMcpExit)).toBe(true);
          if (Exit.isFailure(staleMcpExit)) {
            const failure = Cause.findErrorOption(staleMcpExit.cause);
            expect(Option.isSome(failure)).toBe(true);
            if (Option.isSome(failure)) {
              expect(failure.value._tag).toBe("ServerAuthSessionTokenIssueError");
              expect(failure.value.cause instanceof Error ? failure.value.cause.message : "").toBe(
                "Connect device was revoked before MCP authorization completed.",
              );
            }
          }

          // Confirm Bearer session is revoked in DB too.
          const verifiedAfter = yield* sessions.verify(bearerAccess.access_token).pipe(
            Effect.as(true),
            Effect.orElseSucceed(() => false),
          );
          expect(verifiedAfter).toBe(false);
        }),
      ),
  );

  it.effect(
    "preserves previous linkedEnvironmentsEnabled without transient writes when peer auto-enable pairing issuance fails",
    () =>
      Effect.gen(function* () {
        const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };
        const deviceThumbprint = `thumbprint-${"p".repeat(24)}`;
        const noRemoteClientsPolicy: ManagedPolicyDocument = {
          schemaVersion: 1,
          organization: "Example Corp",
          limits: { clients: ["desktop", "local-browser"] },
        };

        // 1. ManagedPolicy refuses remote clients while linkedEnvironmentsEnabled starts false:
        //    must return 403 managed_policy_refused, leave linkedEnvironmentsEnabled === false,
        //    never call updateSettings, and create no grant or device binding.
        let updateCallsDisabled = 0;
        const refusedFromDisabled = yield* serveConnectRoutes({
          linkedEnvironmentsEnabled: false,
          managedPolicy: noRemoteClientsPolicy,
          wrapSettings: (inner) => ({
            ...inner,
            updateSettings: (patch) =>
              Effect.sync(() => {
                updateCallsDisabled += 1;
              }).pipe(Effect.andThen(inner.updateSettings(patch))),
            compareAndSetLinkedEnvironments: (input) =>
              Effect.sync(() => {
                updateCallsDisabled += 1;
              }).pipe(Effect.andThen(inner.compareAndSetLinkedEnvironments!(input))),
          }),
        });
        const refusedDisabledRes = yield* refusedFromDisabled.client.execute(
          HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({
              role: "peer",
              enableLinkedEnvironments: true,
              label: "Refused Peer",
              deviceThumbprint,
            }),
          ),
        );
        expect(refusedDisabledRes.status).toBe(403);
        expect(yield* refusedDisabledRes.json).toMatchObject({
          error: { code: "managed_policy_refused" },
        });
        expect((yield* refusedFromDisabled.settings.getSettings).linkedEnvironmentsEnabled).toBe(
          false,
        );
        expect(updateCallsDisabled).toBe(0);
        const infoAfterRefusal = yield* refusedFromDisabled.client.execute(
          HttpClientRequest.get("/api/nabla/connect-info").pipe(
            HttpClientRequest.setHeaders(authHeaders),
          ),
        );
        expect(infoAfterRefusal.status).toBe(200);
        expect(yield* infoAfterRefusal.json).toMatchObject({
          linkedEnvironmentsEnabled: false,
        });
        expect(yield* refusedFromDisabled.auth.listPairingLinks()).toEqual([]);
        expect(yield* refusedFromDisabled.auth.hasConnectDeviceBindings(deviceThumbprint)).toBe(
          false,
        );

        // 2. ManagedPolicy refuses remote clients while linkedEnvironmentsEnabled starts true:
        //    must preserve true without mutating settings.
        let updateCallsEnabled = 0;
        const refusedFromEnabled = yield* serveConnectRoutes({
          linkedEnvironmentsEnabled: true,
          managedPolicy: noRemoteClientsPolicy,
          wrapSettings: (inner) => ({
            ...inner,
            updateSettings: (patch) =>
              Effect.sync(() => {
                updateCallsEnabled += 1;
              }).pipe(Effect.andThen(inner.updateSettings(patch))),
            compareAndSetLinkedEnvironments: (input) =>
              Effect.sync(() => {
                updateCallsEnabled += 1;
              }).pipe(Effect.andThen(inner.compareAndSetLinkedEnvironments!(input))),
          }),
        });
        const refusedEnabledRes = yield* refusedFromEnabled.client.execute(
          HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({
              role: "peer",
              enableLinkedEnvironments: true,
              label: "Refused Peer Enabled",
            }),
          ),
        );
        expect(refusedEnabledRes.status).toBe(403);
        expect(yield* refusedEnabledRes.json).toMatchObject({
          error: { code: "managed_policy_refused" },
        });
        expect((yield* refusedFromEnabled.settings.getSettings).linkedEnvironmentsEnabled).toBe(
          true,
        );
        expect(updateCallsEnabled).toBe(0);

        // 3. Pairing storage failure while linkedEnvironmentsEnabled starts false:
        //    must return 500 connect_pairing_failed, keep linkedEnvironmentsEnabled === false,
        //    never call updateSettings, and succeed cleanly once storage recovers.
        let updateCallsStorage = 0;
        const storageFailure = yield* serveConnectRoutes({
          linkedEnvironmentsEnabled: false,
          wrapSettings: (inner) => ({
            ...inner,
            updateSettings: (patch) =>
              Effect.sync(() => {
                updateCallsStorage += 1;
              }).pipe(Effect.andThen(inner.updateSettings(patch))),
            compareAndSetLinkedEnvironments: (input) =>
              Effect.sync(() => {
                updateCallsStorage += 1;
              }).pipe(Effect.andThen(inner.compareAndSetLinkedEnvironments!(input))),
          }),
        });
        yield* storageFailure.sql`
          CREATE TRIGGER fail_peer_pairing_insert
          BEFORE INSERT ON auth_pairing_links
          BEGIN
            SELECT RAISE(ABORT, 'simulated pairing link insert failure');
          END
        `;
        const storageFailRes = yield* storageFailure.client.execute(
          HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({
              role: "peer",
              enableLinkedEnvironments: true,
              label: "Storage Fail Peer",
              deviceThumbprint,
            }),
          ),
        );
        expect(storageFailRes.status).toBe(500);
        expect(yield* storageFailRes.json).toMatchObject({
          error: { code: "connect_pairing_failed" },
        });
        expect((yield* storageFailure.settings.getSettings).linkedEnvironmentsEnabled).toBe(false);
        expect(updateCallsStorage).toBe(0);
        expect(yield* storageFailure.auth.hasConnectDeviceBindings(deviceThumbprint)).toBe(false);

        yield* storageFailure.sql`DROP TRIGGER fail_peer_pairing_insert`;
        const retryRes = yield* storageFailure.client.execute(
          HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({
              role: "peer",
              enableLinkedEnvironments: true,
              label: "Recovered Peer",
              deviceThumbprint,
            }),
          ),
        );
        expect(retryRes.status).toBe(200);
        const retryBody = (yield* retryRes.json) as { readonly credential: string };
        expect((yield* storageFailure.settings.getSettings).linkedEnvironmentsEnabled).toBe(true);
        expect(updateCallsStorage).toBe(1);
        expect(
          yield* storageFailure.auth.consumeMcpApprovalCode(retryBody.credential, "auto", {
            peerLink: true,
          }),
        ).toBe("auto");
      }),
  );

  it.effect(
    "preserves concurrent explicit setting changes from another session during peer auto-enable failure and success",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };
          const deviceThumbprint = `thumbprint-${"c".repeat(24)}`;

          // (a) Another session explicitly enables linkedEnvironmentsEnabled while an auto-enable
          //     peer mint fails (managed policy refusal): the explicit true MUST stay true!
          const enteredRefusal = yield* Deferred.make<void>();
          const releaseRefusal = yield* Deferred.make<void>();
          const refusalRace = yield* serveConnectRoutes({
            linkedEnvironmentsEnabled: false,
            managedPolicy: {
              schemaVersion: 1,
              organization: "Example Corp",
              limits: { clients: ["desktop", "local-browser"] },
            },
            wrapAuth: (inner) => ({
              ...inner,
              createPairingLink: (input) =>
                Deferred.succeed(enteredRefusal, undefined).pipe(
                  Effect.andThen(Deferred.await(releaseRefusal)),
                  Effect.andThen(inner.createPairingLink(input)),
                ),
            }),
          });
          const refusalFiber = yield* Effect.forkScoped(
            refusalRace.client.execute(
              HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
                HttpClientRequest.setHeaders(authHeaders),
                HttpClientRequest.bodyJsonUnsafe({
                  role: "peer",
                  enableLinkedEnvironments: true,
                  label: "Concurrent Policy Fail",
                }),
              ),
            ),
          );
          yield* Deferred.await(enteredRefusal);
          // Before another session acts, linkedEnvironmentsEnabled is still false (no eager flip).
          expect((yield* refusalRace.settings.getSettings).linkedEnvironmentsEnabled).toBe(false);
          // Concurrent session explicitly turns linkedEnvironmentsEnabled on.
          yield* refusalRace.settings.updateSettings({ linkedEnvironmentsEnabled: true });
          yield* Deferred.succeed(releaseRefusal, undefined);
          const refusalRaceRes = yield* Fiber.join(refusalFiber);
          expect(refusalRaceRes.status).toBe(403);
          expect(yield* refusalRaceRes.json).toMatchObject({
            error: { code: "managed_policy_refused" },
          });
          // Explicit true from the concurrent session MUST remain intact!
          expect((yield* refusalRace.settings.getSettings).linkedEnvironmentsEnabled).toBe(true);

          // (b) Another session explicitly enables linkedEnvironmentsEnabled while an auto-enable
          //     peer mint fails due to pairing storage error: the explicit true MUST stay true!
          const enteredStorage = yield* Deferred.make<void>();
          const releaseStorage = yield* Deferred.make<void>();
          const storageRace = yield* serveConnectRoutes({
            linkedEnvironmentsEnabled: false,
            wrapAuth: (inner) => ({
              ...inner,
              createPairingLink: (input) =>
                Deferred.succeed(enteredStorage, undefined).pipe(
                  Effect.andThen(Deferred.await(releaseStorage)),
                  Effect.andThen(inner.createPairingLink(input)),
                ),
            }),
          });
          yield* storageRace.sql`
            CREATE TRIGGER fail_peer_pairing_race_insert
            BEFORE INSERT ON auth_pairing_links
            BEGIN
              SELECT RAISE(ABORT, 'simulated concurrent storage error');
            END
          `;
          const storageFiber = yield* Effect.forkScoped(
            storageRace.client.execute(
              HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
                HttpClientRequest.setHeaders(authHeaders),
                HttpClientRequest.bodyJsonUnsafe({
                  role: "peer",
                  enableLinkedEnvironments: true,
                  label: "Concurrent Storage Fail",
                }),
              ),
            ),
          );
          yield* Deferred.await(enteredStorage);
          expect((yield* storageRace.settings.getSettings).linkedEnvironmentsEnabled).toBe(false);
          yield* storageRace.settings.updateSettings({ linkedEnvironmentsEnabled: true });
          yield* Deferred.succeed(releaseStorage, undefined);
          const storageRaceRes = yield* Fiber.join(storageFiber);
          expect(storageRaceRes.status).toBe(500);
          expect(yield* storageRaceRes.json).toMatchObject({
            error: { code: "connect_pairing_failed" },
          });
          expect((yield* storageRace.settings.getSettings).linkedEnvironmentsEnabled).toBe(true);

          // (c) linkedEnvironmentsEnabled starts true; another session explicitly disables it
          //     mid-mint while createPairingLink succeeds: MUST NOT re-enable over the explicit
          //     disable, MUST revoke the minted grant & binding, and MUST return 409.
          const enteredDisable = yield* Deferred.make<void>();
          const releaseDisable = yield* Deferred.make<void>();
          const disableRace = yield* serveConnectRoutes({
            linkedEnvironmentsEnabled: true,
            wrapAuth: (inner) => ({
              ...inner,
              createPairingLink: (input) =>
                Deferred.succeed(enteredDisable, undefined).pipe(
                  Effect.andThen(Deferred.await(releaseDisable)),
                  Effect.andThen(inner.createPairingLink(input)),
                ),
            }),
          });
          const disableFiber = yield* Effect.forkScoped(
            disableRace.client.execute(
              HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
                HttpClientRequest.setHeaders(authHeaders),
                HttpClientRequest.bodyJsonUnsafe({
                  role: "peer",
                  enableLinkedEnvironments: true,
                  label: "Concurrent Disable Race",
                  deviceThumbprint,
                }),
              ),
            ),
          );
          yield* Deferred.await(enteredDisable);
          yield* disableRace.settings.updateSettings({ linkedEnvironmentsEnabled: false });
          yield* Deferred.succeed(releaseDisable, undefined);
          const disableRaceRes = yield* Fiber.join(disableFiber);
          expect(disableRaceRes.status).toBe(409);
          expect(yield* disableRaceRes.json).toMatchObject({
            error: { code: "linked_environments_disabled" },
          });
          expect((yield* disableRace.settings.getSettings).linkedEnvironmentsEnabled).toBe(false);
          expect(yield* disableRace.auth.listPairingLinks()).toEqual([]);
          expect(yield* disableRace.auth.hasConnectDeviceBindings(deviceThumbprint)).toBe(false);

          // (d) Another session explicitly updates an unrelated setting while peer auto-enable
          //     succeeds: both linkedEnvironmentsEnabled === true and the other setting survive.
          const enteredOther = yield* Deferred.make<void>();
          const releaseOther = yield* Deferred.make<void>();
          const otherSettingRace = yield* serveConnectRoutes({
            linkedEnvironmentsEnabled: false,
            promptSuggestionsEnabled: false,
            wrapAuth: (inner) => ({
              ...inner,
              createPairingLink: (input) =>
                Deferred.succeed(enteredOther, undefined).pipe(
                  Effect.andThen(Deferred.await(releaseOther)),
                  Effect.andThen(inner.createPairingLink(input)),
                ),
            }),
          });
          const otherFiber = yield* Effect.forkScoped(
            otherSettingRace.client.execute(
              HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
                HttpClientRequest.setHeaders(authHeaders),
                HttpClientRequest.bodyJsonUnsafe({
                  role: "peer",
                  enableLinkedEnvironments: true,
                  label: "Concurrent Unrelated Setting",
                }),
              ),
            ),
          );
          yield* Deferred.await(enteredOther);
          yield* otherSettingRace.settings.updateSettings({ promptSuggestionsEnabled: true });
          yield* Deferred.succeed(releaseOther, undefined);
          const otherRes = yield* Fiber.join(otherFiber);
          expect(otherRes.status).toBe(200);
          const finalOtherSettings = yield* otherSettingRace.settings.getSettings;
          expect(finalOtherSettings.linkedEnvironmentsEnabled).toBe(true);
          expect(finalOtherSettings.promptSuggestionsEnabled).toBe(true);
        }),
      ),
  );

  it.effect(
    "revokes the minted peer credential and deletes its Connect grant binding when enabling linkedEnvironmentsEnabled fails after issuance",
    () =>
      Effect.gen(function* () {
        const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };
        const deviceThumbprint = `thumbprint-${"r".repeat(24)}`;
        let mintedCredential: string | undefined;

        const env = yield* serveConnectRoutes({
          linkedEnvironmentsEnabled: false,
          wrapAuth: (inner) => ({
            ...inner,
            createPairingLink: (input) =>
              inner.createPairingLink(input).pipe(
                Effect.tap((issued) =>
                  Effect.sync(() => {
                    mintedCredential = issued.credential;
                  }),
                ),
              ),
          }),
          wrapSettings: (inner) => ({
            ...inner,
            updateSettings: () =>
              Effect.fail(
                new ServerSettingsError({
                  settingsPath: "/synthetic/settings.json",
                  operation: "write-file",
                  cause: new Error("simulated disk full"),
                }),
              ),
            compareAndSetLinkedEnvironments: () =>
              Effect.fail(
                new ServerSettingsError({
                  settingsPath: "/synthetic/settings.json",
                  operation: "write-file",
                  cause: new Error("simulated disk full"),
                }),
              ),
          }),
        });

        const res = yield* env.client.execute(
          HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
            HttpClientRequest.setHeaders(authHeaders),
            HttpClientRequest.bodyJsonUnsafe({
              role: "peer",
              enableLinkedEnvironments: true,
              label: "Enable Fail Rollback",
              deviceThumbprint,
            }),
          ),
        );
        expect(res.status).toBe(500);
        expect(yield* res.json).toMatchObject({
          error: { code: "linked_environments_enable_failed" },
        });
        expect((yield* env.settings.getSettings).linkedEnvironmentsEnabled).toBe(false);
        expect(mintedCredential).toBeTruthy();
        expect(yield* env.auth.listPairingLinks()).toEqual([]);
        expect(yield* env.auth.hasConnectDeviceBindings(deviceThumbprint)).toBe(false);

        const consumeExit = yield* Effect.exit(
          env.auth.consumeMcpApprovalCode(mintedCredential!, "auto", { peerLink: true }),
        );
        expect(Exit.isFailure(consumeExit)).toBe(true);
      }),
  );

  it.live(
    "retries transient rollback cleanup failures and surfaces persistent rollback failures with connect_pairing_rollback_failed",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };
          const transientThumbprint = `thumbprint-${"t".repeat(24)}`;
          const persistentThumbprint = `thumbprint-${"f".repeat(24)}`;
          const disableFailThumbprint = `thumbprint-${"d".repeat(24)}`;

          // (a) Transient grant-binding DELETE failure on attempt 1:
          //     attempt 1 rolls back both the revoke and failed binding delete;
          //     attempt 2 commits both together.
          let transientRevokeAttempts = 0;
          let transientSql!: SqlClient.SqlClient;
          const transientEnv = yield* serveConnectRoutes({
            linkedEnvironmentsEnabled: false,
            wrapAuth: (inner) => ({
              ...inner,
              revokePairingLink: (id) =>
                Effect.gen(function* () {
                  transientRevokeAttempts += 1;
                  if (transientRevokeAttempts === 2) {
                    yield* transientSql`DROP TRIGGER IF EXISTS fail_transient_binding_delete`.pipe(
                      Effect.orDie,
                    );
                  }
                  return yield* inner.revokePairingLink(id);
                }),
            }),
            wrapSettings: (inner) => ({
              ...inner,
              compareAndSetLinkedEnvironments: () =>
                Effect.fail(
                  new ServerSettingsError({
                    settingsPath: "/synthetic/settings.json",
                    operation: "write-file",
                    cause: new Error("simulated enable failure"),
                  }),
                ),
            }),
          });
          transientSql = transientEnv.sql;
          // Materialize the lazy Nabla Connect bindings table before installing the SQLite trigger.
          expect(yield* transientEnv.auth.hasConnectDeviceBindings(transientThumbprint)).toBe(
            false,
          );
          yield* transientEnv.sql`
            CREATE TRIGGER fail_transient_binding_delete
            BEFORE DELETE ON nabla_connect_grant_bindings
            BEGIN
              SELECT RAISE(ABORT, 'simulated transient grant binding delete failure');
            END
          `;

          const transientRes = yield* transientEnv.client.execute(
            HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "peer",
                enableLinkedEnvironments: true,
                label: "Transient Rollback Retry",
                deviceThumbprint: transientThumbprint,
              }),
            ),
          );
          expect(transientRes.status).toBe(500);
          expect(yield* transientRes.json).toMatchObject({
            error: { code: "linked_environments_enable_failed" },
          });
          expect(transientRevokeAttempts).toBe(2);
          expect(yield* transientEnv.auth.listPairingLinks()).toEqual([]);
          expect(yield* transientEnv.auth.hasConnectDeviceBindings(transientThumbprint)).toBe(
            false,
          );

          // (b) Persistent rollback failure after enable error: retries boundedly (4 total
          //     attempts) and surfaces 500 connect_pairing_rollback_failed instead of silently
          //     reporting only linked_environments_enable_failed.
          let persistentRevokeAttempts = 0;
          const persistentEnv = yield* serveConnectRoutes({
            linkedEnvironmentsEnabled: false,
            wrapAuth: (inner) => ({
              ...inner,
              revokePairingLink: () =>
                Effect.sync(() => {
                  persistentRevokeAttempts += 1;
                }).pipe(
                  Effect.andThen(
                    Effect.fail(
                      new EnvironmentAuth.ServerAuthPairingLinkRevocationError({
                        cause: new Error("simulated persistent revocation failure"),
                      }),
                    ),
                  ),
                ),
            }),
            wrapSettings: (inner) => ({
              ...inner,
              compareAndSetLinkedEnvironments: () =>
                Effect.fail(
                  new ServerSettingsError({
                    settingsPath: "/synthetic/settings.json",
                    operation: "write-file",
                    cause: new Error("simulated enable failure"),
                  }),
                ),
            }),
          });

          const persistentRes = yield* persistentEnv.client.execute(
            HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
              HttpClientRequest.setHeaders(authHeaders),
              HttpClientRequest.bodyJsonUnsafe({
                role: "peer",
                enableLinkedEnvironments: true,
                label: "Persistent Rollback Fail",
                deviceThumbprint: persistentThumbprint,
              }),
            ),
          );
          expect(persistentRes.status).toBe(500);
          const persistentBody = (yield* persistentRes.json) as {
            readonly error: { readonly code: string; readonly message: string };
            readonly detail: string;
          };
          expect(persistentBody.error.code).toBe("connect_pairing_rollback_failed");
          expect(persistentBody.detail).toContain("rollback");
          expect(persistentRevokeAttempts).toBe(4);

          // (c) Persistent rollback failure after concurrent disable: surfaces 500
          //     connect_pairing_rollback_failed rather than silently returning 409.
          let disableRevokeAttempts = 0;
          const enteredDisable = yield* Deferred.make<void>();
          const releaseDisable = yield* Deferred.make<void>();
          const disableFailEnv = yield* serveConnectRoutes({
            linkedEnvironmentsEnabled: true,
            wrapAuth: (inner) => ({
              ...inner,
              createPairingLink: (input) =>
                Deferred.succeed(enteredDisable, undefined).pipe(
                  Effect.andThen(Deferred.await(releaseDisable)),
                  Effect.andThen(inner.createPairingLink(input)),
                ),
              revokePairingLink: () =>
                Effect.sync(() => {
                  disableRevokeAttempts += 1;
                }).pipe(
                  Effect.andThen(
                    Effect.fail(
                      new EnvironmentAuth.ServerAuthPairingLinkRevocationError({
                        cause: new Error("simulated persistent revoke failure on disable"),
                      }),
                    ),
                  ),
                ),
            }),
          });
          const disableFiber = yield* Effect.forkScoped(
            disableFailEnv.client.execute(
              HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
                HttpClientRequest.setHeaders(authHeaders),
                HttpClientRequest.bodyJsonUnsafe({
                  role: "peer",
                  label: "Disable Rollback Fail",
                  deviceThumbprint: disableFailThumbprint,
                }),
              ),
            ),
          );
          yield* Deferred.await(enteredDisable);
          yield* disableFailEnv.settings.updateSettings({ linkedEnvironmentsEnabled: false });
          yield* Deferred.succeed(releaseDisable, undefined);
          const disableFailRes = yield* Fiber.join(disableFiber);
          expect(disableFailRes.status).toBe(500);
          expect(yield* disableFailRes.json).toMatchObject({
            error: { code: "connect_pairing_rollback_failed" },
          });
          expect(disableRevokeAttempts).toBe(4);
        }),
      ),
  );

  it.effect(
    "does not overwrite a newer explicit disable when another session enables then disables linkedEnvironmentsEnabled mid-mint",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          const authHeaders = { "x-nabla-embed-secret": CONNECT_SECRET };
          const flipFlopThumbprint = `thumbprint-${"e".repeat(24)}`;
          const explicitOffThumbprint = `thumbprint-${"o".repeat(24)}`;

          // (a) Starts disabled -> other session enables -> other session disables mid-mint:
          //     finalization MUST see epoch mismatch, refuse to re-enable, revoke grant + binding,
          //     and return 409 linked_environments_disabled.
          let mintedFlipFlop: string | undefined;
          const enteredFlipFlop = yield* Deferred.make<void>();
          const releaseFlipFlop = yield* Deferred.make<void>();
          const flipFlopEnv = yield* serveConnectRoutes({
            linkedEnvironmentsEnabled: false,
            wrapAuth: (inner) => ({
              ...inner,
              createPairingLink: (input) =>
                Deferred.succeed(enteredFlipFlop, undefined).pipe(
                  Effect.andThen(Deferred.await(releaseFlipFlop)),
                  Effect.andThen(inner.createPairingLink(input)),
                  Effect.tap((issued) =>
                    Effect.sync(() => {
                      mintedFlipFlop = issued.credential;
                    }),
                  ),
                ),
            }),
          });
          const flipFlopFiber = yield* Effect.forkScoped(
            flipFlopEnv.client.execute(
              HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
                HttpClientRequest.setHeaders(authHeaders),
                HttpClientRequest.bodyJsonUnsafe({
                  role: "peer",
                  enableLinkedEnvironments: true,
                  label: "Enable Disable Flip-Flop",
                  deviceThumbprint: flipFlopThumbprint,
                }),
              ),
            ),
          );
          yield* Deferred.await(enteredFlipFlop);
          yield* flipFlopEnv.settings.updateSettings({ linkedEnvironmentsEnabled: true });
          yield* flipFlopEnv.settings.updateSettings({ linkedEnvironmentsEnabled: false });
          yield* Deferred.succeed(releaseFlipFlop, undefined);

          const flipFlopRes = yield* Fiber.join(flipFlopFiber);
          expect(flipFlopRes.status).toBe(409);
          expect(yield* flipFlopRes.json).toMatchObject({
            error: { code: "linked_environments_disabled" },
          });
          expect((yield* flipFlopEnv.settings.getSettings).linkedEnvironmentsEnabled).toBe(false);
          expect(mintedFlipFlop).toBeTruthy();
          expect(yield* flipFlopEnv.auth.listPairingLinks()).toEqual([]);
          expect(yield* flipFlopEnv.auth.hasConnectDeviceBindings(flipFlopThumbprint)).toBe(false);
          const consumeFlipFlopExit = yield* Effect.exit(
            flipFlopEnv.auth.consumeMcpApprovalCode(mintedFlipFlop!, "auto", { peerLink: true }),
          );
          expect(Exit.isFailure(consumeFlipFlopExit)).toBe(true);

          // (b) Starts disabled -> other session sends explicit disable mid-mint:
          //     epoch advances on explicit linkedEnvironmentsEnabled patch, so auto-enable does
          //     not override the newer explicit disable.
          const enteredExplicitOff = yield* Deferred.make<void>();
          const releaseExplicitOff = yield* Deferred.make<void>();
          const explicitOffEnv = yield* serveConnectRoutes({
            linkedEnvironmentsEnabled: false,
            wrapAuth: (inner) => ({
              ...inner,
              createPairingLink: (input) =>
                Deferred.succeed(enteredExplicitOff, undefined).pipe(
                  Effect.andThen(Deferred.await(releaseExplicitOff)),
                  Effect.andThen(inner.createPairingLink(input)),
                ),
            }),
          });
          const explicitOffFiber = yield* Effect.forkScoped(
            explicitOffEnv.client.execute(
              HttpClientRequest.post("/api/nabla/connect-pairing-credential").pipe(
                HttpClientRequest.setHeaders(authHeaders),
                HttpClientRequest.bodyJsonUnsafe({
                  role: "peer",
                  enableLinkedEnvironments: true,
                  label: "Explicit Disable Mid-Mint",
                  deviceThumbprint: explicitOffThumbprint,
                }),
              ),
            ),
          );
          yield* Deferred.await(enteredExplicitOff);
          yield* explicitOffEnv.settings.updateSettings({ linkedEnvironmentsEnabled: false });
          yield* Deferred.succeed(releaseExplicitOff, undefined);

          const explicitOffRes = yield* Fiber.join(explicitOffFiber);
          expect(explicitOffRes.status).toBe(409);
          expect(yield* explicitOffRes.json).toMatchObject({
            error: { code: "linked_environments_disabled" },
          });
          expect((yield* explicitOffEnv.settings.getSettings).linkedEnvironmentsEnabled).toBe(
            false,
          );
          expect(yield* explicitOffEnv.auth.listPairingLinks()).toEqual([]);
          expect(yield* explicitOffEnv.auth.hasConnectDeviceBindings(explicitOffThumbprint)).toBe(
            false,
          );
        }),
      ),
  );

  it.live(
    "uninterruptibly rolls back interrupted pairing without clobbering newer explicit changes or a successful concurrent pairing",
    () =>
      Effect.scoped(
        Effect.gen(function* () {
          const authHeaders = {
            "x-nabla-embed-secret": CONNECT_SECRET,
            "content-type": "application/json",
          };

          const makeDirectHandlerEnv = Effect.fn(function* (options: {
            readonly holdFirstWrite?: boolean;
            readonly wrapSettings?: (
              inner: ServerSettings.ServerSettingsService["Service"],
            ) => ServerSettings.ServerSettingsService["Service"];
            readonly wrapAuth?: (
              inner: EnvironmentAuth.EnvironmentAuth["Service"],
            ) => EnvironmentAuth.EnvironmentAuth["Service"];
          }) {
            const writeStarted = yield* Deferred.make<void>();
            const releaseWrite = yield* Deferred.make<void>();
            let holdNextSettingsRename = options.holdFirstWrite ?? false;

            const baseNodeCtx = yield* Layer.build(
              Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer),
            );
            const realFs = Context.get(baseNodeCtx, FileSystem.FileSystem);
            const wrappedFs: FileSystem.FileSystem = {
              ...realFs,
              rename: (oldPath, newPath) =>
                Effect.suspend(() => {
                  if (holdNextSettingsRename && newPath.endsWith("settings.json")) {
                    holdNextSettingsRename = false;
                    return Deferred.succeed(writeStarted, undefined).pipe(
                      Effect.andThen(Deferred.await(releaseWrite)),
                      Effect.andThen(realFs.rename(oldPath, newPath)),
                    );
                  }
                  return realFs.rename(oldPath, newPath);
                }),
            };

            const baseCoreLayer = Layer.mergeAll(
              EnvironmentAuth.layer,
              EnvironmentKeys.layer,
              ServerSettings.layer,
            ).pipe(
              Layer.provide(ManagedPolicy.layerTest()),
              Layer.provideMerge(SqlitePersistence.layerMemory),
              Layer.provideMerge(ServerEnvironment.layer),
              Layer.provideMerge(ServerSecretStore.layer),
              Layer.provideMerge(
                ServerConfig.layerTest(process.cwd(), {
                  prefix: "nabla-connect-interrupt-rollback-",
                }),
              ),
              Layer.provideMerge(Layer.succeed(FileSystem.FileSystem, wrappedFs)),
              Layer.provideMerge(Layer.succeedContext(baseNodeCtx)),
              Layer.fresh,
            );
            const coreCtx = yield* Layer.build(baseCoreLayer);
            const rawSettings = Context.get(coreCtx, ServerSettings.ServerSettingsService);
            const rawAuth = Context.get(coreCtx, EnvironmentAuth.EnvironmentAuth);
            const config = Context.get(coreCtx, ServerConfig.ServerConfig);
            const settings =
              options.wrapSettings !== undefined ? options.wrapSettings(rawSettings) : rawSettings;
            const auth = options.wrapAuth !== undefined ? options.wrapAuth(rawAuth) : rawAuth;

            const layerEmbedTicket = Layer.succeed(
              EmbedTicket.EmbedTicket,
              EmbedTicket.EmbedTicket.of({
                verifySecret: (secret) =>
                  secret !== undefined && Redacted.value(secret) === CONNECT_SECRET
                    ? Effect.void
                    : Effect.fail(
                        new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }),
                      ),
                issue: () => Effect.die("not used"),
              }),
            );
            const layerNablaConfig = Layer.succeed(
              NablaConfig.NablaConfig,
              NablaConfig.NablaConfig.of({
                configured: false,
                controlPlaneUrl: undefined,
                connectionId: "chat-engine",
                connectionKeyFile: undefined,
                agentPollInterval: Duration.seconds(10),
                embedSecretFile: undefined,
                frameAncestors: [],
                engineInstance: undefined,
                connectDirectMode: "off",
              }),
            );
            const layerDirectEndpoints = Layer.succeed(
              DirectEndpoints.DirectEndpoints,
              DirectEndpoints.DirectEndpoints.of({
                resolveAvailable: () => Effect.succeed([]),
                resolve: () => Effect.succeed([]),
              }),
            );
            const layerPeerLinks = Layer.succeed(
              PeerLinks.PeerLinks,
              PeerLinks.PeerLinks.of({
                enabled: settings.getSettings.pipe(
                  Effect.map((s) => s.linkedEnvironmentsEnabled),
                  Effect.orElseSucceed(() => false),
                ),
                list: Effect.succeed([]),
                get: () => Effect.succeedNone,
                link: () => Effect.die("not used"),
                unlink: () => Effect.succeed(false),
                resolve: () => Effect.die("not used"),
                recordOutcome: () => Effect.void,
              }),
            );

            const routeLayer = NablaHttp.layerConnectRoutes.pipe(
              Layer.provide(layerPeerLinks),
              HttpRouter.provideRequest(
                Layer.mergeAll(
                  layerEmbedTicket,
                  layerNablaConfig,
                  layerDirectEndpoints,
                  Layer.succeedContext(coreCtx),
                  Layer.succeed(ServerSettings.ServerSettingsService, settings),
                  Layer.succeed(EnvironmentAuth.EnvironmentAuth, auth),
                ),
              ),
              Layer.provide(Layer.succeed(ServerSettings.ServerSettingsService, settings)),
              Layer.provide(Layer.succeed(EnvironmentAuth.EnvironmentAuth, auth)),
              Layer.provide(Layer.succeedContext(coreCtx)),
            );
            const handler = yield* HttpRouter.toHttpEffect(routeLayer);

            return {
              handler,
              settings,
              rawSettings,
              auth,
              fs: realFs,
              settingsPath: config.settingsPath,
              writeStarted,
              releaseWrite,
            };
          });

          // (a) Interruption DURING real file-backed ServerSettings.layer's Effect.uninterruptible
          //     writeSettingsAtomically: the enable write completes on disk, then uninterruptible
          //     rollback revokes the minted credential + binding AND restores
          //     linkedEnvironmentsEnabled to false (both in memory and on disk).
          const thumbprintA = `thumbprint-${"i".repeat(24)}`;
          let mintedCredA: string | undefined;
          const envA = yield* makeDirectHandlerEnv({
            holdFirstWrite: true,
            wrapAuth: (inner) => ({
              ...inner,
              createPairingLink: (input) =>
                inner.createPairingLink(input).pipe(
                  Effect.tap((issued) =>
                    Effect.sync(() => {
                      mintedCredA = issued.credential;
                    }),
                  ),
                ),
            }),
          });
          const reqA = HttpServerRequest.fromWeb(
            new Request("http://127.0.0.1:43773/api/nabla/connect-pairing-credential", {
              method: "POST",
              headers: authHeaders,
              body: JSON.stringify({
                role: "peer",
                enableLinkedEnvironments: true,
                label: "Interrupt Mid-Write",
                deviceThumbprint: thumbprintA,
              }),
            }),
          ).modify({ remoteAddress: Option.some("127.0.0.1") });

          const fiberA = yield* Effect.forkScoped(
            envA.handler.pipe(Effect.provideService(HttpServerRequest.HttpServerRequest, reqA)),
          );
          yield* Deferred.await(envA.writeStarted);
          const interruptFiberA = yield* Effect.forkScoped(Fiber.interrupt(fiberA));
          yield* Effect.yieldNow;
          yield* Deferred.succeed(envA.releaseWrite, undefined);
          yield* Fiber.await(interruptFiberA);

          const exitA = yield* Fiber.await(fiberA);
          expect(Exit.isFailure(exitA)).toBe(true);
          if (Exit.isFailure(exitA)) {
            expect(Cause.hasInterrupts(exitA.cause)).toBe(true);
          }
          expect((yield* envA.rawSettings.getSettings).linkedEnvironmentsEnabled).toBe(false);
          const onDiskA = JSON.parse(yield* envA.fs.readFileString(envA.settingsPath)) as {
            readonly linkedEnvironmentsEnabled?: boolean;
          };
          expect(onDiskA.linkedEnvironmentsEnabled ?? false).toBe(false);
          expect(mintedCredA).toBeTruthy();
          expect(yield* envA.auth.listPairingLinks()).toEqual([]);
          expect(yield* envA.auth.hasConnectDeviceBindings(thumbprintA)).toBe(false);
          expect(
            Exit.isFailure(
              yield* Effect.exit(
                envA.auth.consumeMcpApprovalCode(mintedCredA!, "auto", { peerLink: true }),
              ),
            ),
          ).toBe(true);

          // (b) Interruption during the uninterruptible settings write when another session
          //     explicitly sets linkedEnvironmentsEnabled: true before the rollback undo runs:
          //     credential + binding are revoked, while the newer explicit true is preserved.
          const thumbprintB = `thumbprint-${"k".repeat(24)}`;
          const undoEnteredB = yield* Deferred.make<void>();
          const releaseUndoB = yield* Deferred.make<void>();
          const envB = yield* makeDirectHandlerEnv({
            holdFirstWrite: true,
            wrapSettings: (inner) => ({
              ...inner,
              compareAndSetLinkedEnvironments: (input) =>
                !input.enabled
                  ? Deferred.succeed(undoEnteredB, undefined).pipe(
                      Effect.andThen(Deferred.await(releaseUndoB)),
                      Effect.andThen(inner.compareAndSetLinkedEnvironments!(input)),
                    )
                  : inner.compareAndSetLinkedEnvironments!(input),
            }),
          });
          const reqB = HttpServerRequest.fromWeb(
            new Request("http://127.0.0.1:43773/api/nabla/connect-pairing-credential", {
              method: "POST",
              headers: authHeaders,
              body: JSON.stringify({
                role: "peer",
                enableLinkedEnvironments: true,
                label: "Interrupt Newer Explicit Enable",
                deviceThumbprint: thumbprintB,
              }),
            }),
          ).modify({ remoteAddress: Option.some("127.0.0.1") });

          const fiberB = yield* Effect.forkScoped(
            envB.handler.pipe(Effect.provideService(HttpServerRequest.HttpServerRequest, reqB)),
          );
          yield* Deferred.await(envB.writeStarted);
          const interruptFiberB = yield* Effect.forkScoped(Fiber.interrupt(fiberB));
          yield* Effect.yieldNow;
          yield* Deferred.succeed(envB.releaseWrite, undefined);
          yield* Deferred.await(undoEnteredB);
          // Another session explicitly sets linkedEnvironmentsEnabled: true before undo runs.
          yield* envB.rawSettings.updateSettings({ linkedEnvironmentsEnabled: true });
          yield* Deferred.succeed(releaseUndoB, undefined);
          yield* Fiber.await(interruptFiberB);

          const exitB = yield* Fiber.await(fiberB);
          expect(Exit.isFailure(exitB)).toBe(true);
          expect((yield* envB.rawSettings.getSettings).linkedEnvironmentsEnabled).toBe(true);
          expect(yield* envB.auth.listPairingLinks()).toEqual([]);
          expect(yield* envB.auth.hasConnectDeviceBindings(thumbprintB)).toBe(false);

          // A second pairing successfully claims an already-enabled setting while
          // the first request's rollback is pending. Its credential and enabled state survive.
          const undoEnteredD = yield* Deferred.make<void>();
          const releaseUndoD = yield* Deferred.make<void>();
          const envD = yield* makeDirectHandlerEnv({
            holdFirstWrite: true,
            wrapSettings: (inner) => ({
              ...inner,
              compareAndSetLinkedEnvironments: (input) =>
                !input.enabled
                  ? Deferred.succeed(undoEnteredD, undefined).pipe(
                      Effect.andThen(Deferred.await(releaseUndoD)),
                      Effect.andThen(inner.compareAndSetLinkedEnvironments!(input)),
                    )
                  : inner.compareAndSetLinkedEnvironments!(input),
            }),
          });
          const interruptedDevice = `thumbprint-${"r".repeat(24)}`;
          const successfulDevice = `thumbprint-${"s".repeat(24)}`;
          const requestD = (deviceThumbprint: string, enableLinkedEnvironments: boolean) =>
            HttpServerRequest.fromWeb(
              new Request("http://127.0.0.1:43773/api/nabla/connect-pairing-credential", {
                method: "POST",
                headers: authHeaders,
                body: JSON.stringify({ role: "peer", enableLinkedEnvironments, deviceThumbprint }),
              }),
            ).modify({ remoteAddress: Option.some("127.0.0.1") });
          const fiberD = yield* Effect.forkScoped(
            envD.handler.pipe(
              Effect.provideService(HttpServerRequest.HttpServerRequest, requestD(interruptedDevice, true)),
            ),
          );
          yield* Deferred.await(envD.writeStarted);
          const interruptFiberD = yield* Effect.forkScoped(Fiber.interrupt(fiberD));
          yield* Effect.yieldNow;
          yield* Deferred.succeed(envD.releaseWrite, undefined);
          yield* Deferred.await(undoEnteredD);
          const successful = yield* envD.handler.pipe(
            Effect.provideService(HttpServerRequest.HttpServerRequest, requestD(successfulDevice, false)),
          );
          expect(successful.status).toBe(200);
          yield* Deferred.succeed(releaseUndoD, undefined);
          yield* Fiber.await(interruptFiberD);
          expect((yield* envD.rawSettings.getSettings).linkedEnvironmentsEnabled).toBe(true);
          expect(yield* envD.auth.hasConnectDeviceBindings(successfulDevice)).toBe(true);
          expect(yield* envD.auth.hasConnectDeviceBindings(interruptedDevice)).toBe(false);
          expect(yield* envD.auth.listPairingLinks()).toHaveLength(1);

          // (c) Interruption after minting when another session already enabled
          //     linkedEnvironmentsEnabled (this request did NOT auto-enable):
          //     credential + binding are revoked, while linkedEnvironmentsEnabled stays true.
          const thumbprintC = `thumbprint-${"m".repeat(24)}`;
          const enteredFinalizeC = yield* Deferred.make<void>();
          const releaseFinalizeC = yield* Deferred.make<void>();
          const envC = yield* makeDirectHandlerEnv({
            wrapSettings: (inner) => ({
              ...inner,
              compareAndSetLinkedEnvironments: (input) =>
                input.enabled
                  ? Deferred.succeed(enteredFinalizeC, undefined).pipe(
                      Effect.andThen(Deferred.await(releaseFinalizeC)),
                      Effect.andThen(inner.compareAndSetLinkedEnvironments!(input)),
                    )
                  : inner.compareAndSetLinkedEnvironments!(input),
            }),
          });
          const reqC = HttpServerRequest.fromWeb(
            new Request("http://127.0.0.1:43773/api/nabla/connect-pairing-credential", {
              method: "POST",
              headers: authHeaders,
              body: JSON.stringify({
                role: "peer",
                enableLinkedEnvironments: true,
                label: "Interrupt Concurrent Already Enabled",
                deviceThumbprint: thumbprintC,
              }),
            }),
          ).modify({ remoteAddress: Option.some("127.0.0.1") });

          const fiberC = yield* Effect.forkScoped(
            envC.handler.pipe(Effect.provideService(HttpServerRequest.HttpServerRequest, reqC)),
          );
          yield* Deferred.await(enteredFinalizeC);
          yield* envC.rawSettings.updateSettings({ linkedEnvironmentsEnabled: true });
          const interruptFiberC = yield* Effect.forkScoped(Fiber.interrupt(fiberC));
          yield* Effect.yieldNow;
          yield* Deferred.succeed(releaseFinalizeC, undefined);
          yield* Fiber.await(interruptFiberC);

          const exitC = yield* Fiber.await(fiberC);
          expect(Exit.isFailure(exitC)).toBe(true);
          expect((yield* envC.rawSettings.getSettings).linkedEnvironmentsEnabled).toBe(true);
          expect(yield* envC.auth.listPairingLinks()).toEqual([]);
          expect(yield* envC.auth.hasConnectDeviceBindings(thumbprintC)).toBe(false);
        }),
      ),
  );
});

import { relayApprovalSource } from "./mcpOAuthHttp.ts";
import { canDecideCiRerun, EMBED_SUBJECT } from "./CiRerunApprovals.ts";
import * as NodePlatformCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import {
  authScopeResponse,
  AuthStandardClientScopes,
  connectDeviceVerificationCode,
  mcpClientScopes,
} from "@nabla-engine/contracts";
import { expect, it } from "@effect/vitest";
import * as Context from "effect/Context";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Redacted from "effect/Redacted";
import * as SqlClient from "effect/sql/SqlClient";

import * as ServerConfig from "../config.ts";
import { makeDpopKey } from "./dpop.testkit.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as EnvironmentAuth from "./EnvironmentAuth.ts";

import * as ServerSecretStore from "./ServerSecretStore.ts";
import * as SessionStore from "./SessionStore.ts";
import * as ManagedPolicy from "../policy/ManagedPolicy.ts";

it("only allows a local owner browser session to decide a CI rerun", () => {
  const owner = {
    method: "browser-session-cookie",
    subject: "desktop-bootstrap",
    scopes: AuthStandardClientScopes,
  };
  const local = { mode: "direct_local", headers: {} } as const;
  expect(canDecideCiRerun(owner, local)).toBe(true);
  expect(canDecideCiRerun(owner, undefined)).toBe(false);
  expect(
    canDecideCiRerun(owner, { mode: "direct_local", headers: { "x-nabla-runtime-remote": "" } }),
  ).toBe(false);
  expect(canDecideCiRerun({ ...owner, subject: EMBED_SUBJECT }, local)).toBe(true);
  for (const mode of [
    undefined,
    "connect_tunneled",
    "connect_direct_private",
    "tailscale_remote_browser",
  ] as const)
    expect(canDecideCiRerun(owner, { mode, headers: {} })).toBe(false);
  for (const change of [
    { subject: "one-time-token" },
    { method: "bearer-access-token" },
    { scopes: [] },
  ])
    expect(canDecideCiRerun({ ...owner, ...change }, local)).toBe(false);
});

const TEST_SERVER_PORT = 13_773;

const layerServerConfig = (overrides?: Partial<ServerConfig.ServerConfig["Service"]>) =>
  Layer.effect(
    ServerConfig.ServerConfig,
    Effect.gen(function* () {
      const config = yield* ServerConfig.ServerConfig;
      return {
        ...config,
        ...overrides,
        port: TEST_SERVER_PORT,
      } satisfies ServerConfig.ServerConfig["Service"];
    }),
  ).pipe(
    Layer.provide(
      ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-auth-server-test-" }),
    ),
  );

const layerEnvironmentAuth = (
  overrides?: Partial<ServerConfig.ServerConfig["Service"]>,
  dbPath?: string,
  managed?: Parameters<typeof ManagedPolicy.layerTest>[0],
) =>
  EnvironmentAuth.layer.pipe(
    Layer.provide(ManagedPolicy.layerTest(managed)),
    Layer.provideMerge(
      dbPath === undefined
        ? SqlitePersistence.layerMemory
        : SqlitePersistence.layerFromPath(dbPath),
    ),
    Layer.provide(ServerSecretStore.layer),
    Layer.provide(ServerEnvironment.layerIdentity),
    Layer.provide(layerServerConfig(overrides)),
  );

const makeCookieRequest = (
  cookieName: string,
  sessionToken: string,
): Parameters<EnvironmentAuth.EnvironmentAuth["Service"]["authenticateHttpRequest"]>[0] =>
  ({
    cookies: {
      [cookieName]: sessionToken,
    },
    headers: {},
  }) as unknown as Parameters<
    EnvironmentAuth.EnvironmentAuth["Service"]["authenticateHttpRequest"]
  >[0];

const makeBearerRequest = (
  token: string,
): Parameters<EnvironmentAuth.EnvironmentAuth["Service"]["authenticateHttpRequest"]>[0] =>
  ({
    cookies: {},
    headers: {
      authorization: `Bearer ${token}`,
    },
  }) as unknown as Parameters<
    EnvironmentAuth.EnvironmentAuth["Service"]["authenticateHttpRequest"]
  >[0];

const requestMetadata = {
  deviceType: "desktop" as const,
  os: "macOS",
  browser: "Chrome",
  ipAddress: "192.168.1.23",
};

it.layer(Layer.mergeAll(NodeServices.layer, NodePlatformCrypto.layer))(
  "EnvironmentAuth.layer",
  (it) => {
    it.effect("never evicts requests from an unknown relay source, even for a shared client", () =>
      Effect.gen(function* () {
        const approvals = yield* (yield* EnvironmentAuth.EnvironmentAuth).relayApprovals();
        const sourceMissing = relayApprovalSource({});
        expect(sourceMissing).toBe("unknown");
        expect(relayApprovalSource({ "x-nabla-connect-mcp-source": "bad" })).toBe(sourceMissing);
        const open = (id: string, clientId: string, source = sourceMissing) =>
          approvals.open(
            {
              id,
              clientName: "Same app",
              redirectUri: "app://oauth/callback",
              issuer: "https://connect.example",
              access: "read-only",
            },
            { clientId, source },
          );
        for (let i = 0; i < 4; i++) expect(yield* open("unknown-" + i, "shared")).toBe(true);
        expect(yield* open("unknown-0", "shared")).toBe(true);
        expect(yield* open("replace", "shared")).toBe(false);
        expect(yield* open("known", "shared", "trusted-source")).toBe(false);
        for (let i = 4; i < 8; i++) expect(yield* open("unknown-" + i, "app-" + i)).toBe(true);
        expect(yield* open("other", "other-app")).toBe(false);
        expect((yield* approvals.list).map((r) => r.id)).toEqual(
          Array.from({ length: 8 }, (_, i) => "unknown-" + i),
        );
        yield* approvals.clear("unknown-0");
        expect(yield* open("fresh", "shared")).toBe(true);
      }).pipe(Effect.provide(layerEnvironmentAuth())),
    );

    it.effect("shares relay slots across apps and sources and preserves issued codes", () =>
      Effect.gen(function* () {
        const auth = yield* EnvironmentAuth.EnvironmentAuth;
        const approvals = yield* auth.relayApprovals();
        const open = (id: string, clientId: string, source: string) =>
          approvals.open(
            {
              id,
              clientName: "Same display name",
              redirectUri: "grokbot://mcp/oauth/callback",
              issuer: "https://connect.example",
              access: "read-only",
            },
            { clientId, source },
          );
        yield* open("approved", "app", "source");
        const issued = yield* approvals.issue("approved", "read-only");
        for (let i = 0; i < 3; i++) {
          expect(yield* open(`client-${i}`, "app", `source-${i}`)).toBe(true);
        }
        expect(yield* open("other-client-source", "app", "stranger")).toBe(false);
        expect(yield* open("cannot-replace-code", "app", "source")).toBe(false);
        expect(yield* open("retry", "app", "source-1")).toBe(true);
        expect((yield* approvals.list).map(({ id }) => id)).toEqual([
          "approved",
          "client-0",
          "client-2",
          "retry",
        ]);
        for (let i = 0; i < 40; i++) {
          expect(yield* open(`ip-${i}`, `app-${i}`, "source")).toBe(true);
        }
        expect(yield* approvals.list).toHaveLength(4 + 8 - 1);
        expect(yield* open("genuine", "new-app", "new-ip")).toBe(true);
        for (let i = 0; i < 20; i++) {
          expect(yield* open(`other-${i}`, `other-app-${i}`, `other-ip-${i}`)).toBe(true);
        }
        expect(yield* open("overflow", "new-app", "stranger")).toBe(false);
        expect(yield* open("genuine", "new-app", "new-ip")).toBe(true);
        expect(yield* open("retry-2", "other-app-0", "other-ip-0")).toBe(true);
        const list = yield* approvals.list;
        expect(list).toHaveLength(32);
        expect(list.filter(({ id }) => id === "genuine")).toHaveLength(1);
        expect(list[0]).not.toHaveProperty("source");
        expect(list[0]).not.toHaveProperty("clientId");
        expect(yield* approvals.consume("approved", "read-only", issued!.credential)).toBe(true);
      }).pipe(Effect.provide(layerEnvironmentAuth())),
    );

    it.effect(
      "revokes relay sessions on startup and denies relay requests when policy blocks remote or Connect",
      () =>
        Effect.gen(function* () {
          const fs = yield* FileSystem.FileSystem;
          const path = yield* Path.Path;
          const issuer = `https://connect.example/v1/devices/dev_${"a".repeat(26)}/engine`;
          const input = {
            relayIssuer: issuer,
            label: "Relay",
            access: "read-only" as const,
            peerLink: false,
            client: requestMetadata,
          };
          for (const limits of [
            { connect: false },
            { clients: ["desktop", "local-browser"] as const },
          ]) {
            const dir = yield* fs.makeTempDirectoryScoped({ prefix: "relay-policy-" });
            const dbPath = path.join(dir, "auth.sqlite");
            const before = yield* Layer.build(Layer.fresh(layerEnvironmentAuth(undefined, dbPath)));
            const allowed = Context.get(before, EnvironmentAuth.EnvironmentAuth);
            const issued = yield* allowed.issueMcpClientSession(input);
            const restricted = yield* Layer.build(
              Layer.fresh(
                layerEnvironmentAuth(undefined, dbPath, {
                  schemaVersion: 1,
                  organization: "Example",
                  limits,
                }),
              ),
            );
            const auth = Context.get(restricted, EnvironmentAuth.EnvironmentAuth);
            expect(
              (yield* auth.listSessions()).some((item) => item.sessionId === issued.sessionId),
            ).toBe(false);
            expect(yield* Effect.isFailure(auth.issueMcpClientSession(input))).toBe(true);
            const late = yield* allowed.issueMcpClientSession(input);
            const request = makeBearerRequest(late.token);
            const relayRequest = {
              ...request,
              headers: {
                ...request.headers,
                "x-nabla-connect-tunnel": "test",
                "x-nabla-connect-mcp-base": issuer,
              },
              peerAddress: Option.some("127.0.0.1"),
            } as typeof request;
            expect((yield* allowed.authenticateMcpClient(relayRequest)).sessionId).toBe(
              late.sessionId,
            );
            expect(yield* Effect.isFailure(auth.authenticateMcpClient(relayRequest))).toBe(true);
          }
        }).pipe(Effect.scoped),
    );
    it.effect("uses the reusable dev cookie without overriding a normal scoped cookie", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;
        const token = "reusable-dev-auth-token-that-is-long-enough";
        const devExchange = yield* serverAuth.createBrowserSession(token, requestMetadata);
        const pairing = yield* serverAuth.issuePairingCredential({
          scopes: ["orchestration:read"],
        });
        const scopedExchange = yield* serverAuth.createBrowserSession(
          pairing.credential,
          requestMetadata,
        );
        const request = {
          cookies: {
            [sessions.cookieName]: scopedExchange.sessionToken,
            [devExchange.cookieName ?? "missing"]: devExchange.sessionToken,
          },
          headers: {},
        } as unknown as Parameters<
          EnvironmentAuth.EnvironmentAuth["Service"]["authenticateHttpRequest"]
        >[0];

        const authenticated = yield* serverAuth.authenticateHttpRequest(request);
        expect(devExchange.cookieName).toMatch(/^engine_dev_session_/);
        expect(devExchange.expireNormalCookie).toBe(true);
        expect(devExchange.response).toMatchObject(authScopeResponse(AuthStandardClientScopes));
        expect(authenticated.scopes).toEqual(["orchestration:read"]);
      }).pipe(
        Effect.provide(
          layerEnvironmentAuth({
            mode: "web",
            devUrl: new URL("http://127.0.0.1:5173"),
            devAuthToken: Redacted.make("reusable-dev-auth-token-that-is-long-enough"),
          }),
        ),
      ),
    );

    it.effect("does not fall back to the dev cookie after a normal cookie is rejected", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;
        const token = "reusable-dev-auth-token-that-is-long-enough";
        const devExchange = yield* serverAuth.createBrowserSession(token, requestMetadata);
        const pairing = yield* serverAuth.issuePairingCredential({
          scopes: ["orchestration:read"],
        });
        const scopedExchange = yield* serverAuth.createBrowserSession(
          pairing.credential,
          requestMetadata,
        );
        const scoped = yield* sessions.verify(scopedExchange.sessionToken);
        yield* sessions.revoke(scoped.sessionId);
        const request = {
          cookies: {
            [sessions.cookieName]: scopedExchange.sessionToken,
            [devExchange.cookieName ?? "missing"]: devExchange.sessionToken,
          },
          headers: {},
        } as unknown as Parameters<
          EnvironmentAuth.EnvironmentAuth["Service"]["authenticateHttpRequest"]
        >[0];

        const error = yield* Effect.flip(serverAuth.authenticateHttpRequest(request));
        expect(error._tag).toBe("ServerAuthInvalidCredentialError");
      }).pipe(
        Effect.provide(
          layerEnvironmentAuth({
            mode: "web",
            devUrl: new URL("http://127.0.0.1:5173"),
            devAuthToken: Redacted.make("reusable-dev-auth-token-that-is-long-enough"),
          }),
        ),
      ),
    );

    it.effect("does not use the dev cookie when Authorization is invalid or empty", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const token = "reusable-dev-auth-token-that-is-long-enough";
        const devExchange = yield* serverAuth.createBrowserSession(token, requestMetadata);
        for (const authorization of [
          "Bearer invalid",
          "bearer invalid",
          "bEaReR invalid",
          "Basic invalid",
          "",
        ] as const) {
          const request = {
            cookies: { [devExchange.cookieName ?? "missing"]: devExchange.sessionToken },
            headers: { authorization },
          } as unknown as Parameters<
            EnvironmentAuth.EnvironmentAuth["Service"]["authenticateHttpRequest"]
          >[0];
          const error = yield* Effect.flip(serverAuth.authenticateHttpRequest(request));
          expect(EnvironmentAuth.isServerAuthCredentialError(error)).toBe(true);
        }
      }).pipe(
        Effect.provide(
          layerEnvironmentAuth({
            mode: "web",
            devUrl: new URL("http://127.0.0.1:5173"),
            devAuthToken: Redacted.make("reusable-dev-auth-token-that-is-long-enough"),
          }),
        ),
      ),
    );

    it.effect("exchanges the reusable dev token for a local scoped OAuth session", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;
        const token = "reusable-dev-auth-token-that-is-long-enough";
        const exchanged = yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
          token,
          ["orchestration:read"],
          requestMetadata,
        );

        expect(exchanged.access_token).not.toBe(token);
        expect(exchanged.scope).toBe("orchestration:read");
        const dpop = yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
          token,
          ["orchestration:read"],
          requestMetadata,
          { proofKeyThumbprint: "test-proof-key" },
        );
        expect(dpop.access_token).not.toBe(token);
        expect(dpop.access_token).not.toBe(exchanged.access_token);
        expect(dpop.token_type).toBe("DPoP");
        expect(dpop.scope).toBe("orchestration:read");

        const secondBearer = yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
          token,
          ["orchestration:read"],
          requestMetadata,
        );
        const firstSession = yield* serverAuth.authenticateHttpRequest(
          makeBearerRequest(exchanged.access_token),
        );
        const secondSession = yield* serverAuth.authenticateHttpRequest(
          makeBearerRequest(secondBearer.access_token),
        );
        expect(firstSession.subject).toBe("reusable-dev-token-child");
        expect(secondSession.subject).toBe("reusable-dev-token-child");
        expect((yield* sessions.verify(token)).subject).toBe("reusable-dev-token");
        const before = yield* serverAuth.listClientSessions(firstSession.sessionId);
        const denied = yield* serverAuth
          .exchangeBootstrapCredentialForAccessToken(token, ["review:write"], requestMetadata)
          .pipe(Effect.flip);
        expect(denied._tag).toBe("ServerAuthScopeNotGrantedError");
        const empty = yield* serverAuth
          .exchangeBootstrapCredentialForAccessToken(token, [], requestMetadata)
          .pipe(Effect.flip);
        expect(empty._tag).toBe("ServerAuthScopeNotGrantedError");
        expect(yield* serverAuth.listClientSessions(firstSession.sessionId)).toEqual(before);
      }).pipe(
        Effect.provide(
          layerEnvironmentAuth({
            mode: "web",
            devUrl: new URL("http://127.0.0.1:5173"),
            devAuthToken: Redacted.make("reusable-dev-auth-token-that-is-long-enough"),
          }),
        ),
      ),
    );

    it.effect("uses a one-time startup credential after local dev token revocation", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;
        const token = "reusable-dev-auth-token-that-is-long-enough";
        const initial = yield* serverAuth.issueStartupPairingCredential();
        const seeded = yield* sessions.verify(token);

        yield* sessions.revoke(seeded.sessionId);
        const recovery = yield* serverAuth.issueStartupPairingCredential();

        expect(initial.credential).toBe(token);
        expect(recovery.credential).not.toBe(token);
        expect((yield* Effect.flip(sessions.verify(token)))._tag).toBe("SessionTokenRevokedError");
        expect(
          (yield* serverAuth.createBrowserSession(recovery.credential, requestMetadata)).response,
        ).toMatchObject({ authenticated: true, ...authScopeResponse(AuthStandardClientScopes) });
      }).pipe(
        Effect.provide(
          layerEnvironmentAuth({
            mode: "web",
            devUrl: new URL("http://127.0.0.1:5173"),
            devAuthToken: Redacted.make("reusable-dev-auth-token-that-is-long-enough"),
          }),
        ),
      ),
    );

    it.effect("prefers a bearer token over a stale legacy cookie", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;
        const bearer = yield* serverAuth.issueSession();
        const verified = yield* serverAuth.authenticateHttpRequest({
          cookies: { [sessions.legacyCookieName ?? "nabla_engine_session"]: "stale" },
          headers: { authorization: `Bearer ${bearer.token}` },
        } as never);

        expect(verified.sessionId).toBe(bearer.sessionId);
      }).pipe(Effect.provide(layerEnvironmentAuth({ mode: "web", host: "192.168.1.50" }))),
    );

    it.effect("prefers a bearer token over an empty primary cookie", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;
        const bearer = yield* serverAuth.issueSession();
        const verified = yield* serverAuth.authenticateHttpRequest({
          cookies: { [sessions.cookieName]: "" },
          headers: { authorization: `Bearer ${bearer.token}` },
        } as never);

        expect(verified.sessionId).toBe(bearer.sessionId);
      }).pipe(Effect.provide(layerEnvironmentAuth({ mode: "web", host: "192.168.1.50" }))),
    );

    it.effect(
      "holds an untrusted Connect device until it is approved, and revocation cuts it off",
      () =>
        Effect.gen(function* () {
          const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
          const deviceKey = "synthetic-device-key-Kq3vZ8sYbTn0eW1pLr5uXc7d";
          const admin = yield* serverAuth.issueSession({ label: "Owner" });
          const exchange = (credential: string) =>
            serverAuth.exchangeBootstrapCredentialForAccessToken(
              credential,
              undefined,
              requestMetadata,
              { proofKeyThumbprint: deviceKey },
            );

          // Relay mints can arrive together; they must share one request and one code.
          const mint = serverAuth.issueConnectCredential({
            proofKeyThumbprint: deviceKey,
            requireApproval: true,
          });
          const [requested, concurrent] = yield* Effect.all([mint, mint], {
            concurrency: "unbounded",
          });
          expect(concurrent.credential).toBe(requested.credential);
          expect((yield* exchange(requested.credential).pipe(Effect.flip))._tag).toBe(
            "ServerAuthConnectApprovalPendingError",
          );
          const [request] = (yield* serverAuth.listPairingLinks()).filter(
            (link) => link.connectDeviceRequest !== undefined,
          );
          expect(request?.connectDeviceRequest).toEqual({
            verificationCode: connectDeviceVerificationCode(deviceKey),
            client: requestMetadata,
          });
          // A retry through the relay keeps the one request the approver is looking at.
          const retried = yield* serverAuth.issueConnectCredential({
            proofKeyThumbprint: deviceKey,
            requireApproval: true,
          });
          expect(retried.credential).toBe(requested.credential);

          expect(yield* serverAuth.approveConnectDevice(request!.id)).toBe(true);
          expect(
            (yield* serverAuth.listPairingLinks()).some((link) => link.connectDeviceRequest),
          ).toBe(false);
          yield* exchange(requested.credential);
          expect(
            (yield* serverAuth.listConnectDevices()).map((device) => device.proofKeyThumbprint),
          ).toEqual([deviceKey]);

          const refreshed = yield* serverAuth.issueConnectCredential({
            proofKeyThumbprint: deviceKey,
            requireApproval: true,
          });
          yield* exchange(refreshed.credential);

          const deviceSessions = () =>
            serverAuth
              .listClientSessions(admin.sessionId)
              .pipe(
                Effect.map((sessions) =>
                  sessions.filter(
                    (session) => session.subject === EnvironmentAuth.CLOUD_CONNECT_SUBJECT,
                  ),
                ),
              );
          // A credential minted before revocation must not let the device back in afterwards.
          const unspent = yield* serverAuth.issueConnectCredential({
            proofKeyThumbprint: deviceKey,
            requireApproval: true,
          });
          const [oldestDeviceSession, newestDeviceSession] = yield* deviceSessions();
          expect(newestDeviceSession).toBeDefined();
          // Authorized clients lists Connect sessions under this name.
          expect(newestDeviceSession?.client.label).toBe("Connect");
          // Revoking any one of the device's sessions ends all of them and its trust.
          expect(
            yield* serverAuth.revokeClientSession(admin.sessionId, oldestDeviceSession!.sessionId),
          ).toBe(true);
          expect(yield* deviceSessions()).toEqual([]);
          expect(yield* serverAuth.listConnectDevices()).toEqual([]);
          expect((yield* exchange(unspent.credential).pipe(Effect.flip))._tag).toBe(
            "ServerAuthInvalidCredentialError",
          );
          expect(yield* serverAuth.listConnectDevices()).toEqual([]);
          const afterRevoke = yield* serverAuth.issueConnectCredential({
            proofKeyThumbprint: deviceKey,
            requireApproval: true,
          });
          expect((yield* exchange(afterRevoke.credential).pipe(Effect.flip))._tag).toBe(
            "ServerAuthConnectApprovalPendingError",
          );
          // Deny sticks: retries get the dead request back instead of a fresh prompt.
          const [denied] = (yield* serverAuth.listPairingLinks()).filter(
            (link) => link.connectDeviceRequest !== undefined,
          );
          expect(yield* serverAuth.revokePairingLink(denied!.id)).toBe(true);
          const afterDeny = yield* serverAuth.issueConnectCredential({
            proofKeyThumbprint: deviceKey,
            requireApproval: true,
          });
          expect(afterDeny.credential).toBe(afterRevoke.credential);
          expect((yield* exchange(afterDeny.credential).pipe(Effect.flip))._tag).toBe(
            "ServerAuthInvalidCredentialError",
          );
          expect(
            (yield* serverAuth.listPairingLinks()).some((link) => link.connectDeviceRequest),
          ).toBe(false);
        }).pipe(Effect.provide(layerEnvironmentAuth())),
    );

    it.effect("preserves pairing grants after rejecting scopes they do not grant", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const pairingCredential = yield* serverAuth.issuePairingCredential({
          scopes: ["orchestration:read", "orchestration:operate"],
        });

        const error = yield* serverAuth
          .exchangeBootstrapCredentialForAccessToken(
            pairingCredential.credential,
            ["access:write"],
            requestMetadata,
          )
          .pipe(Effect.flip);

        expect(error._tag).toBe("ServerAuthScopeNotGrantedError");
        expect((yield* serverAuth.listPairingLinks()).map((link) => link.id)).toContain(
          pairingCredential.id,
        );
        expect(yield* serverAuth.listSessions()).toEqual([]);

        const token = yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
          pairingCredential.credential,
          ["orchestration:read"],
          requestMetadata,
        );
        const session = yield* serverAuth.authenticateHttpRequest(
          makeBearerRequest(token.access_token),
        );

        expect(token.scope).toBe("orchestration:read");
        expect(session.scopes).toEqual(["orchestration:read"]);
        expect((yield* serverAuth.listPairingLinks()).map((link) => link.id)).not.toContain(
          pairingCredential.id,
        );
        const reused = yield* serverAuth
          .exchangeBootstrapCredentialForAccessToken(
            pairingCredential.credential,
            ["orchestration:read"],
            requestMetadata,
          )
          .pipe(Effect.flip);
        expect(reused._tag).toBe("ServerAuthInvalidCredentialError");
      }).pipe(Effect.provide(layerEnvironmentAuth())),
    );

    it.effect.each([
      { label: "omits scope", requestedScopes: undefined },
      {
        label: "requests unsupported permissions alongside a granted one",
        requestedScopes: ["orchestration:read", "access:write"] as const,
      },
    ])("inherits a constrained pairing grant when token exchange $label", ({ requestedScopes }) =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const pairingCredential = yield* serverAuth.issuePairingCredential({
          scopes: ["orchestration:read"],
        });

        const token = yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
          pairingCredential.credential,
          requestedScopes,
          requestMetadata,
        );

        expect(token.scope).toBe("orchestration:read");
      }).pipe(Effect.provide(layerEnvironmentAuth())),
    );

    it.effect(
      "preserves a rejected MCP pairing code for exactly one concurrent lower-access retry",
      () =>
        Effect.gen(function* () {
          const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
          const pairing = yield* serverAuth.issuePairingCredential({
            scopes: ["orchestration:read"],
          });

          const rejected = yield* Effect.flip(
            serverAuth.consumeMcpApprovalCode(pairing.credential, "full-access"),
          );
          expect(rejected).toMatchObject({
            _tag: "ServerAuthMcpApprovalCodeError",
            reason: "insufficient_scope",
          });

          const retry = Effect.result(
            serverAuth.consumeMcpApprovalCode(pairing.credential, "read-only"),
          );
          const results = yield* Effect.all([retry, retry], { concurrency: "unbounded" });

          expect(results.filter((result) => result._tag === "Success")).toHaveLength(1);
          expect(results.filter((result) => result._tag === "Failure")).toMatchObject([
            { failure: { _tag: "ServerAuthMcpApprovalCodeError", reason: "unknown_or_used" } },
          ]);
        }).pipe(Effect.provide(layerEnvironmentAuth())),
    );

    it.effect("narrows seeded desktop grants to the requested scopes", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const token = yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
          "desktop-bootstrap-token",
          ["orchestration:read"],
          requestMetadata,
        );
        const session = yield* serverAuth.authenticateHttpRequest(
          makeBearerRequest(token.access_token),
        );

        expect(token.scope).toBe("orchestration:read");
        expect(session.scopes).toEqual(["orchestration:read"]);
      }).pipe(
        Effect.provide(layerEnvironmentAuth({ desktopBootstrapToken: "desktop-bootstrap-token" })),
      ),
    );

    it.effect("rotates desktop bearer sessions without accumulating authorized clients", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;
        const browser = yield* serverAuth.createBrowserSession(
          "desktop-bootstrap-token",
          requestMetadata,
        );
        const browserSession = yield* serverAuth.authenticateHttpRequest(
          makeCookieRequest(sessions.cookieName, browser.sessionToken),
        );
        const staleSessions = yield* Effect.forEach([1, 2, 3], () =>
          sessions.issue({ subject: "desktop-bootstrap", method: "bearer-access-token" }),
        );
        const pairing = yield* serverAuth.issuePairingCredential();
        const paired = yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
          pairing.credential,
          undefined,
          { ...requestMetadata, label: "Nabla Desktop" },
        );
        const first = yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
          "desktop-bootstrap-token",
          undefined,
          requestMetadata,
        );
        const firstSession = yield* serverAuth.authenticateHttpRequest(
          makeBearerRequest(first.access_token),
        );
        const second = yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
          "desktop-bootstrap-token",
          undefined,
          requestMetadata,
        );

        const active = yield* serverAuth.listSessions();
        const firstError = yield* serverAuth
          .authenticateHttpRequest(makeBearerRequest(first.access_token))
          .pipe(Effect.flip);
        const secondSession = yield* serverAuth.authenticateHttpRequest(
          makeBearerRequest(second.access_token),
        );

        expect(active).toHaveLength(3);
        expect(active.map((entry) => entry.sessionId)).toContain(browserSession.sessionId);
        expect(active.map((entry) => entry.sessionId)).toContain(secondSession.sessionId);
        expect(active.map((entry) => entry.sessionId)).not.toContain(firstSession.sessionId);
        expect(firstError._tag).toBe("ServerAuthInvalidCredentialError");
        for (const stale of staleSessions) {
          const error = yield* sessions.verify(stale.token).pipe(Effect.flip);
          expect(error._tag).toBe("SessionTokenRevokedError");
        }
        const pairedSession = yield* serverAuth.authenticateHttpRequest(
          makeBearerRequest(paired.access_token),
        );
        expect(pairedSession.subject).toBe("one-time-token");
        expect(active.map((entry) => entry.sessionId)).toContain(pairedSession.sessionId);
      }).pipe(
        Effect.provide(
          layerEnvironmentAuth({
            desktopBootstrapToken: "desktop-bootstrap-token",
          }),
        ),
      ),
    );

    it.effect("issues startup pairing URLs that bootstrap administrative sessions", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;

        const pairingUrl = yield* serverAuth.issueStartupPairingUrl("http://127.0.0.1:3773");
        const token = new URLSearchParams(new URL(pairingUrl).hash.slice(1)).get("token");
        const listedPairingLinks = yield* serverAuth.listPairingLinks();
        expect(token).toBeTruthy();
        expect(
          listedPairingLinks.some(
            (pairingLink) => pairingLink.subject === "administrative-bootstrap",
          ),
        ).toBe(false);

        const exchanged = yield* serverAuth.createBrowserSession(token ?? "", requestMetadata);
        const verified = yield* serverAuth.authenticateHttpRequest(
          makeCookieRequest(sessions.cookieName, exchanged.sessionToken),
        );

        expect(verified.scopes).toEqual(AuthStandardClientScopes);
        expect(verified.subject).toBe("administrative-bootstrap");
      }).pipe(Effect.provide(layerEnvironmentAuth())),
    );

    it.effect(
      "lists pairing links and revokes other sessions while keeping the administrative session",
      () =>
        Effect.gen(function* () {
          const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
          const sessions = yield* SessionStore.SessionStore;

          const administrativeExchange = yield* serverAuth.createBrowserSession(
            "desktop-bootstrap-token",
            requestMetadata,
          );
          const administrativeSession = yield* serverAuth.authenticateHttpRequest(
            makeCookieRequest(sessions.cookieName, administrativeExchange.sessionToken),
          );
          const pairingCredential = yield* serverAuth.issuePairingCredential({
            label: "Julius iPhone",
          });
          const listedPairingLinks = yield* serverAuth.listPairingLinks();
          const clientExchange = yield* serverAuth.createBrowserSession(
            pairingCredential.credential,
            {
              ...requestMetadata,
              deviceType: "mobile",
              os: "iOS",
              browser: "Safari",
              ipAddress: "192.168.1.88",
            },
          );
          const clientSession = yield* serverAuth.authenticateHttpRequest(
            makeCookieRequest(sessions.cookieName, clientExchange.sessionToken),
          );
          const clientsBeforeRevoke = yield* serverAuth.listClientSessions(
            administrativeSession.sessionId,
          );
          const revokedCount = yield* serverAuth.revokeOtherClientSessions(
            administrativeSession.sessionId,
          );
          const clientsAfterRevoke = yield* serverAuth.listClientSessions(
            administrativeSession.sessionId,
          );

          expect(listedPairingLinks.map((entry) => entry.id)).toContain(pairingCredential.id);
          expect(listedPairingLinks.find((entry) => entry.id === pairingCredential.id)?.label).toBe(
            "Julius iPhone",
          );
          expect(clientsBeforeRevoke).toHaveLength(2);
          expect(
            clientsBeforeRevoke.find((entry) => entry.sessionId === administrativeSession.sessionId)
              ?.current,
          ).toBe(true);
          expect(
            clientsBeforeRevoke.find((entry) => entry.sessionId === clientSession.sessionId)
              ?.current,
          ).toBe(false);
          expect(
            clientsBeforeRevoke.find((entry) => entry.sessionId === clientSession.sessionId)?.client
              .label,
          ).toBe("Julius iPhone");
          expect(
            clientsBeforeRevoke.find((entry) => entry.sessionId === clientSession.sessionId)?.client
              .deviceType,
          ).toBe("mobile");
          expect(revokedCount).toBe(1);
          expect(clientsAfterRevoke).toHaveLength(1);
          expect(clientsAfterRevoke[0]?.sessionId).toBe(administrativeSession.sessionId);
        }).pipe(
          Effect.provide(
            layerEnvironmentAuth({
              desktopBootstrapToken: "desktop-bootstrap-token",
            }),
          ),
        ),
    );

    it.effect("accepts cookie sessions on socket upgrades only from the app's own origins", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;
        const pairing = yield* serverAuth.issuePairingCredential();
        const exchanged = yield* serverAuth.createBrowserSession(
          pairing.credential,
          requestMetadata,
        );
        const upgrade = (headers: Record<string, string>) =>
          serverAuth.authenticateWebSocketUpgrade(
            {
              url: "/ws",
              cookies: { [sessions.cookieName]: exchanged.sessionToken },
              headers: { host: "192.168.1.50:3773", ...headers },
            } as never,
            "rpc",
          );

        yield* upgrade({ origin: "http://192.168.1.50:3773" });
        yield* upgrade({
          origin: "https://box.tail1234.ts.net",
          "x-forwarded-host": "box.tail1234.ts.net",
        });
        // 데스크톱도 로컬 HTTP 출처를 쓴다. 이전 앱 스킴은 신뢰 목록에 없다.
        const custom = yield* Effect.flip(upgrade({ origin: "nabla-engine://app" }));
        expect(custom._tag).toBe("ServerAuthInvalidCredentialError");
        yield* upgrade({ origin: "http://localhost:5733" });
        yield* upgrade({});

        const otherPort = yield* Effect.flip(upgrade({ origin: "http://192.168.1.50:8080" }));
        expect(otherPort._tag).toBe("ServerAuthInvalidCredentialError");
        const opaque = yield* Effect.flip(upgrade({ origin: "null" }));
        expect(opaque._tag).toBe("ServerAuthInvalidCredentialError");
      }).pipe(
        Effect.provide(
          layerEnvironmentAuth({
            mode: "web",
            host: "192.168.1.50",
            devUrl: new URL("http://localhost:5733"),
          }),
        ),
      ),
    );

    it.effect("accepts cookie sessions on HTTP requests only from the app's own origins", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;
        const pairing = yield* serverAuth.issuePairingCredential();
        const exchanged = yield* serverAuth.createBrowserSession(
          pairing.credential,
          requestMetadata,
        );
        const post = (headers: Record<string, string>) =>
          serverAuth.authenticateHttpRequest({
            cookies: { [sessions.cookieName]: exchanged.sessionToken },
            headers: { host: "localhost:13773", ...headers },
          } as never);

        yield* post({ origin: "http://192.168.1.50:5733", "sec-fetch-site": "same-origin" });
        yield* post({ origin: "http://localhost:13773" });

        const otherPort = yield* Effect.flip(
          post({ origin: "http://localhost:3000", "sec-fetch-site": "same-site" }),
        );
        expect(otherPort._tag).toBe("ServerAuthInvalidCredentialError");
        const state = yield* serverAuth.getSessionState({
          cookies: { [sessions.cookieName]: exchanged.sessionToken },
          headers: { host: "localhost:13773", origin: "http://localhost:3000" },
        } as never);
        expect(state.authenticated).toBe(false);
      }).pipe(Effect.provide(layerEnvironmentAuth({ mode: "web" }))),
    );

    it.effect.each(["Bearer", "bearer", "bEaReR"])(
      "accepts %s for HTTP and socket upgrades regardless of page origin",
      (scheme) =>
        Effect.gen(function* () {
          const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
          const bearer = yield* serverAuth.issueSession();
          const request = {
            url: "/ws",
            cookies: {},
            headers: {
              host: "192.168.1.50:3773",
              origin: "http://192.168.1.50:8080",
              authorization: `${scheme} ${bearer.token}`,
            },
          } as never;
          const verified = yield* serverAuth.authenticateWebSocketUpgrade(request, "rpc");
          expect(verified.sessionId).toBe(bearer.sessionId);
          expect((yield* serverAuth.authenticateHttpRequest(request)).sessionId).toBe(
            bearer.sessionId,
          );
        }).pipe(Effect.provide(layerEnvironmentAuth({ mode: "web", host: "192.168.1.50" }))),
    );

    it.effect("binds a DPoP session's RPC socket ticket to its proof key", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;
        const key = makeDpopKey();
        const other = makeDpopKey();
        const exchanged = yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
          "desktop-bootstrap-token",
          ["orchestration:read"],
          requestMetadata,
          { proofKeyThumbprint: key.thumbprint },
        );
        const session = yield* sessions.verify(exchanged.access_token);
        const host = "192.168.1.50:3773";
        const socketUrl = `http://${host}/ws`;
        const iat = Math.floor((yield* DateTime.now).epochMilliseconds / 1_000);
        const upgrade = (ticket: string, use: "rpc" | "media", proof?: string) =>
          serverAuth.authenticateWebSocketUpgrade(
            {
              method: "GET",
              url: `/ws?orchestrationProtocol=2&wsTicket=${ticket}${proof ? `&dpop=${proof}` : ""}`,
              cookies: {},
              headers: { host },
            } as never,
            use,
          );

        const rpc = yield* serverAuth.issueWebSocketTicket(session, { use: "rpc" });
        const bare = yield* Effect.flip(upgrade(Redacted.value(rpc.ticket), "rpc"));
        expect(bare._tag).toBe("ServerAuthInvalidCredentialError");
        const signed = yield* upgrade(
          Redacted.value(rpc.ticket),
          "rpc",
          key.sign({ method: "GET", url: socketUrl, token: Redacted.value(rpc.ticket), iat }),
        );
        expect(signed.sessionId).toBe(session.sessionId);

        const wrongKey = yield* Effect.flip(
          upgrade(
            Redacted.value(rpc.ticket),
            "rpc",
            other.sign({ method: "GET", url: socketUrl, token: Redacted.value(rpc.ticket), iat }),
          ),
        );
        expect(wrongKey._tag).toBe("ServerAuthInvalidCredentialError");
        const onMedia = yield* Effect.flip(
          upgrade(
            Redacted.value(rpc.ticket),
            "media",
            key.sign({ method: "GET", url: socketUrl, token: Redacted.value(rpc.ticket), iat }),
          ),
        );
        expect(onMedia._tag).toBe("ServerAuthInvalidCredentialError");

        const media = yield* serverAuth.issueWebSocketTicket(session, { use: "media" });
        expect((yield* upgrade(Redacted.value(media.ticket), "media")).sessionId).toBe(
          session.sessionId,
        );
        const mediaOnRpc = yield* Effect.flip(upgrade(Redacted.value(media.ticket), "rpc"));
        expect(mediaOnRpc._tag).toBe("ServerAuthInvalidCredentialError");

        // Clients that predate ticket binding still connect with the unbound ticket they mint.
        const legacy = yield* serverAuth.issueWebSocketTicket(session);
        expect((yield* upgrade(Redacted.value(legacy.ticket), "rpc")).sessionId).toBe(
          session.sessionId,
        );
      }).pipe(
        Effect.provide(layerEnvironmentAuth({ desktopBootstrapToken: "desktop-bootstrap-token" })),
      ),
    );

    it.effect.each(["DPoP", "dpop", "dPoP"])(
      "accepts %s for a proof-bound HTTP request",
      (scheme) =>
        Effect.gen(function* () {
          const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
          const key = makeDpopKey();
          const { access_token: token } =
            yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
              "desktop-bootstrap-token",
              ["orchestration:read"],
              requestMetadata,
              { proofKeyThumbprint: key.thumbprint },
            );
          const iat = Math.floor((yield* DateTime.now).epochMilliseconds / 1_000);
          const request = {
            method: "GET",
            url: "/api/auth/session",
            cookies: {},
            headers: {
              host: "192.168.1.50:3773",
              authorization: `${scheme} ${token}`,
              dpop: key.sign({
                method: "GET",
                url: "http://192.168.1.50:3773/api/auth/session",
                token,
                iat,
              }),
            },
          } as never;
          expect((yield* serverAuth.authenticateHttpRequest(request)).sessionId).toBeTypeOf(
            "string",
          );
        }).pipe(
          Effect.provide(
            layerEnvironmentAuth({ desktopBootstrapToken: "desktop-bootstrap-token" }),
          ),
        ),
    );

    it.effect("rejects a replayed proof on a bound RPC socket ticket", () =>
      Effect.gen(function* () {
        const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
        const sessions = yield* SessionStore.SessionStore;
        const key = makeDpopKey();
        const exchanged = yield* serverAuth.exchangeBootstrapCredentialForAccessToken(
          "desktop-bootstrap-token",
          ["orchestration:read"],
          requestMetadata,
          { proofKeyThumbprint: key.thumbprint },
        );
        const session = yield* sessions.verify(exchanged.access_token);
        const rpc = yield* serverAuth.issueWebSocketTicket(session, { use: "rpc" });
        const request = {
          method: "GET",
          url: `/ws?wsTicket=${Redacted.value(rpc.ticket)}&dpop=${key.sign({
            method: "GET",
            url: "http://192.168.1.50:3773/ws",
            token: Redacted.value(rpc.ticket),
            iat: Math.floor((yield* DateTime.now).epochMilliseconds / 1_000),
          })}`,
          cookies: {},
          headers: { host: "192.168.1.50:3773" },
        } as never;

        yield* serverAuth.authenticateWebSocketUpgrade(request, "rpc");
        const replayed = yield* Effect.flip(
          serverAuth.authenticateWebSocketUpgrade(request, "rpc"),
        );
        expect(replayed._tag).toBe("ServerAuthInvalidCredentialError");
        if (replayed._tag === "ServerAuthInvalidCredentialError") {
          expect(replayed.dpopFailureReason).toBe("replay");
        }
      }).pipe(
        Effect.provide(layerEnvironmentAuth({ desktopBootstrapToken: "desktop-bootstrap-token" })),
      ),
    );

    it.effect(
      "rolls back grant revocation on binding cleanup failure and retries already-revoked cleanup",
      () =>
        Effect.gen(function* () {
          const serverAuth = yield* EnvironmentAuth.EnvironmentAuth;
          const sql = yield* SqlClient.SqlClient;
          const thumbprint = `thumbprint-${"b".repeat(24)}`;

          // Legitimate caller revoking an unknown pairing link still returns false cleanly.
          expect(yield* serverAuth.revokePairingLink("non-existent-link-id")).toBe(false);

          const issued = yield* serverAuth.createPairingLink({
            scopes: AuthStandardClientScopes,
            subject: "nabla-connect-peer:auto",
            label: "Binding Cleanup Test",
            connectDeviceThumbprint: thumbprint,
          });
          expect(yield* serverAuth.hasConnectDeviceBindings(thumbprint)).toBe(true);

          // Fail DELETE on the binding; neither half of the revocation may commit.
          yield* sql`
            CREATE TRIGGER fail_connect_grant_binding_delete
            BEFORE DELETE ON nabla_connect_grant_bindings
            BEGIN
              SELECT RAISE(ABORT, 'simulated grant binding delete failure');
            END
          `;

          const firstAttempt = yield* Effect.flip(serverAuth.revokePairingLink(issued.id));
          expect(firstAttempt._tag).toBe("ServerAuthPairingLinkRevocationError");
          expect((yield* serverAuth.listPairingLinks()).map((link) => link.id)).toEqual([
            issued.id,
          ]);
          expect(yield* serverAuth.hasConnectDeviceBindings(thumbprint)).toBe(true);

          yield* sql`DROP TRIGGER fail_connect_grant_binding_delete`;
          expect(yield* serverAuth.revokePairingLink(issued.id)).toBe(true);
          expect(yield* serverAuth.listPairingLinks()).toEqual([]);
          expect(yield* serverAuth.hasConnectDeviceBindings(thumbprint)).toBe(false);

          // Simulate a leftover binding from a revocation committed before atomic cleanup existed.
          yield* sql`
            INSERT INTO nabla_connect_grant_bindings (grant_id, device_thumbprint, created_at)
            VALUES (${issued.id}, ${thumbprint}, 0)
          `;
          expect(yield* serverAuth.revokePairingLink(issued.id)).toBe(false);
          expect(yield* serverAuth.hasConnectDeviceBindings(thumbprint)).toBe(false);
        }).pipe(Effect.provide(layerEnvironmentAuth())),
    );

    it.effect(
      "keeps consumed grant bindings and removes revoked ones across independent SQLite connections",
      () =>
        Effect.gen(function* () {
          const fs = yield* FileSystem.FileSystem;
          const path = yield* Path.Path;
          const dir = yield* fs.makeTempDirectoryScoped({ prefix: "pairing-revoke-consume-" });
          const dbPath = path.join(dir, "auth.sqlite");
          const first = yield* Layer.build(Layer.fresh(layerEnvironmentAuth(undefined, dbPath)));
          const second = yield* Layer.build(Layer.fresh(layerEnvironmentAuth(undefined, dbPath)));
          const consumer = Context.get(first, EnvironmentAuth.EnvironmentAuth);
          const revoker = Context.get(second, EnvironmentAuth.EnvironmentAuth);

          for (const order of ["consume-first", "revoke-first", "concurrent"] as const) {
            const thumbprint = `thumbprint-${order}-${"x".repeat(24)}`;
            const issued = yield* consumer.createPairingLink({
              scopes: mcpClientScopes("auto"),
              subject: "nabla-connect-peer:auto",
              connectDeviceThumbprint: thumbprint,
            });
            const consume = consumer
              .consumeMcpApprovalCodeWithBinding(issued.credential, "auto", { peerLink: true })
              .pipe(Effect.result);
            const revoke = revoker.revokePairingLink(issued.id);
            const [consumed, revoked] =
              order === "consume-first"
                ? yield* Effect.all([consume, revoke], { concurrency: 1 })
                : order === "revoke-first"
                  ? yield* Effect.all([revoke, consume], { concurrency: 1 }).pipe(
                      Effect.map(([r, c]) => [c, r] as const),
                    )
                  : yield* Effect.all([consume, revoke], { concurrency: "unbounded" });

            expect(consumed._tag === "Success").toBe(!revoked);
            if (order === "consume-first") expect(revoked).toBe(false);
            if (order === "revoke-first") expect(revoked).toBe(true);
            if (consumed._tag === "Success") {
              expect(consumed.success.connectDeviceThumbprint).toBe(thumbprint);
            }
            expect(yield* revoker.hasConnectDeviceBindings(thumbprint)).toBe(!revoked);
            expect(yield* revoker.revokePairingLink(issued.id)).toBe(false);
            expect(yield* consumer.hasConnectDeviceBindings(thumbprint)).toBe(!revoked);
          }
        }),
    );
  },
);

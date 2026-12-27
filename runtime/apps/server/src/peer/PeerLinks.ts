import {
  AuthMcpClientAccess,
  AuthMcpRegistrationError,
  AuthMcpTokenError,
  EnvironmentHttpApi,
  EnvironmentId,
  type ExecutionEnvironmentCapabilities,
  MCP_PEER_LINK_SOFTWARE_ID,
  type PeerLink,
  type PeerLinkCreateInput,
  PeerLinkError,
  type PeerLinkSummary,
} from "@nabla-engine/contracts";
import * as NodeSqliteClient from "@nabla-engine/shared/nodeSqliteClient";
import * as Cause from "effect/Cause";
import * as Context from "effect/Context";
import * as Digest from "effect/crypto/Digest";
import * as SecureRandom from "effect/crypto/SecureRandom";
import * as DateTime from "effect/DateTime";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Base64Url from "effect/encoding/Base64Url";
import * as Hex from "effect/encoding/Hex";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Predicate from "effect/Predicate";
import * as Redacted from "effect/Redacted";
import * as Result from "effect/Result";
import * as Schedule from "effect/Schedule";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";
import * as SqlClient from "effect/sql/SqlClient";
import * as FetchHttpClient from "effect/http/FetchHttpClient";
import * as HttpClient from "effect/http/HttpClient";
import * as HttpClientError from "effect/http/HttpClientError";
import * as HttpServer from "effect/http/HttpServer";
import * as HttpApi from "effect/http-api/HttpApi";
import * as HttpApiClient from "effect/http-api/HttpApiClient";
import { isLocalLoopbackHost, isTailnetHost } from "@nabla-engine/shared/hostClassification";

import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as ServerConfig from "../config.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as ServerSettings from "../serverSettings.ts";

const PeerHttpApi = HttpApi.make(EnvironmentHttpApi.identifier)
  .add(EnvironmentHttpApi.groups.metadata)
  .add(EnvironmentHttpApi.groups.mcpOAuth)
  .annotateMerge(EnvironmentHttpApi.annotations);

/** The redirect registered for a link. Nothing ever listens there: the code comes back in the response. */
const LINK_REDIRECT_URI = "http://127.0.0.1/nabla-engine-peer-link";
/**
 * How long a peer's descriptor or MCP handshake may take before a route counts
 * as unreachable. A tailnet or relayed route to a machine that is waking up takes longer.
 */
export const probeTimeout = (origin: string) =>
  isLocalLoopbackHost(new URL(origin).hostname) ? Duration.seconds(3) : Duration.seconds(10);
/** How long a listing waits on a link's addresses; a real call still gives a waking peer `probeTimeout`. */
const LIST_PROBE_TIMEOUT = Duration.seconds(3);

/** Node's TLS verification code in a failed request's cause chain, if any. */
export const certificateErrorCode = (error: unknown) => {
  let current = error;
  for (let depth = 0; depth < 6 && Predicate.isObject(current); depth++) {
    if (
      Predicate.hasProperty(current, "code") &&
      typeof current.code === "string" &&
      /CERT|SELF_SIGNED|UNABLE_TO_(GET|VERIFY)|INVALID_(CA|PURPOSE)|PATH_LENGTH_EXCEEDED|HOSTNAME_MISMATCH/.test(
        current.code,
      )
    )
      return current.code;
    current = Predicate.hasProperty(current, "cause") ? current.cause : undefined;
  }
  return undefined;
};

/** A usable link: where to reach the peer and the token to send there. */
export interface ResolvedPeerLink {
  readonly link: PeerLink;
  /** The first address that answered as this peer. */
  readonly url: string;
  readonly token: string;
}

export const LINKED_ENVIRONMENTS_OFF =
  "Linked environments is off on this machine. Turn it on in Settings → Labs.";

export interface PeerLinkOptions {
  readonly bypassEnabledCheck?: boolean;
  /**
   * Runs inside the per-peer lock after the new link row has been written and before any
   * superseded secret is removed. If this effect fails or is interrupted, the exact prior link
   * row (if any) is restored (or the newly inserted row is deleted), the prior secret is kept
   * intact, and the newly stored secret is removed (or queued for deferred cleanup).
   */
  readonly beforeFinalize?: (link: PeerLink) => Effect.Effect<void, PeerLinkError>;
}

/**
 * Links from this environment to others. Linking signs this environment in to
 * the peer's `/mcp` as an outside agent with a pairing code from the peer, the
 * same MCP OAuth flow an outside agent uses, without a browser. The peer's
 * session token is kept in the server secret store; the table keeps the rest.
 */
export class PeerLinks extends Context.Service<
  PeerLinks,
  {
    /** Whether the Linked environments beta (Settings → Labs) is on here. */
    readonly enabled: Effect.Effect<boolean>;
    readonly link: (
      input: PeerLinkCreateInput,
      options?: PeerLinkOptions,
    ) => Effect.Effect<PeerLink, PeerLinkError>;
    readonly list: Effect.Effect<ReadonlyArray<PeerLinkSummary>, PeerLinkError>;
    /** The stored link, without asking the peer whether it answers. */
    readonly get: (
      environmentId: EnvironmentId,
    ) => Effect.Effect<Option.Option<PeerLink>, PeerLinkError>;
    /** Forgets the link here. The peer still lists the session until it is revoked there. */
    readonly unlink: (environmentId: EnvironmentId) => Effect.Effect<boolean, PeerLinkError>;
    /** An address that answers as the linked peer, with its token, ready to call. */
    readonly resolve: (
      environmentId: EnvironmentId,
    ) => Effect.Effect<ResolvedPeerLink, PeerLinkError>;
    /** Records the outcome of a call, so listing shows whether the peer answered last time. */
    readonly recordOutcome: (
      environmentId: EnvironmentId,
      outcome: { readonly error: string | null },
    ) => Effect.Effect<void>;
  }
>()("@nabla-engine/server/peer/PeerLinks") {}

interface PeerLinkRow {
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
}

const decodeUrls = Schema.decodeUnknownEffect(Schema.fromJsonString(Schema.Array(Schema.String)));
const encodeUrls = Schema.encodeEffect(Schema.fromJsonString(Schema.Array(Schema.String)));
const decodeAccess = Schema.decodeUnknownEffect(AuthMcpClientAccess);

/** Fails with a fixed storage error that keeps its cause; the log gets the details. */
const failStorage = (cause: unknown) =>
  Effect.logWarning("Peer link storage failed", cause).pipe(
    Effect.andThen(
      Effect.fail(
        new PeerLinkError({
          reason: "storage",
          message:
            "Linked environments could not be read or saved here. The server log has details.",
          cause,
        }),
      ),
    ),
  );

/**
 * The base URL a peer is reached at, normalised to its origin. The pairing
 * code and then the link's token travel to it, so plain http is accepted only
 * where the network already encrypts: this machine, or a Tailscale address.
 */
const peerOrigin = (url: string) => {
  const parsed = URL.parse(url);
  if (parsed === null || (parsed.protocol !== "https:" && parsed.protocol !== "http:")) {
    return Effect.fail(
      new PeerLinkError({
        reason: "unreachable",
        message: `${url} is not an http or https address.`,
      }),
    );
  }
  if (
    parsed.protocol === "http:" &&
    !isLocalLoopbackHost(parsed.hostname) &&
    !isTailnetHost(parsed.hostname)
  ) {
    return Effect.fail(
      new PeerLinkError({
        reason: "unreachable",
        message: `${url} is plain http, which would send the link's credentials unencrypted. Use its https address, or its Tailscale address.`,
      }),
    );
  }
  return Effect.succeed(parsed.origin);
};

/** The system error under a failed connection, such as ECONNREFUSED or ENOTFOUND. */
const connectionCode = (cause: unknown) =>
  [cause, Predicate.hasProperty(cause, "cause") ? cause.cause : undefined]
    .map((error) => (Predicate.hasProperty(error, "code") ? error.code : undefined))
    .find(Predicate.isString);

/** Why `origin` did not answer as Nabla, short enough for a toast. Never echoes a body. */
const probeFailure = (
  origin: string,
  error: HttpClientError.HttpClientError | Schema.SchemaError | Cause.TimeoutError,
  timeout: Duration.Duration,
) => {
  const unreachable = (message: string) => new PeerLinkError({ reason: "unreachable", message });
  const certificate = certificateErrorCode(error);
  if (certificate !== undefined) {
    return unreachable(`${origin} presented a certificate this machine rejected (${certificate}).`);
  }
  if (Cause.isTimeoutError(error)) {
    return unreachable(`${origin} did not answer within ${Duration.toSeconds(timeout)} seconds.`);
  }
  if (HttpClientError.isHttpClientError(error) && error.reason._tag === "TransportError") {
    const code = connectionCode(error.reason.cause);
    return unreachable(
      code === undefined ? `${origin} did not answer.` : `${origin} did not answer (${code}).`,
    );
  }
  return new PeerLinkError({
    reason: "not_a_engine_environment",
    message: `${origin} answered, but not as a Nabla environment this version understands.`,
  });
};

/** Whether a host is this machine's own loopback. Tests serve their peers there, so they narrow it. */
export const LoopbackHost = Context.Reference<(host: string) => boolean>(
  "@nabla-engine/server/peer/PeerLinks/LoopbackHost",
  { defaultValue: () => isLocalLoopbackHost },
);

/**
 * This server's own listening port on loopback. When unset, `PeerLinks` reads it from
 * `HttpServer` or `ServerConfig`. A loopback peer on a distinct port (e.g. a local Nabla Connect
 * proxy) is allowed when its descriptor matches `expectedEnvironmentId` and differs from `self`.
 */
export const OwnLoopbackPort = Context.Reference<number | undefined>(
  "@nabla-engine/server/peer/PeerLinks/OwnLoopbackPort",
  { defaultValue: () => undefined },
);

const originPort = (url: URL): number =>
  url.port !== "" ? Number(url.port) : url.protocol === "https:" ? 443 : 80;

const isValidTcpPort = (port: number | undefined): port is number =>
  typeof port === "number" && Number.isInteger(port) && port >= 1 && port <= 65535;

/** Whether a peer holds a linked agent to its limits and keeps its work within its link. */
const linkLimitsHold = (peer: { readonly capabilities: ExecutionEnvironmentCapabilities }) =>
  peer.capabilities.mcpModeLimitHeader === true && peer.capabilities.linkFence === true;

const make = Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  const secrets = yield* ServerSecretStore.ServerSecretStore;
  const random = yield* SecureRandom.SecureRandom;
  const digest = yield* Digest.Digest;
  const httpClient = yield* HttpClient.HttpClient;
  const environment = yield* ServerEnvironment.ServerEnvironment;
  const serverSettings = yield* ServerSettings.ServerSettingsService;
  const isOwnLoopback = yield* LoopbackHost;
  const ownLoopbackPortOverride = yield* OwnLoopbackPort;
  const httpServer = yield* Effect.serviceOption(HttpServer.HttpServer);
  const serverConfig = yield* Effect.serviceOption(ServerConfig.ServerConfig);
  const ownListeningPort = (): number | undefined => {
    if (isValidTcpPort(ownLoopbackPortOverride)) return ownLoopbackPortOverride;
    if (
      Option.isSome(httpServer) &&
      httpServer.value.address._tag !== "UnixPathAddress" &&
      isValidTcpPort(httpServer.value.address.port)
    ) {
      return httpServer.value.address.port;
    }
    if (Option.isSome(serverConfig) && isValidTcpPort(serverConfig.value.port)) {
      return serverConfig.value.port;
    }
    return undefined;
  };
  const isSameMachineLoopback = (origin: string, ownPort: number | undefined): boolean => {
    const parsedOrigin = new URL(origin);
    return (
      isOwnLoopback(parsedOrigin.hostname) &&
      (ownPort === undefined || originPort(parsedOrigin) === ownPort)
    );
  };
  // Serialize link/unlink persistence per peer environment so concurrent updates never interleave
  // read -> store-secret -> upsert and orphan intermediate secrets.
  const peerLocks = new Map<EnvironmentId, Semaphore.Semaphore>();
  const peerLockMapGuard = yield* Semaphore.make(1);
  const withPeerLock = <A, E, R>(
    environmentId: EnvironmentId,
    effect: Effect.Effect<A, E, R>,
  ): Effect.Effect<A, E, R> =>
    peerLockMapGuard
      .withPermits(1)(
        Effect.gen(function* () {
          let lock = peerLocks.get(environmentId);
          if (lock === undefined) {
            lock = yield* Semaphore.make(1);
            peerLocks.set(environmentId, lock);
          }
          return lock;
        }),
      )
      .pipe(Effect.flatMap((lock) => lock.withPermits(1)(effect)));
  const enabled = serverSettings.getSettings.pipe(
    Effect.map((settings) => settings.linkedEnvironmentsEnabled),
    Effect.orElseSucceed(() => false),
  );

  /** A fresh name for one link's token; the row records it. */
  const newSecretName = random.randomBytes(16).pipe(
    Effect.map((bytes) => `peer-link-${Hex.encode(bytes)}`),
    Effect.orDie,
  );

  // Track secrets currently being written, committed, or finalized by an active `link` call so a
  // concurrent sweep never deletes an in-flight new secret or a previous secret that might still
  // be restored if `beforeFinalize` fails.
  const inFlightSecrets = new Set<string>();
  const drainLock = yield* Semaphore.make(1);
  let pendingTableReady = false;

  const ensurePendingDeletionsTable = Effect.suspend(() =>
    pendingTableReady
      ? Effect.void
      : sql`
          CREATE TABLE IF NOT EXISTS peer_link_pending_secret_deletions (
            secret_name TEXT PRIMARY KEY,
            environment_id TEXT,
            queued_at TEXT NOT NULL
          )
        `.pipe(
          Effect.tap(() =>
            Effect.sync(() => {
              pendingTableReady = true;
            }),
          ),
        ),
  );

  const clearPendingSecretDeletion = Effect.fn("PeerLinks.clearPendingSecretDeletion")(
    function* (secretName: string) {
      yield* ensurePendingDeletionsTable;
      yield* sql`
        DELETE FROM peer_link_pending_secret_deletions
        WHERE secret_name = ${secretName}
      `;
    },
    Effect.ignoreCause({ log: true }),
  );

  /**
   * Attempts to remove a secret that is ALREADY durably recorded in
   * `peer_link_pending_secret_deletions`, clearing its queue row ONLY once `secrets.remove`
   * succeeds. On failure the durable queue row stays intact for subsequent sweeps / restarts.
   */
  const removeQueuedSecret = Effect.fn("PeerLinks.removeQueuedSecret")(function* (
    secretName: string,
  ) {
    const removed = yield* secrets.remove(secretName).pipe(
      Effect.as(true),
      Effect.catch((cause) =>
        Effect.logWarning("Failed to remove unreferenced peer link secret; queued for retry.", {
          secretName,
          cause,
        }).pipe(Effect.as(false)),
      ),
    );
    if (removed) {
      yield* clearPendingSecretDeletion(secretName);
    }
  });

  const flushPendingSecretDeletions = (): Effect.Effect<void> =>
    drainLock.withPermits(1)(
      Effect.gen(function* () {
        yield* ensurePendingDeletionsTable;

        // Clean up stale queue entries whose secret is currently active in `peer_environment_links`
        // (for instance, if the process crashed right after DB upsert commit before deleting the
        // pre-write intent row), while never touching any secret currently in flight.
        const staleActive = yield* sql<{ readonly secret_name: string }>`
          SELECT secret_name
          FROM peer_link_pending_secret_deletions
          WHERE secret_name IN (SELECT secret_name FROM peer_environment_links)
        `.pipe(NodeSqliteClient.readOnly);
        for (const row of staleActive) {
          if (inFlightSecrets.has(row.secret_name)) continue;
          yield* sql`
            DELETE FROM peer_link_pending_secret_deletions
            WHERE secret_name = ${row.secret_name}
              AND secret_name IN (SELECT secret_name FROM peer_environment_links)
          `;
        }

        // Select ONLY pending rows not referenced in `peer_environment_links` and not in flight.
        const candidates = yield* sql<{ readonly secret_name: string }>`
          SELECT secret_name
          FROM peer_link_pending_secret_deletions
          WHERE secret_name NOT IN (SELECT secret_name FROM peer_environment_links)
        `.pipe(NodeSqliteClient.readOnly);
        for (const row of candidates) {
          if (inFlightSecrets.has(row.secret_name)) continue;
          const stillReferenced = yield* sql<{ readonly found: number }>`
            SELECT 1 AS found
            FROM peer_environment_links
            WHERE secret_name = ${row.secret_name}
            LIMIT 1
          `.pipe(NodeSqliteClient.readOnly);
          if (stillReferenced.length > 0 || inFlightSecrets.has(row.secret_name)) continue;

          const removed = yield* secrets.remove(row.secret_name).pipe(
            Effect.as(true),
            Effect.catch((cause) =>
              Effect.logWarning("Deferred peer link secret removal failed; will retry.", {
                secretName: row.secret_name,
                cause,
              }).pipe(Effect.as(false)),
            ),
          );
          if (removed) {
            yield* clearPendingSecretDeletion(row.secret_name);
          }
        }
      }).pipe(Effect.ignoreCause({ log: true })),
    );

  const restorePreviousRowAndUnqueue = Effect.fn("PeerLinks.restorePreviousRowAndUnqueue")(
    function* (
      environmentId: EnvironmentId,
      writtenSecretName: string,
      previous: Option.Option<PeerLinkRow>,
    ) {
      return yield* sql.withTransaction(
        Effect.gen(function* () {
          if (Option.isSome(previous)) {
            const prev = previous.value;
            const restored = yield* sql<{ readonly secret_name: string }>`
              UPDATE peer_environment_links
              SET
                secret_name = ${prev.secret_name},
                label = ${prev.label},
                urls_json = ${prev.urls_json},
                access = ${prev.access},
                linked_at = ${prev.linked_at},
                expires_at = ${prev.expires_at},
                last_reached_at = ${prev.last_reached_at},
                last_error = ${prev.last_error},
                fenced = ${prev.fenced}
              WHERE environment_id = ${environmentId}
                AND secret_name = ${writtenSecretName}
              RETURNING secret_name
            `;
            if (restored.length > 0 && prev.secret_name !== writtenSecretName) {
              // The restored prior secret is active again; remove it from the pending deletion
              // queue in the same transaction while keeping `writtenSecretName` durably queued.
              yield* sql`
                DELETE FROM peer_link_pending_secret_deletions
                WHERE secret_name = ${prev.secret_name}
              `;
            }
            return restored.length > 0;
          }
          const deleted = yield* sql<{ readonly secret_name: string }>`
            DELETE FROM peer_environment_links
            WHERE environment_id = ${environmentId}
              AND secret_name = ${writtenSecretName}
            RETURNING secret_name
          `;
          return deleted.length > 0;
        }),
      );
    },
  );

  // Prepare the pending-deletion queue and sweep any orphaned secrets left before restart.
  yield* ensurePendingDeletionsTable.pipe(
    Effect.andThen(flushPendingSecretDeletions()),
    Effect.ignoreCause({ log: true }),
  );

  // Only the origin `peerOrigin` checked may receive a pairing code or token:
  // a redirect could forward them anywhere, including plain http.
  const peerHttpClient = HttpClient.transform(httpClient, (response) =>
    Effect.provideService(response, FetchHttpClient.RequestInit, { redirect: "manual" }),
  );

  const clientFor = (origin: string) =>
    HttpApiClient.make(PeerHttpApi, { baseUrl: origin }).pipe(
      Effect.provideService(HttpClient.HttpClient, peerHttpClient),
    );

  /** The environment answering at `origin`, or why nothing there answers as Nabla. */
  const probe = (origin: string) => {
    const timeout = probeTimeout(origin);
    return clientFor(origin).pipe(
      Effect.flatMap((client) => client.metadata.descriptor()),
      // A brief network drop must not list a live peer as down; the timeout still bounds both tries.
      Effect.retry({
        times: 1,
        schedule: Schedule.spaced("1 second"),
        while: (error) => certificateErrorCode(error) === undefined,
      }),
      Effect.timeout(timeout),
      // No cause: a decode error can carry the response body to the client.
      Effect.mapError((error) => probeFailure(origin, error, timeout)),
    );
  };

  /** Whether `url` answers as `environmentId`, counting any failure as no. */
  const answersAs = Effect.fn("PeerLinks.answersAs")(function* (
    url: string,
    environmentId: EnvironmentId,
  ) {
    const found = yield* probe(url).pipe(Effect.option);
    return Option.filter(found, (peer) => peer.environmentId === environmentId);
  });

  const toLink = Effect.fn("PeerLinks.toLink")(function* (row: PeerLinkRow) {
    return {
      environmentId: EnvironmentId.make(row.environment_id),
      label: row.label,
      urls: yield* decodeUrls(row.urls_json),
      access: yield* decodeAccess(row.access),
      linkedAt: DateTime.makeUnsafe(row.linked_at),
      // Its token predates link fencing, so the peer would not fence its work:
      // like an expired link, only a new pairing code brings it back.
      expiresAt: DateTime.makeUnsafe(row.fenced === 1 ? row.expires_at : row.linked_at),
      lastReachedAt: row.last_reached_at === null ? null : DateTime.makeUnsafe(row.last_reached_at),
      lastError: row.last_error,
    } satisfies PeerLink;
  }, Effect.catch(failStorage));

  const readRows = sql<PeerLinkRow>`
    SELECT * FROM peer_environment_links ORDER BY label, environment_id
  `.pipe(NodeSqliteClient.readOnly, Effect.catch(failStorage));

  const readRow = (environmentId: EnvironmentId) =>
    sql<PeerLinkRow>`
      SELECT * FROM peer_environment_links WHERE environment_id = ${environmentId}
    `.pipe(
      NodeSqliteClient.readOnly,
      Effect.catch(failStorage),
      Effect.map((rows) => Option.fromNullishOr(rows[0])),
    );

  /** Signs in to the peer's `/mcp` with a pairing code: register, decide, exchange. */
  const signIn = Effect.fn("PeerLinks.signIn")(
    function* (origin: string, input: PeerLinkCreateInput, clientName: string) {
      const client = yield* clientFor(origin);
      // Only the peer's own refusals are rejections. A dropped connection or
      // an answer this version cannot read is classified below.
      const registered = yield* client.mcpOAuth
        .register({
          payload: {
            client_name: clientName,
            redirect_uris: [LINK_REDIRECT_URI],
            software_id: MCP_PEER_LINK_SOFTWARE_ID,
          },
        })
        .pipe(
          // A plain Schema.Error has no tag to catch by.
          Effect.catchIf(Schema.is(AuthMcpRegistrationError), (error) =>
            Effect.fail(
              new PeerLinkError({
                reason: "pairing_rejected",
                message: `The peer refused to register this environment: ${error.message}`,
              }),
            ),
          ),
        );
      const verifier = Base64Url.encode(yield* random.randomBytes(32));
      const challenge = Base64Url.encode(
        yield* digest.digest(Digest.sha256, new TextEncoder().encode(verifier)).pipe(Effect.orDie),
      );
      const state = Base64Url.encode(yield* random.randomBytes(16));
      const resource = `${origin}/mcp`;
      const decided = yield* client.mcpOAuth
        .decision({
          headers: {},
          payload: {
            authorization: {
              response_type: "code",
              client_id: registered.client_id,
              redirect_uri: LINK_REDIRECT_URI,
              code_challenge: challenge,
              code_challenge_method: "S256",
              state: Redacted.make(state),
              resource,
            },
            decision: { _tag: "pairing-code", access: input.access, code: input.pairingCode },
          },
        })
        .pipe(
          Effect.catchTags({
            AuthMcpApprovalError: (error) =>
              Effect.fail(
                new PeerLinkError({ reason: "pairing_rejected", message: error.message }),
              ),
          }),
        );
      const redirect = URL.parse(decided.redirectTo);
      if (redirect === null) {
        return yield* new PeerLinkError({
          reason: "incompatible",
          message: `${origin} answered the sign-in with an address this version cannot read. Update both environments.`,
        });
      }
      const code = redirect.searchParams.get("code");
      if (code === null || redirect.searchParams.get("state") !== state) {
        return yield* new PeerLinkError({
          reason: "pairing_rejected",
          message:
            redirect.searchParams.get("error_description") ??
            "The peer did not approve the link. Check the pairing code and try again.",
        });
      }
      return yield* client.mcpOAuth
        .token({
          payload: {
            grant_type: "authorization_code",
            code: Redacted.make(code),
            redirect_uri: LINK_REDIRECT_URI,
            client_id: registered.client_id,
            code_verifier: Redacted.make(verifier),
            resource,
          },
        })
        .pipe(
          Effect.catchIf(Schema.is(AuthMcpTokenError), (error) =>
            Effect.fail(
              new PeerLinkError({
                reason: "pairing_rejected",
                message: `The peer refused the sign-in: ${error.message}`,
              }),
            ),
          ),
        );
    },
    (effect, origin) =>
      effect.pipe(
        // Endpoint errors are mapped above; what is left is the transport or an
        // answer this version cannot decode.
        Effect.catchTags({
          SchemaError: (cause) =>
            Effect.fail(
              new PeerLinkError({
                reason: "incompatible",
                message: `${origin} answered in a shape this version does not understand. Update both environments.`,
                cause,
              }),
            ),
          HttpClientError: (cause) =>
            Effect.fail(
              new PeerLinkError({
                reason: "unreachable",
                message: `${origin} stopped answering while linking.`,
                cause,
              }),
            ),
        }),
      ),
  );

  /**
   * The addresses that answer as `environmentId`, in the order given, with
   * what the first one answered. Addresses this environment would not send
   * credentials to are skipped; when none answers as it, the failure says why
   * for each.
   */
  const answeringAs = Effect.fn("PeerLinks.answeringAs")(function* (
    urls: ReadonlyArray<string>,
    environmentId: EnvironmentId,
    name: string,
  ) {
    const self = yield* environment.getDescriptor;
    const ownPort = ownListeningPort();
    const checked = yield* Effect.forEach(
      urls,
      (url) =>
        Effect.gen(function* () {
          const origin = yield* peerOrigin(url);
          // A loopback origin on this server's own listening port is always this machine.
          // A distinct loopback port (such as a Nabla Connect local proxy) is allowed only
          // when it probes as `expectedEnvironmentId` and not as this machine itself.
          if (isSameMachineLoopback(origin, ownPort)) {
            return yield* new PeerLinkError({
              reason: "unreachable",
              message: `${origin} is this machine, not ${name}.`,
            });
          }
          const descriptor = yield* probe(origin);
          if (descriptor.environmentId === self.environmentId) {
            return yield* new PeerLinkError({
              reason: "unreachable",
              message: `${origin} is this machine, not ${name}.`,
            });
          }
          if (descriptor.environmentId !== environmentId) {
            return yield* new PeerLinkError({
              reason: "unreachable",
              message: `${origin} answered as another environment, ${descriptor.label}.`,
            });
          }
          return { origin, descriptor };
        }).pipe(Effect.result),
      { concurrency: "unbounded" },
    );
    const matching = checked.flatMap((result) =>
      Result.isSuccess(result) ? [result.success] : [],
    );
    const first = matching[0];
    if (first === undefined) {
      const reasons = checked.flatMap((result) =>
        Result.isFailure(result) ? [result.failure.message] : [],
      );
      return yield* new PeerLinkError({
        reason: "unreachable",
        message: `This environment could not reach ${name}: ${reasons.join(" ")}`,
      });
    }
    // Each address is kept once, even when two spellings share an origin.
    const origins = [...new Set(matching.map((found) => found.origin))];
    return { primary: first.origin, peer: first.descriptor, origins };
  });

  /** The peer at `url`, with every address checked for credentials and same-port loopback first. */
  const answeringAt = Effect.fn("PeerLinks.answeringAt")(function* (urls: ReadonlyArray<string>) {
    const ownPort = ownListeningPort();
    const origins = yield* Effect.forEach(urls, (url) =>
      Effect.gen(function* () {
        const origin = yield* peerOrigin(url);
        if (isSameMachineLoopback(origin, ownPort)) {
          return yield* new PeerLinkError({
            reason: "self",
            message: "That address is this environment.",
          });
        }
        return origin;
      }),
    );
    const primary = origins[0]!;
    return { primary, peer: yield* probe(primary), origins };
  });

  const link: PeerLinks["Service"]["link"] = Effect.fn("PeerLinks.link")(
    function* (input, options) {
      if (options?.bypassEnabledCheck !== true && !(yield* enabled)) {
        return yield* new PeerLinkError({ reason: "disabled", message: LINKED_ENVIRONMENTS_OFF });
      }
      const self = yield* environment.getDescriptor;
      if (input.expectedEnvironmentId === self.environmentId) {
        return yield* new PeerLinkError({
          reason: "self",
          message: "That address is this environment.",
        });
      }
      const urls = [input.url, ...(input.alternateUrls ?? [])];
      // The user picked a machine: link through the addresses that answer as
      // it, so one that now answers as another never receives the pairing code.
      const { primary, peer, origins } =
        input.expectedEnvironmentId === undefined
          ? yield* answeringAt(urls)
          : yield* answeringAs(
              urls,
              input.expectedEnvironmentId,
              input.expectedLabel ?? input.expectedEnvironmentId,
            );
      // Anything can answer as a linked machine, so an address alone renews its
      // link only where the link already reaches it, and never moves it.
      if (input.expectedEnvironmentId === undefined) {
        const row = yield* readRow(peer.environmentId);
        const existing = Option.isSome(row) ? yield* toLink(row.value) : undefined;
        if (
          existing !== undefined &&
          DateTime.isGreaterThan(existing.expiresAt, yield* DateTime.now) &&
          !existing.urls.includes(primary)
        ) {
          return yield* new PeerLinkError({
            reason: "pairing_rejected",
            message: `${primary} answers as ${existing.label}, which is already linked at another address. If ${existing.label} moved, forget that link first.`,
          });
        }
      }
      if (peer.environmentId === self.environmentId) {
        return yield* new PeerLinkError({
          reason: "self",
          message: "That address is this environment.",
        });
      }
      if (!linkLimitsHold(peer)) {
        return yield* new PeerLinkError({
          reason: "incompatible",
          message: `${peer.label} runs a Nabla version that cannot keep a linked agent's limits. Update it, then link again.`,
        });
      }
      const issued = yield* signIn(primary, input, `Nabla · ${self.label}`);
      const now = yield* DateTime.now;
      const linked: PeerLink = {
        environmentId: peer.environmentId,
        label: peer.label,
        urls: origins,
        access: input.access,
        linkedAt: now,
        expiresAt: DateTime.add(now, { seconds: issued.expires_in }),
        lastReachedAt: now,
        lastError: null,
      };
      // Serialize secret storage, transactional DB upsert, optional `beforeFinalize` hook,
      // and superseded-secret removal per peer so concurrent operations never interleave
      // and failures atomically restore the prior row & secret with zero orphaned credentials.
      yield* withPeerLock(
        peer.environmentId,
        Effect.uninterruptibleMask((restore) =>
          Effect.gen(function* () {
            yield* flushPendingSecretDeletions();
            yield* ensurePendingDeletionsTable.pipe(Effect.catch(failStorage));
            const secretName = yield* newSecretName;
            let previousSecretName: string | undefined;
            inFlightSecrets.add(secretName);
            return yield* Effect.gen(function* () {
              // 1. Durably register pre-write intent BEFORE creating any secret file on disk.
              //    If this INSERT fails, fail immediately before writing any secret bytes so no
              //    untracked file can ever exist on disk.
              const preWriteQueuedAt = DateTime.formatIso(yield* DateTime.now);
              yield* sql`
                INSERT OR IGNORE INTO peer_link_pending_secret_deletions (
                  secret_name, environment_id, queued_at
                ) VALUES (${secretName}, ${peer.environmentId}, ${preWriteQueuedAt})
              `.pipe(Effect.catch(failStorage));

              // 2. Persist the new token secret to disk. If the process crashes immediately after
              //    this write (before DB upsert), `secretName` is already durably recorded in
              //    `peer_link_pending_secret_deletions` and will be swept on restart.
              const setExit = yield* Effect.exit(
                restore(
                  secrets
                    .set(secretName, new TextEncoder().encode(issued.access_token))
                    .pipe(Effect.catch(failStorage)),
                ),
              );
              if (Exit.isFailure(setExit)) {
                yield* removeQueuedSecret(secretName);
                return yield* Effect.failCause(setExit.cause);
              }

              // 3. Upsert `peer_environment_links` AND enqueue any superseded `previousSecretName`
              //    inside the SAME SQLite transaction (zero crash gap between row swap and queue).
              const upsertExit = yield* Effect.exit(
                sql
                  .withTransaction(
                    Effect.gen(function* () {
                      const urlsJson = yield* encodeUrls(origins).pipe(Effect.catch(failStorage));
                      const previous = yield* readRow(peer.environmentId);
                      if (Option.isSome(previous) && previous.value.secret_name !== secretName) {
                        // Protect the previous secret from concurrent in-process sweeps while
                        // `beforeFinalize` might still fail and restore it.
                        previousSecretName = previous.value.secret_name;
                        inFlightSecrets.add(previousSecretName);
                      }
                      yield* sql`
                        INSERT INTO peer_environment_links (
                          environment_id, secret_name, label, urls_json, access, linked_at, expires_at,
                          last_reached_at, last_error, fenced
                        ) VALUES (
                          ${linked.environmentId}, ${secretName}, ${linked.label}, ${urlsJson}, ${linked.access},
                          ${DateTime.formatIso(linked.linkedAt)}, ${DateTime.formatIso(linked.expiresAt)},
                          ${DateTime.formatIso(now)}, NULL, 1
                        )
                        ON CONFLICT (environment_id) DO UPDATE SET
                          secret_name = excluded.secret_name,
                          fenced = excluded.fenced,
                          label = excluded.label,
                          urls_json = excluded.urls_json,
                          access = excluded.access,
                          linked_at = excluded.linked_at,
                          expires_at = excluded.expires_at,
                          last_reached_at = excluded.last_reached_at,
                          last_error = NULL
                      `.pipe(Effect.catch(failStorage));
                      if (Option.isSome(previous) && previous.value.secret_name !== secretName) {
                        yield* sql`
                          INSERT OR IGNORE INTO peer_link_pending_secret_deletions (
                            secret_name, environment_id, queued_at
                          ) VALUES (${previous.value.secret_name}, ${peer.environmentId}, ${DateTime.formatIso(now)})
                        `.pipe(Effect.catch(failStorage));
                      }
                      return previous;
                    }),
                  )
                  .pipe(Effect.catchIf((error) => error._tag !== "PeerLinkError", failStorage)),
              );
              if (Exit.isFailure(upsertExit)) {
                yield* removeQueuedSecret(secretName);
                return yield* Effect.failCause(upsertExit.cause);
              }
              const previous = upsertExit.value;

              // 4. Optional `beforeFinalize` hook (e.g. persisting client settings). On failure,
              //    atomically restore the prior row AND delete `previousSecretName` from the queue
              //    in one transaction (keeping `secretName` durably queued!), then remove `secretName`.
              if (options?.beforeFinalize !== undefined) {
                const finalizeExit = yield* Effect.exit(restore(options.beforeFinalize(linked)));
                if (Exit.isFailure(finalizeExit)) {
                  const rolledBack = yield* restorePreviousRowAndUnqueue(
                    peer.environmentId,
                    secretName,
                    previous,
                  ).pipe(
                    Effect.tapError((cause) =>
                      Effect.logWarning(
                        "Failed to restore previous peer link row after finalize failure.",
                        { environmentId: peer.environmentId, secretName, cause },
                      ),
                    ),
                    Effect.orElseSucceed(() => false),
                  );
                  if (rolledBack) {
                    yield* removeQueuedSecret(secretName);
                  }
                  return yield* Effect.failCause(finalizeExit.cause);
                }
              }

              // 5. Commit finalized: `secretName` is live, so remove it from the pending queue,
              //    then remove the superseded `previousSecretName` from disk & queue.
              yield* clearPendingSecretDeletion(secretName);
              if (Option.isSome(previous) && previous.value.secret_name !== secretName) {
                yield* removeQueuedSecret(previous.value.secret_name);
              }
            }).pipe(
              Effect.ensuring(
                Effect.sync(() => {
                  inFlightSecrets.delete(secretName);
                  if (previousSecretName !== undefined) {
                    inFlightSecrets.delete(previousSecretName);
                  }
                }),
              ),
            );
          }),
        ),
      );
      return linked;
    },
  );

  /** A peer's label follows its machine name, so the link takes the one its own address answers with. */
  const withLabel = (link: PeerLink, label: string) =>
    label === link.label
      ? Effect.succeed(link)
      : sql`
          UPDATE peer_environment_links SET label = ${label}
          WHERE environment_id = ${link.environmentId}
        `.pipe(Effect.ignoreCause({ log: true }), Effect.as({ ...link, label }));

  const statusOf = Effect.fn("PeerLinks.statusOf")(function* (
    link: PeerLink,
    now: DateTime.Utc,
  ): Effect.fn.Return<PeerLinkSummary> {
    if (DateTime.isLessThanOrEqualTo(link.expiresAt, now)) return { ...link, status: "expired" };
    // A race over no addresses never settles.
    if (link.urls.length === 0) return { ...link, status: "unreachable" };
    const answered = yield* Effect.raceAll(
      link.urls.map((url) =>
        answersAs(url, link.environmentId).pipe(Effect.flatMap(Effect.fromOption)),
      ),
    ).pipe(Effect.timeoutOption(LIST_PROBE_TIMEOUT), Effect.orElseSucceed(Option.none));
    if (Option.isNone(answered)) return { ...link, status: "unreachable" };
    return { ...(yield* withLabel(link, answered.value.label)), status: "reachable" };
  });

  const list: PeerLinks["Service"]["list"] = Effect.gen(function* () {
    yield* flushPendingSecretDeletions();
    const links = yield* Effect.forEach(yield* readRows, toLink);
    const now = yield* DateTime.now;
    return yield* Effect.forEach(links, (link) => statusOf(link, now), {
      concurrency: "unbounded",
    });
  });

  const get: PeerLinks["Service"]["get"] = (environmentId) =>
    readRow(environmentId).pipe(
      Effect.flatMap(
        Option.match({
          onNone: () => Effect.succeedNone,
          onSome: (row) => Effect.asSome(toLink(row)),
        }),
      ),
    );

  const unlink: PeerLinks["Service"]["unlink"] = Effect.fn("PeerLinks.unlink")(
    function* (environmentId) {
      return yield* withPeerLock(
        environmentId,
        Effect.gen(function* () {
          yield* ensurePendingDeletionsTable.pipe(Effect.catch(failStorage));
          const nowIso = DateTime.formatIso(yield* DateTime.now);
          const deleted = yield* sql
            .withTransaction(
              Effect.gen(function* () {
                const removedRows = yield* sql<{ readonly secret_name: string }>`
                  DELETE FROM peer_environment_links WHERE environment_id = ${environmentId}
                  RETURNING secret_name
                `;
                for (const row of removedRows) {
                  yield* sql`
                    INSERT OR IGNORE INTO peer_link_pending_secret_deletions (
                      secret_name, environment_id, queued_at
                    ) VALUES (${row.secret_name}, ${environmentId}, ${nowIso})
                  `;
                }
                return removedRows;
              }),
            )
            .pipe(Effect.catch(failStorage));

          const pendingForPeer = yield* sql<{ readonly secret_name: string }>`
            SELECT secret_name
            FROM peer_link_pending_secret_deletions
            WHERE environment_id = ${environmentId}
              AND secret_name NOT IN (SELECT secret_name FROM peer_environment_links)
          `.pipe(NodeSqliteClient.readOnly, Effect.catch(failStorage));

          const secretsToRemove = new Set<string>([
            ...deleted.map((row) => row.secret_name),
            ...pendingForPeer.map((row) => row.secret_name),
          ]);
          for (const secretName of secretsToRemove) {
            yield* secrets.remove(secretName).pipe(Effect.catch(failStorage));
            yield* clearPendingSecretDeletion(secretName);
          }

          yield* flushPendingSecretDeletions();
          return deleted.length > 0;
        }),
      );
    },
  );

  const resolve: PeerLinks["Service"]["resolve"] = Effect.fn("PeerLinks.resolve")(
    function* (environmentId) {
      const notLinked = new PeerLinkError({
        reason: "unknown_link",
        message: `This environment is not linked to ${environmentId}. engine_environment_links lists the linked ones.`,
      });
      const row = yield* readRow(environmentId);
      if (Option.isNone(row)) return yield* notLinked;
      const link = yield* toLink(row.value);
      if (DateTime.isLessThanOrEqualTo(link.expiresAt, yield* DateTime.now)) {
        return yield* new PeerLinkError({
          reason: "expired",
          message: `The link to ${link.label} expired. Link it again with a new pairing code from ${link.label}.`,
        });
      }
      const stored = yield* secrets.get(row.value.secret_name).pipe(Effect.catch(failStorage));
      if (Option.isNone(stored)) {
        // An unlink between the two reads removes the row before its secret.
        if (Option.isNone(yield* readRow(environmentId))) return yield* notLinked;
        return yield* new PeerLinkError({
          reason: "unknown_link",
          message: `The link to ${link.label} lost its credential. Link it again.`,
        });
      }
      // The token goes only to an address that still answers as this peer,
      // so one that now answers as another machine never receives it. The
      // addresses race, so a silent one never delays one that answers.
      const answered =
        link.urls.length === 0
          ? Option.none()
          : yield* Effect.raceAll(
              link.urls.map((url) =>
                answersAs(url, environmentId).pipe(
                  Effect.flatMap(Effect.fromOption),
                  Effect.map((peer) => ({ url, peer })),
                ),
              ),
            ).pipe(Effect.option);
      if (Option.isNone(answered)) {
        return yield* new PeerLinkError({
          reason: "unreachable",
          message: `${link.label} did not answer at ${link.urls.join(", ")}.`,
        });
      }
      const { url, peer } = answered.value;
      // A link made before the peer had to fence linked work, or a peer moved
      // back to such a version, would carry work past those limits.
      if (!linkLimitsHold(peer)) {
        return yield* new PeerLinkError({
          reason: "incompatible",
          message: `${link.label} runs a Nabla version that cannot keep a linked agent's limits. Update it, then link again.`,
        });
      }
      return {
        link: yield* withLabel(link, peer.label),
        url,
        token: new TextDecoder().decode(stored.value),
      };
    },
  );

  const recordOutcome: PeerLinks["Service"]["recordOutcome"] = (environmentId, outcome) =>
    DateTime.now.pipe(
      Effect.flatMap((now) =>
        outcome.error === null
          ? sql`
              UPDATE peer_environment_links
              SET last_reached_at = ${DateTime.formatIso(now)}, last_error = NULL
              WHERE environment_id = ${environmentId}
            `
          : sql`
              UPDATE peer_environment_links SET last_error = ${outcome.error}
              WHERE environment_id = ${environmentId}
            `,
      ),
      Effect.asVoid,
      Effect.ignoreCause({ log: true }),
    );

  return PeerLinks.of({
    enabled,
    link,
    list,
    get,
    unlink,
    resolve,
    recordOutcome,
  });
});

export const layer = Layer.effect(PeerLinks, make);

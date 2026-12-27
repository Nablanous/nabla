import {
  AuthMcpClientAccess,
  AuthSessionId,
  AuthStandardClientScopes,
  EnvironmentId,
  mcpClientScopes,
  NablaEmbedTicketRequest,
  type NablaHealthResponse,
  type NablaReason,
  type PeerLink,
  PeerLinkError,
  type PeerLinkSummary,
} from "@nabla-engine/contracts";
import { NABLA_PRODUCT_NAME } from "@nabla-engine/shared/nablaIdentity";
import { isProxiedRequest, NABLA_LOOPBACK_ONLY_BODY } from "@nabla-engine/shared/nablaRemoteAccess";
import {
  X_NABLA_RUNTIME_BASE_URL_HEADER,
  X_NABLA_RUNTIME_REMOTE_HEADER,
} from "@nabla-engine/shared/runtimeBasePath";
import * as Cause from "effect/Cause";
import * as DateTime from "effect/DateTime";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Redacted from "effect/Redacted";
import * as Schedule from "effect/Schedule";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";
import { HttpRouter, HttpServerRequest, HttpServerResponse } from "effect/http";

import packageJson from "../../package.json" with { type: "json" };
import * as EnvironmentAuth from "../auth/EnvironmentAuth.ts";
import * as EnvironmentKeys from "../cloud/environmentKeys.ts";
import * as DirectEndpoints from "../environment/DirectEndpoints.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as PeerLinks from "../peer/PeerLinks.ts";
import {
  NABLA_CONNECT_CLIENT_SUBJECT,
  NABLA_CONNECT_PEER_SUBJECT_PREFIX,
} from "../persistence/AuthPairingLinks.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as EmbedTicket from "./EmbedTicket.ts";
import { isValidNablaConnectToken } from "./NablaConnectBindings.ts";
import * as NablaConfig from "./NablaConfig.ts";

const HEALTH_ROUTE = "/api/nabla/health";
const EMBED_TICKET_ROUTE = "/api/nabla/embed-ticket";
const CONNECT_INFO_ROUTE = "/api/nabla/connect-info";
const CONNECT_PAIRING_CREDENTIAL_ROUTE = "/api/nabla/connect-pairing-credential";
const CONNECT_CLIENTS_ROUTE = "/api/nabla/connect-clients";
const CONNECT_CLIENTS_REVOKE_ROUTE = "/api/nabla/connect-clients/revoke";
const PEER_LINKS_ROUTE = "/api/nabla/peer-links";
const PEER_LINKS_LINK_ROUTE = "/api/nabla/peer-links/link";
const PEER_LINKS_DELETE_ROUTE = "/api/nabla/peer-links/:environmentId";
const DEFAULT_CONNECT_PAIRING_TTL_SECONDS = 120;
const MIN_CONNECT_PAIRING_TTL_SECONDS = 30;
const MAX_CONNECT_PAIRING_TTL_SECONDS = 300;
const CONNECT_PAIRING_ROLLBACK_RETRY_TIMES = 3;
const CONNECT_PAIRING_ROLLBACK_RETRY_SCHEDULE = Schedule.exponential(Duration.millis(15));
const EMBED_SECRET_HEADER = "x-nabla-embed-secret";
const CONNECTION_KEY_HEADER = "x-nabla-connection-key";
const NO_STORE = { "cache-control": "no-store" };
const isLoopbackAddress = (address: string) => {
  const ip = address.startsWith("::ffff:") ? address.slice("::ffff:".length) : address;
  return ip === "::1" || /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/u.test(ip);
};

/** A request made directly from this machine, not relayed through a local proxy. */
export const isDirectLoopbackRequest = (request: HttpServerRequest.HttpServerRequest): boolean =>
  Option.exists(request.peerAddress, isLoopbackAddress) &&
  !isProxiedRequest(request.headers) &&
  request.headers[X_NABLA_RUNTIME_BASE_URL_HEADER] === undefined &&
  request.headers[X_NABLA_RUNTIME_REMOTE_HEADER] === undefined;

/** A JSON answer that no cache keeps. */
export const jsonResponse = (body: unknown, status = 200) =>
  HttpServerResponse.jsonUnsafe(body, { status, headers: NO_STORE });

/** The interface section 4 error body: `detail` repeats the message for Nabla's own UI. */
export const errorResponse = (
  status: number,
  code: string,
  message: string,
  hint?: string | null,
) =>
  jsonResponse(
    {
      error: { code, message, ...(hint == null ? {} : { hint }) } satisfies NablaReason,
      detail: message,
    },
    status,
  );

// The same answer the remote gate gives a proxied request while remote access is off (interface 6b).
const loopbackOnly = errorResponse(
  403,
  NABLA_LOOPBACK_ONLY_BODY.error.code,
  NABLA_LOOPBACK_ONLY_BODY.error.message,
);

/**
 * Whether a request may act through Nabla's embed secret (interface 6, 6a): made directly from
 * this machine and carrying the secret. Undefined when it may; otherwise the refusal to send.
 */
export const embedSecretRefusal = Effect.fn("NablaHttp.embedSecretRefusal")(function* (
  request: HttpServerRequest.HttpServerRequest,
) {
  if (!isDirectLoopbackRequest(request)) return loopbackOnly;
  const secret = request.headers[EMBED_SECRET_HEADER];
  const embedTicket = yield* EmbedTicket.EmbedTicket;
  return yield* embedTicket
    .verifySecret(secret === undefined ? undefined : Redacted.make(secret))
    .pipe(
      Effect.as(undefined),
      Effect.catchTags({
        NablaEmbedSecretRejectedError: (error) =>
          Effect.logWarning("Refused a request with the embed secret.", {
            reason: error.reason,
          }).pipe(Effect.as(errorResponse(401, "embed_secret_invalid", error.message))),
        NablaEmbedUnavailableError: (error) =>
          Effect.logWarning("A request needs the embed secret, which is not usable.", {
            reason: error.reason,
          }).pipe(Effect.as(errorResponse(503, "embed_not_configured", error.message))),
      }),
    );
});

// The refusal of `embedSecretOnlyRefusal`, the same whatever the request presented.
const secretOnlyInvalid = errorResponse(
  401,
  "embed_secret_invalid",
  "The embed secret is missing or does not match.",
);

const hasEngineSessionCookie = (request: HttpServerRequest.HttpServerRequest): boolean =>
  Object.keys(request.cookies).some(
    (name) =>
      name === "nabla_engine_session" ||
      name.startsWith("nabla_engine_session_") ||
      name.startsWith("engine_dev_session_") ||
      name.startsWith("engine_guest_"),
  );

/**
 * A route that answers only Nabla's embed secret (interface 6a `GET /api/nabla/threads/active`):
 * a direct loopback request with the secret as `Authorization: Bearer <secret>` or as the other
 * routes' header, and every credential it presents is that secret. A browser session, a pairing
 * token or a connection key never counts, and the refusal does not say which was wrong.
 */
export const embedSecretOnlyRefusal = Effect.fn("NablaHttp.embedSecretOnlyRefusal")(function* (
  request: HttpServerRequest.HttpServerRequest,
) {
  if (!isDirectLoopbackRequest(request)) return loopbackOnly;
  if (request.headers[CONNECTION_KEY_HEADER] !== undefined || hasEngineSessionCookie(request)) {
    return secretOnlyInvalid;
  }
  const authorization = request.headers.authorization;
  const bearer = authorization === undefined ? undefined : /^Bearer (.+)$/iu.exec(authorization);
  if (authorization !== undefined && bearer === null) return secretOnlyInvalid;
  const presented = [bearer?.[1], request.headers[EMBED_SECRET_HEADER]].filter(
    (value): value is string => value !== undefined,
  );
  if (presented.length === 0) return secretOnlyInvalid;
  const embedTicket = yield* EmbedTicket.EmbedTicket;
  for (const secret of presented) {
    const refused = yield* embedTicket.verifySecret(Redacted.make(secret)).pipe(
      Effect.as(undefined),
      Effect.catchTags({
        NablaEmbedSecretRejectedError: (error) =>
          Effect.logWarning("Refused a request with the embed secret.", {
            reason: error.reason,
          }).pipe(Effect.as(secretOnlyInvalid)),
        NablaEmbedUnavailableError: (error) =>
          Effect.logWarning("A request needs the embed secret, which is not usable.", {
            reason: error.reason,
          }).pipe(Effect.as(errorResponse(503, "embed_not_configured", error.message))),
      }),
    );
    if (refused !== undefined) return refused;
  }
  return undefined;
});

/**
 * Decodes a JSON body strictly: a field the contract does not name is refused, so a caller's
 * mistake surfaces instead of being dropped. An empty body reads as `{}`.
 */
export const decodeJsonBody = <A, I>(
  schema: Schema.Codec<A, I>,
  request: HttpServerRequest.HttpServerRequest,
): Effect.Effect<A, HttpServerResponse.HttpServerResponse> =>
  request.text.pipe(
    Effect.mapError(() => "The request body could not be read."),
    Effect.flatMap((text) =>
      Schema.decodeEffect(Schema.fromJsonString(schema), { onExcessProperty: "error" })(
        text.trim().length === 0 ? "{}" : text,
      ).pipe(Effect.mapError((error) => error.message)),
    ),
    Effect.mapError((message) => errorResponse(400, "invalid_request", message)),
  );

const healthRoute = HttpRouter.add(
  "GET",
  HEALTH_ROUTE,
  Effect.gen(function* () {
    if (!isDirectLoopbackRequest(yield* HttpServerRequest.HttpServerRequest)) return loopbackOnly;
    const config = yield* NablaConfig.NablaConfig;
    return jsonResponse({
      ok: true,
      product: NABLA_PRODUCT_NAME,
      version: packageJson.version,
      instance: config.engineInstance ?? null,
    } satisfies NablaHealthResponse);
  }),
);

const embedTicketRoute = HttpRouter.add(
  "POST",
  EMBED_TICKET_ROUTE,
  Effect.gen(function* () {
    const request = yield* HttpServerRequest.HttpServerRequest;
    const refused = yield* embedSecretRefusal(request);
    if (refused !== undefined) return refused;
    const body = yield* decodeJsonBody(NablaEmbedTicketRequest, request).pipe(Effect.result);
    if (body._tag === "Failure") return body.failure;
    const secret = request.headers[EMBED_SECRET_HEADER];
    const embedTicket = yield* EmbedTicket.EmbedTicket;
    return yield* embedTicket
      .issue(secret === undefined ? undefined : Redacted.make(secret), body.success)
      .pipe(
        Effect.map((ticket) => jsonResponse(ticket)),
        Effect.catchTags({
          NablaEmbedSecretRejectedError: (error) =>
            Effect.succeed(errorResponse(401, "embed_secret_invalid", error.message)),
          NablaEmbedUnavailableError: (error) =>
            Effect.succeed(errorResponse(503, "embed_not_configured", error.message)),
          NablaEmbedTicketIssueError: (error) =>
            Effect.logError("Failed to issue an embed ticket.", { cause: error.cause }).pipe(
              Effect.as(errorResponse(500, "embed_ticket_failed", error.message)),
            ),
        }),
      );
  }),
);

const ConnectPairingCredentialRequest = Schema.Struct({
  label: Schema.optionalKey(Schema.String),
  ttlSeconds: Schema.optionalKey(Schema.Number),
  role: Schema.optionalKey(Schema.Literals(["client", "peer"])),
  access: Schema.optionalKey(AuthMcpClientAccess),
  enableLinkedEnvironments: Schema.optionalKey(Schema.Boolean),
  deviceThumbprint: Schema.optionalKey(Schema.String),
});

const ConnectClientRevokeRequest = Schema.Struct({
  credentialId: Schema.optionalKey(Schema.String),
  deviceThumbprint: Schema.optionalKey(Schema.String),
  sessionId: Schema.optionalKey(Schema.String),
  clientId: Schema.optionalKey(Schema.String),
});

const ConnectPeerLinkRequest = Schema.Struct({
  origin: Schema.String,
  expectedEnvironmentId: Schema.String,
  label: Schema.optionalKey(Schema.String),
  pairingToken: Schema.String,
  access: Schema.optionalKey(AuthMcpClientAccess),
});

const serializePeerLink = (link: PeerLink) => ({
  environmentId: link.environmentId,
  label: link.label,
  urls: link.urls,
  access: link.access,
  linkedAt: DateTime.formatIso(link.linkedAt),
  expiresAt: DateTime.formatIso(link.expiresAt),
  lastReachedAt: link.lastReachedAt === null ? null : DateTime.formatIso(link.lastReachedAt),
  lastError: link.lastError,
});

const serializePeerLinkSummary = (summary: PeerLinkSummary) => ({
  ...serializePeerLink(summary),
  status: summary.status,
});

const peerLinkErrorResponse = (error: PeerLinkError) => {
  switch (error.reason) {
    case "disabled":
      return errorResponse(409, "peer_links_disabled", error.message);
    case "self":
      return errorResponse(400, "peer_link_self", error.message);
    case "pairing_rejected":
      return errorResponse(403, "peer_link_pairing_rejected", error.message);
    case "unreachable":
    case "not_a_engine_environment":
    case "incompatible":
      return errorResponse(502, `peer_link_${error.reason}`, error.message);
    case "unknown_link":
      return errorResponse(404, "peer_link_not_found", error.message);
    case "expired":
      return errorResponse(410, "peer_link_expired", error.message);
    case "storage":
      return errorResponse(500, "peer_link_storage_failed", error.message);
  }
};

const connectInfoRoute = HttpRouter.add(
  "GET",
  CONNECT_INFO_ROUTE,
  Effect.gen(function* () {
    const request = yield* HttpServerRequest.HttpServerRequest;
    const refused = yield* embedSecretOnlyRefusal(request);
    if (refused !== undefined) return refused;
    const config = yield* NablaConfig.NablaConfig;
    const serverEnvironment = yield* ServerEnvironment.ServerEnvironment;
    const directEndpointsService = yield* DirectEndpoints.DirectEndpoints;
    const serverSettings = yield* ServerSettings.ServerSettingsService;
    const signingKey = yield* EnvironmentKeys.EnvironmentSigningKey;
    const descriptor = yield* serverEnvironment.getDescriptor;
    const directEndpoints = yield* directEndpointsService.resolveAvailable();
    const settings = yield* serverSettings.getSettings.pipe(
      Effect.orElseSucceed(() => ({ linkedEnvironmentsEnabled: false })),
    );
    const engineSigningPublicKeyResult = yield* signingKey
      .getRawPublicKeyBase64Url()
      .pipe(Effect.result);
    if (engineSigningPublicKeyResult._tag === "Failure") {
      yield* Effect.logError("Failed to read environment signing public key.", {
        cause: engineSigningPublicKeyResult.failure,
      });
      return errorResponse(500, "connect_info_failed", "Could not read environment signing key.");
    }
    return jsonResponse({
      environmentId: descriptor.environmentId,
      label: descriptor.label,
      directEndpoints,
      linkedEnvironmentsEnabled: settings.linkedEnvironmentsEnabled,
      directMode: config.connectDirectMode ?? "off",
      connectProtocolVersion: 1,
      engineSigningPublicKey: engineSigningPublicKeyResult.success,
    });
  }),
);

const makeConnectPairingCredentialRoute = (linkEnableLock: Semaphore.Semaphore) => {
  // Compatibility path for settings implementations without the CAS service.
  let fallbackEnableEpoch = 0;
  return HttpRouter.add(
    "POST",
    CONNECT_PAIRING_CREDENTIAL_ROUTE,
    Effect.gen(function* () {
      const request = yield* HttpServerRequest.HttpServerRequest;
      const refused = yield* embedSecretOnlyRefusal(request);
      if (refused !== undefined) return refused;
      const body = yield* decodeJsonBody(ConnectPairingCredentialRequest, request).pipe(
        Effect.result,
      );
      if (body._tag === "Failure") return body.failure;
      const {
        label: rawLabel,
        ttlSeconds: rawTtl,
        role: rawRole,
        access: rawAccess,
        enableLinkedEnvironments,
        deviceThumbprint: rawDeviceThumbprint,
      } = body.success;
      if (rawDeviceThumbprint !== undefined && !isValidNablaConnectToken(rawDeviceThumbprint)) {
        return errorResponse(
          400,
          "invalid_request",
          "deviceThumbprint must match /^[A-Za-z0-9_-]{16,128}$/.",
        );
      }
      const role = rawRole ?? "client";
      if (role !== "peer" && rawAccess !== undefined) {
        return errorResponse(400, "invalid_request", "access is only valid when role is 'peer'.");
      }
      if (rawTtl !== undefined && (!Number.isFinite(rawTtl) || rawTtl <= 0)) {
        return errorResponse(400, "invalid_request", "ttlSeconds must be a positive number.");
      }
      const clampedTtl =
        rawTtl === undefined
          ? DEFAULT_CONNECT_PAIRING_TTL_SECONDS
          : Math.min(
              MAX_CONNECT_PAIRING_TTL_SECONDS,
              Math.max(MIN_CONNECT_PAIRING_TTL_SECONDS, Math.round(rawTtl)),
            );
      const trimmedLabel = rawLabel?.trim();
      const label =
        trimmedLabel !== undefined && trimmedLabel.length > 0
          ? trimmedLabel
          : role === "peer"
            ? "Nabla Connect Peer"
            : "Nabla Connect";

      const serverSettings = yield* ServerSettings.ServerSettingsService;
      let shouldAutoEnable = false;
      let linkedEnvironmentsSnapshotEpoch: number | undefined;
      if (role === "peer") {
        const initialStateResult = yield* (
          serverSettings.getLinkedEnvironmentsState !== undefined
            ? serverSettings.getLinkedEnvironmentsState
            : serverSettings.getSettings.pipe(
                Effect.map((settings) => ({
                  enabled: settings.linkedEnvironmentsEnabled,
                  epoch: undefined as number | undefined,
                })),
              )
        ).pipe(Effect.result);
        if (initialStateResult._tag === "Failure") {
          if (enableLinkedEnvironments === true) {
            yield* Effect.logError(
              "Failed to read linked environments state before peer pairing.",
              { cause: initialStateResult.failure },
            );
            return errorResponse(
              500,
              "linked_environments_enable_failed",
              "Could not enable linked environments on this host.",
            );
          }
          return errorResponse(
            409,
            "linked_environments_disabled",
            "Enable linked environments on this host before minting peer credentials.",
          );
        }
        if (!initialStateResult.success.enabled) {
          if (enableLinkedEnvironments === true) {
            // Defer enabling `linkedEnvironmentsEnabled` until AFTER `createPairingLink`
            // succeeds so policy/storage issuance failures never leave settings mutated
            // and never clobber concurrent explicit settings changes from another session.
            // Snapshot the transition epoch so finalization only auto-enables when no newer
            // enable/disable transition occurred while minting.
            shouldAutoEnable = true;
            linkedEnvironmentsSnapshotEpoch = initialStateResult.success.epoch;
          } else {
            return errorResponse(
              409,
              "linked_environments_disabled",
              "Enable linked environments on this host before minting peer credentials.",
            );
          }
        }
      }

      const peerAccess = role === "peer" ? (rawAccess ?? "auto") : undefined;
      const scopes =
        peerAccess !== undefined ? mcpClientScopes(peerAccess) : AuthStandardClientScopes;
      const subject =
        peerAccess !== undefined
          ? `${NABLA_CONNECT_PEER_SUBJECT_PREFIX}${peerAccess}`
          : NABLA_CONNECT_CLIENT_SUBJECT;

      const environmentAuth = yield* EnvironmentAuth.EnvironmentAuth;
      const serverEnvironment = yield* ServerEnvironment.ServerEnvironment;
      const environmentId = yield* serverEnvironment.getEnvironmentId;

      return yield* Effect.uninterruptibleMask((restore) =>
        Effect.gen(function* () {
          const issuedResult = yield* restore(
            environmentAuth.createPairingLink({
              scopes,
              subject,
              ttl: Duration.seconds(clampedTtl),
              label,
              ...(rawDeviceThumbprint !== undefined
                ? { connectDeviceThumbprint: rawDeviceThumbprint }
                : {}),
            }),
          ).pipe(Effect.result);

          if (issuedResult._tag === "Failure") {
            const error = issuedResult.failure;
            if (error._tag === "ManagedPolicyRefusedError") {
              return errorResponse(403, "managed_policy_refused", error.message);
            }
            yield* Effect.logError("Failed to issue a Connect pairing credential.", {
              cause: error,
            });
            return errorResponse(
              500,
              "connect_pairing_failed",
              "Could not issue a pairing credential.",
            );
          }

          const issued = issuedResult.success;
          let autoEnabledEpoch: number | undefined;

          const revokeIssuedWithRetry = environmentAuth.revokePairingLink(issued.id).pipe(
            Effect.retry({
              times: CONNECT_PAIRING_ROLLBACK_RETRY_TIMES,
              schedule: CONNECT_PAIRING_ROLLBACK_RETRY_SCHEDULE,
            }),
            Effect.asVoid,
            Effect.result,
          );

          const undoAutoEnableWithRetry = Effect.suspend(() => {
            if (autoEnabledEpoch === undefined) {
              return Effect.void;
            }
            const expectedEpoch = autoEnabledEpoch;
            const undoEffect =
              serverSettings.compareAndSetLinkedEnvironments !== undefined
                ? serverSettings
                    .compareAndSetLinkedEnvironments({
                      expectedEpoch,
                      enabled: false,
                    })
                    .pipe(Effect.asVoid)
                : linkEnableLock.withPermits(1)(
                    Effect.suspend(() =>
                      fallbackEnableEpoch === expectedEpoch
                        ? serverSettings
                            .updateSettings({ linkedEnvironmentsEnabled: false })
                            .pipe(Effect.asVoid)
                        : Effect.void,
                    ),
                  );
            return undoEffect.pipe(
              Effect.retry({
                times: CONNECT_PAIRING_ROLLBACK_RETRY_TIMES,
                schedule: CONNECT_PAIRING_ROLLBACK_RETRY_SCHEDULE,
              }),
            );
          }).pipe(Effect.result);

          const rollbackIssued = Effect.fnUntraced(function* (reason: string) {
            const revokeResult = yield* revokeIssuedWithRetry;
            const undoEnableResult = yield* undoAutoEnableWithRetry;
            const revokeFailed = revokeResult._tag === "Failure";
            const undoEnableFailed = undoEnableResult._tag === "Failure";
            if (revokeFailed || undoEnableFailed) {
              yield* Effect.logError("Connect pairing credential rollback did not complete.", {
                pairingLinkId: issued.id,
                reason,
                ...(autoEnabledEpoch !== undefined ? { autoEnabledEpoch } : {}),
                ...(revokeFailed ? { revokeError: revokeResult.failure } : {}),
                ...(undoEnableFailed ? { undoEnableError: undoEnableResult.failure } : {}),
              });
              return false as const;
            }
            return true as const;
          });

          if (role === "peer") {
            const finalize =
              serverSettings.compareAndSetLinkedEnvironments !== undefined
                ? serverSettings
                    .compareAndSetLinkedEnvironments({
                      // Undefined means claim an already-enabled state only, never enable.
                      expectedEpoch: shouldAutoEnable ? linkedEnvironmentsSnapshotEpoch : undefined,
                      enabled: true,
                      onApplied: (applied) => {
                        if (applied.enabled) {
                          autoEnabledEpoch = applied.epoch;
                        }
                      },
                    })
                    .pipe(
                      Effect.map((result) => {
                        if (result.status === "already_desired") {
                          return "ok" as const;
                        }
                        if (result.status === "epoch_mismatch") {
                          return "disabled" as const;
                        }
                        if (result.enabled) {
                          autoEnabledEpoch = result.epoch;
                          return "ok" as const;
                        }
                        return "enable_not_applied" as const;
                      }),
                    )
                : linkEnableLock.withPermits(1)(
                    Effect.gen(function* () {
                      const latestSettings = yield* serverSettings.getSettings;
                      if (latestSettings.linkedEnvironmentsEnabled) {
                        fallbackEnableEpoch += 1;
                        return "ok" as const;
                      }
                      if (!shouldAutoEnable) {
                        return "disabled" as const;
                      }
                      const updatedSettings = yield* serverSettings.updateSettings({
                        linkedEnvironmentsEnabled: true,
                      });
                      if (updatedSettings.linkedEnvironmentsEnabled) {
                        autoEnabledEpoch = ++fallbackEnableEpoch;
                        return "ok" as const;
                      }
                      return "enable_not_applied" as const;
                    }),
                  );

            const finalizeExit = yield* restore(finalize).pipe(Effect.exit);

            if (Exit.isFailure(finalizeExit)) {
              const failure = Cause.findErrorOption(finalizeExit.cause);
              if (Option.isNone(failure)) {
                yield* rollbackIssued(
                  Cause.hasInterrupts(finalizeExit.cause)
                    ? "request_interrupted"
                    : "unexpected_defect",
                );
                return yield* Effect.failCause(finalizeExit.cause);
              }
              const rolledBack = yield* rollbackIssued("linked_environments_enable_failed");
              yield* Effect.logError("Failed to enable linked environments for peer pairing.", {
                cause: failure.value,
              });
              if (!rolledBack) {
                return errorResponse(
                  500,
                  "connect_pairing_rollback_failed",
                  "Could not enable linked environments on this host, and rollback of the issued pairing credential did not complete.",
                );
              }
              return errorResponse(
                500,
                "linked_environments_enable_failed",
                "Could not enable linked environments on this host.",
              );
            }

            if (finalizeExit.value === "disabled") {
              const rolledBack = yield* rollbackIssued("linked_environments_disabled");
              if (!rolledBack) {
                return errorResponse(
                  500,
                  "connect_pairing_rollback_failed",
                  "Linked environments are disabled on this host, and rollback of the issued pairing credential did not complete.",
                );
              }
              return errorResponse(
                409,
                "linked_environments_disabled",
                "Enable linked environments on this host before minting peer credentials.",
              );
            }

            if (finalizeExit.value === "enable_not_applied") {
              const rolledBack = yield* rollbackIssued("linked_environments_enable_not_applied");
              if (!rolledBack) {
                return errorResponse(
                  500,
                  "connect_pairing_rollback_failed",
                  "Could not enable linked environments on this host, and rollback of the issued pairing credential did not complete.",
                );
              }
              return errorResponse(
                500,
                "linked_environments_enable_failed",
                "Could not enable linked environments on this host.",
              );
            }
          }

          return jsonResponse({
            credential: issued.credential,
            credentialId: issued.id,
            environmentId,
            expiresAt: DateTime.formatIso(issued.expiresAt),
            label: issued.label ?? label,
            role,
            ...(peerAccess !== undefined ? { access: peerAccess } : {}),
          });
        }),
      );
    }),
  );
};

const connectClientsRoute = HttpRouter.add(
  "GET",
  CONNECT_CLIENTS_ROUTE,
  Effect.gen(function* () {
    const request = yield* HttpServerRequest.HttpServerRequest;
    const refused = yield* embedSecretOnlyRefusal(request);
    if (refused !== undefined) return refused;
    const environmentAuth = yield* EnvironmentAuth.EnvironmentAuth;
    return yield* Effect.gen(function* () {
      const [devices, sessions, sessionBindings] = yield* Effect.all([
        environmentAuth.listConnectDevices(),
        environmentAuth.listSessions(),
        environmentAuth.listConnectSessionBindings(),
      ]);

      // Scope strictly to Nabla Connect-originated sessions (C1 client tokens, Cloud Connect
      // device sessions, and sessions bound to a Connect deviceThumbprint), strictly excluding
      // browser cookies, bootstrap/dev/CLI, and unrelated external MCP OAuth apps.
      const remoteSessions = sessions.filter(
        (session) =>
          session.method !== "browser-session-cookie" &&
          (EnvironmentAuth.isNablaConnectClientSession(session) ||
            sessionBindings.has(session.sessionId)),
      );

      const sessionsWithThumbprint = yield* Effect.forEach(remoteSessions, (session) => {
        const boundThumbprint = sessionBindings.get(session.sessionId);
        if (boundThumbprint !== undefined) {
          return Effect.succeed({ session, thumbprint: boundThumbprint as string | null });
        }
        return environmentAuth
          .proofKeyThumbprintOfSession(session.sessionId)
          .pipe(
            Effect.map((thumbprint) => ({ session, thumbprint: Option.getOrNull(thumbprint) })),
          );
      });

      const sessionsByThumbprint = new Map<
        string,
        Array<(typeof sessionsWithThumbprint)[number]["session"]>
      >();
      const standaloneSessions: Array<(typeof sessionsWithThumbprint)[number]["session"]> = [];
      for (const entry of sessionsWithThumbprint) {
        if (entry.thumbprint !== null) {
          const list = sessionsByThumbprint.get(entry.thumbprint) ?? [];
          list.push(entry.session);
          sessionsByThumbprint.set(entry.thumbprint, list);
        } else {
          standaloneSessions.push(entry.session);
        }
      }

      const deviceEntries: Array<Record<string, unknown>> = [];
      const seenThumbprints = new Set<string>();
      for (const device of devices) {
        seenThumbprints.add(device.proofKeyThumbprint);
        const boundSessions = sessionsByThumbprint.get(device.proofKeyThumbprint) ?? [];
        const latestSession = boundSessions[0];
        const lastUsedDate = boundSessions.reduce<DateTime.Utc | null>((latest, session) => {
          if (session.lastConnectedAt === null) return latest;
          if (latest === null) return session.lastConnectedAt;
          return session.lastConnectedAt.epochMilliseconds > latest.epochMilliseconds
            ? session.lastConnectedAt
            : latest;
        }, null);
        const createdAt = DateTime.formatIso(device.approvedAt);
        const lastUsedAt = lastUsedDate === null ? null : DateTime.formatIso(lastUsedDate);
        deviceEntries.push({
          clientId: device.proofKeyThumbprint,
          kind: "device" as const,
          sessionId: null,
          deviceThumbprint: device.proofKeyThumbprint,
          label: device.client?.label ?? latestSession?.client.label ?? null,
          createdAt,
          lastUsedAt,
          connected: boundSessions.some((session) => session.connected),
          activeSessionIds: boundSessions.map((session) => session.sessionId),
          client: device.client ?? latestSession?.client ?? { deviceType: "unknown" },
          issuedAt: createdAt,
          expiresAt: latestSession ? DateTime.formatIso(latestSession.expiresAt) : null,
          lastConnectedAt: lastUsedAt,
        });
      }

      // Include any DPoP-bound sessions whose proof key is not yet in trusted devices.
      for (const [thumbprint, boundSessions] of sessionsByThumbprint) {
        if (seenThumbprints.has(thumbprint)) continue;
        const latestSession = boundSessions[0]!;
        const lastUsedDate = boundSessions.reduce<DateTime.Utc | null>((latest, session) => {
          if (session.lastConnectedAt === null) return latest;
          if (latest === null) return session.lastConnectedAt;
          return session.lastConnectedAt.epochMilliseconds > latest.epochMilliseconds
            ? session.lastConnectedAt
            : latest;
        }, null);
        const createdAt = DateTime.formatIso(latestSession.issuedAt);
        const lastUsedAt = lastUsedDate === null ? null : DateTime.formatIso(lastUsedDate);
        deviceEntries.push({
          clientId: thumbprint,
          kind: "device" as const,
          sessionId: null,
          deviceThumbprint: thumbprint,
          label: latestSession.client.label ?? null,
          createdAt,
          lastUsedAt,
          connected: boundSessions.some((session) => session.connected),
          activeSessionIds: boundSessions.map((session) => session.sessionId),
          client: latestSession.client,
          issuedAt: createdAt,
          expiresAt: DateTime.formatIso(latestSession.expiresAt),
          lastConnectedAt: lastUsedAt,
        });
      }

      const sessionEntries = standaloneSessions.map((session) => {
        const createdAt = DateTime.formatIso(session.issuedAt);
        const lastUsedAt =
          session.lastConnectedAt === null ? null : DateTime.formatIso(session.lastConnectedAt);
        return {
          clientId: session.sessionId,
          kind: "session" as const,
          sessionId: session.sessionId,
          deviceThumbprint: null,
          label: session.client.label ?? null,
          createdAt,
          lastUsedAt,
          subject: session.subject,
          method: session.method,
          scopes: session.scopes,
          client: session.client,
          issuedAt: createdAt,
          expiresAt: DateTime.formatIso(session.expiresAt),
          lastConnectedAt: lastUsedAt,
          connected: session.connected,
        };
      });

      return jsonResponse({
        clients: [...deviceEntries, ...sessionEntries],
      });
    }).pipe(
      Effect.catch((error) =>
        Effect.logError("Failed to list Connect clients.", { cause: error }).pipe(
          Effect.as(errorResponse(500, "connect_clients_failed", "Could not list clients.")),
        ),
      ),
    );
  }),
);

const connectClientsRevokeRoute = HttpRouter.add(
  "POST",
  CONNECT_CLIENTS_REVOKE_ROUTE,
  Effect.gen(function* () {
    const request = yield* HttpServerRequest.HttpServerRequest;
    const refused = yield* embedSecretOnlyRefusal(request);
    if (refused !== undefined) return refused;
    const body = yield* decodeJsonBody(ConnectClientRevokeRequest, request).pipe(Effect.result);
    if (body._tag === "Failure") return body.failure;

    const credentialId = body.success.credentialId?.trim();
    const deviceThumbprint = body.success.deviceThumbprint?.trim();
    const sessionId = body.success.sessionId?.trim();
    const clientId = body.success.clientId?.trim();

    if (
      (body.success.credentialId !== undefined && credentialId === "") ||
      (body.success.deviceThumbprint !== undefined && deviceThumbprint === "") ||
      (body.success.sessionId !== undefined && sessionId === "") ||
      (body.success.clientId !== undefined && clientId === "")
    ) {
      return errorResponse(
        400,
        "invalid_request",
        "credentialId, deviceThumbprint, sessionId, and clientId must not be empty when provided.",
      );
    }
    if (
      credentialId !== undefined &&
      (deviceThumbprint !== undefined || sessionId !== undefined || clientId !== undefined)
    ) {
      return errorResponse(
        400,
        "invalid_request",
        "credentialId must not be combined with deviceThumbprint, sessionId, or clientId.",
      );
    }
    if (
      sessionId !== undefined &&
      (deviceThumbprint !== undefined || clientId !== undefined)
    ) {
      return errorResponse(
        400,
        "invalid_request",
        "sessionId must not be combined with deviceThumbprint or clientId.",
      );
    }
    if (
      credentialId === undefined &&
      deviceThumbprint === undefined &&
      sessionId === undefined &&
      clientId === undefined
    ) {
      return errorResponse(
        400,
        "invalid_request",
        "One of credentialId, deviceThumbprint, sessionId, or clientId is required.",
      );
    }

    const environmentAuth = yield* EnvironmentAuth.EnvironmentAuth;
    return yield* Effect.gen(function* () {
      const findConnectSession = (targetId: string) =>
        Effect.all([
          environmentAuth.listSessions(),
          environmentAuth.listConnectSessionBindings(),
        ]).pipe(
          Effect.map(([sessions, sessionBindings]) =>
            sessions.find(
              (session) =>
                session.sessionId === targetId &&
                session.method !== "browser-session-cookie" &&
                (EnvironmentAuth.isNablaConnectClientSession(session) ||
                  sessionBindings.has(session.sessionId)),
            ),
          ),
        );
      const isConnectDeviceThumbprint = Effect.fn("NablaHttp.isConnectDeviceThumbprint")(function* (
        thumbprint: string,
      ) {
        const [devices, sessions, hasBindings] = yield* Effect.all([
          environmentAuth.listConnectDevices(),
          environmentAuth.listSessions(),
          environmentAuth.hasConnectDeviceBindings(thumbprint),
        ]);
        if (hasBindings || devices.some((device) => device.proofKeyThumbprint === thumbprint)) {
          return true;
        }
        const connectSessions = sessions.filter(EnvironmentAuth.isNablaConnectClientSession);
        const thumbprints = yield* Effect.forEach(connectSessions, (session) =>
          environmentAuth.proofKeyThumbprintOfSession(session.sessionId),
        );
        return thumbprints.some((entry) => Option.isSome(entry) && entry.value === thumbprint);
      });

      // Takes back one Connect-issued credential, and only while no device has used it.
      if (credentialId !== undefined) {
        const withdrawal = yield* environmentAuth.withdrawConnectCredential(credentialId);
        const withdrawn = withdrawal.state === "withdrawn";
        return jsonResponse({
          ok: true,
          revoked: withdrawn,
          kind: "credential" as const,
          credentialId,
          state: withdrawal.state,
          consumedBy: withdrawal.consumedBy ?? null,
          revokedGrants: withdrawn ? 1 : 0,
          revokedSessions: 0,
        });
      }
      if (deviceThumbprint !== undefined) {
        if (!(yield* isConnectDeviceThumbprint(deviceThumbprint))) {
          return jsonResponse({
            ok: true,
            revoked: false,
            kind: "device" as const,
            revokedGrants: 0,
            revokedSessions: 0,
          });
        }
        const result = yield* environmentAuth.revokeConnectDeviceDetailed(deviceThumbprint);
        return jsonResponse({
          ok: true,
          revoked: result.revoked,
          kind: "device" as const,
          revokedGrants: result.revokedGrants,
          revokedSessions: result.revokedSessions,
        });
      }
      if (sessionId !== undefined) {
        const targetSession = yield* findConnectSession(sessionId);
        if (targetSession === undefined) {
          return jsonResponse({
            ok: true,
            revoked: false,
            kind: "session" as const,
            revokedGrants: 0,
            revokedSessions: 0,
          });
        }
        const revoked = yield* environmentAuth.revokeSession(AuthSessionId.make(sessionId));
        return jsonResponse({
          ok: true,
          revoked,
          kind: "session" as const,
          revokedGrants: 0,
          revokedSessions: revoked ? 1 : 0,
        });
      }
      // `clientId` fallback: revoke trusted/Connect-scoped device (plus all its bound grants &
      // sessions) first, then upgrade device-bound Connect session IDs to full device revocation,
      // else revoke standalone Connect session. Non-Connect sessions (browser cookies, external
      // MCP OAuth apps, CLI/bootstrap sessions) are strictly out of scope.
      if (yield* isConnectDeviceThumbprint(clientId!)) {
        const deviceResult = yield* environmentAuth.revokeConnectDeviceDetailed(clientId!);
        if (deviceResult.revoked) {
          return jsonResponse({
            ok: true,
            revoked: true,
            kind: "device" as const,
            revokedGrants: deviceResult.revokedGrants,
            revokedSessions: deviceResult.revokedSessions,
          });
        }
      }
      const targetSession = yield* findConnectSession(clientId!);
      if (targetSession === undefined) {
        return jsonResponse({
          ok: true,
          revoked: false,
          kind: "unknown" as const,
          revokedGrants: 0,
          revokedSessions: 0,
        });
      }
      const targetSessionId = AuthSessionId.make(clientId!);
      const boundConnectThumbprint =
        yield* environmentAuth.connectDeviceThumbprintOfSession(targetSessionId);
      const boundThumbprint = Option.isSome(boundConnectThumbprint)
        ? boundConnectThumbprint
        : yield* environmentAuth.proofKeyThumbprintOfSession(targetSessionId);
      if (Option.isSome(boundThumbprint)) {
        const boundResult = yield* environmentAuth.revokeConnectDeviceDetailed(
          boundThumbprint.value,
        );
        return jsonResponse({
          ok: true,
          revoked: boundResult.revoked,
          kind: "device" as const,
          revokedGrants: boundResult.revokedGrants,
          revokedSessions: boundResult.revokedSessions,
        });
      }
      const revokedSession = yield* environmentAuth.revokeSession(targetSessionId);
      return jsonResponse({
        ok: true,
        revoked: revokedSession,
        kind: revokedSession ? ("session" as const) : ("unknown" as const),
        revokedGrants: 0,
        revokedSessions: revokedSession ? 1 : 0,
      });
    }).pipe(
      Effect.catch((error) =>
        Effect.logError("Failed to revoke Connect client.", { cause: error }).pipe(
          Effect.as(errorResponse(500, "connect_client_revoke_failed", "Could not revoke client.")),
        ),
      ),
    );
  }),
);

const makePeerLinksListRoute = (peerLinks: PeerLinks.PeerLinks["Service"]) =>
  HttpRouter.add(
    "GET",
    PEER_LINKS_ROUTE,
    Effect.gen(function* () {
      const request = yield* HttpServerRequest.HttpServerRequest;
      const refused = yield* embedSecretOnlyRefusal(request);
      if (refused !== undefined) return refused;
      const enabled = yield* peerLinks.enabled;
      return yield* peerLinks.list.pipe(
        Effect.map((links) =>
          jsonResponse({
            enabled,
            links: links.map(serializePeerLinkSummary),
          }),
        ),
        Effect.catch((error) => Effect.succeed(peerLinkErrorResponse(error))),
      );
    }),
  );

class PeerLinksEnableError extends Schema.TaggedError<PeerLinksEnableError>()(
  "PeerLinksEnableError",
  {
    cause: Schema.Defect(),
  },
) {}
const isPeerLinksEnableError = Schema.is(PeerLinksEnableError);

const makePeerLinksLinkRoute = (
  peerLinks: PeerLinks.PeerLinks["Service"],
  linkEnableLock: Semaphore.Semaphore,
) =>
  HttpRouter.add(
    "POST",
    PEER_LINKS_LINK_ROUTE,
    Effect.gen(function* () {
      const request = yield* HttpServerRequest.HttpServerRequest;
      const refused = yield* embedSecretOnlyRefusal(request);
      if (refused !== undefined) return refused;
      const body = yield* decodeJsonBody(ConnectPeerLinkRequest, request).pipe(Effect.result);
      if (body._tag === "Failure") return body.failure;
      const origin = body.success.origin.trim();
      const expectedEnvironmentId = body.success.expectedEnvironmentId.trim();
      const pairingToken = body.success.pairingToken.trim();
      const label = body.success.label?.trim();
      if (origin.length === 0 || expectedEnvironmentId.length === 0 || pairingToken.length === 0) {
        return errorResponse(
          400,
          "invalid_request",
          "origin, expectedEnvironmentId, and pairingToken are required.",
        );
      }
      const serverSettings = yield* ServerSettings.ServerSettingsService;
      // Enable `linkedEnvironmentsEnabled` inside PeerLinks' per-peer lock via `beforeFinalize`
      // so a failed settings write atomically restores any pre-existing PeerLink row & secret
      // instead of deleting it, and a failed link handshake never mutates Client settings.
      const linkedResult = yield* peerLinks
        .link(
          {
            url: origin,
            expectedEnvironmentId: EnvironmentId.make(expectedEnvironmentId),
            pairingCode: pairingToken,
            access: body.success.access ?? "auto",
            ...(label !== undefined && label.length > 0 ? { expectedLabel: label } : {}),
          },
          {
            bypassEnabledCheck: true,
            beforeFinalize: () =>
              linkEnableLock.withPermits(1)(
                Effect.gen(function* () {
                  if (yield* peerLinks.enabled) return;
                  yield* serverSettings.updateSettings({ linkedEnvironmentsEnabled: true }).pipe(
                    Effect.mapError(
                      (cause) =>
                        new PeerLinkError({
                          reason: "storage",
                          message: "Could not enable Linked environments.",
                          cause: new PeerLinksEnableError({ cause }),
                        }),
                    ),
                  );
                }),
              ),
          },
        )
        .pipe(Effect.result);
      if (linkedResult._tag === "Failure") {
        if (isPeerLinksEnableError(linkedResult.failure.cause)) {
          return errorResponse(
            500,
            "peer_links_enable_failed",
            "Could not enable Linked environments.",
          );
        }
        return peerLinkErrorResponse(linkedResult.failure);
      }
      return jsonResponse(serializePeerLink(linkedResult.success));
    }),
  );

const makePeerLinksDeleteRoute = (peerLinks: PeerLinks.PeerLinks["Service"]) =>
  HttpRouter.add(
    "DELETE",
    PEER_LINKS_DELETE_ROUTE,
    Effect.gen(function* () {
      const request = yield* HttpServerRequest.HttpServerRequest;
      const refused = yield* embedSecretOnlyRefusal(request);
      if (refused !== undefined) return refused;
      const params = yield* HttpRouter.params;
      const rawId = params.environmentId?.trim() ?? "";
      if (rawId.length === 0 || rawId.length > 512) {
        return errorResponse(400, "invalid_request", "The path needs an environmentId.");
      }
      return yield* peerLinks.unlink(EnvironmentId.make(rawId)).pipe(
        Effect.map((unlinked) => jsonResponse({ ok: true, unlinked, environmentId: rawId })),
        Effect.catch((error) => Effect.succeed(peerLinkErrorResponse(error))),
      );
    }),
  );

/** `GET /api/nabla/health` and `POST /api/nabla/embed-ticket` (interface section 6). */
export const layer = Layer.mergeAll(healthRoute, embedTicketRoute);

/**
 * Direct-loopback `embedSecretOnlyRefusal`-protected Nabla Connect & PeerLinks control routes
 * (D684), called exclusively by Nabla's local backend via `chat_engine.secret_client`.
 */
export const layerConnectRoutes = Layer.unwrap(
  Effect.gen(function* () {
    const peerLinks = yield* PeerLinks.PeerLinks;
    const linkEnableLock = yield* Semaphore.make(1);
    return Layer.mergeAll(
      connectInfoRoute,
      makeConnectPairingCredentialRoute(linkEnableLock),
      connectClientsRoute,
      connectClientsRevokeRoute,
      makePeerLinksListRoute(peerLinks),
      makePeerLinksLinkRoute(peerLinks, linkEnableLock),
      makePeerLinksDeleteRoute(peerLinks),
    );
  }),
);

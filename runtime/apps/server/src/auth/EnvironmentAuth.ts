import { makeCiRerunApprovals, EMBED_SUBJECT } from "./CiRerunApprovals.ts";
import {
  AuthAccessTokenType,
  AuthAccessWriteScope,
  AuthMcpClientAccess,
  AuthOrchestrationOperateScope,
  AuthStandardClientScopes,
  type AuthAccessTokenResult,
  type AuthBrowserSessionResult,
  type AuthClientMetadata,
  type AuthClientSession,
  type AuthConnectDevice,
  type AuthCreatePairingCredentialInput,
  type AuthEnvironmentScope,
  type AuthPairingLink,
  type AuthPairingCredentialResult,
  type AuthRelayApproval,
  mcpApprovalCode,
  parseMcpApprovalCode,
  AuthSessionId,
  type AuthSessionState,
  authScopeResponse,
  type ServerAuthDescriptor,
  type ServerAuthSessionMethod,
  type AuthWebSocketTicketResult,
  type AuthWebSocketTicketUse,
  DpopFailureReason,
  type DpopFailureReason as DpopFailureReasonType,
  mcpClientScopes,
} from "@nabla-engine/contracts";
import { isLocalLoopbackHost } from "@nabla-engine/shared/hostClassification";
import { isConnectAccessMode } from "@nabla-engine/shared/nablaRemoteAccess";
import { encodeOAuthScope } from "@nabla-engine/shared/oauthScope";
import * as Context from "effect/Context";
import * as Digest from "effect/crypto/Digest";
import * as DateTime from "effect/DateTime";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Redacted from "effect/Redacted";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";
import * as SqlClient from "effect/sql/SqlClient";
import * as HttpServerRequest from "effect/http/HttpServerRequest";

import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as ServerConfig from "../config.ts";
import * as EnvironmentAuthPolicy from "./EnvironmentAuthPolicy.ts";
import * as PairingGrantStore from "./PairingGrantStore.ts";
import * as ServerSecretStore from "./ServerSecretStore.ts";
import * as SessionStore from "./SessionStore.ts";
import { REUSABLE_DEV_SESSION_EXPIRES_AT, resolveReusableDevAuth } from "./ReusableDevAuth.ts";
import { verifyRequestDpopProof } from "./dpop.ts";
import { DESKTOP_RENDERER_ORIGINS } from "../httpCors.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ManagedLimits from "../policy/managedLimits.ts";
import * as ManagedPolicy from "../policy/ManagedPolicy.ts";
import {
  type ConnectCredentialWithdrawalState,
  MCP_APPROVAL_SUBJECT_PREFIX,
  NABLA_CONNECT_CLIENT_SUBJECT,
  NABLA_CONNECT_PEER_SUBJECT_PREFIX,
} from "../persistence/AuthPairingLinks.ts";
import { makeNablaConnectBindings } from "../nabla/NablaConnectBindings.ts";
import * as NablaRemoteAccess from "../nabla/NablaRemoteAccess.ts";
import { relayMcpIssuer, requestUrl } from "../requestUrl.ts";

const DEFAULT_SESSION_SUBJECT = "cli-issued-session";
export const INTERNAL_ADMINISTRATIVE_BOOTSTRAP_SUBJECT = "administrative-bootstrap";
/** Sessions and pairing links Connect minted for a device signed in to the linked account. */
export const CLOUD_CONNECT_SUBJECT = "cloud-connect";

/** Subjects eligible for Connect device proof-key session revocation. */
const CONNECT_REVOCATION_SUBJECTS: ReadonlyArray<string> = [
  NABLA_CONNECT_CLIENT_SUBJECT,
  CLOUD_CONNECT_SUBJECT,
];

/**
 * Whether an auth session originated from Nabla Connect (either C1 client pairing or Cloud
 * Connect device exchange), strictly excluding browser cookie sessions, bootstrap/dev/CLI
 * sessions, and external/peer `mcp-client` OAuth sessions.
 */
export const isNablaConnectClientSession = (session: {
  readonly subject: string;
  readonly method: ServerAuthSessionMethod;
}): boolean =>
  session.method !== "browser-session-cookie" &&
  (session.subject === NABLA_CONNECT_CLIENT_SUBJECT || session.subject === CLOUD_CONNECT_SUBJECT);

export interface IssuedPairingLink {
  readonly id: string;
  readonly credential: string;
  readonly scopes: ReadonlyArray<AuthEnvironmentScope>;
  readonly subject: string;
  readonly label?: string;
  readonly createdAt: DateTime.Utc;
  readonly expiresAt: DateTime.Utc;
}

export interface ConnectCredentialWithdrawal {
  readonly state: ConnectCredentialWithdrawalState;
  /** Only for `consumed`: the session the credential opened, by the credential's own id. */
  readonly consumedBy?: {
    readonly sessionId: AuthSessionId;
    readonly active: boolean;
    readonly deviceThumbprint: string | null;
  };
}

export interface IssuedBearerSession {
  readonly sessionId: AuthSessionId;
  readonly token: string;
  readonly method: "bearer-access-token";
  readonly scopes: ReadonlyArray<AuthEnvironmentScope>;
  readonly subject: string;
  readonly client: AuthClientMetadata;
  readonly expiresAt: DateTime.Utc;
}

// MCP client tokens are restricted to /mcp; HTTP API and WebSocket RPC would bypass their access cap.
const MCP_CLIENT_SUBJECT = "mcp-client";
const mcpSubject = (issuer?: string) =>
  issuer === undefined ? MCP_CLIENT_SUBJECT : `${MCP_CLIENT_SUBJECT}:relay-v2:${issuer}`;
const MCP_CLIENT_SESSION_TTL = Duration.days(30);

export interface McpClientSession {
  readonly sessionId: AuthSessionId;
  readonly label: string;
  readonly access: AuthMcpClientAccess;
  /** Another Nabla environment's link, whose work here stays within it. */
  readonly peerLink: boolean;
}

export interface AuthenticatedSession {
  readonly sessionId: AuthSessionId;
  readonly subject: string;
  readonly method: ServerAuthSessionMethod;
  readonly scopes: ReadonlyArray<AuthEnvironmentScope>;
  readonly proofKeyThumbprint?: string;
  readonly expiresAt?: DateTime.DateTime;
}

const serverAuthInternalErrorContext = {
  cause: Schema.Defect(),
};

export class ServerAuthBootstrapCredentialValidationError extends Schema.TaggedError<ServerAuthBootstrapCredentialValidationError>()(
  "ServerAuthBootstrapCredentialValidationError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to validate bootstrap credential.";
  }
}

export class ServerAuthSessionCredentialValidationError extends Schema.TaggedError<ServerAuthSessionCredentialValidationError>()(
  "ServerAuthSessionCredentialValidationError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to validate session credential.";
  }
}

export class ServerAuthAuthenticatedSessionIssueError extends Schema.TaggedError<ServerAuthAuthenticatedSessionIssueError>()(
  "ServerAuthAuthenticatedSessionIssueError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to issue authenticated session.";
  }
}

export class ServerAuthAuthenticatedAccessTokenIssueError extends Schema.TaggedError<ServerAuthAuthenticatedAccessTokenIssueError>()(
  "ServerAuthAuthenticatedAccessTokenIssueError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to issue authenticated access token.";
  }
}

export class ServerAuthPairingLinkCreationError extends Schema.TaggedError<ServerAuthPairingLinkCreationError>()(
  "ServerAuthPairingLinkCreationError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to create pairing link.";
  }
}

export class ServerAuthPairingLinksListError extends Schema.TaggedError<ServerAuthPairingLinksListError>()(
  "ServerAuthPairingLinksListError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to list pairing links.";
  }
}

export class ServerAuthPairingLinkRevocationError extends Schema.TaggedError<ServerAuthPairingLinkRevocationError>()(
  "ServerAuthPairingLinkRevocationError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to revoke pairing link.";
  }
}

export class ServerAuthSessionTokenIssueError extends Schema.TaggedError<ServerAuthSessionTokenIssueError>()(
  "ServerAuthSessionTokenIssueError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to issue session token.";
  }
}

export class ServerAuthSessionsListError extends Schema.TaggedError<ServerAuthSessionsListError>()(
  "ServerAuthSessionsListError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to list sessions.";
  }
}

export class ServerAuthSessionRevocationError extends Schema.TaggedError<ServerAuthSessionRevocationError>()(
  "ServerAuthSessionRevocationError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to revoke session.";
  }
}

export class ServerAuthOtherSessionsRevocationError extends Schema.TaggedError<ServerAuthOtherSessionsRevocationError>()(
  "ServerAuthOtherSessionsRevocationError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to revoke other sessions.";
  }
}

export class ServerAuthWebSocketTokenIssueError extends Schema.TaggedError<ServerAuthWebSocketTokenIssueError>()(
  "ServerAuthWebSocketTokenIssueError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to issue websocket token.";
  }
}

export class ServerAuthDpopReplayStateRecordError extends Schema.TaggedError<ServerAuthDpopReplayStateRecordError>()(
  "ServerAuthDpopReplayStateRecordError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to record DPoP proof replay state.";
  }
}

export class ServerAuthDpopReplayKeyCalculationError extends Schema.TaggedError<ServerAuthDpopReplayKeyCalculationError>()(
  "ServerAuthDpopReplayKeyCalculationError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to calculate DPoP replay key.";
  }
}

export class ServerAuthLinkedCloudAccountVerificationError extends Schema.TaggedError<ServerAuthLinkedCloudAccountVerificationError>()(
  "ServerAuthLinkedCloudAccountVerificationError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Could not verify the linked cloud account.";
  }
}

export class ServerAuthLinkedCloudAccountReadError extends Schema.TaggedError<ServerAuthLinkedCloudAccountReadError>()(
  "ServerAuthLinkedCloudAccountReadError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Could not read the linked cloud account.";
  }
}

export class ServerAuthLinkedCloudAccountMissingError extends Schema.TaggedError<ServerAuthLinkedCloudAccountMissingError>()(
  "ServerAuthLinkedCloudAccountMissingError",
  {},
) {
  override get message(): string {
    return "Cloud linked user is not installed for this environment.";
  }
}

export class ServerAuthCloudLinkJwtSigningError extends Schema.TaggedError<ServerAuthCloudLinkJwtSigningError>()(
  "ServerAuthCloudLinkJwtSigningError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to sign cloud link JWT.";
  }
}

export class ServerAuthCloudMintPublicKeyMissingError extends Schema.TaggedError<ServerAuthCloudMintPublicKeyMissingError>()(
  "ServerAuthCloudMintPublicKeyMissingError",
  {},
) {
  override get message(): string {
    return "Cloud mint public key is not installed for this environment.";
  }
}

export class ServerAuthCloudRelayIssuerMissingError extends Schema.TaggedError<ServerAuthCloudRelayIssuerMissingError>()(
  "ServerAuthCloudRelayIssuerMissingError",
  {},
) {
  override get message(): string {
    return "Cloud relay issuer is not installed for this environment.";
  }
}

export class ServerAuthCloudHealthJwtSigningError extends Schema.TaggedError<ServerAuthCloudHealthJwtSigningError>()(
  "ServerAuthCloudHealthJwtSigningError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to sign cloud health JWT.";
  }
}

export class ServerAuthCloudMintJwtSigningError extends Schema.TaggedError<ServerAuthCloudMintJwtSigningError>()(
  "ServerAuthCloudMintJwtSigningError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to sign cloud mint JWT.";
  }
}

export class ServerAuthConnectDevicesError extends Schema.TaggedError<ServerAuthConnectDevicesError>()(
  "ServerAuthConnectDevicesError",
  {
    ...serverAuthInternalErrorContext,
  },
) {
  override get message(): string {
    return "Failed to update Connect devices.";
  }
}

export const ServerAuthInternalError = Schema.Union([
  ServerAuthBootstrapCredentialValidationError,
  ServerAuthSessionCredentialValidationError,
  ServerAuthAuthenticatedSessionIssueError,
  ServerAuthAuthenticatedAccessTokenIssueError,
  ServerAuthPairingLinkCreationError,
  ServerAuthPairingLinksListError,
  ServerAuthPairingLinkRevocationError,
  ServerAuthSessionTokenIssueError,
  ServerAuthSessionsListError,
  ServerAuthSessionRevocationError,
  ServerAuthOtherSessionsRevocationError,
  ServerAuthWebSocketTokenIssueError,
  ServerAuthDpopReplayStateRecordError,
  ServerAuthDpopReplayKeyCalculationError,
  ServerAuthLinkedCloudAccountVerificationError,
  ServerAuthLinkedCloudAccountReadError,
  ServerAuthLinkedCloudAccountMissingError,
  ServerAuthCloudLinkJwtSigningError,
  ServerAuthCloudMintPublicKeyMissingError,
  ServerAuthCloudRelayIssuerMissingError,
  ServerAuthCloudHealthJwtSigningError,
  ServerAuthCloudMintJwtSigningError,
  ServerAuthConnectDevicesError,
]);
export type ServerAuthInternalError = typeof ServerAuthInternalError.Type;
export const isServerAuthInternalError = Schema.is(ServerAuthInternalError);

export class ServerAuthMissingCredentialError extends Schema.TaggedError<ServerAuthMissingCredentialError>()(
  "ServerAuthMissingCredentialError",
  {},
) {
  override get message(): string {
    return "Server authentication credential is missing.";
  }
}

export class ServerAuthInvalidCredentialError extends Schema.TaggedError<ServerAuthInvalidCredentialError>()(
  "ServerAuthInvalidCredentialError",
  {
    diagnostic: Schema.optional(Schema.String),
    dpopFailureReason: Schema.optionalKey(DpopFailureReason),
    cause: Schema.optional(Schema.Defect()),
  },
) {
  override get message(): string {
    return "Server authentication credential is invalid.";
  }
}

export const ServerAuthCredentialError = Schema.Union([
  ServerAuthMissingCredentialError,
  ServerAuthInvalidCredentialError,
]);
export type ServerAuthCredentialError = typeof ServerAuthCredentialError.Type;
export const isServerAuthCredentialError = Schema.is(ServerAuthCredentialError);
export const serverAuthCredentialReason = (
  error: ServerAuthCredentialError,
): "missing_credential" | "invalid_credential" =>
  error._tag === "ServerAuthMissingCredentialError" ? "missing_credential" : "invalid_credential";

export const serverAuthDpopFailureReason = (
  error: ServerAuthCredentialError,
): DpopFailureReasonType | undefined =>
  error._tag === "ServerAuthInvalidCredentialError" ? error.dpopFailureReason : undefined;

export class ServerAuthInvalidScopeError extends Schema.TaggedError<ServerAuthInvalidScopeError>()(
  "ServerAuthInvalidScopeError",
  {},
) {
  override get message(): string {
    return "The requested authentication scope is invalid.";
  }
}

export class ServerAuthScopeNotGrantedError extends Schema.TaggedError<ServerAuthScopeNotGrantedError>()(
  "ServerAuthScopeNotGrantedError",
  {},
) {
  override get message(): string {
    return "The requested authentication scope was not granted.";
  }
}

export const ServerAuthInvalidRequestError = Schema.Union([
  ServerAuthInvalidScopeError,
  ServerAuthScopeNotGrantedError,
]);
export type ServerAuthInvalidRequestError = typeof ServerAuthInvalidRequestError.Type;
export const isServerAuthInvalidRequestError = Schema.is(ServerAuthInvalidRequestError);
export const serverAuthInvalidRequestReason = (
  error: ServerAuthInvalidRequestError,
): "invalid_scope" | "scope_not_granted" =>
  error._tag === "ServerAuthInvalidScopeError" ? "invalid_scope" : "scope_not_granted";

/** The credential is fine, but the host has not approved this Connect device yet. */
export class ServerAuthConnectApprovalPendingError extends Schema.TaggedError<ServerAuthConnectApprovalPendingError>()(
  "ServerAuthConnectApprovalPendingError",
  {},
) {
  override get message(): string {
    return "This Connect device is waiting for approval.";
  }
}

export class ServerAuthMcpApprovalCodeError extends Schema.TaggedError<ServerAuthMcpApprovalCodeError>()(
  "ServerAuthMcpApprovalCodeError",
  {
    reason: Schema.Literals([
      "unknown_or_used",
      "not_a_pairing_code",
      "insufficient_scope",
      "wrong_purpose",
    ]),
  },
) {
  override get message(): string {
    return this.reason === "insufficient_scope"
      ? "That pairing code cannot grant this access. It has not been used, so choose an access level it grants, or create a code with the standard scopes."
      : this.reason === "wrong_purpose"
        ? "That Connect credential was not issued for peer linking. It has not been used."
        : this.reason === "not_a_pairing_code"
          ? "That is not a one-time pairing code."
          : "That pairing code is unknown, expired, or already used.";
  }
}

class ServerAuthGrantPurposeMismatchError extends Schema.TaggedError<ServerAuthGrantPurposeMismatchError>()(
  "ServerAuthGrantPurposeMismatchError",
  {},
) {}

export class ServerAuthForbiddenOperationError extends Schema.TaggedError<ServerAuthForbiddenOperationError>()(
  "ServerAuthForbiddenOperationError",
  {},
) {
  override get message(): string {
    return "The current authentication session cannot revoke itself.";
  }
}

export class EnvironmentAuth extends Context.Service<
  EnvironmentAuth,
  {
    readonly getDescriptor: () => Effect.Effect<ServerAuthDescriptor>;
    readonly getSessionState: (
      request: HttpServerRequest.HttpServerRequest,
    ) => Effect.Effect<AuthSessionState, ServerAuthInternalError>;
    readonly createBrowserSession: (
      credential: string,
      requestMetadata: AuthClientMetadata,
      previousSessionToken?: string,
    ) => Effect.Effect<
      {
        readonly response: AuthBrowserSessionResult;
        readonly sessionToken: string;
        readonly cookieName?: string;
        readonly expireNormalCookie?: boolean;
      },
      ServerAuthInvalidCredentialError | ServerAuthInternalError
    >;
    readonly exchangeBootstrapCredentialForAccessToken: (
      credential: string,
      requestedScopes: ReadonlyArray<AuthEnvironmentScope> | undefined,
      requestMetadata: AuthClientMetadata,
      input?: {
        readonly proofKeyThumbprint?: string;
      },
    ) => Effect.Effect<
      AuthAccessTokenResult,
      | ServerAuthInvalidCredentialError
      | ServerAuthInvalidRequestError
      | ServerAuthConnectApprovalPendingError
      | ServerAuthInternalError
    >;
    readonly createPairingLink: (input?: {
      readonly ttl?: Duration.Duration;
      readonly label?: string;
      readonly scopes?: ReadonlyArray<AuthEnvironmentScope>;
      readonly subject?: string;
      readonly proofKeyThumbprint?: string;
      readonly connectDeviceThumbprint?: string;
      readonly purpose?: "startup";
      readonly mcpApproval?: AuthMcpClientAccess;
      readonly requiresConnectApproval?: boolean;
    }) => Effect.Effect<
      IssuedPairingLink,
      ServerAuthInternalError | ManagedLimits.ManagedPolicyRefusedError
    >;
    /**
     * The one-time credential Connect hands a device. With approval required, an untrusted
     * device key gets one that waits for approval, and keeps it across retries.
     */
    readonly issueConnectCredential: (input: {
      readonly proofKeyThumbprint: string;
      readonly requireApproval: boolean;
    }) => Effect.Effect<
      { readonly credential: string; readonly expiresAt: DateTime.Utc },
      ServerAuthInternalError | ManagedLimits.ManagedPolicyRefusedError
    >;
    readonly approveConnectDevice: (
      pairingLinkId: string,
    ) => Effect.Effect<boolean, ServerAuthInternalError>;
    /** Approves the waiting device that shows this code, for hosts without a client at hand. */
    readonly approveConnectDeviceByCode: (
      verificationCode: string,
    ) => Effect.Effect<boolean, ServerAuthInternalError>;
    /** Revokes the one trusted device that shows this code; two that share it are ambiguous. */
    readonly revokeConnectDeviceByCode: (
      verificationCode: string,
    ) => Effect.Effect<"revoked" | "not-found" | "ambiguous", ServerAuthInternalError>;
    readonly listConnectDevices: () => Effect.Effect<
      ReadonlyArray<AuthConnectDevice>,
      ServerAuthInternalError
    >;
    /** Stops trusting a device key and ends the sessions it holds. */
    readonly revokeConnectDevice: (
      proofKeyThumbprint: string,
    ) => Effect.Effect<boolean, ServerAuthInternalError>;
    /** Stops trusting a device key and reports trust, grant, and session revocation counts. */
    readonly revokeConnectDeviceDetailed: (proofKeyThumbprint: string) => Effect.Effect<
      {
        readonly revoked: boolean;
        readonly revokedDevice: boolean;
        readonly revokedGrants: number;
        readonly revokedSessions: number;
      },
      ServerAuthInternalError
    >;
    /** Returns the DPoP proof key thumbprint bound to a session, if any. */
    readonly proofKeyThumbprintOfSession: (
      sessionId: AuthSessionId,
    ) => Effect.Effect<Option.Option<string>, ServerAuthInternalError>;
    /** Returns the Nabla Connect `deviceThumbprint` bound to a session, if any. */
    readonly connectDeviceThumbprintOfSession: (
      sessionId: AuthSessionId,
    ) => Effect.Effect<Option.Option<string>, ServerAuthInternalError>;
    /** Lists all `sessionId -> deviceThumbprint` bindings recorded for Nabla Connect sessions. */
    readonly listConnectSessionBindings: () => Effect.Effect<
      ReadonlyMap<AuthSessionId, string>,
      ServerAuthInternalError
    >;
    /** Whether any Nabla Connect grant or session binding exists for `deviceThumbprint`. */
    readonly hasConnectDeviceBindings: (
      deviceThumbprint: string,
    ) => Effect.Effect<boolean, ServerAuthInternalError>;
    readonly issuePairingCredential: (
      input?: AuthCreatePairingCredentialInput,
    ) => Effect.Effect<
      AuthPairingCredentialResult,
      ServerAuthInternalError | ManagedLimits.ManagedPolicyRefusedError
    >;
    readonly ciRerunApprovals: () => Effect.Effect<ReturnType<typeof makeCiRerunApprovals>>;
    readonly relayApprovals: () => Effect.Effect<ReturnType<typeof makeRelayApprovals>>;
    readonly issueStartupPairingCredential: () => Effect.Effect<
      AuthPairingCredentialResult,
      ServerAuthInternalError
    >;
    readonly listPairingLinks: (input?: {
      readonly excludeSubjects?: ReadonlyArray<string>;
    }) => Effect.Effect<ReadonlyArray<AuthPairingLink>, ServerAuthInternalError>;
    readonly revokePairingLink: (id: string) => Effect.Effect<boolean, ServerAuthInternalError>;
    /**
     * Takes back one unspent Connect credential. A spent one names the session it opened, which
     * carries the credential's id, so its host can tell that session from the device's others.
     */
    readonly withdrawConnectCredential: (
      id: string,
    ) => Effect.Effect<ConnectCredentialWithdrawal, ServerAuthInternalError>;
    readonly issueSession: (input?: {
      readonly ttl?: Duration.Duration;
      readonly subject?: string;
      readonly scopes?: ReadonlyArray<AuthEnvironmentScope>;
      readonly label?: string;
    }) => Effect.Effect<IssuedBearerSession, ServerAuthInternalError>;
    readonly listSessions: () => Effect.Effect<
      ReadonlyArray<AuthClientSession>,
      ServerAuthInternalError
    >;
    readonly revokeSession: (
      sessionId: AuthSessionId,
    ) => Effect.Effect<boolean, ServerAuthInternalError>;
    readonly listClientSessions: (
      currentSessionId: AuthSessionId,
    ) => Effect.Effect<ReadonlyArray<AuthClientSession>, ServerAuthInternalError>;
    readonly revokeClientSession: (
      currentSessionId: AuthSessionId,
      targetSessionId: AuthSessionId,
    ) => Effect.Effect<boolean, ServerAuthForbiddenOperationError | ServerAuthInternalError>;
    readonly revokeOtherClientSessions: (
      currentSessionId: AuthSessionId,
    ) => Effect.Effect<number, ServerAuthInternalError>;
    readonly authenticateHttpRequest: (
      request: HttpServerRequest.HttpServerRequest,
    ) => Effect.Effect<AuthenticatedSession, ServerAuthCredentialError | ServerAuthInternalError>;
    readonly authenticateWebSocketUpgrade: (
      request: HttpServerRequest.HttpServerRequest,
      use: AuthWebSocketTicketUse,
    ) => Effect.Effect<AuthenticatedSession, ServerAuthCredentialError | ServerAuthInternalError>;
    readonly issueWebSocketTicket: (
      session: Pick<AuthenticatedSession, "sessionId" | "proofKeyThumbprint">,
      input?: { readonly use?: AuthWebSocketTicketUse },
    ) => Effect.Effect<AuthWebSocketTicketResult, ServerAuthInternalError>;
    readonly issueStartupPairingUrl: (
      baseUrl: string,
    ) => Effect.Effect<string, ServerAuthInternalError>;
    readonly authenticateMcpClient: (
      request: HttpServerRequest.HttpServerRequest,
    ) => Effect.Effect<McpClientSession, ServerAuthCredentialError | ServerAuthInternalError>;
    readonly issueMcpClientSession: (input: {
      readonly relayIssuer?: string;
      readonly label: string;
      readonly access: AuthMcpClientAccess;
      readonly peerLink: boolean;
      readonly client: AuthClientMetadata;
      readonly connectDeviceThumbprint?: string;
      readonly connectRevocationEpoch?: number;
    }) => Effect.Effect<
      {
        readonly sessionId: AuthSessionId;
        readonly token: string;
        readonly expiresAt: DateTime.DateTime;
      },
      ServerAuthInternalError
    >;
    /**
     * Spends a code covering all granted scopes and returns the level it approves. A level-bound
     * code must name `access`. Rejects desktop grants and leaves refused codes unspent.
     */
    readonly consumeMcpApprovalCode: (
      code: string,
      access: AuthMcpClientAccess,
      options?: { readonly peerLink?: boolean },
    ) => Effect.Effect<
      AuthMcpClientAccess,
      ServerAuthMcpApprovalCodeError | ServerAuthInternalError
    >;
    /**
     * Same as `consumeMcpApprovalCode`, additionally propagating any Nabla Connect
     * `deviceThumbprint` and revocation epoch bound to the consumed grant.
     */
    readonly consumeMcpApprovalCodeWithBinding: (
      code: string,
      access: AuthMcpClientAccess,
      options?: { readonly peerLink?: boolean },
    ) => Effect.Effect<
      {
        readonly access: AuthMcpClientAccess;
        readonly connectDeviceThumbprint?: string;
        readonly connectRevocationEpoch?: number;
      },
      ServerAuthMcpApprovalCodeError | ServerAuthInternalError
    >;
  }
>()("@nabla-engine/server/auth/EnvironmentAuth") {}

type BootstrapExchangeResult = {
  readonly response: AuthBrowserSessionResult;
  readonly sessionToken: string;
  readonly cookieName?: string;
  readonly expireNormalCookie?: boolean;
};

const AUTHORIZATION_PREFIX = "Bearer ";
const DPOP_AUTHORIZATION_PREFIX = "DPoP ";
const WebSocketUpgradeQuery = Schema.Struct({
  wsTicket: Schema.optionalKey(Schema.RedactedFromValue(Schema.String)),
  dpop: Schema.optionalKey(Schema.RedactedFromValue(Schema.String)),
});
const decodeWebSocketUpgradeQuery = Schema.decodeEffect(WebSocketUpgradeQuery);

const bySessionPriority = (left: AuthClientSession, right: AuthClientSession) => {
  const leftCanManage = left.scopes.includes(AuthAccessWriteScope);
  const rightCanManage = right.scopes.includes(AuthAccessWriteScope);
  if (leftCanManage !== rightCanManage) {
    return leftCanManage ? -1 : 1;
  }
  if (left.connected !== right.connected) {
    return left.connected ? -1 : 1;
  }
  return right.issuedAt.epochMilliseconds - left.issuedAt.epochMilliseconds;
};

function toBootstrapExchangeError(
  cause: PairingGrantStore.BootstrapCredentialError,
): ServerAuthInvalidCredentialError | ServerAuthInternalError {
  if (PairingGrantStore.isBootstrapCredentialInternalError(cause)) {
    return new ServerAuthBootstrapCredentialValidationError({ cause });
  }

  return new ServerAuthInvalidCredentialError({
    cause,
  });
}

const rejectMcpClientAudience = <S extends { readonly subject: string }>(session: S) =>
  session.subject === MCP_CLIENT_SUBJECT || session.subject.startsWith(`${MCP_CLIENT_SUBJECT}:`)
    ? Effect.fail(
        new ServerAuthInvalidCredentialError({
          diagnostic: "MCP client sessions are only accepted by the MCP endpoint.",
        }),
      ).pipe(Effect.tap(() => Effect.logWarning("Rejected an MCP client session outside /mcp.")))
    : Effect.succeed(session);

const mapSessionVerificationErrors = <A, R>(
  effect: Effect.Effect<A, SessionStore.SessionCredentialError, R>,
): Effect.Effect<A, ServerAuthInvalidCredentialError | ServerAuthInternalError, R> =>
  effect.pipe(
    Effect.mapError((cause) =>
      SessionStore.isSessionCredentialInvalidError(cause)
        ? new ServerAuthInvalidCredentialError({ cause })
        : new ServerAuthSessionCredentialValidationError({ cause }),
    ),
  );

export function parseBearerToken(request: HttpServerRequest.HttpServerRequest): string | null {
  const header = request.headers["authorization"];
  if (typeof header !== "string" || !/^Bearer /i.test(header)) {
    return null;
  }
  const token = header.slice(AUTHORIZATION_PREFIX.length).trim();
  return token.length > 0 ? token : null;
}

function parseDpopToken(request: HttpServerRequest.HttpServerRequest): string | null {
  const header = request.headers["authorization"];
  if (typeof header !== "string" || !/^DPoP /i.test(header)) {
    return null;
  }
  const token = header.slice(DPOP_AUTHORIZATION_PREFIX.length).trim();
  return token.length > 0 ? token : null;
}

export function selectRequestCredential(
  request: HttpServerRequest.HttpServerRequest,
  cookieName: string,
  legacyCookieName: string | undefined,
) {
  const cookieToken = request.cookies[cookieName];
  if (cookieToken) {
    return { token: cookieToken, source: "cookie" } as const;
  }

  const bearerToken = parseBearerToken(request);
  if (bearerToken !== null) {
    return { token: bearerToken, source: "bearer" } as const;
  }

  const dpopToken = parseDpopToken(request);
  if (dpopToken !== null) {
    return { token: dpopToken, source: "dpop" } as const;
  }

  const legacyToken = legacyCookieName ? request.cookies[legacyCookieName] : undefined;
  if (legacyToken !== undefined) {
    return { token: legacyToken, source: "legacy-cookie" } as const;
  }

  return undefined;
}

type RequestCredentialSource = NonNullable<ReturnType<typeof selectRequestCredential>>["source"];

export const isBrowserCookieCredential = (source: RequestCredentialSource | "dev-cookie") =>
  source === "cookie" || source === "legacy-cookie" || source === "dev-cookie";

function firstHeaderValue(value: string | undefined): string | undefined {
  const first = value?.split(",")[0]?.trim().toLowerCase();
  return first && first.length > 0 ? first : undefined;
}

// Missing Origin allows same-origin reads and non-browser clients; otherwise require
// same-origin Sec-Fetch-Site, this server's host (including X-Forwarded-Host), or a trusted app origin.
function isBrowserOriginAllowed(
  request: HttpServerRequest.HttpServerRequest,
  trustedOrigins: ReadonlySet<string>,
): boolean {
  const origin = request.headers.origin;
  if (origin === undefined) return true;
  if (request.headers["sec-fetch-site"] === "same-origin") return true;
  if (trustedOrigins.has(origin)) return true;
  let originHost: string;
  try {
    originHost = new URL(origin).host.toLowerCase();
  } catch {
    return false;
  }
  if (originHost === "") return false;
  return (
    originHost === firstHeaderValue(request.headers.host) ||
    originHost === firstHeaderValue(request.headers["x-forwarded-host"])
  );
}

const relayApprovalLimits = { perClient: 4, perSource: 8, total: 32 };

// 인가 요청과 승인은 이 엔진 프로세스에만 남긴다. 일반 페어링·로그인 코드와 교환할 수 없다.
function makeRelayApprovals(
  store: PairingGrantStore.PairingGrantStore["Service"],
  policy: ManagedPolicy.ManagedPolicy["Service"],
) {
  type Requester = { readonly clientId: string; readonly source: string };
  const pending = new Map<string, Requester & { request: AuthRelayApproval; code?: string }>();
  const prune = Effect.gen(function* () {
    const now = yield* DateTime.now;
    for (const [id, entry] of pending) {
      if (
        entry.request.expiresAt.epochMilliseconds <= now.epochMilliseconds ||
        !ManagedLimits.allowsConnect(policy)
      )
        pending.delete(id);
    }
    return now;
  });
  const clear = (id: string) =>
    Effect.suspend(() => (pending.delete(id) ? store.notifyAccessChanged : Effect.void));
  return {
    allowed: () => ManagedLimits.allowsConnect(policy),
    list: prune.pipe(Effect.map(() => Array.from(pending.values(), ({ request }) => request))),
    open: Effect.fn("RelayApprovals.open")(function* (
      request: Omit<AuthRelayApproval, "expiresAt">,
      requester: Requester,
    ) {
      const now = yield* prune;
      if (!ManagedLimits.allowsConnect(policy)) return false;
      if (pending.has(request.id)) return true;
      // 검증한 앱과 릴레이가 관측한 출처를 독립적으로 제한한다. 공개 client_id는 공유되므로
      // 같은 출처의 미승인 요청만 교체한다. 출처를 모르면 교체하지 않는다.
      const entries = Array.from(pending.values());
      const sameClient = (entry: Requester) => entry.clientId === requester.clientId;
      const sameSource = (entry: Requester) => entry.source === requester.source;
      const clientFull = entries.filter(sameClient).length >= relayApprovalLimits.perClient;
      const sourceFull = entries.filter(sameSource).length >= relayApprovalLimits.perSource;
      if (clientFull || sourceFull || pending.size >= relayApprovalLimits.total) {
        const oldest = entries.find(
          (entry) =>
            entry.code === undefined &&
            (!clientFull || sameClient(entry)) &&
            requester.source !== "unknown" &&
            sameSource(entry),
        );
        if (!oldest) return false;
        pending.delete(oldest.request.id);
      }
      pending.set(request.id, {
        ...requester,
        request: { ...request, expiresAt: DateTime.add(now, { minutes: 5 }) },
      });
      yield* store.notifyAccessChanged;
      return true;
    }),
    issue: Effect.fn("RelayApprovals.issue")(function* (id: string, access: AuthMcpClientAccess) {
      const token = yield* store.generateRelayToken.pipe(
        Effect.mapError((cause) => new ServerAuthPairingLinkCreationError({ cause })),
      );
      yield* prune;
      const entry = pending.get(id);
      if (!entry || (access !== "read-only" && access !== entry.request.access)) return undefined;
      const credential = mcpApprovalCode(access, token);
      entry.code = credential;
      return {
        id,
        credential,
        access,
        expiresAt: entry.request.expiresAt,
      } satisfies AuthPairingCredentialResult;
    }),
    consume: Effect.fn("RelayApprovals.consume")(function* (
      id: string,
      access: AuthMcpClientAccess,
      code: string,
    ) {
      yield* prune;
      const entry = pending.get(id);
      const parsed = parseMcpApprovalCode(code);
      if (!entry?.code || parsed?.access !== access || parsed.code !== entry.code) return false;
      pending.delete(id);
      yield* store.notifyAccessChanged;
      return true;
    }),
    clear,
  };
}

/** @public */
export const make = Effect.gen(function* () {
  const policy = yield* EnvironmentAuthPolicy.EnvironmentAuthPolicy;
  const bootstrapCredentials = yield* PairingGrantStore.PairingGrantStore;
  const sessions = yield* SessionStore.SessionStore;
  const secretStore = yield* ServerSecretStore.ServerSecretStore;
  const sql = yield* SqlClient.SqlClient;
  const connectBindings = yield* makeNablaConnectBindings(sql);
  const revocationEpochByThumbprint = new Map<string, number>();
  const digest = yield* Digest.Digest;
  const descriptor = yield* policy.getDescriptor();
  const config = yield* ServerConfig.ServerConfig;
  const managedPolicy = yield* ManagedPolicy.ManagedPolicy;
  const devAuth = resolveReusableDevAuth(config);

  const authenticateToken = (
    token: string,
  ): Effect.Effect<
    AuthenticatedSession,
    ServerAuthInvalidCredentialError | ServerAuthInternalError
  > =>
    sessions.verify(token).pipe(
      Effect.tapError((cause) =>
        SessionStore.isSessionCredentialInvalidError(cause)
          ? Effect.logWarning("Rejected authenticated session credential.").pipe(
              Effect.annotateLogs({
                reason: cause.message,
              }),
            )
          : Effect.void,
      ),
      mapSessionVerificationErrors,
      Effect.flatMap(rejectMcpClientAudience),
      Effect.map((session) => ({
        sessionId: session.sessionId,
        subject: session.subject,
        method: session.method,
        scopes: session.scopes,
        ...(session.proofKeyThumbprint ? { proofKeyThumbprint: session.proofKeyThumbprint } : {}),
        ...(session.expiresAt ? { expiresAt: session.expiresAt } : {}),
      })),
    );

  const resolveRequestCredential = (request: HttpServerRequest.HttpServerRequest) => {
    const selectedCredential = selectRequestCredential(
      request,
      sessions.cookieName,
      sessions.legacyCookieName,
    );
    const hasAuthorization = request.headers.authorization !== undefined;
    const devCookieToken = devAuth ? request.cookies[devAuth.cookieName] : undefined;
    return (
      selectedCredential ??
      (!hasAuthorization && devCookieToken !== undefined
        ? { token: devCookieToken, source: "dev-cookie" as const }
        : undefined)
    );
  };

  // Cookies span ports; reject cookie-authenticated requests and sockets from other same-site origins.
  const trustedBrowserOrigins = new Set<string>([
    ...(config.devUrl ? [config.devUrl.origin] : []),
    ...DESKTOP_RENDERER_ORIGINS,
    ...config.devAllowedOrigins,
  ]);

  const authenticateRequest = (
    request: HttpServerRequest.HttpServerRequest,
  ): Effect.Effect<AuthenticatedSession, ServerAuthCredentialError | ServerAuthInternalError> => {
    const dpopToken = parseDpopToken(request);
    const credential = resolveRequestCredential(request);
    if (!credential?.token) {
      return Effect.fail(new ServerAuthMissingCredentialError({}));
    }
    if (
      isBrowserCookieCredential(credential.source) &&
      !isBrowserOriginAllowed(request, trustedBrowserOrigins)
    ) {
      return Effect.fail(
        new ServerAuthInvalidCredentialError({
          diagnostic: "Browser sessions are only accepted from the app's own origin.",
        }),
      );
    }
    return authenticateToken(credential.token).pipe(
      Effect.flatMap((session) => {
        if (session.proofKeyThumbprint) {
          if (!dpopToken || dpopToken !== credential.token) {
            return Effect.fail(
              new ServerAuthInvalidCredentialError({
                diagnostic: "DPoP-bound access token requires DPoP authorization.",
                dpopFailureReason: "invalid_proof",
              }),
            );
          }
          return verifyRequestDpopProof({
            request,
            expectedThumbprint: session.proofKeyThumbprint,
            expectedAccessToken: dpopToken,
          }).pipe(
            Effect.provideService(ServerSecretStore.ServerSecretStore, secretStore),
            Effect.provideService(Digest.Digest, digest),
            Effect.as(session),
          );
        }
        if (dpopToken) {
          return Effect.fail(
            new ServerAuthInvalidCredentialError({
              diagnostic: "DPoP authorization requires a proof-bound access token.",
              dpopFailureReason: "invalid_proof",
            }),
          );
        }
        return Effect.succeed(session);
      }),
    );
  };

  const getSessionState: EnvironmentAuth["Service"]["getSessionState"] = (request) =>
    authenticateRequest(request).pipe(
      Effect.map(
        (session) =>
          ({
            authenticated: true,
            auth: descriptor,
            ...authScopeResponse(session.scopes),
            sessionMethod: session.method,
            ...(session.expiresAt ? { expiresAt: DateTime.toUtc(session.expiresAt) } : {}),
          }) satisfies AuthSessionState,
      ),
      Effect.catchIf(isServerAuthCredentialError, () =>
        Effect.succeed({
          authenticated: false,
          auth: descriptor,
        } satisfies AuthSessionState),
      ),
      Effect.withSpan("EnvironmentAuth.getSessionState"),
    );

  const createBrowserSession: EnvironmentAuth["Service"]["createBrowserSession"] = Effect.fn(
    "EnvironmentAuth.createBrowserSession",
  )(function* (credential, requestMetadata, previousSessionToken) {
    if (devAuth?.matches(credential)) {
      return yield* sessions.verify(credential).pipe(
        mapSessionVerificationErrors,
        Effect.flatMap((session) =>
          DateTime.now.pipe(
            Effect.map(
              (now) =>
                ({
                  response: {
                    authenticated: true,
                    ...authScopeResponse(session.scopes),
                    sessionMethod: session.method,
                    expiresAt: DateTime.toUtc(DateTime.add(now, { days: 30 })),
                  } satisfies AuthBrowserSessionResult,
                  sessionToken: credential,
                  cookieName: devAuth.cookieName,
                  expireNormalCookie: true,
                }) satisfies BootstrapExchangeResult,
            ),
          ),
        ),
        Effect.withSpan("EnvironmentAuth.createBrowserSession"),
      );
    }
    const previousSession =
      previousSessionToken === undefined
        ? undefined
        : yield* sessions.verify(previousSessionToken).pipe(
            Effect.catchIf(SessionStore.isSessionCredentialInvalidError, () => Effect.void),
            Effect.mapError((cause) => new ServerAuthSessionCredentialValidationError({ cause })),
          );
    const grant = yield* bootstrapCredentials
      .consume(credential)
      .pipe(Effect.mapError(toBootstrapExchangeError));
    const session = yield* sessions
      .issue({
        method: "browser-session-cookie",
        subject: grant.subject,
        scopes: grant.scopes,
        ...(previousSession?.method === "browser-session-cookie"
          ? { replaceSessionId: previousSession.sessionId }
          : {}),
        client: {
          ...requestMetadata,
          ...(grant.label ? { label: grant.label } : {}),
        },
      })
      .pipe(Effect.mapError((cause) => new ServerAuthAuthenticatedSessionIssueError({ cause })));
    return {
      response: {
        authenticated: true,
        ...authScopeResponse(session.scopes),
        sessionMethod: session.method,
        expiresAt: DateTime.toUtc(session.expiresAt),
      } satisfies AuthBrowserSessionResult,
      sessionToken: session.token,
    } satisfies BootstrapExchangeResult;
  });

  type ResolvedBootstrapGrant = Pick<
    PairingGrantStore.BootstrapGrant,
    "id" | "scopes" | "subject" | "label"
  > & {
    readonly method: PairingGrantStore.BootstrapGrant["method"] | "reusable-dev-token";
  };
  const resolveBootstrapGrant = (
    credential: string,
    input?: {
      readonly proofKeyThumbprint?: string;
      readonly requestedScopes?: ReadonlyArray<AuthEnvironmentScope>;
      readonly requiredScopes?: ReadonlyArray<AuthEnvironmentScope>;
      /** Only an agent sign-in opts in to spending a code issued for it. */
      readonly mcpApproval?: AuthMcpClientAccess;
      /** Which Nabla Connect grant purpose this consumer accepts. */
      readonly connectGrantPurpose?: "client" | "peer";
      /** Allowed `nabla-connect-peer:<access>` subjects when `connectGrantPurpose === "peer"`. */
      readonly allowedConnectPeerSubjects?: ReadonlyArray<string>;
      /** Shown to approvers when the credential waits on Connect device approval. */
      readonly requestMetadata?: AuthClientMetadata;
    },
  ): Effect.Effect<
    ResolvedBootstrapGrant,
    | ServerAuthInvalidCredentialError
    | ServerAuthInternalError
    | ServerAuthScopeNotGrantedError
    | ServerAuthGrantPurposeMismatchError
    | ServerAuthConnectApprovalPendingError
  > => {
    if (!devAuth?.matches(credential)) {
      return bootstrapCredentials.consume(credential, input).pipe(
        Effect.catchTags({
          BootstrapCredentialConnectApprovalPendingError: (pending) =>
            recordConnectRequest(pending.pairingLinkId, input?.requestMetadata).pipe(
              Effect.andThen(Effect.fail(new ServerAuthConnectApprovalPendingError({}))),
            ),
        }),
        Effect.mapError((cause) =>
          cause._tag === "BootstrapCredentialScopeNotGrantedError"
            ? new ServerAuthScopeNotGrantedError({})
            : cause._tag === "BootstrapCredentialPurposeMismatchError"
              ? new ServerAuthGrantPurposeMismatchError({})
              : cause._tag === "ServerAuthConnectApprovalPendingError" ||
                  cause._tag === "ServerAuthConnectDevicesError"
                ? cause
                : toBootstrapExchangeError(cause),
        ),
      );
    }
    return sessions.verify(credential).pipe(
      mapSessionVerificationErrors,
      Effect.filterOrFail(
        (session) =>
          input?.requiredScopes === undefined ||
          input.requiredScopes.every((scope) => session.scopes.includes(scope)),
        () => new ServerAuthScopeNotGrantedError({}),
      ),
      Effect.map(
        (session) =>
          ({
            method: "reusable-dev-token",
            scopes: session.scopes,
            subject: "reusable-dev-token-child",
          }) satisfies ResolvedBootstrapGrant,
      ),
    );
  };

  // Connect credential issuance, DPoP exchanges and device revocation take turns. Two mints
  // at once would open two requests with one code, and a revoke landing between an exchange
  // spending its credential and trusting the key would be undone by that exchange.
  const connectTrustLock = yield* Semaphore.make(1);

  const exchangeBootstrapCredentialForAccessToken: EnvironmentAuth["Service"]["exchangeBootstrapCredentialForAccessToken"] =
    (credential, requestedScopes, requestMetadata, input) => {
      return resolveBootstrapGrant(credential, {
        ...input,
        connectGrantPurpose: "client",
        requestMetadata,
        ...(requestedScopes !== undefined ? { requestedScopes } : {}),
      }).pipe(
        Effect.catchTags({
          ServerAuthGrantPurposeMismatchError: () =>
            Effect.fail(new ServerAuthScopeNotGrantedError({})),
        }),
        // Every Connect key that gets in is remembered, so turning approval on later
        // keeps the devices already in use and lists them for review.
        Effect.tap((grant) =>
          grant.subject === CLOUD_CONNECT_SUBJECT && input?.proofKeyThumbprint
            ? bootstrapCredentials
                .trustConnectDevice(input.proofKeyThumbprint, requestMetadata)
                .pipe(Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause })))
            : Effect.void,
        ),
        Effect.flatMap((grant) =>
          Effect.gen(function* () {
            const grantedScopes =
              requestedScopes === undefined
                ? grant.scopes
                : [...new Set(requestedScopes)].filter((scope) => grant.scopes.includes(scope));
            if (grantedScopes.length === 0) {
              return yield* new ServerAuthScopeNotGrantedError({});
            }
            const boundDeviceThumbprint =
              grant.id === undefined
                ? Option.none<string>()
                : yield* connectBindings
                    .getGrantDeviceThumbprint(grant.id)
                    .pipe(
                      Effect.mapError(
                        (cause) => new ServerAuthAuthenticatedAccessTokenIssueError({ cause }),
                      ),
                    );
            const issuedSession = yield* sessions
              .issue({
                method: input?.proofKeyThumbprint ? "dpop-access-token" : "bearer-access-token",
                subject: grant.subject,
                scopes: grantedScopes,
                ...(input?.proofKeyThumbprint
                  ? {
                      proofKeyThumbprint: input.proofKeyThumbprint,
                      ttl: Duration.hours(1),
                    }
                  : {}),
                replaceActiveForSubjectAndMethod: grant.method === "desktop-bootstrap",
                ...(Option.isSome(boundDeviceThumbprint) && grant.id !== undefined
                  ? { sessionId: AuthSessionId.make(grant.id) }
                  : {}),
                client: {
                  ...requestMetadata,
                  ...(grant.label ? { label: grant.label } : {}),
                },
              })
              .pipe(
                Effect.mapError(
                  (cause) => new ServerAuthAuthenticatedAccessTokenIssueError({ cause }),
                ),
              );
            if (Option.isSome(boundDeviceThumbprint)) {
              const boundAt = yield* DateTime.now;
              yield* connectBindings
                .bindSession(
                  issuedSession.sessionId,
                  boundDeviceThumbprint.value,
                  boundAt.epochMilliseconds,
                )
                .pipe(
                  Effect.onError(() =>
                    sessions.revoke(issuedSession.sessionId).pipe(Effect.ignore),
                  ),
                  Effect.mapError(
                    (cause) => new ServerAuthAuthenticatedAccessTokenIssueError({ cause }),
                  ),
                );
            }
            return issuedSession;
          }),
        ),
        Effect.flatMap((session) =>
          DateTime.now.pipe(
            Effect.map(
              (now) =>
                ({
                  access_token: session.token,
                  issued_token_type: AuthAccessTokenType,
                  token_type: input?.proofKeyThumbprint ? "DPoP" : "Bearer",
                  expires_in: Math.max(
                    0,
                    Math.floor(
                      (session.expiresAt.epochMilliseconds - now.epochMilliseconds) / 1000,
                    ),
                  ),
                  scope: encodeOAuthScope(session.scopes),
                }) satisfies AuthAccessTokenResult,
            ),
          ),
        ),
        connectTrustLock.withPermits(1),
        Effect.withSpan("EnvironmentAuth.exchangeBootstrapCredentialForAccessToken"),
      );
    };

  const toPairingCredential = (issued: IssuedPairingLink): AuthPairingCredentialResult => ({
    id: issued.id,
    credential: issued.credential,
    ...(issued.label ? { label: issued.label } : {}),
    expiresAt: issued.expiresAt,
  });

  const issuePairingLink = Effect.fn("EnvironmentAuth.issuePairingLink")(
    function* (input: Parameters<EnvironmentAuth["Service"]["createPairingLink"]>[0]) {
      const createdAt = yield* DateTime.now;
      const tokenInput = {
        scopes: input?.scopes ?? AuthStandardClientScopes,
        subject: input?.subject ?? "one-time-token",
        ...(input?.ttl ? { ttl: input.ttl } : {}),
        ...(input?.label ? { label: input.label } : {}),
        ...(input?.proofKeyThumbprint ? { proofKeyThumbprint: input.proofKeyThumbprint } : {}),
        ...(input?.purpose ? { purpose: input.purpose } : {}),
        ...(input?.mcpApproval ? { mcpApproval: input.mcpApproval } : {}),
        ...(input?.requiresConnectApproval ? { requiresConnectApproval: true } : {}),
      };
      const issued =
        input?.connectDeviceThumbprint === undefined
          ? yield* bootstrapCredentials.issueOneTimeToken(tokenInput)
          : yield* Effect.gen(function* () {
              // Ensure lazy binding tables exist before opening the SQLite write transaction.
              yield* connectBindings.ensureTables;
              return yield* connectTrustLock.withPermits(1)(
                sql.withTransaction(
                  Effect.gen(function* () {
                    const created = yield* bootstrapCredentials.issueOneTimeToken(tokenInput);
                    yield* connectBindings.bindGrant(
                      created.id,
                      input.connectDeviceThumbprint!,
                      createdAt.epochMilliseconds,
                    );
                    return created;
                  }),
                ),
              );
            });
      return {
        id: issued.id,
        credential: issued.credential,
        scopes: input?.scopes ?? AuthStandardClientScopes,
        subject: input?.subject ?? "one-time-token",
        ...(issued.label ? { label: issued.label } : {}),
        createdAt: DateTime.toUtc(createdAt),
        expiresAt: DateTime.toUtc(issued.expiresAt),
      } satisfies IssuedPairingLink;
    },
    Effect.mapError((cause) => new ServerAuthPairingLinkCreationError({ cause })),
  );

  const createPairingLink: EnvironmentAuth["Service"]["createPairingLink"] = Effect.fn(
    "EnvironmentAuth.createPairingLink",
  )(function* (input) {
    // The startup link is for a browser on this machine; every other link lets a device pair.
    if (input?.purpose !== "startup" && !ManagedLimits.allowsRemoteClients(managedPolicy)) {
      return yield* ManagedLimits.refuseRemoteClients(
        managedPolicy,
        "so this server cannot create pairing links",
      );
    }
    return yield* issuePairingLink(input);
  });

  const listPairingLinks: EnvironmentAuth["Service"]["listPairingLinks"] = (input) =>
    bootstrapCredentials.listActive().pipe(
      Effect.map((pairingLinks) => {
        const excludedSubjects = input?.excludeSubjects ?? [
          INTERNAL_ADMINISTRATIVE_BOOTSTRAP_SUBJECT,
        ];
        return pairingLinks
          .filter(
            (pairingLink) =>
              !excludedSubjects.includes(pairingLink.subject) &&
              !pairingLink.subject.startsWith(MCP_APPROVAL_SUBJECT_PREFIX),
          )
          .map((link) => ({ ...link, ...authScopeResponse(link.scopes) }))
          .toSorted(
            (left, right) => right.createdAt.epochMilliseconds - left.createdAt.epochMilliseconds,
          );
      }),
      Effect.mapError((cause) => new ServerAuthPairingLinksListError({ cause })),
      Effect.withSpan("EnvironmentAuth.listPairingLinks"),
    );

  const revokePairingLink: EnvironmentAuth["Service"]["revokePairingLink"] = Effect.fn(
    "EnvironmentAuth.revokePairingLink",
  )(
    (id) => connectTrustLock.withPermits(1)(bootstrapCredentials.revoke(id)),
    Effect.mapError((cause) => new ServerAuthPairingLinkRevocationError({ cause })),
  );

  // Under connectTrustLock an exchange has spent, opened and bound its session, or not started.
  const withdrawConnectCredential: EnvironmentAuth["Service"]["withdrawConnectCredential"] =
    Effect.fn("EnvironmentAuth.withdrawConnectCredential")(
      (id) =>
        connectTrustLock.withPermits(1)(
          Effect.gen(function* () {
            const state = yield* bootstrapCredentials.withdrawConnect(id);
            if (state !== "consumed") return { state } satisfies ConnectCredentialWithdrawal;
            const sessionId = AuthSessionId.make(id);
            const [activeSessions, deviceThumbprint] = yield* Effect.all([
              sessions.listActive(),
              connectBindings.getSessionDeviceThumbprint(sessionId),
            ]);
            return {
              state,
              consumedBy: {
                sessionId,
                active: activeSessions.some((session) => session.sessionId === sessionId),
                deviceThumbprint: Option.getOrNull(deviceThumbprint),
              },
            } satisfies ConnectCredentialWithdrawal;
          }),
        ),
      Effect.mapError((cause) => new ServerAuthPairingLinkRevocationError({ cause })),
    );

  const recordConnectRequest = (pairingLinkId: string, client: AuthClientMetadata | undefined) =>
    client === undefined
      ? Effect.void
      : bootstrapCredentials
          .recordConnectRequestClient(pairingLinkId, client)
          .pipe(Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause })));

  const issueConnectCredential: EnvironmentAuth["Service"]["issueConnectCredential"] = Effect.fn(
    "EnvironmentAuth.issueConnectCredential",
  )(function* ({ proofKeyThumbprint, requireApproval }) {
    return yield* issueConnectCredentialLocked({ proofKeyThumbprint, requireApproval }).pipe(
      connectTrustLock.withPermits(1),
    );
  });
  // Untraced: the issueConnectCredential span above already covers it.
  const issueConnectCredentialLocked = Effect.fnUntraced(function* ({
    proofKeyThumbprint,
    requireApproval,
  }: Parameters<EnvironmentAuth["Service"]["issueConnectCredential"]>[0]) {
    const mustWait =
      requireApproval &&
      !(yield* bootstrapCredentials
        .isConnectDeviceTrusted(proofKeyThumbprint)
        .pipe(Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause }))));
    if (mustWait) {
      const pending = yield* bootstrapCredentials
        .findPendingConnect(proofKeyThumbprint)
        .pipe(Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause })));
      if (Option.isSome(pending)) {
        return { credential: pending.value.credential, expiresAt: pending.value.expiresAt };
      }
    }
    const issued = yield* createPairingLink({
      scopes: AuthStandardClientScopes,
      subject: CLOUD_CONNECT_SUBJECT,
      // Long enough for someone to notice the request and approve it.
      ttl: mustWait ? Duration.minutes(10) : Duration.minutes(2),
      label: "Connect",
      proofKeyThumbprint,
      ...(mustWait ? { requiresConnectApproval: true } : {}),
    });
    return { credential: issued.credential, expiresAt: issued.expiresAt };
  });

  const approveConnectDevice: EnvironmentAuth["Service"]["approveConnectDevice"] = (
    pairingLinkId,
  ) =>
    bootstrapCredentials.approveConnectRequest(pairingLinkId).pipe(
      Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause })),
      Effect.withSpan("EnvironmentAuth.approveConnectDevice"),
    );

  const approveConnectDeviceByCode: EnvironmentAuth["Service"]["approveConnectDeviceByCode"] =
    Effect.fn("EnvironmentAuth.approveConnectDeviceByCode")(function* (verificationCode) {
      const wanted = normalizeVerificationCode(verificationCode);
      const links = yield* bootstrapCredentials
        .listActive()
        .pipe(Effect.mapError((cause) => new ServerAuthPairingLinksListError({ cause })));
      const matches = links.filter(
        (link) =>
          link.connectDeviceRequest !== undefined &&
          normalizeVerificationCode(link.connectDeviceRequest.verificationCode) === wanted,
      );
      // Two waiting devices that share a code are ambiguous; approve neither.
      if (matches.length !== 1) return false;
      return yield* approveConnectDevice(matches[0]!.id);
    });

  const listConnectDevices: EnvironmentAuth["Service"]["listConnectDevices"] = () =>
    bootstrapCredentials.listConnectDevices().pipe(
      Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause })),
      Effect.withSpan("EnvironmentAuth.listConnectDevices"),
    );

  const revokeConnectDeviceDetailed: EnvironmentAuth["Service"]["revokeConnectDeviceDetailed"] =
    Effect.fn("EnvironmentAuth.revokeConnectDeviceDetailed")(function* (proofKeyThumbprint) {
      return yield* Effect.uninterruptible(
        Effect.gen(function* () {
          // Ensure lazy Connect binding tables exist before opening the SQLite write transaction.
          yield* connectBindings.ensureTables.pipe(
            Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause })),
          );

          // Keep the atomic SQLite revocation transaction and post-commit epoch/invalidation
          // broadcasts inside one `Effect.uninterruptible` region under `connectTrustLock` so
          // mid-commit HTTP cancellation cannot skip epoch advancement or live `/ws` closure.
          const committed = yield* sql
            .withTransaction(
              Effect.gen(function* () {
                const boundGrantIds = yield* connectBindings
                  .listGrantIdsByDeviceThumbprint(proofKeyThumbprint)
                  .pipe(Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause })));

                const { removedDevice, revokedGrantIds } = yield* bootstrapCredentials
                  .revokeConnectDeviceInTransaction({
                    proofKeyThumbprint,
                    boundGrantIds,
                  })
                  .pipe(Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause })));

                // Revoke ONLY Connect-originated sessions (bound via nabla_connect_session_bindings
                // or Connect subjects with matching proof_key_thumbprint, excluding browser cookies).
                // Plain non-Connect pairing DPoP sessions reusing the same proof key stay untouched.
                const revokedSessionIds = yield* sessions
                  .revokeConnectDeviceInTransaction({
                    deviceThumbprint: proofKeyThumbprint,
                    allowedSubjects: CONNECT_REVOCATION_SUBJECTS,
                    includeConnectBindings: true,
                  })
                  .pipe(
                    Effect.mapError((cause) => new ServerAuthSessionRevocationError({ cause })),
                  );

                yield* connectBindings
                  .deleteGrantBindingsByDeviceThumbprint(proofKeyThumbprint)
                  .pipe(Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause })));
                yield* connectBindings
                  .deleteSessionBindingsByDeviceThumbprint(proofKeyThumbprint)
                  .pipe(
                    Effect.mapError((cause) => new ServerAuthSessionRevocationError({ cause })),
                  );

                return {
                  removedDevice,
                  revokedGrantIds,
                  revokedSessionIds,
                };
              }),
            )
            .pipe(
              Effect.mapError((cause) =>
                isServerAuthInternalError(cause)
                  ? cause
                  : new ServerAuthConnectDevicesError({ cause }),
              ),
            );

          // ONLY AFTER the SQLite transaction commits (still inside `connectTrustLock` and the
          // same `Effect.uninterruptible` region): advance the in-memory revocation epoch and emit
          // store invalidations so live `/ws` sockets close immediately and in-flight MCP OAuth
          // codes cannot complete.
          revocationEpochByThumbprint.set(
            proofKeyThumbprint,
            (revocationEpochByThumbprint.get(proofKeyThumbprint) ?? 0) + 1,
          );
          yield* bootstrapCredentials.notifyConnectDeviceRevoked({
            removedDevice: committed.removedDevice,
            revokedGrantIds: committed.revokedGrantIds,
          });
          yield* sessions.notifyRevoked(committed.revokedSessionIds);

          const revokedGrants = committed.revokedGrantIds.length;
          const revokedSessions = committed.revokedSessionIds.length;
          return {
            revoked: committed.removedDevice || revokedGrants > 0 || revokedSessions > 0,
            revokedDevice: committed.removedDevice,
            revokedGrants,
            revokedSessions,
          };
        }),
      ).pipe(connectTrustLock.withPermits(1));
    });

  const revokeConnectDevice: EnvironmentAuth["Service"]["revokeConnectDevice"] = (
    proofKeyThumbprint,
  ) =>
    revokeConnectDeviceDetailed(proofKeyThumbprint).pipe(
      Effect.map((result) => result.revoked),
      Effect.withSpan("EnvironmentAuth.revokeConnectDevice"),
    );

  const proofKeyThumbprintOfSession: EnvironmentAuth["Service"]["proofKeyThumbprintOfSession"] = (
    sessionId,
  ) =>
    sessions
      .proofKeyThumbprintOf(sessionId)
      .pipe(Effect.mapError((cause) => new ServerAuthSessionRevocationError({ cause })));

  const connectDeviceThumbprintOfSession: EnvironmentAuth["Service"]["connectDeviceThumbprintOfSession"] =
    (sessionId) =>
      connectBindings
        .getSessionDeviceThumbprint(sessionId)
        .pipe(Effect.mapError((cause) => new ServerAuthSessionRevocationError({ cause })));

  const listConnectSessionBindings: EnvironmentAuth["Service"]["listConnectSessionBindings"] = () =>
    connectBindings
      .listAllSessionBindings()
      .pipe(Effect.mapError((cause) => new ServerAuthSessionsListError({ cause })));

  const hasConnectDeviceBindings: EnvironmentAuth["Service"]["hasConnectDeviceBindings"] = (
    deviceThumbprint,
  ) =>
    connectBindings
      .hasDeviceBindings(deviceThumbprint)
      .pipe(Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause })));

  const revokeConnectDeviceByCode: EnvironmentAuth["Service"]["revokeConnectDeviceByCode"] =
    Effect.fn("EnvironmentAuth.revokeConnectDeviceByCode")(function* (verificationCode) {
      const wanted = normalizeVerificationCode(verificationCode);
      const matches = (yield* listConnectDevices()).filter(
        (device) => normalizeVerificationCode(device.verificationCode) === wanted,
      );
      if (matches.length === 0) return "not-found" as const;
      if (matches.length > 1) return "ambiguous" as const;
      yield* revokeConnectDevice(matches[0]!.proofKeyThumbprint);
      return "revoked" as const;
    });

  const issueSession: EnvironmentAuth["Service"]["issueSession"] = (input) =>
    sessions
      .issue({
        subject: input?.subject ?? DEFAULT_SESSION_SUBJECT,
        method: "bearer-access-token",
        scopes: input?.scopes ?? AuthStandardClientScopes,
        client: {
          ...(input?.label ? { label: input.label } : {}),
          deviceType: "bot",
        },
        ...(input?.ttl ? { ttl: input.ttl } : {}),
      })
      .pipe(
        Effect.map(
          (issued) =>
            ({
              sessionId: issued.sessionId,
              token: issued.token,
              method: "bearer-access-token",
              scopes: issued.scopes,
              subject: input?.subject ?? DEFAULT_SESSION_SUBJECT,
              client: issued.client,
              expiresAt: DateTime.toUtc(issued.expiresAt),
            }) satisfies IssuedBearerSession,
        ),
        Effect.mapError((cause) => new ServerAuthSessionTokenIssueError({ cause })),
        Effect.withSpan("EnvironmentAuth.issueSession"),
      );

  const listSessions: EnvironmentAuth["Service"]["listSessions"] = () =>
    sessions.listActive().pipe(
      Effect.map((activeSessions) => activeSessions.toSorted(bySessionPriority)),
      Effect.mapError((cause) => new ServerAuthSessionsListError({ cause })),
      Effect.withSpan("EnvironmentAuth.listSessions"),
    );

  const revokeSession: EnvironmentAuth["Service"]["revokeSession"] = (sessionId) =>
    sessions.revoke(sessionId).pipe(
      Effect.tap((revoked) =>
        revoked
          ? connectBindings.deleteSessionBinding(sessionId).pipe(
              Effect.catch((cause) =>
                Effect.logWarning("Failed to clean up Connect session binding.", {
                  sessionId,
                  cause,
                }),
              ),
            )
          : Effect.void,
      ),
      Effect.mapError((cause) => new ServerAuthSessionRevocationError({ cause })),
      Effect.withSpan("EnvironmentAuth.revokeSession"),
    );

  const revokeOtherSessionsExcept = (sessionId: AuthSessionId) =>
    sessions.revokeAllExcept(sessionId).pipe(
      Effect.mapError((cause) => new ServerAuthOtherSessionsRevocationError({ cause })),
      Effect.withSpan("EnvironmentAuth.revokeOtherSessionsExcept"),
    );

  const issuePairingCredential: EnvironmentAuth["Service"]["issuePairingCredential"] = (input) =>
    createPairingLink({
      scopes: input?.access
        ? mcpClientScopes(input.access)
        : (input?.scopes ?? AuthStandardClientScopes),
      subject: "one-time-token",
      ...(input?.label ? { label: input.label } : {}),
      ...(input?.access ? { mcpApproval: input.access } : {}),
    }).pipe(
      Effect.map((issued) => ({
        ...toPairingCredential(issued),
        ...(input?.access ? { access: input.access } : {}),
      })),
      Effect.withSpan("EnvironmentAuth.issuePairingCredential"),
    );

  const issueStartupPairingCredential: EnvironmentAuth["Service"]["issueStartupPairingCredential"] =
    () => {
      // Unguarded: startup already refused auth policies the managed policy leaves out.
      const fallback = issuePairingLink({
        scopes: AuthStandardClientScopes,
        subject: INTERNAL_ADMINISTRATIVE_BOOTSTRAP_SUBJECT,
        purpose: "startup",
      }).pipe(Effect.map(toPairingCredential));
      if (!devAuth) {
        return fallback.pipe(Effect.withSpan("EnvironmentAuth.issueStartupPairingCredential"));
      }
      return sessions.verify(devAuth.credential).pipe(
        Effect.map(
          (session) =>
            ({
              id: session.sessionId,
              credential: devAuth.credential,
              label: "Reusable dev token",
              expiresAt: DateTime.toUtc(session.expiresAt ?? REUSABLE_DEV_SESSION_EXPIRES_AT),
            }) satisfies AuthPairingCredentialResult,
        ),
        Effect.catch((cause) =>
          SessionStore.isSessionCredentialInvalidError(cause)
            ? fallback
            : Effect.fail(new ServerAuthPairingLinkCreationError({ cause })),
        ),
        Effect.withSpan("EnvironmentAuth.issueStartupPairingCredential"),
      );
    };

  const listClientSessions: EnvironmentAuth["Service"]["listClientSessions"] = (currentSessionId) =>
    listSessions().pipe(
      Effect.map((clientSessions) =>
        clientSessions.map((clientSession): AuthClientSession => ({
          ...clientSession,
          ...authScopeResponse(clientSession.scopes),
          current: clientSession.sessionId === currentSessionId,
        })),
      ),
      Effect.withSpan("EnvironmentAuth.listClientSessions"),
    );

  const revokeClientSession: EnvironmentAuth["Service"]["revokeClientSession"] = Effect.fn(
    "EnvironmentAuth.revokeClientSession",
  )(function* (currentSessionId, targetSessionId) {
    if (currentSessionId === targetSessionId) {
      return yield* new ServerAuthForbiddenOperationError({});
    }
    const proofKeyThumbprint = yield* sessions
      .proofKeyThumbprintOf(targetSessionId)
      .pipe(Effect.mapError((cause) => new ServerAuthSessionRevocationError({ cause })));
    // A Connect device would otherwise mint itself a new session right away.
    if (Option.isSome(proofKeyThumbprint)) {
      const currentProofKey = yield* sessions
        .proofKeyThumbprintOf(currentSessionId)
        .pipe(Effect.mapError((cause) => new ServerAuthSessionRevocationError({ cause })));
      if (Option.getOrUndefined(currentProofKey) !== proofKeyThumbprint.value) {
        const targetSession = (yield* listSessions()).find(
          (session) => session.sessionId === targetSessionId,
        );
        const isConnectSession =
          targetSession !== undefined &&
          (isNablaConnectClientSession(targetSession) ||
            Option.isSome(yield* connectDeviceThumbprintOfSession(targetSessionId)));
        if (isConnectSession) {
          return yield* revokeConnectDevice(proofKeyThumbprint.value);
        }
      }
    }
    return yield* revokeSession(targetSessionId);
  });

  const revokeOtherClientSessions: EnvironmentAuth["Service"]["revokeOtherClientSessions"] =
    Effect.fn("EnvironmentAuth.revokeOtherClientSessions")(function* (currentSessionId) {
      const currentProofKey = yield* sessions
        .proofKeyThumbprintOf(currentSessionId)
        .pipe(Effect.mapError((cause) => new ServerAuthOtherSessionsRevocationError({ cause })));
      return yield* Effect.gen(function* () {
        yield* bootstrapCredentials
          .revokeConnectDevicesExcept(Option.getOrNull(currentProofKey))
          .pipe(Effect.mapError((cause) => new ServerAuthConnectDevicesError({ cause })));
        return yield* revokeOtherSessionsExcept(currentSessionId);
      }).pipe(connectTrustLock.withPermits(1));
    });

  const issueStartupPairingUrl: EnvironmentAuth["Service"]["issueStartupPairingUrl"] = (baseUrl) =>
    issueStartupPairingCredential().pipe(
      Effect.map((issued) => {
        const url = new URL(baseUrl);
        url.pathname = "/pair";
        url.searchParams.delete("token");
        url.hash = new URLSearchParams([["token", issued.credential]]).toString();
        return url.toString();
      }),
      Effect.withSpan("EnvironmentAuth.issueStartupPairingUrl"),
    );

  // Only the RPC socket's ticket is bound to the client's proof key. The media
  // routes reuse one ticket across <img>, EventSource and several sockets, and
  // each of those would need its own single-use proof.
  const issueWebSocketTicket: EnvironmentAuth["Service"]["issueWebSocketTicket"] = (
    session,
    input,
  ) =>
    sessions
      .issueWebSocketToken(session.sessionId, {
        ...(input?.use ? { audience: input.use } : {}),
        ...(input?.use === "rpc" && session.proofKeyThumbprint
          ? { proofKeyThumbprint: session.proofKeyThumbprint }
          : {}),
      })
      .pipe(
        Effect.mapError((cause) => new ServerAuthWebSocketTokenIssueError({ cause })),
        Effect.map(
          (issued) =>
            ({
              ticket: Redacted.make(issued.token),
              expiresAt: DateTime.toUtc(issued.expiresAt),
            }) satisfies AuthWebSocketTicketResult,
        ),
        Effect.withSpan("EnvironmentAuth.issueWebSocketTicket"),
      );

  const authenticateHttpRequest: EnvironmentAuth["Service"]["authenticateHttpRequest"] = (
    request,
  ) =>
    authenticateRequest(request).pipe(Effect.withSpan("EnvironmentAuth.authenticateHttpRequest"));

  const authenticateWebSocketUpgrade: EnvironmentAuth["Service"]["authenticateWebSocketUpgrade"] =
    Effect.fn("EnvironmentAuth.authenticateWebSocketUpgrade")(function* (request, use) {
      const accessMode = yield* NablaRemoteAccess.currentRequestAccessMode(request);
      // Nabla Connect (Mode 3 & Mode 4, D684 §4.1) requires a dedicated RPC-audience wsTicket
      // on `/ws` upgrades; raw Bearer/DPoP headers and media/unscoped tickets are rejected.
      const requireConnectRpcTicket = use === "rpc" && isConnectAccessMode(accessMode);
      const url = requestUrl(request);
      if (Option.isSome(url)) {
        const query = yield* decodeWebSocketUpgradeQuery(
          Object.fromEntries(url.value.searchParams),
        ).pipe(Effect.orDie);
        const websocketTicket = query.wsTicket && Redacted.value(query.wsTicket);
        if (websocketTicket && websocketTicket.trim().length > 0) {
          const session = yield* sessions
            .verifyWebSocketToken(websocketTicket)
            .pipe(mapSessionVerificationErrors, Effect.flatMap(rejectMcpClientAudience));
          if (requireConnectRpcTicket && session.audience !== "rpc") {
            return yield* new ServerAuthInvalidCredentialError({
              diagnostic: "Nabla Connect RPC WebSocket requires an RPC-audience wsTicket.",
            });
          }
          if (session.audience !== undefined && session.audience !== use) {
            return yield* new ServerAuthInvalidCredentialError({
              diagnostic: `WebSocket ticket was issued for the ${session.audience} route.`,
            });
          }
          if (session.proofKeyThumbprint) {
            // WebSocket clients cannot set headers, so the proof travels in the query.
            // The proof hashes the ticket; consuming its jti prevents replay after first use.
            // Only encrypted transport prevents an active interceptor from racing that use.
            const proof = request.headers.dpop ?? (query.dpop && Redacted.value(query.dpop));
            if (!proof) {
              return yield* new ServerAuthInvalidCredentialError({
                diagnostic: "DPoP-bound WebSocket ticket requires a DPoP proof.",
                dpopFailureReason: "invalid_proof",
              });
            }
            yield* verifyRequestDpopProof({
              request,
              proof,
              expectedThumbprint: session.proofKeyThumbprint,
              expectedAccessToken: websocketTicket,
            }).pipe(
              Effect.provideService(ServerSecretStore.ServerSecretStore, secretStore),
              Effect.provideService(Digest.Digest, digest),
            );
          }
          return {
            sessionId: session.sessionId,
            subject: session.subject,
            method: session.method,
            scopes: session.scopes,
            ...(session.proofKeyThumbprint
              ? { proofKeyThumbprint: session.proofKeyThumbprint }
              : {}),
            ...(session.expiresAt ? { expiresAt: session.expiresAt } : {}),
          };
        }
      }

      if (requireConnectRpcTicket) {
        return yield* new ServerAuthMissingCredentialError({});
      }

      return yield* authenticateRequest(request);
    });

  const authenticateMcpClient: EnvironmentAuth["Service"]["authenticateMcpClient"] = (request) => {
    if (relayMcpIssuer(request) && !ManagedLimits.allowsConnect(managedPolicy)) {
      return Effect.fail(
        new ServerAuthInvalidCredentialError({ diagnostic: "Connect is disabled by policy." }),
      );
    }
    const token = parseBearerToken(request);
    if (token === null) return Effect.fail(new ServerAuthMissingCredentialError({}));
    return sessions.verify(token).pipe(
      mapSessionVerificationErrors,
      Effect.flatMap((session) =>
        session.subject === mcpSubject(relayMcpIssuer(request)) &&
        session.method === "bearer-access-token"
          ? Effect.succeed({
              sessionId: session.sessionId,
              label: session.client.label ?? "MCP client",
              access: session.scopes.includes(AuthOrchestrationOperateScope)
                ? (session.runtimeModeCeiling ?? "approval-required")
                : "read-only",
              peerLink: session.peerLink === true,
            } satisfies McpClientSession)
          : Effect.fail(
              new ServerAuthInvalidCredentialError({
                diagnostic: "Only MCP client sessions are accepted here.",
              }),
            ),
      ),
      Effect.withSpan("EnvironmentAuth.authenticateMcpClient"),
    );
  };

  const issueMcpClientSession: EnvironmentAuth["Service"]["issueMcpClientSession"] = (input) => {
    const issueCore = Effect.gen(function* () {
      if (input.relayIssuer && !ManagedLimits.allowsConnect(managedPolicy)) {
        return yield* new ServerAuthSessionTokenIssueError({
          cause: new Error("Connect is disabled by policy."),
        });
      }
      if (input.connectDeviceThumbprint !== undefined) {
        const currentEpoch = revocationEpochByThumbprint.get(input.connectDeviceThumbprint) ?? 0;
        if (
          input.connectRevocationEpoch !== undefined &&
          currentEpoch !== input.connectRevocationEpoch
        ) {
          return yield* new ServerAuthSessionTokenIssueError({
            cause: new Error("Connect device was revoked before MCP authorization completed."),
          });
        }
      }
      const issued = yield* sessions
        .issue({
          subject: mcpSubject(input.relayIssuer),
          method: "bearer-access-token",
          scopes: mcpClientScopes(input.access),
          ttl: input.relayIssuer ? Duration.minutes(30) : MCP_CLIENT_SESSION_TTL,
          ...(input.access === "read-only" ? {} : { runtimeModeCeiling: input.access }),
          peerLink: input.peerLink,
          client: { ...input.client, label: input.label, deviceType: "bot" },
        })
        .pipe(Effect.mapError((cause) => new ServerAuthSessionTokenIssueError({ cause })));
      if (input.connectDeviceThumbprint !== undefined) {
        const now = yield* DateTime.now;
        yield* connectBindings
          .bindSession(issued.sessionId, input.connectDeviceThumbprint, now.epochMilliseconds)
          .pipe(
            Effect.onError(() => sessions.revoke(issued.sessionId).pipe(Effect.ignore)),
            Effect.mapError((cause) => new ServerAuthSessionTokenIssueError({ cause })),
          );
      }
      return {
        sessionId: issued.sessionId,
        token: issued.token,
        expiresAt: issued.expiresAt,
      };
    });
    return (
      input.connectDeviceThumbprint !== undefined
        ? connectTrustLock.withPermits(1)(issueCore)
        : issueCore
    ).pipe(Effect.withSpan("EnvironmentAuth.issueMcpClientSession"));
  };

  const consumeMcpApprovalCodeWithBinding: EnvironmentAuth["Service"]["consumeMcpApprovalCodeWithBinding"] =
    (code, access, options) =>
      connectTrustLock
        .withPermits(1)(
          resolveBootstrapGrant(code.trim(), {
            requiredScopes: mcpClientScopes(access),
            mcpApproval: access,
            ...(options?.peerLink === true
              ? {
                  connectGrantPurpose: "peer" as const,
                  allowedConnectPeerSubjects: allowedConnectPeerSubjectsFor(access),
                }
              : {}),
          }).pipe(
            Effect.catchTags({
              ServerAuthInvalidCredentialError: () =>
                Effect.fail(new ServerAuthMcpApprovalCodeError({ reason: "unknown_or_used" })),
              ServerAuthConnectApprovalPendingError: () =>
                Effect.fail(new ServerAuthMcpApprovalCodeError({ reason: "unknown_or_used" })),
              ServerAuthScopeNotGrantedError: () =>
                Effect.fail(new ServerAuthMcpApprovalCodeError({ reason: "insufficient_scope" })),
              ServerAuthGrantPurposeMismatchError: () =>
                Effect.fail(new ServerAuthMcpApprovalCodeError({ reason: "wrong_purpose" })),
            }),
            Effect.flatMap((grant) =>
              Effect.gen(function* () {
                if (grant.method !== "one-time-token" && grant.method !== "reusable-dev-token") {
                  return yield* new ServerAuthMcpApprovalCodeError({
                    reason: "not_a_pairing_code",
                  });
                }
                const resolvedAccess = mcpApprovalLevel(grant.subject) ?? access;
                if (grant.id === undefined) {
                  return { access: resolvedAccess };
                }
                const boundThumbprint = yield* connectBindings
                  .getGrantDeviceThumbprint(grant.id)
                  .pipe(
                    Effect.mapError(
                      (cause) => new ServerAuthBootstrapCredentialValidationError({ cause }),
                    ),
                  );
                if (Option.isNone(boundThumbprint)) {
                  return { access: resolvedAccess };
                }
                return {
                  access: resolvedAccess,
                  connectDeviceThumbprint: boundThumbprint.value,
                  connectRevocationEpoch:
                    revocationEpochByThumbprint.get(boundThumbprint.value) ?? 0,
                };
              }),
            ),
          ),
        )
        .pipe(Effect.withSpan("EnvironmentAuth.consumeMcpApprovalCodeWithBinding"));

  const consumeMcpApprovalCode: EnvironmentAuth["Service"]["consumeMcpApprovalCode"] = (
    code,
    access,
    options,
  ) =>
    consumeMcpApprovalCodeWithBinding(code, access, options).pipe(
      Effect.map((result) => result.access),
      Effect.withSpan("EnvironmentAuth.consumeMcpApprovalCode"),
    );

  yield* revokePairedClientsThePolicyDisallows(managedPolicy, {
    sessions,
    pairingLinks: bootstrapCredentials,
  });

  const ciRerunApprovals = makeCiRerunApprovals(bootstrapCredentials.notifyAccessChanged);
  const relayApprovals = makeRelayApprovals(bootstrapCredentials, managedPolicy);
  return EnvironmentAuth.of({
    ciRerunApprovals: Effect.fn("EnvironmentAuth.ciRerunApprovals")(() =>
      Effect.succeed(ciRerunApprovals),
    ),
    relayApprovals: Effect.fn("EnvironmentAuth.relayApprovals")(() =>
      Effect.succeed(relayApprovals),
    ),
    getDescriptor: Effect.fn("EnvironmentAuth.getDescriptor")(function () {
      return Effect.succeed(descriptor);
    }),
    getSessionState,
    createBrowserSession,
    exchangeBootstrapCredentialForAccessToken,
    createPairingLink,
    issueConnectCredential,
    approveConnectDevice,
    approveConnectDeviceByCode,
    listConnectDevices,
    revokeConnectDevice,
    revokeConnectDeviceDetailed,
    proofKeyThumbprintOfSession,
    connectDeviceThumbprintOfSession,
    listConnectSessionBindings,
    hasConnectDeviceBindings,
    revokeConnectDeviceByCode,
    issuePairingCredential,
    issueStartupPairingCredential,
    listPairingLinks,
    revokePairingLink,
    withdrawConnectCredential,
    issueSession,
    listSessions,
    revokeSession,
    listClientSessions,
    revokeClientSession,
    revokeOtherClientSessions,
    authenticateHttpRequest,
    authenticateWebSocketUpgrade,
    issueWebSocketTicket,
    issueStartupPairingUrl,
    authenticateMcpClient,
    issueMcpClientSession,
    consumeMcpApprovalCode,
    consumeMcpApprovalCodeWithBinding,
  });
});

const isMcpClientAccess = Schema.is(AuthMcpClientAccess);

const normalizeVerificationCode = (code: string) => code.toUpperCase().replace(/[^0-9A-Z]/g, "");

const MCP_ACCESS_ORDER: ReadonlyArray<AuthMcpClientAccess> = [
  "read-only",
  "approval-required",
  "auto-accept-edits",
  "auto",
  "full-access",
];

const allowedConnectPeerSubjectsFor = (access: AuthMcpClientAccess): ReadonlyArray<string> => {
  const minIndex = MCP_ACCESS_ORDER.indexOf(access);
  return MCP_ACCESS_ORDER.slice(Math.max(0, minIndex)).map(
    (level) => `${NABLA_CONNECT_PEER_SUBJECT_PREFIX}${level}`,
  );
};

/** The level an approval code's subject names, or undefined for any other code. */
const mcpApprovalLevel = (subject: string): AuthMcpClientAccess | undefined => {
  const level = subject.startsWith(MCP_APPROVAL_SUBJECT_PREFIX)
    ? subject.slice(MCP_APPROVAL_SUBJECT_PREFIX.length)
    : undefined;
  return isMcpClientAccess(level) ? level : undefined;
};

/** Subjects of sessions and links a pairing link created, keyed by how the client paired. */
const LINK_PAIRED_SUBJECTS = { link: "one-time-token", connect: CLOUD_CONNECT_SUBJECT } as const;

/**
 * Revokes sessions and unused links from pairing the policy no longer allows, so a policy rolled
 * out to a machine that already had phones paired takes effect on the next start.
 */
const revokePairedClientsThePolicyDisallows = Effect.fn(
  "EnvironmentAuth.revokePairedClientsThePolicyDisallows",
)(function* (
  policy: ManagedPolicy.ManagedPolicy["Service"],
  stores: {
    readonly sessions: SessionStore.SessionStore["Service"];
    readonly pairingLinks: PairingGrantStore.PairingGrantStore["Service"];
  },
) {
  const remoteAllowed = ManagedLimits.allowsRemoteClients(policy);
  const disallowed = new Set<string>();
  if (!remoteAllowed) {
    disallowed.add(LINK_PAIRED_SUBJECTS.link);
    disallowed.add(EMBED_SUBJECT);
    disallowed.add(NABLA_CONNECT_CLIENT_SUBJECT);
  }
  if (!ManagedLimits.allowsConnect(policy)) disallowed.add(LINK_PAIRED_SUBJECTS.connect);
  if (disallowed.size === 0) return;
  const sessions = (yield* stores.sessions.listActive()).filter(
    (session) =>
      disallowed.has(session.subject) ||
      session.subject.startsWith(`${MCP_CLIENT_SUBJECT}:https://`) ||
      (!ManagedLimits.allowsConnect(policy) &&
        session.subject.startsWith(`${MCP_CLIENT_SUBJECT}:`)) ||
      // The startup link also pairs browsers on this machine; only a device elsewhere goes.
      (!remoteAllowed &&
        session.subject === INTERNAL_ADMINISTRATIVE_BOOTSTRAP_SUBJECT &&
        session.client.ipAddress !== undefined &&
        !isLocalLoopbackHost(session.client.ipAddress)),
  );
  const links = (yield* stores.pairingLinks.listActive()).filter(
    (link) =>
      disallowed.has(link.subject) ||
      // Approval codes and Connect peer grants let an agent elsewhere sign in, as plain codes do.
      (!remoteAllowed &&
        (link.subject.startsWith(MCP_APPROVAL_SUBJECT_PREFIX) ||
          link.subject.startsWith(NABLA_CONNECT_PEER_SUBJECT_PREFIX))),
  );
  yield* Effect.forEach(sessions, (session) => stores.sessions.revoke(session.sessionId), {
    discard: true,
  });
  yield* Effect.forEach(links, (link) => stores.pairingLinks.revoke(link.id), { discard: true });
  if (sessions.length > 0 || links.length > 0) {
    yield* Effect.logInfo("Revoked clients the managed policy does not allow.", {
      sessions: sessions.length,
      pairingLinks: links.length,
    });
  }
});

export const layer = Layer.effect(EnvironmentAuth, make).pipe(
  Layer.provideMerge(PairingGrantStore.layer),
  Layer.provideMerge(SessionStore.layer),
  Layer.provideMerge(EnvironmentAuthPolicy.layer),
);

const layerStorage = Layer.mergeAll(ServerSecretStore.layer, SqlitePersistence.layerCliConfig);

export const layerRuntime = layer.pipe(
  Layer.provideMerge(ManagedPolicy.layer),
  Layer.provideMerge(layerStorage),
  Layer.provideMerge(ServerEnvironment.layerIdentity),
);

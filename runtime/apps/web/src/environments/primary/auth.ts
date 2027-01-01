import type {
  AuthBrowserSessionResult,
  AuthClientMetadata,
  AuthConnectDeviceRequest,
  AuthEnvironmentScope,
  ServerAuthSessionMethod,
  AuthSessionId,
  AuthSessionState,
} from "@nabla-engine/contracts";
import { EnvironmentHttpCommonError, PRIMARY_LOCAL_ENVIRONMENT_ID } from "@nabla-engine/contracts";
import type { EnvironmentHttpCommonError as EnvironmentHttpCommonErrorType } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Schema from "effect/Schema";
import { HttpClientError } from "effect/http";

import {
  getPairingTokenFromUrl,
  stripPairingTokenFromUrl as stripPairingTokenUrl,
} from "@nabla-engine/shared/remote";

import { PrimaryEnvironmentHttpClient } from "./httpClient";
import { stripRuntimeBasePath } from "../../lib/basePath";
import { isNativeRuntime } from "../../nabla/native/mode";
import { runPrimaryHttp } from "../../lib/runtime";

const PrimaryEnvironmentRequestOperation = Schema.Literals([
  "fetch-session-state",
  "exchange-bootstrap-credential",
  "fetch-environment-descriptor",
  "create-pairing-credential",
  "list-pairing-links",
  "revoke-pairing-link",
  "list-client-sessions",
  "revoke-client-session",
  "revoke-other-client-sessions",
]);
type PrimaryEnvironmentRequestOperation = typeof PrimaryEnvironmentRequestOperation.Type;

export class PrimaryEnvironmentRequestError extends Schema.TaggedError<PrimaryEnvironmentRequestError>()(
  "PrimaryEnvironmentRequestError",
  {
    operation: PrimaryEnvironmentRequestOperation,
    status: Schema.Number,
    pairingLinkId: Schema.optional(Schema.String),
    sessionId: Schema.optional(Schema.String),
    cause: Schema.Defect(),
  },
) {
  static fromCause(input: {
    readonly operation: PrimaryEnvironmentRequestOperation;
    readonly cause: unknown;
    readonly pairingLinkId?: string;
    readonly sessionId?: string;
  }): PrimaryEnvironmentRequestError {
    const status = readHttpApiStatus(input.cause) ?? 500;
    return new PrimaryEnvironmentRequestError({
      operation: input.operation,
      status,
      ...(input.pairingLinkId !== undefined ? { pairingLinkId: input.pairingLinkId } : {}),
      ...(input.sessionId !== undefined ? { sessionId: input.sessionId } : {}),
      cause: input.cause,
    });
  }

  override get message(): string {
    return `Primary environment request failed during ${this.operation} (HTTP ${this.status}).`;
  }
}

const isPrimaryEnvironmentRequestError = Schema.is(PrimaryEnvironmentRequestError);

export class PrimaryEnvironmentPairingCredentialRejectedError extends Schema.TaggedError<PrimaryEnvironmentPairingCredentialRejectedError>()(
  "PrimaryEnvironmentPairingCredentialRejectedError",
  {
    providedLength: Schema.Number,
    cause: Schema.Defect(),
  },
) {
  override get message(): string {
    return "Invalid pairing token. Check the token and try again.";
  }
}

const isPrimaryEnvironmentPairingCredentialRejectedError = Schema.is(
  PrimaryEnvironmentPairingCredentialRejectedError,
);

export class PrimaryEnvironmentAuthSessionTimeoutError extends Schema.TaggedError<PrimaryEnvironmentAuthSessionTimeoutError>()(
  "PrimaryEnvironmentAuthSessionTimeoutError",
  {
    timeoutMs: Schema.Number,
    elapsedMs: Schema.Number,
  },
) {
  override get message(): string {
    return "Timed out waiting for authenticated session after bootstrap.";
  }
}

const isPrimaryEnvironmentAuthSessionTimeoutError = Schema.is(
  PrimaryEnvironmentAuthSessionTimeoutError,
);

export class PrimaryEnvironmentPairingCredentialRequiredError extends Schema.TaggedError<PrimaryEnvironmentPairingCredentialRequiredError>()(
  "PrimaryEnvironmentPairingCredentialRequiredError",
  {
    providedLength: Schema.Number,
  },
) {
  override get message(): string {
    return "Enter a pairing token to continue.";
  }
}

const isPrimaryEnvironmentPairingCredentialRequiredError = Schema.is(
  PrimaryEnvironmentPairingCredentialRequiredError,
);

const isEnvironmentHttpCommonError = Schema.is(EnvironmentHttpCommonError);

export const PAIRING_ERROR_MESSAGES = {
  credentialRequired: "Enter a pairing token to continue.",
  credentialRejected: "Invalid pairing token. Check the token and try again.",
  credentialForbidden:
    "This pairing token isn't allowed here. Request a new pairing link and try again.",
  unreachable: "Couldn't reach this environment. Check that it's running and try again.",
  timeout: "Pairing timed out. Try again or reload the app.",
  requestFailed: "Couldn't pair with this environment. Try again or reload the app.",
  generic: "Couldn't pair with this environment. Check your token and try again.",
} as const;

export type PairingErrorMessage =
  (typeof PAIRING_ERROR_MESSAGES)[keyof typeof PAIRING_ERROR_MESSAGES];

const KNOWN_PAIRING_ERROR_MESSAGES: ReadonlySet<string> = new Set(
  Object.values(PAIRING_ERROR_MESSAGES),
);

export interface PairingFailurePresentation {
  readonly message: PairingErrorMessage;
  readonly detail?: string;
}

const MAX_ERROR_DETAIL_LENGTH = 2_000;
const URL_TOKEN_PARAM_PATTERN = /([?&#](?:token|credential|code)=)[^&#\s]+/gi;

function clipErrorDetail(text: string): string {
  const redacted = text.trim().replace(URL_TOKEN_PARAM_PATTERN, "$1[redacted]");
  if (redacted.length <= MAX_ERROR_DETAIL_LENGTH) {
    return redacted;
  }
  return `${redacted.slice(0, MAX_ERROR_DETAIL_LENGTH - 1).trimEnd()}…`;
}

export function extractRawErrorDetail(error: unknown): string | undefined {
  if (error instanceof Error) {
    const message = error.message.trim();
    if (message.length > 0) {
      return clipErrorDetail(message);
    }
    const stack = typeof error.stack === "string" ? error.stack.trim() : "";
    if (stack.length > 0) {
      return clipErrorDetail(stack);
    }
    return error.name && error.name !== "Error" ? clipErrorDetail(error.name) : undefined;
  }

  if (typeof error === "string") {
    const trimmed = error.trim();
    return trimmed.length > 0 ? clipErrorDetail(trimmed) : undefined;
  }

  if (typeof error === "object" && error !== null) {
    const record = error as Record<string, unknown>;
    for (const key of ["detail", "message", "error"] as const) {
      const value = record[key];
      if (typeof value === "string" && value.trim().length > 0) {
        return clipErrorDetail(value);
      }
    }
    const safeSummary: Record<string, string | number> = {};
    for (const key of ["_tag", "code", "reason", "status", "traceId"] as const) {
      const value = record[key];
      if (typeof value === "string" || typeof value === "number") {
        safeSummary[key] = value;
      }
    }
    if (Object.keys(safeSummary).length > 0) {
      return clipErrorDetail(JSON.stringify(safeSummary));
    }
  }

  return undefined;
}

export function isKnownPairingErrorMessage(message: string): message is PairingErrorMessage {
  return KNOWN_PAIRING_ERROR_MESSAGES.has(message);
}

export function describePrimaryAuthError(error: unknown): PairingFailurePresentation {
  if (isPrimaryEnvironmentPairingCredentialRequiredError(error)) {
    return { message: PAIRING_ERROR_MESSAGES.credentialRequired };
  }

  if (isPrimaryEnvironmentPairingCredentialRejectedError(error)) {
    return { message: PAIRING_ERROR_MESSAGES.credentialRejected };
  }

  const detail = extractRawErrorDetail(error);

  if (isPrimaryEnvironmentAuthSessionTimeoutError(error)) {
    return {
      message: PAIRING_ERROR_MESSAGES.timeout,
      ...(detail && detail !== PAIRING_ERROR_MESSAGES.timeout ? { detail } : {}),
    };
  }

  if (isPrimaryEnvironmentRequestError(error)) {
    let message: PairingErrorMessage = PAIRING_ERROR_MESSAGES.requestFailed;
    if (error.status === 401) {
      message = PAIRING_ERROR_MESSAGES.credentialRejected;
    } else if (error.status === 403) {
      message = PAIRING_ERROR_MESSAGES.credentialForbidden;
    } else if (isTransportError(error.cause)) {
      message = PAIRING_ERROR_MESSAGES.unreachable;
    }
    return {
      message,
      ...(detail && detail !== message ? { detail } : {}),
    };
  }

  if (
    error instanceof TypeError ||
    (error instanceof DOMException && error.name === "AbortError")
  ) {
    return {
      message: PAIRING_ERROR_MESSAGES.unreachable,
      ...(detail && detail !== PAIRING_ERROR_MESSAGES.unreachable ? { detail } : {}),
    };
  }

  return {
    message: PAIRING_ERROR_MESSAGES.generic,
    ...(detail && detail !== PAIRING_ERROR_MESSAGES.generic ? { detail } : {}),
  };
}

export interface ServerPairingLinkRecord {
  readonly id: string;
  readonly scopes: ReadonlyArray<AuthEnvironmentScope>;
  readonly subject: string;
  readonly label?: string;
  readonly createdAt: string;
  readonly expiresAt: string;
  readonly connectDeviceRequest?: AuthConnectDeviceRequest;
}

export interface ServerClientSessionRecord {
  readonly sessionId: AuthSessionId;
  readonly subject: string;
  readonly scopes: ReadonlyArray<AuthEnvironmentScope>;
  readonly method: ServerAuthSessionMethod;
  readonly client: AuthClientMetadata;
  readonly issuedAt: string;
  readonly expiresAt: string;
  readonly lastConnectedAt: string | null;
  readonly connected: boolean;
  readonly current: boolean;
}

type ServerAuthGateState =
  | {
      status: "authenticated";
      /** Nabla let the person in and the engine has not confirmed the session yet (D783). */
      presumed?: true;
    }
  | {
      status: "requires-auth";
      auth: AuthSessionState["auth"];
      errorMessage?: string;
      errorDetail?: string;
    };

let bootstrapPromise: Promise<ServerAuthGateState> | null = null;
let resolvedAuthenticatedGateState: ServerAuthGateState | null = null;
let explicitPairingRequested = false;
let nativeCredentialSource: (() => Promise<string>) | null = null;
let nativeSignInPresumed = false;
const AUTH_SESSION_ESTABLISH_TIMEOUT_MS = 2_000;
const AUTH_SESSION_ESTABLISH_STEP_MS = 100;

export function peekPairingTokenFromUrl(): string | null {
  return getPairingTokenFromUrl(new URL(window.location.href));
}

export function stripPairingTokenFromUrl() {
  const url = new URL(window.location.href);
  const next = stripPairingTokenUrl(url);
  if (next.toString() === url.toString()) {
    return;
  }
  window.history.replaceState(window.history.state, document.title, next.toString());
}

export function takePairingTokenFromUrl(): string | null {
  const token = peekPairingTokenFromUrl();
  if (!token) {
    return null;
  }
  stripPairingTokenFromUrl();
  return token;
}

function getDesktopBootstrapCredential(): string | null {
  // DesktopBackendConfiguration gives primary and WSL the same bootstrap token.
  const bootstraps = window.desktopBridge?.getLocalEnvironmentBootstraps() ?? [];
  const primary = bootstraps.find((entry) => entry.id === PRIMARY_LOCAL_ENVIRONMENT_ID);
  return typeof primary?.bootstrapToken === "string" && primary.bootstrapToken.length > 0
    ? primary.bootstrapToken
    : null;
}

export async function fetchSessionState(): Promise<AuthSessionState> {
  return retryTransientBootstrap(async () => {
    try {
      return await runPrimaryHttp(
        PrimaryEnvironmentHttpClient.pipe(
          Effect.flatMap((client) => client.auth.session({ headers: {} })),
        ),
      );
    } catch (error) {
      throw PrimaryEnvironmentRequestError.fromCause({
        operation: "fetch-session-state",
        cause: error,
      });
    }
  });
}

function readHttpApiStatus(error: unknown): number | null {
  if (isEnvironmentHttpCommonError(error)) {
    return readEnvironmentHttpErrorStatus(error);
  }
  return HttpClientError.isHttpClientError(error) && error.response !== undefined
    ? error.response.status
    : null;
}

function readEnvironmentHttpErrorStatus(error: EnvironmentHttpCommonErrorType): number {
  switch (error._tag) {
    case "EnvironmentRequestInvalidError":
      return 400;
    case "EnvironmentAuthInvalidError":
      return 401;
    case "EnvironmentScopeRequiredError":
    case "EnvironmentOperationForbiddenError":
    case "EnvironmentConnectApprovalPendingError":
      return 403;
    case "EnvironmentResourceNotFoundError":
      return 404;
    case "EnvironmentInternalError":
      return 500;
  }
}

async function exchangeBootstrapCredential(credential: string): Promise<AuthBrowserSessionResult> {
  return retryTransientBootstrap(async () => {
    try {
      return await runPrimaryHttp(
        PrimaryEnvironmentHttpClient.pipe(
          Effect.flatMap((client) => client.auth.browserSession({ payload: { credential } })),
        ),
      );
    } catch (error) {
      if (
        isEnvironmentHttpCommonError(error) &&
        error._tag === "EnvironmentAuthInvalidError" &&
        error.reason === "invalid_credential"
      ) {
        throw new PrimaryEnvironmentPairingCredentialRejectedError({
          providedLength: credential.length,
          cause: error,
        });
      }
      throw PrimaryEnvironmentRequestError.fromCause({
        operation: "exchange-bootstrap-credential",
        cause: error,
      });
    }
  });
}

async function waitForAuthenticatedSessionAfterBootstrap(): Promise<AuthSessionState> {
  const startedAt = Date.now();

  while (true) {
    const session = await fetchSessionState();
    if (session.authenticated) {
      return session;
    }

    const elapsedMs = Date.now() - startedAt;
    if (elapsedMs >= AUTH_SESSION_ESTABLISH_TIMEOUT_MS) {
      throw new PrimaryEnvironmentAuthSessionTimeoutError({
        timeoutMs: AUTH_SESSION_ESTABLISH_TIMEOUT_MS,
        elapsedMs,
      });
    }

    await waitForBootstrapRetry(AUTH_SESSION_ESTABLISH_STEP_MS);
  }
}

const TRANSIENT_BOOTSTRAP_STATUS_CODES = new Set([502, 503, 504]);
const BOOTSTRAP_RETRY_TIMEOUT_MS = 15_000;
const BOOTSTRAP_RETRY_STEP_MS = 500;

async function retryTransientBootstrap<T>(operation: () => Promise<T>): Promise<T> {
  const startedAt = Date.now();
  while (true) {
    try {
      return await operation();
    } catch (error) {
      if (!isTransientBootstrapError(error)) {
        throw error;
      }

      if (Date.now() - startedAt >= BOOTSTRAP_RETRY_TIMEOUT_MS) {
        throw error;
      }

      await waitForBootstrapRetry(BOOTSTRAP_RETRY_STEP_MS);
    }
  }
}

function waitForBootstrapRetry(delayMs: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, delayMs);
  });
}

function isTransientBootstrapError(error: unknown): boolean {
  if (isPrimaryEnvironmentRequestError(error)) {
    return TRANSIENT_BOOTSTRAP_STATUS_CODES.has(error.status) || isTransportError(error.cause);
  }

  if (error instanceof TypeError) {
    return true;
  }

  return error instanceof DOMException && error.name === "AbortError";
}

function isTransportError(error: unknown): boolean {
  return HttpClientError.isHttpClientError(error) && error.reason._tag === "TransportError";
}

async function bootstrapServerAuth(urlCredential: string | null): Promise<ServerAuthGateState> {
  const currentSession = await fetchSessionState();
  if (currentSession.authenticated && !urlCredential) {
    return { status: "authenticated" };
  }

  const bootstrapCredential = urlCredential ?? getDesktopBootstrapCredential();
  const readCredential = bootstrapCredential
    ? () => Promise.resolve(bootstrapCredential)
    : nativeCredentialSource;
  if (!readCredential) {
    return {
      status: "requires-auth",
      auth: currentSession.auth,
    };
  }

  let credential: string;
  try {
    credential = await readCredential();
  } catch (error) {
    if (isNativeRuntime()) {
      return {
        status: "requires-auth",
        auth: currentSession.auth,
        errorMessage: error instanceof Error ? error.message : PAIRING_ERROR_MESSAGES.generic,
      };
    }
    const failure = describePrimaryAuthError(error);
    return {
      status: "requires-auth",
      auth: currentSession.auth,
      errorMessage: failure.message,
      ...(failure.detail ? { errorDetail: failure.detail } : {}),
    };
  }

  try {
    const exchanged = await exchangeBootstrapCredential(credential);
    // Nabla's same-origin bootstrap sets the session cookie before returning `authenticated: true`.
    if (!(isNativeRuntime() && exchanged.authenticated === true)) {
      await waitForAuthenticatedSessionAfterBootstrap();
    }
    return { status: "authenticated" };
  } catch (error) {
    const failure = describePrimaryAuthError(error);
    return {
      status: "requires-auth",
      auth: currentSession.auth,
      errorMessage: failure.message,
      ...(failure.detail ? { errorDetail: failure.detail } : {}),
    };
  }
}

export async function submitServerAuthCredential(credential: string): Promise<void> {
  const trimmedCredential = credential.trim();
  if (!trimmedCredential) {
    throw new PrimaryEnvironmentPairingCredentialRequiredError({
      providedLength: credential.length,
    });
  }

  resolvedAuthenticatedGateState = null;
  await exchangeBootstrapCredential(trimmedCredential);
  await waitForAuthenticatedSessionAfterBootstrap();
  resolvedAuthenticatedGateState = { status: "authenticated" };
  bootstrapPromise = null;
  explicitPairingRequested = false;
  if (!isNativeRuntime()) stripPairingTokenFromUrl();
}

export async function resolveInitialServerAuthGateState(): Promise<ServerAuthGateState> {
  // Nabla: inside Nabla's page the address is Nabla's, so the gate never reads it.
  const native = isNativeRuntime();
  // Preserve explicit grant replacement across the auth-gate reload triggered by token removal.
  if (native || stripRuntimeBasePath(window.location.pathname).replace(/\/+$/, "") !== "/pair") {
    explicitPairingRequested = false;
  } else if (peekPairingTokenFromUrl()) {
    explicitPairingRequested = true;
  }
  if (explicitPairingRequested) {
    const currentSession = await fetchSessionState();
    return { status: "requires-auth", auth: currentSession.auth };
  }

  const urlCredential = native ? null : takePairingTokenFromUrl();
  const previousPromise = bootstrapPromise;
  if (urlCredential) {
    resolvedAuthenticatedGateState = null;
  } else {
    if (previousPromise) {
      return previousPromise;
    }

    if (resolvedAuthenticatedGateState?.status === "authenticated") {
      return resolvedAuthenticatedGateState;
    }
  }

  const nextPromise = previousPromise
    ? previousPromise
        .catch(() => undefined)
        .then(() => {
          resolvedAuthenticatedGateState = null;
          return bootstrapServerAuth(urlCredential);
        })
    : bootstrapServerAuth(urlCredential);
  bootstrapPromise = nextPromise;
  return nextPromise
    .then((result) => {
      if (bootstrapPromise === nextPromise && result.status === "authenticated") {
        resolvedAuthenticatedGateState = result;
      }
      return result;
    })
    .finally(() => {
      if (bootstrapPromise === nextPromise) {
        bootstrapPromise = null;
      }
    });
}

/**
 * Nabla: where its native mount takes a fresh sign-in ticket whenever this page has no session
 * (D685 Milestone 3). The gate asks for one only after the session check says it is signed out.
 */
export function setNativeCredentialSource(source: (() => Promise<string>) | null): void {
  nativeCredentialSource = source;
}

/**
 * Nabla: its page has let the person in, so the chat's routes may show what this browser remembers
 * before the engine can confirm the session (D783). The sign-in still checks it, and its answer
 * replaces this one; nothing is asked of the engine until then.
 */
export function presumeNativeServerAuth(): void {
  nativeSignInPresumed = true;
}

/** The gate the routes read: the engine's answer, or Nabla's own while the engine still starts. */
export async function resolveRouteServerAuthGateState(): Promise<ServerAuthGateState> {
  return nativeSignInPresumed && isNativeRuntime() && resolvedAuthenticatedGateState === null
    ? { status: "authenticated", presumed: true }
    : resolveInitialServerAuthGateState();
}

/** Nabla: forgets the settled gate, so the next route load checks the session and signs in again. */
export function resetNativeServerAuth(): void {
  bootstrapPromise = null;
  resolvedAuthenticatedGateState = null;
  nativeSignInPresumed = false;
}

export function __resetServerAuthBootstrapForTests() {
  bootstrapPromise = null;
  resolvedAuthenticatedGateState = null;
  nativeSignInPresumed = false;
  explicitPairingRequested = false;
}

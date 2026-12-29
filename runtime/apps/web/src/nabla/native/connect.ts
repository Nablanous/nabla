import {
  type ConnectionCatalogEntry,
  connectionRoutes,
  EnvironmentRegistry,
  routeHttpBaseUrl,
  type SupervisorConnectionState,
} from "@nabla-engine/client-runtime/connection";
import {
  createRuntimeCommand,
  runAtomCommand,
  squashAtomCommandFailure,
} from "@nabla-engine/client-runtime/state/runtime";
import { EnvironmentId } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as SubscriptionRef from "effect/SubscriptionRef";

import { environmentCatalog } from "../../connection/catalog";
import { connectPairing } from "../../connection/onboarding";
import { connectionAtomRuntime } from "../../connection/runtime";
import { appAtomRegistry } from "../../rpc/atomRegistry";
import { readPrimaryEnvironmentId } from "../../state/environments";

/** Pairs a computer over Nabla Connect's local loopback proxy (D684). */
export interface NablaConnectPairRequest {
  readonly proxyOrigin: string;
  readonly credential: string;
  readonly label?: string;
  readonly environmentId?: string;
}

/** Disconnects and removes a paired computer's environment (D684). */
export interface NablaConnectUnpairRequest {
  readonly environmentId: string;
}

export type NablaConnectResult =
  | { readonly ok: true; readonly environmentId: string }
  | { readonly ok: false; readonly error: string };

const MAX_CREDENTIAL_LENGTH = 4096;
const MAX_LABEL_LENGTH = 256;
const MAX_ENVIRONMENT_ID_LENGTH = 256;
// `http://127.0.0.1:<port>` only: no path, query, credentials, newline, or other host.
const CONNECT_PROXY_ORIGIN_PATTERN = /^http:\/\/127\.0\.0\.1:([1-9]\d{0,4})$/;

export function isValidConnectProxyOrigin(value: unknown): value is string {
  if (typeof value !== "string") return false;
  const match = CONNECT_PROXY_ORIGIN_PATTERN.exec(value);
  if (match === null) return false;
  const port = Number(match[1]);
  return Number.isInteger(port) && port >= 1 && port <= 65535;
}

function boundedText(value: unknown, max: number): string | undefined | null {
  if (value === undefined) return undefined;
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 && trimmed.length <= max ? trimmed : null;
}

/** The pair request Nabla sent, checked as strictly as the wire version was, else null. */
export function readConnectPairRequest(input: unknown): NablaConnectPairRequest | null {
  if (typeof input !== "object" || input === null) return null;
  const record = input as Record<string, unknown>;
  if (!isValidConnectProxyOrigin(record.proxyOrigin)) return null;
  const credential = boundedText(record.credential, MAX_CREDENTIAL_LENGTH);
  const label = boundedText(record.label, MAX_LABEL_LENGTH);
  const environmentId = boundedText(record.environmentId, MAX_ENVIRONMENT_ID_LENGTH);
  if (!credential || label === null || environmentId === null) return null;
  return {
    proxyOrigin: record.proxyOrigin,
    credential,
    ...(label === undefined ? {} : { label }),
    ...(environmentId === undefined ? {} : { environmentId }),
  };
}

export function readConnectUnpairRequest(input: unknown): NablaConnectUnpairRequest | null {
  if (typeof input !== "object" || input === null) return null;
  const environmentId = boundedText(
    (input as Record<string, unknown>).environmentId,
    MAX_ENVIRONMENT_ID_LENGTH,
  );
  return environmentId ? { environmentId } : null;
}

/** Never lets a request remove the local primary environment, even when it names it. */
export function makeConnectUnpairHandler(deps: {
  readonly readPrimaryEnvironmentId: () => string | null;
  readonly removeEnvironment: (environmentId: string) => Promise<NablaConnectResult>;
}): (request: NablaConnectUnpairRequest) => Promise<NablaConnectResult> {
  return async (request) => {
    const primaryId = deps.readPrimaryEnvironmentId();
    if (primaryId !== null && request.environmentId === primaryId) {
      return { ok: false, error: "Cannot remove the local primary environment." };
    }
    return deps.removeEnvironment(request.environmentId);
  };
}

function failureText(result: Parameters<typeof squashAtomCommandFailure>[0], fallback: string) {
  const error = squashAtomCommandFailure(result);
  return error instanceof Error ? error.message : fallback;
}

export async function pairConnectEnvironment(
  request: NablaConnectPairRequest,
): Promise<NablaConnectResult> {
  const result = await runAtomCommand(
    appAtomRegistry,
    connectPairing,
    {
      host: request.proxyOrigin,
      pairingCode: request.credential,
      ...(request.label === undefined ? {} : { label: request.label }),
      ...(request.environmentId === undefined
        ? {}
        : { expectedEnvironmentId: EnvironmentId.make(request.environmentId) }),
    },
    { reportFailure: false },
  );
  return result._tag === "Success"
    ? { ok: true, environmentId: result.value }
    : { ok: false, error: failureText(result, "Failed to pair remote environment.") };
}

/** What pairing with a connected computer would do for Chat now: add its server, or repair it. */
export type ConnectPairingNeed = "add" | "renew" | "none";

/**
 * A saved server needs a new pairing when Connect reaches it on another port, or when it refused
 * the saved sign-in. One the person disconnected needs none: pairing would switch it on again.
 */
export function savedServerPairingNeed(
  entry: ConnectionCatalogEntry,
  state: SupervisorConnectionState,
  proxyOrigin: string,
): ConnectPairingNeed {
  if (!entry.enabled) return "none";
  const proxies = connectionRoutes(entry)
    .map((route) => routeHttpBaseUrl(route)?.replace(/\/$/u, ""))
    .filter(isValidConnectProxyOrigin);
  const moved = proxies.length > 0 && !proxies.includes(proxyOrigin);
  const refused = state.phase === "blocked" && state.lastFailure?.reason === "authentication";
  return moved || refused ? "renew" : "none";
}

const readPairingNeed = createRuntimeCommand(connectionAtomRuntime, {
  label: "nabla:connect:pairing-need",
  execute: Effect.fn(function* (input: {
    readonly environmentId: EnvironmentId;
    readonly proxyOrigin: string;
  }) {
    const registry = yield* EnvironmentRegistry.EnvironmentRegistry;
    const entry = (yield* SubscriptionRef.get(registry.entries)).get(input.environmentId);
    if (entry === undefined) return "add" as const;
    const state = yield* registry.state(input.environmentId);
    return savedServerPairingNeed(entry, state, input.proxyOrigin);
  }),
});

export async function connectPairingNeed(
  environmentId: string,
  proxyOrigin: string,
): Promise<ConnectPairingNeed> {
  const result = await runAtomCommand(
    appAtomRegistry,
    readPairingNeed,
    { environmentId: EnvironmentId.make(environmentId), proxyOrigin },
    { reportFailure: false },
  );
  return result._tag === "Success" ? result.value : "none";
}

export const unpairConnectEnvironment = makeConnectUnpairHandler({
  readPrimaryEnvironmentId,
  removeEnvironment: async (environmentId) => {
    const result = await runAtomCommand(
      appAtomRegistry,
      environmentCatalog.remove,
      EnvironmentId.make(environmentId),
      { reportFailure: false },
    );
    return result._tag === "Success"
      ? { ok: true, environmentId }
      : { ok: false, error: failureText(result, "Failed to unpair remote environment.") };
  },
});

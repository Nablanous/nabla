// @effect-diagnostics-next-line nodeBuiltinImport:off -- Constant-time comparison of the per-boot Connect tunnel secret uses Node's crypto.timingSafeEqual.
import * as NodeCrypto from "node:crypto";
import {
  classifyNablaRemoteMode,
  hasConnectTunnelHeader,
  isProxiedRequest,
  type NablaRemoteAccess as RemoteAccess,
  type NablaRemoteAccessMode,
  type NablaRemoteRefusalReason,
  nablaRefusalBody,
  nablaRemoteRefusal,
  singleConnectTunnelHeader,
} from "@nabla-engine/shared/nablaRemoteAccess";
import { X_NABLA_RUNTIME_REMOTE_HEADER } from "@nabla-engine/shared/runtimeBasePath";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as Digest from "effect/crypto/Digest";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Hex from "effect/encoding/Hex";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import { HttpRouter, HttpServerRequest, HttpServerResponse } from "effect/http";

import * as ServerConfig from "../config.ts";
import * as NablaConfig from "./NablaConfig.ts";

// A ticket lives two minutes and Nabla asks for one per Chat tab load, so this is far above use.
const MAX_REMEMBERED_TICKETS = 64;

/** Per-request classified access mode propagated from `layerGate` to downstream routes & auth. */
const NablaRequestAccessMode = Context.Reference<NablaRemoteAccessMode | undefined>(
  "@nabla-engine/server/nabla/NablaRemoteAccess/RequestAccessMode",
  { defaultValue: () => undefined },
);

const requestAccessModes = new WeakMap<object, NablaRemoteAccessMode>();

/** Records the classified Nabla access mode on both the Effect request and its raw source object. */
const markRequestAccessMode = (
  request: HttpServerRequest.HttpServerRequest,
  mode: NablaRemoteAccessMode,
): void => {
  requestAccessModes.set(request, mode);
  if (typeof request.source === "object" && request.source !== null) {
    requestAccessModes.set(request.source, mode);
  }
};

/** Reads the classified Nabla access mode attached to this request, if classified by `layerGate`. */
const requestAccessMode = (
  request: HttpServerRequest.HttpServerRequest,
): NablaRemoteAccessMode | undefined => {
  const direct = requestAccessModes.get(request);
  if (direct !== undefined) return direct;
  if (typeof request.source === "object" && request.source !== null) {
    return requestAccessModes.get(request.source);
  }
  return undefined;
};

/** Reads the classified Nabla access mode from the request marker or the current fiber context. */
export const currentRequestAccessMode = (
  request: HttpServerRequest.HttpServerRequest,
): Effect.Effect<NablaRemoteAccessMode | undefined> => {
  const marked = requestAccessMode(request);
  return marked !== undefined
    ? Effect.succeed(marked)
    : Effect.map(Effect.serviceOption(NablaRequestAccessMode), Option.getOrUndefined);
};

const sha256Buffer = (value: string): Buffer =>
  NodeCrypto.createHash("sha256").update(value, "utf8").digest();

const timingSafeEqualString = (presented: string, expected: string): boolean =>
  NodeCrypto.timingSafeEqual(sha256Buffer(presented), sha256Buffer(expected));

/**
 * Remote browsers over the owner's tailnet (interface 6b, D667) and Nabla Connect device-to-device
 * access (D684). Built once with the Nabla services, so the embed ticket route (built per request)
 * and the browser sign-in share what it remembers.
 */
export class NablaRemoteAccess extends Context.Service<
  NablaRemoteAccess,
  {
    /** Undefined while D667 remote browser access is off. */
    readonly access: RemoteAccess | undefined;
    /** Remembers a credential the embed ticket issued, while remote access is on. */
    readonly remember: (credential: string, expiresAt: DateTime.DateTime) => Effect.Effect<void>;
    /** Whether the credential is one remembered and unexpired; forgets it either way. */
    readonly take: (credential: string) => Effect.Effect<boolean>;
    /** Why the 4-mode gate (D667 remote browser + D684 Connect) refuses this request, or undefined. */
    readonly refusal: (
      request: HttpServerRequest.HttpServerRequest,
    ) => Effect.Effect<NablaRemoteRefusalReason | undefined>;
    /** Classifies the request into its 4-mode access category and computes any gate refusal. */
    readonly classify: (request: HttpServerRequest.HttpServerRequest) => Effect.Effect<{
      readonly mode: NablaRemoteAccessMode | "untrusted_peer";
      readonly refusal: NablaRemoteRefusalReason | undefined;
    }>;
  }
>()("@nabla-engine/server/nabla/NablaRemoteAccess") {}

const make = Effect.gen(function* () {
  const config = yield* NablaConfig.NablaConfig;
  const digest = yield* Digest.Digest;
  const fileSystem = yield* FileSystem.FileSystem;
  const access = config.remote;
  const connectDirectMode = config.connectDirectMode ?? "off";
  const connectTunnelSecretFile = config.connectTunnelSecretFile;
  // Digest of the credential -> expiry in epoch milliseconds, oldest first.
  const tickets = new Map<string, number>();
  const keyOf = (credential: string) =>
    digest
      .digest(Digest.sha256, new TextEncoder().encode(credential))
      .pipe(Effect.map((bytes) => Hex.encode(new Uint8Array(bytes))));
  const prune = (now: number) => {
    for (const [key, expiresAt] of tickets) {
      if (expiresAt <= now) tickets.delete(key);
    }
  };

  const verifyTunnelSecret = (
    request: HttpServerRequest.HttpServerRequest,
  ): Effect.Effect<boolean> => {
    if (connectTunnelSecretFile === undefined) return Effect.succeed(false);
    const presented = singleConnectTunnelHeader(request.headers);
    if (presented === undefined) return Effect.succeed(false);
    return fileSystem.readFileString(connectTunnelSecretFile).pipe(
      Effect.map((content) => {
        const expected = content.trim();
        return expected.length > 0 && timingSafeEqualString(presented, expected);
      }),
      Effect.orElseSucceed(() => false),
    );
  };

  const serverConfig = yield* Effect.serviceOption(ServerConfig.ServerConfig);
  const runtimeBasePath = Option.isSome(serverConfig)
    ? (serverConfig.value.runtimeBasePath ?? "")
    : "";
  const trackTickets = access !== undefined || runtimeBasePath.length > 0;
  const remember: NablaRemoteAccess["Service"]["remember"] = (credential, expiresAt) =>
    !trackTickets
      ? Effect.void
      : Effect.gen(function* () {
          const key = yield* keyOf(credential);
          prune(yield* Clock.currentTimeMillis);
          tickets.delete(key);
          tickets.set(key, DateTime.toEpochMillis(expiresAt));
          while (tickets.size > MAX_REMEMBERED_TICKETS) {
            const oldest = tickets.keys().next();
            if (oldest.done === true) break;
            tickets.delete(oldest.value);
          }
        });

  const take: NablaRemoteAccess["Service"]["take"] = (credential) =>
    !trackTickets
      ? Effect.succeed(false)
      : Effect.gen(function* () {
          const key = yield* keyOf(credential);
          const now = yield* Clock.currentTimeMillis;
          const expiresAt = tickets.get(key);
          tickets.delete(key);
          prune(now);
          return expiresAt !== undefined && expiresAt > now;
        });

  const classify: NablaRemoteAccess["Service"]["classify"] = Effect.fn(
    "NablaRemoteAccess.classify",
  )(function* (request) {
    const peerAddress = Option.getOrUndefined(request.peerAddress);
    const mode = classifyNablaRemoteMode(
      { peerAddress, headers: request.headers },
      connectDirectMode,
    );
    const tunnelSecretValid =
      mode === "connect_tunneled" && hasConnectTunnelHeader(request.headers)
        ? yield* verifyTunnelSecret(request)
        : false;
    const reason = nablaRemoteRefusal(
      {
        method: request.method,
        path: request.url,
        upgrade: request.headers.upgrade !== undefined,
        peerAddress,
        headers: request.headers,
      },
      access,
      {
        directMode: connectDirectMode,
        tunnelSecretValid,
      },
    );
    return { mode, refusal: reason };
  });

  const refusal: NablaRemoteAccess["Service"]["refusal"] = Effect.fn("NablaRemoteAccess.refusal")(
    function* (request) {
      return (yield* classify(request)).refusal;
    },
  );

  return NablaRemoteAccess.of({ access, remember, take, refusal, classify });
});

export const layer = Layer.effect(NablaRemoteAccess, make);

const refusedResponse = (access: RemoteAccess | undefined, reason: NablaRemoteRefusalReason) =>
  HttpServerResponse.jsonUnsafe(nablaRefusalBody(access, reason), {
    status: 403,
    headers: { "cache-control": "no-store" },
  });

/**
 * The gate before every route, `/ws` and CORS preflights: enforces the 4-mode remote access
 * classification (D667 remote browsers and D684 Nabla Connect tunneled / direct private access)
 * and propagates the classified mode to downstream handlers (static UI guard, `/mcp`, `/ws`).
 * The warning names only the reason and never logs request headers or secrets.
 */
export const layerGate = HttpRouter.middleware(
  Effect.gen(function* () {
    const remote = yield* NablaRemoteAccess;
    return (httpEffect) =>
      Effect.flatMap(HttpServerRequest.HttpServerRequest, (request) =>
        Effect.flatMap(remote.classify(request), ({ mode, refusal: reason }) =>
          reason === undefined && mode !== "untrusted_peer"
            ? Effect.suspend(() => {
                markRequestAccessMode(request, mode);
                return Effect.provideService(httpEffect, NablaRequestAccessMode, mode);
              })
            : Effect.logWarning("Refused a remote request.", {
                reason: reason ?? "not_loopback_peer",
              }).pipe(Effect.as(refusedResponse(remote.access, reason ?? "not_loopback_peer"))),
        ),
      );
  }),
  { global: true },
);

/**
 * In the browser sign-in: while remote access is on, a proxied request signs in only with a
 * credential the embed ticket issued, and is refused with `refused` otherwise. Without the
 * service (a test that serves the auth routes alone), and for any other request, nothing changes.
 */
export const requireNablaTicket = Effect.fn("NablaRemoteAccess.requireNablaTicket")(function* <E>(
  request: HttpServerRequest.HttpServerRequest,
  credential: string,
  refused: Effect.Effect<never, E>,
) {
  const remote = yield* Effect.serviceOption(NablaRemoteAccess);
  if (Option.isNone(remote)) return;
  const singleOriginRemote = request.headers[X_NABLA_RUNTIME_REMOTE_HEADER] !== undefined;
  const tailscaleRemote = remote.value.access !== undefined && isProxiedRequest(request.headers);
  if (!singleOriginRemote && !tailscaleRemote) return;
  if (yield* remote.value.take(credential)) {
    yield* Effect.logInfo("Signed in a remote browser with a Nabla ticket.");
    return;
  }
  return yield* refused;
});

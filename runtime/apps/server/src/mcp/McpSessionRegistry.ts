import { ProviderInstanceId, ThreadId } from "@nabla-engine/contracts";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as Digest from "effect/crypto/Digest";
import * as SecureRandom from "effect/crypto/SecureRandom";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import type * as Scope from "effect/Scope";
import * as SynchronizedRef from "effect/SynchronizedRef";
import { HttpServer } from "effect/http";
import * as NetAddress from "effect/net/NetAddress";

import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as McpInvocationContext from "./McpInvocationContext.ts";
import { makeSessionListings } from "./McpToolExposure.ts";
import * as McpProviderSession from "@nabla-engine/provider-core/server/mcpSession";

export interface McpCredentialRequest {
  readonly threadId: ThreadId;
  readonly providerInstanceId: ProviderInstanceId;
  /** False omits the preview capability wherever the token is honored. Defaults to full access. */
  readonly browserToolsAvailable?: boolean;
  readonly capabilities?: ReadonlySet<McpInvocationContext.McpCapability>;
  /**
   * Nabla: `capabilities` is the whole grant, without the orchestration, worktree and
   * pull-requests every other credential holds. A delegated task's thread holds only `nabla`.
   */
  readonly exactCapabilities?: boolean;
  readonly subagent?: boolean;
  /** Nabla: true when effective memory access is read-only (Plan mode or read-only agent ceiling). */
  readonly nablaMemoryReadOnly?: boolean;
}

export interface McpIssuedCredential {
  readonly config: McpProviderSession.McpProviderSessionConfig;
}

export interface McpSessionRegistryShape {
  readonly issue: (request: McpCredentialRequest) => Effect.Effect<McpIssuedCredential>;
  readonly resolve: (
    rawToken: string,
  ) => Effect.Effect<McpInvocationContext.McpThreadInvocationScope | undefined>;
  readonly touch: (threadId: ThreadId) => Effect.Effect<void>;
  readonly syncThreadListings?: (
    threadId: ThreadId,
    access: McpProviderSession.McpListingAccess,
  ) => Effect.Effect<void>;
  /**
   * Nabla: update effective read-only memory state for a thread's active credentials without
   * rotating tokens. Returns true and announces tools/list_changed only when the state changed.
   */
  readonly setNablaMemoryReadOnly?: (
    threadId: ThreadId,
    readOnly: boolean,
  ) => Effect.Effect<boolean>;
  /**
   * Nabla: register a scoped announcer (from McpHttpServer) invoked whenever a thread's effective
   * memory discovery policy flips in place.
   */
  readonly registerListChangedAnnouncer?: (
    announce: () => Effect.Effect<void>,
  ) => Effect.Effect<void, never, Scope.Scope>;
  readonly revokeProviderSession: (providerSessionId: string) => Effect.Effect<void>;
  readonly revokeThread: (threadId: ThreadId) => Effect.Effect<void>;
  readonly revokeAll: Effect.Effect<void>;
}

export class McpSessionRegistry extends Context.Service<
  McpSessionRegistry,
  McpSessionRegistryShape
>()("@nabla-engine/server/mcp/McpSessionRegistry") {}

interface AliveMark {
  readonly wallMs: number;
  readonly monotonicMs: number;
}

interface CredentialRecord {
  readonly tokenHash: string;
  readonly scope: McpInvocationContext.McpThreadInvocationScope;
  readonly lastAlive: AliveMark;
  readonly listingAccess?: McpProviderSession.McpListingAccess;
  /** Set when a request finds the token idle; only `touch` clears it, whatever the clocks do. */
  readonly expired: boolean;
}

interface RegistryState {
  readonly records: ReadonlyMap<string, CredentialRecord>;
}

export interface McpSessionRegistryOptions {
  readonly livenessWindowMs?: number;
  /** Drives both the wall and monotonic readings. */
  readonly now?: () => number;
}

/**
 * `/mcp` is outside environment auth, so idle tokens stop authenticating.
 * Keep expired records until explicit revocation: a trusted provider turn can
 * refresh the token its subprocess still holds; MCP requests cannot.
 */
const DEFAULT_LIVENESS_WINDOW_MS = 24 * 60 * 60 * 1_000;

const bytesToHex = (bytes: Uint8Array): string =>
  Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");

const tokenFromBytes = (bytes: Uint8Array): string => Buffer.from(bytes).toString("base64url");

// The larger elapsed reading wins: stepping the wall clock back cannot extend a token,
// and wall time that passes while the host sleeps still counts.
const idleMs = (since: AliveMark, now: AliveMark): number =>
  Math.max(now.wallMs - since.wallMs, now.monotonicMs - since.monotonicMs);

const getHttpMcpEndpointHost = (address: NetAddress.IpAddress): string =>
  NetAddress.isUnspecified(address)
    ? "127.0.0.1"
    : NetAddress.formatUrlHostString(NetAddress.formatIp(address));

const makeWithOptions = Effect.fn("McpSessionRegistry.make")(function* (
  options: McpSessionRegistryOptions = {},
) {
  const random = yield* SecureRandom.SecureRandom;
  const digest = yield* Digest.Digest;
  const environment = yield* ServerEnvironment.ServerEnvironment;
  const environmentId = yield* environment.getEnvironmentId;
  const httpServer = yield* HttpServer.HttpServer;
  const state = yield* SynchronizedRef.make<RegistryState>({ records: new Map() });
  const listings = makeSessionListings();
  const clock = yield* Clock.Clock;
  const { now } = options;
  const currentAliveMark: Effect.Effect<AliveMark> = now
    ? Effect.sync(() => {
        const timestamp = now();
        return { wallMs: timestamp, monotonicMs: timestamp };
      })
    : Effect.all({
        wallMs: Clock.currentTimeMillis,
        monotonicMs: Clock.monotonicTimeNanos.pipe(
          Effect.map((nanos) => Number(nanos / 1_000_000n)),
        ),
      });
  const livenessWindowMs = options.livenessWindowMs ?? DEFAULT_LIVENESS_WINDOW_MS;
  const isIdle = (record: CredentialRecord, alive: AliveMark) =>
    idleMs(record.lastAlive, alive) > livenessWindowMs;
  const currentCredential = (tokenHash: string) => {
    const record = SynchronizedRef.getUnsafe(state).records.get(tokenHash);
    if (!record || record.expired) return undefined;
    const timestamp = now?.();
    const alive = {
      wallMs: timestamp ?? clock.currentTimeMillisUnsafe(),
      monotonicMs: timestamp ?? Number(clock.monotonicTimeNanosUnsafe() / 1_000_000n),
    };
    if (!isIdle(record, alive)) return record;
    listings.forget(record.scope.thread.providerSessionId);
    return undefined;
  };
  // A list already in flight holds the previous caller and must not repopulate the cache.
  const withoutListing = (record: CredentialRecord): CredentialRecord => {
    listings.forget(record.scope.thread.providerSessionId);
    return { ...record, scope: { ...record.scope, thread: { ...record.scope.thread } } };
  };
  // The commit and the next turn can report the same change with a fresh list in between.
  const syncListings = (
    matches: (record: CredentialRecord) => boolean,
    { runtimeMode, interactionMode }: McpProviderSession.McpListingAccess,
    newProcess = false,
  ) =>
    SynchronizedRef.update(state, ({ records }) => {
      const next = new Map(records);
      for (const [key, record] of records) {
        if (!matches(record)) continue;
        const previous = record.listingAccess;
        const narrower =
          (runtimeMode !== "full-access" &&
            (!previous || previous.runtimeMode === "full-access")) ||
          (interactionMode === "plan" && previous?.interactionMode !== "plan");
        next.set(key, {
          ...(newProcess || narrower ? withoutListing(record) : record),
          listingAccess: { runtimeMode, interactionMode },
        });
      }
      return { records: next };
    });
  const endpoint = NetAddress.isInetAddress(httpServer.address)
    ? `http://${getHttpMcpEndpointHost(httpServer.address.address)}:${httpServer.address.port}/mcp`
    : "http://127.0.0.1/mcp";

  const hashToken = (token: string) =>
    digest
      .digest(Digest.sha256, new TextEncoder().encode(token))
      .pipe(Effect.map(bytesToHex), Effect.orDie);

  const issue: McpSessionRegistryShape["issue"] = Effect.fn("McpSessionRegistry.issue")(
    function* (request) {
      const issuedAlive = yield* currentAliveMark;
      const providerSessionId = yield* random.uuidV4();
      const rawToken = yield* random.randomBytes(32).pipe(Effect.map(tokenFromBytes), Effect.orDie);
      const tokenHash = yield* hashToken(rawToken);
      const browserToolsAvailable = request.browserToolsAvailable ?? true;
      const scope: McpInvocationContext.McpThreadInvocationScope = {
        environmentId,
        requestNamespace: providerSessionId,
        recordListedTools: (caller, tools, stillVisible) => {
          if (currentCredential(tokenHash)?.scope.thread === caller) {
            listings.replace(providerSessionId, tools, stillVisible);
          }
        },
        thread: {
          threadId: ThreadId.make(request.threadId),
          providerSessionId,
          providerInstanceId: ProviderInstanceId.make(request.providerInstanceId),
          subagent: request.subagent === true,
          nablaMemoryReadOnly: request.nablaMemoryReadOnly === true,
        },
        client: undefined,
        capabilities: new Set<McpInvocationContext.McpCapability>(
          request.exactCapabilities === true
            ? (request.capabilities ?? [])
            : [
                "orchestration",
                "worktree",
                "pull-requests",
                ...(request.capabilities ?? (browserToolsAvailable ? (["preview"] as const) : [])),
              ],
        ),
        issuedAt: issuedAlive.wallMs,
      };
      yield* SynchronizedRef.update(state, ({ records }) => {
        const next = new Map(records);
        next.set(tokenHash, { tokenHash, scope, lastAlive: issuedAlive, expired: false });
        return { records: next };
      });
      return {
        config: {
          environmentId,
          listedTools: () => currentCredential(tokenHash) && listings.read(providerSessionId),
          syncToolListing: (access, newProcess) =>
            syncListings((record) => record.tokenHash === tokenHash, access, newProcess),
          threadId: scope.thread.threadId,
          providerSessionId,
          providerInstanceId: scope.thread.providerInstanceId,
          endpoint,
          authorizationHeader: `Bearer ${rawToken}`,
          browserToolsAvailable: scope.capabilities.has("preview"),
          capabilities: scope.capabilities,
          nablaMemoryReadOnly: scope.thread.nablaMemoryReadOnly === true,
        },
      };
    },
  );

  const resolve: McpSessionRegistryShape["resolve"] = Effect.fn("McpSessionRegistry.resolve")(
    function* (rawToken) {
      if (rawToken.length === 0) return undefined;
      const tokenHash = yield* hashToken(rawToken);
      const alive = yield* currentAliveMark;
      return yield* SynchronizedRef.modify(state, ({ records }) => {
        const record = records.get(tokenHash);
        if (!record || record.expired) return [undefined, { records }] as const;
        if (isIdle(record, alive)) {
          const next = new Map(records);
          listings.forget(record.scope.thread.providerSessionId);
          next.set(tokenHash, { ...record, expired: true });
          return [undefined, { records: next }] as const;
        }
        const next = new Map(records);
        next.set(tokenHash, { ...record, lastAlive: alive });
        return [record.scope, { records: next }] as const;
      });
    },
  );

  const touch: McpSessionRegistryShape["touch"] = Effect.fn("McpSessionRegistry.touch")(
    function* (threadId) {
      const alive = yield* currentAliveMark;
      yield* SynchronizedRef.update(state, ({ records }) => {
        const next = new Map(records);
        for (const [tokenHash, record] of records) {
          if (record.scope.thread.threadId === threadId) {
            const live = record.expired || isIdle(record, alive) ? withoutListing(record) : record;
            next.set(tokenHash, { ...live, lastAlive: alive, expired: false });
          }
        }
        return { records: next };
      });
    },
  );

  const listChangedAnnouncers = new Set<() => Effect.Effect<void>>();

  const registerListChangedAnnouncer: NonNullable<
    McpSessionRegistryShape["registerListChangedAnnouncer"]
  > = (announce) =>
    Effect.acquireRelease(
      Effect.sync(() => {
        listChangedAnnouncers.add(announce);
      }),
      () =>
        Effect.sync(() => {
          listChangedAnnouncers.delete(announce);
        }),
    );

  const setNablaMemoryReadOnly: NonNullable<McpSessionRegistryShape["setNablaMemoryReadOnly"]> =
    Effect.fn("McpSessionRegistry.setNablaMemoryReadOnly")(function* (threadId, readOnly) {
      const changed = yield* SynchronizedRef.modify(state, ({ records }) => {
        let updated = false;
        const next = new Map(records);
        for (const [tokenHash, record] of records) {
          if (
            record.scope.thread.threadId === threadId &&
            record.scope.thread.nablaMemoryReadOnly !== readOnly
          ) {
            updated = true;
            listings.forget(record.scope.thread.providerSessionId);
            next.set(tokenHash, {
              ...record,
              scope: {
                ...record.scope,
                thread: { ...record.scope.thread, nablaMemoryReadOnly: readOnly },
              },
            });
          }
        }
        return [updated, { records: updated ? next : records }] as const;
      });
      if (changed) {
        for (const announce of listChangedAnnouncers) {
          yield* announce().pipe(Effect.ignore);
        }
      }
      return changed;
    });

  const revokeWhere = (predicate: (record: CredentialRecord) => boolean) =>
    SynchronizedRef.update(state, ({ records }) => {
      const next = new Map(records);
      for (const [key, record] of records) {
        if (!predicate(record)) continue;
        listings.forget(record.scope.thread.providerSessionId);
        next.delete(key);
      }
      return { records: next };
    });

  return McpSessionRegistry.of({
    issue,
    resolve,
    touch,
    syncThreadListings: Effect.fn("McpSessionRegistry.syncThreadListings")((threadId, access) =>
      syncListings((record) => record.scope.thread.threadId === threadId, access),
    ),
    setNablaMemoryReadOnly,
    registerListChangedAnnouncer,
    revokeProviderSession: Effect.fn("McpSessionRegistry.revokeProviderSession")(
      function* (providerSessionId) {
        yield* revokeWhere((record) => record.scope.thread.providerSessionId === providerSessionId);
      },
    ),
    revokeThread: Effect.fn("McpSessionRegistry.revokeThread")(function* (threadId) {
      yield* revokeWhere((record) => record.scope.thread.threadId === threadId);
    }),
    revokeAll: revokeWhere(() => true),
  });
});

let activeMcpSessionRegistry: McpSessionRegistryShape | undefined;

const make = Effect.acquireRelease(
  makeWithOptions().pipe(
    Effect.tap((registry) =>
      Effect.sync(() => {
        activeMcpSessionRegistry = registry;
      }),
    ),
  ),
  (registry) =>
    Effect.sync(() => {
      if (activeMcpSessionRegistry === registry) {
        activeMcpSessionRegistry = undefined;
      }
    }),
);

export const layer = Layer.effect(McpSessionRegistry, make);

export const touchActiveMcpThread = (threadId: ThreadId): Effect.Effect<void> =>
  activeMcpSessionRegistry ? activeMcpSessionRegistry.touch(threadId) : Effect.void;

export const __testing = {
  make: makeWithOptions,
};

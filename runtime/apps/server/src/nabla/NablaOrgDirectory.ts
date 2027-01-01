import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Schedule from "effect/Schedule";
import type * as Scope from "effect/Scope";

import * as McpInvocationContext from "../mcp/McpInvocationContext.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";

/** Interface 4.9 / 10: poll `/org/threads` every 30 s and hold the last set for 5 min on error. */
const ORG_THREADS_POLL_INTERVAL = Duration.seconds(30);
const ORG_THREADS_ERROR_TTL_MS = 5 * 60 * 1_000;
/**
 * Nabla answers from this engine's own threads, so a read while the engine starts fails. Read
 * every second until the first answer, for up to a minute, then every 30 s.
 */
const ORG_THREADS_FIRST_READ_INTERVAL = Duration.seconds(1);
const ORG_THREADS_FIRST_READS = 60;
/** One wait, shared by all callers. Some providers give up on their tools after 5 s. */
const ORG_THREADS_FIRST_WAIT_MS = 3_000;

export interface Discovery {
  readonly refresh: Effect.Effect<void>;
  readonly duringOpen: <A, E, R>(open: Effect.Effect<A, E, R>) => Effect.Effect<A, E, R>;
}

/**
 * Thread ids Nabla reports as organization sessions (interface 4.9). Only those non-subagent
 * threads (holding more than `nabla` alone) see or call the `nabla_org_*` MCP tools.
 */
export class NablaOrgDirectory extends Context.Service<
  NablaOrgDirectory,
  {
    readonly replace: (threads: ReadonlyArray<string>) => Effect.Effect<void>;
    readonly snapshot: Effect.Effect<ReadonlySet<string>>;
    /** Waits up to 3 s for Nabla's first answer after a start, once. */
    readonly has: (threadId: string) => Effect.Effect<boolean>;
    readonly holdPlacement: (threadId: string) => Effect.Effect<void, never, Scope.Scope>;
    readonly awaitPlacement: (threadId: string) => Effect.Effect<void>;
    /** Synchronous check for `McpSchema.EnabledWhen`, which runs outside Effect. */
    readonly hasSync: (threadId: string) => boolean;
    readonly membership?: (threadId: string) => symbol | undefined;
    readonly sync: Effect.Effect<void>;
    readonly discover?: (threadId: string, refresh: Effect.Effect<void>) => Discovery;
  }
>()("@nabla-engine/server/nabla/NablaOrgDirectory") {}

/**
 * `McpSchema.EnabledWhen` for the `nabla_org_*` tools (interface 10). True only for a
 * non-subagent thread caller in `NablaOrgDirectory` whose credential holds more than `nabla`.
 */
export const hiddenOutsideOrganizations = (): boolean => {
  const fiber = Fiber.getCurrent();
  if (fiber === undefined) return false;
  const scope = Context.getOrUndefined(fiber.context, McpInvocationContext.McpInvocationContext);
  if (scope?.thread === undefined) return false;
  if (scope.thread.subagent === true) return false;
  if (!scope.capabilities.has("nabla") || scope.capabilities.size <= 1) return false;
  if (NablaTaskThreads.holdsOnlyNabla(scope.capabilities)) return false;
  const directory = Context.getOrUndefined(fiber.context, NablaOrgDirectory);
  return directory !== undefined && directory.hasSync(scope.thread.threadId);
};

// A first turn can read the parent board between the launch commit and the placement PUT.
const placements = () => {
  const pending = new Map<string, Set<Deferred.Deferred<void>>>();
  return {
    holdPlacement: Effect.fn("NablaOrgDirectory.holdPlacement")(function* (id: string) {
      const done = yield* Deferred.make<void>();
      yield* Effect.acquireRelease(
        Effect.sync(() => {
          const group = pending.get(id) ?? new Set<Deferred.Deferred<void>>();
          group.add(done);
          pending.set(id, group);
          return group;
        }),
        (group) =>
          Effect.gen(function* () {
            group.delete(done);
            if (!group.size) pending.delete(id);
            yield* Deferred.succeed(done, undefined);
          }),
      );
    }),
    awaitPlacement: Effect.fn("NablaOrgDirectory.awaitPlacement")(function* (id: string) {
      for (const done of pending.get(id) ?? []) yield* Deferred.await(done);
    }),
  };
};

// A poll that still includes a thread preserves its listing. Leaving and rejoining does not.
const memberships = () => {
  const grants = new Map<string, symbol>();
  return {
    get: (id: string) => grants.get(id),
    replace(next: ReadonlyArray<string>) {
      const ids = new Set(next);
      for (const id of grants.keys()) if (!ids.has(id)) grants.delete(id);
      for (const id of ids) if (!grants.has(id)) grants.set(id, Symbol());
      return ids;
    },
  };
};

const makePolled = Effect.gen(function* () {
  const members = memberships();
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const firstAnswer = yield* Deferred.make<void>();
  let threads: ReadonlySet<string> = new Set();
  let failedSinceMs: number | null = null;
  let lastFailure: string | undefined;
  let polling = false;
  let waitUntilMs: number | undefined;
  // Some providers read tools/list during openSession, before the first prompt is assembled.
  const opening = new Map<string, Effect.Effect<void>>();

  const hold = (next: ReadonlyArray<string>) => {
    threads = members.replace(next);
    failedSinceMs = null;
    lastFailure = undefined;
    Deferred.doneUnsafe(firstAnswer, Effect.void);
  };

  // A chat that goes on by itself after a restart opens its tools within seconds and keeps them.
  const awaitFirstAnswer = Effect.gen(function* () {
    if (!polling || Deferred.isDoneUnsafe(firstAnswer)) return;
    const now = yield* Clock.currentTimeMillis;
    waitUntilMs ??= now + ORG_THREADS_FIRST_WAIT_MS;
    if (now >= waitUntilMs) return;
    yield* Deferred.await(firstAnswer).pipe(Effect.timeoutOption(waitUntilMs - now));
  });

  const expireIfNeeded = Effect.gen(function* () {
    if (failedSinceMs === null) return;
    const now = yield* Clock.currentTimeMillis;
    if (now - failedSinceMs >= ORG_THREADS_ERROR_TTL_MS) {
      threads = members.replace([]);
      failedSinceMs = null;
    }
  });

  const sync = Effect.fn("NablaOrgDirectory.sync")(function* () {
    const listed = yield* controlPlane.orgThreads().pipe(
      Effect.map((response) => response.threads),
      Effect.asSome,
      Effect.catch((error) =>
        Effect.gen(function* () {
          const summary = `${error._tag} ${error.message}`;
          if (lastFailure !== summary) {
            lastFailure = summary;
            yield* Effect.logWarning("Could not read the Nabla organization thread list", {
              error: error._tag,
              message: error.message,
            });
          }
          const now = yield* Clock.currentTimeMillis;
          if (threads.size > 0) {
            if (failedSinceMs === null) {
              failedSinceMs = now;
            } else if (now - failedSinceMs >= ORG_THREADS_ERROR_TTL_MS) {
              threads = members.replace([]);
              failedSinceMs = null;
            }
          }
          return Option.none<ReadonlyArray<string>>();
        }),
      ),
    );
    if (Option.isSome(listed)) hold(listed.value);
  });

  const directory = NablaOrgDirectory.of({
    ...placements(),
    replace: Effect.fn("NablaOrgDirectory.replace")((next: ReadonlyArray<string>) =>
      Effect.sync(() => hold(next)),
    ),
    snapshot: expireIfNeeded.pipe(Effect.map(() => threads)),
    has: Effect.fn("NablaOrgDirectory.has")(function* (threadId) {
      yield* awaitFirstAnswer;
      yield* expireIfNeeded;
      const refresh = opening.get(threadId);
      if (refresh && !threads.has(threadId)) yield* refresh;
      return threads.has(threadId);
    }),
    hasSync: (threadId) => threads.has(threadId),
    membership: members.get,
    sync: sync(),
    discover: (threadId, refresh) => ({
      refresh,
      duringOpen: (open) =>
        Effect.acquireUseRelease(
          Effect.sync(() => opening.set(threadId, refresh)),
          () => open,
          () =>
            Effect.sync(() => {
              if (opening.get(threadId) === refresh) opening.delete(threadId);
            }),
        ),
    }),
  });

  const poll = Effect.gen(function* () {
    polling = true;
    yield* sync().pipe(
      Effect.repeat({
        until: () => Deferred.isDoneUnsafe(firstAnswer),
        schedule: Schedule.spaced(ORG_THREADS_FIRST_READ_INTERVAL),
        times: ORG_THREADS_FIRST_READS,
      }),
      Effect.andThen(sync().pipe(Effect.delay(ORG_THREADS_POLL_INTERVAL), Effect.forever)),
      Effect.forkScoped,
    );
  });

  return { directory, poll };
});

export const make = makePolled.pipe(Effect.map(({ directory }) => directory));

/** Static in-memory directory for tests that do not run the polling loop. */
export const layerStatic = (initial: ReadonlyArray<string> = []) =>
  Layer.sync(NablaOrgDirectory, () => {
    const members = memberships();
    let threads: ReadonlySet<string> = members.replace(initial);
    return NablaOrgDirectory.of({
      ...placements(),
      replace: Effect.fn("NablaOrgDirectory.replace")((next: ReadonlyArray<string>) =>
        Effect.sync(() => {
          threads = members.replace(next);
        }),
      ),
      snapshot: Effect.sync(() => threads),
      has: Effect.fn("NablaOrgDirectory.has")((threadId: string) =>
        Effect.sync(() => threads.has(threadId)),
      ),
      hasSync: (threadId) => threads.has(threadId),
      membership: members.get,
      sync: Effect.void,
    });
  });

/** Polls `/org/threads` while the control plane is configured; stays empty standalone. */
export const layer = Layer.effect(
  NablaOrgDirectory,
  Effect.gen(function* () {
    const config = yield* NablaConfig.NablaConfig;
    const { directory, poll } = yield* makePolled;
    if (config.configured) yield* poll;
    return directory;
  }),
);

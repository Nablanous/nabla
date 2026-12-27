import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Schedule from "effect/Schedule";

import * as McpInvocationContext from "../mcp/McpInvocationContext.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";

/** Interface 4.9 / 10: poll `/org/threads` every 30 s and hold the last set for 5 min on error. */
const ORG_THREADS_POLL_INTERVAL = Duration.seconds(30);
const ORG_THREADS_ERROR_TTL_MS = 5 * 60 * 1_000;

/**
 * Thread ids Nabla reports as organization sessions (interface 4.9). Only those non-subagent
 * threads (holding more than `nabla` alone) see or call the five `nabla_org_*` MCP tools.
 */
export class NablaOrgDirectory extends Context.Service<
  NablaOrgDirectory,
  {
    readonly replace: (threads: ReadonlyArray<string>) => Effect.Effect<void>;
    readonly snapshot: Effect.Effect<ReadonlySet<string>>;
    readonly has: (threadId: string) => Effect.Effect<boolean>;
    /** Synchronous check for `McpSchema.EnabledWhen`, which runs outside Effect. */
    readonly hasSync: (threadId: string) => boolean;
    readonly sync: Effect.Effect<void>;
  }
>()("@nabla-engine/server/nabla/NablaOrgDirectory") {}

/**
 * `McpSchema.EnabledWhen` for the five `nabla_org_*` tools (interface 10). True only for a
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

export const make = Effect.gen(function* () {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  let threads: ReadonlySet<string> = new Set();
  let failedSinceMs: number | null = null;
  let lastFailure: string | undefined;

  const expireIfNeeded = Effect.gen(function* () {
    if (failedSinceMs === null) return;
    const now = yield* Clock.currentTimeMillis;
    if (now - failedSinceMs >= ORG_THREADS_ERROR_TTL_MS) {
      threads = new Set();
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
              threads = new Set();
              failedSinceMs = null;
            }
          }
          return Option.none<ReadonlyArray<string>>();
        }),
      ),
    );
    if (Option.isNone(listed)) return;
    threads = new Set(listed.value);
    failedSinceMs = null;
    lastFailure = undefined;
  });

  return NablaOrgDirectory.of({
    replace: Effect.fn("NablaOrgDirectory.replace")((next: ReadonlyArray<string>) =>
      Effect.sync(() => {
        threads = new Set(next);
        failedSinceMs = null;
        lastFailure = undefined;
      }),
    ),
    snapshot: expireIfNeeded.pipe(Effect.map(() => threads)),
    has: Effect.fn("NablaOrgDirectory.has")(function* (threadId) {
      yield* expireIfNeeded;
      return threads.has(threadId);
    }),
    hasSync: (threadId) => threads.has(threadId),
    sync: sync(),
  });
});

/** Static in-memory directory for tests that do not run the polling loop. */
export const layerStatic = (initial: ReadonlyArray<string> = []) =>
  Layer.sync(NablaOrgDirectory, () => {
    let threads: ReadonlySet<string> = new Set(initial);
    return NablaOrgDirectory.of({
      replace: Effect.fn("NablaOrgDirectory.replace")((next: ReadonlyArray<string>) =>
        Effect.sync(() => {
          threads = new Set(next);
        }),
      ),
      snapshot: Effect.sync(() => threads),
      has: Effect.fn("NablaOrgDirectory.has")((threadId: string) =>
        Effect.sync(() => threads.has(threadId)),
      ),
      hasSync: (threadId) => threads.has(threadId),
      sync: Effect.void,
    });
  });

/** Polls `/org/threads` every 30 s while the control plane is configured; stays empty standalone. */
export const layer = Layer.effect(
  NablaOrgDirectory,
  Effect.gen(function* () {
    const config = yield* NablaConfig.NablaConfig;
    const directory = yield* make;
    if (config.configured) {
      yield* directory.sync.pipe(
        Effect.repeat(Schedule.spaced(ORG_THREADS_POLL_INTERVAL)),
        Effect.forkScoped,
      );
    }
    return directory;
  }),
);

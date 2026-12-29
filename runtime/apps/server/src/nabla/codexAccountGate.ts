import * as NodeSqlite from "node:sqlite";
import * as Cause from "effect/Cause";
import * as Clock from "effect/Clock";
import * as Effect from "effect/Effect";
import * as Semaphore from "effect/Semaphore";

const WAVE_NS = 30_000_000_000n;
const BACKFILL_LIMIT_MS = 15 * 60_000;

interface Account {
  readonly lock: Semaphore.Semaphore;
  readonly checkedHomes: Set<string>;
  members: number;
  finishedAt?: bigint;
}

const accounts = new Map<string, Account>();

// Codex 0.179 leases an unfinished scan for 900 seconds. A new home has no state DB yet.
function backfillStatus(database: string) {
  try {
    using db = new NodeSqlite.DatabaseSync(database, { readOnly: true });
    return db.prepare("SELECT status FROM backfill_state WHERE id = 1").get()?.status;
  } catch {
    return undefined;
  }
}

export const makeCodexAccountGate = Effect.fn("makeCodexAccountGate")(function* (
  authHome: string,
  sharedDatabase?: string,
  syncAuth: Effect.Effect<void> = Effect.void,
) {
  const key = authHome.replace(/[\\/]+$/u, "").toLowerCase();
  const account = yield* Effect.acquireRelease(
    Effect.sync(() => {
      const state: Account = accounts.get(key) ?? {
        lock: Semaphore.makeUnsafe(1),
        checkedHomes: new Set(),
        members: 0,
      };
      accounts.set(key, state);
      state.members++;
      return state;
    }),
    (state) =>
      Effect.sync(() => {
        if (--state.members === 0) accounts.delete(key);
      }),
  );
  const recordCompletion = Clock.monotonicTimeNanos.pipe(
    Effect.map((end) => {
      account.finishedAt = end;
    }),
  );

  return Effect.fn("CodexAccountGate.run")(function* <A, E, R>(
    probe: (backfillDatabase?: string) => Effect.Effect<A, E, R>,
    prepare: Effect.Effect<void, never, R> = syncAuth,
  ) {
    const run = yield* account.lock.withPermit(
      Effect.gen(function* () {
        const now = yield* Clock.monotonicTimeNanos;
        const first = account.finishedAt === undefined || now - account.finishedAt >= WAVE_NS;
        if (first) account.checkedHomes.clear();
        // The person's Codex may have gone first without opening the agents' shared database.
        let backfill: string | undefined;
        if (sharedDatabase && !account.checkedHomes.has(sharedDatabase)) {
          account.checkedHomes.add(sharedDatabase);
          if (backfillStatus(sharedDatabase) !== "complete") backfill = sharedDatabase;
        }
        const check = prepare.pipe(Effect.andThen(() => probe(backfill)));
        if (!first && !backfill) return check.pipe(Effect.ensuring(recordCompletion));

        // Publish a refreshed sign-in before releasing any waiter, even if file events lag.
        const result = yield* check.pipe(
          Effect.ensuring(syncAuth),
          Effect.ensuring(recordCompletion),
        );
        return Effect.succeed(result);
      }),
    );
    // Followers run concurrently outside the lock, each with its full probe budget.
    return yield* run;
  });
});

export function codexProbeBudget(timeoutMs: number, backfillDatabase?: string) {
  let durationMs = timeoutMs;
  return {
    // Optional discovery reads the remaining budget after the app-server handshake.
    get durationMs() {
      return durationMs;
    },
    timeout<A, E, R>(probe: Effect.Effect<A, E, R>) {
      if (!backfillDatabase) return probe.pipe(Effect.timeout(timeoutMs));
      // A new DB alone doesn't justify waiting for a hung CLI. Extend only for an active scan.
      const deadline = Effect.sleep(timeoutMs).pipe(
        Effect.repeat({
          while: () => {
            if (backfillStatus(backfillDatabase) !== "running") return false;
            durationMs = Math.min(durationMs + timeoutMs, BACKFILL_LIMIT_MS);
            return true;
          },
        }),
        Effect.andThen(Effect.fail(new Cause.TimeoutError())),
      );
      return probe.pipe(Effect.raceFirst(deadline), Effect.timeout(BACKFILL_LIMIT_MS));
    },
  };
}

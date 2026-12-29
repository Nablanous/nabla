import * as NodeSqlite from "node:sqlite";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import { CodexSettings } from "@nabla-engine/contracts";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as TestClock from "effect/testing/TestClock";

import { checkCodexProviderStatus } from "../provider/CodexProvider.ts";
import { codexProbeBudget, makeCodexAccountGate } from "./codexAccountGate.ts";

const decodeSettings = Schema.decodeSync(CodexSettings);

it.effect(
  "lets twelve agents through together after their account's first check, again after 30 seconds",
  () =>
    Effect.gen(function* () {
      const owner = yield* makeCodexAccountGate("/accounts/A/");
      const agent = yield* makeCodexAccountGate("/accounts/a");
      const other = yield* makeCodexAccountGate("/accounts/b");
      for (const round of [1, 2]) {
        const entered = yield* Queue.unbounded<number>();
        const release = yield* Deferred.make<void>();
        const finish = yield* Deferred.make<void>();
        const start = (index: number) =>
          (index === 0 ? owner : agent)(() =>
            Queue.offer(entered, index).pipe(
              Effect.andThen(Deferred.await(index === 0 ? release : finish)),
            ),
          );
        const leader = yield* start(0).pipe(Effect.forkChild);
        expect(yield* Queue.take(entered)).toBe(0);
        const followers = yield* Effect.forEach(
          Array.from({ length: 12 }, (_, i) => i + 1),
          (i) => start(i).pipe(Effect.forkChild({ startImmediately: true })),
        );
        expect(yield* other(() => Effect.succeed(round))).toBe(round);
        yield* TestClock.adjust("40 seconds");
        expect(yield* Queue.size(entered)).toBe(0);
        yield* Deferred.succeed(release, undefined);
        yield* Fiber.join(leader);
        const started = yield* Queue.takeN(entered, 12);
        expect(new Set(started).size).toBe(12);
        yield* Deferred.succeed(finish, undefined);
        yield* Effect.forEach(followers, Fiber.join);
        yield* TestClock.adjust("30 seconds");
      }
    }),
);

it.effect.each(["failure", "interruption"] as const)("releases waiters on leader %s", (mode) =>
  Effect.gen(function* () {
    const gate = yield* makeCodexAccountGate("account");
    const entered = yield* Deferred.make<void>();
    const release = yield* Deferred.make<void>();
    const leader = yield* gate(() =>
      Deferred.succeed(entered, undefined).pipe(
        Effect.andThen(Deferred.await(release)),
        Effect.andThen(Effect.fail("failed")),
      ),
    ).pipe(Effect.forkChild);
    yield* Deferred.await(entered);
    const waiting = yield* gate(() => Effect.succeed("next")).pipe(
      Effect.forkChild({ startImmediately: true }),
    );
    expect(waiting.pollUnsafe()).toBeUndefined();
    if (mode === "failure") yield* Deferred.succeed(release, undefined);
    else yield* Fiber.interrupt(leader);
    expect(Exit.isFailure(yield* Fiber.await(leader))).toBe(true);
    expect(yield* Fiber.join(waiting)).toBe("next");
  }),
);

it.effect("protects a new shared home even when the person's Codex went first", () =>
  Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const home = yield* fs.makeTempDirectoryScoped();
    const database = path.join(home, "state_5.sqlite");
    const owner = yield* makeCodexAccountGate(home);
    const agent = yield* makeCodexAccountGate(home, database);
    yield* owner((db) => Effect.sync(() => expect(db).toBeUndefined()));
    const entered = yield* Deferred.make<void>();
    const first = yield* agent((db) => {
      expect(db).toBe(database);
      return checkCodexProviderStatus(
        decodeSettings({ homePath: home }),
        (input) =>
          Deferred.succeed(entered, undefined).pipe(
            Effect.andThen(Effect.sleep("24 seconds")),
            Effect.map(() => ({
              account: { account: null, requiresOpenaiAuth: false },
              version: "0.179.0",
              models: input.probeTimeoutMs > 24_000 ? [] : undefined,
              skills: [],
            })),
          ),
        {},
        undefined,
        db,
      );
    }).pipe(Effect.forkChild);
    yield* Deferred.await(entered);
    expect(yield* fs.exists(database)).toBe(false);
    using state = new NodeSqlite.DatabaseSync(database);
    state.exec(
      "CREATE TABLE backfill_state (id INTEGER PRIMARY KEY, status TEXT); INSERT INTO backfill_state VALUES (1, 'running')",
    );
    const follower = yield* agent((db) => {
      expect(db).toBeUndefined();
      return Effect.sleep("19 seconds").pipe(codexProbeBudget(20_000, db).timeout);
    }).pipe(Effect.forkChild({ startImmediately: true }));
    yield* TestClock.adjust("24 seconds");
    expect((yield* Fiber.join(first)).status).toBe("ready");
    expect(follower.pollUnsafe()).toBeUndefined();
    yield* TestClock.adjust("19 seconds");
    yield* Fiber.join(follower);
    state.exec("UPDATE backfill_state SET status='complete'");
    yield* TestClock.adjust("30 seconds");
    yield* agent((db) => Effect.sync(() => expect(db).toBeUndefined()));
  }).pipe(Effect.provide(NodeServices.layer)),
);

it.effect("bounds a running scan at 15 minutes and a stalled CLI after a scan at 20 seconds", () =>
  Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const home = yield* fs.makeTempDirectoryScoped();
    const database = path.join(home, "state_5.sqlite");
    using db = new NodeSqlite.DatabaseSync(database);
    db.exec(
      "CREATE TABLE backfill_state (id INTEGER PRIMARY KEY, status TEXT); INSERT INTO backfill_state VALUES (1, 'running')",
    );
    const probe = Effect.never.pipe(codexProbeBudget(20_000, database).timeout);
    const slow = yield* probe.pipe(Effect.forkChild);
    yield* TestClock.adjust("899 seconds");
    expect(slow.pollUnsafe()).toBeUndefined();
    yield* TestClock.adjust("1 second");
    expect(Exit.isFailure(yield* Fiber.await(slow))).toBe(true);
    const hung = yield* probe.pipe(Effect.forkChild);
    db.exec("UPDATE backfill_state SET status='complete'");
    yield* TestClock.adjust("20 seconds");
    expect(Exit.isFailure(yield* Fiber.await(hung))).toBe(true);
  }).pipe(Effect.provide(NodeServices.layer)),
);

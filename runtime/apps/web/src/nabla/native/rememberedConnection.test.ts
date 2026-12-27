import type { PlatformConnectionRegistration } from "@nabla-engine/client-runtime/connection";
import {
  ClientCapabilities,
  PlatformConnectionSource,
} from "@nabla-engine/client-runtime/platform";
import { EnvironmentId } from "@nabla-engine/contracts";
import { expect, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as Stream from "effect/Stream";
import { TestClock } from "effect/testing";
import { afterEach, beforeEach, vi } from "vite-plus/test";

vi.hoisted(() => vi.stubEnv("VITE_NABLA_NATIVE", "true"));

import { allowPrimaryConnection, layer, primaryHeldAtom } from "../../connection/platform";
import { readPrimaryEnvironmentTarget } from "../../environments/primary";
import { appAtomRegistry } from "../../rpc/atomRegistry";
import { readRememberedPrimary, rememberPrimary } from "./rememberedPrimary";

const ENGINE = EnvironmentId.make("engine-a");
const OTHER_ENGINE = EnvironmentId.make("engine-b");

let reload: ReturnType<typeof vi.fn>;
/** What the engine at this address says it is; null while nothing answers. */
let answer: { readonly environmentId: EnvironmentId; readonly label: string } | null;
let asked: number;
let storageFull: boolean;

beforeEach(() => {
  const values = new Map<string, string>();
  reload = vi.fn();
  answer = null;
  asked = 0;
  storageFull = false;
  vi.stubGlobal("window", {
    location: Object.assign(new URL("http://127.0.0.1:47220/"), { reload }),
    localStorage: {
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => {
        if (storageFull) throw new Error("full");
        values.set(key, value);
      },
    },
    addEventListener: () => {},
    removeEventListener: () => {},
  });
  vi.stubGlobal("fetch", async () => {
    asked += 1;
    if (answer === null) throw new TypeError("Failed to fetch");
    return Response.json({
      ...answer,
      platform: { os: "windows", arch: "x64" },
      serverVersion: "0.0.0-test",
      capabilities: { repositoryIdentity: true },
    });
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const address = () => readPrimaryEnvironmentTarget()!.target;

/** The platform's registrations as they come; `next` moves to the following check. */
const follow = Effect.gen(function* () {
  const source = yield* PlatformConnectionSource.PlatformConnectionSource;
  const seen: Array<ReadonlyArray<PlatformConnectionRegistration>> = [];
  yield* Effect.forkScoped(
    Stream.runForEach(source.registrations, (all) => Effect.sync(() => void seen.push(all))),
    { startImmediately: true },
  );
  const arrived = (count: number) =>
    Effect.promise(() => vi.waitFor(() => expect(seen).toHaveLength(count)));
  yield* arrived(1);
  return {
    current: () => seen.at(-1)!.map((registration) => registration.target),
    next: Effect.gen(function* () {
      const count = seen.length;
      yield* TestClock.adjust("3 seconds");
      yield* arrived(count + 1);
    }),
  };
});

// First in this file: `allowPrimaryConnection` holds for the rest of the page's life.
it.effect("registers the remembered engine without asking it, and connects once it answers", () =>
  Effect.gen(function* () {
    rememberPrimary(address(), { environmentId: ENGINE, label: "Studio PC" });
    const auth = yield* ClientCapabilities.PrimaryEnvironmentAuth;
    let connects = false;
    yield* Effect.forkScoped(
      auth.bearerToken.pipe(Effect.tap(() => Effect.sync(() => void (connects = true)))),
      { startImmediately: true },
    );
    const registrations = yield* follow;
    const remembered = registrations.current();
    expect(remembered).toMatchObject([{ environmentId: ENGINE, label: "Studio PC", ...address() }]);
    yield* registrations.next;
    expect(registrations.current()).toEqual(remembered);
    expect(asked).toBe(0);
    expect(connects).toBe(false);
    expect(appAtomRegistry.get(primaryHeldAtom)).toBe(true);

    // The engine is up, but its first answer is lost: what is registered stays.
    allowPrimaryConnection();
    expect(appAtomRegistry.get(primaryHeldAtom)).toBe(false);
    yield* Effect.promise(() => vi.waitFor(() => expect(connects).toBe(true)));
    yield* registrations.next;
    expect(asked).toBeGreaterThan(0);
    expect(registrations.current()).toEqual(remembered);

    // It answers as itself under a new name: the connection stays, and the name is kept for later.
    answer = { environmentId: ENGINE, label: "Studio PC (new)" };
    yield* registrations.next;
    expect(registrations.current()).toEqual(remembered);
    expect(readRememberedPrimary(address())).toEqual(answer);
    const checks = asked;
    yield* registrations.next;
    expect(asked).toBe(checks);
    expect(reload).not.toHaveBeenCalled();
  }).pipe(Effect.scoped, Effect.provide(layer)),
);

it.effect("starts the page over when another engine answers at the remembered address", () =>
  Effect.gen(function* () {
    allowPrimaryConnection();
    rememberPrimary(address(), { environmentId: ENGINE, label: "Studio PC" });
    answer = { environmentId: OTHER_ENGINE, label: "Studio PC" };
    const registrations = yield* follow;
    // Replacing the registration in place would clear the first engine's unsent drafts.
    expect(registrations.current()).toMatchObject([{ environmentId: ENGINE }]);
    expect(reload).toHaveBeenCalledOnce();
    expect(readRememberedPrimary(address())).toEqual(answer);
  }).pipe(Effect.scoped, Effect.provide(layer)),
);

it.effect("takes another engine's answer in place when it cannot be remembered", () =>
  Effect.gen(function* () {
    allowPrimaryConnection();
    rememberPrimary(address(), { environmentId: ENGINE, label: "Studio PC" });
    storageFull = true;
    answer = { environmentId: OTHER_ENGINE, label: "Studio PC" };
    const registrations = yield* follow;
    expect(registrations.current()).toMatchObject([{ environmentId: OTHER_ENGINE }]);
    // A reload would read the old record again and never end.
    expect(reload).not.toHaveBeenCalled();
  }).pipe(Effect.scoped, Effect.provide(layer)),
);

it.effect("asks an engine it does not remember, and remembers its answer", () =>
  Effect.gen(function* () {
    answer = { environmentId: ENGINE, label: "Studio PC" };
    const registrations = yield* follow;
    expect(registrations.current()).toMatchObject([answer]);
    expect(readRememberedPrimary(address())).toEqual(answer);
    expect(reload).not.toHaveBeenCalled();
  }).pipe(Effect.scoped, Effect.provide(layer)),
);

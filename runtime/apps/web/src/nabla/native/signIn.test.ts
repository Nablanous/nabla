import {
  AVAILABLE_CONNECTION_STATE,
  type SupervisorConnectionState,
} from "@nabla-engine/client-runtime/connection";
import {
  type AuthBrowserSessionResult,
  type AuthSessionState,
  EnvironmentId,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import { AsyncResult, Atom, AtomRegistry } from "effect/reactivity";
import { expect, it, vi } from "vite-plus/test";

vi.hoisted(() => vi.stubEnv("VITE_NABLA_NATIVE", "true"));

import { installEnvironmentHttpTest } from "../../../test/environmentHttpTest";
import {
  __resetServerAuthBootstrapForTests,
  resolveRouteServerAuthGateState,
} from "../../environments/primary/auth";
import { createNativeSignIn, watchPrimaryConnection } from "./signIn";

const AUTH = {
  policy: "loopback-browser",
  bootstrapMethods: ["one-time-token"],
  sessionMethods: ["browser-session-cookie"],
  sessionCookieName: "nabla_engine_session",
} as const;
const EXPIRES_AT = DateTime.makeUnsafe("2026-11-28T12:00:00.000Z");
const SIGNED_IN: AuthSessionState = {
  authenticated: true,
  auth: AUTH,
  sessionMethod: "browser-session-cookie",
  expiresAt: EXPIRES_AT,
};
const SIGNED_OUT: AuthSessionState = { authenticated: false, auth: AUTH };
const BROWSER_SESSION: AuthBrowserSessionResult = {
  authenticated: true,
  scopes: ["orchestration:read", "orchestration:operate"],
  sessionMethod: "browser-session-cookie",
  expiresAt: EXPIRES_AT,
};
const PRIMARY = EnvironmentId.make("primary");
const NEXT_PRIMARY = EnvironmentId.make("next-primary");

const state = (phase: SupervisorConnectionState["phase"]): SupervisorConnectionState => ({
  ...AVAILABLE_CONNECTION_STATE,
  desired: true,
  phase,
});

type ConnectionResult = AsyncResult.AsyncResult<SupervisorConnectionState, never>;

interface Wake {
  readonly at: number;
  readonly delayMs: number;
  readonly run: () => void;
  done: boolean;
}

/**
 * An engine that knows this page's session until `forget()`, Nabla's ticket counter, the
 * environment state the sign-in watches, and the clock and timers it waits on. `known` is whether
 * the engine still knows the session of the last visit, and `remembered` whether this browser
 * keeps enough of the engine to draw the chat before it answers.
 */
async function setup(
  options: {
    readonly primary?: EnvironmentId | null;
    readonly known?: boolean;
    readonly remembered?: boolean;
  } = {},
) {
  vi.stubGlobal("window", { location: new URL("http://127.0.0.1:5173/") });
  const engine = { knows: options.known === true };
  const api = await installEnvironmentHttpTest({
    session: () => Effect.sync(() => (engine.knows ? SIGNED_IN : SIGNED_OUT)),
    browserSession: () =>
      Effect.sync(() => {
        engine.knows = true;
        return BROWSER_SESSION;
      }),
  });
  const registry = AtomRegistry.make();
  const primary = Atom.make<EnvironmentId | null>(
    options.primary === undefined ? PRIMARY : options.primary,
  ).pipe(Atom.keepAlive);
  const connections = new Map<EnvironmentId, Atom.Writable<ConnectionResult>>();
  const connection = (environmentId: EnvironmentId) => {
    let atom = connections.get(environmentId);
    if (atom === undefined) {
      atom = Atom.make<ConnectionResult>(AsyncResult.success(state("connected"))).pipe(
        Atom.keepAlive,
      );
      connections.set(environmentId, atom);
    }
    return atom;
  };
  const nabla = { failNextTicket: false, failNextLoad: false };
  const tickets: Array<string> = [];
  const clock = { now: 0 };
  const wakes: Array<Wake> = [];
  let onWake: ((wake: Wake) => void) | null = null;
  const retryConnection = vi.fn();
  const allowConnection = vi.fn();
  const signedIn = vi.fn();
  const load = vi.fn(async () => {
    if (nabla.failNextLoad) {
      nabla.failNextLoad = false;
      throw new Error("Chat couldn't load.");
    }
  });
  const signIn = createNativeSignIn({
    ticket: async () => {
      if (nabla.failNextTicket) {
        nabla.failNextTicket = false;
        throw new Error("Chat couldn't start.");
      }
      tickets.push(`ticket-${tickets.length + 1}`);
      return tickets.at(-1)!;
    },
    remembered: async () => options.remembered === true,
    allowConnection,
    retryConnection,
    watchConnection: (listener) => watchPrimaryConnection(registry, primary, connection, listener),
    load,
    signedIn,
    reload: async () => {},
    now: () => clock.now,
    schedule: (run, delayMs) => {
      const wake: Wake = { at: clock.now + delayMs, delayMs, run, done: false };
      wakes.push(wake);
      onWake?.(wake);
      onWake = null;
      return () => {
        wake.done = true;
      };
    },
  });
  return {
    signIn,
    nabla,
    tickets,
    clock,
    retryConnection,
    allowConnection,
    signedIn,
    load,
    asked: () => api.calls.session + api.calls.browserSession.length,
    sessionCalls: () => api.calls.session,
    exchanged: () => api.calls.browserSession.map((call) => call.credential),
    forget: () => {
      engine.knows = false;
    },
    register: (environmentId: EnvironmentId) => registry.set(primary, environmentId),
    emit: (phase: SupervisorConnectionState["phase"], environmentId = PRIMARY) =>
      registry.set(connection(environmentId), AsyncResult.success(state(phase))),
    pending: () => wakes.filter((wake) => !wake.done),
    /** The next timer the sign-in sets: every check of a connection that stays down ends with one. */
    nextWake: () =>
      new Promise<Wake>((resolve) => {
        onWake = resolve;
      }),
    /** Moves the clock to the earliest timer and runs it. */
    fire: () => {
      const wake = wakes.filter((one) => !one.done).sort((a, b) => a.at - b.at)[0];
      if (wake === undefined) throw new Error("no timer is set");
      wake.done = true;
      clock.now = wake.at;
      wake.run();
    },
    async [Symbol.asyncDispose]() {
      signIn.dispose();
      __resetServerAuthBootstrapForTests();
      await api.dispose();
      vi.unstubAllGlobals();
    },
  };
}

it("signs in again with a fresh ticket after the engine forgot the session, from its watch and from Retry", async () => {
  await using page = await setup();
  await page.signIn.ready();
  expect(page.exchanged()).toEqual(["ticket-1"]);
  expect(page.retryConnection).toHaveBeenCalledOnce();

  // A dropped connection while the engine still knows the session needs no ticket.
  page.clock.now = 6_000;
  const checked = page.nextWake();
  page.emit("backoff");
  await checked;
  expect(page.exchanged()).toEqual(["ticket-1"]);

  page.forget();
  const signedIn = page.nextWake();
  page.fire();
  await signedIn;
  expect(page.exchanged()).toEqual(["ticket-1", "ticket-2"]);
  expect(page.retryConnection).toHaveBeenCalledTimes(2);
  await page.signIn.ready();
  expect(page.tickets).toEqual(["ticket-1", "ticket-2"]);

  // Retry checks the session again: a known one is kept, a forgotten one gets a fresh ticket.
  await page.signIn.reconnect();
  expect(page.exchanged()).toEqual(["ticket-1", "ticket-2"]);
  expect(page.retryConnection).toHaveBeenCalledTimes(3);
  page.forget();
  await page.signIn.reconnect();
  expect(page.exchanged()).toEqual(["ticket-1", "ticket-2", "ticket-3"]);
});

it("loads the chat from memory without asking the engine, and signs in without loading it again", async () => {
  await using page = await setup({ remembered: true });
  await expect(page.signIn.early()).resolves.toBe(true);
  expect(page.load).toHaveBeenCalledOnce();
  await expect(resolveRouteServerAuthGateState()).resolves.toEqual({
    status: "authenticated",
    presumed: true,
  });
  // The engine may still be starting: nothing went to it and nothing connects.
  expect(page.asked()).toBe(0);
  expect(page.tickets).toEqual([]);
  expect(page.allowConnection).not.toHaveBeenCalled();
  expect(page.signedIn).not.toHaveBeenCalled();

  await page.signIn.ready();
  expect(page.allowConnection).toHaveBeenCalledOnce();
  expect(page.exchanged()).toEqual(["ticket-1"]);
  expect(page.signedIn).toHaveBeenCalledOnce();
  expect(page.load).toHaveBeenCalledOnce();
  // The routes read the engine's own answer from now on.
  await expect(resolveRouteServerAuthGateState()).resolves.toEqual({ status: "authenticated" });
});

it("leaves the chat to the sign-in when this browser remembers too little", async () => {
  await using page = await setup();
  await expect(page.signIn.early()).resolves.toBe(false);
  expect(page.load).not.toHaveBeenCalled();
  expect(page.asked()).toBe(0);

  await page.signIn.ready();
  expect(page.exchanged()).toEqual(["ticket-1"]);
  expect(page.load).toHaveBeenCalledOnce();
});

it("loads again after an early load that failed", async () => {
  await using page = await setup({ remembered: true });
  page.nabla.failNextLoad = true;
  await expect(page.signIn.early()).rejects.toThrow("Chat couldn't load.");
  await page.signIn.ready();
  expect(page.load).toHaveBeenCalledTimes(2);
});

it.each([
  // The attempt that waited for a slow engine ran out, so the connection sits out a retry delay.
  { phase: "backoff" as const, retries: 1 },
  { phase: "connecting" as const, retries: 0 },
])("asks a connection that is $phase at the sign-in to try again $retries times", async (row) => {
  await using page = await setup({ known: true, remembered: true });
  await page.signIn.early();
  page.emit(row.phase);
  await page.signIn.ready();
  expect(page.exchanged()).toEqual([]);
  expect(page.retryConnection).toHaveBeenCalledTimes(row.retries);
});

it("lets Retries from several views share one ticket exchange", async () => {
  await using page = await setup();
  await Promise.all([page.signIn.ready(), page.signIn.ready()]);
  expect(page.exchanged()).toEqual(["ticket-1"]);

  page.forget();
  const retries = [page.signIn.reconnect(), page.signIn.reconnect(), page.signIn.reconnect()];
  expect(new Set(retries).size).toBe(1);
  await Promise.all(retries);
  expect(page.tickets).toEqual(["ticket-1", "ticket-2"]);
  expect(page.exchanged()).toEqual(["ticket-1", "ticket-2"]);
});

it("watches the connection from a first sign-in that only Retry got through", async () => {
  await using page = await setup();
  page.nabla.failNextTicket = true;
  await expect(page.signIn.ready()).rejects.toThrow("Chat couldn't start.");
  // Nothing watches yet, so nothing waits on the blocked connection.
  page.emit("blocked");
  expect(page.pending()).toEqual([]);

  await page.signIn.reconnect();
  expect(page.exchanged()).toEqual(["ticket-1"]);
  // The watch this sign-in started found the connection blocked and waits out the check interval.
  expect(page.pending()).toHaveLength(1);

  // The engine forgets the session: the watch signs in again by itself.
  page.forget();
  const signedIn = page.nextWake();
  page.fire();
  await signedIn;
  expect(page.exchanged()).toEqual(["ticket-1", "ticket-2"]);
});

it("watches a primary connection that registers only after the sign-in, and moves to a new primary", async () => {
  await using page = await setup({ primary: null });
  await page.signIn.ready();
  expect(page.exchanged()).toEqual(["ticket-1"]);

  // The primary environment registers after the sign-in, then a forgotten session blocks it.
  page.register(PRIMARY);
  page.forget();
  page.clock.now = 6_000;
  const signedIn = page.nextWake();
  page.emit("blocked");
  await signedIn;
  expect(page.exchanged()).toEqual(["ticket-1", "ticket-2"]);

  // Another environment becomes the primary: the old connection no longer counts.
  page.emit("connected");
  page.register(NEXT_PRIMARY);
  page.forget();
  page.emit("blocked");
  expect(page.pending()).toEqual([]);
  page.clock.now = 20_000;
  const again = page.nextWake();
  page.emit("blocked", NEXT_PRIMARY);
  await again;
  expect(page.exchanged()).toEqual(["ticket-1", "ticket-2", "ticket-3"]);
});

it("keeps checking a connection that stays down with no new state, longer apart until it is up", async () => {
  await using page = await setup();
  await page.signIn.ready();

  // Blocked 2 s after the sign-in: too soon to check, and a blocked connection sends nothing more.
  page.forget();
  page.clock.now = 2_000;
  const first = page.nextWake();
  page.emit("blocked");
  page.emit("blocked");
  expect((await first).at).toBe(5_000);
  expect(page.pending()).toHaveLength(1);
  expect(page.tickets).toHaveLength(1);

  // The engine keeps forgetting: each check signs in again and doubles the wait, up to 5 min.
  for (const wait of [10_000, 20_000, 40_000, 80_000, 160_000, 300_000, 300_000]) {
    page.forget();
    const next = page.nextWake();
    page.fire();
    expect((await next).delayMs).toBe(wait);
  }
  expect(page.tickets).toHaveLength(8);
  expect(page.retryConnection).toHaveBeenCalledTimes(8);

  // A connection that came up again cancels the wait and starts it over.
  page.emit("connected");
  expect(page.pending()).toEqual([]);
  const after = page.nextWake();
  page.emit("backoff");
  expect((await after).delayMs).toBe(5_000);
});

it("runs discovery and route preload in parallel with sign-in and skips redundant session polling", async () => {
  vi.stubGlobal("window", { location: new URL("http://127.0.0.1:5173/") });
  const events: string[] = [];
  let releaseTicket!: (value: string) => void;
  const ticketGate = new Promise<string>((resolve) => {
    releaseTicket = resolve;
  });
  const api = await installEnvironmentHttpTest({
    session: () =>
      Effect.sync(() => {
        events.push("session");
        return SIGNED_OUT;
      }),
    browserSession: () =>
      Effect.sync(() => {
        events.push("browserSession");
        return BROWSER_SESSION;
      }),
  });
  const signIn = createNativeSignIn({
    ticket: () => {
      events.push("ticket");
      return ticketGate;
    },
    remembered: async () => false,
    allowDiscovery: () => events.push("allowDiscovery"),
    preload: async () => {
      events.push("preload");
    },
    allowConnection: () => events.push("allowConnection"),
    retryConnection: () => {},
    watchConnection: () => () => {},
    load: async () => {
      events.push("load");
    },
    signedIn: () => events.push("signedIn"),
    reload: async () => {},
  });
  try {
    const readyPromise = signIn.ready();
    await vi.waitFor(() => expect(events).toContain("ticket"));
    expect(events).toContain("allowDiscovery");
    expect(events).toContain("preload");
    expect(events).not.toContain("allowConnection");
    releaseTicket("ticket-parallel");
    await readyPromise;
    expect(api.calls.session).toBe(1);
    expect(events.indexOf("allowDiscovery")).toBeLessThan(events.indexOf("allowConnection"));
    expect(events.indexOf("browserSession")).toBeLessThan(events.indexOf("allowConnection"));
    expect(events.indexOf("allowConnection")).toBeLessThan(events.indexOf("load"));
  } finally {
    signIn.dispose();
    __resetServerAuthBootstrapForTests();
    await api.dispose();
    vi.unstubAllGlobals();
  }
});

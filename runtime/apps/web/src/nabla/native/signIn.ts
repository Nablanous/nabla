import type { SupervisorConnectionState } from "@nabla-engine/client-runtime/connection";
import type { EnvironmentId } from "@nabla-engine/contracts";
import * as Option from "effect/Option";
import { AsyncResult, type Atom, type AtomRegistry } from "effect/reactivity";

import {
  fetchSessionState,
  presumeNativeServerAuth,
  resetNativeServerAuth,
  resolveInitialServerAuthGateState,
  setNativeCredentialSource,
} from "../../environments/primary/auth";

/** The wait from one session check to the next while the connection stays down; it doubles. */
const FIRST_CHECK_GAP_MS = 5_000;
const MAX_CHECK_GAP_MS = 5 * 60_000;

export interface NativeSignInOptions {
  /** A fresh one-time sign-in ticket from Nabla (`host.embed`). */
  readonly ticket: () => Promise<string>;
  /** Whether this browser remembers enough of the engine to draw the chat before it answers. */
  readonly remembered: () => Promise<boolean>;
  /** Lets primary environment discovery run in parallel with sign-in. */
  readonly allowDiscovery?: () => void;
  /** Warms lazy route chunks and locales in parallel with sign-in. */
  readonly preload?: () => Promise<void>;
  /** Lets the primary connection start: the engine answers. */
  readonly allowConnection: () => void;
  /** Asks the waiting primary connection to try again now. */
  readonly retryConnection: () => void;
  /** Hands the primary connection's state to `listener` now and on each change; returns the unsubscribe. */
  readonly watchConnection: (listener: (state: SupervisorConnectionState) => void) => () => void;
  /** The chat's load, once per page: signed in, or from what this browser remembers. */
  readonly load: () => Promise<void>;
  /** The engine confirmed this page's session. */
  readonly signedIn: () => void;
  /** Loads the routes again after Nabla asked for a new sign-in. */
  readonly reload: () => Promise<void>;
  readonly now?: () => number;
  /** Runs `run` once after `delayMs` and returns its cancel. */
  readonly schedule?: (run: () => void, delayMs: number) => () => void;
}

export interface NativeSignIn {
  /**
   * Loads the chat from what this browser remembers, before the engine answers and without asking
   * it anything (D783); false when that is too little to draw it. `ready` still signs in.
   */
  readonly early: () => Promise<boolean>;
  /** Signs in and loads once; after a failure the next call tries again. */
  readonly ready: () => Promise<void>;
  /** Forgets the session and signs in again: every caller shares the attempt that is running. */
  readonly reconnect: () => Promise<void>;
  readonly dispose: () => void;
}

function scheduleTimeout(run: () => void, delayMs: number): () => void {
  const timer = setTimeout(run, delayMs);
  return () => clearTimeout(timer);
}

/**
 * Hands the primary connection's state to `listener` from whenever a primary environment is
 * registered, which can be after the sign-in, and moves over when the primary changes.
 */
export function watchPrimaryConnection<E>(
  registry: AtomRegistry.AtomRegistry,
  primaryIdAtom: Atom.Atom<EnvironmentId | null>,
  stateAtom: (
    environmentId: EnvironmentId,
  ) => Atom.Atom<AsyncResult.AsyncResult<SupervisorConnectionState, E>>,
  listener: (state: SupervisorConnectionState) => void,
): () => void {
  let watched: EnvironmentId | null = null;
  let stopState = () => {};
  const stopPrimary = registry.subscribe(
    primaryIdAtom,
    (environmentId) => {
      if (environmentId === watched) return;
      stopState();
      stopState = () => {};
      watched = environmentId;
      if (environmentId === null) return;
      stopState = registry.subscribe(
        stateAtom(environmentId),
        (result) => {
          const state = AsyncResult.value(result);
          if (Option.isSome(state)) listener(state.value);
        },
        { immediate: true },
      );
    },
    { immediate: true },
  );
  return () => {
    stopPrimary();
    stopState();
  };
}

/**
 * The native mount's one sign-in (D685 Milestone 3): first load, Retry and recovery after the
 * engine forgot the session. From the first sign-in on, whichever call made it, it watches the
 * primary connection and, while that is down, checks the session and signs in again when the
 * engine no longer knows this page.
 */
export function createNativeSignIn(options: NativeSignInOptions): NativeSignIn {
  const now = options.now ?? Date.now;
  const schedule = options.schedule ?? scheduleTimeout;
  let disposed = false;
  let retryAfterGate = false;
  setNativeCredentialSource(async () => {
    const credential = await options.ticket();
    retryAfterGate = true;
    return credential;
  });

  let latest: SupervisorConnectionState | null = null;
  let checking = false;
  let lastCheckAt = Number.NEGATIVE_INFINITY;
  let checkGapMs = FIRST_CHECK_GAP_MS;
  let cancelWake: (() => void) | null = null;
  const stopWake = () => {
    cancelWake?.();
    cancelWake = null;
  };
  // Runs on each state and after each check; a `blocked` connection sends no further state.
  const consider = () => {
    if (disposed || latest === null) return;
    if (latest.phase === "connected") {
      checkGapMs = FIRST_CHECK_GAP_MS;
      stopWake();
      return;
    }
    const down = latest.phase === "backoff" || latest.phase === "blocked";
    if (!down || checking || cancelWake !== null) return;
    const wait = lastCheckAt + checkGapMs - now();
    if (wait > 0) {
      cancelWake = schedule(() => {
        cancelWake = null;
        consider();
      }, wait);
      return;
    }
    checking = true;
    lastCheckAt = now();
    checkGapMs = Math.min(checkGapMs * 2, MAX_CHECK_GAP_MS);
    void fetchSessionState()
      .then((session) => (session.authenticated ? undefined : reconnect()))
      .catch(() => undefined)
      .finally(() => {
        checking = false;
        consider();
      });
  };
  const follow = (state: SupervisorConnectionState) => {
    latest = state;
    consider();
  };
  let stopWatching: (() => void) | null = null;

  let loaded: Promise<void> | null = null;
  const loadOnce = () => {
    if (loaded === null) {
      const load = options.load();
      loaded = load;
      load.catch(() => {
        if (loaded === load) loaded = null;
      });
    }
    return loaded;
  };

  let earlyLoad: Promise<boolean> | null = null;
  const early = () =>
    (earlyLoad ??= (async () => {
      if (!(await options.remembered())) return false;
      presumeNativeServerAuth();
      await loadOnce();
      return true;
    })());

  let loading: Promise<void> | null = null;
  const ready = () => {
    if (loading === null) {
      const attempt = (async () => {
        options.allowDiscovery?.();
        const preloaded = options.preload?.().catch(() => undefined);
        const gate = await resolveInitialServerAuthGateState();
        if (gate.status !== "authenticated") {
          throw new Error(gate.errorMessage ?? "Chat couldn't sign in.");
        }
        options.allowConnection();
        options.signedIn();
        // A sign-in is a session check, and the watch starts with the first one.
        lastCheckAt = now();
        if (!disposed) stopWatching ??= options.watchConnection(follow);
        // The connection opened before this sign-in, or before a slow engine answered, and now
        // waits out a backoff.
        const waits = retryAfterGate || latest?.phase === "backoff";
        retryAfterGate = false;
        if (waits) options.retryConnection();
        await preloaded;
        await loadOnce();
      })();
      loading = attempt;
      attempt.catch(() => {
        if (loading === attempt) loading = null;
      });
    }
    return loading;
  };

  let reconnecting: Promise<void> | null = null;
  const reconnect = () => {
    if (reconnecting === null) {
      const attempt = (async () => {
        resetNativeServerAuth();
        loading = null;
        retryAfterGate = true;
        await ready();
        await options.reload();
      })();
      reconnecting = attempt;
      const settle = () => {
        if (reconnecting === attempt) reconnecting = null;
      };
      attempt.then(settle, settle);
    }
    return reconnecting;
  };

  const dispose = () => {
    disposed = true;
    stopWatching?.();
    stopWatching = null;
    stopWake();
    setNativeCredentialSource(null);
  };

  return { early, ready, reconnect, dispose };
}

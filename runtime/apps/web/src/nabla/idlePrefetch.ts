import { Atom } from "effect/reactivity";

import { appAtomRegistry } from "../rpc/atomRegistry";
import { partsAhead } from "./laterPart";
import { isNativeRuntime } from "./native/mode";

/** True once the first picture of Chat has stood (always true outside Nabla's native mount). */
export const chatStoodAtom = Atom.make(!isNativeRuntime()).pipe(
  Atom.keepAlive,
  Atom.withLabel("nabla:chat-stood"),
);

export type IdleScheduler = (run: () => void) => void;

const deferredRunners = new Set<() => void>();
let stood = !isNativeRuntime();
let prefetchStarted = false;

const IDLE_PREFETCH_START_DELAY_MS = 1_200;
const IDLE_PREFETCH_STEP_GAP_MS = 150;
const IDLE_PREFETCH_HIDDEN_RETRY_MS = 1_500;

function isChatRootVisible(): boolean {
  if (typeof document === "undefined") return false;
  if (document.visibilityState === "hidden") return false;
  const host = document.querySelector<HTMLElement>('[data-nabla-runtime][data-kind="chat"]');
  return host !== null && host.offsetParent !== null;
}

const defaultIdleSchedule: IdleScheduler = (run) => {
  if (typeof window === "undefined") {
    run();
    return;
  }
  const win = window as Window & {
    requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number;
  };
  const trigger = () => {
    if (!isChatRootVisible()) {
      window.setTimeout(trigger, IDLE_PREFETCH_HIDDEN_RETRY_MS);
      return;
    }
    if (typeof win.requestIdleCallback === "function") {
      win.requestIdleCallback(run, { timeout: 4_000 });
    } else {
      window.setTimeout(run, 120);
    }
  };
  window.setTimeout(trigger, IDLE_PREFETCH_STEP_GAP_MS);
};

/**
 * Registers a secondary service starter to run once Chat stands. Runs immediately if Chat has
 * already stood (or outside Nabla's native mount).
 */
export function runAfterChatStands(runner: () => void): void {
  if (stood) {
    runner();
    return;
  }
  deferredRunners.add(runner);
}

/** What upstream itself loads on first use, read after the parts of ours (`laterPart`). */
const UPSTREAM_PARTS: ReadonlyArray<() => Promise<unknown>> = [
  () => import("../components/DiffPanel"),
  () => import("../components/files/FilePreviewPanel"),
  () => import("../components/PersistentThreadTerminals"),
  () => import("../components/preview/PreviewPanel"),
];

/** Loads lazy chunks one at a time on browser idle slots so first use feels instant. */
export function runIdlePrefetchQueue(
  loaders: ReadonlyArray<() => Promise<unknown>>,
  schedule: IdleScheduler = defaultIdleSchedule,
): void {
  let index = 0;
  const next = () => {
    if (index >= loaders.length) return;
    const load = loaders[index++]!;
    schedule(() => {
      void Promise.resolve()
        .then(load)
        .catch(() => undefined)
        .finally(next);
    });
  };
  next();
}

/** Marks that Chat has stood, activates deferred hosts/services, and begins idle prefetching. */
export function markChatStood(schedule: IdleScheduler = defaultIdleSchedule): void {
  if (!stood) {
    stood = true;
    appAtomRegistry.set(chatStoodAtom, true);
    for (const runner of deferredRunners) {
      deferredRunners.delete(runner);
      runner();
    }
  }
  if (prefetchStarted) return;
  prefetchStarted = true;
  if (typeof window === "undefined") return;
  const start = () => runIdlePrefetchQueue([...partsAhead(), ...UPSTREAM_PARTS], schedule);
  if (schedule !== defaultIdleSchedule) {
    start();
    return;
  }
  const afterPaint = () => window.setTimeout(start, IDLE_PREFETCH_START_DELAY_MS);
  if (typeof window.requestAnimationFrame === "function") {
    window.requestAnimationFrame(() => window.requestAnimationFrame(afterPaint));
  } else {
    afterPaint();
  }
}

/** `markChatStood` after the first paint. A hidden window gets no frames, so there it is at once. */
export function markChatStoodAfterPaint(): void {
  if (typeof document === "undefined" || document.visibilityState === "hidden") markChatStood();
  else window.requestAnimationFrame(() => markChatStood());
}

export function __resetIdlePrefetchForTests(initialStood = false): void {
  stood = initialStood;
  prefetchStarted = false;
  deferredRunners.clear();
  appAtomRegistry.set(chatStoodAtom, initialStood);
}

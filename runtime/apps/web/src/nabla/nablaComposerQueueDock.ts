import { useSyncExternalStore } from "react";

const slots = new Map<string, HTMLDivElement>();
const listenersByKey = new Map<string, Set<() => void>>();

function notify(threadKey: string): void {
  const listeners = listenersByKey.get(threadKey);
  if (!listeners) return;
  for (const listener of listeners) listener();
}

/**
 * Registers or clears the top-band queue dock element inside Nabla's `.composer-lift` card for
 * a thread. `QueuedRunsControl` portals into this slot when mounted inside Nabla.
 */
export function registerNablaQueueDockSlot(
  threadKey: string,
  element: HTMLDivElement | null,
): void {
  const current = slots.get(threadKey) ?? null;
  if (current === element) return;
  if (element === null) {
    slots.delete(threadKey);
  } else {
    slots.set(threadKey, element);
  }
  notify(threadKey);
}

const NOOP_SUBSCRIBE = () => () => {};
const NULL_SNAPSHOT = () => null;

/** Subscribes to the composer's top-band queue dock element for `threadKey` (null outside Nabla). */
export function useNablaQueueDockSlot(threadKey: string | null): HTMLDivElement | null {
  return useSyncExternalStore(
    threadKey === null
      ? NOOP_SUBSCRIBE
      : (listener) => {
          let set = listenersByKey.get(threadKey);
          if (!set) {
            set = new Set();
            listenersByKey.set(threadKey, set);
          }
          set.add(listener);
          return () => {
            set.delete(listener);
            if (set.size === 0) listenersByKey.delete(threadKey);
          };
        },
    threadKey === null ? NULL_SNAPSHOT : () => slots.get(threadKey) ?? null,
    NULL_SNAPSHOT,
  );
}

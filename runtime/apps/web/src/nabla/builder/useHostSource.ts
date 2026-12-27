import { useSyncExternalStore } from "react";

import type { NablaHostSource } from "../native/host";

const NOTHING: NablaHostSource<null> = { current: () => null, subscribe: () => () => {} };

/** A value Nabla owns, as it is now; null where this page has no such source. */
export function useHostSource<T>(source: NablaHostSource<T> | undefined): T | null {
  const { subscribe, current }: NablaHostSource<T | null> = source ?? NOTHING;
  return useSyncExternalStore(subscribe, current);
}

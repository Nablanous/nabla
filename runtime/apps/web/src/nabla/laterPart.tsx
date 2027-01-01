import { type ComponentType, lazy, type ReactNode, Suspense, useSyncExternalStore } from "react";

export interface LaterPartOptions {
  /** Loads it once the Chat stands idle, lowest first. Without one it loads when it is first drawn. */
  readonly ahead?: number;
  /** What stands in its place until it is here. */
  readonly fallback?: ReactNode;
}

const ahead: Array<{ readonly rank: number; readonly load: () => Promise<unknown> }> = [];

/** What loads the parts the Chat wants before their first use, most wanted first. */
export const partsAhead = (): ReadonlyArray<() => Promise<unknown>> =>
  ahead.toSorted((one, other) => one.rank - other.rank).map(({ load }) => load);

/** Answers `then` in the same call, which `lazy` reads as a module that is already here. */
const settled = <T,>(value: T) =>
  // oxlint-disable-next-line unicorn/no-thenable -- made for `lazy`, which calls it at once
  ({ then: (resolve: (value: T) => void) => resolve(value) }) as unknown as Promise<T>;

/**
 * A part of the Chat that stays out of its first load (D927). React holds back whatever suspends,
 * even for an instant, for up to 300 ms, so a part that was loaded ahead is drawn in the same pass.
 */
export function laterPart<Props extends object>(
  read: () => Promise<ComponentType<Props>>,
  { ahead: rank, fallback = null }: LaterPartOptions = {},
) {
  let loaded: { readonly default: ComponentType<Props> } | null = null;
  const listeners = new Set<() => void>();
  const load = async () => {
    const component = await read();
    loaded ??= { default: component };
    for (const listener of listeners) listener();
    return loaded;
  };
  if (rank !== undefined) ahead.push({ rank, load });
  const Part = lazy(() =>
    loaded === null ? load() : settled(loaded),
  ) as unknown as ComponentType<Props>;
  const isLoaded = () => loaded !== null;
  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => void listeners.delete(listener);
  };
  function LaterPart(props: Props) {
    return (
      <Suspense fallback={fallback}>
        <Part {...props} />
      </Suspense>
    );
  }
  return Object.assign(LaterPart, {
    load,
    /** Whether drawing it now shows it at once. */
    useLoaded: () => useSyncExternalStore(subscribe, isLoaded, isLoaded),
  });
}

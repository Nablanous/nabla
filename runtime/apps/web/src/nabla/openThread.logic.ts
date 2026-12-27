/** Resolves with the first environment id `subscribe` reports, or null after `timeoutMs`. */
export function waitForEnvironment(input: {
  readonly subscribe: (listener: (environmentId: string | null) => void) => () => void;
  /** Settles with null after this long; without it the wait has no deadline. */
  readonly timeoutMs?: number;
}): Promise<string | null> {
  return new Promise((resolve) => {
    let settled = false;
    let unsubscribe: (() => void) | undefined;
    const finish = (environmentId: string | null) => {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      unsubscribe?.();
      resolve(environmentId);
    };
    const timeout =
      input.timeoutMs === undefined ? undefined : setTimeout(() => finish(null), input.timeoutMs);
    unsubscribe = input.subscribe((environmentId) => {
      if (environmentId !== null) finish(environmentId);
    });
    // An immediate answer settles before `subscribe` returns its disposer.
    if (settled) unsubscribe();
  });
}

export interface NablaOpenerDeps<Target> {
  readonly waitForEnvironment: () => Promise<string | null>;
  readonly navigate: (environmentId: string, target: Target) => void;
  /** Takes this request's turn in the Chat's one order (`takeChatRequest`): is it still newest? */
  readonly takeRequest: () => () => boolean;
}

/**
 * Shows what Nabla names in the engine's own environment, the one Nabla's threads live in: a
 * thread (interface 6, the handle's `openThread`) or its Inbox or Tasks page (`openView`). A
 * newer request that moves the Chat replaces one still waiting; with no environment in time,
 * nothing changes.
 */
export function makeNablaOpener<Target>(deps: NablaOpenerDeps<Target>) {
  return async (target: Target): Promise<void> => {
    const current = deps.takeRequest();
    const environmentId = await deps.waitForEnvironment();
    if (!current() || environmentId === null) return;
    deps.navigate(environmentId, target);
  };
}

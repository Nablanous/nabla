import type { AnyRouter } from "@tanstack/react-router";
import { type EnvironmentId, ThreadId } from "@nabla-engine/contracts";

import { appAtomRegistry } from "../rpc/atomRegistry";
import { primaryEnvironmentIdAtom } from "../state/primaryEnvironment";
import { takeChatRequest } from "./chatRequestOrder";
import { makeNablaOpener, waitForEnvironment } from "./openThread.logic";

// The Chat tab may post before this web has signed in and connected.
const LOAD_TIMEOUT_MS = 15_000;

/** The engine's own environment once this web knows it, or null after the load time. */
export function waitForEngineEnvironment(): Promise<string | null> {
  return waitForEnvironment({
    subscribe: (listener) =>
      appAtomRegistry.subscribe(primaryEnvironmentIdAtom, listener, { immediate: true }),
    timeoutMs: LOAD_TIMEOUT_MS,
  });
}

/** Opens the thread Nabla names in the Chat tab (interface 6, the handle's `openThread`). */
export function createNablaThreadOpener(router: AnyRouter): (threadId: string) => void {
  const open = makeNablaOpener<string>({
    waitForEnvironment: waitForEngineEnvironment,
    navigate: (environmentId, threadId) =>
      void router.navigate({
        to: "/$environmentId/$threadId",
        params: {
          environmentId: environmentId as EnvironmentId,
          threadId: ThreadId.make(threadId),
        },
      }),
    takeRequest: takeChatRequest,
  });
  return (threadId) => void open(threadId);
}

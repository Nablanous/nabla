import type { AnyRouter } from "@tanstack/react-router";
import type { AtomRegistry } from "effect/reactivity";

import { useGuideRunStore } from "../components/pullRequest/guide/guideRunStore";
import { runAfterChatStands } from "./idlePrefetch";

/**
 * Starts PR review guide notifications once a watch is registered or Chat stands, keeping
 * `state/pullRequests` out of the initial Chat bundle during Nabla's native production build.
 */
export function startGuideRunNotifications(
  registry: AtomRegistry.AtomRegistry,
  router: AnyRouter,
): () => void {
  let disposed = false;
  let loading = false;
  let stopInner: (() => void) | null = null;
  const ensure = () => {
    if (disposed || loading) return;
    loading = true;
    void import("../components/pullRequest/guide/PullRequestGuideRunCoordinator")
      .then((module) => {
        if (!disposed) stopInner = module.startGuideRunNotifications(registry, router);
      })
      .catch(() => undefined);
  };
  const unsubscribe = useGuideRunStore.subscribe((state) => {
    if (Object.keys(state.watches).length > 0) ensure();
  });
  if (Object.keys(useGuideRunStore.getState().watches).length > 0) ensure();
  else runAfterChatStands(ensure);
  return () => {
    disposed = true;
    unsubscribe();
    stopInner?.();
  };
}

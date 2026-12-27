import type { ScopedThreadRef, ThreadId } from "@nabla-engine/contracts";
import { createContext } from "react";

import { selectActiveRightPanelSurface, useRightPanelStore } from "../../rightPanelStore";

/**
 * Whether a conversation is shown in the agents pane. The pane's head already says whose it is and
 * how it stands, and the thread it belongs to is right beside it, so nothing says that again.
 */
export const NablaAgentsPaneCtx = createContext(false);

/** Opens the agents of `ref` in the right panel: one's conversation, or with null all of them. */
export function openNablaAgents(ref: ScopedThreadRef, threadId: ThreadId | null): void {
  useRightPanelStore.getState().openNabla(ref, { kind: "agents", threadId });
}

/** Whether the right panel shows the agents of `ref` now. */
export const useNablaAgentsOpen = (ref: ScopedThreadRef | null): boolean =>
  useRightPanelStore((state) => {
    const surface = selectActiveRightPanelSurface(state.byThreadKey, ref);
    return surface?.kind === "nabla" && surface.view.kind === "agents";
  });

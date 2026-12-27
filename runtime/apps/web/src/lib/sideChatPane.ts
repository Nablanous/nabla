import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type { OrchestrationV2ThreadShell, ScopedThreadRef } from "@nabla-engine/contracts";

import type { ToolCallDiffTarget } from "../diffPanelStore";
import { useRightPanelStore } from "../rightPanelStore";

/** Whether an event started in a side chat or split chat pane, which the main chat ignores. */
export function isInSideChatPane(target: EventTarget | null): boolean {
  return (
    target instanceof Element &&
    target.closest("[data-side-chat-pane], [data-split-chat-pane]") !== null
  );
}

/**
 * Opens an embedded chat's tool diffs in its host's diff panel and optionally runs its shell
 * commands in the host's terminal drawer, since the embedded view hides its own. Other panel
 * actions reach the host through `hostRightPanel`; diff selection and the drawer are not panel
 * state.
 */
export interface SideChatParentPanel {
  readonly openToolDiff: (target: ToolCallDiffTarget) => void;
  readonly runShellCommand?: ((command: string) => void) | undefined;
}

/**
 * Where opening `threadRef` should route. A side chat shows as a tab of its parent, so this opens
 * that tab and returns the parent; any other thread returns `threadRef`.
 */
export function resolveThreadOpenRoute(
  threadRef: ScopedThreadRef,
  thread: Pick<OrchestrationV2ThreadShell, "lineage"> | null,
): ScopedThreadRef {
  const parentThreadId = thread?.lineage.sideChat === true ? thread.lineage.parentThreadId : null;
  if (parentThreadId === null) return threadRef;
  const parentRef = scopeThreadRef(threadRef.environmentId, parentThreadId);
  useRightPanelStore.getState().openSideChat(parentRef, threadRef.threadId);
  return parentRef;
}

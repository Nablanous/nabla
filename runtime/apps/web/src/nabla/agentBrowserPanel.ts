import type { ScopedThreadRef } from "@nabla-engine/contracts";

import { readThreadPreviewState } from "../previewStateStore";
import {
  type RightPanelSurface,
  selectActiveRightPanelSurface,
  selectThreadRightPanelState,
  useRightPanelStore,
} from "../rightPanelStore";

const isBrowser = (surface: RightPanelSurface) => surface.kind === "preview";

/** Whether an agent's new tab may take the panel without covering what the person is reading. */
function panelIsFree(threadRef: ScopedThreadRef): boolean {
  const { byThreadKey } = useRightPanelStore.getState();
  const panel = selectThreadRightPanelState(byThreadKey, threadRef);
  // A person who closes the panel on a browser tab put the browser away.
  if (!panel.isOpen) return !panel.surfaces.some(isBrowser);
  const shown = selectActiveRightPanelSurface(byThreadKey, threadRef);
  if (shown === null) return true;
  if (shown.kind !== "preview") return false;
  if (shown.resourceId === null) return true;
  const session = readThreadPreviewState(threadRef).sessions[shown.resourceId];
  return session?.automationOwner !== undefined;
}

/**
 * Opens a tab an agent just showed in the right panel, beside the chat, so the person watches the
 * agent work and can take over. Returns false when the tab should float over the chat instead: in
 * the sheet layout, where a panel hides the chat, and while the panel is in use. `force`, an agent
 * told to show the tab, takes a panel in use.
 */
export function showAgentTabInPanel(
  threadRef: ScopedThreadRef,
  tabId: string,
  options: { readonly sheetLayout: boolean; readonly force: boolean },
): boolean {
  if (options.sheetLayout || (!options.force && !panelIsFree(threadRef))) return false;
  useRightPanelStore.getState().openBrowser(threadRef, tabId, true);
  return true;
}

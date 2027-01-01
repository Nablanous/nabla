/**
 * Build-time swap for `Sidebar.tsx`'s import of `focusSplitPane` from `SplitPaneWorkspace.tsx`:
 * keeps `ChatView` and the composer editor inside the `chat-view` chunk instead of pulling them
 * into `chat` (`native.tsx`) on non-thread routes like Inbox, Tasks, and framed pages (D927).
 */
export function focusSplitPane(paneId: string): boolean {
  const paneElement = document.querySelector<HTMLElement>(
    `[data-split-pane-id="${CSS.escape(paneId)}"]`,
  );
  if (!paneElement) return false;
  paneElement.scrollIntoView({ behavior: "smooth", inline: "nearest" });
  const focusTarget =
    paneElement.querySelector<HTMLElement>(
      '[data-testid="composer-editor"][contenteditable="true"], [contenteditable="true"], textarea:not(:disabled), input:not(:disabled)',
    ) ?? paneElement;
  focusTarget.focus({ preventScroll: true });
  return true;
}

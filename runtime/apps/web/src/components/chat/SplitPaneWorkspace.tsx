import { scopeThreadRef, scopedThreadKey } from "@nabla-engine/client-runtime/environment";
import type { ScopedThreadRef } from "@nabla-engine/contracts";
import { GripVerticalIcon, Maximize2Icon, XIcon } from "lucide-react";
import { Fragment, useEffect, useEffectEvent, useRef, useState, type ReactNode } from "react";

import { ComposerHandleContext } from "../../composerHandleContext";
import { useDiffPanelStore } from "../../diffPanelStore";
import type { SideChatParentPanel } from "../../lib/sideChatPane";
import { cn } from "../../lib/utils";
import { hostRightPanel, useRightPanelStore } from "../../rightPanelStore";
import {
  ROUTE_PANE_ID,
  useSplitPaneStore,
  type SplitPaneDropPreview,
  type SplitPaneEntry,
} from "../../splitPaneStore";
import { useQuietThreadShell } from "../../state/entities";
import { useEnvironmentShellHasSnapshot } from "../../state/shell";
import ChatView from "../ChatView";
import { Button } from "../ui/button";
import { Tooltip, TooltipPopup, TooltipProvider, TooltipTrigger } from "../ui/tooltip";
import { BackgroundThreadContext } from "./backgroundThread";
import { SPLIT_PANE_DROP_EVENT, type SplitPaneDropDetail } from "./threadContextDrag";

const REORDER_DRAG_THRESHOLD_PX = 6;
const DEFAULT_WEIGHT = 1;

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

function dropPreviewActionLabel(preview: SplitPaneDropPreview): string {
  if (preview.side === "replace") return "Open in pane";
  if (preview.kind === "move") return preview.side === "left" ? "Move left" : "Move right";
  return preview.side === "left" ? "Split left" : "Split right";
}

function SplitDropOverlay({ preview }: { readonly preview: SplitPaneDropPreview }) {
  const regionClassName =
    preview.side === "left"
      ? "inset-y-2 left-2 right-1/2"
      : preview.side === "right"
        ? "inset-y-2 left-1/2 right-2"
        : "inset-2";
  return (
    <div
      aria-hidden="true"
      data-testid="split-pane-drop-overlay"
      data-drop-side={preview.side}
      data-drop-kind={preview.kind}
      className={cn(
        "pointer-events-none absolute z-30 flex items-center justify-center rounded-lg border-2 border-dashed border-primary bg-primary/10 backdrop-blur-xs transition-all",
        regionClassName,
      )}
    >
      <div className="flex max-w-64 flex-col items-center gap-0.5 rounded-md border border-primary/30 bg-popover/95 px-3 py-1.5 text-center shadow-sm">
        <span className="text-xs font-semibold text-primary">
          {dropPreviewActionLabel(preview)}
        </span>
        <span className="max-w-full truncate text-xs text-muted-foreground">{preview.label}</span>
      </div>
    </div>
  );
}

function SplitPaneHeader(props: {
  readonly paneId: string;
  readonly threadRef: ScopedThreadRef | null;
  readonly isFocused: boolean;
  readonly onFocusSingle: () => void;
  readonly onClose: () => void;
}) {
  const { paneId, threadRef, isFocused, onFocusSingle, onClose } = props;
  const shell = useQuietThreadShell(threadRef);
  const title = shell?.title.trim() || "Thread";
  const cleanupRef = useRef<(() => void) | null>(null);

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- detaches document pointer listeners and clears owned drag preview if this header unmounts mid-reorder
  useEffect(
    () => () => {
      if (cleanupRef.current !== null) {
        cleanupRef.current();
        if (useSplitPaneStore.getState().dragPreview?.sourcePaneId === paneId) {
          useSplitPaneStore.getState().setDragPreview(null);
        }
      }
    },
    [paneId],
  );

  const handleHeaderPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!event.isPrimary || event.button !== 0) return;
    if ((event.target as Element).closest("button")) return;
    const startX = event.clientX;
    const startY = event.clientY;
    const pointerId = event.pointerId;
    let dragging = false;

    const findTarget = (x: number, y: number) => {
      const paneEl = document.elementFromPoint(x, y)?.closest<HTMLElement>("[data-split-pane-id]");
      const targetPaneId = paneEl?.dataset.splitPaneId;
      if (!paneEl || !targetPaneId || targetPaneId === paneId) return null;
      const rect = paneEl.getBoundingClientRect();
      const ratio = (x - rect.left) / Math.max(rect.width, 1);
      const side: "left" | "right" = ratio < 0.5 ? "left" : "right";
      return { targetPaneId, side };
    };

    const cleanup = () => {
      document.removeEventListener("pointermove", onMove, true);
      document.removeEventListener("pointerup", onUp, true);
      document.removeEventListener("pointercancel", onCancel, true);
      document.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("blur", onBlur);
      if (cleanupRef.current === cleanup) cleanupRef.current = null;
    };

    const onBlur = () => {
      cleanup();
      useSplitPaneStore.getState().setDragPreview(null);
    };

    const onMove = (moveEvent: PointerEvent) => {
      if (moveEvent.pointerId !== pointerId) return;
      if ((moveEvent.buttons & 1) === 0) {
        onBlur();
        return;
      }
      if (!dragging) {
        if (
          Math.hypot(moveEvent.clientX - startX, moveEvent.clientY - startY) <=
          REORDER_DRAG_THRESHOLD_PX
        ) {
          return;
        }
        dragging = true;
      }
      if (moveEvent.cancelable) moveEvent.preventDefault();
      const hit = findTarget(moveEvent.clientX, moveEvent.clientY);
      useSplitPaneStore.getState().setDragPreview(
        hit
          ? {
              targetPaneId: hit.targetPaneId,
              side: hit.side,
              label: title,
              kind: "move",
              sourcePaneId: paneId,
            }
          : null,
      );
    };

    const onUp = (upEvent: PointerEvent) => {
      if (upEvent.pointerId !== pointerId) return;
      cleanup();
      if (dragging) {
        const hit = findTarget(upEvent.clientX, upEvent.clientY);
        if (hit) {
          useSplitPaneStore.getState().movePane({
            sourcePaneId: paneId,
            targetPaneId: hit.targetPaneId,
            side: hit.side,
          });
        } else {
          useSplitPaneStore.getState().setDragPreview(null);
        }
      }
    };

    const onCancel = (cancelEvent: PointerEvent) => {
      if (cancelEvent.pointerId !== pointerId) return;
      cleanup();
      useSplitPaneStore.getState().setDragPreview(null);
    };

    const onKeyDown = (keyEvent: KeyboardEvent) => {
      if (keyEvent.code !== "Escape") return;
      cleanup();
      useSplitPaneStore.getState().setDragPreview(null);
    };

    cleanupRef.current?.();
    cleanupRef.current = cleanup;
    document.addEventListener("pointermove", onMove, { capture: true, passive: false });
    document.addEventListener("pointerup", onUp, { capture: true });
    document.addEventListener("pointercancel", onCancel, { capture: true });
    document.addEventListener("keydown", onKeyDown, { capture: true });
    window.addEventListener("blur", onBlur);
  };

  return (
    <div
      data-split-pane-header=""
      data-focused={isFocused ? "true" : undefined}
      onPointerDown={handleHeaderPointerDown}
      className="relative flex h-9 shrink-0 items-center gap-1.5 border-b border-border bg-background pr-1.5 pl-2 select-none"
    >
      <span
        aria-hidden
        className={cn(
          "pointer-events-none absolute inset-x-0 top-0 h-0.5 transition-colors",
          isFocused ? "bg-primary" : "bg-transparent",
        )}
      />
      <span
        aria-hidden
        data-testid="split-pane-drag-handle"
        className="inline-flex shrink-0 cursor-grab items-center text-muted-foreground active:cursor-grabbing"
      >
        <GripVerticalIcon className="size-3.5" />
      </span>
      <span className="min-w-0 flex-1 truncate text-xs font-medium text-foreground">{title}</span>
      <Tooltip>
        <TooltipTrigger
          render={
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="Open full width"
              onClick={(event) => {
                event.stopPropagation();
                onFocusSingle();
              }}
            >
              <Maximize2Icon />
            </Button>
          }
        />
        <TooltipPopup side="bottom">Open full width</TooltipPopup>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger
          render={
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="Close pane"
              onClick={(event) => {
                event.stopPropagation();
                onClose();
              }}
            >
              <XIcon />
            </Button>
          }
        />
        <TooltipPopup side="bottom">Close pane</TooltipPopup>
      </Tooltip>
    </div>
  );
}

function SplitPaneDivider(props: {
  readonly leftPaneId: string;
  readonly rightPaneId: string;
  readonly workspaceRef: React.RefObject<HTMLDivElement | null>;
}) {
  const { leftPaneId, rightPaneId, workspaceRef } = props;
  const [isResizing, setIsResizing] = useState(false);
  const cleanupRef = useRef<(() => void) | null>(null);

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- detaches resize drag listeners if this divider unmounts mid-drag
  useEffect(() => () => cleanupRef.current?.(), []);

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!event.isPrimary || event.button !== 0) return;
    event.preventDefault();
    const workspace = workspaceRef.current;
    if (!workspace) return;
    const leftEl = workspace.querySelector<HTMLElement>(
      `[data-split-pane-id="${CSS.escape(leftPaneId)}"]`,
    );
    const rightEl = workspace.querySelector<HTMLElement>(
      `[data-split-pane-id="${CSS.escape(rightPaneId)}"]`,
    );
    const pairWidth =
      (leftEl?.getBoundingClientRect().width ?? 0) + (rightEl?.getBoundingClientRect().width ?? 0);
    if (pairWidth <= 0) return;

    const { weights } = useSplitPaneStore.getState();
    const startLeftWeight = weights[leftPaneId] ?? DEFAULT_WEIGHT;
    const startRightWeight = weights[rightPaneId] ?? DEFAULT_WEIGHT;
    const totalWeight = startLeftWeight + startRightWeight;
    const startX = event.clientX;
    const pointerId = event.pointerId;
    setIsResizing(true);

    const cleanup = () => {
      setIsResizing(false);
      document.removeEventListener("pointermove", onMove, true);
      document.removeEventListener("pointerup", onUp, true);
      document.removeEventListener("pointercancel", onUp, true);
      window.removeEventListener("blur", cleanup);
      if (cleanupRef.current === cleanup) cleanupRef.current = null;
    };

    const onMove = (moveEvent: PointerEvent) => {
      if (moveEvent.pointerId !== pointerId) return;
      if ((moveEvent.buttons & 1) === 0) {
        cleanup();
        return;
      }
      if (moveEvent.cancelable) moveEvent.preventDefault();
      const deltaWeight = ((moveEvent.clientX - startX) / pairWidth) * totalWeight;
      useSplitPaneStore
        .getState()
        .setPaneWeights(
          leftPaneId,
          startLeftWeight + deltaWeight,
          rightPaneId,
          startRightWeight - deltaWeight,
        );
    };

    const onUp = (upEvent: PointerEvent) => {
      if (upEvent.pointerId !== pointerId) return;
      cleanup();
    };

    cleanupRef.current?.();
    cleanupRef.current = cleanup;
    document.addEventListener("pointermove", onMove, { capture: true, passive: false });
    document.addEventListener("pointerup", onUp, { capture: true });
    document.addEventListener("pointercancel", onUp, { capture: true });
    window.addEventListener("blur", cleanup);
  };

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize split panes"
      data-testid="split-pane-divider"
      data-split-divider-left={leftPaneId}
      data-split-divider-right={rightPaneId}
      data-resizing={isResizing ? "true" : undefined}
      onPointerDown={handlePointerDown}
      onDoubleClick={() => useSplitPaneStore.getState().resetWeights()}
      className="group/split-divider relative z-10 flex w-1.5 shrink-0 cursor-col-resize items-stretch justify-center bg-transparent select-none"
    >
      <span
        aria-hidden
        className={cn(
          "w-px transition-colors group-hover/split-divider:w-0.5 group-hover/split-divider:bg-primary/70",
          isResizing ? "w-0.5 bg-primary" : "bg-border",
        )}
      />
    </div>
  );
}

function SecondarySplitPane(props: {
  readonly pane: Extract<SplitPaneEntry, { kind: "thread" }>;
  readonly routeThreadRef: ScopedThreadRef | null;
}) {
  const { pane, routeThreadRef } = props;
  const { threadRef } = pane;
  const shell = useQuietThreadShell(threadRef);
  const snapshotLoaded = useEnvironmentShellHasSnapshot(threadRef.environmentId);
  const seenShellRef = useRef(false);

  const routeEnvironmentId = routeThreadRef?.environmentId ?? null;
  const routeThreadId = routeThreadRef?.threadId ?? null;

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- routes file and PR right-panel opens from this split pane to the route thread's host panel
  useEffect(() => {
    if (routeEnvironmentId === null || routeThreadId === null) return;
    return hostRightPanel(threadRef, scopeThreadRef(routeEnvironmentId, routeThreadId));
  }, [routeEnvironmentId, routeThreadId, threadRef]);

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- tracks shell presence and closes this split pane automatically when its thread is deleted
  useEffect(() => {
    if (shell !== null) seenShellRef.current = true;
    const isDeleted =
      shell?.deletedAt != null || (snapshotLoaded && shell === null && seenShellRef.current);
    if (!isDeleted) return;
    const deletedKey = scopedThreadKey(threadRef);
    useSplitPaneStore
      .getState()
      .pruneDeletedThreads((candidate) => scopedThreadKey(candidate) === deletedKey);
  }, [shell, snapshotLoaded, threadRef]);

  const splitParentPanel: SideChatParentPanel = {
    openToolDiff: (target) => {
      if (!routeThreadRef) return;
      useDiffPanelStore.getState().selectToolCall(routeThreadRef, {
        ...target,
        sourceThreadRef: target.sourceThreadRef ?? threadRef,
      });
      useRightPanelStore.getState().open(routeThreadRef, "diff");
    },
  };

  return (
    <div
      data-split-chat-pane={pane.id}
      className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden"
    >
      <BackgroundThreadContext value>
        <ComposerHandleContext value={null}>
          <ChatView
            environmentId={threadRef.environmentId}
            threadId={threadRef.threadId}
            routeKind="server"
            embedded={splitParentPanel}
          />
        </ComposerHandleContext>
      </BackgroundThreadContext>
    </div>
  );
}

export function SplitPaneWorkspace(props: {
  readonly routeThreadRef: ScopedThreadRef | null;
  readonly routeView: ReactNode;
  readonly onNavigateToThread: (threadRef: ScopedThreadRef) => void;
}) {
  const { routeThreadRef, routeView, onNavigateToThread } = props;
  const panes = useSplitPaneStore((state) => state.panes);
  const weights = useSplitPaneStore((state) => state.weights);
  const focusedPaneId = useSplitPaneStore((state) => state.focusedPaneId);
  const dragPreview = useSplitPaneStore((state) => state.dragPreview);
  const workspaceRef = useRef<HTMLDivElement | null>(null);

  const handleSplitDrop = useEffectEvent((detail: SplitPaneDropDetail) => {
    const result = useSplitPaneStore.getState().dropThreadsOnPane({
      threads: detail.threads,
      targetPaneId: detail.targetPaneId,
      side: detail.side,
      routeThreadRef,
    });
    if (result.navigateTo !== null) {
      onNavigateToThread(result.navigateTo);
    }
  });

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- subscribes the split workspace container to sidebar/palette thread split drops
  useEffect(() => {
    const node = workspaceRef.current;
    if (!node) return;
    const listener = (event: Event) => {
      event.preventDefault();
      handleSplitDrop((event as CustomEvent<SplitPaneDropDetail>).detail);
    };
    node.addEventListener(SPLIT_PANE_DROP_EVENT, listener);
    return () => node.removeEventListener(SPLIT_PANE_DROP_EVENT, listener);
  }, []);

  const routeThreadKey = routeThreadRef ? scopedThreadKey(routeThreadRef) : null;
  // Filter out any secondary pane duplicating the active route thread directly during render so
  // two ChatView instances for the same thread never mount or commit even for one frame.
  const visiblePanes =
    routeThreadKey === null
      ? panes
      : panes.filter((pane) => !(pane.kind === "thread" && pane.id === routeThreadKey));
  const isMultiPane = visiblePanes.length > 1;
  const effectiveFocusedPaneId = visiblePanes.some((pane) => pane.id === focusedPaneId)
    ? focusedPaneId
    : ROUTE_PANE_ID;

  return (
    <TooltipProvider delay={150} closeDelay={0} timeout={400}>
      <div
        ref={workspaceRef}
        data-split-pane-workspace=""
        data-split-pane-count={visiblePanes.length}
        className={cn(
          "flex h-full min-h-0 w-full min-w-0 flex-1 bg-background",
          isMultiPane ? "overflow-x-auto overflow-y-hidden" : "overflow-hidden",
        )}
      >
        {visiblePanes.map((pane, index) => {
          const paneThreadRef = pane.kind === "route" ? routeThreadRef : pane.threadRef;
          const paneThreadKey = pane.kind === "route" ? routeThreadKey : pane.id;
          const isFocused = effectiveFocusedPaneId === pane.id;
          const weight = weights[pane.id] ?? DEFAULT_WEIGHT;
          const showPreview = dragPreview !== null && dragPreview.targetPaneId === pane.id;
          const nextPane = visiblePanes[index + 1];

          return (
            <Fragment key={pane.id}>
              <div
                data-split-pane-id={pane.id}
                data-split-pane-thread-key={paneThreadKey ?? undefined}
                data-split-pane-focused={isFocused ? "true" : undefined}
                tabIndex={-1}
                onPointerDownCapture={() => useSplitPaneStore.getState().setFocusedPane(pane.id)}
                onFocusCapture={() => useSplitPaneStore.getState().setFocusedPane(pane.id)}
                style={
                  isMultiPane ? { flexGrow: weight, flexShrink: 1, flexBasis: "0%" } : undefined
                }
                className={cn(
                  "relative flex h-full min-h-0 flex-col overflow-hidden bg-background outline-none",
                  isMultiPane ? "min-w-70" : "min-w-0 flex-1",
                )}
              >
                {isMultiPane ? (
                  <SplitPaneHeader
                    paneId={pane.id}
                    threadRef={paneThreadRef}
                    isFocused={isFocused}
                    onFocusSingle={() => {
                      const result = useSplitPaneStore
                        .getState()
                        .focusSinglePane({ paneId: pane.id, routeThreadRef });
                      if (result.navigateTo !== null) onNavigateToThread(result.navigateTo);
                    }}
                    onClose={() => {
                      const result = useSplitPaneStore
                        .getState()
                        .closePane({ paneId: pane.id, routeThreadRef });
                      if (result.navigateTo !== null) onNavigateToThread(result.navigateTo);
                    }}
                  />
                ) : null}
                {pane.kind === "route" ? (
                  // Scope fixed titlebar controls inside ChatView to the route pane while split.
                  <div
                    style={isMultiPane ? { contain: "layout" } : undefined}
                    className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden"
                  >
                    {routeView}
                  </div>
                ) : (
                  <SecondarySplitPane pane={pane} routeThreadRef={routeThreadRef} />
                )}
                {showPreview ? <SplitDropOverlay preview={dragPreview} /> : null}
              </div>
              {isMultiPane && nextPane ? (
                <SplitPaneDivider
                  leftPaneId={pane.id}
                  rightPaneId={nextPane.id}
                  workspaceRef={workspaceRef}
                />
              ) : null}
            </Fragment>
          );
        })}
      </div>
    </TooltipProvider>
  );
}

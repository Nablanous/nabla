import type { EnvironmentId, ScopedThreadRef } from "@nabla-engine/contracts";
import { type RefObject, useEffect, useEffectEvent, useSyncExternalStore } from "react";

import {
  ROUTE_PANE_ID,
  resolveSplitDropPreview,
  useSplitPaneStore,
  type SplitDropSide,
  type SplitPaneDropPreview,
} from "../../splitPaneStore";
import type { ThreadContextDropRef } from "./threadContextDrop.logic";

export const THREAD_CONTEXT_DROP_EVENT = "nabla-engine-thread-context-drop";
export const SPLIT_PANE_DROP_EVENT = "nabla-engine-split-pane-drop";

export interface SplitPaneDropDetail {
  readonly threads: ReadonlyArray<ThreadContextDropRef>;
  readonly targetPaneId: string;
  readonly side: SplitDropSide;
}

export function useThreadContextDrop(
  targetRef: RefObject<EventTarget | null>,
  environmentId: EnvironmentId,
  targetKey: string,
  onDrop: (refs: ReadonlyArray<ThreadContextDropRef>, isActive: () => boolean) => void,
) {
  const handleDrop = useEffectEvent(onDrop);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- subscribes the target element to thread-context drop events and marks old drops inactive
  useEffect(() => {
    const target = targetRef.current;
    if (!target) return;
    let active = true;
    const listener = (event: Event) =>
      handleDrop((event as CustomEvent<ReadonlyArray<ThreadContextDropRef>>).detail, () => active);
    target.addEventListener(THREAD_CONTEXT_DROP_EVENT, listener);
    return () => {
      active = false;
      target.removeEventListener(THREAD_CONTEXT_DROP_EVENT, listener);
    };
  }, [
    // oxlint-disable-next-line react/exhaustive-effect-dependencies -- A new environment or target ends the previous listener, so isActive reports false to drops still in flight for it.
    environmentId,
    targetKey,
    targetRef,
  ]);
}

const DROP_TARGET_ATTRIBUTE = "data-thread-context-drop";
const DROP_OVER_ATTRIBUTE = "data-thread-context-over";

export interface ThreadContextDragGhost {
  readonly x: number;
  readonly y: number;
  readonly title: string;
  readonly count: number;
  readonly splitHint?: string | undefined;
}

let ghost: ThreadContextDragGhost | null = null;
const listeners = new Set<() => void>();

function setGhost(next: ThreadContextDragGhost | null) {
  if (ghost === next) return;
  ghost = next;
  for (const listener of listeners) listener();
}

export function useThreadContextDragGhost(): ThreadContextDragGhost | null {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => ghost,
    () => null,
  );
}

let overTarget: HTMLElement | null = null;

function findDropTarget(point: { x: number; y: number }): HTMLElement | null {
  return (
    document
      .elementFromPoint(point.x, point.y)
      ?.closest<HTMLElement>(`[${DROP_TARGET_ATTRIBUTE}]`) ?? null
  );
}

function findSplitPaneTarget(point: { x: number; y: number }): HTMLElement | null {
  return (
    document.elementFromPoint(point.x, point.y)?.closest<HTMLElement>("[data-split-pane-id]") ??
    null
  );
}

function readRouteThreadKeyFromWorkspace(paneElement: HTMLElement): string | null {
  if (paneElement.dataset.splitPaneId === ROUTE_PANE_ID) {
    return paneElement.dataset.splitPaneThreadKey ?? null;
  }
  const routeElement = paneElement
    .closest("[data-split-pane-workspace]")
    ?.querySelector<HTMLElement>(`[data-split-pane-id="${ROUTE_PANE_ID}"]`);
  return routeElement?.dataset.splitPaneThreadKey ?? null;
}

function splitHintForPreview(preview: SplitPaneDropPreview): string {
  if (preview.side === "replace") return "Open in pane";
  if (preview.kind === "move") return preview.side === "left" ? "Move left" : "Move right";
  return preview.side === "left" ? "Split left" : "Split right";
}

function resolveSplitPaneHit(
  point: { x: number; y: number },
  title: string,
  threads?: ReadonlyArray<ScopedThreadRef>,
): { readonly element: HTMLElement; readonly preview: SplitPaneDropPreview } | null {
  const paneElement = findSplitPaneTarget(point);
  const targetPaneId = paneElement?.dataset.splitPaneId;
  if (!paneElement || !targetPaneId) return null;
  const rect = paneElement.getBoundingClientRect();
  const ratio = (point.x - rect.left) / Math.max(rect.width, 1);
  const preview = resolveSplitDropPreview({
    panes: useSplitPaneStore.getState().panes,
    targetPaneId,
    ratio,
    label: title,
    threads,
    routeThreadKey: readRouteThreadKeyFromWorkspace(paneElement),
  });
  return preview === null ? null : { element: paneElement, preview };
}

export function moveThreadContextDrag(
  point: { x: number; y: number },
  label: { title: string; count: number },
  threads?: ReadonlyArray<ScopedThreadRef>,
) {
  const target = findDropTarget(point);
  if (target !== overTarget) {
    overTarget?.removeAttribute(DROP_OVER_ATTRIBUTE);
    target?.setAttribute(DROP_OVER_ATTRIBUTE, "true");
    overTarget = target;
  }
  if (target !== null) {
    useSplitPaneStore.getState().setDragPreview(null);
    setGhost({ x: point.x, y: point.y, ...label });
    return;
  }
  const hit = resolveSplitPaneHit(point, label.title, threads);
  useSplitPaneStore.getState().setDragPreview(hit?.preview ?? null);
  setGhost({
    x: point.x,
    y: point.y,
    ...label,
    ...(hit ? { splitHint: splitHintForPreview(hit.preview) } : {}),
  });
}

export function endThreadContextDrag() {
  overTarget?.removeAttribute(DROP_OVER_ATTRIBUTE);
  overTarget = null;
  useSplitPaneStore.getState().setDragPreview(null);
  setGhost(null);
}

export function dropThreadContext(
  point: { x: number; y: number },
  threads: ReadonlyArray<ThreadContextDropRef>,
): boolean {
  if (threads.length === 0) return false;
  const target = findDropTarget(point);
  if (target) {
    useSplitPaneStore.getState().setDragPreview(null);
    target.dispatchEvent(new CustomEvent(THREAD_CONTEXT_DROP_EVENT, { detail: threads }));
    return true;
  }
  const hit = resolveSplitPaneHit(point, threads[0]?.title ?? "Thread", threads);
  useSplitPaneStore.getState().setDragPreview(null);
  if (!hit) return false;
  const event = new CustomEvent<SplitPaneDropDetail>(SPLIT_PANE_DROP_EVENT, {
    bubbles: true,
    cancelable: true,
    detail: {
      threads,
      targetPaneId: hit.preview.targetPaneId,
      side: hit.preview.side,
    },
  });
  hit.element.dispatchEvent(event);
  return event.defaultPrevented;
}

export function threadContextDropTargetProps() {
  return { [DROP_TARGET_ATTRIBUTE]: "true" } as const;
}

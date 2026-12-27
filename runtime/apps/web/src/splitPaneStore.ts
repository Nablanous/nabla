import { scopedThreadKey } from "@nabla-engine/client-runtime/environment";
import type { ScopedThreadRef } from "@nabla-engine/contracts";
import { create } from "zustand";

export const MAX_SPLIT_PANES = 4;
export const ROUTE_PANE_ID = "route";

const DEFAULT_PANE_WEIGHT = 1;
const MIN_PANE_WEIGHT = 0.2;

export type SplitDropSide = "left" | "right" | "replace";

export type SplitPaneEntry =
  | { readonly id: typeof ROUTE_PANE_ID; readonly kind: "route" }
  | { readonly id: string; readonly kind: "thread"; readonly threadRef: ScopedThreadRef };

export interface SplitPaneDropPreview {
  readonly targetPaneId: string;
  readonly side: SplitDropSide;
  readonly label: string;
  readonly kind: "split" | "move" | "replace";
  readonly sourcePaneId?: string | undefined;
}

export interface SplitPaneNavigationResult {
  readonly navigateTo: ScopedThreadRef | null;
}

interface SplitPaneStoreState {
  readonly panes: ReadonlyArray<SplitPaneEntry>;
  readonly weights: Readonly<Record<string, number>>;
  readonly focusedPaneId: string;
  readonly dragPreview: SplitPaneDropPreview | null;
  readonly dropThreadsOnPane: (input: {
    readonly threads: ReadonlyArray<ScopedThreadRef>;
    readonly targetPaneId: string;
    readonly side: SplitDropSide;
    readonly routeThreadRef: ScopedThreadRef | null;
  }) => SplitPaneNavigationResult;
  readonly movePane: (input: {
    readonly sourcePaneId: string;
    readonly targetPaneId: string;
    readonly side: "left" | "right";
  }) => void;
  readonly closePane: (input: {
    readonly paneId: string;
    readonly routeThreadRef: ScopedThreadRef | null;
  }) => SplitPaneNavigationResult;
  readonly focusSinglePane: (input: {
    readonly paneId: string;
    readonly routeThreadRef: ScopedThreadRef | null;
  }) => SplitPaneNavigationResult;
  readonly reconcileRouteThread: (routeThreadRef: ScopedThreadRef | null) => void;
  readonly pruneDeletedThreads: (isDeleted: (threadRef: ScopedThreadRef) => boolean) => void;
  readonly setPaneWeights: (
    leftId: string,
    leftWeight: number,
    rightId: string,
    rightWeight: number,
  ) => void;
  readonly resetWeights: () => void;
  readonly setDragPreview: (preview: SplitPaneDropPreview | null) => void;
  readonly setFocusedPane: (paneId: string) => void;
}

const INITIAL_PANES: ReadonlyArray<SplitPaneEntry> = [{ id: ROUTE_PANE_ID, kind: "route" }];
const INITIAL_WEIGHTS: Readonly<Record<string, number>> = { [ROUTE_PANE_ID]: DEFAULT_PANE_WEIGHT };

function deduplicateThreads(
  threads: ReadonlyArray<ScopedThreadRef>,
): ReadonlyArray<ScopedThreadRef> {
  const seen = new Set<string>();
  const result: ScopedThreadRef[] = [];
  for (const thread of threads) {
    const key = scopedThreadKey(thread);
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(thread);
  }
  return result;
}

function findOpenPaneId(
  panes: ReadonlyArray<SplitPaneEntry>,
  threadKey: string,
  routeThreadKey: string | null,
): string | null {
  if (routeThreadKey !== null && threadKey === routeThreadKey) return ROUTE_PANE_ID;
  const secondary = panes.find((pane) => pane.kind === "thread" && pane.id === threadKey);
  return secondary ? secondary.id : null;
}

function retainPaneWeights(
  panes: ReadonlyArray<SplitPaneEntry>,
  weights: Readonly<Record<string, number>>,
): Record<string, number> {
  if (panes.length <= 1) {
    const only = panes[0];
    return only ? { [only.id]: DEFAULT_PANE_WEIGHT } : { [ROUTE_PANE_ID]: DEFAULT_PANE_WEIGHT };
  }
  const next: Record<string, number> = {};
  for (const pane of panes) {
    const weight = weights[pane.id];
    next[pane.id] =
      typeof weight === "number" && Number.isFinite(weight) && weight > 0
        ? weight
        : DEFAULT_PANE_WEIGHT;
  }
  return next;
}

function reorderPaneList(
  panes: ReadonlyArray<SplitPaneEntry>,
  sourcePaneId: string,
  targetPaneId: string,
  side: "left" | "right",
): ReadonlyArray<SplitPaneEntry> | null {
  if (sourcePaneId === targetPaneId) return null;
  const sourceEntry = panes.find((pane) => pane.id === sourcePaneId);
  if (!sourceEntry || !panes.some((pane) => pane.id === targetPaneId)) return null;
  const remaining = panes.filter((pane) => pane.id !== sourcePaneId);
  const targetIndex = remaining.findIndex((pane) => pane.id === targetPaneId);
  if (targetIndex === -1) return null;
  const insertIndex = side === "left" ? targetIndex : targetIndex + 1;
  const nextPanes = [
    ...remaining.slice(0, insertIndex),
    sourceEntry,
    ...remaining.slice(insertIndex),
  ];
  const unchanged = nextPanes.every((pane, index) => pane.id === panes[index]?.id);
  return unchanged ? null : nextPanes;
}

export function resolveSplitDropPreview(input: {
  readonly panes: ReadonlyArray<SplitPaneEntry>;
  readonly targetPaneId: string;
  readonly ratio: number;
  readonly label: string;
  readonly threads?: ReadonlyArray<ScopedThreadRef> | undefined;
  readonly routeThreadKey: string | null;
}): SplitPaneDropPreview | null {
  const { panes, targetPaneId, ratio, label, threads, routeThreadKey } = input;
  if (!panes.some((pane) => pane.id === targetPaneId)) return null;

  const uniqueKeys =
    threads && threads.length > 0 ? [...new Set(threads.map((t) => scopedThreadKey(t)))] : null;
  const singleKey = uniqueKeys?.length === 1 ? uniqueKeys[0]! : null;
  const existingPaneId =
    singleKey === null ? null : findOpenPaneId(panes, singleKey, routeThreadKey);

  if (existingPaneId === targetPaneId) return null;

  if (panes.length <= 1) {
    const side: SplitDropSide = ratio < 0.5 ? "left" : "right";
    return { targetPaneId, side, label, kind: "split" };
  }

  if (panes.length >= MAX_SPLIT_PANES) {
    if (existingPaneId !== null) {
      const side: SplitDropSide = ratio < 0.5 ? "left" : "right";
      return { targetPaneId, side, label, kind: "move" };
    }
    if (uniqueKeys !== null) {
      const canReplace =
        targetPaneId === ROUTE_PANE_ID
          ? uniqueKeys.some((key) => key !== routeThreadKey)
          : uniqueKeys.some((key) => key !== targetPaneId && key !== routeThreadKey);
      if (!canReplace) return null;
    }
    return { targetPaneId, side: "replace", label, kind: "replace" };
  }

  const side: SplitDropSide = ratio < 0.35 ? "left" : ratio > 0.65 ? "right" : "replace";
  if (existingPaneId !== null) {
    if (side === "replace") {
      if (existingPaneId === ROUTE_PANE_ID) return null;
      return { targetPaneId, side: "replace", label, kind: "replace" };
    }
    return { targetPaneId, side, label, kind: "move" };
  }

  if (uniqueKeys !== null) {
    if (side === "replace") {
      const canReplace =
        targetPaneId === ROUTE_PANE_ID
          ? uniqueKeys.some((key) => key !== routeThreadKey)
          : uniqueKeys.some((key) => key !== targetPaneId && key !== routeThreadKey);
      if (!canReplace) return null;
    } else {
      const hasNew = uniqueKeys.some((key) => findOpenPaneId(panes, key, routeThreadKey) === null);
      if (!hasNew) return null;
    }
  }

  return { targetPaneId, side, label, kind: side === "replace" ? "replace" : "split" };
}

export const useSplitPaneStore = create<SplitPaneStoreState>()((set, get) => ({
  panes: INITIAL_PANES,
  weights: INITIAL_WEIGHTS,
  focusedPaneId: ROUTE_PANE_ID,
  dragPreview: null,

  dropThreadsOnPane: ({ threads, targetPaneId, side, routeThreadRef }) => {
    const uniqueThreads = deduplicateThreads(threads);
    if (uniqueThreads.length === 0) return { navigateTo: null };

    const state = get();
    const targetIndex = state.panes.findIndex((pane) => pane.id === targetPaneId);
    if (targetIndex === -1) return { navigateTo: null };

    const routeKey = routeThreadRef ? scopedThreadKey(routeThreadRef) : null;

    if (uniqueThreads.length === 1 && side !== "replace") {
      const onlyKey = scopedThreadKey(uniqueThreads[0]!);
      const existingPaneId = findOpenPaneId(state.panes, onlyKey, routeKey);
      if (existingPaneId !== null) {
        if (state.panes.length <= 1 || existingPaneId === targetPaneId) {
          if (state.dragPreview !== null) set({ dragPreview: null });
          return { navigateTo: null };
        }
        const reordered = reorderPaneList(state.panes, existingPaneId, targetPaneId, side);
        set({
          ...(reordered ? { panes: reordered } : {}),
          focusedPaneId: existingPaneId,
          dragPreview: null,
        });
        return { navigateTo: null };
      }
    }

    if (side === "replace") {
      if (targetPaneId === ROUTE_PANE_ID) {
        const replacement = uniqueThreads.find((thread) => scopedThreadKey(thread) !== routeKey);
        if (!replacement) {
          if (state.dragPreview !== null) set({ dragPreview: null });
          return { navigateTo: null };
        }
        const replacementKey = scopedThreadKey(replacement);
        const nextPanes = state.panes.filter(
          (pane) => !(pane.kind === "thread" && pane.id === replacementKey),
        );
        set({
          panes: nextPanes,
          weights: retainPaneWeights(nextPanes, state.weights),
          focusedPaneId: ROUTE_PANE_ID,
          dragPreview: null,
        });
        return { navigateTo: replacement };
      }

      const replacement = uniqueThreads.find((thread) => {
        const key = scopedThreadKey(thread);
        return key !== targetPaneId && key !== routeKey;
      });
      if (!replacement) {
        if (state.dragPreview !== null) set({ dragPreview: null });
        return { navigateTo: null };
      }
      const replacementKey = scopedThreadKey(replacement);
      const preservedWeight = state.weights[targetPaneId] ?? DEFAULT_PANE_WEIGHT;
      const nextPanes: SplitPaneEntry[] = [];
      for (const pane of state.panes) {
        if (pane.id === targetPaneId) {
          nextPanes.push({ id: replacementKey, kind: "thread", threadRef: replacement });
        } else if (!(pane.kind === "thread" && pane.id === replacementKey)) {
          nextPanes.push(pane);
        }
      }
      const nextWeights = retainPaneWeights(nextPanes, {
        ...state.weights,
        [replacementKey]: preservedWeight,
      });
      set({
        panes: nextPanes,
        weights: nextWeights,
        focusedPaneId: replacementKey,
        dragPreview: null,
      });
      return { navigateTo: null };
    }

    const availableSlots = Math.max(0, MAX_SPLIT_PANES - state.panes.length);
    const newThreads = uniqueThreads.filter(
      (thread) => findOpenPaneId(state.panes, scopedThreadKey(thread), routeKey) === null,
    );
    if (availableSlots === 0 || newThreads.length === 0) {
      if (state.dragPreview !== null) set({ dragPreview: null });
      return { navigateTo: null };
    }

    const insertedEntries: SplitPaneEntry[] = newThreads
      .slice(0, availableSlots)
      .map((threadRef) => ({
        id: scopedThreadKey(threadRef),
        kind: "thread" as const,
        threadRef,
      }));
    const insertIndex = side === "left" ? targetIndex : targetIndex + 1;
    const nextPanes = [
      ...state.panes.slice(0, insertIndex),
      ...insertedEntries,
      ...state.panes.slice(insertIndex),
    ];

    const existingWeightSum = state.panes.reduce(
      (sum, pane) => sum + (state.weights[pane.id] ?? DEFAULT_PANE_WEIGHT),
      0,
    );
    const fairWeight =
      state.panes.length > 0 ? existingWeightSum / state.panes.length : DEFAULT_PANE_WEIGHT;
    const mergedWeights: Record<string, number> = { ...state.weights };
    for (const pane of state.panes) {
      mergedWeights[pane.id] ??= DEFAULT_PANE_WEIGHT;
    }
    for (const entry of insertedEntries) {
      mergedWeights[entry.id] = fairWeight;
    }

    set({
      panes: nextPanes,
      weights: retainPaneWeights(nextPanes, mergedWeights),
      focusedPaneId: insertedEntries[0]!.id,
      dragPreview: null,
    });
    return { navigateTo: null };
  },

  movePane: ({ sourcePaneId, targetPaneId, side }) =>
    set((state) => {
      const reordered = reorderPaneList(state.panes, sourcePaneId, targetPaneId, side);
      if (!reordered) {
        return state.dragPreview === null ? state : { dragPreview: null };
      }
      return {
        panes: reordered,
        focusedPaneId: sourcePaneId,
        dragPreview: null,
      };
    }),

  closePane: ({ paneId }) => {
    const state = get();
    if (state.panes.length <= 1) return { navigateTo: null };
    const index = state.panes.findIndex((pane) => pane.id === paneId);
    if (index === -1) return { navigateTo: null };

    if (paneId === ROUTE_PANE_ID) {
      const secondaryPanes = state.panes.filter(
        (pane): pane is Extract<SplitPaneEntry, { kind: "thread" }> => pane.kind === "thread",
      );
      if (secondaryPanes.length === 0) return { navigateTo: null };
      const promotedIndex = Math.min(index, secondaryPanes.length - 1);
      const promoted = secondaryPanes[promotedIndex]!;
      const nextPanes: SplitPaneEntry[] = secondaryPanes.map((pane, idx) =>
        idx === promotedIndex ? { id: ROUTE_PANE_ID, kind: "route" } : pane,
      );
      const nextWeights = retainPaneWeights(nextPanes, {
        ...state.weights,
        [ROUTE_PANE_ID]: state.weights[promoted.id] ?? DEFAULT_PANE_WEIGHT,
      });
      const nextFocused =
        state.focusedPaneId === ROUTE_PANE_ID || state.focusedPaneId === promoted.id
          ? ROUTE_PANE_ID
          : state.focusedPaneId;
      set({
        panes: nextPanes,
        weights: nextWeights,
        focusedPaneId: nextFocused,
        dragPreview: null,
      });
      return { navigateTo: promoted.threadRef };
    }

    const nextPanes = state.panes.filter((pane) => pane.id !== paneId);
    const nextFocused =
      state.focusedPaneId === paneId
        ? (nextPanes[Math.min(index, nextPanes.length - 1)]?.id ?? ROUTE_PANE_ID)
        : state.focusedPaneId;
    set({
      panes: nextPanes,
      weights: retainPaneWeights(nextPanes, state.weights),
      focusedPaneId: nextFocused,
      dragPreview: null,
    });
    return { navigateTo: null };
  },

  focusSinglePane: ({ paneId }) => {
    const state = get();
    const target = state.panes.find((pane) => pane.id === paneId);
    if (!target) return { navigateTo: null };
    set({
      panes: INITIAL_PANES,
      weights: INITIAL_WEIGHTS,
      focusedPaneId: ROUTE_PANE_ID,
      dragPreview: null,
    });
    return { navigateTo: target.kind === "thread" ? target.threadRef : null };
  },

  reconcileRouteThread: (routeThreadRef) =>
    set((state) => {
      if (routeThreadRef === null) return state;
      const routeKey = scopedThreadKey(routeThreadRef);
      const hasDuplicate = state.panes.some(
        (pane) => pane.kind === "thread" && pane.id === routeKey,
      );
      if (!hasDuplicate) return state;
      const nextPanes = state.panes.filter(
        (pane) => !(pane.kind === "thread" && pane.id === routeKey),
      );
      const clearPreview =
        state.dragPreview !== null &&
        (state.dragPreview.targetPaneId === routeKey ||
          state.dragPreview.sourcePaneId === routeKey);
      return {
        panes: nextPanes,
        weights: retainPaneWeights(nextPanes, state.weights),
        focusedPaneId: state.focusedPaneId === routeKey ? ROUTE_PANE_ID : state.focusedPaneId,
        ...(clearPreview ? { dragPreview: null } : {}),
      };
    }),

  pruneDeletedThreads: (isDeleted) =>
    set((state) => {
      const removedIndex = state.panes.findIndex(
        (pane) => pane.kind === "thread" && isDeleted(pane.threadRef),
      );
      if (removedIndex === -1) return state;
      const nextPanes = state.panes.filter(
        (pane) => pane.kind === "route" || !isDeleted(pane.threadRef),
      );
      const focusedStillPresent = nextPanes.some((pane) => pane.id === state.focusedPaneId);
      const nextFocused = focusedStillPresent
        ? state.focusedPaneId
        : (nextPanes[Math.min(removedIndex, nextPanes.length - 1)]?.id ?? ROUTE_PANE_ID);
      const clearPreview =
        state.dragPreview !== null &&
        (!nextPanes.some((pane) => pane.id === state.dragPreview!.targetPaneId) ||
          (state.dragPreview.sourcePaneId !== undefined &&
            !nextPanes.some((pane) => pane.id === state.dragPreview!.sourcePaneId)));
      return {
        panes: nextPanes,
        weights: retainPaneWeights(nextPanes, state.weights),
        focusedPaneId: nextFocused,
        ...(clearPreview ? { dragPreview: null } : {}),
      };
    }),

  setPaneWeights: (leftId, leftWeight, rightId, rightWeight) =>
    set((state) => {
      if (leftId === rightId) return state;
      if (
        !state.panes.some((pane) => pane.id === leftId) ||
        !state.panes.some((pane) => pane.id === rightId)
      ) {
        return state;
      }
      const total = leftWeight + rightWeight;
      if (!Number.isFinite(leftWeight) || !Number.isFinite(rightWeight) || total <= 0) {
        return state;
      }
      const minWeight = Math.min(MIN_PANE_WEIGHT, total * 0.25);
      const clampedLeft = Math.min(Math.max(leftWeight, minWeight), total - minWeight);
      const clampedRight = total - clampedLeft;
      if (state.weights[leftId] === clampedLeft && state.weights[rightId] === clampedRight) {
        return state;
      }
      return {
        weights: {
          ...state.weights,
          [leftId]: clampedLeft,
          [rightId]: clampedRight,
        },
      };
    }),

  resetWeights: () =>
    set((state) => {
      const next: Record<string, number> = {};
      let changed = false;
      for (const pane of state.panes) {
        next[pane.id] = DEFAULT_PANE_WEIGHT;
        if (state.weights[pane.id] !== DEFAULT_PANE_WEIGHT) changed = true;
      }
      return changed ? { weights: next } : state;
    }),

  setDragPreview: (preview) =>
    set((state) => {
      const current = state.dragPreview;
      if (
        current === preview ||
        (current !== null &&
          preview !== null &&
          current.targetPaneId === preview.targetPaneId &&
          current.side === preview.side &&
          current.label === preview.label &&
          current.kind === preview.kind &&
          current.sourcePaneId === preview.sourcePaneId)
      ) {
        return state;
      }
      return { dragPreview: preview };
    }),

  setFocusedPane: (paneId) =>
    set((state) => {
      if (state.focusedPaneId === paneId || !state.panes.some((pane) => pane.id === paneId)) {
        return state;
      }
      return { focusedPaneId: paneId };
    }),
}));

import { scopeThreadRef, scopedThreadKey } from "@nabla-engine/client-runtime/environment";
import { EnvironmentId, ThreadId } from "@nabla-engine/contracts";
import { beforeEach, describe, expect, it } from "vite-plus/test";

import {
  MAX_SPLIT_PANES,
  ROUTE_PANE_ID,
  resolveSplitDropPreview,
  useSplitPaneStore,
} from "./splitPaneStore";

const ENV = EnvironmentId.make("local");
const firstThread = scopeThreadRef(ENV, ThreadId.make("thread-1"));
const secondThread = scopeThreadRef(ENV, ThreadId.make("thread-2"));
const thirdThread = scopeThreadRef(ENV, ThreadId.make("thread-3"));
const fourthThread = scopeThreadRef(ENV, ThreadId.make("thread-4"));
const fifthThread = scopeThreadRef(ENV, ThreadId.make("thread-5"));

const keyOf = scopedThreadKey;

describe("splitPaneStore", () => {
  beforeEach(() => {
    useSplitPaneStore.setState(useSplitPaneStore.getInitialState(), true);
  });

  it("splits right and left from a single route pane with equal initial weights", () => {
    const store = useSplitPaneStore.getState();

    expect(
      store.dropThreadsOnPane({
        threads: [secondThread],
        targetPaneId: ROUTE_PANE_ID,
        side: "right",
        routeThreadRef: firstThread,
      }),
    ).toEqual({ navigateTo: null });

    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      ROUTE_PANE_ID,
      keyOf(secondThread),
    ]);
    expect(useSplitPaneStore.getState().weights).toEqual({
      [ROUTE_PANE_ID]: 1,
      [keyOf(secondThread)]: 1,
    });
    expect(useSplitPaneStore.getState().focusedPaneId).toBe(keyOf(secondThread));

    useSplitPaneStore.setState(useSplitPaneStore.getInitialState(), true);
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [secondThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "left",
      routeThreadRef: firstThread,
    });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      keyOf(secondThread),
      ROUTE_PANE_ID,
    ]);
  });

  it("treats dropping the sole route thread onto itself as a no-op", () => {
    const result = useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [firstThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "right",
      routeThreadRef: firstThread,
    });
    expect(result).toEqual({ navigateTo: null });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID]);
  });

  it("splits up to MAX_SPLIT_PANES (4) and allows replace at max", () => {
    const { dropThreadsOnPane } = useSplitPaneStore.getState();
    dropThreadsOnPane({
      threads: [secondThread, thirdThread, fourthThread, fifthThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "right",
      routeThreadRef: firstThread,
    });
    expect(useSplitPaneStore.getState().panes).toHaveLength(MAX_SPLIT_PANES);
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      ROUTE_PANE_ID,
      keyOf(secondThread),
      keyOf(thirdThread),
      keyOf(fourthThread),
    ]);

    // Additional split at max is a clean no-op.
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [fifthThread],
      targetPaneId: keyOf(fourthThread),
      side: "right",
      routeThreadRef: firstThread,
    });
    expect(useSplitPaneStore.getState().panes).toHaveLength(MAX_SPLIT_PANES);

    // Replace on a secondary pane preserves position and weight.
    useSplitPaneStore.getState().setPaneWeights(keyOf(secondThread), 1.4, keyOf(thirdThread), 0.6);
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [fifthThread],
      targetPaneId: keyOf(secondThread),
      side: "replace",
      routeThreadRef: firstThread,
    });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      ROUTE_PANE_ID,
      keyOf(fifthThread),
      keyOf(thirdThread),
      keyOf(fourthThread),
    ]);
    expect(useSplitPaneStore.getState().weights[keyOf(fifthThread)]).toBeCloseTo(1.4);
    expect(useSplitPaneStore.getState().focusedPaneId).toBe(keyOf(fifthThread));
  });

  it("moves an already-open thread instead of duplicating it", () => {
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [secondThread, thirdThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "right",
      routeThreadRef: firstThread,
    });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      ROUTE_PANE_ID,
      keyOf(secondThread),
      keyOf(thirdThread),
    ]);

    // Dragging thirdThread to the left of route reorders without duplicating.
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [thirdThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "left",
      routeThreadRef: firstThread,
    });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      keyOf(thirdThread),
      ROUTE_PANE_ID,
      keyOf(secondThread),
    ]);
    expect(useSplitPaneStore.getState().focusedPaneId).toBe(keyOf(thirdThread));

    // Dragging the route thread to the right of secondThread moves the route pane.
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [firstThread],
      targetPaneId: keyOf(secondThread),
      side: "right",
      routeThreadRef: firstThread,
    });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      keyOf(thirdThread),
      keyOf(secondThread),
      ROUTE_PANE_ID,
    ]);
    expect(useSplitPaneStore.getState().focusedPaneId).toBe(ROUTE_PANE_ID);

    // Explicit header reorder via movePane.
    useSplitPaneStore.getState().movePane({
      sourcePaneId: keyOf(secondThread),
      targetPaneId: keyOf(thirdThread),
      side: "left",
    });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      keyOf(secondThread),
      keyOf(thirdThread),
      ROUTE_PANE_ID,
    ]);
  });

  it("returns navigateTo when replacing the route pane and deduplicates if already secondary", () => {
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [secondThread, thirdThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "right",
      routeThreadRef: firstThread,
    });

    const replaceWithNew = useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [fourthThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "replace",
      routeThreadRef: firstThread,
    });
    expect(replaceWithNew).toEqual({ navigateTo: fourthThread });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      ROUTE_PANE_ID,
      keyOf(secondThread),
      keyOf(thirdThread),
    ]);

    const replaceWithSecondary = useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [secondThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "replace",
      routeThreadRef: fourthThread,
    });
    expect(replaceWithSecondary).toEqual({ navigateTo: secondThread });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      ROUTE_PANE_ID,
      keyOf(thirdThread),
    ]);
  });

  it("closes secondary panes and symmetrically promotes an adjacent pane when closing route", () => {
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [secondThread, thirdThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "right",
      routeThreadRef: firstThread,
    });
    useSplitPaneStore.getState().movePane({
      sourcePaneId: ROUTE_PANE_ID,
      targetPaneId: keyOf(secondThread),
      side: "right",
    });
    // Order is [secondThread, route(firstThread), thirdThread].
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      keyOf(secondThread),
      ROUTE_PANE_ID,
      keyOf(thirdThread),
    ]);
    useSplitPaneStore.getState().setPaneWeights(ROUTE_PANE_ID, 0.7, keyOf(thirdThread), 1.3);

    // Closing route promotes its right neighbor thirdThread into the route slot while preserving visual order [secondThread, route(thirdThread)].
    const closeRoute = useSplitPaneStore
      .getState()
      .closePane({ paneId: ROUTE_PANE_ID, routeThreadRef: firstThread });
    expect(closeRoute).toEqual({ navigateTo: thirdThread });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      keyOf(secondThread),
      ROUTE_PANE_ID,
    ]);
    expect(useSplitPaneStore.getState().weights[ROUTE_PANE_ID]).toBeCloseTo(1.3);
    expect(useSplitPaneStore.getState().focusedPaneId).toBe(ROUTE_PANE_ID);

    // Closing the remaining secondary pane returns cleanly to single-pane mode with normalized weight.
    useSplitPaneStore.getState().setFocusedPane(keyOf(secondThread));
    const closeSecondary = useSplitPaneStore
      .getState()
      .closePane({ paneId: keyOf(secondThread), routeThreadRef: thirdThread });
    expect(closeSecondary).toEqual({ navigateTo: null });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID]);
    expect(useSplitPaneStore.getState().weights).toEqual({ [ROUTE_PANE_ID]: 1 });
    expect(useSplitPaneStore.getState().focusedPaneId).toBe(ROUTE_PANE_ID);
  });

  it("supports focusSinglePane, reconcileRouteThread, pruneDeletedThreads, and weight updates", () => {
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [secondThread, thirdThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "right",
      routeThreadRef: firstThread,
    });

    // reconcileRouteThread removes duplicate when router navigates to secondThread.
    useSplitPaneStore.getState().reconcileRouteThread(secondThread);
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      ROUTE_PANE_ID,
      keyOf(thirdThread),
    ]);

    // Weight adjustments clamp minimum weight and resetWeights restores equal ratios.
    useSplitPaneStore.getState().setPaneWeights(ROUTE_PANE_ID, 1.95, keyOf(thirdThread), 0.05);
    expect(useSplitPaneStore.getState().weights[ROUTE_PANE_ID]).toBeCloseTo(1.8);
    expect(useSplitPaneStore.getState().weights[keyOf(thirdThread)]).toBeCloseTo(0.2);

    useSplitPaneStore.getState().resetWeights();
    expect(useSplitPaneStore.getState().weights).toEqual({
      [ROUTE_PANE_ID]: 1,
      [keyOf(thirdThread)]: 1,
    });

    // pruneDeletedThreads drops deleted secondary panes.
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [fourthThread],
      targetPaneId: keyOf(thirdThread),
      side: "right",
      routeThreadRef: secondThread,
    });
    useSplitPaneStore.getState().setFocusedPane(keyOf(fourthThread));
    useSplitPaneStore
      .getState()
      .pruneDeletedThreads((ref) => scopedThreadKey(ref) === keyOf(fourthThread));
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      ROUTE_PANE_ID,
      keyOf(thirdThread),
    ]);
    expect(useSplitPaneStore.getState().focusedPaneId).toBe(keyOf(thirdThread));

    // focusSinglePane on a secondary pane returns navigateTo and collapses all others.
    const focused = useSplitPaneStore
      .getState()
      .focusSinglePane({ paneId: keyOf(thirdThread), routeThreadRef: secondThread });
    expect(focused).toEqual({ navigateTo: thirdThread });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID]);
    expect(useSplitPaneStore.getState().weights).toEqual({ [ROUTE_PANE_ID]: 1 });
  });

  it("clears stale dragPreview when pruneDeletedThreads removes the dragged source or target pane", () => {
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [secondThread, thirdThread, fourthThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "right",
      routeThreadRef: firstThread,
    });

    // Removing an unrelated pane keeps an active drag preview intact.
    useSplitPaneStore.getState().setDragPreview({
      targetPaneId: keyOf(thirdThread),
      sourcePaneId: keyOf(secondThread),
      side: "right",
      label: "Thread 2",
      kind: "move",
    });
    useSplitPaneStore
      .getState()
      .pruneDeletedThreads((ref) => scopedThreadKey(ref) === keyOf(fourthThread));
    expect(useSplitPaneStore.getState().dragPreview).toEqual({
      targetPaneId: keyOf(thirdThread),
      sourcePaneId: keyOf(secondThread),
      side: "right",
      label: "Thread 2",
      kind: "move",
    });

    // Removing the dragged source pane clears the stale preview on the target pane.
    useSplitPaneStore
      .getState()
      .pruneDeletedThreads((ref) => scopedThreadKey(ref) === keyOf(secondThread));
    expect(useSplitPaneStore.getState().dragPreview).toBeNull();

    // Removing the target pane of an active preview also clears it.
    useSplitPaneStore.getState().setDragPreview({
      targetPaneId: keyOf(thirdThread),
      sourcePaneId: ROUTE_PANE_ID,
      side: "left",
      label: "Thread 1",
      kind: "move",
    });
    useSplitPaneStore
      .getState()
      .pruneDeletedThreads((ref) => scopedThreadKey(ref) === keyOf(thirdThread));
    expect(useSplitPaneStore.getState().dragPreview).toBeNull();
  });

  it("resolves split drop previews across single, multi, and max pane states", () => {
    const singlePanes = useSplitPaneStore.getState().panes;
    expect(
      resolveSplitDropPreview({
        panes: singlePanes,
        targetPaneId: ROUTE_PANE_ID,
        ratio: 0.75,
        label: "Thread 1",
        threads: [firstThread],
        routeThreadKey: keyOf(firstThread),
      }),
    ).toBeNull();
    expect(
      resolveSplitDropPreview({
        panes: singlePanes,
        targetPaneId: ROUTE_PANE_ID,
        ratio: 0.25,
        label: "Thread 2",
        threads: [secondThread],
        routeThreadKey: keyOf(firstThread),
      }),
    ).toEqual({ targetPaneId: ROUTE_PANE_ID, side: "left", label: "Thread 2", kind: "split" });

    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [secondThread],
      targetPaneId: ROUTE_PANE_ID,
      side: "right",
      routeThreadRef: firstThread,
    });
    const twoPanes = useSplitPaneStore.getState().panes;
    expect(
      resolveSplitDropPreview({
        panes: twoPanes,
        targetPaneId: keyOf(secondThread),
        ratio: 0.5,
        label: "Thread 3",
        threads: [thirdThread],
        routeThreadKey: keyOf(firstThread),
      }),
    ).toEqual({
      targetPaneId: keyOf(secondThread),
      side: "replace",
      label: "Thread 3",
      kind: "replace",
    });
    expect(
      resolveSplitDropPreview({
        panes: twoPanes,
        targetPaneId: keyOf(secondThread),
        ratio: 0.8,
        label: "Thread 3",
        threads: [thirdThread],
        routeThreadKey: keyOf(firstThread),
      }),
    ).toEqual({
      targetPaneId: keyOf(secondThread),
      side: "right",
      label: "Thread 3",
      kind: "split",
    });
    expect(
      resolveSplitDropPreview({
        panes: twoPanes,
        targetPaneId: ROUTE_PANE_ID,
        ratio: 0.2,
        label: "Thread 2",
        threads: [secondThread],
        routeThreadKey: keyOf(firstThread),
      }),
    ).toEqual({ targetPaneId: ROUTE_PANE_ID, side: "left", label: "Thread 2", kind: "move" });

    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [thirdThread, fourthThread],
      targetPaneId: keyOf(secondThread),
      side: "right",
      routeThreadRef: firstThread,
    });
    const maxPanes = useSplitPaneStore.getState().panes;
    expect(
      resolveSplitDropPreview({
        panes: maxPanes,
        targetPaneId: keyOf(fourthThread),
        ratio: 0.1,
        label: "Thread 5",
        threads: [fifthThread],
        routeThreadKey: keyOf(firstThread),
      }),
    ).toEqual({
      targetPaneId: keyOf(fourthThread),
      side: "replace",
      label: "Thread 5",
      kind: "replace",
    });
    expect(
      resolveSplitDropPreview({
        panes: maxPanes,
        targetPaneId: keyOf(fourthThread),
        ratio: 0.8,
        label: "Thread 2",
        threads: [secondThread],
        routeThreadKey: keyOf(firstThread),
      }),
    ).toEqual({
      targetPaneId: keyOf(fourthThread),
      side: "right",
      label: "Thread 2",
      kind: "move",
    });
  });
});

import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import { EnvironmentId, ThreadId } from "@nabla-engine/contracts";
import { describe, expect, it, vi } from "vite-plus/test";

import { selectThreadRightPanelState, useRightPanelStore } from "../rightPanelStore";
import { useTerminalUiStateStore } from "../terminalUiStateStore";
import {
  consumePendingTerminalFocus,
  focusActiveDrawerTerminal,
  focusActivePanelTerminal,
  focusPanelTerminalAfterClose,
  focusTerminal,
  focusTerminalOnNavigation,
  registerTerminalFocusTarget,
  restoreFocusOnThreadEnter,
} from "./terminalFocus";

const threadRef = (threadId: string) =>
  scopeThreadRef(EnvironmentId.make("env"), ThreadId.make(threadId));

// Node has no DOM; entry only listens on the root's document for focus changes.
const enterThread = (ref: ReturnType<typeof threadRef>) =>
  restoreFocusOnThreadEnter(ref, {
    root: {
      ownerDocument: Object.assign(new EventTarget(), { activeElement: null }),
    } as unknown as HTMLElement,
    focusComposer: () => {},
  });

describe("focusTerminal", () => {
  it("focuses a mounted target right away", () => {
    const ref = threadRef("mounted");
    const focus = vi.fn(() => true);
    const unregister = registerTerminalFocusTarget({ threadRef: ref, terminalId: "a", focus });

    focusTerminal(ref, "a");

    expect(focus).toHaveBeenCalledTimes(1);
    unregister();
  });

  it("waits for the requested terminal to mount, then consumes the request", () => {
    const ref = threadRef("pending");
    focusTerminal(ref, "b");

    const other = vi.fn(() => true);
    const unregisterOther = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "a",
      focus: other,
    });
    const target = vi.fn(() => true);
    const unregisterTarget = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "b",
      focus: target,
    });
    unregisterTarget();
    const remount = vi.fn(() => true);
    const unregisterRemount = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "b",
      focus: remount,
    });

    expect(other).not.toHaveBeenCalled();
    expect(target).toHaveBeenCalledTimes(1);
    expect(remount).not.toHaveBeenCalled();
    unregisterOther();
    unregisterRemount();
  });

  it("keeps only the newest request for a thread", () => {
    const ref = threadRef("newest");
    focusTerminal(ref, "a");
    focusTerminal(ref, "b");

    const first = vi.fn(() => true);
    const unregisterFirst = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "a",
      focus: first,
    });
    const second = vi.fn(() => true);
    const unregisterSecond = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "b",
      focus: second,
    });

    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
    unregisterFirst();
    unregisterSecond();
  });

  it("keeps the request when a mounted target cannot take focus", () => {
    const ref = threadRef("hidden");
    const hidden = vi.fn(() => false);
    const unregisterHidden = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "a",
      focus: hidden,
    });

    focusTerminal(ref, "a");
    unregisterHidden();
    const shown = vi.fn(() => true);
    const unregisterShown = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "a",
      focus: shown,
    });

    expect(hidden).toHaveBeenCalledTimes(1);
    expect(shown).toHaveBeenCalledTimes(1);
    unregisterShown();
  });

  it("focuses a registered hidden target once it is shown", () => {
    const ref = threadRef("shown-later");
    let canFocus = false;
    const focus = vi.fn(() => canFocus);
    const unregister = registerTerminalFocusTarget({ threadRef: ref, terminalId: "a", focus });

    focusTerminal(ref, "a");
    canFocus = true;
    consumePendingTerminalFocus(ref, "a");
    consumePendingTerminalFocus(ref, "a");

    expect(focus).toHaveBeenCalledTimes(2);
    unregister();
  });

  it("drops a parked request once a newer one targets another thread", () => {
    const parked = threadRef("parked");
    const hidden = vi.fn(() => false);
    const unregisterHidden = registerTerminalFocusTarget({
      threadRef: parked,
      terminalId: "a",
      focus: hidden,
    });
    focusTerminal(parked, "a");

    const other = threadRef("other");
    const unregisterOther = registerTerminalFocusTarget({
      threadRef: other,
      terminalId: "b",
      focus: () => true,
    });
    focusTerminal(other, "b");
    unregisterHidden();
    const remount = vi.fn(() => true);
    const unregisterRemount = registerTerminalFocusTarget({
      threadRef: parked,
      terminalId: "a",
      focus: remount,
    });

    expect(remount).not.toHaveBeenCalled();
    unregisterOther();
    unregisterRemount();
  });

  it("drops a parked request when the thread's drawer closes", () => {
    const ref = threadRef("closed");
    useTerminalUiStateStore.getState().ensureTerminal(ref, "a", { open: true, active: true });
    focusActiveDrawerTerminal(ref);
    useTerminalUiStateStore.getState().setTerminalOpen(ref, false);
    focusActiveDrawerTerminal(ref);

    const focus = vi.fn(() => true);
    const unregister = registerTerminalFocusTarget({ threadRef: ref, terminalId: "a", focus });

    expect(focus).not.toHaveBeenCalled();
    unregister();
  });

  it("entering a thread with its drawer open focuses the active drawer terminal", () => {
    const ref = threadRef("entered");
    useTerminalUiStateStore.getState().ensureTerminal(ref, "a", { open: true, active: true });
    const focus = vi.fn(() => true);
    const unregister = registerTerminalFocusTarget({ threadRef: ref, terminalId: "a", focus });

    const leave = enterThread(ref);

    expect(focus).toHaveBeenCalledTimes(1);
    leave();
    unregister();
  });

  it("entering a thread keeps the request its navigating handler made", () => {
    const ref = threadRef("revealed");
    useTerminalUiStateStore.getState().ensureTerminal(ref, "drawer", { open: true, active: true });
    focusTerminalOnNavigation(ref, "panel");

    // React commit order: the new thread's viewports attach and take the
    // request before ChatView's thread-enter effect runs.
    const drawer = vi.fn(() => true);
    const unregisterDrawer = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "drawer",
      focus: drawer,
    });
    const panel = vi.fn(() => true);
    const unregisterPanel = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "panel",
      focus: panel,
    });
    const leave = enterThread(ref);

    expect(drawer).not.toHaveBeenCalled();
    expect(panel).toHaveBeenCalledTimes(1);
    leave();
    unregisterDrawer();
    unregisterPanel();
  });

  it("re-entering a thread after in-thread terminal actions focuses the drawer", () => {
    const ref = threadRef("re-entered");
    useTerminalUiStateStore.getState().ensureTerminal(ref, "drawer", { open: true, active: true });
    const drawer = vi.fn(() => true);
    const unregisterDrawer = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "drawer",
      focus: drawer,
    });

    const leaveFirst = enterThread(ref);
    focusTerminal(ref, "drawer");
    focusTerminalOnNavigation(ref, "drawer");
    leaveFirst();
    drawer.mockClear();
    const leaveSecond = enterThread(ref);

    expect(drawer).toHaveBeenCalledTimes(1);
    leaveSecond();
    unregisterDrawer();
  });

  it("a navigating handler's request only outranks the next thread entry", () => {
    const ref = threadRef("revisited");
    useTerminalUiStateStore.getState().ensureTerminal(ref, "drawer", { open: true, active: true });
    focusTerminalOnNavigation(ref, "panel");
    enterThread(threadRef("elsewhere"))();

    const drawer = vi.fn(() => true);
    const unregisterDrawer = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "drawer",
      focus: drawer,
    });
    const leave = enterThread(ref);

    expect(drawer).toHaveBeenCalledTimes(1);
    leave();
    unregisterDrawer();
  });

  it("focuses the panel terminal a closed surface falls back to", () => {
    const ref = threadRef("panel-fallback");
    const panel = useRightPanelStore.getState();
    panel.openTerminal(ref, "a");
    panel.open(ref, "diff");
    const { activeSurfaceId: diffSurfaceId } = selectThreadRightPanelState(
      useRightPanelStore.getState().byThreadKey,
      ref,
    );
    const focus = vi.fn(() => true);
    const unregister = registerTerminalFocusTarget({ threadRef: ref, terminalId: "a", focus });
    expect(diffSurfaceId).not.toBeNull();

    useRightPanelStore.getState().closeSurface(ref, diffSurfaceId!);
    focusActivePanelTerminal(ref);

    expect(focus).toHaveBeenCalledTimes(1);
    unregister();
  });

  it("closing a surface's last terminal focuses the terminal surface it falls back to", () => {
    const ref = threadRef("panel-terminal-fallback");
    const panel = useRightPanelStore.getState();
    panel.openTerminal(ref, "b");
    panel.openTerminal(ref, "a");
    const surfaceA = selectThreadRightPanelState(
      useRightPanelStore.getState().byThreadKey,
      ref,
    ).activeSurfaceId!;
    const focusB = vi.fn(() => true);
    const unregister = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "b",
      focus: focusB,
    });

    panel.closeTerminal(ref, surfaceA, "a");
    focusActivePanelTerminal(ref);

    expect(focusB).toHaveBeenCalledTimes(1);
    unregister();
  });

  it("refocuses the panel terminal only when closing changed the active surface", () => {
    const ref = threadRef("panel-after-close");
    const panel = useRightPanelStore.getState();
    panel.openTerminal(ref, "a");
    const terminalSurfaceId = selectThreadRightPanelState(
      useRightPanelStore.getState().byThreadKey,
      ref,
    ).activeSurfaceId!;
    panel.open(ref, "diff");
    const diffSurfaceId = selectThreadRightPanelState(
      useRightPanelStore.getState().byThreadKey,
      ref,
    ).activeSurfaceId!;
    const focus = vi.fn(() => true);
    const unregister = registerTerminalFocusTarget({ threadRef: ref, terminalId: "a", focus });

    panel.activateSurface(ref, terminalSurfaceId);
    panel.closeSurface(ref, diffSurfaceId);
    focusPanelTerminalAfterClose(ref, terminalSurfaceId);
    expect(focus).not.toHaveBeenCalled();

    panel.open(ref, "diff");
    const reopenedDiffId = selectThreadRightPanelState(
      useRightPanelStore.getState().byThreadKey,
      ref,
    ).activeSurfaceId!;
    panel.closeSurface(ref, reopenedDiffId);
    focusPanelTerminalAfterClose(ref, reopenedDiffId);
    expect(focus).toHaveBeenCalledTimes(1);
    unregister();
  });

  it("cancels a pending terminal focus when the user focuses or clicks the composer while the terminal chunk loads", () => {
    const ref = threadRef("composer-takes-back");
    const composerNode = {
      closest: (selector: string) => (selector.includes("composer") ? composerNode : null),
      matches: () => false,
      isContentEditable: false,
    };
    const fakeDoc = Object.assign(new EventTarget(), {
      activeElement: null as unknown,
    });
    const fakeRoot = {
      ownerDocument: fakeDoc,
      contains: (node: unknown) => node === composerNode,
    } as unknown as HTMLElement;
    const leave = restoreFocusOnThreadEnter(ref, { root: fakeRoot, focusComposer: () => {} });

    focusTerminal(ref, "lazy-1");
    fakeDoc.activeElement = composerNode;
    fakeDoc.dispatchEvent(new Event("focusin"));
    const focus1 = vi.fn(() => true);
    const unreg1 = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "lazy-1",
      focus: focus1,
    });
    expect(focus1).not.toHaveBeenCalled();
    unreg1();

    focusTerminal(ref, "lazy-2");
    const pointerEvent = new Event("pointerdown");
    Object.defineProperty(pointerEvent, "target", { value: composerNode });
    fakeDoc.dispatchEvent(pointerEvent);
    const focus2 = vi.fn(() => true);
    const unreg2 = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "lazy-2",
      focus: focus2,
    });
    expect(focus2).not.toHaveBeenCalled();
    unreg2();
    leave();
  });

  it("cancels a pending terminal focus for toggle icon clicks, Tab-focused buttons, alertdialogs, and Shadow DOM inputs while keeping terminal-internal and new toggle requests", () => {
    const ref = threadRef("external-controls-take-back");
    const fakeDoc = Object.assign(new EventTarget(), {
      activeElement: null as unknown,
    });
    const fakeRoot = {
      ownerDocument: fakeDoc,
      contains: () => false,
    } as unknown as HTMLElement;
    const leave = restoreFocusOnThreadEnter(ref, { root: fakeRoot, focusComposer: () => {} });

    const dispatchWithPath = (
      type: "pointerdown" | "focusin",
      target: unknown,
      path: unknown[],
    ) => {
      const event = new Event(type);
      Object.defineProperty(event, "target", { value: target });
      Object.defineProperty(event, "composedPath", { value: () => path });
      fakeDoc.dispatchEvent(event);
    };

    // 1. Clicking the SVG icon inside the Toggle right panel button cancels pending focus.
    const toggleButton = {
      tagName: "BUTTON",
      closest: (selector: string) => (selector.includes("button") ? toggleButton : null),
      matches: (selector: string) => selector.includes("button"),
      isContentEditable: false,
    };
    const toggleSvgIcon = {
      tagName: "SVG",
      closest: (selector: string) => (selector.includes("button") ? toggleButton : null),
      matches: () => false,
      isContentEditable: false,
    };
    focusTerminal(ref, "lazy-icon");
    dispatchWithPath("pointerdown", toggleSvgIcon, [toggleSvgIcon, toggleButton]);
    const focusIcon = vi.fn(() => true);
    const unregIcon = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "lazy-icon",
      focus: focusIcon,
    });
    expect(focusIcon).not.toHaveBeenCalled();
    unregIcon();

    // 2. Tabbing to a button cancels pending focus.
    focusTerminal(ref, "lazy-tab");
    fakeDoc.activeElement = toggleButton;
    dispatchWithPath("focusin", toggleButton, [toggleButton]);
    const focusTab = vi.fn(() => true);
    const unregTab = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "lazy-tab",
      focus: focusTab,
    });
    expect(focusTab).not.toHaveBeenCalled();
    unregTab();

    // 3. Clicking or focusing a button inside an alertdialog cancels pending focus.
    const alertDialogButton = {
      tagName: "BUTTON",
      closest: (selector: string) =>
        selector.includes("alertdialog") || selector.includes("button") ? alertDialogButton : null,
      matches: (selector: string) => selector.includes("button"),
      isContentEditable: false,
    };
    focusTerminal(ref, "lazy-alertdialog");
    dispatchWithPath("pointerdown", alertDialogButton, [alertDialogButton]);
    const focusAlert = vi.fn(() => true);
    const unregAlert = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "lazy-alertdialog",
      focus: focusAlert,
    });
    expect(focusAlert).not.toHaveBeenCalled();
    unregAlert();

    // 4. Focusing or clicking an input inside an open Shadow DOM cancels pending focus via composedPath.
    const shadowInput = {
      tagName: "INPUT",
      closest: (selector: string) => (selector.includes("input") ? shadowInput : null),
      matches: (selector: string) => selector.includes("input"),
      isContentEditable: false,
    };
    const shadowHost = {
      tagName: "DIV",
      shadowRoot: { activeElement: shadowInput },
      closest: () => null,
      matches: () => false,
      isContentEditable: false,
    };
    focusTerminal(ref, "lazy-shadow");
    fakeDoc.activeElement = shadowHost;
    dispatchWithPath("focusin", shadowHost, [shadowInput, shadowHost]);
    const focusShadow = vi.fn(() => true);
    const unregShadow = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "lazy-shadow",
      focus: focusShadow,
    });
    expect(focusShadow).not.toHaveBeenCalled();
    unregShadow();

    // 5. Clicking inside [data-terminal-owner] keeps pending focus intact.
    const terminalInner = {
      tagName: "DIV",
      closest: (selector: string) =>
        selector.includes("data-terminal-owner") ? terminalInner : null,
      matches: () => false,
      isContentEditable: false,
    };
    focusTerminal(ref, "lazy-in-terminal");
    dispatchWithPath("pointerdown", terminalInner, [terminalInner]);
    const focusInTerminal = vi.fn(() => true);
    const unregInTerminal = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "lazy-in-terminal",
      focus: focusInTerminal,
    });
    expect(focusInTerminal).toHaveBeenCalledTimes(1);
    unregInTerminal();

    // 6. Toggle button click fires pointerdown/focusin BEFORE click creates a fresh pending focus -> terminal still focuses.
    dispatchWithPath("pointerdown", toggleSvgIcon, [toggleSvgIcon, toggleButton]);
    fakeDoc.activeElement = toggleButton;
    dispatchWithPath("focusin", toggleButton, [toggleButton]);
    focusTerminal(ref, "lazy-from-toggle-click");
    const focusFromToggle = vi.fn(() => true);
    const unregFromToggle = registerTerminalFocusTarget({
      threadRef: ref,
      terminalId: "lazy-from-toggle-click",
      focus: focusFromToggle,
    });
    expect(focusFromToggle).toHaveBeenCalledTimes(1);
    unregFromToggle();

    leave();
  });
});

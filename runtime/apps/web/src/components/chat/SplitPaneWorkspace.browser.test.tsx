import "~/index.css";

import { scopedThreadKey, scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import {
  ORCHESTRATION_V2_WS_METHODS,
  RunId,
  type OrchestrationV2ShellStreamItem,
  type OrchestrationV2ThreadShell,
  type ThreadId,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import { createMemoryHistory } from "@tanstack/react-router";
import type * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";
import * as Queue from "effect/Queue";
import * as Stream from "effect/Stream";
import { useLayoutEffect } from "react";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
import "~/components/ChatView";
import { DraftId, useComposerDraftStore } from "~/composerDraftStore";
import { useDiffPanelStore } from "~/diffPanelStore";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { isInSideChatPane } from "~/lib/sideChatPane";
import { setNablaEmbedded } from "~/nabla/nablaEmbedded";
import { useRightPanelStore } from "~/rightPanelStore";
import { getRouter } from "~/router";
import { appAtomRegistry } from "~/rpc/atomRegistry";
import { ROUTE_PANE_ID, useSplitPaneStore } from "~/splitPaneStore";
import { serverEnvironment } from "~/state/server";
import { environmentShell } from "~/state/shell";
import { useThreadSelectionStore } from "~/threadSelectionStore";
import {
  ENVIRONMENT_ID,
  PROJECT_ID,
  answerRpc,
  assistantItem,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
  type FakeThread,
} from "../../../test/fakeEnvironment";
import { act, render } from "../../../test/render";
import { SplitPaneWorkspace } from "./SplitPaneWorkspace";
import { THREAD_CONTEXT_DROP_EVENT } from "./threadContextDrag";

// The socket is the only fake layer; see test/appScenarios.renders.tsx.
vi.mock(
  "../../../../../packages/client-runtime/src/connection/driver.ts",
  async (importOriginal) => {
    const [actual, { fakeDriver }, Layer] = await Promise.all([
      importOriginal<{ readonly ConnectionDriver: Context.Key<unknown, FakeDriver> }>(),
      import("../../../test/fakeEnvironment"),
      import("effect/Layer"),
    ]);
    return { ...actual, layer: Layer.succeed(actual.ConnectionDriver, fakeDriver) };
  },
);

vi.mock(import("~/rpc/requestLatencyState"), async (original) => ({
  ...(await original()),
  trackRpcRequestSent: () => {},
}));

const THREAD_A = threadWithHistory("split-alpha", 1);
const THREAD_B = threadWithHistory("split-beta", 1);
const THREAD_C = threadWithHistory("split-gamma", 1);
const ANSWER_A = "Answer 0 for split-alpha.";
const ANSWER_B = "Answer 0 for split-beta.";
const ANSWER_C = "Answer 0 for split-gamma.";
const SHELL_AT = DateTime.makeUnsafe("2026-03-17T19:12:28.000Z");

function threadWithShellCodeBlock(name: string, command: string): FakeThread {
  const base = threadWithHistory(name, 1);
  return {
    ...base,
    items: [
      base.items[0]!,
      assistantItem(
        base.id,
        RunId.make(`${name}-run-0`),
        `${name}-assistant-0`,
        1,
        `Run this command for ${name}:\n\n\`\`\`bash\n${command}\n\`\`\`\n`,
      ),
    ],
  };
}

function makeFakeThreadShell(
  thread: FakeThread,
  options: { readonly deletedAt?: DateTime.Utc | null } = {},
): OrchestrationV2ThreadShell {
  const latest = thread.runs.at(-1);
  const modelSelection = thread.modelSelection ?? {
    instanceId: "codex" as never,
    model: "gpt-5.4",
  };
  return {
    id: thread.id,
    projectId: PROJECT_ID,
    title: thread.title,
    providerInstanceId: modelSelection.instanceId,
    modelSelection,
    runtimeMode: "full-access",
    interactionMode: "default",
    branch: "main",
    worktreePath: null,
    activeProviderThreadId: null,
    lineage: {
      rootThreadId: thread.id,
      parentThreadId: null,
      relationshipToParent: null,
    },
    forkedFrom: null,
    createdBy: "user",
    creationSource: "web",
    latestRunId: latest?.id ?? null,
    activeRunId: null,
    status: latest ? "completed" : "idle",
    pendingRuntimeRequest: null,
    latestVisibleMessage: null,
    latestUserMessageAt: SHELL_AT,
    hasActionableProposedPlan: false,
    itemCount: thread.items.length,
    visibleItemCount: thread.items.length,
    createdAt: SHELL_AT,
    updatedAt: SHELL_AT,
    archivedAt: null,
    settledOverride: null,
    settledAt: null,
    lastVisitedAt: SHELL_AT,
    deletedAt: options.deletedAt ?? null,
  };
}

function makePointerEvent(type: string, x: number, y: number, pointerId = 1) {
  return new PointerEvent(type, {
    bubbles: true,
    cancelable: true,
    pointerId,
    isPrimary: true,
    button: 0,
    buttons: type === "pointerup" ? 0 : 1,
    clientX: x,
    clientY: y,
  });
}

async function mountWorkspace(
  stack: DisposableStack,
  options: {
    readonly threads?: ReadonlyArray<FakeThread>;
    readonly initialAnswer?: string;
    readonly controllableShell?: boolean;
  } = {},
) {
  const fixtures = options.threads ?? [THREAD_A, THREAD_B, THREAD_C];
  const initialThread = fixtures[0]!;
  const initialAnswer = options.initialAnswer ?? ANSWER_A;
  const previousSettings = getClientSettings();
  const previousRedirects = useComposerDraftStore.getState().promotedDraftRedirects;
  stack.defer(() => {
    __setClientSettingsForTests(previousSettings);
    setNablaEmbedded(false);
    useSplitPaneStore.setState(useSplitPaneStore.getInitialState(), true);
    useRightPanelStore.setState(useRightPanelStore.getInitialState(), true);
    useDiffPanelStore.setState({ byThreadKey: {}, branchBaseRefByThreadKey: {} });
    useThreadSelectionStore.getState().clearSelection();
    useComposerDraftStore.setState({ promotedDraftRedirects: previousRedirects });
  });
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  setNablaEmbedded(false);
  useSplitPaneStore.setState(useSplitPaneStore.getInitialState(), true);
  useRightPanelStore.setState(useRightPanelStore.getInitialState(), true);
  useDiffPanelStore.setState({ byThreadKey: {}, branchBaseRefByThreadKey: {} });
  useThreadSelectionStore.getState().clearSelection();

  stack.use(installFakeEnvironment(fixtures, { providers: [] }));

  let shellQueue: Queue.Queue<OrchestrationV2ShellStreamItem> | null = null;
  let shellSequence = 10;
  const projectShell = {
    id: PROJECT_ID,
    title: "render",
    workspaceRoot: "/workspace/render",
    repositoryIdentity: null,
    defaultModelSelection: null,
    scripts: [],
    createdAt: "2026-03-17T19:12:28.000Z",
    updatedAt: "2026-03-17T19:12:28.000Z",
  };
  if (options.controllableShell) {
    stack.use(
      answerRpc(ORCHESTRATION_V2_WS_METHODS.subscribeShell, () =>
        Stream.unwrap(
          Effect.gen(function* () {
            const queue = yield* Queue.unbounded<OrchestrationV2ShellStreamItem>();
            shellQueue = queue;
            yield* Queue.offerAll(queue, [
              {
                kind: "snapshot",
                snapshot: {
                  schemaVersion: 1,
                  snapshotSequence: shellSequence,
                  projects: [projectShell],
                  threads: fixtures.map((thread) => makeFakeThreadShell(thread)),
                  archivedThreads: [],
                },
              },
              { kind: "synchronized" },
            ]);
            return Stream.fromQueue(queue);
          }),
        ),
      ),
    );
  }

  appAtomRegistry.refresh(
    serverEnvironment.configProjection({ environmentId: ENVIRONMENT_ID, input: {} }),
  );
  appAtomRegistry.refresh(environmentShell.stateAtom(ENVIRONMENT_ID));
  stack.defer(() => {
    appAtomRegistry.refresh(environmentShell.stateAtom(ENVIRONMENT_ID));
  });
  await page.viewport(1500, 900);
  const router = getRouter(
    createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${initialThread.id}`] }),
  );
  await router.load();
  const app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText(initialAnswer)).toBeVisible();

  const markThreadDeletedInShell = (threadId: ThreadId) => {
    if (shellQueue === null) throw new Error("Controllable shell is not active");
    shellSequence += 1;
    Queue.offerUnsafe(shellQueue, {
      kind: "snapshot",
      snapshot: {
        schemaVersion: 1,
        snapshotSequence: shellSequence,
        projects: [projectShell],
        threads: fixtures.map((thread) =>
          makeFakeThreadShell(thread, {
            deletedAt: thread.id === threadId ? SHELL_AT : null,
          }),
        ),
        archivedThreads: [],
      },
    });
  };

  return { app, router, markThreadDeletedInShell };
}

async function dragSidebarRowTo(
  rowSelector: string,
  targetPoint: { readonly x: number; readonly y: number },
  options: { readonly release?: boolean } = {},
) {
  const row = document.querySelector<HTMLElement>(rowSelector);
  expect(row).not.toBeNull();
  const bounds = row!.getBoundingClientRect();
  const startX = bounds.left + bounds.width / 2;
  const startY = bounds.top + bounds.height / 2;

  await act(() => {
    row!.dispatchEvent(makePointerEvent("pointerdown", startX, startY));
    document.dispatchEvent(makePointerEvent("pointermove", startX + 20, startY));
    document.dispatchEvent(makePointerEvent("pointermove", targetPoint.x, targetPoint.y));
  });

  if (options.release !== false) {
    await act(() => {
      document.dispatchEvent(makePointerEvent("pointerup", targetPoint.x, targetPoint.y));
    });
  }
}

describe("SplitPaneWorkspace drag-to-split", () => {
  it("previews overlay, splits right/left into 2 and 3 live panes, resizes, resets, and closes cleanly", async () => {
    using stack = new DisposableStack();
    const { app } = await mountWorkspace(stack);
    await using _app = app;

    const keyB = scopedThreadKey(scopeThreadRef(ENVIRONMENT_ID, THREAD_B.id));
    const keyC = scopedThreadKey(scopeThreadRef(ENVIRONMENT_ID, THREAD_C.id));
    const routePane = document.querySelector<HTMLElement>(
      `[data-split-pane-id="${ROUTE_PANE_ID}"]`,
    )!;
    expect(routePane).not.toBeNull();
    // Single-pane mode renders no extra split header.
    expect(document.querySelector("[data-split-pane-header]")).toBeNull();

    const routeRect = routePane.getBoundingClientRect();
    const rightHalfPoint = {
      x: routeRect.left + routeRect.width * 0.8,
      y: routeRect.top + 140,
    };

    // Hovering the right half previews the split-right overlay before release.
    await dragSidebarRowTo(`[data-sidebar-row="${keyB}"]`, rightHalfPoint, { release: false });
    const overlay = document.querySelector<HTMLElement>('[data-testid="split-pane-drop-overlay"]');
    expect(overlay).not.toBeNull();
    expect(overlay!.dataset.dropSide).toBe("right");
    expect(overlay!.dataset.dropKind).toBe("split");
    expect(document.querySelector('[data-testid="thread-drag-split-pill"]')?.textContent).toBe(
      "Split right",
    );

    // Releasing splits into 2 live side-by-side panes.
    await act(() => {
      document.dispatchEvent(makePointerEvent("pointerup", rightHalfPoint.x, rightHalfPoint.y));
    });
    await expect.element(page.getByText(ANSWER_A)).toBeVisible();
    await expect.element(page.getByText(ANSWER_B)).toBeVisible();
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID, keyB]);
    expect(
      document.querySelector<HTMLElement>(`[data-sidebar-row="${keyB}"]`)?.dataset.splitOpen,
    ).toBe("true");
    // Secondary split pane content is isolated via isInSideChatPane.
    const splitChatPane = document.querySelector<HTMLElement>(`[data-split-chat-pane="${keyB}"]`);
    expect(splitChatPane).not.toBeNull();
    expect(isInSideChatPane(splitChatPane)).toBe(true);

    // Dragging a 3rd thread onto the right edge of the 2nd pane creates 3 visible panes.
    const secondPane = document.querySelector<HTMLElement>(`[data-split-pane-id="${keyB}"]`)!;
    const secondRect = secondPane.getBoundingClientRect();
    await dragSidebarRowTo(`[data-sidebar-row="${keyC}"]`, {
      x: secondRect.left + secondRect.width * 0.9,
      y: secondRect.top + 140,
    });
    await expect.element(page.getByText(ANSWER_A)).toBeVisible();
    await expect.element(page.getByText(ANSWER_B)).toBeVisible();
    await expect.element(page.getByText(ANSWER_C)).toBeVisible();
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([
      ROUTE_PANE_ID,
      keyB,
      keyC,
    ]);

    // Dragging a splitter divider updates adjacent pane weights; double-click resets them.
    const firstDivider = document.querySelector<HTMLElement>('[data-testid="split-pane-divider"]')!;
    const dividerRect = firstDivider.getBoundingClientRect();
    const dividerCenterX = dividerRect.left + dividerRect.width / 2;
    const dividerCenterY = dividerRect.top + dividerRect.height / 2;
    await act(() => {
      firstDivider.dispatchEvent(makePointerEvent("pointerdown", dividerCenterX, dividerCenterY));
      document.dispatchEvent(makePointerEvent("pointermove", dividerCenterX + 80, dividerCenterY));
      document.dispatchEvent(makePointerEvent("pointerup", dividerCenterX + 80, dividerCenterY));
    });
    expect(useSplitPaneStore.getState().weights[ROUTE_PANE_ID]!).toBeGreaterThan(1);
    expect(useSplitPaneStore.getState().weights[keyB]!).toBeLessThan(1);

    await userEvent.dblClick(firstDivider);
    expect(useSplitPaneStore.getState().weights[ROUTE_PANE_ID]).toBe(1);
    expect(useSplitPaneStore.getState().weights[keyB]).toBe(1);
    expect(useSplitPaneStore.getState().weights[keyC]).toBe(1);

    // Closing secondary panes returns cleanly to single-pane mode with no split headers.
    const closeButtons = [
      ...document.querySelectorAll<HTMLElement>('button[aria-label="Close pane"]'),
    ];
    expect(closeButtons).toHaveLength(3);
    await userEvent.click(closeButtons[2]!);
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID, keyB]);

    const remainingClose = document.querySelectorAll<HTMLElement>(
      'button[aria-label="Close pane"]',
    );
    await userEvent.click(remainingClose[1]!);
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID]);
    expect(document.querySelector("[data-split-pane-header]")).toBeNull();

    // Dragging onto the left half of the single pane splits to the left.
    const freshRect = document
      .querySelector<HTMLElement>(`[data-split-pane-id="${ROUTE_PANE_ID}"]`)!
      .getBoundingClientRect();
    await dragSidebarRowTo(`[data-sidebar-row="${keyB}"]`, {
      x: freshRect.left + freshRect.width * 0.2,
      y: freshRect.top + 140,
    });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([keyB, ROUTE_PANE_ID]);
  });

  it("prioritizes the composer drop target and does not split when dropped on the composer", async () => {
    using stack = new DisposableStack();
    const { app } = await mountWorkspace(stack);
    await using _app = app;

    const keyB = scopedThreadKey(scopeThreadRef(ENVIRONMENT_ID, THREAD_B.id));
    const composer = document.querySelector<HTMLElement>('[data-thread-context-drop="true"]');
    expect(composer).not.toBeNull();

    let composerDropCount = 0;
    const onComposerDrop = () => {
      composerDropCount += 1;
    };
    composer!.addEventListener(THREAD_CONTEXT_DROP_EVENT, onComposerDrop);
    stack.defer(() => composer!.removeEventListener(THREAD_CONTEXT_DROP_EVENT, onComposerDrop));

    const composerRect = composer!.getBoundingClientRect();
    const composerCenter = {
      x: composerRect.left + composerRect.width / 2,
      y: composerRect.top + composerRect.height / 2,
    };

    await dragSidebarRowTo(`[data-sidebar-row="${keyB}"]`, composerCenter, { release: false });
    expect(composer!.getAttribute("data-thread-context-over")).toBe("true");
    expect(document.querySelector('[data-testid="split-pane-drop-overlay"]')).toBeNull();

    await act(() => {
      document.dispatchEvent(makePointerEvent("pointerup", composerCenter.x, composerCenter.y));
    });
    expect(composerDropCount).toBe(1);
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID]);
  });

  it("never renders duplicate panes for the route thread on the very first render during route navigation or draft redirect", async () => {
    using stack = new DisposableStack();
    const refA = scopeThreadRef(ENVIRONMENT_ID, THREAD_A.id);
    const refB = scopeThreadRef(ENVIRONMENT_ID, THREAD_B.id);
    const keyB = scopedThreadKey(refB);

    // 1) Direct first-commit check BEFORE reconcileRouteThread runs in any effect.
    useSplitPaneStore.setState(useSplitPaneStore.getInitialState(), true);
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [refB],
      targetPaneId: ROUTE_PANE_ID,
      side: "right",
      routeThreadRef: refA,
    });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID, keyB]);

    const observedCountsOnCommit: number[] = [];
    function RouteCommitProbe({ threadKey }: { readonly threadKey: string }) {
      useLayoutEffect(() => {
        observedCountsOnCommit.push(
          document.querySelectorAll(`[data-split-pane-thread-key="${CSS.escape(threadKey)}"]`)
            .length,
        );
      });
      return <div data-testid="route-probe">{threadKey}</div>;
    }

    {
      await using directScreen = await render(
        <SplitPaneWorkspace
          routeThreadRef={refB}
          routeView={<RouteCommitProbe threadKey={keyB} />}
          onNavigateToThread={() => {}}
        />,
      );
      expect(observedCountsOnCommit).toEqual([1]);
      expect(directScreen.container.querySelector(`[data-split-chat-pane="${keyB}"]`)).toBeNull();
      expect(
        directScreen.container
          .querySelector("[data-split-pane-workspace]")
          ?.getAttribute("data-split-pane-count"),
      ).toBe("1");
    }

    // 2) Full AppRoot route navigation and draft-promotion redirect never mount 2 panes for B.
    const { app, router } = await mountWorkspace(stack);
    await using _app = app;

    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [refB],
      targetPaneId: ROUTE_PANE_ID,
      side: "right",
      routeThreadRef: refA,
    });
    await expect.element(page.getByText(ANSWER_B)).toBeVisible();

    let maxObservedB = 0;
    const observer = new MutationObserver(() => {
      const count = document.querySelectorAll(
        `[data-split-pane-thread-key="${CSS.escape(keyB)}"]`,
      ).length;
      if (count > maxObservedB) maxObservedB = count;
    });
    observer.observe(document.body, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ["data-split-pane-thread-key"],
    });
    stack.defer(() => observer.disconnect());

    await act(() =>
      router.navigate({
        to: "/$environmentId/$threadId",
        params: { environmentId: ENVIRONMENT_ID, threadId: THREAD_B.id },
      }),
    );
    await vi.waitFor(() => {
      expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID]);
    });
    expect(maxObservedB).toBeLessThanOrEqual(1);

    // Navigate back to A, split B again, then navigate via a promoted draft redirect targeting B.
    await act(() =>
      router.navigate({
        to: "/$environmentId/$threadId",
        params: { environmentId: ENVIRONMENT_ID, threadId: THREAD_A.id },
      }),
    );
    await expect.element(page.getByText(ANSWER_A)).toBeVisible();
    useSplitPaneStore.getState().dropThreadsOnPane({
      threads: [refB],
      targetPaneId: ROUTE_PANE_ID,
      side: "right",
      routeThreadRef: refA,
    });
    await expect.element(page.getByText(ANSWER_B)).toBeVisible();

    maxObservedB = 0;
    const promotedDraftId = DraftId.make("draft-promoted-to-b");
    useComposerDraftStore.setState((state) => ({
      promotedDraftRedirects: {
        ...state.promotedDraftRedirects,
        [promotedDraftId]: refB,
      },
    }));

    await act(() =>
      router.navigate({
        to: "/draft/$draftId",
        params: { draftId: promotedDraftId },
      }),
    );
    await vi.waitFor(() => {
      expect(router.state.location.pathname).toBe(`/${ENVIRONMENT_ID}/${THREAD_B.id}`);
      expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID]);
    });
    expect(maxObservedB).toBeLessThanOrEqual(1);
  });

  it("preserves the promoted secondary pane when the route thread is deleted while background={true} and promotes it on return", async () => {
    using stack = new DisposableStack();
    const { app, router, markThreadDeletedInShell } = await mountWorkspace(stack, {
      controllableShell: true,
    });
    await using _app = app;

    const refA = scopeThreadRef(ENVIRONMENT_ID, THREAD_A.id);
    const refB = scopeThreadRef(ENVIRONMENT_ID, THREAD_B.id);
    const keyB = scopedThreadKey(refB);

    await act(() => {
      useSplitPaneStore.getState().dropThreadsOnPane({
        threads: [refB],
        targetPaneId: ROUTE_PANE_ID,
        side: "right",
        routeThreadRef: refA,
      });
    });
    await expect.element(page.getByText(ANSWER_B)).toBeVisible();

    // Open Settings so ThreadRouteView stays mounted with background={true}.
    await act(() => router.navigate({ to: "/settings/general" }));
    await vi.waitFor(() => expect(router.state.location.pathname).toBe("/settings/general"));

    // Delete the route thread while Settings is open.
    await act(() => {
      markThreadDeletedInShell(THREAD_A.id);
    });
    // Wait for the deleted thread's shell update to settle while still on Settings.
    await vi.waitFor(() => {
      const snap = appAtomRegistry.get(environmentShell.stateValueAtom(ENVIRONMENT_ID)).snapshot;
      expect(
        Option.isSome(snap) &&
          snap.value.threads.find((thread) => thread.id === THREAD_A.id)?.deletedAt != null,
      ).toBe(true);
    });
    await act(async () => {});
    expect(router.state.location.pathname).toBe("/settings/general");
    // Secondary pane B must still be preserved for promotion when returning from Settings.
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID, keyB]);

    // Close Settings and return to the deleted thread route (background becomes false).
    await act(() =>
      router.navigate({
        to: "/$environmentId/$threadId",
        params: { environmentId: ENVIRONMENT_ID, threadId: THREAD_A.id },
      }),
    );

    // Secondary pane B is cleanly promoted into the route slot and navigated to.
    await vi.waitFor(() => {
      expect(router.state.location.pathname).toBe(`/${ENVIRONMENT_ID}/${THREAD_B.id}`);
    });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID]);
    await expect.element(page.getByText(ANSWER_B)).toBeVisible();
  });

  it("hides dead Run buttons in secondary split pane code blocks while keeping Run in the route pane", async () => {
    using stack = new DisposableStack();
    const routeShellThread = threadWithShellCodeBlock("shell-route", "echo from-route");
    const secondaryShellThread = threadWithShellCodeBlock("shell-secondary", "echo from-secondary");
    const { app } = await mountWorkspace(stack, {
      threads: [routeShellThread, secondaryShellThread],
      initialAnswer: "Run this command for shell-route:",
    });
    await using _app = app;

    const refRoute = scopeThreadRef(ENVIRONMENT_ID, routeShellThread.id);
    const refSecondary = scopeThreadRef(ENVIRONMENT_ID, secondaryShellThread.id);
    const keySecondary = scopedThreadKey(refSecondary);

    await act(() => {
      useSplitPaneStore.getState().dropThreadsOnPane({
        threads: [refSecondary],
        targetPaneId: ROUTE_PANE_ID,
        side: "right",
        routeThreadRef: refRoute,
      });
    });

    await expect.element(page.getByText("Run this command for shell-secondary:")).toBeVisible();

    const routePane = document.querySelector<HTMLElement>(
      `[data-split-pane-id="${ROUTE_PANE_ID}"]`,
    )!;
    const secondaryPane = document.querySelector<HTMLElement>(
      `[data-split-pane-id="${keySecondary}"]`,
    )!;

    await vi.waitFor(() => {
      expect(routePane.querySelector('button[aria-label="Run in terminal"]')).not.toBeNull();
      expect(secondaryPane.querySelector('button[aria-label="Copy code"]')).not.toBeNull();
    });
    expect(secondaryPane.querySelector('button[aria-label="Run in terminal"]')).toBeNull();
  });

  it("unifies mouse click and keyboard Enter to focus and scroll already-open split panes while preserving multi-select", async () => {
    using stack = new DisposableStack();
    const { app, router } = await mountWorkspace(stack);
    await using _app = app;

    const refA = scopeThreadRef(ENVIRONMENT_ID, THREAD_A.id);
    const refB = scopeThreadRef(ENVIRONMENT_ID, THREAD_B.id);
    const keyB = scopedThreadKey(refB);

    await act(() => {
      useSplitPaneStore.getState().dropThreadsOnPane({
        threads: [refB],
        targetPaneId: ROUTE_PANE_ID,
        side: "right",
        routeThreadRef: refA,
      });
    });
    await expect.element(page.getByText(ANSWER_B)).toBeVisible();

    const paneB = document.querySelector<HTMLElement>(`[data-split-pane-id="${keyB}"]`)!;
    const rowB = document.querySelector<HTMLElement>(`[data-sidebar-row="${keyB}"]`)!;
    expect(paneB).not.toBeNull();
    expect(rowB).not.toBeNull();

    const scrollSpy = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
    stack.defer(() => scrollSpy.mockRestore());

    // Focus route pane first, then mouse-click row B (retrying past Sidebar's 500ms shift guard).
    await act(() => useSplitPaneStore.getState().setFocusedPane(ROUTE_PANE_ID));
    scrollSpy.mockClear();

    await vi.waitFor(async () => {
      await userEvent.click(rowB);
      expect(useSplitPaneStore.getState().focusedPaneId).toBe(keyB);
    });
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID, keyB]);
    expect(router.state.location.pathname).toBe(`/${ENVIRONMENT_ID}/${THREAD_A.id}`);
    expect(scrollSpy).toHaveBeenCalledWith({ behavior: "smooth", inline: "nearest" });
    expect(scrollSpy.mock.instances).toContain(paneB);
    expect(paneB.contains(document.activeElement)).toBe(true);

    // Focus route pane again, focus row B, and activate with keyboard Enter.
    await act(() => useSplitPaneStore.getState().setFocusedPane(ROUTE_PANE_ID));
    scrollSpy.mockClear();
    rowB.focus();
    expect(document.activeElement).toBe(rowB);

    await userEvent.keyboard("{Enter}");
    expect(useSplitPaneStore.getState().focusedPaneId).toBe(keyB);
    expect(useSplitPaneStore.getState().panes.map((p) => p.id)).toEqual([ROUTE_PANE_ID, keyB]);
    expect(router.state.location.pathname).toBe(`/${ENVIRONMENT_ID}/${THREAD_A.id}`);
    expect(scrollSpy).toHaveBeenCalledWith({ behavior: "smooth", inline: "nearest" });
    expect(scrollSpy.mock.instances).toContain(paneB);
    expect(paneB.contains(document.activeElement)).toBe(true);

    // Shift-click preserves multi-select without focusing/closing the split pane.
    await act(() => useSplitPaneStore.getState().setFocusedPane(ROUTE_PANE_ID));
    await act(() => {
      rowB.dispatchEvent(
        new MouseEvent("click", { bubbles: true, cancelable: true, shiftKey: true }),
      );
    });
    expect(useThreadSelectionStore.getState().selectedThreadKeys.has(keyB)).toBe(true);
    expect(useSplitPaneStore.getState().focusedPaneId).toBe(ROUTE_PANE_ID);
  });

  it("clears header-drag preview if the dragged source pane unmounts mid-drag", async () => {
    using stack = new DisposableStack();
    const { app } = await mountWorkspace(stack);
    await using _app = app;

    const refA = scopeThreadRef(ENVIRONMENT_ID, THREAD_A.id);
    const refB = scopeThreadRef(ENVIRONMENT_ID, THREAD_B.id);
    const refC = scopeThreadRef(ENVIRONMENT_ID, THREAD_C.id);
    const keyB = scopedThreadKey(refB);
    const keyC = scopedThreadKey(refC);

    await act(() => {
      useSplitPaneStore.getState().dropThreadsOnPane({
        threads: [refB, refC],
        targetPaneId: ROUTE_PANE_ID,
        side: "right",
        routeThreadRef: refA,
      });
    });
    await expect.element(page.getByText(ANSWER_C)).toBeVisible();

    const headerB = document.querySelector<HTMLElement>(
      `[data-split-pane-id="${keyB}"] [data-split-pane-header]`,
    )!;
    const paneC = document.querySelector<HTMLElement>(`[data-split-pane-id="${keyC}"]`)!;
    const headerRect = headerB.getBoundingClientRect();
    const targetRect = paneC.getBoundingClientRect();

    await act(() => {
      headerB.dispatchEvent(
        makePointerEvent("pointerdown", headerRect.left + 20, headerRect.top + 10),
      );
      document.dispatchEvent(
        makePointerEvent("pointermove", headerRect.left + 40, headerRect.top + 10),
      );
      document.dispatchEvent(
        makePointerEvent(
          "pointermove",
          targetRect.left + targetRect.width * 0.8,
          targetRect.top + 60,
        ),
      );
    });

    expect(useSplitPaneStore.getState().dragPreview).toMatchObject({
      targetPaneId: keyC,
      sourcePaneId: keyB,
      kind: "move",
    });
    expect(document.querySelector('[data-testid="split-pane-drop-overlay"]')).not.toBeNull();

    // Removing pane B mid-drag unmounts header B and clears the stale preview on pane C.
    await act(() => {
      useSplitPaneStore
        .getState()
        .pruneDeletedThreads((candidate) => scopedThreadKey(candidate) === keyB);
    });
    expect(useSplitPaneStore.getState().dragPreview).toBeNull();
    expect(document.querySelector('[data-testid="split-pane-drop-overlay"]')).toBeNull();
  });
});

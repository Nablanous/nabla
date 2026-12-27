import "~/index.css";

import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import { EnvironmentId, ORCHESTRATION_V2_WS_METHODS } from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import { createMemoryHistory } from "@tanstack/react-router";
import type * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
import "~/components/ChatView";
import { openCommandPalette } from "~/commandPaletteBus";
import { openThreadInSideChat } from "~/components/chat/SideChatPane";
import { ThreadFindBar } from "~/components/chat/ThreadFindBar";
import {
  countThreadFindOccurrences,
  findThreadFindOccurrences,
} from "~/components/chat/threadFind";
import {
  collectThreadFindRanges,
  useThreadFindHighlights,
} from "~/components/chat/threadFindHighlights";
import {
  closeThreadFind,
  openThreadFindOnQuery,
  setThreadFindCaseSensitive,
  useThreadFindStore,
} from "~/components/chat/threadFindStore";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { selectThreadRightPanelState, useRightPanelStore } from "~/rightPanelStore";
import { getRouter } from "~/router";
import { appAtomRegistry, AppAtomRegistryProvider } from "~/rpc/atomRegistry";
import { serverEnvironment } from "~/state/server";
import {
  ENVIRONMENT_ID,
  answerRpc,
  installFakeEnvironment,
  threadWithHistory,
} from "../../test/fakeEnvironment";
import { act, render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaViews } from "./nablaViews";
import { setNablaHost } from "./native/host";
import { makeTestNablaHost, paintTheme } from "../../test/nablaHost";

// The socket is the only fake layer; see test/appScenarios.renders.tsx.
vi.mock("../../../../packages/client-runtime/src/connection/driver.ts", async (importOriginal) => {
  const [actual, { fakeDriver }, Layer] = await Promise.all([
    importOriginal<{ readonly ConnectionDriver: Context.Key<unknown, unknown> }>(),
    import("../../test/fakeEnvironment"),
    import("effect/Layer"),
  ]);
  return { ...actual, layer: Layer.succeed(actual.ConnectionDriver, fakeDriver) };
});

vi.mock(import("~/rpc/requestLatencyState"), async (original) => ({
  ...(await original()),
  trackRpcRequestSent: () => {},
}));

const MAIN_THREAD = threadWithHistory("thread-aux-main", 1);
const SIDE_THREAD = { ...threadWithHistory("thread-aux-side", 1), sideChatOf: MAIN_THREAD.id };
const ORDINARY_THREAD = threadWithHistory("thread-aux-ordinary", 1);
const OTHER_HOST_THREAD = threadWithHistory("thread-aux-other-host", 1);
const OTHER_FORK_THREAD = {
  ...threadWithHistory("thread-aux-other-fork", 1),
  sideChatOf: OTHER_HOST_THREAD.id,
};
const MAIN_ANSWER = "Answer 0 for thread-aux-main.";
const SIDE_ANSWER = "Answer 0 for thread-aux-side.";
const ORDINARY_ANSWER = "Answer 0 for thread-aux-ordinary.";
const OTHER_FORK_ANSWER = "Answer 0 for thread-aux-other-fork.";

function setup(stack: DisposableStack, { insideNabla }: { readonly insideNabla: boolean }) {
  const previousSettings = getClientSettings();
  const wasDark = document.documentElement.classList.contains("dark");
  stack.defer(() => {
    __setClientSettingsForTests(previousSettings);
    paintTheme(wasDark ? "dark" : "light");
    useRightPanelStore.setState(useRightPanelStore.getInitialState(), true);
    closeThreadFind();
  });
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  useRightPanelStore.setState(useRightPanelStore.getInitialState(), true);
  closeThreadFind();
  paintTheme("light");

  const reset = () => {
    setNablaViews(null);
    setNablaHost(null);
    setNablaEmbedded(false);
  };
  reset();
  stack.defer(reset);
  if (insideNabla) {
    setNablaHost(makeTestNablaHost());
    setNablaEmbedded(true);
  }
}

async function renderMainThread(
  stack: DisposableStack,
  options?: { readonly threadFind?: boolean },
) {
  stack.use(
    installFakeEnvironment(
      [MAIN_THREAD, SIDE_THREAD, ORDINARY_THREAD, OTHER_HOST_THREAD, OTHER_FORK_THREAD],
      { providers: [], ...(options?.threadFind ? { threadFind: true } : {}) },
    ),
  );
  appAtomRegistry.refresh(
    serverEnvironment.configProjection({ environmentId: ENVIRONMENT_ID, input: {} }),
  );
  await page.viewport(1600, 1000);
  const router = getRouter(
    createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${MAIN_THREAD.id}`] }),
  );
  await router.load();
  const app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText(MAIN_ANSWER)).toBeVisible();
  return app;
}

function HighlightsProbe(props: Parameters<typeof useThreadFindHighlights>[0]) {
  useThreadFindHighlights(props);
  return null;
}

describe("DE6 auxiliary UI inside and outside Nabla", () => {
  it.each([false, true])(
    "inside Nabla %s: SideChatPane surface, 52px header, controls, and openThreadInSideChat",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setup(stack, { insideNabla });
      await using _app = await renderMainThread(stack);

      const mainRef = scopeThreadRef(ENVIRONMENT_ID, MAIN_THREAD.id);
      const sideRef = scopeThreadRef(ENVIRONMENT_ID, SIDE_THREAD.id);

      // Guard cases: cannot open beside self, across environments, or with explicit null host.
      expect(openThreadInSideChat(mainRef, mainRef)).toBe(false);
      expect(
        openThreadInSideChat(
          sideRef,
          scopeThreadRef(EnvironmentId.make("other-env"), MAIN_THREAD.id),
        ),
      ).toBe(false);
      expect(openThreadInSideChat(sideRef, null)).toBe(false);

      // Opening any thread beside the host opens SideChatPane in the right panel.
      let opened = false;
      await act(() => {
        opened = openThreadInSideChat(sideRef, mainRef);
      });
      expect(opened).toBe(true);

      const paneLocator = page.getByText(SIDE_ANSWER);
      await expect.element(paneLocator).toBeVisible();

      const pane = document.querySelector<HTMLElement>(`[data-side-chat-pane="${SIDE_THREAD.id}"]`);
      expect(pane).not.toBeNull();

      // Core SideChatPane controls remain present and functional in both modes.
      const bringBack = page.getByRole("button", { name: "Bring back" });
      const deleteButton = page.getByRole("button", { name: "Delete side chat" });
      const closeButton = page.getByRole("button", { name: "Close side chat" });
      await expect.element(bringBack).toBeVisible();
      await expect.element(deleteButton).toBeVisible();
      await expect.element(closeButton).toBeVisible();

      const header = pane!.firstElementChild as HTMLElement;
      const title = header.querySelector("span") as HTMLElement;
      if (insideNabla) {
        expect(pane!.hasAttribute("data-nabla-side-chat")).toBe(true);
        expect(header.hasAttribute("data-side-chat-header")).toBe(true);
        expect(getComputedStyle(pane!).backgroundColor).toBe("rgb(255, 255, 255)");
        expect(Math.round(header.getBoundingClientRect().height)).toBe(52);
        expect(Number.parseFloat(getComputedStyle(title).fontSize)).toBe(15);
        expect(getComputedStyle(title).fontWeight).toBe("600");

        paintTheme("dark");
        expect(getComputedStyle(pane!).backgroundColor).toBe("rgb(9, 9, 9)");
        expect(getComputedStyle(header).backgroundColor).toBe("rgb(9, 9, 9)");
      } else {
        expect(pane!.hasAttribute("data-nabla-side-chat")).toBe(false);
        expect(header.hasAttribute("data-side-chat-header")).toBe(false);
        expect(Math.round(header.getBoundingClientRect().height)).toBe(36);
        expect(Number.parseFloat(getComputedStyle(title).fontSize)).toBe(12);
      }

      // Closing the side chat pane removes its surface from the right panel store.
      await userEvent.click(closeButton);
      expect(
        selectThreadRightPanelState(useRightPanelStore.getState().byThreadKey, mainRef).surfaces,
      ).toEqual([]);
    },
  );

  it("gates SideChatPane Bring back strictly to forks whose parent matches the current host thread", async () => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla: true });
    await using _app = await renderMainThread(stack);

    const mainRef = scopeThreadRef(ENVIRONMENT_ID, MAIN_THREAD.id);
    const sideRef = scopeThreadRef(ENVIRONMENT_ID, SIDE_THREAD.id);
    const ordinaryRef = scopeThreadRef(ENVIRONMENT_ID, ORDINARY_THREAD.id);
    const otherForkRef = scopeThreadRef(ENVIRONMENT_ID, OTHER_FORK_THREAD.id);

    // 1. Direct fork of the current host thread offers enabled Bring back.
    await act(() => {
      expect(openThreadInSideChat(sideRef, mainRef)).toBe(true);
    });
    await expect.element(page.getByText(SIDE_ANSWER)).toBeVisible();
    const forkBringBack = page.getByRole("button", { name: "Bring back" });
    await expect.element(forkBringBack).toBeVisible();
    expect(forkBringBack.element().getAttribute("aria-disabled")).toBeNull();
    await userEvent.click(page.getByRole("button", { name: "Close side chat" }));

    // 2. Ordinary non-fork thread still opens beside the host, without Bring back.
    await act(() => {
      expect(openThreadInSideChat(ordinaryRef, mainRef)).toBe(true);
    });
    await expect.element(page.getByText(ORDINARY_ANSWER)).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Bring back" })).not.toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Delete side chat" })).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Close side chat" })).toBeVisible();
    await userEvent.click(page.getByRole("button", { name: "Close side chat" }));

    // 3. Fork of a different parent thread opens beside the host, without Bring back.
    await act(() => {
      expect(openThreadInSideChat(otherForkRef, mainRef)).toBe(true);
    });
    await expect.element(page.getByText(OTHER_FORK_ANSWER)).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Bring back" })).not.toBeInTheDocument();
    await userEvent.click(page.getByRole("button", { name: "Close side chat" }));
  });

  it("openThreadInSideChat resolves the host thread from the active thread pathname when omitted", () => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla: true });
    const originalPath = window.location.pathname;
    window.history.replaceState(null, "", `/${ENVIRONMENT_ID}/${MAIN_THREAD.id}`);
    stack.defer(() => window.history.replaceState(null, "", originalPath));

    const ordinaryRef = scopeThreadRef(ENVIRONMENT_ID, ORDINARY_THREAD.id);
    const mainRef = scopeThreadRef(ENVIRONMENT_ID, MAIN_THREAD.id);
    expect(openThreadInSideChat(ordinaryRef)).toBe(true);
    expect(
      selectThreadRightPanelState(useRightPanelStore.getState().byThreadKey, mainRef)
        .activeSurfaceId,
    ).toBe(`side-chat:${ORDINARY_THREAD.id}`);
  });

  it.each([false, true])(
    "inside Nabla %s: ThreadFindBar Aa toggle, Nabla hairline card, and keyboard navigation",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setup(stack, { insideNabla });

      const onNext = vi.fn();
      const onPrevious = vi.fn();
      const onClose = vi.fn();
      const onCaseSensitiveChange = vi.fn();

      await using screen = await render(
        <AppAtomRegistryProvider>
          <div className="relative h-40 w-[640px]">
            <ThreadFindBar
              open
              query="Alpha"
              caseSensitive={false}
              matchCount={3}
              activeIndex={0}
              status={null}
              focusRequestId={1}
              onRetry={() => {}}
              onQueryChange={() => {}}
              onCaseSensitiveChange={onCaseSensitiveChange}
              onNext={onNext}
              onPrevious={onPrevious}
              onClose={onClose}
            />
          </div>
        </AppAtomRegistryProvider>,
      );

      const input = page.getByRole("searchbox", { name: "Find in thread" });
      await expect.element(input).toBeVisible();
      const bar = document.querySelector<HTMLElement>("[data-thread-find-bar]");
      const group = bar?.querySelector<HTMLElement>('[data-slot="input-group"]');
      expect(bar).not.toBeNull();
      expect(group).not.toBeNull();

      // Enter / Shift+Enter keyboard navigation works in both modes.
      await userEvent.keyboard("{Enter}");
      expect(onNext).toHaveBeenCalledTimes(1);
      await userEvent.keyboard("{Shift>}{Enter}{/Shift}");
      expect(onPrevious).toHaveBeenCalledTimes(1);

      const caseToggle = page.getByRole("button", { name: "Match case" });
      if (insideNabla) {
        expect(bar!.hasAttribute("data-nabla-find-bar")).toBe(true);
        const groupStyles = getComputedStyle(group!);
        expect(groupStyles.backgroundColor).toBe("rgb(255, 255, 255)");
        expect(groupStyles.borderRadius).toBe("8px");
        expect(groupStyles.backdropFilter).toBe("none");

        paintTheme("dark");
        expect(getComputedStyle(group!).backgroundColor).toBe("rgb(14, 14, 16)");
        paintTheme("light");

        await expect.element(caseToggle).toBeVisible();
        expect(caseToggle.element().getAttribute("aria-pressed")).toBe("false");
        await userEvent.click(caseToggle);
        expect(onCaseSensitiveChange).toHaveBeenCalledWith(true);

        await screen.rerender(
          <AppAtomRegistryProvider>
            <div className="relative h-40 w-[640px]">
              <ThreadFindBar
                open
                query="Alpha"
                caseSensitive
                matchCount={1}
                activeIndex={0}
                status={null}
                focusRequestId={1}
                onRetry={() => {}}
                onQueryChange={() => {}}
                onCaseSensitiveChange={onCaseSensitiveChange}
                onNext={onNext}
                onPrevious={onPrevious}
                onClose={onClose}
              />
            </div>
          </AppAtomRegistryProvider>,
        );
        expect(caseToggle.element().getAttribute("aria-pressed")).toBe("true");
        await expect.element(page.getByText("1/1")).toBeVisible();

        // Escape inside the find bar closes it cleanly.
        await userEvent.click(input);
        await userEvent.keyboard("{Escape}");
        expect(onClose).toHaveBeenCalledTimes(1);
      } else {
        expect(bar!.hasAttribute("data-nabla-find-bar")).toBe(false);
        await expect.element(caseToggle).not.toBeInTheDocument();
        expect(getComputedStyle(group!).borderRadius).toBe("16px");
      }
    },
  );

  it("case-sensitive Thread Find helpers, store, DOM highlights, and projection search", async () => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla: true });

    // Pure matching helpers: case-insensitive default vs exact case-sensitive.
    expect(findThreadFindOccurrences("Alpha alpha ALPHA", "Alpha")).toEqual([0, 6, 12]);
    expect(findThreadFindOccurrences("Alpha alpha ALPHA", "Alpha", true)).toEqual([0]);
    expect(countThreadFindOccurrences("Alpha alpha ALPHA", "ALPHA", true)).toBe(1);
    expect(countThreadFindOccurrences("Alpha alpha ALPHA", "Missing", true)).toBe(0);

    // Store tracks caseSensitive and resets it on close.
    const threadKey = `${ENVIRONMENT_ID}:${MAIN_THREAD.id}`;
    openThreadFindOnQuery(threadKey, { query: "Answer" });
    expect(useThreadFindStore.getState().caseSensitive).toBe(false);
    setThreadFindCaseSensitive(threadKey, true);
    expect(useThreadFindStore.getState().caseSensitive).toBe(true);
    closeThreadFind();
    expect(useThreadFindStore.getState().caseSensitive).toBe(false);

    // DOM highlight collection & CSS Custom Highlights respect caseSensitive.
    const container = document.createElement("div");
    container.innerHTML =
      '<div data-timeline-row-id="row-1"><div data-thread-find-text>Alpha alpha ALPHA</div></div>';
    document.body.append(container);
    stack.defer(() => container.remove());

    expect(collectThreadFindRanges(container, "Alpha").map((r) => r.range.toString())).toEqual([
      "Alpha",
      "alpha",
      "ALPHA",
    ]);
    expect(
      collectThreadFindRanges(container, "Alpha", { caseSensitive: true }).map((r) =>
        r.range.toString(),
      ),
    ).toEqual(["Alpha"]);

    const onActiveRange = vi.fn<(range: Range | null) => void>();
    await using _hl = await render(
      <HighlightsProbe
        container={container}
        query="Alpha"
        caseSensitive
        activeRowId="row-1"
        activeOccurrence={0}
        onActiveRange={onActiveRange}
      />,
    );
    expect(CSS.highlights.get("nabla-engine-thread-find")?.size).toBe(0);
    expect(CSS.highlights.get("nabla-engine-thread-find-active")?.size).toBe(1);
    expect(onActiveRange.mock.lastCall?.[0]?.toString()).toBe("Alpha");
  });

  it("queries server search with caseSensitive when Aa is toggled so unloaded older turns stay searchable", async () => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla: true });
    await using _app = await renderMainThread(stack, { threadFind: true });

    const calls: Array<{ readonly query: string; readonly caseSensitive?: boolean }> = [];
    stack.use(
      answerRpc(ORCHESTRATION_V2_WS_METHODS.searchThread, (rawPayload: unknown) => {
        const payload = rawPayload as { readonly query: string; readonly caseSensitive?: boolean };
        calls.push({
          query: payload.query,
          ...(payload.caseSensitive !== undefined ? { caseSensitive: payload.caseSensitive } : {}),
        });
        if (payload.caseSensitive) {
          // Exact-case match lives in an unloaded older turn absent from MAIN_THREAD's loaded projection.
          return Effect.succeed({
            complete: true,
            snapshotSequence: 1,
            totalMatches: 1,
            activeIndex: 0,
            match: { entryId: "unloaded-older-turn-0", runId: null, occurrence: 0 },
            navigation: [
              { entryId: "unloaded-older-turn-0", runId: null, startIndex: 0, count: 1 },
            ],
          });
        }
        return Effect.succeed({
          complete: true,
          snapshotSequence: 1,
          totalMatches: 2,
          activeIndex: 0,
          match: { entryId: "unloaded-older-turn-0", runId: null, occurrence: 0 },
          navigation: [
            { entryId: "unloaded-older-turn-0", runId: null, startIndex: 0, count: 1 },
            { entryId: "thread-aux-main-assistant-0", runId: null, startIndex: 1, count: 1 },
          ],
        });
      }),
    );

    const threadKey = `${ENVIRONMENT_ID}:${MAIN_THREAD.id}`;
    await act(() => {
      openThreadFindOnQuery(threadKey, { query: "AlphaToken" });
    });

    await expect.element(page.getByText("1/2")).toBeVisible();
    expect(calls.at(-1)).toEqual({ query: "AlphaToken" });

    // Toggling Aa keeps server search enabled with `caseSensitive: true` and keeps the older match.
    const caseToggle = page.getByRole("button", { name: "Match case" });
    await userEvent.click(caseToggle);
    await expect.element(page.getByText("1/1")).toBeVisible();
    expect(calls.at(-1)).toEqual({ query: "AlphaToken", caseSensitive: true });
  });

  it.each([false, true])(
    "inside Nabla %s: CommandPalette opaque scrim, 12px card, active row bar, and dropThemePaletteItems",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setup(stack, { insideNabla });
      await using _app = await renderMainThread(stack);

      await act(() => openCommandPalette());
      await expect
        .element(page.getByRole("option", { name: "Add project", exact: true }))
        .toBeVisible();

      // Theme actions remain dropped inside Nabla and present outside Nabla.
      const options = [...document.querySelectorAll("[role='option']")].map(
        (option) => option.textContent ?? "",
      );
      for (const name of ["Change theme", "Change appearance", "Toggle theme editor"]) {
        expect(options.some((text) => text.startsWith(name))).toBe(!insideNabla);
      }

      const backdrop = document.querySelector<HTMLElement>('[data-slot="command-dialog-backdrop"]');
      const popup = document.querySelector<HTMLElement>('[data-command-palette="true"]');
      const activeItem = popup?.querySelector<HTMLElement>(
        '[data-slot="command-item"][data-active="true"]',
      );
      const footer = popup?.querySelector<HTMLElement>('[data-slot="command-footer"]');
      expect(backdrop).not.toBeNull();
      expect(popup).not.toBeNull();
      expect(activeItem).not.toBeNull();
      expect(footer).not.toBeNull();

      if (insideNabla) {
        expect(popup!.hasAttribute("data-nabla-palette")).toBe(true);
        const backdropStyles = getComputedStyle(backdrop!);
        expect(backdropStyles.backgroundColor).toBe("rgba(0, 0, 0, 0.6)");
        expect(backdropStyles.backdropFilter).toBe("none");

        const popupStyles = getComputedStyle(popup!);
        expect(popupStyles.backgroundColor).toBe("rgb(255, 255, 255)");
        expect(popupStyles.borderRadius).toBe("12px");
        expect(popupStyles.backdropFilter).toBe("none");

        const activeStyles = getComputedStyle(activeItem!);
        expect(Number.parseFloat(activeStyles.fontSize)).toBe(13);
        // The active row is a soft fill alone, and a group's name is a quiet sentence (D769).
        expect(activeStyles.backgroundColor).toBe("rgb(242, 242, 245)");
        expect(activeStyles.borderRadius).toBe("8px");
        const label = popup!.querySelector<HTMLElement>('[data-slot="command-group-label"]')!;
        expect(getComputedStyle(label).textTransform).toBe("none");

        expect(getComputedStyle(footer!).backgroundColor).toBe("rgba(0, 0, 0, 0)");

        // Dark mode alignment.
        paintTheme("dark");
        expect(getComputedStyle(popup!).backgroundColor).toBe("rgb(14, 14, 16)");
        expect(getComputedStyle(activeItem!).backgroundColor).toBe("rgb(20, 20, 23)");
      } else {
        expect(popup!.hasAttribute("data-nabla-palette")).toBe(false);
        expect(getComputedStyle(backdrop!).backdropFilter).toContain("blur(");
        expect(getComputedStyle(popup!).borderRadius).toBe("16px");
      }
    },
  );
});

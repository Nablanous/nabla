import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import type { ContextWindowSnapshot } from "@nabla-engine/client-runtime/state/context-window";
import { ProjectId, type PullRequestReviewThread } from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import { EllipsisIcon } from "lucide-react";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The thread route loads ChatView lazily; importing it here keeps its first transform out of the test's timeout.
import "~/components/ChatView";
import { openCommandPalette } from "~/commandPaletteBus";
import { endThreadContextDrag, moveThreadContextDrag } from "~/components/chat/threadContextDrag";
import { ThreadContextDragGhost } from "~/components/chat/ThreadContextDragGhost";
import { ThreadDetailsContext } from "~/components/chat/ThreadDetailsUsage";
import { TimelineMinimap } from "~/components/chat/TimelineMinimap";
import { ScrollToEndButton, WorkspaceFileDropOverlay } from "~/components/chat/TimelineOverlays";
import { TimelineSystemDivider } from "~/components/chat/TimelineSystemDivider";
import { VoiceWaveform } from "~/components/chat/VoiceInputPill";
import { ConfirmDialogHost } from "~/components/ConfirmDialogHost";
import { DeviceDuoControls } from "~/components/device/DeviceDuoControls";
import { DeviceLoadingView } from "~/components/device/DeviceLoadingView";
import { NoProjectsHero } from "~/components/NoProjectsHero";
import { BrowserMockup } from "~/components/preview/BrowserMockup";
import { PreviewChromeRow } from "~/components/preview/PreviewChromeRow";
import { PullRequestReactionBar } from "~/components/pullRequest/PullRequestReactions";
import { InlineReviewThreads } from "~/components/pullRequest/PullRequestReviewAnnotation";
import { ThemeLibrary } from "~/components/settings/ThemeSettings";
import { Alert, AlertAction, AlertTitle } from "~/components/ui/alert";
import { Badge } from "~/components/ui/badge";
import { Button } from "~/components/ui/button";
import { ColorHueSlider } from "~/components/ui/color-picker";
import { Dialog, DialogFooter, DialogPopup, DialogTitle } from "~/components/ui/dialog";
import { Empty, EmptyHeader, EmptyMedia, EmptyTitle } from "~/components/ui/empty";
import { Menu, MenuItem, MenuPopup, MenuTrigger } from "~/components/ui/menu";
import { Skeleton } from "~/components/ui/skeleton";
import { Switch } from "~/components/ui/switch";
import { ToastProvider, toastManager } from "~/components/ui/toast";
import { Tooltip, TooltipPopup, TooltipTrigger } from "~/components/ui/tooltip";
import { requestConfirmDialog } from "~/confirmDialog";
import { getThemeSnapshot, refreshTheme } from "~/hooks/useTheme";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import { AppAtomRegistryProvider } from "~/rpc/atomRegistry";
import {
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
} from "../../test/fakeEnvironment";
import { act, render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
import { NABLA_LOOK_ATTRIBUTE } from "./nablaLook";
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

const THEME_STORAGE_KEY = "nabla-engine:theme";
const THREAD = threadWithHistory("thread-nabla-look", 1);
const THREAD_ANSWER = "Answer 0 for thread-nabla-look.";
const CONTEXT_USAGE: ContextWindowSnapshot = {
  usedTokens: 100_000,
  maxTokens: 200_000,
  autoCompactThreshold: 180_000,
  remainingTokens: 100_000,
  usedPercentage: 50,
  remainingPercentage: 50,
  updatedAt: "2026-11-30T00:00:00.000Z",
};
const RESOLVED_THREAD: PullRequestReviewThread = {
  id: "thread-look",
  path: "src/look.ts",
  line: 3,
  side: "right",
  isResolved: true,
  isOutdated: false,
  comments: [
    {
      id: "comment-look",
      author: { login: "ana", name: "Ana", avatarUrl: null },
      body: "Fixed",
      createdAt: "2026-11-30T00:00:00.000Z",
      url: null,
    },
  ],
};

function setup(stack: DisposableStack, { insideNabla }: { readonly insideNabla: boolean }) {
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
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

async function renderThread(stack: DisposableStack) {
  stack.use(installFakeEnvironment([THREAD], { providers: [] }));
  await page.viewport(1600, 1000);
  const router = getRouter(
    createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${THREAD.id}`] }),
  );
  await router.load();
  const app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();
  return app;
}

const px = (element: Element | null) =>
  element ? Number.parseFloat(getComputedStyle(element).fontSize) : Number.NaN;

function resolvedVarColor(variable: string, container: Element = document.body): string {
  const probe = document.createElement("span");
  probe.style.backgroundColor = `var(${variable})`;
  container.append(probe);
  try {
    return getComputedStyle(probe).backgroundColor;
  } finally {
    probe.remove();
  }
}

describe("Nabla's look inside and outside Nabla", () => {
  it.each([false, true])(
    "inside Nabla %s: the type scale, typeface, header and grain",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setup(stack, { insideNabla });
      await using _app = await renderThread(stack);

      expect(document.documentElement.hasAttribute(NABLA_LOOK_ATTRIBUTE)).toBe(insideNabla);
      const answer = page.getByText(THREAD_ANSWER).element();
      const header = document.querySelector("[data-chat-header] nav ol");
      const grain = getComputedStyle(document.body).backgroundImage;
      const fontSans = getComputedStyle(document.documentElement)
        .getPropertyValue("--font-sans")
        .trim();
      if (insideNabla) {
        // Nabla's typeface, 14px UI text and 14px header title; no grain behind the body.
        expect(px(answer)).toBe(14);
        expect(px(header)).toBe(14);
        expect(grain).toBe("none");
        expect(fontSans).not.toContain("Inter Variable");
        expect(fontSans).toMatch(/^"Pretendard Variable"/u);
        expect(fontSans).toContain("Segoe UI");
      } else {
        expect(px(answer)).toBe(14);
        expect(px(header)).toBe(14);
        expect(grain).toContain("url(");
        expect(fontSans).toContain("Inter Variable");
      }
    },
  );

  it.each([false, true])(
    "inside Nabla %s: D197 light and D124 dark palette tokens stay gated on the frame",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setup(stack, { insideNabla });
      const wasDark = document.documentElement.classList.contains("dark");
      stack.defer(() => paintTheme(wasDark ? "dark" : "light"));
      await using _app = await renderThread(stack);

      const sidebar = document.querySelector("[data-app-sidebar]");
      expect(sidebar).not.toBeNull();

      // Light mode
      paintTheme("light");
      if (insideNabla) {
        // Nabla owns `<body>`; the runtime's views paint their own canvas (`native/native.css`).
        expect(resolvedVarColor("--background")).toBe("rgb(255, 255, 255)");
        expect(resolvedVarColor("--sidebar", sidebar!)).toBe("rgb(245, 245, 247)");
        expect(resolvedVarColor("--sidebar-accent", sidebar!)).toBe("rgb(230, 230, 235)");
        expect(resolvedVarColor("--sidebar-row-active", sidebar!)).toBe("rgb(230, 230, 235)");
        expect(resolvedVarColor("--muted")).toBe("rgb(242, 242, 245)");
        expect(resolvedVarColor("--message-surface")).toBe("rgb(242, 242, 245)");
        expect(resolvedVarColor("--border")).toBe("rgb(236, 236, 240)");
        expect(resolvedVarColor("--input")).toBe("rgb(222, 222, 227)");
        expect(resolvedVarColor("--foreground")).toBe("rgb(29, 29, 31)");
        expect(resolvedVarColor("--muted-foreground")).toBe("rgb(95, 95, 102)");
        expect(resolvedVarColor("--secondary-label")).toBe("rgb(72, 72, 78)");
        expect(resolvedVarColor("--primary")).toBe("rgb(29, 29, 31)");
        expect(resolvedVarColor("--primary-foreground")).toBe("rgb(255, 255, 255)");
        expect(resolvedVarColor("--message-action")).toBe("rgb(29, 29, 31)");
        expect(resolvedVarColor("--ring")).toBe("rgb(0, 96, 207)");
        expect(resolvedVarColor("--success")).toBe("rgb(26, 127, 55)");
        expect(resolvedVarColor("--destructive")).toBe("rgb(196, 38, 46)");
        expect(resolvedVarColor("--warning")).toBe("rgb(58, 58, 63)");
      } else {
        expect(resolvedVarColor("--background")).not.toBe("rgb(255, 255, 255)");
        expect(resolvedVarColor("--sidebar", sidebar!)).not.toBe("rgb(245, 245, 247)");
        expect(resolvedVarColor("--primary")).not.toBe("rgb(29, 29, 31)");
      }

      // Dark mode
      paintTheme("dark");
      if (insideNabla) {
        expect(resolvedVarColor("--background")).toBe("rgb(9, 9, 9)");
        expect(resolvedVarColor("--card")).toBe("rgb(14, 14, 16)");
        expect(resolvedVarColor("--popover")).toBe("rgb(14, 14, 16)");
        expect(resolvedVarColor("--surface-raised")).toBe("rgb(20, 20, 23)");
        expect(resolvedVarColor("--muted")).toBe("rgb(20, 20, 23)");
        expect(resolvedVarColor("--accent")).toBe("rgb(27, 27, 31)");
        expect(resolvedVarColor("--message-surface")).toBe("rgb(27, 27, 31)");
        expect(resolvedVarColor("--sidebar", sidebar!)).toBe("rgb(14, 14, 16)");
        expect(resolvedVarColor("--sidebar-accent", sidebar!)).toBe("rgb(27, 27, 31)");
        expect(resolvedVarColor("--sidebar-row-active", sidebar!)).toBe("rgb(27, 27, 31)");
        expect(resolvedVarColor("--border")).toBe("rgb(31, 31, 35)");
        expect(resolvedVarColor("--input")).toBe("rgb(42, 42, 47)");
        expect(resolvedVarColor("--foreground")).toBe("rgb(238, 240, 244)");
        expect(resolvedVarColor("--muted-foreground")).toBe("rgb(138, 145, 166)");
        expect(resolvedVarColor("--secondary-label")).toBe("rgb(156, 165, 188)");
        // Inverted-white primary action in dark mode.
        expect(resolvedVarColor("--primary")).toBe("rgb(242, 244, 247)");
        expect(resolvedVarColor("--primary-foreground")).toBe("rgb(9, 9, 9)");
        expect(resolvedVarColor("--message-action")).toBe("rgb(242, 244, 247)");
        expect(resolvedVarColor("--message-action-foreground")).toBe("rgb(9, 9, 9)");
        expect(resolvedVarColor("--message-action-hover")).toBe("rgb(213, 218, 227)");
        expect(resolvedVarColor("--ring")).toBe("rgb(77, 163, 255)");
        expect(resolvedVarColor("--info")).toBe("rgb(168, 200, 240)");
        // Calm low-saturation dark status colors.
        expect(resolvedVarColor("--success")).toBe("rgb(92, 184, 138)");
        expect(resolvedVarColor("--destructive")).toBe("rgb(229, 115, 111)");
        expect(resolvedVarColor("--warning")).toBe("rgb(212, 215, 222)");
      } else {
        expect(resolvedVarColor("--background")).toBe("rgb(0, 0, 0)");
        expect(resolvedVarColor("--sidebar", sidebar!)).toBe("rgb(0, 0, 0)");
        expect(resolvedVarColor("--primary")).not.toBe("rgb(242, 244, 247)");
      }
    },
  );

  it.each([false, true])("inside Nabla %s: the palette's theme actions", async (insideNabla) => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla });
    await using _app = await renderThread(stack);

    await act(() => openCommandPalette());
    await expect
      .element(page.getByRole("option", { name: "Add project", exact: true }))
      .toBeVisible();
    const options = [...document.querySelectorAll("[role='option']")].map(
      (option) => option.textContent ?? "",
    );
    for (const name of ["Change theme", "Change appearance", "Toggle theme editor"]) {
      expect(options.some((text) => text.startsWith(name))).toBe(!insideNabla);
    }
  });

  it.each([false, true])("inside Nabla %s: a stored palette theme", async (insideNabla) => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla });
    localStorage.setItem(THEME_STORAGE_KEY, "grove");
    stack.defer(() => {
      localStorage.removeItem(THEME_STORAGE_KEY);
      refreshTheme();
    });
    refreshTheme();

    if (insideNabla) {
      // The shell owns the theme: the built-in one, whatever the standalone web stored.
      expect(getThemeSnapshot().theme).toBe("system");
      expect(document.documentElement.dataset.themeId).toBeUndefined();
    } else {
      expect(getThemeSnapshot().theme).toBe("grove");
      expect(document.documentElement.dataset.themeId).toBe("grove");
    }
  });

  it.each([false, true])(
    "inside Nabla %s: dialogs, scrims, badges, composer and toasts",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setup(stack, { insideNabla });
      const wasDark = document.documentElement.classList.contains("dark");
      stack.defer(() => paintTheme(wasDark ? "dark" : "light"));
      paintTheme("light");
      await using _app = await renderThread(stack);

      toastManager.add({ id: "nabla-look", title: "Look toast", timeout: 60_000 });
      stack.defer(() => toastManager.close("nabla-look"));
      await expect.element(page.getByText("Look toast")).toBeVisible();
      const viewport = document.querySelector("[data-slot='toast-viewport']");
      expect(viewport?.getAttribute("data-position")).toBe(
        insideNabla ? "bottom-right" : "top-right",
      );
      if (insideNabla) {
        await page.viewport(640, 700);
        const send = document.querySelector("[data-nabla-composer-send]")!;
        await vi.waitFor(() =>
          expect(viewport!.getBoundingClientRect().bottom).toBeLessThan(
            send.getBoundingClientRect().top,
          ),
        );
        await page.viewport(1600, 1000);
      }

      await using _dialog = await render(
        <Dialog open>
          <DialogPopup>
            <DialogTitle>Look dialog</DialogTitle>
            <Badge>Badge status</Badge>
            <DialogFooter>
              <Button variant="destructive">Remove</Button>
              <Button>Confirm</Button>
            </DialogFooter>
          </DialogPopup>
        </Dialog>,
      );
      const title = page.getByText("Look dialog").element();
      const popup = title.closest("[data-slot='dialog-popup']");
      const backdrop = document.querySelector("[data-slot='dialog-backdrop']");
      const footer = document.querySelector("[data-slot='dialog-footer']");
      const badge = page.getByText("Badge status").element();
      const confirmButton = page.getByRole("button", { name: "Confirm" }).element();
      const removeButton = page.getByRole("button", { name: "Remove" }).element();
      const composerHost = document.querySelector("[data-slot='composer-host']");
      expect(popup).not.toBeNull();
      expect(backdrop).not.toBeNull();
      expect(footer).not.toBeNull();
      expect(composerHost).not.toBeNull();

      const popupStyles = getComputedStyle(popup as Element);
      const backdropStyles = getComputedStyle(backdrop as Element);
      const footerStyles = getComputedStyle(footer as Element);
      if (insideNabla) {
        // Nabla's Modal: opaque panel, 12px corners, 15px title, opaque dark scrim, no footer band.
        expect(px(title)).toBe(15);
        expect(popupStyles.backgroundColor).toBe("rgb(255, 255, 255)");
        expect(popupStyles.borderRadius).toBe("12px");
        expect(backdropStyles.backgroundColor).toBe("rgba(0, 0, 0, 0.6)");
        expect(backdropStyles.backdropFilter).toBe("none");
        expect(footerStyles.backgroundColor).toBe("rgba(0, 0, 0, 0)");
        expect(footerStyles.borderTopColor).toBe("rgba(0, 0, 0, 0)");
        // No pill shapes (Nabla D710): the kit's 4px badge, as Nabla's chips.
        expect(getComputedStyle(badge).borderRadius).toBe("4px");
        expect(getComputedStyle(composerHost as Element).borderRadius).toBe("12px");
        // Nabla D742: dialog buttons rest without a face - the head ink and the calm red carry them.
        // The dialog focuses its first button only after it opens; wait for that, then take focus and
        // the pointer off the buttons so the rest state is measured, not the 120ms wash.
        await vi.waitFor(() => expect(document.activeElement).toBe(removeButton));
        removeButton.blur();
        await userEvent.hover(title);
        await vi.waitFor(() => {
          expect(getComputedStyle(confirmButton).backgroundColor).toBe("rgba(0, 0, 0, 0)");
          expect(getComputedStyle(removeButton).backgroundColor).toBe("rgba(0, 0, 0, 0)");
        });
        expect(getComputedStyle(confirmButton).color).toBe("rgb(0, 0, 0)");
        expect(getComputedStyle(removeButton).color).toBe("rgb(196, 38, 46)");

        paintTheme("dark");
        expect(getComputedStyle(popup as Element).backgroundColor).toBe("rgb(14, 14, 16)");
        await vi.waitFor(() => {
          expect(getComputedStyle(confirmButton).color).toBe("rgb(255, 255, 255)");
          expect(getComputedStyle(removeButton).color).toBe("rgb(229, 115, 111)");
          expect(getComputedStyle(confirmButton).backgroundColor).toBe("rgba(0, 0, 0, 0)");
          expect(getComputedStyle(removeButton).backgroundColor).toBe("rgba(0, 0, 0, 0)");
        });
      } else {
        expect(px(title)).toBe(20);
        expect(popupStyles.borderRadius).toBe("16px");
        expect(backdropStyles.backdropFilter).toContain("blur(");
        expect(footerStyles.backgroundColor).not.toBe("rgba(0, 0, 0, 0)");
        expect(getComputedStyle(badge).borderRadius).toBe("4px");
      }
    },
  );

  it.each([false, true])(
    "inside Nabla %s: upstream's capsules lose their pill shape",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setup(stack, { insideNabla });
      stack.defer(endThreadContextDrag);
      await using _capsules = await render(
        <AppAtomRegistryProvider>
          <Skeleton shape="pill" className="h-2.5 w-24" />
          <div className="relative h-32">
            <WorkspaceFileDropOverlay />
            <ScrollToEndButton bottom={0} summary={null} onScrollToEnd={() => {}} />
          </div>
          <TimelineSystemDivider
            label="Subagent of"
            actionLabel="Open parent thread"
            onAction={() => {}}
          />
          <div className="relative h-40">
            <TimelineMinimap
              hasPersistentGutter
              hitStripWidth={24}
              currentIndex={0}
              atEnd={false}
              items={[
                { id: "turn-1", rowIndex: 0, userText: "First", assistantText: null },
                { id: "turn-2", rowIndex: 1, userText: "Second", assistantText: null },
              ]}
              stripMap={new Map()}
              onWheel={() => {}}
              onSelect={() => {}}
            />
          </div>
          <ThreadDetailsContext usage={CONTEXT_USAGE} />
          <ThreadContextDragGhost />
          <VoiceWaveform level={0.5} />
          <BrowserMockup className="size-7" />
          <DeviceLoadingView name="Look phone" stage="opening" message="Opening" />
          <DeviceDuoControls
            screen={{ width: 1080, height: 2400, orientation: "portrait", hingeAngle: 180 }}
            state={{ pending: false, requested: null, error: null }}
            enabled
            onCommand={() => {}}
          />
          <div className="relative h-10">
            <InlineReviewThreads threads={[RESOLVED_THREAD]} renderThread={() => null} />
          </div>
          <PullRequestReactionBar
            reactions={[{ content: "rocket", count: 2, actors: ["ana"], viewerHasReacted: false }]}
            canReact
            environmentId={ENVIRONMENT_ID}
            reference={{ projectId: ProjectId.make("project-look"), repository: "a/b", number: 7 }}
            onRefresh={() => {}}
          />
          <ColorHueSlider label="Hue" value={200} onChange={() => {}} />
          {/* Diagnostics, a provider install and a speech model download need live data to draw
              these, so marked stand-ins take their place. */}
          <progress data-nabla-progress="" className="block h-1 w-24 rounded-full" max={2} />
          <span data-nabla-accent-line="" className="block h-0.5 w-24 rounded-full bg-border" />
          <div data-nabla-chart-legend="">
            <span>
              <span className="inline-block h-1.5 w-3 rounded-full bg-border" />
            </span>
          </div>
        </AppAtomRegistryProvider>,
      );
      await act(() => moveThreadContextDrag({ x: 0, y: 0 }, { title: "Look thread", count: 3 }));
      await expect.element(page.getByText("+2")).toBeInTheDocument();
      const corner = (selector: string, pseudo?: string) => {
        const element = document.querySelector(selector);
        expect(element, selector).not.toBeNull();
        return Number.parseFloat(getComputedStyle(element as Element, pseudo).borderTopLeftRadius);
      };
      const corners = {
        skeleton: corner("[data-slot='skeleton']"),
        dropNote: corner("[data-chat-workspace-drop-overlay] [role='status']"),
        scrollToEnd: corner("[data-scroll-to-end]"),
        dividerChip: corner("[data-nabla-divider-chip]"),
        minimapStrip: corner("[data-minimap-strip]"),
        minimapStripMark: corner("[data-minimap-strip]", "::after"),
        usageBar: corner("[data-nabla-usage-bar]"),
        usageFill: corner("[data-nabla-usage-bar] > span"),
        dragCount: corner("[data-nabla-chip]"),
        waveformBar: corner("[data-nabla-waveform] > span"),
        mockupLine: corner("[data-nabla-mockup-lines] > span"),
        stepBar: corner("[data-nabla-step-bars] > span"),
        deviceRail: corner("[data-nabla-device-rail]"),
        resolvedThreads: corner("[data-resolved-threads]"),
        reaction: corner("[data-nabla-reaction-bar] > button"),
        hueSlider: corner("[data-nabla-hue-slider]"),
        hueTrack: corner("[data-nabla-hue-slider] > [aria-hidden]"),
        progress: corner("[data-nabla-progress]"),
        accentLine: corner("[data-nabla-accent-line]"),
        legendSwatch: corner("[data-nabla-chart-legend] > span > span"),
      };
      // A circle beside a squared capsule stays round.
      expect(corner("[data-nabla-hue-slider] > :not([aria-hidden])")).toBeGreaterThanOrEqual(9999);
      if (insideNabla) {
        expect(corners).toEqual({
          skeleton: 3,
          dropNote: 8,
          scrollToEnd: 8,
          dividerChip: 6,
          minimapStrip: 0,
          minimapStripMark: 0,
          usageBar: 0,
          usageFill: 0,
          dragCount: 4,
          waveformBar: 0,
          mockupLine: 0,
          stepBar: 1,
          deviceRail: 12,
          resolvedThreads: 4,
          reaction: 6,
          hueSlider: 6,
          hueTrack: 2,
          progress: 1,
          accentLine: 0,
          legendSwatch: 2,
        });
      } else {
        for (const [name, value] of Object.entries(corners)) {
          expect(value, name).toBeGreaterThanOrEqual(9999);
        }
      }
    },
  );

  it.each([false, true])("inside Nabla %s: the first screen's words", async (insideNabla) => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla });
    await using _hero = await render(
      <AppAtomRegistryProvider>
        <NoProjectsHero />
      </AppAtomRegistryProvider>,
    );
    const nabla = page.getByText("No projects yet");
    const upstream = page.getByText("What should we work on?");
    if (insideNabla) {
      await expect.element(nabla).toBeVisible();
      await expect.element(upstream).not.toBeInTheDocument();
    } else {
      await expect.element(upstream).toBeVisible();
      await expect.element(nabla).not.toBeInTheDocument();
    }
  });

  it("D742: buttons rest without a face; the preview bar and appearance picks stay neutral", async () => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla: true });
    paintTheme("light");
    const inputRef = { current: null as HTMLInputElement | null };
    await using _screen = await render(
      <div data-nabla-runtime="">
        <Button data-testid="neutral-primary-btn">Save</Button>
        <Button variant="outline" data-testid="neutral-secondary-btn">
          Cancel
        </Button>
        <PreviewChromeRow
          url="https://nabla.local/preview"
          loading={true}
          canGoBack={false}
          canGoForward={false}
          refreshDisabled={false}
          urlInputRef={inputRef}
          onBack={() => {}}
          onForward={() => {}}
          onRefresh={() => {}}
          onStopLoading={() => {}}
          onSubmit={() => {}}
        />
        <ThemeLibrary
          appearanceMode="light"
          customThemes={[]}
          initialAppearance="light"
          isImportOpen={false}
          onImportOpenChange={() => {}}
          refreshTheme={() => {}}
          setAppearanceMode={() => true}
          setTheme={() => true}
          setThemeHalf={() => true}
          theme="light"
          themeHalves={null}
        />
      </div>,
    );
    const primaryStyle = getComputedStyle(
      document.querySelector('[data-testid="neutral-primary-btn"]')!,
    );
    const secondaryStyle = getComputedStyle(
      document.querySelector('[data-testid="neutral-secondary-btn"]')!,
    );
    const btnBg = primaryStyle.backgroundColor;
    const progressStyle = getComputedStyle(document.querySelector(".preview-loading-progress")!);
    const activeTileShadow = getComputedStyle(
      document.querySelector('button[aria-label="Use light mode"]')!,
    ).boxShadow;
    const pickedCircleRing = getComputedStyle(
      document.querySelector('button[aria-label="Use Nabla light mode"] > span:nth-of-type(2)')!,
    ).boxShadow;
    // Primary and outline rest with no fill and no border; the 8px corner shapes their hover wash.
    // The preview bar is a flat charcoal line with no blue glow.
    expect(btnBg).toBe("rgba(0, 0, 0, 0)");
    expect(primaryStyle.color).toBe("rgb(0, 0, 0)");
    expect(primaryStyle.borderTopColor).toBe("rgba(0, 0, 0, 0)");
    expect(primaryStyle.borderTopLeftRadius).toBe("8px");
    expect(secondaryStyle.backgroundColor).toBe("rgba(0, 0, 0, 0)");
    expect(secondaryStyle.borderTopColor).toBe("rgba(0, 0, 0, 0)");
    expect(secondaryStyle.borderTopLeftRadius).toBe("8px");
    expect(progressStyle.backgroundColor).toBe("rgb(29, 29, 31)");
    expect(progressStyle.boxShadow).toBe("none");
    // Selected appearance tile and theme circle use neutral primary, never blue ring (#0060cf).
    expect(activeTileShadow).toContain("rgb(29, 29, 31)");
    expect(activeTileShadow).not.toContain("rgb(0, 96, 207)");
    expect(pickedCircleRing).toContain("rgb(29, 29, 31)");
    expect(pickedCircleRing).not.toContain("rgb(0, 96, 207)");
  });

  it("D742: buttons a kit part renders rest, wash and press like the others", async () => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla: true });
    const wasDark = document.documentElement.classList.contains("dark");
    stack.defer(() => paintTheme(wasDark ? "dark" : "light"));
    paintTheme("light");
    // The toast viewport is fixed at the top right even when empty; keep the buttons clear of it.
    await page.viewport(1600, 1000);
    await using _screen = await render(
      <ToastProvider>
        <div data-nabla-runtime="" className="max-w-xl">
          <ConfirmDialogHost />
          <p>Look surface</p>
          <Menu>
            <MenuTrigger
              render={<Button variant="outline" size="icon" aria-label="Plan actions" />}
            >
              <EllipsisIcon />
            </MenuTrigger>
            <MenuPopup>
              <MenuItem>Copy plan</MenuItem>
            </MenuPopup>
          </Menu>
          <Alert variant="warning">
            <AlertTitle>Look notice</AlertTitle>
            <AlertAction>
              <Button size="xs">Open Agent Hub</Button>
              <Button size="xs" variant="warning-outline">
                Review
              </Button>
            </AlertAction>
          </Alert>
        </div>
      </ToastProvider>,
    );

    const button = (name: string) => page.getByRole("button", { name, exact: true }).element();
    const style = (element: Element) => getComputedStyle(element);
    const surface = page.getByText("Look surface").element();
    const restThenWash = async (element: Element, away: Element, wash: string) => {
      await userEvent.hover(away);
      await vi.waitFor(() => {
        expect(style(element).backgroundColor).toBe("rgba(0, 0, 0, 0)");
        expect(style(element).borderTopColor).toBe("rgba(0, 0, 0, 0)");
      });
      await userEvent.hover(element);
      await vi.waitFor(() => expect(style(element).backgroundColor).toBe(wash));
    };
    // Space held on a focused button keeps it pressed (`:active`); letting go clicks it.
    const pressed = async (element: HTMLElement | SVGElement, wash: string) => {
      element.focus();
      await userEvent.keyboard("{Space>}");
      await vi.waitFor(() => expect(style(element).backgroundColor).toBe(wash));
      await userEvent.keyboard("{/Space}");
    };

    // The kit part hands the button its own slot, so these are the paths the plain `button` slot
    // misses: a menu trigger, a toast's action (below), a notice's main action and the warning button.
    const trigger = button("Plan actions");
    const openHub = button("Open Agent Hub");
    const review = button("Review");
    expect(trigger.dataset.slot).toBe("menu-trigger");
    for (const element of [trigger, openHub, review]) {
      await restThenWash(element, surface, "rgba(0, 0, 0, 0.05)");
    }
    // A notice's main action is a primary; the warning button is a secondary.
    expect([style(openHub).color, style(openHub).fontWeight]).toEqual(["rgb(0, 0, 0)", "600"]);
    expect(style(review).color).toBe("rgb(29, 29, 31)");

    // The confirm dialog starts on Cancel, the kit's close part; Confirm is a plain button. Both rest
    // bare and the weight ranks them, head 600 over body 500, as in any other button row.
    const deleting = requestConfirmDialog("Delete this thread?")!;
    const deleteTitle = page.getByText("Delete this thread?");
    await expect.element(deleteTitle).toBeVisible();
    const cancel = button("Cancel");
    const confirm = button("Confirm");
    expect(cancel.dataset.slot).toBe("alert-dialog-close");
    await vi.waitFor(() => expect(document.activeElement).toBe(cancel));
    cancel.blur();
    for (const element of [cancel, confirm]) {
      await restThenWash(element, deleteTitle.element(), "rgba(0, 0, 0, 0.05)");
    }
    expect([style(confirm).color, style(confirm).fontWeight]).toEqual(["rgb(0, 0, 0)", "600"]);
    // Cancel keeps the kit's body ink, a contrast mix the browser reports in oklab.
    const ink = document.createElement("span");
    ink.className = "text-foreground";
    document.body.append(ink);
    const bodyInk = style(ink).color;
    ink.remove();
    expect([style(cancel).color, style(cancel).fontWeight]).toEqual([bodyInk, "500"]);
    await pressed(cancel, "rgba(0, 0, 0, 0.1)");
    await expect(deleting).resolves.toBe(false);

    // Asked to start on Confirm, the dialog renders it as the kit's dialog action.
    const discarding = requestConfirmDialog("Discard this draft?", { initialFocus: "confirm" })!;
    const discardTitle = page.getByText("Discard this draft?");
    await expect.element(discardTitle).toBeVisible();
    const action = button("Confirm");
    expect(action.dataset.slot).toBe("dialog-action");
    await vi.waitFor(() => expect(document.activeElement).toBe(action));
    action.blur();
    await restThenWash(action, discardTitle.element(), "rgba(0, 0, 0, 0.05)");
    expect([style(action).color, style(action).fontWeight]).toEqual(["rgb(0, 0, 0)", "600"]);
    await pressed(action, "rgba(0, 0, 0, 0.1)");
    await expect(discarding).resolves.toBe(true);

    toastManager.add({
      id: "look-wrapped",
      title: "Look toast",
      timeout: 60_000,
      actionProps: { children: "Undo" },
    });
    stack.defer(() => toastManager.close("look-wrapped"));
    await expect.element(page.getByText("Look toast")).toBeVisible();
    const undo = button("Undo");
    expect(undo.dataset.slot).toBe("toast-action");
    await restThenWash(undo, surface, "rgba(0, 0, 0, 0.05)");
    expect([style(undo).color, style(undo).fontWeight]).toEqual(["rgb(0, 0, 0)", "600"]);

    paintTheme("dark");
    for (const element of [trigger, undo]) {
      await restThenWash(element, surface, "rgba(255, 255, 255, 0.07)");
    }
    expect(style(undo).color).toBe("rgb(255, 255, 255)");
  });

  it("D769: small labels are sentences and an empty place has no plate behind its icon", async () => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla: true });
    await using _screen = await render(
      <div data-nabla-runtime="">
        <p className="uppercase tracking-widest">Server PID</p>
        <span className="uppercase">pdf</span>
        <Empty>
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <EllipsisIcon data-testid="empty-icon" />
            </EmptyMedia>
            <EmptyTitle>No scheduled tasks</EmptyTitle>
          </EmptyHeader>
        </Empty>
      </div>,
    );
    const label = getComputedStyle(page.getByText("Server PID").element());
    expect([label.textTransform, label.letterSpacing]).toEqual(["none", "normal"]);
    // A short mark in capitals, such as a file type, keeps them.
    expect(getComputedStyle(page.getByText("pdf").element()).textTransform).toBe("uppercase");

    const media = document.querySelector<HTMLElement>('[data-slot="empty-media"]')!;
    const faces = [...media.children].filter((face) => getComputedStyle(face).display !== "none");
    expect(faces).toEqual([page.getByTestId("empty-icon").element().parentElement]);
    const face = getComputedStyle(faces[0]!);
    expect([face.backgroundColor, face.boxShadow, face.borderTopColor]).toEqual([
      "rgba(0, 0, 0, 0)",
      "none",
      "rgba(0, 0, 0, 0)",
    ]);
    const title = getComputedStyle(page.getByText("No scheduled tasks").element());
    expect([title.fontSize, title.fontWeight]).toEqual(["15px", "500"]);
  });

  it.each(["light", "dark"] as const)(
    "D748 %s: switches wear the app's pill face",
    async (theme) => {
      using stack = new DisposableStack();
      setup(stack, { insideNabla: true });
      const wasDark = document.documentElement.classList.contains("dark");
      stack.defer(() => paintTheme(wasDark ? "dark" : "light"));
      paintTheme(theme);
      // From the sm breakpoint up the kit's default switch is the app's 30×18 track.
      await page.viewport(1600, 1000);
      await using _screen = await render(
        <div data-nabla-runtime="" className="flex gap-4 p-4">
          <Switch aria-label="Look off" checked={false} />
          <Switch aria-label="Look on" checked />
          <Tooltip>
            <TooltipTrigger render={<Switch aria-label="Look tooltip" checked={false} />} />
            <TooltipPopup side="top">Look tip</TooltipPopup>
          </Tooltip>
          <Switch aria-label="Look disabled" checked={false} disabled />
          <div data-nabla-settings-page="look">
            <Switch aria-label="Look framed" checked={false} />
          </div>
        </div>,
      );
      const root = (name: string) => page.getByRole("switch", { name }).element() as HTMLElement;
      const thumb = (element: HTMLElement) =>
        element.querySelector('[data-slot="switch-thumb"]') as HTMLElement;
      const style = (element: Element) => getComputedStyle(element);
      const off = root("Look off");
      const on = root("Look on");
      const wrapped = root("Look tooltip");
      const disabled = root("Look disabled");
      const input = resolvedVarColor("--input");
      const edge = resolvedVarColor("--nabla-edge");

      const track = off.getBoundingClientRect();
      const knob = thumb(off).getBoundingClientRect();
      expect([track.width, track.height, knob.width, knob.height]).toEqual([30, 18, 14, 14]);
      expect(Number.parseFloat(style(off).borderTopLeftRadius)).toBeGreaterThanOrEqual(9);
      expect(Number.parseFloat(style(thumb(off)).borderTopLeftRadius)).toBeGreaterThanOrEqual(7);
      expect([style(off).backgroundColor, style(off).boxShadow.includes(edge)]).toEqual([
        input,
        true,
      ]);
      expect(style(thumb(off)).backgroundColor).toBe("rgb(255, 255, 255)");
      expect(style(thumb(off)).boxShadow).toContain(
        theme === "light" ? "rgba(0, 0, 0, 0.2)" : "rgba(0, 0, 0, 0.4)",
      );
      expect([style(on).backgroundColor, style(on).boxShadow]).toEqual([
        resolvedVarColor("--primary"),
        "none",
      ]);
      expect(style(thumb(on)).backgroundColor).toBe(resolvedVarColor("--primary-foreground"));
      // A switch rendered as a tooltip trigger takes the trigger's slot name and keeps the face.
      expect(wrapped.dataset.slot).toBe("tooltip-trigger");
      expect([style(wrapped).backgroundColor, style(wrapped).boxShadow.includes(edge)]).toEqual([
        input,
        true,
      ]);
      expect([style(disabled).opacity, style(disabled).cursor]).toEqual(["0.64", "default"]);

      await userEvent.hover(off);
      await vi.waitFor(() =>
        expect(style(off).backgroundColor).toBe(resolvedVarColor("--nabla-line3")),
      );
      await userEvent.hover(on);
      await vi.waitFor(() =>
        expect(style(on).backgroundColor).toBe(resolvedVarColor("--message-action-hover")),
      );
      off.focus();
      await vi.waitFor(() => expect(off.matches(":focus-visible")).toBe(true));
      expect([
        style(off).outlineStyle,
        style(off).outlineWidth,
        style(off).outlineOffset,
        style(off).outlineColor,
      ]).toEqual(["solid", "2px", "2px", resolvedVarColor("--ring")]);
      // On a framed settings page the ring sits 1px out, like every button in Nabla's Settings.
      const framed = root("Look framed");
      framed.focus();
      await vi.waitFor(() => expect(framed.matches(":focus-visible")).toBe(true));
      expect(style(framed).outlineOffset).toBe("1px");
    },
  );
});

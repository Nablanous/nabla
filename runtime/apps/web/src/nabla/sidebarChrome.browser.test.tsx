import "~/index.css";

import {
  DEFAULT_CLIENT_SETTINGS,
  EnvironmentId,
  ProjectId,
  type EnvironmentIdentificationMode,
} from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";
import type { ComponentProps } from "react";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { render } from "../../test/render";
import { AppSidebarLayout } from "../components/AppSidebarLayout";
import { ComposerPrimaryActions } from "../components/chat/ComposerPrimaryActions";
import { THREAD_SIDEBAR_WIDTH_STORAGE_KEY } from "../components/threadSidebarWidth";
import { SidebarInset } from "../components/ui/sidebar";
import { useHandleNewThread } from "../hooks/useHandleNewThread";
import { removeLocalStorageItem, setLocalStorageItem } from "../hooks/useLocalStorage";
import { __setClientSettingsForTests, getClientSettings } from "../hooks/useSettings";
import { useProjects } from "../state/entities";
import type { Project } from "../types";
import { COLLAPSED_SIDEBAR_TITLEBAR_INSET_CLASS } from "../workspaceTitlebar";

vi.mock("../state/entities", { spy: true });
vi.mock("../hooks/useHandleNewThread", { spy: true });
vi.mock(import("../state/server"), async (original) => {
  const { Atom } = await import("effect/reactivity");
  const { compileResolvedKeybindingsConfig } = await import("@nabla-engine/shared/keybindings");
  const keybindings = compileResolvedKeybindingsConfig([
    { key: "mod+b", command: "sidebar.toggle" },
  ]);
  return { ...(await original()), primaryServerKeybindingsAtom: Atom.make(keybindings) };
});
vi.mock("../commandPaletteBus", () => ({
  openCommandPalette: vi.fn(),
  isCommandPaletteOpen: () => false,
}));

const SIDEBAR_OPEN_STORAGE_KEY = "chat_thread_sidebar_open";

const composerProps = {
  compact: false,
  canOperateThread: true,
  pendingAction: null,
  isRunning: false,
  canInterrupt: false,
  isSendBusy: false,
  sendDisabledReason: null,
  isEnvironmentUnavailable: false,
  isPreparingWorktree: false,
  hasSendableContent: true,
  onPreviousPendingQuestion: () => {},
  onInterrupt: () => {},
} satisfies ComponentProps<typeof ComposerPrimaryActions>;

function setup(stack: DisposableStack, mode: EnvironmentIdentificationMode = "artwork") {
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({ ...DEFAULT_CLIENT_SETTINGS, environmentIdentificationMode: mode });
  stack.defer(() => localStorage.removeItem(SIDEBAR_OPEN_STORAGE_KEY));
  stack.defer(() => removeLocalStorageItem(THREAD_SIDEBAR_WIDTH_STORAGE_KEY));
  const project: Project = {
    id: ProjectId.make("active"),
    environmentId: EnvironmentId.make("local"),
    title: "active",
    workspaceRoot: "/projects/active",
    repositoryIdentity: null,
    defaultModelSelection: null,
    createdAt: "2026-01-01T00:00:00.000Z",
    updatedAt: "2026-01-01T00:00:00.000Z",
    scripts: [],
  };
  vi.mocked(useProjects).mockReturnValue([project]);
  vi.mocked(useHandleNewThread).mockReturnValue({
    activeDraftThread: null,
    activeThread: null,
    defaultProjectRef: { environmentId: project.environmentId, projectId: project.id },
    defaultProjectFallbackReady: true,
    handleNewThread: vi.fn().mockResolvedValue(null),
    routeDraftId: null,
    routeThreadRef: null,
  });
}

// The main area as the chat view lays it out: a top bar that makes room for the
// window-fixed toggle while the sidebar is collapsed, then the composer's send button.
function shell() {
  return (
    <AppSidebarLayout>
      <SidebarInset>
        <header
          data-main-top-bar=""
          className={`flex h-[var(--workspace-topbar-height)] shrink-0 items-center pl-(--workspace-gutter-start) ${COLLAPSED_SIDEBAR_TITLEBAR_INSET_CLASS}`}
        >
          <span>project / thread</span>
        </header>
        <form onSubmit={(event) => event.preventDefault()}>
          <ComposerPrimaryActions {...composerProps} />
        </form>
      </SidebarInset>
    </AppSidebarLayout>
  );
}

const rect = (element: Element) => element.getBoundingClientRect();
const centerY = (element: Element) => rect(element).top + rect(element).height / 2;

function topBarHeight(): number {
  return Number.parseFloat(
    getComputedStyle(document.documentElement).getPropertyValue("--workspace-topbar-height"),
  );
}

describe("sidebar chrome", () => {
  it("starts the sidebar with the Search row, led by the sidebar toggle", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(1600, 1000);
    await using screen = await render(shell());
    const search = screen.getByRole("combobox", { name: "Search threads" });
    await expect.element(search).toBeVisible();

    const sidebar = screen.container.querySelector('[data-slot="sidebar-container"]')!;
    const row = search.element().closest('[data-sidebar="group"]')!;
    const searchBox = search.element().closest("div")!;
    const topBar = screen.container.querySelector("[data-main-top-bar]")!;
    expect(rect(row).top).toBe(rect(sidebar).top);
    expect(rect(row).height).toBe(topBarHeight());
    expect(centerY(searchBox)).toBeCloseTo(centerY(topBar), 0);
    expect(screen.container.querySelector('[aria-label="Nabla home"]')).toBeNull();

    const toggle = screen.getByRole("button", { name: "Toggle main sidebar" });
    await expect.element(toggle).toBeVisible();
    expect(toggle.element().closest('[data-sidebar="group"]')).toBe(row);
    expect(centerY(toggle.element())).toBeCloseTo(centerY(searchBox), 0);
    expect(rect(toggle.element()).right).toBeLessThanOrEqual(rect(searchBox).left);
    await expect
      .element(screen.container.querySelector<HTMLElement>("[data-sidebar-control]")!)
      .not.toBeVisible();
  });

  it("shows the toggle at the main area's top left while the sidebar is collapsed", async () => {
    using stack = new DisposableStack();
    setup(stack);
    using _platform = vi.spyOn(navigator, "platform", "get").mockReturnValue("Linux x86_64");
    await page.viewport(1600, 1000);
    await using screen = await render(shell());
    const wrapper = screen.container.querySelector('[data-slot="sidebar-wrapper"]')!;
    const sidebar = screen.container.querySelector('[data-slot="sidebar"]')!;
    const topBar = screen.container.querySelector("[data-main-top-bar]")!;
    const rowToggle = screen.getByRole("button", { name: "Toggle main sidebar" });
    await expect.element(rowToggle).toBeVisible();
    const openSpot = rect(rowToggle.element());

    await userEvent.click(rowToggle);
    await vi.waitFor(() => expect(wrapper.getAttribute("data-sidebar-state")).toBe("collapsed"));
    const fixedToggle = screen.container.querySelector<HTMLElement>(
      '[data-sidebar-control] [aria-label="Toggle main sidebar"]',
    )!;
    await expect.element(fixedToggle).toBeVisible();
    expect(sidebar.contains(fixedToggle)).toBe(false);
    // It keeps the spot it had in the Search row, inside the space the top bar leaves for it.
    expect(rect(fixedToggle).left).toBeCloseTo(openSpot.left, 0);
    expect(rect(fixedToggle).top).toBeCloseTo(openSpot.top, 0);
    expect(centerY(fixedToggle)).toBeCloseTo(centerY(topBar), 0);
    expect(rect(fixedToggle).right).toBeLessThanOrEqual(rect(topBar.querySelector("span")!).left);

    await userEvent.click(fixedToggle);
    await vi.waitFor(() => expect(wrapper.getAttribute("data-sidebar-state")).toBe("expanded"));
    await expect.element(rowToggle).toBeVisible();
    await expect.element(fixedToggle).not.toBeVisible();

    await userEvent.keyboard("{Control>}b{/Control}");
    await vi.waitFor(() => expect(wrapper.getAttribute("data-sidebar-state")).toBe("collapsed"));
  });

  it("keeps a toggle in the Search row of the mobile sheet", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(390, 844);
    await using screen = await render(shell());
    const fixedToggle = screen.container.querySelector<HTMLElement>(
      '[data-sidebar-control] [aria-label="Toggle main sidebar"]',
    )!;
    await expect.element(fixedToggle).toBeVisible();

    await userEvent.click(fixedToggle);
    const sheet = page.getByRole("dialog");
    await expect.element(sheet.getByRole("combobox", { name: "Search threads" })).toBeVisible();
    const sheetToggle = sheet.getByRole("button", { name: "Toggle main sidebar" });
    await expect.element(sheetToggle).toBeVisible();
    expect(sheetToggle.element().closest('[data-sidebar="group"]')).toBe(
      sheet
        .getByRole("combobox", { name: "Search threads" })
        .element()
        .closest('[data-sidebar="group"]'),
    );
    await expect.element(fixedToggle).not.toBeVisible();

    await userEvent.click(sheetToggle);
    await expect.element(fixedToggle).toBeVisible();
  });

  it("fits the Search row in the sidebar at its minimum width", async () => {
    using stack = new DisposableStack();
    setup(stack);
    setLocalStorageItem(THREAD_SIDEBAR_WIDTH_STORAGE_KEY, 0, Schema.Finite);
    await page.viewport(1600, 1000);
    await using screen = await render(shell());
    const search = screen.getByRole("combobox", { name: "Search threads" });
    await expect.element(search).toBeVisible();
    const sidebar = screen.container.querySelector('[data-slot="sidebar-container"]')!;
    const newThread = screen.getByRole("button", { name: "New thread", exact: true });

    await vi.waitFor(() => {
      expect(rect(newThread.element()).right).toBeLessThanOrEqual(rect(sidebar).right);
      // Wide enough to show the whole "Search" placeholder.
      expect(rect(search.element()).width).toBeGreaterThanOrEqual(48);
    });
  });

  it.each(["artwork", "nightly-artwork", "dev-artwork", "pill", "none"] as const)(
    "shows no environment artwork or pill when the stored mode is %s",
    async (mode) => {
      using stack = new DisposableStack();
      setup(stack, mode);
      await page.viewport(1600, 1000);
      await using screen = await render(shell());
      await expect.element(screen.getByRole("combobox", { name: "Search threads" })).toBeVisible();
      await expect.element(screen.getByRole("button", { name: "Submit message" })).toBeVisible();

      expect(document.querySelector("[data-stage-art]")).toBeNull();
      expect(document.querySelector(".sidebar-stage-backdrop")).toBeNull();
      expect(document.querySelector("[data-environment-identification]")).toBeNull();
    },
  );
});

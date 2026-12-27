import "~/index.css";

import { DEFAULT_CLIENT_SETTINGS, EnvironmentId, ProjectId } from "@nabla-engine/contracts";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { act, render } from "../../test/render";
import { AppSidebarLayout } from "../components/AppSidebarLayout";
import { SidebarInset } from "../components/ui/sidebar";
import { useHandleNewThread } from "../hooks/useHandleNewThread";
import { __setClientSettingsForTests, getClientSettings } from "../hooks/useSettings";
import { AppAtomRegistryProvider } from "../rpc/atomRegistry";
import { useProjects } from "../state/entities";
import type { Project } from "../types";
import { COLLAPSED_SIDEBAR_TITLEBAR_INSET_CLASS } from "../workspaceTitlebar";
import { usePullRequestsSupported } from "../state/environments";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaViews } from "./nablaViews";
import { setNablaHost } from "./native/host";

vi.mock("../state/entities", { spy: true });
vi.mock("../hooks/useHandleNewThread", { spy: true });
vi.mock("../state/environments", { spy: true });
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

function setup(stack: DisposableStack) {
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests(DEFAULT_CLIENT_SETTINGS);
  stack.defer(() => localStorage.removeItem(SIDEBAR_OPEN_STORAGE_KEY));
  setNablaViews(null);
  setNablaHost(null);
  stack.defer(() => {
    setNablaViews(null);
    setNablaHost(null);
  });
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

// The sidebar beside a main area with the engine's top bar.
function shell() {
  return (
    <AppAtomRegistryProvider>
      <AppSidebarLayout>
        <SidebarInset>
          <header
            className={`flex h-[var(--workspace-topbar-height)] shrink-0 items-center pl-(--workspace-gutter-start) ${COLLAPSED_SIDEBAR_TITLEBAR_INSET_CLASS}`}
          >
            <span>project / thread</span>
          </header>
        </SidebarInset>
      </AppSidebarLayout>
    </AppAtomRegistryProvider>
  );
}

const rect = (element: Element) => element.getBoundingClientRect();

function topBarHeight(): number {
  return Number.parseFloat(
    getComputedStyle(document.documentElement).getPropertyValue("--workspace-topbar-height"),
  );
}

// The rows alone, in the sidebar beside a stand-in main area. Their pages, which need the app's own
// routes, are covered in nablaViewRoutes.browser.test.tsx.
describe("Nabla's Inbox and Tasks rows in the engine sidebar", () => {
  it("shows the rows in a group of their own below the Search row once the shell asks", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(1600, 1000);
    await using screen = await render(shell());
    const search = screen.getByRole("combobox", { name: "Search threads" });
    await expect.element(search).toBeVisible();
    // Outside Nabla's Chat tab no shell asks, so there are no rows.
    await expect.element(screen.getByRole("button", { name: /^Inbox/ })).not.toBeInTheDocument();
    await expect.element(screen.getByRole("button", { name: /^Tasks/ })).not.toBeInTheDocument();

    await act(() => setNablaViews({ inbox: { count: 3 }, tasks: { live: true } }));
    const inbox = screen.getByRole("button", { name: "Inbox 3" });
    const tasks = screen.getByRole("button", { name: /^Tasks ?, running$/ });
    await expect.element(inbox).toBeVisible();
    await expect.element(tasks).toBeVisible();

    const sidebar = screen.container.querySelector('[data-slot="sidebar-container"]')!;
    const searchGroup = search.element().closest('[data-sidebar="group"]')!;
    const rowsGroup = inbox.element().closest('[data-sidebar="group"]')!;
    expect(rowsGroup).not.toBe(searchGroup);
    expect(rowsGroup.previousElementSibling).toBe(searchGroup);
    expect(tasks.element().closest('[data-sidebar="group"]')).toBe(rowsGroup);
    // The Search row stays first, on the top bar's line and height; the rows follow its inset.
    expect(rect(searchGroup).top).toBe(rect(sidebar).top);
    expect(rect(searchGroup).height).toBe(topBarHeight());
    expect(rect(inbox.element()).top).toBeCloseTo(rect(searchGroup).bottom, 0);
    expect(rect(inbox.element()).height).toBe(32);
    expect(rect(tasks.element()).top).toBeGreaterThan(rect(inbox.element()).bottom);

    await act(() => setNablaViews({ inbox: { count: 0 }, tasks: { live: false } }));
    await expect.element(screen.getByRole("button", { name: "Inbox", exact: true })).toBeVisible();
    await expect.element(screen.getByRole("button", { name: "Tasks", exact: true })).toBeVisible();
    await act(() => setNablaViews({ inbox: { count: 120 }, tasks: { live: false } }));
    await expect.element(screen.getByRole("button", { name: "Inbox 99+" })).toBeVisible();
  });

  it("closes the mobile sheet when a row opens its page", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(390, 844);
    await using screen = await render(shell());
    await act(() => setNablaViews({ inbox: { count: 1 }, tasks: { live: true } }));
    const fixedToggle = screen.container.querySelector<HTMLElement>(
      '[data-sidebar-control] [aria-label="Toggle main sidebar"]',
    )!;
    await userEvent.click(fixedToggle);
    const sheet = page.getByRole("dialog");
    const sheetInbox = sheet.getByRole("button", { name: "Inbox 1" });
    await expect.element(sheetInbox).toBeVisible();

    await userEvent.click(sheetInbox);
    await vi.waitFor(() => expect(screen.router!.state.location.pathname).toBe("/nabla/inbox"));
    await expect.element(sheet).not.toBeInTheDocument();
    await expect.element(fixedToggle).toBeVisible();
  });
});

describe("the engine sidebar inside Nabla's Chat tab", () => {
  it("moves Pull requests into Nabla's group and leaves the footer empty", async () => {
    using stack = new DisposableStack();
    setup(stack);
    vi.mocked(usePullRequestsSupported).mockReturnValue(true);
    stack.defer(() => setNablaEmbedded(false));
    await page.viewport(1600, 1000);
    await using screen = await render(shell());
    // Outside Nabla the footer has its three icons, and there is no group of Nabla's.
    for (const name of ["Settings", "Pull requests", "Usage"]) {
      await expect.element(screen.getByRole("button", { name, exact: true })).toBeVisible();
    }
    expect(
      screen
        .getByRole("button", { name: "Pull requests" })
        .element()
        .closest('[data-sidebar="footer"]'),
    ).not.toBeNull();

    await act(() => setNablaEmbedded(true));
    await expect.element(screen.getByRole("button", { name: "Settings" })).not.toBeInTheDocument();
    await expect.element(screen.getByRole("button", { name: "Usage" })).not.toBeInTheDocument();
    const pullRequests = screen.getByRole("button", { name: "Pull requests" });
    await expect.element(pullRequests).toBeVisible();
    const search = screen.getByRole("combobox", { name: "Search threads" });
    const searchGroup = search.element().closest('[data-sidebar="group"]')!;
    const rowsGroup = pullRequests.element().closest('[data-sidebar="group"]')!;
    expect(rowsGroup.previousElementSibling).toBe(searchGroup);
    expect(rect(pullRequests.element()).height).toBe(32);
    const footer = screen.container.querySelector('[data-sidebar="footer"]')!;
    expect(footer.checkVisibility()).toBe(false);

    // With the shell's views, Pull requests follows Inbox and Tasks in the same group.
    await act(() => setNablaViews({ inbox: { count: 0 }, tasks: { live: false } }));
    const tasks = screen.getByRole("button", { name: "Tasks", exact: true });
    expect(tasks.element().closest('[data-sidebar="group"]')).toBe(rowsGroup);
    expect(rect(pullRequests.element()).top).toBeGreaterThan(rect(tasks.element()).bottom - 1);

    await userEvent.click(pullRequests);
    await vi.waitFor(() => expect(screen.router!.state.location.pathname).toBe("/pull-requests"));
    await expect.element(pullRequests).toHaveAttribute("aria-current", "page");
    // The utility page's Back button is the footer's only item, so the footer shows again.
    await expect.element(screen.getByRole("button", { name: "Back" })).toBeVisible();
  });
});

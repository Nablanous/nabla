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
import { followNablaChannels, setNablaChannels } from "./nablaChannels";
import { setNablaEmbedded } from "./nablaEmbedded";
import { nablaViewRowsShown, setNablaViews } from "./nablaViews";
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
    const inbox = screen.getByRole("button", { name: "Inbox 3 waiting for you" });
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
    await expect
      .element(screen.getByRole("button", { name: "Inbox 99+ waiting for you" }))
      .toBeVisible();
    await act(() => setNablaViews({ inbox: { count: 0, unread: true }, tasks: { live: false } }));
    const unread = screen.getByRole("button", { name: /^Inbox ?, unread$/ });
    await expect.element(unread).toBeVisible();
    await expect.element(unread).toHaveAttribute("data-unread", "true");
  });

  it("tells Nabla when the rows are out of sight", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(1600, 1000);
    const heard: boolean[] = [];
    stack.defer(nablaViewRowsShown.subscribe(() => heard.push(nablaViewRowsShown.current())));
    await using screen = await render(shell());
    await expect.element(screen.getByRole("combobox", { name: "Search threads" })).toBeVisible();
    // No rows before Nabla reports its views.
    expect(nablaViewRowsShown.current()).toBe(false);
    await act(() => setNablaViews({ inbox: { count: 1 }, tasks: { live: false } }));
    await expect.poll(() => nablaViewRowsShown.current()).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "Toggle main sidebar" }));
    await expect.poll(() => nablaViewRowsShown.current()).toBe(false);
    // The collapsed sidebar keeps its own toggle in the page, so take the one in the title bar.
    await userEvent.click(
      screen.container.querySelector<HTMLElement>(
        '[data-sidebar-control] [aria-label="Toggle main sidebar"]',
      )!,
    );
    await expect.poll(() => nablaViewRowsShown.current()).toBe(true);
    await screen.unmount();
    expect(nablaViewRowsShown.current()).toBe(false);
    expect(heard).toEqual([true, false, true, false]);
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
    const sheetInbox = sheet.getByRole("button", { name: "Inbox 1 waiting for you" });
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
    // The head is one group: the title, these rows, then what the chats are narrowed to.
    const title = screen.getByTestId("nabla-sidebar-title");
    const filters = screen.getByTestId("nabla-chat-filters");
    const rowsGroup = pullRequests.element().closest('[data-sidebar="group"]')!;
    expect(rowsGroup.contains(title.element()) && rowsGroup.contains(filters.element())).toBe(true);
    expect(rect(pullRequests.element()).top).toBeGreaterThan(rect(title.element()).bottom);
    expect(rect(filters.element()).top).toBeGreaterThan(rect(pullRequests.element()).bottom);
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

  it("lists the channels as conversations of their own below its pages", async () => {
    using stack = new DisposableStack();
    setup(stack);
    stack.defer(() => setNablaEmbedded(false));
    stack.defer(() => setNablaChannels([]));
    await page.viewport(1600, 1000);
    await using screen = await render(shell());
    await act(() => {
      setNablaEmbedded(true);
      setNablaViews({ inbox: { count: 0 }, tasks: { live: false } });
    });
    const tasks = screen.getByRole("button", { name: "Tasks", exact: true });
    await expect.element(tasks).toBeVisible();
    await expect.element(screen.getByRole("button", { name: /channel/ })).not.toBeInTheDocument();

    const channel = (id: string, unread = false) => ({ id, name: id, organization: null, unread });
    await act(() =>
      setNablaChannels([
        { id: "web", name: "web", organization: "Acme", unread: true },
        ...["app", "docs", "ops", "lab"].map((id) => channel(id)),
        channel("old"),
        channel("older", true),
        channel("oldest"),
      ]),
    );
    const web = screen.getByRole("button", { name: /^web ?, unread ?Acme ?channel$/ });
    await expect.element(web).toBeVisible();
    await expect.element(web).toHaveAttribute("data-unread", "true");
    // A long name is cut in its row, so hovering has to say all of it.
    await expect.element(web).toHaveAttribute("title", "web · Acme");
    await expect
      .element(screen.getByRole("button", { name: /^app ?channel$/ }))
      .toHaveAttribute("title", "app");
    expect(web.element().closest('[data-sidebar="group"]')).toBe(
      tasks.element().closest('[data-sidebar="group"]'),
    );
    expect(rect(web.element()).height).toBe(32);
    expect(rect(web.element()).top).toBeGreaterThan(rect(tasks.element()).bottom - 1);

    // Past the first five only the ones with news stay in sight.
    await expect.element(screen.getByRole("button", { name: /^older/ })).toBeVisible();
    await expect
      .element(screen.getByRole("button", { name: /^old ?channel$/ }))
      .not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "2 more channels" }));
    await expect.element(screen.getByRole("button", { name: /^oldest ?channel$/ })).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Fewer channels" }));
    await expect.element(screen.getByRole("button", { name: /^oldest/ })).not.toBeInTheDocument();

    await userEvent.click(web);
    await vi.waitFor(() =>
      expect(screen.router!.state.location.pathname).toBe("/nabla/channel/web"),
    );
  });

  it("keeps its filters in place while the host has not read the channels again", async () => {
    using stack = new DisposableStack();
    setup(stack);
    stack.defer(() => setNablaEmbedded(false));
    stack.defer(() => setNablaChannels([]));
    let channels: unknown = [{ id: "store", name: "Store App", organization: null, unread: false }];
    let changed = () => {};
    const follow = () =>
      followNablaChannels(
        {
          current: () => channels,
          subscribe: (listener) => {
            changed = listener;
            return () => {};
          },
        },
        () => "env-local",
      );
    const says = (next: unknown) =>
      act(() => {
        channels = next;
        changed();
      });
    follow();

    // The next start: the host knows nothing yet, and what this browser last saw stands in.
    const known = channels;
    channels = null;
    setNablaChannels([]);
    follow();
    setNablaEmbedded(true);
    setNablaViews({ inbox: { count: 0 }, tasks: { live: false } });
    await page.viewport(1600, 1000);
    await using screen = await render(shell());
    const row = screen.getByRole("button", { name: /^Store App ?channel$/ });
    await expect.element(row).toBeVisible();
    const filters = screen.getByTestId("nabla-chat-filters");
    const before = rect(filters.element()).top;
    await says(known);
    expect(rect(filters.element()).top).toBe(before);

    await says([]);
    await expect.element(row).not.toBeInTheDocument();
  });
});

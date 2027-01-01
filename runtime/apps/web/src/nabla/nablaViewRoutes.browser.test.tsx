import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import { EnvironmentId } from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The thread route loads ChatView lazily; importing it here keeps its first transform out of the test's timeout.
import "~/components/ChatView";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter, type AppRouter } from "~/router";
import {
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
} from "../../test/fakeEnvironment";
import { makeTestNablaHost } from "../../test/nablaHost";
import { render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
import { type NablaView, reportShownView, setNablaViews } from "./nablaViews";
import { setNablaHost } from "./native/host";
import { readNablaViewsBadges } from "./native/payloads";
import { createNablaEnvironmentOpener, setConnectSelection } from "./openEnvironment";
import { createNablaViewOpener } from "./openView";

// The socket is the only fake layer; see test/appScenarios.renders.tsx.
vi.mock("../../../../packages/client-runtime/src/connection/driver.ts", async (importOriginal) => {
  const [actual, { fakeDriver }, Layer] = await Promise.all([
    importOriginal<{ readonly ConnectionDriver: Context.Key<unknown, FakeDriver> }>(),
    import("../../test/fakeEnvironment"),
    import("effect/Layer"),
  ]);
  return { ...actual, layer: Layer.succeed(actual.ConnectionDriver, fakeDriver) };
});

vi.mock(import("~/rpc/requestLatencyState"), async (original) => ({
  ...(await original()),
  trackRpcRequestSent: () => {},
}));

const SIDEBAR_OPEN_STORAGE_KEY = "chat_thread_sidebar_open";
const THREAD = threadWithHistory("thread-nabla-views", 1);
const THREAD_PATH = `/${ENVIRONMENT_ID}/${THREAD.id}`;
const THREAD_ANSWER = "Answer 0 for thread-nabla-views.";

function setup(stack: DisposableStack) {
  stack.use(installFakeEnvironment([THREAD]));
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  stack.defer(() => localStorage.removeItem(SIDEBAR_OPEN_STORAGE_KEY));
  const reset = () => {
    setNablaViews(null);
    setNablaHost(null);
    setNablaEmbedded(false);
  };
  reset();
  stack.defer(reset);
}

/** The app's own router and routes, at `path`. */
async function appRouter(path: string): Promise<AppRouter> {
  const router = getRouter(createMemoryHistory({ initialEntries: [path] }));
  await router.load();
  return router;
}

/** Nabla's own view as the host hands it over; its element says whether its page shows. */
function hostView(view: NablaView) {
  return function HostView({ shown }: { readonly shown: boolean }) {
    return (
      <p data-testid={`${view}-view`} data-shown={String(shown)}>
        {`Nabla's ${view}`}
      </p>
    );
  };
}

/** Nabla's host with its Inbox and Tasks views; `embedded` puts the web inside Nabla as well. */
function installHost({ embedded }: { readonly embedded: boolean }) {
  const host = makeTestNablaHost({
    views: { inbox: hostView("inbox"), tasks: hostView("tasks"), team: null },
  });
  setNablaHost(host);
  if (embedded) setNablaEmbedded(true);
  return host;
}

/** Records how many main areas show after every change to the page, until disposed. */
function watchMainAreas() {
  const counts: Array<number> = [];
  const observer = new MutationObserver(() => {
    const mains = Array.from(document.querySelectorAll("main"));
    counts.push(mains.filter((main) => main.checkVisibility()).length);
  });
  observer.observe(document.body, { subtree: true, childList: true, attributes: true });
  return { counts, [Symbol.dispose]: () => observer.disconnect() };
}

function views(view: NablaView): Array<HTMLElement> {
  return Array.from(document.querySelectorAll<HTMLElement>(`[data-testid="${view}-view"]`));
}

/** The one element of a view once its page shows. */
async function shownView(view: NablaView): Promise<HTMLElement> {
  let shown: HTMLElement | undefined;
  await vi.waitFor(() => {
    shown = views(view).find((element) => element.checkVisibility());
    expect(shown).toBeDefined();
  });
  return shown!;
}

const rect = (element: Element) => element.getBoundingClientRect();

function topBarHeight(): number {
  return Number.parseFloat(
    getComputedStyle(document.documentElement).getPropertyValue("--workspace-topbar-height"),
  );
}

describe("Nabla's Inbox and Tasks pages on the app's routes", () => {
  it("keeps one main area on screen through every move, and each view for the page's life", async () => {
    using stack = new DisposableStack();
    setup(stack);
    installHost({ embedded: false });
    await page.viewport(1600, 1000);
    const router = await appRouter(THREAD_PATH);
    await using _app = await render(<AppRoot router={router} />, {
      // AppRoot brings its own router.
      router: false,
    });
    await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();
    using mains = watchMainAreas();

    // Into the Inbox while its route loads for the first time: the page replaces the thread in
    // the same step, never beside it. Nabla's view sits in this document, framed by nothing.
    await router.navigate({ to: "/nabla/inbox" });
    const inbox = await shownView("inbox");
    expect(inbox.dataset.shown).toBe("true");
    expect(inbox.closest("[data-nabla-view]")?.getAttribute("data-nabla-view")).toBe("inbox");
    expect(document.querySelector("iframe")).toBeNull();

    // Back on the thread the page hides, and its view stays where it is, told it no longer shows.
    await router.navigate({ href: THREAD_PATH });
    await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();
    expect(inbox.checkVisibility()).toBe(false);
    expect(inbox.isConnected).toBe(true);
    await vi.waitFor(() => expect(inbox.dataset.shown).toBe("false"));

    // Tasks gets a page of its own; Settings hides both pages.
    await router.navigate({ to: "/nabla/tasks" });
    const tasks = await shownView("tasks");
    expect(inbox.checkVisibility()).toBe(false);
    // The Inbox page comes first in the document. Hidden, it gives up the main area's slot, which
    // the swipe bounds and the browser chrome color look up, to the page on screen.
    expect(inbox.closest("main")!.hasAttribute("hidden")).toBe(true);
    expect(document.querySelector('[data-slot="sidebar-inset"]')).toBe(tasks.closest("main"));
    await router.navigate({ to: "/settings/general" });
    await vi.waitFor(() => expect(tasks.checkVisibility()).toBe(false));
    expect(inbox.checkVisibility()).toBe(false);

    // Back on the Inbox, through a link in other letter case the router matches all the same:
    // the same view, never made again, so nothing Nabla drew there was lost.
    await router.navigate({ href: "/NABLA/Inbox" });
    expect(await shownView("inbox")).toBe(inbox);
    expect(views("inbox")).toHaveLength(1);
    expect(inbox.dataset.shown).toBe("true");
    expect(tasks.isConnected).toBe(true);

    expect(mains.counts.length).toBeGreaterThan(0);
    expect(mains.counts.filter((count) => count !== 1)).toEqual([]);
  });

  it("opens the page Nabla or a row asks for, highlights its row and tells Nabla", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(1600, 1000);
    const router = await appRouter(THREAD_PATH);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();
    const host = installHost({ embedded: true });
    stack.defer(reportShownView(router, host.onView));
    const reports = () => host.onView.mock.calls.map(([view]) => view);
    // On a thread no page shows, and the rows wait for Nabla's badges.
    expect(reports()).toEqual([null]);
    await expect.element(page.getByRole("button", { name: /^Inbox/ })).not.toBeInTheDocument();

    setNablaViews(readNablaViewsBadges({ inbox: { count: 2 }, tasks: { live: false } }));
    const inbox = page.getByRole("button", { name: "Inbox 2 waiting for you" });
    const tasks = page.getByRole("button", { name: "Tasks", exact: true });
    await expect.element(inbox).toHaveAttribute("data-active", "false");
    await expect.element(tasks).toHaveAttribute("data-active", "false");

    // Nabla opens Tasks. The environment is known by now; openView.test.ts covers the wait.
    createNablaViewOpener(router)("tasks");
    await vi.waitFor(() => expect(router.state.location.pathname).toBe("/nabla/tasks"));
    await shownView("tasks");
    await expect.element(tasks).toHaveAttribute("data-active", "true");
    await expect.element(tasks).toHaveAttribute("aria-current", "page");
    await vi.waitFor(() => expect(reports()).toEqual([null, "tasks"]));

    // A row opens its page the same way.
    await userEvent.click(inbox);
    await shownView("inbox");
    await expect.element(inbox).toHaveAttribute("data-active", "true");
    await expect.element(tasks).toHaveAttribute("data-active", "false");
    await vi.waitFor(() => expect(reports()).toEqual([null, "tasks", "inbox"]));

    // Leaving for a thread clears the highlight and tells Nabla no page shows.
    await router.navigate({ href: THREAD_PATH });
    await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();
    await expect.element(inbox).toHaveAttribute("data-active", "false");
    await expect.element(inbox).not.toHaveAttribute("aria-current");
    await vi.waitFor(() => expect(reports()).toEqual([null, "tasks", "inbox", null]));

    // New counts change the rows, not the report.
    setNablaViews(readNablaViewsBadges({ inbox: { count: 120 }, tasks: { live: true } }));
    await expect
      .element(page.getByRole("button", { name: "Inbox 99+ waiting for you" }))
      .toBeVisible();
    expect(reports()).toHaveLength(4);
  });

  it("lays the page's top bar out like the engine's other pages, beside the sidebar", async () => {
    using stack = new DisposableStack();
    setup(stack);
    installHost({ embedded: false });
    using _platform = vi.spyOn(navigator, "platform", "get").mockReturnValue("Linux x86_64");
    await page.viewport(1600, 1000);
    const router = await appRouter("/nabla/inbox");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const heading = page.getByRole("heading", { name: "Inbox" });
    await expect.element(heading).toBeVisible();
    const header = heading.element().closest("header")!;
    const main = header.closest("main")!;
    const sidebar = document.querySelector('[data-slot="sidebar-container"]')!;
    const area = (await shownView("inbox")).closest("[data-nabla-view]")!;
    // One top bar on the Search row's line, Nabla's view filling the rest of the main area beside
    // the sidebar.
    expect(rect(header).height).toBe(topBarHeight());
    expect(rect(header).top).toBe(rect(sidebar).top);
    expect(rect(area).top).toBeGreaterThanOrEqual(rect(header).bottom);
    expect(rect(area).bottom).toBeCloseTo(rect(main).bottom, 0);
    expect(rect(area).left).toBeCloseTo(rect(sidebar).right, 0);
    expect(rect(area).right).toBeCloseTo(rect(main).right, 0);

    // Collapsed, the window-fixed toggle takes the bar's start and the title moves past it.
    const wrapper = document.querySelector('[data-slot="sidebar-wrapper"]')!;
    await userEvent.click(page.getByRole("button", { name: "Toggle main sidebar" }));
    await vi.waitFor(() => expect(wrapper.getAttribute("data-sidebar-state")).toBe("collapsed"));
    const fixedToggle = document.querySelector<HTMLElement>(
      '[data-sidebar-control] [aria-label="Toggle main sidebar"]',
    )!;
    await expect.element(page.elementLocator(fixedToggle)).toBeVisible();
    await vi.waitFor(() =>
      expect(rect(fixedToggle).right).toBeLessThanOrEqual(rect(heading.element()).left),
    );
  });

  it("says so where no Nabla host gives the page its view", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(1600, 1000);
    const router = await appRouter("/nabla/tasks");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByText("Tasks isn't available here")).toBeVisible();
    expect(document.querySelector("[data-nabla-view]")).toBeNull();
    expect(document.querySelector("iframe")).toBeNull();
  });
});

describe("A connected computer's page on the app's routes", () => {
  it("names the computer in its title alone, with no badge beside it", async () => {
    using stack = new DisposableStack();
    setup(stack);
    installHost({ embedded: true });
    stack.defer(() => setConnectSelection(null));
    await page.viewport(1600, 1000);
    const router = await appRouter(THREAD_PATH);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();

    const open = createNablaEnvironmentOpener(router);
    open({ environmentId: EnvironmentId.make("env-studio"), label: "Studio PC" });
    const heading = page.getByRole("heading", { level: 1, name: "Studio PC" });
    await expect.element(heading).toBeVisible();
    const header = heading.element().closest("header")!;
    expect(header.querySelector("[data-nabla-environment-badge]")).toBeNull();
    expect(header.textContent?.match(/Studio PC/g)).toHaveLength(1);
    expect(router.state.location.href).toBe("/nabla/environment/env-studio");

    // A conversation there is part of the address, and the next request for the computer drops it.
    open({
      environmentId: EnvironmentId.make("env-studio"),
      label: "Studio PC",
      threadId: "thread-on-studio",
    });
    await vi.waitFor(() =>
      expect(router.state.location.href).toBe(
        "/nabla/environment/env-studio?thread=thread-on-studio",
      ),
    );
    await expect.element(heading).toBeVisible();
    open({ environmentId: EnvironmentId.make("env-studio"), label: "Studio PC" });
    await vi.waitFor(() =>
      expect(router.state.location.href).toBe("/nabla/environment/env-studio"),
    );
  });
});

import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The thread route loads ChatView lazily; importing it here keeps its first transform out of the test's timeout.
import "~/components/ChatView";
import { startMainAppLocationTracking } from "~/components/sidebar/mainAppLocation";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter, type AppRouter } from "~/router";
import {
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
} from "../../test/fakeEnvironment";
import { render } from "../../test/render";
import { isNablaEmbedded, setNablaEmbedded } from "./nablaEmbedded";
import { setNablaViews } from "./nablaViews";
import { setNablaHost } from "./native/host";
import { makeTestNablaHost } from "../../test/nablaHost";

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
const THREAD = threadWithHistory("thread-nabla-chrome", 1);
const THREAD_PATH = `/${ENVIRONMENT_ID}/${THREAD.id}`;
const THREAD_ANSWER = "Answer 0 for thread-nabla-chrome.";

function setup(stack: DisposableStack) {
  // No provider is enabled, as on a fresh install whose agents are not connected yet.
  stack.use(installFakeEnvironment([THREAD], { providers: [] }));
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

async function appRouter(path: string): Promise<AppRouter> {
  const router = getRouter(createMemoryHistory({ initialEntries: [path] }));
  await router.load();
  return router;
}

/** Puts the web inside Nabla as `startNativeRuntime` does, with a host that records each place it asks for. */
function enterNabla() {
  const host = makeTestNablaHost();
  setNablaHost(host);
  setNablaEmbedded(true);
  return host;
}

const opened = (host: ReturnType<typeof makeTestNablaHost>) =>
  host.openPlace.mock.calls.map(([place]) => place);

describe("the engine web's chrome inside and outside Nabla", () => {
  it("outside Nabla keeps its own footer, Settings, Usage and provider copy", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(1600, 1000);
    const router = await appRouter(THREAD_PATH);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();
    expect(isNablaEmbedded()).toBe(false);

    await expect.element(page.getByRole("button", { name: "Settings" })).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Usage" })).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Add project" })).toBeVisible();
    await expect
      .element(page.getByText("Enable a provider in Settings to send a message"))
      .toBeInTheDocument();
    await expect.element(page.getByText("Open Agent Hub")).not.toBeInTheDocument();

    await router.navigate({ to: "/settings/threads" });
    await expect.element(page.getByRole("dialog", { name: "Settings" })).toBeVisible();
    expect(router.state.location.pathname).toBe("/settings/threads");
  });

  it("inside Nabla hides what the shell shows and asks the shell for its places", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(1600, 1000);
    const router = await appRouter(THREAD_PATH);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();
    // appInit records where Settings and Usage go back to.
    using _tracking = { [Symbol.dispose]: startMainAppLocationTracking(router) };
    const host = enterNabla();
    expect(isNablaEmbedded()).toBe(true);

    // The footer's Settings and Usage are the rail's, and the footer takes no room.
    await expect.element(page.getByRole("button", { name: "Settings" })).not.toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Usage" })).not.toBeInTheDocument();
    const footer = document.querySelector('[data-slot="sidebar-footer"]');
    expect(footer === null || !footer.checkVisibility()).toBe(true);

    // A missing agent is connected in Agent Hub.
    await expect
      .element(page.getByText("Connect an agent in Agent Hub to send a message"))
      .toBeInTheDocument();
    await userEvent.click(page.getByRole("button", { name: "Connect a provider" }));
    expect(opened(host)).toEqual([{ place: "agents", providers: true }]);

    // Nabla's own dialog creates the project.
    await userEvent.click(page.getByTestId("nabla-project-filter"));
    await userEvent.click(page.getByRole("button", { name: "Create project" }));
    expect(opened(host).at(-1)).toEqual({ place: "workspace", action: "create-project" });

    // Every engine Settings page opens its Nabla place, then the web goes back to the thread.
    for (const [to, request] of [
      ["/settings/threads", { place: "settings", section: "new-threads" }],
      ["/settings/providers", { place: "agents" }],
      ["/settings", { place: "settings" }],
      ["/usage", { place: "usage" }],
    ] as const) {
      const before = opened(host).length;
      await router.navigate({ to });
      await vi.waitFor(() => expect(router.state.location.pathname).toBe(THREAD_PATH));
      expect(opened(host).slice(before), to).toEqual([request]);
      expect(document.querySelector("[data-app-modal]"), to).toBeNull();
    }
    await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();
  });

  it("inside Nabla never shows its own Welcome page", async () => {
    using stack = new DisposableStack();
    setup(stack);
    enterNabla();
    await page.viewport(1600, 1000);
    const router = await appRouter("/welcome");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    // It goes home, which opens a draft as it does outside Nabla.
    await vi.waitFor(() => expect(router.state.location.pathname).not.toBe("/welcome"));
    await expect.element(page.getByText("Welcome to Nabla")).not.toBeInTheDocument();
  });
});

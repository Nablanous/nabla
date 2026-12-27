import "~/index.css";

import { createBrowserHistory, createMemoryHistory } from "@tanstack/react-router";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter, type AppRouter } from "~/router";
import { installCommandPaletteCommands } from "~/shortcuts/commandPaletteCommands";
import {
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
} from "../../test/fakeEnvironment";
import { render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaViews } from "./nablaViews";
import { setNablaHost } from "./native/host";
import { makeTestNablaHost } from "../../test/nablaHost";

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

const THREAD = "thread-engine-setup";

function setup(stack: DisposableStack) {
  stack.use(installFakeEnvironment([threadWithHistory(THREAD, 1)]));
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
  // Agent Hub's engine page: inside Nabla, with Nabla's native host.
  setNablaHost(makeTestNablaHost());
  setNablaEmbedded(true);
}

async function openSetupPage(path: string): Promise<AppRouter> {
  await page.viewport(1200, 900);
  const router = getRouter(createMemoryHistory({ initialEntries: [path] }));
  await router.load();
  return router;
}

const onSetupPage = () => document.querySelector("[data-nabla-engine-page]") !== null;

/** Every path the frame's history moves to from now on, a navigation a later one cut short included. */
function landings(stack: DisposableStack, router: AppRouter): ReadonlyArray<string> {
  const seen: string[] = [];
  stack.defer(router.history.subscribe(({ location }) => seen.push(location.pathname)));
  return seen;
}

let stays = 0;

/**
 * Once a later navigation that stays on `path` (its own hash) has landed, everything asked before
 * it has settled, and the history never moved anywhere else.
 */
async function expectStays(
  router: AppRouter,
  seen: ReadonlyArray<string>,
  path: string,
  what: string,
) {
  stays += 1;
  const hash = `stay-${stays}`;
  void router.navigate({ href: `${path}#${hash}` });
  await vi.waitFor(() => expect(router.state.location.hash, what).toBe(hash));
  expect(router.state.location.pathname, what).toBe(path);
  expect(
    seen.filter((landed) => landed !== path),
    what,
  ).toEqual([]);
  expect(onSetupPage(), what).toBe(true);
}

const SETUP = "/nabla/engines/codex";

describe("engine setup pages framed by Agent Hub", () => {
  it("refuse a link or the app's own navigation to a thread or another route", async () => {
    using stack = new DisposableStack();
    setup(stack);
    const router = await openSetupPage(SETUP);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await vi.waitFor(() => expect(onSetupPage()).toBe(true));
    const seen = landings(stack, router);
    // A thread, the start page, a draft, the engine's Settings and Usage, another setup page, a
    // framed settings page, a Nabla view.
    for (const to of [
      `/${ENVIRONMENT_ID}/${THREAD}`,
      "/",
      "/new",
      "/settings/providers",
      "/usage",
      "/nabla/engines/claudeAgent",
      "/nabla/settings/chat",
      "/nabla/inbox",
    ]) {
      void router.navigate({ href: to });
      await expectStays(router, seen, SETUP, to);
    }
  });

  it("refuse a thread picked in the command palette its shortcut opens", async () => {
    using stack = new DisposableStack();
    setup(stack);
    const router = await openSetupPage(SETUP);
    // The app boot installs the shortcuts (startAppServices); the default keybindings apply, so
    // mod+k opens the palette.
    stack.defer(installCommandPaletteCommands(router));
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await vi.waitFor(() => expect(onSetupPage()).toBe(true));
    const seen = landings(stack, router);
    await userEvent.keyboard("{Control>}k{/Control}");
    const palette = page.getByRole("dialog");
    await expect.element(palette).toBeVisible();
    await userEvent.click(palette.getByText(`Thread ${THREAD}`).first());
    await expectStays(router, seen, SETUP, "command palette");
  });

  it("refuse Back in the frame's own history", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(1200, 900);
    // The framed web runs on browser history: the engine's start page first, then the setup page.
    const home = window.location.pathname + window.location.search;
    stack.defer(() => window.history.replaceState(null, "", home));
    window.history.replaceState(null, "", "/");
    window.history.pushState(null, "", SETUP);
    const history = createBrowserHistory();
    stack.defer(() => history.destroy());
    const router = getRouter(history);
    await router.load();
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await vi.waitFor(() => expect(onSetupPage()).toBe(true));
    const seen = landings(stack, router);
    // Refused, the history goes back and at once forward again: two pops, and the page stays.
    let pops = 0;
    const onPop = () => {
      pops += 1;
    };
    window.addEventListener("popstate", onPop);
    stack.defer(() => window.removeEventListener("popstate", onPop));
    router.history.back();
    await vi.waitFor(() => expect(pops).toBe(2));
    await vi.waitFor(() => expect(window.location.pathname).toBe(SETUP));
    await expectStays(router, seen, SETUP, "history back");
  });

  it("the add page still continues on the setup page of the agent it created", async () => {
    using stack = new DisposableStack();
    setup(stack);
    const add = "/nabla/engines/add";
    const router = await openSetupPage(add);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await vi.waitFor(() => expect(onSetupPage()).toBe(true));
    const fromAdd = landings(stack, router);
    void router.navigate({ to: "/" });
    await expectStays(router, fromAdd, add, "/");

    void router.navigate({
      to: "/nabla/engines/$instanceId",
      params: { instanceId: "opencode" },
      replace: true,
    });
    await vi.waitFor(() => expect(router.state.location.pathname).toBe("/nabla/engines/opencode"));
    // From there it is a setup page like any other.
    const fromCreated = landings(stack, router);
    void router.navigate({ to: add });
    await expectStays(router, fromCreated, "/nabla/engines/opencode", "back to add");
  });
});

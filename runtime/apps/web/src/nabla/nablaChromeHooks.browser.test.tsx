import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The thread and settings routes load these lazily; importing them here keeps their first transform out of the test's timeout.
import "~/components/ChatView";
import "~/components/settings/SettingsPanels";
import "~/components/settings/VoiceSettingsPanel";
import { openCommandPalette } from "~/commandPaletteBus";
import { NoProjectsHero } from "~/components/NoProjectsHero";
import { startMainAppLocationTracking } from "~/components/sidebar/mainAppLocation";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import { AppAtomRegistryProvider } from "~/rpc/atomRegistry";
import {
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
} from "../../test/fakeEnvironment";
import { act, render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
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

// An app and a provider update are on offer, so only the Nabla hook can hide their pills.
vi.mock(import("~/components/sidebar/SidebarUpdatePill"), async (original) => {
  const { createElement } = await import("react");
  return {
    ...(await original()),
    SidebarUpdatePill: () => createElement("button", { type: "button" }, "App update pill"),
  };
});
vi.mock(import("~/components/sidebar/SidebarProviderUpdatePill"), async (original) => {
  const { createElement } = await import("react");
  return {
    ...(await original()),
    SidebarProviderUpdatePill: () =>
      createElement("button", { type: "button" }, "Provider update pill"),
  };
});

const SIDEBAR_OPEN_STORAGE_KEY = "chat_thread_sidebar_open";
const THREAD = threadWithHistory("thread-nabla-hooks", 1);
const THREAD_PATH = `/${ENVIRONMENT_ID}/${THREAD.id}`;
const THREAD_ANSWER = "Answer 0 for thread-nabla-hooks.";
const CREATE_PROJECT = { place: "workspace", action: "create-project" };

function setup(stack: DisposableStack, { insideNabla }: { readonly insideNabla: boolean }) {
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  stack.defer(() => localStorage.removeItem(SIDEBAR_OPEN_STORAGE_KEY));
  const host = makeTestNablaHost();
  const reset = () => {
    setNablaViews(null);
    setNablaHost(null);
    setNablaEmbedded(false);
  };
  reset();
  stack.defer(reset);
  if (insideNabla) {
    setNablaHost(host);
    setNablaEmbedded(true);
  }
  return {
    opened: () => host.openPlace.mock.calls.map(([place]) => place),
  };
}

async function renderApp(stack: DisposableStack) {
  stack.use(installFakeEnvironment([THREAD], { providers: [] }));
  await page.viewport(1600, 1000);
  const router = getRouter(createMemoryHistory({ initialEntries: [THREAD_PATH] }));
  await router.load();
  stack.defer(startMainAppLocationTracking(router));
  const app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();
  return Object.assign(app, { path: () => router.state.location.pathname });
}

describe("the engine web's chrome hooks inside and outside Nabla", () => {
  it.each([{ insideNabla: false }, { insideNabla: true }])(
    "inside Nabla $insideNabla: the microphone's first press and the update pills",
    async ({ insideNabla }) => {
      using stack = new DisposableStack();
      const shell = setup(stack, { insideNabla });
      await using app = await renderApp(stack);

      const microphone = page.getByRole("button", { name: "Start voice input" });
      const appUpdate = page.getByRole("button", { name: "App update pill" });
      const providerUpdate = page.getByRole("button", { name: "Provider update pill" });
      if (insideNabla) {
        // Nabla's rail offers its own updates.
        await expect.element(appUpdate).not.toBeInTheDocument();
        await expect.element(providerUpdate).not.toBeInTheDocument();
      } else {
        await expect.element(appUpdate).toBeInTheDocument();
        await expect.element(providerUpdate).toBeInTheDocument();
      }
      // No computer is chosen for speech yet, so the first press asks for one in Voice settings.
      await userEvent.click(microphone);
      if (insideNabla) {
        await vi.waitFor(() =>
          expect(shell.opened()).toEqual([{ place: "settings", section: "voice" }]),
        );
        await vi.waitFor(() => expect(app.path()).toBe(THREAD_PATH));
      } else {
        await expect.element(page.getByRole("dialog", { name: "Settings" })).toBeVisible();
        expect(app.path()).toBe("/settings/voice");
      }
    },
  );

  it.each([false, true])("inside Nabla %s: the palette's project actions", async (insideNabla) => {
    using stack = new DisposableStack();
    const shell = setup(stack, { insideNabla });
    await using _app = await renderApp(stack);

    await act(() => openCommandPalette());
    const createProject = page.getByRole("option", { name: "Create project" });
    const addProject = page.getByRole("option", { name: "Add project", exact: true });
    if (insideNabla) {
      // Add project opens the engine's Sources, each routed to Nabla's Create project (D697).
      await expect.element(addProject).toBeVisible();
      await expect.element(createProject).not.toBeInTheDocument();
      await expect
        .element(page.getByRole("option", { name: /^Open WSL folder/ }))
        .not.toBeInTheDocument();
      await userEvent.click(addProject);
      await userEvent.click(page.getByRole("option", { name: /^Local folder/ }));
      // The row's request carries its own id, which Nabla's reply (`projectCreated`) names.
      const fromRow = { ...CREATE_PROJECT, source: "local", requestId: expect.any(String) };
      expect(shell.opened()).toEqual([fromRow]);
      await expect.element(page.getByTestId("command-palette")).not.toBeInTheDocument();

      // An Add project from anywhere else (the hero, the sidebar) still opens Create project.
      await act(() => openCommandPalette({ open: "add-project" }));
      expect(shell.opened()).toEqual([fromRow, CREATE_PROJECT]);
      expect(document.querySelector("[data-command-palette]")).toBeNull();
    } else {
      await expect.element(addProject).toBeVisible();
      await expect.element(createProject).not.toBeInTheDocument();
      expect(shell.opened()).toEqual([]);
    }
  });

  it.each([false, true])("inside Nabla %s: the empty-workspace hero", async (insideNabla) => {
    using stack = new DisposableStack();
    const shell = setup(stack, { insideNabla });
    await using _hero = await render(
      <AppAtomRegistryProvider>
        <NoProjectsHero />
      </AppAtomRegistryProvider>,
    );

    if (insideNabla) {
      await expect
        .element(page.getByRole("button", { name: "Add project" }))
        .not.toBeInTheDocument();
      await userEvent.click(page.getByRole("button", { name: "Create project" }));
      expect(shell.opened()).toEqual([CREATE_PROJECT]);
    } else {
      await userEvent.click(page.getByRole("button", { name: "Add project" }));
      expect(shell.opened()).toEqual([]);
    }
  });
});

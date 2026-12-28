import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import {
  EnvironmentId,
  ProviderDriverKind,
  ProviderInstanceId,
  WS_METHODS,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The thread route loads ChatView lazily; importing it here keeps its first transform out of the test's timeout.
import "~/components/ChatView";
import { startMainAppLocationTracking } from "~/components/sidebar/mainAppLocation";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import {
  answerRpc,
  CLAUDE_PROVIDER,
  CODEX_PROVIDER,
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
} from "../../test/fakeEnvironment";
import { makeTestNablaHost } from "../../test/nablaHost";
import { render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaHost } from "./native/host";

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

// The one environment of these tests is another computer: this one's engine is not in the page.
vi.mock(import("~/state/primaryEnvironment"), async (original) => {
  const { Atom } = await import("effect/reactivity");
  const { EnvironmentId } = await import("@nabla-engine/contracts");
  return {
    ...(await original()),
    primaryEnvironmentIdAtom: Atom.make<EnvironmentId | null>(EnvironmentId.make("this-computer")),
  };
});

const instanceId = ProviderInstanceId.make("codex");
const driver = ProviderDriverKind.make("codex");

/** A chat on the laptop whose Codex Nabla switched off there, because it is signed out. */
async function chatOnTheLaptop(computers: unknown) {
  const stack = new AsyncDisposableStack();
  const thread = threadWithHistory("away", 1, { instanceId, model: "gpt-5.4" });
  stack.use(
    installFakeEnvironment([thread], {
      providers: [
        CLAUDE_PROVIDER,
        { ...CODEX_PROVIDER, enabled: false, status: "disabled", auth: { status: "unknown" } },
      ],
      settings: { providerInstances: { [instanceId]: { driver, enabled: false } } },
      nablaAgents: {
        revision: "1",
        agents: [],
        installed: [
          {
            agentId: "codex",
            name: "Codex",
            instanceId,
            driver,
            refusal: { code: "signed_out", message: "Sign in to use it in chat." },
          },
        ],
      },
    }),
  );
  const refresh = vi.fn(() => Effect.succeed({ providers: [] }));
  stack.use(answerRpc(WS_METHODS.serverRefreshProviders, refresh));
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  const host = makeTestNablaHost({
    computers: { current: () => computers, subscribe: () => () => {} },
  });
  setNablaHost(host);
  setNablaEmbedded(true);
  stack.defer(() => {
    setNablaHost(null);
    setNablaEmbedded(false);
  });
  await page.viewport(1280, 800);
  const path = `/${ENVIRONMENT_ID}/${thread.id}`;
  const router = getRouter(createMemoryHistory({ initialEntries: [path] }));
  await router.load();
  stack.defer(startMainAppLocationTracking(router));
  stack.use(await render(<AppRoot router={router} />, { router: false }));
  return { stack, host, refresh, router, path };
}

const LAPTOP = [{ environmentId: ENVIRONMENT_ID, name: "Laptop" }];

it("stays on the program that is signed out on the chat's computer, and asks Nabla for that one", async () => {
  const { stack, host, refresh, router, path } = await chatOnTheLaptop(LAPTOP);
  await using _chat = stack;
  const banner = page.getByRole("alert").filter({ hasText: "Codex is signed out" });
  await expect.element(banner).toBeVisible();
  await userEvent.click(banner.getByRole("button", { name: "Sign in" }));
  await vi.waitFor(() => expect(host.openPlace).toHaveBeenCalledOnce());
  const [place, recovered] = host.openPlace.mock.calls[0]!;
  expect(place).toEqual({
    place: "agents",
    agentId: "codex",
    signIn: true,
    environmentId: ENVIRONMENT_ID,
  });
  await vi.waitFor(() => expect(router.state.location.pathname).toBe(path));
  // The sign-in is over: that computer's engine checks the account again.
  recovered!();
  await vi.waitFor(() =>
    expect(refresh).toHaveBeenCalledWith(
      expect.objectContaining({ instanceId, refreshModels: true }),
    ),
  );
});

it("offers the engine's own setup where Nabla does not reach that computer", async () => {
  const { stack, host, router } = await chatOnTheLaptop([]);
  await using _chat = stack;
  await router.navigate({
    to: "/settings/providers",
    search: { environmentId: EnvironmentId.make(ENVIRONMENT_ID), instanceId },
  });
  const selector = page.getByRole("dialog", { name: "Choose an account" });
  await expect.element(selector.getByRole("button", { name: "Open setup" })).toBeVisible();
  expect(host.openPlace).not.toHaveBeenCalled();
});

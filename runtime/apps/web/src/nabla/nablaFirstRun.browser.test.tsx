import "~/index.css";

import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import { describe, expect, it, vi } from "vite-plus/test";
import { page } from "vite-plus/test/browser";

import { FirstRunGate } from "~/components/onboarding/FirstRunGate";
import { AppAtomRegistryProvider } from "~/rpc/atomRegistry";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaHost } from "./native/host";
import { makeTestNablaHost } from "../../test/nablaHost";

// By default the gate decides on the setup wizard, as on a fresh install with onboarding not completed.
const firstRun = vi.hoisted(() => ({ decision: "wizard" as "wizard" | "pending" }));
vi.mock(import("~/onboarding/firstRun.logic"), async (original) => ({
  ...(await original()),
  resolveFirstRunDecision: () => ({ decision: firstRun.decision, persistCompletion: false }),
}));

function setup(
  stack: DisposableStack,
  {
    insideNabla,
    decision = "wizard",
  }: { readonly insideNabla: boolean; readonly decision?: "wizard" | "pending" },
) {
  firstRun.decision = decision;
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({ ...DEFAULT_CLIENT_SETTINGS, onboardingCompletedAt: null });
  const reset = () => {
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

describe("the first-run wizard inside and outside Nabla", () => {
  it("outside Nabla sends the home route to /welcome", async () => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla: false });
    await using screen = await render(
      <AppAtomRegistryProvider>
        <FirstRunGate enabled hostedStatic={false}>
          <p>App content</p>
        </FirstRunGate>
      </AppAtomRegistryProvider>,
    );
    await vi.waitFor(() => expect(screen.router?.state.location.pathname).toBe("/welcome"));
  });

  it("inside Nabla keeps the home route and shows the app", async () => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla: true });
    await using screen = await render(
      <AppAtomRegistryProvider>
        <FirstRunGate enabled hostedStatic={false}>
          <p>App content</p>
        </FirstRunGate>
      </AppAtomRegistryProvider>,
    );
    // Outside Nabla the gate draws nothing on the home route while it sends it to /welcome, so
    // the app on screen means the wizard does not own the route here.
    await expect.element(page.getByText("App content")).toBeVisible();
    expect(screen.router?.state.location.pathname).toBe("/");
  });

  it("inside Nabla shows the app while the first-run decision is still pending", async () => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla: true, decision: "pending" });
    await using _screen = await render(
      <AppAtomRegistryProvider>
        <FirstRunGate enabled hostedStatic={false}>
          <p>App content</p>
        </FirstRunGate>
      </AppAtomRegistryProvider>,
    );
    await expect.element(page.getByText("App content")).toBeVisible();
  });
});

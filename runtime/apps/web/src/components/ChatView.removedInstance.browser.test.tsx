import { createMemoryHistory } from "@tanstack/react-router";
import { ProviderInstanceId } from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The route loads ChatView lazily, and its first transform (React Compiler over ~4k lines)
// takes 6-11s; importing it here keeps that out of the test's timeout.
import "~/components/ChatView";
import { __setClientSettingsForTests } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import {
  ENVIRONMENT_ID,
  dispatchedCommands,
  endedProviderThread,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
} from "../../test/fakeEnvironment";
import { render } from "../../test/render";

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

// Neither model names its driver, so only what the thread ran on says which one is local.
const ranOnRemoved = (name: string, driver: string, instanceId: string, model: string) => {
  const thread = threadWithHistory(name, 1, {
    instanceId: ProviderInstanceId.make(instanceId),
    model,
  });
  return { ...thread, providerThreads: [endedProviderThread(thread, driver)] };
};

it("holds a removed instance's local model there, and moves a removed agent's model to one that runs", async () => {
  const local = ranOnRemoved("thread-removed-local", "localModel", "local_work", "demo@r7");
  const codex = ranOnRemoved("thread-removed-codex", "codex", "localModel", "gpt-5.5");
  using _environment = installFakeEnvironment([local, codex], { acceptCommands: true });
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  const router = getRouter(
    createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${local.id}`] }),
  );
  await router.load();
  await using _app = await render(<AppRoot router={router} />, {
    // AppRoot brings its own router.
    router: false,
  });
  const editor = page.getByTestId("composer-editor");
  const send = async (text: string) => {
    await userEvent.click(editor);
    await userEvent.type(editor, `${text}{Enter}`);
  };

  await expect.element(page.getByText("Answer 0 for thread-removed-local.")).toBeVisible();
  await expect.element(page.getByRole("button", { name: /demo.*Unavailable/ })).toBeVisible();
  expect(document.body.textContent ?? "").not.toContain("demo@r7");
  await send("stays put");

  await router.navigate({ href: `/${ENVIRONMENT_ID}/${codex.id}` });
  await expect.element(page.getByText("Answer 0 for thread-removed-codex.")).toBeVisible();
  await send("moves on");
  const sent = () =>
    dispatchedCommands().flatMap((command) =>
      command.type === "message.dispatch"
        ? [{ text: command.text, instanceId: command.modelSelection?.instanceId }]
        : [],
    );
  await vi.waitFor(() => expect(sent()).toEqual([{ text: "moves on", instanceId: "codex" }]));
});

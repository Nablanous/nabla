import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The draft route loads ChatView lazily; importing it keeps its transform out of timeouts.
import "~/components/ChatView";
import { DraftId, useComposerDraftStore } from "~/composerDraftStore";
import { primaryHeldAtom } from "~/connection/platform";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import { appAtomRegistry } from "~/rpc/atomRegistry";
import {
  dispatchedCommands,
  ENVIRONMENT_ID,
  type FakeDriver,
  installFakeEnvironment,
  PROJECT_ID,
} from "../../../test/fakeEnvironment";
import { render } from "../../../test/render";

// The socket is the only fake layer; see test/appScenarios.renders.tsx.
vi.mock(
  "../../../../../packages/client-runtime/src/connection/driver.ts",
  async (importOriginal) => {
    const [actual, { fakeDriver }, Layer] = await Promise.all([
      importOriginal<{ readonly ConnectionDriver: Context.Key<unknown, FakeDriver> }>(),
      import("../../../test/fakeEnvironment"),
      import("effect/Layer"),
    ]);
    return { ...actual, layer: Layer.succeed(actual.ConnectionDriver, fakeDriver) };
  },
);

/** A new draft with its project and settings, while the engine has not said what this page may do. */
async function openDraft(stack: AsyncDisposableStack) {
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  stack.use(installFakeEnvironment([]));
  const draftId = DraftId.make("draft-engine-starting");
  useComposerDraftStore
    .getState()
    .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
  const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
  await router.load();

  const answered = globalThis.fetch;
  globalThis.fetch = (input, init) =>
    String(input instanceof Request ? input.url : input).includes("/api/auth/session")
      ? new Promise(() => {})
      : answered(input, init);
  stack.defer(() => {
    globalThis.fetch = answered;
  });
  stack.defer(() => appAtomRegistry.set(primaryHeldAtom, false));
  stack.use(await render(<AppRoot router={router} />, { router: false }));
  await expect.element(page.getByText("render", { exact: true }).first()).toBeVisible();
}

const note = page.getByText("Chat is starting", { exact: true });

it("says that the chat is starting once its engine takes a while, until the engine answers", async () => {
  await using stack = new AsyncDisposableStack();
  await openDraft(stack);
  appAtomRegistry.set(primaryHeldAtom, true);
  await expect.element(page.getByRole("button", { name: "Chat is starting" })).toBeDisabled();
  expect(note.query()).toBeNull();
  await expect.element(note, { timeout: 5_000 }).toBeVisible();
  appAtomRegistry.set(primaryHeldAtom, false);
  await expect.element(note).not.toBeInTheDocument();
});

it("answers a send that comes before the engine, and keeps the message", async () => {
  await using stack = new AsyncDisposableStack();
  await openDraft(stack);
  const composer = page.getByTestId("composer-editor");
  await userEvent.click(composer);
  await userEvent.keyboard("Hello");
  appAtomRegistry.set(primaryHeldAtom, true);
  await userEvent.keyboard("{Enter}");
  // Sooner than a slow start would say it by itself.
  await expect.element(note, { timeout: 1_500 }).toBeVisible();
  await expect.element(composer).toHaveTextContent("Hello");
  expect(dispatchedCommands()).toEqual([]);
});

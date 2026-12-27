import { createMemoryHistory } from "@tanstack/react-router";
import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { NablaInstanceId, WS_METHODS, type NablaEngineAgent } from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Stream from "effect/Stream";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The draft route loads ChatView lazily; importing it here keeps its first transform out of the test's timeout.
import "~/components/ChatView";
import { DraftId, useComposerDraftStore } from "~/composerDraftStore";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import {
  CLAUDE_PROVIDER,
  CODEX_PROVIDER,
  ENVIRONMENT_ID,
  PROJECT_ID,
  answerRpc,
  installFakeEnvironment,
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

const MODEL = "ep_5db6fe65172336df";
// An agent on a model of this computer, which needs no provider to be turned on.
const helper: NablaEngineAgent = {
  agentId: "desk_helper",
  instanceId: NablaInstanceId.make("nabla-desk_helper"),
  name: "Desk helper",
  description: "",
  accentColor: null,
  baseDriver: "localModel",
  homePath: null,
  model: MODEL,
  allowedModels: [MODEL],
  effort: null,
  runtimeModeCeiling: "approval-required",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 1,
  refusal: null,
};
const HELPER_PROVIDER = {
  ...CODEX_PROVIDER,
  driver: "localModel",
  instanceId: helper.instanceId,
  displayName: helper.name,
  models: [{ slug: MODEL, name: "Desk helper (Labs)", isCustom: false, capabilities: null }],
};

const placeholder = () =>
  document.querySelector('[data-testid="composer-editor"]')?.getAttribute("aria-placeholder");
const picker = () => document.querySelector("[data-chat-provider-model-picker]");

it("a new chat starts on an agent of this computer while no provider is turned on", async () => {
  using stack = new DisposableStack();
  const previousSettings = getClientSettings();
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  setNablaHost(makeTestNablaHost());
  setNablaEmbedded(true);
  stack.defer(() => {
    __setClientSettingsForTests(previousSettings);
    setNablaEmbedded(false);
    setNablaHost(null);
  });
  stack.use(
    installFakeEnvironment([], {
      providers: [{ ...CLAUDE_PROVIDER, enabled: false }, HELPER_PROVIDER],
      settings: {
        providerInstances: {
          claudeAgent: { driver: "claudeAgent", enabled: false },
          [helper.instanceId]: { driver: "localModel", displayName: helper.name, enabled: true },
        },
      },
    }),
  );
  let list = () => {};
  const listed = new Promise<void>((resolve) => {
    list = resolve;
  });
  stack.use(
    answerRpc(WS_METHODS.nablaSubscribeAgents, () =>
      Stream.concat(
        Stream.fromEffect(
          Effect.as(
            Effect.promise(() => listed),
            { revision: "1", agents: [helper], installed: [] },
          ),
        ),
        Stream.never,
      ),
    ),
  );
  const draftId = DraftId.make("draft-agent-start");
  useComposerDraftStore
    .getState()
    .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);

  const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
  await router.load();
  // AppRoot brings its own router.
  await using _app = await render(<AppRoot router={router} />, { router: false });
  // The shell snapshot has arrived once the project shows.
  await expect.element(page.getByText("render", { exact: true }).first()).toBeVisible();

  // Until the engine lists its agents the chat names none, and tells nobody to connect one.
  await vi.waitFor(() => expect(placeholder()).toBe("Message"));
  expect(picker()).toBeNull();

  list();
  await vi.waitFor(() => expect(placeholder()).toBe("Message Desk helper"));
  expect(picker()?.textContent).toContain("Desk helper");
  expect(useComposerDraftStore.getState().getComposerDraft(draftId)).toMatchObject({
    activeProvider: helper.instanceId,
    modelSelectionByProvider: { [helper.instanceId]: { model: MODEL } },
    // Within the agent's ceiling, as a pick on the model picker gives.
    runtimeMode: "approval-required",
  });

  await userEvent.click(page.getByTestId("composer-editor"));
  await userEvent.keyboard("Hello");
  await expect.element(page.getByRole("button", { name: "Submit message" })).toBeEnabled();
});

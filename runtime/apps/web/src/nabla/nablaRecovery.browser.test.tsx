import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import {
  EnvironmentId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderTurnId,
  WS_METHODS,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Stream from "effect/Stream";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
import { useComposerDraftStore } from "~/composerDraftStore";
// The thread route loads ChatView lazily; importing it here keeps its first transform out of the test's timeout.
import "~/components/ChatView";
import { startMainAppLocationTracking } from "~/components/sidebar/mainAppLocation";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import {
  answerRpc,
  assistantItem,
  CODEX_PROVIDER,
  dispatchedCommands,
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
  type FakeThread,
} from "../../test/fakeEnvironment";
import { render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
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

const SIGN_IN_FAILURE = "Sign in to Codex and try again.";

/** A chat whose last turn failed because nobody was signed in to the account it runs on. */
function endedForWantOfSignIn(name: string, instanceId: ProviderInstanceId): FakeThread {
  const history = threadWithHistory(name, 1, { instanceId, model: "gpt-5.4" });
  const run = history.runs.at(-1)!;
  return {
    ...history,
    runs: [...history.runs.slice(0, -1), { ...run, status: "failed" }],
    items: [
      ...history.items.slice(0, -1),
      {
        ...assistantItem(history.id, run.id, `${name}-error`, history.items.length, ""),
        type: "error",
        status: "failed",
        providerTurnId: ProviderTurnId.make(`${name}-turn`),
        failure: {
          class: "provider_error",
          message: SIGN_IN_FAILURE,
          code: "unauthorized",
          retryable: false,
        },
      },
    ],
  };
}

const SIGNED_OUT = [
  // The company ended the sign-in: Nabla leaves the provider on, and the engine knows.
  {
    found: "the engine",
    snapshot: { status: "error", auth: { status: "unauthenticated" } },
    refusal: null,
  },
  // Nabla switched the provider off, so only its list says why.
  {
    found: "Nabla",
    snapshot: { enabled: false, status: "disabled", auth: { status: "unknown" } },
    refusal: { code: "signed_out", message: "Sign in to use it in chat." },
  },
] as const;

it.each(SIGNED_OUT)("recovers only the account $found found signed out", async (found) => {
  using stack = new DisposableStack();
  const instanceId = ProviderInstanceId.make("hub-work");
  const driver = ProviderDriverKind.make("codex");
  const thread = endedForWantOfSignIn("account", instanceId);
  const personal = ProviderInstanceId.make("codex");
  const signedInSince = endedForWantOfSignIn("signed-in-since", personal);
  const work = { agentId: "codex_work", instanceId, driver, name: "Work", refusal: found.refusal };
  const provider = {
    ...CODEX_PROVIDER,
    instanceId,
    displayName: "Codex · Work",
    ...found.snapshot,
    setup: { canAuthenticate: true, canInstall: false },
  };
  stack.use(
    installFakeEnvironment([thread, signedInSince], {
      providers: [CODEX_PROVIDER, provider],
      settings: {
        providerInstances: {
          [instanceId]: { driver, displayName: provider.displayName, enabled: provider.enabled },
        },
      },
      capabilities: { fileAttachments: { maxUploadBytes: 10_000_000 } },
    }),
  );
  stack.use(
    answerRpc(WS_METHODS.nablaSubscribeAgents, () =>
      Stream.concat(
        Stream.make({
          revision: "1",
          agents: [],
          installed: [
            { ...work, agentId: "personal", name: "Personal", instanceId: personal },
            work,
            { ...work, agentId: "shared", name: "Shared", instanceId: personal },
          ],
        }),
        Stream.never,
      ),
    ),
  );
  const refresh = vi.fn(() => Effect.succeed({ providers: [] }));
  stack.use(answerRpc(WS_METHODS.serverRefreshProviders, refresh));
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  const host = makeTestNablaHost();
  setNablaHost(host);
  setNablaEmbedded(true);
  stack.defer(() => {
    setNablaHost(null);
    setNablaEmbedded(false);
  });
  const opened = () => host.openPlace.mock.calls.map(([place]) => place);
  const forwarded = new Promise<void>((resolve) => {
    host.openPlace.mockImplementation(() => resolve());
  });
  await page.viewport(1280, 800);
  const path = `/${ENVIRONMENT_ID}/${thread.id}`;
  const ref = scopeThreadRef(ENVIRONMENT_ID, thread.id);
  const drafts = useComposerDraftStore.getState();
  stack.defer(() => drafts.clearComposerContent(ref));
  drafts.setPrompt(ref, "Keep my draft");
  const file = new File(["notes"], "notes.txt", { type: "text/plain" });
  drafts.addFiles(ref, [
    {
      type: "file",
      id: "draft-file",
      name: file.name,
      mimeType: file.type,
      sizeBytes: file.size,
      file,
    },
  ]);
  const router = getRouter(createMemoryHistory({ initialEntries: [path] }));
  await router.load();
  using _tracking = { [Symbol.dispose]: startMainAppLocationTracking(router) };
  // AppRoot가 자체 라우터를 제공한다.
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const banner = page.getByRole("alert").filter({ hasText: "signed out" });
  await expect.element(banner).toBeVisible();
  await userEvent.click(banner.getByRole("button", { name: "Sign in" }));
  const selector = page.getByRole("dialog", { name: "Choose an account" });
  await forwarded;
  expect(opened()).toEqual([{ place: "agents", agentId: work.agentId, signIn: true }]);
  await vi.waitFor(() => expect(router.state.location.pathname).toBe(path));
  host.openPlace.mock.calls[0]![1]!();
  await vi.waitFor(() =>
    expect(refresh).toHaveBeenCalledWith(
      expect.objectContaining({ instanceId, refreshModels: true }),
    ),
  );
  await router.navigate({
    to: "/settings/providers",
    search: { environmentId: ENVIRONMENT_ID, instanceId: personal },
  });
  await expect.element(selector.getByText("Shared")).toBeVisible();
  expect(opened()).toHaveLength(1);
  expect(selector.element().textContent).not.toContain(instanceId);
  expect(selector.element().textContent).not.toContain("Work");
  await userEvent.click(selector.getByRole("button", { name: "Open", exact: true }).first());
  await vi.waitFor(() => expect(router.state.location.pathname).toBe(path));
  expect(opened().at(-1)).toEqual({ place: "agents", agentId: "personal" });
  await router.navigate({
    to: "/settings/providers",
    search: { environmentId: EnvironmentId.make("another-device"), instanceId },
  });
  await expect.element(selector).toBeVisible();
  await expect.element(selector.getByRole("button", { name: "Open setup" })).toBeDisabled();
  expect(selector.element().textContent).not.toContain("another-device");
  expect(opened()).toHaveLength(2);
  await userEvent.click(selector.getByRole("button", { name: "Close" }));
  await vi.waitFor(() => expect(router.state.location.pathname).toBe(path));
  const draft = useComposerDraftStore.getState().getComposerDraft(ref);
  expect(draft?.prompt).toContain("Keep my draft");
  expect(draft?.files[0]?.file).toBe(file);
  expect(dispatchedCommands().some((command) => command.type === "message.dispatch")).toBe(false);

  // The turn that failed for want of that sign-in offers it too, for the account it ran on.
  const failedTurn = page.getByRole("group", { name: SIGN_IN_FAILURE });
  await userEvent.click(failedTurn.getByRole("button", { name: "Sign in", exact: true }));
  await vi.waitFor(() => expect(opened()).toHaveLength(3));
  expect(opened().at(-1)).toEqual({ place: "agents", agentId: work.agentId, signIn: true });
  await router.navigate({ to: `/${ENVIRONMENT_ID}/${signedInSince.id}` });
  await expect.element(failedTurn).toBeVisible();
  await expect.element(failedTurn.getByRole("button", { name: "Sign in" })).not.toBeInTheDocument();
});

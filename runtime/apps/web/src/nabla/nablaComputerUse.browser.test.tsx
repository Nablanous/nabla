import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import {
  type ComputerUseAnswerInput,
  type ComputerUseApp,
  type ComputerUseDriver,
  type ComputerUseSnapshot,
  WS_METHODS,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Cause from "effect/Cause";
import type * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Queue from "effect/Queue";
import * as Stream from "effect/Stream";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
import "~/components/ChatView";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import { appAtomRegistry } from "~/rpc/atomRegistry";
import { serverEnvironment } from "~/state/server";
import {
  answerRpc,
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
} from "../../test/fakeEnvironment";
import { makeTestNablaHost } from "../../test/nablaHost";
import { render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaViews } from "./nablaViews";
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

// The app's atoms outlive each test, so every test uses these threads and this engine.
const thread = threadWithHistory("computer-use", 1);
const other = threadWithHistory("computer-other", 1);
const READY: ComputerUseDriver = { status: "ready", version: "0.84.1" };
let engine: ComputerUseSnapshot = { driver: READY, requests: [] };
const subscribers = new Set<Queue.Enqueue<ComputerUseSnapshot, Cause.Done>>();
const setEngine = (next: Partial<ComputerUseSnapshot>) => {
  engine = { ...engine, ...next };
  for (const subscriber of subscribers) Queue.offerUnsafe(subscriber, engine);
};
const REQUEST = {
  id: "request-paint",
  threadId: thread.id,
  app: { id: "mspaint.exe", name: "Paint" },
  createdAt: "2026-03-17T19:12:28.000Z",
};

/** The thread's agent asks to use Paint, and the engine drops the request once it is answered. */
function setup(
  stack: DisposableStack,
  options: {
    readonly insideNabla: boolean;
    readonly enabled: boolean;
    readonly allowed?: ReadonlyArray<ComputerUseApp>;
    readonly driver?: ComputerUseDriver;
  },
) {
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
  if (options.insideNabla) {
    setNablaHost(makeTestNablaHost());
    setNablaEmbedded(true);
  }
  stack.use(
    installFakeEnvironment([thread, other], {
      settings: {
        enableAgentComputerAccess: options.enabled,
        computerUseApps: options.allowed ?? [],
      },
    }),
  );
  appAtomRegistry.refresh(
    serverEnvironment.configProjection({ environmentId: ENVIRONMENT_ID, input: {} }),
  );
  setEngine({ driver: options.driver ?? READY, requests: [REQUEST] });
  const subscribe = vi.fn(() =>
    Stream.callback<ComputerUseSnapshot>((queue) =>
      Effect.acquireRelease(
        Effect.sync(() => {
          subscribers.add(queue);
          Queue.offerUnsafe(queue, engine);
        }),
        () => Effect.sync(() => subscribers.delete(queue)),
      ),
    ),
  );
  const answer = vi.fn(({ requestId }: ComputerUseAnswerInput) =>
    Effect.sync(() => {
      setEngine({ requests: engine.requests.filter(({ id }) => id !== requestId) });
      return { answered: true };
    }),
  );
  stack.use(answerRpc(WS_METHODS.nablaSubscribeComputerUse, subscribe));
  stack.use(answerRpc(WS_METHODS.nablaAnswerComputerUse, answer));
  return { subscribe, answer };
}

async function open(path = `/${ENVIRONMENT_ID}/${thread.id}`) {
  await page.viewport(1400, 900);
  const router = getRouter(createMemoryHistory({ initialEntries: [path] }));
  await router.load();
  return router;
}

describe("an agent that asks to use an app", () => {
  it("shows nothing and asks the engine nothing while the setting is off", async () => {
    using stack = new DisposableStack();
    const { subscribe } = setup(stack, { insideNabla: true, enabled: false });
    const router = await open();
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByText("Answer 0 for computer-use.")).toBeVisible();
    await expect.element(page.getByText("Use Paint?")).not.toBeInTheDocument();
    expect(subscribe).not.toHaveBeenCalled();
  });

  it.each([
    ["Allow in this chat", "allow"],
    ["Always allow", "always"],
    ["Deny", "deny"],
  ] as const)("waits in its own chat until the person picks %s", async (label, answered) => {
    using stack = new DisposableStack();
    const { answer } = setup(stack, { insideNabla: true, enabled: true });
    const router = await open();
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const card = page.getByRole("group", { name: "App permission approval" });
    await expect.element(card.getByText("Use Paint?")).toBeVisible();
    // The program behind the name, so an app cannot pass for another.
    await expect.element(card.getByText("mspaint.exe")).toBeVisible();
    expect(
      card
        .getByRole("button")
        .elements()
        .map((button) => button.textContent),
    ).toEqual(["Allow in this chat", "Always allow", "Deny"]);

    await userEvent.click(card.getByRole("button", { name: label }));
    await expect.element(card).not.toBeInTheDocument();
    expect(answer).toHaveBeenCalledExactlyOnceWith({
      requestId: "request-paint",
      answer: answered,
    });
  });

  it("asks in the engine's own page too, and marks the thread as waiting", async () => {
    using stack = new DisposableStack();
    const { answer } = setup(stack, { insideNabla: false, enabled: true });
    const router = await open();
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const row = page.getByRole("group", { name: "App permission approval" });
    await expect.element(row.getByText("Waiting for approval")).toBeVisible();
    await expect.element(row.getByText("Paint", { exact: true })).toBeVisible();
    const sidebar = document.querySelector("[data-app-sidebar]");
    expect(sidebar?.textContent).toContain("Approval");
    await userEvent.click(row.getByRole("button", { name: "Deny" }));
    await expect.element(row).not.toBeInTheDocument();
    await vi.waitFor(() => expect(sidebar?.textContent).not.toContain("Approval"));
    expect(answer).toHaveBeenCalledExactlyOnceWith({
      requestId: "request-paint",
      answer: "deny",
    });
  });
});

describe("the Computer use settings", () => {
  it("says how far the download is, why it failed, and fetches it again", async () => {
    using stack = new DisposableStack();
    setup(stack, {
      insideNabla: true,
      enabled: true,
      driver: { status: "installing", receivedBytes: 11_800_000, totalBytes: 23_081_584 },
    });
    const install = vi.fn(() => Effect.void);
    stack.use(answerRpc(WS_METHODS.nablaInstallComputerUse, install));
    const router = await open("/nabla/settings/computer-use");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const progress = page.getByRole("progressbar", { name: "Computer use download" });
    await expect.element(progress).toHaveAttribute("aria-valuenow", "51");
    await expect.element(page.getByText("12 of 23 MB")).toBeVisible();

    setEngine({ driver: { status: "failed", message: "The download stopped." } });
    await expect.element(page.getByRole("alert")).toHaveTextContent("The download stopped.");
    await expect.element(progress).not.toBeInTheDocument();
    await userEvent.click(page.getByRole("button", { name: "Retry" }));
    expect(install).toHaveBeenCalledOnce();

    setEngine({ driver: READY });
    await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
  });

  it("cannot be turned on where the computer cannot be driven", async () => {
    using stack = new DisposableStack();
    setup(stack, { insideNabla: true, enabled: false, driver: { status: "unsupported" } });
    const router = await open("/nabla/settings/computer-use");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByText("Windows only")).toBeVisible();
    await expect.element(page.getByRole("switch", { name: "Agents can use apps" })).toBeDisabled();
  });

  it("lists the apps that are always allowed and takes one back", async () => {
    using stack = new DisposableStack();
    const excel = { id: "excel.exe", name: "Microsoft Excel" };
    setup(stack, { insideNabla: true, enabled: true, allowed: [REQUEST.app, excel] });
    const update = vi.fn((_: unknown) => Effect.never);
    stack.use(answerRpc(WS_METHODS.serverUpdateSettings, update));
    const router = await open("/nabla/settings/computer-use");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByRole("heading", { name: "Always allowed" })).toBeVisible();
    await expect.element(page.getByRole("heading", { name: "Microsoft Excel" })).toBeVisible();
    await userEvent.click(page.getByRole("button", { name: "Remove Paint" }));
    await vi.waitFor(() =>
      expect(update).toHaveBeenCalledExactlyOnceWith({ patch: { computerUseApps: [excel] } }),
    );
  });
});

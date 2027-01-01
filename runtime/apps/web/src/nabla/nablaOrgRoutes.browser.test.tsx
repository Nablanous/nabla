import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import { describe, expect, it, vi } from "vite-plus/test";
import { page } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The thread route loads ChatView lazily; importing it here keeps its first transform out of the test's timeout.
import "~/components/ChatView";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter, type AppRouter } from "~/router";
import {
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
} from "../../test/fakeEnvironment";
import { makeTestNablaHost } from "../../test/nablaHost";
import { render } from "../../test/render";
import { NABLA_ORG_REGION_OPEN_KEY } from "./NablaOrgRegion";
import { setNablaChannels } from "./nablaChannels";
import { setNablaEmbedded } from "./nablaEmbedded";
import { readNablaOrgsPayload, setNablaOrgs } from "./nablaOrgs";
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

const THREAD = threadWithHistory("thread-nabla-org", 1);
const THREAD_PATH = `/${ENVIRONMENT_ID}/${THREAD.id}`;
const THREAD_ANSWER = "Answer 0 for thread-nabla-org.";

const ORGS = {
  type: "nabla:orgs",
  version: 1,
  organizations: [{ id: "acme", name: "Acme Engineering" }],
  threads: [{ threadId: THREAD.id, orgId: "acme", projectName: "web-app" }],
  sessions: [
    {
      id: "sess-1",
      orgId: "acme",
      projectName: "web-app",
      title: "Fix the login redirect",
      person: { name: "Mina Kim", initials: "MK" },
      agent: { name: "Claude Code" },
      state: "running",
      updatedAt: "2026-11-20T09:30:00Z",
    },
  ],
};

function setup(stack: DisposableStack) {
  stack.use(installFakeEnvironment([THREAD]));
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  localStorage.removeItem(NABLA_ORG_REGION_OPEN_KEY);
  stack.defer(() => localStorage.removeItem(NABLA_ORG_REGION_OPEN_KEY));
  stack.defer(() => {
    setNablaViews(null);
    setNablaOrgs(null);
    setNablaChannels([]);
    setNablaHost(null);
    setNablaEmbedded(false);
  });
}

async function appRouter(path: string): Promise<AppRouter> {
  const router = getRouter(createMemoryHistory({ initialEntries: [path] }));
  await router.load();
  return router;
}

/** A teammate's session as Nabla's team layer draws it, in this React tree. */
function TeamSessionView({ sessionId }: { readonly sessionId: string }) {
  return <p data-testid="team-view">{`Nabla's session ${sessionId}`}</p>;
}

/**
 * Puts the web inside Nabla as `startNativeRuntime` does, with the team view. The returned call
 * hands the runtime Nabla's organization payload, as the runtime follows the host's `orgs`.
 */
function enterNabla() {
  setNablaHost(
    makeTestNablaHost({ views: { inbox: () => null, tasks: () => null, team: TeamSessionView } }),
  );
  setNablaEmbedded(true);
  return (payload: unknown) => setNablaOrgs(readNablaOrgsPayload(payload));
}

describe("organization threads on the app's routes", () => {
  it("names an organization thread's organization and project, and shows a teammate's session", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(1600, 1000);
    const router = await appRouter(THREAD_PATH);
    const fromNabla = enterNabla();
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();
    // Before Nabla's organizations, the header has no organization.
    await expect.element(page.getByTestId("nabla-thread-org")).not.toBeInTheDocument();

    fromNabla(ORGS);
    const badge = page.getByTestId("nabla-thread-org");
    await expect.element(badge).toHaveTextContent("Acme Engineering · web-app");
    expect(badge.element().closest('[aria-label="Thread breadcrumb"]')).not.toBeNull();
    // The thread left the personal list for the region; the bar counts the teammate's run.
    await expect.element(page.getByRole("img", { name: "1 running" })).toBeVisible();
    const fontSize = (element: Element | null) =>
      element ? getComputedStyle(element).fontSize : "none";
    const threadHeaderSize = fontSize(document.querySelector("[data-chat-header] nav ol"));
    expect(threadHeaderSize).toBe("14px");

    await router.navigate({ to: "/nabla/team/$sessionId", params: { sessionId: "sess-1" } });
    const session = page.getByTestId("team-view");
    await expect.element(session).toHaveTextContent("Nabla's session sess-1");
    expect(session.element().closest('[data-nabla-view="team"]')).not.toBeNull();
    expect(document.querySelector("iframe")).toBeNull();
    await expect
      .element(page.getByRole("heading", { name: "Fix the login redirect", level: 1 }))
      .toBeVisible();
    await expect.element(page.getByText("Mina Kim · Claude Code")).toBeVisible();
    // 데스크톱 팀 세션 제목은 스레드 제목과 같은 크기와 굵기를 쓴다.
    expect(fontSize(document.querySelector("[data-nabla-team-header] nav ol"))).toBe(
      threadHeaderSize,
    );
    expect(
      getComputedStyle(page.getByRole("heading", { name: "Fix the login redirect" }).element())
        .fontWeight,
    ).toBe("300");

    // A session Nabla does not list is shown by no one.
    await router.navigate({ to: "/nabla/team/$sessionId", params: { sessionId: "sess-gone" } });
    await expect.element(page.getByText("This session isn't available here")).toBeVisible();
    expect(document.querySelector('[data-testid="team-view"]')).toBeNull();

    // Organizations gone on Nabla's side: the badge and the session go with them.
    fromNabla({ ...ORGS, organizations: [], threads: [], sessions: [] });
    await router.navigate({ to: "/nabla/team/$sessionId", params: { sessionId: "sess-1" } });
    await expect.element(page.getByText("This session isn't available here")).toBeVisible();
    await router.navigate({ href: THREAD_PATH });
    await expect.element(page.getByText(THREAD_ANSWER)).toBeVisible();
    await expect.element(page.getByTestId("nabla-thread-org")).not.toBeInTheDocument();
    await expect.element(page.getByTestId("nabla-org-bar")).not.toBeInTheDocument();
  });

  it("opens a project's channel as a conversation of its own", async () => {
    using stack = new DisposableStack();
    setup(stack);
    await page.viewport(1600, 1000);
    const router = await appRouter("/nabla/channel/web");
    const views = { inbox: () => null, tasks: () => null, team: null };
    setNablaHost(
      makeTestNablaHost({
        views: {
          ...views,
          channel: ({ channelId }) => <p>{`Nabla's channel ${channelId}`}</p>,
          channelHead: ({ channelId }) => <button type="button">{`People in ${channelId}`}</button>,
        },
      }),
    );
    setNablaEmbedded(true);
    setNablaChannels([
      { id: "web", name: "web-app", organization: null, unread: true },
      { id: "docs", name: "docs", organization: null, unread: false },
    ]);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByText("Nabla's channel web")).toBeVisible();
    await expect.element(page.getByRole("heading", { name: "web-app", level: 1 })).toBeVisible();
    const people = page.getByRole("button", { name: "People in web" });
    await expect.element(people).toBeVisible();
    expect(people.element().closest("header")?.querySelector("h1")?.textContent).toBe("web-app");
    const row = page.getByRole("button", { name: /^web-app/ });
    await expect.element(row).toHaveAttribute("aria-current", "page");

    await page.getByRole("button", { name: /^docs/ }).click();
    await expect.element(page.getByText("Nabla's channel docs")).toBeVisible();
    await expect.element(row).not.toHaveAttribute("aria-current");

    // Without Nabla's team layer the address says so instead of an empty page.
    setNablaHost(makeTestNablaHost({ views }));
    await router.navigate({ to: "/nabla/channel/$channelId", params: { channelId: "web" } });
    await expect.element(page.getByText("This channel isn't available here")).toBeVisible();
  });
});

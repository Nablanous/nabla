import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { ProjectId, WS_METHODS } from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import * as Stream from "effect/Stream";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
import { openCommandPalette } from "~/commandPaletteBus";
// The thread and draft routes load ChatView lazily; importing it here keeps its first transform out of test timeouts.
import "~/components/ChatView";
import { DraftId, useComposerDraftStore } from "~/composerDraftStore";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { useRightPanelStore } from "~/rightPanelStore";
import { getRouter } from "~/router";
import { appAtomRegistry } from "~/rpc/atomRegistry";
import {
  CODEX_PROVIDER,
  ENVIRONMENT_ID,
  PROJECT_ID,
  answerRpc,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
} from "../../test/fakeEnvironment";
import { act, render } from "../../test/render";
import { nablaAgentsAtom } from "./nablaAgents";
import { setNablaEmbedded } from "./nablaEmbedded";
import { createNablaProjectCreatedHandler } from "./nablaProjectCreated";
import { setNablaProjectSources } from "./nablaProjectSources";
import { resetNablaThreadDetailsStore } from "./nablaThreadDetails";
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

const SIDEBAR_OPEN_STORAGE_KEY = "chat_thread_sidebar_open";
const THREAD_A = threadWithHistory("thread-de3-alpha", 1);
const THREAD_B = threadWithHistory("thread-de3-beta", 1);
const THREAD_A_PATH = `/${ENVIRONMENT_ID}/${THREAD_A.id}`;
const THREAD_B_PATH = `/${ENVIRONMENT_ID}/${THREAD_B.id}`;
const THREAD_A_ANSWER = "Answer 0 for thread-de3-alpha.";
const THREAD_B_ANSWER = "Answer 0 for thread-de3-beta.";
const PROJECT_OTHER_ID = ProjectId.make("project-other");
const PROJECT_NO_AGENTS_ID = ProjectId.make("project-no-agents");

function installDe3Environment(fixtures: Parameters<typeof installFakeEnvironment>[0]): Disposable {
  return installFakeEnvironment(fixtures, {
    providers: [CODEX_PROVIDER],
    extraProjects: [
      { id: PROJECT_OTHER_ID, title: "other" },
      { id: PROJECT_NO_AGENTS_ID, title: "no-agents" },
    ],
    settings: {
      projectSettingsOverrides: {
        [PROJECT_NO_AGENTS_ID]: { providerInstances: { codex: { enabled: false } } },
      },
    },
  });
}

function setup(stack: DisposableStack, { insideNabla }: { readonly insideNabla: boolean }) {
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  stack.defer(() => localStorage.removeItem(SIDEBAR_OPEN_STORAGE_KEY));
  useRightPanelStore.setState({ byThreadKey: {}, threadPanelVisibilityByThreadKey: {} });
  resetNablaThreadDetailsStore();
  const host = makeTestNablaHost();
  const reset = () => {
    setNablaViews(null);
    setNablaHost(null);
    setNablaEmbedded(false);
    setNablaProjectSources(null);
    resetNablaThreadDetailsStore();
    useRightPanelStore.setState({ byThreadKey: {}, threadPanelVisibilityByThreadKey: {} });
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

describe("DE3 chat chrome inside and outside Nabla", () => {
  it.each([false, true])(
    "inside Nabla %s: draft empty state anchors composer to bottom and suppresses mid-screen hero",
    async (insideNabla) => {
      using stack = new DisposableStack();
      const shell = setup(stack, { insideNabla });
      stack.use(installDe3Environment([]));
      await page.viewport(1600, 1000);

      const draftId = DraftId.make(`draft-de3-${insideNabla ? "embedded" : "standalone"}`);
      useComposerDraftStore
        .getState()
        .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
      stack.defer(() => useComposerDraftStore.getState().clearDraftThread(draftId));

      const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
      await router.load();
      await using _app = await render(<AppRoot router={router} />, { router: false });

      await expect.element(page.getByTestId("composer-editor")).toBeVisible();
      // The shell snapshot has arrived once the sidebar lists the project.
      await expect.element(page.getByText("render", { exact: true }).first()).toBeVisible();
      await vi.waitFor(() =>
        expect(document.querySelector<HTMLElement>("[data-draft-project-trigger]")).not.toBeNull(),
      );
      const trigger = document.querySelector<HTMLElement>("[data-draft-project-trigger]");
      expect(trigger).not.toBeNull();
      const composerHost = document.querySelector<HTMLElement>("[data-slot='composer-host']");
      expect(composerHost).not.toBeNull();
      const composerRect = composerHost!.getBoundingClientRect();

      if (insideNabla) {
        // Calm bottom-anchored composer with no duplicate project pill above it; project switching lives in the top Chat header.
        expect(composerRect.bottom).toBeGreaterThan(800);
        expect(document.querySelector("h1")).toBeNull();
        expect(document.querySelector("[data-nabla-draft-context]")).toBeNull();
        expect(document.querySelector("[data-chat-header]")?.contains(trigger!)).toBe(true);
        await expect.element(page.getByText("or start without a project")).not.toBeInTheDocument();
        await expect
          .element(page.getByText("Send a message to start the conversation."))
          .not.toBeInTheDocument();
        expect(document.querySelector('[data-thread-details-panel="inline"]')).toBeNull();
        expect(document.querySelector("[data-nabla-context-trigger]")).toBeNull();

        // The project pill opens the palette's picker: the projects, then the engine's own Sources
        // above the palette's key hints, and a pick moves this draft with its text (D697).
        await userEvent.click(page.getByTestId("composer-editor"));
        await userEvent.keyboard("Check the build");
        await userEvent.click(page.elementLocator(trigger!));
        await expect.element(page.getByRole("option", { name: /^other/ })).toBeVisible();
        await expect.element(page.getByRole("option", { name: /^Local folder/ })).toBeVisible();
        await expect.element(page.getByRole("option", { name: /^Git URL/ })).toBeVisible();
        // GitHub follows what Nabla says (the host's `projectSources`), not the engine scan.
        await expect
          .element(page.getByRole("option", { name: /^GitHub repository/ }))
          .toBeVisible();
        await act(() => setNablaProjectSources({ githubReady: false }));
        await expect
          .element(page.getByRole("option", { name: /^GitHub repository/ }))
          .not.toBeInTheDocument();
        await expect.element(page.getByRole("button", { name: "Setup Required" })).toBeVisible();
        await act(() => setNablaProjectSources({ githubReady: true }));
        await expect
          .element(page.getByRole("option", { name: /^GitHub repository/ }))
          .toBeVisible();
        await expect
          .element(page.getByRole("option", { name: /Create project/ }))
          .not.toBeInTheDocument();
        await expect.element(page.getByText("Navigate", { exact: true })).toBeVisible();
        await userEvent.click(page.getByRole("option", { name: /^other/ }));
        await vi.waitFor(() =>
          expect(useComposerDraftStore.getState().getDraftSession(draftId)?.projectId).toBe(
            PROJECT_OTHER_ID,
          ),
        );
        expect(useComposerDraftStore.getState().getComposerDraft(draftId)?.prompt).toContain(
          "Check the build",
        );
        expect(
          document.querySelector<HTMLElement>("[data-draft-project-trigger]")?.textContent,
        ).toBe("other");
        expect(shell.opened()).toEqual([]);

        // A Source opens Nabla's Create project on it (Nabla stays the one registry), and the
        // project Nabla says it made takes this draft, text included.
        await userEvent.click(
          page.elementLocator(document.querySelector<HTMLElement>("[data-draft-project-trigger]")!),
        );
        await expect.element(page.getByText("Projects", { exact: true })).toBeVisible();
        await userEvent.click(page.getByRole("option", { name: /^Local folder/ }));
        const openedMessages = shell.opened();
        expect(openedMessages).toEqual([
          {
            place: "workspace",
            action: "create-project",
            source: "local",
            requestId: expect.stringMatching(/^project-add-\d+$/),
          },
        ]);
        const firstOpened = openedMessages[0] as { requestId?: string } | undefined;
        const requestId = firstOpened?.requestId;
        await expect.element(page.getByTestId("command-palette")).not.toBeInTheDocument();
        createNablaProjectCreatedHandler(router)({
          projectId: PROJECT_NO_AGENTS_ID,
          workspaceRoot: null,
          ...(requestId ? { requestId } : {}),
        });
        await vi.waitFor(() =>
          expect(useComposerDraftStore.getState().getDraftSession(draftId)?.projectId).toBe(
            PROJECT_NO_AGENTS_ID,
          ),
        );
        expect(useComposerDraftStore.getState().getComposerDraft(draftId)?.prompt).toContain(
          "Check the build",
        );

        // A palette opened any other way keeps the engine's New thread in: a new draft there.
        await act(() => openCommandPalette({ open: "new-thread-in" }));
        await expect.element(page.getByText("New thread in…", { exact: true })).toBeVisible();
        await userEvent.click(page.getByRole("option", { name: /^other/ }));
        await vi.waitFor(() => expect(window.location.pathname).not.toBe(`/draft/${draftId}`));
        expect(useComposerDraftStore.getState().getDraftSession(draftId)?.projectId).toBe(
          PROJECT_NO_AGENTS_ID,
        );
      } else {
        // Standalone keeps the mid-screen hero headline and open inline details card.
        expect(composerRect.bottom).toBeLessThan(750);
        await expect.element(page.getByRole("heading", { level: 1 })).toBeVisible();
        expect(document.querySelector("[data-nabla-draft-context]")).toBeNull();
        await expect
          .element(
            page.elementLocator(document.querySelector('[data-thread-details-panel="inline"]')!),
          )
          .toBeVisible();
      }
    },
  );

  it.each([false, true])(
    "inside Nabla %s: fresh-install draft with zero ready providers says once where agents are connected",
    async (insideNabla) => {
      using stack = new DisposableStack();
      const shell = setup(stack, { insideNabla });
      stack.use(installDe3Environment([]));
      // The hint waits until Nabla has said which agents it has: here, none. The list outlives
      // the previous case, so it is asked for again.
      stack.use(
        answerRpc(WS_METHODS.nablaSubscribeAgents, () =>
          Stream.concat(Stream.make({ revision: "1", agents: [], installed: [] }), Stream.never),
        ),
      );
      appAtomRegistry.refresh(nablaAgentsAtom(ENVIRONMENT_ID));
      await page.viewport(1600, 1000);

      const draftId = DraftId.make(`draft-de3-empty-${insideNabla ? "embedded" : "standalone"}`);
      useComposerDraftStore
        .getState()
        .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_NO_AGENTS_ID), draftId);
      stack.defer(() => useComposerDraftStore.getState().clearDraftThread(draftId));

      const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
      await router.load();
      await using _app = await render(<AppRoot router={router} />, { router: false });
      await expect.element(page.getByTestId("composer-editor")).toBeVisible();
      await expect.element(page.getByText("no-agents", { exact: true }).first()).toBeVisible();

      if (insideNabla) {
        const sentence = page.getByText("Connect an agent in Agent Hub to send a message");
        await expect.element(sentence).toBeVisible();
        expect(sentence.elements()).toHaveLength(1);
        expect(document.querySelector("h1")).toBeNull();
        const openButton = page.getByRole("button", { name: "Connect a provider" });
        expect(openButton.elements()).toHaveLength(1);
        const editor = page.getByTestId("composer-editor");
        await userEvent.click(editor);
        await userEvent.keyboard("First question{Enter}");
        await expect.element(openButton).toHaveFocus();
        await expect.element(editor).toHaveTextContent("First question");
        expect(shell.opened()).toEqual([]);
        await userEvent.click(openButton);
        expect(shell.opened()).toEqual([{ place: "agents", providers: true }]);
      } else {
        await expect.element(page.getByRole("heading", { level: 1 })).toBeVisible();
      }
    },
  );

  it.each([false, true])(
    "inside Nabla %s: ThreadDetailsCard defaults collapsed, remembers session toggles, and does not pollute standalone store",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setup(stack, { insideNabla });
      stack.use(installDe3Environment([THREAD_A, THREAD_B]));
      await page.viewport(1600, 1000);

      const router = getRouter(createMemoryHistory({ initialEntries: [THREAD_A_PATH] }));
      await router.load();
      await using _app = await render(<AppRoot router={router} />, { router: false });
      await expect.element(page.getByText(THREAD_A_ANSWER)).toBeVisible();

      const toggleButton = page.getByRole("button", { name: "Toggle thread details panel" });
      if (insideNabla) {
        await expect.element(toggleButton).toHaveAttribute("aria-pressed", "false");
        expect(document.querySelector('[data-thread-details-panel="inline"]')).toBeNull();

        // Explicit toggle opens inline details card on Thread A.
        await userEvent.click(toggleButton);
        await expect.element(toggleButton).toHaveAttribute("aria-pressed", "true");
        await vi.waitFor(() =>
          expect(document.querySelector('[data-thread-details-panel="inline"]')).not.toBeNull(),
        );
        // Inside Nabla, ChatCanvas offsets --chat-banner-inset-end past the open floating details card.
        const nablaCanvas = document.querySelector<HTMLElement>("[data-chat-canvas]")!;
        await vi.waitFor(() => {
          const bannerInset = Number.parseFloat(
            nablaCanvas.style.getPropertyValue("--chat-banner-inset-end"),
          );
          const laneInset = Number.parseFloat(
            nablaCanvas.style.getPropertyValue("--chat-lane-inset-end"),
          );
          expect(bannerInset).toBeGreaterThan(laneInset);
        });

        // Opening Thread B defaults collapsed.
        await router.navigate({ to: THREAD_B_PATH });
        await expect.element(page.getByText(THREAD_B_ANSWER)).toBeVisible();
        await expect.element(toggleButton).toHaveAttribute("aria-pressed", "false");
        expect(document.querySelector('[data-thread-details-panel="inline"]')).toBeNull();

        // Returning to Thread A remembers explicit open state for the session.
        await router.navigate({ to: THREAD_A_PATH });
        await expect.element(page.getByText(THREAD_A_ANSWER)).toBeVisible();
        await expect.element(toggleButton).toHaveAttribute("aria-pressed", "true");
        await vi.waitFor(() =>
          expect(document.querySelector('[data-thread-details-panel="inline"]')).not.toBeNull(),
        );

        // Standalone right-panel persistence was never written by Nabla's default-collapsed state.
        expect(useRightPanelStore.getState().threadPanelVisibilityByThreadKey).toEqual({});
      } else {
        // Standalone defaults inline details card OPEN and leaves banner lane width untouched.
        await expect.element(toggleButton).toHaveAttribute("aria-pressed", "true");
        await vi.waitFor(() =>
          expect(document.querySelector('[data-thread-details-panel="inline"]')).not.toBeNull(),
        );
        const standaloneCanvas = document.querySelector<HTMLElement>("[data-chat-canvas]")!;
        expect(standaloneCanvas.style.getPropertyValue("--chat-banner-inset-end")).toBe("");
      }
    },
  );

  it.each([false, true])(
    "inside Nabla %s: ChatHeader keeps a 52px bar without a line, calm breadcrumb without favicon badge, and context trigger",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setup(stack, { insideNabla });
      stack.use(installDe3Environment([THREAD_A]));
      await page.viewport(1600, 1000);

      const router = getRouter(createMemoryHistory({ initialEntries: [THREAD_A_PATH] }));
      await router.load();
      await using _app = await render(<AppRoot router={router} />, { router: false });
      await expect.element(page.getByText(THREAD_A_ANSWER)).toBeVisible();

      const header = document.querySelector<HTMLElement>("[data-chat-header]");
      expect(header).not.toBeNull();
      expect(Math.round(header!.getBoundingClientRect().height)).toBe(52);
      expect(getComputedStyle(header!).borderBottomWidth).toBe("0px");

      const projectButton = page.getByRole("button", { name: "New thread in render" }).element();
      const contextTrigger = document.querySelector<HTMLElement>("[data-nabla-context-trigger]");

      if (insideNabla) {
        // No pastel square project monogram badge beside the project name in the header breadcrumb.
        expect(projectButton.children.length).toBe(1);
        expect(projectButton.textContent).toBe("render");

        // Context/limits trigger toggles the details panel open and closed in inline mode.
        expect(contextTrigger).not.toBeNull();
        expect(contextTrigger!.getAttribute("aria-pressed")).toBe("false");
        await userEvent.click(page.elementLocator(contextTrigger!));
        await vi.waitFor(() =>
          expect(document.querySelector('[data-thread-details-panel="inline"]')).not.toBeNull(),
        );
        expect(contextTrigger!.getAttribute("aria-pressed")).toBe("true");
        await userEvent.click(page.elementLocator(contextTrigger!));
        await vi.waitFor(() =>
          expect(document.querySelector('[data-thread-details-panel="inline"]')).toBeNull(),
        );
        expect(contextTrigger!.getAttribute("aria-pressed")).toBe("false");

        // Narrow viewport switches details card to popover mode; context trigger still toggles cleanly.
        await page.viewport(800, 800);
        await userEvent.click(page.elementLocator(contextTrigger!));
        await vi.waitFor(() =>
          expect(document.querySelector('[data-thread-details-panel="popover"]')).not.toBeNull(),
        );
        await userEvent.click(page.elementLocator(contextTrigger!));
        await vi.waitFor(() =>
          expect(document.querySelector('[data-thread-details-panel="popover"]')).toBeNull(),
        );
      } else {
        // Standalone keeps the ProjectFavicon element alongside the project name.
        expect(projectButton.children.length).toBe(2);
        expect(contextTrigger).toBeNull();
      }
    },
  );
});

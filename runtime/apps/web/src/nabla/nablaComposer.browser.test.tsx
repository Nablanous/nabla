import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import {
  EnvironmentId,
  MessageId,
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  RunId,
  ThreadId,
  WS_METHODS,
  type NablaEngineAgent,
  type OrchestrationV2Run,
  type ProviderOptionSelection,
  type ServerProviderModel,
  type VcsStatusStreamEvent,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import { createModelCapabilities } from "@nabla-engine/shared/model";
import type * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Stream from "effect/Stream";
import { useState } from "react";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The thread/draft routes load ChatView lazily; importing it keeps its transform out of timeouts.
import "~/components/ChatView";
import type { EnvironmentOption } from "~/components/BranchToolbar.logic";
import { ComposerEffortColumn } from "~/components/chat/ComposerModelEffort";
import { ComposerPrimaryActions } from "~/components/chat/ComposerPrimaryActions";
import { DraftId, useComposerDraftStore } from "~/composerDraftStore";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import { appAtomRegistry, AppAtomRegistryProvider } from "~/rpc/atomRegistry";
import { serverEnvironment } from "~/state/server";
import { environmentShell } from "~/state/shell";
import { vcsEnvironment } from "~/state/vcs";
import {
  CLAUDE_PROVIDER,
  CODEX_PROVIDER,
  ENVIRONMENT_ID,
  PROJECT_ID,
  answerRpc,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
  type FakeThread,
} from "../../test/fakeEnvironment";
import { act, fakeTimers, render } from "../../test/render";
import { nablaAgentsAtom } from "./nablaAgents";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaViews } from "./nablaViews";
import { setNablaHost } from "./native/host";
import { makeTestNablaHost, paintTheme } from "../../test/nablaHost";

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

/** Other computers that hold the chat's project, for the case that sets them. */
const otherComputers = vi.hoisted(() => ({ list: [] as EnvironmentOption[] }));
vi.mock(import("~/hooks/useLogicalProjectEnvironments"), async (original) => {
  const { useLogicalProjectEnvironments } = await original();
  return {
    useLogicalProjectEnvironments: (...input) => {
      const own = useLogicalProjectEnvironments(...input);
      return otherComputers.list.length === 0 ? own : [...own, ...otherComputers.list];
    },
  };
});

const EFFORT_CAPABILITIES = createModelCapabilities({
  optionDescriptors: [
    { type: "boolean", id: "fastMode", label: "Fast mode" },
    {
      type: "select",
      id: "effort",
      label: "Effort",
      options: [
        { id: "low", label: "Low" },
        { id: "medium", label: "Medium", isDefault: true },
        { id: "high", label: "High" },
      ],
    },
  ],
});

const CLAUDE_WITH_EFFORT = {
  ...CLAUDE_PROVIDER,
  models: CLAUDE_PROVIDER.models.map((model) => ({ ...model, capabilities: EFFORT_CAPABILITIES })),
};

const CODEX_WITH_EFFORT = {
  ...CODEX_PROVIDER,
  models: CODEX_PROVIDER.models.map((model) => ({ ...model, capabilities: EFFORT_CAPABILITIES })),
};

const REVIEWER: NablaEngineAgent = {
  agentId: "code_reviewer",
  instanceId: NablaInstanceId.make("nabla-code_reviewer"),
  name: "Code reviewer",
  description: "Reviews diffs for correctness",
  accentColor: null,
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-opus-4-6",
  allowedModels: [],
  effort: null,
  runtimeModeCeiling: "approval-required",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 1,
  refusal: null,
};

// O14: Del runs on a fixed OpenRouter Luna model through the Codex relay, with no overrides.
const DEL: NablaEngineAgent = {
  agentId: "del",
  instanceId: NablaInstanceId.make("nabla-del"),
  name: "Del",
  description: "Design assistant",
  accentColor: null,
  baseDriver: "codex",
  homePath: null,
  model: "openrouter-luna",
  modelLabel: "Luna (OpenRouter)",
  allowedModels: ["openrouter-luna"],
  effort: null,
  runtimeModeCeiling: null,
  delegatable: false,
  enabled: true,
  builtIn: true,
  revision: 1,
  refusal: null,
};

const REVIEWER_PROVIDER = {
  ...CLAUDE_WITH_EFFORT,
  instanceId: REVIEWER.instanceId,
  displayName: REVIEWER.name,
};

const DEL_PROVIDER = {
  ...CODEX_WITH_EFFORT,
  instanceId: DEL.instanceId,
  displayName: DEL.name,
  driver: ProviderDriverKind.make("codex"),
  models: [
    {
      slug: "openrouter-luna",
      name: "Luna (OpenRouter)",
      isCustom: false,
      isDefault: true,
      capabilities: EFFORT_CAPABILITIES,
    },
  ],
};

const PROJECT_ROOT = "/workspace/render";
const OPEN_PR_TITLE = "Tidy the composer strip";

const MAIN_WITH_OPEN_PR: VcsStatusStreamEvent = {
  _tag: "snapshot",
  local: {
    isRepo: true,
    hasPrimaryRemote: true,
    isDefaultRef: false,
    refName: "main",
    hasWorkingTreeChanges: false,
    workingTree: { files: [], insertions: 0, deletions: 0 },
  },
  remote: {
    hasUpstream: true,
    aheadCount: 0,
    behindCount: 0,
    pr: {
      number: 1,
      title: OPEN_PR_TITLE,
      url: "https://github.com/acme/render/pull/1",
      baseRef: "dev",
      headRef: "main",
      state: "open",
    },
  },
};

function setupNabla(stack: DisposableStack, { insideNabla }: { readonly insideNabla: boolean }) {
  const previousDrafts = useComposerDraftStore.getState();
  useComposerDraftStore.setState({
    stickyActiveProvider: null,
    stickyModelSelectionByProvider: {},
    stickyOptionsByModelByProvider: {},
  });
  useComposerDraftStore.persist.clearStorage();
  stack.defer(() => {
    useComposerDraftStore.setState(previousDrafts, true);
    useComposerDraftStore.persist.clearStorage();
  });

  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  const wasDark = document.documentElement.classList.contains("dark");
  stack.defer(() => paintTheme(wasDark ? "dark" : "light"));
  paintTheme("light");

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

async function setViewport(width: number, height: number) {
  const previous = { width: window.innerWidth, height: window.innerHeight };
  await page.viewport(width, height);
  return {
    [Symbol.asyncDispose]: () => page.viewport(previous.width, previous.height),
  };
}

function editorPlaceholder(): string | null {
  return (
    document.querySelector('[data-testid="composer-editor"]')?.getAttribute("aria-placeholder") ??
    null
  );
}

function refreshFakeServerConfig() {
  appAtomRegistry.refresh(
    serverEnvironment.configProjection({ environmentId: ENVIRONMENT_ID, input: {} }),
  );
}

/** The agent list outlives the previous case, so it is asked for again. */
function listNablaAgents(stack: DisposableStack, agents: ReadonlyArray<NablaEngineAgent>) {
  stack.use(
    answerRpc(WS_METHODS.nablaSubscribeAgents, () =>
      Stream.concat(Stream.make({ revision: "1", agents }), Stream.never),
    ),
  );
  appAtomRegistry.refresh(nablaAgentsAtom(ENVIRONMENT_ID));
}

describe("DE5: Nabla composer card, unified toolbar, docked queue, 28px Send/Stop and labeled picker", () => {
  it.each([false, true])(
    "inside Nabla %s: .composer-lift card, Message <Agent> placeholder, O14 Del and O10/N6 unconfigured placeholder",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setupNabla(stack, { insideNabla });
      await using _viewport = await setViewport(1280, 800);

      stack.use(
        installFakeEnvironment([], {
          providers: [CODEX_WITH_EFFORT, CLAUDE_WITH_EFFORT, REVIEWER_PROVIDER, DEL_PROVIDER],
          capabilities: { fileAttachments: { maxUploadBytes: 10_000_000 } },
          settings: {
            providerInstances: {
              [REVIEWER.instanceId]: {
                driver: "claudeAgent",
                displayName: REVIEWER.name,
                enabled: true,
              },
              [DEL.instanceId]: {
                driver: "codex",
                displayName: DEL.name,
                enabled: true,
              },
            },
          },
        }),
      );
      refreshFakeServerConfig();
      listNablaAgents(stack, [DEL, REVIEWER]);

      const draftId = DraftId.make(`draft-de5-placeholder-${String(insideNabla)}`);
      useComposerDraftStore
        .getState()
        .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
      const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
      await router.load();
      await using _app = await render(<AppRoot router={router} />, { router: false });

      await expect.element(page.getByText("render", { exact: true }).first()).toBeVisible();
      await vi.waitFor(() =>
        expect(document.querySelector("[data-chat-provider-model-picker-label]")?.textContent).toBe(
          "Opus 4.6",
        ),
      );

      const host = document.querySelector<HTMLElement>('[data-slot="composer-host"]');
      expect(host).not.toBeNull();
      // The card offers a file and the microphone, in Nabla as outside it (D840).
      const inCard = page.elementLocator(host!);
      await expect.element(inCard.getByRole("button", { name: "Attach files" })).toBeVisible();
      await expect.element(inCard.getByRole("button", { name: "Start voice input" })).toBeVisible();
      if (insideNabla) {
        expect(host?.dataset.nablaComposerLift).toBe("true");
        expect(getComputedStyle(host!).borderRadius).toBe("12px");
        expect(editorPlaceholder()).toBe("Message Claude Code");

        // Focusing the editor activates Nabla's blue outer focus glow.
        await userEvent.click(page.getByTestId("composer-editor"));
        await vi.waitFor(() => expect(getComputedStyle(host!).boxShadow).toContain("3px"));

        // Switch to Codex -> Message Codex.
        await page.getByRole("button", { name: /^Claude Opus 4\.6/ }).click();
        await page.getByRole("button", { name: "Codex", exact: true }).click();
        await page.getByRole("option", { name: /^GPT-5\.5/ }).click();
        await userEvent.keyboard("{Escape}");
        await vi.waitFor(() => expect(editorPlaceholder()).toBe("Message Codex"));

        // Switch to specialized agent Code reviewer -> Message Code reviewer.
        await page.getByRole("button", { name: /^GPT-5\.5/ }).click();
        await page.getByRole("button", { name: "Agents" }).click();
        await page.getByRole("option", { name: /^Code reviewer/ }).click();
        await userEvent.keyboard("{Escape}");
        await vi.waitFor(() => expect(editorPlaceholder()).toBe("Message Code reviewer"));
        await expect
          .element(page.getByText("Message Code reviewer", { exact: true }))
          .toBeVisible();

        // Switch to Del -> Message Del, no effort suffix on trigger (O14).
        await page.getByRole("button", { name: /^Code reviewer/ }).click();
        await page.getByRole("button", { name: "Agents" }).click();
        await page.getByRole("option", { name: /^Del/ }).click();
        await userEvent.keyboard("{Escape}");
        await vi.waitFor(() => expect(editorPlaceholder()).toBe("Message Del"));
        const delTrigger = document.querySelector("[data-chat-provider-model-picker]");
        expect(delTrigger?.textContent?.trim()).toBe("Del");
      } else {
        expect(host?.dataset.nablaComposerLift).toBeUndefined();
        expect(editorPlaceholder()).toBe("Ask anything. @ files, $ skills, / commands");
      }
    },
  );

  it("offers a first prompt, fills without sending, and dismisses it for this draft", async () => {
    using stack = new DisposableStack();
    setupNabla(stack, { insideNabla: true });
    await using _viewport = await setViewport(1280, 800);
    stack.use(installFakeEnvironment([], { providers: [CLAUDE_WITH_EFFORT] }));
    refreshFakeServerConfig();
    const draftId = DraftId.make("draft-first-prompt");
    useComposerDraftStore
      .getState()
      .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
    const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
    await router.load();
    // AppRoot owns the router.
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const editor = page.getByTestId("composer-editor");
    const first = "Make an agent that reviews my code";
    const hint = page.getByText(first, { exact: true });
    const accept = page.getByRole("button", { name: "Use suggestion" });
    await expect.element(editor).toHaveAttribute("aria-placeholder", "Message Claude Code");
    await expect.element(hint).toBeVisible();
    await expect.element(hint).toHaveAttribute("aria-hidden", "true");
    await expect.element(accept).toHaveTextContent("⇥ Tab");
    await editor.click();
    await userEvent.keyboard("x");
    await expect.element(accept).not.toBeInTheDocument();
    {
      using _timers = fakeTimers();
      await userEvent.keyboard("{Backspace}");
      await expect.element(accept).toBeVisible();
      await act(() => vi.advanceTimersByTime(5000));
    }
    const second = "Build a team that researches a topic and writes a report";
    await expect.element(page.getByText(second, { exact: true })).toBeVisible();
    await expect.element(editor).toHaveAttribute("aria-placeholder", "Message Claude Code");
    await editor.click();
    await userEvent.keyboard("{Tab}");
    await expect.element(editor).toHaveTextContent(second);
    await expect.element(accept).not.toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/draft/${draftId}`);
    await userEvent.keyboard("!");
    await expect.element(editor).toHaveTextContent(second + "!");

    // A device with no mouse or trackpad offers the same action by touch.
    const media = window.matchMedia.bind(window);
    using _pointer = vi
      .spyOn(window, "matchMedia")
      .mockImplementation((query) => media(query === "(any-pointer: fine)" ? "not all" : query));
    await page.viewport(390, 844);
    await userEvent.keyboard("{Control>}a{/Control}{Backspace}");
    await expect.element(accept).toHaveTextContent("Use");
    await accept.click();
    await expect.element(editor).toHaveTextContent(first);
    await expect.element(editor).toHaveFocus();
    await userEvent.keyboard("{Control>}a{/Control}{Backspace}");
    await expect.element(accept).toBeVisible();
    await userEvent.keyboard("{Escape}");
    await expect.element(accept).not.toBeInTheDocument();
    await userEvent.keyboard("x{Backspace}");
    await expect.element(page.getByText("Message Claude Code", { exact: true })).toBeVisible();
  });

  it("preserves O10/N6 unconfigured placeholder when zero engines are connected inside Nabla", async () => {
    using stack = new DisposableStack();
    setupNabla(stack, { insideNabla: true });
    await using _viewport = await setViewport(1280, 800);

    stack.use(installFakeEnvironment([], { providers: [] }));
    refreshFakeServerConfig();
    // The hint waits until Nabla has said which agents it has: here, none.
    listNablaAgents(stack, []);
    const draftId = DraftId.make("draft-de5-unconfigured");
    useComposerDraftStore
      .getState()
      .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
    const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
    await router.load();
    await using _app = await render(<AppRoot router={router} />, { router: false });

    let composerButton: HTMLElement | null = null;
    await vi.waitFor(() => {
      composerButton = document.querySelector<HTMLElement>(
        '[data-chat-provider-unavailable="true"]',
      );
      expect(composerButton).not.toBeNull();
      expect(composerButton?.textContent).toContain("Connect a provider");
    });
    await expect.element(page.elementLocator(composerButton!)).toBeVisible();
    await vi.waitFor(() =>
      expect(editorPlaceholder()).toBe("Connect an agent in Agent Hub to send a message"),
    );
  });

  it.each([false, true])(
    "inside Nabla %s: where a draft starts is a row under the card, a started thread has none, and 390px clips nothing",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setupNabla(stack, { insideNabla });
      await using _viewport = await setViewport(1280, 800);

      const activeThread = threadWithHistory(`de5-active-${String(insideNabla)}`, 1);
      stack.use(
        installFakeEnvironment([activeThread], {
          providers: [CODEX_WITH_EFFORT, CLAUDE_WITH_EFFORT],
          capabilities: { fileAttachments: { maxUploadBytes: 10_000_000 } },
        }),
      );
      const gitStatus = vcsEnvironment.status({
        environmentId: ENVIRONMENT_ID,
        input: { cwd: PROJECT_ROOT },
      });
      stack.defer(() => appAtomRegistry.refresh(gitStatus));
      stack.use(
        answerRpc(WS_METHODS.subscribeVcsStatus, () =>
          Stream.concat(Stream.make(MAIN_WITH_OPEN_PR), Stream.never),
        ),
      );
      // Shell and git status atoms outlive the previous case; resubscribe them to these fixtures.
      refreshFakeServerConfig();
      appAtomRegistry.refresh(environmentShell.stateAtom(ENVIRONMENT_ID));
      appAtomRegistry.refresh(gitStatus);

      // 1. Draft thread check
      const draftId = DraftId.make(`draft-de5-toolbar-${String(insideNabla)}`);
      useComposerDraftStore
        .getState()
        .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
      const draftRouter = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
      await draftRouter.load();
      {
        await using _draftApp = await render(<AppRoot router={draftRouter} />, { router: false });
        await expect.element(page.getByText("render", { exact: true }).first()).toBeVisible();
        await vi.waitFor(() =>
          expect(document.querySelector("[data-chat-provider-model-picker]")).not.toBeNull(),
        );

        const host = document.querySelector<HTMLElement>('[data-slot="composer-host"]');
        const contextStrip = document.querySelector<HTMLElement>(
          '[data-slot="composer-context-strip"]',
        );
        expect(host).not.toBeNull();
        expect(contextStrip).not.toBeNull();
        // The folder and the branch are never in the card (D840).
        expect(host!.contains(contextStrip!)).toBe(false);
        const strip = page.elementLocator(contextStrip!);
        await expect.element(strip).toMatchTextContent("Current checkout");
        await expect.element(strip).toMatchTextContent("main");
        expect(host!.textContent).not.toContain("Current checkout");

        if (insideNabla) {
          // The strip names the computer; the card keeps the draft's one Permissions control.
          await expect.element(strip).toMatchTextContent("Render scenarios");
          const visiblePermButtons = Array.from(
            document.querySelectorAll<HTMLElement>('button[aria-label^="Permissions:"]'),
          ).filter((button) => getComputedStyle(button).display !== "none");
          expect(visiblePermButtons).toHaveLength(1);
          expect(host!.contains(visiblePermButtons[0]!)).toBe(true);

          // The strip has the card's width, so BranchToolbar's measuring leaves its labels shown.
          await vi.waitFor(() => {
            // A narrow card's own selector stays in the page, not laid out.
            const labels = [
              ...contextStrip!.querySelectorAll<HTMLElement>("[data-composer-label-motion]"),
            ].filter((label) => label.getClientRects().length > 0);
            expect(labels.length).toBeGreaterThan(0);
            expect(
              labels.filter(
                (label) => label.offsetWidth === 0 || getComputedStyle(label).opacity !== "1",
              ),
            ).toEqual([]);
          });

          // Narrow 390px viewport: stays expanded with zero horizontal overflow or clipping.
          await page.viewport(390, 800);
          await vi.waitFor(() => {
            const rect = host!.getBoundingClientRect();
            expect(rect.width).toBeGreaterThan(200);
            expect(host!.scrollWidth).toBeLessThanOrEqual(host!.clientWidth + 1);
          });
          const hostRect = host!.getBoundingClientRect();
          const sendBtn = document.querySelector<HTMLElement>('[data-nabla-composer-send="true"]');
          expect(sendBtn).not.toBeNull();
          expect(sendBtn!.getBoundingClientRect().right).toBeLessThanOrEqual(hostRect.right + 1);
          await page.viewport(1280, 800);
        }
      }

      // 2. Active thread check
      const threadRouter = getRouter(
        createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${activeThread.id}`] }),
      );
      await threadRouter.load();
      await using _threadApp = await render(<AppRoot router={threadRouter} />, { router: false });
      await expect.element(page.getByText(`Answer 0 for ${activeThread.id}.`)).toBeVisible();

      const host = document.querySelector<HTMLElement>('[data-slot="composer-host"]');
      expect(host).not.toBeNull();
      expect(document.querySelector('[data-slot="composer-context-strip"]')).toBeNull();
      expect(
        host!.querySelector(':is([aria-label^="Branch:"], [aria-label^="Folder:"])'),
      ).toBeNull();
      if (insideNabla) {
        // The header names the project and the thread panel lists the PR (D722).
        await page.elementLocator(document.querySelector("[data-nabla-context-trigger]")!).click();
        await expect.element(page.getByText(`#1: ${OPEN_PR_TITLE}`)).toBeVisible();
        expect(host!.querySelector('[aria-label^="PR #"]')).toBeNull();
        expect(
          host!.querySelector('button[aria-label^="Permissions:"]')?.getAttribute("aria-label"),
        ).toBe("Permissions: Full access");

        // 390px check on active thread: composer stays expanded and unclipped.
        await page.viewport(390, 800);
        await vi.waitFor(() => {
          expect(host!.scrollWidth).toBeLessThanOrEqual(host!.clientWidth + 1);
        });
        expect(document.querySelector('[data-chat-composer-mobile-collapsed="true"]')).toBeNull();
      }
    },
  );

  it("names the computer only while it can be picked: a started chat has nothing under its card", async () => {
    using stack = new DisposableStack();
    setupNabla(stack, { insideNabla: true });
    await using _viewport = await setViewport(1280, 800);

    const started = threadWithHistory("de5-on-two-computers", 1);
    stack.use(
      installFakeEnvironment([started], { providers: [CODEX_WITH_EFFORT, CLAUDE_WITH_EFFORT] }),
    );
    refreshFakeServerConfig();
    appAtomRegistry.refresh(environmentShell.stateAtom(ENVIRONMENT_ID));
    otherComputers.list = [
      {
        environmentId: EnvironmentId.make("laptop"),
        projectId: PROJECT_ID,
        label: "Laptop",
        isPrimary: false,
        machine: "laptop",
      },
    ];
    stack.defer(() => {
      otherComputers.list = [];
    });

    const draftId = DraftId.make("draft-de5-on-two-computers");
    useComposerDraftStore
      .getState()
      .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
    const draftRouter = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
    await draftRouter.load();
    {
      await using _draftApp = await render(<AppRoot router={draftRouter} />, { router: false });
      const pill = page.getByTestId("composer-host-pill");
      await expect.element(pill).toMatchTextContent("Render scenarios");
      await pill.click();
      await expect.element(page.getByTestId("composer-host-option-laptop")).toBeVisible();
      await userEvent.keyboard("{Escape}");
    }

    const router = getRouter(
      createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${started.id}`] }),
    );
    await router.load();
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByText(`Answer 0 for ${started.id}.`)).toBeVisible();

    const card = document.querySelector<HTMLElement>('[data-slot="composer-host"]')!;
    expect(document.querySelector('[data-testid="composer-host-pill"]')).toBeNull();
    // Only the page's own 20px margin is left below the card.
    await vi.waitFor(() =>
      expect(Math.round(window.innerHeight - card.getBoundingClientRect().bottom)).toBe(20),
    );
  });

  it.each([false, true])(
    "inside Nabla %s: QueuedRunsControl docks cleanly into the top band of .composer-lift",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setupNabla(stack, { insideNabla });
      await using _viewport = await setViewport(1280, 800);

      const base = threadWithHistory(`de5-queue-${String(insideNabla)}`, 1);
      const claudeInstanceId = ProviderInstanceId.make(CLAUDE_WITH_EFFORT.instanceId);
      const queuedRun: OrchestrationV2Run = {
        id: RunId.make(`de5-queued-run-${String(insideNabla)}`),
        threadId: base.id,
        ordinal: 2,
        providerInstanceId: claudeInstanceId,
        modelSelection: {
          instanceId: claudeInstanceId,
          model: "claude-opus-4-6",
        },
        providerThreadId: null,
        userMessageId: MessageId.make(`de5-queued-msg-${String(insideNabla)}`),
        rootNodeId: null,
        activeAttemptId: null,
        status: "queued",
        requestedAt: DateTime.makeUnsafe("2026-03-17T19:13:00.000Z"),
        startedAt: null,
        completedAt: null,
        checkpointId: null,
        contextHandoffId: null,
      };
      const threadWithQueue: FakeThread = {
        ...base,
        id: ThreadId.make(`de5-queue-${String(insideNabla)}`),
        runs: [...base.runs, queuedRun],
      };

      stack.use(
        installFakeEnvironment([threadWithQueue], {
          providers: [CODEX_WITH_EFFORT, CLAUDE_WITH_EFFORT],
        }),
      );
      refreshFakeServerConfig();
      const router = getRouter(
        createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${threadWithQueue.id}`] }),
      );
      await router.load();
      await using _app = await render(<AppRoot router={router} />, { router: false });

      await expect.element(page.getByText("Queued message", { exact: true })).toBeVisible();
      const queueSection = document.querySelector<HTMLElement>('[data-thread-queue="true"]');
      const mainSurface = document.querySelector<HTMLElement>(
        '[data-chat-composer-main-surface="true"]',
      );
      expect(queueSection).not.toBeNull();
      expect(mainSurface).not.toBeNull();
      if (insideNabla) {
        expect(queueSection?.dataset.nablaQueuedBand).toBe("true");
        expect(mainSurface!.contains(queueSection!)).toBe(true);
      } else {
        expect(queueSection?.dataset.nablaQueuedBand).toBeUndefined();
        expect(mainSurface!.contains(queueSection!)).toBe(false);
      }
    },
  );

  it.each([false, true])(
    "inside Nabla %s: 28px circular Send (inverted white in dark) and calm soft-red Stop",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setupNabla(stack, { insideNabla });
      await using _viewport = await setViewport(1280, 800);

      const baseProps = {
        compact: false,
        canOperateThread: true,
        pendingAction: null,
        isSendBusy: false,
        sendDisabledReason: null,
        isEnvironmentUnavailable: false,
        isPreparingWorktree: false,
        onPreviousPendingQuestion: () => {},
        onInterrupt: () => {},
      };

      // 1. Send button (light and dark)
      {
        await using screen = await render(
          <AppAtomRegistryProvider>
            <ComposerPrimaryActions
              {...baseProps}
              isRunning={false}
              canInterrupt={false}
              hasSendableContent
            />
          </AppAtomRegistryProvider>,
          { router: false },
        );
        const sendButton = screen
          .getByRole("button", { name: "Submit message" })
          .element() as HTMLButtonElement;
        const rect = sendButton.getBoundingClientRect();

        if (insideNabla) {
          expect(Math.round(rect.width)).toBe(28);
          expect(Math.round(rect.height)).toBe(28);
          // Nabla D742: send rests without a face, in the head ink; a wash appears only on hover.
          expect(getComputedStyle(sendButton).backgroundColor).toBe("rgba(0, 0, 0, 0)");
          expect(getComputedStyle(sendButton).color).toBe("rgb(0, 0, 0)");

          paintTheme("dark");
          await vi.waitFor(() => {
            expect(getComputedStyle(sendButton).backgroundColor).toBe("rgba(0, 0, 0, 0)");
            expect(getComputedStyle(sendButton).color).toBe("rgb(255, 255, 255)");
          });
          paintTheme("light");
        } else {
          expect(Math.round(rect.width)).toBe(32);
          expect(Math.round(rect.height)).toBe(32);
          expect(sendButton.dataset.nablaComposerSend).toBeUndefined();
        }
      }

      // 2. Stop button (light and dark)
      {
        await using screen = await render(
          <AppAtomRegistryProvider>
            <ComposerPrimaryActions
              {...baseProps}
              isRunning
              canInterrupt
              hasSendableContent={false}
            />
          </AppAtomRegistryProvider>,
          { router: false },
        );
        const stopButton = screen
          .getByRole("button", { name: "Stop generation" })
          .element() as HTMLButtonElement;
        const rect = stopButton.getBoundingClientRect();

        if (insideNabla) {
          expect(Math.round(rect.width)).toBe(28);
          expect(Math.round(rect.height)).toBe(28);
          // Destructive ink with no face at rest, NOT solid red with white ink.
          expect(getComputedStyle(stopButton).color).toBe("rgb(196, 38, 46)");
          expect(getComputedStyle(stopButton).backgroundColor).toBe("rgba(0, 0, 0, 0)");

          paintTheme("dark");
          await vi.waitFor(() => {
            expect(getComputedStyle(stopButton).color).toBe("rgb(229, 115, 111)");
          });
          paintTheme("light");
        } else {
          expect(Math.round(rect.width)).toBe(32);
          expect(Math.round(rect.height)).toBe(32);
          expect(getComputedStyle(stopButton).color).toBe("rgb(255, 255, 255)");
        }
      }
    },
  );

  it.each([false, true])(
    "inside Nabla %s: labeled Nabla picker sidebar, Manage agents link, and O14 Del lock",
    async (insideNabla) => {
      using stack = new DisposableStack();
      const shell = setupNabla(stack, { insideNabla });
      await using _viewport = await setViewport(1280, 800);

      stack.use(
        installFakeEnvironment([], {
          providers: [CODEX_WITH_EFFORT, CLAUDE_WITH_EFFORT, REVIEWER_PROVIDER, DEL_PROVIDER],
          settings: {
            providerInstances: {
              [REVIEWER.instanceId]: {
                driver: "claudeAgent",
                displayName: REVIEWER.name,
                enabled: true,
              },
              [DEL.instanceId]: {
                driver: "codex",
                displayName: DEL.name,
                enabled: true,
              },
            },
          },
        }),
      );
      refreshFakeServerConfig();
      listNablaAgents(stack, [DEL, REVIEWER]);

      const draftId = DraftId.make(`draft-de5-picker-${String(insideNabla)}`);
      useComposerDraftStore
        .getState()
        .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
      const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
      await router.load();
      await using _app = await render(<AppRoot router={router} />, { router: false });

      await expect.element(page.getByText("render", { exact: true }).first()).toBeVisible();
      await vi.waitFor(() =>
        expect(document.querySelector("[data-chat-provider-model-picker-label]")?.textContent).toBe(
          "Opus 4.6",
        ),
      );

      await page.getByRole("button", { name: /^Claude Opus 4\.6/ }).click();
      const sidebar = document.querySelector<HTMLElement>('[data-model-picker-sidebar="true"]');
      expect(sidebar).not.toBeNull();
      const railProviders = Array.from(
        sidebar!.querySelectorAll<HTMLElement>("[data-model-picker-provider]"),
        (item) => item.dataset.modelPickerProvider,
      );
      expect(railProviders).toEqual(["favorites", "nabla:agents", "codex", "claudeAgent"]);
      // Del is NEVER listed as a provider tab.
      expect(railProviders).not.toContain("nabla-del");

      if (insideNabla) {
        expect(sidebar!.dataset.nablaPickerSidebar).toBe("true");
        expect(sidebar!.getBoundingClientRect().width).toBeGreaterThanOrEqual(136);
        expect(document.querySelector('[data-model-picker-selected-indicator="true"]')).toBeNull();
        expect(sidebar!.textContent).toContain("Favorites");
        expect(sidebar!.textContent).toContain("Agents");
        expect(sidebar!.textContent).toContain("Claude");
        expect(sidebar!.textContent).toContain("Codex");

        // O14: Pick Del on Agents tab -> Luna (OpenRouter) label, zero interactive effort/speed overrides.
        await page.getByRole("button", { name: "Agents" }).click();
        const delRow = page.getByRole("option", { name: /^Del/ });
        await expect.element(delRow).toMatchTextContent("Luna (OpenRouter)");
        await delRow.click();

        const effortPane = document.querySelector<HTMLElement>("[data-model-picker-effort]");
        expect(effortPane).not.toBeNull();
        await vi.waitFor(() => expect(effortPane!.textContent).toContain("Set by Del"));
        expect(effortPane!.textContent).toContain("Model and effort are fixed.");
        expect(effortPane!.textContent).toContain("Luna (OpenRouter)");
        expect(effortPane!.querySelectorAll('[role="radio"]')).toHaveLength(0);
        // No speed override in picker footer when Del is selected.
        expect(document.querySelector('[role="radiogroup"][aria-label="Fast mode"]')).toBeNull();

        // Bottom Manage agents link forwards to Agent Hub (the host's `openPlace({ place: "agents" })`).
        const manageAgents = page.getByRole("button", { name: "Manage agents" });
        await expect.element(manageAgents).toBeVisible();
        await manageAgents.click();
        expect(shell.opened()).toEqual([{ place: "agents" }]);
        await expect.element(page.getByPlaceholder("Search agents...")).not.toBeInTheDocument();
      } else {
        // Standalone stays 44px unlabeled icon rail with vertical indicator and no Manage agents link.
        expect(sidebar!.dataset.nablaPickerSidebar).toBeUndefined();
        expect(sidebar!.getBoundingClientRect().width).toBeLessThanOrEqual(48);
        expect(
          document.querySelector('[data-model-picker-selected-indicator="true"]'),
        ).not.toBeNull();
        expect(document.querySelector('[data-nabla-manage-agents="true"]')).toBeNull();
      }
    },
  );

  it("keeps Claude Context Window editable under prompt Ultrathink and locks secondary options only for Nabla managed agents", async () => {
    const claudeModels: ReadonlyArray<ServerProviderModel> = [
      {
        slug: "claude-opus-4-6",
        name: "Claude Opus 4.6",
        isCustom: false,
        capabilities: createModelCapabilities({
          optionDescriptors: [
            {
              id: "effort",
              label: "Effort",
              type: "select",
              role: "reasoning",
              options: [
                { id: "high", label: "High", isDefault: true },
                { id: "max", label: "Max" },
                { id: "ultrathink", label: "Ultrathink" },
              ],
              promptInjectedValues: ["ultrathink"],
            },
            {
              id: "contextWindow",
              label: "Context Window",
              type: "select",
              options: [
                { id: "200k", label: "200k" },
                { id: "1m", label: "1M", isDefault: true },
              ],
            },
          ],
        }),
      },
    ];

    function EffortHarness(props: {
      readonly promptUltrathink: "none" | "prefix" | "body";
      readonly lockedReason?: string | null;
    }) {
      const [options, setOptions] = useState<ReadonlyArray<ProviderOptionSelection>>([]);
      return (
        <AppAtomRegistryProvider>
          <div data-model-picker-effort>
            <ComposerEffortColumn
              lockedReason={props.lockedReason ?? null}
              traits={{
                provider: ProviderDriverKind.make("claudeAgent"),
                instanceId: ProviderInstanceId.make("claudeAgent"),
                models: claudeModels,
                model: "claude-opus-4-6",
                promptUltrathink: props.promptUltrathink,
                modelOptions: options,
                onModelOptionsChange: (next) => setOptions(next ?? []),
              }}
            />
          </div>
        </AppAtomRegistryProvider>
      );
    }

    // 1. Standalone with Ultrathink in the prompt: effort radios are locked, Context Window stays editable.
    {
      using stack = new DisposableStack();
      setupNabla(stack, { insideNabla: false });
      await using screen = await render(<EffortHarness promptUltrathink="body" />, {
        router: false,
      });
      const highRadio = screen.getByRole("radio", { name: /^High/ });
      await expect.element(highRadio).toBeDisabled();
      const contextButton = screen.getByRole("button", { name: "Context Window: 1M" });
      await expect.element(contextButton).toBeEnabled();
      await userEvent.click(contextButton);
      await userEvent.click(page.getByRole("menuitemradio", { name: "200k" }));
      await expect
        .element(screen.getByRole("button", { name: "Context Window: 200k" }))
        .toBeVisible();
    }

    // 2. Inside Nabla with Ultrathink in the prompt (no managed agent lock): Context Window stays editable.
    {
      using stack = new DisposableStack();
      setupNabla(stack, { insideNabla: true });
      await using screen = await render(<EffortHarness promptUltrathink="body" />, {
        router: false,
      });
      await expect.element(screen.getByRole("radio", { name: /^High/ })).toBeDisabled();
      await expect
        .element(screen.getByRole("button", { name: "Context Window: 1M" }))
        .toBeEnabled();
    }

    // 3. Inside Nabla with a fixed-agent lockReason (such as Del): both effort and Context Window are disabled.
    {
      using stack = new DisposableStack();
      setupNabla(stack, { insideNabla: true });
      await using screen = await render(
        <EffortHarness promptUltrathink="none" lockedReason="Set by Del" />,
        { router: false },
      );
      await expect.element(screen.getByRole("radio", { name: /^High/ })).toBeDisabled();
      await expect
        .element(screen.getByRole("button", { name: "Context Window: 1M" }))
        .toBeDisabled();
    }

    // 4. Inside Nabla with an unlocked specialized agent (lockedReason null): effort can be changed.
    {
      using stack = new DisposableStack();
      setupNabla(stack, { insideNabla: true });
      await using screen = await render(
        <EffortHarness promptUltrathink="none" lockedReason={null} />,
        { router: false },
      );
      const maxRadio = screen.getByRole("radio", { name: /^Max/ });
      await expect.element(maxRadio).toBeEnabled();
      await userEvent.click(maxRadio);
      await expect.element(maxRadio).toBeChecked();
    }
  });

  it("shows a muted picture note for non-vision models and agents without blocking send, and clears on model switch or removal", async () => {
    using stack = new DisposableStack();
    setupNabla(stack, { insideNabla: true });
    await using _viewport = await setViewport(1280, 800);

    const codexWithModalities = {
      ...CODEX_WITH_EFFORT,
      models: [
        {
          slug: "deepseek-r1",
          name: "DeepSeek R1",
          isCustom: false,
          isDefault: true,
          acceptsImages: false,
          capabilities: EFFORT_CAPABILITIES,
        },
        {
          slug: "vision-model",
          name: "Vision Model",
          isCustom: false,
          acceptsImages: true,
          capabilities: EFFORT_CAPABILITIES,
        },
        {
          slug: "unknown-model",
          name: "Unknown Model",
          isCustom: false,
          capabilities: EFFORT_CAPABILITIES,
        },
      ],
    };
    const delTextOnly = {
      ...DEL_PROVIDER,
      models: DEL_PROVIDER.models.map((model) => ({ ...model, acceptsImages: false })),
    };

    stack.use(
      installFakeEnvironment([], {
        providers: [codexWithModalities, delTextOnly],
        capabilities: { fileAttachments: { maxUploadBytes: 10_000_000 } },
        settings: {
          providerInstances: {
            [DEL.instanceId]: {
              driver: "codex",
              displayName: DEL.name,
              enabled: true,
            },
          },
        },
      }),
    );
    refreshFakeServerConfig();
    listNablaAgents(stack, [DEL]);

    const draftId = DraftId.make("draft-picture-note");
    useComposerDraftStore
      .getState()
      .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
    const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
    await router.load();
    await using _app = await render(<AppRoot router={router} />, { router: false });

    await expect.element(page.getByText("render", { exact: true }).first()).toBeVisible();
    await vi.waitFor(() =>
      expect(document.querySelector("[data-chat-provider-model-picker-label]")?.textContent).toBe(
        "DeepSeek R1",
      ),
    );
    expect(document.querySelector('[data-nabla-picture-note="true"]')).toBeNull();

    const suggestion = page.getByRole("button", { name: "Use suggestion" });
    await expect.element(suggestion).toBeVisible();
    // A plain text file alone does not trigger the picture note.
    const fileInput = document.querySelector<HTMLInputElement>(
      '[data-chat-composer-form="true"] input[type="file"]',
    );
    expect(fileInput).not.toBeNull();
    const notesFile = new File(["hello"], "notes.txt", { type: "text/plain" });
    await userEvent.upload(fileInput!, notesFile);
    await expect.element(page.getByText("notes.txt")).toBeVisible();
    await expect.element(suggestion).not.toBeInTheDocument();
    expect(document.querySelector('[data-nabla-picture-note="true"]')).toBeNull();

    // Attaching a PNG image shows the muted status note directly under the image without blocking send.
    const pngBytes = Uint8Array.from(
      atob(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=",
      ),
      (char) => char.charCodeAt(0),
    );
    const shotFile = new File([pngBytes], "shot.png", { type: "image/png" });
    await userEvent.upload(fileInput!, shotFile);

    const note = page.getByText("DeepSeek R1 can't see pictures");
    await expect.element(note).toBeVisible();
    await expect.element(note).toHaveAttribute("role", "status");
    const submitButton = page.getByRole("button", { name: "Submit message" });
    await expect.element(submitButton).toBeEnabled();

    // The note sits directly below the image thumbnail and above the editor, with plain muted text (no icon).
    const noteEl = document.querySelector<HTMLElement>('[data-nabla-picture-note="true"]');
    const imageEl = document.querySelector<HTMLElement>(
      '[data-chat-composer-expanded-image="true"]',
    );
    const editorEl = document.querySelector<HTMLElement>('[data-testid="composer-editor"]');
    expect(noteEl).not.toBeNull();
    expect(imageEl).not.toBeNull();
    expect(editorEl).not.toBeNull();
    expect(noteEl!.querySelector("svg")).toBeNull();
    expect(noteEl!.getBoundingClientRect().top).toBeGreaterThanOrEqual(
      imageEl!.getBoundingClientRect().bottom - 1,
    );
    expect(noteEl!.getBoundingClientRect().bottom).toBeLessThanOrEqual(
      editorEl!.getBoundingClientRect().top + 1,
    );

    // Switching to a model with acceptsImages: true removes the note immediately.
    await page.getByRole("button", { name: /^DeepSeek R1/ }).click();
    await page.getByRole("option", { name: /^Vision Model/ }).click();
    await userEvent.keyboard("{Escape}");
    await expect.element(page.getByText(/can't see pictures/)).not.toBeInTheDocument();

    // Switching to a model with omitted acceptsImages (unknown) keeps it hidden.
    await page.getByRole("button", { name: /^Vision Model/ }).click();
    await page.getByRole("option", { name: /^Unknown Model/ }).click();
    await userEvent.keyboard("{Escape}");
    await expect.element(page.getByText(/can't see pictures/)).not.toBeInTheDocument();

    // Switching to a specialized agent (nabla-*) with acceptsImages: false shows its model note.
    await page.getByRole("button", { name: /^Unknown Model/ }).click();
    await page.getByRole("button", { name: "Agents" }).click();
    await page.getByRole("option", { name: /^Del/ }).click();
    await userEvent.keyboard("{Escape}");
    await expect.element(page.getByText("Luna (OpenRouter) can't see pictures")).toBeVisible();
    await expect.element(submitButton).toBeEnabled();

    // Narrow 390px viewport wraps without clipping or overflowing horizontally.
    await page.viewport(390, 844);
    const narrowNoteEl = document.querySelector<HTMLElement>('[data-nabla-picture-note="true"]');
    expect(narrowNoteEl).not.toBeNull();
    expect(narrowNoteEl!.scrollWidth).toBeLessThanOrEqual(narrowNoteEl!.clientWidth + 1);
    expect(getComputedStyle(narrowNoteEl!).textOverflow).not.toBe("ellipsis");

    // Removing the image clears the note immediately.
    await page.getByRole("button", { name: "Remove shot.png" }).click();
    await expect.element(page.getByText(/can't see pictures/)).not.toBeInTheDocument();
  });
});

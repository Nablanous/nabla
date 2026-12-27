import { createMemoryHistory } from "@tanstack/react-router";
import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { ProjectId } from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The draft route loads ChatView lazily; importing it here keeps its first transform out of the test's timeout.
import "~/components/ChatView";
import { DraftId, useComposerDraftStore } from "~/composerDraftStore";
import { __setClientSettingsForTests } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import {
  CLAUDE_PROVIDER,
  CODEX_PROVIDER,
  ENVIRONMENT_ID,
  PROJECT_ID,
  installFakeEnvironment,
  type FakeDriver,
} from "../../test/fakeEnvironment";
import { render } from "../../test/render";
import { createNablaPromptDraftOpener } from "./openBuildDraft";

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

const REVIEWER = "nabla-code_reviewer";
// A specialized agent's instance, registered the way the engine's agent registry does it.
const REVIEWER_PROVIDER = {
  ...CLAUDE_PROVIDER,
  instanceId: REVIEWER,
  displayName: "Code reviewer",
  models: [{ slug: "reviewer-model", name: "Reviewer Model", isCustom: false, capabilities: null }],
};

// The trigger names Claude's default model without the provider: "Opus 4.6".
const CLAUDE_DEFAULT_MODEL = /Opus 4\.6$/;

// Both tests have the same projects and draft settings: the environment sends them once, and that stream outlives a test.
const OTHER_PROJECT = { id: ProjectId.make("project-other"), title: "other" };
// Without a default a draft waits for the project's file, which this environment never sends.
const LOCAL_DRAFTS = { defaultThreadEnvMode: "local" };

/** The model the composer shows, once its picker has rendered. */
async function composerModel(): Promise<string | null | undefined> {
  let label: Element | null = null;
  await vi.waitFor(() => {
    label = document.querySelector("[data-chat-provider-model-picker-label]");
    expect(label).not.toBeNull();
  });
  return (label as Element | null)?.textContent;
}

it("a default model that names an agent seeds no draft, in the composer or from the project picker", async () => {
  using _environment = installFakeEnvironment([], {
    providers: [CODEX_PROVIDER, CLAUDE_PROVIDER, REVIEWER_PROVIDER],
    // An older build, the settings file or an MCP project update can store an agent as the default.
    settings: {
      ...LOCAL_DRAFTS,
      defaultModelSelection: { instanceId: REVIEWER, model: "reviewer-model" },
      providerInstances: {
        [REVIEWER]: { driver: "claudeAgent", displayName: "Code reviewer", enabled: true },
      },
    },
    extraProjects: [OTHER_PROJECT],
  });
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  const draftId = DraftId.make("draft-agent-default");
  useComposerDraftStore
    .getState()
    .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);

  const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
  await router.load();
  await using _app = await render(<AppRoot router={router} />, {
    // AppRoot brings its own router.
    router: false,
  });
  // The shell snapshot has arrived once the sidebar lists the project.
  await expect.element(page.getByText("render", { exact: true }).first()).toBeVisible();

  // With no pick, the draft starts where it would with no default at all: on Claude.
  await vi.waitFor(async () => expect(await composerModel()).toMatch(CLAUDE_DEFAULT_MODEL));

  // A draft with text moves to another project from the hero's picker and re-seeds its model.
  await userEvent.click(page.getByTestId("composer-editor"));
  await userEvent.keyboard("Review the release notes");
  const trigger = document.querySelector<HTMLElement>("[data-draft-project-trigger]");
  if (!trigger) throw new Error("The draft project picker did not render.");
  await userEvent.click(page.elementLocator(trigger));
  await userEvent.click(page.getByRole("option", { name: "other" }));
  await vi.waitFor(() =>
    expect(useComposerDraftStore.getState().getDraftSession(draftId)?.projectId).toBe(
      "project-other",
    ),
  );

  expect(
    useComposerDraftStore.getState().getComposerDraft(draftId)?.activeProvider ?? null,
  ).not.toBe(REVIEWER);
  await vi.waitFor(async () => expect(await composerModel()).toMatch(CLAUDE_DEFAULT_MODEL));
});

it("a draft about a folder opens in the project of that folder", async () => {
  using _environment = installFakeEnvironment([], {
    providers: [CODEX_PROVIDER, CLAUDE_PROVIDER, REVIEWER_PROVIDER],
    settings: LOCAL_DRAFTS,
    extraProjects: [OTHER_PROJECT],
  });
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  const router = getRouter(createMemoryHistory({ initialEntries: ["/"] }));
  await router.load();
  const openPrompt = createNablaPromptDraftOpener(router, { focusComposer: () => {} });

  const result = await openPrompt({ prompt: "About this report:", folder: "/workspace/other" });
  if (!result.ok) throw new Error(result.reason);
  expect(useComposerDraftStore.getState().getDraftSession(result.draftId)?.projectId).toBe(
    OTHER_PROJECT.id,
  );
});

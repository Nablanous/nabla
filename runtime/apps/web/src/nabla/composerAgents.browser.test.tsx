import { createMemoryHistory } from "@tanstack/react-router";
import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import {
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  WS_METHODS,
  type NablaEngineAgent,
  type NablaInstalledAgent,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import * as Stream from "effect/Stream";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent, type Locator } from "vite-plus/test/browser";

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
  answerRpc,
  installFakeEnvironment,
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

// A plan agent: Nabla's plan and research ceilings read as `approval-required` (interface 4.1).
const reviewer: NablaEngineAgent = {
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
// Nabla still lists its installed agents (interface 4.1); they are picked on their providers' tabs.
const installedCodex: NablaInstalledAgent = {
  agentId: "codex",
  name: "Codex",
  instanceId: ProviderInstanceId.make("codex"),
  driver: ProviderDriverKind.make("codex"),
  refusal: null,
};
// Registered the way the engine's agent registry does it: an instance of its base driver.
const REVIEWER_PROVIDER = {
  ...CLAUDE_PROVIDER,
  instanceId: reviewer.instanceId,
  displayName: reviewer.name,
};

/** The trigger's visible label, once its picker has rendered. */
const composerModel = () =>
  document.querySelector("[data-chat-provider-model-picker-label]")?.textContent;
/** The mode the open picker's footer shows. */
const pickerMode = () =>
  document.querySelector("[data-composer-permissions-trigger]")?.getAttribute("aria-label");
const railItems = () =>
  Array.from(
    document.querySelectorAll<HTMLElement>(
      "[data-model-picker-sidebar] [data-model-picker-provider]",
    ),
    (item) => item.dataset.modelPickerProvider,
  );

async function shiftClick(locator: Locator) {
  await userEvent.keyboard("{Shift>}");
  try {
    await locator.click();
  } finally {
    await userEvent.keyboard("{/Shift}");
  }
}

it("composer.agent opens the Agents tab over a search, and an agent never joins a multi-model selection", async () => {
  using _environment = installFakeEnvironment([], {
    providers: [CODEX_PROVIDER, CLAUDE_PROVIDER, REVIEWER_PROVIDER],
    settings: {
      providerInstances: {
        [reviewer.instanceId]: { driver: "claudeAgent", displayName: reviewer.name, enabled: true },
      },
    },
    // A draft may then send to several models at once.
    capabilities: { requiredWorktreeBootstrap: true },
  });
  using _agents = answerRpc(WS_METHODS.nablaSubscribeAgents, () =>
    Stream.concat(
      Stream.make({ revision: "1", agents: [reviewer], installed: [installedCodex] }),
      Stream.never,
    ),
  );
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  const draftId = DraftId.make("draft-composer-agents");
  useComposerDraftStore
    .getState()
    .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
  const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
  await router.load();
  // A desktop window: a narrow one stacks the docked picker past the viewport.
  const viewport = { width: window.innerWidth, height: window.innerHeight };
  await page.viewport(1280, 800);
  await using _viewport = {
    [Symbol.asyncDispose]: () => page.viewport(viewport.width, viewport.height),
  };
  await using _app = await render(<AppRoot router={router} />, {
    // AppRoot brings its own router.
    router: false,
  });
  // `mod` is Control off macOS.
  using _platform = vi.spyOn(navigator, "platform", "get").mockReturnValue("Linux x86_64");
  // The shell snapshot has arrived once the sidebar lists the project.
  await expect.element(page.getByText("render", { exact: true }).first()).toBeVisible();
  // A new draft starts on Claude (12a).
  await vi.waitFor(() => expect(composerModel()).toBe("Opus 4.6"));

  const agentsTab = page.getByRole("button", { name: "Agents" });
  const modelSearch = page.getByPlaceholder("Search models...");
  const agentSearch = page.getByPlaceholder("Search agents...");
  // Nabla's list has arrived once the picker offers the tab; a basic selection opens elsewhere.
  // Closing it again outlasts the composer's refocus after the window's first focus.
  await page.getByRole("button", { name: /^Claude Opus 4\.6/ }).click();
  await expect.element(agentsTab).toHaveAttribute("aria-pressed", "false");
  await userEvent.keyboard("{Escape}");
  await expect.element(modelSearch).not.toBeInTheDocument();

  // composer.agent opens the picker on its Agents tab.
  await userEvent.click(page.getByTestId("composer-editor"));
  await userEvent.keyboard("{Control>}{Shift>}U{/Shift}{/Control}");
  await expect.element(agentsTab).toHaveAttribute("aria-pressed", "true");
  await expect.element(page.getByRole("option", { name: /^Code reviewer/ })).toBeVisible();
  expect(
    Array.from(document.querySelectorAll("[data-model-picker-content] [role='option']"), (option) =>
      option.textContent?.trim(),
    ),
  ).toEqual([expect.stringMatching(/^Code reviewer/)]);
  // A search hides the rail, and composer.agent clears it to show the tab.
  await agentSearch.fill("gpt");
  await expect.element(agentsTab).not.toBeInTheDocument();
  await userEvent.keyboard("{Control>}{Shift>}U{/Shift}{/Control}");
  await expect.element(agentsTab).toHaveAttribute("aria-pressed", "true");
  await expect.element(agentSearch).toHaveValue("");

  // The draft can pick several models, but a shift-pick of an agent picks it alone, and the
  // composer applies it: the mode steps down to the agent's ceiling.
  expect(pickerMode()).toBe("Permissions: Full access");
  await shiftClick(page.getByRole("option", { name: /^Code reviewer/ }));
  await vi.waitFor(() => expect(composerModel()).toBe("Code reviewer"));
  await vi.waitFor(() => expect(pickerMode()).toBe("Permissions: Supervised"));

  // While the agent is picked there is no multi-model selection: a shift-pick leaves it, for the
  // mode from before it.
  await page.getByRole("button", { name: "Codex", exact: true }).click();
  await shiftClick(page.getByRole("option", { name: /^GPT-5\.5/ }));
  await vi.waitFor(() => expect(composerModel()).toBe("GPT-5.5"));
  await vi.waitFor(() => expect(pickerMode()).toBe("Permissions: Full access"));

  // With two models selected, the picker offers no agent.
  expect(railItems()).toContain("nabla:agents");
  await page.getByRole("button", { name: "Claude", exact: true }).click();
  await shiftClick(page.getByRole("option", { name: /^Claude Opus 4\.6/ }));
  await vi.waitFor(() => expect(composerModel()).toBe("GPT-5.5, Opus 4.6"));
  await expect.element(agentsTab).not.toBeInTheDocument();
  expect(railItems().filter((item) => item?.startsWith("nabla"))).toEqual([]);
  // Nor does a search find the agent, or the models of its instance ("Code reviewer").
  await modelSearch.fill("review");
  await vi.waitFor(() =>
    expect(document.querySelectorAll("[data-model-picker-content] [role='option']")).toHaveLength(
      0,
    ),
  );
});

import { createMemoryHistory } from "@tanstack/react-router";
import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { NablaInstanceId, type NablaEngineAgent } from "@nabla-engine/contracts";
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
  ENVIRONMENT_ID,
  PROJECT_ID,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
} from "../../test/fakeEnvironment";
import { render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";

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
it("addresses a draft to the lead only when the team has one clear match", async () => {
  using stack = new DisposableStack();
  setNablaEmbedded(true);
  stack.defer(() => setNablaEmbedded(false));
  const lead = { ...reviewer, name: "Nabla App Lead", profile_icon: "review" };
  const team: NablaEngineAgent = {
    ...reviewer,
    agentId: "team--app",
    instanceId: NablaInstanceId.make("nabla-team--app"),
    kind: "team",
    teamId: "app",
    name: "Nabla App",
    leadName: lead.name,
    memberCount: 3,
  };
  const missing = {
    ...team,
    name: "Launch",
    teamId: "launch",
    agentId: "team--launch",
    instanceId: NablaInstanceId.make("nabla-team--launch"),
    leadName: "Missing",
  };
  const ambiguous = {
    ...team,
    name: "Design",
    teamId: "design",
    agentId: "team--design",
    instanceId: NablaInstanceId.make("nabla-team--design"),
    leadName: "Designer",
  };
  const twins = ["one", "two"].map((id) => ({
    ...lead,
    agentId: id,
    instanceId: NablaInstanceId.make(`nabla-${id}`),
    name: "Designer",
  }));
  const agents = [team, missing, ambiguous, lead, ...twins];
  // A returning user sees the selected recipient even before they pick the team.
  const history = Array.from({ length: 5 }, (_, i) => threadWithHistory(`prior-${i}`, 1));
  using _environment = installFakeEnvironment(history, {
    providers: [
      CLAUDE_PROVIDER,
      ...agents.map((agent) => ({
        ...CLAUDE_PROVIDER,
        instanceId: agent.instanceId,
        displayName: agent.name,
      })),
    ],
    settings: {
      providerInstances: Object.fromEntries(
        agents.map((agent) => [
          agent.instanceId,
          { driver: "claudeAgent", displayName: agent.name, enabled: true },
        ]),
      ),
    },
    nablaAgents: { agents, revision: "agents-1", installed: [] },
  });
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  const draftId = DraftId.make("draft-team");
  useComposerDraftStore
    .getState()
    .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
  const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
  await router.load();
  await page.viewport(1440, 900);
  // AppRoot brings its own router.
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect
    .element(page.getByText("Message Claude Code", { exact: true }).first())
    .toBeVisible();
  for (const choice of [missing, ambiguous, team]) {
    await page.elementLocator(document.querySelector("[data-chat-provider-model-picker]")!).click();
    const tab = page.getByRole("button", { name: "Agents", exact: true });
    await expect.element(tab).toBeVisible();
    if (tab.element().getAttribute("aria-pressed") !== "true") await tab.click();
    const option = page.getByRole("option", { name: new RegExp(`^Team: ${choice.name}`) });
    await expect.element(option).toBeVisible();
    expect(option.element().textContent?.includes(" answers")).toBe(choice === team);
    await option.click();
    await userEvent.keyboard("{Escape}");
    await expect.element(option).not.toBeInTheDocument();
    const recipient = choice === team ? lead : choice;
    await vi.waitFor(() =>
      expect(document.querySelector("[data-chat-provider-model-picker-label]")?.textContent).toBe(
        recipient.name,
      ),
    );
    if (choice === team) await page.viewport(390, 844);
    await expect
      .element(page.getByText(`Message ${recipient.name}`, { exact: true }).first())
      .toBeVisible();
    const picker = document.querySelector("[data-chat-provider-model-picker]")!;
    expect(picker.querySelector("[data-nabla-face]")?.getAttribute("data-nabla-face")).toBe(
      choice === team ? "agent" : "team",
    );
  }
});

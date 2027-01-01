import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import { scopeProjectRef, scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import {
  ContextHandoffId,
  EnvironmentId,
  NablaInstanceId,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  ThreadId,
  TurnItemId,
  WS_METHODS,
  type NablaAgentsSnapshot,
  type NablaEngineAgent,
  type OrchestrationV2TurnItem,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Stream from "effect/Stream";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The thread route loads ChatView lazily; its first transform would eat the test's timeout.
import "~/components/ChatView";
import { SubagentTooltipContent } from "~/components/chat/SubagentTooltipContent";
import { SidebarDraftBlock } from "~/components/sidebar/SidebarDraftBlock";
import type { SidebarProviderEntry } from "~/components/sidebar/SidebarThreadRow";
import { DraftId, useComposerDraftStore } from "~/composerDraftStore";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import {
  answerRpc,
  CLAUDE_PROVIDER,
  CODEX_PROVIDER,
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
  type FakeThread,
} from "../../test/fakeEnvironment";
import { act, render } from "../../test/render";
import { nablaAgentIdentity } from "./agentNames";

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

const CLAUDE = ProviderInstanceId.make("claudeAgent");
const REVIEWER = NablaInstanceId.make("nabla-m2_codex_reviewer");
const GONE = NablaInstanceId.make("nabla-gone_reviewer");
const DELETED = NablaInstanceId.make("nabla-deleted_writer");
const onClaude = { instanceId: CLAUDE, model: "claude-opus-4-6" };
const onReviewer = { instanceId: REVIEWER, model: "gpt-5.5" };
const onGone = { instanceId: GONE, model: "claude-opus-4-6" };
const LOCAL = ProviderInstanceId.make("localModel");
const onTickets = { instanceId: LOCAL, model: "labs:ep_1111111111111111@r1" };
// A Labs model that Nabla Labs no longer lists.
const onRemoved = { instanceId: LOCAL, model: "labs:ep_2222222222222222@r1" };

// The registry's instance for the agent: on its base driver, named after the agent (interface 8).
const REVIEWER_PROVIDER = {
  ...CODEX_PROVIDER,
  instanceId: REVIEWER,
  displayName: "M2 Codex Reviewer",
};

const LOCAL_PROVIDER = {
  ...CLAUDE_PROVIDER,
  instanceId: LOCAL,
  driver: ProviderDriverKind.make("localModel"),
  displayName: "Local Models",
  models: [{ slug: onTickets.model, name: "Tickets (Labs)", isCustom: false, capabilities: null }],
};

const agent = (
  instanceId: NablaInstanceId,
  name: string,
  baseDriver: string,
  enabled: boolean,
): NablaEngineAgent => ({
  agentId: instanceId.slice("nabla-".length),
  instanceId,
  name,
  description: "",
  accentColor: null,
  baseDriver,
  homePath: null,
  model: null,
  allowedModels: [],
  effort: null,
  runtimeModeCeiling: null,
  delegatable: false,
  enabled,
  builtIn: false,
  revision: 1,
  refusal: null,
});
// Gone reviewer is turned off in Agent Hub: the list keeps it, the registry dropped its instance.
const AGENTS: NablaAgentsSnapshot = {
  revision: "agents-1",
  agents: [
    agent(REVIEWER, "M2 Codex Reviewer", "codex", true),
    agent(GONE, "Gone reviewer", "claudeAgent", false),
  ],
  installed: [],
};

/** A thread that ran on Claude, then was handed off to the reviewer agent. */
function agentThread(): FakeThread {
  const thread = threadWithHistory("agent-thread", 2, onReviewer);
  const [claudeRun, reviewerRun] = thread.runs;
  const at = DateTime.makeUnsafe("2026-03-17T19:12:28.000Z");
  const handoff = {
    id: TurnItemId.make("agent-thread-handoff"),
    threadId: thread.id,
    runId: reviewerRun!.id,
    nodeId: null,
    providerThreadId: null,
    providerTurnId: null,
    nativeItemRef: null,
    parentItemId: null,
    ordinal: 0,
    status: "completed",
    title: null,
    startedAt: at,
    completedAt: at,
    updatedAt: at,
    type: "handoff",
    contextHandoffId: ContextHandoffId.make("agent-thread-handoff"),
    fromProviderThreadIds: [],
    toProviderThreadId: ProviderThreadId.make("agent-thread-reviewer"),
    // The writer agent was deleted from Nabla since: neither its instance nor the list knows it.
    // The record names its sources by instance alone, and the writer ran no turn of this thread,
    // so the writer's model is not known.
    fromProviderInstanceIds: [CLAUDE, DELETED],
    toProviderInstanceId: REVIEWER,
    toModel: "gpt-5.5",
    strategy: "full_thread_summary",
  } satisfies OrchestrationV2TurnItem;
  const [ask, answer, ...rest] = thread.items;
  return {
    ...thread,
    title: "Agent thread",
    runs: [{ ...claudeRun!, providerInstanceId: CLAUDE, modelSelection: onClaude }, reviewerRun!],
    items: [ask!, answer!, handoff, ...rest].map((item, ordinal) => ({ ...item, ordinal })),
  };
}

/** A thread switched from Claude to the gone agent, which shares Claude's home: no handoff. */
function goneThread(): FakeThread {
  const thread = threadWithHistory("gone-thread", 2, onGone);
  const [claudeRun, goneRun] = thread.runs;
  return {
    ...thread,
    title: "Gone thread",
    runs: [{ ...claudeRun!, providerInstanceId: CLAUDE, modelSelection: onClaude }, goneRun!],
    items: thread.items.map((item) =>
      item.type === "user_message" && item.runId === goneRun!.id
        ? { ...item, modelSwitch: { from: onClaude, to: onGone } }
        : item,
    ),
  };
}

/** A thread switched from the removed Labs model to the one still listed. */
function labsThread(): FakeThread {
  const thread = threadWithHistory("labs-thread", 1, onTickets);
  return {
    ...thread,
    title: "Labs thread",
    items: thread.items.map((item) =>
      item.type === "user_message"
        ? { ...item, modelSwitch: { from: onRemoved, to: onTickets } }
        : item,
    ),
  };
}

const LONG_TITLE = "Proposed release verification plan for every harbor the inspection team covers";
const titledThread: FakeThread = {
  ...threadWithHistory("long-title", 1, onReviewer),
  title: LONG_TITLE,
};

function installAgentEnvironment(): Disposable {
  const stack = new DisposableStack();
  stack.use(
    installFakeEnvironment([agentThread(), goneThread(), labsThread(), titledThread], {
      providers: [CLAUDE_PROVIDER, CODEX_PROVIDER, LOCAL_PROVIDER, REVIEWER_PROVIDER],
      // The registry configures the agent's instance, so a composer can pick it (interface 8).
      settings: {
        providerInstances: {
          [REVIEWER]: { driver: "codex", displayName: "M2 Codex Reviewer", enabled: true },
        },
      },
    }),
  );
  stack.use(
    answerRpc(WS_METHODS.nablaSubscribeAgents, () =>
      Stream.concat(Stream.make(AGENTS), Stream.never),
    ),
  );
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  return stack;
}

async function renderThread(threadId: string) {
  // Below 768px the sidebar is a closed sheet, so its rows have no accessible names.
  await page.viewport(1400, 900);
  const router = getRouter(
    createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${threadId}`] }),
  );
  await router.load();
  // AppRoot brings its own router.
  return render(<AppRoot router={router} />, { router: false });
}

const openPopupText = () =>
  [...document.querySelectorAll('[data-slot="tooltip-popup"]')].map((popup) => popup.textContent);

/** Whether an agent's face stands before its name, and the harness whose logo stands after it. */
function agentMarks(root: Element, name: string) {
  const label = [...root.querySelectorAll("span")].find(
    (span) => span.childElementCount === 0 && span.textContent === name,
  );
  return {
    face: label?.previousElementSibling?.matches('[data-nabla-face="agent"]') ?? false,
    harness: label?.nextElementSibling?.getAttribute("data-nabla-harness") ?? null,
  };
}

it("names an agent between its face and its harness's logo on handoff and sidebar rows", async () => {
  using _environment = installAgentEnvironment();
  await using _app = await renderThread("agent-thread");

  const row = page.getByTestId("sidebar-row-card").filter({ hasText: "Agent thread" });
  await expect.element(row).toHaveAccessibleName("Agent thread, M2 Codex Reviewer, render");
  expect(agentMarks(row.element(), "M2 Codex Reviewer")).toEqual({ face: true, harness: "codex" });
  // The generic agent icon is gone from rows; only the picker's Agents tab shows a Nabla mark.
  expect(row.element().querySelector(".lucide-bot")).toBeNull();
  await userEvent.hover(row);
  await vi.waitFor(() =>
    expect(openPopupText()).toContainEqual(expect.stringContaining("M2 Codex Reviewer · GPT-5.5")),
  );
  await userEvent.unhover(row);

  const handoff = page.getByText("Context handoff", { exact: true });
  await expect.element(handoff).toBeVisible();
  const endpoints = [
    ...handoff.element().closest("div")!.querySelectorAll<HTMLElement>("[tabindex='0']"),
  ];
  // The basic side keeps its model; an agent side reads as the agent.
  expect(endpoints.map((endpoint) => endpoint.textContent)).toEqual([
    "Opus 4.6",
    "Deleted writer",
    "M2 Codex Reviewer",
  ]);
  expect(agentMarks(endpoints[0]!, "Opus 4.6")).toEqual({ face: false, harness: null });
  expect(agentMarks(endpoints[2]!, "M2 Codex Reviewer")).toEqual({ face: true, harness: "codex" });
  // A deleted agent has no known harness: a plain face, not an unknown driver's initials.
  expect(agentMarks(endpoints[1]!, "Deleted writer")).toEqual({ face: true, harness: null });
  expect(endpoints[1]!.querySelector(".lucide-bot")).not.toBeNull();
  await userEvent.hover(endpoints[2]!);
  await vi.waitFor(() => expect(openPopupText()).toContain("M2 Codex Reviewer · GPT-5.5"));
  // Without a known model, the endpoint's tooltip names the agent alone.
  await userEvent.hover(endpoints[1]!);
  await vi.waitFor(() => expect(openPopupText()).toContain("Deleted writer"));

  await userEvent.fill(page.getByRole("combobox", { name: "Search threads" }), "Agent thread");
  await expect
    .element(page.getByRole("option", { name: "Agent thread, M2 Codex Reviewer, render" }))
    .toBeVisible();
});

it("names a turned-off agent on its sidebar row and on a switch that changed only the instance", async () => {
  using _environment = installAgentEnvironment();
  await using _app = await renderThread("gone-thread");

  const row = page.getByTestId("sidebar-row-card").filter({ hasText: "Gone thread" });
  await expect.element(row).toHaveAccessibleName("Gone thread, Gone reviewer, render");
  expect(agentMarks(row.element(), "Gone reviewer")).toEqual({
    face: true,
    harness: "claudeAgent",
  });
  // Its base's default instance names the model it ran, as a basic row names it.
  await userEvent.hover(row);
  await vi.waitFor(() =>
    expect(openPopupText()).toContainEqual(expect.stringContaining("Gone reviewer · Opus 4.6")),
  );
  await userEvent.unhover(row);

  await expect.element(page.getByText("Opus 4.6 → Gone reviewer", { exact: true })).toBeVisible();
});

it("never shows the id of a removed Labs model on the row of a model switch", async () => {
  using _environment = installAgentEnvironment();
  await using _app = await renderThread("labs-thread");
  const change = page.getByText("Nabla Labs model → Tickets (Labs)", { exact: true });
  await expect.element(change).toBeVisible();
});

it("names the agents on the pending handoff row once the composer picks another agent", async () => {
  using _environment = installAgentEnvironment();
  const drafts = useComposerDraftStore.getState();
  using _store = { [Symbol.dispose]: () => useComposerDraftStore.setState(drafts, true) };
  await using _app = await renderThread("gone-thread");
  await expect.element(page.getByText("Opus 4.6 → Gone reviewer", { exact: true })).toBeVisible();

  const thread = scopeThreadRef(ENVIRONMENT_ID, ThreadId.make("gone-thread"));
  await act(() => drafts.setModelSelection(thread, onReviewer, { explicit: true }));
  const pending = page.getByText("Context handoff pending", { exact: true });
  await expect.element(pending).toBeVisible();
  const endpoints = [
    ...pending.element().closest("div")!.querySelectorAll<HTMLElement>("[tabindex='0']"),
  ];
  // "Handoff pending" names the agent the next turn goes to, not its model (R5).
  expect(endpoints.map((endpoint) => endpoint.textContent)).toEqual([
    "Gone reviewer",
    "M2 Codex Reviewer",
  ]);
  expect(agentMarks(endpoints[0]!, "Gone reviewer").harness).toBe("claudeAgent");
  expect(agentMarks(endpoints[1]!, "M2 Codex Reviewer").harness).toBe("codex");
  await userEvent.hover(endpoints[0]!);
  await vi.waitFor(() => expect(openPopupText()).toContain("Gone reviewer · Opus 4.6"));
  await userEvent.hover(endpoints[1]!);
  await vi.waitFor(() => expect(openPopupText()).toContain("M2 Codex Reviewer · GPT-5.5"));
});

it("reads a subagent on an agent as the agent and its model", async () => {
  const reviewerProvider: ServerProvider = {
    instanceId: REVIEWER,
    driver: ProviderDriverKind.make("codex"),
    displayName: "M2 Codex Reviewer",
    enabled: true,
    installed: true,
    version: "1.0.0",
    status: "ready",
    auth: { status: "authenticated" },
    checkedAt: "2026-03-17T19:12:28.000Z",
    models: [{ slug: "gpt-5.5", name: "GPT-5.5", isCustom: false, capabilities: null }],
    slashCommands: [],
    skills: [],
  };
  const subagent = (providerInstanceId: ProviderInstanceId, model: string) => (
    <SubagentTooltipContent
      title="Check the lexer"
      model={model}
      providerInstanceId={providerInstanceId}
      origin="provider_native"
      provider={providerInstanceId === REVIEWER ? reviewerProvider : undefined}
      providers={[reviewerProvider]}
      agent={nablaAgentIdentity(providerInstanceId, null, AGENTS.agents)}
      driver={ProviderDriverKind.make(providerInstanceId === REVIEWER ? "codex" : "claudeAgent")}
      status="completed"
    />
  );
  await using screen = await render(subagent(REVIEWER, "gpt-5.5"));
  await expect
    .element(screen.getByText("M2 Codex Reviewer · GPT-5.5", { exact: true }))
    .toBeVisible();
  // An agent whose instance is gone is named from the agent list.
  await screen.rerender(subagent(GONE, "claude-opus-4-6"));
  await expect
    .element(screen.getByText("Gone reviewer · Claude Opus 4.6", { exact: true }))
    .toBeVisible();
});

it("names the agent a draft picked on its sidebar row", async () => {
  const initial = useComposerDraftStore.getState();
  using _store = {
    [Symbol.dispose]: () => useComposerDraftStore.setState(initial, true),
  };
  useComposerDraftStore.setState({
    draftsByThreadKey: {},
    draftThreadsByThreadKey: {},
    logicalProjectDraftThreadKeyByLogicalProjectKey: {},
  });
  const environmentId = EnvironmentId.make("agent-draft-environment");
  const reviewerEntry: SidebarProviderEntry = {
    instanceId: REVIEWER,
    driverKind: ProviderDriverKind.make("codex"),
    enabled: true,
    displayName: "M2 Codex Reviewer",
    models: [],
  };
  await using screen = await render(
    <ul>
      <SidebarDraftBlock
        projectByKey={new Map()}
        projectDisplayNameByKey={new Map()}
        providerEntriesByEnvironment={
          new Map([[environmentId, new Map([[REVIEWER, reviewerEntry]])]])
        }
        nablaAgentsByEnvironment={new Map([[environmentId, AGENTS.agents]])}
        scopedProjectKeys={null}
        routeDraftId={null}
        onNavigateToDraft={vi.fn()}
        onDraftContextMenu={vi.fn()}
      />
    </ul>,
  );
  const draftId = DraftId.make("agent-draft");
  await act(() => {
    initial.setProjectDraftThreadId(
      scopeProjectRef(environmentId, ProjectId.make("agent-draft-project")),
      draftId,
      { threadId: ThreadId.make("agent-draft-thread") },
    );
    initial.setPrompt(draftId, "Review the parser");
  });
  const row = screen.getByTestId("sidebar-draft-row");
  await expect.element(row).toHaveAccessibleName("Review the parser, Unsent draft");

  await act(() => initial.setModelSelection(draftId, onReviewer, { explicit: true }));
  await expect
    .element(row)
    .toHaveAccessibleName("Review the parser, Unsent draft, M2 Codex Reviewer");
  await expect.element(row).toMatchTextContent("M2 Codex Reviewer");
});

it("heads each reply, for screen readers, with the agent of the run that wrote it", async () => {
  using _environment = installAgentEnvironment();
  await using _app = await renderThread("agent-thread");
  await expect.element(page.getByText("Context handoff", { exact: true })).toBeVisible();

  // The thread ran its first turn on Claude, then went to the reviewer agent: its reply names the
  // agent, and the earlier reply keeps Nabla's name.
  const authors = () =>
    [...document.querySelectorAll("h3.sr-only")]
      .map((heading) => heading.textContent)
      .filter((author) => author !== "You");
  await vi.waitFor(() => expect(authors()).toEqual(["Nabla", "M2 Codex Reviewer"]));
});

it("names the thread's agent in its header as in the sidebar, at the sidebar's size", async () => {
  using _environment = installAgentEnvironment();
  await using _app = await renderThread("agent-thread");

  const breadcrumb = page.getByRole("navigation", { name: "Thread breadcrumb" });
  const name = breadcrumb.getByText("M2 Codex Reviewer", { exact: true });
  await expect.element(name).toBeVisible();
  // One mark holds the face, the name and the harness's logo, as the sidebar row's does.
  const mark = name.element().closest("[data-nabla-thread-agent]")!;
  expect(mark.textContent).toBe("M2 Codex Reviewer");
  expect(agentMarks(mark, "M2 Codex Reviewer")).toEqual({ face: true, harness: "codex" });
  // Text the size of the sidebar rows' agent name, not a 10px label chip.
  expect(Number.parseFloat(getComputedStyle(name.element()).fontSize)).toBeGreaterThanOrEqual(12);
  await userEvent.hover(name);
  await vi.waitFor(() => expect(openPopupText()).toContain("M2 Codex Reviewer · GPT-5.5"));
});

it("keeps a short agent name whole in the header and cuts the long title beside it", async () => {
  using _environment = installAgentEnvironment();
  await using _app = await renderThread("long-title");
  await page.viewport(900, 700);

  const breadcrumb = page.getByRole("navigation", { name: "Thread breadcrumb" });
  const name = breadcrumb.getByText("M2 Codex Reviewer", { exact: true });
  await expect.element(name).toBeVisible();
  const cut = (element: Element) => element.scrollWidth > element.clientWidth;
  await vi.waitFor(() => expect(cut(breadcrumb.getByText(LONG_TITLE).element())).toBe(true));
  expect(cut(name.element())).toBe(false);
});

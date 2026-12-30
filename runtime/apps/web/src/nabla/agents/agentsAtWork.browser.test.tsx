import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import {
  NablaInstanceId,
  NodeId,
  ProviderDriverKind,
  ProviderInstanceId,
  RunId,
  ThreadId,
  TurnItemId,
  type NablaAgentsSnapshot,
  type OrchestrationV2Subagent,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
import { useThreadHasUnsentDraft } from "../../composerDraftStore";
// The thread route loads ChatView lazily; its first transform would eat the test's timeout.
import "~/components/ChatView";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { useRightPanelStore } from "~/rightPanelStore";
import { getRouter } from "~/router";
import {
  CLAUDE_PROVIDER,
  assistantItem,
  emitThreadEvent,
  dispatchedCommands,
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
  type FakeThread,
} from "../../../test/fakeEnvironment";
import { makeTestNablaHost, paintTheme } from "../../../test/nablaHost";
import { act, render } from "../../../test/render";
import { setNablaEmbedded } from "../nablaEmbedded";
import { setNablaHost, type NablaHost } from "../native/host";
import { resetNablaThreadDetailsStore } from "../nablaThreadDetails";

// The socket is the only fake layer; see test/appScenarios.renders.tsx.
vi.mock(
  "../../../../../packages/client-runtime/src/connection/driver.ts",
  async (importOriginal) => {
    const [actual, { fakeDriver }, Layer] = await Promise.all([
      importOriginal<{ readonly ConnectionDriver: Context.Key<unknown, FakeDriver> }>(),
      import("../../../test/fakeEnvironment"),
      import("effect/Layer"),
    ]);
    return { ...actual, layer: Layer.succeed(actual.ConnectionDriver, fakeDriver) };
  },
);
vi.mock(import("~/rpc/requestLatencyState"), async (original) => ({
  ...(await original()),
  trackRpcRequestSent: () => {},
}));

vi.mock("../../composerDraftStore", { spy: true });

const CLAUDE = ProviderInstanceId.make("claudeAgent");
const RESEARCHER = NablaInstanceId.make("nabla-researcher");
const MODEL = "claude-opus-4-6";
const AGENTS: NablaAgentsSnapshot = {
  revision: "agents-1",
  installed: [],
  agents: [
    {
      agentId: "researcher",
      instanceId: RESEARCHER,
      name: "Market Researcher",
      description: "",
      accentColor: null,
      baseDriver: "claudeAgent",
      homePath: null,
      model: MODEL,
      allowedModels: [],
      effort: null,
      runtimeModeCeiling: null,
      delegatable: true,
      enabled: true,
      builtIn: false,
      revision: 1,
      refusal: null,
    },
  ],
};

const member = AGENTS.agents[0]!;
const appLead = {
  ...member,
  agentId: "app_lead",
  instanceId: NablaInstanceId.make("nabla-app_lead"),
  name: "Nabla App Lead",
  profile_icon: "code",
};
const team = {
  ...member,
  agentId: "team--app",
  instanceId: NablaInstanceId.make("nabla-team--app"),
  name: "Nabla App",
  kind: "team" as const,
  teamId: "app",
  leadName: appLead.name,
};

function teamThreads() {
  const first = put("app", "app-reader", "Read the code", "running", { instance: RESEARCHER });
  const second = put("app", "app-tests", "Run tests", "completed");
  const thread = threadWithHistory("app", 1, { instanceId: team.instanceId, model: MODEL });
  return [{ ...thread, subagents: [first.record, second.record] }, first.thread, second.thread];
}

const NOW = Date.parse("2026-12-23T09:00:00Z");
const ago = (seconds: number) => DateTime.makeUnsafe(NOW - seconds * 1000);

type Status = "running" | "completed" | "failed";

/** An agent `lead` put to work: its thread, the lead's record of it and the line that says so. */
function put(
  lead: string,
  id: string,
  title: string,
  status: Status,
  input: {
    readonly instance?: ProviderInstanceId;
    readonly progress?: string;
    readonly result?: string;
    readonly subagents?: ReadonlyArray<OrchestrationV2Subagent>;
  } = {},
) {
  const instance = input.instance ?? CLAUDE;
  const native = instance === CLAUDE;
  const runId = RunId.make(`${lead}-run-0`);
  const live = status === "running";
  const own = threadWithHistory(id, 1, { instanceId: instance, model: MODEL });
  const thread: FakeThread = {
    ...own,
    title,
    subagents: input.subagents ?? [],
    shell: {
      lineage: {
        rootThreadId: ThreadId.make("lead"),
        parentThreadId: ThreadId.make(lead),
        relationshipToParent: "subagent",
      },
      createdBy: "agent",
      creationSource: native ? "provider" : "mcp",
      status,
      ...(live ? { activityRunStatus: "running", activityRunStartedAt: ago(65) } : {}),
    },
  };
  const task = {
    origin: native ? ("provider_native" as const) : ("app_owned" as const),
    driver: ProviderDriverKind.make("claudeAgent"),
    providerInstanceId: instance,
    childThreadId: thread.id,
    prompt: `${title}, then report back`,
    title,
    ...(input.progress === undefined ? {} : { progress: input.progress }),
    result: input.result ?? null,
    startedAt: ago(65),
    completedAt: live ? null : ago(24),
    updatedAt: ago(24),
  };
  const record: OrchestrationV2Subagent = {
    ...task,
    id: NodeId.make(`${id}-node`),
    threadId: ThreadId.make(lead),
    runId,
    parentNodeId: NodeId.make(`${lead}-root`),
    createdBy: "agent",
    providerThreadId: null,
    nativeTaskRef: native ? { driver: task.driver, nativeId: id, strength: "strong" } : null,
    model: MODEL,
    status,
  };
  const line: OrchestrationV2TurnItem = {
    ...task,
    id: TurnItemId.make(`${id}-item`),
    type: "subagent",
    threadId: ThreadId.make(lead),
    runId,
    nodeId: null,
    providerThreadId: null,
    providerTurnId: null,
    nativeItemRef: null,
    parentItemId: null,
    ordinal: 1,
    status,
    subagentId: record.id,
  };
  return { thread, record, line };
}

/** A turn that still runs, with the lines it wrote so far. */
function leadThread(
  lines: ReadonlyArray<OrchestrationV2TurnItem>,
  subagents: ReadonlyArray<OrchestrationV2Subagent>,
): FakeThread {
  const thread = threadWithHistory("lead", 1, { instanceId: CLAUDE, model: MODEL });
  const [question] = thread.items;
  return {
    ...thread,
    title: "Find why people are signed out",
    runs: thread.runs.map((run) => ({
      ...run,
      status: "running",
      startedAt: ago(70),
      completedAt: null,
    })),
    items: [question!, ...lines].map((item, ordinal) => ({ ...item, ordinal })),
    subagents,
    shell: {
      status: "running",
      activeRunId: RunId.make("lead-run-0"),
      activityRunStatus: "running",
      activityRunStartedAt: ago(70),
    },
  };
}

/** Nabla's Chat on the lead's thread, from this window size on. */
async function openLead(
  threads: ReadonlyArray<FakeThread>,
  size: readonly [number, number],
  host: Partial<NablaHost> = {},
  id = "lead",
) {
  localStorage.clear();
  const stack = new AsyncDisposableStack();
  stack.use(
    installFakeEnvironment([...threads, ...teamThreads()], {
      acceptCommands: true,
      providers: [
        CLAUDE_PROVIDER,
        { ...CLAUDE_PROVIDER, instanceId: RESEARCHER, displayName: "Market Researcher" },
      ],
      nablaAgents: { ...AGENTS, agents: [...AGENTS.agents, appLead, team] },
    }),
  );
  const settings = getClientSettings();
  stack.defer(() => {
    __setClientSettingsForTests(settings);
    setNablaHost(null);
    setNablaEmbedded(false);
    resetNablaThreadDetailsStore();
    useRightPanelStore.setState(useRightPanelStore.getInitialState(), true);
    paintTheme("light");
    localStorage.clear();
  });
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  setNablaHost(makeTestNablaHost(host));
  setNablaEmbedded(true);
  paintTheme("light");
  await page.viewport(...size);
  const router = getRouter(createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${id}`] }));
  await router.load();
  // AppRoot brings its own router.
  stack.use(await render(<AppRoot router={router} />, { router: false }));
  // Not a locator: the first match is a copy nobody sees.
  await vi.waitFor(() => expect(document.body.innerText).toContain(`${id}: question 0`), 10_000);
  return Object.assign(stack, { router });
}

/** The lead put three agents to work; the first of them put one to work itself. */
function crewThreads() {
  const search = put("reader", "reader-search", "Search the session code", "running", {
    progress: "Reading src/auth/session.ts",
  });
  const reader = put("lead", "reader", "Read the sign-in code", "running", {
    instance: RESEARCHER,
    progress: "Comparing two readers of the session",
    subagents: [search.record],
  });
  const tests = put("lead", "tests", "Run the sign-in tests", "running", {
    progress: "npm run test -- login",
  });
  const logs = put("lead", "logs", "Read last month's logs", "failed", {
    result: "The log server did not answer.",
  });
  const crew = [reader, tests, logs];
  return [
    leadThread(
      crew.map((agent) => agent.line),
      crew.map((agent) => agent.record),
    ),
    ...crew.map((agent) => agent.thread),
    search.thread,
  ];
}

const card = () => page.getByRole("region", { name: "Agents", exact: true });
const one = <T extends Element = HTMLElement>(selector: string) =>
  document.querySelector<T>(selector);
const texts = (root: ParentNode | null, selector: string) =>
  [...(root?.querySelectorAll(selector) ?? [])].map((node) => node.textContent);

it("names a team's lead on the turn and opens all its members by keyboard", async () => {
  await using _app = await openLead(crewThreads(), [1440, 900], {}, "app");
  const menu = page.getByRole("button", {
    name: /Thread actions for .*Nabla App Lead, leads Nabla App/,
  });
  await expect.element(menu).toBeVisible();
  await expect.element(menu.getByText("Leads Nabla App")).toBeVisible();
  const turn = one("[data-nabla-turn-header]")!;
  expect(turn.textContent).toContain("Nabla App Lead");
  expect(turn.textContent?.match(/Nabla App/g)).toHaveLength(1);
  expect(turn.textContent).toContain("Opus 4.6");
  expect(turn.querySelector('[data-profile-icon="code"]')).not.toBeNull();
  const members = page.getByRole("button", { name: "Show 2 members of Nabla App" });
  await expect.element(members).toBeVisible();
  expect(members.element().querySelector("[data-nabla-agents-faces]")?.childElementCount).toBe(2);
  await page.viewport(390, 844);
  await expect.element(menu.getByText(appLead.name)).toBeVisible();
  await expect.element(menu.getByText("Leads Nabla App")).not.toBeVisible();
  await vi.waitFor(() =>
    expect(one("[data-nabla-agents-trigger]")?.getBoundingClientRect().width).toBe(0),
  );
  await page.viewport(1440, 900);
  await expect.element(members).toBeVisible();
  members.element().focus();
  await userEvent.keyboard("{Enter}");
  await vi.waitFor(() => expect(one("[data-nabla-agents-all]")).not.toBeNull());
});

it("does not render the team sidebar row again for streamed reply text", async () => {
  await using _app = await openLead(crewThreads(), [1440, 900], {}, "app");
  const id = ThreadId.make("app");
  // This hook runs once per card render, even if the compiler reuses its face.
  const renders = () =>
    vi.mocked(useThreadHasUnsentDraft).mock.calls.filter(([ref]) => ref.threadId === id).length;
  await vi.waitFor(() => expect(renders()).toBeGreaterThan(0));
  const update = (text: string) =>
    act(() =>
      emitThreadEvent(id, {
        type: "turn-item.updated",
        payload: assistantItem(id, RunId.make("app-run-0"), "app-assistant-0", 1, text, true),
      }),
    );
  await update("Checking files");
  await expect.element(page.getByText("Checking files", { exact: true })).toBeVisible();
  const before = renders();
  await update("Checking files and tests");
  await update("Checking files and tests for regressions");
  await expect
    .element(page.getByText("Checking files and tests for regressions", { exact: true }))
    .toBeVisible();
  expect(renders()).toBe(before);
});

it("shows the agents of a turn beside its chat, and one's conversation in the panel", async () => {
  await using app = await openLead(crewThreads(), [1440, 900]);

  // In the conversation: how many work, then each by its name, what it does and how it stands.
  const group = page.getByRole("region", { name: "Working with 3 agents" });
  await expect.element(group).toBeVisible();
  expect(texts(group.element(), "[data-nabla-crew-who]")).toEqual([
    "Market Researcher",
    "Run the sign-in tests",
    "Read last month's logs",
  ]);
  expect(texts(group.element(), "[data-nabla-crew-end]").at(-1)).toBe("Failed");

  // Beside it: the same agents in a card of their own, though nobody opened the thread's details.
  await expect.element(card()).toBeVisible();
  await expect
    .element(card().getByRole("button", { name: "Market Researcher: Read the sign-in code" }))
    .toBeVisible();
  expect(one("[data-nabla-agents-trigger]")).toBeNull();

  // Details: all of them in the panel, which takes the card's place, with what each is at and
  // the agents it put to work itself.
  await userEvent.click(group.getByRole("button", { name: "Details" }));
  await expect.element(page.getByRole("button", { name: "Close Agents" })).toBeVisible();
  await vi.waitFor(() => expect(one("[data-nabla-agents-card]")).toBeNull());
  const all = () => one("[data-nabla-agents-all]");
  await vi.waitFor(() =>
    expect(texts(all(), "[data-nabla-crew-name]")).toEqual([
      "Market Researcher",
      "Search the session code",
      "Run the sign-in tests",
      "Read last month's logs",
    ]),
  );
  expect(texts(all(), '[data-nabla-crew-line="news"]')).toContain("The log server did not answer.");

  // One of them: its conversation, headed by who it is, with the way back and its own page. The
  // conversation beside the panel names the same agents, so the click is on the panel's row.
  const pick = (name: string) =>
    userEvent.click(page.elementLocator(all()!).getByRole("button", { name }));
  await pick("Market Researcher: Read the sign-in code");
  const pane = () => one("[data-nabla-agents-one]");
  await vi.waitFor(() => expect(pane()?.textContent).toContain("reader: question 0"));
  const head = one("[data-nabla-agents-head]")!;
  expect(texts(head, "h3")).toEqual(["Market Researcher"]);
  expect(texts(head, "[data-nabla-crew-line]")).toEqual(["Read the sign-in code"]);
  await expect.element(page.getByRole("button", { name: "Stop Market Researcher" })).toBeVisible();
  await userEvent.click(page.getByRole("button", { name: "All agents" }));
  await vi.waitFor(() => expect(all()).not.toBeNull());

  // An agent that another agent put to work opens the same way, and as a thread of its own.
  await pick("Search the session code");
  await vi.waitFor(() => expect(pane()?.textContent).toContain("reader-search: question 0"));
  await userEvent.click(page.getByRole("button", { name: "Open as a thread" }));
  await vi.waitFor(() =>
    expect(app.router.state.location.pathname).toBe(`/${ENVIRONMENT_ID}/reader-search`),
  );
  expect(dispatchedCommands().filter((command) => command.type !== "thread.visit")).toEqual([]);
});

it("puts the card of agents away until the header's faces ask for them", async () => {
  await using _app = await openLead(crewThreads(), [1440, 900]);
  await expect.element(card()).toBeVisible();
  await userEvent.click(card().getByRole("button", { name: "Close" }));
  await vi.waitFor(() => expect(one("[data-nabla-agents-card]")).toBeNull());

  const trigger = page.getByRole("button", { name: "Show agents (2 working)" });
  await expect.element(trigger).toBeVisible();
  await userEvent.click(trigger);
  await vi.waitFor(() => expect(one("[data-nabla-agents-all]")).not.toBeNull());
  // The panel says it now, so the header does not.
  expect(one("[data-nabla-agents-trigger]")).toBeNull();
});

it("names who is at work in the header of a chat too narrow for the card", async () => {
  await using _app = await openLead(crewThreads(), [390, 844]);
  await expect.element(page.getByRole("button", { name: "Show agents (2 working)" })).toBeVisible();
  expect(one("[data-nabla-agents-card]")).toBeNull();
});

it("follows a team run where an agent asked for it, and opens what the person picks", async () => {
  const listeners = new Set<() => void>();
  const step = (id: string, title: string, name: string, over: object = {}) => ({
    id,
    title,
    name,
    agentId: "researcher",
    driver: "claudeAgent",
    state: "idle",
    now: "",
    seconds: 0,
    since: null,
    ...over,
  });
  let run: unknown = { state: "asked", word: "", team: "Release team", runId: null, agents: [] };
  const tell = (next: unknown) =>
    act(() => {
      run = next;
      for (const listener of listeners) listener();
    });
  const review = vi.fn<(requestId: string) => void>();
  const TeamRun = (props: { runId: string; asked: { step: string | null } }) => (
    <p>{`${props.runId} at ${props.asked.step ?? "whoever works"}`}</p>
  );
  const ask = (id: string): OrchestrationV2TurnItem => ({
    id: TurnItemId.make(`ask-${id}`),
    type: "dynamic_tool",
    threadId: ThreadId.make("lead"),
    runId: RunId.make("lead-run-0"),
    nodeId: null,
    providerThreadId: null,
    providerTurnId: null,
    nativeItemRef: null,
    parentItemId: null,
    ordinal: 1,
    status: "completed",
    title: null,
    startedAt: ago(60),
    completedAt: ago(59),
    updatedAt: ago(59),
    toolName: "mcp__nabla-engine__nabla_team_run",
    input: { teamId: "release", task: "Check 0.42" },
    output: { requestId: id, status: "pending_approval" },
  });
  await using _app = await openLead(
    [leadThread([ask("task-1"), ask("task-gone")], [])],
    [1440, 900],
    {
      views: { inbox: () => null, tasks: () => null, team: null, teamRun: TeamRun },
      teamRuns: {
        follow: (requestId) => ({
          current: () => (requestId === "task-1" ? run : null),
          subscribe: (listener) => {
            listeners.add(listener);
            return () => listeners.delete(listener);
          },
        }),
        review,
      },
    },
  );

  // It waits for the person. The card approves nothing itself.
  const asked = page.getByRole("region", { name: "Release team waits for your approval" });
  await expect.element(asked).toBeVisible();
  await userEvent.click(asked.getByRole("button", { name: "Review" }));
  expect(review.mock.calls).toEqual([["task-1"]]);
  // A request Nabla does not know, such as one of a deleted Task, stays one plain line.
  await expect.element(page.getByText("Asked for a team run", { exact: true })).toBeVisible();

  await tell({
    state: "running",
    word: "",
    team: "Release team",
    runId: "run-1",
    agents: [
      step("read", "Read the changes", "Market Researcher", { state: "done", seconds: 74 }),
      step("notes", "Write the notes", "Market Researcher", {
        state: "running",
        now: "Reading CHANGELOG.md",
        since: NOW - 38_000,
      }),
      step("ship", "Approve the release", "You", { agentId: null, driver: null, state: "waiting" }),
    ],
  });
  const working = page.getByRole("region", { name: "Working with Release team" });
  await expect.element(working).toBeVisible();
  expect(texts(working.element(), "[data-nabla-work-target]")).toEqual([
    "Read the changes",
    "Reading CHANGELOG.md",
    "Approve the release",
  ]);
  expect(texts(working.element(), "[data-nabla-crew-end]").at(-1)).toBe("Needs you");

  // Details follows whoever works; a line opens that step. Both use the run's one tab.
  await userEvent.click(working.getByRole("button", { name: "Details" }));
  await expect.element(page.getByText("run-1 at whoever works")).toBeVisible();
  await userEvent.click(one('[data-nabla-team-step="notes"]')!);
  await expect.element(page.getByText("run-1 at notes")).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Close Release team" })).toBeVisible();

  await tell({ state: "closed", word: "Expired", team: "Release team", runId: null, agents: [] });
  const closed = page.getByRole("region", { name: "Asked for Release team" });
  await expect.element(closed.getByText("Expired", { exact: true })).toBeVisible();
});

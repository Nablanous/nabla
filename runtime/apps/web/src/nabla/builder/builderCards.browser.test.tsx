import "~/index.css";
import {
  type NablaAgentsSnapshot,
  type NablaBuildAgentInput,
  type NablaBuildCapabilityInput,
  type NablaBuildSwarmInput,
  type NablaBuildTestInput,
  type NablaBuildToolName,
  type NablaEngineAgent,
  MessageId,
  NablaInstanceId,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import { createMemoryHistory } from "@tanstack/react-router";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import { BoxIcon } from "lucide-react";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The thread loads both lazily; importing them here keeps their first transform out of test timeouts.
import "~/components/ChatView";
import "./BuildCard";
import "../inlineCard/CapabilityCards";
import { useComposerDraftStore } from "~/composerDraftStore";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import { appAtomRegistry } from "~/rpc/atomRegistry";
import {
  CLAUDE_PROVIDER,
  ENVIRONMENT_ID,
  assistantItem,
  dispatchedCommands,
  emitThreadEvent,
  installFakeEnvironment,
  rejectPendingCommand,
  runningRun,
  threadWithHistory,
  userItem,
  type FakeDriver,
} from "../../../test/fakeEnvironment";
import { makeTestNablaHost } from "../../../test/nablaHost";
import { render } from "../../../test/render";
import { takeChatRequest } from "../chatRequestOrder";
import type { NablaApp, NablaAppStatus } from "../connectApps/appConnections";
import { nablaAgentsAtom } from "../nablaAgents";
import { setNablaEmbedded } from "../nablaEmbedded";
import { setNablaHost } from "../native/host";
import {
  createNablaBuildDraftOpener,
  createNablaPromptDraftOpener,
  formatBuildAgentPrompt,
} from "../openBuildDraft";
import { replyPrefix } from "./buildCard.logic";
import { ASK_PREFIX, AWAY_PREFIX } from "./buildItem";
import type {
  BuilderBase,
  NablaBuilder,
  NablaProviderHost,
  NablaSwarmHost,
  NablaTestHost,
  ProviderLook,
  SwarmAsk,
  SwarmCrew,
  SwarmLook,
  SwarmRun,
  TestPlan,
  TestRun,
} from "./builderHost";
import { cardProgressAtom } from "./useBuildCard";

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

const openCreatedAgent = vi.hoisted(() => vi.fn());
const makeOpener = vi.hoisted(() => vi.fn());
vi.mock(import("../openAgent"), () => ({
  createNablaAgentOpener: (_router, options) => {
    makeOpener(options);
    return openCreatedAgent;
  },
}));
const receiptFor = (agentId: string) => ({
  agentId,
  instanceId: "nabla-" + agentId,
  defaultProjectId: null,
  chatAvailable: true,
});

const AGENT: NablaBuildAgentInput = {
  agents: [
    {
      id: "cad_designer",
      name: "CAD Designer",
      description: "브래킷과 하우징을 설계하고 출력용 파일을 내보냅니다.",
      instructions: "치수는 mm 로 적고, 벽 두께는 2 mm 이상으로 잡습니다.",
      access: "edits",
      newTools: [
        {
          id: "tag_part",
          name: "Tag part",
          description: "Label a part",
          operation: "template",
          expression: "#{{part}}",
        },
      ],
      newSkills: [
        {
          name: "bracket_design",
          title: "Bracket design",
          icon: "ruler",
          description: "Designs a printable bracket.",
          whenToUse: "When a part holds another part.",
          tools: "Fusion",
          task: "Design the bracket.",
          procedure: "1. Read the load.\n2. Sketch.\n3. Export.",
          checks: "Wall is at least 2 mm.",
        },
      ],
      tools: ["filesystem"],
      apps: [{ id: "fusion", name: "Fusion" }],
    },
  ],
};

/** The same agent without parts of its own, for a test of where it runs. */
const PLAIN_AGENT = {
  id: "cad_designer",
  name: "CAD Designer",
  description: "Designs brackets.",
  instructions: "Write every size in mm.",
  access: "edits",
} satisfies NablaBuildAgentInput["agents"][number];

/** The same agent as Nabla lists it once it is saved. */
const SAVED_AGENT = {
  agentId: "cad_designer",
  instanceId: NablaInstanceId.make("nabla-cad_designer"),
  name: "CAD Designer",
  description: "",
  accentColor: null,
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-opus-4-6",
  allowedModels: [],
  effort: null,
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 1,
  refusal: null,
} satisfies NablaEngineAgent;

/** A value Nabla owns and changes. */
function hostValue<T>(first: T) {
  let value = first;
  const listeners = new Set<() => void>();
  return {
    current: () => value,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    set: (next: T) => {
      value = next;
      for (const listener of listeners) listener();
    },
  };
}

/** What Nabla reads for a card, which takes a Retry if the first read fails. */
function hostRead<T>(data: T, { fails = false } = {}) {
  const read = hostValue<{ readonly phase: "ready" | "failed"; readonly data: T | null }>(
    fails ? { phase: "failed", data: null } : { phase: "ready", data },
  );
  return { ...read, retry: () => read.set({ phase: "ready", data }) };
}

/** Nabla Integrations as the builder sees it: Fusion, which ends as given for an agent that exists. */
function makeTestApps(outcome: NablaAppStatus, exists: (agentId: string) => boolean) {
  const catalog = hostValue<ReadonlyArray<NablaApp>>([
    {
      id: "fusion",
      name: "Fusion",
      icon: BoxIcon,
      category: "Design",
      capabilities: ["cad"],
      unavailable: null,
      connected: false,
      agents: {},
    },
  ]);
  return {
    catalog,
    connect: vi.fn<NablaBuilder["apps"]["connect"]>(async (targets) => {
      catalog.set(
        catalog.current().map((app) => ({
          ...app,
          agents: Object.fromEntries(
            targets
              .filter(({ appId }) => appId === app.id)
              .map(({ agentId }) => [
                agentId,
                exists(agentId)
                  ? outcome
                  : { state: "failed", code: "error", reason: "Agent not found" },
              ]),
          ),
        })),
      );
    }),
    detach: async () => {},
    openMarketplace: () => {},
    tools: async () => null,
  } satisfies NablaBuilder["apps"];
}

/** Nabla's side of the cards. */
function makeTestBuilder(
  app: NablaAppStatus = { state: "connected" },
  reads: { readonly fails?: boolean } = {},
) {
  const agentIds = new Set<string>();
  const saved = hostRead(
    { team: { id: "bracket", name: "Bracket", lead: null, nodes: [] }, workflow: undefined },
    reads,
  );
  return {
    bases: hostRead<ReadonlyArray<BuilderBase>>(
      [
        {
          id: "claude",
          name: "Claude Code",
          driver: "claudeAgent",
          ready: true,
          models: [
            { id: "claude-opus-4-6", name: "Claude Opus 4.6", efforts: ["low", "high"] },
            { id: "claude-sonnet-4-6", name: "Claude Sonnet 4.6", efforts: ["low", "high"] },
          ],
        },
      ],
      reads,
    ),
    saved: () => saved,
    saveAgent: vi.fn<NablaBuilder["saveAgent"]>(async ({ id }) => {
      agentIds.add(id);
      return receiptFor(id);
    }),
    matchesAgent: vi.fn<NonNullable<NablaBuilder["matchesAgent"]>>(async ({ id }) =>
      agentIds.has(id),
    ),
    saveTeam: vi.fn<NonNullable<NablaBuilder["saveTeam"]>>(async () => {}),
    saveWorkflow: vi.fn<NablaBuilder["saveWorkflow"]>(async () => {}),
    saveEval: async () => {},
    attachEval: async () => {},
    apps: makeTestApps(app, (agentId) => agentIds.has(agentId)),
  } satisfies NablaBuilder;
}

/**
 * Opens a chat inside Nabla whose agent just showed a card: the one for `AGENT` unless it says, or a
 * finished `nabla-capability` answer.
 */
async function openCard(
  stack: DisposableStack,
  name: string,
  builder: NablaBuilder,
  options: {
    readonly tool?: NablaBuildToolName;
    readonly input?: unknown;
    readonly capability?: NablaBuildCapabilityInput;
    readonly recordedReply?: string;
    readonly queuedReplies?: ReadonlyArray<string>;
    readonly holdCommand?: () => boolean;
    readonly nablaAgents?: NablaAgentsSnapshot;
  } = {},
) {
  const thread = threadWithHistory(`thread-build-${name}`, 1);
  const message = assistantItem(
    thread.id,
    thread.runs[0]!.id,
    `card-${name}`,
    10,
    options.capability
      ? "```nabla-capability\n" + JSON.stringify(options.capability) + "\n```"
      : "",
  );
  const { type: _type, messageId: _id, text: _text, streaming: _streaming, ...base } = message;
  const card: OrchestrationV2TurnItem = options.capability
    ? message
    : {
        ...base,
        type: "dynamic_tool",
        toolName: `mcp__nabla-engine__${options.tool ?? "nabla_build_agent"}`,
        input: options.input ?? AGENT,
        output: { shown: true },
      };
  stack.defer(() => {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith("nabla:inline-card:")) localStorage.removeItem(key);
    }
  });
  const queuedRuns = (options.queuedReplies ?? []).map((messageId, index) => ({
    ...runningRun(thread.id, `queued-${index}`, index + 2, messageId),
    status: "queued" as const,
  }));
  const recorded = options.recordedReply
    ? [
        userItem(
          thread.id,
          thread.runs[0]!.id,
          `${replyPrefix(card.id)}1`,
          11,
          options.recordedReply,
        ),
      ]
    : [];
  stack.use(
    installFakeEnvironment(
      [
        {
          ...thread,
          runs: [...thread.runs, ...queuedRuns],
          items: [...thread.items, card, ...recorded],
        },
      ],
      {
        providers: [CLAUDE_PROVIDER],
        acceptCommands: true,
        ...(options.holdCommand && { holdCommand: options.holdCommand }),
        ...(options.nablaAgents && { nablaAgents: options.nablaAgents }),
      },
    ),
  );
  // The agent list outlives a test, and this one may have another.
  appAtomRegistry.refresh(nablaAgentsAtom(ENVIRONMENT_ID));
  const settings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(settings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  stack.defer(() => {
    setNablaHost(null);
    setNablaEmbedded(false);
  });
  setNablaHost(makeTestNablaHost({ builder }));
  setNablaEmbedded(true);
  const router = getRouter(
    createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${thread.id}`] }),
  );
  await router.load();
  return router;
}

const replies = () =>
  dispatchedCommands().flatMap((command) =>
    command.type === "message.dispatch" ? [command.text] : [],
  );

const create = page.getByRole("button", { name: "Create" });
const retry = page.getByRole("button", { name: "Retry" });
const details = page.getByRole("button", { name: / · Details$/ });

/** Changes what a new agent runs with, on the last line of its card. */
const choose = async (control: "Model" | "Effort", option: string) => {
  await page.getByRole("button", { name: new RegExp(`^${control}: `) }).click();
  await page.getByRole("menuitemradio", { name: option, exact: true }).click();
};

const teamPlan = {
  id: "editors",
  name: "Editors",
  goal: "Review a draft.",
  lead: "editor",
  members: [
    { agent: "writer", role: "Writer" },
    { agent: "editor", role: "Reviewer" },
  ],
  workflow: {
    id: "publish",
    name: "Publish",
    description: "Prepare a draft.",
    steps: [
      { id: "draft", name: "Draft", agent: "writer", task: "Write" },
      { id: "facts", name: "Facts", agent: "editor", task: "Check", after: [] },
      { id: "edit", name: "Edit", agent: "editor", task: "Revise", after: ["draft", "facts"] },
      { id: "send", name: "Send", agent: "writer", task: "Submit" },
    ],
  },
};

const structureButton = (kind: "team" | "workflow", name: string) =>
  page
    .elementLocator(
      document.querySelector<HTMLElement>(`[data-nabla-inline-card="${kind}_create"]`)!,
    )
    .getByRole("button", { name, exact: true });

const structureKey = (name: string) =>
  "nabla:inline-card:structure:v1:" +
  JSON.stringify([ENVIRONMENT_ID, `thread-build-${name}`, `card-${name}`, "editors", "publish"]);

// 같은 출처의 다른 창이 잠금을 쥐고 있을 때, 저장 알림을 아직 못 받은 화면에서도 누를 수 있다.
it("serializes stale cancellations behind a team save in another tab and sends one reply", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const name = "other-tab";
  const router = await openCard(stack, name, builder, {
    tool: "nabla_build_team",
    input: teamPlan,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "Cancel Editors" })).toBeVisible();
  const other = document.body.appendChild(document.createElement("iframe"));
  stack.defer(() => other.remove());
  const tab = other.contentWindow!;
  const key = structureKey(name);
  await tab.navigator.locks.request(key, async () => {
    await structureButton("team", "Cancel Editors").click();
    await structureButton("workflow", "Cancel Publish").click();
    expect(replies()).toEqual([]);
    tab.localStorage.setItem(key, JSON.stringify({ team: "succeeded" }));
  });
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Editors  ✕ Publish"]));
  await tab.navigator.locks.request(key, () => {
    expect(JSON.parse(tab.localStorage.getItem(key)!)).toEqual({
      team: "succeeded",
      workflow: "declined",
      sent: expect.stringContaining(replyPrefix(`card-${name}`)),
    });
  });
  expect(statusOf("editors")).toBe("succeeded");
  expect(statusOf("publish")).toBe("declined");
  expect(builder.saveTeam).not.toHaveBeenCalled();
  expect(builder.saveWorkflow).not.toHaveBeenCalled();
  expect(replies()).toHaveLength(1);
});

it("does not resend an answer accepted by another tab while its timeline is still catching up", async () => {
  using stack = new DisposableStack();
  const key = structureKey("racing-reply");
  const decisions = { team: "succeeded", workflow: "declined" };
  localStorage.setItem(key, JSON.stringify(decisions));
  const router = await openCard(stack, "racing-reply", makeTestBuilder(), {
    tool: "nabla_build_team",
    input: teamPlan,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const retryReply = page.getByRole("button", { name: "Send reply" });
  await expect.element(retryReply).toBeVisible();
  const other = document.body.appendChild(document.createElement("iframe"));
  stack.defer(() => other.remove());
  const tab = other.contentWindow!;
  await tab.navigator.locks.request(key, async () => {
    await retryReply.click();
    tab.localStorage.setItem(key, JSON.stringify({ ...decisions, sent: true }));
  });
  await tab.navigator.locks.request(key, () => {});
  await expect.element(retryReply).not.toBeInTheDocument();
  expect(replies()).toEqual([]);
});

it("restores a saved team on a fresh timeline and answers only for the remaining workflow", async () => {
  using stack = new DisposableStack();
  localStorage.setItem(structureKey("reload-team"), JSON.stringify({ team: "succeeded" }));
  const builder = makeTestBuilder();
  const router = await openCard(stack, "reload-team", builder, {
    tool: "nabla_build_team",
    input: teamPlan,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "Cancel Publish" })).toBeVisible();
  expect(statusOf("editors")).toBe("succeeded");
  expect(capabilityCard("editors")?.textContent).toContain("Created");
  expect(page.getByRole("button", { name: "Cancel Editors" }).query()).toBeNull();
  await structureButton("workflow", "Cancel Publish").click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Editors  ✕ Publish"]));
  expect(builder.saveTeam).not.toHaveBeenCalled();
  expect(builder.saveWorkflow).not.toHaveBeenCalled();
});

it("keeps the decision locked from the first write until the reply is accepted", async () => {
  using stack = new DisposableStack();
  const key = structureKey("save-owner");
  const builder = makeTestBuilder();
  let finish!: () => void;
  builder.saveTeam.mockReturnValueOnce(
    new Promise<void>((resolve) => {
      finish = resolve;
    }),
  );
  const router = await openCard(stack, "save-owner", builder, {
    tool: "nabla_build_team",
    input: teamPlan,
    holdCommand: () => replies().length === 1,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Cancel Publish" }).click();
  await vi.waitFor(() => expect(statusOf("publish")).toBe("declined"));
  await structureButton("team", "Create team").click();
  await vi.waitFor(() => expect(builder.saveTeam).toHaveBeenCalledTimes(1));
  const other = document.body.appendChild(document.createElement("iframe"));
  stack.defer(() => other.remove());
  const tab = other.contentWindow!;
  const isLocked = () => tab.navigator.locks.request(key, { ifAvailable: true }, (lock) => !lock);
  expect(await isLocked()).toBe(true);
  expect(JSON.parse(tab.localStorage.getItem(key)!)).toEqual({
    workflow: "declined",
    working: "team",
  });
  finish();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Editors  ✕ Publish"]));
  expect(await isLocked()).toBe(true);
  await rejectPendingCommand("Not connected");
  await page.getByRole("button", { name: "Send reply" }).click();
  await vi.waitFor(() => expect(replies()).toHaveLength(2));
  await tab.navigator.locks.request(key, () => {
    expect(JSON.parse(tab.localStorage.getItem(key)!)).toEqual({
      team: "succeeded",
      workflow: "declined",
      sent: expect.stringContaining(replyPrefix("card-save-owner")),
    });
  });
  expect(builder.saveTeam).toHaveBeenCalledTimes(1);
});

it("allows a decision again after the saving tab closes without keeping a stale spinner", async () => {
  using stack = new DisposableStack();
  localStorage.setItem(
    structureKey("abandoned"),
    JSON.stringify({ team: "succeeded", working: "workflow" }),
  );
  const router = await openCard(stack, "abandoned", makeTestBuilder(), {
    tool: "nabla_build_team",
    input: teamPlan,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Cancel Publish" }).click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Editors  ✕ Publish"]));
});

it.each(["team", "workflow"] as const)(
  "restores a saved standalone %s and offers only its missing reply",
  async (kind) => {
    using stack = new DisposableStack();
    const name = `standalone-${kind}`;
    const builder = makeTestBuilder();
    const { workflow, ...team } = teamPlan;
    const teamOnly = kind === "team";
    const key =
      "nabla:inline-card:structure:v1:" +
      JSON.stringify([
        ENVIRONMENT_ID,
        `thread-build-${name}`,
        `card-${name}`,
        teamOnly ? team.id : null,
        teamOnly ? null : workflow.id,
      ]);
    localStorage.setItem(key, JSON.stringify({ working: kind }));
    const router = await openCard(
      stack,
      name,
      { ...builder, matchesStructure: async () => true },
      {
        tool: teamOnly ? "nabla_build_team" : "nabla_build_workflow",
        input: teamOnly ? team : workflow,
      },
    );
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const send = page.getByRole("button", { name: "Send reply" });
    await expect.element(send, { timeout: 2500 }).toBeVisible();
    expect(create.query()).toBeNull();
    expect(page.getByRole("button", { name: /^Cancel / }).query()).toBeNull();
    await send.click();
    await vi.waitFor(() => expect(replies()).toEqual([teamOnly ? "✓ Editors" : "✓ Publish"]));
    expect(builder.saveTeam).not.toHaveBeenCalled();
    expect(builder.saveWorkflow).not.toHaveBeenCalled();
  },
);

it("opens a chat with a new team from its card, in the project of the chat that made it", async () => {
  using stack = new DisposableStack();
  const { workflow: _workflow, ...team } = teamPlan;
  const router = await openCard(stack, "try-team", makeTestBuilder(), {
    tool: "nabla_build_team",
    input: team,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const createTeam = structureButton("team", "Create team");
  await expect.element(createTeam).toBeVisible();
  expect(page.getByRole("button", { name: "Try it" }).query()).toBeNull();
  await createTeam.click();
  await page.getByRole("button", { name: "Try it" }).click();
  expect(openCreatedAgent).toHaveBeenLastCalledWith("team--editors");
  expect(makeOpener).toHaveBeenLastCalledWith(
    expect.objectContaining({
      from: { environmentId: ENVIRONMENT_ID, threadId: "thread-build-try-team" },
    }),
  );
});

it("verifies an interrupted save again when the first lookup failed", async () => {
  using stack = new DisposableStack();
  const name = "recheck-team";
  const builder = makeTestBuilder();
  const matchesStructure = vi.fn(async () => true).mockRejectedValueOnce(new Error("Offline"));
  localStorage.setItem(
    structureKey(name),
    JSON.stringify({ working: "team", workflow: "declined" }),
  );
  const router = await openCard(
    stack,
    name,
    { ...builder, matchesStructure },
    {
      tool: "nabla_build_team",
      input: teamPlan,
    },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(retry).toBeVisible();
  expect(page.getByRole("button", { name: "Cancel Editors" }).query()).toBeNull();
  await retry.click();
  await expect.element(page.getByRole("button", { name: "Send reply" })).toBeVisible();
  expect(statusOf("editors")).toBe("succeeded");
  expect(builder.saveTeam).not.toHaveBeenCalled();
  expect(replies()).toEqual([]);
});

it("recovers a committed team when the tab closed during the list refresh", async () => {
  using stack = new DisposableStack();
  const name = "closed-after-commit";
  const builder = makeTestBuilder();
  const matchesStructure = vi.fn(async () => true);
  localStorage.setItem(structureKey(name), JSON.stringify({ working: "team" }));
  const router = await openCard(
    stack,
    name,
    { ...builder, matchesStructure },
    {
      tool: "nabla_build_team",
      input: teamPlan,
    },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "Cancel Publish" })).toBeVisible();
  expect(statusOf("editors")).toBe("succeeded");
  expect(matchesStructure).toHaveBeenCalledTimes(1);
  expect(page.getByRole("button", { name: "Cancel Editors" }).query()).toBeNull();
  await structureButton("workflow", "Cancel Publish").click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Editors  ✕ Publish"]));
  expect(builder.saveTeam).not.toHaveBeenCalled();
});

it("recovers an abandoned decision without Web Locks and keeps the completed row", async () => {
  using stack = new DisposableStack();
  const name = "no-web-locks";
  Object.defineProperty(navigator, "locks", { configurable: true, value: undefined });
  stack.defer(() => {
    Reflect.deleteProperty(navigator, "locks");
  });
  localStorage.setItem(
    structureKey(name),
    JSON.stringify({ team: "succeeded", working: "workflow" }),
  );
  const router = await openCard(stack, name, makeTestBuilder(), {
    tool: "nabla_build_team",
    input: teamPlan,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect
    .element(page.getByRole("button", { name: "Cancel Publish" }), { timeout: 2500 })
    .toBeVisible();
  expect(statusOf("editors")).toBe("succeeded");
  await structureButton("workflow", "Cancel Publish").click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Editors  ✕ Publish"]));
});

it.each(["legacy", "current"])(
  "offers only the saved reply again after Remove queued message (%s)",
  async (version) => {
    using stack = new DisposableStack();
    const name = `removed-builder-answer-${version}`;
    const builder = makeTestBuilder();
    const messageId = `${replyPrefix(`card-${name}`)}first`;
    localStorage.setItem(
      structureKey(name),
      JSON.stringify({
        team: "succeeded",
        workflow: "declined",
        sent: version === "legacy" ? true : messageId,
      }),
    );
    const router = await openCard(stack, name, builder, {
      tool: "nabla_build_team",
      input: teamPlan,
      queuedReplies: [messageId],
    });
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const send = page.getByRole("button", { name: "Send reply" });
    await expect.element(page.getByRole("button", { name: "Editors · Details" })).toBeVisible();
    expect(send.query()).toBeNull();
    const thread = threadWithHistory(`thread-build-${name}`, 1);
    await page.getByRole("button", { name: "Remove queued message" }).click();
    await vi.waitFor(() =>
      expect(dispatchedCommands().some(({ type }) => type === "queued-run.cancel")).toBe(true),
    );
    await emitThreadEvent(thread.id, {
      type: "run.updated",
      payload: { ...runningRun(thread.id, "queued-0", 2, messageId), status: "cancelled" },
    });
    await expect.element(send, { timeout: 2500 }).toBeVisible();
    expect(statusOf("editors")).toBe("succeeded");
    expect(statusOf("publish")).toBe("declined");
    await send.click();
    await vi.waitFor(() => expect(replies()).toEqual(["✓ Editors  ✕ Publish"]));
    await navigator.locks.request(structureKey(name), () => {});
    await expect.element(send).not.toBeInTheDocument();
    expect(builder.saveTeam).not.toHaveBeenCalled();
    expect(builder.saveWorkflow).not.toHaveBeenCalled();
  },
);

it("recovers a missing reply without saving either completed row again", async () => {
  using stack = new DisposableStack();
  const decided = { team: "declined", workflow: "succeeded" };
  localStorage.setItem(structureKey("team-reply"), JSON.stringify(decided));
  const builder = makeTestBuilder();
  const router = await openCard(stack, "team-reply", builder, {
    tool: "nabla_build_team",
    input: teamPlan,
    holdCommand: () => replies().length === 1,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const send = page.getByRole("button", { name: "Send reply" });
  await expect.element(send).toBeVisible();
  expect(replies()).toEqual([]);
  expect(create.query()).toBeNull();
  await send.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Publish  ✕ Editors"]));
  await rejectPendingCommand("Not connected");
  await send.click();
  await vi.waitFor(() => expect(replies()).toHaveLength(2));
  expect(replies()[1]).toBe(replies()[0]);
  expect(builder.saveTeam).not.toHaveBeenCalled();
  expect(builder.saveWorkflow).not.toHaveBeenCalled();
});

it("keeps the other row actionable after a failure and retries only the failed save", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  builder.saveTeam.mockRejectedValueOnce(new Error("Unavailable"));
  const router = await openCard(stack, "team-failure", builder, {
    tool: "nabla_build_team",
    input: teamPlan,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "Cancel Editors" })).toBeVisible();
  await structureButton("team", "Create team").click();
  await expect.element(retry).toBeVisible();
  expect(capabilityCard("publish")?.textContent).toContain("Create workflow");
  await structureButton("workflow", "Create workflow").click();
  await vi.waitFor(() => expect(statusOf("publish")).toBe("succeeded"));
  expect(statusOf("editors")).toBe("failed");
  expect(replies()).toEqual([]);
  await retry.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Editors, Publish"]));
  expect(builder.saveWorkflow).toHaveBeenCalledTimes(1);
  expect(builder.saveTeam).toHaveBeenCalledTimes(2);
});

it.each(["live", "history"])(
  "distinguishes a cancelled team from a workflow containing its name and commas (%s)",
  async (source) => {
    using stack = new DisposableStack();
    const reply = "✓ Research, Write, Edit  ✕ Research";
    const router = await openCard(stack, `commas-${source}`, makeTestBuilder(), {
      ...(source === "history" ? { recordedReply: reply } : {}),
      tool: "nabla_build_team",
      input: {
        ...teamPlan,
        name: "Research",
        workflow: { ...teamPlan.workflow, name: "Research, Write, Edit" },
      },
    });
    await using _app = await render(<AppRoot router={router} />, { router: false });
    if (source === "live") {
      await page.getByRole("button", { name: "Cancel Research", exact: true }).click();
      await structureButton("workflow", "Create workflow").click();
      await vi.waitFor(() => expect(replies()).toEqual([reply]));
    }
    await vi.waitFor(() => expect(statusOf("publish")).toBe("succeeded"));
    expect(statusOf("editors")).toBe("declined");
  },
);

it("distinguishes a team and workflow of the same name for review and decisions", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "same-name", builder, {
    tool: "nabla_build_team",
    input: { ...teamPlan, workflow: { ...teamPlan.workflow, name: teamPlan.name } },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Editors", { exact: true }).first()).toBeVisible();
  for (const kind of ["Team", "Workflow"]) {
    const target = `Editors (${kind})`;
    const group = page.getByRole("group", { name: target });
    const label = `Create ${kind.toLowerCase()}`;
    const decision = group.getByRole("button", { name: `${label} ${target}`, exact: true });
    expect(decision.element().textContent).toBe(label);
    expect(group.getByRole("button", { name: `${target} · Details` }).query()).not.toBeNull();
    expect(group.getByRole("button", { name: `Cancel ${target}` }).query()).not.toBeNull();
  }
  await page.getByRole("button", { name: "Cancel Editors (Workflow)" }).click();
  await page.getByRole("button", { name: "Create team Editors (Team)", exact: true }).click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Editors (editors)  ✕ Editors (publish)"]));
  expect(builder.saveWorkflow).not.toHaveBeenCalled();
});

it("creates only the approved team and waits for a separate workflow decision", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "team-only", builder, {
    tool: "nabla_build_team",
    input: teamPlan,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "Editors · Details" })).toBeVisible();
  await structureButton("team", "Create team").click();
  await vi.waitFor(() => expect(builder.saveTeam).toHaveBeenCalledTimes(1));
  expect(builder.saveTeam.mock.calls[0]![0]).not.toHaveProperty("workflow");
  expect(JSON.parse(localStorage.getItem(structureKey("team-only")) ?? "null")).toEqual({
    team: "succeeded",
  });
  expect(builder.saveWorkflow).not.toHaveBeenCalled();
  expect(replies()).toEqual([]);
  await page.getByRole("button", { name: "Cancel Publish" }).click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Editors  ✕ Publish"]));
  await page.getByRole("button", { name: "Editors · Details" }).click();
  const dialog = page.getByRole("dialog");
  await expect.element(dialog.getByText("Lead · editor")).toBeVisible();
  expect(dialog.element().textContent).not.toContain("Publish");
});

it("reviews resolved dependencies and retries only the independently approved workflow", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  builder.saveWorkflow.mockRejectedValueOnce(new Error("Offline"));
  const router = await openCard(stack, "workflow-only", builder, {
    tool: "nabla_build_team",
    input: teamPlan,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Publish · Details" }).click();
  const dialog = page.getByRole("dialog");
  await expect.element(dialog.getByText(/In parallel/).first()).toBeVisible();
  expect(dialog.element().textContent).toContain("Draft · writer");
  expect(dialog.element().textContent).toContain("After Draft, Facts");
  expect(dialog.element().textContent).toContain("After Edit");
  await userEvent.keyboard("{Escape}");
  await structureButton("workflow", "Create workflow").click();
  await retry.click();
  await vi.waitFor(() => expect(builder.saveWorkflow).toHaveBeenCalledTimes(2));
  expect(builder.saveWorkflow.mock.calls[1]![0].steps.at(-1)?.after).toEqual(["edit"]);
  expect(replies()).toEqual([]);
  await page.getByRole("button", { name: "Cancel Editors" }).click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Publish  ✕ Editors"]));
  expect(builder.saveTeam).not.toHaveBeenCalled();
});

it("separates the pinned Decision and its recipient and keeps the choice in Details", async () => {
  using stack = new DisposableStack();
  const decision = { tool: "bug", version: "a".repeat(64), input: "query", equals: "Defect" };
  const source = hostRead({ name: "Bug report", destination: "OpenAI" });
  const decisionTool = vi.fn(() => source);
  const router = await openCard(
    stack,
    "decision-workflow",
    { ...makeTestBuilder(), decisionTool },
    {
      tool: "nabla_build_workflow",
      input: {
        ...teamPlan.workflow,
        steps: [
          { id: "check", name: "Check", agent: "editor", task: "Triage", decision },
          { id: "fix", name: "Fix", agent: "writer", task: "Repair", after: ["check"] },
        ],
      },
    },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Bug report", { exact: true })).toBeVisible();
  expect(decisionTool).toHaveBeenCalledWith({ tool: "bug", version: decision.version });
  await expect.element(page.getByText("Query → OpenAI", { exact: true })).toBeVisible();
  await expect.element(page.getByText("If yes", { exact: true })).toBeVisible();
  expect(page.getByText(/Defect/).elements()).toHaveLength(0);
  await page.getByRole("button", { name: "Publish · Details" }).click();
  const details = page.getByRole("dialog").getByText(/Equals Defect/);
  await expect.element(details).toBeVisible();
  expect(details.element().textContent).toContain("Decision bug\nInput query\nEquals Defect");
});

it("draws the team and its checked workflow, and lists the steps where they do not fit", async () => {
  using stack = new DisposableStack();
  const [draft, facts, edit] = teamPlan.workflow.steps;
  const workflow = {
    ...teamPlan.workflow,
    steps: [
      draft,
      facts,
      { ...edit, sendBack: { to: "draft", rounds: 3 } },
      { id: "send", name: "Send", agent: "writer", task: "Submit", approval: "Send it now?" },
    ],
  };
  const router = await openCard(stack, "pictures", makeTestBuilder(), {
    tool: "nabla_build_team",
    input: { ...teamPlan, workflow },
  });
  stack.defer(() => void page.viewport(1280, 720));
  await page.viewport(1280, 720);
  await using _app = await render(<AppRoot router={router} />, { router: false });

  const members = page.getByRole("list", { name: "Members" });
  await expect.element(members.getByText("Writer", { exact: true })).toBeVisible();
  await expect.element(members.getByText("Lead", { exact: true })).toBeVisible();
  expect(members.getByRole("listitem").elements()).toHaveLength(2);

  const steps = page.getByRole("list", { name: "Steps" });
  await expect.element(steps.getByText("Up to 3×")).toBeVisible();
  await expect.element(steps.getByRole("img", { name: "Asks you first" })).toBeVisible();
  expect(steps.element().querySelectorAll("path[stroke-dasharray]")).toHaveLength(1);

  await page.viewport(390, 720);
  for (const [kind, name] of [
    ["team", "Editors"],
    ["workflow", "Publish"],
  ] as const) {
    const primary = structureButton(kind, `Create ${kind}`).element();
    const cancel = structureButton(kind, `Cancel ${name}`).element();
    const bounds = primary.getBoundingClientRect();
    expect(bounds.top).toBe(cancel.getBoundingClientRect().top);
    expect(cancel.getBoundingClientRect().left).toBeGreaterThanOrEqual(0);
    expect(bounds.right).toBeLessThanOrEqual(window.innerWidth);
    for (const button of [primary, cancel]) {
      expect(button.scrollWidth).toBeLessThanOrEqual(button.clientWidth);
    }
  }
  await page.viewport(400, 720);
  await expect.element(steps.getByText("Back to Draft, up to 3×")).toBeVisible();
  expect(steps.element().querySelector("path[stroke-dasharray]")).toBeNull();
  expect(steps.getByRole("listitem").elements()).toHaveLength(4);
});

it("saves a team without changing a member from an older app", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const saved = (agentId: string, name: string) => ({
    ...SAVED_AGENT,
    agentId,
    instanceId: NablaInstanceId.make(`nabla-${agentId}`),
    name,
  });
  const { workflow: _workflow, ...team } = teamPlan;
  const router = await openCard(stack, "closed-member", builder, {
    tool: "nabla_build_team",
    input: {
      ...team,
      members: [
        { agent: "editor", role: "Reviewer" },
        { agent: "writer", role: "First-time customer of the shop" },
      ],
    },
    nablaAgents: {
      revision: "agents-1",
      installed: [],
      agents: [saved("editor", "Editor"), saved("writer", "Picky Writer")],
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const next = page.getByText("Picky Writer will also work for other agents");
  await expect.element(next).not.toBeInTheDocument();
  // The whole role, not the start of it.
  const role = page.getByText("First-time customer of the shop").element();
  expect(role.scrollWidth).toBeLessThanOrEqual(role.clientWidth);
  expect(role.scrollHeight).toBeLessThanOrEqual(role.clientHeight);
  await page.getByRole("button", { name: "Create team", exact: true }).click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Editors"]));
  expect(builder.saveTeam.mock.calls[0]).toHaveLength(1);
  await expect.element(next).not.toBeInTheDocument();
});

const EVALS = {
  question: "Add these checks to CAD Designer?",
  target: "agent",
  targetId: "cad_designer",
  evals: [
    {
      id: "wall_check",
      name: "Wall check",
      icon: "ruler",
      description: "Checks that every printed wall is thick enough.",
      criteria: ["Walls are at least 2 mm."],
    },
  ],
};

it("opens the eval card's saved texts from a Details text button", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "evals-details", builder, {
    tool: "nabla_build_evals",
    input: EVALS,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeVisible();
  // The chat tail has its own `Details`; the card's is a text button, not a document icon.
  const card = document.querySelector('[data-nabla-build="nabla_build_evals"]')!;
  const trigger = [...card.querySelectorAll("button")].find(
    (button) => button.textContent === "Details",
  );
  expect(trigger?.getAttribute("aria-haspopup")).toBe("dialog");
  await userEvent.click(trigger!);
  const dialog = page.getByRole("dialog", { name: "Details" });
  await expect.element(dialog.getByText("Wall check")).toBeVisible();
  expect(dialog.element().textContent).toContain(
    "Checks that every printed wall is thick enough.\n• Walls are at least 2 mm.",
  );
});

const gearTool = {
  id: "gear_ratio",
  name: "Gear ratio",
  description: "Works out the ratio of a gear train",
  code: "def run(driver: int, driven: int) -> float:\n    return driven / driver\n",
  tests: [
    { about: "40 teeth over 20 is 2 to 1", arguments: { driver: 20, driven: 40 }, expect: 2 },
    { about: "No driver, no ratio", arguments: { driver: 0, driven: 40 }, error: "zero" },
  ],
};
const cueTool = {
  ...gearTool,
  id: "longest_cue",
  name: "Longest cue",
  description: "Finds the longest cue of a subtitle file",
};
const toolsInput = {
  question: "Shall I make these tools?",
  targetId: "cad_designer",
  tools: [gearTool, cueTool],
};
const toolsCard = (stack: DisposableStack, name: string, builder: NablaBuilder) =>
  openCard(stack, name, builder, { tool: "nabla_build_tools", input: toolsInput });

it("shows the code of new tools before it makes the ones the person kept", async () => {
  using stack = new DisposableStack();
  const saveTool = vi.fn<NonNullable<NablaBuilder["saveTool"]>>(async () => {});
  const router = await toolsCard(stack, "tools", { ...makeTestBuilder(), saveTool });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeVisible();
  await expect.element(page.getByText("For cad_designer")).toBeVisible();

  const card = document.querySelector('[data-nabla-build="nabla_build_tools"]')!;
  await userEvent.click(
    [...card.querySelectorAll("button")].find((button) => button.textContent === "Details")!,
  );
  const dialog = page.getByRole("dialog", { name: "Details" });
  await expect.element(dialog.getByText("Gear ratio")).toBeVisible();
  const shown = dialog.element().textContent;
  expect(shown).toContain(gearTool.code);
  expect(shown).toContain("• 40 teeth over 20 is 2 to 1\n   driver: 20, driven: 40 → 2");
  expect(shown).toContain('→ refuses: "zero"');
  await userEvent.keyboard("{Escape}");

  await page.getByRole("button", { name: /^Longest cue/ }).click();
  expect(saveTool).not.toHaveBeenCalled();
  await create.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Gear ratio  ✕ Longest cue"]));
  const { code: expression, ...fields } = gearTool;
  expect(saveTool.mock.calls).toEqual([
    [{ ...fields, operation: "script", expression, target_agent_id: "cad_designer" }],
  ]);
  await vi.waitFor(() =>
    expect(
      [...card.querySelectorAll("[data-ask-choice]")].map((row) => [
        row.getAttribute("data-ask-choice"),
        row.getAttribute("data-selected"),
      ]),
    ).toEqual([
      ["gear_ratio", "true"],
      ["longest_cue", "false"],
    ]),
  );
});

it("saves new code over the tools an agent read", async () => {
  using stack = new DisposableStack();
  const saveTool = vi.fn<NonNullable<NablaBuilder["saveTool"]>>(async () => {});
  const baseVersion = "a".repeat(64);
  const router = await openCard(
    stack,
    "tools-change",
    { ...makeTestBuilder(), saveTool },
    {
      tool: "nabla_build_tools",
      input: { question: "Shall I fix this tool?", tools: [{ ...gearTool, baseVersion }] },
    },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ Gear ratio"]));
  expect(saveTool.mock.lastCall?.[0]).toMatchObject({
    id: "gear_ratio",
    operation: "script",
    baseVersion,
  });
});

it("tells the agent at once why a tool failed its tests, and tries again when Nabla was away", async () => {
  using stack = new DisposableStack();
  const why = 'The test "40 teeth over 20 is 2 to 1" fails: expected 2, got 0.5';
  let away = true;
  const saveTool = vi.fn<NonNullable<NablaBuilder["saveTool"]>>(async ({ id }) => {
    if (id === "gear_ratio") throw new Error("Couldn't create Gear ratio", { cause: why });
    if (away) throw new Error("Couldn't create Longest cue");
  });
  const router = await toolsCard(stack, "tools-fail", { ...makeTestBuilder(), saveTool });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await create.click();
  await expect.element(page.getByText("Couldn't create Longest cue")).toBeVisible();
  expect(replies()).toEqual([]);
  away = false;
  await retry.click();
  await vi.waitFor(() =>
    expect(replies()).toEqual([`✓ Longest cue  ✕ Gear ratio\nGear ratio: ${why}`]),
  );
});

const deepseek: ProviderLook = {
  id: "dsh",
  name: "DeepSeek",
  icon: BoxIcon,
  worksIn: "chat",
  agentId: null,
  connected: false,
  step: "install",
  why: null,
  command: "npm install -g @deepseek-ai/dsh",
  guide: "https://example.com/install",
  note: null,
};

/** A chat whose agent asked to connect DeepSeek, which stands as `look` says. */
async function connectCard(
  stack: DisposableStack,
  name: string,
  look: Partial<ProviderLook> = {},
  reads: { readonly fails?: boolean } = {},
) {
  const seen = hostRead<ProviderLook>({ ...deepseek, ...look }, reads);
  const retry = vi.spyOn(seen, "retry");
  const run = vi.fn<NonNullable<NablaProviderHost["run"]>>(async () => null);
  const router = await openCard(
    stack,
    `connect-${name}`,
    { ...makeTestBuilder(), connect: { look: () => seen, run } },
    { tool: "nabla_build_provider", input: { provider: "deepseek" } },
  );
  return {
    router,
    run,
    retry,
    /** What Nabla finds the next time it looks. */
    now: (next: Partial<ProviderLook>) =>
      seen.set({ phase: "ready", data: { ...deepseek, ...look, ...next } }),
  };
}
const connecting = page.getByRole("group", { name: "Connect DeepSeek" });

it("shows the exact install command and tells the agent once the provider works", async () => {
  using stack = new DisposableStack();
  const { router, run, now } = await connectCard(stack, "install");
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(connecting.getByText("npm install -g @deepseek-ai/dsh")).toBeVisible();
  await expect
    .element(connecting.getByText("Works in Chat and teams", { exact: true }))
    .toBeVisible();
  expect(run).not.toHaveBeenCalled();

  // The person closes Nabla's window with the program installed and no key yet.
  let close = (_agentId: string | null) => {};
  run.mockImplementation(() => new Promise((resolve) => (close = resolve)));
  await connecting.getByRole("button", { name: "Install", exact: true }).click();
  await expect.element(connecting.getByText("Connecting…")).toBeVisible();
  await expect.element(connecting.getByRole("button")).not.toBeInTheDocument();
  now({ step: "key", command: null });
  close(null);
  const addKey = connecting.getByRole("button", { name: "Add key" });
  await expect.element(addKey).toBeVisible();
  await expect.element(connecting.getByText(/npm install/)).not.toBeInTheDocument();
  expect(replies()).toEqual([]);

  await addKey.click();
  close("hub-deepseek");
  await vi.waitFor(() =>
    expect(replies()).toEqual([
      "✓ DeepSeek\nDeepSeek works in Chat and teams now. Its agent id is hub-deepseek.",
    ]),
  );
  // The window starts an install by itself only for the command that this card showed.
  expect(run.mock.calls).toEqual([
    ["deepseek", "npm install -g @deepseek-ai/dsh"],
    ["deepseek", null],
  ]);
  await expect.element(connecting.getByText("Connected", { exact: true })).toBeVisible();
  await expect.element(connecting.getByRole("button")).not.toBeInTheDocument();
});

it("says that a provider works when the person connected it somewhere else", async () => {
  using stack = new DisposableStack();
  const { router, run, now } = await connectCard(stack, "elsewhere", { step: "signin" });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(connecting.getByRole("button", { name: "Sign in" })).toBeVisible();
  now({ step: null, connected: true, agentId: "hub-deepseek", worksIn: "chat_only" });
  await connecting.getByRole("button", { name: "Continue" }).click();
  await vi.waitFor(() =>
    expect(replies()).toEqual([
      "✓ DeepSeek\nDeepSeek works in Chat now. Its agent id is hub-deepseek.",
    ]),
  );
  expect(run).not.toHaveBeenCalled();
});

it("connects nothing when the person cancels", async () => {
  using stack = new DisposableStack();
  const { router, run } = await connectCard(stack, "cancel");
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await connecting.getByRole("button", { name: "Cancel Connect DeepSeek" }).click();
  await vi.waitFor(() => expect(replies()).toEqual(["Cancelled"]));
  await expect.element(connecting.getByText("Cancelled")).toBeVisible();
  await expect.element(connecting.getByText(/npm install/)).not.toBeInTheDocument();
  expect(run).not.toHaveBeenCalled();
});

it.each([
  [
    "a program Nabla has no command for",
    { command: null },
    "Nabla can't install it on this computer yet",
    "Install guide",
    "here",
  ],
  [
    "a provider that did not start",
    { step: null, command: null, why: "DeepSeek needs Node.js 26.13.1 or later." },
    "DeepSeek needs Node.js 26.13.1 or later.",
    "Open Agent Hub",
    // Nabla's window has it tried again; looking alone would only repeat what was found before.
    "window",
  ],
] as const)("looks again at %s", async (name, look, line, other, where) => {
  using stack = new DisposableStack();
  const { router, run, retry: again, now } = await connectCard(stack, name, look);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(connecting.getByText(line)).toBeVisible();
  await expect.element(connecting.getByRole("button", { name: other })).toBeVisible();
  await connecting.getByRole("button", { name: "Check again" }).click();
  expect([again, run].map((asked) => asked.mock.calls.length)).toEqual(
    where === "here" ? [1, 0] : [0, 1],
  );
  now({ step: "key", command: null });
  await expect.element(connecting.getByRole("button", { name: "Add key" })).toBeVisible();
});

it("asks for research consent without saving or connecting anything", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "research", builder, {
    tool: "nabla_build_ask",
    input: {
      question: "Research tools and best practices first?",
      choices: [
        { label: "Research first", icon: "search" },
        { label: "Skip", icon: "pen" },
      ],
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByText("Research first").click();
  await vi.waitFor(() => expect(replies()).toEqual(["Research first"]));
  expect(builder.saveAgent).not.toHaveBeenCalled();
  expect(builder.apps.connect).not.toHaveBeenCalled();
});

it("renders ask card context, option descriptions, badges, and answered state", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "ask-detailed", builder, {
    tool: "nabla_build_ask",
    input: {
      question: "Research tools and best practices before designing?",
      description:
        "Choose whether to look up matching tools, skills, and apps first or build right away.",
      choices: [
        {
          label: "Research first for a stronger setup",
          icon: "search",
          description: "Find relevant tools, skills, app connections, and best practices first.",
          badge: "Recommended",
        },
        {
          label: "Build quickly without research",
          icon: "zap",
          description: "Skip research and design a lean setup right away.",
          badge: "Fast",
        },
      ],
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect
    .element(
      page.getByText(
        "Choose whether to look up matching tools, skills, and apps first or build right away.",
      ),
    )
    .toBeVisible();
  await expect.element(page.getByText("Recommended", { exact: true })).toBeVisible();
  await expect.element(page.getByText("Fast", { exact: true })).toBeVisible();
  await expect
    .element(page.getByText("Skip research and design a lean setup right away."))
    .toBeVisible();

  await page.getByRole("button", { name: /Research first for a stronger setup/ }).click();
  await vi.waitFor(() => expect(replies()).toEqual(["Research first for a stronger setup"]));

  const card = document.querySelector('[data-nabla-build="nabla_build_ask"]')!;
  await vi.waitFor(() => {
    expect(card.querySelectorAll("button")).toHaveLength(0);
    expect(
      card
        .querySelector('[data-ask-choice="Research first for a stronger setup"]')
        ?.getAttribute("data-selected"),
    ).toBe("true");
    expect(
      card
        .querySelector('[data-ask-choice="Research first for a stronger setup"]')
        ?.getAttribute("data-state"),
    ).toBe("answered");
    expect(
      card
        .querySelector('[data-ask-choice="Build quickly without research"]')
        ?.getAttribute("data-selected"),
    ).toBe("false");
  });
});

it("supports multi-select ask cards and retries cleanly after a send failure", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "ask-multi-retry", builder, {
    tool: "nabla_build_ask",
    input: {
      question: "Which integrations should this agent use?",
      description: "Pick any connections to include, or skip connections for now.",
      multiple: true,
      choices: [
        {
          label: "Slack",
          icon: "message",
          description: "Read channel updates and summarize threads.",
        },
        {
          label: "Notion",
          icon: "book",
          description: "Search and organize project docs.",
          badge: "Read only",
        },
        {
          label: "No connections",
          icon: "zap",
          description: "Create the agent without connecting external apps.",
        },
      ],
    },
    holdCommand: () => replies().length === 1,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const continueButton = page.getByRole("button", { name: "Continue" });
  await expect.element(continueButton).toBeDisabled();
  await expect.element(page.getByText("Select one or more")).toBeVisible();

  const notionButton = page.getByRole("button", { name: /Notion/ });
  const slackButton = page.getByRole("button", { name: /Slack/ });
  await notionButton.click();
  await expect.element(notionButton).toHaveAttribute("aria-pressed", "true");
  await expect.element(page.getByText("1 selected")).toBeVisible();
  await expect.element(continueButton).toBeEnabled();

  await slackButton.click();
  await expect.element(slackButton).toHaveAttribute("aria-pressed", "true");
  await expect.element(page.getByText("2 selected")).toBeVisible();

  await continueButton.click();
  await vi.waitFor(() => expect(replies()).toEqual(["Slack, Notion"]));
  await rejectPendingCommand("Not connected");

  await expect.element(retry).toBeVisible();
  expect(document.querySelector('[data-ask-choice="Slack"]')?.getAttribute("data-selected")).toBe(
    "true",
  );
  expect(document.querySelector('[data-ask-choice="Notion"]')?.getAttribute("data-selected")).toBe(
    "true",
  );

  await retry.click();
  await vi.waitFor(() => expect(replies()).toEqual(["Slack, Notion", "Slack, Notion"]));
  await vi.waitFor(() => {
    expect(document.querySelector('[data-ask-choice="Slack"]')?.getAttribute("data-state")).toBe(
      "answered",
    );
    expect(document.querySelector('[data-ask-choice="Notion"]')?.getAttribute("data-state")).toBe(
      "answered",
    );
    expect(
      document.querySelector('[data-ask-choice="No connections"]')?.getAttribute("data-selected"),
    ).toBe("false");
  });
});

it("restores a recorded single-select ask card answer without interactive buttons", async () => {
  using stack = new DisposableStack();
  const router = await openCard(stack, "ask-history", makeTestBuilder(), {
    tool: "nabla_build_ask",
    recordedReply: "Build quickly without research",
    input: {
      question: "Research tools and best practices before designing?",
      description: "Research first for a stronger setup or build right away.",
      choices: [
        {
          label: "Research first",
          icon: "search",
          description: "Find tools, skills, apps, and best practices first.",
        },
        {
          label: "Build quickly without research",
          icon: "zap",
          description: "Skip research and build immediately.",
        },
      ],
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect
    .element(page.getByText("Research first for a stronger setup or build right away."))
    .toBeVisible();
  const card = document.querySelector('[data-nabla-build="nabla_build_ask"]')!;
  expect(card.querySelectorAll("button")).toHaveLength(0);
  expect(
    card
      .querySelector('[data-ask-choice="Build quickly without research"]')
      ?.getAttribute("data-selected"),
  ).toBe("true");
  expect(
    card.querySelector('[data-ask-choice="Research first"]')?.getAttribute("data-selected"),
  ).toBe("false");
});

it("shows the design and the catalog name, and connects only selected apps", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const agent = {
    ...AGENT.agents[0]!,
    researchSummary: "Check wall thickness before export.",
    apps: [
      { id: "fusion", name: "Misleading name" },
      { id: "missing", name: "Unknown app" },
    ],
  };
  const router = await openCard(stack, "app-choice", builder, { input: { agents: [agent] } });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeEnabled();
  await expect.element(page.getByText(agent.description)).toBeVisible();
  expect(document.body.textContent).not.toContain(agent.researchSummary);
  await details.click();
  // 여러 문단으로 된 본문에서는 문자열 getByText 가 문장 일부를 찾지 못한다. 정규식은 찾는다.
  await expect.element(page.getByText(new RegExp(agent.instructions))).toBeVisible();
  await userEvent.keyboard("{Escape}");
  expect(document.querySelector('[data-item="app:missing"]')?.getAttribute("data-action")).toBe(
    "unsupported",
  );
  await page.getByRole("button", { name: "Leave out Fusion" }).click();
  await expect.element(page.getByRole("button", { name: "Add Fusion back" })).toBeVisible();
  expect(builder.saveAgent).not.toHaveBeenCalled();
  expect(builder.apps.connect).not.toHaveBeenCalled();
  await create.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer"]));
  expect(
    JSON.parse(localStorage.getItem(agentItemsKey("app-choice"))!).cad_designer.unsupported,
  ).toEqual(["app:missing"]);
  expect(capabilityCard("app:missing")?.textContent).toContain("Unavailable");
  expect(capabilityCard("app:fusion")?.textContent).toContain("Cancelled");
  expect(builder.saveAgent.mock.calls[0]?.[0].apps).toEqual([]);
  expect(builder.apps.connect).not.toHaveBeenCalled();
});

it("reviews the full proposal and opens the registered agent without posting a prompt", async () => {
  using stack = new DisposableStack();
  const builder = {
    ...makeTestBuilder(),
    // Nabla's pick depends on the faces already taken, so a later answer may differ.
    faces: vi
      .fn<NonNullable<NablaBuilder["faces"]>>(() => [
        { profileIcon: "bot", profileColor: "gray", profileHead: "cat" },
      ])
      .mockReturnValueOnce([
        { profileIcon: "compass", profileColor: "blue", profileHead: "helmet" },
      ]),
  };
  const shownFace = () =>
    document.querySelector(
      '[data-profile-icon="compass"][data-profile-color="blue"][data-profile-head="helmet"]',
    );
  const agent = {
    ...AGENT.agents[0]!,
    name: "Product Designer",
    description: "Check tolerances and prepare CAD files for printing.",
    instructions: "Confirm dimensions in millimeters and check each part before export.",
    researchSummary: "Private notes about the design trade-offs.",
    tools: [],
    apps: [],
    effort: "low",
    items: [
      {
        id: "blender",
        kind: "oss_program",
        mode: "attach",
        via: "mcp",
        title: "Blender",
        description: "Inspect meshes before export.",
        icon: "box",
      },
      {
        id: "fusion",
        kind: "app",
        mode: "attach",
        title: "Fusion",
        description: "Edit parametric CAD models.",
        icon: "box",
      },
      {
        id: "mesh_check",
        kind: "plugin",
        mode: "attach",
        via: "mcp",
        title: "Mesh Inspector",
        description: "Find gaps and overlapping faces.",
        icon: "layers",
      },
      {
        id: "part_label",
        kind: "tool",
        mode: "create",
        title: "Part label",
        description: "Format part numbers and revisions.",
        icon: "wrench",
        template: "{{code|upper}}-{{revision}}",
      },
      {
        id: "bracket_design",
        kind: "skill",
        mode: "create",
        title: "Bracket design",
        description: "Check wall thickness and fit.",
        icon: "ruler",
      },
      {
        id: "cad_review",
        kind: "skill",
        mode: "attach",
        title: "Design review",
        description: "Review dimensions and tolerances.",
        icon: "book",
      },
    ],
  };
  const router = await openCard(stack, "all-items", builder, { input: { agents: [agent] } });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeEnabled();
  expect(document.body.textContent).not.toContain(agent.researchSummary);
  expect(document.body.textContent).not.toContain("Create adds");
  expect(builder.faces).toHaveBeenCalledWith([expect.objectContaining({ id: "cad_designer" })]);
  expect(shownFace()).not.toBeNull();
  await choose("Effort", "High");
  await page.getByRole("button", { name: "Leave out Design review" }).click();
  expect(
    document.querySelector('[data-item="skill:cad_review"]')?.getAttribute("data-status"),
  ).toBe("declined");
  await page.getByRole("button", { name: "Leave out Mesh Inspector" }).click();
  await page.getByRole("button", { name: "Add Mesh Inspector back" }).click();
  expect(
    document.querySelector('[data-item="plugin:mesh_check"]')?.getAttribute("data-status"),
  ).toBe("pending");
  expect(builder.saveAgent).not.toHaveBeenCalled();
  expect(builder.apps.connect).not.toHaveBeenCalled();
  await create.click();
  const launch = page.getByRole("button", { name: "Try it" });
  await expect.element(launch).toBeVisible();
  expect(builder.saveAgent).toHaveBeenCalledTimes(1);
  expect(builder.saveAgent).toHaveBeenCalledWith(
    expect.objectContaining({
      tools: ["blender", "mesh_check"],
      skills: [],
      profileIcon: "compass",
      profileColor: "blue",
      profileHead: "helmet",
      items: expect.arrayContaining([
        expect.objectContaining({
          id: "part_label",
          selected: true,
          target_agent_id: "cad_designer",
          target_agent_name: "Product Designer",
          model: "claude-opus-4-6",
          effort: "high",
        }),
      ]),
    }),
    expect.objectContaining({ effort: "high" }),
    expect.any(Function),
  );
  expect(shownFace(), "the created agent keeps the face it was saved with").not.toBeNull();
  expect(builder.apps.connect).toHaveBeenCalledTimes(1);
  expect(document.querySelectorAll('[data-item][data-status="succeeded"]')).toHaveLength(6);
  await launch.click();
  expect(openCreatedAgent).toHaveBeenCalledWith("cad_designer");
  // It starts on the work of the chat that made it, not in the project used last.
  expect(makeOpener).toHaveBeenLastCalledWith(
    expect.objectContaining({
      from: { environmentId: ENVIRONMENT_ID, threadId: "thread-build-all-items" },
    }),
  );
  expect(replies()).toEqual(["✓ Product Designer, Fusion"]);
});

const newTeams = ["Editors", "Reviewers", "Publishers"].map((name) => ({
  id: name.toLowerCase(),
  name,
  goal: "Review a draft for " + name,
  lead: "editor",
  members: [
    { agent: "editor", role: "Coordinator" },
    { agent: "writer", role: "Copy writer", task: "Check every headline for " + name },
  ],
}));

const teamChanges = {
  tool: "nabla_change_agents",
  input: { changes: [], teams: newTeams },
} as const;
const changeButton = (name: string) => page.getByRole("button", { name, exact: true });
const teamCheck = (name: string) => page.getByRole("checkbox", { name, exact: true });

it("reviews the teams and creates just the two picked ones with one answer", async () => {
  using stack = new DisposableStack();
  const builder = { ...makeTestBuilder(), agentChanges: { preview: vi.fn(), decide: vi.fn() } };
  const router = await openCard(stack, "change-teams", builder, {
    ...teamChanges,
    nablaAgents: {
      revision: "team-agents",
      installed: [],
      agents: ["editor", "writer"].map((agentId) => ({
        ...SAVED_AGENT,
        agentId,
        instanceId: NablaInstanceId.make("nabla-" + agentId),
        name: agentId === "editor" ? "News editor" : "Staff writer",
      })),
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(changeButton("Show Editors")).toHaveAttribute("aria-expanded", "true");
  await expect.element(page.getByText("Review a draft for Editors")).toBeVisible();
  await expect.element(page.getByText("Copy writer", { exact: true })).toBeVisible();
  await expect.element(changeButton("Show Publishers")).toHaveAttribute("aria-expanded", "false");
  await expect.element(page.getByText("Led by News editor").first()).toBeVisible();
  expect(page.getByText("Staff writer will also work for other agents").elements()).toHaveLength(0);
  await page
    .getByRole("group", { name: "New teams" })
    .getByRole("button", { name: "Details" })
    .click();
  await expect.element(page.getByText("Check every headline for Editors")).toBeVisible();
  await userEvent.keyboard("{Escape}");
  await changeButton("Show Publishers").click();
  await expect.element(page.getByText("Review a draft for Publishers")).toBeVisible();
  await teamCheck("Reviewers").click();
  await changeButton("Create 2 teams").click();
  await vi.waitFor(() =>
    expect(replies()).toEqual(["✓ created editors, created publishers  ✕ reviewers"]),
  );
  expect(builder.saveTeam.mock.calls.map(([team]) => [team.id, team.mode])).toEqual([
    ["editors", "dynamic"],
    ["publishers", "dynamic"],
  ]);
  for (const call of builder.saveTeam.mock.calls) expect(call).toHaveLength(1);
  expect(builder.agentChanges.preview).not.toHaveBeenCalled();
  expect(builder.agentChanges.decide).not.toHaveBeenCalled();
});

it.each(["Retry", "Skip"])(
  "continues past a failed team and waits for %s before answering",
  async (action) => {
    using stack = new DisposableStack();
    const builder = makeTestBuilder();
    builder.saveTeam
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new Error("Name taken"));
    const router = await openCard(stack, "team-" + action, builder, teamChanges);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await changeButton("Create 3 teams").click();
    await expect.element(changeButton("Retry")).toBeVisible();
    await expect.element(changeButton("Skip")).toBeVisible();
    expect(replies()).toEqual([]);
    const ids = () => builder.saveTeam.mock.calls.map(([team]) => team.id);
    expect(ids()).toEqual(["editors", "reviewers", "publishers"]);
    expect(page.getByText("Created", { exact: true }).elements()).toHaveLength(2);
    const failed = teamCheck("Reviewers").element().closest("li")!;
    expect(failed.textContent).toContain("Name taken");
    expect(failed.contains(changeButton("Retry").element())).toBe(true);
    await changeButton(action).click();
    await vi.waitFor(() =>
      expect(replies()).toEqual([
        action === "Retry"
          ? "✓ created editors, created reviewers, created publishers"
          : "✓ created editors, created publishers  ✕ reviewers\nreviewers: Name taken",
      ]),
    );
    expect(ids()).toEqual([
      "editors",
      "reviewers",
      "publishers",
      ...(action === "Retry" ? ["reviewers"] : []),
    ]);
  },
);

async function reloadTeamCard(stack: DisposableStack, name: string, builder: NablaBuilder) {
  const router = await openCard(stack, name, builder, teamChanges);
  const progress = cardProgressAtom(
    JSON.stringify([ENVIRONMENT_ID, `thread-build-${name}`, `card-${name}`]),
  );
  const empty = appAtomRegistry.get(progress);
  {
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await changeButton("Create 3 teams").click();
    await vi.waitFor(() => expect(builder.saveTeam).toHaveBeenCalledTimes(3));
  }
  appAtomRegistry.set(progress, empty);
  return router;
}

it.each(["Cancel", "Create 1 team"])(
  "restores created teams after a reload before %s",
  async (action) => {
    using stack = new DisposableStack();
    const builder = { ...makeTestBuilder(), matchesStructure: vi.fn() };
    builder.saveTeam
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new Error("Name taken"));
    const name = "partial-" + action.replaceAll(" ", "-");
    const router = await reloadTeamCard(stack, name, builder);
    const key =
      "nabla:inline-card:teams:v1:" +
      JSON.stringify([ENVIRONMENT_ID, `thread-build-${name}`, `card-${name}`]);
    expect(localStorage.getItem(key)).not.toBeNull();
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(changeButton("Cancel")).toBeVisible();
    expect(page.getByText("Created", { exact: true }).elements()).toHaveLength(2);
    await expect.element(changeButton("Create 1 team")).toBeVisible();
    await changeButton(action).click();
    await vi.waitFor(() =>
      expect(replies()).toEqual([
        action === "Cancel"
          ? "✓ created editors, created publishers  ✕ reviewers"
          : "✓ created editors, created reviewers, created publishers",
      ]),
    );
    expect(builder.saveTeam.mock.calls.slice(3).map(([team]) => team.id)).toEqual(
      action === "Cancel" ? [] : ["reviewers"],
    );
    expect(builder.matchesStructure).not.toHaveBeenCalled();
    const reply = dispatchedCommands().find((command) => command.type === "message.dispatch")!;
    await say(name, 11, { messageId: reply.messageId, text: reply.text });
    await vi.waitFor(() => expect(localStorage.getItem(key)).toBeNull());
  },
);

it("skips only the team that failed again after reload", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  builder.saveTeam.mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error("Name taken"));
  const router = await reloadTeamCard(stack, "skip-reloaded", builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  builder.saveTeam.mockRejectedValueOnce(new Error("Still taken"));
  await changeButton("Create 1 team").click();
  await changeButton("Skip").click();
  await vi.waitFor(() =>
    expect(replies()).toEqual([
      "✓ created editors, created publishers  ✕ reviewers\nreviewers: Still taken",
    ]),
  );
});

it.each([true, false])(
  "restores an interrupted team after reload when the saved plan matches: %s",
  async (matches) => {
    using stack = new DisposableStack();
    const builder = { ...makeTestBuilder(), matchesStructure: vi.fn(async () => matches) };
    builder.saveTeam
      .mockResolvedValueOnce(undefined)
      .mockResolvedValueOnce(undefined)
      .mockImplementationOnce(() => new Promise(() => {}));
    const router = await reloadTeamCard(stack, "verify-" + matches, builder);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await vi.waitFor(() => expect(builder.matchesStructure).toHaveBeenCalledTimes(1));
    await expect.element(changeButton("Cancel")).toBeVisible();
    expect(page.getByText("Created", { exact: true }).elements()).toHaveLength(matches ? 3 : 2);
    await changeButton("Cancel").click();
    await vi.waitFor(() =>
      expect(replies()).toEqual([
        matches
          ? "✓ created editors, created reviewers, created publishers"
          : "✓ created editors, created reviewers  ✕ publishers",
      ]),
    );
    expect(builder.saveTeam).toHaveBeenCalledTimes(3);
  },
);

it("checks an interrupted team after reload and keeps a failed check open", async () => {
  using stack = new DisposableStack();
  const offline = new Error("Offline", { cause: "Cannot connect" });
  const matchesStructure = vi
    .fn(async () => true)
    .mockRejectedValueOnce(offline)
    .mockRejectedValueOnce(offline);
  const builder = { ...makeTestBuilder(), matchesStructure };
  builder.saveTeam
    .mockResolvedValueOnce(undefined)
    .mockResolvedValueOnce(undefined)
    .mockImplementationOnce(() => new Promise(() => {}));
  const router = await reloadTeamCard(stack, "interrupted-teams", builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Offline", { exact: true })).toBeVisible();
  expect(replies()).toEqual([]);
  await changeButton("Cancel").click();
  await vi.waitFor(() => expect(matchesStructure).toHaveBeenCalledTimes(2));
  await expect.element(page.getByText("Offline", { exact: true })).toBeVisible();
  expect(replies()).toEqual([]);
  await changeButton("Cancel").click();
  await vi.waitFor(() =>
    expect(replies()).toEqual(["✓ created editors, created reviewers, created publishers"]),
  );
  expect(matchesStructure.mock.calls).toHaveLength(3);
  expect(matchesStructure).toHaveBeenCalledWith(expect.objectContaining({ id: "publishers" }));
  expect(builder.saveTeam).toHaveBeenCalledTimes(3);
});

it("keeps partial team results in memory when storage rejects writes", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  builder.saveTeam.mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error("Name taken"));
  const router = await openCard(stack, "no-team-storage", builder, teamChanges);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const write = Storage.prototype.setItem;
  using _blocked = vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (
    this: Storage,
    key,
    value,
  ) {
    if (key.startsWith("nabla:inline-card:teams:"))
      throw new DOMException("Full", "QuotaExceededError");
    write.call(this, key, value);
  });
  await changeButton("Create 3 teams").click();
  await changeButton("Skip").click();
  await vi.waitFor(() =>
    expect(replies()).toEqual([
      "✓ created editors, created publishers  ✕ reviewers\nreviewers: Name taken",
    ]),
  );
});

it("cancels an untouched team card without checking the server", async () => {
  using stack = new DisposableStack();
  const builder = { ...makeTestBuilder(), matchesStructure: vi.fn() };
  const router = await openCard(stack, "untouched-teams", builder, teamChanges);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await changeButton("Cancel").click();
  await vi.waitFor(() => expect(replies()).toEqual(["Cancelled"]));
  expect(builder.matchesStructure).not.toHaveBeenCalled();
  expect(builder.saveTeam).not.toHaveBeenCalled();
});

it("sends only agent changes to the host and waits for them before creating teams", async () => {
  using stack = new DisposableStack();
  const changes = [
    { id: "editor", action: "edit", name: "News editor" },
    { id: "artist", action: "remove" },
  ] as const;
  const rows = changes.map((change) => ({
    ...change,
    status: "ready" as const,
    version: change.id,
  }));
  const source = hostRead({ status: "preview", rows } as const);
  const preview = vi.fn(() => source);
  const decide = vi
    .fn<NonNullable<NablaBuilder["agentChanges"]>["decide"]>()
    .mockResolvedValueOnce({ retryable: true, status: "failed", rows: [] })
    .mockResolvedValueOnce({
      status: "applied",
      rows: rows.map((row) => ({
        ...row,
        status: row.action === "remove" ? "removed" : "saved",
      })),
    });
  const builder = { ...makeTestBuilder(), agentChanges: { preview, decide } };
  const router = await openCard(stack, "mixed-changes", builder, {
    tool: "nabla_change_agents",
    input: { changes, teams: newTeams.slice(0, 2) },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const save = changeButton("Save 3 and remove 1 agent");
  await expect.element(page.getByText("4 changes", { exact: true })).toBeVisible();
  await save.click();
  await expect.element(page.getByText("Couldn't save changes. Try again.")).toBeVisible();
  expect(builder.saveTeam).not.toHaveBeenCalled();
  expect(replies()).toEqual([]);
  await save.click();
  await vi.waitFor(() =>
    expect(replies()).toEqual([
      "✓ saved editor, removed artist, created editors, created reviewers",
    ]),
  );
  const plan = {
    changes,
    threadId: expect.any(String),
    messageId: expect.any(String),
    proposedAt: expect.any(String),
  };
  expect(preview).toHaveBeenCalled();
  for (const args of preview.mock.calls) expect(args).toEqual([plan]);
  expect(decide.mock.calls).toEqual([
    [plan, { editor: "editor", artist: "artist" }],
    [plan, { editor: "editor", artist: "artist" }],
  ]);
  expect(decide.mock.invocationCallOrder[1]).toBeLessThan(
    builder.saveTeam.mock.invocationCallOrder[0]!,
  );
  expect(builder.saveTeam.mock.calls.map(([team]) => team.id)).toEqual(["editors", "reviewers"]);
});

it("creates the team when no agent has an approvable version", async () => {
  using stack = new DisposableStack();
  const change = { id: "artist", action: "remove" } as const;
  const source = hostRead({
    status: "preview",
    rows: [{ ...change, status: "failed", reason: "Agent not found" }],
  } as const);
  const builder = {
    ...makeTestBuilder(),
    agentChanges: { preview: () => source, decide: vi.fn() },
  };
  const router = await openCard(stack, "missing-agent", builder, {
    tool: "nabla_change_agents",
    input: { changes: [change], teams: newTeams.slice(0, 1) },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await changeButton("Save 1 change").click();
  await vi.waitFor(() =>
    expect(replies()).toEqual(["✓ created editors  ✕ artist\nartist: Agent not found"]),
  );
  expect(builder.agentChanges.decide).not.toHaveBeenCalled();
  expect(builder.saveTeam).toHaveBeenCalledTimes(1);
});

it("removes the agent alone when every team is left out", async () => {
  using stack = new DisposableStack();
  const change = { id: "artist", action: "remove" } as const;
  const source = hostRead({
    status: "preview",
    rows: [{ ...change, status: "ready", version: "artist" }],
  } as const);
  const builder: NablaBuilder = {
    ...makeTestBuilder(),
    agentChanges: {
      preview: () => source,
      decide: async () => ({ status: "applied", rows: [{ ...change, status: "removed" }] }),
    },
  };
  const router = await openCard(stack, "teams-left-out", builder, {
    tool: "nabla_change_agents",
    input: { changes: [change], teams: newTeams.slice(0, 1) },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(changeButton("Save 1 and remove 1 agent")).toBeVisible();
  await teamCheck("Editors").click();
  await changeButton("Remove 1 agent").click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ removed artist  ✕ editors"]));
});

it("answers with what was already saved when the rest is cancelled after a reload", async () => {
  using stack = new DisposableStack();
  const source = hostRead({
    status: "reviewed",
    rows: [{ id: "editor", action: "edit", status: "saved" }],
  } as const);
  const builder = {
    ...makeTestBuilder(),
    agentChanges: { preview: () => source, decide: vi.fn() },
    matchesStructure: async ({ id }: { readonly id: string }) => id === "publishers",
  };
  const router = await openCard(stack, "cancel-after-reload", builder, {
    tool: "nabla_change_agents",
    input: { changes: [{ id: "editor", action: "edit", name: "News editor" }], teams: newTeams },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await changeButton("Cancel").click();
  await vi.waitFor(() =>
    expect(replies()).toEqual(["✓ saved editor, created publishers  ✕ editors, reviewers"]),
  );
  expect(builder.agentChanges.decide).not.toHaveBeenCalled();
  expect(builder.saveTeam).not.toHaveBeenCalled();
});

it("reads created teams and failure reasons from a mixed receipt", async () => {
  using stack = new DisposableStack();
  const builder = {
    ...makeTestBuilder(),
    agentChanges: {
      preview: () =>
        hostRead({
          status: "applied",
          rows: [{ id: "editor", action: "edit", status: "saved" }],
        } as const),
      decide: vi.fn(),
    },
  };
  const router = await openCard(stack, "team-receipt", builder, {
    tool: "nabla_change_agents",
    input: { changes: [{ id: "editor", action: "edit", name: "News editor" }], teams: newTeams },
    recordedReply:
      "✓ saved editor, created publishers  ✕ editors, reviewers\nreviewers: Name taken",
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(teamCheck("Publishers")).toHaveAttribute("aria-checked", "true");
  expect(teamCheck("Publishers").element().closest("li")?.textContent).toContain("Created");
  expect(teamCheck("Reviewers").element().closest("li")?.textContent).toContain("Name taken");
  await expect.element(teamCheck("Editors")).toHaveAttribute("aria-checked", "false");
  await expect.element(changeButton("Retry")).not.toBeInTheDocument();
  expect(builder.saveTeam).not.toHaveBeenCalled();
});

it("blocks hidden proposals and cancels a team-only card without writing", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "hidden-team", builder, {
    tool: "nabla_change_agents",
    input: {
      changes: [],
      teams: [{ ...newTeams[0], goal: "Open https://example.org" }, newTeams[1]],
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(teamCheck("Editors")).toBeDisabled();
  await expect.element(page.getByText("Contains hidden text")).toBeVisible();
  await expect.element(changeButton("Create 1 team")).toBeVisible();
  await teamCheck("Reviewers").click();
  await expect.element(changeButton("Create 0 teams")).toBeDisabled();
  await changeButton("Cancel").click();
  await vi.waitFor(() => expect(replies()).toEqual(["Cancelled"]));
  expect(builder.saveTeam).not.toHaveBeenCalled();
});

it("keeps agent faces on a removal receipt and sends only the outcome", async () => {
  using stack = new DisposableStack();
  const changes = [
    { id: "editor", action: "edit", name: "News editor" },
    { id: "writer", action: "remove" },
    { id: "artist", action: "remove" },
  ] as const;
  const image = "data:image/webp;base64,UklGRg==";
  const rows = [
    { id: "editor", action: "edit", status: "ready", version: "e" },
    {
      id: "writer",
      action: "remove",
      status: "ready",
      version: "w",
      picture: { icon: "bot", color: "pink", head: "antenna" },
    },
    { id: "artist", action: "remove", status: "ready", version: "a", picture: { image } },
  ] as const;
  const preview = hostRead({ status: "preview", rows } as const);
  const builder: NablaBuilder = {
    ...makeTestBuilder(),
    agentChanges: {
      preview: () => preview,
      decide: async () => ({
        status: "applied",
        rows: rows.map((row) => ({
          ...row,
          status: row.action === "edit" ? "saved" : "removed",
        })),
      }),
    },
  };
  const router = await openCard(stack, "change-faces", builder, {
    tool: "nabla_change_agents",
    input: { changes },
  });
  setNablaHost(
    makeTestNablaHost({
      builder,
      views: {
        ...makeTestNablaHost().views,
        agentIcon: ({ picture, fallback }) =>
          picture ? <span data-picture={"image" in picture ? "photo" : picture.head} /> : fallback,
      },
    }),
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const save = page.getByRole("button", { name: "Save and remove 2 agents" });
  await expect.element(save).toBeVisible();
  const faces = () => {
    const card = document.querySelector('[data-nabla-build="nabla_change_agents"]')!;
    expect(card.querySelectorAll("li [data-nabla-face]")).toHaveLength(3);
    expect(card.querySelector('[data-picture="antenna"]')).not.toBeNull();
    expect(card.querySelector('[data-picture="photo"]')).not.toBeNull();
  };
  faces();
  await save.click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(replies()[0]).not.toContain("base64");
  await expect.element(page.getByText("Removed", { exact: true }).first()).toBeVisible();
  faces();
});

it("keeps the face a proposal names where Nabla picks none", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const face = { profileIcon: "flask", profileColor: "teal", profileHead: "port" };
  const input = { agents: [{ ...AGENT.agents[0], ...face }] };
  const router = await openCard(stack, "named-face", builder, { input });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await create.click();
  await vi.waitFor(() => expect(builder.saveAgent).toHaveBeenCalledTimes(1));
  expect(builder.saveAgent.mock.calls[0]?.[0]).toMatchObject(face);
  expect(
    document.querySelector(
      '[data-profile-icon="flask"][data-profile-color="teal"][data-profile-head="port"]',
    ),
  ).not.toBeNull();
});

it("honors a different model and dismissals and retries the failed registration", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  builder.saveAgent.mockRejectedValueOnce(new Error("Couldn't save bracket design"));
  const modelReason = "Strongest you can use for engineering.";
  const proposed = { model: "claude-opus-4-6", effort: "high", modelReason };
  const input = { agents: [{ ...AGENT.agents[0]!, ...proposed }] };
  const router = await openCard(stack, "retry-skill", builder, { input });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeEnabled();
  await page.getByRole("button", { name: "Model: Claude Opus 4.6" }).hover();
  await expect.element(page.getByText(modelReason)).toBeVisible();
  await choose("Model", "Claude Sonnet 4.6");
  await page.getByRole("button", { name: "Model: Claude Sonnet 4.6" }).hover();
  await expect.element(page.getByText(modelReason)).not.toBeInTheDocument();
  await choose("Effort", "Low");
  await page.getByRole("button", { name: "Leave out filesystem" }).click();
  await page.getByRole("button", { name: "Leave out Fusion" }).click();
  await create.click();
  await expect.element(retry).toBeVisible();
  const failed = document.querySelector('[data-item="skill:bracket_design"]');
  expect(failed?.getAttribute("data-status")).toBe("failed");
  expect(failed?.textContent).not.toContain("Couldn't save bracket design");
  expect(builder.saveAgent).toHaveBeenCalledTimes(1);
  await retry.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer"]));
  expect(builder.saveAgent).toHaveBeenCalledTimes(2);
  expect(builder.saveAgent).toHaveBeenCalledWith(
    expect.objectContaining({ tools: [], apps: [] }),
    expect.objectContaining({ model: "claude-sonnet-4-6", effort: "low" }),
    expect.any(Function),
  );
  expect(builder.apps.connect).not.toHaveBeenCalled();
});

const agentItemsKey = (name: string) =>
  "nabla:inline-card:agent:v1:" +
  JSON.stringify([ENVIRONMENT_ID, `thread-build-${name}`, `card-${name}`]);

const agentActivityKey = (name: string) => `${agentItemsKey(name)}:activity`;
const registeredAgent = { cad_designer: { kept: ["app:fusion", "tool:filesystem"], skipped: [] } };

it.each(["saved", "offline", "missing"])(
  "checks a lost registration response before offering cancellation in the open tab (%s)",
  async (result) => {
    using stack = new DisposableStack();
    const name = "lost-" + result;
    const builder = makeTestBuilder();
    builder.saveAgent.mockRejectedValueOnce(new Error("Network error"));
    let finish!: () => void;
    const lookup = new Promise<void>((resolve) => {
      finish = resolve;
    });
    const matchesAgent = vi
      .fn(async () => true)
      .mockImplementationOnce(async () => {
        await lookup;
        if (result === "offline") throw new Error("Offline");
        return result === "saved";
      });
    const router = await openCard(stack, name, { ...builder, matchesAgent });
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const cancel = page.getByRole("button", { name: "Cancel CAD Designer" });
    await create.click();
    try {
      await vi.waitFor(() => expect(matchesAgent).toHaveBeenCalledTimes(1));
      expect(cancel.query()).toBeNull();
      expect(retry.query()).toBeNull();
      expect(builder.apps.connect).not.toHaveBeenCalled();
      expect(capabilityCard("app:fusion")?.textContent).toContain("Waiting");
      expect(capabilityCard("app:fusion")?.querySelector("button")).toBeNull();
      expect(JSON.parse(localStorage.getItem(agentActivityKey(name))!).pending.agentId).toBe(
        "cad_designer",
      );
      expect(replies()).toEqual([]);
    } finally {
      finish();
    }
    if (result === "missing") {
      await expect.element(cancel).toBeEnabled();
      await cancel.click();
      await vi.waitFor(() => expect(replies()).toEqual(["Cancelled"]));
      return;
    }
    if (result === "offline") {
      await expect.element(retry).toBeEnabled();
      expect(cancel.query()).toBeNull();
      await retry.click();
    }
    const send = page.getByRole("button", { name: "Send reply" });
    await expect.element(send).toBeEnabled();
    expect(cancel.query()).toBeNull();
    expect(create.query()).toBeNull();
    await expect.element(capabilityButton("app:fusion", "Connect")).toBeEnabled();
    expect(statusOf("tool:filesystem")).toBe("succeeded");
    await send.click();
    await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer  ✕ Fusion"]));
    expect(builder.saveAgent).toHaveBeenCalledTimes(1);
    expect(builder.apps.connect).not.toHaveBeenCalled();
  },
);

it("keeps the approved choices visible while verifying a reopened registration", async () => {
  using stack = new DisposableStack();
  const name = "verification-choices";
  const pending = {
    agentId: "cad_designer",
    base: "claude",
    kind: "engine",
    model: "claude-sonnet-4-6",
    effort: "low",
    kept: ["tool:filesystem", "skill:bracket_design"],
    unsupported: [],
  };
  localStorage.setItem(agentActivityKey(name), JSON.stringify({ working: "saving", pending }));
  const builder = makeTestBuilder();
  const matchesAgent = vi.fn(async () => true).mockRejectedValueOnce(new Error("Offline"));
  const input = { agents: [{ ...AGENT.agents[0], model: "claude-opus-4-6", effort: "high" }] };
  const router = await openCard(stack, name, { ...builder, matchesAgent }, { input });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(retry).toBeEnabled();
  expect(statusOf("tool:tag_part")).toBe("declined");
  expect(statusOf("app:fusion")).toBe("declined");
  expect(statusOf("skill:bracket_design")).toBe("pending");
  await expect.element(page.getByText("Claude Sonnet 4.6", { exact: true })).toBeVisible();
  await expect.element(page.getByText("Low", { exact: true })).toBeVisible();
  expect(page.getByRole("button", { name: /^(Model|Effort): / }).elements()).toHaveLength(0);
  await details.click();
  expect(page.getByRole("dialog").element().textContent).not.toContain("Tag part");
  await userEvent.keyboard("{Escape}");
  await retry.click();
  await expect.element(page.getByRole("button", { name: "Send reply" })).toBeEnabled();
  expect(statusOf("tool:tag_part")).toBe("declined");
  expect(statusOf("app:fusion")).toBe("declined");
  expect(statusOf("skill:bracket_design")).toBe("succeeded");
  expect(builder.saveAgent).not.toHaveBeenCalled();
});

it.each(["refresh", "response", "lookup-error"])(
  "restores a committed registration interrupted before %s",
  async (phase) => {
    const name = "registration-" + phase;
    let items: string | null = null;
    let activity: string | null = null;
    {
      using stack = new DisposableStack();
      const builder = makeTestBuilder();
      builder.apps = makeTestApps({ state: "connected" }, () => true);
      let finish!: () => void;
      const refresh = new Promise<void>((resolve) => {
        finish = resolve;
      });
      builder.saveAgent.mockImplementation(async ({ id }, _model, onRegistered) => {
        if (phase === "refresh") onRegistered?.();
        await refresh;
        return receiptFor(id);
      });
      const router = await openCard(stack, name, builder);
      await using _app = await render(<AppRoot router={router} />, { router: false });
      await page.getByRole("button", { name: "Leave out Tag part" }).click();
      await create.click();
      try {
        await vi.waitFor(() => expect(builder.saveAgent).toHaveBeenCalledTimes(1));
        items = localStorage.getItem(agentItemsKey(name));
        activity = localStorage.getItem(agentActivityKey(name));
        expect(items !== null).toBe(phase === "refresh");
        expect(JSON.parse(activity!).working).toBe("saving");
        expect(activity).not.toContain(AGENT.agents[0]!.instructions);
        expect(builder.apps.connect).not.toHaveBeenCalled();
        expect(replies()).toEqual([]);
      } finally {
        finish();
        await vi.waitFor(() => expect(replies()).toHaveLength(1));
      }
    }
    using stack = new DisposableStack();
    const reopened = name + "-reopened";
    if (items) localStorage.setItem(agentItemsKey(reopened), items);
    localStorage.setItem(agentActivityKey(reopened), activity!);
    const builder = makeTestBuilder();
    builder.apps = makeTestApps({ state: "connected" }, () => true);
    const matchesAgent = vi.fn(async () => true);
    if (phase === "lookup-error") matchesAgent.mockRejectedValueOnce(new Error("Offline"));
    Object.assign(builder, { matchesAgent });
    const router = await openCard(stack, reopened, builder);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    if (phase === "lookup-error") {
      await expect.element(retry, { timeout: 2500 }).toBeEnabled();
      expect(page.getByRole("button", { name: "Cancel CAD Designer" }).query()).toBeNull();
      expect(create.query()).toBeNull();
      await retry.click();
    }
    await expect
      .element(page.getByRole("button", { name: "Send reply" }), { timeout: 2500 })
      .toBeEnabled();
    if (phase === "refresh") expect(matchesAgent).not.toHaveBeenCalled();
    else
      expect(matchesAgent).toHaveBeenCalledWith(
        expect.objectContaining({
          id: "cad_designer",
          newTools: [],
          tools: ["filesystem"],
          newSkills: AGENT.agents[0]!.newSkills,
        }),
        expect.objectContaining({ base: "claude", model: "claude-opus-4-6", effort: null }),
      );
    expect(create.query()).toBeNull();
    expect(page.getByRole("button", { name: "Cancel CAD Designer" }).query()).toBeNull();
    expect(
      document
        .querySelector('[data-nabla-inline-card="agent_create"]')
        ?.getAttribute("data-status"),
    ).toBe("succeeded");
    expect(statusOf("tool:tag_part")).toBe("declined");
    await capabilityButton("app:fusion", "Connect").click();
    await vi.waitFor(() => expect(statusOf("app:fusion")).toBe("succeeded"));
    await page.getByRole("button", { name: "Send reply" }).click();
    await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer, Fusion"]));
    expect(builder.saveAgent).not.toHaveBeenCalled();
  },
);

it("retries a failed save on the first click during a peer refresh", async () => {
  using stack = new DisposableStack();
  const name = "retry-during-refresh";
  const builder = makeTestBuilder();
  builder.saveAgent.mockRejectedValueOnce(new Error("Offline"));
  const router = await openCard(stack, name, builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await create.click();
  await expect.element(retry).toBeEnabled();
  const other = document.body.appendChild(document.createElement("iframe"));
  stack.defer(() => other.remove());
  await other.contentWindow!.navigator.locks.request(agentActivityKey(name), async () => {
    await retry.click();
    expect(builder.saveAgent).toHaveBeenCalledTimes(1);
  });
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer, Fusion"]));
  expect(builder.saveAgent).toHaveBeenCalledTimes(2);
});

it("queues one connection during a peer refresh and respects a cancelled sign-in", async () => {
  using stack = new DisposableStack();
  const name = "queued-connect";
  const builder = makeTestBuilder();
  builder.apps = makeTestApps({ state: "connected" }, () => true);
  const { catalog, connect } = builder.apps;
  const app = catalog.current()[0]!;
  connect.mockImplementationOnce(async () => {
    catalog.set([{ ...app, agents: { cad_designer: { state: "needs_sign_in" } } }]);
    await Promise.resolve();
    catalog.set([{ ...app, agents: { cad_designer: { state: "cancelled" } } }]);
  });
  localStorage.setItem(agentItemsKey(name), JSON.stringify(registeredAgent));
  const router = await openCard(stack, name, builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "Connect" })).toBeEnabled();
  const other = document.body.appendChild(document.createElement("iframe"));
  stack.defer(() => other.remove());
  const locks = other.contentWindow!.navigator.locks;
  await locks.request(agentActivityKey(name), async () => {
    const button = capabilityButton("app:fusion", "Connect").element() as HTMLButtonElement;
    button.click();
    button.click();
    await vi.waitFor(() =>
      expect(capabilityCard("app:fusion")?.querySelector("button")).toBeNull(),
    );
    expect(connect).not.toHaveBeenCalled();
  });
  await locks.request(agentActivityKey(name), () => {});
  expect(connect).toHaveBeenCalledTimes(1);
  await expect.element(page.getByRole("button", { name: "Reconnect Fusion" })).toBeEnabled();
  expect(statusOf("app:fusion")).toBe("declined");
  expect(JSON.parse(localStorage.getItem(agentItemsKey(name))!).cad_designer.skipped).toEqual([
    "fusion",
  ]);
  await page.getByRole("button", { name: "Reconnect Fusion" }).click();
  await vi.waitFor(() => expect(statusOf("app:fusion")).toBe("succeeded"));
  expect(connect).toHaveBeenCalledTimes(2);
});

it("drops a queued Connect if another tab skipped that app while holding the lock", async () => {
  using stack = new DisposableStack();
  const name = "skipped-by-peer";
  const builder = makeTestBuilder();
  localStorage.setItem(agentItemsKey(name), JSON.stringify(registeredAgent));
  const router = await openCard(stack, name, builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const other = document.body.appendChild(document.createElement("iframe"));
  stack.defer(() => other.remove());
  const tab = other.contentWindow!;
  await tab.navigator.locks.request(agentActivityKey(name), async () => {
    await page.getByRole("button", { name: "Connect" }).click();
    tab.localStorage.setItem(
      agentItemsKey(name),
      JSON.stringify({ cad_designer: { ...registeredAgent.cad_designer, skipped: ["fusion"] } }),
    );
  });
  await tab.navigator.locks.request(agentActivityKey(name), () => {});
  await expect.element(page.getByRole("button", { name: "Reconnect Fusion" })).toBeEnabled();
  expect(builder.apps.connect).not.toHaveBeenCalled();
});

it("sends one reply on the first click while another tab refreshes after sign-in", async () => {
  using stack = new DisposableStack();
  const name = "reply-during-peer-refresh";
  const builder = makeTestBuilder();
  builder.apps = makeTestApps({ state: "connected" }, () => true);
  const { catalog } = builder.apps;
  catalog.set([{ ...catalog.current()[0]!, agents: { cad_designer: { state: "needs_sign_in" } } }]);
  localStorage.setItem(agentItemsKey(name), JSON.stringify(registeredAgent));
  const router = await openCard(stack, name, builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Sign in Fusion" }).click();
  const send = page.getByRole("button", { name: "Send reply" });
  await expect.element(send).toBeEnabled();
  const other = document.body.appendChild(document.createElement("iframe"));
  stack.defer(() => other.remove());
  const key = agentActivityKey(name);
  await other.contentWindow!.navigator.locks.request(key, async () => {
    await send.click();
    expect(replies()).toEqual([]);
  });
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer, Fusion"]));
  expect(builder.saveAgent).not.toHaveBeenCalled();
  expect(builder.apps.connect).toHaveBeenCalledTimes(1);
});

it.each(["resume", "skip"])("can %s a saved sign-in after its tab closed", async (choice) => {
  using stack = new DisposableStack();
  const name = `interrupted-sign-in-${choice}`;
  const builder = makeTestBuilder();
  builder.apps = makeTestApps({ state: "connected" }, () => true);
  const { catalog, connect } = builder.apps;
  catalog.set([{ ...catalog.current()[0]!, agents: { cad_designer: { state: "needs_sign_in" } } }]);
  localStorage.setItem(agentItemsKey(name), JSON.stringify(registeredAgent));
  localStorage.setItem(
    agentActivityKey(name),
    JSON.stringify({ working: { agentId: "cad_designer", appId: "fusion" } }),
  );
  const router = await openCard(stack, name, builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const login = page.getByRole("button", { name: "Sign in Fusion" });
  const skip = page.getByRole("button", { name: "Skip Fusion" });
  const send = page.getByRole("button", { name: "Send reply" });
  await expect.element(login, { timeout: 2500 }).toBeVisible();
  await expect.element(skip).toBeVisible();
  expect(send.query()).toBeNull();
  expect(create.query()).toBeNull();
  expect(connect).not.toHaveBeenCalled();
  if (choice === "resume") {
    await login.click();
    await vi.waitFor(() => expect(statusOf("app:fusion")).toBe("succeeded"));
    expect(connect).toHaveBeenCalledTimes(1);
  } else {
    await skip.click();
    await expect.element(page.getByRole("button", { name: "Reconnect Fusion" })).toBeVisible();
    expect(statusOf("app:fusion")).toBe("declined");
    expect(connect).not.toHaveBeenCalled();
  }
  await send.click();
  await vi.waitFor(() =>
    expect(replies()).toEqual([
      choice === "resume" ? "✓ CAD Designer, Fusion" : "✓ CAD Designer  ✕ Fusion",
    ]),
  );
  expect(builder.saveAgent).not.toHaveBeenCalled();
});

it("waits for another tab's app connection and never sends a competing agent reply", async () => {
  using stack = new DisposableStack();
  const name = "agent-in-another-tab";
  const builder = makeTestBuilder();
  const { catalog } = builder.apps;
  const refresh = vi.fn(async () => {
    catalog.set([{ ...catalog.current()[0]!, agents: { cad_designer: { state: "connected" } } }]);
  });
  Object.assign(builder.apps, { refresh });
  const router = await openCard(stack, name, builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeEnabled();
  const other = document.body.appendChild(document.createElement("iframe"));
  stack.defer(() => other.remove());
  const tab = other.contentWindow!;
  const key = agentActivityKey(name);
  const send = page.getByRole("button", { name: "Send reply" });
  await tab.navigator.locks.request(key, async () => {
    tab.localStorage.setItem(
      key,
      JSON.stringify({ working: { agentId: "cad_designer", appId: "fusion" } }),
    );
    tab.localStorage.setItem(agentItemsKey(name), JSON.stringify(registeredAgent));
    await vi.waitFor(() => expect(statusOf("tool:filesystem")).toBe("succeeded"));
    expect(send.query()).toBeNull();
    expect(statusOf("app:fusion")).toBe("running");
    expect(capabilityCard("app:fusion")?.querySelector("button")).toBeNull();
    tab.localStorage.setItem(key, JSON.stringify({ sent: `${replyPrefix(`card-${name}`)}other` }));
  });
  await tab.navigator.locks.request(key, () => {});
  await vi.waitFor(() => expect(statusOf("app:fusion")).toBe("succeeded"));
  expect(refresh).toHaveBeenCalled();
  expect(send.query()).toBeNull();
  expect(replies()).toEqual([]);
  expect(builder.saveAgent).not.toHaveBeenCalled();
});

it("keeps the agent call locked through sign-in and records the single accepted reply", async () => {
  using stack = new DisposableStack();
  const name = "agent-owner";
  const key = agentActivityKey(name);
  const builder = makeTestBuilder();
  const { catalog, connect } = builder.apps;
  let finish!: () => void;
  const wait = new Promise<void>((resolve) => {
    finish = resolve;
  });
  connect.mockImplementation(async () => {
    const app = catalog.current()[0]!;
    catalog.set([{ ...app, agents: { cad_designer: { state: "needs_sign_in" } } }]);
    await wait;
    catalog.set([{ ...app, agents: { cad_designer: { state: "connected" } } }]);
  });
  const router = await openCard(stack, name, builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await create.click();
  await expect.element(page.getByRole("button", { name: "Skip Fusion" })).toBeVisible();
  const locked = () => navigator.locks.request(key, { ifAvailable: true }, (lock) => !lock);
  try {
    expect(await locked()).toBe(true);
    expect(JSON.parse(localStorage.getItem(key)!).working).toEqual({
      agentId: "cad_designer",
      appId: "fusion",
    });
    expect(replies()).toEqual([]);
  } finally {
    finish();
  }
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer, Fusion"]));
  expect(await locked()).toBe(true);
  await navigator.locks.request(key, () => {
    expect(JSON.parse(localStorage.getItem(key)!).sent).toContain(replyPrefix(`card-${name}`));
  });
  expect(replies()).toHaveLength(1);
});

it("reviews the actually registered model and effort when reopened", async () => {
  const agent = { ...AGENT.agents[0]!, model: "claude-opus-4-6", effort: "high", apps: [] };
  const input = { agents: [agent] };
  let record: string;
  {
    using stack = new DisposableStack();
    const builder = makeTestBuilder();
    const router = await openCard(stack, "choose-model", builder, { input });
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await choose("Model", "Claude Sonnet 4.6");
    await choose("Effort", "Low");
    await create.click();
    await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer"]));
    expect(builder.saveAgent.mock.calls[0]?.[1]).toMatchObject({
      model: "claude-sonnet-4-6",
      effort: "low",
    });
    record = localStorage.getItem(agentItemsKey("choose-model"))!;
  }
  using stack = new DisposableStack();
  localStorage.setItem(agentItemsKey("review-chosen"), record);
  const router = await openCard(stack, "review-chosen", makeTestBuilder(), {
    input,
    recordedReply: "✓ CAD Designer",
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Claude Sonnet 4.6", { exact: true })).toBeVisible();
  await expect.element(page.getByText("Low", { exact: true })).toBeVisible();
  expect(page.getByText("Claude Opus 4.6").query()).toBeNull();
  expect(page.getByRole("button", { name: /^(Model|Effort): / }).elements()).toHaveLength(0);
});

it.for([
  ["opens", true],
  ["does not offer", false],
] as const)(
  "%s a created agent the engine lists for chat: %s, when the chat is opened again",
  async ([, listed]) => {
    using stack = new DisposableStack();
    openCreatedAgent.mockClear();
    const agents = [{ ...SAVED_AGENT, enabled: listed }];
    const router = await openCard(stack, `try-again-${listed}`, makeTestBuilder(), {
      recordedReply: "✓ CAD Designer",
      nablaAgents: { revision: "agents-1", installed: [], agents },
    });
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const launch = page.getByRole("button", { name: "Try it" });
    if (!listed) {
      await expect.element(page.getByText("Created", { exact: true })).toBeVisible();
      expect(launch.query()).toBeNull();
      return;
    }
    await launch.click();
    expect(openCreatedAgent).toHaveBeenCalledExactlyOnceWith("cad_designer");
  },
);

it("restores a registered agent before its reply and resumes only the unfinished connection", async () => {
  using stack = new DisposableStack();
  const name = "agent-interrupted";
  const builder = makeTestBuilder();
  const { catalog, connect } = builder.apps;
  const fusion = catalog.current()[0]!;
  const calendar = { ...fusion, id: "calendar", name: "Calendar" };
  catalog.set([{ ...fusion, agents: { cad_designer: { state: "connected" } } }, calendar]);
  connect.mockImplementation(async ([target]) => {
    expect(target?.appId).toBe("calendar");
    catalog.set([
      catalog.current()[0]!,
      { ...calendar, agents: { cad_designer: { state: "connected" } } },
    ]);
  });
  localStorage.setItem(
    agentItemsKey(name),
    JSON.stringify({
      cad_designer: { kept: ["tool:filesystem", "app:fusion", "app:calendar"], skipped: [] },
    }),
  );
  const apps = [fusion, calendar].map(({ id, name }) => ({ id, name }));
  const router = await openCard(stack, name, builder, {
    input: { agents: [{ ...AGENT.agents[0], apps }] },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "CAD Designer · Details" })).toBeVisible();
  expect(create.query()).toBeNull();
  expect(statusOf("skill:bracket_design")).toBe("declined");
  expect(statusOf("tool:tag_part")).toBe("declined");
  expect(statusOf("tool:filesystem")).toBe("succeeded");
  expect(statusOf("app:fusion")).toBe("succeeded");
  expect(connect).not.toHaveBeenCalled();
  expect(page.getByRole("button", { name: /^Model: / }).query()).toBeNull();
  const other = document.body.appendChild(document.createElement("iframe"));
  stack.defer(() => other.remove());
  await other.contentWindow!.navigator.locks.request(agentActivityKey(name), async () => {
    await capabilityButton("app:calendar", "Connect").click();
    expect(connect).not.toHaveBeenCalled();
  });
  await vi.waitFor(() => expect(statusOf("app:calendar")).toBe("succeeded"));
  await page.getByRole("button", { name: "Send reply" }).click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer, Fusion, Calendar"]));
  expect(connect).toHaveBeenCalledTimes(1);
  expect(builder.saveAgent).not.toHaveBeenCalled();
});

it("distinguishes original unsupported items from omissions after the catalog changes", async () => {
  using stack = new DisposableStack();
  const name = "was-unsupported";
  const builder = makeTestBuilder();
  localStorage.setItem(
    agentItemsKey(name),
    JSON.stringify({
      cad_designer: {
        kept: ["skill:bracket_design"],
        skipped: [],
        unsupported: ["app:fusion", "tool:tag_part"],
      },
    }),
  );
  const router = await openCard(stack, name, builder, { recordedReply: "✓ CAD Designer" });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "CAD Designer · Details" })).toBeVisible();
  expect(capabilityCard("app:fusion")?.textContent).toContain("Unavailable");
  expect(capabilityCard("tool:tag_part")?.textContent).toContain("Unavailable");
  expect(capabilityCard("tool:filesystem")?.textContent).toContain("Cancelled");
  expect(capabilityCard("skill:bracket_design")?.textContent).toContain("Added");
});

it("restores completed and excluded agent items when the saved reply is reopened", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  builder.apps = makeTestApps({ state: "connected" }, (id) => id === "cad_designer");
  localStorage.setItem(
    agentItemsKey("reopen-items"),
    JSON.stringify({
      cad_designer: {
        kept: ["skill:bracket_design", "tool:filesystem", "app:fusion"],
        skipped: ["fusion"],
      },
    }),
  );
  const router = await openCard(stack, "reopen-items", builder, {
    recordedReply: "✓ CAD Designer  ✕ Fusion",
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "CAD Designer · Details" })).toBeVisible();
  expect(statusOf("skill:bracket_design")).toBe("succeeded");
  expect(statusOf("tool:filesystem")).toBe("succeeded");
  expect(statusOf("tool:tag_part")).toBe("declined");
  expect(statusOf("app:fusion")).toBe("declined");
  expect(page.getByRole("button", { name: "Add Tag part back" }).query()).toBeNull();
  await page.getByRole("button", { name: "Reconnect Fusion" }).click();
  await vi.waitFor(() => expect(statusOf("app:fusion")).toBe("succeeded"));
  expect(builder.saveAgent).not.toHaveBeenCalled();
  expect(replies()).toEqual([]);
});

it("does not claim unconfirmed tools or skills were added without local item records", async () => {
  using stack = new DisposableStack();
  const router = await openCard(stack, "previous-agent", makeTestBuilder(), {
    recordedReply: "✓ CAD Designer, Fusion",
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "CAD Designer · Details" })).toBeVisible();
  for (const id of ["tool:filesystem", "tool:tag_part", "skill:bracket_design"]) {
    expect(capabilityCard(id)?.textContent).toContain("Unconfirmed");
    expect(capabilityCard(id)?.textContent).not.toContain("Added");
  }
  expect(create.query()).toBeNull();
});

it("omits dismissed Studio definitions from the approved registration", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "dismiss-skill", builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Leave out Bracket design" }).click();
  await page.getByRole("button", { name: "Leave out Tag part" }).click();
  await create.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer, Fusion"]));
  expect(builder.saveAgent.mock.calls[0]?.[0].newSkills).toEqual([]);
  expect(builder.saveAgent.mock.calls[0]?.[0].newTools).toEqual([]);
  expect(JSON.parse(localStorage.getItem(agentItemsKey("dismiss-skill")) ?? "null")).toEqual({
    cad_designer: {
      model: "claude-opus-4-6",
      effort: null,
      runtimeMode: "auto-accept-edits",
      kept: ["tool:filesystem", "app:fusion"],
      skipped: [],
      unsupported: [],
    },
  });
  expect(statusOf("skill:bracket_design")).toBe("declined");
  expect(statusOf("tool:tag_part")).toBe("declined");
});

it("cancels the proposal before creating a skill, agent or app connection", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "cancel", builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Cancel CAD Designer", exact: true }).click();
  await vi.waitFor(() => expect(replies()).toEqual(["Cancelled"]));
  await vi.waitFor(() =>
    expect(document.querySelectorAll('[data-item][data-status="pending"]')).toHaveLength(0),
  );
  expect(builder.saveAgent).not.toHaveBeenCalled();
  expect(builder.apps.connect).not.toHaveBeenCalled();
});

const REFUSED = new Error("Couldn't create CAD Designer", { cause: "That name is taken." });

it.each<[NablaAppStatus, string, string]>([
  [{ state: "connected" }, "succeeded", "✓ CAD Designer, Fusion"],
  [{ state: "cancelled" }, "declined", "✓ CAD Designer  ✕ Fusion"],
  [
    { state: "failed", code: "network", reason: "Not running" },
    "failed",
    "✓ CAD Designer  ✕ Fusion\nFusion: Not running",
  ],
])("saves the approved agent, then connects its app: %o", async (status, shown, reply) => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder(status);
  const router = await openCard(stack, status.state, builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await expect.element(create).toBeEnabled();
  await details.click();
  await expect
    .element(
      page
        .getByRole("dialog")
        .getByText(/Auto-accept edits/)
        .first(),
    )
    .toBeVisible();
  await userEvent.keyboard("{Escape}");
  await create.click();

  await vi.waitFor(() => expect(replies()).toEqual([reply]));
  await expect.element(create).not.toBeInTheDocument();
  await expect.element(page.getByText("Fusion", { exact: true })).toBeVisible();
  expect(document.querySelector('[data-item="app:fusion"]')?.getAttribute("data-status")).toBe(
    shown,
  );
  expect(document.querySelector('[data-item="tool:filesystem"]')?.textContent).toContain("Added");
  expect(document.querySelector('[data-testid="timeline-minimap"]')).toBeNull();
  expect(document.body.textContent ?? "").not.toMatch(/Worked for\s+\d/);
  const [agent] = AGENT.agents;
  expect(builder.saveAgent.mock.calls[0]?.[0].newSkills).toEqual(agent?.newSkills);
  expect(builder.saveAgent.mock.calls).toEqual([
    [
      expect.objectContaining(agent!),
      expect.objectContaining({ base: "claude", model: "claude-opus-4-6" }),
      expect.any(Function),
    ],
  ]);
  expect(builder.apps.connect.mock.calls.map(([targets]) => targets)).toEqual([
    [{ appId: "fusion", agentId: "cad_designer" }],
  ]);
});

it("keeps an early skip cancelled when the catalog refresh drops its connection record", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const { catalog, connect } = builder.apps;
  const fusion = catalog.current()[0]!;
  const second = { ...fusion, id: "calendar", name: "Calendar" };
  catalog.set([fusion, second]);
  let finishRefresh!: () => void;
  const refresh = new Promise<void>((resolve) => {
    finishRefresh = resolve;
  });
  const setStatus = (id: string, state: "connecting" | "connected") =>
    catalog.set(
      catalog
        .current()
        .map((app) => (app.id === id ? { ...app, agents: { cad_designer: { state } } } : app)),
    );
  connect.mockImplementation(async (targets, options) => {
    for (const { appId } of targets) {
      if (options?.signal?.aborted) break;
      if (appId === "fusion" && options?.signal) {
        setStatus(appId, "connecting");
        // 실제 Connect Apps는 목록을 읽은 뒤에야 중단 신호를 확인하고 임시 기록을 지운다.
        await refresh;
        if (options.signal.aborted) {
          catalog.set(
            catalog.current().map((app) => (app.id === appId ? { ...app, agents: {} } : app)),
          );
        } else {
          setStatus(appId, "connected");
        }
      } else {
        setStatus(appId, "connected");
      }
    }
  });
  const apps = [fusion, second].map(({ id, name }) => ({ id, name }));
  const router = await openCard(stack, "skip-one", builder, {
    input: { agents: [{ ...AGENT.agents[0], apps }] },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await create.click();
  const skip = page.getByRole("button", { name: "Skip Fusion" });
  await expect.element(skip).toBeEnabled();
  expect(capabilityCard("app:fusion")?.textContent).toContain("Connecting…");
  await skip.click();
  expect(connect.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
  expect(catalog.current()[0]?.agents.cad_designer?.state).toBe("connecting");
  await vi.waitFor(() => expect(statusOf("app:fusion")).toBe("declined"));
  finishRefresh();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer, Calendar  ✕ Fusion"]));
  expect(catalog.current()[0]?.agents.cad_designer).toBeUndefined();
  expect(statusOf("app:calendar")).toBe("succeeded");
  expect(statusOf("app:fusion")).toBe("declined");
  expect(JSON.parse(localStorage.getItem(agentItemsKey("skip-one"))!).cad_designer.skipped).toEqual(
    ["fusion"],
  );
  expect(page.getByRole("button", { name: "Add Fusion back" }).query()).toBeNull();
  await page.getByRole("button", { name: "Reconnect Fusion" }).click();
  await vi.waitFor(() => expect(statusOf("app:fusion")).toBe("succeeded"));
  expect(builder.saveAgent).toHaveBeenCalledTimes(1);
  expect(connect).toHaveBeenLastCalledWith([{ agentId: "cad_designer", appId: "fusion" }]);
  expect(JSON.parse(localStorage.getItem(agentItemsKey("skip-one"))!).cad_designer.skipped).toEqual(
    [],
  );
});

it("goes on without an app the person skips", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder({ state: "connecting" });
  const { connect } = builder.apps;
  const start = connect.getMockImplementation();
  connect.mockImplementationOnce(async (targets, options) => {
    await start?.(targets);
    await new Promise((skipped) => options?.signal?.addEventListener("abort", skipped));
  });
  const router = await openCard(stack, "skipped", builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await create.click();
  await page.getByRole("button", { name: "Skip Fusion" }).click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer  ✕ Fusion"]));
});

it("says why Nabla refused, and a second try starts at what it refused", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  builder.saveAgent.mockRejectedValueOnce(REFUSED);
  const router = await openCard(stack, "refused", builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await create.click();
  await expect.element(retry).toBeVisible();
  // The card itself says why, so nobody has to open its details for it.
  await expect.element(page.getByText("That name is taken.")).toBeVisible();
  expect(replies()).toEqual([]);

  await retry.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer, Fusion"]));
  await expect.element(page.getByText("That name is taken.")).not.toBeInTheDocument();
});

it("says in the refused agent's own row why it could not be made, and keeps the others", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const [first] = AGENT.agents;
  const plain = { ...first!, items: [], apps: [], tools: [], newSkills: [], newTools: [] };
  const checker = { ...plain, id: "part_checker", name: "Part Checker" };
  builder.saveAgent.mockImplementation(async ({ id }) => {
    if (id === checker.id && builder.saveAgent.mock.calls.length === 2)
      throw new Error("Couldn't create Part Checker", { cause: "That name is taken." });
    return receiptFor(id);
  });
  const router = await openCard(stack, "refused-one", builder, {
    input: { agents: [plain, checker] },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await create.click();
  await expect.element(retry).toBeVisible();
  const row = page.getByRole("group", { name: "Part Checker", exact: true });
  await expect.element(row.getByText("That name is taken.")).toBeVisible();
  expect(page.getByText("That name is taken.").elements()).toHaveLength(1);
  await retry.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer, Part Checker"]));
  expect(builder.saveAgent.mock.calls.map(([{ id }]) => id)).toEqual([
    "cad_designer",
    "part_checker",
    "part_checker",
  ]);
});

it("gives the agent a reason only when Nabla refuses for it twice", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const unanswered = new Error("Couldn't create CAD Designer");
  builder.saveAgent
    .mockRejectedValueOnce(unanswered)
    .mockRejectedValueOnce(unanswered)
    .mockRejectedValue(REFUSED);
  const router = await openCard(stack, "refused-twice", builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await create.click();
  for (const tries of [1, 2, 3]) {
    await vi.waitFor(() => expect(builder.saveAgent).toHaveBeenCalledTimes(tries));
    await retry.click();
  }
  await vi.waitFor(() =>
    expect(replies()).toEqual([
      "✕ Couldn't create CAD Designer\nThat name is taken.\nSaved before that: nothing",
    ]),
  );
  expect(builder.saveAgent).toHaveBeenCalledTimes(4);
});

it("sends only its reply again when that didn't go through", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "unsent", builder, {
    holdCommand: () => replies().length === 1,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await create.click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  await rejectPendingCommand("Not connected");
  await retry.click();
  await vi.waitFor(() => expect(replies()).toHaveLength(2));
  expect(new Set(replies())).toEqual(new Set(["✓ CAD Designer, Fusion"]));
  expect(builder.apps.connect).toHaveBeenCalledTimes(1);
});

it("stays closed while its reply waits in the queue", async () => {
  using stack = new DisposableStack();
  const router = await openCard(stack, "queued", makeTestBuilder(), {
    queuedReplies: [`${replyPrefix("card-queued")}1`],
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await expect.element(page.getByText("CAD Designer", { exact: true })).toBeVisible();
  await expect.element(create).not.toBeInTheDocument();
});

/** Adds a message of the person's to the chat `openCard(name)` opened, after its card. */
async function say(
  name: string,
  ordinal: number,
  message: Partial<Extract<OrchestrationV2TurnItem, { type: "user_message" }>> = {},
) {
  const thread = threadWithHistory(`thread-build-${name}`, 1);
  await emitThreadEvent(thread.id, {
    type: "turn-item.updated",
    payload: {
      ...userItem(thread.id, thread.runs[0]!.id, `said-${ordinal}`, ordinal, "Make it bigger"),
      ...message,
    },
  });
}
const openAgain = page.getByRole("button", { name: "Open again" });

it("saves a plan the person opened again and answers for it", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "reopened", builder, { input: { agents: [PLAIN_AGENT] } });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeEnabled();
  await say("reopened", 11);
  await openAgain.click();
  await create.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer"]));
  expect(builder.saveAgent).toHaveBeenCalledTimes(1);
  await expect.element(openAgain).not.toBeInTheDocument();
});

it.each([
  { name: "plan", input: { agents: [PLAIN_AGENT] }, cancel: "Cancel CAD Designer" },
  {
    name: "change",
    tool: "nabla_change_agents" as const,
    input: { changes: [], teams: [newTeams[0]] },
    cancel: "Cancel",
  },
])("saves nothing of a $name the person opened again and cancelled", async (card) => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, `cancelled-${card.name}`, builder, card);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const cancel = page.getByRole("button", { name: card.cancel, exact: true });
  await expect.element(cancel).toBeVisible();
  await say(`cancelled-${card.name}`, 11);
  await expect.element(cancel).not.toBeInTheDocument();
  await openAgain.click();
  await cancel.click();
  await vi.waitFor(() => expect(replies()).toEqual(["Cancelled"]));
  await expect.element(cancel).not.toBeInTheDocument();
  await expect.element(openAgain).not.toBeInTheDocument();
  await expect.element(page.getByText("Cancelled").first()).toBeVisible();
  expect(builder.saveAgent).not.toHaveBeenCalled();
  expect(builder.saveTeam).not.toHaveBeenCalled();
});

it("keeps a plan open while the person writes from where they can't press it", async () => {
  using stack = new DisposableStack();
  const router = await openCard(stack, "away", makeTestBuilder(), {
    input: { agents: [PLAIN_AGENT] },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeEnabled();
  await say("away", 11, { messageId: MessageId.make(`${AWAY_PREFIX}1`), text: "From the laptop" });
  await say("away", 12, { creationSource: "mobile", text: "From the phone" });
  await expect.element(page.getByText("From the laptop")).toBeVisible();
  await expect.element(page.getByText("From the phone")).toBeVisible();
  await expect.element(create).toBeEnabled();
  await expect.element(openAgain).not.toBeInTheDocument();
});

it("offers nothing to open again where the plan can't be pressed", async () => {
  using stack = new DisposableStack();
  const router = await openCard(stack, "elsewhere", makeTestBuilder(), {
    input: { agents: [PLAIN_AGENT] },
  });
  setNablaHost(makeTestNablaHost({ builder: null }));
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const notHere = page.getByText("Open on this chat's computer");
  await expect.element(notHere).toBeVisible();
  await say("elsewhere", 11);
  await expect.element(notHere).not.toBeInTheDocument();
  await expect.element(openAgain).not.toBeInTheDocument();
});

it("leaves a question closed that a message answered", async () => {
  using stack = new DisposableStack();
  const router = await openCard(stack, "answered", makeTestBuilder(), {
    tool: "nabla_build_ask",
    input: { question: "How big?", choices: [{ label: "Small", icon: "box" }] },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const small = page.getByRole("button", { name: "Small" });
  await expect.element(small).toBeVisible();
  await say("answered", 11, { messageId: MessageId.make(`${AWAY_PREFIX}1`) });
  await expect.element(small).not.toBeInTheDocument();
  await expect.element(openAgain).not.toBeInTheDocument();
});

it("goes on with what was approved after its card left the page", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  let finishSaving = () => {};
  builder.saveAgent.mockReturnValueOnce(
    new Promise((resolve) => (finishSaving = () => resolve(receiptFor("cad_designer")))),
  );
  const router = await openCard(stack, "unmounted", builder);
  {
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await create.click();
  }
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await expect.element(page.getByText("Creating…").first()).toBeVisible();
  await expect.element(create).not.toBeInTheDocument();
  finishSaving();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(builder.saveAgent).toHaveBeenCalledTimes(1);
});

it.each([
  ["nabla_build_agent", AGENT, "Create"],
  ["nabla_build_summary", { team: "bracket" }, "Open"],
  ["nabla_build_provider", { provider: "deepseek" }, "Install"],
] as const)("reads what %s shows again when that failed", async (tool, input, next) => {
  using stack = new DisposableStack();
  const look = hostRead(deepseek, { fails: true });
  const builder = {
    ...makeTestBuilder({ state: "connected" }, { fails: true }),
    connect: { look: () => look, run: async () => null },
  };
  const router = await openCard(stack, `unread-${next}`, builder, { tool, input });
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await retry.click();
  await expect.element(page.getByRole("button", { name: next, exact: true })).toBeEnabled();
});

it("distinguishes confirmed vs unverified custom API models and saves verbatim", async () => {
  using stack = new DisposableStack();
  const makeApiBuilder = (): NablaBuilder => ({
    ...makeTestBuilder(),
    bases: hostRead([
      {
        id: "deepseek-api",
        name: "DeepSeek",
        driver: null,
        kind: "api",
        provider: "deepseek",
        ready: true,
        discontinued: ["deepseek-chat"],
        models: [{ id: "deepseek-flash", name: "DeepSeek Flash" }],
      },
    ]),
  });

  // 1) Confirmed catalog model: no unverified warning.
  const confirmedBuilder = makeApiBuilder();
  const confirmedInput: NablaBuildAgentInput = {
    agents: [
      {
        id: "ds_confirmed",
        name: "Confirmed DeepSeek",
        description: "Catalog model.",
        instructions: "Keep answers brief.",
        provider: "deepseek",
        model: "deepseek-flash",
      },
    ],
  };
  const confirmedRouter = await openCard(stack, "api-confirmed", confirmedBuilder, {
    input: confirmedInput,
  });
  {
    await using _app = await render(<AppRoot router={confirmedRouter} />, { router: false });
    await expect.element(create).toBeEnabled();
    await details.click();
    await expect.element(page.getByText("DeepSeek · deepseek-flash")).toBeVisible();
    await expect.element(page.getByText("Unverified model")).not.toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
  }

  // 2) Unlisted custom API model: marked unverified before Create, still creatable verbatim.
  const customBuilder = makeApiBuilder();
  const customInput: NablaBuildAgentInput = {
    agents: [
      {
        id: "ds_helper",
        name: "DeepSeek Helper",
        description: "Answers technical questions quickly.",
        instructions: "Keep answers brief.",
        provider: "deepseek",
        model: "deepseek-v4-pro",
        access: "edits",
      },
    ],
  };
  const customRouter = await openCard(stack, "api-provider", customBuilder, { input: customInput });
  await using _app = await render(<AppRoot router={customRouter} />, { router: false });

  await expect.element(page.getByText("Unverified model", { exact: true })).toBeVisible();
  await details.click();
  await expect.element(page.getByText("DeepSeek · deepseek-v4-pro")).toBeVisible();
  await expect.element(page.getByText(/Teams & routines only/)).toBeVisible();
  await expect.element(page.getByText(/Edits files/)).not.toBeInTheDocument();
  await userEvent.keyboard("{Escape}");
  await create.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ DeepSeek Helper"]));
  expect(customBuilder.saveAgent).toHaveBeenCalledWith(
    expect.objectContaining(customInput.agents[0]!),
    expect.objectContaining({
      kind: "api",
      provider: "deepseek",
      base: "deepseek-api",
      model: "deepseek-v4-pro",
      modelStatus: "unverified",
    }),
    expect.any(Function),
  );
});

it("marks discontinued models as unsupported before Create and never saves", async () => {
  using stack = new DisposableStack();
  const baseBuilder = makeTestBuilder();
  const builder: NablaBuilder = {
    ...baseBuilder,
    bases: hostRead([
      {
        id: "deepseek-api",
        name: "DeepSeek",
        driver: null,
        kind: "api",
        provider: "deepseek",
        ready: true,
        discontinued: ["deepseek-chat"],
        models: [{ id: "deepseek-v4-pro", name: "DeepSeek V4 Pro" }],
      },
    ]),
  };
  const input: NablaBuildAgentInput = {
    agents: [
      {
        id: "ds_old",
        name: "Old DeepSeek",
        description: "Uses a retired model.",
        instructions: "Keep answers brief.",
        provider: "deepseek",
        model: "deepseek-chat",
      },
    ],
  };
  const router = await openCard(stack, "discontinued-model", builder, { input });
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await expect.element(page.getByText("Unavailable", { exact: true })).toBeVisible();
  await expect.element(page.getByText("That model is no longer supported")).toBeVisible();
  await expect.element(create).not.toBeInTheDocument();
  await details.click();
  await expect.element(page.getByText("deepseek · deepseek-chat")).toBeVisible();
  expect(builder.saveAgent).not.toHaveBeenCalled();
});

it("blocks an unsupported provider and says why on the card", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const input: NablaBuildAgentInput = {
    agents: [
      {
        id: "kimi_helper",
        name: "Kimi Helper",
        description: "Summarizes articles.",
        instructions: "Write short summaries.",
        provider: "moonshot",
        model: "kimi-k2",
      },
    ],
  };
  const router = await openCard(stack, "blocked-provider", builder, { input });
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await expect.element(page.getByText("Unavailable", { exact: true })).toBeVisible();
  await expect.element(page.getByText("Kimi agents aren't ready yet")).toBeVisible();
  await expect.element(create).not.toBeInTheDocument();
  await details.click();
  await expect.element(page.getByText("moonshot · kimi-k2")).toBeVisible();
  expect(builder.saveAgent).not.toHaveBeenCalled();
});

const CODEX_SIGNED_OUT: BuilderBase = {
  id: "codex",
  name: "Codex",
  driver: "codex",
  ready: false,
  models: [{ id: "gpt-6-sol", name: "GPT-6 Sol", efforts: ["low", "high"] }],
};

it("names no model and finds no fault with one before Nabla's lists are there", async () => {
  using stack = new DisposableStack();
  const base = makeTestBuilder();
  const { data } = base.bases.current();
  const bases = hostValue<ReturnType<NablaBuilder["bases"]["current"]>>({
    phase: "loading",
    data: null,
  });
  const input = {
    agents: [{ ...PLAIN_AGENT, provider: "claude", model: "claude-opus-4-6", effort: "high" }],
  };
  const router = await openCard(
    stack,
    "lists-late",
    { ...base, bases: { ...bases, retry: () => {} } },
    { input },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const warning = page.getByText("Choose an available effort", { exact: true });
  await expect.element(create).toBeDisabled();
  await expect.element(warning).not.toBeInTheDocument();
  await expect.element(page.getByText("claude · claude-opus-4-6")).not.toBeInTheDocument();

  bases.set({ phase: "ready", data });
  await expect.element(page.getByRole("button", { name: "Model: Claude Opus 4.6" })).toBeVisible();
  await expect.element(create).toBeEnabled();
  await expect.element(warning).not.toBeInTheDocument();
});

it("moves an agent the plan put on a signed-out company to one that is ready", async () => {
  using stack = new DisposableStack();
  const base = makeTestBuilder();
  const builder: NablaBuilder = {
    ...base,
    bases: hostRead([...base.bases.current().data!, CODEX_SIGNED_OUT]),
  };
  const input = {
    agents: [{ ...PLAIN_AGENT, provider: "codex", model: "gpt-6-sol", effort: "high" }],
  };
  const router = await openCard(stack, "other-company", builder, { input });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  await expect.element(create).not.toBeInTheDocument();

  await choose("Model", "Claude Sonnet 4.6");
  await expect.element(page.getByRole("button", { name: "Effort: High" })).toBeVisible();
  await create.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer"]));
  expect(builder.saveAgent).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ id: "cad_designer" }),
    expect.objectContaining({ base: "claude", model: "claude-sonnet-4-6", effort: "high" }),
    expect.any(Function),
  );
});

it("puts an agent on Antigravity as the plan names it, without the app it can't use there", async () => {
  using stack = new DisposableStack();
  const base = makeTestBuilder();
  const builder = {
    ...base,
    bases: hostRead<ReadonlyArray<BuilderBase>>([
      ...base.bases.current().data!,
      {
        id: "agy",
        name: "Antigravity",
        driver: "antigravity",
        provider: "antigravity",
        ready: true,
        models: [{ id: "gemini-4-neon", name: "Gemini Neon", efforts: ["low", "high"] }],
      },
    ]),
  } satisfies NablaBuilder;
  const agent = {
    ...PLAIN_AGENT,
    provider: "gemini",
    model: "gemini-4-neon-high",
    apps: [{ id: "fusion", name: "Fusion" }],
  };
  const router = await openCard(stack, "on-antigravity", builder, { input: { agents: [agent] } });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "Model: Gemini Neon" })).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Effort: High" })).toBeVisible();
  expect(capabilityCard("app:fusion")?.textContent).toContain("Requires Claude Code or Codex");

  await create.click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(builder.saveAgent).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ id: "cad_designer", apps: [] }),
    expect.objectContaining({
      base: "agy",
      provider: "antigravity",
      model: "gemini-4-neon",
      effort: "high",
    }),
    expect.any(Function),
  );
  expect(builder.apps.connect).not.toHaveBeenCalled();
});

const DEEPSEEK_BASE: BuilderBase = {
  id: "deepseek",
  name: "DeepSeek",
  driver: "acpRegistry",
  provider: "dsh",
  ready: false,
  personOnly: true,
  connect: "dsh",
  supportedRuntimeModes: ["approval-required", "auto-accept-edits", "full-access"],
  models: [
    {
      id: "deepseek-official/deepseek-flash",
      name: "DeepSeek V4.1 Flash",
      efforts: ["low", "max"],
    },
    { id: "deepseek-official/deepseek-v4-pro", name: "DeepSeek V4 Pro", efforts: ["low", "max"] },
  ],
};

it("connects DeepSeek from the card of an agent for it, then makes the agent there", async () => {
  using stack = new DisposableStack();
  const base = makeTestBuilder();
  const others = base.bases.current().data!;
  const bases = hostRead<ReadonlyArray<BuilderBase>>([...others, DEEPSEEK_BASE]);
  const run = vi.fn<NonNullable<NablaProviderHost["run"]>>(async () => {
    bases.set({ phase: "ready", data: [...others, { ...DEEPSEEK_BASE, ready: true }] });
    return "deepseek";
  });
  const connect = { look: () => hostRead(deepseek), run };
  const builder = { ...base, bases, connect } satisfies NablaBuilder;
  const agent = { ...PLAIN_AGENT, provider: "deepseek", model: "deepseek-v4-pro", effort: "max" };
  const router = await openCard(stack, "on-deepseek", builder, { input: { agents: [agent] } });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Connect DeepSeek first")).toBeVisible();
  await expect.element(page.getByText("DeepSeek V4 Pro", { exact: true })).toBeVisible();
  await expect.element(create).not.toBeInTheDocument();
  expect(run).not.toHaveBeenCalled();

  await page.getByRole("button", { name: "Connect", exact: true }).click();
  expect(run).toHaveBeenCalledExactlyOnceWith("dsh");
  await expect.element(page.getByRole("button", { name: "Model: DeepSeek V4 Pro" })).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Effort: Max" })).toBeVisible();
  await page.getByRole("button", { name: "Permissions: Auto-accept edits" }).click();
  await expect.element(page.getByRole("menuitemradio", { name: "Supervised" })).toBeVisible();
  await expect.element(page.getByRole("menuitemradio", { name: "Auto" })).not.toBeInTheDocument();
  await userEvent.keyboard("{Escape}");

  await create.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer"]));
  expect(builder.saveAgent).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ id: "cad_designer" }),
    expect.objectContaining({
      base: "deepseek",
      provider: "dsh",
      model: "deepseek-official/deepseek-v4-pro",
      effort: "max",
    }),
    expect.any(Function),
  );
});

it("opens Agent Hub where this Nabla has no window that connects DeepSeek", async () => {
  using stack = new DisposableStack();
  const base = makeTestBuilder();
  const builder = { ...base, bases: hostRead([...base.bases.current().data!, DEEPSEEK_BASE]) };
  const agent = { ...PLAIN_AGENT, provider: "deepseek" };
  const router = await openCard(stack, "no-connect-window", builder, {
    input: { agents: [agent] },
  });
  const host = makeTestNablaHost({ builder });
  setNablaHost(host);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  expect(host.openPlace).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ place: "agents" }),
  );
});

it("ignores the retired delegation option in an older card when choosing a model", async () => {
  using stack = new DisposableStack();
  const base = makeTestBuilder();
  const ready = { ...DEEPSEEK_BASE, ready: true };
  const builder = { ...base, bases: hostRead([...base.bases.current().data!, ready]) };
  const input = {
    agents: [
      { ...PLAIN_AGENT, delegatable: true },
      { ...PLAIN_AGENT, id: "critic", name: "Critic", provider: "dsh", delegatable: true },
    ],
  };
  const router = await openCard(stack, "deepseek-delegatable", builder, { input });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Works for other agents")).not.toBeInTheDocument();
  await expect
    .element(page.getByRole("button", { name: "Critic Model: DeepSeek V4.1 Flash" }))
    .toBeVisible();
  await page.getByRole("button", { name: "CAD Designer Model: Claude Opus 4.6" }).click();
  const models = page.getByRole("menuitemradio");
  await expect.element(models.first()).toBeVisible();
  expect(models.elements().map((option) => option.textContent)).toEqual(
    expect.arrayContaining(["Claude Opus 4.6", "Claude Sonnet 4.6", "DeepSeek V4 Pro"]),
  );
});

it("makes the agents that can run and says on its own row why another can't", async () => {
  using stack = new DisposableStack();
  const base = makeTestBuilder();
  const builder: NablaBuilder = {
    ...base,
    bases: hostRead([...base.bases.current().data!, CODEX_SIGNED_OUT]),
  };
  const critic = { ...PLAIN_AGENT, id: "critic", name: "Critic", provider: "codex" };
  const input = { agents: [PLAIN_AGENT, { ...critic, model: "gpt-6-sol" }] };
  const router = await openCard(stack, "one-blocked", builder, { input });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Sign in to Codex first")).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Sign in" })).toBeVisible();

  await create.click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(replies()[0]).toContain("✓ CAD Designer  ✕ Critic");
  expect(replies()[0]).toContain("Critic: Sign in to Codex first");
  expect(vi.mocked(builder.saveAgent).mock.calls.map(([agent]) => agent.id)).toEqual([
    "cad_designer",
  ]);
});

it("resolves openBuildAgent after draft creation and aborts cleanly on host timeout", async () => {
  using stack = new DisposableStack();
  const focus = vi.fn();
  const idleRouter = getRouter(createMemoryHistory({ initialEntries: ["/"] }));
  await idleRouter.load();
  const draft = { provider: "deepseek", providerLabel: "DeepSeek", model: "deepseek-v4-pro" };

  // Host aborts before primary environment is live: no late draft after environment connects.
  const ac = new AbortController();
  const openIdle = createNablaBuildDraftOpener(idleRouter, { focusComposer: focus });
  const pending = openIdle(draft, { signal: ac.signal });
  ac.abort();
  expect(await pending).toEqual({ ok: false, reason: "cancelled" });
  // A computer Connect opens while it waits for Chat: once Chat is live it gives way, no late draft.
  const superseded = openIdle(draft);
  takeChatRequest();

  const router = await openCard(stack, "handoff-draft", makeTestBuilder());
  expect(await superseded).toEqual({ ok: false, reason: "cancelled" });
  expect(idleRouter.state.location.href).toBe("/");
  expect(focus).not.toHaveBeenCalled();

  const openBuild = createNablaBuildDraftOpener(router, { focusComposer: focus });
  const result = await openBuild(draft);
  expect(idleRouter.state.location.href).toBe("/");
  expect(result.ok).toBe(true);
  expect(idleRouter.state.location.href).toBe("/");
  expect(focus).toHaveBeenCalledTimes(1);
  if (result.ok) {
    expect(useComposerDraftStore.getState().getComposerDraft(result.draftId)?.prompt).toBe(
      formatBuildAgentPrompt(draft),
    );
  }
});

const PLAN_ITEMS = [
  {
    kind: "plugin",
    mode: "attach",
    id: "mesh_check",
    title: "Mesh Inspector",
    description: "Find gaps and overlapping faces.",
    icon: "layers",
    provider: "mcp",
    status: "pending",
  },
  {
    kind: "app",
    mode: "attach",
    id: "fusion",
    title: "Fusion",
    description: "Edit parametric CAD models.",
    icon: "box",
    status: "pending",
  },
  {
    kind: "oss_program",
    mode: "attach",
    id: "blender",
    title: "Blender",
    description: "Inspect meshes before export.",
    icon: "box",
    provider: "manual",
    status: "pending",
  },
  {
    kind: "skill",
    mode: "attach",
    id: "cad_review",
    title: "Design review",
    description: "Review dimensions and tolerances.",
    icon: "book",
    status: "pending",
  },
] as const satisfies NablaBuildCapabilityInput["items"];

const NEW_AGENT_PLAN: NablaBuildCapabilityInput = {
  version: 1,
  type: "capability_suggestion",
  id: "part_plan",
  question: "Create a Part Checker for these parts?",
  reason: "It checks wall thickness before export.",
  agent: {
    id: "part_checker",
    name: "Part Checker",
    description: "Checks printed parts before export.",
    instructions: "Write every dimension in millimeters.",
  },
  items: PLAN_ITEMS,
};

const EXISTING_AGENT_PLAN: NablaBuildCapabilityInput = {
  version: 1,
  type: "capability_suggestion",
  id: "review_plan",
  question: "Add these to Reviewer?",
  reason: "It reviews CAD files.",
  items: PLAN_ITEMS.map((item) => ({ ...item, target_agent_id: "reviewer" })),
};

/** Nabla's side of capability cards: it applies what the person approves and leaves apps to connect. */
function makeCapabilityBuilder() {
  return {
    ...makeTestBuilder(),
    apps: makeTestApps({ state: "connected" }, () => true),
    decideCapability: vi.fn<NonNullable<NablaBuilder["decideCapability"]>>(async (decision) => {
      const { suggestion } = decision;
      if (decision.action === "dismiss") {
        return { version: 1, id: suggestion.id, status: "dismissed", items: [] };
      }
      const agentId = suggestion.agent?.id ?? decision.target_agent_id;
      const ids = decision.selected_ids ?? [];
      return {
        version: 1,
        id: suggestion.id,
        status: "applied",
        agentId,
        items: ids.map((id) => ({ id, status: id === "fusion" ? "accepted" : "applied" })),
        attached_ids: ids.filter((id) => id !== "fusion"),
        connections: ids.includes("fusion") ? [{ action: "connect", agentId, id: "fusion" }] : [],
        ...(suggestion.agent
          ? { launch: { action: "openAgent", agentId, instanceId: `nabla-${agentId}` } }
          : {}),
      };
    }),
  } satisfies NablaBuilder;
}

/** One card of a `nabla-capability` answer. A locator keeps the text its row had, so find it again. */
const capabilityCard = (id: string) => document.querySelector<HTMLElement>(`[data-item="${id}"]`);
const capabilityButton = (id: string, name: string) =>
  page.elementLocator(capabilityCard(id)!).getByRole("button", { name, exact: true });
const statusOf = (id: string) => capabilityCard(id)?.getAttribute("data-status");

it("shows the pending cancellation on each included part of an agent proposal", async () => {
  using stack = new DisposableStack();
  const builder = makeCapabilityBuilder();
  let finishCancel!: () => void;
  const pending = new Promise<void>((resolve) => {
    finishCancel = resolve;
  });
  const decide = builder.decideCapability.getMockImplementation()!;
  builder.decideCapability.mockImplementationOnce(async (input) => {
    await pending;
    return decide(input);
  });
  const router = await openCard(stack, "cancelling-parts", builder, { capability: NEW_AGENT_PLAN });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Leave out Design review" }).click();
  await page.getByRole("button", { name: "Cancel Part Checker" }).click();
  try {
    await expect.element(page.getByText("Cancelling…").first()).toBeVisible();
    expect(capabilityCard("mesh_check")?.textContent).toContain("Cancelling…");
    expect(capabilityCard("fusion")?.textContent).toContain("Cancelling…");
    expect(statusOf("cad_review")).toBe("declined");
  } finally {
    finishCancel();
  }
  await vi.waitFor(() => expect(statusOf("fusion")).toBe("declined"));
  expect(builder.apps.connect).not.toHaveBeenCalled();
});

it("distinguishes restoring a proposal item from reconnecting after approval", async () => {
  using stack = new DisposableStack();
  const builder = makeCapabilityBuilder();
  builder.apps = makeTestApps({ state: "cancelled" }, () => true);
  const router = await openCard(stack, "reconnect", builder, { capability: NEW_AGENT_PLAN });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Leave out Fusion" }).click();
  await page.getByRole("button", { name: "Add Fusion back" }).click();
  expect(builder.apps.connect).not.toHaveBeenCalled();
  await page.getByRole("button", { name: "Approve" }).click();
  await vi.waitFor(() => expect(statusOf("fusion")).toBe("declined"));
  expect(page.getByRole("button", { name: "Add Fusion back" }).query()).toBeNull();
  await page.getByRole("button", { name: "Reconnect Fusion" }).click();
  expect(builder.apps.connect).toHaveBeenCalledTimes(2);
  expect(builder.decideCapability).toHaveBeenCalledTimes(1);
});

it("shows an MCP server of an app Nabla knows as that app, and any other as a plug", async () => {
  using stack = new DisposableStack();
  const AppMark = () => <svg data-app-mark="" />;
  const router = await openCard(
    stack,
    "known-app",
    {
      ...makeTestBuilder(),
      knownApp: (id) => (id === "filesystem" ? { name: "Files", icon: AppMark } : null),
    },
    {
      input: { agents: [{ ...AGENT.agents[0], tools: ["filesystem", "bench"], apps: [] }] },
    },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByRole("button", { name: "Leave out Files" })).toBeVisible();
  expect(capabilityCard("tool:filesystem")?.querySelector("[data-app-mark]")).not.toBeNull();
  expect(capabilityCard("tool:bench")?.querySelector("[data-app-mark]")).toBeNull();
  expect(capabilityCard("tool:bench")?.querySelector("svg.lucide-plug")).not.toBeNull();
});

it("leads a line from each step to its part, and none where the plan names no step", async () => {
  using stack = new DisposableStack();
  const skill = AGENT.agents[0]!.newSkills![0]!;
  const { name: id, title, description, icon } = skill;
  const own = {
    ...skill,
    name: "page_to_shots",
    title: "Page picture to film shots",
    description: "Turns the page into the shots of a film.",
  };
  const router = await openCard(stack, "steps", makeTestBuilder(), {
    input: {
      agents: [
        {
          ...PLAIN_AGENT,
          newSkills: [skill, own],
          items: [
            {
              id,
              kind: "skill",
              mode: "create",
              title,
              description,
              icon,
              step: "Check the walls",
            },
          ],
        },
      ],
    },
  });
  stack.defer(() => void page.viewport(1280, 720));
  await page.viewport(1280, 720);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeEnabled();
  const [stepped, plain] = [id, own.name].map((name) => capabilityCard(`skill:${name}`)!);
  expect(stepped!.firstElementChild).toHaveTextContent("Check the walls");
  expect(stepped!.firstElementChild!.children).toHaveLength(2);
  expect(plain!.firstElementChild!.children).toHaveLength(0);
  // Both columns read whole: a long name and what stands in for its reason take two lines.
  for (const text of [own.title, own.description]) {
    const cell = page.elementLocator(plain!).getByText(text).element();
    expect(cell.scrollHeight).toBeLessThanOrEqual(cell.clientHeight);
  }
});

it("says which app spends credits while the person can still decide on it", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder({ state: "needs_sign_in" });
  const { catalog } = builder.apps;
  const fusion = catalog.current()[0]!;
  catalog.set([
    { ...fusion, paid: true },
    { ...fusion, id: "notion", name: "Notion" },
  ]);
  const apps = [
    { id: "fusion", name: "Fusion" },
    { id: "notion", name: "Notion" },
  ];
  const router = await openCard(stack, "paid-app", builder, {
    input: { agents: [{ ...AGENT.agents[0]!, apps }] },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const spends = () =>
    apps.map(({ id }) => capabilityCard(`app:${id}`)?.textContent?.includes("Uses credits"));
  await expect.element(create).toBeEnabled();
  expect(spends()).toEqual([true, false]);
  await page.getByRole("button", { name: "Leave out Fusion" }).click();
  await vi.waitFor(() => expect(spends()).toEqual([false, false]));
  await page.getByRole("button", { name: "Add Fusion back" }).click();
  await vi.waitFor(() => expect(spends()).toEqual([true, false]));
});

/** What the card's parts asked the chat for, oldest first; none of it answers the card. */
const requests = () =>
  dispatchedCommands().flatMap((command) =>
    command.type === "message.dispatch" && command.messageId.startsWith(ASK_PREFIX)
      ? [{ id: command.messageId, text: command.text }]
      : [],
  );
const line = (text: string | undefined) => text?.split("\n")[0];

const GODOT = { id: "use_godot", here: false, get: "winget install GodotEngine.GodotEngine" };
/** Nabla knows Godot, which this computer has once `look` says so. */
function withGodot(builder: ReturnType<typeof makeTestBuilder>) {
  const look = hostRead([GODOT]);
  return {
    look,
    builder: {
      ...builder,
      knownTool: (id: string) => (id === GODOT.id ? { name: "Godot", icon: null } : null),
      tools: vi.fn<NonNullable<NablaBuilder["tools"]>>(() => look),
    } satisfies NablaBuilder,
  };
}
const godotSkill = { ...AGENT.agents[0]!.newSkills![0]!, name: GODOT.id, title: "Using Godot" };

it("asks the chat to install a missing program, on a card that stays open until it is there", async () => {
  using stack = new DisposableStack();
  const name = "install-program";
  const { builder, look } = withGodot(makeTestBuilder());
  const router = await openCard(stack, name, builder, {
    input: { agents: [{ ...AGENT.agents[0]!, newSkills: [godotSkill], apps: [] }] },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const install = page.getByRole("button", { name: "Install Godot" });
  await install.click();
  await vi.waitFor(() => expect(requests()).toHaveLength(1));
  expect(builder.tools).toHaveBeenLastCalledWith([GODOT.id]);
  const [request] = requests();
  expect(request?.id).toContain(`${ASK_PREFIX}card-${name}:${GODOT.id}:`);
  expect(line(request?.text)).toBe("Install Godot on this computer");
  expect(request?.text).toContain(GODOT.get);

  const thread = threadWithHistory(`thread-build-${name}`, 1);
  const run = runningRun(thread.id, "asked", 2, request!.id);
  await emitThreadEvent(thread.id, { type: "run.created", payload: run });
  await expect.element(page.getByText("Installing…")).toBeVisible();
  await expect.element(install).not.toBeInTheDocument();
  await expect.element(create).toBeEnabled();

  // It ended without the program, so the person can ask again.
  await emitThreadEvent(thread.id, {
    type: "run.updated",
    payload: { ...run, status: "completed", completedAt: run.startedAt },
  });
  await expect.element(install).toBeVisible();
  look.set({ phase: "ready", data: [{ ...GODOT, here: true }] });
  await expect.element(install).not.toBeInTheDocument();
  expect(capabilityCard(`skill:${GODOT.id}`)?.textContent).not.toContain("Installing…");

  await create.click();
  await vi.waitFor(() => expect(replies().map(line)).toContain("✓ CAD Designer"));
  expect(requests()).toHaveLength(1);
});

it("still offers the install of a program the agent was made without", async () => {
  using stack = new DisposableStack();
  const { builder } = withGodot(makeTestBuilder());
  const router = await openCard(stack, "install-later", builder, {
    input: { agents: [{ ...AGENT.agents[0]!, newSkills: [godotSkill], apps: [] }] },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await create.click();
  await vi.waitFor(() => expect(replies().map(line)).toEqual(["✓ CAD Designer"]));
  // The agent hears it too, so it can offer the same.
  expect(replies()[0]).toContain("Godot isn't on this computer yet");
  expect(capabilityCard("tool:filesystem")?.textContent).toContain("Added");
  expect(capabilityCard(`skill:${GODOT.id}`)?.textContent).not.toContain("Added");
  await page.getByRole("button", { name: "Install Godot" }).click();
  await vi.waitFor(() => expect(requests()).toHaveLength(1));
});

it("asks the chat to put right an app that didn't connect", async () => {
  using stack = new DisposableStack();
  const name = "fix-app";
  const failed = { state: "failed", code: "network", reason: "Not running" } as const;
  const router = await openCard(stack, name, makeTestBuilder(failed));
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await create.click();
  await vi.waitFor(() => expect(statusOf("app:fusion")).toBe("failed"));
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(capabilityCard("app:fusion")?.textContent).toContain("Not running");
  await page.getByRole("button", { name: "Fix Fusion" }).click();
  await vi.waitFor(() => expect(requests()).toHaveLength(1));
  const [request] = requests();
  expect(request?.id).toContain(`${ASK_PREFIX}card-${name}:fusion@cad_designer:`);
  expect(line(request?.text)).toBe("Connect Fusion to CAD Designer");
  expect(request?.text).toContain("Not running");
});

it("asks the chat for something else where a part can't be used", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const { catalog } = builder.apps;
  catalog.set([{ ...catalog.current()[0]!, unavailable: "Not available on this computer" }]);
  const router = await openCard(stack, "replace-app", builder);
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeEnabled();
  const row = capabilityCard("app:fusion");
  expect(row?.textContent).toContain("Unavailable");
  expect(row?.textContent).toContain("Not available on this computer");
  await page.getByRole("button", { name: "Fix Fusion" }).click();
  await vi.waitFor(() => expect(requests()).toHaveLength(1));
  expect(line(requests()[0]?.text)).toBe("Find something to use instead of Fusion");
  await create.click();
  await vi.waitFor(() => expect(replies().map(line)).toContain("✓ CAD Designer"));
  expect(builder.saveAgent.mock.calls[0]?.[0].apps).toEqual([]);
});

it("creates a new agent with the parts the person keeps in one approval, then opens it", async () => {
  using stack = new DisposableStack();
  const builder = makeCapabilityBuilder();
  const router = await openCard(stack, "cap-agent", builder, { capability: NEW_AGENT_PLAN });
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await page.getByRole("button", { name: "Leave out Design review" }).click();
  expect(statusOf("cad_review")).toBe("declined");
  expect(capabilityCard("blender")?.getAttribute("data-action")).toBe("unsupported");
  await page.getByRole("button", { name: "Approve" }).click();

  const launch = page.getByRole("button", { name: "Try it" });
  await expect.element(launch).toBeVisible();
  expect(builder.decideCapability).toHaveBeenCalledExactlyOnceWith({
    threadId: "thread-build-cap-agent",
    messageId: "card-cap-agent",
    suggestion: NEW_AGENT_PLAN,
    action: "accept",
    baseAgent: "claude",
    selected_ids: ["mesh_check", "fusion"],
  });
  expect(builder.apps.connect).toHaveBeenCalledExactlyOnceWith([
    { appId: "fusion", agentId: "part_checker" },
  ]);
  expect(["mesh_check", "fusion", "cad_review"].map(statusOf)).toEqual([
    "succeeded",
    "succeeded",
    "declined",
  ]);
  await launch.click();
  expect(openCreatedAgent).toHaveBeenCalledWith("part_checker");
  expect(builder.saveAgent).not.toHaveBeenCalled();
  expect(replies()).toEqual([]);
});

it("keeps each agent's permissions paired with its own instructions", async () => {
  using stack = new DisposableStack();
  const router = await openCard(stack, "access-review", makeTestBuilder(), {
    input: {
      agents: [
        {
          id: "writer",
          name: "Writer",
          description: "Write drafts.",
          access: "edits",
          instructions: "Check the draft.",
        },
        {
          id: "reader",
          name: "Reader",
          description: "Review drafts.",
          access: "read",
          instructions: "Check the draft.",
        },
      ],
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "2 agents · Details" }).click();
  const dialog = page.getByRole("dialog");
  await expect.element(dialog.getByText("Permissions · writer")).toBeVisible();
  expect(dialog.getByText("Permissions · writer").element().parentElement?.textContent).toContain(
    "Auto-accept edits",
  );
  expect(dialog.getByText("Permissions · reader").element().parentElement?.textContent).toContain(
    "Supervised",
  );
});

it("reviews the whole instructions, hiding only what looks like a secret", async () => {
  using stack = new DisposableStack();
  const link = "https://example.invalid/details";
  const instructions = `Read ${link}\nPassword: hunter\n\nThen check every size.`;
  const router = await openCard(stack, "redacted-builder", makeTestBuilder(), {
    input: { agents: [{ ...AGENT.agents[0], instructions }] },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await details.click();
  const dialog = page.getByRole("dialog");
  await expect.element(dialog.getByText(/Auto-accept edits/).first()).toBeVisible();
  const text = dialog.element().textContent;
  expect(text).toContain(AGENT.agents[0]!.description);
  expect(text).toContain(`Read ${link}\nContent hidden\nThen check every size.`);
  expect(document.body.textContent).not.toContain("hunter");
  expect(dialog.element().querySelector("a")).toBeNull();
});

it("lets the person toggle RuntimeMode permissions on AgentCard and saves the selected mode", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const agent = { ...AGENT.agents[0]!, access: "read" as const, apps: [], tools: [] };
  const router = await openCard(stack, "toggle-permission", builder, {
    input: { agents: [agent] },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const permissionChip = page.getByRole("button", { name: "Permissions: Supervised" });
  await expect.element(permissionChip).toBeVisible();
  await permissionChip.click();
  await page.getByRole("menuitemradio", { name: "Full access" }).click();
  await expect
    .element(page.getByRole("button", { name: "Permissions: Full access" }))
    .toBeVisible();
  await create.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer"]));
  expect(builder.saveAgent).toHaveBeenCalledWith(
    expect.objectContaining({ id: "cad_designer", runtimeMode: "full-access" }),
    expect.objectContaining({ runtimeMode: "full-access" }),
    expect.any(Function),
  );
  expect(
    document
      .querySelector('[data-agent-permission="cad_designer"]')
      ?.getAttribute("data-runtime-mode"),
  ).toBe("full-access");
});

it("filters permissions by driver capabilities and safely steps down when switching models across bases", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  builder.bases.set({
    phase: "ready",
    data: [
      {
        id: "claude",
        name: "Claude Code",
        driver: "claudeAgent",
        ready: true,
        supportedRuntimeModes: ["approval-required", "auto-accept-edits", "auto", "full-access"],
        models: [{ id: "claude-opus-4-6", name: "Claude Opus 4.6", efforts: ["low", "high"] }],
      },
      {
        id: "antigravity",
        name: "Antigravity",
        driver: "antigravity",
        ready: true,
        supportedRuntimeModes: ["approval-required", "auto-accept-edits", "full-access"],
        models: [{ id: "gemini-4-neon", name: "Gemini 4 Neon" }],
      },
    ],
  });
  const agent = {
    ...AGENT.agents[0]!,
    model: "claude-opus-4-6",
    access: "edits" as const,
    apps: [],
    tools: [],
  };
  const router = await openCard(stack, "switch-driver-mode", builder, {
    input: { agents: [agent] },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Permissions: Auto-accept edits" }).click();
  await page.getByRole("menuitemradio", { name: "Auto" }).click();
  await expect.element(page.getByRole("button", { name: "Permissions: Auto" })).toBeVisible();

  await choose("Model", "Gemini 4 Neon");
  await page.getByRole("button", { name: "Permissions: Auto-accept edits" }).click();
  await expect.element(page.getByRole("menuitemradio", { name: "Supervised" })).toBeVisible();
  await expect.element(page.getByRole("menuitemradio", { name: "Auto" })).not.toBeInTheDocument();
  await userEvent.keyboard("{Escape}");
  await expect
    .element(page.getByRole("menuitemradio", { name: "Supervised" }))
    .not.toBeInTheDocument();

  await create.click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer"]));
  expect(builder.saveAgent).toHaveBeenCalledWith(
    expect.objectContaining({ id: "cad_designer", runtimeMode: "auto-accept-edits" }),
    expect.objectContaining({
      base: "antigravity",
      model: "gemini-4-neon",
      runtimeMode: "auto-accept-edits",
    }),
    expect.any(Function),
  );
});

it("keeps links out of the proposal, and shows them in its review as plain text", async () => {
  using stack = new DisposableStack();
  const link = "https://example.invalid/connect";
  const router = await openCard(stack, "cap-private", makeCapabilityBuilder(), {
    capability: {
      ...NEW_AGENT_PLAN,
      question: `Open ${link}?`,
      agent: { ...NEW_AGENT_PLAN.agent!, access: "edits", instructions: `Check ${link}` },
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Part Checker · Details" }).click();
  const review = page.getByRole("dialog");
  await expect.element(review.getByText(`Check ${link}`)).toBeVisible();
  await expect.element(review.getByText("Edits files")).toBeVisible();
  await expect.element(review.getByText(NEW_AGENT_PLAN.agent!.description)).toBeVisible();
  expect(review.element().querySelector("a")).toBeNull();
  expect(document.body.textContent).not.toContain(`Open ${link}`);
});

it("retries a failed cancellation without approving or connecting anything", async () => {
  using stack = new DisposableStack();
  const builder = makeCapabilityBuilder();
  builder.decideCapability.mockRejectedValueOnce(new Error("Offline"));
  const router = await openCard(stack, "cap-cancel", builder, { capability: EXISTING_AGENT_PLAN });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText(EXISTING_AGENT_PLAN.question)).toBeVisible();
  await page.getByRole("button", { name: "Cancel Design review", exact: true }).click();
  await page.getByRole("button", { name: "Retry cancel" }).click();
  await vi.waitFor(() => expect(statusOf("cad_review")).toBe("declined"));
  expect(builder.decideCapability.mock.calls.map(([d]) => [d.action, d.item_id])).toEqual([
    ["dismiss", "cad_review"],
    ["dismiss", "cad_review"],
  ]);
  expect(builder.apps.connect).not.toHaveBeenCalled();
});

it("reviews a new tool's template, target and change before deciding", async () => {
  using stack = new DisposableStack();
  const builder = makeCapabilityBuilder();
  const router = await openCard(stack, "cap-review", builder, {
    capability: {
      ...EXISTING_AGENT_PLAN,
      items: [
        {
          kind: "tool",
          mode: "create",
          id: "matches",
          title: "Count matches",
          description: "Count matching lines.",
          icon: "wrench",
          target_agent_id: "reviewer",
          template: "count_matches",
          status: "pending",
        },
      ],
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("button", { name: "Count matches · Details" }).click();
  const dialog = page.getByRole("dialog");
  await expect.element(dialog.getByText("Create and add · matches")).toBeVisible();
  expect(dialog.element().textContent).toContain("reviewer");
  expect(dialog.element().textContent).toContain("count_matches");
  expect(builder.decideCapability).not.toHaveBeenCalled();
});

it("closes a failed approval here without deciding it again", async () => {
  using stack = new DisposableStack();
  const builder = makeCapabilityBuilder();
  builder.decideCapability.mockRejectedValueOnce(new Error("Nabla went away"));
  const router = await openCard(stack, "cap-failed", builder, { capability: NEW_AGENT_PLAN });
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await page.getByRole("button", { name: "Approve" }).click();
  await vi.waitFor(() =>
    expect(
      document
        .querySelector('[data-nabla-inline-card="agent_create"]')
        ?.getAttribute("data-status"),
    ).toBe("failed"),
  );
  await expect.element(retry).toBeVisible();
  expect(document.body.textContent).not.toContain("Nabla went away");
  await page.getByRole("button", { name: "Cancel Part Checker", exact: true }).click();
  await expect.element(retry).not.toBeInTheDocument();
  expect(
    document.querySelector('[data-nabla-inline-card="agent_create"]')?.getAttribute("data-status"),
  ).toBe("declined");
  expect(builder.decideCapability).toHaveBeenCalledTimes(1);
});

it("decides each part for an existing agent on its own and connects its app itself", async () => {
  using stack = new DisposableStack();
  const builder = makeCapabilityBuilder();
  const router = await openCard(stack, "cap-existing", builder, {
    capability: EXISTING_AGENT_PLAN,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const message = { threadId: "thread-build-cap-existing", messageId: "card-cap-existing" };

  await expect.element(page.getByText(EXISTING_AGENT_PLAN.question)).toBeVisible();
  expect(capabilityCard("blender")?.textContent).toContain("Unavailable");
  await capabilityButton("mesh_check", "Mesh Inspector · Details").click();
  await expect
    .element(page.getByRole("dialog").getByText("Add existing · mesh_check"))
    .toBeVisible();
  await expect.element(page.getByText("reviewer", { exact: true })).toBeVisible();
  await page.getByRole("dialog").getByRole("button", { name: "Close", exact: true }).click();
  await capabilityButton("mesh_check", "Approve").click();
  await vi.waitFor(() => expect(capabilityCard("mesh_check")?.textContent).toContain("Added"));
  expect(builder.decideCapability).toHaveBeenCalledExactlyOnceWith({
    ...message,
    suggestion: EXISTING_AGENT_PLAN,
    action: "accept",
    target_agent_id: "reviewer",
    selected_ids: ["mesh_check"],
    item_id: "mesh_check",
  });

  await capabilityButton("fusion", "Connect").click();
  await vi.waitFor(() => expect(capabilityCard("fusion")?.textContent).toContain("Connected"));
  expect(builder.apps.connect).toHaveBeenCalledExactlyOnceWith([
    { appId: "fusion", agentId: "reviewer" },
  ]);

  await capabilityButton("cad_review", "Cancel Design review").click();
  await vi.waitFor(() => expect(statusOf("cad_review")).toBe("declined"));
  expect(builder.decideCapability).toHaveBeenCalledTimes(2);
  expect(builder.decideCapability).toHaveBeenLastCalledWith({
    ...message,
    suggestion: EXISTING_AGENT_PLAN,
    action: "dismiss",
    item_id: "cad_review",
  });
  expect(replies()).toEqual([]);
});

it("lets the user pick team members, set a lead, and add extra choices in Chat", async () => {
  using stack = new DisposableStack();
  const baseBuilder = makeTestBuilder();
  const builder: NablaBuilder = {
    ...baseBuilder,
    bases: hostRead([
      {
        id: "claude",
        name: "Claude Code",
        driver: "claudeAgent",
        ready: true,
        models: [{ id: "claude-sonnet-4-6", name: "Claude Sonnet 4.6" }],
      },
      {
        id: "codex",
        name: "Codex",
        driver: "codex",
        ready: true,
        models: [{ id: "gpt-5.4", name: "GPT-5.4" }],
      },
    ]),
  };
  const router = await openCard(stack, "team-picker", builder, {
    tool: "nabla_build_ask",
    input: {
      question: "Which agents should join this team?",
      agentPicker: true,
      multiple: true,
      choices: [{ label: "Create new specialized agents", icon: "plus" }],
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await expect.element(page.getByText("Which agents should join this team?")).toBeVisible();
  const continueButton = page.getByRole("button", { name: "Continue", exact: true });
  await expect.element(continueButton).toBeDisabled();

  await page.getByRole("checkbox", { name: /Claude Code/ }).click();
  await page.getByRole("checkbox", { name: /Codex/ }).click();
  await page.getByRole("button", { name: "Set Codex as lead", exact: true }).click();
  await page.getByRole("checkbox", { name: "Create new specialized agents", exact: true }).click();
  await expect.element(continueButton).toBeEnabled();
  await continueButton.click();

  await vi.waitFor(() =>
    expect(replies()).toEqual([
      "Members: Claude Code (claude), Codex · Lead: Codex · Also: Create new specialized agents",
    ]),
  );
});

it("restores picked members in read-only state after answering the team picker", async () => {
  using stack = new DisposableStack();
  const baseBuilder = makeTestBuilder();
  const builder: NablaBuilder = {
    ...baseBuilder,
    bases: hostRead([
      {
        id: "claude",
        name: "Claude Code",
        driver: "claudeAgent",
        ready: true,
        models: [{ id: "claude-sonnet-4-6", name: "Claude Sonnet 4.6" }],
      },
      {
        id: "codex",
        name: "Codex",
        driver: "codex",
        ready: true,
        models: [{ id: "gpt-5.4", name: "GPT-5.4" }],
      },
    ]),
  };
  const router = await openCard(stack, "team-picker-replay", builder, {
    tool: "nabla_build_ask",
    input: {
      question: "Which agents should join this team?",
      agentPicker: true,
      multiple: true,
    },
    recordedReply: "Members: Claude Code (claude), Codex · Lead: Claude Code (claude)",
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });

  await expect.element(page.getByRole("checkbox", { name: /Claude Code/ })).toBeChecked();
  await expect.element(page.getByRole("checkbox", { name: /Codex/ })).toBeChecked();
  await expect
    .element(page.getByRole("button", { name: "Continue", exact: true }))
    .not.toBeInTheDocument();
});

it("prefills a fresh Chat prompt draft without auto-sending", async () => {
  using stack = new DisposableStack();
  const focus = vi.fn();
  const router = await openCard(stack, "prompt-draft", makeTestBuilder());
  const openPrompt = createNablaPromptDraftOpener(router, { focusComposer: focus });
  const prompt = "Help me create a new Nabla Agent Team for PR reviews.";

  const ac = new AbortController();
  ac.abort();
  expect(await openPrompt({ prompt, kind: "team" }, { signal: ac.signal })).toEqual({
    ok: false,
    reason: "cancelled",
  });

  const result = await openPrompt({ prompt, kind: "team" });
  expect(result.ok).toBe(true);
  expect(focus).toHaveBeenCalledTimes(1);
  if (result.ok) {
    expect(useComposerDraftStore.getState().getComposerDraft(result.draftId)?.prompt).toBe(prompt);
  }
  expect(replies()).toEqual([]);
});

const swarmPlan = {
  question: "Go ahead with this goal?",
  title: "Python 3 port",
  goal: "Port every module of the payment service to Python 3.",
  doneWhen: ["All tests pass", "No module needs Python 2"],
  specialists: [
    {
      name: "Port checker",
      does: "Checks each ported module",
      instructions: "Run the module's own tests.",
      pieces: ["The payment API"],
    },
  ],
} satisfies NablaBuildSwarmInput;

/** Nabla's side of a swarm's card: two agents join, one is paid per use and one is signed out. */
function makeTestSwarm() {
  const access = "edits";
  const look = hostValue<{ readonly phase: "ready"; readonly data: SwarmLook }>({
    phase: "ready",
    data: { run: null, access },
  });
  const crews = new Map<string, ReturnType<typeof hostRead<SwarmCrew>>>();
  const agent = { why: [], left: null, metered: false, joins: true, easier: false };
  const crewFor = (ask: SwarmAsk): SwarmCrew => ({
    agents: [
      {
        ...agent,
        id: "codex",
        name: "Codex",
        model: "GPT-6.3 Astra",
        effort: "high",
        left: 80.4,
        why: ["Strongest at code here"],
      },
      {
        ...agent,
        id: "claude",
        name: "Claude Code",
        model: "Claude Opus 5.5",
        effort: "xhigh",
        left: 41,
        easier: true,
      },
      {
        ...agent,
        id: "paid",
        name: "Paid API",
        model: "GLM 5",
        effort: null,
        metered: true,
        joins: false,
      },
    ],
    away: [{ id: "gemini", name: "Gemini CLI", reason: "Sign in first" }],
    joined: ask.agents ?? ["codex", "claude"],
    lead: "codex",
    specialists: [
      { name: "Port checker", agent: "claude", model: "Claude Opus 5.5", effort: "max", why: [] },
    ],
    tools: ask.tools ? ["Port check", "Ruff"] : [],
    missing: [
      {
        name: "Ruff",
        does: "Checks Python code",
        cost: "Free",
        link: "https://docs.astral.sh/ruff",
      },
    ],
    atOnce: 6,
    problem: null,
  });
  const swarm = {
    look: () => ({ ...look, retry: () => {} }),
    crew: vi.fn<NablaSwarmHost["crew"]>((ask) => {
      const key = JSON.stringify(ask);
      const crew = crews.get(key) ?? hostRead(crewFor(ask));
      crews.set(key, crew);
      return crew;
    }),
    start: vi.fn<NablaSwarmHost["start"]>(async () => "run-1"),
    resume: vi.fn<NablaSwarmHost["resume"]>(async () => "run-2"),
    stop: vi.fn<NablaSwarmHost["stop"]>(async () => {}),
  } satisfies NablaSwarmHost;
  const run: SwarmRun = {
    id: "run-1",
    goal: swarmPlan.goal,
    status: "running",
    phase: "planning",
    paused: false,
    held: null,
    done: 0,
    total: 0,
    points: swarmPlan.doneWhen.map((text) => ({ text, state: "unchecked", why: null })),
    error: null,
    resetsAt: null,
    canResume: false,
  };
  return {
    swarm,
    show: (change: Partial<SwarmRun>) =>
      look.set({ phase: "ready", data: { run: { ...run, ...change }, access } }),
  };
}

it("starts a swarm with the goal, the agents and the access the person leaves on its card", async () => {
  using stack = new DisposableStack();
  const { swarm } = makeTestSwarm();
  const router = await openCard(
    stack,
    "swarm-start",
    { ...makeTestBuilder(), swarm },
    { tool: "nabla_build_swarm", input: { ...swarmPlan, access: null, tools: ["port_check"] } },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Go ahead with this goal?")).toBeVisible();
  await expect.element(page.getByText("No module needs Python 2")).toBeVisible();
  await expect.element(page.getByText("GPT-6.3 Astra · High")).toBeVisible();
  await expect.element(page.getByText("80% left")).toBeVisible();
  await expect.element(page.getByText("Easier pieces")).toBeVisible();
  await expect.element(page.getByText("About 6 at once")).toBeVisible();
  await expect.element(page.getByRole("checkbox", { name: "Codex" })).toBeChecked();
  await expect.element(page.getByRole("checkbox", { name: "Port checker" })).toBeChecked();

  // The chat tail has its own `Details`; the card's is a text button.
  await userEvent.click(
    [
      ...document
        .querySelector('[data-nabla-build="nabla_build_swarm"]')!
        .querySelectorAll("button"),
    ].find((button) => button.textContent === "Details")!,
  );
  const texts = page.getByRole("dialog", { name: "Details" });
  await expect.element(texts.getByText("Tools", { exact: true })).toBeVisible();
  expect(texts.element().textContent).toContain("• Port check\n• Ruff");
  expect(texts.element().textContent).toContain("own tests.\n\n1 piece\n• The payment API");
  await userEvent.keyboard("{Escape}");

  await page.getByRole("checkbox", { name: "Claude Code" }).click();
  await expect.element(page.getByRole("checkbox", { name: "Claude Code" })).not.toBeChecked();
  await expect.element(page.getByText("Pay per use")).not.toBeInTheDocument();
  await page.getByRole("button", { name: "2 more" }).click();
  await expect.element(page.getByText("Sign in first")).toBeVisible();
  await expect.element(page.getByRole("checkbox", { name: "Gemini CLI" })).toBeDisabled();
  await page.getByRole("checkbox", { name: "Paid API" }).click();

  await page.getByRole("button", { name: "Edit", exact: true }).click();
  await page.getByRole("textbox", { name: "Goal" }).fill("Port only the API.");
  await page.getByRole("textbox", { name: "Done when" }).fill("- API tests pass\n");
  // The crew is picked for a goal, so it is asked again once the person is done typing.
  expect(swarm.crew.mock.lastCall?.[0].goal).toBe(swarmPlan.goal);
  await page.getByRole("button", { name: "Done", exact: true }).click();
  await expect.element(page.getByText("API tests pass")).toBeVisible();
  expect(swarm.crew.mock.lastCall?.[0]).toMatchObject({
    goal: "Port only the API.",
    agents: ["codex", "paid"],
  });

  await page.getByRole("button", { name: "Permissions: Edit files" }).click();
  await page.getByRole("menuitemradio", { name: "Full access" }).click();
  await expect.element(page.getByText("This is more than the chat itself may do")).toBeVisible();

  await page.getByRole("button", { name: "Start", exact: true }).click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(swarm.start).toHaveBeenCalledExactlyOnceWith(
    { thread: "thread-build-swarm-start", item: "card-swarm-start" },
    {
      title: "Python 3 port",
      goal: "Port only the API.",
      doneWhen: ["API tests pass"],
      agents: ["codex", "paid"],
      access: "full",
      specialists: swarmPlan.specialists,
      tools: ["port_check"],
    },
  );
  expect(replies()[0]).toMatch(/^✓ Python 3 port\nThe person started it: run run-1, access full/u);
  expect(replies()[0]).toContain("They changed the goal: Port only the API.");
});

it("runs an agent on the model the person names, or says why it can't", async () => {
  using stack = new DisposableStack();
  const { swarm } = makeTestSwarm();
  const crew = swarm.crew.getMockImplementation()!;
  const models = [
    { id: "opus", name: "Claude Opus 5.5", efforts: ["high", "xhigh"] },
    { id: "haiku", name: "Claude Haiku 5.5", efforts: ["low", "high"] },
  ];
  const reads = new Map<string, ReturnType<NablaSwarmHost["crew"]>>();
  // Like Nabla: it knows the models it lists, and picks what nobody chose.
  swarm.crew.mockImplementation((ask) => {
    const key = JSON.stringify(ask);
    const data = crew(ask).current().data!;
    const { model = "opus", effort } = ask.chosen?.[0] ?? {};
    const known = models.find(({ id }) => id === model);
    const runs = { modelId: model, model: known?.name ?? null, effort: effort ?? "xhigh" };
    const read =
      reads.get(key) ??
      hostRead<SwarmCrew>({
        ...data,
        agents: data.agents.map((agent) =>
          agent.id === "claude" ? { ...agent, models, ...(known ? runs : {}) } : agent,
        ),
        problem: known ? null : `Claude Code has no model called '${model}'`,
      });
    reads.set(key, read);
    return read;
  });
  const chosen = [{ agent: "claude", model: "Haiku 9", effort: "low" }];
  const router = await openCard(
    stack,
    "swarm-model",
    { ...makeTestBuilder(), swarm },
    { tool: "nabla_build_swarm", input: { ...swarmPlan, chosen, atOnce: 10 } },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Claude Code has no model called 'Haiku 9'")).toBeVisible();
  await expect.element(page.getByText("Up to 10 at once")).toBeVisible();
  const start = page.getByRole("button", { name: "Start", exact: true });
  await expect.element(start).toBeDisabled();

  // The words lie on the row, and a press on them leaves the row's checkbox alone.
  await page.getByRole("button", { name: "Claude Code Model: Haiku 9" }).click();
  await page.getByRole("menuitemradio", { name: "Claude Haiku 5.5" }).click();
  await expect.element(start).toBeEnabled();
  await expect.element(page.getByRole("checkbox", { name: "Claude Code" })).toBeChecked();
  await page.getByRole("button", { name: "Claude Code Effort: Low" }).click();
  await page.getByRole("menuitemradio", { name: "Let Nabla pick" }).click();
  expect(swarm.crew.mock.lastCall?.[0].chosen).toEqual([{ agent: "claude", model: "haiku" }]);

  await start.click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(swarm.start.mock.lastCall?.[1]).toMatchObject({
    agents: ["claude", "codex"],
    chosen: [{ agent: "claude", model: "haiku" }],
    atOnce: 10,
  });
  expect(replies()[0]).toContain("What the person chose: claude haiku.");
});

it("asks once how an app is paid for, and lets it join when it is a plan", async () => {
  using stack = new DisposableStack();
  const { swarm } = makeTestSwarm();
  const crew = swarm.crew.getMockImplementation()!;
  const answered = new Set<string>();
  type SwarmCrewRead = { readonly phase: "ready"; readonly data: SwarmCrew };
  const reads = new Map<string, ReturnType<typeof hostValue<SwarmCrewRead>>>();
  const seen = (ask: SwarmAsk): SwarmCrewRead => {
    const { data } = crew(ask).current();
    const { agents, asks } = data!;
    const asked = [
      { id: "opencode", name: "OpenCode" },
      { id: "grok", name: "Grok" },
    ];
    const joined = asked
      .filter(({ id }) => answered.has(id))
      .map((agent) => ({ ...agents[0]!, ...agent, why: [], left: null }));
    return {
      phase: "ready",
      data: {
        ...data!,
        agents: [...agents, ...joined],
        joined: ask.agents ?? [...data!.joined, ...answered],
        asks: [...(asks ?? []), ...asked.filter(({ id }) => !answered.has(id))],
      },
    };
  };
  swarm.crew.mockImplementation((ask) => {
    const key = JSON.stringify(ask);
    const read = reads.get(key) ?? hostValue(seen(ask));
    reads.set(key, read);
    return { ...read, retry: () => read.set(seen(ask)) };
  });
  const bill = vi
    .fn<NonNullable<NablaSwarmHost["bill"]>>(async (agent) => void answered.add(agent))
    .mockRejectedValueOnce(new Error("Nabla went away"));
  const router = await openCard(
    stack,
    "swarm-billing",
    { ...makeTestBuilder(), swarm: { ...swarm, bill } },
    { tool: "nabla_build_swarm", input: swarmPlan },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const openCode = page.getByRole("group", { name: "OpenCode: How do you pay for it?" });
  await expect.element(openCode).toBeVisible();
  await expect.element(page.getByRole("checkbox", { name: "OpenCode" })).not.toBeInTheDocument();

  await openCode.getByRole("button", { name: "Subscription or free" }).click();
  await expect.element(openCode.getByText("Couldn't save it. Try again")).toBeVisible();
  await openCode.getByRole("button", { name: "Subscription or free" }).click();
  await expect.element(page.getByRole("checkbox", { name: "OpenCode" })).toBeChecked();
  expect(bill.mock.calls).toEqual([
    ["opencode", "subscription"],
    ["opencode", "subscription"],
  ]);
  await expect
    .element(page.getByRole("group", { name: "Grok: How do you pay for it?" }))
    .toBeVisible();
});

it("asks the chat to install a tool the swarm wants, and drops it from the list once it is there", async () => {
  using stack = new DisposableStack();
  const { swarm } = makeTestSwarm();
  const { builder, look } = withGodot(makeTestBuilder());
  const crew = swarm.crew.getMockImplementation()!;
  const wanted = { does: "Builds games", cost: "Free", link: "https://godotengine.org" };
  const found = new Map<string, ReturnType<NablaSwarmHost["crew"]>>();
  swarm.crew.mockImplementation((ask) => {
    const key = JSON.stringify(ask);
    const read = crew(ask);
    const { phase, data } = read.current();
    const missing = [...data!.missing, { ...wanted, id: GODOT.id, name: "Godot" }];
    if (!found.has(key)) found.set(key, hostRead({ ...data!, missing }));
    expect(phase).toBe("ready");
    return found.get(key)!;
  });
  const router = await openCard(
    stack,
    "swarm-install",
    { ...builder, swarm },
    { tool: "nabla_build_swarm", input: swarmPlan },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  // A tool Nabla has no way to install keeps the link to its maker.
  await expect.element(page.getByRole("button", { name: "Get Ruff" })).toBeVisible();
  await page.getByRole("button", { name: "Install Godot" }).click();
  await vi.waitFor(() => expect(requests()).toHaveLength(1));
  expect(line(requests()[0]?.text)).toBe("Install Godot on this computer");
  expect(requests()[0]?.text).toContain("Python 3 port needs it");
  look.set({ phase: "ready", data: [{ ...GODOT, here: true }] });
  await vi.waitFor(() => expect(document.querySelector('[data-swarm-missing="Godot"]')).toBeNull());
  expect(document.querySelector('[data-swarm-missing="Ruff"]')).not.toBeNull();
  await expect.element(page.getByRole("button", { name: "Start", exact: true })).toBeEnabled();
});

it("starts nothing before the person approves what it costs", async () => {
  using stack = new DisposableStack();
  const { swarm } = makeTestSwarm();
  swarm.start.mockResolvedValueOnce(null);
  const router = await openCard(
    stack,
    "swarm-cost",
    { ...makeTestBuilder(), swarm },
    { tool: "nabla_build_swarm", input: swarmPlan },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const start = page.getByRole("button", { name: "Start", exact: true });
  await start.click();
  await expect
    .element(page.getByText("Approve the cost in the Inbox, then try again"))
    .toBeVisible();
  await expect.element(page.getByRole("button", { name: "Open Inbox" })).toBeVisible();
  expect(replies()).toEqual([]);
  await start.click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(swarm.start).toHaveBeenCalledTimes(2);
});

it("keeps the plan and says why when Nabla can't start the swarm", async () => {
  using stack = new DisposableStack();
  const { swarm } = makeTestSwarm();
  swarm.start.mockRejectedValueOnce(new Error("This computer has no room for more agents"));
  const router = await openCard(
    stack,
    "swarm-refused",
    { ...makeTestBuilder(), swarm },
    { tool: "nabla_build_swarm", input: swarmPlan },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await page.getByRole("checkbox", { name: "Claude Code" }).click();
  await page.getByRole("button", { name: "Start", exact: true }).click();
  await expect.element(page.getByText("This computer has no room for more agents")).toBeVisible();
  await expect.element(page.getByRole("checkbox", { name: "Claude Code" })).not.toBeChecked();
  await page.getByRole("button", { name: "Start", exact: true }).click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(swarm.start.mock.lastCall?.[1].agents).toEqual(["codex"]);
});

it("follows a swarm on its card until its goal is checked", async () => {
  using stack = new DisposableStack();
  const { swarm, show } = makeTestSwarm();
  const router = await openCard(
    stack,
    "swarm-progress",
    { ...makeTestBuilder(), swarm },
    { tool: "nabla_build_swarm", input: swarmPlan, recordedReply: "✓ Python 3 port\nrun run-1" },
  );
  show({ phase: "waiting", held: "memory" });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Waiting for memory")).toBeVisible();
  await expect
    .element(page.getByText("It starts by itself when this computer has room"))
    .toBeVisible();
  show({ phase: "working", held: "cpu", done: 3, total: 8 });
  const card = page.getByRole("status").filter({ hasText: "Working" });
  await expect.element(card).toBeVisible();
  await expect
    .element(page.getByText("This computer is busy, so fewer agents work at once"))
    .toBeVisible();
  show({ phase: "working", held: "account", done: 3, total: 8 });
  await expect.element(page.getByText("so fewer agents work at once")).not.toBeInTheDocument();
  await expect.element(page.getByText("3 of 8 pieces")).toBeVisible();
  await expect.element(page.getByRole("progressbar", { name: "Working" })).toBeVisible();
  await expect.element(page.getByRole("checkbox")).not.toBeInTheDocument();
  await page.getByRole("button", { name: "Stop", exact: true }).click();
  expect(swarm.stop).toHaveBeenCalledOnce();

  show({
    status: "usage_limited",
    done: 3,
    total: 8,
    error: "Codex reached its weekly limit",
    canResume: true,
  });
  await expect.element(page.getByText("Usage limit")).toBeVisible();
  await expect.element(page.getByText("Codex reached its weekly limit")).toBeVisible();
  swarm.resume.mockResolvedValueOnce(null);
  await page.getByRole("button", { name: "Resume" }).click();
  await expect.element(page.getByRole("button", { name: "Open Inbox" })).toBeVisible();

  show({
    status: "completed",
    done: 8,
    total: 8,
    points: [
      { text: "All tests pass", state: "met", why: null },
      { text: "No module needs Python 2", state: "unmet", why: "legacy.py still does" },
    ],
  });
  // Not everything is true, so the card doesn't call it done.
  await expect.element(page.getByText("Finished")).toBeVisible();
  await expect.element(page.getByText("legacy.py still does")).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Stop" })).not.toBeInTheDocument();
  expect(replies()).toEqual([]);
});

const testCall = {
  question: "Test the Integrator on these tasks?",
  agent: "integrator",
  name: "Definite integrals",
  evalId: "definite_integrals",
  tasks: [
    { id: "beta", task: "Integrate x²(1−x)³ from 0 to 1.", answer: ["1/60"] },
    { id: "bound", task: "Why does it converge?", points: ["Names the bound"] },
  ],
} satisfies NablaBuildTestInput;

const own = {
  id: "own",
  kind: "own",
  agent: "integrator",
  harness: "Claude",
  model: "Claude Opus 5.5",
  effort: "high",
  differs: [],
} as const;
const codex = {
  ...own,
  id: "codex",
  kind: "other",
  agent: "codex",
  harness: "Codex",
  model: "GPT-6.3 Astra",
  differs: ["harness", "model"],
} as const;

/** Nabla's side of a test's card: three setups are ticked, one is folded away and one can't run. */
function makeTestExam(change: Partial<TestPlan> = {}) {
  const { swarm, show } = makeTestSwarm();
  const ready = {
    picked: true,
    blocked: null,
    left: null,
    metered: false,
    behind: false,
    why: [],
    without: [],
  };
  const tasks = [
    {
      id: "beta",
      task: "Integrate x²(1−x)³ from 0 to 1.",
      expected: "1/60",
      judged: false,
      source: "DLMF 5.12.1",
    },
    {
      id: "bound",
      task: "Why does it converge?",
      expected: "Names the bound",
      judged: true,
      source: "",
    },
  ];
  const plan = hostRead<TestPlan>({
    name: "Definite integrals",
    agent: "Integrator",
    tasks,
    setups: [
      { ...own, ...ready, left: 62.3 },
      { ...own, ...ready, id: "plain", kind: "plain", left: 62.3 },
      { ...codex, ...ready, left: 80, why: ["Close behind in public tests"] },
      {
        ...own,
        ...ready,
        id: "max",
        kind: "other",
        effort: "max",
        differs: ["effort"],
        picked: false,
      },
      {
        ...codex,
        ...ready,
        id: "gemini",
        agent: "gemini",
        harness: "Gemini CLI",
        picked: false,
        behind: true,
        blocked: "Sign in first",
      },
    ],
    checker: "Codex · GPT-6.3 Astra",
    repeat: 1,
    most: 500,
    refused: [],
    problem: null,
    ...change,
  });
  const run: TestRun = {
    id: "evr_1",
    name: "Definite integrals",
    tasks,
    setups: [
      { ...own, right: 0, graded: 0 },
      { ...codex, right: 0, graded: 0 },
    ],
    pick: null,
    notes: [],
    missed: [],
    use: null,
    used: null,
  };
  const test = {
    plan: vi.fn<NablaTestHost["plan"]>(() => plan),
    start: vi.fn<NablaTestHost["start"]>(async () => "run-1"),
    apply: vi.fn<NonNullable<NablaTestHost["apply"]>>(async () => {}),
  } satisfies NablaTestHost;
  return {
    builder: { ...makeTestBuilder(), swarm, test },
    test,
    swarm,
    show: (more: Partial<SwarmRun>, found: Partial<TestRun> = {}) =>
      show({ phase: "working", points: [], ...more, test: { ...run, ...found } }),
  };
}

it("starts a test with the setups and the access the person leaves on its card", async () => {
  using stack = new DisposableStack();
  const { builder, test } = makeTestExam();
  const router = await openCard(stack, "test-start", builder, {
    tool: "nabla_build_test",
    input: { ...testCall, compare: null },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Test the Integrator on these tasks?")).toBeVisible();
  await expect.element(page.getByText("Integrator · 2 tasks")).toBeVisible();
  await expect.element(page.getByText("6 answers, 3 checks")).toBeVisible();
  await expect.element(page.getByRole("checkbox", { name: "Its own setup" })).toBeChecked();
  await expect.element(page.getByText("GPT-6.3 Astra · High", { exact: true })).toBeVisible();
  await expect.element(page.getByText("80% left")).toBeVisible();
  await expect.element(page.getByText("Sign in first")).not.toBeInTheDocument();

  await userEvent.click(
    [
      ...document
        .querySelector('[data-nabla-build="nabla_build_test"]')!
        .querySelectorAll("button"),
    ].find((button) => button.textContent === "Details")!,
  );
  const texts = page.getByRole("dialog", { name: "Details" });
  await expect.element(texts.getByText("1. beta")).toBeVisible();
  expect(texts.element().textContent).toContain("Expected: 1/60\n\nSource: DLMF 5.12.1");
  await userEvent.keyboard("{Escape}");

  await page.getByRole("checkbox", { name: "Without its instructions" }).click();
  await expect.element(page.getByText("4 answers, 2 checks")).toBeVisible();
  await page.getByRole("button", { name: "2 more" }).click();
  await expect.element(page.getByText("Sign in first")).toBeVisible();
  await expect.element(page.getByText("Weaker in public tests")).toBeVisible();
  await expect.element(page.getByRole("checkbox", { name: "On Gemini CLI" })).toBeDisabled();
  await page.getByRole("checkbox", { name: "Max effort" }).click();

  await page.getByRole("button", { name: "Permissions: Read and browse" }).click();
  await page.getByRole("menuitemradio", { name: "Full access" }).click();
  await expect.element(page.getByText("This is more than the chat itself may do")).toBeVisible();
  expect(test.plan.mock.lastCall?.[0]).toMatchObject({ agent: "integrator", access: "full" });

  await page.getByRole("button", { name: "Start", exact: true }).click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(test.start).toHaveBeenCalledExactlyOnceWith(
    { thread: "thread-build-test-start", item: "card-test-start" },
    {
      agent: "integrator",
      name: "Definite integrals",
      evalId: "definite_integrals",
      tasks: testCall.tasks,
      access: "full",
      setups: ["own", "codex", "max"],
    },
  );
  expect(replies()[0]).toMatch(
    /^✓ Definite integrals\nThe person started the test: run run-1, access full/u,
  );
});

it("sends a test Nabla can't run back to the agent with the reason", async () => {
  using stack = new DisposableStack();
  const { builder, test } = makeTestExam({
    setups: [],
    problem: "Task 'beta' has no expected answer",
  });
  const router = await openCard(stack, "test-fix", builder, {
    tool: "nabla_build_test",
    input: testCall,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("Task 'beta' has no expected answer")).toBeVisible();
  await expect
    .element(page.getByRole("button", { name: "Start", exact: true }))
    .not.toBeInTheDocument();
  await page.getByRole("button", { name: "Ask for a fix" }).click();
  await vi.waitFor(() =>
    expect(replies()).toEqual(["✕ Definite integrals\nTask 'beta' has no expected answer"]),
  );
  expect(test.start).not.toHaveBeenCalled();
});

it("starts no test that is too long or that nobody paid for", async () => {
  using stack = new DisposableStack();
  const { builder, test } = makeTestExam({ most: 8 });
  test.start.mockResolvedValueOnce(null);
  const router = await openCard(stack, "test-long", builder, {
    tool: "nabla_build_test",
    input: testCall,
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const start = page.getByRole("button", { name: "Start", exact: true });
  await expect.element(page.getByText("Up to 8 answers at once")).toBeVisible();
  await expect.element(start).toBeDisabled();
  await page.getByRole("checkbox", { name: "Without its instructions" }).click();
  await start.click();
  await expect.element(page.getByRole("button", { name: "Open Inbox" })).toBeVisible();
  expect(replies()).toEqual([]);
  await start.click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
});

it("follows a test on its card until the person has what did best", async () => {
  using stack = new DisposableStack();
  const { builder, swarm, test, show } = makeTestExam();
  const router = await openCard(stack, "test-progress", builder, {
    tool: "nabla_build_test",
    input: testCall,
    recordedReply: "✓ Definite integrals\nrun run-1",
  });
  show({ done: 1, total: 4 });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect
    .element(page.getByRole("status").filter({ hasText: "Answering the tasks" }))
    .toBeVisible();
  await expect.element(page.getByText("1 of 4 answers")).toBeVisible();
  await expect.element(page.getByText("Recommended")).not.toBeInTheDocument();
  await page.getByRole("button", { name: "Stop", exact: true }).click();
  expect(swarm.stop).toHaveBeenCalledOnce();

  show(
    { status: "completed", done: 4, total: 4 },
    {
      setups: [
        { ...own, right: 1, graded: 2 },
        { ...codex, right: 2, graded: 2 },
      ],
      pick: { setup: "own", because: "chance", tasks: 30 },
      notes: [{ kind: "few", count: 2 }],
      missed: [
        { task: "bound", setup: "own", state: "wrong", answer: "It just does", reason: "No bound" },
      ],
    },
  );
  await expect.element(page.getByText("Done", { exact: true })).toBeVisible();
  await expect.element(page.getByText("1 of 2 right")).toBeInTheDocument();
  await expect.element(page.getByText("2 of 2 right")).toBeInTheDocument();
  await expect.element(page.getByText("The difference may be chance")).toBeVisible();
  await expect.element(page.getByText("About 30 tasks would tell")).toBeVisible();
  // What may be chance recommends nothing.
  await expect.element(page.getByText("Recommended")).not.toBeInTheDocument();
  await expect.element(page.getByText("Only 2 tasks, so take this as a hint")).toBeVisible();

  await userEvent.click(
    [
      ...document
        .querySelector('[data-nabla-build="nabla_build_test"]')!
        .querySelectorAll("button"),
    ].find((button) => button.textContent === "Details")!,
  );
  const texts = page.getByRole("dialog", { name: "Details" });
  expect(texts.element().textContent).toContain("Its own setup · Wrong\nAnswered: It just does");
  await userEvent.keyboard("{Escape}");

  const better: Partial<TestRun> = {
    setups: [
      { ...own, right: 0, graded: 2 },
      { ...codex, right: 2, graded: 2 },
    ],
    pick: { setup: "codex", because: "better", tasks: null },
  };
  const use = { setup: "codex", how: "copy" } as const;
  show({ status: "completed", done: 4, total: 4 }, { ...better, use });
  await expect.element(page.getByText("Clearly better than its own setup")).toBeVisible();
  await expect.element(page.getByText("Recommended")).toBeVisible();

  test.apply.mockRejectedValueOnce(new Error("Codex is turned off"));
  const create = page.getByRole("button", { name: "New agent on Codex" });
  await create.click();
  await expect.element(page.getByText("Couldn't set it up")).toBeVisible();
  await create.click();
  await vi.waitFor(() => expect(test.apply).toHaveBeenCalledTimes(2));
  expect(test.apply).toHaveBeenLastCalledWith(
    { thread: "thread-build-test-progress", item: "card-test-progress" },
    "evr_1",
  );
  show(
    { status: "completed", done: 4, total: 4 },
    {
      ...better,
      used: { ...use, agent: "new", name: "Integrator (Codex)", without: ["its hooks"] },
    },
  );
  await expect.element(page.getByText("Created Integrator (Codex)")).toBeVisible();
  await expect.element(page.getByText("Without: its hooks")).toBeVisible();
  await expect.element(page.getByText("Couldn't set it up")).not.toBeInTheDocument();
  await expect.element(create).not.toBeInTheDocument();
  await expect.element(page.getByRole("button", { name: "Open agent" })).toBeVisible();
  expect(replies()).toEqual([]);
});

it.each([
  ["nabla_build_agent", { agents: [PLAIN_AGENT] }, "Create"],
  ["nabla_build_workflow", teamPlan.workflow, "Create workflow"],
  ["nabla_build_tools", toolsInput, "Create"],
  ["nabla_build_evals", EVALS, "Create"],
  ["nabla_build_swarm", swarmPlan, "Start"],
  ["nabla_build_test", testCall, "Start"],
  ["nabla_build_provider", { provider: "deepseek" }, "Install"],
] as const)("opens %s again after another message closed it", async (tool, input, decide) => {
  using stack = new DisposableStack();
  const connect = {
    look: () => hostRead(deepseek),
    run: vi.fn<NonNullable<NablaProviderHost["run"]>>(async () => null),
  };
  const saveTool = vi.fn<NonNullable<NablaBuilder["saveTool"]>>(async () => {});
  const saveEval = vi.fn<NablaBuilder["saveEval"]>(async () => {});
  const { swarm } = makeTestSwarm();
  const { test } = makeTestExam();
  const builder = { ...makeTestBuilder(), connect, saveTool, saveEval, swarm, test };
  const name = `again-${tool}`;
  const router = await openCard(stack, name, builder, { tool, input });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  const decision = page.getByRole("button", { name: decide, exact: true });
  await expect.element(decision).toBeEnabled();

  await say(name, 11);
  await expect.element(openAgain).toBeVisible();
  await expect.element(decision).not.toBeInTheDocument();

  await openAgain.click();
  await expect.element(decision).toBeEnabled();
  await expect.element(openAgain).not.toBeInTheDocument();
  // The second click of a double click lands on the decision that stands there now.
  decision.element().dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 2 }));
  expect(replies()).toEqual([]);
  for (const save of [
    builder.saveAgent,
    builder.saveWorkflow,
    saveTool,
    saveEval,
    swarm.start,
    test.start,
    connect.run,
  ])
    expect(save).not.toHaveBeenCalled();

  await say(name, 12);
  await expect.element(openAgain).toBeVisible();
  await expect.element(decision).not.toBeInTheDocument();
  // An Enter that is held down goes on to whatever then has the focus.
  openAgain.element().focus();
  await userEvent.keyboard("{Enter}");
  await expect.element(decision).toBeEnabled();
  expect(document.activeElement).not.toBe(decision.element());
});

it("shows a check row on its matched item, marks left-out skills, and saves the same instructions Details shows", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const expectedInstructions =
    "Quote every claim verbatim.\n\n## Before you hand it over\nRun check_quotes on the draft and fix every miss.";
  const router = await openCard(stack, "agent-check-item", builder, {
    input: {
      agents: [
        {
          id: "brief_writer",
          name: "Brief Writer",
          description: "Writes cited research briefs.",
          instructions: "Quote every claim verbatim.",
          access: "read",
          items: [
            {
              id: "cite_sources",
              kind: "skill",
              mode: "attach",
              title: "Cite sources",
              description: "Keeps exact quotes.",
              icon: "book",
              step: "Write the brief",
              reason: "Keeps quotes exact",
            },
            {
              id: "studio_tool_check_quotes",
              kind: "tool",
              mode: "attach",
              title: "Quotes check",
              description: "Checks every quote against the source.",
              icon: "wrench",
              reason: "Checks the result",
            },
          ],
          check: {
            by: "tool",
            id: "check_quotes",
            title: "Quotes check",
            how: "Run check_quotes on the draft and fix every miss.",
          },
          leftOut: ["pdf-notes"],
        },
      ],
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeEnabled();
  const toolRow = document.querySelector<HTMLElement>(
    '[data-item="tool:studio_tool_check_quotes"]',
  );
  expect(toolRow).not.toBeNull();
  expect(toolRow?.textContent).toContain("Check the result");
  expect(document.querySelector("[data-agent-check]")).toBeNull();

  const leftOutRow = document.querySelector<HTMLElement>('[data-agent-left-out="pdf-notes"]');
  expect(leftOutRow).not.toBeNull();
  expect(leftOutRow?.textContent).toContain("pdf-notes");
  expect(leftOutRow?.textContent).toContain("Not included");
  expect(leftOutRow?.querySelector("button")).toBeNull();

  await details.click();
  const dialog = page.getByRole("dialog");
  await expect.element(dialog.getByText("Checks", { exact: true })).toBeVisible();
  expect(dialog.element().textContent).toContain("Quotes check");
  expect(dialog.element().textContent).toContain(
    "Run check_quotes on the draft and fix every miss.",
  );
  expect(dialog.element().textContent).toContain(
    "Starts without your personal skills, plugins, connectors, MCP servers, hooks or user instruction files.",
  );
  expect(dialog.element().textContent).toContain("pdf-notes");
  expect(dialog.element().textContent).toContain(expectedInstructions);
  await userEvent.keyboard("{Escape}");

  await create.click();
  await vi.waitFor(() => expect(builder.saveAgent).toHaveBeenCalledTimes(1));
  expect(builder.saveAgent.mock.calls[0]![0].instructions).toBe(expectedInstructions);
});

it("shows standalone and person checks without buttons, and skips appending person check text", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const router = await openCard(stack, "agent-check-rows", builder, {
    input: {
      agents: [
        {
          id: "code_editor",
          name: "Code Editor",
          description: "Edits code in small steps.",
          instructions: "Keep patches small.",
          access: "edits",
          items: [
            {
              id: "small_diff",
              kind: "skill",
              mode: "attach",
              title: "Small diffs",
              description: "Keeps diffs tight.",
              icon: "book",
              step: "Edit code",
              reason: "Avoids stray edits",
            },
          ],
          check: {
            by: "project",
            title: "Related project tests",
            how: "Run git diff --name-only and run tests for changed files.",
          },
          leftOut: ["review-pr"],
        },
        {
          id: "tone_writer",
          name: "Tone Writer",
          description: "Writes announcement copy.",
          instructions: "Match the brand voice.",
          access: "read",
          check: {
            by: "person",
            title: "Only a person can judge tone",
            how: "Read the draft aloud before sending.",
          },
        },
      ],
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeEnabled();
  const projectRow = document.querySelector<HTMLElement>('[data-agent-check="project"]');
  expect(projectRow).not.toBeNull();
  expect(projectRow?.textContent).toContain("Check the result");
  expect(projectRow?.textContent).toContain("Related project tests");
  expect(projectRow?.querySelector("button")).toBeNull();

  const personRow = document.querySelector<HTMLElement>('[data-agent-check="person"]');
  expect(personRow).not.toBeNull();
  expect(personRow?.textContent).toContain("Check the result");
  expect(personRow?.textContent).toContain("You");
  expect(personRow?.textContent).toContain("Only a person can judge tone");
  expect(personRow?.querySelector("button")).toBeNull();

  const leftOutRow = document.querySelector<HTMLElement>('[data-agent-left-out="review-pr"]');
  expect(leftOutRow).not.toBeNull();
  expect(leftOutRow?.textContent).toContain("review-pr");
  expect(leftOutRow?.textContent).toContain("Not included");
  expect(leftOutRow?.querySelector("button")).toBeNull();

  await page.getByRole("button", { name: "2 agents · Details" }).click();
  const dialog = page.getByRole("dialog");
  await expect.element(dialog.getByText("Checks · code_editor", { exact: true })).toBeVisible();
  expect(dialog.element().textContent).toContain("Checks · tone_writer");
  expect(dialog.element().textContent).toContain("Not included · code_editor");
  expect(dialog.element().textContent).toContain("Not included · tone_writer");
  const expectedCode =
    "Keep patches small.\n\n## Before you hand it over\nRun git diff --name-only and run tests for changed files.";
  expect(dialog.element().textContent).toContain(expectedCode);
  expect(
    dialog.getByText("Instructions · tone_writer", { exact: true }).element().parentElement
      ?.textContent,
  ).not.toContain("Before you hand it over");
  await userEvent.keyboard("{Escape}");

  await create.click();
  await vi.waitFor(() => expect(builder.saveAgent).toHaveBeenCalledTimes(2));
  expect(builder.saveAgent.mock.calls[0]![0].instructions).toBe(expectedCode);
  expect(builder.saveAgent.mock.calls[1]![0].instructions).toBe("Match the brand voice.");
});

it("checks the same appended instructions when restoring an interrupted agent save", async () => {
  using stack = new DisposableStack();
  const builder = makeTestBuilder();
  const expectedInstructions =
    "Write every size in mm.\n\n## Before you hand it over\nRun pytest on changed modules.";
  builder.saveAgent.mockRejectedValueOnce(new Error("Couldn't create CAD Designer"));
  builder.matchesAgent.mockResolvedValueOnce(true);
  const router = await openCard(stack, "agent-check-restore", builder, {
    input: {
      agents: [
        {
          ...PLAIN_AGENT,
          check: {
            by: "project",
            title: "Related tests",
            how: "Run pytest on changed modules.",
          },
        },
      ],
    },
  });
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await create.click();
  await vi.waitFor(() => expect(builder.matchesAgent).toHaveBeenCalledTimes(1));
  expect(builder.saveAgent.mock.calls[0]![0].instructions).toBe(expectedInstructions);
  expect(builder.matchesAgent.mock.calls[0]![0].instructions).toBe(expectedInstructions);
});

it("keeps buttons below an agent plan card stationary while Nabla's lists load and shows truncated card names in a tooltip", async () => {
  using stack = new DisposableStack();
  const base = makeTestBuilder();
  const { data } = base.bases.current();
  const bases = hostValue<ReturnType<NablaBuilder["bases"]["current"]>>({
    phase: "loading",
    data: null,
  });
  const longName = "Harbor Release Visual Layout Inspector";
  const input = {
    agents: [
      {
        ...PLAIN_AGENT,
        name: longName,
        provider: "claude",
        model: "claude-opus-4-6",
        effort: "high",
      },
    ],
  };
  stack.defer(() => void page.viewport(1280, 720));
  await page.viewport(960, 600);
  const router = await openCard(
    stack,
    "steady-plan-card",
    { ...base, bases: { ...bases, retry: () => {} } },
    { input },
  );
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(create).toBeDisabled();
  const belowButton = page.getByRole("button", { name: "Copy message" }).first();
  await expect.element(belowButton).toBeVisible();
  const topWhileLoading = belowButton.element().getBoundingClientRect().top;

  bases.set({ phase: "ready", data });
  await expect.element(create).toBeEnabled();
  const topAfterLoad = belowButton.element().getBoundingClientRect().top;
  expect(Math.abs(topAfterLoad - topWhileLoading)).toBeLessThanOrEqual(1);

  await page.viewport(360, 600);
  const triggerSpan = document.querySelector<HTMLElement>(
    '[data-nabla-build="nabla_build_agent"] [data-slot="dialog-trigger"] span[data-slot="tooltip-trigger"]',
  )!;
  expect(triggerSpan).not.toBeNull();
  await vi.waitFor(() => expect(triggerSpan.scrollWidth).toBeGreaterThan(triggerSpan.clientWidth));
  await userEvent.hover(triggerSpan);
  await vi.waitFor(() => {
    expect(document.querySelector('[data-slot="tooltip-popup"]')?.textContent).toContain(longName);
  });
});

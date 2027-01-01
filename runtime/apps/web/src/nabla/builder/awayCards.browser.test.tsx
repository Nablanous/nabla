import "~/index.css";
import {
  EnvironmentId,
  type NablaBuildAgentInput,
  type NablaBuildCapabilityInput,
  type NablaBuildToolName,
  type NablaEngineAgent,
  NablaInstanceId,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import { createMemoryHistory } from "@tanstack/react-router";
import type * as Context from "effect/Context";
import { BoxIcon } from "lucide-react";
import { expect, it, vi } from "vite-plus/test";
import { page } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The thread loads both lazily; importing them here keeps their first transform out of test timeouts.
import "~/components/ChatView";
import "./BuildCard";
import { DraftId, useComposerDraftStore } from "~/composerDraftStore";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import { appAtomRegistry } from "~/rpc/atomRegistry";
import {
  assistantItem,
  CLAUDE_PROVIDER,
  dispatchedCommands,
  ENVIRONMENT_ID,
  type FakeDriver,
  installFakeEnvironment,
  threadWithHistory,
} from "../../../test/fakeEnvironment";
import { makeTestNablaHost } from "../../../test/nablaHost";
import { render } from "../../../test/render";
import { nablaAgentsAtom } from "../nablaAgents";
import { setNablaEmbedded } from "../nablaEmbedded";
import { type NablaAgentIconProps, setNablaHost } from "../native/host";
import type {
  AgentChangeResult,
  BuilderBase,
  NablaBuilder,
  NablaSwarmHost,
  NablaTestHost,
  ProviderLook,
  SwarmRun,
  TestRun,
} from "./builderHost";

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

// The one environment of these tests is another computer: this one's engine is not in the page.
vi.mock(import("~/state/primaryEnvironment"), async (original) => {
  const { Atom } = await import("effect/reactivity");
  return {
    ...(await original()),
    primaryEnvironmentIdAtom: Atom.make<EnvironmentId | null>(EnvironmentId.make("this-computer")),
  };
});

const DESIGNER = {
  id: "cad_designer",
  name: "CAD Designer",
  description: "Designs brackets.",
  instructions: "Write every size in mm.",
  access: "edits",
} satisfies NablaBuildAgentInput["agents"][number];

/** The same agent as the laptop's engine lists it once it is saved there. */
const SAVED = {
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

const CLAUDE: BuilderBase = {
  id: "claude",
  name: "Claude Code",
  driver: "claudeAgent",
  kind: "engine",
  provider: "claude",
  ready: true,
  models: [{ id: "claude-opus-4-6", name: "Claude Opus 4.6", efforts: ["low", "high"] }],
};

type Read = ReturnType<NablaBuilder["bases"]["current"]>;

type Reading<T> =
  | { readonly phase: "ready"; readonly data: T }
  | { readonly phase: "failed"; readonly data: null; readonly error: unknown };

/** What a card reads there. `then` is what it finds when the person has it look again. */
function reading<T>(first: Reading<T>, then: Reading<T> = first) {
  let read = first;
  const listeners = new Set<() => void>();
  const show = (next: Reading<T>) => {
    read = next;
    for (const listener of listeners) listener();
  };
  return {
    current: () => read,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    retry: vi.fn(() => show(then)),
    show,
  };
}
const ready = <T,>(data: T) => ({ phase: "ready", data }) as const;

/** The laptop's side of the cards, as Nabla asks it. */
function laptop(first: Read = { phase: "ready", data: [CLAUDE] }) {
  return {
    bases: reading(first as Reading<ReadonlyArray<BuilderBase>>, ready([CLAUDE])),
    saved: () => reading(ready({ team: undefined, workflow: undefined })),
    saveAgent: vi.fn<NablaBuilder["saveAgent"]>(async ({ id }, _model, onRegistered) => {
      onRegistered?.();
      return {
        agentId: id,
        instanceId: `nabla-${id}`,
        defaultProjectId: null,
        chatAvailable: true,
      };
    }),
    matchesAgent: vi.fn<NonNullable<NablaBuilder["matchesAgent"]>>(async () => false),
    saveTeam: vi.fn<NablaBuilder["saveTeam"]>(async () => {}),
    saveWorkflow: vi.fn<NablaBuilder["saveWorkflow"]>(async () => {}),
    saveTool: vi.fn<NonNullable<NablaBuilder["saveTool"]>>(async () => {}),
    saveEval: vi.fn<NablaBuilder["saveEval"]>(async () => {}),
    attachEval: vi.fn<NablaBuilder["attachEval"]>(async () => {}),
    apps: {
      catalog: { current: () => [], subscribe: () => () => {} },
      connect: async () => {},
      detach: async () => {},
      openMarketplace: () => {},
      tools: async () => null,
    },
  } satisfies NablaBuilder;
}

/** A line of the door between the two computers, which says that nothing was done. */
const shut = (line: string, doing = "Couldn't create CAD Designer") =>
  Object.assign(new Error(doing, { cause: line }), { unreached: true });
const OFF = "That computer is off or not connected";

const faces: Array<NablaAgentIconProps> = [];

/** Opens a chat on the laptop, seen from this computer, whose agent just showed a card. */
async function openCard(
  name: string,
  there: NablaBuilder | null,
  options: {
    readonly agents?: NablaBuildAgentInput["agents"];
    readonly tool?: NablaBuildToolName;
    readonly input?: unknown;
    /** A finished `nabla-capability` answer instead of a card's call. */
    readonly capability?: NablaBuildCapabilityInput;
    readonly listed?: boolean;
    /** What the laptop's engine says of its CAD Designer. */
    readonly saved?: Partial<NablaEngineAgent>;
  } = {},
) {
  const stack = new AsyncDisposableStack();
  faces.length = 0;
  const thread = threadWithHistory(`thread-away-${name}`, 1);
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
        input: options.input ?? { agents: options.agents ?? [DESIGNER] },
        output: { shown: true },
      };
  stack.use(
    installFakeEnvironment([{ ...thread, items: [...thread.items, card] }], {
      providers: [CLAUDE_PROVIDER, { ...CLAUDE_PROVIDER, instanceId: SAVED.instanceId }],
      settings: {
        // Without it a new chat first reads the project's file, which this fake never answers.
        defaultThreadEnvMode: "local",
        providerInstances: { [SAVED.instanceId]: { driver: "claudeAgent", enabled: true } },
      },
      acceptCommands: true,
      nablaAgents: {
        revision: "1",
        agents: [{ ...SAVED, ...options.saved }],
        installed: [],
      },
    }),
  );
  // The agent list outlives a test.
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
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith("nabla:inline-card:")) localStorage.removeItem(key);
    }
  });
  const here = laptop();
  const computers =
    options.listed === false ? [] : [{ environmentId: ENVIRONMENT_ID, name: "Laptop" }];
  const host = makeTestNablaHost({
    builder: here,
    computers: { current: () => computers, subscribe: () => () => {} },
    ...(there && {
      builderFor: (environmentId) => (environmentId === ENVIRONMENT_ID ? there : null),
    }),
    views: {
      inbox: () => null,
      tasks: () => null,
      team: null,
      agentIcon: (props) => {
        faces.push(props);
        return <BoxIcon size={props.size ?? 18} />;
      },
    },
  });
  setNablaHost(host);
  setNablaEmbedded(true);
  const router = getRouter(
    createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${thread.id}`] }),
  );
  await router.load();
  stack.use(await render(<AppRoot router={router} />, { router: false }));
  return { stack, host, here, router };
}

const replies = () =>
  dispatchedCommands().flatMap((command) =>
    command.type === "message.dispatch" ? [command.text] : [],
  );
const button = (name: string) => page.getByRole("button", { name, exact: true });
const text = (line: string) => page.getByText(line, { exact: true });

it("says where it saves before the press, saves there, and opens the agent there", async () => {
  const there = laptop();
  const { stack, here, router } = await openCard("makes", there);
  await using _chat = stack;

  await expect.element(text("Saves on Laptop")).toBeVisible();
  await button("Create").click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer"]));
  expect(there.saveAgent).toHaveBeenCalledOnce();
  expect(there.saveAgent.mock.calls[0]![1]).toMatchObject({ base: "claude" });
  expect(here.saveAgent).not.toHaveBeenCalled();

  await expect.element(text("On Laptop")).toBeVisible();
  await expect.element(text("Saves on Laptop")).not.toBeInTheDocument();
  // An agent of this computer with the same id is another agent, so its face isn't this one's.
  expect(faces.length).toBeGreaterThan(0);
  expect(faces.every(({ away }) => away === true)).toBe(true);

  await page.getByRole("button", { name: /^Try it/ }).click();
  await vi.waitFor(() => expect(router.state.location.pathname).toMatch(/^\/draft\//));
  const draftId = DraftId.make(router.state.location.pathname.split("/").at(-1)!);
  const drafts = useComposerDraftStore.getState();
  expect(drafts.getDraftSession(draftId)).toMatchObject({ environmentId: ENVIRONMENT_ID });
  await vi.waitFor(() =>
    expect(
      useComposerDraftStore.getState().getComposerDraft(draftId)?.modelSelectionByProvider,
    ).toMatchObject({ [SAVED.instanceId]: { instanceId: SAVED.instanceId } }),
  );
});

it("names the computer once on a card that makes several agents", async () => {
  const there = laptop();
  const checker = { ...DESIGNER, id: "part_checker", name: "Part Checker" };
  const { stack } = await openCard("makes-two", there, { agents: [DESIGNER, checker] });
  await using _chat = stack;
  await expect.element(text("Saves on Laptop")).toBeVisible();
  expect(text("Saves on Laptop").elements()).toHaveLength(1);
  expect(faces.every(({ away }) => away === true)).toBe(true);
});

it("asks for the sign-in of that computer, and looks again after it", async () => {
  const there = laptop({
    phase: "ready",
    data: [{ ...CLAUDE, id: "claude-work", name: "Claude Work", ready: false }],
  });
  const { stack, host } = await openCard("signed-out", there);
  await using _chat = stack;

  await expect.element(text("Connect a provider on Laptop first")).toBeVisible();
  await button("Sign in").click();
  await vi.waitFor(() => expect(host.openPlace).toHaveBeenCalledOnce());
  const [place, recovered] = host.openPlace.mock.calls[0]!;
  expect(place).toEqual({
    place: "agents",
    agentId: "claude-work",
    signIn: true,
    environmentId: ENVIRONMENT_ID,
  });
  recovered?.();
  expect(there.bases.retry).toHaveBeenCalledOnce();
  await expect.element(button("Create")).toBeEnabled();
});

it("offers no press for what only that computer can put right", async () => {
  const there = laptop({
    phase: "ready",
    data: [
      { ...CLAUDE, ready: true },
      {
        ...CLAUDE,
        id: "deepseek",
        name: "DeepSeek Harness",
        provider: "dsh",
        ready: false,
        connect: "dsh",
      },
    ],
  });
  const { stack, host } = await openCard("connects-there", there, {
    agents: [{ ...DESIGNER, provider: "dsh" }],
  });
  await using _chat = stack;
  await expect.element(page.getByText(/^Connect .+ on Laptop first$/)).toBeVisible();
  await expect.element(button("Create")).toBeDisabled();
  await expect.element(button("Connect")).not.toBeInTheDocument();
  expect(host.openPlace).not.toHaveBeenCalled();
});

it("says at once why that computer can't be asked, and asks again on a press", async () => {
  const there = laptop({ phase: "failed", data: null, error: shut(OFF) });
  const { stack } = await openCard("off", there);
  await using _chat = stack;
  await expect.element(text(OFF)).toBeVisible();
  await button("Retry").click();
  await expect.element(button("Create")).toBeEnabled();
  await expect.element(text(OFF)).not.toBeInTheDocument();
});

it("keeps a refusal of the way there from the agent, however often the person tries", async () => {
  const there = laptop();
  there.saveAgent.mockRejectedValueOnce(shut(OFF)).mockRejectedValueOnce(shut(OFF));
  const { stack } = await openCard("refused", there);
  await using _chat = stack;
  await button("Create").click();
  for (const tries of [1, 2]) {
    await vi.waitFor(() => expect(there.saveAgent).toHaveBeenCalledTimes(tries));
    await expect.element(text(OFF)).toBeVisible();
    await button("Retry").click();
  }
  await vi.waitFor(() => expect(replies()).toEqual(["✓ CAD Designer"]));
  expect(there.saveAgent).toHaveBeenCalledTimes(3);
  expect(there.matchesAgent).not.toHaveBeenCalled();
});

it("looks for an agent whose answer was lost instead of making it again", async () => {
  const there = laptop();
  there.saveAgent.mockRejectedValueOnce(new Error("Couldn't create CAD Designer"));
  there.matchesAgent.mockRejectedValueOnce(shut(OFF)).mockResolvedValueOnce(true);
  const { stack } = await openCard("lost", there);
  await using _chat = stack;
  await button("Create").click();
  await expect.element(text(OFF)).toBeVisible();
  expect(replies()).toEqual([]);
  await button("Retry").click();
  await expect.element(text("Created")).toBeVisible();
  expect(there.saveAgent).toHaveBeenCalledOnce();
  expect(there.matchesAgent).toHaveBeenCalledTimes(2);
});

it("sends the same appended check instructions when saving and checking an agent away", async () => {
  const there = laptop();
  const expectedInstructions =
    "Write every size in mm.\n\n## Before you hand it over\nRun tests for changed files.";
  there.saveAgent.mockRejectedValueOnce(new Error("Couldn't create CAD Designer"));
  there.matchesAgent.mockResolvedValueOnce(true);
  const { stack } = await openCard("lost-check", there, {
    agents: [
      {
        ...DESIGNER,
        check: {
          by: "project",
          title: "Related tests",
          how: "Run tests for changed files.",
        },
      },
    ],
  });
  await using _chat = stack;
  await button("Create").click();
  await expect.element(text("Created")).toBeVisible();
  expect(there.saveAgent).toHaveBeenCalledOnce();
  expect(there.matchesAgent).toHaveBeenCalledOnce();
  expect(there.saveAgent.mock.calls[0]![0].instructions).toBe(expectedInstructions);
  expect(there.matchesAgent.mock.calls[0]![0].instructions).toBe(expectedInstructions);
});

const TEAM = {
  id: "editors",
  name: "Editors",
  goal: "Review a draft.",
  lead: "editor",
  members: [
    { agent: "writer", role: "Writer" },
    { agent: "editor", role: "Reviewer" },
  ],
};
const WORKFLOW = {
  id: "publish",
  name: "Publish",
  description: "Prepare a draft.",
  steps: [
    { id: "draft", name: "Draft", agent: "writer", task: "Write" },
    { id: "edit", name: "Edit", agent: "editor", task: "Revise" },
  ],
};
const TOOLS = {
  question: "Shall I make this tool?",
  tools: [
    {
      id: "gear_ratio",
      name: "Gear ratio",
      description: "Works out the ratio of a gear train",
      code: "def run(driver: int, driven: int) -> float:\n    return driven / driver\n",
      tests: [
        { about: "40 over 20", arguments: { driver: 20, driven: 40 }, expect: 2 },
        { about: "No driver", arguments: { driver: 0, driven: 40 }, error: "zero" },
      ],
    },
  ],
};
const EVALS = {
  question: "Add this check to CAD Designer?",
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
const SWARM = {
  question: "Go ahead with this goal?",
  title: "Python 3 port",
  goal: "Port every module to Python 3.",
  doneWhen: ["All tests pass"],
  specialists: [
    { name: "Port checker", does: "Checks each module", instructions: "Run its own tests." },
  ],
};
const TEST = {
  question: "Test the designer on this task?",
  agent: "cad_designer",
  name: "Wall sizes",
  evalId: "wall_sizes",
  tasks: [{ id: "wall", task: "How thick is the wall?", answer: ["2 mm"] }],
};

const SAVES = [
  ["nabla_build_team", TEAM, "saveTeam", "✓ Editors", "Create team"],
  ["nabla_build_workflow", WORKFLOW, "saveWorkflow", "✓ Publish", "Create workflow"],
  ["nabla_build_tools", TOOLS, "saveTool", "✓ Gear ratio", "Create"],
  ["nabla_build_evals", EVALS, "saveEval", "✓ Wall check", "Create"],
] as const;

it.each(SAVES)(
  "saves %s there, and says why it couldn't",
  async (tool, input, save, reply, label) => {
    const there = laptop();
    const saves = there[save].mockRejectedValueOnce(shut(OFF)).mockRejectedValueOnce(shut(OFF));
    // Its answer got lost on the way back, so it may be saved: the same save finds that out.
    saves.mockRejectedValueOnce(new Error("Couldn't save it — the connection was lost"));
    const { stack, here } = await openCard(`saves-${tool}`, there, { tool, input });
    await using _chat = stack;
    await expect.element(text("Saves on Laptop")).toBeVisible();
    await button(label).click();
    for (const tries of [1, 2]) {
      await vi.waitFor(() => expect(saves).toHaveBeenCalledTimes(tries));
      await expect.element(page.getByText(new RegExp(OFF))).toBeVisible();
      await button("Retry").click();
    }
    await expect.element(page.getByText(/the connection was lost/)).toBeVisible();
    expect(replies()).toEqual([]);
    await button("Retry").click();
    await vi.waitFor(() => expect(replies()).toEqual([reply]));
    const [first, ...again] = saves.mock.calls;
    expect(again).toEqual([first, first, first]);
    expect(here[save]).not.toHaveBeenCalled();
    await expect.element(text("On Laptop")).toBeVisible();
    await expect.element(text("Saves on Laptop")).not.toBeInTheDocument();
    expect(faces.every(({ away }) => away === true)).toBe(true);
  },
);

it("tells the agent what that computer's own tests found, as on this one", async () => {
  const there = laptop();
  const why = 'The test "40 over 20" fails: expected 2, got 0.5';
  there.saveTool.mockRejectedValueOnce(new Error("Couldn't save Gear ratio", { cause: why }));
  const { stack } = await openCard("tool-fails", there, {
    tool: "nabla_build_tools",
    input: TOOLS,
  });
  await using _chat = stack;
  await expect.element(text("Tested on that computer, then saved")).toBeVisible();
  await button("Create").click();
  await vi.waitFor(() => expect(replies()).toEqual([`✕ Gear ratio\nGear ratio: ${why}`]));
  await expect.element(page.getByText(/Laptop/)).not.toBeInTheDocument();
});

it("shows a team as that computer has it, and opens none of this one's", async () => {
  const team = {
    id: "editors",
    name: "Editors",
    lead: "cad_designer",
    nodes: [
      { id: "lead", agent: "cad_designer", name: "Lead", after: [] },
      { id: "check", agent: "writer", name: "Writer", after: [] },
    ],
  };
  const shown = reading<{ team: typeof team; workflow: undefined }>(
    { phase: "failed", data: null, error: shut(OFF) },
    ready({ team, workflow: undefined }),
  );
  const { stack } = await openCard(
    "summary",
    { ...laptop(), saved: () => shown },
    { tool: "nabla_build_summary", input: { team: "editors" } },
  );
  await using _chat = stack;
  await expect.element(text(OFF)).toBeVisible();
  await button("Retry").click();
  await expect.element(text("Editors")).toBeVisible();
  await expect.element(text("On Laptop")).toBeVisible();
  await expect.element(button("Open")).not.toBeInTheDocument();
  expect(faces.map(({ agentId }) => agentId)).toEqual(
    expect.arrayContaining(["cad_designer", "writer"]),
  );
  expect(faces.every(({ away }) => away === true)).toBe(true);
});

/** A swarm's or a test's run on the laptop, which `show` moves on. */
function laptopRun() {
  const access = "edits" as const;
  const look = reading(
    ready<{ run: SwarmRun | null; access: typeof access }>({ run: null, access }),
  );
  const run: SwarmRun = {
    id: "run-1",
    goal: SWARM.goal,
    status: "running",
    phase: "working",
    paused: false,
    held: null,
    done: 1,
    total: 4,
    points: [],
    error: null,
    resetsAt: null,
    canResume: false,
  };
  const agent = { why: [], left: null, metered: false, joins: true, easier: false, effort: null };
  const crew = reading(
    ready({
      agents: [{ ...agent, id: "cad_designer", name: "CAD Designer", model: "Claude Opus 4.6" }],
      away: [{ id: "checker", name: "Checker", reason: "Turned off in Agent Hub" }],
      asks: [{ id: "opencode", name: "OpenCode" }],
      joined: ["cad_designer"],
      lead: "cad_designer",
      specialists: [{ name: "Port checker", agent: "cad_designer", ...agent, model: null }],
      missing: [
        {
          id: "use_godot",
          name: "Godot",
          does: "Builds games",
          cost: "Free",
          link: "https://godotengine.org",
        },
      ],
      atOnce: 2,
      problem: null,
    }),
  );
  const swarm = {
    look: () => look,
    crew: () => crew,
    start: vi.fn<NablaSwarmHost["start"]>(async () => "run-1"),
    resume: vi.fn<NablaSwarmHost["resume"]>(async () => "run-2"),
    stop: vi.fn<NablaSwarmHost["stop"]>(async () => {}),
  } satisfies NablaSwarmHost;
  return {
    swarm,
    show: (change: Partial<SwarmRun>) => look.show(ready({ run: { ...run, ...change }, access })),
  };
}

it("starts a swarm there, and leaves what only that computer can do to it", async () => {
  const { swarm, show } = laptopRun();
  const godot = { id: "use_godot", here: false, get: "winget install GodotEngine.GodotEngine" };
  const there = {
    ...laptop(),
    swarm,
    knownTool: (id: string) => (id === godot.id ? { name: "Godot", icon: null } : null),
    tools: () => reading(ready([godot])),
  };
  const { stack } = await openCard("swarm", there, { tool: "nabla_build_swarm", input: SWARM });
  await using _chat = stack;
  await expect.element(text("Runs on Laptop")).toBeVisible();
  await expect.element(page.getByRole("checkbox", { name: "CAD Designer" })).toBeChecked();
  await expect.element(text("Say how you pay for it on that computer")).toBeVisible();
  await expect.element(page.getByRole("checkbox", { name: "OpenCode" })).toBeDisabled();
  await button("1 more").click();
  await expect.element(text("Turned off in Agent Hub")).toBeVisible();
  expect(faces.map(({ agentId }) => agentId)).toEqual(
    expect.arrayContaining(["cad_designer", "opencode", "expert_1"]),
  );

  // The agent that reads it runs there, and the person knows that computer by its name.
  await button("Install Godot").click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(replies()[0]).toMatch(
    /^Install Godot on Laptop\n.+ isn't on this computer \(Laptop\) yet/u,
  );

  const failed = "Couldn't start the swarm";
  swarm.start.mockResolvedValueOnce(null).mockRejectedValueOnce(shut(OFF, failed));
  await button("Start").click();
  await expect
    .element(text("Approve the cost in the Inbox on Laptop, then try again"))
    .toBeVisible();
  await expect.element(button("Open Inbox")).not.toBeInTheDocument();
  await button("Start").click();
  await expect.element(text(`${failed}: ${OFF}`)).toBeVisible();
  expect(replies()).toHaveLength(1);
  await button("Start").click();
  await vi.waitFor(() => expect(replies()).toHaveLength(2));

  show({ phase: "waiting", held: "memory" });
  await expect.element(text("It starts by itself when that computer has room")).toBeVisible();
  await expect.element(text("Runs on Laptop")).toBeVisible();
  await expect.element(button("Open")).not.toBeInTheDocument();
  swarm.stop.mockRejectedValueOnce(shut(OFF, "Couldn't stop the swarm"));
  await button("Stop").click();
  await expect.element(text(`Couldn't stop the swarm: ${OFF}`)).toBeVisible();
  expect(faces.every(({ away }) => away === true)).toBe(true);
});

it("says why it can't ask that computer who could work on a swarm", async () => {
  const { swarm } = laptopRun();
  const off = { phase: "failed", data: null, error: shut(OFF) } as const;
  const crew = reading(off, swarm.crew().current());
  const there = { ...laptop(), swarm: { ...swarm, crew: () => crew } };
  const { stack } = await openCard("swarm-off", there, { tool: "nabla_build_swarm", input: SWARM });
  await using _chat = stack;
  await expect.element(text(OFF)).toBeVisible();
  await button("Retry").click();
  await expect.element(page.getByRole("checkbox", { name: "CAD Designer" })).toBeChecked();
});

it("runs a test there, whose result changes an agent of that computer", async () => {
  const { swarm, show } = laptopRun();
  const setup = {
    id: "own",
    kind: "own",
    agent: "cad_designer",
    harness: "Claude",
    model: "Claude Opus 4.6",
    effort: "high",
    differs: [],
  } as const;
  const tasks = [
    { id: "wall", task: "How thick is the wall?", expected: "2 mm", judged: false, source: "" },
  ];
  const plan = reading(
    ready({
      name: "Wall sizes",
      agent: "CAD Designer",
      tasks,
      setups: [
        {
          ...setup,
          picked: true,
          blocked: null,
          left: null,
          metered: false,
          behind: false,
          why: [],
          without: [],
        },
      ],
      checker: null,
      repeat: 1,
      most: 500,
      refused: [],
      problem: null,
    }),
  );
  const test = {
    plan: () => plan,
    start: vi.fn<NablaTestHost["start"]>(async () => "run-1"),
    apply: vi.fn<NonNullable<NablaTestHost["apply"]>>(async () => {}),
  };
  const there = { ...laptop(), swarm, test };
  const { stack } = await openCard("test", there, { tool: "nabla_build_test", input: TEST });
  await using _chat = stack;
  await expect.element(text("Runs on Laptop")).toBeVisible();
  await button("Start").click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(test.start).toHaveBeenCalledOnce();

  const found: TestRun = {
    id: "evr_1",
    name: "Wall sizes",
    tasks,
    setups: [{ ...setup, right: 1, graded: 1 }],
    pick: { setup: "own", because: "better", tasks: null },
    notes: [],
    missed: [],
    use: { setup: "own", how: "copy" },
    used: null,
  };
  const over = { status: "completed", done: 1, total: 1 } as const;
  show({ ...over, test: found });
  test.apply.mockRejectedValueOnce(shut(OFF, "Couldn't set the agent up"));
  const apply = button("New agent on Claude");
  await apply.click();
  await expect.element(text(`Couldn't set it up: ${OFF}`)).toBeVisible();
  await apply.click();
  await vi.waitFor(() => expect(test.apply).toHaveBeenCalledTimes(2));
  const used = { setup: "own", how: "copy", agent: "copy", name: "Copy", without: [] } as const;
  show({ ...over, test: { ...found, use: null, used } });
  await expect.element(text("Created Copy")).toBeVisible();
  await expect.element(button("Open agent")).not.toBeInTheDocument();
  await expect.element(button("Open")).not.toBeInTheDocument();
  expect(faces.every(({ away }) => away === true)).toBe(true);
});

const CODEX: ProviderLook = {
  id: "codex",
  name: "ChatGPT",
  icon: BoxIcon,
  worksIn: "chat",
  agentId: "codex",
  connected: false,
  step: "signin",
  why: null,
  command: null,
  guide: null,
  note: null,
};
const provider = { tool: "nabla_build_provider", input: { provider: "codex" } } as const;

it("signs a provider of that computer in from here, then tells the agent", async () => {
  const look = reading(ready(CODEX), ready({ ...CODEX, step: null, connected: true }));
  const there = { ...laptop(), connect: { look: () => look } };
  const { stack, host } = await openCard("provider", there, provider);
  await using _chat = stack;
  await expect.element(text("Runs on Laptop")).toBeVisible();
  await button("Sign in").click();
  await vi.waitFor(() => expect(host.openPlace).toHaveBeenCalledOnce());
  const [place, signedIn] = host.openPlace.mock.calls[0]!;
  expect(place).toEqual({
    place: "agents",
    agentId: "codex",
    signIn: true,
    environmentId: ENVIRONMENT_ID,
  });
  expect(replies()).toEqual([]);
  signedIn?.();
  await button("Continue").click();
  await vi.waitFor(() =>
    expect(replies()).toEqual([
      "✓ ChatGPT\nChatGPT works in Chat and teams now. Its agent id is codex.",
    ]),
  );
});

it("only says what is left to do in front of that computer for a provider", async () => {
  const why = "Set it up on that computer";
  const look = reading<ProviderLook>(
    { phase: "failed", data: null, error: shut(OFF) },
    ready({ ...CODEX, agentId: null, step: null, why }),
  );
  const there = { ...laptop(), connect: { look: () => look } };
  const { stack, host } = await openCard("provider-there", there, provider);
  await using _chat = stack;
  const card = () => page.elementLocator(document.querySelector("[data-nabla-build]")!);
  await expect.element(text(OFF)).toBeVisible();
  await button("Retry").click();
  await expect.element(text(why)).toBeVisible();
  expect(card().getByRole("button", { name: "Open Agent Hub" }).query()).toBeNull();
  look.retry.mockImplementation(() => look.show(ready(CODEX)));
  await button("Check again").click();
  await expect.element(button("Sign in")).toBeVisible();
  expect(host.openPlace).not.toHaveBeenCalled();
});

const ITEMS = [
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
] as const satisfies NablaBuildCapabilityInput["items"];
const PLAN = {
  version: 1,
  type: "capability_suggestion",
  id: "part_plan",
  question: "Create a Part Checker for these parts?",
  reason: "It checks wall thickness before export.",
} as const;
const CHECKER = {
  id: "part_checker",
  name: "Part Checker",
  description: "Checks printed parts before export.",
  instructions: "Write every dimension in millimeters.",
};

/** The laptop's approvals, and its apps, which only the person in front of it can connect. */
function approving() {
  const there = laptop();
  const fusion = {
    id: "fusion",
    name: "Fusion",
    icon: BoxIcon,
    category: "Design",
    capabilities: [],
    connected: false,
    unavailable: "Connect it on that computer",
    agents: {},
  };
  const catalog = [fusion];
  return {
    ...there,
    apps: {
      ...there.apps,
      catalog: { current: () => catalog, subscribe: () => () => {} },
      connect: vi.fn<NablaBuilder["apps"]["connect"]>(async () => {
        throw new Error(fusion.unavailable);
      }),
    },
    decideCapability: vi.fn<NonNullable<NablaBuilder["decideCapability"]>>(async (decision) => {
      const { suggestion, selected_ids: ids = [] } = decision;
      if (decision.action === "dismiss") {
        return { version: 1, id: suggestion.id, status: "dismissed", items: [] };
      }
      const agentId = suggestion.agent?.id ?? decision.target_agent_id;
      return {
        version: 1,
        id: suggestion.id,
        status: "applied",
        agentId,
        items: ids.map((id) => ({ id, status: id === fusion.id ? "accepted" : "applied" })),
        attached_ids: ids.filter((id) => id !== fusion.id),
        connections: ids.includes(fusion.id) ? [{ action: "connect", agentId, id: fusion.id }] : [],
        ...(suggestion.agent
          ? { launch: { action: "openAgent", agentId, instanceId: `nabla-${agentId}` } }
          : {}),
      };
    }),
  } satisfies NablaBuilder;
}
/** What the person reads on a part's line, on the narrow page of these tests. */
const part = (id: string) => document.querySelector<HTMLElement>(`[data-item="${id}"]`);
const partSays = (id: string, line: string) =>
  vi.waitFor(() => expect(part(id)?.innerText).toContain(line));
const partButton = (id: string, name: string) =>
  page.elementLocator(part(id)!).getByRole("button", { name, exact: true });

it("leaves the app of a planned agent to that computer, and makes the agent without it", async () => {
  const there = approving();
  const { stack } = await openCard("app", there, {
    agents: [{ ...DESIGNER, apps: [{ id: "fusion", name: "Fusion" }] }],
  });
  await using _chat = stack;
  await expect.element(button("Create")).toBeEnabled();
  await partSays("app:fusion", "Unavailable");
  await partSays("app:fusion", "Connect it on that computer");
  expect(part("app:fusion")!.querySelector("button")).toBeNull();
  await button("Create").click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(there.saveAgent.mock.calls[0]![0].apps).toEqual([]);
  await expect.element(text("On Laptop")).toBeVisible();
  await partSays("app:fusion", "Connect it on that computer");
  expect(there.apps.connect).not.toHaveBeenCalled();
});

it("makes a proposed agent there, and leaves its app to that computer", async () => {
  const there = approving();
  const fault = new Error("Couldn't apply it", { cause: "/home/someone/secret.txt is missing" });
  there.decideCapability
    .mockRejectedValueOnce(shut(OFF, "Couldn't apply it"))
    .mockRejectedValueOnce(fault);
  const { stack, host } = await openCard("proposed", there, {
    capability: { ...PLAN, agent: CHECKER, items: ITEMS },
  });
  await using _chat = stack;
  await expect.element(text("Saves on Laptop")).toBeVisible();
  await partSays("fusion", "Connect it on that computer");
  await button("Approve").click();
  await expect.element(text(OFF)).toBeVisible();
  expect(there.decideCapability).toHaveBeenCalledOnce();
  await button("Retry").click();
  // What that computer's own refusal says may hold more than a person should be shown.
  await expect.element(text("Couldn't complete this action.")).toBeVisible();
  await expect.element(page.getByText(/secret/)).not.toBeInTheDocument();
  await button("Retry").click();
  await expect.element(button("Try it")).toBeVisible();
  await expect.element(text("On Laptop")).toBeVisible();
  const [first, ...again] = there.decideCapability.mock.calls;
  expect(first![0]).toMatchObject({ action: "accept", selected_ids: ["mesh_check", "fusion"] });
  expect(again).toEqual([first, first]);
  await partSays("mesh_check", "Added");
  await partSays("fusion", "Connect it on that computer");
  // The composer has a button of its own that connects a provider.
  const names = page
    .getByRole("button")
    .elements()
    .filter((one) => !one.matches("[data-chat-provider-unavailable]"))
    .map((one) => one.textContent);
  expect(names).not.toEqual(
    expect.arrayContaining([expect.stringMatching(/^(Reconnect|Connect|Fix)/)]),
  );
  expect(host.openPlace).not.toHaveBeenCalled();
  expect(replies()).toEqual([]);
  expect(faces.every(({ away }) => away === true)).toBe(true);
});

it("adds a part to an agent of that computer, and leaves its app to that computer", async () => {
  const there = approving();
  there.decideCapability.mockRejectedValueOnce(shut(OFF, "Couldn't apply it"));
  const { stack, here } = await openCard("additions", there, {
    capability: {
      ...PLAN,
      items: ITEMS.map((item) => ({ ...item, target_agent_id: SAVED.agentId })),
    },
  });
  await using _chat = stack;
  await expect.element(text("On Laptop")).toBeVisible();
  await partSays("fusion", "Connect it on that computer");
  await partButton("mesh_check", "Approve").click();
  await partSays("mesh_check", OFF);
  await partButton("mesh_check", "Retry").click();
  await vi.waitFor(() => expect(part("mesh_check")?.dataset.status).toBe("succeeded"));
  expect(there.decideCapability).toHaveBeenCalledTimes(2);
  expect(there.apps.connect).not.toHaveBeenCalled();
  expect(here.saveAgent).not.toHaveBeenCalled();
  expect(faces.every(({ away }) => away === true)).toBe(true);
});

it("keeps here only how a card of that computer's chat ended", async () => {
  const plan = { ...PLAN, agent: CHECKER, items: ITEMS };
  const ended = async (press: string, status: "succeeded" | "declined") => {
    const name = `kept-${status}`;
    const kept = () => Object.entries(localStorage).filter(([key]) => key.includes(`card-${name}`));
    const { stack } = await openCard(name, approving(), { capability: plan });
    let left: ReturnType<typeof kept>;
    {
      await using _chat = stack;
      await button(press).click();
      await vi.waitFor(() => expect(kept()).toHaveLength(1));
      left = kept();
      expect(JSON.parse(left[0]![1])).toEqual({ ended: status });
    }
    // The page opened again, with nothing in its memory.
    for (const [key, value] of left) localStorage.setItem(key, value);
    const again = approving();
    const reopened = await openCard(name, again, { capability: plan });
    await using _chat = reopened.stack;
    await expect.element(text(CHECKER.name)).toBeVisible();
    await expect.element(button("Approve")).not.toBeInTheDocument();
    if (status === "succeeded") await expect.element(text("On Laptop")).toBeVisible();
    else await expect.element(page.getByText(/Laptop/)).not.toBeInTheDocument();
    expect(again.decideCapability).not.toHaveBeenCalled();
  };
  await ended("Approve", "succeeded");
  await ended(`Cancel ${CHECKER.name}`, "declined");
});

it("picks a team from that computer's agents, and opens none of them here", async () => {
  const { stack, host } = await openCard("picker", laptop(), {
    tool: "nabla_build_ask",
    input: { question: "Who should work on it?", agentPicker: true },
    saved: { enabled: false, refusal: { code: "disabled", message: "Not in Chat" } },
  });
  await using _chat = stack;
  await page.getByRole("checkbox", { name: /CAD Designer/ }).click();
  await expect.element(text("CAD Designer takes no work from other agents yet")).toBeVisible();
  const picker = page.elementLocator(document.querySelector("[data-nabla-team-picker]")!);
  expect(picker.getByRole("button", { name: "Open Agent Hub" }).query()).toBeNull();
  await button("Continue").click();
  await vi.waitFor(() => expect(replies()).toHaveLength(1));
  expect(host.openPlace).not.toHaveBeenCalled();
  expect(faces.length).toBeGreaterThan(0);
  expect(faces.every(({ away }) => away === true)).toBe(true);
});

it("saves team-only changes on the chat computer", async () => {
  const there = laptop();
  const { stack, here } = await openCard("teams-only", there, {
    tool: "nabla_change_agents",
    input: { changes: [], teams: [TEAM] },
  });
  await using _chat = stack;
  await expect.element(text("Saves on Laptop")).toBeVisible();
  await button("Create 1 team").click();
  await vi.waitFor(() => expect(replies()).toEqual(["✓ created editors"]));
  expect(there.saveTeam).toHaveBeenCalledTimes(1);
  expect(here.saveTeam).not.toHaveBeenCalled();
});

it("previews, approves with shown versions, and saves mixed agent and team changes on that computer", async () => {
  const changes = [
    { id: "editor", action: "edit", name: "News editor" },
    { id: "artist", action: "remove" },
  ] as const;
  const rows = [
    { id: "editor", action: "edit", name: "Editor", status: "ready", version: "v-editor" },
    { id: "artist", action: "remove", name: "Artist", status: "ready", version: "v-artist" },
  ] as const;
  const preview = vi.fn(() => reading(ready({ status: "preview", rows } as const)));
  const decide = vi.fn<NonNullable<NablaBuilder["agentChanges"]>["decide"]>(async () => ({
    status: "applied",
    rows: [
      { id: "editor", action: "edit", name: "News editor", status: "saved" },
      { id: "artist", action: "remove", name: "Artist", status: "removed" },
    ],
  }));
  const there = { ...laptop(), agentChanges: { preview, decide } };
  const { stack, here } = await openCard("mixed-away", there, {
    tool: "nabla_change_agents",
    input: { changes, teams: [TEAM] },
  });
  await using _chat = stack;
  await expect.element(text("Saves on Laptop")).toBeVisible();
  expect(faces.length).toBeGreaterThan(0);
  expect(faces.every(({ away }) => away === true)).toBe(true);
  await button("Save 2 and remove 1 agent").click();
  await vi.waitFor(() =>
    expect(replies()).toEqual(["✓ saved editor, removed artist, created editors"]),
  );
  await expect.element(text("On Laptop")).toBeVisible();
  expect(decide).toHaveBeenCalledWith(expect.objectContaining({ changes }), {
    editor: "v-editor",
    artist: "v-artist",
  });
  expect(there.saveTeam).toHaveBeenCalledTimes(1);
  expect(here.saveTeam).not.toHaveBeenCalled();
});

it("previews, approves with shown versions, and cancels agent changes on that computer", async () => {
  const changes = [{ id: "editor", action: "edit", name: "News editor" }] as const;
  const rows = [
    { id: "editor", action: "edit", name: "Editor", status: "ready", version: "v1" },
  ] as const;
  const makeThere = () => ({
    ...approving(),
    agentChanges: {
      preview: vi.fn(() => reading(ready({ status: "preview", rows } as const))),
      decide: vi.fn<NonNullable<NablaBuilder["agentChanges"]>["decide"]>(async (_plan, versions) =>
        versions
          ? {
              status: "applied",
              rows: [{ id: "editor", action: "edit", name: "News editor", status: "saved" }],
            }
          : { status: "dismissed", rows: [] },
      ),
    },
  });
  const approved = makeThere();
  {
    const { stack } = await openCard("changes-approve", approved, {
      tool: "nabla_change_agents",
      input: { changes },
    });
    await using _chat = stack;
    await expect.element(text("Saves on Laptop")).toBeVisible();
    expect(faces.length).toBeGreaterThan(0);
    expect(faces.every(({ away }) => away === true)).toBe(true);
    await button("Save changes").click();
    await vi.waitFor(() => expect(replies()).toEqual(["✓ saved editor"]));
    await expect.element(text("On Laptop")).toBeVisible();
    expect(approved.agentChanges.decide).toHaveBeenCalledWith(
      expect.objectContaining({ changes }),
      { editor: "v1" },
    );
  }
  const cancelled = makeThere();
  {
    const { stack } = await openCard("changes-cancel", cancelled, {
      tool: "nabla_change_agents",
      input: { changes },
    });
    await using _chat = stack;
    await expect.element(text("Saves on Laptop")).toBeVisible();
    await button("Cancel").click();
    await vi.waitFor(() => expect(replies()).toEqual(["Cancelled"]));
    await expect.element(text("Cancelled")).toBeVisible();
    await expect.element(page.getByText(/Laptop/)).not.toBeInTheDocument();
    expect(cancelled.agentChanges.decide).toHaveBeenCalledWith(
      expect.objectContaining({ changes }),
      undefined,
    );
  }
});

it("keeps an older computer's agent change card closed with only Cancel, and shows door refusals", async () => {
  const localOnly = Object.assign(new Error("Change agents on that computer"), { local: true });
  for (const [name, there, input] of [
    [
      "older-agent",
      {
        ...approving(),
        agentChanges: {
          preview: vi.fn(() =>
            reading<AgentChangeResult>({ phase: "failed", data: null, error: localOnly }),
          ),
          decide: vi.fn(),
        },
      },
      { changes: [{ id: "editor", action: "remove" }] },
    ],
    [
      "older-mixed",
      {
        ...laptop(),
        agentChanges: {
          preview: vi.fn(() =>
            reading<AgentChangeResult>({ phase: "failed", data: null, error: localOnly }),
          ),
          decide: vi.fn(),
        },
      },
      { changes: [{ id: "artist", action: "remove" }], teams: [TEAM] },
    ],
    ["older-host", laptop(), { changes: [{ id: "artist", action: "remove" }], teams: [TEAM] }],
  ] as const) {
    const { stack } = await openCard(name, there, { tool: "nabla_change_agents", input });
    await using _chat = stack;
    await expect.element(text("Open on this chat's computer")).toBeVisible();
    await expect.element(page.getByText(/Laptop/)).not.toBeInTheDocument();
    await expect.element(button("Remove 1 agent")).not.toBeInTheDocument();
    await expect.element(button("Save 1 and remove 1 agent")).not.toBeInTheDocument();
    await button("Cancel").click();
    await vi.waitFor(() => expect(replies()).toEqual(["Cancelled"]));
    if ("agentChanges" in there && there.agentChanges) {
      expect(there.agentChanges.decide).not.toHaveBeenCalled();
    }
    expect(there.saveTeam).not.toHaveBeenCalled();
  }

  const offline = {
    ...laptop(),
    agentChanges: {
      preview: vi.fn(() =>
        reading<AgentChangeResult>({ phase: "failed", data: null, error: shut(OFF) }),
      ),
      decide: vi.fn(),
    },
  };
  const { stack } = await openCard("changes-offline", offline, {
    tool: "nabla_change_agents",
    input: { changes: [{ id: "editor", action: "remove" }] },
  });
  await using _chat = stack;
  await expect.element(text(OFF)).toBeVisible();
  await expect.element(button("Retry")).toBeVisible();
  await expect.element(text("Open on this chat's computer")).not.toBeInTheDocument();
});

it("can't be pressed where Nabla has no way to that computer", async () => {
  const notHere = text("Open on this chat's computer");
  for (const [name, there, options] of [
    ["not-listed", laptop(), { listed: false }],
    ["older-app", null, {}],
    ["team", null, { tool: "nabla_build_team", input: TEAM }],
    ["tools", null, { tool: "nabla_build_tools", input: TOOLS }],
    ["evals", null, { tool: "nabla_build_evals", input: EVALS }],
    ["summary", null, { tool: "nabla_build_summary", input: { team: "editors" } }],
    ["swarm", null, { tool: "nabla_build_swarm", input: SWARM }],
    ["test", null, { tool: "nabla_build_test", input: TEST }],
    ["provider", null, provider],
    ["proposed", null, { capability: { ...PLAN, agent: CHECKER, items: ITEMS } }],
  ] as const) {
    const { stack, here } = await openCard(`${name}-shut`, there, options);
    await using _chat = stack;
    await expect.element(notHere.first(), { message: name }).toBeVisible();
    await expect.element(page.getByText(/Laptop/)).not.toBeInTheDocument();
    expect(here.saveAgent).not.toHaveBeenCalled();
  }
});

import { scopedProjectKey, scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import {
  DEFAULT_SERVER_SETTINGS,
  EnvironmentId,
  type ModelSelection,
  NablaInstanceId,
  type NablaEngineAgent,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  type RuntimeMode,
  type ServerProvider,
  ThreadId,
} from "@nabla-engine/contracts";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import { DraftId, useComposerDraftStore } from "../composerDraftStore";
import { makeChatRequestOrder } from "./chatRequestOrder";
import {
  AGENT_NOT_AVAILABLE,
  agentDraftStart,
  chatProjectRef,
  engineProjectCandidates,
  loweredMode,
  makeNablaAgentOpener,
  NO_PROJECT_FOR_AGENT,
  type NablaAgentOpenContext,
  waitForOpenContext,
} from "./openAgent.logic";
import { draftSendRuntimeMode, selectDraftAgent } from "./openAgentDraft";
import { makeNablaEnvironmentOpener } from "./openEnvironment.logic";

const reviewerId = NablaInstanceId.make("nabla-code_reviewer");
const reviewer: NablaEngineAgent = {
  agentId: "code_reviewer",
  instanceId: reviewerId,
  name: "Code reviewer",
  description: "Reviews diffs",
  accentColor: null,
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-sonnet-5-5",
  allowedModels: ["claude-sonnet-5-5"],
  effort: null,
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 3,
  refusal: null,
};
const provider = (instanceId: string, overrides: Partial<ServerProvider> = {}): ServerProvider => ({
  driver: ProviderDriverKind.make("claudeAgent"),
  instanceId: ProviderInstanceId.make(instanceId),
  enabled: true,
  installed: true,
  status: "ready",
  auth: { status: "authenticated" },
  version: null,
  checkedAt: "2026-11-17T00:00:00.000Z",
  models: [
    { slug: "claude-sonnet-5-5", name: "Claude Sonnet 5.5", isCustom: false, capabilities: null },
  ],
  slashCommands: [],
  skills: [],
  ...overrides,
});
const context = (overrides: Partial<NablaAgentOpenContext> = {}): NablaAgentOpenContext => ({
  agents: [reviewer],
  providers: [provider("claudeAgent"), provider(reviewerId)],
  settings: {
    ...DEFAULT_SERVER_SETTINGS,
    providerInstances: {
      [reviewerId]: { driver: ProviderDriverKind.make("claudeAgent"), enabled: true, config: {} },
    },
  },
  ...overrides,
});
const project = scopeProjectRef(
  EnvironmentId.make("environment-local"),
  ProjectId.make("project-1"),
);
const draftId = DraftId.make("draft-agent");

const run = async (
  agentId: string,
  options: {
    readonly context?: NablaAgentOpenContext | null;
    readonly project?: typeof project | null;
    readonly runtimeMode?: RuntimeMode;
  } = {},
) => {
  const events: Array<unknown> = [];
  const open = makeNablaAgentOpener({
    loadContext: async () => (options.context === undefined ? context() : options.context),
    defaultProject: () => (options.project === undefined ? project : options.project),
    openDraft: async (projectRef) => {
      events.push({ openDraft: projectRef });
      return { draftId };
    },
    draftRuntimeMode: () => options.runtimeMode ?? "full-access",
    selectAgent: (id: DraftId, selection: ModelSelection, runtimeMode: RuntimeMode | null) => {
      events.push({ selectAgent: { id, selection, runtimeMode } });
    },
    focusComposer: () => events.push("focus"),
    notify: (title) => events.push({ notify: title }),
    takeRequest: makeChatRequestOrder(),
  });
  await open(agentId);
  return events;
};

describe("Opening an agent from Nabla's Agent Hub", () => {
  it("opens a new draft in the last used project on the agent, within its ceiling", async () => {
    expect(await run("code_reviewer")).toEqual([
      { openDraft: project },
      {
        selectAgent: {
          id: draftId,
          selection: { instanceId: reviewerId, model: "claude-sonnet-5-5" },
          runtimeMode: "auto-accept-edits",
        },
      },
      "focus",
    ]);
    // A mode within the ceiling stays as the draft has it.
    expect(await run("code_reviewer", { runtimeMode: "approval-required" })).toContainEqual({
      selectAgent: {
        id: draftId,
        selection: { instanceId: reviewerId, model: "claude-sonnet-5-5" },
        runtimeMode: null,
      },
    });
  });

  it.each([
    ["Nabla does not list it", { agents: [] }],
    ["it is off for chat", { agents: [{ ...reviewer, enabled: false }] }],
    [
      "Nabla refuses it",
      { agents: [{ ...reviewer, refusal: { code: "isolated_harness", message: "Isolated." } }] },
    ],
    ["its instance is not registered", { providers: [provider("claudeAgent")] }],
    [
      "its instance cannot run",
      { providers: [provider(reviewerId, { installed: false, status: "error" })] },
    ],
  ] as const)("says the agent is not available and changes nothing when %s", async (_, change) => {
    expect(await run("code_reviewer", { context: context(change) })).toEqual([
      { notify: AGENT_NOT_AVAILABLE },
    ]);
  });

  it("opens a team Agent Hub names by its row id or by its instance id", async () => {
    const teamId = NablaInstanceId.make("nabla-team--review-team");
    const team: NablaEngineAgent = {
      ...reviewer,
      agentId: "team--review-team",
      instanceId: teamId,
      name: "Review team",
      kind: "team",
      teamId: "review-team",
      memberCount: 2,
      leadName: "Code reviewer",
    };
    const withTeam = context({
      agents: [reviewer, team],
      providers: [provider("claudeAgent"), provider(reviewerId), provider(teamId)],
      settings: {
        ...DEFAULT_SERVER_SETTINGS,
        providerInstances: {
          [teamId]: { driver: ProviderDriverKind.make("claudeAgent"), enabled: true, config: {} },
        },
      },
    });
    for (const ref of [
      "team--review-team",
      "nabla-team--review-team",
      "squad--review-team",
      "nabla-squad--review-team",
    ]) {
      expect(await run(ref, { context: withTeam })).toContainEqual({
        selectAgent: {
          id: draftId,
          selection: { instanceId: teamId, model: "claude-sonnet-5-5" },
          runtimeMode: "auto-accept-edits",
        },
      });
    }
  });

  it("says the agent is not available when the engine did not load its agents in time", async () => {
    expect(await run("code_reviewer", { context: null })).toEqual([
      { notify: AGENT_NOT_AVAILABLE },
    ]);
  });

  it("asks for a project when there is none to open the draft in", async () => {
    expect(await run("code_reviewer", { project: null })).toEqual([
      { notify: NO_PROJECT_FOR_AGENT },
    ]);
  });

  it("acts only on the latest request", async () => {
    const events: Array<unknown> = [];
    let releaseFirst: () => void = () => undefined;
    const first = new Promise<void>((resolve) => (releaseFirst = resolve));
    let loads = 0;
    const open = makeNablaAgentOpener({
      loadContext: async () => {
        loads += 1;
        if (loads === 1) await first;
        return context({ agents: [reviewer, { ...reviewer, agentId: "del", name: "Del" }] });
      },
      defaultProject: () => project,
      openDraft: async () => ({ draftId }),
      draftRuntimeMode: () => "approval-required",
      selectAgent: (_id, selection) => events.push(selection.instanceId),
      focusComposer: () => undefined,
      notify: (title) => events.push(title),
      takeRequest: makeChatRequestOrder(),
    });
    const older = open("code_reviewer");
    await open("missing");
    releaseFirst();
    await older;
    expect(events).toEqual([AGENT_NOT_AVAILABLE]);
  });

  it("regression: a computer Connect opens while the agent waits keeps the Chat, so no late draft", async () => {
    const events: Array<unknown> = [];
    const takeRequest = makeChatRequestOrder();
    let answer: () => void = () => undefined;
    const loaded = new Promise<void>((resolve) => (answer = resolve));
    const openAgent = makeNablaAgentOpener({
      loadContext: async () => {
        await loaded;
        return context();
      },
      defaultProject: () => project,
      openDraft: async (projectRef) => {
        events.push({ openDraft: projectRef });
        return { draftId };
      },
      draftRuntimeMode: () => "approval-required",
      selectAgent: (_id, selection) => events.push(selection.instanceId),
      focusComposer: () => events.push("focus"),
      notify: (title) => events.push(title),
      takeRequest,
    });
    const openComputer = makeNablaEnvironmentOpener({
      ready: () => true,
      watch: () => () => undefined,
      navigate: (request) => events.push({ navigate: request.environmentId }),
      takeRequest,
    });
    const agent = openAgent("code_reviewer");
    await openComputer({ environmentId: EnvironmentId.make("environment-remote"), label: "Desk" });
    answer();
    await agent;
    expect(events).toEqual([{ navigate: "environment-remote" }]);
  });

  it("regression: hands its turn to the draft it opens, so the same computer opened again meanwhile keeps the Chat", async () => {
    const events: Array<unknown> = [];
    const takeRequest = makeChatRequestOrder();
    let reading: () => void = () => undefined;
    let readFile: () => void = () => undefined;
    const started = new Promise<void>((resolve) => (reading = resolve));
    const fileRead = new Promise<void>((resolve) => (readFile = resolve));
    const openAgent = makeNablaAgentOpener({
      loadContext: async () => context(),
      defaultProject: () => project,
      // As New thread does: it reads the project's file, then opens nothing that is no longer wanted.
      openDraft: async (projectRef, stillWanted) => {
        reading();
        await fileRead;
        if (!stillWanted()) return null;
        events.push({ openDraft: projectRef });
        return { draftId };
      },
      draftRuntimeMode: () => "approval-required",
      selectAgent: (_id, selection) => events.push(selection.instanceId),
      focusComposer: () => events.push("focus"),
      notify: (title) => events.push(title),
      takeRequest,
    });
    const openComputer = makeNablaEnvironmentOpener({
      ready: () => true,
      watch: () => () => undefined,
      navigate: (request) => events.push({ navigate: request.environmentId }),
      takeRequest,
    });
    const desk = { environmentId: EnvironmentId.make("environment-remote"), label: "Desk" };
    await openComputer(desk);
    const agent = openAgent("code_reviewer");
    await started;
    await openComputer(desk);
    readFile();
    await agent;
    expect(events).toEqual([
      { navigate: "environment-remote" },
      { navigate: "environment-remote" },
    ]);
  });
});

describe("Opening an agent on the stored empty draft New thread reuses", () => {
  // New thread resets only the reused draft's session mode to the project default. The composer
  // keeps the person's pick, and that pick, else the project default, is the mode a send uses.
  const openOnReusedDraft = async (input: {
    readonly id: string;
    readonly picked: RuntimeMode | null;
    readonly projectDefault: RuntimeMode;
  }) => {
    const id = DraftId.make(input.id);
    const drafts = () => useComposerDraftStore.getState();
    drafts().setLogicalProjectDraftThreadId(`${input.id}-project`, project, id, {
      threadId: ThreadId.make(`${input.id}-thread`),
      runtimeMode: input.projectDefault,
    });
    drafts().applyStickyState(id);
    if (input.picked !== null) {
      drafts().setRuntimeMode(id, input.picked);
      drafts().setDraftThreadContext(id, { runtimeMode: input.picked });
    }
    const settings = { ...DEFAULT_SERVER_SETTINGS, defaultRuntimeMode: input.projectDefault };
    const open = makeNablaAgentOpener({
      loadContext: async () => context(),
      defaultProject: () => project,
      openDraft: async () => {
        drafts().setDraftThreadContext(id, { runtimeMode: input.projectDefault });
        drafts().applyStickyState(id);
        return { draftId: id };
      },
      draftRuntimeMode: (draftId) => draftSendRuntimeMode(draftId, () => settings),
      selectAgent: selectDraftAgent,
      focusComposer: () => undefined,
      notify: (title) => {
        throw new Error(title);
      },
      takeRequest: makeChatRequestOrder(),
    });
    await open("code_reviewer");
    const composer = drafts().getComposerDraft(id);
    return { agent: composer?.activeProvider, runtimeMode: composer?.runtimeMode };
  };

  it("keeps a mode the person lowered below the agent's ceiling", async () => {
    expect(
      await openOnReusedDraft({
        id: "draft-lowered",
        picked: "approval-required",
        projectDefault: "full-access",
      }),
    ).toEqual({ agent: reviewerId, runtimeMode: "approval-required" });
  });

  it("lowers a mode the person raised above the agent's ceiling", async () => {
    expect(
      await openOnReusedDraft({
        id: "draft-raised",
        picked: "full-access",
        projectDefault: "approval-required",
      }),
    ).toEqual({ agent: reviewerId, runtimeMode: "auto-accept-edits" });
  });

  it("lowers the project default when the person picked no mode", async () => {
    expect(
      await openOnReusedDraft({ id: "draft-default", picked: null, projectDefault: "full-access" }),
    ).toEqual({ agent: reviewerId, runtimeMode: "auto-accept-edits" });
  });
});

describe("Opening an agent Agent Hub just turned on", () => {
  const LOAD_MS = 15_000;
  const AGENT_MS = 20_000;
  // The engine's loaded context as it changes: its agent list and providers update on its poll.
  const engine = () => {
    let listener: ((context: NablaAgentOpenContext | null) => void) | undefined;
    let current: NablaAgentOpenContext | null = null;
    return {
      subscribe: (next: (context: NablaAgentOpenContext | null) => void) => {
        listener = next;
        next(current);
        return () => {
          listener = undefined;
        };
      },
      publish: (context: NablaAgentOpenContext | null) => {
        current = context;
        listener?.(context);
      },
      get subscribed() {
        return listener !== undefined;
      },
    };
  };
  // `waitForAgent: false` is the Chat tab's own entries: they wait only while the agent is listed.
  const opener = (source: ReturnType<typeof engine>, events: Array<unknown>, waitForAgent = true) =>
    makeNablaAgentOpener({
      loadContext: (ready, listed) =>
        waitForOpenContext({
          subscribe: source.subscribe,
          ready,
          ...(waitForAgent ? {} : { keepWaiting: listed }),
          loadMs: LOAD_MS,
          agentMs: AGENT_MS,
        }),
      defaultProject: () => project,
      openDraft: async () => ({ draftId }),
      draftRuntimeMode: () => "approval-required",
      selectAgent: (_id, selection) => events.push(selection.instanceId),
      focusComposer: () => events.push("focus"),
      notify: (title) => events.push(title),
      takeRequest: makeChatRequestOrder(),
    });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("opens the agent once the engine lists it as runnable", async () => {
    const source = engine();
    const events: Array<unknown> = [];
    const opened = opener(source, events)("code_reviewer");
    // The engine's list still predates the agent, then lists it as off for chat, then registers
    // it without its instance, as one poll publishes the list before it registers instances.
    source.publish(context({ agents: [] }));
    source.publish(
      context({
        agents: [
          {
            ...reviewer,
            enabled: false,
            refusal: { code: "disabled", message: "Turn on Use in chat." },
          },
        ],
      }),
    );
    source.publish(context({ providers: [provider("claudeAgent")] }));
    expect(events).toEqual([]);
    source.publish(context());
    await opened;
    expect(events).toEqual([reviewerId, "focus"]);
    expect(source.subscribed).toBe(false);
  });

  it("says the agent is not available when it never becomes runnable in time", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const source = engine();
    const events: Array<unknown> = [];
    const opened = opener(source, events)("code_reviewer");
    await vi.advanceTimersByTimeAsync(LOAD_MS - 1);
    // The wait for the agent starts once the engine has loaded its list.
    source.publish(context({ agents: [] }));
    await vi.advanceTimersByTimeAsync(AGENT_MS - 1);
    expect(events).toEqual([]);
    await vi.advanceTimersByTimeAsync(1);
    await opened;
    expect(events).toEqual([AGENT_NOT_AVAILABLE]);
    expect(source.subscribed).toBe(false);
  });

  it("says the agent is not available when the engine never loads", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const source = engine();
    const events: Array<unknown> = [];
    const opened = opener(source, events)("code_reviewer");
    await vi.advanceTimersByTimeAsync(LOAD_MS);
    await opened;
    expect(events).toEqual([AGENT_NOT_AVAILABLE]);
  });

  it("says at once that an unlisted or refused agent is missing when told not to wait for it", async () => {
    // Fake timers never fire here: a wait of any length would leave the open pending.
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    for (const agents of [
      [],
      [{ ...reviewer, refusal: { code: "nabla_unreachable", message: "Nabla is not answering." } }],
    ]) {
      const source = engine();
      source.publish(context({ agents }));
      const events: Array<unknown> = [];
      await opener(source, events, false)("code_reviewer");
      expect(events).toEqual([AGENT_NOT_AVAILABLE]);
      expect(source.subscribed).toBe(false);
    }
  });

  it("waits for a listed agent's instance to register even when told not to wait for the agent", async () => {
    const source = engine();
    // Listed for chat, but the engine has yet to register its provider instance.
    source.publish(context({ providers: [provider("claudeAgent")] }));
    const events: Array<unknown> = [];
    const opened = opener(source, events, false)("code_reviewer");
    expect(events).toEqual([]);
    expect(source.subscribed).toBe(true);
    source.publish(context());
    await opened;
    expect(events).toEqual([reviewerId, "focus"]);
  });

  it("opens at once when the engine already runs the agent", async () => {
    const source = engine();
    source.publish(context());
    const events: Array<unknown> = [];
    await opener(source, events)("code_reviewer");
    expect(events).toEqual([reviewerId, "focus"]);
    expect(source.subscribed).toBe(false);
  });
});

describe("The agent a new draft starts on without a basic provider", () => {
  const helperId = NablaInstanceId.make("nabla-desk_helper");
  const localModel = ProviderDriverKind.make("localModel");
  const helper: NablaEngineAgent = {
    ...reviewer,
    agentId: "desk_helper",
    instanceId: helperId,
    name: "Desk helper",
    baseDriver: "localModel",
    model: "labs:ep_5db6fe65172336df",
    allowedModels: ["labs:ep_5db6fe65172336df"],
    runtimeModeCeiling: "approval-required",
  };
  const helperProvider = (overrides: Partial<ServerProvider> = {}) =>
    provider(helperId, {
      driver: localModel,
      models: [
        {
          slug: "labs:ep_5db6fe65172336df",
          name: "Desk helper (Labs)",
          isCustom: false,
          capabilities: null,
        },
      ],
      ...overrides,
    });
  const claudeOff = provider("claudeAgent", { enabled: false });
  const onlyAgents = (overrides: Partial<NablaAgentOpenContext> = {}): NablaAgentOpenContext => ({
    agents: [helper],
    providers: [claudeOff, helperProvider()],
    settings: {
      ...DEFAULT_SERVER_SETTINGS,
      providerInstances: {
        [ProviderInstanceId.make("claudeAgent")]: {
          driver: ProviderDriverKind.make("claudeAgent"),
          enabled: false,
          config: {},
        },
        [reviewerId]: { driver: ProviderDriverKind.make("claudeAgent"), enabled: true, config: {} },
        [helperId]: { driver: localModel, enabled: true, config: {} },
      },
    },
    ...overrides,
  });
  const startsOn = (overrides?: Partial<NablaAgentOpenContext>) => {
    const start = agentDraftStart(onlyAgents(overrides), project);
    return start === null || start === "wait" ? start : start.selection;
  };
  const onHelper = { instanceId: helperId, model: "labs:ep_5db6fe65172336df" };

  it("is the first of Nabla's agents that can run", () => {
    expect(startsOn()).toEqual(onHelper);
    expect(
      startsOn({
        agents: [reviewer, helper],
        providers: [claudeOff, provider(reviewerId, { status: "error" }), helperProvider()],
      }),
    ).toEqual(onHelper);
  });

  it("is none while a basic provider is turned on", () => {
    expect(startsOn({ ...context(), agents: [reviewer, helper] })).toBeNull();
  });

  it("is an agent that cannot run now when there is no other, so its status says why", () => {
    expect(startsOn({ providers: [claudeOff, helperProvider({ status: "error" })] })).toEqual(
      onHelper,
    );
  });

  it("is awaited while the only listed agents are registering", () => {
    expect(startsOn({ providers: [claudeOff] })).toBe("wait");
  });

  it.each([
    ["is off for chat", { enabled: false }],
    ["is refused", { refusal: { code: "isolated_harness", message: "Isolated." } }],
    ["is built in", { builtIn: true }],
  ])("is never one that %s", (_name, overrides) => {
    expect(startsOn({ agents: [{ ...helper, ...overrides }] })).toBeNull();
  });

  it("lowers the draft's mode to the agent's ceiling", () => {
    expect(loweredMode("full-access", helper)).toBe("approval-required");
    expect(loweredMode("approval-required", helper)).toBeNull();
    expect(loweredMode(null, helper)).toBeNull();
  });
});

describe("The project an agent opens in", () => {
  const local = EnvironmentId.make("environment-local");
  const remote = EnvironmentId.make("environment-wsl");
  const remoteProject = { environmentId: remote, id: ProjectId.make("project-remote") };
  const localProject = { environmentId: local, id: ProjectId.make("project-local") };
  const keyOf = (project: typeof localProject) =>
    scopedProjectKey(scopeProjectRef(project.environmentId, project.id));

  it("is one of the engine's own projects, whose agent list the opener checked", () => {
    // Another environment has no `nabla-*` instance, so a draft there would fall back to its
    // basic Claude: a last project used there counts as none.
    expect(
      engineProjectCandidates([remoteProject, localProject], local, keyOf(remoteProject)),
    ).toEqual({ projects: [localProject], lastUsedProjectKey: null });
    expect(
      engineProjectCandidates([remoteProject, localProject], local, keyOf(localProject)),
    ).toEqual({ projects: [localProject], lastUsedProjectKey: keyOf(localProject) });
  });

  it("is the one of the chat whose card made the agent, while the engine still has it", () => {
    const chat = { environmentId: local, projectId: localProject.id };
    expect(chatProjectRef([localProject], chat)).toEqual(scopeProjectRef(local, localProject.id));
    expect(chatProjectRef([localProject], { ...chat, environmentId: remote })).toBeNull();
    expect(chatProjectRef([], chat)).toBeNull();
    expect(chatProjectRef([localProject], null)).toBeNull();
  });
});

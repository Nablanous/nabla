import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import {
  deriveLogicalProjectKeyFromSettings,
  selectProjectGroupingSettings,
} from "@nabla-engine/client-runtime/state/project-grouping";
import {
  EnvironmentId,
  NablaInstanceId,
  ProjectId,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type { AnyRouter } from "@tanstack/react-router";
import { beforeEach, describe, expect, it, vi } from "vite-plus/test";

import { toastManager } from "../components/ui/toast";
import { DraftId, useComposerDraftStore } from "../composerDraftStore";
import { createNewThreadHandler } from "../hooks/useHandleNewThread";
import { makeChatRequestOrder } from "./chatRequestOrder";
import { setConnectSelection } from "./openEnvironment";
import {
  makeNablaEnvironmentOpener,
  NABLA_ENVIRONMENT_ROUTE_ID,
  NO_SCRATCH_ON_SCOPE,
} from "./openEnvironment.logic";

// Only the environment around New thread is faked; the draft store and its rules are the app's.
const fake = vi.hoisted(() => ({
  project: {
    id: "project-repo",
    environmentId: "environment-local",
    title: "repo",
    workspaceRoot: "/work/repo",
    repositoryIdentity: null,
    defaultModelSelection: null,
    defaultThreadEnvMode: null,
    scripts: [],
    archivedAt: null,
  },
  route: null as
    | null
    | { readonly kind: "draft"; readonly draftId: string }
    | {
        readonly kind: "server";
        readonly threadRef: { readonly environmentId: string; readonly threadId: string };
      },
  // Other computers' copies of the project, for Nabla Connect's cases.
  elsewhere: [] as Array<Record<string, unknown>>,
  // New thread reads the project's file only on a connected computer.
  connected: [] as string[],
  projectFile: Promise.resolve(null) as Promise<null>,
}));
vi.mock("../state/entities", () => {
  const projects = () => [fake.project, ...fake.elsewhere];
  return {
    readProject: (ref: { readonly environmentId: string; readonly projectId: string }) =>
      projects().find(
        (project) => project.environmentId === ref.environmentId && project.id === ref.projectId,
      ) ?? null,
    readProjects: projects,
    readThreadShell: () => null,
    readThreadShells: () => [],
    useProjects: projects,
    useQuietThreadShell: () => null,
  };
});
vi.mock("../threadRoutes", () => ({ resolveThreadRouteTarget: () => fake.route }));
vi.mock("../lib/engineProjectFileDefaults", () => ({
  readEngineProjectFile: () => fake.projectFile,
}));
vi.mock("../state/olderSettledShelf", () => ({ readUnloadedThreadCount: () => 0 }));
vi.mock(import("../state/server"), async (original) => ({
  ...(await original()),
  environmentServerConfigsAtom: "server-configs" as never,
}));
vi.mock(import("../state/presentation"), async (original) => ({
  ...(await original()),
  environmentSummaries: { connectedEnvironmentIdsAtom: "connected-environments" } as never,
}));
vi.mock("../hooks/useSettings", () => ({
  getClientSettings: () => ({ ...DEFAULT_CLIENT_SETTINGS }),
}));
vi.mock("../rpc/atomRegistry", async () => {
  const { DEFAULT_SERVER_SETTINGS } = await import("@nabla-engine/contracts");
  const configs = new Map([
    [
      "environment-local",
      {
        settings: { ...DEFAULT_SERVER_SETTINGS, defaultRuntimeMode: "full-access" },
        providers: [],
      },
    ],
  ]);
  return {
    appAtomRegistry: {
      get: (atom: unknown) => (atom === "connected-environments" ? fake.connected : configs),
    },
  };
});

const environmentId = EnvironmentId.make("environment-local");
const projectRef = scopeProjectRef(environmentId, ProjectId.make("project-repo"));
const logicalProjectKey = deriveLogicalProjectKeyFromSettings(
  fake.project as never,
  selectProjectGroupingSettings(DEFAULT_CLIENT_SETTINGS),
);
const draftId = DraftId.make("draft-reused");
const claude = { instanceId: ProviderInstanceId.make("claudeAgent"), model: "claude-opus-5-5" };
const codex = { instanceId: ProviderInstanceId.make("codex"), model: "gpt-5.6" };
const reviewer = {
  instanceId: NablaInstanceId.make("nabla-code_reviewer"),
  model: "claude-sonnet-5-5",
};

function fakeRouter(leaf: { readonly routeId?: string; readonly params: object } = { params: {} }) {
  const router = {
    state: { location: { href: "/" }, matches: [leaf] },
    navigate: vi.fn(async (request: { readonly params: { readonly draftId: string } }) => {
      router.state.location.href = `/draft/${request.params.draftId}`;
    }),
  };
  return router;
}

/** A project's draft, left with the selection and mode a pick gave it. */
function storeDraft(selection: typeof claude | typeof codex | typeof reviewer) {
  const drafts = useComposerDraftStore.getState();
  drafts.setLogicalProjectDraftThreadId(logicalProjectKey, projectRef, draftId, {
    threadId: ThreadId.make("thread-reused"),
    runtimeMode: "approval-required",
  });
  drafts.setModelSelection(draftId, selection, { explicit: true, replaceOptions: true });
  drafts.setRuntimeMode(draftId, "approval-required");
}

const composer = () => useComposerDraftStore.getState().getComposerDraft(draftId);

describe("New thread and a project's empty draft", () => {
  beforeEach(() => {
    fake.route = null;
    fake.elsewhere = [];
    fake.connected = [];
    fake.projectFile = Promise.resolve(null);
    useComposerDraftStore.setState({
      draftsByThreadKey: {},
      draftThreadsByThreadKey: {},
      logicalProjectDraftThreadKeyByLogicalProjectKey: {},
      stickyModelSelectionByProvider: {},
      stickyOptionsByModelByProvider: {},
      stickyActiveProvider: null,
    });
    useComposerDraftStore.getState().setStickyModelSelection(claude);
  });

  it.each([
    ["closed", false],
    ["open", true],
  ])("starts an empty draft left on an agent over as a fresh one (%s)", async (_, open) => {
    storeDraft(reviewer);
    if (open) fake.route = { kind: "draft", draftId };

    const opened = await createNewThreadHandler(fakeRouter() as unknown as AnyRouter)(projectRef);

    // upstream still reuses the draft, but it reads as a new one: the last basic pick, no agent's mode.
    expect(opened?.draftId).toBe(draftId);
    expect(composer()?.activeProvider).toBe(claude.instanceId);
    expect(composer()?.modelSelectionExplicit).toBeUndefined();
    expect(composer()?.runtimeMode).toBeNull();
    expect(useComposerDraftStore.getState().getDraftSession(draftId)?.runtimeMode).toBe(
      "full-access",
    );
  });

  it("starts over the open empty draft on an agent when the project's draft has text", async () => {
    storeDraft(reviewer);
    // The project's draft moved on to one with text while this one stayed open (the store keeps
    // an empty draft that a preview still shows).
    const withText = DraftId.make("draft-with-text");
    const state = useComposerDraftStore.getState();
    useComposerDraftStore.setState({
      draftThreadsByThreadKey: {
        ...state.draftThreadsByThreadKey,
        [withText]: {
          ...state.draftThreadsByThreadKey[draftId]!,
          threadId: ThreadId.make("thread-with-text"),
        },
      },
      draftsByThreadKey: {
        ...state.draftsByThreadKey,
        [withText]: { ...state.draftsByThreadKey[draftId]!, prompt: "Notes for later" },
      },
      logicalProjectDraftThreadKeyByLogicalProjectKey: { [logicalProjectKey]: withText },
    });
    fake.route = { kind: "draft", draftId };

    const opened = await createNewThreadHandler(fakeRouter() as unknown as AnyRouter)(projectRef);

    expect(opened?.draftId).toBe(draftId);
    expect(composer()?.activeProvider).toBe(claude.instanceId);
    expect(composer()?.runtimeMode).toBeNull();
    expect(useComposerDraftStore.getState().getDraftSession(draftId)?.runtimeMode).toBe(
      "full-access",
    );
  });

  it("keeps Nabla's reuse otherwise: an empty draft's basic pick and a draft with text's agent", async () => {
    storeDraft(codex);
    const reused = await createNewThreadHandler(fakeRouter() as unknown as AnyRouter)(projectRef);
    expect(reused?.draftId).toBe(draftId);
    expect(composer()?.activeProvider).toBe(codex.instanceId);
    expect(composer()?.modelSelectionExplicit).toBe(true);

    storeDraft(reviewer);
    useComposerDraftStore.getState().setPrompt(draftId, "Review the release notes");
    const fresh = await createNewThreadHandler(fakeRouter() as unknown as AnyRouter)(projectRef);
    expect(fresh?.draftId).not.toBe(draftId);
    expect(composer()?.activeProvider).toBe(reviewer.instanceId);
    expect(composer()?.runtimeMode).toBe("approval-required");
  });
});

describe("New thread for one computer (Nabla Connect)", () => {
  // The same repository on this PC and on a connected one: both share one logical project and draft.
  const remoteId = EnvironmentId.make("environment-remote");
  const identity = { canonicalKey: "github.com/acme/shared" };
  const sharedOnThisPc = {
    ...fake.project,
    id: "project-shared",
    workspaceRoot: "/work/shared",
    repositoryIdentity: identity,
  };
  const sharedOnRemote = {
    ...sharedOnThisPc,
    environmentId: "environment-remote",
    workspaceRoot: "/srv/shared",
  };
  const sharedKey = deriveLogicalProjectKeyFromSettings(
    sharedOnThisPc as never,
    selectProjectGroupingSettings(DEFAULT_CLIENT_SETTINGS),
  );
  const thisPcRef = scopeProjectRef(environmentId, ProjectId.make("project-shared"));
  const remoteRef = scopeProjectRef(remoteId, ProjectId.make("project-shared"));
  const sharedDraftId = DraftId.make("draft-shared");
  const session = (id: DraftId) => useComposerDraftStore.getState().getDraftSession(id);

  beforeEach(() => {
    fake.route = null;
    fake.elsewhere = [sharedOnThisPc, sharedOnRemote];
    fake.connected = [];
    fake.projectFile = Promise.resolve(null);
    setConnectSelection(null);
    useComposerDraftStore.setState({
      draftsByThreadKey: {},
      draftThreadsByThreadKey: {},
      logicalProjectDraftThreadKeyByLogicalProjectKey: {},
    });
    // The shared draft was left on this PC, where automatic routing had put it.
    useComposerDraftStore
      .getState()
      .setLogicalProjectDraftThreadId(sharedKey, thisPcRef, sharedDraftId, {
        threadId: ThreadId.make("thread-shared"),
        environmentSelection: "auto",
        loadBalancedEnvironmentId: environmentId,
      });
  });

  // The remote computer's own page, from which the sidebar, palette and keybinding start too.
  const onRemotePage = {
    routeId: NABLA_ENVIRONMENT_ROUTE_ID,
    params: { environmentId: "environment-remote" },
  };
  // Where the page goes once the computer has synced: its latest conversation.
  const onRemoteThread = () => {
    setConnectSelection(remoteId);
    const threadRef = { environmentId: "environment-remote", threadId: "thread-remote" };
    fake.route = { kind: "server", threadRef };
    return { routeId: "/_chat/$environmentId/$threadId", params: threadRef };
  };

  it.each([
    ["closed", false, { pinEnvironment: true }, () => undefined, remoteRef],
    ["open", true, { pinEnvironment: true }, () => undefined, remoteRef],
    ["started on that computer's page", false, undefined, () => onRemotePage, remoteRef],
    // A sidebar folder or palette row stands for every copy and passes this PC's.
    ["from a folder row on that computer's page", false, undefined, () => onRemotePage, thisPcRef],
    [
      "regression: after the page opened its latest conversation",
      false,
      undefined,
      onRemoteThread,
      remoteRef,
    ],
  ])(
    "moves the same-named project's empty draft to the computer asked for and pins it (%s)",
    async (_, open, options, where, requested) => {
      if (open) fake.route = { kind: "draft", draftId: sharedDraftId };

      const opened = await createNewThreadHandler(fakeRouter(where()) as unknown as AnyRouter)(
        requested,
        options,
      );

      expect(opened?.draftId).toBe(sharedDraftId);
      expect(session(sharedDraftId)).toMatchObject({
        environmentId: remoteId,
        environmentSelection: "manual",
        loadBalancedEnvironmentId: null,
      });
    },
  );

  it("pins the fresh draft it starts when the shared draft holds text", async () => {
    useComposerDraftStore.getState().setPrompt(sharedDraftId, "Notes for this PC");

    const opened = await createNewThreadHandler(fakeRouter() as unknown as AnyRouter)(remoteRef, {
      pinEnvironment: true,
    });

    expect(opened?.draftId).not.toBe(sharedDraftId);
    expect(session(opened!.draftId)).toMatchObject({
      environmentId: remoteId,
      environmentSelection: "manual",
      loadBalancedEnvironmentId: null,
    });
    expect(session(sharedDraftId)?.environmentId).toBe(environmentId);
  });

  // The computer Nabla opened stays picked, but the Chat now shows this PC's conversation.
  const onThisPcThread = () => {
    setConnectSelection(remoteId);
    const threadRef = { environmentId: "environment-local", threadId: "thread-here" };
    fake.route = { kind: "server", threadRef };
    return { routeId: "/_chat/$environmentId/$threadId", params: threadRef };
  };

  it.each([
    ["elsewhere", remoteRef, () => undefined],
    ["after another computer's conversation showed", thisPcRef, onThisPcThread],
  ])("leaves automatic routing as it was without the pin (%s)", async (_, ref, where) => {
    await createNewThreadHandler(fakeRouter(where()) as unknown as AnyRouter)(ref);

    expect(session(sharedDraftId)).toMatchObject({
      environmentId: ref.environmentId,
      environmentSelection: "auto",
    });
  });

  it("starts a project with no copy on that computer where it is, unpinned", async () => {
    const opened = await createNewThreadHandler(fakeRouter(onRemotePage) as unknown as AnyRouter)(
      projectRef,
    );

    expect(session(opened!.draftId)?.environmentId).toBe(environmentId);
    expect(session(opened!.draftId)?.environmentSelection).not.toBe("manual");
    expect(session(sharedDraftId)?.environmentSelection).toBe("auto");
  });

  it.each([
    // New thread on a branch, from a thread's menu: this PC's branch and worktree path.
    ["a branch there", { branch: "feature/login", worktreePath: "/work/shared-login" }],
    // An agent's draft, checked on this PC by Agent Hub.
    ["an agent checked there", { pinEnvironment: true }],
  ])(
    "regression: keeps a start tied to this PC there and pins it, after the remote conversation opened (%s)",
    async (_, options) => {
      const opened = await createNewThreadHandler(
        fakeRouter(onRemoteThread()) as unknown as AnyRouter,
      )(thisPcRef, options);

      expect(opened?.draftId).toBe(sharedDraftId);
      expect(session(sharedDraftId)).toMatchObject({
        environmentId,
        environmentSelection: "manual",
        loadBalancedEnvironmentId: null,
        ...("branch" in options ? options : {}),
      });
    },
  );

  it("regression: an Agent Hub draft opens nothing when that computer is opened again while it opens", async () => {
    // Chat shows that computer's page while the agent's draft reads this PC's project file.
    let readFile: (file: null) => void = () => undefined;
    fake.projectFile = new Promise((resolve) => (readFile = resolve));
    fake.connected = ["environment-local"];
    const router = fakeRouter(onRemotePage);
    const page = "/nabla/environment/environment-remote";
    router.state.location.href = page;
    const takeRequest = makeChatRequestOrder();
    const openComputer = makeNablaEnvironmentOpener({
      ready: () => true,
      watch: () => () => undefined,
      navigate: (request) => {
        router.state.location.href = `/nabla/environment/${request.environmentId}`;
      },
      takeRequest,
    });

    const opening = createNewThreadHandler(router as unknown as AnyRouter)(projectRef, {
      pinEnvironment: true,
      stillWanted: takeRequest(),
    });
    // Open in Chat for the same computer: a newer request at the address already shown.
    expect(await openComputer({ environmentId: remoteId, label: "Desk" })).toBe(true);
    readFile(null);

    expect(await opening).toBeNull();
    expect(router.navigate).not.toHaveBeenCalled();
    expect(router.state.location.href).toBe(page);
    expect(Object.keys(useComposerDraftStore.getState().draftThreadsByThreadKey)).toEqual([
      sharedDraftId,
    ]);
  });

  it("regression: starts No project in that computer's scratch project, and nowhere without one", async () => {
    using toast = vi.spyOn(toastManager, "add");
    // A sidebar folder groups every computer's scratch project and passes this PC's.
    const scratch = { ...fake.project, id: "project-scratch", isScratch: true };
    const scratchRef = scopeProjectRef(environmentId, ProjectId.make("project-scratch"));
    fake.elsewhere = [sharedOnThisPc, sharedOnRemote, scratch];
    const router = fakeRouter(onRemoteThread());

    expect(await createNewThreadHandler(router as unknown as AnyRouter)(scratchRef)).toBeNull();
    expect(router.navigate).not.toHaveBeenCalled();
    expect(Object.keys(useComposerDraftStore.getState().draftThreadsByThreadKey)).toEqual([
      sharedDraftId,
    ]);
    // It says why in one line, so the click does not look ignored.
    expect(toast).toHaveBeenCalledExactlyOnceWith({ type: "warning", title: NO_SCRATCH_ON_SCOPE });

    fake.elsewhere.push({
      ...scratch,
      id: "project-scratch-b",
      environmentId: "environment-remote",
    });
    const opened = await createNewThreadHandler(router as unknown as AnyRouter)(scratchRef);
    expect(session(opened!.draftId)).toMatchObject({
      environmentId: remoteId,
      projectId: "project-scratch-b",
      environmentSelection: "manual",
    });
    expect(toast).toHaveBeenCalledOnce();
  });
});

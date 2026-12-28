import type { EnvironmentConnectionPhase } from "@nabla-engine/client-runtime/connection";
import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { EnvironmentId, ProjectId } from "@nabla-engine/contracts";
import { describe, expect, it, vi } from "vite-plus/test";

import { makeChatRequestOrder } from "./chatRequestOrder";
import {
  chatCanShowPages,
  chatScopeCandidates,
  chatStartKey,
  decideEnvironmentOpen,
  makeEnvironmentThreadStarter,
  makeNablaEnvironmentOpener,
  nablaChatScope,
  nablaEnvironmentPage,
  NABLA_ENVIRONMENT_ROUTE_ID,
  type NablaEnvironmentProject,
  type NablaEnvironmentState,
  type NablaEnvironmentThread,
  readEnvironmentPageSearch,
  readEnvironmentRequestId,
  scopedNewThreadTarget,
} from "./openEnvironment.logic";

const thisPc = EnvironmentId.make("environment-this-pc");
const remotePc = EnvironmentId.make("environment-remote-pc");
const otherPc = EnvironmentId.make("environment-other-pc");

interface Project extends NablaEnvironmentProject {
  readonly title: string;
}

function thread(
  environmentId: EnvironmentId,
  id: string,
  updatedAt: string,
  extra: Partial<NablaEnvironmentThread> = {},
): NablaEnvironmentThread {
  return {
    environmentId,
    id,
    updatedAt,
    archivedAt: null,
    lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: id as never },
    ...extra,
  };
}

const project = (environmentId: EnvironmentId, id: string, title = id): Project => ({
  environmentId,
  id,
  title,
  archivedAt: null,
});

/** The computer listed, connected and synced; this PC (the primary) has its own threads and projects. */
function state(overrides: Partial<NablaEnvironmentState<Project>> = {}) {
  return {
    primaryKnown: true,
    thisComputer: false,
    catalogReady: true,
    listed: true,
    enabled: true,
    phase: "connected" as EnvironmentConnectionPhase | null,
    error: null,
    live: true,
    threads: [thread(thisPc, "thread-this-pc-newest", "2026-12-13T10:00:00.000Z")],
    projects: [project(thisPc, "project-this-pc")],
    ...overrides,
  } satisfies NablaEnvironmentState<Project>;
}

describe("decideEnvironmentOpen", () => {
  it("regression: opens the connected computer's latest conversation, never this PC's newer one", () => {
    const decision = decideEnvironmentOpen(
      remotePc,
      state({
        threads: [
          thread(thisPc, "thread-this-pc-newest", "2026-12-13T10:00:00.000Z"),
          thread(remotePc, "thread-remote-older", "2026-12-12T08:00:00.000Z"),
          thread(remotePc, "thread-remote-latest", "2026-12-13T09:00:00.000Z"),
        ],
      }),
      false,
    );
    expect(decision).toEqual({ kind: "thread", threadId: "thread-remote-latest" });
  });

  it("an id that is this computer's own opens nothing of it, however ready it is", () => {
    // A pairing mix-up named this PC: opening its latest chat would send the first message here.
    for (const timedOut of [false, true]) {
      expect(decideEnvironmentOpen(thisPc, state({ thisComputer: true }), timedOut)).toEqual({
        kind: "unavailable",
        reason: "this-computer",
        detail: null,
      });
    }
  });

  it("regression: until this computer's id is known nothing opens, and then it says Chat is starting", () => {
    // The id may turn out to be this computer's own; its latest chat would take the first message.
    const ready = state({
      threads: [thread(thisPc, "thread-this-pc", "2026-12-13T10:00:00.000Z")],
    });
    expect(decideEnvironmentOpen(thisPc, { ...ready, primaryKnown: false }, false)).toEqual({
      kind: "waiting",
    });
    expect(decideEnvironmentOpen(thisPc, { ...ready, primaryKnown: false }, true)).toEqual({
      kind: "unavailable",
      reason: "starting",
      detail: null,
    });
    expect(decideEnvironmentOpen(thisPc, { ...ready, thisComputer: true }, false)).toEqual({
      kind: "unavailable",
      reason: "this-computer",
      detail: null,
    });
  });

  it("PC A and PC B with same-named projects: only the asked-for computer's project is offered", () => {
    const decision = decideEnvironmentOpen(
      remotePc,
      state({
        threads: [thread(thisPc, "thread-repo-on-a", "2026-12-13T10:00:00.000Z")],
        projects: [
          project(thisPc, "project-repo", "repo"),
          project(remotePc, "project-repo", "repo"),
          project(otherPc, "project-repo", "repo"),
        ],
      }),
      false,
    );
    expect(decision).toEqual({
      kind: "projects",
      projects: [project(remotePc, "project-repo", "repo")],
    });
  });

  it("PC A without an agent and PC B with one: each computer opens only itself", () => {
    // A (this PC) has nothing to chat in; B has its own conversation.
    const onlyB = state({
      threads: [thread(remotePc, "thread-on-b", "2026-12-13T09:00:00.000Z")],
      projects: [project(remotePc, "project-on-b")],
    });
    expect(decideEnvironmentOpen(remotePc, onlyB, false)).toEqual({
      kind: "thread",
      threadId: "thread-on-b",
    });
    // Asked for A, the Chat says A has nothing rather than borrowing B's conversation.
    expect(decideEnvironmentOpen(thisPc, onlyB, false)).toEqual({ kind: "empty" });
  });

  it("the remote has no projects: says so instead of falling back to this PC's", () => {
    expect(decideEnvironmentOpen(remotePc, state(), false)).toEqual({ kind: "empty" });
    // Archived projects and the built-in scratch project do not count as projects to pick.
    const onlyHidden = state({
      projects: [
        { ...project(remotePc, "project-archived"), archivedAt: "2026-12-01T00:00:00.000Z" },
        { ...project(remotePc, "project-scratch"), isScratch: true },
      ],
    });
    expect(decideEnvironmentOpen(remotePc, onlyHidden, false)).toEqual({ kind: "empty" });
  });

  it("the RPC connection is delayed right after registration: waits, then opens that computer", () => {
    const remoteThread = [thread(remotePc, "thread-remote", "2026-12-13T09:00:00.000Z")];
    const steps: ReadonlyArray<Partial<NablaEnvironmentState<Project>>> = [
      { catalogReady: false, listed: false, phase: null, live: false },
      { listed: false, phase: null, live: false },
      { phase: "connecting", live: false },
      { phase: "reconnecting", error: "socket closed", live: false },
      { phase: "connected", live: false },
    ];
    for (const step of steps) {
      expect(
        decideEnvironmentOpen(remotePc, state({ ...step, threads: remoteThread }), false),
      ).toEqual({
        kind: "waiting",
      });
    }
    expect(decideEnvironmentOpen(remotePc, state({ threads: remoteThread }), false)).toEqual({
      kind: "thread",
      threadId: "thread-remote",
    });
  });

  it("a computer that never answers stops waiting with the reason, and still opens once it answers", () => {
    expect(decideEnvironmentOpen(remotePc, state({ listed: false, live: false }), true)).toEqual({
      kind: "unavailable",
      reason: "missing",
      detail: null,
    });
    expect(
      decideEnvironmentOpen(
        remotePc,
        state({ phase: "reconnecting", error: "relay timed out", live: false }),
        true,
      ),
    ).toEqual({ kind: "unavailable", reason: "timeout", detail: "relay timed out" });
    expect(
      decideEnvironmentOpen(remotePc, state({ projects: [project(remotePc, "p")] }), true),
    ).toEqual({
      kind: "projects",
      projects: [project(remotePc, "p")],
    });
  });

  it("the remote goes offline just before send: the Chat shows why and offers nothing to send to", () => {
    const remoteThread = [thread(remotePc, "thread-remote", "2026-12-13T09:00:00.000Z")];
    expect(
      decideEnvironmentOpen(remotePc, state({ phase: "offline", threads: remoteThread }), false),
    ).toEqual({ kind: "unavailable", reason: "offline", detail: null });
    expect(
      decideEnvironmentOpen(
        remotePc,
        state({ phase: "error", error: "connection refused", threads: remoteThread }),
        false,
      ),
    ).toEqual({ kind: "unavailable", reason: "failed", detail: "connection refused" });
    expect(
      decideEnvironmentOpen(
        remotePc,
        state({ phase: "unsupported", error: "update", live: false }),
        false,
      ),
    ).toEqual({ kind: "unavailable", reason: "unsupported", detail: "update" });
    expect(
      decideEnvironmentOpen(remotePc, state({ enabled: false, phase: "available" }), false),
    ).toEqual({
      kind: "unavailable",
      reason: "disabled",
      detail: null,
    });
  });

  it("opens the conversation Nabla named there instead of the latest one, once the computer is ready", () => {
    const threads = [
      thread(thisPc, "thread-asked", "2026-12-13T10:00:00.000Z"),
      thread(remotePc, "thread-asked", "2026-12-10T08:00:00.000Z"),
      thread(remotePc, "thread-remote-latest", "2026-12-13T09:00:00.000Z"),
    ];
    expect(decideEnvironmentOpen(remotePc, state({ threads }), false, "thread-asked")).toEqual({
      kind: "thread",
      threadId: "thread-asked",
    });
    // One it does not list yet, or no more, is asked for there too: never another conversation.
    expect(decideEnvironmentOpen(remotePc, state({ threads }), false, "thread-new")).toEqual({
      kind: "thread",
      threadId: "thread-new",
    });
    // It waits like any other request, and never opens a conversation of this computer.
    expect(
      decideEnvironmentOpen(remotePc, state({ threads, live: false }), false, "thread-asked"),
    ).toEqual({ kind: "waiting" });
    expect(
      decideEnvironmentOpen(remotePc, state({ phase: "offline" }), false, "thread-asked"),
    ).toEqual({ kind: "unavailable", reason: "offline", detail: null });
    expect(
      decideEnvironmentOpen(thisPc, state({ threads, thisComputer: true }), false, "thread-asked"),
    ).toEqual({ kind: "unavailable", reason: "this-computer", detail: null });
  });

  it("skips archived conversations, subagents and side chats when picking the latest one", () => {
    const decision = decideEnvironmentOpen(
      remotePc,
      state({
        threads: [
          thread(remotePc, "thread-listed", "2026-12-13T01:00:00.000Z"),
          thread(remotePc, "thread-archived", "2026-12-13T05:00:00.000Z", {
            archivedAt: "2026-12-13T06:00:00.000Z",
          }),
          thread(remotePc, "thread-subagent", "2026-12-13T05:00:00.000Z", {
            lineage: {
              parentThreadId: "thread-listed" as never,
              relationshipToParent: "subagent",
              rootThreadId: "thread-listed" as never,
            },
          }),
          thread(remotePc, "thread-side-chat", "2026-12-13T05:00:00.000Z", {
            lineage: {
              parentThreadId: "thread-listed" as never,
              relationshipToParent: "fork",
              rootThreadId: "thread-listed" as never,
              sideChat: true,
            },
          }),
        ],
      }),
      false,
    );
    expect(decision).toEqual({ kind: "thread", threadId: "thread-listed" });
  });
});

describe("makeEnvironmentThreadStarter", () => {
  it("keeps one starting interval from opening the scratch project through starting its thread", async () => {
    const changes: boolean[] = [];
    const scratch = { environmentId: remotePc, id: ProjectId.make("scratch") };
    let finishThread!: () => void;
    const thread = new Promise<void>((resolve) => {
      finishThread = resolve;
    });
    let threadStarted!: () => void;
    const startingThread = new Promise<void>((resolve) => {
      threadStarted = resolve;
    });
    const handleNewThread = vi.fn(() => {
      threadStarted();
      return thread;
    });
    const { startWithoutProject } = makeEnvironmentThreadStarter({
      environmentId: remotePc,
      openScratchProject: async () => scratch,
      isStillHere: () => true,
      handleNewThread,
      setStarting: (value) => changes.push(value),
    });

    const started = startWithoutProject();
    expect(changes).toEqual([true]);
    await startingThread;
    expect(handleNewThread).toHaveBeenCalledWith(scopeProjectRef(remotePc, scratch.id), {
      pinEnvironment: true,
    });
    expect(changes).not.toContain(false);
    finishThread();
    await started;
    expect(changes).toEqual([true, false]);
  });

  it("ignores another computer's project and releases the start on a thread error", async () => {
    const changes: boolean[] = [];
    const error = new Error("Thread failed");
    const { startIn } = makeEnvironmentThreadStarter({
      environmentId: remotePc,
      openScratchProject: async () => null,
      isStillHere: () => true,
      handleNewThread: async () => {
        throw error;
      },
      setStarting: (value) => changes.push(value),
    });

    const id = ProjectId.make("project");
    await startIn({ environmentId: otherPc, id });
    expect(changes).toEqual([]);
    await expect(startIn({ environmentId: remotePc, id })).rejects.toBe(error);
    expect(changes).toEqual([true, false]);
  });
});

describe("chatCanShowPages", () => {
  const signIn = [{ routeId: "__root__" }, { routeId: "/pair" }];
  const chat = [{ routeId: "__root__" }, { routeId: "/_chat" }, { routeId: "/_chat/" }];
  it.each([
    ["not on the sign-in page before sign-in", signIn, null, false],
    ["regression: on a chat page before this computer's id is known", chat, null, true],
    ["anywhere once signed in", signIn, thisPc, true],
  ])("%s", (_, matches, primary, expected) => {
    expect(chatCanShowPages({ matches, primary })).toBe(expected);
  });
});

describe("makeNablaEnvironmentOpener", () => {
  // Whether the Chat can show the computer's page, and the events that tell it may have changed.
  function gate(ready: boolean) {
    const listeners = new Set<() => void>();
    const deps = {
      ready: () => ready,
      watch: (listener: () => void) => {
        listeners.add(listener);
        return () => void listeners.delete(listener);
      },
      takeRequest: makeChatRequestOrder(),
    };
    const turn = (next: boolean, { tell = true } = {}) => {
      ready = next;
      if (tell) for (const listener of listeners) listener();
    };
    return { deps, turn, watching: () => listeners.size };
  }

  it("regression: a chat on screen gives way to the computer's page at once, not after sign-in settles", () => {
    const navigate = vi.fn();
    const open = makeNablaEnvironmentOpener({ ...gate(true).deps, navigate });

    void open({ environmentId: remotePc, label: "Studio PC" });

    expect(navigate).toHaveBeenCalledWith({ environmentId: remotePc, label: "Studio PC" });
  });

  it("waits on the sign-in page and opens once the Chat can, letting go of what it watched", async () => {
    const chat = gate(false);
    const navigate = vi.fn();
    const open = makeNablaEnvironmentOpener({ ...chat.deps, navigate });

    const opened = open({ environmentId: remotePc, label: null });
    chat.turn(false);
    expect(navigate).not.toHaveBeenCalled();
    chat.turn(true);

    await expect(opened).resolves.toBe(true);
    expect(navigate).toHaveBeenCalledWith({ environmentId: remotePc, label: null });
    expect(chat.watching()).toBe(0);
  });

  it("the user selects a different computer while a connection attempt is in progress: only the newest opens", async () => {
    const chat = gate(false);
    const navigate = vi.fn();
    const open = makeNablaEnvironmentOpener({ ...chat.deps, navigate });

    const first = open({ environmentId: remotePc, label: "Studio PC" });
    const second = open({ environmentId: otherPc, label: "Laptop" });
    chat.turn(true);

    await expect(first).resolves.toBe(false);
    await expect(second).resolves.toBe(true);
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(navigate).toHaveBeenCalledWith({ environmentId: otherPc, label: "Laptop" });
  });

  it("an older request whose wait ends later changes nothing", async () => {
    const chat = gate(false);
    const navigate = vi.fn();
    const open = makeNablaEnvironmentOpener({ ...chat.deps, navigate });

    const older = open({ environmentId: remotePc, label: null });
    chat.turn(true, { tell: false });
    await open({ environmentId: otherPc, label: null });
    chat.turn(true);

    await expect(older).resolves.toBe(false);
    expect(navigate.mock.calls).toEqual([[{ environmentId: otherPc, label: null }]]);
  });

  it("a newer request that moves the Chat, such as an agent from Agent Hub, replaces one waiting", async () => {
    const chat = gate(false);
    const navigate = vi.fn();
    const open = makeNablaEnvironmentOpener({ ...chat.deps, navigate });

    const opened = open({ environmentId: remotePc, label: null });
    chat.deps.takeRequest();
    chat.turn(true);

    await expect(opened).resolves.toBe(false);
    expect(navigate).not.toHaveBeenCalled();
  });

  it.each([
    ["a sign-in slower than the engine's load time", remotePc],
    ["an id the Chat cannot open, whose page then says so", null],
  ])("never drops a request: %s", async (_, environmentId) => {
    const chat = gate(false);
    const navigate = vi.fn();
    const open = makeNablaEnvironmentOpener({ ...chat.deps, navigate });
    const opened = open({ environmentId, label: null });
    chat.turn(true);
    await expect(opened).resolves.toBe(true);
    expect(navigate).toHaveBeenCalledWith({ environmentId, label: null });
  });
});

describe("readEnvironmentPageSearch", () => {
  const bell = String.fromCharCode(7);
  it.each<[string, Record<string, unknown>, { invalid?: true; thread?: string }]>([
    ["nothing asked", {}, {}],
    ["a conversation, trimmed", { thread: " thread-1 " }, { thread: "thread-1" }],
    ["the longest id", { thread: "t".repeat(512) }, { thread: "t".repeat(512) }],
    ["one too long", { thread: "t".repeat(513) }, {}],
    ["a control character", { thread: `thread${bell}` }, {}],
    ["no text", { thread: 7 }, {}],
    ["no computer, so no conversation either", { invalid: true, thread: "t" }, { invalid: true }],
    ["a refusal of another shape", { invalid: "true" }, {}],
  ])("%s", (_, raw, search) => {
    expect(readEnvironmentPageSearch(raw)).toEqual(search);
  });
});

describe("readEnvironmentRequestId", () => {
  const bell = String.fromCharCode(7);
  it.each<[string, unknown, string | null]>([
    ["an engine id", "environment-remote-pc", "environment-remote-pc"],
    ["padding, trimmed", "  environment-remote-pc ", "environment-remote-pc"],
    ["the longest id", "e".repeat(256), "e".repeat(256)],
    ["one too long", "e".repeat(257), null],
    ["a control character", `environment${bell}remote`, null],
    ["blank", "   ", null],
    ["not text", 42, null],
    ["nothing", undefined, null],
  ])("%s", (_, value, expected) => {
    expect(readEnvironmentRequestId(value)).toBe(expected);
  });
});

describe("nablaEnvironmentPage", () => {
  const page = (params: object, search?: object) => ({
    routeId: NABLA_ENVIRONMENT_ROUTE_ID,
    params,
    search,
  });
  it.each([
    ["the computer of the page", [page({ environmentId: remotePc })], { environmentId: remotePc }],
    [
      "none for a request it cannot open",
      [page({ environmentId: "x" }, { invalid: true })],
      { environmentId: null },
    ],
    [
      "none for an id that is not one",
      [page({ environmentId: "e".repeat(257) })],
      { environmentId: null },
    ],
    [
      "nothing on a conversation",
      [
        page({ environmentId: remotePc }),
        { routeId: "/_chat/$environmentId/$threadId", params: { environmentId: remotePc } },
      ],
      null,
    ],
    ["nothing without a route", [], null],
  ])("%s", (_, matches, expected) => {
    expect(nablaEnvironmentPage(matches)).toEqual(expected);
  });
});

describe("nablaChatScope", () => {
  const none = { page: null, selected: null, shown: null, primary: thisPc };
  it.each([
    [
      "the computer's page",
      { ...none, page: { environmentId: remotePc } },
      { environmentId: remotePc },
    ],
    [
      "a page for this computer's own id names none",
      { ...none, page: { environmentId: thisPc } },
      { environmentId: null },
    ],
    [
      "a page for a request it cannot open names none",
      { ...none, page: { environmentId: null } },
      { environmentId: null },
    ],
    [
      "regression: the computer's latest conversation the page moved on to",
      { ...none, selected: remotePc, shown: remotePc },
      { environmentId: remotePc },
    ],
    [
      "a route showing no conversation yet",
      { ...none, selected: remotePc },
      { environmentId: remotePc },
    ],
    [
      "another computer's conversation ends it",
      { ...none, selected: remotePc, shown: thisPc },
      null,
    ],
    ["nothing Nabla opened", { ...none, shown: remotePc }, null],
    ["this computer picked never scopes", { ...none, selected: thisPc, shown: thisPc }, null],
  ])("%s", (_, input, expected) => {
    expect(nablaChatScope(input)).toEqual(expected);
  });
});

describe("chatStartKey", () => {
  it("regression: changes with the computer Nabla opened even where the Chat stays", () => {
    const keys = [
      chatStartKey("/draft/a", null),
      chatStartKey("/draft/a", { environmentId: remotePc }),
      chatStartKey("/draft/a", { environmentId: null }),
      chatStartKey("/draft/b", null),
    ];
    expect(new Set(keys).size).toBe(keys.length);
    expect(chatStartKey("/draft/a", { environmentId: remotePc })).toBe(keys[1]);
  });
});

describe("chatScopeCandidates", () => {
  const projects = [project(thisPc, "project-a"), project(remotePc, "project-b")];
  const remoteKey = `${remotePc}:project-b`;
  const thisPcKey = `${thisPc}:project-a`;

  it("defaults to the scope's computer only, and to nothing where the scope names none", () => {
    expect(chatScopeCandidates(projects, null, thisPcKey)).toEqual({
      projects,
      lastUsedProjectKey: thisPcKey,
    });
    expect(chatScopeCandidates(projects, { environmentId: remotePc }, thisPcKey)).toEqual({
      projects: [project(remotePc, "project-b")],
      lastUsedProjectKey: null,
    });
    expect(chatScopeCandidates(projects, { environmentId: remotePc }, remoteKey)).toEqual({
      projects: [project(remotePc, "project-b")],
      lastUsedProjectKey: remoteKey,
    });
    expect(chatScopeCandidates(projects, { environmentId: null }, thisPcKey)).toEqual({
      projects: [],
      lastUsedProjectKey: null,
    });
  });
});

describe("scopedNewThreadTarget", () => {
  // `repo` is one repository with a copy on each computer; `notes` lives on this PC only; each
  // computer's scratch project (No project) is its own, as its key says.
  const copy = (
    environmentId: EnvironmentId,
    id: string,
    extra: { readonly archivedAt?: string; readonly isScratch?: true } = {},
  ) => ({
    environmentId,
    id: ProjectId.make(id),
    archivedAt: null as string | null,
    repository: id.startsWith("repo") ? "repo" : id,
    ...extra,
  });
  const scratchA = copy(thisPc, "scratch-a", { isScratch: true });
  const scratchB = copy(remotePc, "scratch-b", { isScratch: true });
  const projects = [
    copy(thisPc, "repo-a"),
    copy(remotePc, "repo-b"),
    copy(thisPc, "notes"),
    scratchA,
    scratchB,
  ];
  const target = (
    requested: string,
    environmentId: EnvironmentId,
    scope: { environmentId: EnvironmentId | null } | null,
    list = projects,
    keepEnvironment = false,
  ) =>
    scopedNewThreadTarget({
      requested: scopeProjectRef(environmentId, ProjectId.make(requested)),
      scope,
      projects: list,
      logicalKey: (project) => project.repository,
      keepEnvironment,
    });
  const remote = { environmentId: remotePc };

  it.each([
    [
      "the scope's own project, pinned",
      target("repo-b", remotePc, remote),
      "repo-b",
      remotePc,
      true,
    ],
    [
      "regression: another computer's copy, as a sidebar folder passes it",
      target("repo-a", thisPc, remote),
      "repo-b",
      remotePc,
      true,
    ],
    [
      "a project with no copy there, as asked",
      target("notes", thisPc, remote),
      "notes",
      thisPc,
      false,
    ],
    [
      "an archived copy does not count",
      target("repo-a", thisPc, remote, [
        copy(thisPc, "repo-a"),
        copy(remotePc, "repo-b", { archivedAt: "2026-12-01T00:00:00.000Z" }),
      ]),
      "repo-a",
      thisPc,
      false,
    ],
    ["no scope, as asked", target("repo-a", thisPc, null), "repo-a", thisPc, false],
    [
      "a scope that names none, as asked",
      target("repo-a", thisPc, { environmentId: null }),
      "repo-a",
      thisPc,
      false,
    ],
    [
      "regression: No project from a sidebar folder, whose row passes this PC's, starts on that computer's",
      target("scratch-a", thisPc, remote),
      "scratch-b",
      remotePc,
      true,
    ],
    [
      "regression: an agent draft checked on this PC, or a branch there, stays there pinned",
      target("repo-a", thisPc, remote, projects, true),
      "repo-a",
      thisPc,
      true,
    ],
  ])("%s", (_, result, projectId, environmentId, pinned) => {
    expect(result).toEqual({
      projectRef: scopeProjectRef(environmentId, ProjectId.make(projectId)),
      pinned,
    });
  });

  it("regression: No project starts nowhere when that computer has no scratch project", () => {
    const withoutB = projects.filter((project) => project !== scratchB);
    expect(target("scratch-a", thisPc, remote, withoutB)).toBeNull();
    expect(
      target("scratch-a", thisPc, remote, [
        ...withoutB,
        copy(remotePc, "scratch-b", { archivedAt: "2026-12-01T00:00:00.000Z", isScratch: true }),
      ]),
    ).toBeNull();
    // Without a scope No project is this PC's, as asked.
    expect(target("scratch-a", thisPc, null, withoutB)).toEqual({
      projectRef: scopeProjectRef(thisPc, ProjectId.make("scratch-a")),
      pinned: false,
    });
  });
});

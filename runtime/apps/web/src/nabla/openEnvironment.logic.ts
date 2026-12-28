import type { EnvironmentConnectionPhase } from "@nabla-engine/client-runtime/connection";
import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import {
  type EnvironmentId,
  isListedThreadLineage,
  type OrchestrationV2AppThreadLineage,
  type ProjectId,
  type ScopedProjectRef,
} from "@nabla-engine/contracts";

import { engineProjectCandidates } from "./openAgent.logic";

/**
 * How long the computer Nabla asks for may take to answer: Nabla Connect's pairing can take 15 s
 * before the environment is listed, and its first connection and sync come after that.
 */
export const ENVIRONMENT_OPEN_WAIT_MS = 45_000;

export const NABLA_ENVIRONMENT_ROUTE_ID = "/_chat/nabla/environment/$environmentId";

// The same bounds Nabla Connect's pair request takes (`readConnectPairRequest`).
export const MAX_ENVIRONMENT_ID_LENGTH = 256;
const CONTROL_CHARACTER = /[\u0000-\u001f\u007f]/u;

/** The computer a request names, or null when it names none the Chat can open (interface 6). */
export function readEnvironmentRequestId(value: unknown): EnvironmentId | null {
  if (typeof value !== "string") return null;
  const id = value.trim();
  return id.length > 0 && id.length <= MAX_ENVIRONMENT_ID_LENGTH && !CONTROL_CHARACTER.test(id)
    ? (id as EnvironmentId)
    : null;
}

// The same bound the handle's `openThread` takes.
const MAX_THREAD_ID_LENGTH = 512;

/** The conversation a request names on its computer, or null for that computer's latest. */
export function readEnvironmentThreadId(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const id = value.trim();
  return id.length > 0 && id.length <= MAX_THREAD_ID_LENGTH && !CONTROL_CHARACTER.test(id)
    ? id
    : null;
}

/**
 * The page's search: `invalid` when Nabla asked for a computer with an id the Chat cannot open, so
 * the page says so, and `thread` for the conversation it asked for on that computer.
 */
export function readEnvironmentPageSearch(raw: Record<string, unknown>): {
  readonly invalid?: true;
  readonly thread?: string;
} {
  if (raw.invalid === true) return { invalid: true };
  const thread = readEnvironmentThreadId(raw.thread);
  return thread === null ? {} : { thread };
}

interface RouteMatchLike {
  readonly routeId: string;
  readonly params: object;
  readonly search?: unknown;
}

/**
 * The computer's page (`/nabla/environment/$environmentId`) when the Chat shows one; a null
 * `environmentId` is the page for a request that named no computer it can open.
 */
export function nablaEnvironmentPage(
  matches: ReadonlyArray<RouteMatchLike>,
): { readonly environmentId: EnvironmentId | null } | null {
  const leaf = matches.at(-1);
  if (leaf?.routeId !== NABLA_ENVIRONMENT_ROUTE_ID) return null;
  if ((leaf.search as { readonly invalid?: unknown } | undefined)?.invalid === true) {
    return { environmentId: null };
  }
  return {
    environmentId: readEnvironmentRequestId(
      (leaf.params as { readonly environmentId?: unknown }).environmentId,
    ),
  };
}

/**
 * Where a new chat starts after Nabla opened a computer: on `environmentId`, or nowhere by default
 * when it is null (a request naming no computer, or this computer's own id). Null means anywhere.
 */
export type NablaChatScope = { readonly environmentId: EnvironmentId | null } | null;

/**
 * The computer's page sets the scope. The computer Connect picked (`selected`) keeps it after the
 * Chat moves to one of its conversations or drafts (`shown`), until another computer's shows.
 */
export function nablaChatScope(input: {
  readonly page: { readonly environmentId: EnvironmentId | null } | null;
  readonly selected: EnvironmentId | null;
  readonly shown: EnvironmentId | null;
  readonly primary: EnvironmentId | null;
}): NablaChatScope {
  const { page, selected, shown, primary } = input;
  if (page !== null) {
    return { environmentId: page.environmentId === primary ? null : page.environmentId };
  }
  if (selected === null || selected === primary) return null;
  return shown === null || shown === selected ? { environmentId: selected } : null;
}

/** Where the Chat is and where a new chat starts: a start that waited is dropped once it changes. */
export function chatStartKey(href: string, scope: NablaChatScope): string {
  return `${href} ${scope === null ? "*" : (scope.environmentId ?? "-")}`;
}

/** The projects New thread may default to under `scope`, and the last used one if among them. */
export function chatScopeCandidates<Project extends { readonly environmentId: EnvironmentId }>(
  projects: ReadonlyArray<Project>,
  scope: NablaChatScope,
  lastUsedProjectKey: string | null,
): { readonly projects: ReadonlyArray<Project>; readonly lastUsedProjectKey: string | null } {
  if (scope === null) return { projects, lastUsedProjectKey };
  return scope.environmentId === null
    ? { projects: [], lastUsedProjectKey: null }
    : engineProjectCandidates(projects, scope.environmentId, lastUsedProjectKey);
}

/** What New thread says when it starts nowhere: "No project" on a computer with none of its own. */
export const NO_SCRATCH_ON_SCOPE =
  "That computer has no chats without a project. Pick one of its projects.";

/**
 * Where New thread in `requested` starts under `scope`: pinned on the scope's computer, in its copy
 * when a folder or palette row passed another's. "No project" means the scope's scratch project or
 * nothing (null). A project with no copy starts as asked, unpinned; with `keepEnvironment`, pinned.
 */
export function scopedNewThreadTarget<
  Project extends {
    readonly environmentId: EnvironmentId;
    readonly id: ProjectId;
    readonly archivedAt?: string | null | undefined;
    readonly isScratch?: true | undefined;
  },
>(input: {
  readonly requested: ScopedProjectRef;
  readonly scope: NablaChatScope;
  readonly projects: ReadonlyArray<Project>;
  readonly logicalKey: (project: Project) => string;
  /** The caller checked this computer itself, such as an agent's, or asked for a branch there. */
  readonly keepEnvironment?: boolean;
}): { readonly projectRef: ScopedProjectRef; readonly pinned: boolean } | null {
  const { requested, projects, logicalKey } = input;
  const environmentId = input.scope?.environmentId ?? null;
  if (environmentId === null) return { projectRef: requested, pinned: false };
  if (requested.environmentId === environmentId || input.keepEnvironment === true) {
    return { projectRef: requested, pinned: true };
  }
  const asked = projects.find(
    (project) =>
      project.environmentId === requested.environmentId && project.id === requested.projectId,
  );
  if (asked?.isScratch === true) {
    const scratch = projects.find(
      (project) =>
        project.environmentId === environmentId &&
        project.archivedAt == null &&
        project.isScratch === true,
    );
    return scratch === undefined
      ? null
      : { projectRef: scopeProjectRef(environmentId, scratch.id), pinned: true };
  }
  const key = asked === undefined ? null : logicalKey(asked);
  const copy =
    key === null
      ? undefined
      : projects.find(
          (project) =>
            project.environmentId === environmentId &&
            project.archivedAt == null &&
            logicalKey(project) === key,
        );
  return copy === undefined
    ? { projectRef: requested, pinned: false }
    : { projectRef: scopeProjectRef(environmentId, copy.id), pinned: true };
}

export interface NablaEnvironmentThread {
  readonly environmentId: EnvironmentId;
  readonly id: string;
  readonly updatedAt: string;
  readonly archivedAt: string | null;
  readonly lineage: OrchestrationV2AppThreadLineage;
}

export interface NablaEnvironmentProject {
  readonly environmentId: EnvironmentId;
  readonly id: string;
  readonly archivedAt?: string | null | undefined;
  readonly isScratch?: true;
}

/** What this client knows now about the computer Nabla asked the Chat to show. */
export interface NablaEnvironmentState<Project extends NablaEnvironmentProject> {
  /** This computer's own id is known, so `thisComputer` can be told; until then nothing opens. */
  readonly primaryKnown: boolean;
  /** The id is this computer's own: a pairing mix-up, not a remote computer to open. */
  readonly thisComputer: boolean;
  /** The environment list has loaded. */
  readonly catalogReady: boolean;
  /** The list holds the computer: a pairing that just finished may still be registering it. */
  readonly listed: boolean;
  /** This client connects to it; one turned off never answers however long the Chat waits. */
  readonly enabled: boolean;
  readonly phase: EnvironmentConnectionPhase | null;
  readonly error: string | null;
  /** Its threads and projects reflect the server now, not a cache or a sync in flight. */
  readonly live: boolean;
  readonly threads: ReadonlyArray<NablaEnvironmentThread>;
  readonly projects: ReadonlyArray<Project>;
}

export type NablaEnvironmentUnavailable =
  | "starting"
  | "this-computer"
  | "missing"
  | "disabled"
  | "offline"
  | "failed"
  | "unsupported"
  | "timeout";

type NablaEnvironmentOpen<Project> =
  | { readonly kind: "waiting" }
  | { readonly kind: "thread"; readonly threadId: string }
  | { readonly kind: "projects"; readonly projects: ReadonlyArray<Project> }
  | { readonly kind: "empty" }
  | {
      readonly kind: "unavailable";
      readonly reason: NablaEnvironmentUnavailable;
      readonly detail: string | null;
    };

const time = (value: string) => {
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? 0 : parsed;
};

/** The computer's latest conversation the sidebar lists; another computer's never counts. */
function mostRecentEnvironmentThread(
  environmentId: EnvironmentId,
  threads: ReadonlyArray<NablaEnvironmentThread>,
): NablaEnvironmentThread | null {
  let latest: NablaEnvironmentThread | null = null;
  for (const thread of threads) {
    if (
      thread.environmentId !== environmentId ||
      thread.archivedAt !== null ||
      !isListedThreadLineage(thread.lineage)
    ) {
      continue;
    }
    if (latest === null || time(thread.updatedAt) > time(latest.updatedAt)) latest = thread;
  }
  return latest;
}

/** The computer's own projects a new chat can start in; the built-in scratch one is offered apart. */
function environmentProjects<Project extends NablaEnvironmentProject>(
  environmentId: EnvironmentId,
  projects: ReadonlyArray<Project>,
): ReadonlyArray<Project> {
  return projects.filter(
    (project) =>
      project.environmentId === environmentId &&
      project.archivedAt == null &&
      project.isScratch !== true,
  );
}

/**
 * What the Chat shows for the computer Nabla asked for: the conversation it named, else its latest
 * one, else its projects, else that it has none. Until that computer has synced it waits with no
 * composer, then (`timedOut`) says why. It never answers with another one, this one included.
 */
export function decideEnvironmentOpen<Project extends NablaEnvironmentProject>(
  environmentId: EnvironmentId,
  state: NablaEnvironmentState<Project>,
  timedOut: boolean,
  requestedThreadId: string | null = null,
): NablaEnvironmentOpen<Project> {
  const wait = (reason: NablaEnvironmentUnavailable): NablaEnvironmentOpen<Project> =>
    timedOut ? { kind: "unavailable", reason, detail: state.error } : { kind: "waiting" };
  if (state.thisComputer) return { kind: "unavailable", reason: "this-computer", detail: null };
  if (!state.primaryKnown) return wait("starting");
  if (!state.catalogReady) return wait("timeout");
  if (!state.listed) return wait("missing");
  if (!state.enabled) return { kind: "unavailable", reason: "disabled", detail: null };
  switch (state.phase) {
    case "offline":
      return { kind: "unavailable", reason: "offline", detail: state.error };
    case "error":
      return { kind: "unavailable", reason: "failed", detail: state.error };
    case "unsupported":
      return { kind: "unavailable", reason: "unsupported", detail: state.error };
    case "connected":
      break;
    default:
      return wait("timeout");
  }
  if (!state.live) return wait("timeout");
  // One that computer no longer has shows as missing there, never as another conversation.
  if (requestedThreadId !== null) return { kind: "thread", threadId: requestedThreadId };
  const thread = mostRecentEnvironmentThread(environmentId, state.threads);
  if (thread !== null) return { kind: "thread", threadId: thread.id };
  const projects = environmentProjects(environmentId, state.projects);
  return projects.length > 0 ? { kind: "projects", projects } : { kind: "empty" };
}

type StartProject = { readonly environmentId: EnvironmentId; readonly id: ProjectId };

export function makeEnvironmentThreadStarter(input: {
  readonly environmentId: EnvironmentId;
  readonly openScratchProject: (environmentId: EnvironmentId) => Promise<StartProject | null>;
  readonly isStillHere: () => boolean;
  readonly handleNewThread: (
    project: ScopedProjectRef,
    options: { readonly pinEnvironment: true },
  ) => Promise<unknown>;
  readonly setStarting: (starting: boolean) => void;
}) {
  const { environmentId, handleNewThread, openScratchProject, isStillHere, setStarting } = input;
  const runStart = (start: () => Promise<void>) => {
    setStarting(true);
    return start().finally(() => setStarting(false));
  };
  // 같은 이름의 다른 컴퓨터 프로젝트로 초안이 이동하지 않도록 고정한다.
  const startPinnedThread = async (project: StartProject) => {
    await handleNewThread(scopeProjectRef(environmentId, project.id), { pinEnvironment: true });
  };
  return {
    async startIn(project: StartProject) {
      if (project.environmentId !== environmentId) return;
      await runStart(() => startPinnedThread(project));
    },
    startWithoutProject: () =>
      runStart(async () => {
        const scratch = await openScratchProject(environmentId);
        if (scratch?.environmentId === environmentId && isStillHere()) {
          await startPinnedThread(scratch);
        }
      }),
  };
}

export interface NablaEnvironmentRequest {
  /** Null when the request named no computer the Chat can open; its page then says so. */
  readonly environmentId: EnvironmentId | null;
  readonly label: string | null;
  /** A conversation on that computer to open instead of its latest. */
  readonly threadId?: string;
}

const CHAT_ROUTE_ID = "/_chat";

/**
 * The Chat can show a computer's page now: it shows one of its own pages already, or it has signed
 * in (this computer's id is known). Sooner, the page would land on sign-in and the request be lost.
 */
export function chatCanShowPages(input: {
  readonly matches: ReadonlyArray<{ readonly routeId: string }>;
  readonly primary: EnvironmentId | null;
}): boolean {
  return input.primary !== null || input.matches.some((match) => match.routeId === CHAT_ROUTE_ID);
}

interface NablaEnvironmentOpenerDeps {
  /** Whether the Chat can show the computer's page now (`chatCanShowPages`). */
  readonly ready: () => boolean;
  /** Calls `listener` whenever `ready` may have changed; returns its disposer. */
  readonly watch: (listener: () => void) => () => void;
  readonly navigate: (request: NablaEnvironmentRequest) => void;
  /** Takes this request's turn in the Chat's one order (`takeChatRequest`): is it still newest? */
  readonly takeRequest: () => () => boolean;
}

/**
 * Shows the computer Nabla names (interface 6, the handle's `openEnvironment`): at once when the
 * Chat can, so the chat it showed cannot take another message, else as soon as it can. Only the
 * newest request that moves the Chat acts: a newer pick, or a newer agent, replaces one waiting.
 */
export function makeNablaEnvironmentOpener(deps: NablaEnvironmentOpenerDeps) {
  const whenReady = () =>
    new Promise<void>((resolve) => {
      let done = false;
      let stop: (() => void) | undefined;
      const check = () => {
        if (done || !deps.ready()) return;
        done = true;
        stop?.();
        resolve();
      };
      stop = deps.watch(check);
      if (done) stop();
      else check();
    });
  return async (request: NablaEnvironmentRequest): Promise<boolean> => {
    const current = deps.takeRequest();
    if (!deps.ready()) await whenReady();
    if (!current()) return false;
    deps.navigate(request);
    return true;
  };
}

import { runAtomCommand } from "@nabla-engine/client-runtime/state/runtime";
import type { EnvironmentId } from "@nabla-engine/contracts";
import type { CapabilityHost } from "@nabla-engine/shared/nablaCapabilityActions";
import { createMemoryHistory } from "@tanstack/react-router";
import * as Option from "effect/Option";
import { Atom } from "effect/reactivity";

import { startNativeAppServices } from "../nativeAppInit";
import { environmentCatalog } from "../../connection/catalog";
import { allowPrimaryConnection, allowPrimaryDiscovery } from "../../connection/platform";
import { readPrimaryEnvironmentTarget } from "../../environments/primary";
import { setNablaShellAppearance } from "../../hooks/useTheme";
import { whenLocaleReady } from "../../i18n/runtime";
import { setRuntimeEndpointBasePath } from "../../lib/basePath";
import { dispatchSnapShotComposerFocus } from "../../lib/desktopSnapShot";
import { configureClientTracing } from "../../observability/clientTracing";
import type { AppRouter } from "../../router";
import { appAtomRegistry, subscribeAtomChanges } from "../../rpc/atomRegistry";
import { readPrimaryEnvironmentId } from "../../state/environments";
import { primaryEnvironmentIdAtom } from "../../state/primaryEnvironment";
import { serverEnvironment } from "../../state/server";
import {
  allEnvironmentShellsBootstrappedAtom,
  environmentShell,
  liveShellEnvironmentIdsAtom,
} from "../../state/shell";
import { environmentThreadShells } from "../../state/threads";
import { createBuilderActions } from "../builder/capabilityActions";
import { capabilityThreadOpen } from "../builder/capabilityScope";
import { requestHush } from "../dictation";
import {
  isNablaBotChatSessionId,
  readNablaBotChatsPayload,
  setNablaBotChats,
} from "../nablaBotChats";
import { followNablaChannels } from "../nablaChannels";
import { setNablaEmbedded } from "../nablaEmbedded";
import { readNablaOrgMessagesPayload, setNablaOrgMessages } from "../nablaOrgMessages";
import { readNablaOrgsPayload, setNablaOrgs } from "../nablaOrgs";
import { openNablaProject } from "../nablaProjectAdd";
import { createNablaProjectCreatedHandler } from "../nablaProjectCreated";
import { followNablaProjectNames } from "../nablaProjectNames";
import { setNablaProjects } from "../nablaProjects";
import { setNablaProjectSources } from "../nablaProjectSources";
import {
  isNablaView,
  type NablaView,
  nablaViewRowsShown,
  reportShownView,
  setNablaViews,
} from "../nablaViews";
import { createNablaAgentOpener } from "../openAgent";
import {
  createNablaBuildDraftOpener,
  createNablaPromptDraftOpener,
  type NablaBuildDraftOptions,
  type NablaBuildDraftResult,
  readNablaBuildAgentDraft,
  readNablaPromptDraft,
} from "../openBuildDraft";
import { createNablaEnvironmentOpener } from "../openEnvironment";
import { readEnvironmentRequestId, readEnvironmentThreadId } from "../openEnvironment.logic";
import { createNablaThreadOpener } from "../openThread";
import { createNablaViewOpener } from "../openView";
import { createQuickChatStarter } from "../quickChat";
import { requestTalk } from "../quickWindow";
import type { ConnectPairingNeed, NablaConnectResult } from "./connect";
import { setChatRouter } from "./chatRouter";
import { fetchEmbedCredential, type NablaHost, type NablaHostSource, setNablaHost } from "./host";
import { runtimeMayTakeFocus } from "./mode";
import { readRememberedPrimary } from "./rememberedPrimary";
import { hasUnsentMessage, type NablaShownChat, shownChatSource } from "./shownChat";
import { markChatStoodAfterPaint } from "../idlePrefetch";
import { createNativeSignIn, watchPrimaryConnection } from "./signIn";
import {
  readNablaProjectCreated,
  readNablaProjects,
  readNablaProjectSourcesState,
  readNablaViewsBadges,
} from "./payloads";
import { waitingThreadsSource } from "./waiting";

/** Nabla's runtime path on its own server (D685 Milestone 2): the one server this app talks to. */
const RUNTIME_ENDPOINT_BASE = "/api/runtime";
// Far above any id Nabla gives an agent or the thread API names (interface 6, 6a).
const MAX_AGENT_ID_LENGTH = 256;
const MAX_THREAD_ID_LENGTH = 512;
// The same bound Nabla Connect's pair request takes (`readConnectPairRequest`).
const MAX_ENVIRONMENT_LABEL_LENGTH = 256;
/** How long this browser's own storage may take to hand over the threads it keeps. */
const REMEMBERED_CHAT_WAIT_MS = 1_000;

/** The runtime Nabla started in its page: one session and one connection for every view. */
export interface NativeRuntimeHandle {
  /** The chat's router; each framed view makes its own over the same state. */
  readonly router: AppRouter;
  /**
   * Loads the chat from the threads and settings this browser keeps, while the engine still starts
   * (D783). False when it keeps too few to draw the chat. `ready` signs in either way.
   */
  readonly early: () => Promise<boolean>;
  /** Signs in and loads the chat once; after a failure the next call tries again. */
  readonly ready: () => Promise<void>;
  /** Forgets the session and signs in again (Retry): one attempt that every caller shares. */
  readonly reconnect: () => Promise<void>;
  /** Opens an agent of this computer, or of the connected one `environmentId` names (D886). */
  readonly openAgent: (agentId: string, options?: { readonly environmentId?: string }) => void;
  readonly capabilityActions: (
    scope: Pick<CapabilityHost, "canWrite" | "exposed" | "saveStudio"> & {
      readonly environmentId: string;
      readonly threadId: string;
    },
  ) => ReturnType<typeof createBuilderActions> | null;
  readonly openBuildAgent: (
    draft: unknown,
    options?: NablaBuildDraftOptions,
  ) => Promise<NablaBuildDraftResult>;
  readonly openPromptDraft: (
    draft: unknown,
    options?: NablaBuildDraftOptions,
  ) => Promise<NablaBuildDraftResult>;
  readonly openThread: (threadId: string) => void;
  readonly openBotChat: (sessionId: string) => void;
  readonly openView: (view: NablaView) => void;
  /**
   * Shows a computer's own conversations or projects; never another computer's (D684). `threadId`
   * is a conversation there to open instead of its latest (D885).
   */
  readonly openEnvironment: (
    environmentId: string,
    options?: { readonly label?: string; readonly threadId?: string },
  ) => void;
  readonly projectCreated: (created: unknown) => void;
  /** Opens a new draft in one of this computer's projects, adding its folder when the engine has none. */
  readonly openProject: (project: unknown) => void;
  readonly connectPair: (request: unknown) => Promise<NablaConnectResult>;
  readonly connectUnpair: (request: unknown) => Promise<NablaConnectResult>;
  /** What pairing with this connected computer would do for Chat now. */
  readonly pairingNeed: (environmentId: string, proxyOrigin: string) => Promise<ConnectPairingNeed>;
  /** The threads whose question or approval the user can answer in the chat now. */
  readonly waitingThreads: NablaHostSource<ReadonlyArray<string>>;
  /** Whether the sidebar shows the Inbox and Tasks rows with their marks now. */
  readonly viewRowsShown: NablaHostSource<boolean>;
  /** The conversation on screen; null for one nobody has sent yet. */
  readonly shownChat: NablaHostSource<NablaShownChat | null>;
  /** Whether the message on screen holds words or files nobody has sent yet. */
  readonly hasUnsent: () => boolean;
  /** The quick window (D841): an empty conversation without a project. */
  readonly newChat: () => void;
  /** The quick window: puts the caret in the message. */
  readonly focusComposer: () => void;
  /** The quick window: listens to the person, or sends what it has heard; false when it cannot. */
  readonly talk: () => boolean;
  /** The quick window: stops listening and drops what it heard. */
  readonly hush: () => void;
}

let handle: NativeRuntimeHandle | null = null;

/** The runtime this page started, or null before Nabla starts it. */
export function readNativeRuntime(): NativeRuntimeHandle | null {
  return handle;
}

function follow<T>(source: NablaHostSource<T>, apply: (value: T) => void): void {
  apply(source.current());
  source.subscribe(() => apply(source.current()));
}

function retryPrimaryConnection(): void {
  const environmentId = readPrimaryEnvironmentId();
  if (environmentId === null) return;
  void runAtomCommand(appAtomRegistry, environmentCatalog.retryNow, environmentId, {
    reportFailure: false,
  });
}

// Enough to draw the chat with its composer: a project for the new draft and the server's settings.
const rememberedChatAtom = Atom.make((get) => {
  const environmentId = get(primaryEnvironmentIdAtom);
  if (environmentId === null) return false;
  const { snapshot } = get(environmentShell.stateValueAtom(environmentId));
  return (
    Option.isSome(snapshot) &&
    snapshot.value.projects.some((project) => project.archivedAt == null) &&
    get(serverEnvironment.configValueAtom(environmentId)) !== null
  );
}).pipe(Atom.withLabel("nabla:remembered-chat"));

function rememberedChat(): Promise<boolean> {
  const primary = readPrimaryEnvironmentTarget();
  if (primary === null || readRememberedPrimary(primary.target) === null) {
    return Promise.resolve(false);
  }
  return new Promise((resolve) => {
    const settle = (remembered: boolean) => {
      clearTimeout(timer);
      stop();
      resolve(remembered);
    };
    const timer = setTimeout(() => settle(false), REMEMBERED_CHAT_WAIT_MS);
    const stop = appAtomRegistry.subscribe(rememberedChatAtom, (remembered) => {
      if (remembered) settle(true);
    });
    if (appAtomRegistry.get(rememberedChatAtom)) settle(true);
  });
}

/** The engine under this page, or the one this browser last reached here while it still starts. */
function reachedEngineId(): string | null {
  const primary = readPrimaryEnvironmentTarget();
  return (
    readPrimaryEnvironmentId() ??
    (primary && readRememberedPrimary(primary.target)?.environmentId) ??
    null
  );
}

function boundedId(value: unknown, max: number): string | null {
  const id = typeof value === "string" ? value.trim() : "";
  return id.length > 0 && id.length <= max ? id : null;
}

/** Starts the runtime once per page and returns its handle; later calls return the same one. */
export function startNativeRuntime(host: NablaHost): NativeRuntimeHandle {
  if (handle !== null) return handle;
  setRuntimeEndpointBasePath(RUNTIME_ENDPOINT_BASE);
  setNablaHost(host);
  setNablaEmbedded(true);
  follow(host.theme, (theme) => void setNablaShellAppearance(theme));
  follow(host.badges, (value) => setNablaViews(readNablaViewsBadges(value)));
  follow(host.projectSources, (value) =>
    setNablaProjectSources(readNablaProjectSourcesState(value)),
  );
  follow(host.projects, (value) => setNablaProjects(readNablaProjects(value)));
  follow(host.orgs, (value) => setNablaOrgs(value === null ? null : readNablaOrgsPayload(value)));
  follow(host.orgMessages, (value) =>
    setNablaOrgMessages(value === null ? null : readNablaOrgMessagesPayload(value)),
  );
  if (host.botChats) {
    follow(host.botChats, (value) => setNablaBotChats(readNablaBotChatsPayload(value)));
  }
  if (host.channels) {
    // The engine's id may come after the host's answer, and the list is kept under it.
    const showChannels = followNablaChannels(host.channels, reachedEngineId);
    subscribeAtomChanges(primaryEnvironmentIdAtom, showChannels);
  }

  const router = startNativeAppServices({
    history: createMemoryHistory({ initialEntries: ["/"] }),
  });
  setChatRouter(router);
  reportShownView(router, host.onView);
  // The quick window shares this computer's engine with the main one, which keeps the names.
  if (host.quick !== true) followNablaProjectNames();

  const signIn = createNativeSignIn({
    ticket: () => fetchEmbedCredential(host),
    remembered: rememberedChat,
    allowDiscovery: allowPrimaryDiscovery,
    allowConnection: allowPrimaryConnection,
    preload: async () => {
      const chatRoutes = [
        router.routesById["/_chat"],
        router.routesById["/_chat/"],
        router.routesById["/_chat/draft/$draftId"],
        router.routesById["/_chat/nabla/inbox"],
        router.routesById["/_chat/nabla/tasks"],
      ].filter((route): route is NonNullable<typeof route> => route !== undefined);
      await Promise.all([
        ...chatRoutes.map((route) =>
          Promise.resolve(router.loadRouteChunk(route)).catch(() => undefined),
        ),
        whenLocaleReady().catch(() => undefined),
      ]);
    },
    retryConnection: retryPrimaryConnection,
    watchConnection: (listener) =>
      watchPrimaryConnection(
        appAtomRegistry,
        primaryEnvironmentIdAtom,
        environmentCatalog.stateAtom,
        listener,
      ),
    load: async () => {
      await Promise.all([router.load(), whenLocaleReady()]);
      // Wait for the initial shell snapshot to arrive (or a fallback timeout) before starting
      // deferred hosts and idle prefetch so background chunks never compete with first paint.
      let finished = false;
      let unsubscribe: (() => void) | null = null;
      const done = () => {
        if (finished) return;
        finished = true;
        clearTimeout(fallbackTimer);
        unsubscribe?.();
        markChatStoodAfterPaint();
      };
      const fallbackTimer = setTimeout(done, 3_000);
      unsubscribe = appAtomRegistry.subscribe(
        allEnvironmentShellsBootstrappedAtom,
        (bootstrapped) => {
          if (bootstrapped) done();
        },
        { immediate: true },
      );
      if (finished) unsubscribe();
    },
    signedIn: () => void configureClientTracing(),
    reload: () => router.invalidate(),
  });

  const agentOpener = (environmentId?: EnvironmentId) =>
    createNablaAgentOpener(router, {
      waitForAgent: true,
      ...(environmentId ? { environmentId, fresh: true } : {}),
      focusComposer: () => {
        if (runtimeMayTakeFocus(document.activeElement)) dispatchSnapShotComposerFocus();
      },
    });
  const openAgent = agentOpener();
  const tryAgent = createNablaAgentOpener(router, { waitForAgent: true, fresh: true });
  // Made once, at start: each keeps state between calls (the draft it is opening, the router
  // subscription, who opens a new draft), so a copy made per call would lose it.
  const openBuildAgent = createNablaBuildDraftOpener(router, {
    focusComposer: () => {
      if (runtimeMayTakeFocus(document.activeElement)) dispatchSnapShotComposerFocus();
    },
  });
  const openPromptDraft = createNablaPromptDraftOpener(router, {
    focusComposer: () => {
      if (runtimeMayTakeFocus(document.activeElement)) dispatchSnapShotComposerFocus();
    },
  });
  const openThread = createNablaThreadOpener(router);
  const openView = createNablaViewOpener(router);
  const openEnvironment = createNablaEnvironmentOpener(router);
  const projectCreated = createNablaProjectCreatedHandler(router);
  const startQuickChat = createQuickChatStarter(router);
  handle = {
    router,
    early: signIn.early,
    ready: signIn.ready,
    reconnect: signIn.reconnect,
    openAgent: (agentId, options) => {
      const id = boundedId(agentId, MAX_AGENT_ID_LENGTH);
      if (id === null) return;
      if (options?.environmentId === undefined) return openAgent(id);
      // An agent of a computer that cannot be told is not looked for on this one.
      const environmentId = readEnvironmentRequestId(options.environmentId);
      if (environmentId !== null) agentOpener(environmentId)(id);
    },
    capabilityActions: ({ environmentId, threadId, canWrite, exposed, saveStudio }) => {
      const builder = host.builder;
      // 호스트가 넘긴 세션에만 묶는다. 카드를 보고 있는 사이 위임·권한·연결이 바뀔 수도 있다.
      const allowed = () =>
        host.builder === builder && canWrite() && capabilityThreadOpen(environmentId, threadId);
      if (!builder || !allowed()) return null;
      return createBuilderActions(builder, {
        canWrite: allowed,
        exposed,
        openAgent: tryAgent,
        threadId,
        ...(saveStudio ? { saveStudio } : {}),
      });
    },
    openBuildAgent: (input, options) => {
      if (options?.signal?.aborted) return Promise.resolve({ ok: false, reason: "cancelled" });
      const draft = readNablaBuildAgentDraft(input);
      if (draft === null) return Promise.resolve({ ok: false, reason: "failed" });
      return openBuildAgent(draft, options);
    },
    openPromptDraft: (input, options) => {
      if (options?.signal?.aborted) return Promise.resolve({ ok: false, reason: "cancelled" });
      const draft = readNablaPromptDraft(input);
      if (draft === null) return Promise.resolve({ ok: false, reason: "failed" });
      return openPromptDraft(draft, options);
    },
    openThread: (threadId) => {
      const id = boundedId(threadId, MAX_THREAD_ID_LENGTH);
      if (id !== null) openThread(id);
    },
    openBotChat: (sessionId) => {
      const id = boundedId(sessionId, 80);
      if (id !== null && isNablaBotChatSessionId(id)) {
        void router.navigate({
          to: "/nabla/bot-chat/$sessionId",
          params: { sessionId: id },
        });
      }
    },
    openView: (view) => {
      if (isNablaView(view)) openView(view);
    },
    openEnvironment: (environmentId, options) => {
      // One the Chat cannot open still shows a page that says so, never this computer's chat.
      const id = readEnvironmentRequestId(environmentId);
      const threadId = id === null ? null : readEnvironmentThreadId(options?.threadId);
      openEnvironment({
        environmentId: id,
        label: id === null ? null : boundedId(options?.label, MAX_ENVIRONMENT_LABEL_LENGTH),
        ...(threadId === null ? {} : { threadId }),
      });
    },
    projectCreated: (input) => {
      const created = readNablaProjectCreated(input);
      if (created !== null) projectCreated(created);
    },
    openProject: (input) => {
      const project = readNablaProjectCreated(input);
      if (project !== null) openNablaProject(project);
    },
    connectPair: async (input) => {
      const mod = await import("./connect");
      const request = mod.readConnectPairRequest(input);
      return request === null
        ? { ok: false, error: "Invalid Nabla Connect pairing request." }
        : mod.pairConnectEnvironment(request);
    },
    connectUnpair: async (input) => {
      const mod = await import("./connect");
      const request = mod.readConnectUnpairRequest(input);
      return request === null
        ? { ok: false, error: "Invalid Nabla Connect unpair request." }
        : mod.unpairConnectEnvironment(request);
    },
    pairingNeed: async (environmentId, proxyOrigin) => {
      const mod = await import("./connect");
      return mod.connectPairingNeed(environmentId, proxyOrigin);
    },
    waitingThreads: waitingThreadsSource(
      appAtomRegistry,
      environmentThreadShells.quietThreadShellsAtom,
      liveShellEnvironmentIdsAtom,
    ),
    viewRowsShown: nablaViewRowsShown,
    shownChat: shownChatSource(router, appAtomRegistry, environmentThreadShells.threadShellAtom),
    hasUnsent: () => hasUnsentMessage(router),
    newChat: () => void startQuickChat().then(dispatchSnapShotComposerFocus),
    focusComposer: dispatchSnapShotComposerFocus,
    talk: () => {
      dispatchSnapShotComposerFocus();
      return requestTalk();
    },
    hush: requestHush,
  };
  return handle;
}

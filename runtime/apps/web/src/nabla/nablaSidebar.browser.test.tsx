import "~/index.css";

import type { EnvironmentServerConfig } from "@nabla-engine/client-runtime/connection";
import { scopeProjectRef, scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type { EnvironmentConnectionSummary } from "@nabla-engine/client-runtime/state/presentation";
import {
  DEFAULT_CLIENT_SETTINGS,
  EnvironmentId,
  MessageId,
  NablaInstanceId,
  ProjectId,
  ProviderInstanceId,
  RunId,
  ThreadId,
  type NablaEngineAgent,
} from "@nabla-engine/contracts";
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from "@tanstack/react-router";
import * as DateTime from "effect/DateTime";
import { AsyncResult, type Atom } from "effect/reactivity";
import type { CSSProperties } from "react";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { act, render } from "../../test/render";
import Sidebar from "../components/Sidebar";
import { Sidebar as SidebarShell, SidebarProvider } from "../components/ui/sidebar";
import { DraftId, useComposerDraftStore } from "../composerDraftStore";
import { useHandleNewThread } from "../hooks/useHandleNewThread";
import { __setClientSettingsForTests, getClientSettings } from "../hooks/useSettings";
import { useAcknowledgeThreadWoke, useThreadActions } from "../hooks/useThreadActions";
import { useThreadRouteTarget } from "../hooks/useThreadRouteTarget";
import { createWorkspaceFocusController } from "../lib/workspaceFocus";
import { useRightPanelStore } from "../rightPanelStore";
import { AppAtomRegistryProvider, appAtomRegistry } from "../rpc/atomRegistry";
import {
  useAllEnvironmentShellsBootstrapped,
  useProjects,
  useQuietThreadShells,
  useServerConfigs,
} from "../state/entities";
import {
  useConnectedEnvironmentIds,
  useEnvironmentIdentities,
  useEnvironmentMachines,
  usePrimaryEnvironmentId,
  usePullRequestsSupported,
} from "../state/environments";
import { readEnvironmentScope, useEnvironmentScope } from "../state/session";
import { makeThreadFixture } from "../test-fixtures";
import type { Project, Thread } from "../types";
import { NABLA_ORG_REGION_OPEN_KEY } from "./NablaOrgRegion";
import { useNablaAgentsByEnvironment } from "./nablaAgents";
import { readNablaBotChatsPayload, setNablaBotChats } from "./nablaBotChats";
import { setNablaEmbedded } from "./nablaEmbedded";
import { readNablaOrgsPayload, setNablaOrgs } from "./nablaOrgs";
import { setNablaViews } from "./nablaViews";
import { setNablaHost, type NablaHostViews } from "./native/host";
import { makeTestNablaHost, paintTheme } from "../../test/nablaHost";

vi.mock("../state/entities", { spy: true });
vi.mock("../state/environments", { spy: true });
vi.mock("../state/session", { spy: true });
vi.mock("../hooks/useHandleNewThread", { spy: true });
vi.mock("../hooks/useThreadRouteTarget", { spy: true });
vi.mock("../hooks/useThreadActions", { spy: true });
vi.mock("./nablaAgents", { spy: true });
const listed = vi.hoisted(() => ({ computers: null as unknown }));
vi.mock(import("../state/presentation"), async (original) => {
  const actual = await original();
  const { Atom } = await import("effect/reactivity");
  const environmentsAtom = Atom.keepAlive(
    Atom.make<ReadonlyArray<EnvironmentConnectionSummary>>([]),
  );
  listed.computers = environmentsAtom;
  return {
    ...actual,
    environmentSummaries: { ...actual.environmentSummaries, environmentsAtom },
  };
});
vi.mock("../commandPaletteBus", () => ({
  openCommandPalette: vi.fn(),
  isCommandPaletteOpen: () => false,
}));

const ENVIRONMENT = EnvironmentId.make("local");
const PROJECT: Project = {
  id: ProjectId.make("web-app"),
  environmentId: ENVIRONMENT,
  title: "web-app",
  workspaceRoot: "/projects/web-app",
  repositoryIdentity: null,
  defaultModelSelection: null,
  createdAt: "2026-01-01T00:00:00.000Z",
  updatedAt: "2026-01-01T00:00:00.000Z",
  scripts: [],
};

const DEL_AGENT: NablaEngineAgent = {
  agentId: "del",
  instanceId: NablaInstanceId.make("nabla-del"),
  name: "Del",
  description: "Nabla assistant",
  accentColor: null,
  baseDriver: "claudeAgent",
  homePath: null,
  model: null,
  allowedModels: [],
  effort: null,
  runtimeModeCeiling: null,
  delegatable: true,
  enabled: true,
  builtIn: true,
  revision: 1,
  refusal: null,
};

const REVIEWER_AGENT: NablaEngineAgent = {
  agentId: "code_reviewer",
  instanceId: NablaInstanceId.make("nabla-code_reviewer"),
  name: "Reviewer",
  description: "Code reviewer",
  accentColor: null,
  baseDriver: "codex",
  homePath: null,
  model: null,
  allowedModels: [],
  effort: null,
  runtimeModeCeiling: null,
  delegatable: true,
  enabled: true,
  builtIn: false,
  revision: 1,
  refusal: null,
};

const CHOSEN_COMPUTER = "nabla:sidebar:computer";

const TEAM_AGENT: NablaEngineAgent = {
  ...REVIEWER_AGENT,
  agentId: "team--launch",
  instanceId: NablaInstanceId.make("nabla-team--launch"),
  name: "Launch crew",
  kind: "team",
  teamId: "launch",
};

function withPreviewMessage(thread: Thread, text: string): Thread {
  return {
    ...thread,
    source: {
      ...thread.source,
      latestVisibleMessage: {
        id: MessageId.make(`msg-${thread.id}`),
        role: "assistant",
        text,
        updatedAt: DateTime.makeUnsafe("2026-01-02T00:00:00.000Z"),
      },
    },
  };
}

function makeSampleThreads(
  options: { includeSettled?: boolean; includeSnoozed?: boolean } = {},
): Thread[] {
  const claudeWorking = withPreviewMessage(
    makeThreadFixture({
      environmentId: ENVIRONMENT,
      projectId: PROJECT.id,
      id: ThreadId.make("thread-claude"),
      title: "Restore Nabla sidebar rows",
      settledOverride: "active",
      providerInstanceId: ProviderInstanceId.make("claudeAgent"),
      modelSelection: {
        instanceId: ProviderInstanceId.make("claudeAgent"),
        model: "claude-sonnet-4-6",
      },
      branch: "nabla/design-de2",
      runtime: {
        status: "running",
        activeRunId: RunId.make("run-working"),
        providerInstanceId: ProviderInstanceId.make("claudeAgent"),
        providerName: "Claude Code",
        lastError: null,
        lastErrorClass: null,
        updatedAt: "2026-01-02T00:05:00.000Z",
      },
      latestRun: {
        runId: RunId.make("run-working"),
        status: "running",
        requestedAt: "2026-01-02T00:05:00.000Z",
        startedAt: "2026-01-02T00:05:00.000Z",
        completedAt: null,
        assistantMessageId: null,
      },
    }),
    "Inspecting sidebar layout tokens",
  );

  const codexUnread = withPreviewMessage(
    makeThreadFixture({
      environmentId: ENVIRONMENT,
      projectId: PROJECT.id,
      id: ThreadId.make("thread-codex"),
      title: "Tighten API rate limits",
      settledOverride: "active",
      runtime: null,
      providerInstanceId: ProviderInstanceId.make("codex"),
      modelSelection: {
        instanceId: ProviderInstanceId.make("codex"),
        model: "gpt-5.4",
      },
      branch: "feat/limits",
      lastVisitedAt: "2026-01-01T10:00:00.000Z",
      latestRun: {
        runId: RunId.make("run-unread"),
        status: "completed",
        requestedAt: "2026-01-02T00:00:00.000Z",
        startedAt: "2026-01-02T00:00:00.000Z",
        completedAt: "2026-01-02T00:02:00.000Z",
        assistantMessageId: null,
      },
    }),
    "**Ready** to ship `rateLimiter.ts` after final pass.",
  );

  const delWaiting = makeThreadFixture({
    environmentId: ENVIRONMENT,
    projectId: PROJECT.id,
    id: ThreadId.make("thread-del"),
    title: "Triage release checklist",
    settledOverride: "active",
    providerInstanceId: DEL_AGENT.instanceId,
    modelSelection: {
      instanceId: DEL_AGENT.instanceId,
      model: "claude-sonnet-4-6",
    },
    hasPendingApprovals: true,
  });

  const reviewerFailed = makeThreadFixture({
    environmentId: ENVIRONMENT,
    projectId: PROJECT.id,
    id: ThreadId.make("thread-reviewer"),
    title: "Check migration script",
    settledOverride: "active",
    providerInstanceId: REVIEWER_AGENT.instanceId,
    modelSelection: {
      instanceId: REVIEWER_AGENT.instanceId,
      model: "gpt-5.4",
    },
    runtime: {
      status: "failed",
      activeRunId: null,
      providerInstanceId: REVIEWER_AGENT.instanceId,
      providerName: "Codex",
      lastError: "Command exited with code 1",
      lastErrorClass: null,
      updatedAt: "2026-01-02T00:01:00.000Z",
    },
  });

  const idleCompleted = makeThreadFixture({
    environmentId: ENVIRONMENT,
    projectId: PROJECT.id,
    id: ThreadId.make("thread-idle"),
    title: "Archive old notes",
    settledOverride: "active",
    runtime: null,
    providerInstanceId: ProviderInstanceId.make("codex"),
    modelSelection: {
      instanceId: ProviderInstanceId.make("codex"),
      model: "gpt-5.4",
    },
    lastVisitedAt: "2026-01-02T00:10:00.000Z",
    latestRun: {
      runId: RunId.make("run-idle"),
      status: "completed",
      requestedAt: "2026-01-02T00:00:00.000Z",
      startedAt: "2026-01-02T00:00:00.000Z",
      completedAt: "2026-01-02T00:01:00.000Z",
      assistantMessageId: null,
    },
  });

  const settled = makeThreadFixture({
    environmentId: ENVIRONMENT,
    projectId: PROJECT.id,
    id: ThreadId.make("thread-settled"),
    title: "Old settled task",
    settledOverride: "settled",
    settledAt: "2026-01-01T00:00:00.000Z",
  });

  const snoozed = makeThreadFixture({
    environmentId: ENVIRONMENT,
    projectId: PROJECT.id,
    id: ThreadId.make("thread-snoozed"),
    title: "Look at the budget again",
    settledOverride: "active",
    snoozedAt: "2026-01-01T00:00:00.000Z",
    snoozedUntil: "2099-01-01T09:00:00.000Z",
  });

  return [
    claudeWorking,
    codexUnread,
    delWaiting,
    reviewerFailed,
    idleCompleted,
    ...(options.includeSettled ? [settled] : []),
    ...(options.includeSnoozed ? [snoozed] : []),
  ];
}

async function mountSidebar(options: {
  insideNabla: boolean;
  bootstrapped?: boolean;
  scratchWorkspaceRoot?: string | null;
  threads?: Thread[];
  projects?: Project[];
  environments?: ReadonlyArray<{
    readonly environmentId: EnvironmentId;
    readonly label: string;
    readonly machine?: "server" | "desktop" | "laptop";
    /** Connected unless said otherwise. */
    readonly state?: string;
  }>;
  /** Keeps the computer an earlier visit chose. */
  keepsComputer?: boolean;
  activeThreadId?: string | null;
  withViews?: boolean;
  agents?: ReadonlyArray<NablaEngineAgent>;
  /** The lists of the other computers. */
  agentsElsewhere?: ReadonlyMap<string, ReadonlyArray<NablaEngineAgent>>;
  teamIcon?: NablaHostViews["teamIcon"];
  pullRequestsSupported?: boolean;
  canOperateEnvironment?: (environmentId: EnvironmentId | null) => boolean;
}) {
  const stack = new AsyncDisposableStack();
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests(DEFAULT_CLIENT_SETTINGS);

  const wasDark = document.documentElement.classList.contains("dark");
  paintTheme("light");
  stack.defer(() => {
    paintTheme(wasDark ? "dark" : "light");
  });

  useRightPanelStore.setState({ byThreadKey: {} });
  stack.defer(() => {
    useRightPanelStore.setState({ byThreadKey: {} });
  });

  setNablaOrgs(null);
  setNablaViews(null);
  setNablaHost(null);
  setNablaEmbedded(options.insideNabla);
  localStorage.removeItem(NABLA_ORG_REGION_OPEN_KEY);
  localStorage.removeItem("nabla-engine:sidebar:settled-expanded");
  localStorage.removeItem("nabla-engine:sidebar:working-expanded");
  localStorage.removeItem("nabla-engine:sidebar:snoozed-expanded");
  localStorage.removeItem("nabla:sidebar:working-open");
  if (!options.keepsComputer) localStorage.removeItem(CHOSEN_COMPUTER);
  stack.defer(() => {
    setNablaOrgs(null);
    setNablaViews(null);
    setNablaHost(null);
    setNablaEmbedded(false);
    localStorage.removeItem(NABLA_ORG_REGION_OPEN_KEY);
    localStorage.removeItem("nabla-engine:sidebar:settled-expanded");
    localStorage.removeItem("nabla-engine:sidebar:working-expanded");
    localStorage.removeItem("nabla-engine:sidebar:snoozed-expanded");
    localStorage.removeItem("nabla:sidebar:working-open");
  });

  const host = makeTestNablaHost({
    views: { inbox: () => null, tasks: () => null, team: null, teamIcon: options.teamIcon ?? null },
  });
  if (options.withViews) {
    setNablaHost(host);
    setNablaViews({ inbox: { count: 4 }, tasks: { live: true } });
  }

  const threads = options.threads ?? makeSampleThreads();
  const projects = options.projects ?? [PROJECT];
  const environments = options.environments ?? [
    { environmentId: ENVIRONMENT, label: "Workstation", machine: "desktop" as const },
  ];
  const activeThreadId =
    options.activeThreadId === undefined ? "thread-claude" : options.activeThreadId;

  vi.mocked(useAllEnvironmentShellsBootstrapped).mockReturnValue(options.bootstrapped ?? true);
  vi.mocked(useProjects).mockReturnValue(projects);
  vi.mocked(useQuietThreadShells).mockReturnValue(threads);
  vi.mocked(useServerConfigs).mockReturnValue(
    new Map(
      environments.map((env) => [
        env.environmentId,
        {
          scratchWorkspaceRoot: options.scratchWorkspaceRoot ?? null,
          environment: { capabilities: {} },
        } as EnvironmentServerConfig,
      ]),
    ),
  );
  appAtomRegistry.set(
    listed.computers as Atom.Writable<ReadonlyArray<EnvironmentConnectionSummary>>,
    environments.map(
      (env) =>
        ({
          environmentId: env.environmentId,
          environmentLabel: env.label,
          connectionState: env.state ?? "connected",
        }) as EnvironmentConnectionSummary,
    ),
  );
  vi.mocked(useEnvironmentIdentities).mockReturnValue(
    environments.map((env) => ({ environmentId: env.environmentId, label: env.label })),
  );
  vi.mocked(useEnvironmentMachines).mockReturnValue(
    new Map(environments.map((env) => [env.environmentId, env.machine ?? ("server" as const)])),
  );
  vi.mocked(useConnectedEnvironmentIds).mockReturnValue(
    environments
      .filter((env) => (env.state ?? "connected") === "connected")
      .map((env) => env.environmentId),
  );
  vi.mocked(usePrimaryEnvironmentId).mockReturnValue(environments[0]?.environmentId ?? ENVIRONMENT);
  vi.mocked(usePullRequestsSupported).mockReturnValue(options.pullRequestsSupported ?? true);
  const canOperateEnv = options.canOperateEnvironment ?? (() => true);
  vi.mocked(useEnvironmentScope).mockImplementation((environmentId) =>
    canOperateEnv(environmentId),
  );
  vi.mocked(readEnvironmentScope).mockImplementation((environmentId) =>
    canOperateEnv(environmentId),
  );
  vi.mocked(useNablaAgentsByEnvironment).mockReturnValue(
    new Map([
      [ENVIRONMENT, options.agents ?? [DEL_AGENT, REVIEWER_AGENT, TEAM_AGENT]],
      ...(options.agentsElsewhere ?? []),
    ]),
  );
  vi.mocked(useHandleNewThread).mockReturnValue({
    activeDraftThread: null,
    activeThread: null,
    defaultProjectRef: { environmentId: ENVIRONMENT, projectId: PROJECT.id },
    defaultProjectFallbackReady: true,
    handleNewThread: vi.fn().mockResolvedValue(null),
    routeDraftId: null,
    routeThreadRef: activeThreadId
      ? scopeThreadRef(ENVIRONMENT, ThreadId.make(activeThreadId))
      : null,
  });
  vi.mocked(useThreadRouteTarget).mockReturnValue(
    activeThreadId
      ? {
          kind: "server",
          threadRef: scopeThreadRef(ENVIRONMENT, ThreadId.make(activeThreadId)),
        }
      : null,
  );

  const settleThread = vi.fn().mockResolvedValue(AsyncResult.success(undefined));
  const unsettleThread = vi.fn().mockResolvedValue(AsyncResult.success(undefined));
  const markThreadUnread = vi.fn();
  const confirmAndDeleteThread = vi.fn().mockResolvedValue(AsyncResult.success(undefined));
  const acknowledgeWoke = vi.fn();
  vi.mocked(useAcknowledgeThreadWoke).mockReturnValue(acknowledgeWoke);
  const originalActions = vi.mocked(useThreadActions).getMockImplementation();
  vi.mocked(useThreadActions).mockReturnValue({
    settleThread,
    unsettleThread,
    snoozeThread: vi.fn(),
    unsnoozeThread: vi.fn(),
    pinThread: vi.fn(),
    unpinThread: vi.fn(),
    confirmAndUnpinThread: vi.fn(),
    setThreadAutoSettle: vi.fn(),
    turnThreadIntoProject: vi.fn(),
    reorderPinnedThread: vi.fn(),
    reorderActiveThread: vi.fn(),
    markThreadUnread,
    archiveThread: vi.fn(),
    unarchiveThread: vi.fn(),
    deleteThread: vi.fn(),
    confirmAndDeleteThread,
  });
  stack.defer(() => {
    if (originalActions) vi.mocked(useThreadActions).mockImplementation(originalActions);
    else vi.mocked(useThreadActions).mockReset();
  });

  const rootRoute = createRootRoute({
    component: () => (
      <AppAtomRegistryProvider>
        <div
          className="flex overflow-hidden"
          style={{ height: 760, "--workspace-topbar-height": "52px" } as CSSProperties}
        >
          <SidebarProvider
            defaultOpen
            style={{ "--sidebar-width": "276px" } as CSSProperties}
            className="h-full min-h-0!"
          >
            <SidebarShell side="left" collapsible="offcanvas">
              <Sidebar routeReveal={{ observedKey: null, pendingKey: null }} />
            </SidebarShell>
          </SidebarProvider>
          <Outlet />
        </div>
      </AppAtomRegistryProvider>
    ),
  });
  const chatLayoutRoute = createRoute({
    getParentRoute: () => rootRoute,
    id: "/_chat",
    component: Outlet,
  });
  const indexRoute = createRoute({
    getParentRoute: () => chatLayoutRoute,
    path: "/",
    component: () => null,
  });
  const inboxRoute = createRoute({
    getParentRoute: () => chatLayoutRoute,
    path: "/nabla/inbox",
    component: () => null,
  });
  const tasksRoute = createRoute({
    getParentRoute: () => chatLayoutRoute,
    path: "/nabla/tasks",
    component: () => null,
  });
  const pullRequestsRoute = createRoute({
    getParentRoute: () => chatLayoutRoute,
    path: "/pull-requests",
    component: () => null,
  });
  const botRoute = createRoute({
    getParentRoute: () => chatLayoutRoute,
    path: "/nabla/bot-chat/$sessionId",
    component: () => null,
  });
  const router = createRouter({
    routeTree: rootRoute.addChildren([
      chatLayoutRoute.addChildren([
        indexRoute,
        inboxRoute,
        tasksRoute,
        pullRequestsRoute,
        botRoute,
      ]),
    ]),
    history: createMemoryHistory({ initialEntries: ["/"] }),
    disableGlobalCatchBoundary: true,
  });
  await router.load();

  await page.viewport(1400, 900);
  const screen = await render(<RouterProvider router={router} />, { router: false });
  stack.use(screen);

  return {
    stack,
    screen,
    router,
    host,
    settleThread,
    unsettleThread,
    markThreadUnread,
    confirmAndDeleteThread,
    acknowledgeWoke,
  };
}

const rect = (element: Element) => element.getBoundingClientRect();
const isCut = (element: Element) => element.scrollWidth > element.clientWidth;

const LAPTOP = EnvironmentId.make("remote-lab");
const LAPTOP_PROJECT: Project = {
  ...PROJECT,
  id: ProjectId.make("lab-app"),
  environmentId: LAPTOP,
  title: "lab-app",
  workspaceRoot: "/projects/lab-app",
};
const LAPTOP_THREAD = makeThreadFixture({
  environmentId: LAPTOP,
  projectId: LAPTOP_PROJECT.id,
  id: ThreadId.make("thread-remote-1"),
  title: "Laptop thread",
});
const DESKTOP_THREAD = makeThreadFixture({
  environmentId: ENVIRONMENT,
  projectId: PROJECT.id,
  id: ThreadId.make("thread-local-1"),
  title: "Desktop thread",
});
const twoComputers = (state?: string) => ({
  insideNabla: true,
  withViews: true,
  activeThreadId: "thread-local-1",
  projects: [PROJECT, LAPTOP_PROJECT],
  threads: [DESKTOP_THREAD, LAPTOP_THREAD],
  environments: [
    { environmentId: ENVIRONMENT, label: "Workstation", machine: "desktop" as const },
    { environmentId: LAPTOP, label: "Lab-PC", machine: "laptop" as const, ...(state && { state }) },
  ],
});

describe("Nabla sidebar restoration (DE2)", () => {
  it.each([
    { bootstrapped: false, scratchWorkspaceRoot: null, says: null },
    { bootstrapped: true, scratchWorkspaceRoot: null, says: "No projects yet" },
    { bootstrapped: true, scratchWorkspaceRoot: "/scratch", says: "No threads yet" },
  ])(
    "an empty list says $says (answered: $bootstrapped)",
    async ({ bootstrapped, scratchWorkspaceRoot, says }) => {
      const { stack, screen } = await mountSidebar({
        insideNabla: true,
        bootstrapped,
        scratchWorkspaceRoot,
        projects: [],
        threads: [],
        activeThreadId: null,
      });
      await using _ = stack;
      await expect.element(screen.getByRole("button", { name: "New thread" })).toBeVisible();
      const said = screen.getByText(/^No (?:projects|threads) yet$/u).elements();
      expect(said.map((element) => element.textContent)).toEqual(says === null ? [] : [says]);
    },
  );

  it.each([false, true])(
    "inside Nabla %s: quiets the sidebar header and opens inline search on demand",
    async (insideNabla) => {
      const { stack, screen } = await mountSidebar({ insideNabla });
      await using _ = stack;

      if (!insideNabla) {
        await expect.element(screen.getByTestId("nabla-sidebar-title")).not.toBeInTheDocument();
        await expect
          .element(screen.getByRole("combobox", { name: "Search threads" }))
          .toBeVisible();
        await expect.element(screen.getByRole("button", { name: "Add project" })).toBeVisible();
        return;
      }

      const title = screen.getByTestId("nabla-sidebar-title");
      await expect.element(title).toBeVisible();
      expect(title.element().textContent).toBe("Chats");
      expect(getComputedStyle(title.element()).fontWeight).toBe("600");

      // Nothing in the head waits for a pointer to show itself.
      for (const button of screen.container.querySelectorAll(
        "[data-nabla-sidebar-header] button, [data-nabla-chat-filters] button",
      )) {
        expect(button.checkVisibility({ opacityProperty: true })).toBe(true);
      }

      const searchToggle = screen.getByRole("button", { name: "Search chats" });
      await expect.element(searchToggle).toBeVisible();
      await expect.element(screen.getByRole("button", { name: "New thread" })).toBeVisible();

      // Clicking Search chats opens inline search and focuses the combobox without remounting.
      await userEvent.click(searchToggle);
      const searchWrap = screen.getByTestId("nabla-sidebar-search");
      await expect.element(searchWrap).toBeVisible();
      await expect.element(title).not.toBeInTheDocument();

      const searchBox = screen.getByRole("combobox", { name: "Search threads" });
      expect(document.activeElement).toBe(searchBox.element());
      expect(searchBox.element().getAttribute("placeholder")).toBe("Search chats…");

      await userEvent.type(searchBox, "rate limits");
      await expect.element(screen.getByText("Tighten API rate limits")).toBeVisible();
      await expect.element(screen.getByText("Triage release checklist")).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole("button", { name: "Clear thread search" }));
      expect((searchBox.element() as HTMLInputElement).value).toBe("");
      expect(document.activeElement).toBe(searchBox.element());

      await userEvent.keyboard("{Escape}");
      await expect.element(title).toBeVisible();
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Search chats" }).element(),
      );
    },
  );

  it.each([false, true])(
    "inside Nabla %s: renders thin view rows with a 2px left accent bar on the active view",
    async (insideNabla) => {
      const { stack, screen, router } = await mountSidebar({
        insideNabla,
        withViews: true,
        pullRequestsSupported: true,
      });
      await using _ = stack;

      const inbox = screen.getByRole("button", { name: "Inbox 4 waiting for you" });
      const tasks = screen.getByRole("button", { name: /^Tasks ?, running$/ });
      await expect.element(inbox).toBeVisible();
      await expect.element(tasks).toBeVisible();

      if (!insideNabla) {
        expect(inbox.element().hasAttribute("data-nabla-view-row")).toBe(false);
        await expect.element(screen.getByTestId("nabla-view-accent")).not.toBeInTheDocument();
        return;
      }

      const pullRequests = screen.getByRole("button", { name: "Pull requests" });
      await expect.element(pullRequests).toBeVisible();
      expect(rect(inbox.element()).height).toBe(32);
      expect(rect(tasks.element()).height).toBe(32);
      expect(rect(pullRequests.element()).height).toBe(32);

      await userEvent.click(inbox);
      await vi.waitFor(() => expect(router.state.location.pathname).toBe("/nabla/inbox"));
      await expect.element(inbox).toHaveAttribute("aria-current", "page");

      const accent = screen.getByTestId("nabla-view-accent").element();
      expect(inbox.element().contains(accent)).toBe(true);
      expect(rect(accent).width).toBe(2);
      expect(getComputedStyle(accent).backgroundColor).toBe("rgb(0, 0, 0)");
      expect(getComputedStyle(inbox.element()).boxShadow).toBe("none");

      paintTheme("dark");
      expect(getComputedStyle(accent).backgroundColor).toBe("rgb(255, 255, 255)");
      paintTheme("light");

      await userEvent.click(pullRequests);
      await vi.waitFor(() => expect(router.state.location.pathname).toBe("/pull-requests"));
      expect(
        pullRequests.element().contains(screen.getByTestId("nabla-view-accent").element()),
      ).toBe(true);
      expect(inbox.element().querySelector('[data-testid="nabla-view-accent"]')).toBeNull();
    },
  );

  it.each([false, true])(
    "inside Nabla %s: renders avatar-first 3-line rows with their state, unread ones and a borderless active pill",
    async (insideNabla) => {
      const { stack, screen } = await mountSidebar({ insideNabla });
      await using _ = stack;

      const claudeRow = screen.container.querySelector<HTMLElement>(
        '[data-sidebar-row="local:thread-claude"]',
      )!;
      const codexRow = screen.container.querySelector<HTMLElement>(
        '[data-sidebar-row="local:thread-codex"]',
      )!;
      const delRow = screen.container.querySelector<HTMLElement>(
        '[data-sidebar-row="local:thread-del"]',
      )!;
      const reviewerRow = screen.container.querySelector<HTMLElement>(
        '[data-sidebar-row="local:thread-reviewer"]',
      )!;
      const idleRow = screen.container.querySelector<HTMLElement>(
        '[data-sidebar-row="local:thread-idle"]',
      )!;

      if (!insideNabla) {
        expect(claudeRow.hasAttribute("data-nabla-thread-row")).toBe(false);
        expect(claudeRow.querySelector('[data-testid="nabla-row-avatar"]')).toBeNull();
        expect(codexRow.querySelector('[data-testid="nabla-row-actions"]')).toBeNull();
        return;
      }

      // 66px row height, a 32px avatar slot, borderless active pill in light and dark.
      expect(rect(claudeRow).height).toBe(66);
      const avatar = claudeRow.querySelector<HTMLElement>('[data-testid="nabla-row-avatar"]')!;
      expect(rect(avatar).width).toBe(32);
      expect(rect(avatar).height).toBe(32);
      expect(getComputedStyle(claudeRow).boxShadow).toBe("none");
      expect(getComputedStyle(claudeRow).backgroundColor).toBe("rgb(230, 230, 235)");

      paintTheme("dark");
      expect(getComputedStyle(claudeRow).boxShadow).toBe("none");
      expect(getComputedStyle(claudeRow).backgroundColor).toBe("rgb(27, 27, 31)");
      paintTheme("light");

      // Line 1: the agent's or provider's name, and how the thread stands (idle: only its time).
      const nameOf = (row: HTMLElement) =>
        row.querySelector('[data-testid="nabla-row-agent"]')?.textContent;
      const wordOf = (row: HTMLElement) => {
        const word = row.querySelector<HTMLElement>("[data-nabla-state-word]");
        return word && [word.textContent, word.dataset.look];
      };
      const arcOf = (row: HTMLElement) => row.querySelector("[data-nabla-running-arc]");
      const timeOf = (row: HTMLElement) => row.querySelector('[data-testid="nabla-row-time"]');
      expect(nameOf(claudeRow)).toBe("Claude Code");
      expect(arcOf(claudeRow)).not.toBeNull();
      expect(timeOf(claudeRow)).not.toBeNull();
      expect(nameOf(delRow)).toBe("Del");
      expect(wordOf(delRow)).toEqual(["Needs you", "attention"]);
      expect(nameOf(reviewerRow)).toBe("Reviewer");
      expect(wordOf(reviewerRow)).toEqual(["Failed", "err"]);
      for (const row of [delRow, reviewerRow]) {
        expect(arcOf(row)).toBeNull();
        expect(timeOf(row)).toBeNull();
      }
      for (const row of [codexRow, idleRow]) {
        expect(arcOf(row)).toBeNull();
        expect(wordOf(row)).toBeNull();
        expect(timeOf(row)).not.toBeNull();
      }

      // A default agent shows its provider's bare 22px logo and no harness logo.
      const logo = avatar.querySelector("svg")!;
      expect([rect(logo).width, rect(logo).height]).toEqual([22, 22]);
      for (let plate: Element = logo; plate !== claudeRow; plate = plate.parentElement!) {
        expect(getComputedStyle(plate).borderTopWidth).toBe("0px");
        expect(getComputedStyle(plate).backgroundColor).toBe("rgba(0, 0, 0, 0)");
      }
      expect(claudeRow.querySelector("[data-nabla-face], [data-nabla-harness]")).toBeNull();
      // A specialized agent shows its face, which carries its harness's logo: none by the name.
      expect(rect(reviewerRow.querySelector('[data-nabla-face="agent"]')!).width).toBe(32);
      expect(reviewerRow.querySelector("[data-nabla-harness]")).toBeNull();
      expect(delRow.querySelector('[data-nabla-face="del"]')).not.toBeNull();
      expect(delRow.querySelector("[data-nabla-harness]")).toBeNull();

      // Unread Codex row: a semibold title.
      expect(nameOf(codexRow)).toBe("Codex");
      const codexTitle = codexRow.querySelector<HTMLElement>('[data-testid="nabla-row-title"]')!;
      expect(codexTitle.textContent).toBe("Tighten API rate limits");
      expect(getComputedStyle(codexTitle).fontWeight).toBe("600");

      // Line 3 is the computer's name: not what the agent last said, the branch or the project.
      for (const row of [claudeRow, codexRow, delRow, reviewerRow, idleRow]) {
        const meta = row.querySelector<HTMLElement>('[data-testid="nabla-row-meta"]')!;
        expect(meta.textContent).toBe("Workstation");
        const badge = meta.querySelector<HTMLElement>('[data-testid="nabla-environment-badge"]')!;
        expect(badge.dataset.remote).toBeUndefined();
      }
    },
  );

  it("shows compact device names below every thread", async () => {
    const REMOTE_ENV = EnvironmentId.make("remote-lab");
    const REMOTE_PROJECT: Project = {
      ...PROJECT,
      id: ProjectId.make("lab-app"),
      environmentId: REMOTE_ENV,
      title: "lab-app",
      workspaceRoot: "/projects/lab-app",
    };
    const localThread = makeThreadFixture({
      environmentId: ENVIRONMENT,
      projectId: PROJECT.id,
      id: ThreadId.make("thread-local-1"),
      title: "Local desktop thread",
      settledOverride: "active",
      providerInstanceId: ProviderInstanceId.make("claudeAgent"),
      modelSelection: {
        instanceId: ProviderInstanceId.make("claudeAgent"),
        model: "claude-sonnet-4-6",
      },
    });
    const remoteThread = makeThreadFixture({
      environmentId: REMOTE_ENV,
      projectId: REMOTE_PROJECT.id,
      id: ThreadId.make("thread-remote-1"),
      title: "Remote workstation thread",
      settledOverride: "active",
      providerInstanceId: ProviderInstanceId.make("codex"),
      modelSelection: {
        instanceId: ProviderInstanceId.make("codex"),
        model: "gpt-5.4",
      },
    });

    const { stack, screen } = await mountSidebar({
      insideNabla: true,
      withViews: true,
      activeThreadId: "thread-local-1",
      projects: [PROJECT, REMOTE_PROJECT],
      threads: [localThread, remoteThread],
      environments: [
        { environmentId: ENVIRONMENT, label: "Workstation", machine: "desktop" },
        { environmentId: REMOTE_ENV, label: "Lab-PC", machine: "server" },
      ],
    });
    await using _ = stack;

    const localRow = screen.container.querySelector<HTMLElement>(
      '[data-sidebar-row="local:thread-local-1"]',
    )!;
    const remoteRow = screen.container.querySelector<HTMLElement>(
      '[data-sidebar-row="remote-lab:thread-remote-1"]',
    )!;
    expect(rect(localRow).height).toBe(66);
    expect(rect(remoteRow).height).toBe(66);

    const localBadge = localRow.querySelector<HTMLElement>(
      '[data-testid="nabla-row-meta"] [data-testid="nabla-environment-badge"]',
    )!;
    expect(localBadge.textContent).toBe("Workstation");
    expect(localBadge.dataset.remote).toBeUndefined();

    const remoteBadge = remoteRow.querySelector<HTMLElement>(
      '[data-testid="nabla-row-meta"] [data-testid="nabla-environment-badge"]',
    )!;
    expect(remoteBadge.textContent).toBe("Lab-PC");
    expect(remoteBadge.dataset.remote).toBe("true");
    expect(getComputedStyle(remoteBadge).backgroundColor).toBe("rgba(0, 0, 0, 0)");
  });

  it("narrows the chats to one computer in words, and remembers it while that computer is off", async () => {
    const first = await mountSidebar(twoComputers());
    {
      await using _ = first.stack;
      const { screen, host } = first;
      const computer = screen.getByTestId("nabla-computer-filter");
      await expect.element(computer).toHaveTextContent("All computers");
      await expect.element(computer).toHaveAccessibleName("Show chats on: All computers");

      await userEvent.click(computer);
      expect(
        page
          .getByRole("menu")
          .getByRole("menuitemradio")
          .elements()
          .map((element) => element.textContent),
      ).toEqual(["All computers", "Workstation", "Lab-PC"]);
      await userEvent.click(page.getByRole("menuitemradio", { name: "Lab-PC" }));
      await expect.element(page.getByRole("menu")).not.toBeInTheDocument();
      await expect.element(computer).toHaveTextContent("Lab-PC");
      await expect.element(computer).toHaveAttribute("data-narrowed");
      await expect.element(screen.getByText("Laptop thread")).toBeVisible();
      await expect.element(screen.getByText("Desktop thread")).not.toBeInTheDocument();

      await userEvent.click(computer);
      await userEvent.click(page.getByRole("menuitem", { name: "Manage computers…" }));
      expect(host.openPlace).toHaveBeenLastCalledWith({ place: "settings", section: "connect" });
    }

    const again = await mountSidebar({
      ...twoComputers("offline"),
      keepsComputer: true,
      activeThreadId: null,
    });
    await using _ = again.stack;
    const computer = again.screen.getByTestId("nabla-computer-filter");
    await expect.element(computer).toHaveTextContent("Lab-PC");
    await expect.element(again.screen.getByText("Desktop thread")).not.toBeInTheDocument();
    await userEvent.click(computer);
    await expect
      .element(page.getByRole("menuitemradio", { name: "Lab-PC Offline" }))
      .toHaveAttribute("aria-checked", "true");
    await userEvent.click(page.getByRole("menuitemradio", { name: "All computers" }));
    await expect.element(again.screen.getByText("Desktop thread")).toBeVisible();
    await expect.element(again.screen.getByText("Laptop thread")).toBeVisible();
    await expect.element(computer).not.toHaveAttribute("data-narrowed");
  });

  it("shows every computer again when the open chat runs on another one", async () => {
    localStorage.setItem(CHOSEN_COMPUTER, JSON.stringify(LAPTOP));
    const { stack, screen } = await mountSidebar({ ...twoComputers(), keepsComputer: true });
    await using _ = stack;
    await expect.element(screen.getByText("Desktop thread")).toBeVisible();
    await expect
      .element(screen.getByTestId("nabla-computer-filter"))
      .toHaveTextContent("All computers");
    expect(localStorage.getItem(CHOSEN_COMPUTER)).toBeNull();
  });

  it("forgets a computer that is no longer connected to this one", async () => {
    localStorage.setItem(CHOSEN_COMPUTER, JSON.stringify("gone"));
    const { stack, screen } = await mountSidebar({ ...twoComputers(), keepsComputer: true });
    await using _ = stack;
    await expect
      .element(screen.getByTestId("nabla-computer-filter"))
      .toHaveTextContent("All computers");
    await expect.element(screen.getByText("Laptop thread")).toBeVisible();
    await expect.element(screen.getByText("Desktop thread")).toBeVisible();
  });

  it("names the only computer and offers to connect another one", async () => {
    const { stack, screen, host } = await mountSidebar({ insideNabla: true, withViews: true });
    await using _ = stack;
    const computer = screen.getByRole("button", { name: "Computer: Workstation" });
    await expect.element(computer).toHaveTextContent("Workstation");
    await expect.element(computer).not.toHaveAttribute("data-narrowed");
    await userEvent.click(computer);
    expect(page.getByRole("menuitemradio").elements()).toEqual([]);
    await userEvent.click(page.getByRole("menuitem", { name: "Connect another computer…" }));
    expect(host.openPlace).toHaveBeenLastCalledWith({ place: "settings", section: "connect" });
  });

  it("names the project the chats are narrowed to and makes a new one from the same list", async () => {
    const { stack, screen, host } = await mountSidebar(twoComputers());
    await using _ = stack;
    const project = screen.getByTestId("nabla-project-filter");
    await expect.element(project).toHaveTextContent("All projects");
    await userEvent.click(project);
    await userEvent.click(page.getByRole("option", { name: /lab-app/u }));
    await expect.element(project).toHaveAccessibleName("Show chats in: lab-app");
    await expect.element(project).toHaveAttribute("data-narrowed");
    expect(project.element().textContent).toContain("lab-app");
    await expect.element(screen.getByText("Desktop thread")).not.toBeInTheDocument();

    await userEvent.click(project);
    await userEvent.click(page.getByRole("button", { name: "Create project" }));
    expect(host.openPlace).toHaveBeenLastCalledWith({
      place: "workspace",
      action: "create-project",
    });
    await expect.element(page.getByRole("option", { name: /lab-app/u })).not.toBeInTheDocument();
  });

  it("offers the first project once", async () => {
    const { stack, screen } = await mountSidebar({
      insideNabla: true,
      projects: [],
      threads: [],
      activeThreadId: null,
    });
    await using _ = stack;
    await expect.element(screen.getByText("No projects yet")).toBeVisible();
    expect(screen.getByRole("button", { name: "Create project" }).elements()).toHaveLength(1);
    await expect.element(screen.getByTestId("nabla-project-filter")).not.toBeInTheDocument();
  });

  it("keeps the title and both choices in whole words at every width", async () => {
    const { stack, screen } = await mountSidebar(twoComputers());
    await using _ = stack;
    const shell = screen.container.querySelector<HTMLElement>('[data-slot="sidebar-wrapper"]')!;
    const words = [
      screen.getByTestId("nabla-sidebar-title").element(),
      ...screen.container.querySelectorAll("[data-nabla-filter] > span"),
    ];
    expect(words.map((word) => word.textContent)).toEqual([
      "Chats",
      "All computers",
      "All projects",
    ]);
    const head = screen.container.querySelector("[data-nabla-chat-filters]")!;
    for (const width of [208, 232, 256, 276, 320]) {
      shell.style.setProperty("--sidebar-width", `${width}px`);
      await vi.waitFor(() => expect(Math.round(rect(head).width)).toBe(width - 17));
      expect(words.filter(isCut), `${width}px`).toEqual([]);
    }
  });

  it("keeps multi-device badges non-interactive in standalone mode (outside Nabla)", async () => {
    const remoteEnv = EnvironmentId.make("remote-lab");
    const remoteProject: Project = {
      ...PROJECT,
      id: ProjectId.make("project-remote"),
      environmentId: remoteEnv,
      title: "remote-repo",
      workspaceRoot: "/remote/repo",
    };
    const localThread = makeThreadFixture({
      environmentId: ENVIRONMENT,
      projectId: PROJECT.id,
      id: ThreadId.make("thread-local-standalone"),
      title: "Standalone local thread",
    });
    const remoteThread = makeThreadFixture({
      environmentId: remoteEnv,
      projectId: remoteProject.id,
      id: ThreadId.make("thread-remote-standalone"),
      title: "Standalone remote thread",
    });
    const { stack, screen } = await mountSidebar({
      insideNabla: false,
      projects: [PROJECT, remoteProject],
      threads: [localThread, remoteThread],
      environments: [
        { environmentId: ENVIRONMENT, label: "Workstation", machine: "desktop" },
        { environmentId: remoteEnv, label: "Lab Server", machine: "server" },
      ],
      activeThreadId: "thread-local-standalone",
    });
    await using _ = stack;

    // Standalone engine renders passive device badges without Nabla's choice of computer.
    const bar = screen.getByTestId("nabla-connected-environments");
    await expect.element(bar).toBeVisible();
    expect(bar.element().querySelector("button")).toBeNull();
    expect(screen.container.querySelector("[data-nabla-filter]")).toBeNull();
    await expect.element(screen.getByText("Standalone local thread")).toBeVisible();
    await expect.element(screen.getByText("Standalone remote thread")).toBeVisible();
  });

  it("says 'No active threads' instead of 'No threads ... yet' when a filtered device has settled threads", async () => {
    const remoteEnv = EnvironmentId.make("remote-settled");
    const remoteProject: Project = {
      ...PROJECT,
      id: ProjectId.make("project-remote-settled"),
      environmentId: remoteEnv,
      title: "remote-settled-repo",
      workspaceRoot: "/remote/settled",
    };
    const localActive = makeThreadFixture({
      environmentId: ENVIRONMENT,
      projectId: PROJECT.id,
      id: ThreadId.make("thread-local-only-active"),
      title: "Local active thread",
    });
    const remoteSettled = makeThreadFixture({
      environmentId: remoteEnv,
      projectId: remoteProject.id,
      id: ThreadId.make("thread-remote-settled"),
      title: "Remote completed thread",
      settledOverride: "settled",
      settledAt: "2026-01-01T00:00:00.000Z",
    });
    const { stack, screen } = await mountSidebar({
      insideNabla: true,
      projects: [PROJECT, remoteProject],
      threads: [localActive, remoteSettled],
      environments: [
        { environmentId: ENVIRONMENT, label: "Workstation", machine: "desktop" },
        { environmentId: remoteEnv, label: "Archive Box", machine: "server" },
      ],
      activeThreadId: "thread-local-only-active",
    });
    await using _ = stack;

    await userEvent.click(screen.getByTestId("nabla-computer-filter"));
    await userEvent.click(page.getByRole("menuitemradio", { name: "Archive Box" }));
    await expect.element(screen.getByText("No active threads on Archive Box")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Show all computers" }));
    await expect.element(screen.getByText("Local active thread")).toBeVisible();
  });

  it("explains when a chosen computer is offline or connecting instead of saying no threads yet, and updates when it connects", async () => {
    const baseOptions = {
      insideNabla: true,
      withViews: true,
      activeThreadId: "thread-local-1",
      projects: [PROJECT, LAPTOP_PROJECT],
      threads: [DESKTOP_THREAD],
      environments: [
        { environmentId: ENVIRONMENT, label: "Workstation", machine: "desktop" as const },
        { environmentId: LAPTOP, label: "Lab-PC", machine: "laptop" as const, state: "offline" },
      ],
    };
    const { stack, screen } = await mountSidebar(baseOptions);
    await using _ = stack;

    await userEvent.click(screen.getByTestId("nabla-computer-filter"));
    await userEvent.click(page.getByRole("menuitemradio", { name: "Lab-PC Offline" }));

    // Offline chosen computer says it is offline and keeps Show all computers.
    await expect.element(screen.getByText("Lab-PC is offline")).toBeVisible();
    await expect.element(screen.getByText("No threads on Lab-PC yet")).not.toBeInTheDocument();
    await expect.element(screen.getByRole("button", { name: "Show all computers" })).toBeVisible();

    const setLaptopState = (connectionState: string) =>
      act(() => {
        appAtomRegistry.set(
          listed.computers as Atom.Writable<ReadonlyArray<EnvironmentConnectionSummary>>,
          [
            {
              environmentId: ENVIRONMENT,
              environmentLabel: "Workstation",
              connectionState: "connected",
            } as EnvironmentConnectionSummary,
            {
              environmentId: LAPTOP,
              environmentLabel: "Lab-PC",
              connectionState,
            } as EnvironmentConnectionSummary,
          ],
        );
      });

    // Connecting (and reconnecting) says Connecting to <computer>.
    await setLaptopState("connecting");
    await expect.element(screen.getByText("Connecting to Lab-PC")).toBeVisible();
    await expect.element(screen.getByRole("button", { name: "Show all computers" })).toBeVisible();

    await setLaptopState("reconnecting");
    await expect.element(screen.getByText("Connecting to Lab-PC")).toBeVisible();

    // Once connected with no threads, it automatically switches to the normal empty copy.
    await setLaptopState("connected");
    await expect.element(screen.getByText("No threads on Lab-PC yet")).toBeVisible();
    await expect.element(screen.getByText("Lab-PC is offline")).not.toBeInTheDocument();
    await expect.element(screen.getByRole("button", { name: "Show all computers" })).toBeVisible();

    await userEvent.click(screen.getByRole("button", { name: "Show all computers" }));
    await expect.element(screen.getByText("Desktop thread")).toBeVisible();
  });

  it("reveals Settle in the top-right slot on hover while keeping other quick actions omitted", async () => {
    const { stack, screen, settleThread } = await mountSidebar({
      insideNabla: true,
      activeThreadId: "thread-claude",
    });
    await using _ = stack;

    const activeRow = screen.container.querySelector<HTMLElement>(
      '[data-sidebar-row="local:thread-claude"]',
    )!;
    const unreadRow = screen.container.querySelector<HTMLElement>(
      '[data-sidebar-row="local:thread-codex"]',
    )!;
    const readRow = screen.container.querySelector<HTMLElement>(
      '[data-sidebar-row="local:thread-idle"]',
    )!;

    // Secondary hover quick actions stay omitted in favor of the right-click context menu.
    for (const row of [activeRow, unreadRow, readRow]) {
      expect(row.querySelector('[data-testid="nabla-row-actions"]')).toBeNull();
      expect(row.querySelector('[data-testid="nabla-row-mark-unread"]')).toBeNull();
      expect(row.querySelector('[data-testid="nabla-row-mark-read"]')).toBeNull();
      expect(row.querySelector('[data-testid="nabla-row-delete"]')).toBeNull();
      expect(row.querySelector('[data-testid="nabla-row-more"]')).toBeNull();
      expect(row.querySelector('[data-testid="nabla-row-open-beside"]')).toBeNull();
    }

    // At rest, the timestamp is visible and the Settle action is hidden.
    const readStatusContent = readRow.querySelector<HTMLElement>(
      "[data-nabla-row-status-content]",
    )!;
    const readSettleSlot = readRow.querySelector<HTMLElement>(
      '[data-testid="nabla-row-action-slot"]',
    )!;
    expect(getComputedStyle(readStatusContent).opacity).toBe("1");
    expect(getComputedStyle(readSettleSlot).opacity).toBe("0");

    // Hovering swaps the top-right slot to Settle without changing row height.
    await userEvent.hover(readRow);
    expect(getComputedStyle(readStatusContent).opacity).toBe("0");
    expect(getComputedStyle(readSettleSlot).opacity).toBe("1");
    expect(rect(readRow).height).toBe(66);

    const settleButton = readSettleSlot.querySelector<HTMLButtonElement>(
      'button[aria-label="Settle thread"]',
    )!;
    expect(settleButton).not.toBeNull();
    expect(settleButton.textContent?.trim()).toBe("Settle");

    await userEvent.click(settleButton);
    expect(settleThread).toHaveBeenCalledTimes(1);
    expect(settleThread).toHaveBeenCalledWith(
      scopeThreadRef(ENVIRONMENT, ThreadId.make("thread-idle")),
    );
  });

  it("reveals Settle when a Nabla row receives keyboard focus via arrow navigation", async () => {
    const { stack, screen } = await mountSidebar({
      insideNabla: true,
      activeThreadId: "thread-claude",
    });
    await using _ = stack;
    const focusController = createWorkspaceFocusController(document);
    stack.defer(() => focusController.dispose());

    const activeRows = Array.from(
      screen.container.querySelectorAll<HTMLElement>("[data-nabla-thread-row]"),
    );
    const firstActiveRow = activeRows[0]!;
    const secondActiveRow = activeRows[1]!;
    const secondStatusContent = secondActiveRow.querySelector<HTMLElement>(
      "[data-nabla-row-status-content]",
    )!;
    const secondSettleSlot = secondActiveRow.querySelector<HTMLElement>(
      '[data-testid="nabla-row-action-slot"]',
    )!;

    expect(getComputedStyle(secondStatusContent).opacity).toBe("1");
    expect(getComputedStyle(secondSettleSlot).opacity).toBe("0");

    firstActiveRow.focus();
    await userEvent.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(secondActiveRow);
    expect(getComputedStyle(secondStatusContent).opacity).toBe("0");
    expect(getComputedStyle(secondSettleSlot).opacity).toBe("1");
    expect(rect(secondActiveRow).height).toBe(66);

    await userEvent.keyboard("{Tab}");
    const secondSettleButton = secondSettleSlot.querySelector<HTMLButtonElement>(
      'button[aria-label="Settle thread"]',
    )!;
    expect(document.activeElement).toBe(secondSettleButton);
    expect(getComputedStyle(secondSettleSlot).opacity).toBe("1");
  });

  it("hides Settle and skips read-only environments during action sweep", async () => {
    const readOnlyEnv = EnvironmentId.make("remote-ro");
    const readOnlyProject: Project = {
      ...PROJECT,
      id: ProjectId.make("project-ro"),
      environmentId: readOnlyEnv,
      title: "ro-repo",
      workspaceRoot: "/remote/ro",
    };
    const writableThread = makeThreadFixture({
      environmentId: ENVIRONMENT,
      projectId: PROJECT.id,
      id: ThreadId.make("thread-writable"),
      title: "Writable thread",
      settledOverride: "active",
    });
    const readOnlyThread = makeThreadFixture({
      environmentId: readOnlyEnv,
      projectId: readOnlyProject.id,
      id: ThreadId.make("thread-readonly"),
      title: "Read-only thread",
      settledOverride: "active",
    });
    const { stack, screen, settleThread } = await mountSidebar({
      insideNabla: true,
      projects: [PROJECT, readOnlyProject],
      threads: [writableThread, readOnlyThread],
      environments: [
        { environmentId: ENVIRONMENT, label: "Workstation", machine: "desktop" },
        { environmentId: readOnlyEnv, label: "Read-Only Box", machine: "server" },
      ],
      activeThreadId: "thread-writable",
      canOperateEnvironment: (envId) => envId !== readOnlyEnv,
    });
    await using _ = stack;

    const writableRow = screen.container.querySelector<HTMLElement>(
      '[data-sidebar-row="local:thread-writable"]',
    )!;
    const readOnlyRow = screen.container.querySelector<HTMLElement>(
      '[data-sidebar-row="remote-ro:thread-readonly"]',
    )!;

    // Read-only environment hides the Settle button even on hover.
    await userEvent.hover(readOnlyRow);
    expect(readOnlyRow.querySelector('[data-testid="nabla-row-action-slot"]')).toBeNull();
    expect(readOnlyRow.querySelector('button[aria-label="Settle thread"]')).toBeNull();

    // Sweeping Settle from the writable row across the read-only row only settles the writable row.
    await userEvent.hover(writableRow);
    const settleButton = writableRow.querySelector<HTMLButtonElement>(
      'button[aria-label="Settle thread"]',
    )!;
    expect(settleButton).not.toBeNull();

    // Clean up SidebarPointerSensor's post-drag click suppressor on the shared document.
    stack.defer(() => {
      document.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    });
    const startRect = rect(settleButton);
    const endRect = rect(readOnlyRow);
    await act(async () => {
      settleButton.dispatchEvent(
        new PointerEvent("pointerdown", {
          bubbles: true,
          cancelable: true,
          isPrimary: true,
          button: 0,
          buttons: 1,
          pointerId: 1,
          clientX: startRect.left + startRect.width / 2,
          clientY: startRect.top + startRect.height / 2,
        }),
      );
      document.dispatchEvent(
        new PointerEvent("pointermove", {
          bubbles: true,
          cancelable: true,
          isPrimary: true,
          button: 0,
          buttons: 1,
          pointerId: 1,
          clientX: endRect.left + endRect.width / 2,
          clientY: endRect.top + endRect.height / 2,
        }),
      );
    });

    expect(writableRow.dataset.selected).toBe("true");
    expect(readOnlyRow.dataset.selected).toBeUndefined();

    await act(async () => {
      document.dispatchEvent(
        new PointerEvent("pointerup", {
          bubbles: true,
          cancelable: true,
          isPrimary: true,
          button: 0,
          buttons: 0,
          pointerId: 1,
          clientX: endRect.left + endRect.width / 2,
          clientY: endRect.top + endRect.height / 2,
        }),
      );
    });

    expect(settleThread).toHaveBeenCalledTimes(1);
    expect(settleThread).toHaveBeenCalledWith(
      scopeThreadRef(ENVIRONMENT, ThreadId.make("thread-writable")),
    );
  });

  it("omits No project from the bottom meta line on scratch threads", async () => {
    const scratchProject: Project = {
      ...PROJECT,
      id: ProjectId.make("scratch-project"),
      title: "Scratch",
      isScratch: true,
    };
    const scratchThread = makeThreadFixture({
      environmentId: ENVIRONMENT,
      projectId: scratchProject.id,
      id: ThreadId.make("thread-scratch"),
      title: "Quick scratch chat",
      settledOverride: "active",
      providerInstanceId: ProviderInstanceId.make("antigravity"),
      modelSelection: {
        instanceId: ProviderInstanceId.make("antigravity"),
        model: "gemini-4-neon",
      },
    });
    const { stack, screen } = await mountSidebar({
      insideNabla: true,
      projects: [scratchProject],
      threads: [scratchThread],
      activeThreadId: "thread-scratch",
    });
    await using _ = stack;

    const scratchRow = screen.container.querySelector<HTMLElement>(
      '[data-sidebar-row="local:thread-scratch"]',
    )!;
    const meta = scratchRow.querySelector<HTMLElement>('[data-testid="nabla-row-meta"]')!;
    expect(meta.textContent?.trim()).toBe("Workstation");
    expect(meta.textContent).not.toContain("No project");
    expect(meta.textContent).not.toContain("Scratch");
    expect(meta.textContent).not.toContain("·");
  });

  it("inserts personal agents by time below pins and opens a matching chat from search", async () => {
    const [working, recent, , , older] = makeSampleThreads();
    const { stack, screen, router } = await mountSidebar({
      insideNabla: true,
      threads: [{ ...working!, pinnedAt: working!.createdAt }, recent!, older!],
    });
    await using _ = stack;
    stack.defer(() => setNablaBotChats([]));
    await act(() =>
      setNablaBotChats(
        readNablaBotChatsPayload([
          {
            id: "bot-middle",
            botName: "Orbit",
            title: "Review plans",
            updatedAt: "2026-01-02T00:01:30Z",
          },
          {
            id: "bot-new",
            botName: "Scout",
            title: "Read notes",
            updatedAt: "2026-01-03T00:00:00Z",
          },
        ]),
      ),
    );
    const rows = [...screen.container.querySelectorAll("[data-nabla-thread-row]")];
    expect(rows.map((row) => row.querySelector("[data-nabla-row-title]")?.textContent)).toEqual([
      "Restore Nabla sidebar rows",
      "Read notes",
      "Tighten API rate limits",
      "Review plans",
      "Archive old notes",
    ]);
    await userEvent.click(screen.getByRole("button", { name: "Search chats" }));
    await userEvent.type(screen.getByRole("combobox", { name: "Search threads" }), "orbit");
    await expect.element(screen.getByText("Read notes")).not.toBeInTheDocument();
    await expect.element(screen.getByText("No threads found")).not.toBeInTheDocument();
    await userEvent.click(screen.getByText("Review plans"));
    await vi.waitFor(() =>
      expect(router.state.location.pathname).toBe("/nabla/bot-chat/bot-middle"),
    );
  });

  it("lists a personal agent's conversations by that agent's name and nobody else's", async () => {
    const { stack, screen } = await mountSidebar({ insideNabla: true });
    await using _ = stack;
    stack.defer(() => setNablaBotChats([]));
    await act(() =>
      setNablaBotChats(
        readNablaBotChatsPayload([
          {
            id: "bot-1",
            title: "Sort this week's test results",
            status: "waiting",
            botName: "Grok Bot",
            botAccount: "Work",
            // Whom it talks with: beside its own name, that reads as the harness it runs on.
            agentName: "Claude Code",
            updatedAt: "2026-01-02T00:00:00.000Z",
          },
          {
            id: "bot-2",
            title: "Collect what rivals announced",
            status: "running",
            botName: "Muse",
            agentName: "Codex",
            updatedAt: "2026-01-02T00:00:00.000Z",
          },
        ]),
      ),
    );

    await expect.element(screen.getByTestId("nabla-bot-threads")).not.toBeInTheDocument();
    await expect.element(screen.getByText("Sort this week's test results")).toBeVisible();
    const rows = [
      ...screen.container.querySelectorAll<HTMLElement>('[data-testid="nabla-bot-thread-row"]'),
    ];
    const said = (row: HTMLElement) =>
      [
        ...row.querySelectorAll(
          "[data-nabla-row-agent], [data-nabla-row-meta], [data-nabla-row-title]",
        ),
      ].map((node) => node.textContent);
    expect(rows.map(said)).toEqual([
      ["Grok Bot", "Work", "Sort this week's test results"],
      ["Muse", "Collect what rivals announced"],
    ]);
    expect(rows[0]?.querySelector("[data-nabla-state-word]")?.textContent).toBe("Needs you");
    expect(rows[1]?.querySelector("[data-nabla-running-arc]")).not.toBeNull();
    for (const row of rows) expect(row.textContent).not.toMatch(/Claude Code|Codex/);
    const working = screen.getByTestId("sidebar-working-header").element();
    expect(rect(rows[0]!).bottom).toBeLessThanOrEqual(rect(working).top);
    expect(rect(rows[1]!).top).toBeGreaterThanOrEqual(rect(working).bottom);
    expect(rows.map((row) => rect(row).height)).toEqual([52, 52]);
  });

  it.each([false, true])(
    "inside Nabla %s: what is put away stands folded under headings at the end of the list",
    async (insideNabla) => {
      const { stack, screen } = await mountSidebar({
        insideNabla,
        threads: makeSampleThreads({ includeSettled: true, includeSnoozed: true }),
      });
      await using _ = stack;

      const heading = (name: string) =>
        screen.container.querySelector(`[data-testid="sidebar-${name}-header"]`)?.textContent ?? "";
      if (!insideNabla) {
        expect(heading("working")).toContain("Working");
        expect(heading("snoozed")).toContain("Snoozed");
        expect(heading("settled")).toContain("Settled");
        return;
      }
      expect(["working", "snoozed", "settled"].map(heading)).toEqual([
        "Working1",
        "Snoozed1",
        "Settled1",
      ]);

      // Working starts open. Its thread has left the rows above it.
      const items = () => [...screen.container.querySelectorAll<HTMLElement>("[data-thread-item]")];
      const place = (title: string) =>
        items().findIndex((item) => item.textContent.includes(title));
      expect(place("Restore Nabla sidebar rows")).toBe(items().length - 1);
      expect(place("Tighten API rate limits")).toBe(0);
      expect(items().at(-1)!.querySelector("[data-nabla-running-arc]")).not.toBeNull();
      expect(place("Look at the budget again")).toBe(-1);
      expect(place("Old settled task")).toBe(-1);

      // The headings stand at the bottom of the list, away from the last open thread.
      const box = (name: string) =>
        rect(screen.container.querySelector(`[data-testid="sidebar-${name}-header"]`)!);
      const list = screen.container.querySelector(
        '[data-testid="sidebar-settled-header"]',
      )!.parentElement!;
      expect(box("working").top).toBeGreaterThanOrEqual(rect(items().at(-2)!).bottom);
      expect(box("working").bottom).toBeLessThanOrEqual(rect(items().at(-1)!).top);
      expect(box("settled").bottom).toBeCloseTo(rect(list).bottom, 0);
      expect(box("snoozed").bottom).toBeCloseTo(box("settled").top - 1, 0);
      expect(box("snoozed").top - rect(items().at(-1)!).bottom).toBeGreaterThan(24);

      // A press opens one of them under its heading, and the next press folds it again.
      const toggle = screen.getByTestId("sidebar-settled-shelf-toggle");
      await userEvent.click(toggle);
      await vi.waitFor(() => expect(place("Old settled task")).toBe(items().length - 1));
      expect(rect(items().at(-1)!).top).toBeGreaterThanOrEqual(box("settled").bottom);
      expect(place("Look at the budget again")).toBe(-1);
      expect(localStorage.getItem("nabla-engine:sidebar:settled-expanded")).toBe("true");
      await userEvent.click(toggle);
      await vi.waitFor(() => expect(place("Old settled task")).toBe(-1));
    },
  );

  it("shows no Settled heading while nothing is settled", async () => {
    const { stack, screen } = await mountSidebar({ insideNabla: true });
    await using _ = stack;
    await expect.element(screen.getByText("Tighten API rate limits")).toBeVisible();
    await expect.element(screen.getByTestId("sidebar-settled-shelf-toggle")).not.toBeVisible();
    expect(screen.container.querySelector('[data-testid="sidebar-snoozed-header"]')).toBeNull();
  });

  it("keeps the lead, task and wait visible in both lists without growing the row", async () => {
    const lead = {
      ...REVIEWER_AGENT,
      name: "출시를 준비하는 앱 팀의 아주 긴 이름을 가진 검토 에이전트",
      profile_icon: "review",
    };
    const team = { ...TEAM_AGENT, leadName: lead.name };
    const thread = makeThreadFixture({
      environmentId: ENVIRONMENT,
      projectId: PROJECT.id,
      id: ThreadId.make("thread-team"),
      title: "Make the launch film",
      settledOverride: "active",
      providerInstanceId: team.instanceId,
      modelSelection: { instanceId: team.instanceId, model: "gpt-5.4" },
      hasPendingApprovals: true,
    });
    const { stack, screen } = await mountSidebar({
      insideNabla: true,
      agents: [lead, team],
      threads: [thread, { ...thread, id: ThreadId.make("routine"), title: team.name }],
    });
    await using _ = stack;
    const card = screen.getByRole("button", { name: /^Make the launch film, Approval/ });
    await expect.element(card).toBeVisible();
    const row = card.element();
    expect(row.getAttribute("aria-label")).toContain(`${lead.name}, leads ${team.name}`);
    expect(row.querySelector("[data-nabla-row-agent]")?.textContent).toBe(lead.name);
    expect(row.querySelector("[data-nabla-state-word]")?.textContent).toBe("Needs you");
    expect(row.querySelector("[data-nabla-row-meta]")?.textContent).toBe(team.name);
    expect(rect(row.querySelector('[data-profile-icon="review"]')!).width).toBe(32);
    expect(rect(row).height).toBe(66);
    // A chat named after its team says neither the team again nor the day it began.
    const expectTwoLines = (routine: Element) => {
      expect(routine.querySelector("[data-nabla-row-meta], time")).toBeNull();
      expect(routine.querySelector("[data-nabla-row-title]")?.textContent).toBe(team.name);
      expect(rect(routine).height).toBe(52);
    };
    const routine = screen.getByRole("button", { name: new RegExp(`^${team.name},`) });
    expectTwoLines(routine.element());
    await act(() =>
      setNablaOrgs({
        organizations: [{ id: "studio", name: "Studio" }],
        threads: [thread.id, ThreadId.make("routine")].map((threadId) => ({
          threadId,
          orgId: "studio",
          projectName: "Launch",
        })),
        sessions: [],
      }),
    );
    await userEvent.click(screen.getByTestId("nabla-org-region-toggle"));
    const org = screen.getByRole("button", {
      name: /^Make the launch film, .*Launch crew, Launch, Needs you/,
    });
    await expect.element(org).toBeVisible();
    expect(org.element().textContent).toContain(lead.name);
    expect(org.element().querySelector('[data-profile-icon="review"]')).not.toBeNull();
    expect(org.element().scrollWidth).toBeLessThanOrEqual(org.element().clientWidth);
    expect(routine.element().hasAttribute("data-nabla-org-row")).toBe(true);
    expectTwoLines(routine.element());
  });

  it("says a name once where a chat is titled like its agent, in both lists", async () => {
    const lead = { ...REVIEWER_AGENT, name: "Launch crew Lead", profile_icon: "review" };
    const team = { ...TEAM_AGENT, leadName: lead.name };
    const routine = makeThreadFixture({
      environmentId: ENVIRONMENT,
      projectId: PROJECT.id,
      id: ThreadId.make("routine"),
      title: team.name,
      settledOverride: "active",
      providerInstanceId: team.instanceId,
      modelSelection: { instanceId: team.instanceId, model: "gpt-5.4" },
    });
    const website = { ...routine, id: ThreadId.make("website"), title: "Website" };
    const { stack, screen } = await mountSidebar({
      insideNabla: true,
      agents: [lead, team],
      threads: [routine, website],
    });
    await using _ = stack;
    const expectOnce = () => {
      const row = screen.getByRole("button", { name: new RegExp(`^${team.name},`) }).element();
      expect(row.querySelector("[data-nabla-row-agent]")?.textContent).toBe(lead.name);
      expect(row.querySelector("[data-nabla-row-title], [data-nabla-row-meta]")).toBeNull();
      expect(rect(row).height).toBe(44);
      const other = screen.getByRole("button", { name: /^Website,/ }).element();
      expect(other.querySelector("[data-nabla-row-title]")?.textContent).toBe("Website");
      expect(other.querySelector("[data-nabla-row-meta]")).toBeNull();
      expect(rect(other).height).toBe(52);
    };
    await expect.element(screen.getByRole("button", { name: /^Website,/ })).toBeVisible();
    expectOnce();
    await act(() =>
      setNablaOrgs({
        organizations: [{ id: "studio", name: "Studio" }],
        threads: [routine.id, website.id].map((threadId) => ({
          threadId,
          orgId: "studio",
          projectName: "Launch",
        })),
        sessions: [],
      }),
    );
    await userEvent.click(screen.getByTestId("nabla-org-region-toggle"));
    await expect.element(screen.getByRole("button", { name: /^Website,/ })).toBeVisible();
    expectOnce();
  });

  it("draws a team's thread on another computer as that computer does, and names the computer", async () => {
    const desk = EnvironmentId.make("desk");
    const lead = { ...REVIEWER_AGENT, name: "Desk lead", profile_icon: "review" };
    const team = { ...TEAM_AGENT, name: "Desk crew", leadName: lead.name };
    const thread = makeThreadFixture({
      environmentId: desk,
      projectId: PROJECT.id,
      id: ThreadId.make("thread-desk"),
      title: "Make the launch film",
      settledOverride: "active",
      providerInstanceId: team.instanceId,
      modelSelection: { instanceId: team.instanceId, model: "gpt-5.4" },
    });
    const { stack, screen } = await mountSidebar({
      insideNabla: true,
      environments: [
        { environmentId: ENVIRONMENT, label: "Laptop", machine: "laptop" },
        { environmentId: desk, label: "Workstation", machine: "desktop" },
      ],
      projects: [PROJECT, { ...PROJECT, environmentId: desk }],
      agentsElsewhere: new Map([[desk, [lead, team]]]),
      threads: [
        thread,
        { ...thread, id: ThreadId.make("routine"), title: team.name },
        // The same agent ids here are other agents.
        { ...thread, environmentId: ENVIRONMENT, id: ThreadId.make("here"), title: "Tidy up" },
      ],
    });
    await using _ = stack;
    // Its third line: the team, unless the title is its name, then the computer.
    for (const [title, third] of [
      ["Make the launch film", team.name],
      [team.name, ""],
    ] as const) {
      const card = screen.getByRole("button", { name: new RegExp(`^${title},`) });
      await expect.element(card).toBeVisible();
      const row = card.element();
      expect(row.getAttribute("aria-label")).toContain("Desk lead, leads Desk crew");
      expect(row.querySelector("[data-nabla-row-agent]")?.textContent).toBe("Desk lead");
      expect(rect(row.querySelector('[data-profile-icon="review"]')!).width).toBe(32);
      const meta = row.querySelector("[data-nabla-row-meta]")!;
      expect(meta.textContent).toBe(`${third}Workstation`);
      expect(meta.querySelector('[data-remote="true"]')?.textContent).toBe("Workstation");
      expect(rect(row).height).toBe(66);
      expect(row.scrollWidth).toBeLessThanOrEqual(row.clientWidth);
    }

    const mine = screen.getByRole("button", { name: /^Tidy up,/ }).element();
    expect(mine.querySelector("[data-nabla-row-agent]")?.textContent).toBe("Launch crew");
    expect(mine.querySelector("[data-remote]")).toBeNull();
  });

  it("draws a chat not started yet as the chats beside it, with Draft for its time", async () => {
    const lead = { ...REVIEWER_AGENT, name: "App lead", profile_icon: "review" };
    const team = { ...TEAM_AGENT, leadName: lead.name };
    const store = useComposerDraftStore.getState();
    using _store = { [Symbol.dispose]: () => useComposerDraftStore.setState(store, true) };
    useComposerDraftStore.setState({
      draftsByThreadKey: {},
      draftThreadsByThreadKey: {},
      logicalProjectDraftThreadKeyByLogicalProjectKey: {},
    });
    const draftId = DraftId.make("draft-lead");
    store.setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT, PROJECT.id), draftId, {
      threadId: ThreadId.make("draft-thread"),
    });
    store.setPrompt(draftId, "Plan the launch with everything done so far in mind");
    const { stack, screen, router } = await mountSidebar({
      insideNabla: true,
      withViews: true,
      activeThreadId: null,
      agents: [lead, team],
      threads: [DESKTOP_THREAD],
    });
    await using _ = stack;
    const draft = screen.getByTestId("sidebar-draft-row");
    await expect.element(draft).toBeVisible();
    const words = () =>
      ["agent", "title", "meta"].map(
        (id) => draft.element().querySelector(`[data-testid="nabla-row-${id}"]`)!.textContent,
      );
    // Before anyone picks a model nobody answers yet.
    expect(words()[0]).toBe("New thread");
    await act(() => {
      store.setModelSelection(
        draftId,
        { instanceId: ProviderInstanceId.make(team.instanceId), model: "gpt-5.4" },
        { explicit: true },
      );
    });
    await vi.waitFor(() =>
      expect(words()).toEqual([
        lead.name,
        "Plan the launch with everything done so far in mind",
        team.name,
      ]),
    );
    expect(rect(draft.element().querySelector('[data-profile-icon="review"]')!).width).toBe(32);
    expect(draft.element().querySelector("[data-nabla-state-word]")?.textContent).toBe("Draft");

    // One look: the same place, size and type as the started chat, and no surface of its own.
    const look = (row: HTMLElement) => {
      const from = rect(row);
      const parts = ["avatar", "agent", "title", "meta"].map((id) => {
        const part = row.querySelector(`[data-testid="nabla-row-${id}"]`)!;
        const { color, fontSize, fontWeight, lineHeight } = getComputedStyle(part);
        const { height, left, top } = rect(part);
        return [left - from.left, top - from.top, height, fontSize, lineHeight, fontWeight, color];
      });
      return [from.left, from.width, from.height, getComputedStyle(row).backgroundColor, parts];
    };
    const started = screen.getByRole("button", { name: /^Desktop thread/ });
    expect(look(draft.element() as HTMLElement)).toEqual(look(started.element() as HTMLElement));
    expect(rect(draft.element()).height).toBe(66);
    expect(document.querySelector('[data-testid="sidebar-draft-divider"]')).toBeNull();

    // The word gives way to the one thing a draft offers, which does not open it.
    const path = router.state.location.pathname;
    const discard = draft.getByRole("button", { name: "Discard draft" });
    const slot = draft.element().querySelector('[data-testid="nabla-row-action-slot"]')!;
    expect(getComputedStyle(slot).opacity).toBe("0");
    await userEvent.hover(draft);
    expect(getComputedStyle(slot).opacity).toBe("1");
    await userEvent.click(discard);
    await expect.element(draft).not.toBeInTheDocument();
    expect(router.state.location.pathname).toBe(path);
  });

  it("shows a team by its picture, in the middle of the column of faces", async () => {
    const { stack, screen } = await mountSidebar({
      insideNabla: true,
      withViews: true,
      teamIcon: ({ teamId, size }) => (
        <i data-testid="team-picture" className="block" style={{ width: size, height: size }}>
          {teamId}
        </i>
      ),
      threads: [
        makeThreadFixture({
          environmentId: ENVIRONMENT,
          projectId: PROJECT.id,
          id: ThreadId.make("thread-team"),
          title: "Make the launch film",
          settledOverride: "active",
          providerInstanceId: TEAM_AGENT.instanceId,
          modelSelection: { instanceId: TEAM_AGENT.instanceId, model: "claude-opus-5-6" },
        }),
      ],
    });
    await using _ = stack;
    const picture = screen.getByTestId("team-picture").element();
    const face = rect(picture);
    const column = rect(screen.getByTestId("nabla-row-avatar").element());
    expect(picture.textContent).toBe("launch");
    expect([face.width, column.width]).toEqual([36, 32]);
    expect([face.left - column.left, face.top - column.top]).toEqual([-2, -2]);
  });

  it("draws a thread put away as one quiet line that a pointer brings back", async () => {
    const { stack, screen, unsettleThread } = await mountSidebar({
      insideNabla: true,
      threads: makeSampleThreads({ includeSettled: true, includeSnoozed: true }),
    });
    await using _ = stack;

    const row = (id: string) =>
      screen.container.querySelector<HTMLElement>(`[data-sidebar-row="local:${id}"]`)!;
    await userEvent.click(screen.getByTestId("sidebar-snoozed-shelf-toggle"));
    await userEvent.click(screen.getByTestId("sidebar-settled-shelf-toggle"));
    await vi.waitFor(() => {
      expect(row("thread-snoozed")).not.toBeNull();
      expect(row("thread-settled")).not.toBeNull();
    });
    const settled = row("thread-settled");
    const snoozed = row("thread-snoozed");
    const open = row("thread-idle");
    const title = (of: HTMLElement) =>
      of.querySelector<HTMLElement>("[data-nabla-quiet-title], [data-nabla-row-title]")!;
    const time = (of: HTMLElement) => of.querySelector<HTMLElement>("[data-nabla-row-time]")!;
    const color = (of: HTMLElement) => getComputedStyle(of).color;

    for (const quiet of [snoozed, settled]) {
      expect(rect(quiet).height).toBe(36);
      expect(quiet.querySelector("[data-nabla-row-meta], [data-nabla-row-agent]")).toBeNull();
      // Its title starts where the open rows' do, in quieter ink; its time is their time's ink.
      expect(rect(title(quiet)).left).toBeCloseTo(rect(title(open)).left, 0);
      expect(color(title(quiet))).not.toBe(color(title(open)));
      expect(color(time(quiet))).toBe(color(time(open)));
      expect(rect(time(quiet)).right).toBeCloseTo(rect(time(open)).right, 0);
    }
    // The row's name says it as its heading does; a clock tells a wake time from an age.
    expect(settled.getAttribute("aria-label")).toMatch(/^Old settled task, Settled\b/);
    expect(snoozed.getAttribute("aria-label")).toMatch(/^Look at the budget again, Snoozed\b/);
    expect(time(snoozed).textContent).toMatch(/^\d+d$/);
    expect(time(snoozed).querySelector("svg")).not.toBeNull();
    expect(time(settled).querySelector("svg")).toBeNull();

    // The heading that was pressed moved up, so the pointer now lies on a row.
    await userEvent.hover(open);
    await vi.waitFor(() => expect(color(title(settled))).not.toBe(color(title(open))));
    const atRest = color(title(settled));
    await userEvent.hover(settled);
    await vi.waitFor(() => expect(color(title(settled))).not.toBe(atRest));
    await userEvent.click(settled.querySelector('button[aria-label="Un-settle thread"]')!);
    expect(unsettleThread).toHaveBeenCalledWith(
      scopeThreadRef(ENVIRONMENT, ThreadId.make("thread-settled")),
    );
  });

  it("mixes personal agents into the list without either heading and shares Settled", async () => {
    const { stack, screen } = await mountSidebar({ insideNabla: true });
    await using _ = stack;
    stack.defer(() => setNablaBotChats([]));
    const heading = screen.getByTestId("nabla-threads-heading");
    await expect.element(heading).not.toBeInTheDocument();

    await act(() =>
      setNablaBotChats(
        readNablaBotChatsPayload([
          {
            id: "bot-open",
            title: "Sort this week's test results",
            status: "waiting",
            botName: "Grok Bot",
            updatedAt: "2026-01-02T00:00:00.000Z",
          },
          ...Array.from({ length: 12 }, (_, index) => index + 1).map((index) => ({
            id: `bot-settled-${index}`,
            title: `Night check ${index}`,
            status: index === 12 ? "waiting" : "other",
            settled: true,
            botName: "Muse",
            updatedAt: "2026-01-01T00:00:00.000Z",
          })),
        ]),
      ),
    );
    await expect.element(heading).not.toBeInTheDocument();
    await expect.element(screen.getByText("Personal agents")).not.toBeInTheDocument();
    const section = screen.container;
    const quiet = () => [...section.querySelectorAll<HTMLElement>("[data-nabla-quiet-row]")];
    const settled = section.querySelector<HTMLElement>(
      '[data-testid="sidebar-settled-shelf-toggle"]',
    )!;
    expect(quiet()).toHaveLength(0);
    expect(settled.textContent).toBe("Settled1 needs you");
    expect(settled.getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(settled);
    await vi.waitFor(() => expect(quiet()).toHaveLength(10));
    expect(settled.textContent).toBe("Settled12");
    expect(quiet()[0]!.getAttribute("aria-label")).toBe("Night check 1, Settled, Muse");
    expect(rect(quiet()[0]!).top).toBeGreaterThanOrEqual(rect(settled).bottom);
    const more = section.querySelector<HTMLElement>('[data-sidebar-row="settled:more"]')!;
    expect(more.textContent).toBe("Show more");
    more.focus();
    await userEvent.keyboard("{Enter}");
    await vi.waitFor(() => expect(quiet()).toHaveLength(12));
    expect(more.textContent).toBe("Show less");
    await userEvent.click(settled);
    await vi.waitFor(() => expect(quiet()).toHaveLength(0));
  });

  it("keeps the organization region under the thread list, folded until it is opened", async () => {
    const { stack, screen } = await mountSidebar({
      insideNabla: true,
      threads: makeSampleThreads({ includeSettled: true }),
    });
    await using _ = stack;

    const orgs = readNablaOrgsPayload({
      type: "nabla:orgs",
      version: 1,
      organizations: [{ id: "acme", name: "Acme Engineering" }],
      threads: [{ threadId: "thread-del", orgId: "acme", projectName: "web-app" }],
      sessions: [
        {
          id: "sess-1",
          orgId: "acme",
          projectName: "web-app",
          title: "Review billing rollout",
          person: { name: "Mina Kim", initials: "MK" },
          agent: { name: "Claude Code" },
          state: "running",
          updatedAt: "2026-11-20T09:00:00Z",
        },
      ],
    });
    if (orgs === null) throw new Error("Expected valid NablaOrgs fixture");
    await act(() => setNablaOrgs(orgs));

    const orgToggle = screen.getByTestId("nabla-org-region-toggle");
    await expect.element(orgToggle).toBeVisible();
    // The organization bar precedes both shared shelves.
    const settled = screen.getByTestId("sidebar-settled-header").element();
    await vi.waitFor(() =>
      expect(rect(orgToggle.element()).bottom).toBeLessThanOrEqual(
        rect(screen.getByTestId("sidebar-working-header").element()).top,
      ),
    );
    expect(rect(screen.getByTestId("sidebar-working-header").element()).bottom).toBeLessThanOrEqual(
      rect(settled).top,
    );
    await userEvent.click(orgToggle);
    expect(localStorage.getItem(NABLA_ORG_REGION_OPEN_KEY)).toBe("true");

    const teammateRow = screen.getByRole("button", {
      name: /^Review billing rollout, Mina Kim · Claude Code · web-app, Working$/,
    });
    await expect.element(teammateRow).toBeVisible();
    expect(
      getComputedStyle(teammateRow.element().querySelector("span.font-medium")!).fontWeight,
    ).toBe("500");
  });
});

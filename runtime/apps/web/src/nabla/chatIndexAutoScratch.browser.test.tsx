import type { EnvironmentProject } from "@nabla-engine/client-runtime/state/shell";
import type { EnvironmentId, ProjectId } from "@nabla-engine/contracts";
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { StrictMode, useSyncExternalStore } from "react";
import { describe, expect, it, vi } from "vite-plus/test";
import { page } from "vite-plus/test/browser";

import { act, render } from "../../test/render";
import { AppAtomRegistryProvider } from "../rpc/atomRegistry";

const ENV_ID = "env-local" as EnvironmentId;
const SCRATCH_ID = "project-scratch" as ProjectId;

function makeProject(overrides?: Partial<EnvironmentProject>): EnvironmentProject {
  return {
    id: SCRATCH_ID,
    environmentId: ENV_ID,
    name: "No project",
    cwd: "/scratch",
    archivedAt: null,
    isScratch: true,
    ...overrides,
  } as EnvironmentProject;
}

const listeners = new Set<() => void>();
const mockState = {
  projects: [] as EnvironmentProject[],
  bootstrapped: true,
  scratchEnvironmentId: ENV_ID as EnvironmentId | null,
  outOfReach: null as { readonly detail: string; readonly onRetry: () => void } | null,
  openScratchProject: vi.fn<(_envId: EnvironmentId) => Promise<EnvironmentProject | null>>(),
  handleNewThread:
    vi.fn<
      (_ref: unknown, _opts?: unknown) => Promise<{ draftId: string; threadId: string } | null>
    >(),
};

function notifyMockStore() {
  for (const listener of listeners) listener();
}

function subscribeMockStore(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function setMockProjects(next: EnvironmentProject[]) {
  mockState.projects = next;
  notifyMockStore();
}

function setMockBootstrapped(next: boolean) {
  mockState.bootstrapped = next;
  notifyMockStore();
}

function resetMockState() {
  mockState.projects = [];
  mockState.bootstrapped = true;
  mockState.scratchEnvironmentId = ENV_ID;
  mockState.outOfReach = null;
  mockState.openScratchProject.mockReset();
  mockState.handleNewThread.mockReset();
  notifyMockStore();
}

vi.mock(import("../state/entities"), async (original) => ({
  ...(await original()),
  useProjects: () => useSyncExternalStore(subscribeMockStore, () => mockState.projects),
  useVisibleThreadShells: () => [],
  useAllEnvironmentShellsBootstrapped: () =>
    useSyncExternalStore(subscribeMockStore, () => mockState.bootstrapped),
  readProject: (ref: { environmentId: EnvironmentId; projectId: ProjectId }) =>
    mockState.projects.find(
      (project) => project.environmentId === ref.environmentId && project.id === ref.projectId,
    ) ?? null,
}));

vi.mock("../state/environments", () => ({
  useEnvironments: () => ({ environments: [], isReady: true }),
  usePrimaryEnvironment: () => null,
  usePrimaryEnvironmentId: () => ENV_ID,
}));

vi.mock("./chatOutOfReach", () => ({
  useChatOutOfReach: () => useSyncExternalStore(subscribeMockStore, () => mockState.outOfReach),
  useChatAnswered: () => useSyncExternalStore(subscribeMockStore, () => mockState.bootstrapped),
}));

vi.mock("../hooks/useScratchProject", () => ({
  useScratchProject: () => ({
    scratchWorkspaceRootFor: () => "/scratch",
    scratchEnvironmentId: () => mockState.scratchEnvironmentId,
    openScratchProject: (envId: EnvironmentId) => mockState.openScratchProject(envId),
    startScratchThread: vi.fn(),
  }),
}));

vi.mock("../hooks/useHandleNewThread", () => ({
  useNewThreadHandler: () => (ref: unknown, opts?: unknown) => mockState.handleNewThread(ref, opts),
}));

vi.mock("../components/NoProjectsHero", () => ({
  NoProjectsHero: () => <div data-testid="no-projects-hero">No projects hero</div>,
}));

import { IndexDraftLanding } from "../routes/_chat.index";
import { noteAgentOpening } from "./agentOpening";

function createTestRouter(
  initialPath = "/",
  options?: { readonly pendingOtherLoad?: () => Promise<void> },
) {
  const rootRoute = createRootRoute();
  const indexRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: "/",
    component: () => <IndexDraftLanding />,
  });
  const otherRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: "/welcome",
    ...(options?.pendingOtherLoad ? { beforeLoad: options.pendingOtherLoad } : {}),
    component: () => <div data-testid="other-route">Other</div>,
  });
  return createRouter({
    routeTree: rootRoute.addChildren([indexRoute, otherRoute]),
    history: createMemoryHistory({ initialEntries: [initialPath] }),
  });
}

describe("IndexDraftLanding auto-scratch recovery", () => {
  it("shows NoProjectsHero after navigating away and back when scratch fails mid-flight (StrictMode)", async () => {
    resetMockState();
    let resolveScratch!: (value: EnvironmentProject | null) => void;
    mockState.openScratchProject.mockImplementation(
      () =>
        new Promise<EnvironmentProject | null>((resolve) => {
          resolveScratch = resolve;
        }),
    );

    const router = createTestRouter("/");
    await router.load();
    await using _rendered = await render(
      <StrictMode>
        <RouterProvider router={router} />
      </StrictMode>,
      { router: false },
    );

    await vi.waitFor(() => {
      expect(mockState.openScratchProject).toHaveBeenCalledTimes(1);
    });
    expect(document.querySelector("[data-testid='no-projects-hero']")).toBeNull();

    // Simulate route state changing while IndexDraftLanding stays mounted and scratch settles to null.
    const originalPathname = router.state.location.pathname;
    router.state.location.pathname = "/other";
    await act(async () => {
      resolveScratch(null);
      await Promise.resolve();
    });
    router.state.location.pathname = originalPathname;

    await expect.element(page.getByTestId("no-projects-hero")).toBeVisible();
    expect(mockState.openScratchProject).toHaveBeenCalledTimes(1);
  });

  it("shows NoProjectsHero instead of blank screen if the created scratch row is removed before draft navigation finishes", async () => {
    resetMockState();
    let resolveScratch!: (value: EnvironmentProject | null) => void;
    mockState.openScratchProject.mockImplementation(
      () =>
        new Promise<EnvironmentProject | null>((resolve) => {
          resolveScratch = resolve;
        }),
    );
    mockState.handleNewThread.mockResolvedValue({ draftId: "draft-1", threadId: "thread-1" });

    const router = createTestRouter("/");
    await router.load();
    await using _rendered = await render(
      <StrictMode>
        <RouterProvider router={router} />
      </StrictMode>,
      { router: false },
    );

    await vi.waitFor(() => {
      expect(mockState.openScratchProject).toHaveBeenCalledTimes(1);
    });

    const scratch = makeProject();
    await act(async () => {
      setMockProjects([scratch]);
      resolveScratch(scratch);
      await Promise.resolve();
    });
    await vi.waitFor(() => {
      expect(mockState.handleNewThread).toHaveBeenCalledTimes(1);
    });

    // Now the last project row is deleted while still on `/`: must show NoProjectsHero, not blank.
    await act(async () => {
      setMockProjects([]);
    });
    await expect.element(page.getByTestId("no-projects-hero")).toBeVisible();
    expect(mockState.openScratchProject).toHaveBeenCalledTimes(1);
  });

  it("starts scratch once when bootstrap finishes during a pending navigation away and the user returns to `/`", async () => {
    resetMockState();
    setMockBootstrapped(false);

    let resolveOtherLoad!: () => void;
    const pendingOtherLoad = () =>
      new Promise<void>((resolve) => {
        resolveOtherLoad = resolve;
      });
    mockState.openScratchProject.mockResolvedValue(null);

    const router = createTestRouter("/", { pendingOtherLoad });
    await router.load();
    await using _rendered = await render(
      <StrictMode>
        <RouterProvider router={router} />
      </StrictMode>,
      { router: false },
    );

    // Begin navigating away while bootstrap is still pending, so IndexDraftLanding remains mounted.
    const navAway = router.navigate({ to: "/welcome" });
    await vi.waitFor(() => {
      expect(router.state.location.pathname).toBe("/welcome");
    });

    // Bootstrap finishes while navigating away: must NOT call scratch yet.
    await act(async () => {
      setMockBootstrapped(true);
      await Promise.resolve();
    });
    expect(mockState.openScratchProject).toHaveBeenCalledTimes(0);

    // Return to `/` before `/other` finishes loading: scratch must run once and fall back to NoProjectsHero on null.
    await act(async () => {
      await router.navigate({ to: "/" });
    });
    resolveOtherLoad();
    await navAway.catch(() => undefined);

    await vi.waitFor(() => {
      expect(mockState.openScratchProject).toHaveBeenCalledTimes(1);
    });
    await expect.element(page.getByTestId("no-projects-hero")).toBeVisible();
  });
});

describe("IndexDraftLanding while Nabla opens an agent", () => {
  const openLanding = async () => {
    resetMockState();
    mockState.handleNewThread.mockResolvedValue({ draftId: "draft-1", threadId: "thread-1" });
    const { isScratch: _scratch, ...site } = makeProject();
    setMockProjects([site]);
    const router = createTestRouter("/");
    await router.load();
    return render(
      <AppAtomRegistryProvider>
        <RouterProvider router={router} />
      </AppAtomRegistryProvider>,
      { router: false },
    );
  };

  it("regression: starts no chat with another agent until the asked one opens or cannot", async () => {
    let settle!: () => void;
    noteAgentOpening(
      () => true,
      new Promise<void>((resolve) => {
        settle = resolve;
      }),
    );
    await using _rendered = await openLanding();
    await expect.element(page.getByRole("status", { name: "Loading" })).toBeVisible();
    expect(mockState.handleNewThread).not.toHaveBeenCalled();

    // The agent could not open, which the Chat has said: the page starts its own draft as before.
    await act(async () => {
      settle();
      await Promise.resolve();
    });
    await vi.waitFor(() => {
      expect(mockState.handleNewThread).toHaveBeenCalledTimes(1);
    });
  });

  it("starts its draft at once when a newer request replaced the agent", async () => {
    let settle!: () => void;
    noteAgentOpening(
      () => false,
      new Promise<void>((resolve) => {
        settle = resolve;
      }),
    );
    await using _rendered = await openLanding();
    await vi.waitFor(() => {
      expect(mockState.handleNewThread).toHaveBeenCalledTimes(1);
    });
    await act(async () => {
      settle();
      await Promise.resolve();
    });
  });
});

describe("IndexDraftLanding when this computer's Chat never answered", () => {
  it("says so with a way to try again, and that it has no projects only once it answered", async () => {
    resetMockState();
    const onRetry = vi.fn();
    // A computer that is not connected offers no chat without a project either.
    mockState.scratchEnvironmentId = null;
    mockState.outOfReach = { detail: "The connection was refused.", onRetry };
    const router = createTestRouter("/");
    await router.load();
    await using _rendered = await render(<RouterProvider router={router} />, { router: false });
    await expect.element(page.getByText("Chat isn’t responding")).toBeVisible();
    expect(document.querySelector("[data-testid='no-projects-hero']")).toBeNull();
    await page.getByRole("button", { name: "Retry" }).click();
    expect(onRetry).toHaveBeenCalledTimes(1);

    await act(async () => {
      mockState.outOfReach = null;
      notifyMockStore();
    });
    await expect.element(page.getByTestId("no-projects-hero")).toBeVisible();
  });
});

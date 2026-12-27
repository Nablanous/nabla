import {
  EnvironmentId,
  ProjectId,
  ProviderInstanceId,
  ThreadId,
  type ScopedThreadRef,
  type ServerProvider,
  type ThreadPullRequestLink,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import { AsyncResult, Atom } from "effect/reactivity";
import { expect, it, vi } from "vite-plus/test";
import { page } from "vite-plus/test/browser";

const SCRATCH_ROOT = "/home/user/.nabla-engine/scratch";

const state = vi.hoisted(() => ({
  workspaceRoot: "",
  folder: "",
  pullRequests: [] as unknown[],
  configLoaded: true,
}));

vi.mock(import("~/state/entities"), async (importOriginal) => ({
  ...(await importOriginal()),
  useProject: ((ref: unknown) =>
    ref === null
      ? null
      : {
          id: "project",
          environmentId: "environment",
          title: state.workspaceRoot === SCRATCH_ROOT ? "No project" : "plain",
          workspaceRoot: state.workspaceRoot,
          scripts: [],
        }) as never,
  useProjects: (() => []) as never,
  useQuietThreadShell: ((ref: unknown) =>
    ref === null
      ? null
      : {
          id: "thread",
          environmentId: "environment",
          projectId: "project",
          worktreePath: state.folder,
          branch: null,
          pullRequests: state.pullRequests,
        }) as never,
  useServerConfigs: (() =>
    new Map(
      state.configLoaded
        ? [
            [
              EnvironmentId.make("environment"),
              {
                scratchWorkspaceRoot: SCRATCH_ROOT,
                environment: { capabilities: { pullRequests: true } },
              },
            ],
          ]
        : [],
    )) as never,
}));
// Neither folder is a repository, which is what the server reports for both.
vi.mock(import("~/state/vcs"), async (importOriginal) => {
  const actual = await importOriginal();
  const notARepo = Atom.make(
    AsyncResult.success({
      isRepo: false,
      hasPrimaryRemote: false,
      isDefaultRef: false,
      refName: null,
      hasWorkingTreeChanges: false,
      workingTree: { files: [], insertions: 0, deletions: 0 },
      hasUpstream: false,
      aheadCount: 0,
      behindCount: 0,
      aheadOfDefaultCount: 0,
      pr: null,
    }),
  );
  return {
    ...actual,
    vcsEnvironment: { ...actual.vcsEnvironment, status: (() => notARepo) as never },
  };
});

import { render } from "../../../test/render";
import "../../index.css";
import { __setClientSettingsForTests } from "../../hooks/useSettings";
import { useRightPanelStore } from "../../rightPanelStore";
import { PopoverCreateHandle } from "../ui/popover";
import { ChatCanvasContext } from "./ChatCanvasContext";
import { resolveChatCanvasLayout } from "./chatCanvasLayout";
import { ThreadDetailsPanel } from "./ThreadDetailsPanel";
import type { ThreadDetailsUsageInput } from "./ThreadDetailsUsage";

const threadRef: ScopedThreadRef = {
  environmentId: EnvironmentId.make("environment"),
  threadId: ThreadId.make("thread"),
};
const container = { width: 1200, height: 800 };
const placement = { x: 908, y: 0, right: 12, width: 280, height: 400 } as const;
const linkedPullRequest: ThreadPullRequestLink = {
  host: "github.com",
  repository: "example-org/nabla-engine",
  number: 27513,
  url: "https://github.com/example-org/nabla-engine/pull/27513",
  source: "manual",
  linkedAt: "2026-10-30T00:00:00.000Z",
  snapshot: null,
  stack: null,
};
const NO_USAGE: ThreadDetailsUsageInput = {
  providerInstanceId: null,
  providers: [],
  sources: [],
  contextWindow: null,
};

function setup(input: {
  workspaceRoot: string;
  folder: string;
  pullRequests?: ThreadPullRequestLink[];
  configLoaded?: boolean;
}) {
  state.configLoaded = input.configLoaded ?? true;
  state.workspaceRoot = input.workspaceRoot;
  state.folder = input.folder;
  state.pullRequests = input.pullRequests ?? [];
  useRightPanelStore.setState({ threadPanelVisibilityByThreadKey: {} });
  const anchor = document.createElement("div");
  document.body.append(anchor);
  return {
    anchor: { current: anchor },
    handle: PopoverCreateHandle(),
    [Symbol.dispose]: () => anchor.remove(),
  };
}

function Panel({
  fixture,
  usage = NO_USAGE,
}: {
  fixture: ReturnType<typeof setup>;
  usage?: ThreadDetailsUsageInput;
}) {
  const noop = () => {};
  const scriptResult = async () => ({ ok: true }) as never;
  return (
    <ChatCanvasContext
      value={{
        container,
        lane: { padding: 48, minChatWidth: 640 },
        layout: resolveChatCanvasLayout({ container, preview: null }),
        previewKey: null,
        registerTimeline: noop,
        measureDetailsCard: noop,
        detailsCardTopInset: 0,
        preferredDetailsCard: placement,
        detailsCardPlacement: placement,
      }}
    >
      <ThreadDetailsPanel
        anchor={fixture.anchor}
        handle={fixture.handle}
        environmentId={threadRef.environmentId}
        threadId={threadRef.threadId}
        projectId={ProjectId.make("project")}
        composerDraftTarget={threadRef}
        worktreePath={state.folder}
        isServerThread
        activeProjectName={state.workspaceRoot === SCRATCH_ROOT ? "No project" : "plain"}
        activeProjectScripts={undefined}
        preferredScriptId={null}
        keybindings={[]}
        availableEditors={[]}
        showOpenInPicker={false}
        openInShortcutEnabled={false}
        gitCwd={state.folder}
        workspaceMutationId={null}
        isGitRepo={false}
        envLocked
        availableEnvironments={[]}
        onEnvModeChange={noop}
        envMode="local"
        startFromOrigin={false}
        onStartFromOriginChange={noop}
        onComposerFocusRequest={noop}
        onRunProjectScript={noop}
        onAddProjectScript={scriptResult}
        onUpdateProjectScript={scriptResult}
        onDeleteProjectScript={scriptResult}
        usage={usage}
      />
    </ChatCanvasContext>
  );
}

it("offers no git controls in a No project thread, but shows its linked pull request", async () => {
  using fixture = setup({
    workspaceRoot: SCRATCH_ROOT,
    folder: `${SCRATCH_ROOT}/thread`,
    pullRequests: [linkedPullRequest],
  });
  await using _screen = await render(<Panel fixture={fixture} />);
  await expect.element(page.getByText("#27513")).toBeVisible();
  await expect
    .element(page.getByRole("button", { name: "Initialize Git" }))
    .not.toBeInTheDocument();
});

it("shows a linked pull request in a folder that is not a git repository", async () => {
  using fixture = setup({
    workspaceRoot: "/work/plain",
    folder: "/work/plain",
    pullRequests: [linkedPullRequest],
  });
  await using _screen = await render(<Panel fixture={fixture} />);
  await expect.element(page.getByRole("region", { name: "Workspace" })).toBeVisible();
  await expect.element(page.getByText("#27513")).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Initialize Git" })).toBeVisible();
});

it("offers no Initialize Git before the server config says where No project lives", async () => {
  using fixture = setup({
    workspaceRoot: SCRATCH_ROOT,
    folder: `${SCRATCH_ROOT}/thread`,
    configLoaded: false,
  });
  await using _screen = await render(<Panel fixture={fixture} />);
  await expect.element(page.getByRole("region", { name: "Workspace" })).toBeVisible();
  await expect
    .element(page.getByRole("button", { name: "Initialize Git" }))
    .not.toBeInTheDocument();
});

// D750: the card no longer offers item choices. Both generations of stored choices (the per-item
// overrides and the retired Usage toggle) are ignored, and an item a newer build added survives.
it("shows every section with something to show, whatever an older build stored", async () => {
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    threadDetailsUsageEnabled: false,
    threadDetailsItems: {
      environment: false,
      openIn: false,
      scripts: false,
      branch: false,
      gitActions: false,
      changes: false,
      servers: false,
      automations: false,
      lineage: false,
      sideChats: false,
      usage: false,
      context: false,
      "future-item": true,
    },
  });
  const instanceId = ProviderInstanceId.make("codex_work");
  // A provider whose own snapshot is the thread's limits; it is not collected across accounts.
  const provider = {
    instanceId,
    driver: "codex",
    enabled: false,
    usageLimits: {
      checkedAt: "2026-12-14T00:00:00.000Z",
      windows: [{ id: "five-hour", kind: "session", label: "5-hour", usedPercent: 40 }],
    },
  } as unknown as ServerProvider;
  using fixture = setup({
    workspaceRoot: "/work/plain",
    folder: "/work/plain",
    pullRequests: [linkedPullRequest],
  });
  await using screen = await render(
    <Panel
      fixture={fixture}
      usage={{
        providerInstanceId: instanceId,
        providers: [provider],
        sources: [],
        contextWindow: {
          usedTokens: 100_000,
          maxTokens: 200_000,
          autoCompactThreshold: 180_000,
          remainingTokens: 100_000,
          usedPercentage: 50,
          remainingPercentage: 50,
          updatedAt: "2026-12-14T00:00:00.000Z",
        },
      }}
    />,
  );
  await expect.element(page.getByText("#27513")).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Initialize Git" })).toBeVisible();
  await expect.element(page.getByRole("region", { name: "Usage limits" })).toBeVisible();
  await expect.element(page.getByText("5-hour")).toBeVisible();
  await expect.element(page.getByText("60%")).toBeVisible();
  await expect.element(page.getByRole("region", { name: "Context window" })).toBeVisible();
  await expect.element(page.getByText("Nothing to show yet.")).not.toBeVisible();

  // Right-clicking the card opens no chooser.
  const card = screen.container.ownerDocument.querySelector("[data-thread-details-card]");
  card?.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true }));
  expect(page.getByRole("menuitemcheckbox").elements()).toHaveLength(0);
});

it("shows no usage row for an account without subscription limits", async () => {
  __setClientSettingsForTests(DEFAULT_CLIENT_SETTINGS);
  const instanceId = ProviderInstanceId.make("codex_api");
  const provider = {
    instanceId,
    driver: "codex",
    enabled: false,
    usageLimits: {
      checkedAt: "2026-12-14T00:00:00.000Z",
      windows: [],
      unavailable: { reason: "unsupported" },
    },
  } as unknown as ServerProvider;
  using fixture = setup({ workspaceRoot: SCRATCH_ROOT, folder: `${SCRATCH_ROOT}/thread` });
  await using _screen = await render(
    <Panel
      fixture={fixture}
      usage={{ ...NO_USAGE, providerInstanceId: instanceId, providers: [provider] }}
    />,
  );
  await expect.element(page.getByRole("region", { name: "Workspace" })).toBeVisible();
  expect(page.getByRole("region", { name: "Usage limits" }).elements()).toHaveLength(0);
  expect(page.getByText("Unavailable").elements()).toHaveLength(0);
});

import { RegistryContext } from "@effect/atom-react";
import { scopeThreadRef, scopedThreadKey } from "@nabla-engine/client-runtime/environment";
import { EnvironmentId, ProjectId, ThreadId, type ScopedThreadRef } from "@nabla-engine/contracts";
import { Atom, AtomRegistry } from "effect/reactivity";
import { expect, it, vi } from "vite-plus/test";

import { render } from "../../../test/render";
import { makeThreadFixture } from "~/test-fixtures";

const state = vi.hoisted(() => ({
  threadsByKey: new Map<string, ReturnType<typeof makeThreadFixture>>(),
  projectsByKey: new Map<string, { title: string; workspaceRoot: string }>(),
  configsByEnv: new Map<string, Atom.Atom<{ availableEditors: ReadonlyArray<string> } | null>>(),
  visibleItemsByKey: new Map<string, ReadonlyArray<Record<string, unknown>>>(),
  checkpointsByKey: new Map<string, ReadonlyArray<{ completedAt: string }>>(),
  filePreviewProps: null as Record<string, unknown> | null,
}));

vi.mock("~/state/entities", async (importOriginal) => ({
  ...(await importOriginal<typeof import("~/state/entities")>()),
  useQuietThreadShell: (ref: ScopedThreadRef | null) =>
    ref ? (state.threadsByKey.get(scopedThreadKey(ref)) ?? null) : null,
  useProject: (
    ref: { readonly environmentId: EnvironmentId; readonly projectId: ProjectId } | null,
  ) => (ref ? (state.projectsByKey.get(`${ref.environmentId}:${ref.projectId}`) ?? null) : null),
  useQuietThreadVisibleTurnItems: (ref: ScopedThreadRef | null) =>
    ref ? (state.visibleItemsByKey.get(scopedThreadKey(ref)) ?? []) : [],
  useThreadCheckpointSummaries: (ref: ScopedThreadRef | null) =>
    ref ? (state.checkpointsByKey.get(scopedThreadKey(ref)) ?? []) : [],
}));
vi.mock("~/state/server", async (importOriginal) => {
  const actual = await importOriginal<typeof import("~/state/server")>();
  return {
    ...actual,
    serverEnvironment: {
      ...actual.serverEnvironment,
      configValueAtom: (environmentId: EnvironmentId | null) =>
        (environmentId ? state.configsByEnv.get(environmentId) : undefined) ?? Atom.make(null),
    },
  };
});
vi.mock("../files/FilePreviewPanel", () => ({
  default: (props: Record<string, unknown>) => {
    state.filePreviewProps = props;
    return (
      <div data-testid="mock-file-preview">
        {String(props.environmentId)}:{String(props.cwd)}
      </div>
    );
  },
}));

import { RightPanelSurfaceContent } from "./RightPanelSurfaceContent";
import { useRightPanelStore } from "~/rightPanelStore";

it("renders cross-environment file surfaces against sourceThreadRef environment and workspace", async () => {
  const hostRef = scopeThreadRef(EnvironmentId.make("env-host"), ThreadId.make("thread-host"));
  const remoteEnv = EnvironmentId.make("env-remote");
  const remoteThreadId = ThreadId.make("thread-remote");
  const remoteProjectId = ProjectId.make("proj-remote");
  const remoteRef = scopeThreadRef(remoteEnv, remoteThreadId);

  state.threadsByKey.clear();
  state.projectsByKey.clear();
  state.configsByEnv.clear();
  state.visibleItemsByKey.clear();
  state.checkpointsByKey.clear();
  state.filePreviewProps = null;
  state.threadsByKey.set(
    scopedThreadKey(remoteRef),
    makeThreadFixture({
      id: remoteThreadId,
      environmentId: remoteEnv,
      projectId: remoteProjectId,
      worktreePath: "/remote/worktree",
    }),
  );
  state.projectsByKey.set(`${remoteEnv}:${remoteProjectId}`, {
    title: "remote-app",
    workspaceRoot: "/remote/repo",
  });
  state.configsByEnv.set(remoteEnv, Atom.make({ availableEditors: ["cursor"] }));
  state.visibleItemsByKey.set(scopedThreadKey(remoteRef), [
    { item: { id: "remote-edit", type: "file_change", status: "completed" } },
  ]);
  state.checkpointsByKey.set(scopedThreadKey(remoteRef), [
    { completedAt: "2026-11-21T08:15:00.000Z" },
  ]);

  const registry = AtomRegistry.make();
  useRightPanelStore.getState().openFile(hostRef, "src/remote.ts", 7, remoteRef);
  const surface = useRightPanelStore.getState().byThreadKey[scopedThreadKey(hostRef)]!.surfaces[0]!;

  await using screen = await render(
    <RegistryContext.Provider value={registry}>
      <RightPanelSurfaceContent
        surface={surface}
        activeSurfaceId={surface.id}
        threadRef={hostRef}
        environmentId={hostRef.environmentId}
        visible
        composerDraftTarget={hostRef}
        keybindings={[]}
        configuredPreviewUrls={[]}
        workspaceMutationId="host-revision"
        getShortcutContext={() => ({}) as never}
        onSendAnnotation={() => {}}
        onCloseSurface={() => {}}
        terminal={{} as never}
        pullRequest={{
          capabilityKnown: false,
          supported: false,
          projectId: null,
          pullRequests: [],
          linkedPullRequest: null,
          branchPullRequest: null,
          onBack: undefined,
        }}
        files={{
          projectId: ProjectId.make("proj-host"),
          projectName: "host-app",
          workspaceRoot: "/host/repo",
          availableEditors: ["vscode"],
          pendingSurfaceIds: new Set(),
          onOpenFile: () => {},
          onPendingChange: () => {},
        }}
        sideChatParentPanel={{ openToolDiff: () => {} }}
      />
    </RegistryContext.Provider>,
  );

  await expect
    .element(screen.getByTestId("mock-file-preview"))
    .toHaveTextContent("env-remote:/remote/worktree");
  expect(state.filePreviewProps).toMatchObject({
    environmentId: remoteEnv,
    cwd: "/remote/worktree",
    projectName: "remote-app",
    projectId: remoteProjectId,
    threadRef: remoteRef,
    relativePath: "src/remote.ts",
    revealLine: 7,
    availableEditors: ["cursor"],
    workspaceMutationId: JSON.stringify(["remote-edit", "2026-11-21T08:15:00.000Z"]),
  });
});

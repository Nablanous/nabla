import { useAtomValue } from "@effect/atom-react";
import { scopedThreadKey } from "@nabla-engine/client-runtime/environment";
import { deriveWorkspaceMutationId } from "@nabla-engine/client-runtime/state/threads";
import type {
  EditorId,
  EnvironmentId,
  PreviewAnnotationPayload,
  ProjectId,
  ResolvedKeybindingsConfig,
  ScopedThreadRef,
  ThreadLinkedPullRequest,
  ThreadPullRequestLink,
} from "@nabla-engine/contracts";
import { lazy, Suspense } from "react";
import SideChatPane from "./SideChatPane";
import type { ComposerImageAttachment, DraftId } from "../../composerDraftStore";
import type { ShortcutMatchContext } from "../../keybindings";
import type { SideChatParentPanel } from "../../lib/sideChatPane";
import { NablaPanelContent } from "../../nabla/NablaPanelContent";
import { type RightPanelSurface, useRightPanelStore } from "../../rightPanelStore";
import {
  useProject,
  useQuietThreadShell,
  useQuietThreadVisibleTurnItems,
  useThreadCheckpointSummaries,
} from "../../state/entities";
import { serverEnvironment } from "../../state/server";
import type { PersistentThreadTerminalPanelProps } from "../PersistentThreadTerminals";
import { pullRequestPanelContext } from "../pullRequest/pullRequestDetail.logic";
import { PullRequestDetailGhost } from "../pullRequest/PullRequestGhosts";
import { PullRequestsUnavailableState } from "../pullRequest/PullRequestsUnavailableState";

const PersistentThreadTerminalPanel = lazy(() =>
  import("../PersistentThreadTerminals").then((module) => ({
    default: module.PersistentThreadTerminalPanel,
  })),
);
const PullRequestDetailPanel = lazy(() =>
  import("../pullRequest/PullRequestDetailPanel").then((module) => ({
    default: module.PullRequestDetailPanel,
  })),
);
const ThreadPullRequestsPanel = lazy(() =>
  import("../pullRequest/ThreadPullRequestsPanel").then((module) => ({
    default: module.ThreadPullRequestsPanel,
  })),
);
const PreviewPanel = lazy(() =>
  import("../preview/PreviewPanel").then((module) => ({ default: module.PreviewPanel })),
);
const DiffPanel = lazy(() => import("../DiffPanel"));
const DevicePanel = lazy(() =>
  import("../device/DevicePanel").then((module) => ({ default: module.DevicePanel })),
);
const FilePreviewPanel = lazy(() => import("../files/FilePreviewPanel"));

type RightPanelTerminalProps = Omit<
  PersistentThreadTerminalPanelProps,
  "visible" | "threadRef" | "surface"
>;

interface RightPanelPullRequestProps {
  readonly capabilityKnown: boolean;
  readonly supported: boolean;
  readonly projectId: ProjectId | null;
  readonly pullRequests: ReadonlyArray<ThreadPullRequestLink>;
  readonly linkedPullRequest: ThreadLinkedPullRequest | null;
  readonly branchPullRequest: ThreadLinkedPullRequest | null | undefined;
  readonly onBack: (() => void) | undefined;
}

interface RightPanelFileProps {
  readonly projectId?: ProjectId | undefined;
  readonly projectName: string | null;
  readonly workspaceRoot: string | undefined;
  readonly availableEditors: ReadonlyArray<EditorId>;
  readonly pendingSurfaceIds: ReadonlySet<string>;
  readonly onOpenFile: (relativePath: string) => void;
  readonly onPendingChange: (relativePath: string, pending: boolean) => void;
}

function RightPanelFileSurfaceContent(props: {
  readonly surface: Extract<RightPanelSurface, { kind: "files" | "file" }>;
  readonly threadRef: ScopedThreadRef;
  readonly environmentId: EnvironmentId;
  readonly visible: boolean;
  readonly composerDraftTarget: ScopedThreadRef | DraftId;
  readonly keybindings: ResolvedKeybindingsConfig;
  readonly workspaceMutationId: string | null;
  readonly files: RightPanelFileProps;
}) {
  const { surface, threadRef, visible, files } = props;
  const sourceThreadRef = surface.kind === "file" ? (surface.sourceThreadRef ?? null) : null;
  const sourceThread = useQuietThreadShell(sourceThreadRef);
  const sourceProject = useProject(
    sourceThread?.projectId
      ? {
          environmentId: sourceThread.environmentId,
          projectId: sourceThread.projectId,
        }
      : null,
  );
  const sourceServerConfig = useAtomValue(
    serverEnvironment.configValueAtom(sourceThreadRef?.environmentId ?? null),
  );
  const sourceVisibleTurnItems = useQuietThreadVisibleTurnItems(sourceThreadRef);
  const sourceTurnDiffSummaries = useThreadCheckpointSummaries(sourceThreadRef);
  const effectiveWorkspaceMutationId = sourceThreadRef
    ? deriveWorkspaceMutationId(
        sourceVisibleTurnItems,
        sourceTurnDiffSummaries.at(-1)?.completedAt ?? null,
      )
    : props.workspaceMutationId;
  const attachment = surface.kind === "file" ? surface.attachment : undefined;
  const effectiveEnvironmentId = sourceThreadRef?.environmentId ?? props.environmentId;
  const effectiveWorkspaceRoot = sourceThreadRef
    ? (sourceThread?.worktreePath ?? sourceProject?.workspaceRoot)
    : files.workspaceRoot;
  const effectiveProjectName = sourceThreadRef ? (sourceProject?.title ?? "") : files.projectName;
  const effectiveProjectId = sourceThreadRef
    ? (sourceThread?.projectId ?? undefined)
    : files.projectId;
  const effectiveEditors = sourceThreadRef
    ? (sourceServerConfig?.availableEditors ?? [])
    : files.availableEditors;
  const effectiveRelativePath =
    surface.kind === "file" && surface.relativePath !== "." ? surface.relativePath : null;
  if (
    !attachment &&
    ((sourceThreadRef === null && effectiveProjectName === null) || !effectiveWorkspaceRoot)
  ) {
    return null;
  }
  return (
    <Suspense fallback={null}>
      <FilePreviewPanel
        key={`${effectiveEnvironmentId}:${
          attachment ? `attachment:${attachment.id}` : effectiveWorkspaceRoot
        }`}
        environmentId={effectiveEnvironmentId}
        cwd={effectiveWorkspaceRoot ?? ""}
        projectName={effectiveProjectName ?? ""}
        projectId={effectiveProjectId}
        threadRef={sourceThreadRef ?? threadRef}
        composerDraftTarget={props.composerDraftTarget}
        keybindings={props.keybindings}
        availableEditors={effectiveEditors}
        openInShortcutEnabled={visible}
        relativePath={effectiveRelativePath}
        {...(attachment ? { attachment } : {})}
        revealLine={surface.kind === "file" ? (surface.revealLine ?? null) : null}
        revealRequestId={surface.kind === "file" ? surface.revealRequestId : 0}
        onOpenFile={
          sourceThreadRef
            ? (relativePath) =>
                useRightPanelStore
                  .getState()
                  .openFile(threadRef, relativePath, undefined, sourceThreadRef)
            : files.onOpenFile
        }
        onNavigateFolder={(relativePath, folderTrail, keepSource) =>
          useRightPanelStore
            .getState()
            .navigateFolder(threadRef, surface.id, relativePath, folderTrail, keepSource)
        }
        folderTrail={surface.folderTrail}
        onPendingChange={files.onPendingChange}
        selectedFilePending={surface.kind === "file" && files.pendingSurfaceIds.has(surface.id)}
        workspaceMutationId={effectiveWorkspaceMutationId}
      />
    </Suspense>
  );
}

export function RightPanelSurfaceContent(props: {
  readonly surface: RightPanelSurface | null;
  readonly activeSurfaceId: string | null;
  readonly threadRef: ScopedThreadRef;
  readonly environmentId: EnvironmentId;
  readonly visible: boolean;
  readonly composerDraftTarget: ScopedThreadRef | DraftId;
  readonly keybindings: ResolvedKeybindingsConfig;
  readonly configuredPreviewUrls: ReadonlyArray<string>;
  readonly workspaceMutationId: string | null;
  readonly getShortcutContext: () => ShortcutMatchContext;
  readonly onSendAnnotation: (
    annotation: PreviewAnnotationPayload,
    image: ComposerImageAttachment | null,
  ) => void;
  readonly onCloseSurface: (surface: RightPanelSurface) => void;
  readonly terminal: RightPanelTerminalProps;
  readonly pullRequest: RightPanelPullRequestProps;
  readonly files: RightPanelFileProps;
  readonly sideChatParentPanel: SideChatParentPanel;
}) {
  const { surface, threadRef, visible, onCloseSurface } = props;
  if (surface === null) return null;
  switch (surface.kind) {
    case "preview":
      return (
        <Suspense fallback={null}>
          <PreviewPanel
            mode="embedded"
            threadRef={threadRef}
            tabId={surface.resourceId}
            configuredUrls={props.configuredPreviewUrls}
            visible={visible}
            onSendAnnotation={props.onSendAnnotation}
          />
        </Suspense>
      );
    case "terminal":
      return (
        <Suspense fallback={null}>
          <PersistentThreadTerminalPanel
            {...props.terminal}
            visible={visible}
            threadRef={threadRef}
            surface={surface}
          />
        </Suspense>
      );
    case "diff":
      return (
        <Suspense fallback={null}>
          <DiffPanel
            key={scopedThreadKey(threadRef)}
            mode="embedded"
            composerDraftTarget={props.composerDraftTarget}
            workspaceMutationId={props.workspaceMutationId}
            visible={visible}
          />
        </Suspense>
      );
    case "pull-request": {
      const pullRequest = props.pullRequest;
      if (!pullRequest.capabilityKnown) return <PullRequestDetailGhost />;
      if (!pullRequest.supported) {
        return (
          <PullRequestsUnavailableState
            title="Pull requests unavailable"
            error="Update this environment's Nabla server to browse pull requests."
          />
        );
      }
      return (
        <Suspense fallback={<PullRequestDetailGhost />}>
          <PullRequestDetailPanel
            getShortcutContext={props.getShortcutContext}
            shortcutsEnabled={visible && props.activeSurfaceId === surface.id}
            key={`${scopedThreadKey(threadRef)}:${surface.id}`}
            environmentId={props.environmentId}
            onSelectPullRequest={(reference) => {
              useRightPanelStore.getState().openPullRequest(threadRef, {
                projectId: reference.projectId,
                repository: reference.repository,
                number: reference.number,
                ...(reference.host ? { host: reference.host } : {}),
              });
            }}
            threadRef={threadRef}
            reference={{
              projectId: surface.projectId as ProjectId,
              ...(surface.host ? { host: surface.host } : {}),
              repository: surface.repository,
              number: surface.number,
            }}
            initialTab={surface.detailTab ?? "summary"}
            revealUrl={surface.revealUrl}
            onRevealSettled={(revealUrl) => {
              useRightPanelStore
                .getState()
                .settlePullRequestReveal(threadRef, surface.id, revealUrl);
            }}
            onTabChange={(tab) => {
              useRightPanelStore.getState().setPullRequestDetailTab(threadRef, surface.id, tab);
            }}
            context={pullRequestPanelContext(
              {
                projectId: pullRequest.projectId,
                pullRequests: pullRequest.pullRequests,
                linkedPullRequest: pullRequest.linkedPullRequest,
                branchPullRequest: pullRequest.branchPullRequest,
              },
              surface,
            )}
            composerDraftTarget={props.composerDraftTarget}
            onBack={pullRequest.onBack}
          />
        </Suspense>
      );
    }
    case "pull-requests":
      return (
        <Suspense fallback={null}>
          <ThreadPullRequestsPanel threadRef={threadRef} />
        </Suspense>
      );
    case "side-chat":
      // Not lazy: revealing a suspended tiptap editor tears down its view and crashes the composer.
      return (
        <SideChatPane
          key={surface.id}
          parentRef={threadRef}
          threadId={surface.threadId}
          parentPanel={props.sideChatParentPanel}
          onClose={() => onCloseSurface(surface)}
        />
      );
    case "nabla":
      // Not lazy either: an agent's conversation has a composer of its own.
      return (
        <NablaPanelContent
          view={surface.view}
          threadRef={threadRef}
          parentPanel={props.sideChatParentPanel}
        />
      );
    case "device":
      return (
        <Suspense fallback={null}>
          <DevicePanel
            mode="embedded"
            threadRef={threadRef}
            key={surface.id}
            surface={surface}
            visible={visible}
            onDismissSetup={() => {
              props.onCloseSurface(surface);
              useRightPanelStore.getState().show(threadRef);
            }}
          />
        </Suspense>
      );
    case "files":
    case "file":
      return (
        <RightPanelFileSurfaceContent
          surface={surface}
          threadRef={threadRef}
          environmentId={props.environmentId}
          visible={visible}
          composerDraftTarget={props.composerDraftTarget}
          keybindings={props.keybindings}
          workspaceMutationId={props.workspaceMutationId}
          files={props.files}
        />
      );
  }
}

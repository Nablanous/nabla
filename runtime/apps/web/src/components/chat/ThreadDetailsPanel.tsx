import type {
  EditorId,
  EnvironmentId,
  ProjectId,
  ProjectScript,
  ResolvedKeybindingsConfig,
  ThreadId,
} from "@nabla-engine/contracts";

import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { isScratchProject } from "@nabla-engine/client-runtime/state/projects";

import type { ComposerThreadTarget, DraftId } from "../../composerDraftStore";
import { useEngineProjectFileScripts } from "../../hooks/useEngineProjectFileScripts";
import { type EnvMode, type EnvironmentOption } from "../BranchToolbar.logic";
import { BranchToolbar } from "../BranchToolbar";
import BaseGitActionsControl from "../GitActionsControl";
import ProjectScriptsControl, {
  type NewProjectScriptInput,
  type ProjectScriptActionResult,
} from "../ProjectScriptsControl";
import { memo, type ComponentProps } from "react";
import { ThreadDetailsCard } from "./ThreadDetailsCard";
import { OpenInPicker } from "./OpenInPicker";
import { ThreadDetailsSection } from "./ThreadDetailsSection";
import { ThreadAutomationsPanel } from "./ThreadAutomationsPanel";
import { ThreadRelationshipsPanel } from "./ThreadRelationshipsControl";
import { ThreadServersPanel } from "./ThreadServersPanel";
import {
  ThreadDetailsContext,
  ThreadDetailsUsage,
  type ThreadDetailsUsageInput,
} from "./ThreadDetailsUsage";
import { NablaAgentsSection } from "../../nabla/agents/NablaAgentsSection";
import { useNablaEmbedded } from "../../nabla/nablaEmbedded";
import { useProject, useServerConfigs } from "../../state/entities";
import { ThreadDetailsThreadPrRows } from "./ThreadDetailsPrRows";

const GitActionsControl = memo(BaseGitActionsControl);

interface ThreadDetailsPanelProps extends Pick<
  ComponentProps<typeof ThreadDetailsCard>,
  "anchor" | "handle" | "inlineOpen"
> {
  forceNewWorktree?: boolean;
  environmentId: EnvironmentId;
  threadId: ThreadId;
  projectId: ProjectId;
  worktreePath: string | null;
  isServerThread: boolean;
  draftId?: DraftId;
  composerDraftTarget: ComposerThreadTarget;
  activeProjectName: string | undefined;
  activeProjectScripts: ReadonlyArray<ProjectScript> | undefined;
  preferredScriptId: string | null;
  keybindings: ResolvedKeybindingsConfig;
  availableEditors: ReadonlyArray<EditorId>;
  showOpenInPicker: boolean;
  openInShortcutEnabled: boolean;
  gitCwd: string | null;
  workspaceMutationId: string | null;
  isGitRepo: boolean;
  envLocked: boolean;
  availableEnvironments: readonly EnvironmentOption[];
  autoEnvironmentLabel?: string | undefined;
  onAutoEnvironment?: (() => void) | undefined;
  onEnvironmentChange?: (environmentId: EnvironmentId) => void;
  onEnvModeChange: (mode: EnvMode) => void;
  envMode: EnvMode;
  activeThreadBranchOverride?: string | null;
  onActiveThreadBranchOverrideChange?: (branch: string | null) => void;
  startFromOrigin: boolean;
  onStartFromOriginChange: (startFromOrigin: boolean) => void;
  onCheckoutPullRequestRequest?: (reference: string) => void;
  onComposerFocusRequest: () => void;
  onOpenChanges?: () => void;
  onRunProjectScript: (script: ProjectScript) => void;
  onAddProjectScript: (input: NewProjectScriptInput) => Promise<ProjectScriptActionResult>;
  onUpdateProjectScript: (
    scriptId: string,
    input: NewProjectScriptInput,
  ) => Promise<ProjectScriptActionResult>;
  onDeleteProjectScript: (scriptId: string) => Promise<ProjectScriptActionResult>;
  usage: ThreadDetailsUsageInput;
  /** Nabla: the card shows the thread's agents at work by themselves. */
  agentsOnly?: boolean;
}

// Every section shows whenever it has something to show; the card offers no item choices (D750).
export function ThreadDetailsPanel(props: ThreadDetailsPanelProps) {
  const insideNabla = useNablaEmbedded();
  const fileScripts = useEngineProjectFileScripts(
    props.environmentId,
    props.activeProjectScripts ? props.gitCwd : null,
  );
  const activeThreadRef = { environmentId: props.environmentId, threadId: props.threadId };
  const project = useProject(scopeProjectRef(props.environmentId, props.projectId));
  const serverConfig = useServerConfigs().get(props.environmentId);
  // A No project thread's folder sits inside the shared scratch root, so it must never get git.
  // Until the config and project load, a No project thread looks like any other folder.
  const offersGit =
    props.gitCwd !== null &&
    serverConfig !== undefined &&
    project !== null &&
    !isScratchProject(project, serverConfig.scratchWorkspaceRoot);
  const branchToolbarProps = {
    showGitControls: props.isGitRepo,
    environmentId: props.environmentId,
    threadId: props.threadId,
    projectId: props.projectId,
    worktreePath: props.worktreePath,
    isServerThread: props.isServerThread,
    ...(props.draftId ? { draftId: props.draftId } : {}),
    onEnvModeChange: props.onEnvModeChange,
    startFromOrigin: props.startFromOrigin,
    onStartFromOriginChange: props.onStartFromOriginChange,
    envMode: props.envMode,
    ...(props.activeThreadBranchOverride !== undefined
      ? { activeThreadBranchOverride: props.activeThreadBranchOverride }
      : {}),
    ...(props.onActiveThreadBranchOverrideChange
      ? { onActiveThreadBranchOverrideChange: props.onActiveThreadBranchOverrideChange }
      : {}),
    envLocked: props.envLocked,
    forceNewWorktree: props.forceNewWorktree ?? false,
    onComposerFocusRequest: props.onComposerFocusRequest,
    ...(props.onCheckoutPullRequestRequest
      ? { onCheckoutPullRequestRequest: props.onCheckoutPullRequestRequest }
      : {}),
  };

  return (
    <ThreadDetailsCard
      threadRef={{ environmentId: props.environmentId, threadId: props.threadId }}
      anchor={props.anchor}
      handle={props.handle}
      {...(props.inlineOpen !== undefined ? { inlineOpen: props.inlineOpen } : {})}
      contentKey={props.agentsOnly ? "agents" : ""}
    >
      {(density) => {
        const agents =
          insideNabla && props.isServerThread ? (
            <NablaAgentsSection
              environmentId={props.environmentId}
              threadId={props.threadId}
              alone={props.agentsOnly === true}
            />
          ) : null;
        if (props.agentsOnly) return agents;
        // Section flags follow the rows that will render, so no empty section steals the divider rule.
        const show = {
          // Nabla: inside its Chat tab the machine row is not shown (interface 6).
          environment: density === "full" && !insideNabla,
          openIn: density !== "essential" && props.showOpenInPicker,
          scripts: props.activeProjectScripts !== undefined,
          branch: offersGit && props.isGitRepo,
          // Without a branch selector, linked pull requests still need somewhere to show.
          pullRequests: !(offersGit && props.isGitRepo),
          git: offersGit && props.activeProjectName !== undefined,
        };
        return (
          <div className="group/details-items">
            {agents}
            {show.environment || show.openIn || show.scripts ? (
              <ThreadDetailsSection
                headingId="thread-details-workspace-heading"
                title="Workspace"
                separated={insideNabla}
                showHeading={false}
              >
                <div className="flex flex-col">
                  {show.environment ? (
                    <BranchToolbar
                      layout="panel"
                      panelSection="workspace"
                      availableEnvironments={props.availableEnvironments}
                      {...(props.onEnvironmentChange
                        ? { onEnvironmentChange: props.onEnvironmentChange }
                        : {})}
                      autoEnvironmentLabel={props.autoEnvironmentLabel}
                      onAutoEnvironment={props.onAutoEnvironment}
                      {...branchToolbarProps}
                    />
                  ) : null}

                  {show.openIn ? (
                    <OpenInPicker
                      keybindings={props.keybindings}
                      environmentId={props.environmentId}
                      availableEditors={props.availableEditors}
                      openInCwd={props.gitCwd}
                      enableShortcut={props.openInShortcutEnabled}
                      displayMode="panel"
                    />
                  ) : null}

                  {show.scripts && props.activeProjectScripts ? (
                    <ProjectScriptsControl
                      environmentId={props.environmentId}
                      displayMode="panel"
                      scripts={props.activeProjectScripts}
                      fileScripts={fileScripts}
                      preferredScriptId={props.preferredScriptId}
                      onRunScript={props.onRunProjectScript}
                      onAddScript={props.onAddProjectScript}
                      onUpdateScript={props.onUpdateProjectScript}
                      onDeleteScript={props.onDeleteProjectScript}
                    />
                  ) : null}
                </div>
              </ThreadDetailsSection>
            ) : null}

            {show.branch || show.pullRequests || show.git ? (
              <ThreadDetailsSection
                headingId="thread-details-version-control-heading"
                title="Version Control"
                showHeading={false}
                separated={density === "full"}
              >
                <div className="flex flex-col">
                  {show.branch ? (
                    <BranchToolbar layout="panel" panelSection="branch" {...branchToolbarProps} />
                  ) : null}
                  {show.pullRequests ? (
                    <ThreadDetailsThreadPrRows
                      threadRef={activeThreadRef}
                      project={project}
                      composerTarget={props.composerDraftTarget}
                    />
                  ) : null}
                  {show.git && props.gitCwd ? (
                    <GitActionsControl
                      compact={density !== "full"}
                      showActions
                      showChanges
                      gitCwd={props.gitCwd}
                      workspaceMutationId={props.workspaceMutationId}
                      activeThreadRef={activeThreadRef}
                      {...(props.draftId ? { draftId: props.draftId } : {})}
                      {...(props.onOpenChanges ? { onOpenChanges: props.onOpenChanges } : {})}
                    />
                  ) : null}
                </div>
              </ThreadDetailsSection>
            ) : null}

            {density === "full" && !props.draftId ? (
              <ThreadServersPanel environmentId={props.environmentId} threadId={props.threadId} />
            ) : null}

            {density === "full" && !props.draftId ? (
              <ThreadAutomationsPanel
                environmentId={props.environmentId}
                threadId={props.threadId}
              />
            ) : null}

            {density === "full" && !props.draftId ? (
              <ThreadRelationshipsPanel
                environmentId={props.environmentId}
                threadId={props.threadId}
                showLineage
                showSideChats
                agentsElsewhere={insideNabla}
              />
            ) : null}

            <ThreadDetailsUsage {...props.usage} />

            {props.usage.contextWindow ? (
              <ThreadDetailsContext usage={props.usage.contextWindow} />
            ) : null}

            {/* Shown only while no section above has content, so the card never opens blank. */}
            <p className="px-4 py-3 text-xs text-muted-foreground group-has-[>section>:last-child:not(:empty)]/details-items:hidden">
              Nothing to show yet.
            </p>
          </div>
        );
      }}
    </ThreadDetailsCard>
  );
}

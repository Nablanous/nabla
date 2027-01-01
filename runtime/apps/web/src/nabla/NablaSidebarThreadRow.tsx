import { useAtomMount } from "@effect/atom-react";
import { scopeThreadRef, scopedThreadKey } from "@nabla-engine/client-runtime/environment";
import { resolveThreadProviderStack } from "@nabla-engine/client-runtime/state/models";
import { providerInstanceInitials } from "@nabla-engine/client-runtime/state/provider-instance-display";
import type { EnvironmentProject } from "@nabla-engine/client-runtime/state/shell";
import { asLaunchingThread } from "@nabla-engine/client-runtime/state/thread-inbox";
import {
  resolveThreadCurrentPullRequestLink,
  resolveThreadPullRequestBadge,
} from "@nabla-engine/client-runtime/thread-pull-requests";
import {
  AuthOrchestrationOperateScope,
  PROVIDER_DISPLAY_NAMES,
  ProviderDriverKind,
  type EnvironmentId,
  type EnvironmentMachineKind,
  type NablaEngineAgent,
  type ProviderInstanceId,
  type ScopedThreadRef,
} from "@nabla-engine/contracts";
import { useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import {
  AlarmClockOffIcon,
  ArrowRightLeftIcon,
  CircleAlertIcon,
  CircleCheckIcon,
  GitBranchIcon,
  PinIcon,
  PinOffIcon,
  SquarePenIcon,
  TerminalIcon,
  Undo2Icon,
  XIcon,
} from "lucide-react";
import {
  memo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type KeyboardEventHandler,
  type MouseEvent as ReactMouseEvent,
  type MouseEventHandler,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";

import { resolveLocalCheckoutBranchMismatch } from "../components/BranchToolbar.logic";
import { EnvironmentMachineIcon } from "../components/EnvironmentMachineIcon";
import { ProjectFavicon, type ProjectFaviconProject } from "../components/ProjectFavicon";
import {
  animateSidebarLayoutChanges,
  hasUnseenCompletion,
  resolveSidebarRowAccessibility,
  resolveSidebarRowStatus,
  resolveThreadLastVisitedAt,
  setFileDragActive,
  type SidebarDropVerb,
  type SidebarThreadStatus,
  useRetainedValue,
  useSidebarRowSubscriptionLease,
  withoutRemovedCheckout,
} from "../components/Sidebar.logic";
import { ThreadHoverCard, ThreadHoverCardPopup } from "../components/ThreadHoverCard";
import {
  prStatusIndicator,
  terminalStatusFromRunningIds,
  ThreadPullRequestBadgeControl,
  ThreadPullRequestsMiniList,
  ThreadTerminalStatusButton,
  useLinkedThreadPullRequest,
  type TerminalStatusIndicator,
} from "../components/ThreadStatusIndicators";
import { ProviderInstanceIcon } from "../components/chat/ProviderInstanceIcon";
import { getTriggerDisplayModelName } from "../components/chat/providerIconUtils";
import { makeWorkspaceFileDropHandlers } from "../components/chat/workspaceFileDrop";
import {
  draftPenClassName,
  SIDEBAR_SORTABLE_DRAG_DISABLED,
  type SidebarProviderEntry,
  type SidebarSweepAction,
} from "./sidebarThreadRowSwap";
import { InlineButton } from "../components/ui/button";
import { Kbd } from "../components/ui/kbd";
import { MiddleTruncate } from "../components/ui/middle-truncate";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { type ComposerThreadDraftState, useThreadHasUnsentDraft } from "../composerDraftStore";
import { useSupportsMultiplePullRequests } from "../hooks/useSupportsMultiplePullRequests";
import { useOpenPrLink } from "../lib/openPullRequestLink";
import { cn } from "../lib/utils";
import { shouldShowInstanceBadge } from "../providerInstances";
import { useRightPanelStore } from "../rightPanelStore";
import { useSplitPaneStore } from "../splitPaneStore";
import { useThreadShell } from "../state/entities";
import {
  useEnvironmentIdentities,
  useEnvironmentMachines,
  usePrimaryEnvironmentId,
} from "../state/environments";
import { useEnvironmentQuery } from "../state/query";
import { readEnvironmentScope, useEnvironmentScope } from "../state/session";
import { useThreadRunningTerminalIds } from "../state/terminalSessions";
import { vcsBranchRevalidation, vcsEnvironment } from "../state/vcs";
import { textDirection } from "../textDirection";
import { useThreadSelectionStore } from "../threadSelectionStore";
import { parseTimestampDate } from "../timestampFormat";
import type { SidebarThreadSummary } from "../types";
import { useUiStateStore } from "../uiStateStore";
import { AgentFace, AgentModelLine } from "./AgentFace";
import {
  nablaAgentNameForInstance,
  nablaGoneAgentModelName,
  nablaRowLines,
  nablaRowTeam,
  nablaRowTitle,
  nablaThreadAgent,
  nablaThreadAgentName,
  type NablaAgentIdentity,
} from "./agentNames";
import { SCRATCH_PROJECT_TITLE } from "../components/settings/ProjectSettingsPanel.logic";
import { NablaEnvironmentBadge } from "./NablaEnvironmentBadge";
import { NablaRowEnd, NablaRowStatus } from "./NablaRowStatus";
import { NablaStateWord } from "./NablaStateWord";
import { nablaThreadState } from "./nablaThreadState";
import { unlistedModelLabel } from "./unlistedModel";
import "./nablaSidebar.css";

const SIDEBAR_SORTABLE_DRAG_ENABLED = { draggable: false } as const;
const CLAUDE_DRIVER_KIND = ProviderDriverKind.make("claudeAgent");
const CLAUDE_INSTANCE_ID = "claudeAgent";

function humanizeInstanceId(value: string): string {
  return value
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/[_-]+/g, " ")
    .trim()
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

/** Resolves a thread's provider driver kind for its logo, even without live entries. */
export function resolveNablaRowDriverKind(
  modelInstanceId: ProviderInstanceId,
  providerEntry: SidebarProviderEntry | null,
  agent: NablaAgentIdentity | null,
): ProviderDriverKind | null {
  if (providerEntry !== null) return providerEntry.driverKind;
  if (agent?.driverKind != null) return agent.driverKind;
  if (Object.hasOwn(PROVIDER_DISPLAY_NAMES, modelInstanceId)) {
    return ProviderDriverKind.make(modelInstanceId);
  }
  return null;
}

/** Resolves the bold Line 1 agent or provider label for a Nabla sidebar row. */
export function resolveNablaRowAgentName(
  modelInstanceId: ProviderInstanceId,
  providerEntry: SidebarProviderEntry | null,
  agent: NablaAgentIdentity | null,
  runtimeProviderName?: string | null,
): string {
  if (agent !== null) return agent.name;
  if (providerEntry !== null) {
    if (
      providerEntry.driverKind === CLAUDE_DRIVER_KIND &&
      providerEntry.instanceId === CLAUDE_INSTANCE_ID &&
      providerEntry.displayName === "Claude"
    ) {
      return "Claude Code";
    }
    return providerEntry.displayName;
  }
  if (modelInstanceId === CLAUDE_INSTANCE_ID) return "Claude Code";
  if (Object.hasOwn(PROVIDER_DISPLAY_NAMES, modelInstanceId)) {
    return PROVIDER_DISPLAY_NAMES[ProviderDriverKind.make(modelInstanceId)] ?? modelInstanceId;
  }
  const trimmedRuntime = runtimeProviderName?.trim();
  if (trimmedRuntime) return trimmedRuntime;
  return humanizeInstanceId(modelInstanceId) || modelInstanceId;
}

const RESTING_SURFACE = "bg-transparent hover:bg-sidebar-row-hover";

/** An open chat's row, whatever kind of chat it is: one size, and a surface for the open one only. */
export function nablaChatRowClass(active: boolean, surface = RESTING_SURFACE) {
  return cn(
    "group/sidebar-row relative flex w-full cursor-pointer items-center gap-2.5 overflow-hidden rounded-md px-2.5 py-2 text-left text-sidebar-foreground outline-none select-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
    active ? "bg-sidebar-row-active" : surface,
  );
}

/** Who answers in a chat, in the rows' 32px column: an agent's face, or a program's bare logo. */
export function NablaRowFace(props: {
  readonly agent: NablaAgentIdentity | null;
  readonly name: string;
  readonly driverKind: ProviderDriverKind | null;
  readonly entry: SidebarProviderEntry | null;
}) {
  const { agent, driverKind, entry, name } = props;
  // A team's picture holds up to three faces, so it reaches 2px past the column.
  if (agent !== null) return <AgentFace agent={agent} size={agent.kind === "team" ? 36 : 32} />;
  if (driverKind === null) {
    return (
      <span className="text-2xs leading-none font-semibold uppercase">
        {providerInstanceInitials(name) || "?"}
      </span>
    );
  }
  return (
    <ProviderInstanceIcon
      driverKind={driverKind}
      displayName={name}
      accentColor={entry?.accentColor}
      acpRegistryAgentId={entry?.acpRegistryAgentId}
      acpRegistryIconUrl={entry?.acpRegistryIconUrl}
      showBadge={false}
      iconClassName="size-5.5"
    />
  );
}

/**
 * What the row of an open chat says, wherever the chat runs and whether or not it has started: who
 * answers, by picture and name, how it stands at the end, what it is about, and one quiet line.
 */
export function NablaChatRowContent(props: {
  readonly face: ReactNode;
  readonly name: string;
  /** Beside the name: a pin, or the pen of words not sent yet. */
  readonly marks?: ReactNode;
  readonly end: ReactNode;
  readonly title: string;
  readonly unread?: boolean;
  readonly titleBusy?: boolean;
  /** Stands in the title's place while the chat is renamed. */
  readonly titleInput?: ReactNode;
  /** The quiet line, or null when the lines above say it all (`nablaRowLines`). */
  readonly note: ReactNode;
}) {
  const { end, face, marks, name, note, title, titleBusy = false, titleInput, unread } = props;
  const alone = titleInput === undefined && !titleBusy && nablaRowTitle(title, name) === null;
  return (
    <>
      <span
        aria-hidden
        data-testid="nabla-row-avatar"
        className="relative flex size-8 shrink-0 items-center justify-center text-sidebar-foreground"
      >
        {face}
      </span>
      <div className="flex min-w-0 flex-1 flex-col justify-center">
        <div className="relative flex h-4 min-w-0 items-center gap-1.5">
          <span
            data-testid="nabla-row-agent"
            data-nabla-row-agent=""
            data-unread={alone && unread ? "true" : undefined}
            className="min-w-0 truncate text-xs leading-4 font-medium"
          >
            {name}
          </span>
          {marks}
          {end}
        </div>
        {alone ? null : (
          <div className="flex min-w-0 items-center gap-1.5">
            {titleInput ?? (
              <span
                data-testid="nabla-row-title"
                data-nabla-row-title=""
                data-unread={unread ? "true" : undefined}
                dir={textDirection(title)}
                className={cn(
                  "min-w-0 flex-1 truncate font-normal text-sidebar-foreground",
                  titleBusy && "opacity-55",
                )}
              >
                {title}
              </span>
            )}
            {titleBusy ? (
              <span role="status" className="sr-only">
                Regenerating title
              </span>
            ) : null}
          </div>
        )}
        {note === null ? null : (
          <div
            data-testid="nabla-row-meta"
            data-nabla-row-meta=""
            className="flex h-4 min-w-0 items-center gap-1 text-sidebar-muted-foreground"
          >
            {note}
          </div>
        )}
      </div>
    </>
  );
}

/** A chat not started yet: the row it will have, with `Draft` where its time is going to stand. */
export function NablaDraftRow(props: {
  readonly draftId: string;
  readonly composer: Pick<ComposerThreadDraftState, "activeProvider" | "modelSelectionByProvider">;
  readonly environmentId: EnvironmentId;
  readonly agent: NablaAgentIdentity | null;
  readonly entries: ReadonlyMap<string, SidebarProviderEntry> | undefined;
  readonly title: string;
  readonly accessibility: ReturnType<typeof resolveSidebarRowAccessibility>;
  readonly active: boolean;
  readonly onClick: () => void;
  readonly onContextMenu: MouseEventHandler;
  readonly onKeyDown: KeyboardEventHandler;
  readonly onDiscard: MouseEventHandler;
}) {
  const { accessibility, active, agent, composer, environmentId, title } = props;
  const here = usePrimaryEnvironmentId();
  const machine = useEnvironmentMachines().get(environmentId) ?? "server";
  const computer = useEnvironmentIdentities().find(
    (known) => known.environmentId === environmentId,
  );
  const remote = here !== null && environmentId !== here;
  const { activeProvider, modelSelectionByProvider } = composer;
  // Null until a model is picked, by the person or from the last chat.
  const instanceId =
    activeProvider === null
      ? null
      : (modelSelectionByProvider[activeProvider]?.instanceId ?? activeProvider);
  const entry = (instanceId && props.entries?.get(instanceId)) || null;
  const name =
    instanceId === null ? "New thread" : resolveNablaRowAgentName(instanceId, entry, agent);
  const team = agent?.teamName;
  const rowTeam = nablaRowTeam(team, title, name);
  const namedComputer = !team || remote ? computer : undefined;
  const note =
    rowTeam === null && namedComputer === undefined ? null : (
      <>
        {rowTeam === null ? null : <span className="min-w-0 truncate">{rowTeam}</span>}
        {namedComputer ? (
          <NablaEnvironmentBadge
            label={namedComputer.label}
            machine={machine}
            isRemote={remote}
            className="max-w-full min-w-0 shrink"
          />
        ) : null}
      </>
    );
  return (
    <li
      className="list-none py-0.5"
      data-nabla-thread-item=""
      {...nablaRowLines(nablaRowTitle(title, name) !== null, note !== null)}
    >
      <div
        role="button"
        tabIndex={0}
        data-sidebar-row={`draft:${props.draftId}`}
        data-testid="sidebar-draft-row"
        data-nabla-thread-row=""
        data-active={active ? "true" : undefined}
        aria-label={accessibility.label}
        aria-current={accessibility.current}
        className={nablaChatRowClass(active)}
        onClick={props.onClick}
        onContextMenu={props.onContextMenu}
        onKeyDown={props.onKeyDown}
      >
        <NablaChatRowContent
          face={
            instanceId === null ? (
              <SquarePenIcon className="size-5 text-sidebar-muted-foreground" />
            ) : (
              <NablaRowFace
                agent={agent}
                name={name}
                driverKind={resolveNablaRowDriverKind(instanceId, entry, agent)}
                entry={entry}
              />
            )
          }
          name={name}
          end={
            <NablaRowEnd
              action={{
                name: "Discard draft",
                word: "Discard",
                icon: XIcon,
                onClick: props.onDiscard,
              }}
            >
              <NablaStateWord word="Draft" />
            </NablaRowEnd>
          }
          title={title}
          note={note}
        />
      </div>
    </li>
  );
}

function terminalProcessLabel(count: number): string {
  return `${count} terminal ${count === 1 ? "process" : "processes"} running`;
}

const dropVerbBadge: Record<SidebarDropVerb, ReactNode> = {
  pin: (
    <>
      <PinIcon aria-hidden className="size-3" />
      Pin
    </>
  ),
  unpin: (
    <>
      <PinOffIcon aria-hidden className="size-3" />
      Unpin
    </>
  ),
  settle: (
    <>
      <CircleCheckIcon aria-hidden className="size-3" />
      Settle
    </>
  ),
  unsettle: (
    <>
      <Undo2Icon aria-hidden className="size-3" />
      Un-settle
    </>
  ),
  wake: (
    <>
      <AlarmClockOffIcon aria-hidden className="size-3" />
      Wake
    </>
  ),
};

function ThreadRenameInput(props: {
  title: string;
  onTitleChange: (title: string) => void;
  onCommit: () => void;
  onCancel: () => void;
}) {
  const settledRef = useRef(false);
  const handleKeyDown = (event: ReactKeyboardEvent<HTMLInputElement>) => {
    event.stopPropagation();
    if (event.nativeEvent.isComposing || event.keyCode === 229) return;
    if (event.key === "Enter") {
      event.preventDefault();
      settledRef.current = true;
      props.onCommit();
    } else if (event.key === "Escape") {
      event.preventDefault();
      settledRef.current = true;
      props.onCancel();
    }
  };
  return (
    <input
      autoFocus
      value={props.title}
      dir="auto"
      aria-label="Thread title"
      onChange={(event) => props.onTitleChange(event.target.value)}
      onFocus={(event) => event.currentTarget.select()}
      onKeyDown={handleKeyDown}
      onBlur={() => {
        if (!settledRef.current) props.onCommit();
      }}
      onClick={(event) => event.stopPropagation()}
      onDoubleClick={(event) => event.stopPropagation()}
      className="-mx-1 min-w-0 flex-1 rounded-sm bg-card px-1 text-sm font-medium text-card-foreground outline-none ring-1 ring-inset ring-input focus:ring-foreground"
    />
  );
}

function NablaRowHoverCard({
  thread,
  project,
  projectDisplayName,
  environmentLabel,
  environmentMachine,
  providerEntry,
  providerEntryByInstanceId,
  nablaAgents,
  showInstanceBadge,
  modelInstanceId,
  modelLabel,
  branchMismatch,
  terminalStatus,
  terminalProcessCount,
}: {
  thread: SidebarThreadSummary;
  project: ProjectFaviconProject | null;
  projectDisplayName: string | null;
  environmentLabel: string | null;
  environmentMachine: EnvironmentMachineKind;
  providerEntry: SidebarProviderEntry | null;
  providerEntryByInstanceId: ReadonlyMap<string, SidebarProviderEntry>;
  nablaAgents: ReadonlyArray<NablaEngineAgent> | undefined;
  showInstanceBadge: boolean;
  modelInstanceId: ProviderInstanceId;
  modelLabel: string;
  branchMismatch: { threadBranch: string; currentBranch: string } | null;
  terminalStatus: TerminalStatusIndicator | null;
  terminalProcessCount: number;
}) {
  const agent = nablaThreadAgent(thread, providerEntryByInstanceId, nablaAgents);
  const driverKind = resolveNablaRowDriverKind(modelInstanceId, providerEntry, agent);
  // Before the hook below, so `agent` stays cached (see nablaThreadAgentName).
  const agentModel =
    agent !== null && providerEntry === null
      ? nablaGoneAgentModelName(
          agent,
          thread.modelSelection.model,
          providerEntryByInstanceId.values(),
        )
      : modelLabel;
  const previousProviderNames = thread.providerInstanceHistory
    .filter((instanceId) => instanceId !== modelInstanceId)
    .map((instanceId) => {
      const entry = providerEntryByInstanceId.get(instanceId);
      return (
        nablaAgentNameForInstance(instanceId, entry, nablaAgents) ??
        entry?.displayName ??
        instanceId
      );
    });
  const supportsMultiplePullRequests = useSupportsMultiplePullRequests(thread.environmentId);
  return (
    <ThreadHoverCardPopup side="right" align="start" sideOffset={4}>
      <ThreadHoverCard
        title={thread.title}
        footer={
          supportsMultiplePullRequests && thread.pullRequests.length > 0 ? (
            <div className="border-t border-border/60 pt-2 pl-0.5 text-xs text-muted-foreground">
              <ThreadPullRequestsMiniList pullRequests={thread.pullRequests} />
            </div>
          ) : null
        }
      >
        {projectDisplayName ? (
          <div className="flex min-w-0 items-start gap-2">
            {project ? (
              <ProjectFavicon project={project} className="mt-0.5 size-3 shrink-0" />
            ) : null}
            <div className="min-w-0 wrap-anywhere text-foreground/75">{projectDisplayName}</div>
          </div>
        ) : null}
        {environmentLabel ? (
          <div className="flex min-w-0 items-start gap-2">
            <EnvironmentMachineIcon
              kind={environmentMachine}
              className="mt-0.5 size-3 shrink-0 stroke-muted-foreground"
            />
            <div className="min-w-0 wrap-anywhere text-foreground/75">{environmentLabel}</div>
          </div>
        ) : null}
        {thread.branch ? (
          <div className="flex min-w-0 items-center gap-2">
            <GitBranchIcon className="size-3 shrink-0 stroke-muted-foreground" />
            <MiddleTruncate value={thread.branch} className="flex" />
          </div>
        ) : null}
        {branchMismatch ? (
          <div className="flex min-w-0 items-start gap-2 text-warning">
            <CircleAlertIcon aria-hidden className="mt-0.5 size-3 shrink-0 stroke-current" />
            <div className="min-w-0 flex-1 wrap-break-word">
              You're currently checked out on another branch.
            </div>
          </div>
        ) : null}
        {agent !== null ? (
          <div className="flex min-w-0 items-start gap-2 text-foreground/75">
            {/* Centred on the 12px icons of the other lines. */}
            <AgentFace agent={agent} size={16} className="-mx-0.5 mt-px" />
            <AgentModelLine agent={agent} model={agentModel} />
          </div>
        ) : driverKind ? (
          <div className="flex min-w-0 items-start gap-2">
            <ProviderInstanceIcon
              driverKind={driverKind}
              displayName={
                providerEntry?.displayName ?? thread.runtime?.providerName ?? modelInstanceId
              }
              accentColor={providerEntry?.accentColor}
              acpRegistryAgentId={providerEntry?.acpRegistryAgentId}
              acpRegistryIconUrl={providerEntry?.acpRegistryIconUrl}
              showBadge={showInstanceBadge && providerEntry?.accentColor !== undefined}
              badgeContent="none"
              badgeClassName="h-2 min-w-2 px-0"
              iconClassName="mt-0.5 size-3 shrink-0 grayscale opacity-60"
            />
            <div className="min-w-0 wrap-anywhere text-foreground/75">
              {showInstanceBadge && providerEntry
                ? `${modelLabel} · ${providerEntry.displayName}`
                : modelLabel}
            </div>
          </div>
        ) : null}
        {previousProviderNames.length > 0 ? (
          <div className="flex min-w-0 items-start gap-2">
            <ArrowRightLeftIcon className="mt-0.5 size-3 shrink-0 stroke-muted-foreground" />
            <div className="min-w-0 wrap-anywhere text-foreground/75">
              Handed off from {previousProviderNames.join(", ")}
            </div>
          </div>
        ) : null}
        {terminalStatus ? (
          <div className="flex min-w-0 items-center gap-2">
            <TerminalIcon
              aria-hidden
              className={cn("size-3 shrink-0", terminalStatus.colorClass)}
            />
            <div className="min-w-0 truncate text-foreground/75">
              {terminalProcessLabel(terminalProcessCount)}
            </div>
          </div>
        ) : null}
        {thread.runtime?.lastError ? (
          <div
            className={cn(
              "flex min-w-0 items-center gap-2",
              thread.runtime.lastErrorClass === "usage_limit" ? "text-warning" : "text-error",
            )}
          >
            <CircleAlertIcon className="size-3 shrink-0 stroke-current" />
            <div className="min-w-0 truncate">
              {thread.runtime.lastErrorClass === "usage_limit"
                ? "Usage limit reached"
                : "Error occurred"}
            </div>
          </div>
        ) : null}
      </ThreadHoverCard>
    </ThreadHoverCardPopup>
  );
}

type SortableBag = Pick<
  ReturnType<typeof useSortable>,
  "listeners" | "setNodeRef" | "transform" | "transition" | "isDragging"
>;

interface NablaSidebarThreadRowProps {
  thread: SidebarThreadSummary;
  settlementSupported: boolean;
  pinningSupported: boolean;
  isPinned: boolean;
  sortable?: SortableBag | undefined;
  dropVerb: SidebarDropVerb | null;
  dragOverPinned: boolean;
  sweepAction: SidebarSweepAction | null;
  wokeAt: string | null;
  isActive: boolean;
  revealRef?: ((row: HTMLElement, threadKey: string) => (() => void) | undefined) | undefined;
  isRouteThread: boolean;
  readOpensPullRequestsInRightPanel: () => boolean;
  jumpLabel: string | null;
  environmentLabel: string | null;
  environmentMachine: EnvironmentMachineKind;
  isRemoteEnvironment?: boolean;
  scratchMachineLabel: string | null;
  project: EnvironmentProject | null;
  projectDisplayName: string | null;
  providerEntryByInstanceId: ReadonlyMap<string, SidebarProviderEntry>;
  nablaAgents?: ReadonlyArray<NablaEngineAgent> | undefined;
  onThreadClick: (event: ReactMouseEvent, threadRef: ScopedThreadRef) => void;
  onThreadActivate: (threadRef: ScopedThreadRef) => void;
  onStartRename: (threadRef: ScopedThreadRef, title: string) => void;
  onRenameTitleChange: (title: string) => void;
  onCommitRename: (threadRef: ScopedThreadRef, title: string) => void;
  onCancelRename: () => void;
  isRenaming: boolean;
  renamingTitle: string;
  onContextMenu: (threadRef: ScopedThreadRef, position: { x: number; y: number }) => void;
  onSettle: (threadRef: ScopedThreadRef) => void;
  onActionSweepStart: (
    threadRef: ScopedThreadRef,
    action: SidebarSweepAction,
    nativeEvent: PointerEvent,
  ) => void;
  onUnpin: (threadRef: ScopedThreadRef) => void;
  onFileDropThreads?: ((threadRef: ScopedThreadRef, files: File[]) => void) | undefined;
}

/**
 * Sortable wrapper for Nabla's avatar-first 3-line sidebar row. Mirrors `SortableThreadRow` so
 * dnd-kit sorting and live per-row shell subscriptions behave identically inside Nabla.
 */
export function SortableNablaSidebarThreadRow(
  props: Omit<NablaSidebarThreadRowProps, "sortable"> & {
    sortableId: string;
    sortableDisabled: boolean;
    contextDrag: boolean;
  },
) {
  const { sortableId, sortableDisabled, contextDrag, ...rowProps } = props;
  const canOperateThread = useEnvironmentScope(
    rowProps.thread.environmentId,
    AuthOrchestrationOperateScope,
  );
  const { listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: sortableId,
    disabled:
      sortableDisabled || !canOperateThread
        ? SIDEBAR_SORTABLE_DRAG_DISABLED
        : SIDEBAR_SORTABLE_DRAG_ENABLED,
    animateLayoutChanges: animateSidebarLayoutChanges,
  });
  const bag: SortableBag = {
    listeners,
    setNodeRef,
    transform: contextDrag ? null : transform,
    transition: contextDrag && isDragging ? "transform 150ms ease-out" : transition,
    isDragging: isDragging && !contextDrag,
  };
  const liveThread = useThreadShell(
    scopeThreadRef(rowProps.thread.environmentId, rowProps.thread.id),
  );
  const thread =
    liveThread === null
      ? rowProps.thread
      : rowProps.thread.runtime !== null
        ? asLaunchingThread(liveThread)
        : liveThread;
  return <NablaSidebarThreadRow {...rowProps} thread={thread} sortable={bag} />;
}

function statusAccessibilityLabel(
  status: SidebarThreadStatus | null,
  isWoke: boolean,
  isUnread: boolean,
  goalActive: boolean,
): string | null {
  if (status === "preparing") return "Setting up";
  if (status === "working") return goalActive ? "Goal" : "Working";
  if (status === "waiting") return "Waiting";
  if (status === "approval") return "Approval";
  if (status === "input") return "Input";
  if (status === "request") return "Request";
  if (status === "limited") return "Limited";
  if (status === "failed") return "Failed";
  if (isWoke) return "Woke";
  if (isUnread) return "Done";
  return null;
}

/**
 * Nabla's avatar-first 3-line sidebar thread row (DE2): a 32px face with its harness's
 * logo, or a default agent's bare logo; bold agent name + its state or time (swapping to Settle on
 * hover), thread title, and a muted line of the team or device.
 */
const NablaSidebarThreadRow = memo(function NablaSidebarThreadRow(
  props: NablaSidebarThreadRowProps,
) {
  // The composer and hover card name a No project thread with one constant (D697).
  const projectDisplayName = props.project?.isScratch
    ? SCRATCH_PROJECT_TITLE
    : props.projectDisplayName;
  const {
    isRenaming,
    onActionSweepStart,
    onCancelRename,
    onCommitRename,
    onContextMenu,
    onFileDropThreads,
    onRenameTitleChange,
    onSettle,
    onStartRename,
    onThreadActivate,
    onThreadClick,
    onUnpin,
    readOpensPullRequestsInRightPanel,
    renamingTitle,
    thread,
  } = props;
  const threadRef = scopeThreadRef(thread.environmentId, thread.id);
  const threadKey = scopedThreadKey(threadRef);
  const canOperateThread = useEnvironmentScope(thread.environmentId, AuthOrchestrationOperateScope);
  const canSettleThread = props.settlementSupported && canOperateThread;
  const { leaseLiveStatus, rowRef: leaseRowRef } = useSidebarRowSubscriptionLease(props.isActive);
  const { revealRef } = props;
  const rowRef = (row: HTMLElement | null) => {
    const stopReveal = row === null ? undefined : revealRef?.(row, threadKey);
    const releaseLease = leaseRowRef(row);
    if (!stopReveal) return releaseLease;
    return () => {
      stopReveal();
      releaseLease?.();
    };
  };
  const isRegeneratingTitle = thread.titleRegeneration != null;
  const localLastVisitedAt = useUiStateStore((state) => state.threadLastVisitedAtById[threadKey]);
  const lastVisitedAt = resolveThreadLastVisitedAt(thread.lastVisitedAt, localLastVisitedAt);
  const isSelected = useThreadSelectionStore((state) => state.selectedThreadKeys.has(threadKey));
  const isSplitOpen = useSplitPaneStore((state) =>
    state.panes.some((pane) => pane.kind === "thread" && pane.id === threadKey),
  );
  const openPrLink = useOpenPrLink();
  const runningTerminalIds = useThreadRunningTerminalIds({
    environmentId: thread.environmentId,
    threadId: thread.id,
  });
  const terminalStatus = terminalStatusFromRunningIds(runningTerminalIds);
  const terminalProcessCount = runningTerminalIds.length;
  const hasUnsentDraft = useThreadHasUnsentDraft(threadRef) && !props.isRouteThread;

  const gitCwd = thread.worktreePath ?? props.project?.workspaceRoot ?? null;
  const linkedPullRequestStatus = useLinkedThreadPullRequest(
    thread.environmentId,
    thread.linkedPullRequest,
    leaseLiveStatus,
    thread.pullRequests,
    thread.branchPullRequest,
  );
  const branchTarget =
    leaseLiveStatus && (thread.branch != null || thread.worktreePath !== null) && gitCwd !== null
      ? { environmentId: thread.environmentId, cwd: gitCwd }
      : null;
  const gitStatus = useEnvironmentQuery(
    branchTarget === null
      ? null
      : vcsEnvironment.branch({
          environmentId: branchTarget.environmentId,
          input: { cwd: branchTarget.cwd },
        }),
  );
  useAtomMount(vcsBranchRevalidation(branchTarget));
  const visibleGitStatus = useRetainedValue(
    JSON.stringify([thread.environmentId, gitCwd]),
    gitStatus.data,
  );
  const checkoutThread = withoutRemovedCheckout(thread, visibleGitStatus);
  const pr = linkedPullRequestStatus?.pr ?? null;
  const supportsMultiplePullRequests = useSupportsMultiplePullRequests(thread.environmentId);
  const currentLinkedPr = supportsMultiplePullRequests
    ? resolveThreadCurrentPullRequestLink(thread.pullRequests)
    : null;

  const isUnread = hasUnseenCompletion({ ...thread, lastVisitedAt });
  const status = resolveSidebarRowStatus({ ...thread, lastVisitedAt });
  const lastVisitedDate = lastVisitedAt === undefined ? null : parseTimestampDate(lastVisitedAt);
  const wokeAtDate = props.wokeAt === null ? null : parseTimestampDate(props.wokeAt);
  const isWoke =
    wokeAtDate !== null &&
    (lastVisitedDate === null || lastVisitedDate < wokeAtDate) &&
    thread.settledOverride !== "settled";

  const branchMismatch = resolveLocalCheckoutBranchMismatch({
    effectiveEnvMode: thread.worktreePath === null ? "local" : "worktree",
    activeWorktreePath: thread.worktreePath,
    activeThreadBranch: thread.branch,
    currentGitBranch: visibleGitStatus?.refName ?? null,
  });
  const prStatus = prStatusIndicator(pr, linkedPullRequestStatus?.sourceControlProvider);

  const stack = resolveThreadProviderStack(thread);
  const modelInstanceId = stack[stack.length - 1]!;
  const providerEntry = props.providerEntryByInstanceId.get(modelInstanceId) ?? null;
  const showInstanceBadge =
    providerEntry !== null &&
    shouldShowInstanceBadge(providerEntry, props.providerEntryByInstanceId.values());
  const selectedModel = providerEntry?.models.find(
    (model) => model.slug === thread.modelSelection.model,
  );
  const modelLabel = selectedModel
    ? getTriggerDisplayModelName(selectedModel, providerEntry?.driverKind)
    : unlistedModelLabel(thread.modelSelection.model, providerEntry?.driverKind);
  const agent = nablaThreadAgent(thread, props.providerEntryByInstanceId, props.nablaAgents);
  const avatarDriverKind = resolveNablaRowDriverKind(modelInstanceId, providerEntry, agent);
  const agentDisplayName = resolveNablaRowAgentName(
    modelInstanceId,
    providerEntry,
    agent,
    thread.runtime?.providerName,
  );
  const state = nablaThreadState(status, isWoke);
  const team = agent?.teamName;

  const accessibility = resolveSidebarRowAccessibility({
    title: thread.title,
    statusLabel: statusAccessibilityLabel(
      status,
      isWoke,
      isUnread,
      thread.goal?.status === "active",
    ),
    agentName: nablaThreadAgentName(thread, props.providerEntryByInstanceId, props.nablaAgents),
    projectDisplayName,
    isActive: props.isActive,
  });

  const [isFileDragOver, setIsFileDragOver] = useState(false);
  const fileDropHandlers = onFileDropThreads
    ? makeWorkspaceFileDropHandlers({
        setDragActive: (active) => setFileDragActive(setIsFileDragOver, active),
        addFiles: (files) => onFileDropThreads(threadRef, files),
        addFolders: () => {},
      })
    : null;

  const sortable = props.sortable;
  const sortableRootProps = sortable
    ? {
        ref: sortable.setNodeRef,
        style: {
          transform: CSS.Translate.toString(sortable.transform),
          transition: sortable.transition,
          visibility:
            !sortable.isDragging && sortable.transform?.scaleY === 0
              ? ("hidden" as const)
              : undefined,
        },
        ...sortable.listeners,
      }
    : {};

  const destinationVerb = sortable?.isDragging
    ? props.dropVerb
    : props.sweepAction === "unsnooze"
      ? "wake"
      : props.sweepAction;
  const dragDestination =
    destinationVerb !== null ? (
      <span
        role="status"
        className="pointer-events-none ml-auto inline-flex h-5 shrink-0 items-center gap-1 rounded-sm border border-primary/40 bg-primary/10 px-1.5 text-2xs font-medium text-primary"
      >
        {dropVerbBadge[destinationVerb]}
      </span>
    ) : null;

  const handleClick = (event: ReactMouseEvent) => {
    onThreadClick(event, threadRef);
  };
  const handleContextMenu = (event: ReactMouseEvent) => {
    event.preventDefault();
    onContextMenu(threadRef, { x: event.clientX, y: event.clientY });
  };
  const handleKeyDown = (event: ReactKeyboardEvent) => {
    if (event.target !== event.currentTarget) return;
    if (
      event.key === "F2" &&
      !isRenaming &&
      readEnvironmentScope(threadRef.environmentId, AuthOrchestrationOperateScope)
    ) {
      event.preventDefault();
      onStartRename(threadRef, thread.title);
      return;
    }
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    onThreadActivate(threadRef);
  };
  const handleDoubleClick = (event: ReactMouseEvent) => {
    if (
      !readEnvironmentScope(threadRef.environmentId, AuthOrchestrationOperateScope) ||
      isRenaming ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }
    if ((event.target as HTMLElement).closest("button, a, input")) return;
    event.preventDefault();
    onStartRename(threadRef, thread.title);
  };
  const handleSettleClick = (event: ReactMouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
    if (!canSettleThread) return;
    onSettle(threadRef);
  };
  const handleActionPointerDown = (event: ReactPointerEvent) => {
    if (!event.isPrimary || event.button !== 0) return;
    if (!canSettleThread) return;
    event.stopPropagation();
    onActionSweepStart(threadRef, "settle", event.nativeEvent);
  };
  const handleUnpinClick = (event: ReactMouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
    onUnpin(threadRef);
  };
  const handlePrClick = (event: ReactMouseEvent<HTMLElement>, targetUrl?: string) => {
    const url = targetUrl ?? pr?.url ?? currentLinkedPr?.url;
    if (!url) return;
    const showInRightPanel = targetUrl !== undefined || readOpensPullRequestsInRightPanel();
    const openedInRightPanel = openPrLink(event, url, showInRightPanel ? threadRef : undefined);
    if (openedInRightPanel && showInRightPanel && !props.isRouteThread) {
      onThreadActivate(threadRef);
    }
  };
  const handlePrListClick = () => {
    useRightPanelStore.getState().open(threadRef, "pull-requests");
    if (!props.isRouteThread) onThreadActivate(threadRef);
  };

  const prBadgeShape = supportsMultiplePullRequests
    ? resolveThreadPullRequestBadge(thread.pullRequests)
    : null;
  const prBadge =
    prBadgeShape?.kind === "stack" || pr || currentLinkedPr ? (
      <ThreadPullRequestBadgeControl
        render={<InlineButton />}
        badge={prBadgeShape}
        pullRequests={thread.pullRequests}
        number={pr?.number ?? currentLinkedPr?.number}
        url={pr?.url ?? currentLinkedPr?.url}
        status={prStatus}
        onOpenList={handlePrListClick}
        onOpenPullRequest={handlePrClick}
      />
    ) : null;
  const terminalStatusIcon = (
    <ThreadTerminalStatusButton
      threadRef={threadRef}
      terminalIds={runningTerminalIds}
      onThreadActivate={onThreadActivate}
    />
  );

  const showPin =
    props.isPinned && (!sortable?.isDragging || (props.dragOverPinned && props.dropVerb === null));
  const computer = props.environmentLabel?.trim() ?? "";
  const rowTeam = nablaRowTeam(team, thread.title, agentDisplayName);
  const showsTitle =
    isRenaming || isRegeneratingTitle || nablaRowTitle(thread.title, agentDisplayName) !== null;
  const namesComputer = computer !== "" && (!team || props.isRemoteEnvironment === true);
  const note =
    team &&
    rowTeam === null &&
    !namesComputer &&
    terminalProcessCount === 0 &&
    prBadge === null ? null : (
      <>
        <span className="flex min-w-0 flex-1 items-center gap-1">
          {rowTeam === null ? null : <span className="min-w-0 truncate">{rowTeam}</span>}
          {namesComputer ? (
            <NablaEnvironmentBadge
              label={computer}
              machine={props.environmentMachine}
              isRemote={props.isRemoteEnvironment ?? false}
              className="max-w-full min-w-0 shrink"
            />
          ) : team ? null : (
            <span className="min-w-0 truncate">{props.scratchMachineLabel}</span>
          )}
        </span>
        {terminalStatusIcon}
        {prBadge}
      </>
    );

  return (
    <li
      data-thread-item={threadKey}
      data-nabla-thread-item=""
      {...nablaRowLines(showsTitle, note !== null)}
      {...sortableRootProps}
      {...(fileDropHandlers ?? {})}
      className={cn("list-none py-0.5", sortable?.isDragging && "relative z-20")}
    >
      <Tooltip disabled={isRenaming || sortable?.isDragging}>
        <TooltipTrigger
          render={
            <div
              ref={rowRef}
              role="button"
              tabIndex={0}
              data-sidebar-row={threadKey}
              data-testid="sidebar-row-card"
              data-nabla-thread-row=""
              data-active={props.isActive ? "true" : undefined}
              data-split-open={isSplitOpen ? "true" : undefined}
              data-selected={isSelected || props.sweepAction !== null ? "true" : undefined}
              data-unread={isUnread ? "true" : undefined}
              aria-label={accessibility.label}
              aria-current={accessibility.current}
              aria-busy={isRegeneratingTitle || undefined}
              className={cn(
                nablaChatRowClass(
                  props.isActive,
                  isSelected || props.sweepAction !== null
                    ? "bg-sidebar-row-selected"
                    : isSplitOpen
                      ? "bg-sidebar-row-hover"
                      : undefined,
                ),
                isFileDragOver && "ring-1 ring-inset ring-primary/70",
                isFileDragOver && !props.isActive && !isSelected && "bg-sidebar-row-hover",
                sortable?.isDragging && "bg-sidebar-row-active opacity-100 shadow-lg",
              )}
              onClick={handleClick}
              onDoubleClick={handleDoubleClick}
              onKeyDown={handleKeyDown}
              onContextMenu={handleContextMenu}
            />
          }
        >
          <NablaChatRowContent
            face={
              <NablaRowFace
                agent={agent}
                name={agentDisplayName}
                driverKind={avatarDriverKind}
                entry={providerEntry}
              />
            }
            name={agentDisplayName}
            marks={
              <>
                {hasUnsentDraft ? (
                  <SquarePenIcon aria-hidden className={draftPenClassName} />
                ) : null}
                {showPin ? (
                  props.pinningSupported && canOperateThread && !sortable?.isDragging ? (
                    <Tooltip>
                      <TooltipTrigger
                        render={
                          <button
                            type="button"
                            aria-label="Unpin thread"
                            onPointerDown={(event) => event.stopPropagation()}
                            onClick={handleUnpinClick}
                            className="group/unpin inline-flex cursor-pointer items-center rounded-sm text-sidebar-muted-foreground/70 outline-none transition-colors hover:text-sidebar-foreground focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                          />
                        }
                      >
                        <PinIcon
                          aria-hidden
                          className="size-3 shrink-0 group-hover/unpin:hidden group-focus-visible/unpin:hidden"
                        />
                        <PinOffIcon
                          aria-hidden
                          className="hidden size-3 shrink-0 group-hover/unpin:block group-focus-visible/unpin:block"
                        />
                      </TooltipTrigger>
                      <TooltipPopup>Unpin thread</TooltipPopup>
                    </Tooltip>
                  ) : (
                    <PinIcon
                      aria-label="Pinned"
                      role="img"
                      className="size-3 shrink-0 text-sidebar-muted-foreground/70"
                    />
                  )
                ) : null}
              </>
            }
            end={
              sortable?.isDragging ? (
                dragDestination
              ) : props.sweepAction !== null ? (
                dragDestination
              ) : props.jumpLabel ? (
                <span className="ml-auto flex shrink-0 items-center">
                  <Kbd aria-hidden data-jump-hint>
                    {props.jumpLabel}
                  </Kbd>
                </span>
              ) : (
                <NablaRowStatus
                  thread={thread}
                  state={state}
                  onSettle={canSettleThread ? handleSettleClick : undefined}
                  onPointerDown={handleActionPointerDown}
                />
              )
            }
            title={thread.title}
            unread={isUnread && !props.isActive}
            titleBusy={isRegeneratingTitle}
            titleInput={
              isRenaming ? (
                <ThreadRenameInput
                  title={renamingTitle}
                  onTitleChange={onRenameTitleChange}
                  onCommit={() => onCommitRename(threadRef, renamingTitle)}
                  onCancel={onCancelRename}
                />
              ) : undefined
            }
            note={note}
          />
        </TooltipTrigger>
        <NablaRowHoverCard
          thread={checkoutThread}
          project={props.project}
          projectDisplayName={projectDisplayName}
          environmentLabel={props.environmentLabel}
          environmentMachine={props.environmentMachine}
          providerEntry={providerEntry}
          providerEntryByInstanceId={props.providerEntryByInstanceId}
          nablaAgents={props.nablaAgents}
          showInstanceBadge={showInstanceBadge}
          modelInstanceId={modelInstanceId}
          modelLabel={modelLabel}
          branchMismatch={branchMismatch}
          terminalStatus={terminalStatus}
          terminalProcessCount={terminalProcessCount}
        />
      </Tooltip>
    </li>
  );
});

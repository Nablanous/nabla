import { shouldPreserveAssistantLineBreaks } from "@nabla-engine/shared/markdownPipeline";
import { MessageId, type RunId, type TurnItemId } from "@nabla-engine/contracts";
import { canForkProjectedAssistantItem } from "@nabla-engine/client-runtime/state/thread-workflows";
import { agentWorkingDirectories } from "@nabla-engine/client-runtime/workspace-basename-lookup";
import { lazy, memo, Suspense, use, useState } from "react";
import { type ChatMessage, type TurnDiffSummary } from "../../types";
import ChatMarkdown from "../ChatMarkdown";
import { GitForkIcon, ReplyIcon } from "lucide-react";
import { captureAssistantMessageOpening } from "~/lib/assistantTextSelection";
import { responseContextRecord } from "~/lib/composerContextRecords";
import { Button } from "../ui/button";
import { ProposedPlanCard } from "./ProposedPlanCard";
import { HtmlRenderFrame } from "./HtmlRenderFrame";
import { McpAppFrame } from "./McpAppFrame";
import { checkpointFileTotals } from "@nabla-engine/client-runtime/state/thread-checkpoints";
import { ChangedFilesCard } from "./ChangedFilesTree";
import { useFileContextMenuHandler } from "../../fileContextMenu";
import {
  readResponseSubagents,
  useAssistantMessageText,
  useProject,
  useQuietThreadShell,
  useQuietThreadVisibleTurnItems,
} from "../../state/entities";
import { MessageCopyButton } from "./MessageCopyButton";
import { AssistantCitationSource } from "./AssistantCitationSource";
import { resolveAssistantMessageCopyState } from "./MessagesTimeline.logic";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../ui/tooltip";
import { cn } from "~/lib/utils";
import { useUiStateStore } from "~/uiStateStore";
import { formatChatTimestampTooltip, formatDayAwareTimestamp } from "../../timestampFormat";
import { readThreadTurnItems } from "../../state/entities";
import { useV2ItemSupport } from "../../state/v2ItemSupport";
import {
  TimelineRowCtx,
  TimelineRowActivityCtx,
  type TimelineRow,
  type TimelineRowSharedState,
} from "./timelineRowContext";
import { MESSAGE_HEADING_LEVEL, MessageAuthorHeading } from "./TimelineRowParts";
import { useAtomValue } from "@effect/atom-react";
import { AsyncResult, Atom } from "effect/reactivity";
import { vcsEnvironment } from "../../state/vcs";
import { cardText } from "../../nabla/inlineCard/inlineCard.logic";
import { useNablaEmbedded } from "../../nabla/nablaEmbedded";
import { NablaTurnTailActions } from "../../nabla/NablaTurnTailActions";
import { ownChangedFiles } from "../../nabla/ownChanges.logic";
import { useNablaAssistantName } from "../../nabla/useNablaThreadAgent";

const NO_VCS_STATUS = Atom.make(AsyncResult.initial());
const NablaCapabilityCards = lazy(() => import("../../nabla/inlineCard/CapabilityCards"));

export function AssistantTimelineRow({ row }: { row: Extract<TimelineRow, { kind: "message" }> }) {
  const ctx = use(TimelineRowCtx);
  const insideNabla = useNablaEmbedded();
  // The timeline holds a streaming message's row while only its text grows.
  const liveText = useAssistantMessageText(
    row.message.streaming ? ctx.threadRef : null,
    row.projectedItem?.item.id,
  );
  const text = liveText ?? row.message.text;
  const hasProposal = insideNabla && text.includes("```nabla-capability");
  // 제안이 아직 수신 중이거나 검증에서 빠져도 민감한 원문을 마크다운으로 내보내지 않는다.
  const messageText = hasProposal
    ? cardText(text, "")
    : text || (row.message.streaming || row.suppressEmptyResponse ? "" : "(empty response)");
  // Nabla: the agent of the run that wrote the reply (interface 12c), else Nabla.
  const author = useNablaAssistantName(ctx.threadRef, ctx.runs, row.message.runId);
  // Nabla: a finished reply that is only a `nabla-capability` block shows the cards Nabla reads from it.
  const capabilityItem =
    hasProposal && !row.message.streaming && row.projectedItem?.item.type === "assistant_message"
      ? row.projectedItem.item
      : undefined;
  const markdown = (
    <AssistantCitationSource
      messageId={row.message.id}
      {...(ctx.threadRef ? { threadRef: ctx.threadRef } : {})}
      itemKey={row.id}
      request={ctx.citationRequest}
      listRef={ctx.listRef}
    >
      <ChatMarkdown
        text={messageText}
        renderInsights
        cwd={ctx.markdownCwd}
        agentDirectories={() =>
          ctx.threadRef && row.projectedItem
            ? agentWorkingDirectories(readThreadTurnItems(ctx.threadRef), row.projectedItem)
            : []
        }
        threadRef={ctx.threadRef ?? undefined}
        isStreaming={Boolean(row.message.streaming)}
        lineBreaks={shouldPreserveAssistantLineBreaks(messageText)}
        skills={ctx.skills}
        headingLevelOffset={MESSAGE_HEADING_LEVEL}
        onUseArtifactTemplate={ctx.onUseArtifactTemplate}
        onRunShellCommand={ctx.onRunShellCommand}
        onImageExpand={ctx.onImageExpand}
      />
    </AssistantCitationSource>
  );

  const body = (
    <>
      <div data-thread-find-text="true">
        {capabilityItem ? (
          <Suspense fallback={null}>
            <NablaCapabilityCards item={capabilityItem} fallback={markdown} />
          </Suspense>
        ) : (
          markdown
        )}
      </div>
      {ctx.onOpenTurnDiff ? (
        <AssistantChangedFilesSection
          turnSummary={row.assistantTurnDiffSummary}
          routeThreadKey={ctx.routeThreadKey}
          resolvedTheme={ctx.resolvedTheme}
          onOpenTurnDiff={ctx.onOpenTurnDiff}
        />
      ) : null}
      {!row.showAssistantMeta && row.projectedItem?.item.status === "interrupted" ? (
        <div className="mt-1.5 flex">
          <AssistantStatusBadge status="interrupted" />
        </div>
      ) : null}
      {row.showAssistantMeta ? (
        <AssistantMessageMeta
          className="mt-1.5"
          projectedItem={row.projectedItem}
          message={row.message}
          showCopyButton={row.showAssistantCopyButton}
          copyStreaming={row.assistantCopyStreaming}
        />
      ) : null}
    </>
  );

  return (
    <>
      <div className="relative min-w-0 px-1 py-0.5">
        <MessageAuthorHeading
          assistant={
            row.nablaAuthor === "above"
              ? undefined
              : { threadRef: ctx.threadRef, runs: ctx.runs, runId: row.message.runId }
          }
        >
          {author}
        </MessageAuthorHeading>
        {insideNabla ? (
          <div data-nabla-turn-body="" className="pl-8">
            {body}
          </div>
        ) : (
          body
        )}
      </div>
    </>
  );
}

/** Text an agent sent with `send_to_user`, shown as its own words. */
export function SentMessageTimelineRow({
  row,
}: {
  row: Extract<TimelineRow, { kind: "sent-message" }>;
}) {
  const ctx = use(TimelineRowCtx);
  const insideNabla = useNablaEmbedded();
  // Nabla: the agent the thread runs (interface 12c), else Nabla.
  const author = useNablaAssistantName(ctx.threadRef, ctx.runs, null);
  const content = (
    <AssistantCitationSource
      messageId={MessageId.make(row.id)}
      {...(ctx.threadRef ? { threadRef: ctx.threadRef } : {})}
      itemKey={row.id}
      request={ctx.citationRequest}
      listRef={ctx.listRef}
    >
      <ChatMarkdown
        text={row.text}
        cwd={ctx.markdownCwd}
        threadRef={ctx.threadRef ?? undefined}
        lineBreaks={shouldPreserveAssistantLineBreaks(row.text)}
        skills={ctx.skills}
        headingLevelOffset={MESSAGE_HEADING_LEVEL}
        onUseArtifactTemplate={ctx.onUseArtifactTemplate}
        onRunShellCommand={ctx.onRunShellCommand}
        onImageExpand={ctx.onImageExpand}
      />
    </AssistantCitationSource>
  );

  return (
    <div className="min-w-0 px-1 py-0.5">
      <MessageAuthorHeading
        assistant={
          row.nablaAuthor === "above"
            ? undefined
            : { threadRef: ctx.threadRef, runs: ctx.runs, runId: null }
        }
      >
        {author}
      </MessageAuthorHeading>
      {/* Sent messages have no message id; citations name their turn item instead. */}
      {insideNabla ? (
        <div data-nabla-turn-body="" className="pl-8">
          {content}
        </div>
      ) : (
        content
      )}
    </div>
  );
}

function AssistantForkButton({
  projectedItem,
}: {
  readonly projectedItem: NonNullable<Extract<TimelineRow, { kind: "message" }>["projectedItem"]>;
}) {
  const ctx = use(TimelineRowCtx);
  const [busy, setBusy] = useState(false);
  const support = useV2ItemSupport({
    environmentId: ctx.activeThreadEnvironmentId,
    sourceThreadId: projectedItem.sourceThreadId,
    sourceItemId: projectedItem.sourceItemId,
  });
  const canFork = canForkProjectedAssistantItem({
    projectedItem,
    capabilities: support.providerSession?.capabilities,
  });

  const onForkFromRun = ctx.onForkFromRun;
  if (!canFork || onForkFromRun === undefined || projectedItem.item.runId === null) return null;
  const runId = projectedItem.item.runId;

  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button
            type="button"
            size="xs"
            variant="ghost"
            disabled={busy}
            onClick={() => {
              setBusy(true);
              void onForkFromRun({ sourceThreadId: projectedItem.sourceThreadId, runId }).finally(
                () => setBusy(false),
              );
            }}
            aria-label="Fork from this response"
          />
        }
      >
        <GitForkIcon className={cn("size-3", busy && "animate-pulse")} />
      </TooltipTrigger>
      <TooltipPopup side="top">Fork from this response</TooltipPopup>
    </Tooltip>
  );
}

export function AssistantMetaTimelineRow({
  row,
}: {
  row: Extract<TimelineRow, { kind: "assistant-meta" }>;
}) {
  const insideNabla = useNablaEmbedded();
  const meta = (
    <AssistantMessageMeta
      className="mt-0.5"
      projectedItem={row.projectedItem}
      message={row.message}
      showCopyButton={row.showAssistantCopyButton}
      copyStreaming={row.assistantCopyStreaming}
      alwaysVisible
    />
  );
  return <div className="px-1">{insideNabla ? <div className="pl-8">{meta}</div> : meta}</div>;
}

function createAssistantReplyHandler(
  ctx: TimelineRowSharedState,
  message: ChatMessage,
  itemId: TurnItemId | undefined,
): (() => void) | null {
  const { threadRef, onReplyToResponse } = ctx;
  if (!threadRef || !onReplyToResponse || !itemId || !message.text.trim()) return null;
  return () => {
    // The meta row can sit below trailing tool rows, so the message may be virtualized away.
    const source = [
      ...document.querySelectorAll<HTMLElement>("[data-assistant-citation-source]"),
    ].find(
      (element) =>
        element.dataset.assistantCitationSource === message.id &&
        element.dataset.assistantCitationThread === threadRef.threadId &&
        element.dataset.assistantCitationEnvironment === threadRef.environmentId,
    );
    const opening = captureAssistantMessageOpening(source ?? null, message.text);
    if (!opening) return;
    onReplyToResponse(
      responseContextRecord({
        citation: { version: 1, ...threadRef, messageId: message.id, ...opening },
        itemId,
        subagents: readResponseSubagents(threadRef, itemId),
      }),
    );
  };
}

function AssistantMessageMeta({
  className,
  projectedItem,
  message,
  showCopyButton,
  copyStreaming,
  alwaysVisible = false,
}: {
  className?: string;
  projectedItem?: Extract<TimelineRow, { kind: "message" }>["projectedItem"];
  message: ChatMessage;
  showCopyButton: boolean;
  copyStreaming: boolean;
  alwaysVisible?: boolean;
}) {
  const ctx = use(TimelineRowCtx);
  const insideNabla = useNablaEmbedded();

  if (insideNabla) {
    // 본문이 이미 가상 목록에서 빠진 뒤에도 복사와 인용은 같은 표시 경계를 지킨다.
    const visibleMessage = message.text.includes("```nabla-capability")
      ? { ...message, text: cardText(message.text, "") }
      : message;
    return (
      <NablaTurnTailActions
        className={className}
        projectedItem={projectedItem}
        message={visibleMessage}
        showCopyButton={showCopyButton}
        copyStreaming={copyStreaming}
        alwaysVisible={alwaysVisible}
        statusBadge={
          projectedItem && projectedItem.item.status !== "completed" ? (
            <AssistantStatusBadge status={projectedItem.item.status} />
          ) : null
        }
        onReply={createAssistantReplyHandler(ctx, visibleMessage, projectedItem?.sourceItemId)}
      />
    );
  }

  return (
    <div
      className={cn(
        "flex items-center gap-2 text-xs tabular-nums transition-opacity duration-200",
        alwaysVisible
          ? "opacity-100"
          : "opacity-0 pointer-coarse:opacity-100 focus-within:opacity-100 group-hover/assistant:opacity-100",
        className,
      )}
    >
      {projectedItem && projectedItem.item.status !== "completed" ? (
        <AssistantStatusBadge status={projectedItem.item.status} />
      ) : null}
      <AssistantCopyButton
        message={message}
        showCopyButton={showCopyButton}
        streaming={copyStreaming}
      />
      {projectedItem?.item.type === "assistant_message" ? (
        <AssistantForkButton projectedItem={projectedItem} />
      ) : null}
      {!message.streaming && projectedItem ? (
        <AssistantReplyButton message={message} itemId={projectedItem.sourceItemId} />
      ) : null}
      {!message.streaming && (
        <Tooltip>
          <TooltipTrigger render={<p className="text-muted-foreground text-xs tabular-nums" />}>
            {formatDayAwareTimestamp(message.updatedAt, ctx.timestampFormat)}
          </TooltipTrigger>
          <TooltipPopup>
            {formatChatTimestampTooltip(message.updatedAt, ctx.timestampFormat)}
          </TooltipPopup>
        </Tooltip>
      )}
    </div>
  );
}

function AssistantReplyButton({ message, itemId }: { message: ChatMessage; itemId: TurnItemId }) {
  const ctx = use(TimelineRowCtx);
  const reply = createAssistantReplyHandler(ctx, message, itemId);
  if (!reply) return null;

  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button
            type="button"
            size="xs"
            variant="ghost-muted"
            onClick={reply}
            aria-label="Reply to this response"
          />
        }
      >
        <ReplyIcon className="size-3" />
      </TooltipTrigger>
      <TooltipPopup side="top">Reply to this response</TooltipPopup>
    </Tooltip>
  );
}

function AssistantStatusBadge({ status }: { status: string }) {
  return (
    <span
      data-nabla-status-badge=""
      className="rounded-full border border-border/70 px-1.5 py-0.5 font-mono text-3xs text-muted-foreground"
    >
      {status}
    </span>
  );
}

function AssistantCopyButton({
  message,
  showCopyButton,
  streaming,
}: {
  message: ChatMessage;
  showCopyButton: boolean;
  streaming: boolean;
}) {
  const assistantCopyState = resolveAssistantMessageCopyState({
    text: message.text ?? null,
    showCopyButton,
    streaming,
  });

  if (!assistantCopyState.visible) {
    return null;
  }

  return <MessageCopyButton text={assistantCopyState.text ?? ""} variant="ghost" />;
}

export function ProposedPlanTimelineRow({
  row,
}: {
  row: Extract<TimelineRow, { kind: "proposed-plan" }>;
}) {
  const ctx = use(TimelineRowCtx);
  const insideNabla = useNablaEmbedded();
  const card = (
    <ProposedPlanCard
      planMarkdown={row.proposedPlan.planMarkdown}
      environmentId={ctx.activeThreadEnvironmentId}
      threadRef={ctx.threadRef ?? undefined}
      cwd={ctx.markdownCwd}
      workspaceRoot={ctx.workspaceRoot}
      findActive={ctx.findActive}
    />
  );

  return (
    <div className="min-w-0 px-1 py-0.5">
      {insideNabla ? <div className="pl-8">{card}</div> : card}
    </div>
  );
}

export function HtmlRenderTimelineRow({
  row,
}: {
  row: Extract<TimelineRow, { kind: "html-render" }>;
}) {
  const ctx = use(TimelineRowCtx);
  const { onAppFullscreenChange } = ctx;
  const onFullscreenChange = (fullscreen: boolean) => onAppFullscreenChange(row.id, fullscreen);

  if (ctx.renderHtmlRender) {
    return <div className="min-w-0 px-1">{ctx.renderHtmlRender(row)}</div>;
  }
  return (
    <div className="min-w-0 px-1">
      <HtmlRenderFrame
        key={row.htmlRender.attachmentId}
        environmentId={ctx.activeThreadEnvironmentId}
        htmlRender={row.htmlRender}
        threadRef={ctx.threadRef ?? undefined}
        onFullscreenChange={onFullscreenChange}
      />
    </div>
  );
}

export function McpAppTimelineRow({ row }: { row: Extract<TimelineRow, { kind: "mcp-app" }> }) {
  const ctx = use(TimelineRowCtx);
  const { awaitingUser } = use(TimelineRowActivityCtx);

  return (
    <div className="min-w-0 px-1">
      <McpAppFrame
        key={row.mcpApp.attachmentId}
        environmentId={ctx.activeThreadEnvironmentId}
        threadId={row.sourceThreadId}
        conversationThreadId={ctx.threadRef?.threadId ?? row.sourceThreadId}
        itemId={row.itemId}
        revision={row.revision}
        app={row.mcpApp}
        onSendMessage={ctx.onSendAppMessage}
        awaitingUser={awaitingUser}
        onFullscreenChange={(fullscreen) => ctx.onAppFullscreenChange(row.id, fullscreen)}
      />
    </div>
  );
}

/** Subscribes directly to the UI state store for expand/collapse state,
 *  so toggling re-renders only this component — not the entire list. */
const AssistantChangedFilesSection = memo(function AssistantChangedFilesSection({
  turnSummary,
  routeThreadKey,
  resolvedTheme,
  onOpenTurnDiff,
}: {
  turnSummary: TurnDiffSummary | undefined;
  routeThreadKey: string;
  resolvedTheme: "light" | "dark";
  displayThreadKey?: string;
  onOpenTurnDiff: (runId: RunId, filePath?: string) => void;
}) {
  if (!turnSummary) return null;
  const checkpointFiles = turnSummary.files;
  if (checkpointFiles.length === 0) return null;

  return (
    <AssistantChangedFilesSectionInner
      turnSummary={turnSummary}
      checkpointFiles={checkpointFiles}
      routeThreadKey={routeThreadKey}
      resolvedTheme={resolvedTheme}
      onOpenTurnDiff={onOpenTurnDiff}
    />
  );
});

function AssistantChangedFilesSectionInner({
  turnSummary,
  checkpointFiles,
  routeThreadKey,
  resolvedTheme,
  onOpenTurnDiff,
}: {
  turnSummary: TurnDiffSummary;
  checkpointFiles: TurnDiffSummary["files"];
  routeThreadKey: string;
  resolvedTheme: "light" | "dark";
  displayThreadKey?: string;
  onOpenTurnDiff: (runId: RunId, filePath?: string) => void;
}) {
  const ctx = use(TimelineRowCtx);
  const persistedExpanded = useUiStateStore(
    (store) => store.threadChangedFilesExpandedById[routeThreadKey]?.[turnSummary.runId],
  );
  const setExpanded = useUiStateStore((store) => store.setThreadChangedFilesExpanded);
  const allDirectoriesExpanded = persistedExpanded ?? false;

  const thread = useQuietThreadShell(ctx.threadRef);
  const activeProject = useProject(
    thread && thread.projectId
      ? { environmentId: thread.environmentId, projectId: thread.projectId }
      : null,
  );
  const onFileContextMenu = useFileContextMenuHandler(ctx.activeThreadEnvironmentId);
  // Nabla: a chat in its project's own folder shares it with every other agent there.
  const sharesFolder = useNablaEmbedded() && thread !== null && thread.worktreePath === null;
  const turnItems = useQuietThreadVisibleTurnItems(sharesFolder ? ctx.threadRef : null);
  const ownFiles = sharesFolder
    ? ownChangedFiles(
        checkpointFiles,
        turnItems.map(({ item }) => item),
        turnSummary.runId,
      )
    : checkpointFiles;
  const repositoryRoot = useAtomValue(
    ctx.workspaceRoot
      ? vcsEnvironment.status({
          environmentId: ctx.activeThreadEnvironmentId,
          input: { cwd: ctx.workspaceRoot },
        })
      : NO_VCS_STATUS,
    (status) => AsyncResult.getOrElse(status, () => null)?.workingTree.rootPath,
  );

  return (
    <ChangedFilesCard
      runId={turnSummary.runId}
      files={ownFiles.length > 0 ? ownFiles : checkpointFiles}
      totals={checkpointFileTotals(turnSummary)}
      {...(ownFiles.length < checkpointFiles.length && {
        own: checkpointFileTotals({ files: ownFiles }),
      })}
      allDirectoriesExpanded={allDirectoriesExpanded}
      resolvedTheme={resolvedTheme}
      onToggleAllDirectories={() =>
        setExpanded(routeThreadKey, turnSummary.runId, !allDirectoriesExpanded)
      }
      onOpenTurnDiff={onOpenTurnDiff}
      onFileContextMenu={(filePath, event) =>
        onFileContextMenu(
          {
            environmentId: ctx.activeThreadEnvironmentId,
            filePath,
            workspaceRoot: ctx.workspaceRoot,
            repositoryRoot:
              repositoryRoot ??
              (thread?.worktreePath == null
                ? activeProject?.repositoryIdentity?.rootPath
                : undefined),
          },
          event,
        )
      }
    />
  );
}

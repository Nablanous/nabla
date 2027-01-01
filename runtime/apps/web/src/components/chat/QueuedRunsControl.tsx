import { scopedThreadKey, scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import { deriveThreadQueueWorkflowState } from "@nabla-engine/client-runtime/state/thread-workflows";
import { assistantCitationsToPlainText } from "@nabla-engine/shared/assistantCitations";
import { isSlashCommand } from "@nabla-engine/shared/composerTrigger";
import {
  isAttachmentOnlyBootstrapPrompt,
  replaceComposerContextReferences,
} from "@nabla-engine/shared/composerContextReferences";
import {
  parseGoalCommand,
  type ChatAttachment as ContractChatAttachment,
  type EnvironmentId,
  type MessageId,
  type RunId,
  type ThreadId,
  nablaRoutineOf,
} from "@nabla-engine/contracts";
import { resolveUserMessagePresentation } from "@nabla-engine/client-runtime/user-message";
import { Link } from "@tanstack/react-router";
import {
  ArrowUpIcon,
  CalendarClockIcon,
  ChevronDownIcon,
  Clock3Icon,
  MessagesSquareIcon,
  PencilIcon,
  XIcon,
} from "lucide-react";
import * as DateTime from "effect/DateTime";
import {
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentPropsWithoutRef,
  type ReactNode,
  type Ref,
} from "react";
import { createPortal } from "react-dom";

import { useAssetUrls } from "../../assets/assetUrls";
import { shownText } from "../../nabla/builder/buildItem";
import { useNablaQueueDockSlot } from "../../nabla/nablaComposerQueueDock";
import { useNablaEmbedded } from "../../nabla/nablaEmbedded";
import { NablaRoutineLink, scheduledMessageLabel } from "../../nabla/NablaRoutineLink";
import { receivedOrgMessageOf } from "../../nabla/orgMessage.logic";
import { threadEnvironment } from "../../state/threads";
import { useQuietThreadProjection, useQuietThreadShell } from "../../state/entities";
import { useEnvironment } from "../../state/environments";
import { useAtomCommand } from "../../state/use-atom-command";
import { isImageAttachment, type ChatImageAttachment, type ChatMessage } from "../../types";
import { cn } from "~/lib/utils";
import { Button, InlineButton } from "../ui/button";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../ui/tooltip";
import type { TimestampFormat } from "@nabla-engine/contracts/settings";
import { ComposerBanner } from "./ComposerBanner";
import { GuestMessageName } from "./guestMessageStyle";
import { TimelineRowTimestamp } from "./TimelineRowParts";
import { FoldedMessageHeader, useScheduledTaskTitle } from "./TimelineUserMessageRow";
import { buildExpandedImagePreview, type ExpandedImagePreview } from "./ExpandedImagePreview";

export interface EditQueuedRunRequest {
  readonly runId: RunId;
  readonly messageId: MessageId;
  readonly text: string;
  readonly attachments: ReadonlyArray<ContractChatAttachment>;
}

// A longer queue shows its first messages and a button that shows the rest.
const QUEUE_VISIBLE_ROWS = 3;

export interface QueuedRunsControlHandle {
  steerNext: (repeat: boolean) => boolean;
  editLatest: (repeat: boolean) => boolean;
}

type ThreadQueueProjection = Parameters<typeof deriveThreadQueueWorkflowState>[0];

function queuedImageResources(projection: ThreadQueueProjection | undefined) {
  if (!projection) return [];
  return deriveThreadQueueWorkflowState(projection).queuedRuns.flatMap(({ attachments }) =>
    attachments.flatMap((attachment) =>
      isImageAttachment(attachment)
        ? [{ _tag: "attachment" as const, attachmentId: attachment.id }]
        : [],
    ),
  );
}

function QueuedRow({
  pending,
  editing,
  ...props
}: ComponentPropsWithoutRef<"li"> & { readonly pending: boolean; readonly editing: boolean }) {
  const row = useRef<HTMLLIElement>(null);
  const wasPending = useRef(false);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- The list's scroll position lives in the DOM.
  useLayoutEffect(() => {
    // The timestamp can wrap the controls onto another line when Saving disappears.
    if (pending || wasPending.current || editing) row.current?.scrollIntoView({ block: "nearest" });
    wasPending.current = pending;
  }, [pending, editing]);
  return <li {...props} ref={row} />;
}

export function QueuedRunsControl({
  ref,
  ...props
}: {
  readonly ref?: Ref<QueuedRunsControlHandle>;
  readonly steerShortcutLabel?: string | null;
  readonly editShortcutLabel?: string | null;
  readonly environmentId: EnvironmentId;
  readonly threadId: ThreadId;
  readonly optimisticMessages: ReadonlyArray<
    Pick<ChatMessage, "id" | "inputIntent" | "text" | "attachments">
  >;
  readonly editingRunId: RunId | null;
  /** Set while something else holds the composer, such as an open question or another edit. */
  readonly editBlockedReason: string | null;
  readonly onEditQueuedRun: (request: EditQueuedRunRequest) => void;
  readonly onCancelEdit: () => void;
  readonly timestampFormat: TimestampFormat;
  readonly onOpenThread: (threadId: ThreadId, environmentId?: EnvironmentId) => void;
  readonly onImageExpand: (preview: ExpandedImagePreview) => void;
}) {
  const insideNabla = useNablaEmbedded();
  const threadRef = scopeThreadRef(props.environmentId, props.threadId);
  const queueDockSlot = useNablaQueueDockSlot(insideNabla ? scopedThreadKey(threadRef) : null);
  const projection = useQuietThreadProjection(threadRef)?.projection;
  const promote = useAtomCommand(threadEnvironment.promoteQueuedRun);
  const resume = useAtomCommand(threadEnvironment.resumeThreadQueue);
  const cancel = useAtomCommand(threadEnvironment.cancelQueuedRun);
  const [showAll, setShowAll] = useState(false);
  const queueListId = useId();
  const [busyRunId, setBusyRunId] = useState<RunId | null>(null);
  const steerInFlightRef = useRef(false);
  // Run-only acknowledgements can resurrect pending rows after cancellation or startup.
  const acknowledgedMessageIds = new Set((projection?.messages ?? []).map((message) => message.id));
  const queuedImageAttachmentResources = queuedImageResources(projection);
  const queuedImageAttachmentUrls = useAssetUrls(
    props.environmentId,
    queuedImageAttachmentResources,
  );
  const workflow = projection ? deriveThreadQueueWorkflowState(projection) : null;
  // What other agents sent is not the person's to send, edit or put first (Nabla D899, D909): the
  // agent reads it by itself, and the chat shows it then.
  const waiting = workflow?.queuedRuns ?? [];
  const orgMessages = insideNabla
    ? waiting.filter(({ message }) => message != null && receivedOrgMessageOf(message) !== null)
    : [];
  const queued =
    orgMessages.length === 0 ? waiting : waiting.filter((entry) => !orgMessages.includes(entry));
  // While the queue is held nothing reads them, so the person can let them go on.
  const heldOrgMessages =
    workflow?.canSendNow === true ? orgMessages.filter(({ run }) => run.queueHeld === true) : [];
  const heldLabel = `${heldOrgMessages.length} ${heldOrgMessages.length === 1 ? "message from another agent" : "messages from other agents"}`;
  const activeRun = workflow?.activeRun ?? null;
  // A fresh message starts its own turn: it may skip compaction, but not steer into a turn.
  const canSendRun = (freshContext: boolean) =>
    workflow?.canSendNow === true ||
    (workflow?.canPromoteToSteer === true &&
      (!freshContext || workflow.promoteSkipsCompaction === true));
  const queuedImageUrlById = new Map(
    queuedImageAttachmentUrls.flatMap((url, index) => {
      const resource = queuedImageAttachmentResources[index];
      return url && resource ? [[resource.attachmentId, url] as const] : [];
    }),
  );
  const optimisticQueued = props.optimisticMessages.filter(
    (message) => message.inputIntent === "queued_turn" && !acknowledgedMessageIds.has(message.id),
  );
  const savingMessageIds = new Set(optimisticQueued.map((message) => message.id));
  const items = [
    ...queued.map(({ run, text, attachments, context, message }, serverIndex) => ({
      // A saved message keeps its row. Its run can arrive first, while the Saving row still shows.
      key: insideNabla && !savingMessageIds.has(run.userMessageId) ? run.userMessageId : run.id,
      message,
      runId: run.id,
      messageId: run.userMessageId,
      freshContext: run.freshContext === true,
      serverIndex,
      text,
      // A guest's message keeps the guest's words; the owner can cancel it, not rewrite it.
      editable: context?.guest === undefined,
      attachments,
      thumbnails: attachments.filter(isImageAttachment).map<ChatImageAttachment>((attachment) => {
        const previewUrl = queuedImageUrlById.get(attachment.id);
        return {
          ...attachment,
          type: "image",
          ...(previewUrl ? { previewUrl } : {}),
        };
      }),
      pending: false,
    })),
    ...optimisticQueued.map((message) => ({
      key: message.id,
      message: undefined,
      runId: null,
      messageId: null,
      freshContext: false,
      serverIndex: null,
      text: message.text,
      editable: true,
      attachments: [] as ReadonlyArray<ContractChatAttachment>,
      thumbnails: (message.attachments ?? []).filter(isImageAttachment),
      pending: true,
    })),
  ];

  const sendQueuedMessage = async (queuedRunId: RunId) => {
    const freshContext = queued.some(
      ({ run }) => run.id === queuedRunId && run.freshContext === true,
    );
    if (!canSendRun(freshContext) || steerInFlightRef.current) return;
    steerInFlightRef.current = true;
    setBusyRunId(queuedRunId);
    if (workflow?.canSendNow) {
      await resume({
        environmentId: props.environmentId,
        input: { threadId: props.threadId, runId: queuedRunId },
      });
    } else if (activeRun !== null) {
      await promote({
        environmentId: props.environmentId,
        input: { threadId: props.threadId, queuedRunId, targetRunId: activeRun.id },
      });
    }
    steerInFlightRef.current = false;
    setBusyRunId(null);
  };

  // Non-goal, non-fresh slash commands wait for the active turn (including compaction) and move first on Send now.
  const isCommandMovedFirst = (
    freshContext: boolean,
    text: string,
    attachments: ReadonlyArray<ContractChatAttachment>,
  ) =>
    !freshContext &&
    isSlashCommand({ text, attachments }) &&
    parseGoalCommand({ text, attachments }) === null;

  useImperativeHandle(ref, () => ({
    steerNext(repeat) {
      const next = queued[0];
      if (!next || !canSendRun(next.run.freshContext === true)) return false;
      if (
        !workflow?.canSendNow &&
        isCommandMovedFirst(
          next.run.freshContext === true,
          next.message?.text ?? next.text,
          next.attachments,
        )
      ) {
        return false;
      }
      if (!repeat && busyRunId === null) void sendQueuedMessage(next.run.id);
      return true;
    },
    // Leave the key to caret navigation while editing.
    editLatest(repeat) {
      const latest = queued.at(-1);
      if (
        !latest ||
        latest.context?.guest !== undefined ||
        props.editingRunId !== null ||
        props.editBlockedReason !== null ||
        busyRunId !== null
      ) {
        return false;
      }
      if (!repeat) {
        setShowAll(true);
        props.onEditQueuedRun({
          runId: latest.run.id,
          messageId: latest.run.userMessageId,
          text: latest.text,
          attachments: latest.attachments,
        });
      }
      return true;
    },
  }));

  if (items.length === 0 && heldOrgMessages.length === 0) return null;

  const remove = async (runId: RunId) => {
    setBusyRunId(runId);
    await cancel({
      environmentId: props.environmentId,
      input: { threadId: props.threadId, runId },
    });
    setBusyRunId(null);
  };

  const collapsible = items.length > QUEUE_VISIBLE_ROWS;
  const visibleItems = collapsible && !showAll ? items.slice(0, QUEUE_VISIBLE_ROWS - 1) : items;

  const queueList = (
    <ol
      className={
        insideNabla ? "flex flex-col divide-y divide-border/70" : "flex flex-col items-end gap-3"
      }
      id={queueListId}
    >
      {visibleItems.map((item, position) => {
        const previewText = isAttachmentOnlyBootstrapPrompt(item.text)
          ? ""
          : assistantCitationsToPlainText(
              replaceComposerContextReferences(shownText(item), (reference) => reference.label),
            ).trim();
        const isEditing = item.runId !== null && item.runId === props.editingRunId;
        // The server decides on the agent's text, and a goal command can stop the turn.
        const movesCommandFirst = isCommandMovedFirst(
          item.freshContext,
          item.message?.text ?? item.text,
          item.attachments,
        );
        return (
          <QueuedRow
            key={item.key}
            pending={insideNabla && item.pending}
            editing={insideNabla && isEditing}
            aria-label={`Queued message ${position + 1} of ${items.length}, not sent`}
            aria-posinset={position + 1}
            aria-setsize={items.length}
            aria-current={isEditing ? "true" : undefined}
            className={
              insideNabla
                ? "group/queued flex w-full flex-wrap items-start justify-end gap-2 px-3.5 py-2"
                : "group/queued flex w-full flex-col items-end gap-1"
            }
          >
            <QueuedMessage
              docked={insideNabla}
              environmentId={props.environmentId}
              message={item.message}
              previewText={previewText}
              thumbnails={item.thumbnails}
              isEditing={isEditing}
              timestampFormat={props.timestampFormat}
              onOpenThread={props.onOpenThread}
              onImageExpand={props.onImageExpand}
            >
              {canSendRun(item.freshContext) && !isEditing ? (
                <>
                  <Tooltip>
                    <TooltipTrigger render={<span className="flex shrink-0" />}>
                      <Button
                        size="xs"
                        variant="ghost-muted"
                        disabled={item.runId === null || busyRunId !== null}
                        onClick={() => {
                          if (item.runId !== null) {
                            void sendQueuedMessage(item.runId);
                          }
                        }}
                      >
                        <ArrowUpIcon />
                        Send now
                      </Button>
                    </TooltipTrigger>
                    <TooltipPopup>
                      {`${workflow?.canSendNow ? "Start a turn with this message" : movesCommandFirst ? "Move this command to the front of the queue" : workflow?.promoteSkipsCompaction ? "Skip compaction and send this message" : "Send into the current turn"}${item.serverIndex === 0 && props.steerShortcutLabel && (workflow?.canSendNow || !movesCommandFirst) ? ` (${props.steerShortcutLabel})` : ""}`}
                    </TooltipPopup>
                  </Tooltip>
                </>
              ) : null}
              {item.pending ? (
                <span className="flex items-center gap-1 px-1">
                  <Clock3Icon aria-hidden className="size-3" />
                  Saving
                </span>
              ) : null}
              {isEditing ? (
                <>
                  <span className="px-1 text-foreground">Editing in the composer</span>
                  <Button
                    size="xs"
                    variant="ghost"
                    aria-label="Cancel editing queued message"
                    onClick={props.onCancelEdit}
                  >
                    Cancel
                  </Button>
                </>
              ) : (
                <>
                  <Tooltip>
                    {/* The span keeps the tooltip, and its reason, on a disabled button. */}
                    <TooltipTrigger render={<span className="flex shrink-0" />}>
                      <Button
                        size="icon-xs"
                        variant="ghost-muted"
                        aria-label="Edit queued message"
                        disabled={
                          item.runId === null ||
                          !item.editable ||
                          busyRunId !== null ||
                          props.editBlockedReason !== null
                        }
                        onClick={() => {
                          if (item.runId !== null && item.messageId !== null) {
                            props.onEditQueuedRun({
                              runId: item.runId,
                              messageId: item.messageId,
                              text: item.text,
                              attachments: item.attachments,
                            });
                          }
                        }}
                      >
                        <PencilIcon />
                      </Button>
                    </TooltipTrigger>
                    <TooltipPopup>
                      {props.editBlockedReason ??
                        `Edit in the composer${item.serverIndex === queued.length - 1 && props.editShortcutLabel ? ` (${props.editShortcutLabel})` : ""}`}
                    </TooltipPopup>
                  </Tooltip>
                  <Tooltip>
                    <TooltipTrigger
                      render={
                        <Button
                          size="icon-xs"
                          variant="ghost-muted"
                          aria-label="Remove queued message"
                          disabled={item.runId === null || busyRunId !== null}
                          onClick={() => {
                            if (item.runId !== null) void remove(item.runId);
                          }}
                        />
                      }
                    >
                      <XIcon />
                    </TooltipTrigger>
                    <TooltipPopup>Remove from queue</TooltipPopup>
                  </Tooltip>
                </>
              )}
            </QueuedMessage>
          </QueuedRow>
        );
      })}
    </ol>
  );

  const section = (
    <section
      aria-label={
        items.length === 0
          ? heldLabel
          : `${items.length} queued message${items.length === 1 ? "" : "s"}`
      }
      data-thread-queue="true"
      data-nabla-queued-band={insideNabla ? "true" : undefined}
      // Anchors the sr-only live region; unanchored, it escapes the timeline scroller and makes the chat column scroll.
      className={
        insideNabla
          ? "relative flex w-full flex-col"
          : "relative mx-auto flex w-full max-w-(--chat-content-max-width) flex-col gap-2 pb-4"
      }
    >
      <span className="sr-only" aria-live="polite">
        {items.length} queued
      </span>
      {insideNabla ? <ComposerBanner.Scroll>{queueList}</ComposerBanner.Scroll> : queueList}
      {collapsible ? (
        <div
          className={cn(
            "text-xs pointer-coarse:[&_[data-slot=inline-button]]:relative pointer-coarse:[&_[data-slot=inline-button]]:after:absolute pointer-coarse:[&_[data-slot=inline-button]]:after:-inset-x-1.5 pointer-coarse:[&_[data-slot=inline-button]]:after:-inset-y-3.5",
            insideNabla
              ? "flex justify-end border-t border-border/70 px-3.5 py-1.5"
              : "self-end pe-1",
          )}
        >
          <InlineButton
            tone="muted"
            aria-expanded={showAll}
            aria-controls={queueListId}
            // Keep the composer focused; keyboard activation still works.
            onPointerDown={(event) => event.preventDefault()}
            onClick={() => setShowAll((value) => !value)}
          >
            {showAll ? "Show fewer" : `Show all ${items.length} queued`}
            <ChevronDownIcon
              aria-hidden
              className={cn(
                "size-3.5 transition-transform duration-150 motion-reduce:transition-none",
                showAll && "rotate-180",
              )}
            />
          </InlineButton>
        </div>
      ) : null}
      {heldOrgMessages.length === 0 ? null : (
        <div
          className={cn(
            "flex items-center justify-between gap-2 px-3.5 py-2 text-sm text-muted-foreground",
            items.length > 0 && "border-t border-border/70",
          )}
        >
          {heldLabel}
          <Button
            size="xs"
            variant="ghost-muted"
            disabled={busyRunId !== null}
            onClick={() => void sendQueuedMessage(heldOrgMessages[0]!.run.id)}
          >
            <ArrowUpIcon />
            Send now
          </Button>
        </div>
      )}
    </section>
  );

  return insideNabla && queueDockSlot !== null ? createPortal(section, queueDockSlot) : section;
}

type QueuedRunMessage = NonNullable<ThreadQueueProjection["messages"][number]>;

/** A queued turn wears its sent form's attribution; only the dashed edge and controls differ. */
function QueuedMessage(props: {
  readonly docked?: boolean;
  readonly environmentId: EnvironmentId;
  readonly message: QueuedRunMessage | undefined;
  readonly previewText: string;
  readonly thumbnails: ReadonlyArray<ChatImageAttachment>;
  readonly isEditing: boolean;
  readonly timestampFormat: TimestampFormat;
  readonly onOpenThread: (threadId: ThreadId, environmentId?: EnvironmentId) => void;
  readonly children: ReactNode;
  readonly onImageExpand: (preview: ExpandedImagePreview) => void;
}) {
  const presentation = props.message ? resolveUserMessagePresentation(props.message) : null;
  const attribution = presentation?.attribution ?? null;
  const scheduledTaskId = presentation?.scheduledTaskId;
  const routineId = nablaRoutineOf(scheduledTaskId);
  const senderThreadId = props.message?.senderThreadId;
  // A linked environment's agent sent it from a thread there.
  const senderRef =
    props.message?.linkedSender ??
    (senderThreadId === undefined ? null : scopeThreadRef(props.environmentId, senderThreadId));
  const [expanded, setExpanded] = useState(false);
  const taskTitle = useScheduledTaskTitle(props.environmentId, scheduledTaskId);
  const senderShell = useQuietThreadShell(attribution === "agent" ? senderRef : null);
  const linkedSenderEnvironment = useEnvironment(
    props.message?.linkedSender?.environmentId ?? null,
  );
  const fold =
    attribution === "automation"
      ? {
          icon: CalendarClockIcon,
          label: scheduledMessageLabel(scheduledTaskId),
          summary: taskTitle ?? props.previewText.split(/\r?\n/, 1)[0] ?? "",
        }
      : attribution === "agent"
        ? {
            icon: MessagesSquareIcon,
            label:
              senderShell?.title.trim() || props.message?.linkedSender?.title.trim() || "Agent",
            summary: props.previewText.split(/\r?\n/).find((line) => line.trim()) ?? "",
          }
        : null;
  const bodyVisible = fold === null || expanded;

  const thumbnailStrip =
    props.thumbnails.length > 0 ? (
      <span className="flex flex-wrap items-center gap-1">
        {props.thumbnails.map((thumbnail) => (
          <button
            key={thumbnail.id}
            type="button"
            aria-label={`Preview ${thumbnail.name}`}
            disabled={!thumbnail.previewUrl}
            className="size-8 overflow-hidden rounded-md border border-border/70 bg-background enabled:cursor-zoom-in"
            onPointerDown={(event) => event.preventDefault()}
            onClick={() => {
              const preview = buildExpandedImagePreview(props.thumbnails, thumbnail.id);
              if (preview) props.onImageExpand(preview);
            }}
          >
            {thumbnail.previewUrl ? (
              <img
                src={thumbnail.previewUrl}
                alt={thumbnail.name}
                className="size-full object-cover"
              />
            ) : (
              <span aria-label={thumbnail.name} className="block size-full bg-muted/60" />
            )}
          </button>
        ))}
      </span>
    ) : null;

  const metadataLinks = props.message ? (
    <span className="me-1 flex items-center gap-2 px-1 opacity-0 transition-opacity duration-200 pointer-coarse:opacity-100 focus-within:opacity-100 group-hover/queued:opacity-100">
      {attribution === "agent" &&
      senderRef &&
      // Only an environment this client is connected to can open the sender's thread there.
      (props.message?.linkedSender === undefined || linkedSenderEnvironment !== null) ? (
        <InlineButton
          tone="muted"
          onClick={() => props.onOpenThread(senderRef.threadId, senderRef.environmentId)}
        >
          Open thread
        </InlineButton>
      ) : null}
      {routineId !== null ? (
        <NablaRoutineLink environmentId={props.environmentId} routineId={routineId} />
      ) : scheduledTaskId ? (
        <InlineButton
          tone="muted"
          render={
            <Link
              to="/settings/scheduled-tasks"
              search={{ environmentId: props.environmentId, taskId: scheduledTaskId }}
            />
          }
        >
          Open automation
        </InlineButton>
      ) : null}
      <TimelineRowTimestamp
        createdAt={DateTime.formatIso(props.message.createdAt)}
        timestampFormat={props.timestampFormat}
        alwaysVisible
      />
    </span>
  ) : null;

  if (props.docked) {
    return (
      <>
        <div className="flex min-w-0 flex-1 flex-col gap-1 text-sm leading-snug @max-md/composer-surface:flex-auto">
          {attribution === "nabla-engine" ? (
            <p className="text-2xs text-muted-foreground">Sent by Nabla</p>
          ) : null}
          {presentation?.guestName === undefined ? null : (
            <GuestMessageName name={presentation.guestName} />
          )}
          {fold ? (
            <FoldedMessageHeader
              icon={fold.icon}
              label={fold.label}
              summary={fold.summary}
              expanded={expanded}
              onToggle={() => setExpanded((value) => !value)}
            />
          ) : null}
          {bodyVisible ? (
            <div className={cn("flex flex-col gap-1.5", fold !== null && "max-h-48 overflow-auto")}>
              {thumbnailStrip}
              {props.previewText ? (
                <p
                  className={cn(
                    "whitespace-pre-wrap wrap-anywhere",
                    props.isEditing ? "font-medium text-foreground" : "text-foreground/85",
                  )}
                >
                  {props.previewText}
                </p>
              ) : null}
            </div>
          ) : null}
        </div>
        <div className="flex shrink-0 items-center gap-0.5 text-xs text-muted-foreground @max-md/composer-surface:max-w-full">
          {metadataLinks}
          {props.children}
        </div>
      </>
    );
  }

  return (
    <>
      {attribution === "nabla-engine" ? (
        <p className="me-1 text-2xs text-muted-foreground/70">Sent by Nabla</p>
      ) : null}
      {presentation?.guestName === undefined ? null : (
        <GuestMessageName name={presentation.guestName} />
      )}
      {/* Dashed and unfilled: a turn that has not been sent yet. */}
      <div
        className={cn(
          "flex min-w-0 max-w-[80%] flex-col rounded-2xl border border-dashed text-sm",
          props.isEditing
            ? "border-primary/60 text-foreground"
            : attribution === "guest"
              ? "border-guest/50 text-muted-foreground"
              : "border-muted-foreground/40 text-muted-foreground",
          fold === null && "px-3 py-2",
          fold !== null && expanded && "w-full",
        )}
      >
        {fold ? (
          <FoldedMessageHeader
            icon={fold.icon}
            label={fold.label}
            summary={fold.summary}
            expanded={expanded}
            onToggle={() => setExpanded((value) => !value)}
          />
        ) : null}
        {bodyVisible ? (
          <div
            className={cn(
              "flex flex-col gap-2",
              fold !== null && "max-h-96 overflow-auto px-3 pb-2",
            )}
          >
            {thumbnailStrip}
            {/* In full, like a sent turn: a queued message is read before it is sent. */}
            {props.previewText ? (
              <p className="whitespace-pre-wrap wrap-anywhere">{props.previewText}</p>
            ) : null}
          </div>
        ) : null}
      </div>
      <div className="flex items-center gap-0.5 pe-1 text-xs text-muted-foreground">
        {metadataLinks}
        {props.children}
      </div>
    </>
  );
}

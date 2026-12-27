import { useAtomValue } from "@effect/atom-react";
import type { HandoffTimelineRun } from "@nabla-engine/client-runtime/handoff";
import type { EnvironmentThreadStructure } from "@nabla-engine/client-runtime/state/shell";
import { canForkProjectedAssistantItem } from "@nabla-engine/client-runtime/state/thread-workflows";
import type { ScopedThreadRef } from "@nabla-engine/contracts";
import type { TimestampFormat } from "@nabla-engine/contracts/settings";
import { formatDuration } from "@nabla-engine/shared/orchestrationTiming";
import { Atom } from "effect/reactivity";
import { use, useRef, useState, type ReactNode } from "react";

import { resolveAssistantMessageCopyState } from "../components/chat/MessagesTimeline.logic";
import { TimelineRowCtx, type TimelineRow } from "../components/chat/timelineRowContext";
import {
  ANCHORED_COPY_TOAST_TIMEOUT_MS,
  showAnchoredCopyErrorToast,
} from "../components/ui/anchoredCopyToast";
import { Popover, PopoverPopup, PopoverTrigger } from "../components/ui/popover";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { useCopyToClipboard } from "../hooks/useCopyToClipboard";
import { cn } from "../lib/utils";
import { useQuietThreadProjection } from "../state/entities";
import { environmentThreadDetails } from "../state/threads";
import { useV2ItemSupport } from "../state/v2ItemSupport";
import { formatChatTimestampTooltip, formatDayAwareTimestamp } from "../timestampFormat";
import type { ChatMessage } from "../types";
import { useNablaTurnAuthor } from "./NablaTurnAuthorHeader";
import "./nablaTimeline.css";
import { computeNablaRunDurationMs, formatNablaTurnTokens } from "./nablaTimeline.logic";

const EMPTY_QUIET_THREAD_ATOM = Atom.make<EnvironmentThreadStructure | null>(null).pipe(
  Atom.withLabel("nabla-turn-tail:empty-thread"),
);

function messageFallbackDurationMs(message: ChatMessage): number | null {
  if (message.streaming) return null;
  const start = Date.parse(message.createdAt);
  const end = Date.parse(message.updatedAt);
  return Number.isFinite(start) && Number.isFinite(end) && end > start ? end - start : null;
}

/**
 * Nabla's calm hover `.tail-action` strip beneath assistant answers (`Xs · Details · Copy · Reply · Fork`)
 * with a compact `TurnDetails` popover reading run metadata only when opened.
 */
export function NablaTurnTailActions(props: {
  readonly className?: string | undefined;
  readonly projectedItem?: Extract<TimelineRow, { kind: "message" }>["projectedItem"] | undefined;
  readonly message: ChatMessage;
  readonly showCopyButton: boolean;
  readonly copyStreaming: boolean;
  readonly alwaysVisible?: boolean | undefined;
  readonly statusBadge?: ReactNode | undefined;
  readonly onReply?: (() => void) | null | undefined;
}) {
  const ctx = use(TimelineRowCtx);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const copyRef = useRef<HTMLButtonElement>(null);
  const { copyToClipboard, isCopied } = useCopyToClipboard<void>({
    onError: (error: Error) => showAnchoredCopyErrorToast(copyRef, error),
    timeout: ANCHORED_COPY_TOAST_TIMEOUT_MS,
  });

  const runId = props.message.runId ?? null;
  const runDurationMs = useAtomValue(
    ctx.threadRef !== null && runId !== null
      ? environmentThreadDetails.quietThreadAtom(ctx.threadRef)
      : EMPTY_QUIET_THREAD_ATOM,
    (thread) => {
      if (thread === null || runId === null) return null;
      const run = thread.projection.runs.find((candidate) => candidate.id === runId);
      return computeNablaRunDurationMs(run);
    },
  );

  const durationMs = runDurationMs ?? messageFallbackDurationMs(props.message);
  const durationLabel = durationMs !== null ? formatDuration(durationMs) : null;
  const timeLabel = props.message.streaming
    ? null
    : formatDayAwareTimestamp(props.message.updatedAt, ctx.timestampFormat);

  const copyState = resolveAssistantMessageCopyState({
    text: props.message.text ?? null,
    showCopyButton: props.showCopyButton,
    streaming: props.copyStreaming,
  });

  const visible = props.alwaysVisible === true || detailsOpen;

  return (
    <div
      data-nabla-turn-tail=""
      data-open={detailsOpen ? "true" : "false"}
      className={cn(
        "flex flex-wrap items-center gap-1 text-2xs text-muted-foreground tabular-nums transition-opacity duration-150",
        visible
          ? "opacity-100"
          : "opacity-0 pointer-coarse:opacity-100 focus-within:opacity-100 group-hover/assistant:opacity-100",
        props.className,
      )}
    >
      {props.statusBadge}
      {!props.message.streaming && (durationLabel || timeLabel) ? (
        <Tooltip>
          <TooltipTrigger
            render={
              <span
                data-nabla-turn-timing=""
                className="me-1 inline-flex items-center gap-1 whitespace-nowrap text-2xs text-muted-foreground tabular-nums"
              />
            }
          >
            {durationLabel ? <span data-nabla-turn-duration="">{durationLabel}</span> : null}
            {durationLabel && timeLabel ? <span aria-hidden="true">·</span> : null}
            {timeLabel ? <span data-nabla-turn-time="">{timeLabel}</span> : null}
          </TooltipTrigger>
          <TooltipPopup>
            {formatChatTimestampTooltip(props.message.updatedAt, ctx.timestampFormat)}
          </TooltipPopup>
        </Tooltip>
      ) : null}
      {!props.message.streaming ? (
        <Popover open={detailsOpen} onOpenChange={setDetailsOpen}>
          <PopoverTrigger render={<button type="button" data-nabla-tail-action="details" />}>
            Details
          </PopoverTrigger>
          <PopoverPopup
            side="top"
            align="start"
            width="sm"
            padding="compact"
            aria-label="Turn details"
          >
            {detailsOpen ? (
              <NablaTurnDetailsContent
                threadRef={ctx.threadRef}
                runs={ctx.runs}
                message={props.message}
                timestampFormat={ctx.timestampFormat}
              />
            ) : null}
          </PopoverPopup>
        </Popover>
      ) : null}
      {copyState.visible ? (
        <button
          ref={copyRef}
          type="button"
          className={cn(isCopied && "text-success")}
          data-nabla-tail-action="copy"
          aria-label={isCopied ? "Copied message" : "Copy message"}
          disabled={isCopied}
          onClick={() => copyToClipboard(copyState.text ?? "")}
        >
          {isCopied ? "Copied" : "Copy"}
        </button>
      ) : null}
      {!props.message.streaming && props.onReply ? (
        <Tooltip>
          <TooltipTrigger
            render={
              <button
                type="button"
                data-nabla-tail-action="reply"
                aria-label="Reply to this response"
                onClick={props.onReply}
              />
            }
          >
            Reply
          </TooltipTrigger>
          <TooltipPopup side="top">Reply to this response</TooltipPopup>
        </Tooltip>
      ) : null}
      {!props.message.streaming && props.projectedItem?.item.type === "assistant_message" ? (
        <NablaTurnForkButton projectedItem={props.projectedItem} />
      ) : null}
    </div>
  );
}

function NablaTurnDetailsFact(props: { readonly label: string; readonly children: ReactNode }) {
  return (
    <div>
      <dt className="text-2xs text-muted-foreground">{props.label}</dt>
      <dd className="text-xs text-foreground break-words">{props.children}</dd>
    </div>
  );
}

function NablaTurnDetailsContent(props: {
  readonly threadRef: ScopedThreadRef | null;
  readonly runs: ReadonlyArray<HandoffTimelineRun>;
  readonly message: ChatMessage;
  readonly timestampFormat: TimestampFormat;
}) {
  const author = useNablaTurnAuthor(props.threadRef, props.runs, props.message.runId, "Nabla");
  const thread = useQuietThreadProjection(props.threadRef);
  const runId = props.message.runId ?? null;
  const run =
    runId === null
      ? undefined
      : thread?.projection.runs.find((candidate) => candidate.id === runId);

  const attemptIds = new Set(
    runId === null
      ? []
      : (thread?.projection.attempts ?? [])
          .filter((attempt) => attempt.runId === runId)
          .map((attempt) => attempt.id),
  );
  const turnsForRun =
    attemptIds.size === 0
      ? []
      : (thread?.projection.providerTurns ?? []).filter(
          (turn) => turn.runAttemptId !== null && attemptIds.has(turn.runAttemptId),
        );

  const durationMs = computeNablaRunDurationMs(run) ?? messageFallbackDurationMs(props.message);
  const durationLabel = durationMs !== null ? formatDuration(durationMs) : null;
  const tokensLabel = formatNablaTurnTokens(turnsForRun);
  const reportedModel =
    turnsForRun.findLast((turn) => Boolean(turn.model))?.model ?? author.modelRaw;
  const displayModel = author.modelLabel ?? reportedModel;
  const timestamp = formatChatTimestampTooltip(props.message.updatedAt, props.timestampFormat);

  return (
    <dl data-nabla-turn-details="" className="space-y-2 text-xs">
      <NablaTurnDetailsFact label="Agent">{author.name}</NablaTurnDetailsFact>
      {displayModel ? (
        <NablaTurnDetailsFact label="Model">
          <span>{displayModel}</span>
          {reportedModel && reportedModel !== displayModel ? (
            <span className="mt-0.5 block font-mono text-2xs text-muted-foreground break-all">
              {reportedModel}
            </span>
          ) : null}
        </NablaTurnDetailsFact>
      ) : null}
      {durationLabel ? (
        <NablaTurnDetailsFact label="Duration">
          <span className="tabular-nums">{durationLabel}</span>
        </NablaTurnDetailsFact>
      ) : null}
      {tokensLabel ? (
        <NablaTurnDetailsFact label="Tokens">
          <span className="tabular-nums">{tokensLabel}</span>
        </NablaTurnDetailsFact>
      ) : null}
      {run?.status ? (
        <NablaTurnDetailsFact label="Status">{run.status}</NablaTurnDetailsFact>
      ) : null}
      {timestamp ? (
        <NablaTurnDetailsFact label="Time">
          <span className="tabular-nums">{timestamp}</span>
        </NablaTurnDetailsFact>
      ) : null}
    </dl>
  );
}

function NablaTurnForkButton(props: {
  readonly projectedItem: NonNullable<Extract<TimelineRow, { kind: "message" }>["projectedItem"]>;
}) {
  const ctx = use(TimelineRowCtx);
  const [busy, setBusy] = useState(false);
  const support = useV2ItemSupport({
    environmentId: ctx.activeThreadEnvironmentId,
    sourceThreadId: props.projectedItem.sourceThreadId,
    sourceItemId: props.projectedItem.sourceItemId,
  });
  const canFork = canForkProjectedAssistantItem({
    projectedItem: props.projectedItem,
    capabilities: support.providerSession?.capabilities,
  });

  const onForkFromRun = ctx.onForkFromRun;
  if (!canFork || onForkFromRun === undefined || props.projectedItem.item.runId === null) {
    return null;
  }
  const runId = props.projectedItem.item.runId;

  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <button
            type="button"
            data-nabla-tail-action="fork"
            aria-label="Fork from this response"
            disabled={busy}
            onClick={() => {
              setBusy(true);
              void onForkFromRun({
                sourceThreadId: props.projectedItem.sourceThreadId,
                runId,
              }).finally(() => setBusy(false));
            }}
          />
        }
      >
        {busy ? "Forking…" : "Fork"}
      </TooltipTrigger>
      <TooltipPopup side="top">Fork from this response</TooltipPopup>
    </Tooltip>
  );
}

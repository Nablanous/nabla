import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import {
  AuthOrchestrationOperateScope,
  type EnvironmentId,
  type OrchestrationV2ProjectedTurnItem,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import { buildCallOf, buildToolOf } from "@nabla-engine/shared/nablaBuildCards";
import { useBlocker, useParams } from "@tanstack/react-router";
import * as Option from "effect/Option";
import { useRef, useState } from "react";

import {
  TimelineRowCtx,
  type TimelineRowSharedState,
  type WorkGroupViewState,
} from "../../components/chat/timelineRowContext";
import { Skeleton } from "../../components/ui/skeleton";
import { useTheme } from "../../hooks/useTheme";
import { usePrimaryEnvironmentId } from "../../state/environments";
import { useTurnItemDetail } from "../../state/queries";
import { useEnvironmentScope } from "../../state/session";
import { useEnvironmentThread } from "../../state/threads";
import { NablaErrorState } from "../ui";
import BuildCard from "./BuildCard";

const EMPTY_PENDING_APPROVALS = new Map();
const EMPTY_ARRAY = [] as const;
const EMPTY_RUN_IDS = new Set<never>();
const NOOP = () => undefined;
const NOOP_WORK_GROUP_STATE: WorkGroupViewState = {
  scrollPositions: new Map(),
  expandedEntries: new Set(),
};

function CardInThread({
  environmentId,
  threadId,
  itemId,
  onRetryThread,
}: {
  readonly environmentId: EnvironmentId;
  readonly threadId: ThreadId;
  readonly itemId: TurnItemId;
  readonly onRetryThread: () => void;
}) {
  const threadState = useEnvironmentThread(environmentId, threadId);
  const canOperateThread = useEnvironmentScope(environmentId, AuthOrchestrationOperateScope);
  const { resolvedTheme } = useTheme();
  const listRef = useRef(null);

  const projection = Option.getOrNull(threadState.data);
  const live = threadState.status === "live" && projection !== null;
  // useBuildCard reads what a chat still loads as closed, and a kept copy can lack the answer, so
  // the card waits for the live chat. From then on it stays through a reconnect, as it does in Chat.
  const [wasLive, setWasLive] = useState(false);
  if (live && !wasLive) setWasLive(true);
  const threadReady = projection !== null && (live || wasLive);

  const foundRow = threadReady
    ? projection.visibleTurnItems.find(
        (row) => row.item.id === itemId || row.sourceItemId === itemId,
      )
    : undefined;

  const detail = useTurnItemDetail(
    threadReady && foundRow === undefined
      ? { environmentId, threadId, itemId, revision: `open-card:${itemId}` }
      : null,
  );

  const runs = projection?.runs ?? EMPTY_ARRAY;
  const ctx: TimelineRowSharedState = {
    pendingApprovals: EMPTY_PENDING_APPROVALS,
    respondingRequestIds: EMPTY_ARRAY,
    canOperateThread,
    onRespondToApproval: undefined,
    citationRequest: null,
    onReplyToResponse: undefined,
    listRef,
    timestampFormat: "24-hour",
    routeThreadKey: "",
    threadRef: scopeThreadRef(environmentId, threadId),
    markdownCwd: undefined,
    resolvedTheme,
    workspaceRoot: undefined,
    skills: EMPTY_ARRAY,
    runs,
    activeThreadEnvironmentId: environmentId,
    onRevertToTurnCount: NOOP,
    onUseArtifactTemplate: NOOP,
    onSendAppMessage: undefined,
    onAppFullscreenChange: NOOP,
    onRunShellCommand: undefined,
    findActive: false,
    onImageExpand: NOOP,
    onOpenToolDiff: undefined,
    onOpenTurnDiff: undefined,
    renderHtmlRender: undefined,
    turnItemSource: undefined,
    onOpenThread: NOOP,
    workflowOpening: null,
    onForkFromRun: undefined,
    onToggleTurnFold: NOOP,
    onToggleAttemptFold: NOOP,
    onFileOpen: NOOP,
    onFileDownload: NOOP,
    openPullRequest: NOOP,
    onToggleWorkGroup: NOOP,
    onToggleWorkEntry: NOOP,
    onCancelWorktreeSetup: null,
    retryableWorkspacePreparationRunIds: EMPTY_RUN_IDS,
    onRetryWorkspacePreparation: null,
    onWorktreeSetupWorkLocally: null,
    onOpenWorktreeSetupTerminal: null,
    workGroupViewState: NOOP_WORK_GROUP_STATE,
  };

  if (threadState.status === "deleted" || (Option.isSome(threadState.error) && !threadReady)) {
    return <NablaErrorState title="Couldn't load this card" onRetry={onRetryThread} />;
  }

  if (!threadReady) {
    return <Skeleton shape="card" className="h-40" aria-label="Loading" />;
  }

  let row: OrchestrationV2ProjectedTurnItem;
  if (foundRow !== undefined) {
    if (buildToolOf(foundRow.item) === undefined) {
      return <NablaErrorState title="Couldn't load this card" onRetry={onRetryThread} />;
    }
    row = foundRow;
  } else {
    if (detail.isPending) {
      return <Skeleton shape="card" className="h-40" aria-label="Loading" />;
    }
    const fetched = detail.data?.item;
    if (
      detail.error !== null ||
      fetched == null ||
      fetched.type !== "dynamic_tool" ||
      fetched.threadId !== threadId ||
      buildToolOf(fetched) === undefined ||
      buildCallOf(fetched) === null
    ) {
      return <NablaErrorState title="Couldn't load this card" onRetry={detail.refresh} />;
    }
    const earliestPosition = projection.visibleTurnItems.reduce(
      (min, entry) => Math.min(min, entry.position),
      0,
    );
    row = {
      position: earliestPosition - 1,
      visibility: "local",
      sourceThreadId: threadId,
      sourceItemId: fetched.id,
      item: fetched,
    };
  }

  return (
    <TimelineRowCtx.Provider value={ctx}>
      <BuildCard row={row} />
    </TimelineRowCtx.Provider>
  );
}

/** `/nabla/card/<threadId>/<itemId>`: one Chat builder card framed inside Inbox (D912). */
export function NablaCardPage({
  threadId,
  itemId,
}: {
  readonly threadId: string;
  readonly itemId: string;
}) {
  const environmentId = usePrimaryEnvironmentId();
  const [retryCount, setRetryCount] = useState(0);

  useBlocker({
    enableBeforeUnload: false,
    shouldBlockFn: ({ current, next }) => next.pathname !== current.pathname,
  });

  const validIds = threadId.trim().length > 0 && itemId.trim().length > 0;
  return (
    <div
      data-nabla-card-page=""
      className="min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto bg-transparent text-foreground"
    >
      {!validIds ? (
        <NablaErrorState title="Couldn't load this card" />
      ) : environmentId === null ? (
        <Skeleton shape="card" className="h-40" aria-label="Loading" />
      ) : (
        <CardInThread
          key={`${environmentId}\0${threadId}\0${itemId}\0${retryCount}`}
          environmentId={environmentId}
          threadId={ThreadId.make(threadId)}
          itemId={TurnItemId.make(itemId)}
          onRetryThread={() => setRetryCount((count) => count + 1)}
        />
      )}
    </div>
  );
}

export function NablaCardRoute() {
  const { threadId, itemId } = useParams({ from: "/_chat/nabla/card/$threadId/$itemId" });
  return <NablaCardPage threadId={threadId} itemId={itemId} />;
}

import type {
  EnvironmentId,
  OrchestrationV2ProviderFailureClass,
  ProviderInstanceId,
  ServerProvider,
  ThreadId,
} from "@nabla-engine/contracts";
import type { LegendListRef } from "@legendapp/list/react";
import type { Dispatch, RefObject, SetStateAction } from "react";
import { useChatCanvas } from "./ChatCanvasContext";
import {
  dismissProviderStatusBannerForSession,
  ProviderStatusBanner,
} from "./ProviderStatusBanner";
import { dismissThreadErrorBannerForSession, ThreadErrorBanner } from "./ThreadErrorBanner";
import { ThreadFailureNotice } from "./ThreadFailureNotice";

/**
 * The banners pinned above the timeline. The dismiss handlers are built here from plain
 * values, so a ChatView render that changes neither banner leaves both cached.
 */
export function ChatBannerLane(props: {
  environmentId: EnvironmentId;
  providerStatus: ServerProvider | null;
  providerStatusDismissalKey: string | null;
  onOpenProviderSetup: (instanceId: ProviderInstanceId) => void;
  threadId: ThreadId;
  threadError: string | null;
  threadErrorClass: OrchestrationV2ProviderFailureClass | null;
  threadErrorCode: string | null;
  threadErrorBannerKey: string | null;
  setThreadError: (threadId: ThreadId | null, error: string | null) => void;
  setThreadErrorBannerDismissTick: Dispatch<SetStateAction<number>>;
  /** The failed turn's timeline row, when that row has the error instead of the banner. */
  failedRowId: string | null;
  timelineListRef: RefObject<LegendListRef | null>;
  composerTimelineInset: number;
  onShowRow: (rowId: string) => void;
}) {
  const {
    providerStatus,
    providerStatusDismissalKey,
    onOpenProviderSetup,
    threadId,
    threadError,
    threadErrorClass,
    threadErrorCode,
    threadErrorBannerKey,
    setThreadError,
    setThreadErrorBannerDismissTick,
  } = props;
  const findBarBottom = useChatCanvas()?.detailsCardTopInset ?? 0;
  const dismissThreadError = () => {
    setThreadError(threadId, null);
    dismissThreadErrorBannerForSession(threadErrorBannerKey);
    setThreadErrorBannerDismissTick((tick) => tick + 1);
  };
  return (
    <div
      className="chat-banner-lane pointer-events-none absolute top-0 z-30 flex flex-col"
      // Nabla: the lane starts below the Find bar, and ChatCanvas ends it before the floating
      // thread details card.
      style={{
        top: findBarBottom,
        insetInlineEnd: "var(--chat-banner-inset-end, var(--chat-lane-inset-end, 0px))",
      }}
    >
      <ProviderStatusBanner
        environmentId={props.environmentId}
        status={providerStatus}
        onDismiss={() => dismissProviderStatusBannerForSession(providerStatusDismissalKey)}
        onOpenProviderSetup={onOpenProviderSetup}
      />
      <ThreadErrorBanner
        error={threadError}
        errorClass={threadErrorClass}
        errorCode={threadErrorCode}
        onDismiss={dismissThreadError}
      />
      {props.failedRowId === null ? null : (
        <ThreadFailureNotice
          rowId={props.failedRowId}
          listRef={props.timelineListRef}
          findBarBottom={findBarBottom}
          composerInset={props.composerTimelineInset}
          onShow={props.onShowRow}
          onDismiss={dismissThreadError}
        />
      )}
    </div>
  );
}

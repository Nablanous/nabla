import type { ScopedThreadRef } from "@nabla-engine/contracts";
import { useLayoutEffect } from "react";

import type { ChatCanvasPreview } from "../components/chat/chatCanvasLayout";
import type { PreviewMiniPlayerState } from "../previewMiniPlayerStore";
import { laterPart } from "./laterPart";

interface MiniPlayerBridgeProps {
  readonly threadRef: ScopedThreadRef;
  readonly miniPlayer: PreviewMiniPlayerState;
  readonly renderPlayer: boolean;
  readonly onCanvasPreview: (preview: ChatCanvasPreview | null) => void;
}

/**
 * Loads `ThreadPreviewMiniPlayer` (and its canvas-source hook and stores) only while a mini-player
 * is active, leaving the original module untouched with one single store instance.
 */
export const LazyThreadPreviewMiniPlayer = laterPart(
  () =>
    import("../components/preview/ThreadPreviewMiniPlayer").then((module) => {
      const { ThreadPreviewMiniPlayer, useThreadPreviewCanvasSource } = module;
      return function ThreadPreviewMiniPlayerWithCanvas({
        threadRef,
        miniPlayer,
        renderPlayer,
        onCanvasPreview,
      }: MiniPlayerBridgeProps) {
        const preview = useThreadPreviewCanvasSource(threadRef, miniPlayer);
        // oxlint-disable-next-line engine/no-unreasoned-state-sync -- forwards canvas geometry computed by the lazy mini-player hook to ChatView
        useLayoutEffect(() => {
          onCanvasPreview(preview);
          return () => onCanvasPreview(null);
        }, [onCanvasPreview, preview]);
        return renderPlayer ? (
          <ThreadPreviewMiniPlayer threadRef={threadRef} miniPlayer={miniPlayer} />
        ) : null;
      };
    }),
  { ahead: 4 },
);

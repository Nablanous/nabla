import type { EnvironmentId, ScopedThreadRef } from "@nabla-engine/contracts";
import {
  HTML_RENDER_COLUMN_WIDTH,
  htmlRenderFileName,
  htmlRenderFrameHeight,
  type HtmlRenderReference,
} from "@nabla-engine/shared/htmlRender";
import { Maximize2Icon } from "lucide-react";
import { useEffect, useState } from "react";

import { useAssetUrlRefresh } from "~/assets/assetUrls";
import { useLongLivedAssetUrl } from "~/assets/longLivedAssetUrls";

import { HtmlRenderDocument } from "../files/BrowserDocumentFrame";
import { Button } from "../ui/button";
import { useHtmlPage } from "~/nabla/htmlPageLoad";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../ui/tooltip";
import { HtmlRenderDialog } from "./HtmlRenderDialog";
import { observeResize } from "~/lib/observeResize";

const MIN_URL_LIFE_MS = 5 * 60_000;

export function HtmlRenderFrame(props: {
  readonly environmentId: EnvironmentId;
  readonly htmlRender: HtmlRenderReference;
  readonly threadRef: ScopedThreadRef | undefined;
  readonly onFullscreenChange?: (fullscreen: boolean) => void;
}) {
  const { attachmentId, title } = props.htmlRender;
  const [width, setWidth] = useState(HTML_RENDER_COLUMN_WIDTH);
  const observeBox = (box: HTMLDivElement) => {
    setWidth(box.clientWidth);
    return observeResize(box, ([entry]) => {
      if (entry) setWidth(entry.contentRect.width);
    });
  };
  // Client fonts can exceed the server-measured height and cause nested scrolling.
  const [contentHeight, setContentHeight] = useState<number>();
  const height = htmlRenderFrameHeight(props.htmlRender, width, contentHeight);
  const fileName = htmlRenderFileName(title);
  const resource = {
    _tag: "attachment" as const,
    attachmentId,
    fileName,
    mimeType: "text/html",
    disposition: "inline" as const,
  };
  // The frame keeps the first URL it loads, so later mints do not reload the page.
  const [loaded, setLoaded] = useState<{ src: string; expiresAt: number } | null>(null);
  const assetUrl = useLongLivedAssetUrl(loaded === null ? props.environmentId : null, resource);
  if (loaded === null && assetUrl._tag === "Success") {
    setLoaded({ src: assetUrl.url, expiresAt: assetUrl.expiresAt });
  }
  const refresh = useAssetUrlRefresh(props.environmentId, resource);
  const { src, alert, onFailure } = useHtmlPage(
    loaded?.src ?? (assetUrl._tag === "Failure" ? null : undefined),
    refresh,
  );
  const [expandedSrc, setExpandedSrc] = useState<string | null>();
  const { onFullscreenChange } = props;
  // Tied to the viewer's lifetime: unmounting while expanded must still release
  // the timeline's follow pin, which a close handler alone never reaches.
  const expanded = expandedSrc !== undefined;
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- holds the parent's fullscreen pin while expanded and releases it on collapse or unmount
  useEffect(() => {
    if (!expanded) return;
    onFullscreenChange?.(true);
    return () => onFullscreenChange?.(false);
  }, [expanded, onFullscreenChange]);

  return (
    <div
      ref={observeBox}
      className="group/html-render relative"
      style={{ height: alert ? undefined : height }}
    >
      {alert ??
        (src ? (
          <>
            <HtmlRenderDocument
              src={src}
              title={title}
              threadRef={props.threadRef}
              className="block size-full"
              onFailure={onFailure}
              onContentHeight={setContentHeight}
              onFullscreenChange={onFullscreenChange}
            />
            <div className="absolute end-2 top-2 flex gap-1 opacity-0 transition-opacity duration-150 focus-within:opacity-100 group-hover/html-render:opacity-100 pointer-coarse:opacity-100">
              <Tooltip>
                <TooltipTrigger
                  render={
                    <Button
                      aria-label="Open full screen"
                      size="icon-xs"
                      variant="glass"
                      onClick={async () => {
                        const url =
                          loaded?.src === src && loaded.expiresAt - Date.now() > MIN_URL_LIFE_MS
                            ? src
                            : await refresh().catch(() => null);
                        setExpandedSrc(url);
                      }}
                    />
                  }
                >
                  <Maximize2Icon className="size-3.5" />
                </TooltipTrigger>
                <TooltipPopup side="left">Open full screen</TooltipPopup>
              </Tooltip>
            </div>
          </>
        ) : null)}
      {expandedSrc !== undefined ? (
        <HtmlRenderDialog
          src={expandedSrc}
          refresh={refresh}
          htmlRender={props.htmlRender}
          threadRef={props.threadRef}
          onClose={() => setExpandedSrc(undefined)}
        />
      ) : null}
    </div>
  );
}

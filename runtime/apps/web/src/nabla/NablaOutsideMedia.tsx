import { ImageIcon } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { outsideMediaHost } from "./outsideMedia.logic";

/** What the reader already chose to load in this window; a row that scrolls away and comes back does not ask again. */
const chosen = new Set<string>();

const NOUN = { image: "picture", video: "video", audio: "audio" } as const;

/** Draws a message's outside picture, video or audio only after a click (`outsideMediaHost`). */
export function NablaOutsideMedia(props: {
  readonly uri: string;
  readonly kind: keyof typeof NOUN;
  readonly alt: string;
  readonly copyMarkdown: string | undefined;
  readonly children: ReactNode;
}) {
  const { uri } = props;
  const [loaded, setLoaded] = useState(() => chosen.has(uri));
  const host = loaded ? null : outsideMediaHost(uri, window.location.origin);
  if (host === null) return props.children;
  const button = (
    <button
      type="button"
      data-outside-media
      data-markdown-copy={props.copyMarkdown}
      className="inline-flex max-w-full cursor-pointer items-center gap-1.5 rounded-md border border-border/60 px-2 py-1 align-middle text-xs text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
      onClick={(event) => {
        // A picture inside a link: this click loads it, the next one follows the link.
        event.preventDefault();
        event.stopPropagation();
        chosen.add(uri);
        setLoaded(true);
      }}
    >
      <ImageIcon aria-hidden className="size-3.5 shrink-0" />
      <span className="truncate">
        Load {NOUN[props.kind]} from {host}
      </span>
    </button>
  );
  if (!props.alt) return button;
  return (
    <Tooltip>
      <TooltipTrigger render={button} />
      <TooltipPopup>{props.alt}</TooltipPopup>
    </Tooltip>
  );
}

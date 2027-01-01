import { useState, type ComponentProps } from "react";

import type { ThreadDetailsPanel as OriginalThreadDetailsPanel } from "../components/chat/ThreadDetailsPanel";
import { selectThreadPanelOpen, useRightPanelStore } from "../rightPanelStore";
import { laterPart } from "./laterPart";

const Panel = laterPart(
  () => import("../components/chat/ThreadDetailsPanel").then((module) => module.ThreadDetailsPanel),
  { ahead: 2 },
);

/**
 * Build-time swap for `ThreadDetailsPanel`: keeps the panel and its git/scripts/automations/usage
 * tree out of startup Chat JS until opened, then stays mounted so popover close animations finish.
 */
export function ThreadDetailsPanel(props: ComponentProps<typeof OriginalThreadDetailsPanel>) {
  const threadRef = { environmentId: props.environmentId, threadId: props.threadId };
  const storeInlineOpen = useRightPanelStore((state) =>
    selectThreadPanelOpen(state.threadPanelVisibilityByThreadKey, threadRef, "inline"),
  );
  const popoverOpen = useRightPanelStore((state) =>
    selectThreadPanelOpen(state.threadPanelVisibilityByThreadKey, threadRef, "popover"),
  );
  const open = (props.inlineOpen ?? storeInlineOpen) || popoverOpen;
  const [mounted, setMounted] = useState(open);
  if (open && !mounted) setMounted(true);
  return mounted ? <Panel {...props} /> : null;
}

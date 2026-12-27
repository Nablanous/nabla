import { useEffect, useEffectEvent, useState } from "react";

import { isPreviewFocused } from "../lib/previewFocus";
import { isInSideChatPane } from "../lib/sideChatPane";
import { isTerminalFocused } from "../lib/terminalFocus";
import { registerCommands } from "../shortcuts/dispatcher";

/** A second Esc this soon after the first stops the turn. */
export const STOP_AGAIN_MS = 1_500;

/**
 * Esc twice stops the turn a chat shows (D841). One Esc keeps its work of closing menus and fields:
 * only a press nothing else took counts, so a person never stops an agent while leaving a menu.
 */
export function StopByEscape({
  runKey,
  sideChat,
  onStop,
}: {
  /** The turn that can be stopped now; null while there is none. */
  readonly runKey: string | null;
  /** Side chats share the window: each chat answers only keys pressed in it. */
  readonly sideChat: boolean;
  readonly onStop: () => void;
}) {
  const [armedKey, setArmedKey] = useState<string | null>(null);
  const armed = armedKey !== null && armedKey === runKey;

  const onKeyDown = useEffectEvent((event: KeyboardEvent, consumed: boolean) => {
    if (consumed || event.key !== "Escape" || event.repeat || runKey === null) return;
    if (event.isComposing || event.keyCode === 229) return;
    if (isTerminalFocused() || isPreviewFocused()) return;
    if (isInSideChatPane(event.target) !== sideChat) return;
    event.preventDefault();
    setArmedKey(armed ? null : runKey);
    if (armed) onStop();
  });
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- hears the window's Escape after every other shortcut had its turn
  useEffect(
    () => registerCommands({}, { observe: (event, consumed) => onKeyDown(event, consumed) }),
    [],
  );
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- timer that forgets the first press
  useEffect(() => {
    if (armedKey === null) return;
    const timer = setTimeout(() => setArmedKey(null), STOP_AGAIN_MS);
    return () => clearTimeout(timer);
  }, [armedKey]);

  return (
    <div
      role="status"
      className="pointer-events-none absolute inset-x-0 bottom-full flex justify-center pb-2"
    >
      {armed ? (
        <span className="rounded-md border bg-popover px-2 py-1 text-popover-foreground text-xs shadow-md/5">
          Esc again to stop
        </span>
      ) : null}
    </div>
  );
}

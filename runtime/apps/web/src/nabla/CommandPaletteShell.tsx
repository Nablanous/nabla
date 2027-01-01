import { useRef, useState, type ReactNode } from "react";

import { useCommandPaletteMount, useCommandPaletteStore } from "../commandPaletteStore";
import type { ChatComposerHandle } from "../components/chat/ChatComposer";
import { ThreadContextDragGhost } from "../components/chat/ThreadContextDragGhost";
import { ComposerHandleContext } from "../composerHandleContext";
import { laterPart } from "./laterPart";

const CommandPaletteOverlay = laterPart(
  () => import("../components/CommandPalette").then((module) => module.CommandPaletteOverlay),
  { ahead: 2 },
);

/**
 * `CommandPalette` without its dialogs (3,200 lines), which load on first use (D927). Its store and
 * the composer it gives focus back to are there from the first picture.
 */
export function CommandPaletteShell({ children }: { readonly children: ReactNode }) {
  useCommandPaletteMount();
  const open = useCommandPaletteStore((state) => state.open);
  const [opened, setOpened] = useState(open);
  if (open && !opened) setOpened(true);
  const composerHandleRef = useRef<ChatComposerHandle | null>(null);

  return (
    <ComposerHandleContext value={composerHandleRef}>
      <ThreadContextDragGhost />
      <div className="contents" inert={open}>
        {children}
      </div>
      {opened ? <CommandPaletteOverlay /> : null}
    </ComposerHandleContext>
  );
}

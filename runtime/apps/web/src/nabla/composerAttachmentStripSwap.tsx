import { PaperclipIcon } from "lucide-react";
import { useRef, type ComponentProps } from "react";

import type * as OriginalStrip from "../components/chat/ComposerAttachmentStrip";
import { Button } from "../components/ui/button";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { laterPart } from "./laterPart";

/**
 * Build-time swap for `ComposerAttachmentStrip`: renders the attach button directly at startup and
 * lazy-loads attachment strip/preview components from the original module only when attachments exist.
 */
export function ComposerAttachButton({
  addComposerAttachments,
  focusComposer,
}: ComponentProps<typeof OriginalStrip.ComposerAttachButton>) {
  const inputRef = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={inputRef}
        type="file"
        multiple
        className="hidden"
        onChange={(event) => {
          const files = Array.from(event.currentTarget.files ?? []);
          event.currentTarget.value = "";
          void addComposerAttachments(files).then((inserted) => {
            if (!inserted) focusComposer();
          });
        }}
      />
      <Tooltip>
        <TooltipTrigger
          render={
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onPointerDown={(event) => event.preventDefault()}
              onClick={() => inputRef.current?.click()}
              aria-label="Attach files"
            />
          }
        >
          <PaperclipIcon className="translate-y-px" />
        </TooltipTrigger>
        <TooltipPopup>Attach files</TooltipPopup>
      </Tooltip>
    </>
  );
}

const strip = () => import("../components/chat/ComposerAttachmentStrip");

export const ComposerAttachmentMediaRow = laterPart(
  () => strip().then((module) => module.ComposerAttachmentMediaRow),
  { ahead: 3 },
);
export const ComposerAttachmentFileList = laterPart(
  () => strip().then((module) => module.ComposerAttachmentFileList),
  { ahead: 3 },
);
export const ComposerFilePreviewDialog = laterPart(
  () => strip().then((module) => module.ComposerFilePreviewDialog),
  { ahead: 3 },
);
export const ComposerQueuedAttachmentRow = laterPart(
  () => strip().then((module) => module.ComposerQueuedAttachmentRow),
  { ahead: 3 },
);
export const ComposerRestingImagePreviews = laterPart(
  () => strip().then((module) => module.ComposerRestingImagePreviews),
  { ahead: 3 },
);

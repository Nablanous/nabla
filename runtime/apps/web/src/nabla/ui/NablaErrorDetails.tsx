import { originalErrorText, withNablaPlaces } from "@nabla-engine/client-runtime/errors";
import { type ReactNode, useState } from "react";

import { Button, InlineButton } from "../../components/ui/button";
import { useCopyToClipboard } from "../../hooks/useCopyToClipboard";

/** A button, since a toast takes the clicks of a `<summary>` for a swipe. */
function OriginalMessage({ text }: { readonly text: string }) {
  const { copyToClipboard, isCopied } = useCopyToClipboard({ target: "error-message" });
  const [open, setOpen] = useState(false);
  return (
    <div>
      <InlineButton tone="muted" aria-expanded={open} onClick={() => setOpen((value) => !value)}>
        Original message
      </InlineButton>
      {open ? (
        <>
          <pre className="my-1 max-h-48 overflow-auto font-mono whitespace-pre-wrap wrap-break-word">
            {text}
          </pre>
          <Button size="xs" variant="outline" onClick={() => copyToClipboard(text)}>
            {isCopied ? "Copied" : "Copy"}
          </Button>
        </>
      ) : null}
    </div>
  );
}

interface ErrorDetails {
  readonly text?: ReactNode;
  readonly original?: string | undefined;
  readonly children?: ReactNode;
}

/** What stands behind a one-line failure. The text it was made from keeps its own closed section. */
export function NablaErrorDetails({ text, original: given, children }: ErrorDetails) {
  const original = given ?? (typeof text === "string" ? originalErrorText(text) : undefined);
  return (
    <div className="flex flex-col gap-1 text-xs text-muted-foreground">
      {text ? (
        <div className="whitespace-pre-line wrap-break-word">
          {typeof text === "string" ? withNablaPlaces(text) : text}
        </div>
      ) : null}
      {children}
      {original === undefined ? null : <OriginalMessage text={original} />}
    </div>
  );
}

export function NablaErrorFold(props: ErrorDetails) {
  return (
    <details className="text-xs text-muted-foreground">
      <summary className="mb-1 w-fit cursor-pointer list-none select-none hover:text-foreground [&::-webkit-details-marker]:hidden">
        Details
      </summary>
      <NablaErrorDetails {...props} />
    </details>
  );
}

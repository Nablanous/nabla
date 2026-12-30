import { CircleAlertIcon } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";

import { Alert, AlertAction, AlertDescription, AlertTitle } from "~/components/ui/alert";
import { Button } from "~/components/ui/button";

const NO_ADDRESS = "The page link is unavailable.";

type PageCheck = AbortController | "ready" | null;

function cancelCheck(check: PageCheck) {
  if (check instanceof AbortController) check.abort();
}

// The sandbox hides the response status. A height message proves that the page ran,
// even when it arrives before load or while the fallback request is in flight.
export function useHtmlPageCheck(src: string, onFailure?: (reason: string) => void) {
  const [ready, setReady] = useState(false);
  const check = useRef<PageCheck>(null);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- cancel the timer and pending request when the sandbox unmounts
  useLayoutEffect(() => () => cancelCheck(check.current), []);

  function showPage() {
    cancelCheck(check.current);
    // A load event can follow the message before React commits the visibility change.
    check.current = "ready";
    setReady(true);
  }

  function onLoad() {
    if (!onFailure || check.current) return;
    const controller = new AbortController();
    check.current = controller;
    const { signal } = controller;
    const url = src.split("#", 1)[0]!;
    const timer = window.setTimeout(async () => {
      try {
        const response = await fetch(url, { signal });
        if (signal.aborted) return;
        if (!response.ok) {
          onFailure(
            response.status === 404
              ? "The page was not found."
              : "The server couldn't load the page.",
          );
          return;
        }
      } catch {
        if (signal.aborted) return;
        // A remote frame can work even when the browser blocks reading its response.
        if (new URL(url, window.location.href).origin === window.location.origin) {
          onFailure("The server couldn't be reached.");
          return;
        }
      }
      showPage();
    }, 250);
    signal.addEventListener("abort", () => window.clearTimeout(timer), { once: true });
  }

  return { visible: !onFailure || ready, onLoad, showPage };
}

// Undefined means the first address is pending. Null means it couldn't be issued.
export function useHtmlPage(
  initial: string | null | undefined,
  refresh: () => Promise<string | null>,
) {
  const [replacement, setReplacement] = useState<string | null>();
  const [failure, setFailure] = useState<string>();
  const [retrying, setRetrying] = useState(false);
  const src = replacement === undefined ? initial : replacement;
  const reason = failure ?? (src === null ? NO_ADDRESS : undefined);

  async function retry() {
    setRetrying(true);
    const url = await refresh().catch(() => null);
    setReplacement(url);
    setFailure(undefined);
    setRetrying(false);
  }

  const alert = reason ? (
    <Alert variant="error" data-nabla-error-state="plain">
      <CircleAlertIcon aria-hidden="true" />
      <AlertTitle>Couldn't open this page</AlertTitle>
      <AlertDescription>{reason}</AlertDescription>
      <AlertAction>
        <Button size="sm" variant="secondary" disabled={retrying} onClick={retry}>
          Try again
        </Button>
      </AlertAction>
    </Alert>
  ) : null;
  return { src, alert, onFailure: setFailure };
}

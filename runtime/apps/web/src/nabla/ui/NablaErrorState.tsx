import { originalErrorText, presentErrorText } from "@nabla-engine/client-runtime/errors";
import { CircleAlertIcon } from "lucide-react";

import { Alert, AlertAction, AlertDescription, AlertTitle } from "../../components/ui/alert";
import { Button } from "../../components/ui/button";
import { NablaErrorDetails } from "./NablaErrorDetails";

/**
 * The shell's `ErrorState`: one red line, `Retry` and the raw text folded under `Details`. `page`
 * centers it where the whole view failed; `action` is the next step when retrying cannot help.
 */
export function NablaErrorState({
  title,
  detail = "",
  onRetry,
  action,
  page = false,
  surface = "plain",
  testId,
  className,
}: {
  readonly title: string;
  readonly detail?: string;
  readonly onRetry?: (() => void) | undefined;
  readonly action?: { readonly label: string; readonly onClick: () => void } | undefined;
  readonly page?: boolean;
  readonly surface?: "plain" | "box";
  readonly testId?: string;
  readonly className?: string;
}) {
  const notice = (
    <Alert
      variant="error"
      data-nabla-error-state={surface}
      data-testid={testId}
      className={className}
    >
      <CircleAlertIcon role="img" aria-label="Error" />
      <AlertTitle>{title}</AlertTitle>
      {detail !== "" && detail !== title ? (
        <AlertDescription>
          <details>
            <summary className="cursor-pointer select-none hover:text-foreground">Details</summary>
            <pre className="mt-1 max-h-48 overflow-auto font-mono whitespace-pre-wrap">
              {presentErrorText(detail)}
            </pre>
            <NablaErrorDetails original={originalErrorText(presentErrorText(detail))} />
          </details>
        </AlertDescription>
      ) : null}
      {onRetry || action ? (
        <AlertAction>
          {onRetry ? (
            <Button size="xs" variant="secondary" onClick={onRetry}>
              Retry
            </Button>
          ) : null}
          {action ? (
            <Button size="xs" variant="secondary" onClick={action.onClick}>
              {action.label}
            </Button>
          ) : null}
        </AlertAction>
      ) : null}
    </Alert>
  );
  return page ? (
    <div className="flex h-full items-center justify-center p-8">
      <div className="min-w-0 max-w-md">{notice}</div>
    </div>
  ) : (
    notice
  );
}

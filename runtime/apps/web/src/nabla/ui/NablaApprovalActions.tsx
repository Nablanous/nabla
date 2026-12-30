import type { ReactNode } from "react";

import { Button } from "../../components/ui/button";

export interface NablaApprovalChoice {
  readonly label?: string;
  /** What a screen reader hears where the label alone could belong to another card. */
  readonly name?: string | undefined;
  readonly onClick: () => void;
  readonly disabled?: boolean;
  /** Sending: the label reads `Approving…` and neither button can be pressed. */
  readonly busy?: boolean;
  readonly testId?: string;
}

/**
 * What a person answers on a card, the main action last as in a window's last row. While the card
 * waits for them it is the one filled button in the chat (D843); once that is `settled`, what is left
 * to press is as quiet as every other button. Rejecting deletes nothing, so it is a secondary one.
 */
export function NablaApprovalActions({
  approve,
  reject,
  settled = false,
  children,
}: {
  readonly approve?: NablaApprovalChoice | undefined;
  readonly reject?: NablaApprovalChoice | undefined;
  readonly settled?: boolean;
  /** Buttons that are neither, before the two. */
  readonly children?: ReactNode;
}) {
  const sending = Boolean(approve?.busy || reject?.busy);
  return (
    // On a phone the buttons keep their height, not their width. Two lines put the main one on top.
    <div className="flex min-w-0 flex-wrap-reverse items-center justify-end gap-1 max-sm:*:px-4">
      {children}
      {reject ? (
        <Choice
          {...reject}
          disabled={sending || reject.disabled === true}
          fallbackLabel="Reject"
          variant="outline"
        />
      ) : null}
      {approve ? (
        <Choice
          {...approve}
          disabled={sending || approve.disabled === true}
          fallbackLabel="Approve"
          variant="default"
          decides={!settled}
        />
      ) : null}
    </div>
  );
}

function Choice({
  fallbackLabel,
  label = fallbackLabel,
  name,
  variant,
  decides = false,
  onClick,
  disabled = false,
  busy = false,
  testId,
}: NablaApprovalChoice & {
  readonly fallbackLabel: string;
  readonly variant: "default" | "outline";
  readonly decides?: boolean;
}) {
  return (
    <Button
      variant={variant}
      aria-label={name}
      disabled={disabled}
      data-testid={testId}
      data-nabla-decides={decides ? "" : undefined}
      // The second click of a double click would decide what the first one only brought up.
      onClick={(event) => {
        if (event.detail < 2) onClick();
      }}
    >
      {busy ? `${label.replace(/e$/, "")}ing…` : label}
    </Button>
  );
}

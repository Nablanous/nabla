import type { ServerProcessSignal } from "@nabla-engine/contracts";

import { InlineButton } from "../ui/button";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../ui/tooltip";

export const forceStopQuestion = (name: string) =>
  `Force stop ${name}? It loses anything it has not saved.`;

export function ProcessSignalActions({
  disabled,
  onSignal,
}: {
  disabled: boolean;
  onSignal: (signal: ServerProcessSignal) => void;
}) {
  return (
    <div className="flex items-center justify-end gap-1.5">
      <Tooltip>
        <TooltipTrigger
          render={
            <InlineButton
              disabled={disabled}
              aria-label="Stop"
              tone="muted"
              onClick={() => onSignal("SIGINT")}
            >
              Stop
            </InlineButton>
          }
        />
        <TooltipPopup side="top">Ask it to stop</TooltipPopup>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger
          render={
            <InlineButton
              disabled={disabled}
              aria-label="Force stop"
              tone="destructive"
              onClick={() => onSignal("SIGKILL")}
            >
              Force
            </InlineButton>
          }
        />
        <TooltipPopup side="top">Force it to stop</TooltipPopup>
      </Tooltip>
    </div>
  );
}

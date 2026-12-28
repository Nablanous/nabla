import { Toolbar } from "@base-ui/react/toolbar";
import { LogInIcon } from "lucide-react";

import { ProviderInstanceIcon } from "../components/chat/ProviderInstanceIcon";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { openInNabla } from "./nablaOpen";
import type { NablaSignIn } from "./nablaSignIns";

/** A signed-out program after the rail's providers. A press opens its sign-in in Agent Hub. */
export function NablaSignInRow(props: {
  readonly signIn: NablaSignIn;
  readonly onRequestClose?: (() => void) | undefined;
}) {
  const { agentId, name, driver, computer } = props.signIn;
  const label = `Sign in to ${name}${computer ? ` on ${computer.name}` : ""}`;
  return (
    <div className="relative w-full" data-nabla-sign-in={agentId}>
      <Tooltip>
        <TooltipTrigger
          render={
            <Toolbar.Button
              type="button"
              aria-label={label}
              onClick={() => {
                props.onRequestClose?.();
                openInNabla({
                  place: "agents",
                  agentId,
                  signIn: true,
                  ...(computer ? { environmentId: computer.environmentId } : {}),
                });
              }}
              className="relative isolate flex h-7 w-full cursor-pointer items-center gap-2 rounded-md px-2 text-left text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
            >
              <ProviderInstanceIcon
                driverKind={driver}
                displayName={name}
                className="z-30 size-4 shrink-0 opacity-50"
                iconClassName="size-4"
              />
              <span className="min-w-0 flex-1 truncate">{name}</span>
              <LogInIcon className="size-3.5 shrink-0" aria-hidden />
            </Toolbar.Button>
          }
        />
        <TooltipPopup side="left" sideOffset={8} align="center">
          {label}
        </TooltipPopup>
      </Tooltip>
    </div>
  );
}

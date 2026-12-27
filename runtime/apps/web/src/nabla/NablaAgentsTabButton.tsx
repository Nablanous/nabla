import { Toolbar } from "@base-ui/react/toolbar";

import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { cn } from "~/lib/utils";
import { NABLA_AGENTS_TAB, NABLA_AGENTS_TAB_LABEL } from "./agentPicker.logic";
import { NABLA_MARK_PATH, NABLA_MARK_VIEW_BOX } from "./nablaMark";

/**
 * The model picker rail's button for its Agents tab, drawn with the Nabla mark.
 * Inside Nabla (`labeled`), renders a full-width labeled sidebar row with Nabla's subtle
 * selection pill.
 */
export function NablaAgentsTabButton(props: {
  readonly selected: boolean;
  readonly labeled?: boolean;
  readonly onSelect: () => void;
}) {
  if (props.labeled) {
    return (
      <div className="relative w-full" data-model-picker-provider={NABLA_AGENTS_TAB}>
        <Toolbar.Button
          className={cn(
            "relative isolate flex h-7 w-full cursor-pointer items-center gap-2 rounded-md px-2 text-left text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
            props.selected
              ? "bg-sidebar-row-selected font-medium text-foreground"
              : "text-muted-foreground hover:bg-accent hover:text-foreground",
          )}
          onClick={props.onSelect}
          type="button"
          aria-label={NABLA_AGENTS_TAB_LABEL}
          aria-pressed={props.selected}
        >
          <svg
            viewBox={NABLA_MARK_VIEW_BOX}
            xmlns="http://www.w3.org/2000/svg"
            className="size-3.5 shrink-0"
            aria-hidden
          >
            <path d={NABLA_MARK_PATH} fill="currentColor" />
          </svg>
          <span className="min-w-0 flex-1 truncate">{NABLA_AGENTS_TAB_LABEL}</span>
        </Toolbar.Button>
      </div>
    );
  }

  return (
    <div className="relative w-full" data-model-picker-provider={NABLA_AGENTS_TAB}>
      <Tooltip>
        <TooltipTrigger
          render={
            <Toolbar.Button
              className="relative isolate flex w-full cursor-pointer aspect-square items-center justify-center rounded-md transition-colors hover:bg-foreground/10 focus-visible:bg-foreground/10 focus-visible:outline-none"
              onClick={props.onSelect}
              type="button"
              aria-label={NABLA_AGENTS_TAB_LABEL}
              aria-pressed={props.selected}
            >
              <svg
                viewBox={NABLA_MARK_VIEW_BOX}
                xmlns="http://www.w3.org/2000/svg"
                className="size-5 shrink-0"
                aria-hidden
              >
                <path d={NABLA_MARK_PATH} fill="currentColor" />
              </svg>
            </Toolbar.Button>
          }
        />
        <TooltipPopup side="left" sideOffset={8} align="center">
          {NABLA_AGENTS_TAB_LABEL}
        </TooltipPopup>
      </Tooltip>
    </div>
  );
}

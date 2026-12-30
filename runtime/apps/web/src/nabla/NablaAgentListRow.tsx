import { isNablaTeam, type ProviderDriverKind } from "@nabla-engine/contracts";
import { CheckIcon } from "lucide-react";
import { memo, useId } from "react";

import { ComboboxItem } from "../components/ui/combobox";
import { Kbd } from "../components/ui/kbd";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { cn } from "~/lib/utils";
import { AgentFace, HarnessMark } from "./AgentFace";
import { nablaAgentIdentity } from "./agentNames";
import {
  teamShape,
  teamSize,
  type AgentSectionHeading,
  type AgentUnavailableWord,
  type ModelPickerAgent,
} from "./agentPicker.logic";

// A reason the picker gives that no row cause names (a provider-wide limit, say).
const OTHER_UNAVAILABLE_WORD: AgentUnavailableWord = "Unavailable";

const FACE_PX = 24;

/** Names the rows under it for the eye; a team row says so itself ("Team: "). */
function SectionHeading({ label, count, follows }: AgentSectionHeading) {
  return (
    <div
      aria-hidden="true"
      data-nabla-agent-section={label.toLowerCase()}
      className={cn(
        "flex items-center justify-between px-2 pt-1 pb-1.5 text-xs text-muted-foreground",
        follows && "mt-2 border-t border-border pt-3",
      )}
    >
      <span className="font-medium">{label}</span>
      <span className="tabular-nums text-muted-foreground/70">{count}</span>
    </div>
  );
}

/**
 * An agent on the picker's Agents tab, on one 32px line (D697). Its own description is not drawn
 * but stays searchable. The first agent and the first team carry their section's heading (D840),
 * so the list still counts one entry per row.
 */
export const NablaAgentListRow = memo(function NablaAgentListRow(props: {
  readonly index: number;
  /** The row's model picker key: the agent's instance and the model a pick selects. */
  readonly value: string;
  readonly name: string;
  /** The base model's driver, for its harness's logo. */
  readonly driverKind: ProviderDriverKind;
  readonly nablaAgent: ModelPickerAgent;
  readonly heading?: AgentSectionHeading | undefined;
  readonly jumpLabel: string | null;
  readonly disabledReason: string | null;
}) {
  const reasonId = useId();
  const listed = props.nablaAgent;
  const reason = props.disabledReason;
  const word = reason === null ? null : (listed.unavailableWord ?? OTHER_UNAVAILABLE_WORD);
  const team = isNablaTeam(listed.agent);
  const size = teamSize(listed.agent);
  const fact = listed.leadName ? `${listed.leadName} answers` : team ? size : listed.modelLabel;
  // By its own row: a refused agent can share its instance with another.
  const agent = nablaAgentIdentity(
    listed.agent.instanceId,
    { displayName: props.name, driverKind: props.driverKind },
    [listed.agent],
  );
  const row = (
    <ComboboxItem
      hideIndicator
      selectedFill={false}
      index={props.index}
      value={props.value}
      disabled={reason !== null}
      aria-describedby={reason === null ? undefined : reasonId}
      className={cn(
        "group relative w-full !min-w-0 max-w-full cursor-pointer sm:min-h-8",
        reason !== null && "data-disabled:pointer-events-auto data-disabled:cursor-not-allowed",
      )}
    >
      {agent === null ? null : <AgentFace agent={agent} size={FACE_PX} />}
      <span className="flex min-w-0 flex-1 items-center gap-1">
        {/* Punctuation for screen readers, which read the row as one sentence. */}
        <span className="min-w-0 truncate text-left text-sm leading-snug">
          {team ? <span className="sr-only">Team: </span> : null}
          {props.name}
          {fact || word ? <span className="sr-only">,</span> : null}
        </span>
        <HarnessMark agent={agent} />
      </span>
      {fact ? (
        <span
          className={cn(
            listed.leadName ? "text-xs text-muted-foreground" : "text-xs text-muted-foreground/70",
            team
              ? listed.leadName
                ? "min-w-0 max-w-[55%] shrink truncate"
                : "shrink-0"
              : "min-w-0 max-w-[45%] shrink truncate",
          )}
        >
          <span>{fact}</span>
          {listed.leadName && size ? <span className="sr-only">, {size}</span> : null}
          {word ? <span className="sr-only">,</span> : null}
        </span>
      ) : null}
      {listed.selected ? <CheckIcon className="size-3.5 shrink-0" aria-hidden="true" /> : null}
      {word ? <span className="shrink-0 text-xs text-muted-foreground">{word}</span> : null}
      {reason === null ? null : (
        <span id={reasonId} className="sr-only" aria-hidden="true">
          {reason}
        </span>
      )}
      {props.jumpLabel ? (
        <span className="flex shrink-0 items-center">
          <Kbd>{props.jumpLabel}</Kbd>
        </span>
      ) : null}
    </ComboboxItem>
  );

  const tip = reason ?? teamShape(listed.agent);
  return (
    <>
      {props.heading ? <SectionHeading {...props.heading} /> : null}
      {tip === null ? (
        row
      ) : (
        <Tooltip>
          <TooltipTrigger render={row} />
          <TooltipPopup side="left" align="center">
            {tip}
          </TooltipPopup>
        </Tooltip>
      )}
    </>
  );
});

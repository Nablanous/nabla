import type { ScopedThreadRef } from "@nabla-engine/contracts";

import { getTriggerDisplayModelName } from "../components/chat/providerIconUtils";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { deriveProviderInstanceEntries } from "../providerInstances";
import { useQuietThreadShell } from "../state/entities";
import { useEnvironmentProviders } from "../state/environments";
import { AgentFace, HarnessMark } from "./AgentFace";
import {
  nablaAgentModelLabel,
  nablaGoneAgentModelName,
  type NablaAgentIdentity,
} from "./agentNames";
import { unlistedModelLabel } from "./unlistedModel";

const NO_PROVIDERS: ReadonlyArray<never> = [];

/**
 * Beside a thread's title: the Nabla agent the thread runs, as its sidebar row and the picker
 * trigger show it (interface 12c): its face, its name and its harness's logo, with
 * `<agent> · <model>` on hover. The agent is the one on top of the thread's provider stack.
 */
export function NablaThreadAgentBadge(props: {
  readonly threadRef: ScopedThreadRef;
  readonly agent: NablaAgentIdentity;
}) {
  const { agent } = props;
  const thread = useQuietThreadShell(props.threadRef);
  const providers = useEnvironmentProviders().get(props.threadRef.environmentId) ?? NO_PROVIDERS;
  if (thread === null) return null;
  const entries = deriveProviderInstanceEntries(providers);
  const model = thread.modelSelection.model;
  const entry = entries.find(
    (candidate) => candidate.instanceId === thread.modelSelection.instanceId,
  );
  const listed = entry?.models.find((candidate) => candidate.slug === model);
  const modelLabel =
    entry === undefined
      ? nablaGoneAgentModelName(agent, model, entries)
      : listed === undefined
        ? unlistedModelLabel(model, entry.driverKind)
        : getTriggerDisplayModelName(listed, entry.driverKind);
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <span
            data-nabla-thread-agent=""
            // The title beside it gives way first: a short name stays whole, a long one takes half.
            className="inline-flex min-w-0 max-w-[min(13rem,50%)] shrink-0 items-center gap-1 text-xs text-secondary-label"
          />
        }
      >
        <AgentFace agent={agent} size={16} />
        <span className="min-w-0 truncate">{agent.name}</span>
        <HarnessMark agent={agent} />
      </TooltipTrigger>
      <TooltipPopup side="top">{nablaAgentModelLabel(agent.name, modelLabel)}</TooltipPopup>
    </Tooltip>
  );
}

/** The thread title menu keeps the lead in view even when only the name fits. */
export function NablaLeadLabel({ agent }: { readonly agent: NablaAgentIdentity }) {
  return (
    <span
      data-nabla-thread-agent=""
      className="flex min-w-0 items-center gap-2 @md/header:mr-2 @md/header:max-w-60"
    >
      <AgentFace agent={agent} size={28} />
      <span className="flex min-w-0 flex-col">
        <span className="truncate text-sm font-medium leading-4">{agent.name}</span>
        <span className="truncate text-xs font-normal leading-4 text-muted-foreground @max-md/header:hidden">
          Leads {agent.teamName}
        </span>
      </span>
    </span>
  );
}

/**
 * A sidebar row's mark for a thread or draft on a Nabla agent (interface 12c), hidden from the
 * row's accessible name, which carries the agent's name.
 *
 * Beside a title that only takes the room left over (`flex-1`), the mark grows from zero as the
 * title does, up to its own width: a long name truncates before the title runs out of room.
 */
export function NablaAgentName(props: { readonly agent: NablaAgentIdentity }) {
  return (
    <span
      aria-hidden
      className="inline-flex min-w-0 max-w-fit flex-1 items-center gap-1 text-xs text-secondary-label"
    >
      <AgentFace agent={props.agent} size={16} />
      <span className="min-w-0 max-w-24 truncate">{props.agent.name}</span>
      <HarnessMark agent={props.agent} />
    </span>
  );
}

import {
  formatProviderSubagentStatus,
  type ProviderSubagentStatus,
} from "@nabla-engine/client-runtime/state/thread-execution";
import { isOrchestrationV2WorkActive, type EnvironmentId } from "@nabla-engine/contracts";
import { ArrowUpLeftIcon } from "lucide-react";
import { use, type ReactNode } from "react";

import { tickTextContent } from "~/lib/tickTextContent";
import { cn } from "~/lib/utils";
import { AgentFace, HarnessMark } from "../../nabla/AgentFace";
import { NablaAgentsPaneCtx } from "../../nabla/agents/nablaAgentsView";
import { useNablaInstanceAgent } from "../../nabla/useNablaThreadAgent";
import type { ProviderInstanceEntry } from "../../providerInstances";
import { Button } from "../ui/button";
import { ProviderInstanceIcon } from "./ProviderInstanceIcon";

export function ProviderSubagentBar(props: {
  readonly environmentId: EnvironmentId;
  readonly provider: ProviderInstanceEntry | null;
  readonly showInstanceBadge: boolean;
  readonly modelLabel: string;
  readonly effortLabel: string | null;
  readonly status: ProviderSubagentStatus | null;
  readonly onOpenParent: (() => void) | null;
  readonly actions?: ReactNode;
}) {
  const { status } = props;
  // Nabla: the agents pane has the rest of this in its head.
  const inNablaAgentsPane = use(NablaAgentsPaneCtx);
  // Nabla: a subagent of an agent shows whose it is before its model.
  const agent = useNablaInstanceAgent(props.environmentId, props.provider?.instanceId);
  const live = status !== null && isOrchestrationV2WorkActive(status.status);
  const modelDescription = [agent?.name, props.modelLabel, props.effortLabel]
    .filter(Boolean)
    .join(", ");
  const announcement = formatProviderSubagentStatus(
    status === null ? null : { ...status, startedAt: null },
    0,
  );

  if (inNablaAgentsPane) {
    return (
      <div data-nabla-agent-note="">
        Runs on its own and takes no messages
        {props.actions}
      </div>
    );
  }

  // Sized by the composer, not the viewport: a docked side panel narrows the
  // chat column on a wide window, and one row there squeezes out the model
  // and status, so the status drops to its own line instead.
  return (
    <div className="flex min-h-12 items-center gap-3 rounded-2xl py-2 ps-5 pe-2 text-sm">
      <div className="flex min-w-0 flex-1 items-center gap-3 @max-[560px]/composer-surface:flex-col @max-[560px]/composer-surface:items-start @max-[560px]/composer-surface:gap-0.5">
        <span className="flex min-w-0 max-w-full items-center gap-2">
          {agent !== null ? (
            <>
              <AgentFace agent={agent} size={16} />
              <span className="min-w-0 truncate font-medium text-foreground">{agent.name}</span>
              <HarnessMark agent={agent} />
            </>
          ) : props.provider ? (
            <ProviderInstanceIcon
              driverKind={props.provider.driverKind}
              displayName={props.provider.displayName}
              accentColor={props.provider.accentColor}
              acpRegistryAgentId={props.provider.acpRegistryAgentId}
              acpRegistryIconUrl={props.provider.acpRegistryIconUrl}
              showBadge={props.showInstanceBadge}
              className="size-4 shrink-0"
              iconClassName="size-4"
              badgeClassName="right-[-0.125rem] bottom-[-0.125rem] h-3 min-w-3 px-0.5 text-5xs"
            />
          ) : null}
          <span
            className={cn(
              "min-w-0 truncate",
              agent === null ? "font-medium text-foreground" : "text-muted-foreground",
            )}
          >
            {props.modelLabel}
          </span>
          {props.effortLabel === null ? null : (
            <span className="shrink-0 text-muted-foreground">{props.effortLabel}</span>
          )}
        </span>
        <span
          ref={tickTextContent((nowMs) => formatProviderSubagentStatus(status, nowMs), live)}
          aria-hidden
          className="min-w-0 max-w-full truncate text-muted-foreground tabular-nums @max-[560px]/composer-surface:text-xs"
        />
      </div>
      <span role="status" className="sr-only">
        {`${modelDescription} subagent: ${announcement}`}
      </span>
      <span className="shrink-0 text-muted-foreground @max-[640px]/composer-surface:sr-only">
        Runs on its own
      </span>
      {props.actions}
      {props.onOpenParent ? (
        <Button size="sm" variant="ghost" onClick={props.onOpenParent}>
          <ArrowUpLeftIcon />
          <span className="@max-[320px]/composer-surface:sr-only">Open parent</span>
        </Button>
      ) : null}
    </div>
  );
}

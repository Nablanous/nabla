import { useAtomValue } from "@effect/atom-react";
import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type { EnvironmentId } from "@nabla-engine/contracts";
import { useNavigate } from "@tanstack/react-router";
import { BotIcon } from "lucide-react";
import { useState } from "react";

import { AgentElapsed } from "../../components/chat/AgentElapsed";
import { ProviderInstanceIcon } from "../../components/chat/ProviderInstanceIcon";
import { toastManager } from "../../components/ui/toast";
import { useQuietThreadShell } from "../../state/entities";
import { useEnvironment, usePrimaryEnvironmentId } from "../../state/environments";
import { orchestrationEnvironment } from "../../state/orchestration";
import { serverEnvironment } from "../../state/server";
import { threadEnvironment } from "../../state/threads";
import { useAtomCommand } from "../../state/use-atom-command";
import { buildThreadRouteParams } from "../../threadRoutes";
import { AgentFace } from "../AgentFace";
import type { NablaAgentIdentity } from "../agentNames";
import { NablaRunningArc } from "../NablaRunningArc";
import { useNablaInstanceAgent } from "../useNablaThreadAgent";
import { NABLA_CREW_STATE, type NablaCrewAgent } from "./crew.logic";
import "./nablaAgents.css";

type Placed = Pick<NablaCrewAgent, "native" | "remote" | "providerInstanceId">;

/** The agent of Nabla's behind a crew member, which goes by its face and name; null for any other. */
export const useCrewIdentity = (
  environmentId: EnvironmentId,
  agent: Placed,
): NablaAgentIdentity | null =>
  useNablaInstanceAgent(
    agent.remote?.environmentId ?? environmentId,
    agent.native ? null : agent.providerInstanceId,
  );

/** A member's face, or the bare logo of the harness that started it. Its state stands elsewhere. */
export function CrewFace(props: {
  readonly environmentId: EnvironmentId;
  readonly agent: Placed & Pick<NablaCrewAgent, "driver">;
  readonly identity: NablaAgentIdentity | null;
  readonly size: number;
}) {
  const { agent, identity, size } = props;
  const homeId = agent.remote?.environmentId ?? props.environmentId;
  const primaryId = usePrimaryEnvironmentId();
  const away = primaryId !== null && homeId !== primaryId;
  const providers = serverEnvironment.providersValueAtom(homeId);
  const known = useAtomValue(
    providers,
    (all) => all?.find((entry) => entry.instanceId === agent.providerInstanceId)?.driver,
  );
  const iconUrl = useAtomValue(
    providers,
    (all) => all?.find((entry) => entry.instanceId === agent.providerInstanceId)?.iconUrl,
  );
  // A task on a linked environment names its driver only as "remote".
  const driver = known ?? (agent.remote === null ? agent.driver : null);
  const logo = size >= 24 ? "size-5" : "size-4";
  return (
    <span aria-hidden data-nabla-crew-face="" style={{ width: size, height: size }}>
      {identity !== null ? (
        <AgentFace agent={{ ...identity, away }} size={size} harness={size >= 28} />
      ) : driver === null ? (
        <BotIcon className={`${logo} text-muted-foreground`} />
      ) : (
        <ProviderInstanceIcon
          driverKind={driver}
          displayName=""
          acpRegistryIconUrl={iconUrl}
          className="z-auto"
          iconClassName={logo}
        />
      )}
    </span>
  );
}

/** Whether a member waits for the person: for an approval or an answer, its own or of its agents. */
function useNeedsPerson(environmentId: EnvironmentId, agent: NablaCrewAgent): boolean {
  const { threadId } = agent;
  const shell = useQuietThreadShell(
    threadId === null ? null : scopeThreadRef(environmentId, threadId),
  );
  return (
    shell !== null &&
    (shell.hasPendingApprovals || shell.hasPendingUserInput || shell.pendingSubagentRequest != null)
  );
}

const WORDS = { queued: "Queued", waiting: "Waiting", failed: "Failed", stopped: "Stopped" };

/** The right end of an agent's row: how it stands in a word, or its time while all is well. */
export function CrewStanding(props: {
  readonly agent: Pick<NablaCrewAgent, "status" | "startedAt" | "completedAt">;
  readonly compact?: boolean;
}) {
  const { agent, compact = false } = props;
  const state = NABLA_CREW_STATE[agent.status];
  if (state === "working") {
    return (
      <span data-nabla-crew-end="">
        <NablaRunningArc label="Working" />
        <AgentElapsed agent={agent} compact={compact} />
      </span>
    );
  }
  return (
    <span data-nabla-crew-end="" data-look={state === "failed" ? "err" : undefined}>
      {state === "done" ? <AgentElapsed agent={agent} compact={compact} /> : WORDS[state]}
    </span>
  );
}

/** How a member stands, or that it waits for the person. */
export function CrewEnd(
  props: { readonly environmentId: EnvironmentId } & Parameters<typeof CrewStanding>[0] & {
      readonly agent: NablaCrewAgent;
    },
) {
  const { environmentId, ...standing } = props;
  return useNeedsPerson(environmentId, props.agent) ? (
    <span data-nabla-crew-end="" data-look="attention">
      Needs you
    </span>
  ) : (
    <CrewStanding {...standing} />
  );
}

/**
 * What a click on a member does: `onOpen` for one with a conversation here, a visit for one on a
 * linked environment this client reaches; null when there is nothing to open.
 */
export function useOpenCrewAgent(
  agent: NablaCrewAgent,
  onOpen: (agent: NablaCrewAgent) => void,
): (() => void) | null {
  const { remote } = agent;
  const environment = useEnvironment(remote?.environmentId ?? null);
  const navigate = useNavigate();
  if (remote !== null) {
    if (environment === null) return null;
    const params = buildThreadRouteParams(scopeThreadRef(remote.environmentId, remote.threadId));
    return () => void navigate({ to: "/$environmentId/$threadId", params });
  }
  return agent.threadId === null ? null : () => onOpen(agent);
}

/** Stop for one member; null when nothing can stop it from here. */
export function useStopCrewAgent(
  environmentId: EnvironmentId,
  agent: NablaCrewAgent,
): { readonly stop: () => void; readonly stopping: boolean } | null {
  const interruptTurn = useAtomCommand(threadEnvironment.interruptTurn);
  const stopWorkflow = useAtomCommand(orchestrationEnvironment.stopWorkflow);
  const canStopWorkflow = useAtomValue(
    orchestrationEnvironment.stopWorkflow.permissionAtom(environmentId),
  );
  const [stopping, setStopping] = useState(false);
  const subagentId = agent.stop;
  if (subagentId === null || (agent.workflow && !canStopWorkflow)) return null;
  const stop = async () => {
    if (stopping) return;
    setStopping(true);
    const input = { threadId: agent.ownerThreadId, subagentId };
    const result = await (agent.workflow ? stopWorkflow : interruptTurn)({ environmentId, input });
    setStopping(false);
    if (result._tag === "Failure") {
      toastManager.add({ type: "error", title: "Could not stop the agent" });
    }
  };
  return { stop: () => void stop(), stopping };
}

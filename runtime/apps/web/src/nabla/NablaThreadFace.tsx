import type { EnvironmentThreadShell } from "@nabla-engine/client-runtime/state/models";
import type { EnvironmentId, ProviderInstanceId } from "@nabla-engine/contracts";

import { CrewFace, useCrewIdentity } from "./agents/CrewParts";

/** Who runs a thread, as its row's picture: the agent's face, or its provider's bare logo. */
export function NablaThreadFace(props: {
  readonly thread: Pick<EnvironmentThreadShell, "environmentId" | "modelSelection" | "runtime">;
  readonly size: number;
}) {
  const { thread, size } = props;
  return (
    <NablaAgentFace
      environmentId={thread.environmentId}
      providerInstanceId={thread.runtime?.providerInstanceId ?? thread.modelSelection.instanceId}
      size={size}
    />
  );
}

/** The same picture for a thread this client has only a link to, as a subagent's. */
export function NablaAgentFace(props: {
  readonly environmentId: EnvironmentId;
  readonly providerInstanceId: ProviderInstanceId;
  readonly size: number;
}) {
  const { environmentId, providerInstanceId, size } = props;
  const agent = { native: false, remote: null, providerInstanceId, driver: null };
  const identity = useCrewIdentity(environmentId, agent);
  return <CrewFace environmentId={environmentId} agent={agent} identity={identity} size={size} />;
}

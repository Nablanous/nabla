import { useAtomValue } from "@effect/atom-react";
import type { HandoffTimelineRun } from "@nabla-engine/client-runtime/handoff";
import { resolveThreadProviderStack } from "@nabla-engine/client-runtime/state/models";
import { resolveProviderInstanceDisplayName } from "@nabla-engine/client-runtime/state/provider-instance-display";
import {
  isNablaInstanceId,
  ProviderDriverKind,
  type EnvironmentId,
  type ProviderInstanceId,
  type RunId,
  type ScopedThreadRef,
} from "@nabla-engine/contracts";

import { useQuietThreadShell } from "../state/entities";
import { environmentPresentations } from "../state/presentation";
import { nablaChatAgent, type NablaAgentIdentity } from "./agentNames";
import { useNablaAgents } from "./nablaAgents";

/** Who answers in a thread that runs no Nabla agent, as the rebranded timeline names it. */
const NABLA_ASSISTANT_NAME = "Nabla";

/**
 * The agent a `nabla-*` instance runs (interface 12c), named by its registered entry, else the
 * agent list, else its id; null for a basic instance.
 *
 * Timeline rows call this once each, so it picks only that instance's driver and name out of the
 * provider statuses: a status push that leaves them alone does not render the rows again.
 */
export function useNablaInstanceAgent(
  environmentId: EnvironmentId | null,
  instanceId: ProviderInstanceId | null | undefined,
): NablaAgentIdentity | null {
  const agentInstance =
    environmentId !== null && instanceId != null && isNablaInstanceId(instanceId)
      ? instanceId
      : null;
  const registeredDriver = useAtomValue(
    environmentPresentations.providersByEnvironmentAtom,
    (byEnvironment) =>
      agentInstance === null || environmentId === null
        ? null
        : (byEnvironment.get(environmentId)?.find((p) => p.instanceId === agentInstance)?.driver ??
          null),
  );
  const registeredName = useAtomValue(
    environmentPresentations.providersByEnvironmentAtom,
    (byEnvironment) => {
      if (agentInstance === null || environmentId === null) return null;
      const snapshot = byEnvironment
        .get(environmentId)
        ?.find((p) => p.instanceId === agentInstance);
      return snapshot === undefined ? null : resolveProviderInstanceDisplayName(snapshot);
    },
  );
  const agents = useNablaAgents(agentInstance === null ? null : environmentId);
  if (agentInstance === null) return null;
  const entry =
    registeredDriver === null || registeredName === null
      ? null
      : { displayName: registeredName, driverKind: ProviderDriverKind.make(registeredDriver) };
  return nablaChatAgent(agentInstance, entry, agents, environmentId ?? undefined);
}

/**
 * The instance a thread runs now, by the same rule as its sidebar row: the top of its provider
 * stack. Reads the quiet shell, so streaming ticks do not render the caller again.
 */
function useCurrentInstance(threadRef: ScopedThreadRef | null): ProviderInstanceId | null {
  const thread = useQuietThreadShell(threadRef);
  if (thread === null) return null;
  const stack = resolveThreadProviderStack(thread);
  return stack[stack.length - 1]!;
}

/** The agent a thread runs now (its header and sidebar row name it); null for a basic instance. */
export function useNablaThreadAgent(threadRef: ScopedThreadRef | null): NablaAgentIdentity | null {
  return useNablaInstanceAgent(threadRef?.environmentId ?? null, useCurrentInstance(threadRef));
}

/**
 * The author an assistant message's heading names: the agent of the run that wrote it, else of
 * the thread when the message names no known run; Nabla for a basic instance. A thread that was
 * handed from a basic model to an agent keeps the earlier replies under Nabla.
 */
export function useNablaAssistantName(
  threadRef: ScopedThreadRef | null,
  runs: ReadonlyArray<HandoffTimelineRun>,
  runId: RunId | null | undefined,
): string {
  const current = useCurrentInstance(threadRef);
  const run = runId == null ? undefined : runs.find((candidate) => candidate.id === runId);
  const agent = useNablaInstanceAgent(
    threadRef?.environmentId ?? null,
    run?.providerInstanceId ?? current,
  );
  return agent?.name ?? NABLA_ASSISTANT_NAME;
}

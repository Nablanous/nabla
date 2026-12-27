import { useAtomValue } from "@effect/atom-react";
import type { ScopedProjectRef } from "@nabla-engine/contracts";
import { useEffect } from "react";

import type { DraftId } from "../composerDraftStore";
import { useStableCallback } from "../hooks/useStableCallback";
import { primaryEnvironmentIdAtom } from "../state/primaryEnvironment";
import { agentDraftStart, loweredMode } from "./openAgent.logic";
import { openContextAtom } from "./openAgentContext";
import { draftSendRuntimeMode, selectDraftAgent } from "./openAgentDraft";

/**
 * Starts the open draft on one of Nabla's agents while no basic provider is turned on (interface
 * 12), as a pick on the model picker's Agents tab does. Someone whose only models are agents on
 * this computer can then type at once. Returns whether an agent is on its way, so that nothing
 * tells the person to connect one meanwhile.
 */
export function useNablaAgentStart(input: {
  /** The open draft while it has nothing to run; null at any other time. */
  readonly draftId: DraftId | null;
  readonly projectRef: ScopedProjectRef | null;
}): boolean {
  const { draftId, projectRef } = input;
  const context = useAtomValue(openContextAtom);
  // Only the engine's own environment has the agents and the list the context holds.
  const primaryEnvironmentId = useAtomValue(primaryEnvironmentIdAtom);
  const needed =
    draftId !== null && projectRef !== null && projectRef.environmentId === primaryEnvironmentId;
  const start = !needed ? null : context === null ? "wait" : agentDraftStart(context, projectRef);
  const pick = useStableCallback((target: DraftId) => {
    if (context === null || start === null || start === "wait") return;
    const mode = draftSendRuntimeMode(target, () => context.settings);
    selectDraftAgent(target, start.selection, loweredMode(mode, start.agent));
  });
  const instanceId = start === null || start === "wait" ? null : start.agent.instanceId;
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- the draft takes the agent once the engine lists one, which no event of this view tells
  useEffect(() => {
    if (draftId !== null && instanceId !== null) pick(draftId);
  }, [draftId, instanceId, pick]);
  return start !== null;
}

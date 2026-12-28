import type { EnvironmentId, ScopedThreadRef } from "@nabla-engine/contracts";
import type { AnyRouter } from "@tanstack/react-router";

import { toastManager } from "../components/ui/toast";
import {
  createNewThreadHandler,
  readLastUsedProjectKey,
  resolveDefaultProjectRef,
} from "../hooks/useHandleNewThread";
import { dispatchSnapShotComposerFocus } from "../lib/desktopSnapShot";
import { appAtomRegistry } from "../rpc/atomRegistry";
import { readProjects, readThreadShell } from "../state/entities";
import { primaryEnvironmentIdAtom } from "../state/primaryEnvironment";
import { defaultProjectFallbackReadyAtom } from "../state/projects";
import { environmentServerConfigsAtom } from "../state/server";
import { useUiStateStore } from "../uiStateStore";
import { noteAgentOpening } from "./agentOpening";
import { takeChatRequest } from "./chatRequestOrder";
import {
  chatProjectRef,
  engineProjectCandidates,
  makeNablaAgentOpener,
  type NablaAgentOpenContext,
  waitForOpenContext,
} from "./openAgent.logic";
import { openContextAtom, openContextIn } from "./openAgentContext";
import { draftSendRuntimeMode, selectDraftAgent } from "./openAgentDraft";

// Nabla can ask before the runtime has signed in and connected, and before the engine has the agent
// list: after a start on a busy computer the first reads of it time out (5 s each).
const LOAD_TIMEOUT_MS = 45_000;
// From then on: the engine polls Nabla's agent list every 10 s (NABLA_AGENT_POLL_SECONDS), each
// read may take up to 5 s, and the agent's instance registers after its list is published.
const AGENT_WAIT_MS = 20_000;

const loadContext =
  (waitForAgent: boolean, environmentId: EnvironmentId | undefined) =>
  (
    ready: (context: NablaAgentOpenContext) => boolean,
    listed: (context: NablaAgentOpenContext) => boolean,
  ) =>
    waitForOpenContext({
      subscribe: (listener) =>
        appAtomRegistry.subscribe(
          environmentId ? openContextIn(environmentId) : openContextAtom,
          listener,
          { immediate: true },
        ),
      ready,
      // A listed agent's instance can still be registering; only an unlisted one fails at once.
      ...(waitForAgent ? {} : { keepWaiting: listed }),
      loadMs: LOAD_TIMEOUT_MS,
      agentMs: AGENT_WAIT_MS,
    });

/**
 * Opens an agent in the Chat tab (interface 6). `waitForAgent` waits for one the engine has yet to
 * list; without it an unlisted agent fails at once, and a listed one may still be registering.
 */
export function createNablaAgentOpener(
  router: AnyRouter,
  options: {
    readonly waitForAgent: boolean;
    readonly fresh?: boolean;
    /** The chat whose card made the agent, which opens in that chat's project and computer. */
    readonly from?: ScopedThreadRef;
    /** The connected computer that has the agent (D886); without either, the primary one. */
    readonly environmentId?: EnvironmentId;
    readonly focusComposer?: () => void;
  } = {
    waitForAgent: true,
  },
): (agentId: string) => void {
  const openNewThread = createNewThreadHandler(router);
  const elsewhere = options.from?.environmentId ?? options.environmentId;
  let wanted = () => false;
  const open = makeNablaAgentOpener({
    loadContext: loadContext(options.waitForAgent, elsewhere),
    defaultProject: () => {
      const environmentId = elsewhere ?? appAtomRegistry.get(primaryEnvironmentIdAtom);
      if (environmentId === null) return null;
      const { projects, lastUsedProjectKey } = engineProjectCandidates(
        readProjects(),
        environmentId,
        readLastUsedProjectKey(),
      );
      return (
        chatProjectRef(projects, options.from ? readThreadShell(options.from) : null) ??
        resolveDefaultProjectRef(
          projects,
          useUiStateStore.getState().projectOrder,
          lastUsedProjectKey,
          appAtomRegistry.get(defaultProjectFallbackReadyAtom(lastUsedProjectKey)),
        )
      );
    },
    // Pinned where the agent was checked: a computer Nabla opened, or routing, never moves it.
    openDraft: (projectRef, stillWanted) =>
      openNewThread(projectRef, {
        pinEnvironment: true,
        stillWanted,
        fresh: options.fresh === true,
      }),
    draftRuntimeMode: (draftId) =>
      draftSendRuntimeMode(
        draftId,
        (environmentId) =>
          appAtomRegistry.get(environmentServerConfigsAtom).get(environmentId)?.settings,
      ),
    selectAgent: selectDraftAgent,
    focusComposer: options.focusComposer ?? dispatchSnapShotComposerFocus,
    notify: (title) => toastManager.add({ type: "warning", title }),
    takeRequest: () => (wanted = takeChatRequest()),
  });
  return (agentId) => {
    // Takes its turn before it first waits, so `wanted` is this request's.
    const opened = open(agentId);
    noteAgentOpening(wanted, opened);
  };
}

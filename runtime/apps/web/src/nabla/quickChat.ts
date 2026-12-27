import type { AnyRouter } from "@tanstack/react-router";

import { createNewThreadHandler } from "../hooks/useHandleNewThread";
import { createScratchProjectActions } from "../hooks/useScratchProject";
import { appAtomRegistry } from "../rpc/atomRegistry";
import { environmentPresentations } from "../state/presentation";
import { primaryEnvironmentIdAtom } from "../state/primaryEnvironment";
import { readChatStartKey, readNablaChatScope } from "./openEnvironment";

/** Starts the quick window's conversations (D841), without a project. An unused one stays as it is. */
export function createQuickChatStarter(router: AnyRouter): () => Promise<void> {
  const scratch = createScratchProjectActions({
    environments: () =>
      [...appAtomRegistry.get(environmentPresentations.presentationsAtom)].map(
        ([environmentId, presentation]) => ({ ...presentation, environmentId }),
      ),
    primaryEnvironmentId: () => appAtomRegistry.get(primaryEnvironmentIdAtom),
    registry: appAtomRegistry,
    handleNewThread: createNewThreadHandler(router),
    chatScope: () => readNablaChatScope(router),
    routeKey: () => readChatStartKey(router),
  });
  return async () => {
    const environmentId = scratch.scratchEnvironmentId(null);
    if (environmentId !== null) await scratch.startScratchThread(environmentId);
  };
}

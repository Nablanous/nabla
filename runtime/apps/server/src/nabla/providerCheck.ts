import type { NablaEngineInstanceState, ServerProvider } from "@nabla-engine/contracts";
import { isCheckingAcpAgent } from "@nabla-engine/provider-acp-registry/server";

/** What the engine found out about a provider: nothing yet while it still tries the agent out. */
export const checkedStatus = (
  provider: ServerProvider | undefined,
): NablaEngineInstanceState["status"] =>
  provider === undefined || isCheckingAcpAgent(provider) ? "unknown" : provider.status;

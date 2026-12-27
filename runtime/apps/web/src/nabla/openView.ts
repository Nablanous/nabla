import type { AnyRouter } from "@tanstack/react-router";

import { takeChatRequest } from "./chatRequestOrder";
import { type NablaView, nablaViewPath } from "./nablaViews";
import { makeNablaOpener } from "./openThread.logic";
import { waitForEngineEnvironment } from "./openThread";

/**
 * Shows the Inbox or Tasks page Nabla asks for (interface 6, the handle's `openView`) once this web has
 * signed in, and changes nothing else.
 */
export function createNablaViewOpener(router: AnyRouter): (view: NablaView) => void {
  const open = makeNablaOpener<NablaView>({
    waitForEnvironment: waitForEngineEnvironment,
    navigate: (_environmentId, view) => void router.navigate({ to: nablaViewPath(view) }),
    takeRequest: takeChatRequest,
  });
  return (view) => void open(view);
}

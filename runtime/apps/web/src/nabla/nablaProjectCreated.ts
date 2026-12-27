import type { AnyRouter } from "@tanstack/react-router";

import { createNewThreadHandler } from "../hooks/useHandleNewThread";
import type { NablaProjectCreated } from "./native/payloads";
import { receiveNablaProjectCreated, setNablaNewDraftOpener } from "./nablaProjectAdd";

/** Answers the handle's `projectCreated` (interface 6, D697) with the app's router for a new draft. */
export function createNablaProjectCreatedHandler(
  router: AnyRouter,
): (created: NablaProjectCreated) => void {
  const openNewThread = createNewThreadHandler(router);
  setNablaNewDraftOpener((project) => void openNewThread(project));
  return receiveNablaProjectCreated;
}

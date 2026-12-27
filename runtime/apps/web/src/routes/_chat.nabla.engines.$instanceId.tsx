import { createFileRoute } from "@tanstack/react-router";

import { NablaEngineSetupRoute } from "../nabla/NablaEngineSetup";

export const Route = createFileRoute("/_chat/nabla/engines/$instanceId")({
  component: NablaEngineSetupRoute,
});

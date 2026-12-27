import { createFileRoute } from "@tanstack/react-router";

import { NablaEngineAddPage } from "../nabla/NablaEngineSetup";

export const Route = createFileRoute("/_chat/nabla/engines/add")({
  component: NablaEngineAddPage,
});

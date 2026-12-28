import { createFileRoute } from "@tanstack/react-router";

import { NablaEnvironmentRoute } from "../nabla/NablaEnvironmentPage";
import { readEnvironmentPageSearch } from "../nabla/openEnvironment.logic";

export const Route = createFileRoute("/_chat/nabla/environment/$environmentId")({
  validateSearch: readEnvironmentPageSearch,
  component: NablaEnvironmentRoute,
});

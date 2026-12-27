import { createFileRoute } from "@tanstack/react-router";

import { NablaViewRoute } from "../nabla/NablaViewPage";

export const Route = createFileRoute("/_chat/nabla/tasks")({
  component: NablaViewRoute,
});

import { createFileRoute } from "@tanstack/react-router";

import { NablaTeamSessionRoute } from "../nabla/NablaTeamSessionPage";

export const Route = createFileRoute("/_chat/nabla/team/$sessionId")({
  component: NablaTeamSessionRoute,
});

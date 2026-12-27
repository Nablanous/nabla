import { createFileRoute } from "@tanstack/react-router";

import { NablaSettingsRoute } from "../nabla/NablaSettingsPage";

export const Route = createFileRoute("/_chat/nabla/settings/$page")({
  component: NablaSettingsRoute,
});

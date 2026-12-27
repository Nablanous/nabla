import { createFileRoute } from "@tanstack/react-router";

import { UsagePage } from "../components/usage/UsagePage";
import { forwardUsageInsideNabla } from "../nabla/NablaForwardedRoute";

export const Route = createFileRoute("/_chat/usage")({
  // Nabla: inside its Chat tab, Nabla's own Usage opens instead (interface 6, `nabla:open`).
  component: forwardUsageInsideNabla(UsagePage),
});

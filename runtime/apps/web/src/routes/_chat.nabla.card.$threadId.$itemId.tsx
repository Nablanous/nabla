import { createFileRoute } from "@tanstack/react-router";

import { NablaCardRoute } from "../nabla/builder/NablaCardPage";

export const Route = createFileRoute("/_chat/nabla/card/$threadId/$itemId")({
  component: NablaCardRoute,
});

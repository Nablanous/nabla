import { createFileRoute } from "@tanstack/react-router";

import { NablaEnvironmentRoute } from "../nabla/NablaEnvironmentPage";

export const Route = createFileRoute("/_chat/nabla/environment/$environmentId")({
  // `invalid`: Nabla asked for a computer with an id the Chat cannot open, so the page says so.
  validateSearch: (raw: Record<string, unknown>): { readonly invalid?: true } =>
    raw.invalid === true ? { invalid: true } : {},
  component: NablaEnvironmentRoute,
});

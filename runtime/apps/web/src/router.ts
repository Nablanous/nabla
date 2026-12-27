import { createRouter, RouterHistory } from "@tanstack/react-router";

import { getRuntimeBasePath, normalizeRuntimeBasePath } from "./lib/basePath";
import { routeTree } from "./routeTree.gen";

export function getRouter(
  history: RouterHistory,
  options?: {
    readonly basepath?: string;
  },
) {
  const basepath =
    options?.basepath !== undefined
      ? normalizeRuntimeBasePath(options.basepath) || "/"
      : getRuntimeBasePath() || "/";
  return createRouter({
    routeTree,
    history,
    basepath,
    context: {},
    defaultPreload: "intent",
  });
}

export type AppRouter = ReturnType<typeof getRouter>;

declare module "@tanstack/react-router" {
  interface Register {
    router: AppRouter;
  }
}

import { joinBasePathname, normalizeBasePathname } from "@nabla-engine/shared/runtimeBasePath";

export * from "@nabla-engine/shared/advertisedEndpoint";
export { joinBasePathname as joinEndpointPathname, normalizeBasePathname };

export const environmentEndpointUrl = (httpBaseUrl: string, pathname: string): string => {
  const url = new URL(httpBaseUrl);
  url.pathname = joinBasePathname(url.pathname, pathname);
  url.search = "";
  url.hash = "";
  return url.toString();
};

/** Defaults empty/root WebSocket URLs to `/ws` and preserves any explicit upgrade pathname verbatim. */
export const resolveRpcSocketUrl = (wsBaseUrl: string): URL => {
  const url = new URL(wsBaseUrl);
  if (normalizeBasePathname(url.pathname) === "") {
    url.pathname = "/ws";
  }
  return url;
};

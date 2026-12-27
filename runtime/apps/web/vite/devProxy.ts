import {
  DEV_PROXIED_ORIGIN_PRESERVING_PREFIXES,
  DEV_PROXIED_PATH_PREFIXES,
} from "@nabla-engine/shared/devProxy";
import { normalizeBasePathname } from "@nabla-engine/shared/runtimeBasePath";

export interface ViteDevProxyEntry {
  readonly target: string;
  readonly changeOrigin: boolean;
  readonly ws?: boolean;
  readonly rewrite?: (requestPath: string) => string;
}

/**
 * Builds Vite's dev-server proxy map for both root (`/`) and mounted
 * (e.g. `/api/runtime/`) bases. When mounted, proxy keys are scoped beneath
 * the mount prefix so Vite still serves app/asset requests under `/api/runtime/`,
 * and `rewrite` strips the mount prefix before forwarding to the engine root.
 */
export function buildViteDevProxy(
  target: string,
  configuredBasePath: string,
): Record<string, ViteDevProxyEntry> {
  const basePrefix = normalizeBasePathname(configuredBasePath);
  const stripBasePrefix =
    basePrefix === ""
      ? undefined
      : (requestPath: string): string => {
          if (requestPath === basePrefix) {
            return "/";
          }
          if (requestPath.startsWith(`${basePrefix}/`)) {
            return requestPath.slice(basePrefix.length);
          }
          return requestPath;
        };

  return Object.fromEntries(
    DEV_PROXIED_PATH_PREFIXES.map((prefix) => [
      `${basePrefix}${prefix}`,
      {
        target,
        changeOrigin: !DEV_PROXIED_ORIGIN_PRESERVING_PREFIXES.has(prefix),
        ...(prefix === "/ws" || prefix === "/api" ? { ws: true } : {}),
        ...(stripBasePrefix === undefined ? {} : { rewrite: stripBasePrefix }),
      },
    ]),
  );
}

import {
  joinBasePathname,
  NABLA_RUNTIME_BASE_PATH_ENV,
  normalizeBasePathname,
  normalizeViteRuntimeBasePath,
} from "@nabla-engine/shared/runtimeBasePath";

export function normalizeViteBasePath(raw: string | undefined): string {
  return normalizeViteRuntimeBasePath(raw, NABLA_RUNTIME_BASE_PATH_ENV);
}

export function normalizeRuntimeBasePath(raw: string | undefined): string {
  if (raw === undefined) {
    return "";
  }
  return normalizeBasePathname(raw);
}

// Nabla: inside Nabla's page this app's assets come from Nabla's own base, while its server
// answers behind Nabla's `/api/runtime` (D685 Milestone 3).
let endpointBasePath: string | null = null;

/** Where this app's server answers, when it is not where the app's assets came from. */
export function setRuntimeEndpointBasePath(basePath: string): void {
  endpointBasePath = normalizeRuntimeBasePath(basePath);
}

/** The base this app's server answers HTTP and WebSocket requests under. */
export function getRuntimeBasePath(): string {
  return endpointBasePath ?? normalizeRuntimeBasePath(import.meta.env.BASE_URL);
}

export function joinRuntimePath(pathname: string, basePath?: string): string {
  const base = basePath === undefined ? getRuntimeBasePath() : normalizeRuntimeBasePath(basePath);
  return joinBasePathname(base, pathname);
}

/** Nabla: a file built beside this app's assets, under the base its assets load from. */
export function joinRuntimeAssetPath(pathname: string): string {
  return joinBasePathname(normalizeRuntimeBasePath(import.meta.env.BASE_URL), pathname);
}

export function stripRuntimeBasePath(pathname: string, basePath?: string): string {
  const base = basePath === undefined ? getRuntimeBasePath() : normalizeRuntimeBasePath(basePath);
  if (base === "") {
    return pathname || "/";
  }
  if (pathname === base) {
    return "/";
  }
  if (pathname.startsWith(`${base}/`)) {
    return pathname.slice(base.length);
  }
  return pathname;
}

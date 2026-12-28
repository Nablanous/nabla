import { stripTrailingSlashes } from "./path.ts";

export const NABLA_RUNTIME_BASE_PATH_ENV = "NABLA_RUNTIME_BASE_PATH";
export const X_NABLA_RUNTIME_BASE_URL_HEADER = "x-nabla-runtime-base-url";
export const X_NABLA_RUNTIME_REMOTE_HEADER = "x-nabla-runtime-remote";

const PRINTABLE_ASCII_OR_SPACE = /^[ -~]*$/u;
const SAFE_BASE_PATH_ASCII = /^[!-~]+$/u;
const SAFE_BASE_PATH_SEGMENT = /^[A-Za-z0-9._~-]+$/u;

/** Top-level engine routes that cannot serve as single-segment mount bases (multi-segment like `/api/runtime/` is allowed). */
const RESERVED_SINGLE_SEGMENT_MOUNT_PATHS: ReadonlySet<string> = new Set([
  "api",
  "ws",
  "oauth",
  ".well-known",
  "mcp",
  "assets",
  "guest",
  "pair",
]);

/**
 * Validates and normalizes a configured runtime base path to prefix form:
 * `""` for root (`/`) or `"/api/runtime"` (leading slash, no trailing slash).
 * Rejects traversal, non-ASCII, query/fragment/scheme characters, and
 * single-segment mounts that collide with top-level engine routes.
 */
export function normalizeRuntimeBasePathStrict(
  raw: string | undefined,
  label: string = NABLA_RUNTIME_BASE_PATH_ENV,
): string {
  if (raw === undefined) {
    return "";
  }
  if (!PRINTABLE_ASCII_OR_SPACE.test(raw)) {
    throw new Error(
      `Invalid ${label} "${raw}": must contain only printable ASCII characters without spaces.`,
    );
  }
  const trimmed = raw.trim();
  if (trimmed === "" || trimmed === "/") {
    return "";
  }
  if (!SAFE_BASE_PATH_ASCII.test(trimmed)) {
    throw new Error(
      `Invalid ${label} "${raw}": must contain only printable ASCII characters without spaces.`,
    );
  }
  if (
    !trimmed.startsWith("/") ||
    trimmed.includes("//") ||
    trimmed.includes("..") ||
    trimmed.includes("\\") ||
    trimmed.includes(":") ||
    trimmed.includes("?") ||
    trimmed.includes("#")
  ) {
    throw new Error(
      `Invalid ${label} "${raw}": must be a clean root-relative path such as "/api/runtime/".`,
    );
  }
  const withoutEdgeSlashes = stripTrailingSlashes(trimmed.replace(/^\/+/u, ""));
  const segments = withoutEdgeSlashes.split("/");
  if (
    segments.length === 0 ||
    segments.some(
      (segment) =>
        segment === "" ||
        segment === "." ||
        segment === ".." ||
        !SAFE_BASE_PATH_SEGMENT.test(segment),
    )
  ) {
    throw new Error(`Invalid ${label} "${raw}": path segments must be safe ASCII identifiers.`);
  }
  if (
    segments.length === 1 &&
    RESERVED_SINGLE_SEGMENT_MOUNT_PATHS.has(segments[0]!.toLowerCase())
  ) {
    throw new Error(
      `Invalid ${label} "${raw}": cannot mount directly at reserved top-level engine route "/${segments[0]!}/". Use a dedicated sub-path such as "/api/runtime/".`,
    );
  }
  return `/${segments.join("/")}`;
}

/**
 * Validates and normalizes a configured runtime base path to Vite's trailing-slash
 * format: `"/"` for root or `"/api/runtime/"` for a sub-path mount.
 */
export function normalizeViteRuntimeBasePath(
  raw: string | undefined,
  label: string = NABLA_RUNTIME_BASE_PATH_ENV,
): string {
  const prefix = normalizeRuntimeBasePathStrict(raw, label);
  return prefix === "" ? "/" : `${prefix}/`;
}

/** Normalizes any URL pathname into prefix form (`""` for root, `"/a/b"` without trailing slash). */
export function normalizeBasePathname(pathname: string): string {
  const trimmed = pathname.trim();
  if (trimmed === "" || trimmed === "/" || trimmed === "./") {
    return "";
  }
  const withLeadingSlash = trimmed.startsWith("/") ? trimmed : `/${trimmed}`;
  const stripped = stripTrailingSlashes(withLeadingSlash);
  return stripped === "" ? "" : stripped;
}

/**
 * Joins a runtime mount base pathname onto an engine-relative endpoint pathname.
 * Always treats `subPathname` as engine-relative so mounts and endpoints agree
 * identically with Effect's `HttpApiClient` URL builder.
 */
export function joinBasePathname(basePathname: string, subPathname: string): string {
  const base = normalizeBasePathname(basePathname);
  const trimmedSub = subPathname.trim();
  const sub = trimmedSub === "" ? "/" : `/${trimmedSub.replace(/^\/+/u, "")}`;
  if (base === "") {
    return sub;
  }
  if (sub === "/") {
    return `${base}/`;
  }
  return `${base}${sub}`;
}

export interface ParsedTrustedRuntimeBaseUrl {
  readonly protocol: "http:" | "https:";
  readonly host: string;
  readonly origin: string;
  /** `""` for root or `"/api/runtime"` (no trailing slash). */
  readonly basePath: string;
}

/**
 * Parses a trusted proxy's `X-Nabla-Runtime-Base-Url` header value
 * (e.g. `https://host.example:8443/api/runtime`). Returns `undefined` on any
 * syntax anomaly, non-http(s) scheme, embedded credentials, query/hash, or
 * unsafe/reserved base path.
 */
export function parseTrustedRuntimeBaseUrl(
  raw: string | undefined,
): ParsedTrustedRuntimeBaseUrl | undefined {
  if (raw === undefined) return undefined;
  if (!PRINTABLE_ASCII_OR_SPACE.test(raw) || raw.includes(",")) return undefined;
  const trimmed = raw.trim();
  if (trimmed.length === 0 || !SAFE_BASE_PATH_ASCII.test(trimmed)) return undefined;
  if (trimmed.includes("?") || trimmed.includes("#") || trimmed.includes("\\")) return undefined;
  let url: URL;
  try {
    url = new URL(trimmed);
  } catch {
    return undefined;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return undefined;
  if (url.username !== "" || url.password !== "" || url.host === "") return undefined;
  if (url.search !== "" || url.hash !== "") return undefined;
  let basePath: string;
  try {
    basePath = normalizeRuntimeBasePathStrict(url.pathname, X_NABLA_RUNTIME_BASE_URL_HEADER);
  } catch {
    return undefined;
  }
  return {
    protocol: url.protocol,
    host: url.host,
    origin: url.origin,
    basePath,
  };
}

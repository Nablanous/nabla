/** Interface 6a: only Nabla's server calls it, never a browser. */
export const NABLA_ACTIVE_THREADS_ROUTE = "/api/nabla/threads/active";

const NABLA_CONNECT_CONTROL_PREFIXES = [
  "/api/nabla/connect-info",
  "/api/nabla/connect-pairing-credential",
  "/api/nabla/connect-clients",
  "/api/nabla/peer-links",
] as const;

/** A route the browser CORS layer leaves alone, so it answers without CORS headers. */
export const isNablaCorsFreePath = (pathname: string) =>
  pathname === NABLA_ACTIVE_THREADS_ROUTE ||
  NABLA_CONNECT_CONTROL_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );

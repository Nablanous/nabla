/** Interface 6a: only Nabla's server calls it, never a browser. */
export const NABLA_ACTIVE_THREADS_ROUTE = "/api/nabla/threads/active";
export const NABLA_RESTART_PAUSE_ROUTE = "/api/nabla/restart-pause";
export const NABLA_OPEN_CARDS_ROUTE = "/api/nabla/open-cards";
export const NABLA_OPEN_CARDS_DISMISS_ROUTE = "/api/nabla/open-cards/dismiss";

const NABLA_CONNECT_CONTROL_PREFIXES = [
  "/api/nabla/connect-info",
  "/api/nabla/connect-pairing-credential",
  "/api/nabla/connect-clients",
  "/api/nabla/peer-links",
] as const;

/** A route the browser CORS layer leaves alone, so it answers without CORS headers. */
export const isNablaCorsFreePath = (pathname: string) =>
  pathname === NABLA_ACTIVE_THREADS_ROUTE ||
  pathname === NABLA_RESTART_PAUSE_ROUTE ||
  pathname === NABLA_OPEN_CARDS_ROUTE ||
  pathname === NABLA_OPEN_CARDS_DISMISS_ROUTE ||
  NABLA_CONNECT_CONTROL_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );

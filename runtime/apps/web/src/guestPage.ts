import { stripRuntimeBasePath } from "./lib/basePath";

/** The page a guest link opens. It shows one shared thread to a browser with no Nabla session. */
export const GUEST_PAGE_PATH = "/guest";

export function isGuestPage(): boolean {
  return stripRuntimeBasePath(window.location.pathname) === GUEST_PAGE_PATH;
}

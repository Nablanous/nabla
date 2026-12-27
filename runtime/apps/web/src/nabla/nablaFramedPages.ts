import { isNablaSettingsPagePath } from "./useNablaSettingsEmbed";

/**
 * Pages Nabla places outside its chat (a `framed` `RuntimeView`): the settings pages
 * (`/nabla/settings/<page>`, interface 6 "Framed settings pages") and the engines' setup pages
 * (`/nabla/engines/*`, interface 6c). The app shell draws them without its thread sidebar.
 */
export function isNablaFramedPagePath(pathname: string): boolean {
  return (
    isNablaSettingsPagePath(pathname) ||
    pathname === "/nabla/engines" ||
    pathname.startsWith("/nabla/engines/")
  );
}

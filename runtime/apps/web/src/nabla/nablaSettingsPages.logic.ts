import { NABLA_SETTINGS_PAGES, type NablaSettingsPage } from "@nabla-engine/contracts";

import {
  type NablaOpenRequest,
  type NablaSettingsSection,
  nablaPlaceForSettingsPath,
} from "./nablaOpen";

/** The Nabla Settings section that frames each page (interface 6, "Framed settings pages"). */
export const NABLA_SETTINGS_PAGE_SECTIONS: Readonly<
  Record<NablaSettingsPage, NablaSettingsSection>
> = {
  notifications: "notifications",
  chat: "chat",
  voice: "voice",
  threads: "new-threads",
  diffs: "diffs",
  "projects-git": "projects-git",
  scheduled: "scheduled-prompts",
  keybindings: "shortcuts",
  browser: "browser",
  "computer-use": "computer-use",
  connections: "connect",
  maintenance: "maintenance",
  diagnostics: "maintenance",
  licenses: "about",
};

/** The engine's own page with the same settings, which a top-level visit opens instead. */
export const NABLA_SETTINGS_PAGE_ENGINE_PATHS: Readonly<Record<NablaSettingsPage, string>> = {
  notifications: "/settings/general",
  chat: "/settings/chat",
  voice: "/settings/voice",
  threads: "/settings/threads",
  diffs: "/settings/diffs",
  "projects-git": "/settings/source-control",
  scheduled: "/settings/scheduled-tasks",
  keybindings: "/settings/keybindings",
  browser: "/settings/browser",
  "computer-use": "/settings/computer-use",
  connections: "/settings/connections",
  maintenance: "/settings/maintenance",
  diagnostics: "/settings/diagnostics",
  licenses: "/settings/open-source-licenses",
};

// The engine Settings pages a framed page can show itself (moved names included).
const FRAMED_ENGINE_PAGES: Readonly<Record<string, NablaSettingsPage>> = {
  general: "chat",
  chat: "chat",
  voice: "voice",
  threads: "threads",
  diffs: "diffs",
  "source-control": "projects-git",
  worktrees: "projects-git",
  "scheduled-tasks": "scheduled",
  keybindings: "keybindings",
  browser: "browser",
  integrations: "browser",
  "computer-use": "computer-use",
  connections: "connections",
  devices: "connections",
  maintenance: "maintenance",
  storage: "maintenance",
  diagnostics: "diagnostics",
  "open-source-licenses": "licenses",
};

export function readNablaSettingsPage(value: unknown): NablaSettingsPage | null {
  return (NABLA_SETTINGS_PAGES as ReadonlyArray<unknown>).includes(value)
    ? (value as NablaSettingsPage)
    : null;
}

export type FramedNavigation =
  | { readonly kind: "stay" }
  | { readonly kind: "frame"; readonly page: NablaSettingsPage }
  | { readonly kind: "shell"; readonly request: NablaOpenRequest }
  | { readonly kind: "drop" };

const sameSection = (a: NablaSettingsPage, b: NablaSettingsPage) =>
  NABLA_SETTINGS_PAGE_SECTIONS[a] === NABLA_SETTINGS_PAGE_SECTIONS[b];

/**
 * Where a navigation from a framed page goes. The frame never leaves its Nabla section: a framed
 * page of the same section opens in it, an engine Settings or Usage page asks the shell for its
 * place (`nabla:open`), and anything else (a thread, a draft, another section's page) does nothing.
 */
export function framedNavigation(from: NablaSettingsPage, pathname: string): FramedNavigation {
  const framed = /^\/nabla\/settings\/([^/]+)\/?$/i.exec(pathname)?.[1];
  if (framed !== undefined) {
    const page = readNablaSettingsPage(framed);
    return page !== null && sameSection(page, from) ? { kind: "stay" } : { kind: "drop" };
  }
  if (/^\/usage\/?$/i.test(pathname)) return { kind: "shell", request: { place: "usage" } };
  if (!/^\/settings(?:\/|$)/i.test(pathname)) return { kind: "drop" };
  const enginePage = /^\/settings\/([^/]+)\/?$/i.exec(pathname)?.[1]?.toLowerCase();
  const target =
    enginePage !== undefined && Object.hasOwn(FRAMED_ENGINE_PAGES, enginePage)
      ? FRAMED_ENGINE_PAGES[enginePage]!
      : null;
  if (target !== null && target !== from && sameSection(target, from)) {
    return { kind: "frame", page: target };
  }
  if (target === from) return { kind: "drop" };
  return { kind: "shell", request: nablaPlaceForSettingsPath(pathname) };
}

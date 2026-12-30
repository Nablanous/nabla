import { vi } from "vite-plus/test";

import type { NablaFolderTrust, NablaHost, NablaHostSource } from "../src/nabla/native/host";

const constant = <T>(value: T): NablaHostSource<T> => ({
  current: () => value,
  subscribe: () => () => {},
});

/**
 * Paints the page's theme as both pages do: Nabla's page sets `<html data-theme>`, which Nabla's look
 * follows; the runtime's own page toggles `.dark`, which the tests' standalone stylesheet follows.
 */
export function paintTheme(theme: "light" | "dark"): void {
  document.documentElement.classList.toggle("dark", theme === "dark");
  document.documentElement.dataset.theme = theme;
}

/** What one project folder starts by itself: `say` is what Nabla finds there from then on. */
export function makeTestFolderTrust(found: unknown) {
  let state = { phase: "ready", data: found, error: null };
  const watching = new Set<() => void>();
  const refresh = vi.fn(async () => undefined);
  const source = {
    current: () => state,
    subscribe: (tell: () => void) => {
      watching.add(tell);
      return () => void watching.delete(tell);
    },
    refresh,
  };
  return {
    follow: vi.fn<NablaFolderTrust["follow"]>(() => source),
    answer: vi.fn<NablaFolderTrust["answer"]>(async () => undefined),
    refresh,
    say: (data: unknown) => {
      state = { ...state, data };
      for (const tell of watching) tell();
    },
  };
}

/** A native host for tests: its two requests are spies, each source a constant. */
export function makeTestNablaHost(
  overrides: Partial<Omit<NablaHost, "openPlace" | "onView">> = {},
) {
  return {
    theme: constant<"light" | "dark">("light"),
    badges: constant<unknown>(null),
    projectSources: constant<unknown>(null),
    projects: constant<unknown>(null),
    orgs: constant<unknown>(null),
    orgMessages: constant<unknown>(null),
    titlebar: constant({ active: false, insetRight: 0, height: 0 }),
    views: { inbox: () => null, tasks: () => null, team: null },
    builder: null,
    embed: async () => ({}),
    ...overrides,
    openPlace: vi.fn<NablaHost["openPlace"]>(),
    onView: vi.fn<NablaHost["onView"]>(),
  } satisfies NablaHost;
}

import * as Schema from "effect/Schema";
import { useSyncExternalStore } from "react";

import type {
  ThemeAppearance,
  ThemeHalves,
  ThemePreference,
  ThemePreferenceMode,
} from "../themePalette";

type Theme = ThemePreference;
type ThemeSnapshot = {
  theme: Theme;
  resolvedTheme: ThemeAppearance;
  systemDark: boolean;
  followSystem: boolean;
  appearanceMode: ThemePreferenceMode;
  themeHalves: ThemeHalves | null;
};

const STORAGE_KEY = "nabla-engine:theme";
const NATIVE_THEME_FOLLOW_SYSTEM_STORAGE_KEY = "nabla-engine:theme-follow-system";
const NATIVE_THEME_APPEARANCE_MODE_STORAGE_KEY = "nabla-engine:theme-appearance-mode";
const NATIVE_THEME_HALVES_STORAGE_KEY = "nabla-engine:theme-halves:v1";
const NATIVE_CUSTOM_THEMES_STORAGE_KEY = "nabla-engine:themes:v1";
const MEDIA_QUERY = "(prefers-color-scheme: dark)";

const DEFAULT_THEME_SNAPSHOT: ThemeSnapshot = {
  theme: "system",
  resolvedTheme: "light",
  systemDark: false,
  followSystem: true,
  appearanceMode: "system",
  themeHalves: null,
};

export class ThemeStorageError extends Schema.TaggedError<ThemeStorageError>()(
  "ThemeStorageError",
  {
    operation: Schema.Literals(["read", "write"]),
    storageKey: Schema.String,
    theme: Schema.optional(Schema.String),
    cause: Schema.Defect(),
  },
) {
  override get message(): string {
    return `Failed to ${this.operation} theme preference for ${this.storageKey}.`;
  }
}

export class DesktopThemeSyncError extends Schema.TaggedError<DesktopThemeSyncError>()(
  "DesktopThemeSyncError",
  {
    theme: Schema.String,
    cause: Schema.Defect(),
  },
) {
  override get message(): string {
    return `Failed to sync the ${this.theme} theme to the desktop shell.`;
  }
}

let listeners: Array<() => void> = [];
let lastSnapshot: ThemeSnapshot | null = null;
let snapshotStale = true;
let nablaShellAppearance: ThemeAppearance | null = null;
let removeWindowListeners: (() => void) | null = null;

function emitChange(): void {
  snapshotStale = true;
  for (const listener of listeners) listener();
}

function getSystemDark(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia(MEDIA_QUERY).matches
  );
}

function resolveNativeAppearance(
  appearanceMode: ThemePreferenceMode,
  systemDark: boolean,
): ThemeAppearance {
  if (appearanceMode === "dark") return "dark";
  if (appearanceMode === "light") return "light";
  return systemDark ? "dark" : "light";
}

function getSnapshot(): ThemeSnapshot {
  if (typeof window === "undefined") return DEFAULT_THEME_SNAPSHOT;
  if (!snapshotStale && lastSnapshot) return lastSnapshot;
  snapshotStale = false;
  const appearanceMode: ThemePreferenceMode = nablaShellAppearance ?? "system";
  const followSystem = appearanceMode === "system";
  const systemDark = followSystem ? getSystemDark() : false;
  const resolvedTheme = resolveNativeAppearance(appearanceMode, systemDark);
  if (
    lastSnapshot &&
    lastSnapshot.resolvedTheme === resolvedTheme &&
    lastSnapshot.systemDark === systemDark &&
    lastSnapshot.followSystem === followSystem &&
    lastSnapshot.appearanceMode === appearanceMode
  ) {
    return lastSnapshot;
  }
  lastSnapshot = {
    theme: "system",
    resolvedTheme,
    systemDark,
    followSystem,
    appearanceMode,
    themeHalves: null,
  };
  return lastSnapshot;
}

function getServerSnapshot(): ThemeSnapshot {
  return DEFAULT_THEME_SNAPSHOT;
}

function handleSystemAppearanceChange(): void {
  if ((nablaShellAppearance ?? "system") === "system") emitChange();
}

function handleStorageChange(e: StorageEvent): void {
  if (
    e.key === STORAGE_KEY ||
    e.key === NATIVE_THEME_FOLLOW_SYSTEM_STORAGE_KEY ||
    e.key === NATIVE_THEME_APPEARANCE_MODE_STORAGE_KEY ||
    e.key === NATIVE_THEME_HALVES_STORAGE_KEY ||
    e.key === NATIVE_CUSTOM_THEMES_STORAGE_KEY ||
    e.key === null
  ) {
    emitChange();
  }
}

function subscribe(listener: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  listeners.push(listener);
  if (!removeWindowListeners) {
    const mq = typeof window.matchMedia === "function" ? window.matchMedia(MEDIA_QUERY) : null;
    mq?.addEventListener("change", handleSystemAppearanceChange);
    window.addEventListener("storage", handleStorageChange);
    removeWindowListeners = () => {
      mq?.removeEventListener("change", handleSystemAppearanceChange);
      window.removeEventListener("storage", handleStorageChange);
    };
  }
  return () => {
    listeners = listeners.filter((l) => l !== listener);
    if (listeners.length === 0) {
      removeWindowListeners?.();
      removeWindowListeners = null;
    }
  };
}

export function readThemeHalves(): ThemeHalves | null {
  return null;
}

export function readThemeHalvesRaw(): { light?: string; dark?: string } {
  return {};
}

export function readAppearanceModePreference(_theme: Theme): ThemePreferenceMode {
  return nablaShellAppearance ?? "system";
}

export function readThemePreference(): Theme {
  return DEFAULT_THEME_SNAPSHOT.theme;
}

export function syncBrowserChromeTheme(): void {}

export function getThemeSnapshot(): ThemeSnapshot {
  return getSnapshot();
}

export function subscribeRenderedAppearance(listener: () => void): () => void {
  return subscribe(listener);
}

export function getRenderedAppearance(): ThemeAppearance {
  return getSnapshot().resolvedTheme;
}

export function useRenderedAppearance(): ThemeAppearance {
  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot).resolvedTheme;
}

export function setTheme(_next: Theme): boolean {
  return false;
}

export function setAppearanceMode(_next: ThemePreferenceMode): boolean {
  return false;
}

export function setNablaShellAppearance(appearance: ThemeAppearance): boolean {
  if (typeof window === "undefined") return false;
  nablaShellAppearance = appearance;
  emitChange();
  return true;
}

export function refreshTheme(): void {
  if (typeof window === "undefined") return;
  emitChange();
}

export function useTheme() {
  const snapshot = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
  return {
    theme: snapshot.theme,
    setTheme,
    setAppearanceMode,
    setFollowSystem: (_next: boolean) => false,
    setThemeHalf: (_appearance: ThemeAppearance, _themeId: string | null) => false,
    clearThemeHalves: () => false,
    refreshTheme,
    followSystem: snapshot.followSystem,
    appearanceMode: snapshot.appearanceMode,
    resolvedTheme: snapshot.resolvedTheme,
    themeHalves: snapshot.themeHalves,
  } as const;
}

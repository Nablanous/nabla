import { resolveLocale } from "@nabla-engine/client-runtime/locales";

import {
  getClientSettings,
  subscribeClientSettings,
  updateClientSettings,
} from "../hooks/useSettings";
import type * as Translated from "../nabla/translatedApp";
import { DEFAULT_LOCALE, SUPPORTED_LOCALES } from "./locales";

export interface I18nSnapshot {
  readonly locale: string;
  readonly translations: Translated.LocaleTranslations;
  /** Null until another language than English is asked for: `gt-react` loads with it (D927). */
  readonly TranslatedApp: typeof Translated.TranslatedApp | null;
}

const loadedTranslations: Translated.LocaleTranslations = { [DEFAULT_LOCALE]: {} };
const pendingLoads = new Map<string, Promise<void>>();
const listeners = new Set<() => void>();
let translated: typeof Translated | null = null;
let translatedLoad: Promise<typeof Translated> | null = null;
let snapshot: I18nSnapshot = {
  locale: DEFAULT_LOCALE,
  translations: { ...loadedTranslations },
  TranslatedApp: null,
};
let requestedLocale = DEFAULT_LOCALE;

function loadTranslated(): Promise<typeof Translated> {
  translatedLoad ??= import("../nabla/translatedApp").then(
    (module) => {
      module.initializeI18n(persistGTLocale);
      translated = module;
      return module;
    },
    (error: unknown) => {
      translatedLoad = null;
      throw error;
    },
  );
  return translatedLoad;
}

function loadLocale(locale: string): Promise<void> {
  if (locale in loadedTranslations) return Promise.resolve();
  let load = pendingLoads.get(locale);
  if (!load) {
    // GT resolves a failed load to an empty catalog. Leave it uncached: English renders now
    // and the next request retries. So does GT itself when its chunk fails to load.
    load = loadTranslated()
      .then((module) => module.getTranslationsSnapshot(locale))
      .then(
        (loaded) => {
          const translations = loaded[locale];
          if (translations && Object.keys(translations).length > 0) {
            loadedTranslations[locale] = translations;
          }
        },
        () => undefined,
      )
      .then(() => void pendingLoads.delete(locale));
    pendingLoads.set(locale, load);
  }
  return load;
}

function activateLocale(locale: string): void {
  if (requestedLocale !== locale) return;
  if (snapshot.locale === locale && snapshot.translations[locale] === loadedTranslations[locale]) {
    return;
  }
  snapshot = {
    locale,
    translations: { ...loadedTranslations },
    TranslatedApp: translated?.TranslatedApp ?? null,
  };
  document.documentElement.lang = locale;
  for (const listener of listeners) listener();
}

function applyLanguageSetting(): void {
  // Not desktopBridge.getSystemLocale(): that is the regional/time locale, not the UI language.
  requestedLocale = resolveLocale(
    getClientSettings().language,
    navigator.languages,
    SUPPORTED_LOCALES,
    DEFAULT_LOCALE,
  );
  void whenLocaleReady();
}

/** GT's own locale setters write the saved setting, which stays the only source of truth. */
export function persistGTLocale(locale: string): void {
  void updateClientSettings({ language: locale });
}

export function startI18n(): void {
  subscribeClientSettings(applyLanguageSetting);
  applyLanguageSetting();
}

/** Resolves once the requested locale's translations are ready; immediate for English. */
export function whenLocaleReady(): Promise<void> {
  const locale = requestedLocale;
  return loadLocale(locale).then(() => activateLocale(locale));
}

export function subscribeI18n(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getI18nSnapshot(): I18nSnapshot {
  return snapshot;
}

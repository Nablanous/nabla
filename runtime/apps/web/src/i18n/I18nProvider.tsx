import { useSyncExternalStore, type ReactNode } from "react";

import { getI18nSnapshot, persistGTLocale, subscribeI18n } from "./runtime";

const reloadToSetting = (state: { readonly locale: string }) => persistGTLocale(state.locale);

export function I18nProvider({ children }: { readonly children: ReactNode }) {
  const { locale, translations, TranslatedApp } = useSyncExternalStore(
    subscribeI18n,
    getI18nSnapshot,
  );
  // Until another language is asked for, the words show as written (nabla/lazyGt).
  if (TranslatedApp === null) return children;
  return (
    <TranslatedApp locale={locale} translations={translations} _reload={reloadToSetting}>
      {children}
    </TranslatedApp>
  );
}

import { getTranslationsSnapshot, GTProvider, T, useGT, useMessages } from "gt-react";
import type { ComponentProps, ReactNode } from "react";

import { TranslatorContext } from "./lazyGt";

/** Everything that needs `gt-react`, in one chunk that only another language than English loads. */
export { initializeI18n } from "../i18n/initializeI18n";
export { getTranslationsSnapshot };

export type LocaleTranslations = Awaited<ReturnType<typeof getTranslationsSnapshot>>;

function TranslatorReader({ children }: { readonly children: ReactNode }) {
  const gt = useGT();
  const m = useMessages();
  return <TranslatorContext value={{ gt, m, T }}>{children}</TranslatorContext>;
}

export function TranslatedApp({
  children,
  ...provider
}: Pick<ComponentProps<typeof GTProvider>, "locale" | "translations" | "_reload"> & {
  readonly children: ReactNode;
}) {
  return (
    <GTProvider {...provider}>
      <TranslatorReader>{children}</TranslatorReader>
    </GTProvider>
  );
}

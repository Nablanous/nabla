import { type ComponentType, createContext, type ReactNode, useContext } from "react";

type Values = Readonly<Record<string, unknown>>;
type Translate = (source: string, values?: Values) => string;

/** What `gt-react` gives once the app shows another language. */
export interface Translator {
  readonly gt: Translate;
  /** Reads a text that was marked with `msg`. */
  readonly m: Translate;
  readonly T: ComponentType<{ readonly children: ReactNode }>;
}

/**
 * The app's own words. English is the source text, so it shows as written and `gt-react` with its
 * message parser loads only for another language (D927). Components read these names from here,
 * never from `gt-react`: its hooks throw until that library is set up.
 */
export const TranslatorContext = createContext<Translator | null>(null);

const asWritten: Translate = (source, values) =>
  values === undefined
    ? source
    : source.replace(/\{([A-Za-z0-9_]+)\}/gu, (match, key: string) => {
        const value = values[key];
        return value === undefined || value === null ? match : String(value);
      });

/** Marks a text that is translated where it is shown. */
export function msg<T extends string>(source: T): T {
  return source;
}

export function useGT(): Translate {
  return useContext(TranslatorContext)?.gt ?? asWritten;
}

export function useMessages(): Translate {
  return useContext(TranslatorContext)?.m ?? asWritten;
}

export function T({ children }: { readonly children: ReactNode }) {
  const Translated = useContext(TranslatorContext)?.T;
  return Translated === undefined ? children : <Translated>{children}</Translated>;
}

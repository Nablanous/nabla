import { describe, expect, it } from "vite-plus/test";

import de from "./translations/de.json";
import en from "./translations/en.json";
import es from "./translations/es.json";
import fr from "./translations/fr.json";
import ja from "./translations/ja.json";
import ko from "./translations/ko.json";
import ptBR from "./translations/pt-BR.json";
import ru from "./translations/ru.json";
import zh from "./translations/zh.json";

const CATALOGS: Record<string, Record<string, string>> = {
  de,
  en,
  es,
  fr,
  ja,
  ko,
  "pt-BR": ptBR,
  ru,
  zh,
};

/** Exact `gt-react` ICU source hashes for Labs upgrade-compat copy. */
const REQUIRED_ENTRIES: ReadonlyArray<readonly [id: string, english: string]> = [
  ["bda161176d64ec51", "Choose model"],
  ["d56502ce9ac57686", "Choose a model to continue."],
  ["a5423f9d99f53f00", "Reconnect needed"],
  ["e0cfab9ded209e81", "Reconnect"],
  ["caff538a94492729", "Reconnecting..."],
  ["dc2b4fcb51127202", "Nabla Labs model"],
  ["a2c34efd6b2e40ce", "Local model"],
];

describe("Labs upgrade-compat i18n catalogs", () => {
  it("provides every Labs upgrade-compat copy key across all maintained locales", () => {
    for (const [id, source] of REQUIRED_ENTRIES) {
      for (const [locale, catalog] of Object.entries(CATALOGS)) {
        const value = catalog[id];
        expect(
          value,
          `missing ${locale} translation for ${JSON.stringify(source)} (${id})`,
        ).toBeTypeOf("string");
        expect(value!.trim().length, `empty ${locale} translation for ${source}`).toBeGreaterThan(
          0,
        );
        expect(value).not.toContain("—");
        expect(value).not.toContain("labs:");
        expect(value).not.toContain("ep_");
      }
      expect(CATALOGS.en![id]).toBe(source);
    }
  });
});

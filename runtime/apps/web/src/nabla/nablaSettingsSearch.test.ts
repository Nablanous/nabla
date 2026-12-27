import { describe, expect, it } from "vite-plus/test";

import { NABLA_SETTINGS_SECTIONS } from "./nablaOpen";
import { nablaSettingsSearch } from "./nablaSettingsSearch";

describe("the engine settings Nabla's Settings search can find", () => {
  const entries = nablaSettingsSearch();

  it("names each setting once, in one of Nabla's sections", () => {
    const ids = entries.map((entry) => entry.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const entry of entries) {
      expect(NABLA_SETTINGS_SECTIONS, entry.id).toContain(entry.section);
      expect(entry.title.trim(), entry.id).not.toBe("");
    }
  });

  it("offers no two settings of one section under one name", () => {
    const names = entries.map((entry) => `${entry.section}: ${entry.title}`);
    expect(names.filter((name, index) => names.indexOf(name) !== index)).toEqual([]);
  });

  it("leaves out what Nabla sets elsewhere, and rows that no page draws", () => {
    const ids = new Set(entries.map((entry) => entry.id));
    for (const id of [
      "language",
      "theme",
      "quit-confirmation",
      "providers",
      "keep-awake-while-agents-work",
      "provider-update-checks",
      "add-project-starts-in",
      "snap-shot-enabled",
      "archive",
    ]) {
      expect(ids, id).not.toContain(id);
    }
  });

  it("keeps the engine's own name as a search term where the page renames a row", () => {
    const permission = entries.find((entry) => entry.id === "default-permissions");
    expect(permission).toMatchObject({
      section: "new-threads",
      title: "Default permission for new threads",
    });
    expect(permission?.terms).toContain("Permissions");
  });

  it("names the section whose fold holds a folded row", () => {
    const inFolds = entries.filter((entry) => entry.folded);
    expect(inFolds.map((entry) => entry.id)).toContain("thread-title-instructions");
    expect(inFolds.every((entry) => entry.near !== undefined)).toBe(true);
  });

  it("ranks keybindings below the settings", () => {
    const keys = entries.filter((entry) => entry.id.startsWith("keybinding-"));
    expect(keys.length).toBeGreaterThan(40);
    expect(keys.every((entry) => entry.secondary && entry.section === "shortcuts")).toBe(true);
    expect(entries.filter((entry) => entry.secondary)).toHaveLength(keys.length);
  });
});

import type { ClientSettings } from "@nabla-engine/contracts/settings";

/**
 * Settings Nabla no longer offers (D750). Readers always see these values; the stored document
 * keeps whatever an older build wrote, so a downgrade still finds its own choices.
 */
export const PINNED_CLIENT_SETTINGS = {
  showSkillsInSlashMenu: true,
  mathRenderingEnabled: true,
  sidebarWorkingShelfEnabled: true,
  persistComposerContextStrip: false,
  confirmThreadUnpin: false,
  chatWidth: "comfortable",
  effortDisplay: "label",
  toolCallVisibility: "showAll",
  sidebarProjectGroupingMode: "repository",
  confirmThreadArchive: false,
  // The times of every other page of Nabla, whatever language the browser has.
  timestampFormat: "24-hour",
  diffIgnoreWhitespace: true,
  diffFilesCollapsed: true,
  wordWrap: true,
  proactivePanelsEnabled: false,
} as const satisfies Partial<ClientSettings>;

const PINNED_ENTRIES = Object.entries(PINNED_CLIENT_SETTINGS) as ReadonlyArray<
  readonly [keyof ClientSettings, unknown]
>;

/** Returns the same object when nothing differs, so selectors keep their references. */
export function pinClientSettings(settings: ClientSettings): ClientSettings {
  for (const [key, value] of PINNED_ENTRIES) {
    if (settings[key] !== value) {
      return { ...settings, ...PINNED_CLIENT_SETTINGS };
    }
  }
  return settings;
}

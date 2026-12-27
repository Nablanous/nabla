import { DEFAULT_CLIENT_SETTINGS, type ClientSettings } from "@nabla-engine/contracts/settings";
import { describe, expect, it } from "vite-plus/test";

import { PINNED_CLIENT_SETTINGS, pinClientSettings } from "./pinnedClientSettings";

// What an older build could have stored for each retired setting: the opposite boolean, or another
// option of the same select.
const OLDER_STORED_VALUES = {
  showSkillsInSlashMenu: false,
  mathRenderingEnabled: false,
  sidebarWorkingShelfEnabled: false,
  persistComposerContextStrip: true,
  confirmThreadUnpin: true,
  chatWidth: "full",
  effortDisplay: "bars",
  toolCallVisibility: "zen",
  sidebarProjectGroupingMode: "separate",
  confirmThreadArchive: true,
  timestampFormat: "12-hour",
  diffIgnoreWhitespace: false,
  diffFilesCollapsed: false,
  wordWrap: false,
  proactivePanelsEnabled: true,
} as const satisfies { [K in keyof typeof PINNED_CLIENT_SETTINGS]: ClientSettings[K] };

describe("pinClientSettings", () => {
  it("keeps the defaults object when nothing differs", () => {
    expect(pinClientSettings(DEFAULT_CLIENT_SETTINGS)).toBe(DEFAULT_CLIENT_SETTINGS);
  });

  it.each(Object.entries(OLDER_STORED_VALUES))("ignores a stored %s of %j", (key, stored) => {
    const settings = { ...DEFAULT_CLIENT_SETTINGS, [key]: stored } as ClientSettings;
    const pinned = pinClientSettings(settings);
    expect(pinned[key as keyof ClientSettings]).toBe(
      PINNED_CLIENT_SETTINGS[key as keyof typeof PINNED_CLIENT_SETTINGS],
    );
    // The stored document is left as it was.
    expect(settings[key as keyof ClientSettings]).toBe(stored);
  });

  it("leaves settings that are still offered alone", () => {
    const settings: ClientSettings = {
      ...DEFAULT_CLIENT_SETTINGS,
      ...OLDER_STORED_VALUES,
      sidebarProjectSortOrder: "manual",
      sendShortcut: "mod-enter",
      diffLayout: "split",
      threadDetailsItems: { usage: false, "future-item": true },
      threadDetailsUsageEnabled: false,
    };
    const pinned = pinClientSettings(settings);
    expect(pinned).toEqual({ ...settings, ...PINNED_CLIENT_SETTINGS });
    expect(pinned.sidebarProjectSortOrder).toBe("manual");
    expect(pinned.sendShortcut).toBe("mod-enter");
    expect(pinned.diffLayout).toBe("split");
    expect(pinned.threadDetailsItems).toBe(settings.threadDetailsItems);
  });
});

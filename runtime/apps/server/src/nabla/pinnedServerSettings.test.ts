import {
  DEFAULT_SERVER_SETTINGS,
  globalIdleCompaction,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  resolveIdleCompaction,
  type ServerSettings,
} from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import {
  keepStoredPinnedSettings,
  PINNED_IDLE_COMPACTION,
  PINNED_SERVER_SETTINGS,
  pinServerSettings,
} from "./pinnedServerSettings.ts";

// What an older build could have stored for each retired setting.
const OLDER_STORED_VALUES = [
  ["autoResumeLimitedThreads", true],
  ["snoozeLimitedThreads", true],
  ["sidebarAutoSettleOnMerge", false],
  ["sidebarAutoSettleAfterDays", 30],
  ["sidebarAutoSettleAfterDays", null],
  ["sidebarAutoSettleKeepPullRequests", true],
] as const;

describe("pinServerSettings", () => {
  it("keeps the defaults object, whose values are the pinned ones", () => {
    expect(pinServerSettings(DEFAULT_SERVER_SETTINGS)).toBe(DEFAULT_SERVER_SETTINGS);
    expect(DEFAULT_SERVER_SETTINGS).toMatchObject(PINNED_SERVER_SETTINGS);
    expect(globalIdleCompaction(DEFAULT_SERVER_SETTINGS)).toBe(PINNED_IDLE_COMPACTION);
  });

  it.each(OLDER_STORED_VALUES)("ignores a stored %s of %j", (key, stored) => {
    const settings = { ...DEFAULT_SERVER_SETTINGS, [key]: stored } as ServerSettings;
    expect(pinServerSettings(settings)[key]).toBe(PINNED_SERVER_SETTINGS[key]);
    expect(settings[key]).toBe(stored);
  });

  it.each([
    { idleCompaction: "beforeCacheExpires", compactIdleThreads: true },
    { idleCompaction: "off", compactIdleThreads: false },
    { compactIdleThreads: true },
  ] as const)("fixes the default idle compaction over %j", (stored) => {
    const claude = ProviderInstanceId.make("claude_work");
    const other = ProviderInstanceId.make("claude_home");
    const instance = (idleCompaction: string) => ({
      driver: ProviderDriverKind.make("claudeAgent"),
      config: { idleCompaction },
    });
    const settings: ServerSettings = {
      ...DEFAULT_SERVER_SETTINGS,
      ...stored,
      providerInstances: { [claude]: instance("off"), [other]: instance("default") },
    };
    const pinned = pinServerSettings(settings);
    expect(pinned).toMatchObject({ idleCompaction: "onReturn", compactIdleThreads: false });
    // A Claude instance's own choice still applies; only "Use default" follows the pin.
    expect(resolveIdleCompaction(pinned, claude)).toBe("off");
    expect(resolveIdleCompaction(pinned, other)).toBe("onReturn");
  });

  it("drops per-project auto-settle overrides and keeps the rest of each entry", () => {
    const changed = ProjectId.make("changed");
    const untouched = ProjectId.make("untouched");
    const onlyPinned = ProjectId.make("only-pinned");
    const overrides = {
      [changed]: {
        sidebarAutoSettleOnMerge: false,
        sidebarAutoSettleAfterDays: null,
        sidebarAutoSettleKeepPullRequests: true,
        defaultAutoPull: true,
        addedByNewerServer: 3,
      },
      [untouched]: { defaultAutoPull: false },
      [onlyPinned]: { sidebarAutoSettleAfterDays: 30 },
    } as ServerSettings["projectSettingsOverrides"];
    const settings: ServerSettings = {
      ...DEFAULT_SERVER_SETTINGS,
      promptSuggestionsEnabled: true,
      projectSettingsOverrides: overrides,
    };
    const pinned = pinServerSettings(settings);
    expect(pinned.projectSettingsOverrides).toEqual({
      [changed]: { defaultAutoPull: true, addedByNewerServer: 3 },
      [untouched]: { defaultAutoPull: false },
    });
    expect(pinned.projectSettingsOverrides[untouched]).toBe(overrides[untouched]);
    expect(pinned.promptSuggestionsEnabled).toBe(true);
    expect(settings.projectSettingsOverrides).toBe(overrides);
  });
});

describe("keepStoredPinnedSettings", () => {
  it("returns the write itself when it leaves every retired setting as stored", () => {
    const project = ProjectId.make("project");
    const stored: ServerSettings = {
      ...DEFAULT_SERVER_SETTINGS,
      autoResumeLimitedThreads: true,
      projectSettingsOverrides: { [project]: { sidebarAutoSettleAfterDays: null } },
    };
    const next: ServerSettings = { ...stored, defaultAutoPull: true };
    expect(keepStoredPinnedSettings(stored, next)).toBe(next);
  });
});

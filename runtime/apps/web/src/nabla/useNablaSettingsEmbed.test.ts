import { describe, expect, it } from "vite-plus/test";

import {
  type NablaSettingsEmbed,
  nablaSettingBare,
  nablaSettingDescription,
} from "./useNablaSettingsEmbed";

const embed: NablaSettingsEmbed = {
  hidden: new Set(),
  titles: {},
  tips: new Set(["fallback-model", "Branch prefix"]),
  kept: new Set(["network-access"]),
};

describe("nablaSettingDescription", () => {
  it.for([
    ["a setting's description goes", "default-model", "Model", { inline: null, tip: null }],
    [
      "a tip moves behind the info button",
      "fallback-model",
      "Fallback",
      { inline: null, tip: "d" },
    ],
    [
      "a plain title names a row with no id",
      undefined,
      "Branch prefix",
      { inline: null, tip: "d" },
    ],
    ["a kept row reports state", "network-access", "Network access", { inline: "d", tip: null }],
    [
      "a row with no id keeps its state",
      undefined,
      "No scheduled tasks",
      { inline: "d", tip: null },
    ],
  ] as const)("%s", ([, id, title, expected]) => {
    expect(nablaSettingDescription(embed, id, title, "d")).toEqual(expected);
  });

  it("changes nothing outside a framed page", () => {
    expect(nablaSettingDescription(null, "default-model", "Model", "d")).toEqual({
      inline: "d",
      tip: null,
    });
  });

  it("keeps every description on a page that keeps them all", () => {
    expect(
      nablaSettingDescription({ ...embed, kept: "all" }, "keybinding-chat.new", "Chat: New", "d"),
    ).toEqual({ inline: "d", tip: null });
  });
});

describe("nablaSettingBare", () => {
  it("leaves out only the heading the page names, and none outside a framed page", () => {
    const page = { ...embed, bare: "project-defaults" };
    expect(nablaSettingBare(page, "project-defaults")).toBe(true);
    expect(nablaSettingBare(page, "snooze")).toBe(false);
    expect(nablaSettingBare(page, undefined)).toBe(false);
    expect(nablaSettingBare(embed, undefined)).toBe(false);
    expect(nablaSettingBare(null, "project-defaults")).toBe(false);
  });
});

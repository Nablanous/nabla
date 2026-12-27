import {
  BUILT_IN_THEME_IDS,
  BUILT_IN_THEMES,
  NABLA_THEME,
} from "@nabla-engine/shared/themePalettes";
import { afterEach, describe, expect, it } from "vite-plus/test";

import { contextChipVariables, themeColorToHex } from "../themePalette";
import { setNablaEmbedded } from "./nablaEmbedded";
import {
  dropThemePaletteItems,
  getNablaThemeColors,
  NABLA_LOOK_ATTRIBUTE,
  NABLA_SANS_FONT_STACK,
  nablaToastPosition,
  setNablaLook,
} from "./nablaLook";
import { setNablaViews } from "./nablaViews";

afterEach(() => {
  setNablaEmbedded(false);
  setNablaViews(null);
});

describe("Nabla's look", () => {
  it("is an attribute on the root, on only while inside Nabla", () => {
    const attributes = new Map<string, string>();
    const root = {
      setAttribute: (name: string, value: string) => attributes.set(name, value),
      removeAttribute: (name: string) => attributes.delete(name),
    } as unknown as HTMLElement;
    setNablaLook(true, root);
    expect(attributes.get(NABLA_LOOK_ATTRIBUTE)).toBe("");
    setNablaLook(false, root);
    expect(attributes.has(NABLA_LOOK_ATTRIBUTE)).toBe(false);
    // Without a document (the server render, a worker) it does nothing.
    expect(() => setNablaLook(true, undefined)).not.toThrow();
  });

  it("drops only the palette's theme actions", () => {
    const items = [
      { value: "action:new-thread" },
      { value: "action:change-theme" },
      { value: "action:change-appearance" },
      { value: "action:theme-editor" },
      { value: "action:pull-requests" },
    ];
    dropThemePaletteItems(items);
    expect(items.map((item) => item.value)).toEqual(["action:new-thread", "action:pull-requests"]);
  });

  it("puts toasts at the bottom right inside Nabla and leaves upstream's place outside", () => {
    expect(nablaToastPosition(true)).toBe("bottom-right");
    expect(nablaToastPosition(false)).toBeUndefined();
  });

  it("exposes Nabla's D197 light and D124 dark palette without changing built-in standalone themes", () => {
    expect(BUILT_IN_THEME_IDS).not.toContain("nabla");
    expect(BUILT_IN_THEMES.some((theme) => theme.id === "nabla")).toBe(false);
    expect(NABLA_THEME.id).toBe("nabla");
    expect(NABLA_THEME.label).toBe("Nabla");
    expect(NABLA_SANS_FONT_STACK).not.toContain("Inter Variable");
    expect(NABLA_SANS_FONT_STACK).toMatch(/^"Pretendard Variable"/u);
    expect(NABLA_SANS_FONT_STACK).toContain("Segoe UI");

    const light = getNablaThemeColors("light");
    expect(light).toMatchObject({
      canvas: "#ffffff",
      surface: "#ffffff",
      surfaceOverlay: "#ffffff",
      sidebar: "#f5f5f7",
      sidebarRowActive: "#e6e6eb",
      sidebarRowSelected: "#e6e6eb",
      muted: "#f2f2f5",
      messageSurface: "#f2f2f5",
      border: "#ececf0",
      input: "#dedee3",
      text: "#1d1d1f",
      mutedForeground: "#5f5f66",
      secondaryLabel: "#48484e",
      messageAction: "#1d1d1f",
      messageActionForeground: "#ffffff",
      messageActionHover: "#343435",
      focus: "#0060cf",
      error: "#c4262e",
      warning: "#3a3a3f",
    });

    const dark = getNablaThemeColors("dark");
    expect(dark).toMatchObject({
      canvas: "#090909",
      surface: "#0e0e10",
      surfaceOverlay: "#0e0e10",
      surfaceRaised: "#141417",
      sidebar: "#0e0e10",
      sidebarRowActive: "#1b1b1f",
      sidebarRowSelected: "#1b1b1f",
      muted: "#141417",
      accentSurface: "#1b1b1f",
      messageSurface: "#1b1b1f",
      border: "#1f1f23",
      input: "#2a2a2f",
      text: "#eef0f4",
      mutedForeground: "#8a91a6",
      secondaryLabel: "#9ca5bc",
      messageAction: "#f2f4f7",
      messageActionForeground: "#090909",
      messageActionHover: "#d5dae3",
      focus: "#4da3ff",
      accent: "#a8c8f0",
      error: "#e5736f",
      warning: "#d4d7de",
    });

    for (const palette of [light, dark]) {
      const chipVars = contextChipVariables(palette);
      expect(Object.keys(chipVars).length).toBeGreaterThan(0);
      for (const value of Object.values(chipVars)) {
        expect(themeColorToHex(value)).toMatch(/^#[0-9a-f]{6}$/);
      }
    }
  });
});

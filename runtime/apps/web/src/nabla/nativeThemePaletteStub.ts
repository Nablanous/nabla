import { contextChipColorVariable, type ContextChipAccentKind } from "../lib/contextChipAccents";
import type { ThemeAppearance, ThemeDefinition, ThemeHalves } from "../themePalette";

function formatThemeColorNumber(value: number, precision: number): string {
  const rounded = Math.abs(value) < 10 ** -precision / 2 ? 0 : value;
  return rounded.toFixed(precision).replace(/(?:\.0+|(?:(\.[0-9]*?)0+))$/u, "$1");
}

function srgbChannelToLinear(channel: number): number {
  return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
}

function parseSrgbToOklchCh(color: string): { readonly C: number; readonly h: number } | null {
  const trimmed = color.trim();
  const oklchMatch = trimmed.match(
    /^oklch\(\s*[^\s/]+\s+([0-9.+\-eE]+)\s+([0-9.+\-eE]+)(?:deg)?(?:\s*\/[^)]*)?\)$/iu,
  );
  if (oklchMatch) {
    const C = Number(oklchMatch[1]);
    const h = Number(oklchMatch[2]);
    return Number.isFinite(C) && Number.isFinite(h) ? { C, h: ((h % 360) + 360) % 360 } : null;
  }

  let r: number;
  let g: number;
  let b: number;
  const hexMatch = trimmed.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/iu);
  if (hexMatch) {
    const hex = hexMatch[1]!;
    if (hex.length === 3) {
      r = Number.parseInt(hex[0]! + hex[0]!, 16) / 255;
      g = Number.parseInt(hex[1]! + hex[1]!, 16) / 255;
      b = Number.parseInt(hex[2]! + hex[2]!, 16) / 255;
    } else {
      r = Number.parseInt(hex.slice(0, 2), 16) / 255;
      g = Number.parseInt(hex.slice(2, 4), 16) / 255;
      b = Number.parseInt(hex.slice(4, 6), 16) / 255;
    }
  } else {
    const rgbMatch = trimmed.match(
      /^rgba?\(\s*([0-9.]+)\s*[,\s]\s*([0-9.]+)\s*[,\s]\s*([0-9.]+)(?:\s*[,/][^)]*)?\)$/iu,
    );
    if (!rgbMatch) return null;
    r = Number(rgbMatch[1]) / 255;
    g = Number(rgbMatch[2]) / 255;
    b = Number(rgbMatch[3]) / 255;
  }

  // Björn Ottosson's standard linear-sRGB -> OKLab -> OKLCH transform (matches culori).
  const lr = srgbChannelToLinear(r);
  const lg = srgbChannelToLinear(g);
  const lb = srgbChannelToLinear(b);
  const l = Math.cbrt(0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb);
  const m = Math.cbrt(0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb);
  const s = Math.cbrt(0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb);
  const a = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s;
  const bLab = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s;
  const C = Math.hypot(a, bLab);
  const h = C < 1e-7 ? 0 : ((Math.atan2(bLab, a) * 180) / Math.PI + 360) % 360;
  return { C, h };
}

/**
 * Native-build substitute for `themePalette.ts` exports used by startup modules (`ModelMentionChip`
 * and `useSettings`), keeping `culori` and custom theme-palette machinery out of initial Chat JS.
 */
export function contextChipAccentWithHueOf(
  kind: ContextChipAccentKind,
  color: string,
): string | null {
  const parsed = parseSrgbToOklchCh(color);
  if (!parsed) return null;
  return `oklch(from var(${contextChipColorVariable(kind)}) l ${formatThemeColorNumber(parsed.C, 4)} ${formatThemeColorNumber(parsed.h, 2)})`;
}

export function subscribeToThemePreview(_listener: () => void): () => void {
  return () => {};
}

export function getThemePreviewSidebarArtwork(): boolean | null {
  return null;
}

export function resolveThemeHalf(
  theme: string,
  _halves: ThemeHalves | null,
  _resolvedTheme: ThemeAppearance,
): string {
  return theme;
}

export function getThemeDefinition(_theme: string): ThemeDefinition | null {
  return null;
}

export function themeAllowsSidebarArtwork(_theme: string): boolean {
  return false;
}

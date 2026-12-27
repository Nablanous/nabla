import {
  getThemeColorsForAppearance,
  NABLA_THEME,
  type ThemeAppearance,
  type ThemeColors,
} from "@nabla-engine/shared/themePalettes";

import "./nablaLook.css";
import "./nablaNotices.css";
import "./nablaRightPanel.css";
import { listPaintedHighlights } from "./paintedHighlights";

/**
 * The attribute on `<html>` that turns on Nabla's look (`nablaLook.css`): Nabla's D197/D124/D579
 * palette, typeface and type scale, tight macOS radii, flat hairline surfaces and opaque dialogs.
 * Present only while Nabla's shell frames this web (interface 6, "Nabla's look"); outside the
 * frame the web stays upstream's.
 */
export const NABLA_LOOK_ATTRIBUTE = "data-nabla-look";

/**
 * Nabla's typeface (D843). Nabla's own page loads Pretendard, which draws Korean and English alike
 * and has a medium weight; the rest is for the moment before it arrives.
 */
export const NABLA_SANS_FONT_STACK =
  '"Pretendard Variable", -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, Roboto, Helvetica, Arial, sans-serif';

/** Nabla's D197 (light) or D124 (dark) palette for embedded surfaces computed in JS. */
export function getNablaThemeColors(appearance: ThemeAppearance): ThemeColors {
  return getThemeColorsForAppearance(NABLA_THEME, appearance) ?? NABLA_THEME.colors;
}

/** Turns Nabla's look on or off for the page; `setNablaEmbedded` is the one caller. */
export function setNablaLook(
  on: boolean,
  root: HTMLElement | undefined = globalThis.document?.documentElement,
): void {
  if (!root) return;
  if (on) {
    root.setAttribute(NABLA_LOOK_ATTRIBUTE, "");
    listPaintedHighlights();
  } else root.removeAttribute(NABLA_LOOK_ATTRIBUTE);
}

/** Nabla shows its own notices at the bottom right of the window, so the runtime does too. */
export function nablaToastPosition(insideNabla: boolean): "bottom-right" | undefined {
  return insideNabla ? "bottom-right" : undefined;
}

/** The palette's own theme actions; inside Nabla the shell owns the theme. */
const THEME_PALETTE_ITEM_VALUES: ReadonlySet<string> = new Set([
  "action:change-theme",
  "action:change-appearance",
  "action:theme-editor",
]);

/** Drops the palette's theme actions from its action list, in place (inside Nabla only). */
export function dropThemePaletteItems(items: Array<{ readonly value: string }>): void {
  for (let index = items.length - 1; index >= 0; index--) {
    const item = items[index];
    if (item && THEME_PALETTE_ITEM_VALUES.has(item.value)) items.splice(index, 1);
  }
}

/**
 * The first screen inside Nabla, in Nabla's words: the draft's heading names the action, as Nabla's
 * own New session dialog does (`New session in <project>`), instead of upstream's question. With a
 * project it reads "New thread in <project>".
 */
export const NABLA_DRAFT_HEADING = "New thread";

/** The first screen inside Nabla when no project exists yet. */
export const NABLA_NO_PROJECTS_TITLE = "No projects yet";

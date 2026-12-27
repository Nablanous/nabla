import { readableSyntaxColor, registerRecoloredTheme } from "../lib/readableSyntaxTheme";

/** The palettes of Markdown code blocks and the composer's. Everything else keeps DIFF_THEME_NAMES. */
export const CHAT_CODE_THEME_NAMES = {
  light: "nabla-chat-light",
  dark: "nabla-chat-dark",
} as const;

export type ChatCodeThemeName = (typeof CHAT_CODE_THEME_NAMES)[keyof typeof CHAT_CODE_THEME_NAMES];

/** What replaces each orange, brown and yellow syntax color of pierre-light and pierre-dark. */
const COOL_SYNTAX_COLORS: Record<string, string> = {
  // Variables and properties
  "#d47628": "#2a3c97",
  "#ffa359": "#b5d8fe",
  // `this`, labels and namespaces
  "#d5901c": "#551983",
  "#ffab16": "#e5bcfa",
  // Constants and changed lines
  "#d5a910": "#284fd5",
  "#ffd452": "#a4a2fa",
  "#ffca00": "#a4a2fa",
  // Tags and headings
  "#d5512f": "#881a62",
  "#ff855e": "#eb94c4",
};

registerRecoloredTheme(
  CHAT_CODE_THEME_NAMES.light,
  "pierre-light",
  (color) => COOL_SYNTAX_COLORS[color] ?? readableSyntaxColor(color),
);
registerRecoloredTheme(
  CHAT_CODE_THEME_NAMES.dark,
  "pierre-dark",
  (color) => COOL_SYNTAX_COLORS[color] ?? color,
);

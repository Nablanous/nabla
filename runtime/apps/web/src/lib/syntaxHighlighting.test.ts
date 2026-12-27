import { getFiletypeFromFileName } from "@pierre/diffs";
import { describe, expect, it } from "vite-plus/test";

import { CHAT_CODE_THEME_NAMES } from "../nabla/chatCodeTheme";
import { getSyntaxHighlighterPromise } from "./syntaxHighlighting";
import { DIFF_THEME_NAMES } from "./diffRendering";

describe("dialect file types", () => {
  it.each([
    ["src/init.luau", "lua"],
    ["styles/page.xsl", "xml"],
    ["styles/page.xslt", "xml"],
  ])("%s highlights as %s", (path, language) => {
    expect(getFiletypeFromFileName(path)).toBe(language);
  });
});

it.each([
  "asm",
  "assembly",
  "s",
  ...["asm", "ASM", "s", "S", "nasm", "NASM"].map((ext) => `src/start.${ext}`),
])("highlights assembly in %s", async (hint) => {
  const language = hint.includes("/") ? getFiletypeFromFileName(hint) : hint;
  const highlighter = await getSyntaxHighlighterPromise(language);
  const code = "mov eax, 42 ; answer\nret";
  for (const theme of Object.values(DIFF_THEME_NAMES)) {
    const { tokens } = highlighter.codeToTokens(code, { lang: language, theme });
    expect(tokens.map((line) => line.map((token) => token.content).join("")).join("\n")).toBe(code);
    expect(new Set(tokens.flat().map((token) => token.color)).size).toBeGreaterThan(1);
  }
});

it.each(["light", "dark"] as const)(
  "keeps %s Chat code off orange and brown without merging token types",
  async (appearance) => {
    const highlighter = await getSyntaxHighlighterPromise("tsx");
    const code = `const output = this.run(LIMIT, input, 10, "a"), view = <div className="b" />;`;
    const colorsIn = (theme: string) => {
      const { tokens } = highlighter.codeToTokens(code, { lang: "tsx", theme });
      return new Set(tokens.flat().flatMap((token) => token.color ?? []));
    };
    const chatColors = colorsIn(CHAT_CODE_THEME_NAMES[appearance]);

    for (const color of chatColors) {
      const [, red, green, blue] = /^#(..)(..)(..)/.exec(color)!;
      expect(red! > green! && green! > blue!, color).toBe(false);
    }
    expect(chatColors.size).toBe(colorsIn(DIFF_THEME_NAMES[appearance]).size);
  },
);

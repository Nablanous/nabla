import type { Plugin } from "vite-plus";

const KATEX_CSS = /[\\/]katex[\\/]dist[\\/]katex(?:\.min)?\.css$/u;
const FALLBACK_SOURCES = /,url\([^)]*\.(?:woff|ttf)\) format\("(?:woff|truetype)"\)/gu;

/** Every browser the client supports reads woff2, so KaTeX's woff and ttf copies only add files. */
export function katexWoff2OnlyCss(css: string): string {
  return css.replace(FALLBACK_SOURCES, "");
}

export function katexFontsPlugin(): Plugin {
  return {
    name: "nabla-engine:katex-woff2-only",
    apply: "build",
    enforce: "pre",
    transform(code, id) {
      if (!KATEX_CSS.test(id.split("?", 1)[0] ?? id)) return null;
      const next = katexWoff2OnlyCss(code);
      if (next === code)
        this.error(`${id} no longer lists woff and ttf fallbacks this plugin drops.`);
      return { code: next, map: null };
    },
  };
}

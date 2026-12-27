// @effect-diagnostics nodeBuiltinImport:off - Reads the installed Shiki grammars and runs the generated loader from disk.
import * as NodeFS from "node:fs";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import * as NodeURL from "node:url";

import { expect, it, vi } from "vite-plus/test";

import { katexWoff2OnlyCss } from "./web-katex-fonts.ts";
import { assertAcyclic, readShikiGrammars, renderShikiLangsModule } from "./web-shiki-langs.ts";

const repoRoot = NodeURL.fileURLToPath(new URL("../..", import.meta.url));
// pnpm installs a package's dependencies beside it.
const diffs = NodeFS.realpathSync(
  NodePath.join(repoRoot, "apps", "web", "node_modules", "@pierre", "diffs"),
);
const shiki = NodeFS.realpathSync(NodePath.join(diffs, "..", "..", "shiki"));
const langs = NodeFS.realpathSync(NodePath.join(shiki, "..", "@shikijs", "langs"));

it("loads every grammar, with its embedded grammars, as @shikijs/langs exports it", async () => {
  const { languages, grammars } = await readShikiGrammars(
    NodePath.join(shiki, "dist", "langs.mjs"),
    NodePath.join(langs, "dist"),
  );
  const root = NodeFS.mkdtempSync(NodePath.join(NodeOS.tmpdir(), "nabla-shiki-langs-"));
  try {
    NodeFS.mkdirSync(NodePath.join(root, "shiki"));
    for (const grammar of grammars) {
      NodeFS.writeFileSync(
        NodePath.join(root, grammar.fileName.replace("assets/", "")),
        grammar.source,
      );
    }
    const loader = NodePath.join(root, "loader.mjs");
    NodeFS.writeFileSync(loader, renderShikiLangsModule(languages, grammars));
    using _fetch = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (url) =>
        Response.json(JSON.parse(NodeFS.readFileSync(NodeURL.fileURLToPath(String(url)), "utf8"))),
      );
    const generated = (await import(NodeURL.pathToFileURL(loader).href)) as {
      readonly bundledLanguages: Record<string, () => Promise<{ readonly default: unknown }>>;
    };
    // cpp embeds four grammars; tsx and markdown reach many more through theirs.
    for (const [id, alias] of [
      ["cpp", "c++"],
      ["tsx", "tsx"],
      ["markdown", "md"],
    ] as const) {
      const expected = (
        (await import(NodeURL.pathToFileURL(NodePath.join(langs, "dist", `${id}.mjs`)).href)) as {
          default: unknown;
        }
      ).default;
      expect((await generated.bundledLanguages[alias]!()).default).toEqual(expected);
    }
    expect(new Set(grammars.map((grammar) => grammar.fileName)).size).toBe(grammars.length);
  } finally {
    NodeFS.rmSync(root, { recursive: true, force: true });
  }
});

it("refuses grammars that embed each other in a cycle", () => {
  const graph = (edges: Record<string, ReadonlyArray<string>>) =>
    new Map(Object.entries(edges).map(([id, embedded]) => [id, { id, embedded }]));
  expect(() =>
    assertAcyclic(graph({ html: ["css", "javascript"], css: [], javascript: [] })),
  ).not.toThrow();
  expect(() => assertAcyclic(graph({ a: ["b"], b: ["c"], c: ["a"] }))).toThrow("a -> b -> c -> a");
  expect(() => assertAcyclic(graph({ self: ["self"] }))).toThrow("self -> self");
});

it("keeps only KaTeX's woff2 sources", () => {
  const css = NodeFS.readFileSync(
    NodeFS.realpathSync(
      NodePath.join(repoRoot, "apps", "web", "node_modules", "katex", "dist", "katex.min.css"),
    ),
    "utf8",
  );
  const slim = katexWoff2OnlyCss(css);
  expect(slim).not.toMatch(/\.(?:woff|ttf)\)/u);
  expect(slim.match(/\.woff2\) format\("woff2"\)/gu)?.length).toBe(
    css.match(/@font-face/gu)?.length,
  );
});

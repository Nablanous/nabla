// @effect-diagnostics nodeBuiltinImport:off -- Vite plugins run before any Effect runtime.
import * as NodeCrypto from "node:crypto";
import * as NodeFSP from "node:fs/promises";
import * as NodePath from "node:path";
import * as NodeURL from "node:url";

import type { Plugin } from "vite-plus";

const LANGS_ID = "\0nabla-engine:shiki-langs";
const WASM_ID = "\0nabla-engine:shiki-wasm";
const GRAMMAR_DIR = "assets/shiki";

interface Grammar {
  readonly id: string;
  readonly fileName: string;
  readonly source: string;
  readonly embedded: ReadonlyArray<string>;
}

interface LanguageInfo {
  readonly id: string;
  readonly name: string;
  readonly aliases?: ReadonlyArray<string>;
}

const IMPORT_PATTERN = /^import (\w+) from '\.\/([\w.+-]+)\.mjs'$/gmu;
const LANG_PATTERN = /^const lang = Object\.freeze\(JSON\.parse\(("(?:[^"\\]|\\.)*")\)\)$/mu;
const DEFAULT_PATTERN = /^export default \[\n([\s\S]*?)\n\]$/mu;

/** One @shikijs/langs module: its own grammar as JSON and the modules it spreads before it. */
function parseShikiLangModule(id: string, text: string): Omit<Grammar, "fileName"> {
  const imports = new Map([...text.matchAll(IMPORT_PATTERN)].map((match) => [match[1], match[2]]));
  const lang = LANG_PATTERN.exec(text)?.[1];
  const body = DEFAULT_PATTERN.exec(text)?.[1];
  if (lang === undefined || body === undefined) {
    throw new Error(`@shikijs/langs/${id} is not the module shape the grammar loader reads.`);
  }
  const items = body.split(",\n").map((item) => item.trim());
  if (items.at(-1) !== "lang") {
    throw new Error(`@shikijs/langs/${id} does not end its export with its own grammar.`);
  }
  const embedded = items.slice(0, -1).map((item) => {
    const module = item.startsWith("...") ? imports.get(item.slice(3)) : undefined;
    if (module === undefined) throw new Error(`@shikijs/langs/${id} spreads unknown ${item}.`);
    return module;
  });
  // The literal is the JSON text, quoted once more for JavaScript.
  const source = JSON.stringify(JSON.parse(JSON.parse(lang) as string));
  return { id, source, embedded };
}

/** The loader both graphs import for `shiki/langs`; each grammar is fetched once and cached. */
export function renderShikiLangsModule(
  languages: ReadonlyArray<LanguageInfo>,
  grammars: ReadonlyArray<Grammar>,
): string {
  const table = Object.fromEntries(
    grammars.map((grammar) => [
      grammar.id,
      [grammar.fileName.slice(GRAMMAR_DIR.length + 1), grammar.embedded],
    ]),
  );
  const info = languages.map(({ id, name, aliases }) => ({
    id,
    name,
    ...(aliases?.length ? { aliases } : {}),
  }));
  return `const grammars = ${JSON.stringify(table)};
// Chunks and grammars share the assets folder. Vite resolves a literal new URL(…, import.meta.url)
// at build time, which this runtime path must not be.
const here = import.meta.url;
const base = new URL("shiki/", here);
const loaded = new Map();
const load = (id) => {
  let grammar = loaded.get(id);
  if (grammar === undefined) {
    const [file, embedded] = grammars[id];
    grammar = Promise.all([
      fetch(new URL(file, base)).then((response) => {
        if (!response.ok) throw new Error("Shiki grammar " + id + " is unavailable.");
        return response.json();
      }),
      ...embedded.map(load),
    ]).then(([lang, ...dependencies]) => [...dependencies.flat(), Object.freeze(lang)]);
    grammar.catch(() => loaded.delete(id));
    loaded.set(id, grammar);
  }
  return grammar;
};
const loader = (id) => () => load(id).then((grammar) => ({ default: grammar }));
export const bundledLanguagesInfo = ${JSON.stringify(info)}.map((entry) => ({ ...entry, import: loader(entry.id) }));
export const bundledLanguagesBase = Object.fromEntries(bundledLanguagesInfo.map((entry) => [entry.id, entry.import]));
export const bundledLanguagesAlias = Object.fromEntries(bundledLanguagesInfo.flatMap((entry) => (entry.aliases ?? []).map((alias) => [alias, entry.import])));
export const bundledLanguages = { ...bundledLanguagesBase, ...bundledLanguagesAlias };
`;
}

/**
 * The loader resolves a grammar's embedded grammars before caching it, so a cycle would recurse
 * without end in the browser; @shikijs/langs has none, and a release that adds one fails the build.
 */
export function assertAcyclic(
  grammars: ReadonlyMap<string, Pick<Grammar, "id" | "embedded">>,
): void {
  const done = new Set<string>();
  const visit = (id: string, path: ReadonlyArray<string>): void => {
    if (done.has(id)) return;
    if (path.includes(id)) {
      throw new Error(`Shiki grammars embed each other in a cycle: ${[...path, id].join(" -> ")}`);
    }
    for (const embedded of grammars.get(id)?.embedded ?? []) visit(embedded, [...path, id]);
    done.add(id);
  };
  for (const id of grammars.keys()) visit(id, []);
}

export async function readShikiGrammars(langsModule: string, langsDir: string) {
  const { bundledLanguagesInfo } = (await import(NodeURL.pathToFileURL(langsModule).href)) as {
    readonly bundledLanguagesInfo: ReadonlyArray<LanguageInfo>;
  };
  const grammars = new Map<string, Grammar>();
  const visit = async (id: string): Promise<void> => {
    if (grammars.has(id)) return;
    const parsed = parseShikiLangModule(
      id,
      await NodeFSP.readFile(NodePath.join(langsDir, `${id}.mjs`), "utf8"),
    );
    const hash = NodeCrypto.createHash("sha256").update(parsed.source).digest("hex").slice(0, 8);
    grammars.set(id, { ...parsed, fileName: `${GRAMMAR_DIR}/${id}-${hash}.json` });
    for (const embedded of parsed.embedded) await visit(embedded);
  };
  for (const { id } of bundledLanguagesInfo) await visit(id);
  assertAcyclic(grammars);
  const sorted = [...grammars.values()].sort((left, right) => (left.id < right.id ? -1 : 1));
  return { languages: bundledLanguagesInfo, grammars: sorted };
}

/**
 * Highlights does the app's highlighting, so Shiki's Oniguruma WASM never loads, and its
 * grammars are reached only through `shiki/langs`. The main and worker graphs each bundled every
 * grammar as a chunk; this emits each once as JSON (named by content) behind one loader.
 */
export function shikiLangsPlugins(): { readonly main: Plugin; readonly worker: Plugin } {
  // Worker bundles build while the main build transforms, so the main build emits for both.
  let grammars: ReturnType<typeof readShikiGrammars> | undefined;
  const plugin = (emit: boolean): Plugin => ({
    name: "nabla-engine:shiki-langs",
    apply: "build",
    enforce: "pre",
    async resolveId(source, importer) {
      if (source === "shiki/wasm") return WASM_ID;
      if (source !== "shiki/langs") return null;
      if (grammars === undefined) {
        const langsModule = (await this.resolve(source, importer, { skipSelf: true }))?.id;
        const sample = langsModule && (await this.resolve("@shikijs/langs/c", langsModule))?.id;
        if (!langsModule || !sample) throw new Error("shiki/langs or @shikijs/langs is missing.");
        grammars = readShikiGrammars(langsModule, NodePath.dirname(sample));
      }
      return LANGS_ID;
    },
    async load(id) {
      if (id === WASM_ID) {
        return `export default () => { throw new Error("Shiki's Oniguruma WASM is not bundled; the app highlights with Highlights."); };`;
      }
      if (id !== LANGS_ID || grammars === undefined) return null;
      const { languages, grammars: all } = await grammars;
      return renderShikiLangsModule(languages, all);
    },
    async generateBundle() {
      if (!emit || grammars === undefined) return;
      for (const grammar of (await grammars).grammars) {
        this.emitFile({ type: "asset", fileName: grammar.fileName, source: grammar.source });
      }
    },
  });
  return { main: plugin(true), worker: plugin(false) };
}

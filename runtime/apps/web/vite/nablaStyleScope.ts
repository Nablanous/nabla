// Keeps the runtime's document rules off Nabla's page (D685 Milestone 3), on its CSS only: document
// selectors keep only custom properties, every-element rules reach only the runtime's views and
// portals, `::highlight()` rules apply only while painted, and its Tailwind theme sits in a
// `theme.runtime` sub-layer, so Nabla's theme value wins where both define a key.

/** The runtime's views in Nabla's page and the portals they open, without Nabla's own views placed in them. */
const RUNTIME_VIEWS =
  ":where([data-nabla-runtime], [data-nabla-runtime] *, [data-base-ui-portal], [data-base-ui-portal] *):not(:where([data-nabla-view], [data-nabla-view] *))";

interface StyleNode {
  readonly type: string;
  readonly prop?: string;
  remove(): void;
}
interface StyleRule {
  selectors: string[];
  readonly nodes: ReadonlyArray<StyleNode>;
  cloneBefore(overrides: { selectors: string[] }): StyleRule;
  remove(): void;
}
interface StyleAtRule {
  readonly name: string;
  readonly params: string;
  readonly nodes: ReadonlyArray<unknown> | undefined;
  removeAll(): void;
  append(...nodes: ReadonlyArray<unknown>): void;
}
interface StyleRoot {
  readonly source?: { readonly input?: { readonly file?: string } };
  walkRules(visit: (rule: StyleRule) => void): void;
  walkAtRules(name: string, visit: (atRule: StyleAtRule) => void): void;
}
interface StyleHelpers {
  readonly AtRule: new (defaults: { name: string; params: string }) => StyleAtRule;
}

// An escape, a string or one other character: the brackets in the first two open and close nothing.
const SELECTOR_TOKEN = /\\(?:[\da-f]{1,6}\s?|[^])|"(?:\\[^]|[^"\\])*"|'(?:\\[^]|[^'\\])*'|[^]/gi;

/** Splits a selector into its compounds at top-level combinators, keeping brackets and strings whole. */
function selectorCompounds(selector: string): string[] {
  const compounds: string[] = [];
  let depth = 0;
  let current = "";
  for (const [token] of selector.trim().matchAll(SELECTOR_TOKEN)) {
    if (token === "(" || token === "[") depth += 1;
    else if (token === ")" || token === "]") depth -= 1;
    if (depth === 0 && (token === " " || token === ">" || token === "+" || token === "~")) {
      if (current.trim()) compounds.push(current.trim());
      current = "";
      continue;
    }
    current += token;
  }
  if (current.trim()) compounds.push(current.trim());
  return compounds;
}

function withoutArguments(compound: string): string {
  let depth = 0;
  let out = "";
  for (const [token] of compound.matchAll(SELECTOR_TOKEN)) {
    if (token === "(") depth += 1;
    if (depth === 0) out += token;
    if (token === ")") depth -= 1;
  }
  return out;
}

const DOCUMENT_SUBJECT = /^(?:html|body|:root|:host|#root)(?![\w-])/;
// Only a universal selector, pseudo-classes and pseudo-elements: no type, class, id or attribute.
const EVERY_ELEMENT = /^\*?(?:::?[\w-]+)*$/;

export type SelectorReach = "document" | "every-element" | "elements";

function selectorReach(selector: string): SelectorReach {
  if (selector.includes("&")) return "elements";
  const compounds = selectorCompounds(selector);
  const subject = compounds.at(-1) ?? "";
  if (DOCUMENT_SUBJECT.test(subject)) return "document";
  const bare = withoutArguments(subject);
  return compounds.length === 1 && bare.length > 0 && EVERY_ELEMENT.test(bare)
    ? "every-element"
    : "elements";
}

const HIGHLIGHT = /::highlight\(([\w-]+)\)/;
const PSEUDO_ELEMENT = /^:(?::|(?:before|after|first-line|first-letter)(?![\w-]))/i;

/** Where a compound's pseudo-element starts, its arguments aside; the compound's length without one. */
function pseudoElementStart(compound: string): number {
  let depth = 0;
  for (const { 0: token, index } of compound.matchAll(SELECTOR_TOKEN)) {
    if (token === "(") depth += 1;
    else if (token === ")") depth -= 1;
    else if (depth === 0 && PSEUDO_ELEMENT.test(compound.slice(index))) return index;
  }
  return compound.length;
}

/**
 * `:is(.parent > *)` as `.parent > *`, the same rule: a browser skips a rule by the classes above an
 * element without testing it, and does not look for them inside the brackets. `:where()` keeps its
 * zero specificity on both sides. Any other compound is returned as it is.
 */
function withoutBrackets(compound: string): string {
  const opening = /^:(is|where)\(/.exec(compound);
  if (!opening) return compound;
  let depth = 1;
  let subject = 0;
  for (const { 0: token, index } of compound.slice(opening[0].length).matchAll(SELECTOR_TOKEN)) {
    const at = opening[0].length + index;
    if (token === "(" || token === "[") depth += 1;
    else if (token === ")" || token === "]") depth -= 1;
    else if (depth === 1 && token === ",") return compound;
    else if (depth === 1 && /^[\s>+~]$/.test(token)) subject = at + 1;
    if (depth > 0) continue;
    if (subject === 0) return compound;
    const above = compound.slice(opening[0].length, subject);
    const element = compound.slice(subject, at).replace(/^\*/, "");
    const rest = compound.slice(at + 1);
    if (opening[1] === "is") return above + element + rest;
    const [, parent = "", combinator = ""] = /^([^]*?)([\s>+~]+)$/.exec(above) ?? [];
    return `:where(${parent})${combinator}${element && `:where(${element})`}${rest}`;
  }
  return compound;
}

/**
 * `*`, `::before` or `:is(.parent > *)::after`, limited to the runtime's views. A browser tests a
 * compound from left to right, for every element of the page: the rule's own condition comes first
 * because it fails on the parent's class, while the views' condition walks up to the page's root.
 */
function scopeToRuntimeViews(selector: string): string {
  const highlight = HIGHLIGHT.exec(selector)?.[1];
  // Its ranges are the runtime's own, so the name is the whole condition (`paintedHighlights.ts`).
  if (highlight) return `:root[data-nabla-painted~="${highlight}"] ${selector.trim()}`;
  const compound = selector.trim().replace(/^\*/, "");
  const end = pseudoElementStart(compound);
  return withoutBrackets(compound.slice(0, end)) + RUNTIME_VIEWS + compound.slice(end);
}

function keepCustomProperties(rule: StyleRule): void {
  for (const node of rule.nodes.slice()) {
    if (node.type === "decl" && !node.prop?.startsWith("--")) node.remove();
  }
  if (rule.nodes.length === 0) rule.remove();
}

function isRuntimeStylesheet(file: string | undefined): boolean {
  return (file ?? "").replaceAll("\\", "/").includes("/runtime/apps/web/src/");
}

export function runtimeStyleScope() {
  return {
    postcssPlugin: "nabla-runtime-style-scope",
    Once(root: StyleRoot, { AtRule }: StyleHelpers) {
      if (!isRuntimeStylesheet(root.source?.input?.file)) return;
      root.walkAtRules("layer", (layer) => {
        if (layer.params !== "theme" || !layer.nodes?.length) return;
        const runtime = new AtRule({ name: "layer", params: "runtime" });
        runtime.append(...layer.nodes);
        layer.removeAll();
        layer.append(runtime);
      });
      root.walkRules((rule) => {
        const reach = rule.selectors.map(selectorReach);
        if (reach.every((r) => r === "elements")) return;
        const documentSelectors = rule.selectors.filter((_, index) => reach[index] === "document");
        if (documentSelectors.length === rule.selectors.length) {
          keepCustomProperties(rule);
          return;
        }
        if (documentSelectors.length > 0) {
          keepCustomProperties(rule.cloneBefore({ selectors: documentSelectors }));
        }
        rule.selectors = rule.selectors.flatMap((selector, index) =>
          reach[index] === "document"
            ? []
            : reach[index] === "every-element"
              ? [scopeToRuntimeViews(selector)]
              : [selector],
        );
      });
    },
  };
}

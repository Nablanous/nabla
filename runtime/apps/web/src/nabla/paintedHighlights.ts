/** On `<html>`, while `CSS.highlights` holds any: their names, which the page's `::highlight()` rules ask for. */
export const PAINTED_HIGHLIGHTS_ATTRIBUTE = "data-nabla-painted";

const CHANGES = ["set", "delete", "clear"] as const;
let listed = false;

/**
 * Keeps the names of the registered highlights on `<html>`. A `::highlight()` rule gives every element
 * it matches a style of its own whether or not a range is painted, which was two thirds of the style
 * work of opening a chat, so the build (`vite/nablaStyleScope.ts`) and `nablaLook.css` match those
 * rules only while their name is listed here.
 */
export function listPaintedHighlights(): void {
  const registry = globalThis.CSS?.highlights;
  const root = globalThis.document?.documentElement;
  if (listed || !registry || !root) return;
  listed = true;
  const list = () => {
    const names = [...registry.keys()].join(" ");
    if (!names) root.removeAttribute(PAINTED_HIGHLIGHTS_ATTRIBUTE);
    else if (root.getAttribute(PAINTED_HIGHLIGHTS_ATTRIBUTE) !== names) {
      root.setAttribute(PAINTED_HIGHLIGHTS_ATTRIBUTE, names);
    }
  };
  for (const change of CHANGES) {
    const native = registry[change];
    Object.defineProperty(registry, change, {
      configurable: true,
      value: (...args: ReadonlyArray<unknown>) => {
        const result: unknown = Reflect.apply(native, registry, args);
        list();
        return result;
      },
    });
  }
  list();
}

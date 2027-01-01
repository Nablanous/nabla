// @effect-diagnostics nodeBuiltinImport:off -- Vite plugins run in Node at build time.
import * as NodeFS from "node:fs";
import * as NodeModule from "node:module";
import * as NodePath from "node:path";
import type { Plugin } from "vite-plus";

const LUCIDE_BARREL_IMPORT = /import\s*(?!type\b)\{([^}]+)\}\s*from\s*["']lucide-react["']\s*;?/gu;
const LUCIDE_EXPORT_LINE = /^export\s+\{([^}]+)\}\s+from\s+["'](\.\/icons\/[^"']+\.js)["'];?$/gmu;

function loadLucideIconPaths(webDir: string): ReadonlyMap<string, string> {
  const require = NodeModule.createRequire(NodePath.join(webDir, "package.json"));
  const pkgPath = require.resolve("lucide-react/package.json");
  const pkg = JSON.parse(NodeFS.readFileSync(pkgPath, "utf8")) as { readonly module?: string };
  const esmEntry = NodePath.resolve(
    NodePath.dirname(pkgPath),
    pkg.module ?? "dist/esm/lucide-react.js",
  );
  const source = NodeFS.readFileSync(esmEntry, "utf8");
  const map = new Map<string, string>();
  for (const match of source.matchAll(LUCIDE_EXPORT_LINE)) {
    const specifiers = match[1];
    const relFile = match[2];
    if (!specifiers || !relFile) continue;
    const target = `lucide-react/dist/esm/${relFile.slice(2)}`;
    for (const part of specifiers.split(",")) {
      const alias = part.match(/\bdefault\s+as\s+([A-Za-z0-9_$]+)/u)?.[1];
      if (alias) map.set(alias, target);
    }
  }
  return map;
}

/**
 * Rewrites static named `import { ... } from "lucide-react"` into direct per-icon ESM imports so
 * the lazy `lucideIconByName.ts` (`import * as Lucide from "lucide-react"`) cannot pull all ~1,900
 * icons into the initial Chat bundle.
 */
export function lucideDirectImportsPlugin(webDir: string): Plugin {
  let iconMap: ReadonlyMap<string, string> | null = null;
  return {
    name: "nabla-lucide-direct-imports",
    apply: "build",
    enforce: "pre",
    transform(code, id) {
      const cleanId = id.split("?", 1)[0]?.replaceAll("\\", "/") ?? "";
      if (
        !code.includes("lucide-react") ||
        cleanId.includes("/node_modules/") ||
        cleanId.endsWith("/lib/lucideIconByName.ts")
      ) {
        return null;
      }
      iconMap ??= loadLucideIconPaths(webDir);
      let changed = false;
      const rewritten = code.replace(LUCIDE_BARREL_IMPORT, (full, body: string) => {
        const direct: Array<string> = [];
        const remaining: Array<string> = [];
        for (const raw of body.split(",")) {
          const item = raw.trim();
          if (!item) continue;
          if (/^type\s+/u.test(item)) {
            remaining.push(item);
            continue;
          }
          const parts = item.match(/^([A-Za-z0-9_$]+)(?:\s+as\s+([A-Za-z0-9_$]+))?$/u);
          const imported = parts?.[1];
          const local = parts?.[2] ?? imported;
          const target = imported ? iconMap!.get(imported) : undefined;
          if (target && local) {
            direct.push(`import ${local} from "${target}";`);
          } else {
            remaining.push(item);
          }
        }
        if (direct.length === 0) return full;
        changed = true;
        if (remaining.length > 0) {
          direct.push(`import { ${remaining.join(", ")} } from "lucide-react";`);
        }
        return direct.join("\n");
      });
      return changed ? { code: rewritten, map: null } : null;
    },
  };
}

// @effect-diagnostics nodeBuiltinImport:off -- Vite configs run before any Effect runtime.
import * as NodeFS from "node:fs";
import * as NodeModule from "node:module";
import * as NodePath from "node:path";

import type { Plugin } from "vite-plus";

import pkg from "../package.json" with { type: "json" };
import { generateThirdPartyLicenseManifest } from "../../../scripts/lib/third-party-licenses.ts";
import { hasTrigger } from "../../../scripts/nabla/rebrand/trigger.ts";
import { shikiLangsPlugins } from "../../../scripts/nabla/web-shiki-langs.ts";
import { lucideDirectImportsPlugin } from "./nablaLucideIcons.ts";
import { runtimeStyleScope } from "./nablaStyleScope.ts";
import { CORE_BRAND_ICONS, NATIVE_SWAPS } from "./nablaSwaps.ts";

const posix = (path: string) => path.split(NodePath.sep).join("/");

/**
 * The pieces Nabla's frontend adds to its own Vite config to build this app's sources into its
 * bundle (D685 Milestone 3). The frontend keeps its own Vite, React and Tailwind plugin instances.
 */
export function nablaRuntimeBuild({ repoRoot }: { readonly repoRoot: string }) {
  // Vite names modules by their real path, so the compiler's filename filter takes it too.
  const runtime = NodeFS.realpathSync.native(NodePath.join(repoRoot, "runtime"));
  const web = NodePath.join(runtime, "apps", "web");
  const packages = NodePath.join(runtime, "packages");
  const dependencies = NodePath.join(runtime, "node_modules");
  const shikiLangs = shikiLangsPlugins();
  // Output names, which the rebrand check reads in the staged bundle: hex hashes never spell
  // upstream's name, and a chunk named after a module that does (one of pele's) is named by its
  // hash. Workers name theirs the same way, so a chunk both builds emit stays one file.
  const output = {
    hashCharacters: "hex" as const,
    chunkFileNames: (chunk: { readonly name: string }) =>
      hasTrigger(chunk.name) ? "assets/chunk-[hash].js" : "assets/[name]-[hash].js",
  };
  return {
    plugins: [
      nativeModuleSwapPlugin(web),
      nativeIconsSplitPlugin(web),
      lucideDirectImportsPlugin(web),
      shikiLangs.main,
      ...routerPlugins(web),
      runtimeLicensesPlugin(runtime, web),
    ],
    // For the frontend's `build.rolldownOptions.output`.
    output,
    worker: {
      format: "es" as const,
      plugins: () => [shikiLangs.worker],
      rolldownOptions: { output },
    },
    // For the frontend's one React plugin: React Compiler for runtime sources, as this app's own build does.
    reactCompiler: { sources: [`${posix(web)}/`, `${posix(packages)}/`] },
    // For the frontend's PostCSS: the runtime's document rules reach only its views in Nabla's page.
    postcss: [runtimeStyleScope()],
    resolve: {
      alias: [
        {
          find: /^@nabla-engine\/web\/native$/u,
          replacement: NodePath.join(web, "src", "nabla", "native.tsx"),
        },
      ],
      // One React: runtime sources resolve the React family from the frontend's root.
      dedupe: ["react", "react-dom"],
      tsconfigPaths: true,
    },
    // A native embed shares the shell's origin and has no frame, relay, hosted channel or updater:
    // what a release build of this app bakes when the environment sets none of them.
    define: {
      "import.meta.env.VITE_NABLA_NATIVE": '"true"',
      "import.meta.env.VITE_WS_URL": '""',
      "import.meta.env.VITE_HTTP_URL": '""',
      "import.meta.env.VITE_NABLAENGINE_RELAY_URL": '""',
      "import.meta.env.VITE_CLERK_PUBLISHABLE_KEY": '""',
      "import.meta.env.VITE_CLERK_JWT_TEMPLATE": '""',
      "import.meta.env.VITE_CLERK_CLI_OAUTH_CLIENT_ID": '""',
      "import.meta.env.VITE_RELAY_OTLP_TRACES_URL": '""',
      "import.meta.env.VITE_RELAY_OTLP_TRACES_DATASET": '""',
      "import.meta.env.VITE_RELAY_OTLP_TRACES_TOKEN": '""',
      "import.meta.env.VITE_HOSTED_APP_URL": '""',
      "import.meta.env.VITE_HOSTED_APP_CHANNEL": '""',
      "import.meta.env.NABLAENGINE_DESKTOP_UPDATE_REPOSITORY": '""',
      "import.meta.env.NABLAENGINE_FEATURE_SECRETS": '""',
      "import.meta.env.VITE_RELEASE_CHANNEL": '""',
      "import.meta.env.APP_VERSION": JSON.stringify(pkg.version),
      "import.meta.env.VITE_NABLA_DEV_SHELL_ORIGINS": '""',
    },
    // The dev server serves these beside the frontend's own folders, never the checkout root.
    fsAllow: [
      web,
      packages,
      NodePath.join(runtime, "assets"),
      ...(NodeFS.existsSync(dependencies) ? [NodeFS.realpathSync.native(dependencies)] : []),
    ],
  };
}

/**
 * Gives an importer the light replacement of a heavy module (`nablaSwaps.ts`), so the upstream file
 * stays untouched and its body loads when it is first used (D927).
 */
function nativeModuleSwapPlugin(web: string): Plugin {
  const src = (path: string) => NodePath.join(web, "src", ...path.split("/"));
  const norm = (file: string) => posix(file.split("?", 1)[0] ?? "").toLowerCase();
  const ours = `${norm(src("nabla"))}/`;
  const swaps = NATIVE_SWAPS.map((swap) => ({
    // Read before resolving: most imports name none of these modules.
    name: NodePath.parse(swap.original).name,
    original: norm(src(swap.original)),
    replacement: src(swap.replacement),
    onlyIn: swap.onlyIn && new Set(swap.onlyIn.map((file) => norm(src(file)))),
    inNablaToo: swap.inNablaToo === true,
  }));
  return {
    name: "nabla-native-module-swap",
    enforce: "pre",
    async resolveId(source, importer, options) {
      if (!importer) return null;
      const from = norm(importer);
      const named = swaps.filter(
        (swap) =>
          source.includes(swap.name) &&
          (swap.onlyIn === undefined || swap.onlyIn.has(from)) &&
          (swap.inNablaToo ? from !== norm(swap.replacement) : !from.startsWith(ours)),
      );
      if (named.length === 0) return null;
      const resolved = await this.resolve(source, importer, { ...options, skipSelf: true });
      if (!resolved) return null;
      const id = norm(resolved.id);
      return named.find((swap) => swap.original === id)?.replacement ?? null;
    },
  };
}

const NAMED_ICON_IMPORT_RE = /import\s*(?!type\b)\{([^}]+)\}\s*from\s*["']([^"']+)["']\s*;?/gu;

/**
 * Rewrites startup imports of core brand icons from `components/Icons.tsx` to `nabla/coreIcons.tsx`
 * so the other brand SVGs and inline base64 artwork stay out of startup Chat JS without editing
 * `Icons.tsx` or its callers (D927).
 */
function nativeIconsSplitPlugin(web: string): Plugin {
  const webSrc = posix(NodePath.join(web, "src"));
  const webSrcLower = `${webSrc.toLowerCase()}/`;
  const nablaPrefix = `${webSrcLower}nabla/`;
  const iconsTarget = `${webSrcLower}components/icons`;
  const coreIconsFile = `${webSrc}/nabla/coreIcons.tsx`;

  return {
    name: "nabla-native-icons-split",
    apply: "build",
    enforce: "pre",
    transform(code, id) {
      const cleanId = posix(id.split("?", 1)[0] ?? "");
      const cleanLower = cleanId.toLowerCase();
      if (
        !cleanLower.startsWith(webSrcLower) ||
        cleanLower.startsWith(nablaPrefix) ||
        cleanLower === `${iconsTarget}.tsx` ||
        !code.includes("Icons")
      ) {
        return null;
      }
      let changed = false;
      const rewritten = code.replace(
        NAMED_ICON_IMPORT_RE,
        (full, body: string, specifier: string) => {
          if (!specifier.endsWith("Icons") && !specifier.endsWith("Icons.tsx")) return full;
          let resolved: string | null = null;
          if (specifier.startsWith("~/")) {
            resolved = posix(NodePath.join(webSrc, specifier.slice(2))).replace(/\.tsx?$/u, "");
          } else if (specifier.startsWith("./") || specifier.startsWith("../")) {
            resolved = posix(NodePath.resolve(NodePath.dirname(cleanId), specifier)).replace(
              /\.tsx?$/u,
              "",
            );
          }
          if (!resolved || resolved.toLowerCase() !== iconsTarget) return full;
          const moved: Array<string> = [];
          const kept: Array<string> = [];
          for (const raw of body.split(",")) {
            const item = raw.trim();
            if (!item) continue;
            if (/^type\s+/u.test(item)) {
              kept.push(item);
              continue;
            }
            const imported = item.match(/^([A-Za-z0-9_$]+)/u)?.[1];
            if (imported && CORE_BRAND_ICONS.includes(imported)) moved.push(item);
            else kept.push(item);
          }
          if (moved.length === 0) return full;
          changed = true;
          const lines = [`import { ${moved.join(", ")} } from "${coreIconsFile}";`];
          if (kept.length > 0) lines.push(`import { ${kept.join(", ")} } from "${specifier}";`);
          return lines.join("\n");
        },
      );
      return changed ? { code: rewritten, map: null } : null;
    },
  };
}

const LICENSES_FILE = "third-party-licenses.json";

/**
 * This app's notice list beside the bundle's assets, for its Open-source licenses page: the web's
 * production closure and every runtime module the bundle inlines. Modules from outside `runtime`
 * are the frontend's own packages, which Nabla's notices cover from the frontend's lockfile.
 */
function runtimeLicensesPlugin(runtime: string, web: string): Plugin {
  const prefix = `${posix(runtime).toLowerCase()}/`;
  const manifest = (bundledModuleIds?: ReadonlyArray<string>) =>
    generateThirdPartyLicenseManifest({
      configFile: NodePath.join(runtime, "third-party-licenses.config.json"),
      packageManifests: [{ bundle: "web", path: NodePath.join(web, "package.json") }],
      ...(bundledModuleIds ? { bundledModuleIds, bundleName: "web" } : {}),
    });
  return {
    name: "nabla-runtime-licenses",
    configureServer(server) {
      server.middlewares.use((request, response, next) => {
        if (request.url?.split("?", 1)[0] !== `/${LICENSES_FILE}`) return next();
        manifest().then((list) => {
          response.statusCode = 200;
          response.setHeader("Content-Type", "application/json; charset=utf-8");
          response.setHeader("Cache-Control", "no-store");
          response.end(`${JSON.stringify(list)}\n`);
        }, next);
      });
    },
    async generateBundle(_options, bundle) {
      const ids = new Set<string>();
      for (const output of Object.values(bundle)) {
        if (output.type !== "chunk") continue;
        for (const id of Object.keys(output.modules)) {
          if (id.replaceAll("\\", "/").toLowerCase().startsWith(prefix)) ids.add(id);
        }
      }
      const list = await manifest([...ids]);
      this.emitFile({
        type: "asset",
        fileName: LICENSES_FILE,
        source: `${JSON.stringify(list)}\n`,
      });
    },
  };
}

// Absolute paths keep the generator off the frontend's `src/routes` and its temp files inside this
// app's ignored `.tanstack`; it rewrites `routeTree.gen.ts` only when the tree changes.
function routerPlugins(web: string) {
  if (!NodeFS.existsSync(NodePath.join(web, "node_modules", "@tanstack", "router-plugin")))
    return [];
  const { tanstackRouter } = NodeModule.createRequire(NodePath.join(web, "package.json"))(
    "@tanstack/router-plugin/vite",
  ) as typeof import("@tanstack/router-plugin/vite");
  return [
    tanstackRouter({
      target: "react",
      autoCodeSplitting: true,
      routesDirectory: NodePath.join(web, "src", "routes"),
      generatedRouteTree: NodePath.join(web, "src", "routeTree.gen.ts"),
      tmpDir: NodePath.join(web, ".tanstack", "tmp"),
    }),
  ];
}

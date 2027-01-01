// @effect-diagnostics nodeBuiltinImport:off -- reads the app's own sources.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

import { describe, expect, it } from "vite-plus/test";

const SRC = NodePath.resolve(import.meta.dirname, "..");
const read = (path: string) => NodeFS.readFileSync(NodePath.join(SRC, path), "utf8");

/** What a start function calls by name: `startX(`, `installX(`, `registerX(`, `subscribeX(`. */
const startsIn = (source: string) =>
  new Set(
    [...source.matchAll(/(?<![\w.])((?:start|install|register|subscribe)[A-Z]\w*)\(/gu)].map(
      ([, name]) => name!,
    ),
  );

/** The app's own page has these; inside Nabla's page Nabla owns what they look after. */
const PAGE_ONLY: Readonly<Record<string, string>> = {
  startProviderAuthDelivery: "the address",
  installDesktopPasteAsText: "the window",
  startDocumentTitle: "the title",
  startBrowserChromeThemeSync: "the chrome color",
  startEnvironmentThemeRepaint: "the theme",
  startDefaultThemeAdoption: "the theme",
  startElectronBrowserHost: "the app's own desktop window",
  startDesktopUpdateLaunchNotice: "the app's own updates",
};

/** The same service under the name of our lighter start of it. */
const OURS: Readonly<Record<string, string>> = { startClientAppearance: "startNativeAppearance" };

describe("the services of the native start", () => {
  const app = read("appInit.tsx");
  const body = app.slice(app.indexOf("export function startAppServices("));
  const upstream = startsIn(body);
  upstream.delete("startAppServices");
  const native = startsIn(read("nabla/nativeAppInit.ts") + read("nabla/deferredAppServices.ts"));

  it("starts each service of the app's own start, or names why Nabla's page needs none", () => {
    expect(upstream.size).toBeGreaterThan(20);
    const missing = [...upstream].filter(
      (name) => !native.has(OURS[name] ?? name) && PAGE_ONLY[name] === undefined,
    );
    expect(missing).toEqual([]);
  });

  it("keeps no reason for a service that is gone or started after all", () => {
    for (const name of Object.keys(PAGE_ONLY)) {
      expect(upstream.has(name), name).toBe(true);
      expect(native.has(name), name).toBe(false);
    }
  });
});

describe("the app's words", () => {
  it("come through nabla/lazyGt, since gt-react's hooks throw before it is set up", () => {
    const files = NodeFS.globSync("**/*.{ts,tsx}", { cwd: SRC }).filter(
      (file) => !file.includes(".test."),
    );
    expect(files.length).toBeGreaterThan(1_000);
    const direct = files
      .filter((file) => /from "gt-react"/u.test(read(file)))
      .map((file) => file.replaceAll("\\", "/"));
    expect(direct.toSorted()).toEqual(["i18n/initializeI18n.ts", "nabla/translatedApp.tsx"]);
  });
});

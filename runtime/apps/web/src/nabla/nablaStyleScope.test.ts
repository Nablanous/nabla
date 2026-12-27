// @effect-diagnostics nodeBuiltinImport:off - a plain test that scans the stylesheets once.
import * as NodeFS from "node:fs";

import { preprocessCSS, resolveConfig } from "vite";
import { expect, it } from "vite-plus/test";

import { runtimeStyleScope } from "../../vite/nablaStyleScope";

async function scopeForNablaPage(css: string): Promise<string> {
  const config = await resolveConfig(
    {
      configFile: false,
      logLevel: "silent",
      css: { postcss: { plugins: [runtimeStyleScope()] } },
    },
    "serve",
  );
  const { code } = await preprocessCSS(css, "/repo/runtime/apps/web/src/nabla/look.css", config);
  return code.replace(/\s+/g, " ").trim();
}

it("leaves a class whose name starts with an escaped digit alone", async () => {
  const rule = ".\\32 xl\\:after\\:flex::after { color: red; }";
  expect(await scopeForNablaPage(rule)).toBe(rule);
});

it.each([
  ["html, body { --gap: 1px; height: 100%; }", "html, body { --gap: 1px; }"],
  [
    ":root[data-look], :root[data-look] [data-app-sidebar] { --background: #fff; color: red; }",
    ":root[data-look] { --background: #fff; } :root[data-look] [data-app-sidebar] { --background: #fff; color: red; }",
  ],
])("on Nabla's page the document keeps only the custom properties of %s", async (css, scoped) => {
  expect(await scopeForNablaPage(css)).toBe(scoped);
});

const VIEWS =
  ":where([data-nabla-runtime], [data-nabla-runtime] *, [data-base-ui-portal], [data-base-ui-portal] *):not(:where([data-nabla-view], [data-nabla-view] *))";

it.each([
  ["*", VIEWS],
  ["::before", `${VIEWS}::before`],
  ["*:after", `${VIEWS}:after`],
  ["*:first-of-type", `:first-of-type${VIEWS}`],
  [":where(.list > :not(:last-child))", `:where(.list) > :where(:not(:last-child))${VIEWS}`],
  [":where(.list > *)", `:where(.list) > ${VIEWS}`],
  [":is(.\\*\\:x > *)::after", `.\\*\\:x > ${VIEWS}::after`],
  [":is(.\\*\\*\\:x *):hover", `.\\*\\*\\:x :hover${VIEWS}`],
  [
    ':is(.x:is([data-theme="dark"], [data-theme="dark"] *) > *):first-child',
    `.x:is([data-theme="dark"], [data-theme="dark"] *) > :first-child${VIEWS}`,
  ],
  [":is(.a > *, .b > *)::after", `:is(.a > *, .b > *)${VIEWS}::after`],
  [
    ':is([title="a::b"] > *)::-webkit-scrollbar:hover',
    `[title="a::b"] > ${VIEWS}::-webkit-scrollbar:hover`,
  ],
  ["*:BEFORE", `${VIEWS}:BEFORE`],
  [':is([title="(x"] > *)::after', `[title="(x"] > ${VIEWS}::after`],
  [':is([title=")::after("] > *)', `[title=")::after("] > ${VIEWS}`],
  [
    ':is(.\\*\\:after\\:content-\\[\\"\\(\\"\\] > *)::after',
    `.\\*\\:after\\:content-\\[\\"\\(\\"\\] > ${VIEWS}::after`,
  ],
  ["::highlight(found)", ':root[data-nabla-painted~="found"] ::highlight(found)'],
])(
  "an every-element rule %s tests its own condition before the runtime's views",
  async (selector, scoped) => {
    expect(await scopeForNablaPage(`${selector} { color: red; }`)).toBe(
      `${scoped} { color: red; }`,
    );
  },
);

it("no highlight rule reaches Nabla's page without asking for its own name", () => {
  const src = new URL("..", import.meta.url);
  const ungated = NodeFS.globSync("**/*.css", { cwd: src }).flatMap((file) =>
    [
      ...NodeFS.readFileSync(new URL(file.replaceAll("\\", "/"), src), "utf8").matchAll(
        /([^{}*/;]*)::highlight\(([\w-]+)\)/g,
      ),
    ].flatMap(([rule, before = "", name]) =>
      // A bare `::highlight()` rule gets its condition from the build.
      before.trim() === "" || before.includes(`[data-nabla-painted~="${name}"]`)
        ? []
        : [`${file}: ${rule.trim()}`],
    ),
  );
  expect(ungated).toEqual([]);
});

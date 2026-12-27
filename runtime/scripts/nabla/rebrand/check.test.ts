// @effect-diagnostics nodeBuiltinImport:off - a standalone codemod over the files of a git tree
// 강제 검사 시험. 재명명 전 트리에서는 검사가 실패하는 것이 정상이므로, 나머지 하나만 돌린다.
import * as NodeChildProcess from "node:child_process";
import * as NodeFS from "node:fs";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import * as NodeZlib from "node:zlib";

import { describe, expect, it } from "vite-plus/test";

import {
  checkBundle,
  checkDist,
  checkTree,
  checkTreeAsync,
  normalizedPeleChunkSha256,
} from "./check.ts";
import { loadData } from "./codemod.ts";

const ROOT = NodePath.resolve(import.meta.dirname, "../../..");
const renamed =
  (JSON.parse(NodeFS.readFileSync(NodePath.join(ROOT, "package.json"), "utf8")) as { name: string })
    .name === "@nabla-engine/monorepo";

function withTempLayer(
  files: Readonly<Record<string, string | Uint8Array>>,
  run: (layer: string) => void,
) {
  const dir = NodeFS.mkdtempSync(NodePath.join(NodeOS.tmpdir(), "nabla-rebrand-check-dist-"));
  try {
    for (const [rel, content] of Object.entries(files)) {
      const full = NodePath.join(dir, ...rel.split("/"));
      NodeFS.mkdirSync(NodePath.dirname(full), { recursive: true });
      NodeFS.writeFileSync(full, content, "utf8");
    }
    run(dir);
  } finally {
    NodeFS.rmSync(dir, { recursive: true, force: true });
  }
}

describe("rebrand check", () => {
  it.runIf(renamed)("passes on the renamed tree", async () => {
    const syncResult = checkTree(ROOT);
    const asyncResult = await checkTreeAsync(ROOT);
    expect(syncResult.failures).toEqual([]);
    expect(syncResult.ok).toBe(true);
    expect(asyncResult).toEqual(syncResult);
  });

  it.runIf(!renamed)("fails on the upstream-named tree, which the codemod has not run on", () => {
    const result = checkTree(ROOT);
    expect(result.ok).toBe(false);
    expect(result.failures.some((failure) => failure.startsWith("upstream form:"))).toBe(true);
  });

  it("reports identical failures from checkTree and checkTreeAsync on synthetic violations", async () => {
    const dir = NodeFS.mkdtempSync(NodePath.join(NodeOS.tmpdir(), "nabla-rebrand-check-tree-"));
    try {
      const write = (rel: string, content: string | Uint8Array) => {
        const full = NodePath.join(dir, ...rel.split("/"));
        NodeFS.mkdirSync(NodePath.dirname(full), { recursive: true });
        NodeFS.writeFileSync(full, content);
      };
      write("LICENSE", NodeFS.readFileSync(NodePath.join(ROOT, "LICENSE")));
      write("NOTICE", "T3 Code\npingdotgg/t3code\nnpx nabla-engine@latest\n");
      write("README.md", "Fork of pingdotgg/t3code.\n");
      write(".npmrc", "@nabla-engine:registry=https://registry.invalid/\n");
      write(
        "package.json",
        JSON.stringify(
          {
            name: "@nabla-engine/root",
            private: true,
            dependencies: { "@nabla-engine/shared": "^1.0.0" },
          },
          null,
          2,
        ) + "\n",
      );
      write(
        "apps/server/src/bad.ts",
        'import { a } from "effect-acp/client";\nexport const url = "https://registry.npmjs.org/@nabla-engine/server";\nexport const brand = "T3 Code";\n',
      );
      write(
        "apps/server/src/clean.ts",
        'import { b } from "@nabla-engine/effect-acp/client";\nexport const ok = b;\n',
      );
      write(
        "pnpm-lock.yaml",
        "lockfileVersion: '9.0'\n\npackages:\n  '@nabla-engine/server@1.0.0': {}\n",
      );
      const git = (args: ReadonlyArray<string>) =>
        NodeChildProcess.execFileSync("git", ["-C", dir, ...args], {
          encoding: "utf8",
          stdio: "pipe",
        });
      git(["init", "-q"]);
      git(["add", "."]);

      const data = loadData();
      const syncResult = checkTree(dir, data);
      const asyncResult = await checkTreeAsync(dir, data);
      expect(asyncResult).toEqual(syncResult);
      expect(syncResult.ok).toBe(false);
      expect(syncResult.failures).toEqual(
        expect.arrayContaining([
          "upstream form: apps/server/src/bad.ts would be rewritten",
          "package: package.json takes @nabla-engine/shared@^1.0.0, not workspace:*",
          "lockfile: an @nabla-engine package resolves outside the workspace",
          "public name: NOTICE:3 npx nabla-engine@latest",
          'public name: apps/server/src/bad.ts:2 export const url = "https://registry.npmjs.org/@nabla-engine/server";',
        ]),
      );
      expect(
        syncResult.failures.some((failure) => failure.includes("apps/server/src/clean.ts")),
      ).toBe(false);
    } finally {
      NodeFS.rmSync(dir, { recursive: true, force: true });
    }
  });
});

describe("checkDist", () => {
  it("exempts only the pinned chunk file whose own bytes match, never its .br sibling", () => {
    const assets = "server/apps/server/dist/client/assets";
    const file = "T3PCR2KE-Ab12Cd34.js";
    const pinned = "export const pele = 1;\n";
    // The digest the fixture's own bytes give, standing in for the real chunk's.
    const pinnedSha256 = normalizedPeleChunkSha256(pinned, file);
    withTempLayer({ [`${assets}/${file}`]: pinned }, (layer) => {
      expect(checkDist(layer, false, pinnedSha256).failures).toEqual([]);
    });
    withTempLayer(
      {
        [`${assets}/${file}`]: pinned,
        [`${assets}/${file}.br`]: NodeZlib.brotliCompressSync(
          Buffer.from("export const tampered = 1;\n"),
        ),
      },
      (layer) => {
        const result = checkDist(layer, false, pinnedSha256);
        expect(result.ok).toBe(false);
        // The tampered copy is not the verified file, and one name stored both ways is refused.
        expect(result.failures).toContain(`file name: ${assets}/${file}.br`);
        expect(result.failures).toContain(
          `file name: ${assets}/${file}.br (${assets}/${file} is stored too)`,
        );
        expect(result.failures).not.toContain(`file name: ${assets}/${file}`);
      },
    );
  });

  it("checks a baked layer's .br files as the files they decode to", () => {
    const br = (text: string) => NodeZlib.brotliCompressSync(Buffer.from(text));
    withTempLayer(
      {
        "server/apps/server/dist/client/assets/main-Ab_t3-9Q.js.br": br("export const ok = 1;\n"),
        "server/apps/server/dist/client/assets/app-Xy98Zw76.js.br": br(
          'export const name = "t3code-brand";\n',
        ),
        "server/apps/server/dist/client/assets/t3code-Ab12Cd34.js.br": br("export {};\n"),
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect([...new Set(result.failures)].sort()).toEqual([
          "file name: server/apps/server/dist/client/assets/t3code-Ab12Cd34.js.br",
          "server/apps/server/dist/client/assets/app-Xy98Zw76.js.br: t3code-brand",
        ]);
      },
    );
  });

  it("checks a built web bundle from its own root, by the same rules", () => {
    withTempLayer(
      {
        "index.html": "<!doctype html><title>Nabla</title>\n",
        "assets/main-Ab_t3-9Q.js": "export const ok = 1;\n",
        "assets/app-Xy98Zw76.js.br": NodeZlib.brotliCompressSync(
          Buffer.from('export const name = "t3code-brand";\n'),
        ),
        "assets/T3PCR2KE-Ab12Cd34.js": "export const pele = 1;\n",
      },
      (dir) => {
        const result = checkBundle(dir);
        // The pinned chunk is a layer's exception only: a bundle names its chunks by hash instead.
        expect([...new Set(result.failures)].sort()).toEqual([
          "assets/app-Xy98Zw76.js.br: t3code-brand",
          "file name: assets/T3PCR2KE-Ab12Cd34.js",
        ]);
      },
    );
  });

  it("lets the list of notices credit the upstream once, and nothing else name it", () => {
    const credit = {
      name: "T3 Code",
      sourceUrl: "https://github.com/pingdotgg/t3code",
      noticeText:
        "This software is a modified version of T3 Code (https://github.com/pingdotgg/t3code)",
    };
    const other = { name: "left-pad", sourceUrl: "https://example.com", noticeText: "MIT" };
    const failures = (entries: ReadonlyArray<object>, file = "third-party-licenses.json") => {
      let found: ReadonlyArray<string> = [];
      withTempLayer({ [file]: JSON.stringify({ schemaVersion: 1, entries }) }, (dir) => {
        found = [...new Set(checkBundle(dir).failures)];
      });
      return found;
    };
    expect(failures([other, credit])).toEqual([]);
    expect(failures([credit, credit]).length).toBeGreaterThan(0);
    expect(failures([credit, { ...other, noticeText: "t3code-brand" }])).toEqual([
      "third-party-licenses.json: t3code-brand",
    ]);
    expect(failures([{ ...credit, name: "Nabla" }]).length).toBeGreaterThan(0);
    expect(failures([credit], "assets/licenses.json").length).toBeGreaterThan(0);
  });

  it("allows the legacy t3McpApp key as a minified property read, and nothing else on it", () => {
    withTempLayer(
      {
        "server/apps/server/dist/runtime-Ab12Cd34.mjs":
          'function r(e){return e.t3McpApp??e?.t3McpApp??e["t3McpApp"]}\n',
        "server/apps/server/dist/other-Ab12Cd34.mjs": "export const e = x.t3McpAppX;\n",
        "server/apps/server/dist/brand-Ab12Cd34.mjs":
          "export const a = t3code.t3McpApp;\nexport const b = T3Code.t3McpApp;\nexport const c = pingdotgg.t3McpApp;\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect([...new Set(result.failures)].sort()).toEqual([
          "server/apps/server/dist/brand-Ab12Cd34.mjs: T3Code.t3McpApp",
          "server/apps/server/dist/brand-Ab12Cd34.mjs: pingdotgg.t3McpApp",
          "server/apps/server/dist/brand-Ab12Cd34.mjs: t3code.t3McpApp",
          "server/apps/server/dist/other-Ab12Cd34.mjs: x.t3McpAppX",
        ]);
      },
    );
  });

  it("rejects fake T3PCR2KE paths, wrong digests, and upstream directory components", () => {
    withTempLayer(
      {
        "client/assets/t3code-T3PCR2KE.js": "export const ok = 1;\n",
        "client/t3-dir/pele-T3PCR2KE.js": "export const ok = 1;\n",
        "client/assets/T3PCR2KE-Cn_hcTSW.js": "export const tampered = 1;\n",
        "client/assets/T3PCR2KE-xlBouqV1.js": "export const tampered2 = 1;\n",
        "client/assets/loader-Ab12Cd34.js":
          'import("./t3code-T3PCR2KE.js"); import("./t3-dir/pele-T3PCR2KE.js"); import("./T3PCR2KE-xlBouqV1.js");\n',
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.ok).toBe(false);
        expect(result.failures).toContain("file name: client/assets/t3code-T3PCR2KE.js");
        expect(result.failures).toContain("file name: client/t3-dir/pele-T3PCR2KE.js");
        expect(result.failures).toContain("file name: client/assets/T3PCR2KE-Cn_hcTSW.js");
        expect(result.failures).toContain("file name: client/assets/T3PCR2KE-xlBouqV1.js");
        expect(
          result.failures.some((failure) =>
            failure.includes("client/assets/loader-Ab12Cd34.js: ./t3code-T3PCR2KE.js"),
          ),
        ).toBe(true);
        expect(
          result.failures.some((failure) =>
            failure.includes("client/assets/loader-Ab12Cd34.js: ./t3-dir/pele-T3PCR2KE.js"),
          ),
        ).toBe(true);
        expect(
          result.failures.some((failure) =>
            failure.includes("client/assets/loader-Ab12Cd34.js: ./T3PCR2KE-xlBouqV1.js"),
          ),
        ).toBe(true);
      },
    );
  });

  it("rejects upstream names in stems, directories, or fake 8-char suffixes while allowing real Vite hashes", () => {
    withTempLayer(
      {
        "client/assets/t3code-Ab12Cd34.js": "export const a = 1;\n",
        "client/t3-dir/app-Ab12Cd34.js": "export const b = 1;\n",
        "client/assets/app-t3code12.js": "export const c = 1;\n",
        "client/app-t3Ab12Cd.js": "export const d = 1;\n",
        "client/assets/index-Xy98Zw76.js":
          'import("./t3code-Ab12Cd34.js"); import("t3-dir/app-Ab12Cd34.js"); import("./app-t3code12.js");\n',
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.ok).toBe(false);
        expect(result.failures).toContain("file name: client/assets/t3code-Ab12Cd34.js");
        expect(result.failures).toContain("file name: client/t3-dir/app-Ab12Cd34.js");
        expect(result.failures).toContain("file name: client/assets/app-t3code12.js");
        expect(result.failures).toContain("file name: client/app-t3Ab12Cd.js");
        expect(
          result.failures.some((failure) =>
            failure.includes("client/assets/index-Xy98Zw76.js: ./t3code-Ab12Cd34.js"),
          ),
        ).toBe(true);
        expect(
          result.failures.some((failure) =>
            failure.includes("client/assets/index-Xy98Zw76.js: t3-dir/app-Ab12Cd34.js"),
          ),
        ).toBe(true);
        expect(
          result.failures.some((failure) =>
            failure.includes("client/assets/index-Xy98Zw76.js: ./app-t3code12.js"),
          ),
        ).toBe(true);
      },
    );

    withTempLayer(
      {
        "client/assets/app-t3Ab12Cd.js": "export const ok = 1;\n",
        // A real content hash that happens to hold `_t3`, as a bake produced.
        "client/assets/sourceControlPresentation-Mf_t3ACG.js": "export const ok = 2;\n",
        "client/assets/app-Ab_t3-9Q.js": "export const ok = 3;\n",
        "client/assets/index-Xy98Zw76.js":
          'import("./app-t3Ab12Cd.js"); const p = "assets/app-t3Ab12Cd.js";\n' +
          'const m = {"_sourceControlPresentation-Mf_t3ACG.js":{file:"assets/sourceControlPresentation-Mf_t3ACG.js"}};\n',
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.failures).toEqual([]);
        expect(result.ok).toBe(true);
      },
    );

    // A separated t3 that ends the "hash" or starts a brand word is a name, not chance.
    withTempLayer(
      {
        "client/assets/app-abcde_t3.js": "export const a = 1;\n",
        "client/assets/app-Ab_t3code.js": "export const b = 1;\n",
        "client/assets/app-Ab_t3App.js": "export const c = 1;\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.failures).toContain("file name: client/assets/app-abcde_t3.js");
        expect(result.failures).toContain("file name: client/assets/app-Ab_t3code.js");
        expect(result.failures).toContain("file name: client/assets/app-Ab_t3App.js");
      },
    );
  });

  it("allows a subtraction from a minified identifier while rejecting the same text in strings, comments, names and pages", () => {
    withTempLayer(
      {
        "client/assets/main-Ab12Cd34.js":
          "let t3=0,e=2,T3a=1;export const f=()=>{t3=Math.max(0,t3-1);return e>1?t3-1:t3-e},g=T3a-1,h=e-t3-1,i=[t3-e.top];\n",
      },
      (layer) => {
        expect(checkDist(layer, false).failures).toEqual([]);
      },
    );

    withTempLayer(
      {
        "client/assets/bad-Ab12Cd34.js":
          '/* t3-2 */export const a="t3-1",b=`t3-3`,c="t3-tools",d=(t3,tools)=>t3-tools,e="t3-dir";\n',
        "client/index.html": "<p>t3-4</p>\n",
      },
      (layer) => {
        const failed = checkDist(layer, false).failures.join("\n");
        for (const kept of ["t3-1", "t3-2", "t3-3", "t3-4", "t3-tools", "t3-dir"])
          expect(failed).toContain(kept);
      },
    );
  });

  it("allows minified ternary/object colon-prefixed t3 identifiers in JS expressions while rejecting string literals, comments, syntax errors, hosts, URLs, domains, and non-JS", () => {
    withTempLayer(
      {
        "client/assets/main-Ab12Cd34.js":
          "const f=(e,t)=>t===0?t3.delete(e):t3.set(e,t);const g=(c,e,t)=>c?t3:t3.set(e,t);const o={a:t3,b:t3.size,c:x.t3.get(1),t3:1};export{f,g,o};\n",
        "server/apps/server/dist/worker.mjs": "export const h=(c,e,t)=>c?null:t3.set(e,t);\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.failures).toEqual([]);
        expect(result.ok).toBe(true);
      },
    );

    withTempLayer(
      {
        "client/assets/bad-Ab12Cd34.js":
          '/*:t3*/export const a="https://t3.gg",b="t3://open",c="x:t3code",d="x:t3-code",e=":t3.gg",f=":t3.chat",g=":t3.codes",h="foo:t3.tools",i=":t3.t3_code",j="t3.codes",k="t3.tools",l=":relay.t3.example",m="left:relay.t3.example",n=":t3.set",o=`:t3.set`,p=":t3",q="t3:relay.t3.example",r="t3:open";\n',
        "client/assets/broken-Ab12Cd34.js": 'const =; ":t3";\n',
        "client/index.html": "<p>:t3.set</p><p>:t3</p>\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.ok).toBe(false);
        expect(result.failures).toEqual(
          expect.arrayContaining([
            expect.stringContaining("https://t3.gg"),
            expect.stringContaining("t3://open"),
            expect.stringContaining("x:t3code"),
            expect.stringContaining("x:t3-code"),
            expect.stringContaining(":t3.gg"),
            expect.stringContaining(":t3.chat"),
            expect.stringContaining(":t3.codes"),
            expect.stringContaining("foo:t3.tools"),
            expect.stringContaining(":t3.t3_code"),
            expect.stringContaining("client/assets/bad-Ab12Cd34.js: t3.codes"),
            expect.stringContaining("client/assets/bad-Ab12Cd34.js: t3.tools"),
            expect.stringContaining("client/assets/bad-Ab12Cd34.js: :relay.t3.example"),
            expect.stringContaining("client/assets/bad-Ab12Cd34.js: left:relay.t3.example"),
            expect.stringContaining("client/assets/bad-Ab12Cd34.js: :t3.set"),
            expect.stringContaining("client/assets/bad-Ab12Cd34.js: :t3"),
            expect.stringContaining("client/assets/bad-Ab12Cd34.js: t3:relay.t3.example"),
            expect.stringContaining("client/assets/bad-Ab12Cd34.js: t3:open"),
            expect.stringContaining("client/assets/broken-Ab12Cd34.js: :t3"),
            expect.stringContaining("client/index.html: :t3.set"),
            expect.stringContaining("client/index.html: :t3"),
          ]),
        );
        expect(
          result.failures.filter((f) => f === "client/assets/bad-Ab12Cd34.js: :t3.set"),
        ).toHaveLength(2);
        expect(
          result.failures.filter((f) => f === "client/assets/bad-Ab12Cd34.js: :t3"),
        ).toHaveLength(2);
        expect(
          result.failures.filter((f) => f === "client/assets/bad-Ab12Cd34.js: t3:relay.t3.example"),
        ).toHaveLength(2);
      },
    );
  });

  it("allows minified spread/rest T3/t3 identifiers in JS expressions while rejecting strings, comments, syntax errors, JSX, duplicate declarations, upstream forms, and non-JS", () => {
    withTempLayer(
      {
        "client/assets/main-Ab12Cd34.js":
          "export function f(...T3){const t3=[1];return{...T3,a:[...t3],b:{...T3.x},c:[...o.T3]};}export function h(T3,e,n){return[...T3-1?e:n];}\n",
        "server/apps/server/dist/worker.mjs": "export const g=(T3)=>[...T3];\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.failures).toEqual([]);
        expect(result.ok).toBe(true);
      },
    );

    withTempLayer(
      {
        "client/assets/bad-Ab12Cd34.js":
          '/*...T3*/export const a="...T3",b=`...t3`,c="...T3.x",d="...t3code",e="...t3.gg",f="...t3-code",g="...t3_code",h="...T3-1";\n',
        "client/assets/broken-Ab12Cd34.js": 'const =; "...T3";\n',
        "client/assets/dup-Ab12Cd34.js": "const a=1;const a=2;export const x=(T3)=>[...T3];\n",
        "server/apps/server/dist/jsx-bad.mjs": "export const x=(T3)=><div {...T3} />;\n",
        "client/index.html": "<p>...T3</p><p>...t3.x</p>\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.ok).toBe(false);
        expect(result.failures).toEqual(
          expect.arrayContaining([
            "client/assets/bad-Ab12Cd34.js: ...T3",
            "client/assets/bad-Ab12Cd34.js: ...t3",
            "client/assets/bad-Ab12Cd34.js: ...T3.x",
            "client/assets/bad-Ab12Cd34.js: ...t3code",
            "client/assets/bad-Ab12Cd34.js: ...t3.gg",
            "client/assets/bad-Ab12Cd34.js: ...t3-code",
            "client/assets/bad-Ab12Cd34.js: ...t3_code",
            "client/assets/bad-Ab12Cd34.js: ...T3-1",
            "client/assets/broken-Ab12Cd34.js: ...T3",
            "client/assets/dup-Ab12Cd34.js: ...T3",
            "server/apps/server/dist/jsx-bad.mjs: ...T3",
            "client/index.html: ...T3",
            "client/index.html: ...t3.x",
          ]),
        );
        expect(
          result.failures.filter((f) => f === "client/assets/bad-Ab12Cd34.js: ...T3"),
        ).toHaveLength(2);
      },
    );
  });

  it("allows a lexer-verified minified T3/t3 identifier right after an operator, and no string, comment or longer name there", () => {
    withTempLayer(
      {
        "client/assets/main-Ab12Cd34.js":
          "let T3=0,t3e=1;export const a=performance.now()-T3<5,b=1+t3e,c=!T3,d=2*T3;\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.failures).toEqual([]);
        expect(result.ok).toBe(true);
      },
    );

    withTempLayer(
      {
        "client/assets/bad-Ab12Cd34.js":
          'let T3App=0;/*-T3*/export const a="-T3",c=1-T3App,d="x-t3-code";\n',
        "client/index.html": "<p>now()-T3</p>\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.ok).toBe(false);
        expect(result.failures).toEqual(
          expect.arrayContaining([
            "client/assets/bad-Ab12Cd34.js: 1-T3App",
            "client/assets/bad-Ab12Cd34.js: x-t3-code",
            "client/index.html: -T3",
          ]),
        );
        // The comment and the string each still fail.
        expect(
          result.failures.filter((f) => f === "client/assets/bad-Ab12Cd34.js: -T3"),
        ).toHaveLength(2);
      },
    );
  });

  it("allows a lexer-verified minified T3/t3 identifier inside a subtraction, a division or a nested ternary, and no string, comment or longer name there", () => {
    withTempLayer(
      {
        "client/assets/main-Ab12Cd34.js":
          "let i=9,t3=1,T3=2,n={};export const a=n.scroll-t3,b=i-t3,c=n.width/T3,d=i?n.top-t3:n.left/T3,e=i?n?i:t3:T3;\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.failures).toEqual([]);
        expect(result.ok).toBe(true);
      },
    );

    withTempLayer(
      {
        "client/assets/bad-Ab12Cd34.js":
          'let n={},t3App=1,t3=1;/*n.scroll-t3*/export const a="n.scroll-t3",b=n.width/t3App,c="i/t3",d="a:b-t3";\n',
        "client/index.html": "<p>n.scroll-t3</p>\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.ok).toBe(false);
        expect(result.failures).toEqual(
          expect.arrayContaining([
            "client/assets/bad-Ab12Cd34.js: n.width/t3App",
            "client/assets/bad-Ab12Cd34.js: i/t3",
            "client/assets/bad-Ab12Cd34.js: a:b-t3",
            "client/index.html: n.scroll-t3",
          ]),
        );
        // The comment and the string each still fail.
        expect(
          result.failures.filter((f) => f === "client/assets/bad-Ab12Cd34.js: n.scroll-t3"),
        ).toHaveLength(2);
      },
    );
  });

  it("allows lexer-verified 3-char minified t3*/T3* identifiers in colon, spread, and member expressions while rejecting strings, comments, longer names, syntax errors, and non-JS", () => {
    withTempLayer(
      {
        "client/assets/main-Ab12Cd34.js":
          "function t3e(x){return x;}const T3a={x:1};export const o={keyExtractor:t3e,a:t3e.bind(null),b:T3a.x,c:true?t3e:T3a,d:[...t3e],e:o2.t3$};\n",
        "server/apps/server/dist/worker.mjs":
          "const t3A=(x)=>x;export const w={fn:t3A,v:t3A.name};\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.failures).toEqual([]);
        expect(result.ok).toBe(true);
      },
    );

    withTempLayer(
      {
        "client/assets/bad-Ab12Cd34.js":
          '/*keyExtractor:t3e*//*t3e*/export const a="keyExtractor:t3e",b=`keyExtractor:t3e`,c="t3e.bind",d="T3A",e={keyExtractor:t3App},f={keyExtractor:t3_a},g={t3App:t3e},h=t3App.x,i="t3e",j=`t3e`;\n',
        "client/assets/broken-Ab12Cd34.js":
          "const =; export const o={keyExtractor:t3e}; const x=t3e;\n",
        "client/assets/dup-Ab12Cd34.js":
          "const a=1;const a=2;export const o={keyExtractor:t3e};export const x=t3e;\n",
        "client/index.html": "<p>keyExtractor:t3e</p><p>t3e.bind</p><p>t3e</p>\n",
      },
      (layer) => {
        const result = checkDist(layer, false);
        expect(result.ok).toBe(false);
        expect(result.failures).toEqual(
          expect.arrayContaining([
            "client/assets/bad-Ab12Cd34.js: keyExtractor:t3e",
            "client/assets/bad-Ab12Cd34.js: t3e",
            "client/assets/bad-Ab12Cd34.js: t3e.bind",
            "client/assets/bad-Ab12Cd34.js: T3A",
            "client/assets/bad-Ab12Cd34.js: keyExtractor:t3App",
            "client/assets/bad-Ab12Cd34.js: keyExtractor:t3_a",
            "client/assets/bad-Ab12Cd34.js: t3App:t3e",
            "client/assets/bad-Ab12Cd34.js: t3App.x",
            "client/assets/broken-Ab12Cd34.js: keyExtractor:t3e",
            "client/assets/broken-Ab12Cd34.js: t3e",
            "client/assets/dup-Ab12Cd34.js: keyExtractor:t3e",
            "client/assets/dup-Ab12Cd34.js: t3e",
            "client/index.html: keyExtractor:t3e",
            "client/index.html: t3e.bind",
            "client/index.html: t3e",
          ]),
        );
        expect(
          result.failures.filter((f) => f === "client/assets/bad-Ab12Cd34.js: keyExtractor:t3e"),
        ).toHaveLength(3);
        expect(
          result.failures.filter((f) => f === "client/assets/bad-Ab12Cd34.js: t3e"),
        ).toHaveLength(3);
      },
    );
  });
});

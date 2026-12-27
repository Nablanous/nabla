// @effect-diagnostics nodeBuiltinImport:off - a standalone codemod over the files of a git tree
// 재명명 코드모드 시험: 규칙 표, 닮은꼴, 문맥, K3 보호, 경로, 멱등성, 도구 판 고정.
import * as NodeCrypto from "node:crypto";
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";
import * as NodeModule from "node:module";

import { describe, expect, it } from "vite-plus/test";

import { loadData, plan } from "./codemod.ts";
import { isForkPath, mapPath, rewriteFile } from "./lib.ts";

const data = loadData();
const ROOT = NodePath.resolve(import.meta.dirname, "../../..");
const require = NodeModule.createRequire(import.meta.url);
const f = (path: string, text: string) => rewriteFile(path, text, data);

// [path, input, expected output]
const RULE_TABLE: ReadonlyArray<readonly [string, string, string]> = [
  [
    "apps/server/src/a.ts",
    'import { x } from "@t3tools/shared/x";',
    'import { x } from "@nabla-engine/shared/x";',
  ],
  ["scripts/scenarios/a.ts", "await t3.project(name);", "await engine.project(name);"],
  ["apps/server/src/a.ts", 'const file = "t3.json";', 'const file = "nabla-project.json";'],
  ["apps/server/src/a.ts", "// run `t3 up` first", "// run `nabla-engine up` first"],
  [
    "apps/web/src/a.ts",
    'const key = "t3code:composer-drafts:v1";',
    'const key = "nabla-engine:composer-drafts:v1";',
  ],
  [
    "apps/web/src/a.ts",
    'const key = "t3.backgroundActivity.clientId";',
    'const key = "nabla-engine.backgroundActivity.clientId";',
  ],
  ["apps/server/src/a.ts", "process.env.T3CODE_HOME;", "process.env.NABLAENGINE_HOME;"],
  [
    "apps/server/src/a.ts",
    'const marker = "__T3CODE_ENV_PATH_START__";',
    'const marker = "__NABLAENGINE_ENV_PATH_START__";',
  ],
  [
    "apps/server/src/a.ts",
    "const T3_PROJECT_FILE_NAME = 1;",
    "const NABLAENGINE_PROJECT_FILE_NAME = 1;",
  ],
  [
    "apps/server/src/a.ts",
    "const T3_CODE_ORCHESTRATION_INSTRUCTIONS = 1;",
    "const NABLAENGINE_ORCHESTRATION_INSTRUCTIONS = 1;",
  ],
  [
    "apps/server/src/a.ts",
    "hasT3Mcp(T3ServerConfig, t3Home, t3CodeVersion);",
    "hasEngineMcp(EngineServerConfig, engineHome, engineVersion);",
  ],
  [
    "apps/server/src/a.ts",
    "const T3CodeToolAvailability = 1;",
    "const EngineToolAvailability = 1;",
  ],
  ["apps/server/src/a.ts", "CLAUDE_T3_MCP_TOOL_WILDCARD;", "CLAUDE_ENGINE_MCP_TOOL_WILDCARD;"],
  [
    "apps/server/src/a.ts",
    'const id = "mcp__t3-code__t3_thread_read";',
    'const id = "mcp__nabla-engine__engine_thread_read";',
  ],
  [
    "apps/server/src/a.ts",
    'const id = "mcp__t3_code__delegate_task";',
    'const id = "mcp__nabla_engine__delegate_task";',
  ],
  [
    "apps/server/src/a.ts",
    'const keys = ["t3-code", "t3-code-direct", "t3_code_direct"];',
    'const keys = ["nabla-engine", "nabla-engine-direct", "nabla_engine_direct"];',
  ],
  [
    "apps/server/src/a.ts",
    'const ref = "refs/t3/checkpoints/x";',
    'const ref = "refs/nabla-engine/checkpoints/x";',
  ],
  [
    "apps/server/src/a.ts",
    'const ref = "refs/t3code/pre-refresh";',
    'const ref = "refs/nabla-engine/pre-refresh";',
  ],
  [
    "apps/server/src/a.ts",
    'const branch = "t3code/pr-12/head";',
    'const branch = "nabla-engine/pr-12/head";',
  ],
  [
    "apps/server/src/a.ts",
    "const re = /t3-thread:\\/\\//;",
    "const re = /nabla-engine-thread:\\/\\//;",
  ],
  [
    "apps/server/src/a.ts",
    'const u = "https://github.com/pingdotgg/t3code/issues/1";',
    'const u = "https://nabla-engine.invalid/issues/1";',
  ],
  [
    "apps/server/src/a.ts",
    'const u = "https://app.t3.codes/x";',
    'const u = "https://app.nabla-engine.invalid/x";',
  ],
  [
    "apps/server/src/a.ts",
    'const h = "x-t3-orchestration-protocol";',
    'const h = "x-nabla-engine-orchestration-protocol";',
  ],
  [
    "apps/server/src/a.ts",
    'const h = ["t3-mode-limit", "T3-Mode-Limit"];',
    'const h = ["nabla-engine-mode-limit", "Nabla-Engine-Mode-Limit"];',
  ],
  [
    "apps/server/src/a.ts",
    'class A extends Tag("t3/config/ServerConfig") {}',
    'class A extends Tag("nabla-engine/config/ServerConfig") {}',
  ],
  [
    "apps/server/src/a.ts",
    'log("T3 Code server is ready.");',
    'log("Nabla chat engine is ready.");',
  ],
  ["apps/server/src/a.ts", "// T3's own prompt", "// Nabla's own prompt"],
  ["apps/server/src/nabla/a.ts", "// T3's own prompt", "// upstream's own prompt"],
  ["apps/server/src/a.ts", 'const c = "npx t3@latest pair";', 'const c = "nabla-engine pair";'],
  ["apps/server/src/a.ts", 'const s = "\\nT3CODE_LAN=1";', 'const s = "\\nNABLAENGINE_LAN=1";'],
  [
    "apps/server/src/a.ts",
    'const s = "\\nt3McpExtension(pi)";',
    'const s = "\\nengineMcpExtension(pi)";',
  ],
  [
    "apps/server/src/a.ts",
    'const s = "/api%2Ft3-connect";',
    'const s = "/api%2Fnabla-engine-connect";',
  ],
  [
    "apps/server/src/a.ts",
    'const s = "/api/t3%2Dconnect";',
    'const s = "/api/nabla-engine%2Dconnect";',
  ],
  [
    "apps/server/src/a.ts",
    'import * as A from "effect-acp/client";',
    'import * as A from "@nabla-engine/effect-acp/client";',
  ],
  [
    "packages/x/package.json",
    '{\n  "name": "effect-codex-app-server",\n  "private": true\n}\n',
    '{\n  "name": "@nabla-engine/effect-codex-app-server",\n  "private": true\n}\n',
  ],
  [
    "apps/server/src/a.ts",
    'class A extends Context.Service<A>()("t3/config/A") {}',
    'class A extends Context.Service<A>()("@nabla-engine/server/config/A") {}',
  ],
  [
    "apps/server/src/a.ts",
    'const branch = "t3/abc12345";',
    'const branch = "nabla-engine/abc12345";',
  ],
  [
    "apps/server/src/a.ts",
    'const u = "https://registry.npmjs.org/t3/latest";',
    'const u = "https://registry.invalid/nabla-engine/latest";',
  ],
  [
    "apps/server/src/nabla/a.ts",
    'expect(out).toBe("T3 Code server is ready.");',
    'expect(out).toBe("Nabla chat engine is ready.");',
  ],
  ["apps/server/src/a.ts", "const a = [...t3, ...rest];", "const a = [...engine, ...rest];"],
  [
    "apps/web/src/a.ts",
    'const themes = ["t3-chat", "t3-chat-dark"];',
    'const themes = ["blossom", "t3-chat-dark"];',
  ],
  [
    "apps/server/src/a.ts",
    'const id = "com.t3tools.t3code.desktop";',
    'const id = "io.github.nablanous.nabla-engine.desktop";',
  ],
  [
    "apps/server/src/a.ts",
    "// oxlint-disable-next-line t3code/no-manual-memo",
    "// oxlint-disable-next-line engine/no-manual-memo",
  ],
  [
    "apps/server/src/a.ts",
    "globalThis.__t3PreviewFocus = 1;",
    "globalThis.__enginePreviewFocus = 1;",
  ],
  [
    "apps/server/src/a.ts",
    'const p = "/.well-known/t3/environment";',
    'const p = "/.well-known/nabla-engine/environment";',
  ],
  ["apps/server/src/a.ts", "const id = `t3-${hash}`;", "const id = `nabla-engine-${hash}`;"],
  [
    "apps/server/src/a.ts",
    'const tool = "t3_session_x";',
    'const tool = "nabla_engine_session_x";',
  ],
  [
    "apps/server/src/a.ts",
    'const a = "T3 Connect"; const b = "T3 Chat";',
    'const a = "Connect"; const b = "Chat";',
  ],
  ["apps/server/src/a.ts", "export const T3_CHAT_THEME = 1;", "export const BLOSSOM_THEME = 1;"],
  [
    "apps/web/package.json",
    '{\n  "name": "@t3tools/web",\n  "private": true\n}\n',
    '{\n  "name": "@nabla-engine/web",\n  "private": true\n}\n',
  ],
  [
    "docs/user/a.md",
    "Run `t3 pair` and see `~/.t3/userdata`.",
    "Run `nabla-engine pair` and see `~/.nabla-engine/userdata`.",
  ],
  ["scripts/a.sh", "t3 serve --port 1\n", "nabla-engine serve --port 1\n"],
  [
    "scripts/nabla/stage-engine-bundle.ts",
    'const a = ["--filter", "t3", "build"];',
    'const a = ["--filter", "@nabla-engine/server", "build"];',
  ],
  [
    "apps/server/src/a.test.ts",
    'parse("https://github.com/T3Tools/T3Code/pull/123"); const b = "client_label=T3+Code+Mobile";',
    'parse("https://github.com/Example-Org/Nabla-Engine/pull/123"); const b = "client_label=Nabla+Mobile";',
  ],
  [
    "packages/shared/src/a.test.ts",
    String.raw`const r = /^https:\/\/preview\.t3\.codes\//; const s = /A\.com\.t3tools\.t3code\.webauthn/;`,
    String.raw`const r = /^https:\/\/preview\.nabla-engine\.invalid\//; const s = /A\.io\.github\.nablanous\.nabla-engine\.webauthn/;`,
  ],
  ["packages/shared/src/a.test.ts", 'const h = ["  T3   Code "];', 'const h = ["  Nabla "];'],
  [
    "packages/shared/src/hostClassification.test.ts",
    'const h = ["t3.chat", "app.t3.chat"];',
    'const h = ["chat.example.com", "app.nabla-engine-chat.invalid"];',
  ],
  [
    "packages/shared/src/paletteSearch.test.ts",
    'thread("T3 Connect Tunnel Lifecycle Review"); thread("T3 Code vs Gemini Token Volume"); thread("T3 Connect");',
    'thread("Nabla-Engine Connect Tunnel Lifecycle Review"); thread("Nabla-Engine vs Gemini Token Volume"); thread("Connect");',
  ],
  [
    "apps/server/src/a.test.ts",
    'const r = ["pingdotgg/t3code", "PingDotGG/T3Code"];',
    'const r = ["example-org/nabla-engine", "Example-Org/Nabla-Engine"];',
  ],
  [
    "scripts/nabla/vite-remote-gate.test.ts",
    "const env = { T3CODE_HOME: home, t3code_home: home };",
    "const env = { NABLAENGINE_HOME: home, nablaengine_home: home };",
  ],
];

const LOOK_ALIKES: ReadonlyArray<readonly [string, string]> = [
  ["apps/server/src/a.ts", "const a = new Float32Array(4); type U = uint32_t; const int32 = 1;"],
  ["apps/server/src/a.ts", "const HEDLEY_CONCAT3 = 1; const default32 = 2;"],
  ["apps/server/src/a.ts", 'const blob = "HiERKSY2dzagpT9vzgb0w5xs535t3UpRvChkPO";'],
  ["apps/server/src/a.ts", 'const tab = "a\\t3m10s";'],
];

describe("rule table", () => {
  it.each(RULE_TABLE)("%s: %s", (path, input, output) => {
    const result = f(path, input);
    expect(result.unclassified).toEqual([]);
    expect(result.text).toBe(output);
    // no rule output contains a rule input: a second pass changes nothing
    const again = f(path, result.text);
    expect(again.unclassified).toEqual([]);
    expect(again.text).toBe(result.text);
  });

  it("covers every class of the map", () => {
    const classes = new Set(data.map.rules.map((rule) => rule.cls));
    expect([...classes].sort((a, b) => a - b)).toEqual([3, 5, 6, 7, 8, 9, 10, 11]);
  });
});

describe("look-alikes", () => {
  it.each(LOOK_ALIKES)("%s stays as it is: %s", (path, input) => {
    const result = f(path, input);
    expect(result.unclassified).toEqual([]);
    expect(result.text).toBe(input);
  });

  it("fails closed on an unknown upstream form instead of guessing", () => {
    const result = f("apps/server/src/a.ts", "const x = T3;");
    expect(result.text).toBe("const x = Engine;");
    const unknown = f("apps/server/src/a.ts", 'const y = "t3q";');
    expect(unknown.unclassified.map((finding) => finding.token)).toEqual(["t3q"]);
  });
});

describe("live-install guard (K3)", () => {
  const read = (path: string) => NodeFS.readFileSync(NodePath.join(ROOT, path), "utf8");

  it("keeps the live install's home, prefix and seven names after the rename", () => {
    const identity = f(
      "packages/shared/src/nablaIdentity.ts",
      read("packages/shared/src/nablaIdentity.ts"),
    ).text;
    expect(identity).toContain('export const LIVE_INSTALL_HOME_DIR_NAME = ".t3";');
    expect(identity).toContain('export const LIVE_INSTALL_ENV_PREFIX: string = "T3CODE_";');
    expect(identity).toContain('export const ENGINE_ENV_PREFIX: string = "NABLAENGINE_";');
    expect(identity).toContain("[3773, 13773]");
    expect(identity).toContain(
      'export const LIVE_INSTALL_MCP_SERVER_NAMES: ReadonlyArray<string> = ["t3-code", "t3-code-direct"];',
    );
    expect(identity).toContain(
      'export const LIVE_INSTALL_CLAUDE_AI_CONNECTOR: string = "mcp__claude_ai_T3_Code";',
    );
    expect(identity).toContain('export const UPSTREAM_REF_ROOT: string = "refs/t3/";');
    expect(identity).toContain(
      "export const LIVE_INSTALL_WORKTREES_SEGMENT: string = `/${LIVE_INSTALL_HOME_DIR_NAME}/worktrees/`;",
    );
    const guard = f(
      "packages/shared/src/nablaLiveInstallGuard.ts",
      read("packages/shared/src/nablaLiveInstallGuard.ts"),
    ).text;
    for (const name of [
      "CLI_PATH",
      "THREAD_ID",
      "DESKTOP_HOST_SCOPE",
      "HOME",
      "PORT",
      "HOST",
      "LAN",
    ]) {
      expect(guard).toContain(`  "T3CODE_${name}",`);
    }
    expect(guard).toContain("live T3 Code home");
  });
});

describe("copyright notices (K1)", () => {
  it("keeps the LICENSE byte for byte", () => {
    const sha = NodeCrypto.createHash("sha256")
      .update(NodeFS.readFileSync(NodePath.join(ROOT, "LICENSE")))
      .digest("hex");
    expect(sha).toBe(data.allow.license.sha256);
    const result = f("LICENSE", NodeFS.readFileSync(NodePath.join(ROOT, "LICENSE"), "utf8"));
    expect(result.changed).toBe(false);
  });

  it("protects only the exact MIT credit on ported web files", () => {
    const path = "apps/web/src/promptStashStore.ts";
    const notice =
      "// 상류 고지 — T3 Code (https://github.com/pingdotgg/t3code), MIT License, Copyright (c) 2026 T3 Tools Inc.";
    expect(f(path, `${notice}\nconst label = "T3 Code";`).text).toBe(
      `${notice}\nconst label = "Nabla";`,
    );
    expect(f(path, `${notice} T3 Code`).allowCounts).toEqual({});
    expect(f("apps/web/src/other.ts", notice).changed).toBe(true);
    expect(rewriteFile(path, notice, data, { snapshot: true }).changed).toBe(true);
  });
});

describe("legacy readers and storage bridge parity (P10-P13, P19, P21)", () => {
  const read = (path: string) => NodeFS.readFileSync(NodePath.join(ROOT, path), "utf8");

  it("keeps every legacy compatibility constant intact while renaming active constants", () => {
    const authUtils = f(
      "apps/server/src/auth/utils.ts",
      read("apps/server/src/auth/utils.ts"),
    ).text;
    expect(authUtils).toContain('const SESSION_COOKIE_NAME: string = "nabla_engine_session";');
    expect(authUtils).toContain('export const LEGACY_SESSION_COOKIE_NAME: string = "t3_session";');

    const threadLinks = f(
      "packages/shared/src/threadLinks.ts",
      read("packages/shared/src/threadLinks.ts"),
    ).text;
    expect(threadLinks).toContain(
      'export const THREAD_LINK_PROTOCOL: string = "nabla-engine-thread";',
    );
    expect(threadLinks).toContain(
      'export const LEGACY_THREAD_LINK_PROTOCOL: string = "t3-thread";',
    );

    const citations = f(
      "packages/shared/src/assistantCitations.ts",
      read("packages/shared/src/assistantCitations.ts"),
    ).text;
    expect(citations).toContain('const CITATION_PROTOCOL: string = "nabla-engine-citation:";');
    expect(citations).toContain('export const LEGACY_CITATION_PROTOCOL: string = "t3-citation:";');

    const mcpApp = f("packages/shared/src/mcpApp.ts", read("packages/shared/src/mcpApp.ts")).text;
    expect(mcpApp).toContain('export const MCP_APP_OUTPUT_KEY = "engineMcpApp";');
    expect(mcpApp).toContain('export const LEGACY_MCP_APP_OUTPUT_KEY: string = "t3McpApp";');

    const palettes = f(
      "packages/shared/src/themePalettes.ts",
      read("packages/shared/src/themePalettes.ts"),
    ).text;
    expect(palettes).toContain('export const BUILT_IN_THEME_IDS = ["blossom",');
    expect(palettes).toContain('export const LEGACY_BLOSSOM_THEME_ID: string = "t3-chat";');

    const mcpPresentationPath = NodeFS.existsSync(
      NodePath.join(ROOT, "packages/shared/src/engineMcpToolPresentation.ts"),
    )
      ? "packages/shared/src/engineMcpToolPresentation.ts"
      : "packages/shared/src/t3McpToolPresentation.ts";
    const mcpPresentation = f(mcpPresentationPath, read(mcpPresentationPath)).text;
    expect(mcpPresentation).toContain('export const LEGACY_ENGINE_TOOL_PREFIX: string = "t3_";');
    expect(mcpPresentation).toContain('const ENGINE_TOOL_PREFIX: string = "engine_";');
    for (const alias of ["t3-code", "t3_code", "t3code", "t3-code-direct", "t3_code_direct"]) {
      expect(mcpPresentation).toContain(`"${alias}"`);
    }

    const settings = f(
      "packages/contracts/src/settings.ts",
      read("packages/contracts/src/settings.ts"),
    ).text;
    expect(settings).toContain('export const LEGACY_BRANCH_NAME_PREFIX: string = "t3";');
    expect(settings).toContain('const DEFAULT_BRANCH_NAME_PREFIX: string = "nabla-engine";');
  });

  it("keeps the storage bridge aligned with codemod storage renames and index.html first-paint keys", () => {
    const bridge = f(
      "apps/web/src/nabla/legacyStorageBridge.ts",
      read("apps/web/src/nabla/legacyStorageBridge.ts"),
    );
    expect(bridge.unclassified).toEqual([]);
    for (const literal of [
      '"t3.backgroundActivity.clientId"',
      '"t3code:analytics-device-id"',
      '"t3code:snap-shot-setup-resume:v1"',
      '"t3code:connection-runtime"',
      '"t3code:cloud-auth"',
      '"t3code:project-favicons"',
      '"t3-acp-registry-icons-v1"',
      '["t3code:", "nabla-engine:"]',
      '["t3code.", "nabla-engine."]',
      '["t3.", "nabla-engine."]',
    ]) {
      expect(bridge.text).toContain(literal);
    }

    // Every legacy storage prefix mapping matches the codemod's own rewrite of storage keys.
    for (const [legacyKey, expectedRenamed] of [
      ["t3code:theme", "nabla-engine:theme"],
      ["t3code:composer-drafts:v1", "nabla-engine:composer-drafts:v1"],
      ["t3code.panelWidth", "nabla-engine.panelWidth"],
      ["t3.backgroundActivity.clientId", "nabla-engine.backgroundActivity.clientId"],
    ] as const) {
      expect(f("apps/web/src/a.ts", `const k = ${JSON.stringify(legacyKey)};`).text).toBe(
        `const k = ${JSON.stringify(expectedRenamed)};`,
      );
    }

    const indexHtml = f("apps/web/index.html", read("apps/web/index.html")).text;
    const themePalette = f(
      "apps/web/src/themePalette.ts",
      read("apps/web/src/themePalette.ts"),
    ).text;
    // Inline bridge keeps reading pre-rename keys.
    expect(indexHtml).toContain('if (key.startsWith("t3code:")) next = "nabla-engine:"');
    expect(indexHtml).toContain('else if (key.startsWith("t3code.")) next = "nabla-engine."');
    expect(indexHtml).toContain('else if (key.startsWith("t3.")) next = "nabla-engine."');
    expect(indexHtml).toContain('const LEGACY_BLOSSOM_THEME_ID = "t3-chat";');
    // First-paint theme keys stay aligned with themePalette store keys after rename.
    for (const renamedKey of [
      "nabla-engine:themes:v1",
      "nabla-engine:environment-themes:v1",
      "nabla-engine:theme-follow-system",
      "nabla-engine:theme-appearance-mode",
      "nabla-engine:theme-halves:v1",
    ]) {
      expect(indexHtml).toContain(`"${renamedKey}"`);
      expect(themePalette).toContain(`"${renamedKey}"`);
    }
    expect(indexHtml).toContain('window.localStorage.getItem("nabla-engine:theme")');
  });
});

describe("paths", () => {
  it("maps the upstream-named paths and refuses fork landings", () => {
    expect(mapPath("oxlint-plugin-t3code/index.ts", data).to).toBe("oxlint-plugin-engine/index.ts");
    expect(mapPath("apps/web/src/components/T3Wordmark.tsx", data).to).toBe(
      "apps/web/src/components/EngineWordmark.tsx",
    );
    expect(mapPath("apps/web/src/cloud/useT3ConnectTurnOn.ts", data).to).toBe(
      "apps/web/src/cloud/useEngineConnectTurnOn.ts",
    );
    expect(mapPath(".agents/skills/test-t3-app/SKILL.md", data).to).toBe(
      ".agents/skills/test-engine-app/SKILL.md",
    );
    expect(mapPath("t3.json", data).to).toBe("nabla-project.json");
    expect(mapPath("scripts/scenarios/t3.ts", data).to).toBe("scripts/scenarios/engine.ts");
    for (const [from, to] of Object.entries(data.map.paths)) {
      expect(isForkPath(to, data.map), `${from} -> ${to}`).toBe(isForkPath(from, data.map));
    }
  });
});

describe("tool versions", () => {
  it("pins the lexer and the formatter it was written against", () => {
    expect(require("oxc-parser/package.json").version).toBe(data.map.lexer.version);
    expect(require("oxfmt/package.json").version).toBe(data.map.formatter.version);
  });

  it("formats with the fmt section of the root vite.config.ts", () => {
    const config = NodeFS.readFileSync(NodePath.join(ROOT, "vite.config.ts"), "utf8");
    const block =
      /\n {2}fmt: \{\n {4}ignorePatterns: \[([\s\S]*?)\n {4}\],/.exec(config)?.[1] ?? "";
    const patterns = [...block.matchAll(/^\s*"([^"]+)",?$/gm)].map((match) => match[1]);
    expect(patterns).toEqual(data.fmt.ignorePatterns);
  });
});

// On the renamed tree check.test.ts runs the same plan and expects no change at all.
const renamed =
  (JSON.parse(NodeFS.readFileSync(NodePath.join(ROOT, "package.json"), "utf8")) as { name: string })
    .name === "@nabla-engine/monorepo";

describe("the whole tree", () => {
  it.runIf(!renamed)("is idempotent: f(f(x)) equals f(x) and leaves nothing unclassified", () => {
    const result = plan(ROOT, data);
    expect(result.unclassified).toEqual([]);
    expect(result.allowMismatches).toEqual([]);
    expect(result.refusedPaths).toEqual([]);
    expect(result.collisions).toEqual([]);
    for (const file of result.files) {
      if (!file.changed || file.text === undefined) continue;
      const again = rewriteFile(file.to, file.text, data);
      expect(again.unclassified, file.to).toEqual([]);
      expect(again.changed, file.to).toBe(false);
      expect(mapPath(file.to, data).to, file.to).toBe(file.to);
    }
  });
});

// @effect-diagnostics nodeBuiltinImport:off globalConsole:off - a standalone codemod over the files of a git tree
// Rebrand enforcement check: --tree passes only when the codemod would change 0 bytes and the
// structural rules hold (private packages, workspace deps, .npmrc pin, lockfile, public names,
// LICENSE, credit, path budget). --dist scans a built engine layer, --bundle a built web bundle.
import * as NodeCrypto from "node:crypto";
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";
import * as NodeZlib from "node:zlib";
import { loadData, plan, planAsync, type Loaded, type Plan } from "./codemod.ts";
import { classOf, lexDistJs, triggerTokenMatches, type Span } from "./lib.ts";
import { hasTrigger } from "./trigger.ts";

export interface CheckResult {
  readonly ok: boolean;
  readonly failures: ReadonlyArray<string>;
  readonly notes: ReadonlyArray<string>;
}

const SCOPE = "@nabla-engine/";
const NPMRC_PIN = "@nabla-engine:registry=https://registry.invalid/";
/** 1.13: a runner or installer that would fetch an engine package or executable name. */
const PUBLIC_NAME_FORMS: ReadonlyArray<RegExp> = [
  // a runner straight before the name (flags allowed)
  /\b(?:npx|bunx|pnpm\s+dlx|yarn\s+dlx)\s+(?:-{1,2}[\w-]+\s+)*(?:@nabla-engine\/[\w-]+|nabla-engine)(?![\w-])/,
  // an npm spec of the name under an installing or querying npm command
  /\bnpm\s+(?:i|install|view|exec|add)\b.*(?<![\w./-])(?:@nabla-engine\/[\w-]+|nabla-engine)@/,
  /registry\.npmjs\.org\/(?:@nabla-engine|nabla-engine)/,
  /github\.com\/apps\/[\w-]*nabla/,
  /apps\.apple\.com\/[^\s"']*nabla/i,
  /play\.google\.com\/store\/apps\/details\?id=[\w.]*nabla/,
];
const PUBLIC_NAME_QUICK =
  /\b(?:npx|bunx|pnpm\s+dlx|yarn\s+dlx|npm\s+(?:i|install|view|exec|add))\b|registry\.npmjs\.org\/|github\.com\/apps\/|apps\.apple\.com\/|play\.google\.com\/store\/apps\/details\?id=/i;

const isPackageJsonPath = (file: string) =>
  /(^|\/)package\.json$/.test(file) && !file.startsWith(".repos/");

const isPublicNameExcluded = (file: string) =>
  /^(?:\.repos|third-party-licenses|scripts\/nabla\/rebrand)\//.test(file) ||
  file === "pnpm-lock.yaml";

function collectPublicNameFailures(file: string, text: string): string[] {
  if (!text.includes("nabla-engine") || !PUBLIC_NAME_QUICK.test(text)) return [];
  const hits: string[] = [];
  const lines = text.split("\n");
  for (let index = 0; index < lines.length; index++) {
    const line = lines[index]!;
    if (PUBLIC_NAME_FORMS.some((form) => form.test(line))) {
      hits.push(`public name: ${file}:${index + 1} ${line.trim().slice(0, 140)}`);
    }
  }
  return hits;
}

function makeTreeCollector() {
  const packageJsonTexts = new Map<string, string>();
  const publicNameHits = new Map<string, string[]>();
  const onFileText = (file: string, text: string) => {
    if (isPackageJsonPath(file)) packageJsonTexts.set(file, text);
    if (!isPublicNameExcluded(file)) {
      const hits = collectPublicNameFailures(file, text);
      if (hits.length > 0) publicNameHits.set(file, hits);
    }
  };
  return { packageJsonTexts, publicNameHits, onFileText };
}

function finalizeTreeCheck(
  tree: string,
  data: Loaded,
  result: Plan,
  packageJsonTexts: ReadonlyMap<string, string>,
  publicNameHits: Map<string, string[]>,
): CheckResult {
  const failures: string[] = [];
  const notes: string[] = [];
  const changed = result.files.filter((file) => file.changed);
  const renamed = result.files.filter((file) => file.to !== file.from);
  for (const file of changed.slice(0, 50))
    failures.push(`upstream form: ${file.from} would be rewritten`);
  if (changed.length > 50)
    failures.push(`... and ${changed.length - 50} more files would be rewritten`);
  for (const file of renamed.slice(0, 50))
    failures.push(`upstream path: ${file.from} -> ${file.to}`);
  for (const path of result.removed.slice(0, 20))
    failures.push(`removed path still present: ${path}`);
  for (const finding of result.unclassified) {
    failures.push(
      `unclassified: ${finding.path}:${finding.line}:${finding.col} ${finding.ctx} ${finding.token}`,
    );
  }
  failures.push(...result.refusedPaths.map((line) => `path: ${line}`));
  failures.push(...result.collisions.map((line) => `collision: ${line}`));
  failures.push(...result.allowMismatches.map((line) => `allow count: ${line}`));

  // K1: the licence and the credit
  const licensePath = NodePath.join(tree, data.allow.license.path);
  const sha = NodeCrypto.createHash("sha256")
    .update(NodeFS.readFileSync(licensePath))
    .digest("hex");
  if (sha !== data.allow.license.sha256)
    failures.push(`LICENSE sha256 ${sha} differs from the pinned ${data.allow.license.sha256}`);
  for (const [file, needle] of [
    ["NOTICE", "T3 Code"],
    ["NOTICE", "pingdotgg/t3code"],
    ["README.md", "pingdotgg/t3code"],
  ] as const) {
    const abs = NodePath.join(tree, file);
    if (!NodeFS.existsSync(abs) || !NodeFS.readFileSync(abs, "utf8").includes(needle)) {
      failures.push(`credit: ${file} must keep the line naming ${needle} (K1)`);
    }
  }

  const files =
    result.removed.length === 0
      ? result.files.map((f) => f.from)
      : [...result.removed, ...result.files.map((f) => f.from)].sort((a, b) =>
          a < b ? -1 : a > b ? 1 : 0,
        );

  // K6: dependency confusion
  for (const file of files) {
    if (!isPackageJsonPath(file)) continue;
    const raw =
      packageJsonTexts.get(file) ?? NodeFS.readFileSync(NodePath.join(tree, file), "utf8");
    const json = JSON.parse(raw) as {
      name?: string;
      private?: boolean;
      dependencies?: Record<string, string>;
      devDependencies?: Record<string, string>;
      optionalDependencies?: Record<string, string>;
      peerDependencies?: Record<string, string>;
    };
    if (json.private !== true) failures.push(`package: ${file} is not "private": true`);
    if (!json.name?.startsWith(SCOPE))
      failures.push(`package: ${file} is named ${json.name ?? "(none)"}, outside ${SCOPE}`);
    for (const deps of [
      json.dependencies,
      json.devDependencies,
      json.optionalDependencies,
      json.peerDependencies,
    ]) {
      for (const [name, spec] of Object.entries(deps ?? {})) {
        if (name.startsWith(SCOPE) && spec !== "workspace:*")
          failures.push(`package: ${file} takes ${name}@${spec}, not workspace:*`);
      }
    }
  }
  const npmrc = NodePath.join(tree, ".npmrc");
  if (
    !NodeFS.existsSync(npmrc) ||
    !NodeFS.readFileSync(npmrc, "utf8").split(/\r?\n/).includes(NPMRC_PIN)
  ) {
    failures.push(`.npmrc must pin ${NPMRC_PIN}`);
  }
  const lock = NodePath.join(tree, "pnpm-lock.yaml");
  if (NodeFS.existsSync(lock)) {
    const lockText = NodeFS.readFileSync(lock, "utf8");
    const packages = lockText.indexOf("\npackages:\n");
    if (packages !== -1 && /\n {2}'?@nabla-engine\//.test(lockText.slice(packages))) {
      failures.push("lockfile: an @nabla-engine package resolves outside the workspace");
    }
    if (/@t3tools\//.test(lockText))
      failures.push("lockfile: still names @t3tools/ (regenerate it after the codemod)");
  }

  // 1.13: no name on a public service. Non-skipped kept text files were scanned in the same pass as
  // `plan`; scan only the remaining non-excluded files (removed or `skip`-class, e.g. LICENSE/NOTICE).
  for (const file of result.removed) {
    if (isPublicNameExcluded(file)) continue;
    const text = readText(NodePath.join(tree, file));
    if (text === undefined) continue;
    const hits = collectPublicNameFailures(file, text);
    if (hits.length > 0) publicNameHits.set(file, hits);
  }
  for (const planned of result.files) {
    if (!planned.binary) continue;
    const file = planned.from;
    if (isPublicNameExcluded(file) || classOf(file, data.allow)?.mode !== "skip") continue;
    const text = readText(NodePath.join(tree, file));
    if (text === undefined) continue;
    const hits = collectPublicNameFailures(file, text);
    if (hits.length > 0) publicNameHits.set(file, hits);
  }
  for (const file of [...publicNameHits.keys()].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0))) {
    failures.push(...publicNameHits.get(file)!);
  }

  notes.push(
    `files ${files.length}, rules ${data.map.rules.length}, allow entries ${data.allow.entries.length}`,
  );
  return { ok: failures.length === 0, failures, notes };
}

export function checkTree(tree: string, data: Loaded = loadData()): CheckResult {
  const { packageJsonTexts, publicNameHits, onFileText } = makeTreeCollector();
  const result = plan(tree, data, { keepUnchangedText: false, onFileText });
  return finalizeTreeCheck(tree, data, result, packageJsonTexts, publicNameHits);
}

export async function checkTreeAsync(
  tree: string,
  data: Loaded = loadData(),
): Promise<CheckResult> {
  const { packageJsonTexts, publicNameHits, onFileText } = makeTreeCollector();
  const result = await planAsync(tree, data, { keepUnchangedText: false, onFileText });
  return finalizeTreeCheck(tree, data, result, packageJsonTexts, publicNameHits);
}

/** `brotli`: the file is a baked layer's `.br` (stage-engine-bundle), read as the bytes it decodes to. */
function readText(abs: string, brotli = false): string | undefined {
  const stored = NodeFS.readFileSync(abs);
  const bytes = brotli ? NodeZlib.brotliDecompressSync(stored) : stored;
  const limit = Math.min(bytes.length, 8000);
  for (let i = 0; i < limit; i++) if (bytes[i] === 0) return undefined;
  return bytes.toString("utf8");
}

// --dist: the built layer

/** Literals the shipped layer may carry: the live-install guard, legacy readers, and pinned third-party bytes. */
const DIST_ALLOWED: ReadonlyArray<RegExp> = [
  /^\/?\.t3$/,
  /^\/\.t3\/worktrees\/$/,
  /^"?T3CODE_(?:CLI_PATH|THREAD_ID|DESKTOP_HOST_SCOPE|HOME|PORT|HOST|LAN)"?$/,
  /^T3CODE_$/,
  /^t3-code(?:-direct)?$/,
  /^t3_code(?:_direct)?$/,
  /^t3code$/,
  /^t3_\$?$/,
  /^t3_session$/,
  /^t3-thread$/,
  /^t3-citation(?::(?:\/\/)?)?$/,
  // The legacy MCP app output key, also as the property read a minified server makes of it.
  // The receiver is a plain identifier, never one that names the brand (`t3code.t3McpApp`,
  // `pingdotgg.t3McpApp`).
  /^(?:(?:(?![\w$]*(?:[Tt]3|[Pp][Ii][Nn][Gg][Dd][Oo][Tt][Gg][Gg]))[A-Za-z_$][\w$]*)?\??\.)?t3McpApp$/,
  /^t3\.backgroundActivity\.clientId$/,
  /^t3code:(?:analytics-device-id|snap-shot-setup-resume:v1|connection-runtime|cloud-auth|project-favicons)$/,
  /^t3-acp-registry-icons-v1$/,
  /^mcp__claude_ai_T3_Code$/,
  /^refs\/t3\/$/,
  /^t3-(?:chat|chat-dark|grove|ocean|ember|iris)$/,
  /^t3_write_pty$/,
  // Third-party bytes: base64("OpenAI") in secret detector, pdf/office ASCII85 stream.
  /^T3BlbkFJ$/,
  /^yT3Dt$/,
];

/**
 * Pinned third-party esbuild chunk in `pele@1.8.0` (`dist/esm/chunks/T3PCR2KE.js`, C4 diagram).
 * Exempted strictly by exact relative asset path and normalized SHA-256 content digest; never by
 * wildcard parent path or arbitrary suffix.
 */
const PINNED_PELE_CHUNK = {
  id: "T3PCR2KE",
  relPath: /^(?:server\/apps\/server\/dist\/)?client\/assets\/(T3PCR2KE-([A-Za-z0-9_-]{8})\.js)$/,
  manifestRelPath: /^(?:server\/apps\/server\/dist\/)?client\/\.vite\/manifest\.json$/,
  clientAssetJsRelPath: /^(?:server\/apps\/server\/dist\/)?client\/assets\/[^/]+\.js$/,
  siblingImportPattern:
    /(from"\.\/(?:77XECAW3|N3JZAHOW|5B3SVYGG|DKTLEL5E|5N7A7DKN|ABYRPUBD|lazy))-[A-Za-z0-9_-]{8}(\.js")/g,
  sourceTokens: new Set([
    "_modules/.pnpm/pele@1.8.0/node_modules/pele/dist/esm/chunks/T3PCR2KE.js",
    "../../node_modules/.pnpm/pele@1.8.0/node_modules/pele/dist/esm/chunks/T3PCR2KE.js",
    "node_modules/.pnpm/pele@1.8.0/node_modules/pele/dist/esm/chunks/T3PCR2KE.js",
  ]),
  normalizedSha256: "7642c5587f03dd01149b8247b82d0325454e4a7bb3e0f92b2559f8abed26a2f1",
} as const;

const VITE_ASSET_CHUNK_FILENAME =
  /^(.+)-([A-Za-z0-9_-]{8})(\.(?:m?js|cjs|css|wasm|png|svg|woff2?|ttf|mp3|bcmap)(?:\.map)?)$/;
// Nabla: a built web bundle (checkBundle) keeps its chunks in its own `assets/`.
const BUNDLER_CHUNK_REL_PATH =
  /^(?:server\/apps\/server\/dist\/(?:[^/]+\.mjs|client\/assets\/[^/]+)|(?:client\/)?assets\/[^/]+)$/;
const ALLOWED_ASSET_REF_DIRS = new Set(["", ".", "assets", "./assets", "/assets"]);

function isPlausibleViteHash(hash: string): boolean {
  // Base64url hashes hold `_` and `-`, so `Mf_t3ACG` and `Ab_t3-9Q` are chance; `t3` running
  // into a word the brand uses (`Ab_t3App`, `t3code12`, `x-t3-chat`) or closing the hash after
  // a separator (`abcde_t3`) is a name passed off as one.
  if (/pingdotgg|t3[_-]?(?:code|tools|chat|mcp|app|dir|session|thread)|[_-]t3$/i.test(hash)) {
    return false;
  }
  return /[0-9]/.test(hash) || (/[a-z]/.test(hash) && /[A-Z]/.test(hash));
}

interface VerifiedPeleChunk {
  readonly rel: string;
  /** The one stored file whose own bytes matched; a `.br` or plain sibling never shares it. */
  readonly shown: string;
  readonly file: string;
}

/** The pinned chunk's digest: its text with sibling-import hashes and its map name made neutral. */
export function normalizedPeleChunkSha256(text: string, file: string): string {
  const normalized = text
    .replace(PINNED_PELE_CHUNK.siblingImportPattern, "$1-<hash>$2")
    .replace(`//# sourceMappingURL=${file}.map`, "//# sourceMappingURL=T3PCR2KE-<hash>.js.map");
  return NodeCrypto.createHash("sha256").update(normalized, "utf8").digest("hex");
}

function verifyPinnedPeleChunk(
  stored: {
    readonly rel: string;
    readonly shown: string;
    readonly abs: string;
    readonly brotli: boolean;
  },
  pinnedSha256: string,
): VerifiedPeleChunk | undefined {
  const match = PINNED_PELE_CHUNK.relPath.exec(stored.rel);
  if (!match) return undefined;
  const [, file, hash] = match;
  if (!file || !hash || !isPlausibleViteHash(hash)) return undefined;
  const text = readText(stored.abs, stored.brotli);
  if (text === undefined) return undefined;
  return normalizedPeleChunkSha256(text, file) === pinnedSha256
    ? { rel: stored.rel, shown: stored.shown, file }
    : undefined;
}

function isPinnedPeleChunkToken(
  rel: string,
  shown: string,
  literal: string,
  verifiedPeleChunk: VerifiedPeleChunk | undefined,
): boolean {
  if (verifiedPeleChunk === undefined) return false;
  const clean = literal.replace(/^"+|"+$/g, "");
  if (PINNED_PELE_CHUNK.manifestRelPath.test(rel)) {
    return (
      clean === PINNED_PELE_CHUNK.id ||
      clean === `assets/${verifiedPeleChunk.file}` ||
      PINNED_PELE_CHUNK.sourceTokens.has(clean)
    );
  }
  if (shown === verifiedPeleChunk.shown) {
    return clean === `${verifiedPeleChunk.file}.map`;
  }
  if (PINNED_PELE_CHUNK.clientAssetJsRelPath.test(rel)) {
    return clean === `./${verifiedPeleChunk.file}` || clean === `assets/${verifiedPeleChunk.file}`;
  }
  return false;
}

function stripViteAssetHash(
  baseName: string,
): { readonly stemAndExt: string; readonly hash: string } | undefined {
  if (baseName.includes("/")) return undefined;
  const match = VITE_ASSET_CHUNK_FILENAME.exec(baseName);
  if (!match) return undefined;
  const [, stem, hash, ext] = match;
  if (!stem || !hash || !ext) return undefined;
  if (!isPlausibleViteHash(hash)) return undefined;
  return { stemAndExt: `${stem}${ext}`, hash };
}

function hasDisallowedDistPath(
  rel: string,
  shown: string,
  verifiedPeleChunk: VerifiedPeleChunk | undefined,
): boolean {
  const parts = rel.split("/");
  const dirs = parts.slice(0, -1);
  const base = parts.at(-1) ?? "";
  if (dirs.some((dir) => hasTrigger(dir))) return true;
  if (verifiedPeleChunk !== undefined && shown === verifiedPeleChunk.shown) return false;
  if (!hasTrigger(base)) return false;
  if (!BUNDLER_CHUNK_REL_PATH.test(rel)) return true;
  const stripped = stripViteAssetHash(base);
  return stripped === undefined || hasTrigger(stripped.stemAndExt);
}

function isBundlerHashedAssetRef(token: string): boolean {
  const clean = token.replace(/^"+|"+$/g, "");
  const parts = clean.split("/");
  const base = parts.at(-1);
  if (!base) return false;
  const dirs = parts.slice(0, -1);
  if (dirs.some((dir) => hasTrigger(dir))) return false;
  if (!ALLOWED_ASSET_REF_DIRS.has(dirs.join("/"))) return false;
  const stripped = stripViteAssetHash(base);
  return stripped !== undefined && !hasTrigger(stripped.stemAndExt);
}

function isDistBase64Blob(token: string): boolean {
  if (token.length < 24 || !/^[A-Za-z0-9+/=]+$/.test(token)) return false;
  if (/t3code|t3tools|pingdotgg/i.test(token)) return false;
  return (token.match(/[0-9]/g)?.length ?? 0) >= 3 && /[a-z]/.test(token) && /[A-Z]/.test(token);
}

const DIST_BARE_JS_EXT = /\.(?:mjs|js)$/;
const DIST_BARE_UNPREFIXED = /^(?:[A-Za-z_$][\w$]*\.)?[tT]3(?:[.(,;:)=]|$)/;
// `-` and `/` are word characters of the scan, so a subtraction or a division (`n.top-t3`, `n.width/t3`) stays one token.
const DIST_BARE_COLON_JS = /^[A-Za-z0-9_$./-]*(?::[A-Za-z0-9_$./-]*)+$/;
const DIST_BARE_IDENT_JS = /^[A-Za-z0-9_$./-]+$/;
// An operator right before a minified identifier (`now()-T3<x`) joins the token; the lexer still has to see an identifier there.
const DIST_BARE_OPERATOR_PREFIX = /^[-+*/%<>=!&|^~?]+/;
const DIST_BARE_MINIFIED_IDENT = /^[tT]3[A-Za-z$]?$/;
const DIST_BARE_SPREAD_BEFORE = /\.\.\.(?:[A-Za-z_$][\w$]*\.)*$/;
const DIST_BARE_UPSTREAM_GUARD =
  /\/\/|t3(?:code|tools|chat|mcp|[_-])|(?:^|[^A-Za-z0-9_$])t3\.(?:codes|chat|gg|tools)(?:$|[^A-Za-z0-9_$])|pingdotgg/i;
const DIST_BARE_SPREAD_UPSTREAM_GUARD =
  /\/\/|t3(?:code|tools|chat|mcp|_|-(?:code|tools|chat|mcp|dir))|(?:^|[^A-Za-z0-9_$])t3\.(?:codes|chat|gg|tools)(?:$|[^A-Za-z0-9_$])|pingdotgg/i;

/** The app's own list of notices, in a bundle or a layer. */
const NOTICES_REL_PATH =
  /^(?:server\/apps\/server\/dist\/)?(?:client\/)?third-party-licenses\.json$/;

/** That list without its one entry for the upstream: the credit (K1) belongs there, and only there. */
function withoutUpstreamCredit(rel: string, text: string): string {
  if (!NOTICES_REL_PATH.test(rel)) return text;
  let list: { entries?: ReadonlyArray<{ name?: string; sourceUrl?: string }> };
  try {
    list = JSON.parse(text);
  } catch {
    return text;
  }
  const entries = Array.isArray(list.entries) ? list.entries : [];
  const credit = entries.findIndex(
    ({ name, sourceUrl }) =>
      name === "T3 Code" && sourceUrl === "https://github.com/pingdotgg/t3code",
  );
  return credit < 0 ? text : JSON.stringify({ ...list, entries: entries.toSpliced(credit, 1) });
}

interface JsLexCache {
  parsed: boolean;
  spans: ReadonlyArray<Span>;
}

function isExactBareJsIdentAt(
  rel: string,
  text: string,
  index: number,
  cache: JsLexCache,
): boolean {
  if (!DIST_BARE_JS_EXT.test(rel)) return false;
  if (!cache.parsed) {
    const lexed = lexDistJs(rel, text);
    cache.parsed = true;
    cache.spans = lexed.error ? [] : lexed.spans;
  }
  let lo = 0;
  let hi = cache.spans.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1;
    const span = cache.spans[mid]!;
    if (span.end <= index) lo = mid + 1;
    else if (span.start > index) hi = mid - 1;
    else {
      return (
        span.ctx === "IDENT" &&
        span.start === index &&
        span.end >= index + 2 &&
        span.end <= index + 3 &&
        DIST_BARE_MINIFIED_IDENT.test(text.slice(span.start, span.end))
      );
    }
  }
  return false;
}

function isDistBareMinifiedIdentifier(
  rel: string,
  text: string,
  token: string,
  index: number,
  literal: string,
  jsLexCache: JsLexCache,
): boolean {
  if (token.startsWith("...")) {
    return (
      !DIST_BARE_SPREAD_UPSTREAM_GUARD.test(token) &&
      DIST_BARE_SPREAD_BEFORE.test(text.slice(Math.max(0, index - 64), index)) &&
      isExactBareJsIdentAt(rel, text, index, jsLexCache)
    );
  }
  // `Math.max(0,t3-1)`: a subtraction from a minified name reads like `t3-…`. Only the lexer can tell, so the shortcuts below do not count for it.
  const subtraction = DIST_BARE_UPSTREAM_GUARD.test(token);
  if (subtraction && DIST_BARE_SPREAD_UPSTREAM_GUARD.test(token)) return false;
  if (token.includes(":")) {
    return DIST_BARE_COLON_JS.test(token) && isExactBareJsIdentAt(rel, text, index, jsLexCache);
  }
  return (
    (!subtraction && (DIST_BARE_UNPREFIXED.test(token) || /^[tT]3$/.test(literal))) ||
    (DIST_BARE_IDENT_JS.test(token.replace(DIST_BARE_OPERATOR_PREFIX, "")) &&
      isExactBareJsIdentAt(rel, text, index, jsLexCache))
  );
}

export function checkDist(
  layer: string,
  classifyOnly: boolean,
  pinnedPeleSha256: string = PINNED_PELE_CHUNK.normalizedSha256,
): CheckResult {
  return checkBuilt(layer, ["server/apps/server/dist", "client"], classifyOnly, pinnedPeleSha256);
}

/** Nabla: a built web bundle (Nabla's `frontend/dist`, D685 Milestone 3) by the rules of a layer's client. */
export function checkBundle(dir: string): CheckResult {
  return checkBuilt(dir, ["."], false, PINNED_PELE_CHUNK.normalizedSha256);
}

function checkBuilt(
  layer: string,
  rootNames: ReadonlyArray<string>,
  classifyOnly: boolean,
  pinnedPeleSha256: string,
): CheckResult {
  const failures: string[] = [];
  const notes: string[] = [];
  const kinds: Record<string, number> = {};
  const walk = (dir: string): string[] =>
    NodeFS.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
      const abs = NodePath.join(dir, entry.name);
      if (entry.isDirectory())
        return entry.name === "node_modules" && dir !== layer ? [] : walk(abs);
      return [abs];
    });
  const roots = rootNames
    .map((root) => NodePath.join(layer, root))
    .filter((root) => NodeFS.existsSync(root));
  // A baked layer stores client scripts as `<file>.br`: each is checked as the file it decodes
  // to, under its name without `.br`, so a layer reads the same before and after that step.
  const files = roots.flatMap((root) =>
    walk(root).map((abs) => {
      const shown = NodePath.relative(layer, abs).replaceAll("\\", "/");
      const brotli = shown.endsWith(".br");
      return { abs, shown, brotli, rel: brotli ? shown.slice(0, -".br".length) : shown };
    }),
  );
  // The bake replaces a file with its `.br`, so one name stored both ways is not a layer it made.
  const storedAs = new Map<string, number>();
  for (const { rel } of files) storedAs.set(rel, (storedAs.get(rel) ?? 0) + 1);
  for (const { rel, shown, brotli } of files) {
    if (brotli && (storedAs.get(rel) ?? 0) > 1) {
      failures.push(`file name: ${shown} (${rel} is stored too)`);
    }
  }
  let verifiedPeleChunk: VerifiedPeleChunk | undefined;
  for (const stored of files) {
    verifiedPeleChunk = verifyPinnedPeleChunk(stored, pinnedPeleSha256);
    if (verifiedPeleChunk !== undefined) break;
  }
  for (const { abs, rel, shown, brotli } of files) {
    if (hasDisallowedDistPath(rel, shown, verifiedPeleChunk)) {
      failures.push(`file name: ${shown}`);
    }
    if (!/\.(?:mjs|js|css|html|json|map)$/.test(rel) || rel.endsWith(".map")) continue;
    const stored = readText(abs, brotli);
    const text = stored === undefined ? undefined : withoutUpstreamCredit(rel, stored);
    if (text === undefined || !hasTrigger(text)) continue;
    const jsLexCache: JsLexCache = { parsed: false, spans: [] };
    for (const { token, index } of triggerTokenMatches(text)) {
      const literal = /live T3 Code/.test(token)
        ? "live T3 Code"
        : token.replace(/^[^A-Za-z0-9_.$@"/-]+|[^A-Za-z0-9_$"/-]+$/g, "");
      let kind: string;
      if (
        DIST_ALLOWED.some((re) => re.test(literal) || re.test(literal.replace(/"/g, ""))) ||
        isPinnedPeleChunkToken(rel, shown, literal, verifiedPeleChunk) ||
        isBundlerHashedAssetRef(literal) ||
        isDistBase64Blob(literal)
      )
        kind = "allowed";
      else if (isDistBareMinifiedIdentifier(rel, text, token, index, literal, jsLexCache))
        kind = "DIST-BARE";
      else kind = "upstream";
      kinds[kind] = (kinds[kind] ?? 0) + 1;
      if (kind === "upstream") {
        if (failures.length < 200) failures.push(`${shown}: ${token}`);
      }
    }
  }
  notes.push(`token kinds ${JSON.stringify(kinds)}`);
  return { ok: classifyOnly ? true : failures.length === 0, failures, notes };
}

async function main(argv: ReadonlyArray<string>) {
  const arg = (name: string) => {
    const at = argv.indexOf(name);
    return at === -1 ? undefined : argv[at + 1];
  };
  const dist = arg("--dist");
  const bundle = arg("--bundle");
  const result = dist
    ? checkDist(NodePath.resolve(dist), argv.includes("--classify-only"))
    : bundle
      ? checkBundle(NodePath.resolve(bundle))
      : await checkTreeAsync(NodePath.resolve(arg("--tree") ?? process.cwd()));
  for (const note of result.notes) console.log(note);
  for (const failure of result.failures.slice(0, 300)) console.log(failure);
  console.log(
    result.ok ? "rebrand check: pass" : `rebrand check: FAIL (${result.failures.length})`,
  );
  process.exitCode = result.ok ? 0 : 1;
}

if (import.meta.main) await main(process.argv.slice(2));

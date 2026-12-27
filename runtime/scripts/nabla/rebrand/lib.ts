// @effect-diagnostics nodeBuiltinImport:off - a standalone codemod over the files of a git tree
// 재명명 코드모드의 순수 핵심: f(path, bytes). 시계 · 환경 변수 · 네트워크를 읽지 않는다.
// 규칙은 전부 map.json · allow.json 의 데이터이고, 이 파일은 그 데이터를 문맥별로 적용하는 엔진이다.
import * as NodeModule from "node:module";
import { TRIGGER, hasQuickTrigger, hasTrigger } from "./trigger.ts";

const require = NodeModule.createRequire(import.meta.url);
// oxc-parser 는 map.json.lexer 가 고정한 판이어야 한다(시험이 설치본과 맞춰 본다).
const oxc = require("oxc-parser") as {
  parseSync: (
    file: string,
    source: string,
    options?: Record<string, unknown>,
  ) => {
    program: unknown;
    comments: ReadonlyArray<{ type: "Line" | "Block"; start: number; end: number }>;
    errors: ReadonlyArray<{ message: string }>;
  };
};

export type Ctx = "IDENT" | "STRING" | "PROSE" | "REGEX" | "TEXT" | "PATH" | "CODE";

export interface Rule {
  readonly id: string;
  /** 4.1 단계 4 의 우선순위 (3 예외, 5 문맥, 6 URL, 7 문구, 8 공유 이름, 9 대문자, 10 식별자). */
  readonly cls: number;
  readonly ctx: ReadonlyArray<Ctx> | "shared" | "all" | "text";
  readonly re: string;
  readonly to: string;
  /** 포크 소유 글(포크 glob · `Nabla:` 표지 줄)에서 쓰는 출력. 없으면 `to`. */
  readonly toFork?: string;
  readonly paths?: ReadonlyArray<string>;
  readonly notPaths?: ReadonlyArray<string>;
  /** 줄 단위 앵커: 이 정규식에 맞는 줄 안에서만 적용한다(사전 점유 단계에서 처리). */
  readonly line?: string;
  /** 왼쪽 문맥: 일치 바로 앞의 원문(최대 120자)이 이 정규식에 맞아야 한다(Effect 서비스 키의 `>()("` 등). */
  readonly before?: string;
  readonly examples?: ReadonlyArray<readonly [string, string]>;
}

export interface DotT3Row {
  readonly id: string;
  readonly paths: ReadonlyArray<string>;
  readonly notPaths?: ReadonlyArray<string>;
  readonly line: string;
  readonly to: string;
  readonly count?: number;
}

export interface TestdataRow {
  readonly id: string;
  readonly path: string;
  readonly line: string;
  readonly within?: { readonly start: string; readonly end: string };
  readonly count?: number;
}

export interface Fold {
  readonly id: string;
  readonly old: ReadonlyArray<string>;
  readonly to: string;
  readonly proof: string;
}

export interface RebrandMap {
  readonly version: number;
  readonly lexer: { readonly name: string; readonly version: string };
  readonly formatter: { readonly name: string; readonly version: string };
  readonly forkGlobs: ReadonlyArray<string>;
  readonly forkMarker: string;
  readonly rules: ReadonlyArray<Rule>;
  readonly paths: Readonly<Record<string, string>>;
  readonly dotT3: ReadonlyArray<DotT3Row>;
  readonly testdata: ReadonlyArray<TestdataRow>;
  readonly folds: ReadonlyArray<Fold>;
  readonly removedPackages: ReadonlyArray<string>;
  readonly lengthBudget: { readonly prefix: number; readonly max: number; readonly growth: number };
  readonly pathAllowedNabla: ReadonlyArray<string>;
  /** Words without a brand that rules still rename (the two unscoped internal packages). */
  readonly extraTriggers?: ReadonlyArray<string>;
}

export interface AllowEntry {
  readonly id: string;
  readonly scope: "fork" | "all" | "blob";
  readonly paths: ReadonlyArray<string>;
  /** 줄 전체에 앵커된 정규식. */
  readonly line?: string;
  /** 이 두 정규식 사이(시작 줄 포함, 끝 줄 포함)의 줄만 본다. */
  readonly within?: { readonly start: string; readonly end: string };
  readonly tokens?: ReadonlyArray<string>;
  /** 파일 전체(줄 · 토큰 구분 없이) 보호. */
  readonly wholeFile?: boolean;
  /** 이 문맥의 범위를 통째로 보호한다(가져오기 지정자는 빼고). 적용된 마이그레이션의 문자열용. */
  readonly protectCtx?: ReadonlyArray<Ctx>;
  readonly count?: number;
  readonly reason: string;
}

export interface AllowList {
  readonly classes: ReadonlyArray<{
    readonly id: string;
    readonly paths: ReadonlyArray<string>;
    readonly mode: "skip" | "patch" | "ledger";
    readonly reason: string;
  }>;
  readonly entries: ReadonlyArray<AllowEntry>;
  readonly license: { readonly path: string; readonly sha256: string };
  readonly ledgerMarker: string;
}

export interface Finding {
  readonly path: string;
  readonly line: number;
  readonly col: number;
  readonly ctx: Ctx;
  readonly token: string;
  readonly reason: string;
}

export interface FileResult {
  readonly text: string;
  readonly changed: boolean;
  readonly unclassified: ReadonlyArray<Finding>;
  readonly ruleCounts: Readonly<Record<string, number>>;
  readonly allowCounts: Readonly<Record<string, number>>;
  readonly parseError?: string;
}

// glob

const globCache = new Map<string, RegExp>();
export function globToRegExp(glob: string): RegExp {
  const cached = globCache.get(glob);
  if (cached) return cached;
  let re = "";
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i]!;
    if (c === "*") {
      if (glob[i + 1] === "*") {
        const slash = glob[i + 2] === "/";
        re += slash ? "(?:.*/)?" : ".*";
        i += slash ? 2 : 1;
      } else re += "[^/]*";
    } else if (c === "?") re += "[^/]";
    else if (c === "{") {
      const end = glob.indexOf("}", i);
      re += `(?:${glob
        .slice(i + 1, end)
        .split(",")
        .map((part) => part.replace(/[.+^$()|[\]\\]/g, "\\$&").replace(/\*/g, "[^/]*"))
        .join("|")})`;
      i = end;
    } else re += c.replace(/[.+^$()|[\]\\]/g, "\\$&");
  }
  const compiled = new RegExp(`^${re}$`);
  globCache.set(glob, compiled);
  return compiled;
}

export function matchesAny(path: string, globs: ReadonlyArray<string> | undefined): boolean {
  if (!globs) return false;
  return globs.some((glob) => globToRegExp(glob).test(path));
}

// triggers and look-alikes (K2-LOOKALIKE)

/** Recorded output (snapshots) shows what upstream-derived code prints, so it never takes the fork variant. */
const SNAPSHOT = /(?:^|\/)__snapshots__\/|\.snap$/;

function isHashRun(text: string, index: number): boolean {
  // the run is cut at `/`: a path's segments (`github.com/T3Tools/T3Code/pull/123`) are words, not one blob
  let start = index;
  let end = index;
  const runChar = /[A-Za-z0-9+=]/;
  while (start > 0 && runChar.test(text[start - 1]!)) start--;
  while (end < text.length && runChar.test(text[end]!)) end++;
  const run = text.slice(start, end);
  if (run.length < 24) return false;
  const digits = run.replace(/[^0-9]/g, "").length;
  return digits >= 3 && /[a-z]/.test(run) && /[A-Z]/.test(run);
}

const ESCAPE = /(?<!\\)((?:\\\\)*)(\\[nrt]|\\x1b\[[0-9;]*m|\\u001b\[[0-9;]*m|%2[Ff]|%3[Aa])/g;
/** Same length as the input, so match offsets stay valid; escapes become non-word characters. */
export function maskEscapes(segment: string): string {
  if (!segment.includes("\\") && !segment.includes("%")) return segment;
  return segment.replace(
    ESCAPE,
    (_, slashes: string, escape: string) => slashes + "\u0001".repeat(escape.length),
  );
}

function wordAround(text: string, index: number): string {
  let start = index;
  let end = index;
  const wordChar = /[@A-Za-z0-9_$.\-/:]/;
  while (start > 0 && wordChar.test(text[start - 1]!) && index - start < 60) start--;
  while (end < text.length && wordChar.test(text[end]!) && end - index < 60) end++;
  return text.slice(start, end);
}

// lexing into contexts

export interface Span {
  readonly start: number;
  readonly end: number;
  readonly ctx: Ctx;
}

const JS_EXT = /\.(?:ts|tsx|mts|cts|js|jsx|mjs|cjs)$/;
const JSON_EXT = /\.(?:json|jsonc|json5)$|(?:^|\/)(?:tsconfig[^/]*\.json|\.oxlintrc\.json)$/;
const MD_EXT = /\.(?:md|mdx)$/;

export function fileKind(path: string): "js" | "json" | "md" | "text" {
  if (/\.d\.ts$/.test(path) || JS_EXT.test(path)) return "js";
  if (JSON_EXT.test(path)) return "json";
  if (MD_EXT.test(path)) return "md";
  return "text";
}

function langFor(path: string): string {
  if (/\.(?:tsx)$/.test(path)) return "tsx";
  if (/\.(?:ts|mts|cts)$/.test(path)) return "ts";
  if (/\.(?:jsx)$/.test(path)) return "jsx";
  return "js";
}

export function lexJs(path: string, text: string): { spans: Span[]; error?: string } {
  const lang = langFor(path);
  const result = oxc.parseSync(path, text, { lang, sourceType: "unambiguous" });
  if (result.errors.length > 0) {
    // JSX in a .js file, or TS syntax a plain .js parse rejects: try the wider grammar once.
    const retry = oxc.parseSync(path, text, {
      lang: lang === "js" ? "jsx" : lang === "ts" ? "tsx" : lang,
      sourceType: "unambiguous",
    });
    if (retry.errors.length > 0) return { spans: [], error: result.errors[0]!.message };
    return { spans: collectJsSpans(text, retry) };
  }
  return { spans: collectJsSpans(text, result) };
}

/** Strict built-bundle JS lexing for `checkDist`: never retries as JSX and rejects semantic syntax errors (e.g. duplicate `const`). */
export function lexDistJs(path: string, text: string): { spans: Span[]; error?: string } {
  const result = oxc.parseSync(path, text, {
    lang: "js",
    sourceType: path.endsWith(".mjs") ? "module" : "unambiguous",
    showSemanticErrors: true,
  });
  if (result.errors.length > 0) return { spans: [], error: result.errors[0]!.message };
  return { spans: collectJsSpans(text, result) };
}

function collectJsSpans(
  text: string,
  result: {
    program: unknown;
    comments: ReadonlyArray<{ type: "Line" | "Block"; start: number; end: number }>;
  },
): Span[] {
  const spans: Span[] = [];
  const seen = new Set<string>();
  const push = (start: number, end: number, ctx: Ctx) => {
    if (end <= start) return;
    const key = `${start}:${end}`;
    if (seen.has(key)) return;
    seen.add(key);
    spans.push({ start, end, ctx });
  };
  const stack: unknown[] = [result.program];
  while (stack.length > 0) {
    const node = stack.pop();
    if (Array.isArray(node)) {
      for (const child of node) stack.push(child);
      continue;
    }
    if (!node || typeof node !== "object") continue;
    const n = node as Record<string, unknown> & { type?: string; start?: number; end?: number };
    if (typeof n.type === "string" && typeof n.start === "number" && typeof n.end === "number") {
      switch (n.type) {
        case "Identifier":
        case "JSXIdentifier":
        case "PrivateIdentifier": {
          // a TS parameter's Identifier spans its type annotation too: take the name only
          const name = typeof n.name === "string" ? n.name : "";
          const at = n.type === "PrivateIdentifier" ? n.start + 1 : n.start;
          if (name && text.startsWith(name, at)) push(at, at + name.length, "IDENT");
          else if (name) {
            const found = text.indexOf(name, at);
            if (found !== -1 && found < n.end) push(found, found + name.length, "IDENT");
          }
          break;
        }
        case "Literal": {
          const raw = text.slice(n.start, n.end);
          if (n.regex && typeof n.regex === "object") {
            const lastSlash = raw.lastIndexOf("/");
            push(n.start + 1, n.start + lastSlash, "REGEX");
          } else if (raw.startsWith('"') || raw.startsWith("'")) {
            push(n.start + 1, n.end - 1, "STRING");
          }
          break;
        }
        case "TemplateElement": {
          const raw = text.slice(n.start, n.end);
          const head = raw.startsWith("`") || raw.startsWith("}") ? 1 : 0;
          const tail = raw.endsWith("${") ? 2 : raw.endsWith("`") ? 1 : 0;
          push(n.start + head, n.end - tail, "STRING");
          break;
        }
        case "JSXText":
          push(n.start, n.end, "PROSE");
          break;
        default:
          break;
      }
    }
    for (const key in n) {
      if (key === "parent") continue;
      const value = n[key];
      if (value && typeof value === "object") stack.push(value);
    }
  }
  for (const comment of result.comments) {
    push(comment.start + 2, comment.type === "Block" ? comment.end - 2 : comment.end, "PROSE");
  }
  spans.sort((a, b) => a.start - b.start || a.end - b.end);
  return spans;
}

export function lexJson(path: string, text: string): Span[] {
  const spans: Span[] = [];
  const re = /"(?:[^"\\\n]|\\.)*"|\/\/[^\n]*|\/\*[\s\S]*?\*\//g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    if (m[0].startsWith('"'))
      spans.push({ start: m.index + 1, end: m.index + m[0].length - 1, ctx: "STRING" });
    else
      spans.push({
        start: m.index + 2,
        end: m.index + m[0].length - (m[0].startsWith("/*") ? 2 : 0),
        ctx: "PROSE",
      });
  }
  return spans;
}

export function lexMarkdown(text: string): Span[] {
  const spans: Span[] = [];
  let pos = 0;
  const fence = /^( {0,3})(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:\n {0,3}\2[`~]*[ \t]*(?=\n|$)|$)/gm;
  let m: RegExpExecArray | null;
  const proseRanges: Array<[number, number]> = [];
  while ((m = fence.exec(text))) {
    if (m.index > pos) proseRanges.push([pos, m.index]);
    spans.push({ start: m.index, end: m.index + m[0].length, ctx: "STRING" });
    pos = m.index + m[0].length;
  }
  if (pos < text.length) proseRanges.push([pos, text.length]);
  for (const [start, end] of proseRanges) {
    const chunk = text.slice(start, end);
    const code = /(`+)([^`]|[^`][\s\S]*?[^`])\1(?!`)/g;
    let last = 0;
    while ((m = code.exec(chunk))) {
      if (m.index > last) spans.push({ start: start + last, end: start + m.index, ctx: "PROSE" });
      const open = m[1]!.length;
      spans.push({
        start: start + m.index + open,
        end: start + m.index + m[0].length - open,
        ctx: "STRING",
      });
      last = m.index + m[0].length;
    }
    if (last < chunk.length) spans.push({ start: start + last, end: end, ctx: "PROSE" });
  }
  spans.sort((a, b) => a.start - b.start);
  return spans;
}

// rule compilation

const SHARED: ReadonlyArray<Ctx> = ["STRING", "PROSE", "TEXT", "REGEX", "PATH"];
const TEXTUAL: ReadonlyArray<Ctx> = ["STRING", "PROSE", "TEXT"];
const ALL: ReadonlyArray<Ctx> = ["IDENT", "STRING", "PROSE", "TEXT", "REGEX", "PATH"];

export function ruleContexts(rule: Rule): ReadonlyArray<Ctx> {
  if (rule.ctx === "shared") return SHARED;
  if (rule.ctx === "text") return TEXTUAL;
  if (rule.ctx === "all") return ALL;
  return rule.ctx;
}

interface Compiled {
  readonly regex: RegExp;
  readonly slots: ReadonlyArray<{
    readonly rule: Rule;
    readonly group: number;
    readonly groups: number;
  }>;
}

function groupCount(source: string): number {
  return new RegExp(`${source}|`).exec("")!.length - 1;
}

const compiledCache = new Map<string, Compiled>();

function compile(rules: ReadonlyArray<Rule>): Compiled {
  const key = rules.map((rule) => rule.id).join("\u0000");
  const cached = compiledCache.get(key);
  if (cached) return cached;
  const slots: Array<{ rule: Rule; group: number; groups: number }> = [];
  let group = 1;
  const parts: string[] = [];
  for (const rule of rules) {
    const inner = groupCount(rule.re);
    parts.push(`(${rule.re})`);
    slots.push({ rule, group, groups: inner });
    group += 1 + inner;
  }
  const compiled = { regex: new RegExp(parts.join("|"), "g"), slots };
  compiledCache.set(key, compiled);
  return compiled;
}

function expand(template: string, match: RegExpExecArray, base: number): string {
  return template.replace(/\$(\d)/g, (_, digit: string) => match[base + Number(digit)] ?? "");
}

// the per-file function

export interface Data {
  readonly map: RebrandMap;
  readonly allow: AllowList;
}

interface Claim {
  readonly start: number;
  readonly end: number;
  readonly to: string;
  readonly id: string;
}

function lineRanges(text: string): Array<[number, number]> {
  const ranges: Array<[number, number]> = [];
  let start = 0;
  for (;;) {
    const nl = text.indexOf("\n", start);
    if (nl === -1) {
      ranges.push([start, text.length]);
      break;
    }
    ranges.push([start, nl]);
    start = nl + 1;
  }
  return ranges;
}

function stripCr(line: string): string {
  return line.endsWith("\r") ? line.slice(0, -1) : line;
}

export function isForkPath(path: string, map: RebrandMap): boolean {
  return matchesAny(path, map.forkGlobs);
}

export function classOf(path: string, allow: AllowList): AllowList["classes"][number] | undefined {
  return allow.classes.find((cls) => matchesAny(path, cls.paths));
}

export function isBinary(bytes: Uint8Array): boolean {
  const limit = Math.min(bytes.length, 8000);
  for (let i = 0; i < limit; i++) if (bytes[i] === 0) return true;
  return false;
}

export interface FileOptions {
  /** 스냅샷 실행에서는 `fork` 범위 허용 항목을 무시한다. */
  readonly snapshot?: boolean;
}

const DOT_T3_RE = /(?<![A-Za-z0-9_$.)\]-])\.t3(?![A-Za-z0-9_]|\\\.)/g;

function escapeRegexLiteral(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

interface CompiledAllowEntry {
  readonly entry: AllowEntry;
  readonly lineRe?: RegExp;
  readonly startRe?: RegExp;
  readonly endRe?: RegExp;
}

interface AllowCache {
  readonly entries: ReadonlyArray<CompiledAllowEntry>;
  readonly wholeFileEntries: ReadonlyArray<AllowEntry>;
  readonly protectCtxEntries: ReadonlyArray<AllowEntry>;
}

const allowCache = new WeakMap<AllowList, AllowCache>();

function getAllowCache(allow: AllowList): AllowCache {
  const cached = allowCache.get(allow);
  if (cached) return cached;
  const entries: CompiledAllowEntry[] = [];
  const wholeFileEntries: AllowEntry[] = [];
  const protectCtxEntries: AllowEntry[] = [];
  for (const entry of allow.entries) {
    if (entry.wholeFile) wholeFileEntries.push(entry);
    if (entry.protectCtx) protectCtxEntries.push(entry);
    entries.push({
      entry,
      ...(entry.line ? { lineRe: new RegExp(`^(?:${entry.line})$`) } : {}),
      ...(entry.within
        ? {
            startRe: new RegExp(entry.within.start),
            endRe: new RegExp(entry.within.end),
          }
        : {}),
    });
  }
  const built: AllowCache = { entries, wholeFileEntries, protectCtxEntries };
  allowCache.set(allow, built);
  return built;
}

interface CompiledTestdataRow {
  readonly row: TestdataRow;
  readonly lineRe: RegExp;
  readonly startRe?: RegExp;
  readonly endRe?: RegExp;
}

interface CompiledLineRule {
  readonly rule: Rule;
  readonly lineRe: RegExp;
  readonly re: RegExp;
}

interface CompiledDotT3Row {
  readonly row: DotT3Row;
  readonly lineRe: RegExp;
}

interface CompiledBeforeRule {
  readonly rule: Rule;
  readonly ctxs: ReadonlyArray<Ctx>;
  readonly re: RegExp;
  readonly left: RegExp;
}

interface MapCache {
  readonly sortedPathKeys: ReadonlyArray<string>;
  readonly extraTriggers: ReadonlyArray<string>;
  /**
   * When every rule that can fire without a brand trigger (`t3`/`pingdotgg`) is anchored at the
   * start of a `STRING` span (`^...`), an `extraTriggers` word can only match in raw file text
   * right after `"`, `'`, `` ` ``, `}`, or at index 0.
   */
  readonly extraStringStartRe?: RegExp;
  readonly testdataByPath: ReadonlyMap<string, ReadonlyArray<CompiledTestdataRow>>;
  readonly lineRules: ReadonlyArray<CompiledLineRule>;
  readonly dotT3: ReadonlyArray<CompiledDotT3Row>;
  readonly beforeRules: ReadonlyArray<CompiledBeforeRule>;
  readonly rulesByCtx: ReadonlyMap<Ctx, ReadonlyArray<Rule>>;
}

const mapCache = new WeakMap<RebrandMap, MapCache>();

function getMapCache(map: RebrandMap): MapCache {
  const cached = mapCache.get(map);
  if (cached) return cached;
  const sortedPathKeys = Object.keys(map.paths).sort((a, b) => b.length - a.length);
  const extraTriggers = map.extraTriggers ?? [];
  let extraStringStartRe: RegExp | undefined;
  if (extraTriggers.length > 0) {
    const nonBrandRules = map.rules.filter((rule) => !/t3|pingdotgg/i.test(rule.re));
    const allStringStart =
      nonBrandRules.length > 0 &&
      nonBrandRules.every(
        (rule) =>
          rule.line === undefined &&
          rule.before === undefined &&
          rule.re.startsWith("^") &&
          ruleContexts(rule).every((ctx) => ctx === "STRING"),
      );
    if (allStringStart) {
      extraStringStartRe = new RegExp(
        `(?:^|["'\`\\}])(?:${extraTriggers.map(escapeRegexLiteral).join("|")})`,
      );
    }
  }
  const testdataByPath = new Map<string, CompiledTestdataRow[]>();
  for (const row of map.testdata) {
    const list = testdataByPath.get(row.path) ?? [];
    list.push({
      row,
      lineRe: new RegExp(`^(?:${row.line})$`),
      ...(row.within
        ? {
            startRe: new RegExp(row.within.start),
            endRe: new RegExp(row.within.end),
          }
        : {}),
    });
    testdataByPath.set(row.path, list);
  }
  const lineRules: CompiledLineRule[] = [];
  const beforeRules: CompiledBeforeRule[] = [];
  const ctxBuckets = new Map<Ctx, Rule[]>();
  for (const ctx of ALL) ctxBuckets.set(ctx, []);
  for (const rule of map.rules) {
    if (rule.line !== undefined) {
      if (rule.cls <= 4) {
        lineRules.push({
          rule,
          lineRe: new RegExp(`^(?:${rule.line})$`),
          re: new RegExp(rule.re, "g"),
        });
      }
      continue;
    }
    if (rule.before !== undefined) {
      beforeRules.push({
        rule,
        ctxs: ruleContexts(rule),
        re: new RegExp(rule.re, "g"),
        left: new RegExp(`(?:${rule.before})$`),
      });
      continue;
    }
    for (const ctx of ruleContexts(rule)) {
      ctxBuckets.get(ctx)?.push(rule);
    }
  }
  for (const list of ctxBuckets.values()) list.sort((a, b) => a.cls - b.cls);
  const dotT3 = map.dotT3.map((row) => ({
    row,
    lineRe: new RegExp(`^(?:${row.line})$`),
  }));
  const built: MapCache = {
    sortedPathKeys,
    extraTriggers,
    ...(extraStringStartRe ? { extraStringStartRe } : {}),
    testdataByPath,
    lineRules,
    dotT3,
    beforeRules,
    rulesByCtx: ctxBuckets,
  };
  mapCache.set(map, built);
  return built;
}

export function rewriteFile(
  path: string,
  text: string,
  data: Data,
  options: FileOptions = {},
): FileResult {
  const { map, allow } = data;
  const ruleCounts: Record<string, number> = {};
  const allowCounts: Record<string, number> = {};
  const unclassified: Finding[] = [];
  const cls = classOf(path, allow);
  if (cls && cls.mode === "skip")
    return { text, changed: false, unclassified, ruleCounts, allowCounts };
  const mc = getMapCache(map);
  const ac = getAllowCache(allow);
  const extra = mc.extraTriggers;
  const hasExtra = (value: string) => extra.some((word) => value.includes(word));
  const hasBrandTrigger =
    hasQuickTrigger(text) && (hasTrigger(text) || hasTrigger(maskEscapes(text)));
  if (!hasBrandTrigger) {
    const hasCtxProtector = ac.protectCtxEntries.some(
      (entry) => matchesAny(path, entry.paths) && !(entry.scope === "fork" && options.snapshot),
    );
    const maybeExtra =
      extra.length > 0 &&
      (mc.extraStringStartRe && !hasCtxProtector
        ? mc.extraStringStartRe.test(text)
        : hasExtra(text));
    if (!maybeExtra) {
      // count entries anyway so a stale entry shows up as a count mismatch
      return {
        text,
        changed: false,
        unclassified,
        ruleCounts,
        allowCounts: countOnly(path, text, data, options),
      };
    }
  }

  const fork = isForkPath(path, map);
  const lines = lineRanges(text);
  const claims: Claim[] = [];
  const claimed = new Uint8Array(text.length);
  const claim = (start: number, end: number, to: string, id: string) => {
    for (let i = start; i < end; i++) if (claimed[i]) return;
    for (let i = start; i < end; i++) claimed[i] = 1;
    claims.push({ start, end, to, id });
    ruleCounts[id] = (ruleCounts[id] ?? 0) + 1;
  };

  // patch files: only `+` lines are rewritten, with phrase rules; context and `-` lines are protected
  const lineMask: Array<"normal" | "protect" | "patchplus"> = lines.map(() => "normal");
  if (cls && cls.mode === "patch") {
    lines.forEach(([s, e], i) => {
      const line = text.slice(s, e);
      lineMask[i] = line.startsWith("+") && !line.startsWith("+++") ? "patchplus" : "protect";
    });
  }
  if (cls && cls.mode === "ledger") {
    const markerLine = lines.findIndex(
      ([s, e]) => stripCr(text.slice(s, e)) === allow.ledgerMarker,
    );
    const protectEnd = markerLine === -1 ? lines.length : markerLine + 1;
    for (let i = 0; i < protectEnd; i++) lineMask[i] = "protect";
  }
  lines.forEach(([s, e], i) => {
    if (lineMask[i] === "protect") claim(s, e, text.slice(s, e), "protected:class");
  });

  // 1. protected spans (allow entries)
  for (const { entry, lineRe, startRe, endRe } of ac.entries) {
    if (!matchesAny(path, entry.paths)) continue;
    if (entry.scope === "fork" && options.snapshot) continue;
    if (entry.wholeFile) {
      claim(0, text.length, text, `allow:${entry.id}`);
      allowCounts[entry.id] = (allowCounts[entry.id] ?? 0) + 1;
      continue;
    }
    let inside = !entry.within;
    for (const [s, e] of lines) {
      const line = stripCr(text.slice(s, e));
      if (startRe && !inside && startRe.test(line)) inside = true;
      const active = inside;
      if (endRe && inside && endRe.test(line)) inside = false;
      if (!active) continue;
      if (lineRe && !lineRe.test(line)) continue;
      if (!entry.tokens && !entry.protectCtx) {
        claim(s, e, text.slice(s, e), `allow:${entry.id}`);
        allowCounts[entry.id] = (allowCounts[entry.id] ?? 0) + 1;
        continue;
      }
      if (!entry.tokens) continue;
      let hit = false;
      for (const token of entry.tokens ?? []) {
        let from = 0;
        for (;;) {
          const at = line.indexOf(token, from);
          if (at === -1) break;
          claim(s + at, s + at + token.length, token, `allow:${entry.id}`);
          hit = true;
          from = at + token.length;
        }
      }
      if (hit || !entry.tokens) allowCounts[entry.id] = (allowCounts[entry.id] ?? 0) + 1;
    }
  }

  // 2. TESTDATA lines: drop the digit 3 from each upstream token
  for (const { row, lineRe, startRe, endRe } of mc.testdataByPath.get(path) ?? []) {
    let inside = !row.within;
    for (const [s, e] of lines) {
      const line = stripCr(text.slice(s, e));
      if (startRe && !inside && startRe.test(line)) inside = true;
      const active = inside;
      if (endRe && inside && endRe.test(line)) inside = false;
      if (!active || !lineRe.test(line)) continue;
      TRIGGER.lastIndex = 0;
      let m: RegExpExecArray | null;
      while ((m = TRIGGER.exec(line))) {
        if (m[0] === "pingdotgg") continue;
        claim(s + m.index, s + m.index + 2, m[0][0]!, `testdata:${row.id}`);
      }
    }
  }

  // 3. line-anchored exceptions and 4. `.t3` site rows
  for (const { rule, lineRe, re } of mc.lineRules) {
    if (!applies(rule, path)) continue;
    for (const [s, e] of lines) {
      const line = stripCr(text.slice(s, e));
      if (!lineRe.test(line)) continue;
      re.lastIndex = 0;
      let m: RegExpExecArray | null;
      while ((m = re.exec(line))) {
        if (m[0].length === 0) {
          re.lastIndex++;
          continue;
        }
        claim(
          s + m.index,
          s + m.index + m[0].length,
          expand(fork && rule.toFork !== undefined ? rule.toFork : rule.to, m, 0),
          rule.id,
        );
      }
    }
  }
  for (const { row, lineRe } of mc.dotT3) {
    if (!matchesAny(path, row.paths) || matchesAny(path, row.notPaths)) continue;
    for (const [s, e] of lines) {
      const line = stripCr(text.slice(s, e));
      if (!lineRe.test(line)) continue;
      // not a member access or a spread (`foo().t3`, `...t3`): those are identifiers; not a host
      // label in a regular expression either (`preview\.t3\.codes`)
      DOT_T3_RE.lastIndex = 0;
      let m: RegExpExecArray | null;
      while ((m = DOT_T3_RE.exec(line)))
        claim(s + m.index, s + m.index + 3, row.to, `dotT3:${row.id}`);
    }
  }

  // 5-10. context rules over the lexed spans
  const kind = fileKind(path);
  let spans: Span[];
  let parseError: string | undefined;
  if (kind === "js") {
    const lexed = lexJs(path, text);
    spans = lexed.spans;
    parseError = lexed.error;
  } else if (kind === "json") spans = lexJson(path, text);
  else if (kind === "md") spans = lexMarkdown(text);
  else spans = [{ start: 0, end: text.length, ctx: "TEXT" }];
  if (parseError) {
    unclassified.push({
      path,
      line: 1,
      col: 1,
      ctx: "CODE",
      token: "",
      reason: `parse error: ${parseError}`,
    });
    return { text, changed: false, unclassified, ruleCounts, allowCounts, parseError };
  }

  const forkLine = (index: number) => {
    if (fork) return true;
    const range = lines.find(([s, e]) => index >= s && index <= e);
    return range ? text.slice(range[0], range[1]).includes(map.forkMarker) : false;
  };
  const patchPlusLine = (index: number) => {
    if (!cls || cls.mode !== "patch") return true;
    const li = lines.findIndex(([s, e]) => index >= s && index <= e);
    return li >= 0 && lineMask[li] === "patchplus";
  };

  const byCtx = new Map<Ctx, Compiled>();
  const compiledFor = (ctx: Ctx, phrasesOnly: boolean) => {
    const key = (phrasesOnly ? "P:" : "") + ctx;
    const cached = byCtx.get(key as Ctx);
    if (cached) return cached;
    const rules = (mc.rulesByCtx.get(ctx) ?? []).filter(
      (rule) => applies(rule, path) && (!phrasesOnly || rule.cls === 7),
    );
    const compiled = compile(rules);
    byCtx.set(key as Ctx, compiled);
    return compiled;
  };

  const edits: Claim[] = [...claims];
  let cursor = 0;
  const covered = new Uint8Array(text.length);
  for (const c of claims) for (let i = c.start; i < c.end; i++) covered[i] = 1;

  const ctxProtectors = ac.protectCtxEntries.filter(
    (entry) => matchesAny(path, entry.paths) && !(entry.scope === "fork" && options.snapshot),
  );
  const isImportSpecifier = (start: number) =>
    /(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*|\bvi\.mock\(\s*)["'`]$/.test(
      text.slice(Math.max(0, start - 40), start),
    );

  const beforeRules = mc.beforeRules.filter(({ rule }) => applies(rule, path));
  const runSpan = (start: number, end: number, ctx: Ctx) => {
    // escapes glued to a name (`\nT3CODE_X`, `\x1b[36mt3code`, `%2Ft3-connect`) count as a word
    // boundary, and an escape's own letter (`\t3m` is a tab and "3m") is never part of a name
    const rawSegment = text.slice(start, end);
    const segment = hasQuickTrigger(rawSegment) ? maskEscapes(rawSegment) : rawSegment;
    if (!hasTrigger(segment) && !hasExtra(segment)) return;
    const protector = ctxProtectors.find((entry) => entry.protectCtx!.includes(ctx));
    if (protector && !isImportSpecifier(start)) {
      for (let i = start; i < end; i++) covered[i] = 1;
      allowCounts[protector.id] = (allowCounts[protector.id] ?? 0) + 1;
      return;
    }
    const phrasesOnly = !!cls && cls.mode === "patch";
    for (const { rule, ctxs, re, left } of beforeRules) {
      if (!ctxs.includes(ctx)) continue;
      re.lastIndex = 0;
      let b: RegExpExecArray | null;
      while ((b = re.exec(segment))) {
        const abs = start + b.index;
        if (!left.test(text.slice(Math.max(0, abs - 120), abs))) continue;
        let blocked = false;
        for (let i = abs; i < abs + b[0].length; i++) if (claimed[i]) blocked = true;
        if (blocked) continue;
        for (let i = abs; i < abs + b[0].length; i++) {
          claimed[i] = 1;
          covered[i] = 1;
        }
        edits.push({ start: abs, end: abs + b[0].length, to: expand(rule.to, b, 0), id: rule.id });
        ruleCounts[rule.id] = (ruleCounts[rule.id] ?? 0) + 1;
      }
    }
    const compiled = compiledFor(ctx, phrasesOnly);
    if (compiled.slots.length > 0) {
      const regex = compiled.regex;
      regex.lastIndex = 0;
      let m: RegExpExecArray | null;
      while ((m = regex.exec(segment))) {
        if (m[0].length === 0) {
          regex.lastIndex++;
          continue;
        }
        const abs = start + m.index;
        let blocked = false;
        for (let i = abs; i < abs + m[0].length; i++)
          if (claimed[i]) {
            blocked = true;
            break;
          }
        if (blocked) {
          // a protected span inside this match: retry one character later
          regex.lastIndex = m.index + 1;
          continue;
        }
        if (!patchPlusLine(abs)) continue;
        // a look-alike inside a base64 or hash run (recorded signatures, ids) is never rewritten
        if (/^[A-Za-z]*T3/.test(m[0]) && isHashRun(text, abs + m[0].indexOf("T3"))) {
          regex.lastIndex = m.index + 1;
          continue;
        }
        const slot = compiled.slots.find((s) => m![s.group] !== undefined)!;
        const useFork =
          slot.rule.toFork !== undefined &&
          ctx === "PROSE" &&
          !SNAPSHOT.test(path) &&
          forkLine(abs);
        const to = expand(useFork ? slot.rule.toFork! : slot.rule.to, m, slot.group);
        edits.push({ start: abs, end: abs + m[0].length, to, id: slot.rule.id });
        ruleCounts[slot.rule.id] = (ruleCounts[slot.rule.id] ?? 0) + 1;
        for (let i = abs; i < abs + m[0].length; i++) covered[i] = 1;
      }
    }
    // unclassified: a trigger no rule, exception or protected span covered
    TRIGGER.lastIndex = 0;
    let t: RegExpExecArray | null;
    while ((t = TRIGGER.exec(segment))) {
      const abs = start + t.index;
      if (covered[abs]) continue;
      if (isHashRun(text, abs)) continue;
      if (!patchPlusLine(abs)) continue;
      const before = text.slice(0, abs);
      const lineNo = before.split("\n").length;
      const col = abs - before.lastIndexOf("\n");
      unclassified.push({
        path,
        line: lineNo,
        col,
        ctx,
        token: wordAround(text, abs),
        reason: "unclassified",
      });
    }
  };

  for (const span of spans) {
    if (span.start < cursor) continue;
    // code between spans: punctuation and keywords cannot hold a name, but look anyway
    if (span.start > cursor && kind === "js") runGap(cursor, span.start);
    runSpan(span.start, span.end, span.ctx);
    cursor = span.end;
  }
  if (kind === "js" && cursor < text.length) runGap(cursor, text.length);

  function runGap(start: number, end: number) {
    const segment = text.slice(start, end);
    if (!hasTrigger(segment)) return;
    TRIGGER.lastIndex = 0;
    let t: RegExpExecArray | null;
    while ((t = TRIGGER.exec(segment))) {
      const abs = start + t.index;
      if (covered[abs] || isHashRun(text, abs)) continue;
      unclassified.push({
        path,
        line: text.slice(0, abs).split("\n").length,
        col: 0,
        ctx: "CODE",
        token: wordAround(text, abs),
        reason: "outside any lexed span",
      });
    }
  }

  edits.sort((a, b) => a.start - b.start);
  let out = "";
  let pos = 0;
  for (const edit of edits) {
    if (edit.start < pos) continue;
    out += text.slice(pos, edit.start) + edit.to;
    pos = edit.end;
  }
  out += text.slice(pos);
  return { text: out, changed: out !== text, unclassified, ruleCounts, allowCounts };
}

function countOnly(
  path: string,
  text: string,
  data: Data,
  options: FileOptions,
): Record<string, number> {
  const counts: Record<string, number> = {};
  const wholeFileEntries = getAllowCache(data.allow).wholeFileEntries;
  if (wholeFileEntries.length === 0) return counts;
  for (const entry of wholeFileEntries) {
    if (!matchesAny(path, entry.paths)) continue;
    if (entry.scope === "fork" && options.snapshot) continue;
    counts[entry.id] = (counts[entry.id] ?? 0) + 1;
  }
  return counts;
}

function applies(rule: Rule, path: string): boolean {
  if (rule.paths && !matchesAny(path, rule.paths)) return false;
  if (rule.notPaths && matchesAny(path, rule.notPaths)) return false;
  return true;
}

// paths (stage 3)

export interface PathResult {
  readonly to: string;
  readonly unclassified?: string;
  readonly refused?: string;
}

export function mapPath(path: string, data: Data): PathResult {
  const { map } = data;
  if (classOf(path, data.allow)?.mode === "skip" && !/^LICENSE|^NOTICE/.test(path))
    return { to: path };
  let to = path;
  // explicit table: an exact file, or a folder prefix ending in `/`
  const keys = getMapCache(map).sortedPathKeys;
  for (const key of keys) {
    if (key.endsWith("/") ? to.startsWith(key) : to === key) {
      to = map.paths[key]! + to.slice(key.length);
      break;
    }
  }
  if (to === path && !hasQuickTrigger(to)) return { to };
  const parts = to.split("/").map((component) => mapComponent(component, data));
  to = parts.join("/");
  if (to === path) {
    return hasTrigger(path.replace(/\.t3(?=\/|$)/g, "")) && !isHashRun(path, 0)
      ? { to, unclassified: path }
      : { to };
  }
  if (hasTrigger(to)) return { to, unclassified: path };
  if (isForkPath(to, map) && !isForkPath(path, map))
    return { to, refused: `${to} lands in a fork glob` };
  const renamedComponents = to
    .split("/")
    .filter((component, index) => component !== path.split("/")[index]);
  for (const component of renamedComponents) {
    if (/^nabla/i.test(component) && !map.pathAllowedNabla.includes(component)) {
      return { to, refused: `${to}: renamed component ${component} starts with nabla` };
    }
  }
  if (to.length - path.length > map.lengthBudget.growth)
    return { to, refused: `${to} grows by ${to.length - path.length}` };
  if (to.length + map.lengthBudget.prefix > map.lengthBudget.max)
    return { to, refused: `${to} is over the length budget` };
  return { to };
}

function mapComponent(component: string, data: Data): string {
  if (!hasTrigger(component)) return component;
  const result = rewriteSegment(component, "PATH", data);
  return result;
}

/** Rewrites one bare segment in one context (used for path components and in tests). */
export function rewriteSegment(segment: string, ctx: Ctx, data: Data): string {
  const rules = data.map.rules
    .filter(
      (rule) =>
        rule.line === undefined &&
        rule.before === undefined &&
        !rule.paths &&
        ruleContexts(rule).includes(ctx),
    )
    .sort((a, b) => a.cls - b.cls);
  const compiled = compile(rules);
  const regex = compiled.regex;
  regex.lastIndex = 0;
  let out = "";
  let pos = 0;
  let m: RegExpExecArray | null;
  while ((m = regex.exec(segment))) {
    if (m[0].length === 0) {
      regex.lastIndex++;
      continue;
    }
    const slot = compiled.slots.find((s) => m![s.group] !== undefined)!;
    out += segment.slice(pos, m.index) + expand(slot.rule.to, m, slot.group);
    pos = m.index + m[0].length;
  }
  return out + segment.slice(pos);
}

export interface TriggerTokenMatch {
  readonly token: string;
  readonly index: number;
}

export function triggerTokenMatches(text: string): TriggerTokenMatch[] {
  const out: TriggerTokenMatch[] = [];
  TRIGGER.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = TRIGGER.exec(text)))
    if (!isHashRun(text, m.index)) out.push({ token: wordAround(text, m.index), index: m.index });
  return out;
}

export function triggerTokens(text: string): string[] {
  return triggerTokenMatches(text).map((match) => match.token);
}

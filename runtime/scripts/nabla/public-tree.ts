// @effect-diagnostics nodeBuiltinImport:off globalConsole:off - A release tool run by hand with plain Node, before any Effect runtime.
/**
 * Nabla: produces the public engine tree (produce, tree) and checks it (check); public-tree.json says
 * what it leaves out (Nabla D666). It never writes to the fork's repository: the tree goes to a new
 * folder, and git objects to a scratch bare repository that reads the fork's objects as alternates.
 */
import * as NodeChildProcess from "node:child_process";
import * as NodeCrypto from "node:crypto";
import * as NodeFS from "node:fs";
import * as NodeModule from "node:module";
import * as NodePath from "node:path";
import * as NodeURL from "node:url";
import * as NodeZlib from "node:zlib";

export interface PublicTreeRewrite {
  readonly path: string;
  readonly from: string;
  readonly to: string;
}

export interface PublicTreeItem {
  readonly id: string;
  readonly title: string;
  readonly paths: ReadonlyArray<string>;
  readonly packages: ReadonlyArray<string>;
  readonly dependencies: ReadonlyArray<{
    readonly manifest: string;
    readonly field: string;
    readonly name: string;
  }>;
  readonly rewrites: ReadonlyArray<PublicTreeRewrite>;
  readonly adds: ReadonlyArray<{ readonly path: string; readonly lines: ReadonlyArray<string> }>;
  readonly build: {
    readonly fileNames: ReadonlyArray<string>;
    readonly contents: ReadonlyArray<string>;
    /** The bytes of left-out files, recorded so the public tree, which lacks them, can still look for them. */
    readonly files: ReadonlyArray<{
      readonly path: string;
      readonly size: number;
      readonly sha256: string;
    }>;
  };
}

export interface RecordedFile {
  readonly path: string;
  readonly size: number;
  readonly sha256: string;
}

/**
 * Third-party files the public tree must ship exactly as their package does (Nabla D666): every
 * install, build and layer holds each one's bytes, and every file named like them is one of them or
 * one of the `oflBytes` faces, so a subset or altered copy is a finding.
 */
export interface PublicTreeKept {
  readonly id: string;
  readonly title: string;
  readonly files: ReadonlyArray<RecordedFile>;
  readonly fontNames: ReadonlyArray<string>;
  readonly oflBytes: ReadonlyArray<string>;
  /** The corresponding source every release attaches (scripts/nabla/liberation-source.ts). */
  readonly source?: {
    readonly file: string;
    readonly size: number;
    readonly sha1: string;
    readonly urls: ReadonlyArray<string>;
  };
}

/** A fact the source commit must hold before a public tree is made from it. */
export interface PublicTreePrecondition {
  readonly id: string;
  readonly why: string;
  readonly files: ReadonlyArray<{
    readonly path: string;
    readonly contains: string;
    /** String/template markers that must be dominated by an early-exit `contains` guard. */
    readonly before?: ReadonlyArray<string>;
  }>;
  /** Test files run in `check` whenever `node_modules` is present (or required under `--built`). */
  readonly runtimeTests?: ReadonlyArray<string>;
}

export interface PublicTreeRecipe {
  readonly schema: 1;
  readonly items: ReadonlyArray<PublicTreeItem>;
  readonly kept?: ReadonlyArray<PublicTreeKept>;
  readonly upstreamOnly: {
    readonly paths: ReadonlyArray<string>;
    readonly rewrites?: ReadonlyArray<PublicTreeRewrite>;
  };
  readonly preconditions?: ReadonlyArray<PublicTreePrecondition>;
}

const RECIPE_FILE = NodeURL.fileURLToPath(new URL("./public-tree.json", import.meta.url));
const REPO_ROOT = NodeURL.fileURLToPath(new URL("../..", import.meta.url));
const DEPENDENCY_FIELDS = [
  "dependencies",
  "devDependencies",
  "optionalDependencies",
  "peerDependencies",
] as const;
const TEXT_EXTENSIONS = new Set([".js", ".mjs", ".cjs", ".css", ".html", ".json", ".map", ".txt"]);
const SKIPPED_DIRECTORIES = new Set([".git", "node_modules", ".vite-plus", ".turbo"]);

export function readRecipe(file: string = RECIPE_FILE): PublicTreeRecipe {
  const recipe = JSON.parse(NodeFS.readFileSync(file, "utf8")) as PublicTreeRecipe;
  if (recipe.schema !== 1) throw new Error(`${file}: unknown schema ${String(recipe.schema)}`);
  return recipe;
}

/** Every path the public tree leaves out: the items' and upstream's. A trailing slash names a folder. */
export function leftOutPaths(recipe: PublicTreeRecipe): ReadonlyArray<string> {
  return [...recipe.items.flatMap((item) => item.paths), ...recipe.upstreamOnly.paths];
}

export function isLeftOut(path: string, leftOut: ReadonlyArray<string>): boolean {
  return leftOut.some((entry) =>
    entry.endsWith("/") ? path.startsWith(entry) || `${path}/` === entry : path === entry,
  );
}

function stripJsComments(source: string): string {
  let out = "";
  let i = 0;
  let quote: "'" | '"' | "`" | null = null;
  while (i < source.length) {
    const ch = source[i]!;
    const next = source[i + 1];
    if (quote !== null) {
      out += ch;
      if (ch === "\\" && next !== undefined) {
        out += next;
        i += 2;
        continue;
      }
      if (ch === quote || ((quote === "'" || quote === '"') && ch === "\n")) quote = null;
      i += 1;
      continue;
    }
    if (ch === "'" || ch === '"' || ch === "`") {
      quote = ch;
      out += ch;
      i += 1;
      continue;
    }
    if (ch === "/" && next === "/") {
      i += 2;
      while (i < source.length && source[i] !== "\n") i += 1;
      continue;
    }
    if (ch === "/" && next === "*") {
      i += 2;
      while (i < source.length && !(source[i] === "*" && source[i + 1] === "/")) i += 1;
      i += 2;
      out += " ";
      continue;
    }
    out += ch;
    i += 1;
  }
  return out;
}

type AstNode = {
  readonly type: string;
  readonly [key: string]: unknown;
};

interface OxcParseResult {
  readonly program: AstNode;
  readonly errors: ReadonlyArray<{ readonly message: string }>;
}

const requireLocal = NodeModule.createRequire(import.meta.url);
let cachedOxcParser:
  | {
      readonly parseSync: (
        filename: string,
        sourceText: string,
        options?: { readonly sourceType?: "module" | "script" | "unambiguous" },
      ) => OxcParseResult;
    }
  | undefined;

function oxcParser() {
  return (cachedOxcParser ??= requireLocal("oxc-parser") as NonNullable<typeof cachedOxcParser>);
}

function isAstNode(value: unknown): value is AstNode {
  return typeof value === "object" && value !== null && typeof (value as AstNode).type === "string";
}

function walkAst(
  node: AstNode,
  ancestors: ReadonlyArray<AstNode>,
  visit: (node: AstNode, ancestors: ReadonlyArray<AstNode>) => void,
): void {
  visit(node, ancestors);
  const nextAncestors = [...ancestors, node];
  for (const [key, value] of Object.entries(node)) {
    if (key === "type" || key === "start" || key === "end") continue;
    if (Array.isArray(value)) {
      for (const item of value) {
        if (isAstNode(item)) walkAst(item, nextAncestors, visit);
      }
    } else if (isAstNode(value)) {
      walkAst(value, nextAncestors, visit);
    }
  }
}

function unwrapParens(node: unknown): AstNode | undefined {
  let current = node;
  while (isAstNode(current) && current.type === "ParenthesizedExpression") {
    current = current.expression;
  }
  return isAstNode(current) ? current : undefined;
}

function isZeroArgIdentifierCall(node: unknown, fnName: string): boolean {
  const expr = unwrapParens(node);
  if (expr === undefined || expr.type !== "CallExpression") return false;
  const callee = unwrapParens(expr.callee);
  const args = expr.arguments;
  return (
    callee !== undefined &&
    callee.type === "Identifier" &&
    callee.name === fnName &&
    Array.isArray(args) &&
    args.length === 0
  );
}

function isNegatedZeroArgCall(node: unknown, fnName: string): boolean {
  const expr = unwrapParens(node);
  return (
    expr !== undefined &&
    expr.type === "UnaryExpression" &&
    expr.operator === "!" &&
    isZeroArgIdentifierCall(expr.argument, fnName)
  );
}

function containsEscapeJump(node: unknown): boolean {
  if (!isAstNode(node)) return false;
  if (isFunctionBoundary(node)) return false;
  if (node.type === "BreakStatement" || node.type === "ContinueStatement") return true;
  for (const [key, value] of Object.entries(node)) {
    if (key === "type" || key === "start" || key === "end") continue;
    if (Array.isArray(value)) {
      if (value.some((item) => containsEscapeJump(item))) return true;
    } else if (containsEscapeJump(value)) {
      return true;
    }
  }
  return false;
}

function definitelyExits(stmt: unknown): boolean {
  if (!isAstNode(stmt)) return false;
  switch (stmt.type) {
    case "ReturnStatement":
    case "ThrowStatement":
      return true;
    case "BlockStatement": {
      if (!Array.isArray(stmt.body)) return false;
      for (const child of stmt.body) {
        if (definitelyExits(child)) return true;
        // Reject any earlier statement that can break or continue (e.g. a labeled break) and fall
        // through past a trailing return/throw to the guarded read.
        if (containsEscapeJump(child)) return false;
      }
      return false;
    }
    case "IfStatement":
      return (
        stmt.alternate !== null &&
        stmt.alternate !== undefined &&
        definitelyExits(stmt.consequent) &&
        definitelyExits(stmt.alternate)
      );
    default:
      return false;
  }
}

function patternDeclaresName(pattern: unknown, name: string): boolean {
  if (!isAstNode(pattern)) return false;
  switch (pattern.type) {
    case "Identifier":
      return pattern.name === name;
    case "AssignmentPattern":
      return patternDeclaresName(pattern.left, name);
    case "RestElement":
      return patternDeclaresName(pattern.argument, name);
    case "ArrayPattern":
      return (
        Array.isArray(pattern.elements) &&
        pattern.elements.some((element) => patternDeclaresName(element, name))
      );
    case "ObjectPattern":
      return (
        Array.isArray(pattern.properties) &&
        pattern.properties.some((prop) =>
          isAstNode(prop)
            ? prop.type === "RestElement"
              ? patternDeclaresName(prop.argument, name)
              : patternDeclaresName(prop.value, name)
            : false,
        )
      );
    default:
      return false;
  }
}

function blockDeclaresLocalBinding(statements: unknown, name: string): boolean {
  if (!Array.isArray(statements)) return false;
  for (const stmt of statements) {
    if (!isAstNode(stmt)) continue;
    if (stmt.type === "VariableDeclaration" && Array.isArray(stmt.declarations)) {
      for (const decl of stmt.declarations) {
        if (isAstNode(decl) && patternDeclaresName(decl.id, name)) return true;
      }
    } else if (
      (stmt.type === "FunctionDeclaration" || stmt.type === "ClassDeclaration") &&
      isAstNode(stmt.id) &&
      stmt.id.type === "Identifier" &&
      stmt.id.name === name
    ) {
      return true;
    }
  }
  return false;
}

function hasValueImportBinding(program: AstNode, localName: string): boolean {
  if (!Array.isArray(program.body)) return false;
  for (const stmt of program.body) {
    if (!isAstNode(stmt) || stmt.type !== "ImportDeclaration") continue;
    if (stmt.importKind === "type") continue;
    if (!Array.isArray(stmt.specifiers)) continue;
    for (const specifier of stmt.specifiers) {
      if (!isAstNode(specifier) || specifier.type !== "ImportSpecifier") continue;
      if (specifier.importKind === "type") continue;
      const imported = specifier.imported;
      const local = specifier.local;
      if (
        isAstNode(imported) &&
        isAstNode(local) &&
        imported.type === "Identifier" &&
        local.type === "Identifier" &&
        imported.name === localName &&
        local.name === localName
      ) {
        return true;
      }
    }
  }
  return false;
}

function isShadowedInAncestors(ancestors: ReadonlyArray<AstNode>, name: string): boolean {
  for (const ancestor of ancestors) {
    if (
      (ancestor.type === "FunctionDeclaration" ||
        ancestor.type === "FunctionExpression" ||
        ancestor.type === "ArrowFunctionExpression") &&
      Array.isArray(ancestor.params)
    ) {
      if (ancestor.params.some((param) => patternDeclaresName(param, name))) return true;
      if (
        (ancestor.type === "FunctionDeclaration" || ancestor.type === "FunctionExpression") &&
        isAstNode(ancestor.id) &&
        ancestor.id.type === "Identifier" &&
        ancestor.id.name === name
      ) {
        return true;
      }
    } else if (ancestor.type === "CatchClause") {
      if (patternDeclaresName(ancestor.param, name)) return true;
    } else if (ancestor.type === "BlockStatement" || ancestor.type === "Program") {
      if (blockDeclaresLocalBinding(ancestor.body, name)) return true;
    }
  }
  return false;
}

function isEarlyExitGuard(
  stmt: unknown,
  fnName: string,
  ancestors: ReadonlyArray<AstNode>,
  hasImportedBinding: boolean,
): boolean {
  return (
    hasImportedBinding &&
    isAstNode(stmt) &&
    stmt.type === "IfStatement" &&
    isNegatedZeroArgCall(stmt.test, fnName) &&
    definitelyExits(stmt.consequent) &&
    !isShadowedInAncestors(ancestors, fnName)
  );
}

function isFunctionBoundary(node: AstNode): boolean {
  return (
    node.type === "FunctionDeclaration" ||
    node.type === "FunctionExpression" ||
    node.type === "ArrowFunctionExpression" ||
    node.type === "StaticBlock"
  );
}

function isDominatedByEarlyExitGuard(
  ancestors: ReadonlyArray<AstNode>,
  fnName: string,
  hasImportedBinding: boolean,
): boolean {
  for (let i = ancestors.length - 1; i >= 1; i--) {
    const child = ancestors[i]!;
    const parent = ancestors[i - 1]!;
    const guardAncestors = ancestors.slice(0, i);
    if (parent.type === "BlockStatement" || parent.type === "Program") {
      const body = parent.body;
      if (Array.isArray(body)) {
        const index = body.indexOf(child);
        for (let j = 0; j < index; j++) {
          if (isEarlyExitGuard(body[j], fnName, guardAncestors, hasImportedBinding)) return true;
        }
      }
    } else if (parent.type === "SwitchCase") {
      const consequent = parent.consequent;
      if (Array.isArray(consequent)) {
        const index = consequent.indexOf(child);
        for (let j = 0; j < index; j++) {
          if (isEarlyExitGuard(consequent[j], fnName, guardAncestors, hasImportedBinding)) {
            return true;
          }
        }
      }
    }
    if (isFunctionBoundary(parent) || isFunctionBoundary(child)) {
      return false;
    }
  }
  return false;
}

function isJsLikePath(path: string): boolean {
  return /\.(?:[cm]?[jt]s|[jt]sx)$/u.test(path);
}

function stringValueOf(node: AstNode): string | undefined {
  if (node.type === "Literal" && typeof node.value === "string") return node.value;
  if (node.type === "TemplateElement") {
    const value = node.value as
      | { readonly cooked?: string | null; readonly raw?: string }
      | undefined;
    return typeof value?.cooked === "string"
      ? value.cooked
      : typeof value?.raw === "string"
        ? value.raw
        : undefined;
  }
  return undefined;
}

/**
 * The preconditions `read` (a path to its text, or undefined when absent) does not meet, as findings.
 * Ids in `allowUnmet` are left out, so a test run can go on while a real release cannot.
 */
export function preconditionFindings(
  recipe: PublicTreeRecipe,
  read: (path: string) => string | undefined,
  allowUnmet: ReadonlyArray<string> = [],
): Array<string> {
  const findings: Array<string> = [];
  for (const precondition of recipe.preconditions ?? []) {
    if (allowUnmet.includes(precondition.id)) continue;
    for (const file of precondition.files) {
      const text = read(file.path);
      if (text === undefined) {
        findings.push(`${precondition.id}: ${file.path} does not exist`);
        continue;
      }
      if (!isJsLikePath(file.path)) {
        const code = stripJsComments(text);
        const containsIndex = code.indexOf(file.contains);
        if (containsIndex < 0) {
          findings.push(`${precondition.id}: ${file.path} lacks ${JSON.stringify(file.contains)}`);
          continue;
        }
        for (const marker of file.before ?? []) {
          const markerIndex = code.indexOf(marker);
          if (markerIndex < 0) {
            findings.push(
              `${precondition.id}: ${file.path} lacks expected marker ${JSON.stringify(marker)}`,
            );
          } else if (containsIndex > markerIndex) {
            findings.push(
              `${precondition.id}: ${file.path} checks ${JSON.stringify(file.contains)} only after ${JSON.stringify(marker)}`,
            );
          }
        }
        continue;
      }

      const parsed = oxcParser().parseSync(file.path, text, { sourceType: "module" });
      if (parsed.errors.length > 0) {
        findings.push(
          `${precondition.id}: ${file.path} failed to parse (${parsed.errors[0]?.message ?? "syntax error"})`,
        );
        continue;
      }

      const negatedGuardMatch = /^if\s*\(\s*!\s*([A-Za-z_$][\w$]*)\(\)\s*\)$/u.exec(file.contains);
      if (negatedGuardMatch !== null) {
        const fnName = negatedGuardMatch[1]!;
        const hasImportedBinding = hasValueImportBinding(parsed.program, fnName);
        let hasAnyEarlyExitGuard = false;
        const markerAncestors = new Map<string, Array<ReadonlyArray<AstNode>>>();
        for (const marker of file.before ?? []) markerAncestors.set(marker, []);
        walkAst(parsed.program, [], (node, ancestors) => {
          if (isEarlyExitGuard(node, fnName, ancestors, hasImportedBinding)) {
            hasAnyEarlyExitGuard = true;
          }
          const str = stringValueOf(node);
          if (str !== undefined) {
            for (const marker of file.before ?? []) {
              if (str.includes(marker)) {
                markerAncestors.get(marker)!.push([...ancestors, node]);
              }
            }
          }
        });
        if (!hasAnyEarlyExitGuard) {
          findings.push(`${precondition.id}: ${file.path} lacks ${JSON.stringify(file.contains)}`);
          continue;
        }
        for (const marker of file.before ?? []) {
          const occurrences = markerAncestors.get(marker) ?? [];
          if (occurrences.length === 0) {
            findings.push(
              `${precondition.id}: ${file.path} lacks expected marker ${JSON.stringify(marker)}`,
            );
          } else if (
            occurrences.some(
              (chain) => !isDominatedByEarlyExitGuard(chain, fnName, hasImportedBinding),
            )
          ) {
            findings.push(
              `${precondition.id}: ${file.path} checks ${JSON.stringify(file.contains)} only after ${JSON.stringify(marker)}`,
            );
          }
        }
        continue;
      }

      const callMatch = /^([A-Za-z_$][\w$]*)\(\)$/u.exec(file.contains);
      if (callMatch !== null) {
        const fnName = callMatch[1]!;
        let found = false;
        walkAst(parsed.program, [], (node) => {
          if (isZeroArgIdentifierCall(node, fnName)) found = true;
        });
        if (!found) {
          findings.push(`${precondition.id}: ${file.path} lacks ${JSON.stringify(file.contains)}`);
        }
        continue;
      }

      const exportConstMatch = /^export\s+const\s+([A-Za-z_$][\w$]*)$/u.exec(file.contains);
      if (exportConstMatch !== null) {
        const exportName = exportConstMatch[1]!;
        let found = false;
        walkAst(parsed.program, [], (node) => {
          if (node.type !== "ExportNamedDeclaration") return;
          const declaration = node.declaration;
          if (!isAstNode(declaration) || declaration.type !== "VariableDeclaration") return;
          if (declaration.kind !== "const" || !Array.isArray(declaration.declarations)) return;
          for (const decl of declaration.declarations) {
            if (
              isAstNode(decl) &&
              isAstNode(decl.id) &&
              decl.id.type === "Identifier" &&
              decl.id.name === exportName
            ) {
              found = true;
            }
          }
        });
        if (!found) {
          findings.push(`${precondition.id}: ${file.path} lacks ${JSON.stringify(file.contains)}`);
        }
        continue;
      }

      const identMatch = /^([A-Za-z_$][\w$]*)$/u.exec(file.contains);
      if (identMatch !== null) {
        const identName = identMatch[1]!;
        let found = false;
        walkAst(parsed.program, [], (node) => {
          if (node.type === "Identifier" && node.name === identName) found = true;
        });
        if (!found) {
          findings.push(`${precondition.id}: ${file.path} lacks ${JSON.stringify(file.contains)}`);
        }
        continue;
      }

      const code = stripJsComments(text);
      if (!code.includes(file.contains)) {
        findings.push(`${precondition.id}: ${file.path} lacks ${JSON.stringify(file.contains)}`);
      }
    }
  }
  return findings;
}

/**
 * Runs every precondition's `runtimeTests` inside `tree` when dependencies are installed (or fails
 * when `requireRuntime` is true and `node_modules` is missing).
 */
export function runPreconditionRuntimeTests(
  recipe: PublicTreeRecipe,
  tree: string,
  allowUnmet: ReadonlyArray<string> = [],
  options: {
    readonly requireRuntime?: boolean;
    readonly runTest?: (
      tree: string,
      testPath: string,
    ) => { readonly status: number | null; readonly output: string };
  } = {},
): Array<string> {
  const findings: Array<string> = [];
  const hasNodeModules = NodeFS.existsSync(NodePath.join(tree, "node_modules"));
  const runTest =
    options.runTest ??
    ((cwd: string, testPath: string) => {
      const result = NodeChildProcess.spawnSync(`pnpm exec vp test run ${testPath}`, {
        cwd,
        encoding: "utf8",
        shell: true,
        maxBuffer: 64 * 1024 * 1024,
      });
      return {
        status: result.status,
        output: `${result.stdout ?? ""}\n${result.stderr ?? ""}`.trim(),
      };
    });
  for (const precondition of recipe.preconditions ?? []) {
    if (allowUnmet.includes(precondition.id)) continue;
    for (const testPath of precondition.runtimeTests ?? []) {
      const absTest = NodePath.join(tree, ...testPath.split("/"));
      if (!NodeFS.existsSync(absTest)) {
        findings.push(`${precondition.id}: runtime test ${testPath} does not exist`);
        continue;
      }
      if (!hasNodeModules) {
        if (options.requireRuntime) {
          findings.push(
            `${precondition.id}: cannot run runtime test ${testPath} without node_modules`,
          );
        }
        continue;
      }
      const result = runTest(tree, testPath);
      if (result.status !== 0) {
        const tail = result.output.split(/\r?\n/u).slice(-8).join(" | ");
        findings.push(
          `${precondition.id}: runtime test ${testPath} failed (exit ${String(result.status)})${tail ? `: ${tail}` : ""}`,
        );
      }
    }
  }
  return findings;
}

/** `pattern` is a package name, or a prefix ending in `*`. */
export function matchesPackage(name: string, patterns: ReadonlyArray<string>): boolean {
  return patterns.some((pattern) =>
    pattern.endsWith("*") ? name.startsWith(pattern.slice(0, -1)) : name === pattern,
  );
}

function globToRegExp(glob: string): RegExp {
  const escaped = glob.replace(/[.+^${}()|[\]\\]/gu, "\\$&").replace(/\*/gu, ".*");
  return new RegExp(`^${escaped}$`, "u");
}

/** Replaces the one occurrence of `rewrite.from`. Zero or several occurrences mean the recipe is stale. */
export function applyRewrite(text: string, rewrite: PublicTreeRewrite): string {
  const count = text.split(rewrite.from).length - 1;
  if (count !== 1) {
    throw new Error(
      `${rewrite.path}: expected the rewritten text exactly once, found it ${count} times: ${JSON.stringify(rewrite.from.slice(0, 80))}`,
    );
  }
  return text.replace(rewrite.from, () => rewrite.to);
}

/**
 * Removes `name` from `field` of a package.json, line by line so the rest of the file keeps its
 * formatting, and proves the result parses to the same manifest without that one key.
 */
export function removeDependency(text: string, field: string, name: string): string {
  const before = JSON.parse(text) as Record<string, Record<string, string> | undefined>;
  if (before[field]?.[name] === undefined) {
    throw new Error(`the manifest has no ${field}.${name}`);
  }
  const lines = text.split("\n");
  const start = lines.findIndex((line) =>
    new RegExp(`^\\s*"${field}"\\s*:\\s*\\{`, "u").test(line),
  );
  if (start < 0) throw new Error(`the manifest has no "${field}" block on its own line`);
  let end = start + 1;
  while (end < lines.length && !/^\s*\}/u.test(lines[end] ?? "")) end++;
  const key = `"${name}"`;
  const at = lines.findIndex(
    (line, index) => index > start && index < end && line.trimStart().startsWith(`${key}:`),
  );
  if (at < 0) throw new Error(`${field}.${name} is not on a line of its own`);
  lines.splice(at, 1);
  end -= 1;
  // The entry was the block's last: the one before it loses its comma.
  if (at === end) {
    const previous = lines[at - 1] ?? "";
    if (previous.trimEnd().endsWith(",")) lines[at - 1] = previous.replace(/,(\s*)$/u, "$1");
  }
  const result = lines.join("\n");
  const after = JSON.parse(result) as Record<string, Record<string, string> | undefined>;
  const expected = structuredClone(before);
  delete expected[field]![name];
  if (JSON.stringify(after) !== JSON.stringify(expected)) {
    throw new Error(`removing ${field}.${name} changed more than that entry`);
  }
  return result;
}

/** Package names a pnpm lockfile still resolves, installs or lists for an importer. */
export function lockfileFindings(text: string, patterns: ReadonlyArray<string>): Array<string> {
  const findings: Array<string> = [];
  text.split(/\r?\n/u).forEach((line, index) => {
    const match = /^\s+'?((?:@[^/'\s:]+\/)?[^@'\s:(]+)(?:@[^'\s:]*)?'?:/u.exec(line);
    const name = match?.[1];
    if (name !== undefined && matchesPackage(name, patterns)) {
      findings.push(`pnpm-lock.yaml:${index + 1}: ${line.trim()}`);
    }
  });
  return findings;
}

/** Dependency entries of package manifests that name a left-out package. */
export function manifestFindings(
  manifests: ReadonlyArray<{ readonly path: string; readonly text: string }>,
  patterns: ReadonlyArray<string>,
): Array<string> {
  const findings: Array<string> = [];
  for (const manifest of manifests) {
    const parsed = JSON.parse(manifest.text) as Record<string, unknown>;
    for (const field of DEPENDENCY_FIELDS) {
      const block = parsed[field];
      if (typeof block !== "object" || block === null) continue;
      for (const name of Object.keys(block)) {
        if (matchesPackage(name, patterns)) findings.push(`${manifest.path}: ${field}.${name}`);
      }
    }
  }
  return findings;
}

export interface BuiltFile {
  readonly path: string;
  readonly size: number;
  readonly read: () => Buffer;
}

/**
 * A built folder's `*.br` files as the files they decode to, under their names without `.br`:
 * layers baked before the layer went server-only store client files Brotli-encoded only, and
 * Nabla's app layer does the same for its frontend, so names and markers are checked on those.
 */
export function decodedLayerFiles(files: ReadonlyArray<BuiltFile>): Array<BuiltFile> {
  return files.map((file) => {
    if (!file.path.endsWith(".br")) return file;
    const read = () => NodeZlib.brotliDecompressSync(file.read());
    return { path: file.path.slice(0, -".br".length), size: read().byteLength, read };
  });
}

export interface BuildMarkers {
  readonly id: string;
  readonly fileNames: ReadonlyArray<string>;
  readonly contents: ReadonlyArray<string>;
  /** sha256 of a left-out file, with its size so most files are skipped without hashing. */
  readonly hashes: ReadonlyArray<{
    readonly sha256: string;
    readonly size: number;
    readonly from: string;
  }>;
}

/** Built or produced files that hold a left-out item: by name, by text marker, or by exact bytes. */
export function buildFindings(
  files: ReadonlyArray<BuiltFile>,
  markers: ReadonlyArray<BuildMarkers>,
): Array<string> {
  const findings: Array<string> = [];
  for (const file of files) {
    const base = NodePath.posix.basename(file.path);
    const text = TEXT_EXTENSIONS.has(NodePath.posix.extname(file.path).toLowerCase());
    let bytes: Buffer | undefined;
    const content = () => (bytes ??= file.read());
    for (const marker of markers) {
      for (const glob of marker.fileNames) {
        if (globToRegExp(glob).test(base))
          findings.push(`${marker.id}: ${file.path} (name ${glob})`);
      }
      if (text) {
        for (const needle of marker.contents) {
          if (content().includes(needle))
            findings.push(`${marker.id}: ${file.path} (holds ${JSON.stringify(needle)})`);
        }
      }
      for (const hash of marker.hashes) {
        if (hash.size === file.size && sha256(content()) === hash.sha256) {
          findings.push(`${marker.id}: ${file.path} (same bytes as ${hash.from})`);
        }
      }
    }
  }
  return findings;
}

/**
 * Files that break a kept item: one named like it whose bytes are neither a kept file's nor an
 * allowed OFL face's, and, when `requireAll` (a build or a layer), a kept file whose bytes no file has.
 */
export function keptFindings(
  files: ReadonlyArray<BuiltFile>,
  kept: ReadonlyArray<PublicTreeKept>,
  requireAll: boolean,
): Array<string> {
  const findings: Array<string> = [];
  for (const item of kept) {
    const allowed = new Set([...item.oflBytes, ...item.files.map((file) => file.sha256)]);
    const sizes = new Set(item.files.map((file) => file.size));
    const found = new Set<string>();
    for (const file of files) {
      const base = NodePath.posix.basename(file.path);
      const name = item.fontNames.find((glob) => globToRegExp(glob).test(base));
      if (name === undefined && !sizes.has(file.size)) continue;
      const digest = sha256(file.read());
      found.add(digest);
      if (name !== undefined && !allowed.has(digest)) {
        findings.push(
          `${item.id}: ${file.path} (a ${name} file that is neither the unmodified copy the recipe keeps nor an allowed OFL face)`,
        );
      }
    }
    if (!requireAll) continue;
    for (const file of item.files) {
      if (!found.has(file.sha256)) {
        findings.push(
          `${item.id}: no file has the bytes of ${file.path} (${file.size} B, sha256 ${file.sha256})`,
        );
      }
    }
  }
  return findings;
}

/**
 * Nabla: the kept items' findings for a built web bundle (Nabla's staged `frontend/dist`, D685
 * Milestone 3), every `.br` read as the file it decodes to: a build, so each kept file is required.
 */
export function bundleKeptFindings(
  dir: string,
  kept: ReadonlyArray<PublicTreeKept> = readRecipe().kept ?? [],
): Array<string> {
  return keptFindings(decodedLayerFiles(walkFiles(dir, new Set())), kept, true);
}

/** Kept files an install of the tree lacks, or holds with other bytes. */
export function installedKeptFindings(
  tree: string,
  kept: ReadonlyArray<PublicTreeKept>,
): Array<string> {
  const findings: Array<string> = [];
  for (const item of kept) {
    for (const file of item.files) {
      const path = NodePath.join(tree, ...file.path.split("/"));
      if (!NodeFS.existsSync(path)) findings.push(`${item.id}: ${file.path} is not installed`);
      else if (sha256(NodeFS.readFileSync(path)) !== file.sha256) {
        findings.push(
          `${item.id}: ${file.path} is installed with other bytes than the recipe keeps`,
        );
      }
    }
  }
  return findings;
}

/** The package a `node_modules/.pnpm` folder holds: `@scope+name@1.0.0_peer` is `@scope/name`. */
export function pnpmStoreEntryName(entry: string): string {
  if (entry.startsWith("@")) {
    const plus = entry.indexOf("+");
    const at = entry.indexOf("@", plus);
    return `${entry.slice(0, plus)}/${entry.slice(plus + 1, at < 0 ? undefined : at)}`;
  }
  const at = entry.indexOf("@");
  return at < 0 ? entry : entry.slice(0, at);
}

function sha256(bytes: Buffer): string {
  return NodeCrypto.createHash("sha256").update(bytes).digest("hex");
}

function git(
  args: ReadonlyArray<string>,
  options: {
    readonly cwd?: string;
    readonly env?: NodeJS.ProcessEnv;
    readonly input?: string | undefined;
  } = {},
): string {
  const result = NodeChildProcess.spawnSync("git", args, {
    cwd: options.cwd ?? REPO_ROOT,
    env: options.env ?? process.env,
    input: options.input,
    encoding: "utf8",
    maxBuffer: 256 * 1024 * 1024,
  });
  if (result.status !== 0) {
    throw new Error(`git ${args.join(" ")} failed (${String(result.status)}): ${result.stderr}`);
  }
  return result.stdout;
}

interface TreeEntry {
  readonly mode: string;
  readonly type: string;
  readonly object: string;
  readonly path: string;
}

function listTree(commit: string, cwd: string = REPO_ROOT): Array<TreeEntry> {
  return git(["ls-tree", "-r", "-z", "--full-tree", commit], { cwd })
    .split("\0")
    .filter((entry) => entry !== "")
    .map((entry) => {
      const tab = entry.indexOf("\t");
      const [mode = "", type = "", object = ""] = entry.slice(0, tab).split(" ");
      return { mode, type, object, path: entry.slice(tab + 1) };
    });
}

/** Writes blobs with one `git cat-file --batch`, as a checkout with core.symlinks off would (a link is a file holding its target). */
function writeBlobs(entries: ReadonlyArray<TreeEntry>, out: string): void {
  const blobs = entries.filter((entry) => entry.type === "blob");
  const result = NodeChildProcess.spawnSync("git", ["cat-file", "--batch"], {
    cwd: REPO_ROOT,
    input: blobs.map((entry) => `${entry.object}\n`).join(""),
    maxBuffer: 4 * 1024 * 1024 * 1024,
  });
  if (result.status !== 0)
    throw new Error(`git cat-file --batch failed: ${result.stderr.toString()}`);
  const output = result.stdout;
  let offset = 0;
  for (const entry of blobs) {
    const newline = output.indexOf(0x0a, offset);
    const header = output.subarray(offset, newline).toString("utf8");
    const [object, type, size] = header.split(" ");
    if (object !== entry.object || type !== "blob")
      throw new Error(`unexpected cat-file header: ${header}`);
    const length = Number(size);
    const body = output.subarray(newline + 1, newline + 1 + length);
    offset = newline + 1 + length + 1;
    const target = NodePath.join(out, ...entry.path.split("/"));
    NodeFS.mkdirSync(NodePath.dirname(target), { recursive: true });
    NodeFS.writeFileSync(target, body);
  }
}

export interface ProduceReport {
  readonly commit: string;
  /** Precondition ids waived with --allow-unmet: such a tree is a test, never a release. */
  readonly allowedUnmet?: ReadonlyArray<string>;
  readonly removed: ReadonlyArray<string>;
  readonly changed: ReadonlyArray<{
    readonly path: string;
    readonly sha256: string;
    readonly why: string;
  }>;
  readonly lockfile: { readonly command: string; readonly sha256: string };
}

function showFile(commit: string, path: string): string | undefined {
  const result = NodeChildProcess.spawnSync("git", ["cat-file", "blob", `${commit}:${path}`], {
    cwd: REPO_ROOT,
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
  });
  return result.status === 0 ? result.stdout : undefined;
}

function produce(input: {
  readonly commit: string;
  readonly out: string;
  readonly recipe: PublicTreeRecipe;
  readonly allowUnmet: ReadonlyArray<string>;
}): ProduceReport {
  const commit = git(["rev-parse", "--verify", `${input.commit}^{commit}`]).trim();
  const unmet = preconditionFindings(
    input.recipe,
    (path) => showFile(commit, path),
    input.allowUnmet,
  );
  if (unmet.length > 0) {
    throw new Error(`${commit} does not meet the recipe's preconditions:\n${unmet.join("\n")}`);
  }
  if (NodeFS.existsSync(input.out) && NodeFS.readdirSync(input.out).length > 0) {
    throw new Error(`${input.out} is not empty; produce into a fresh folder`);
  }
  const leftOut = leftOutPaths(input.recipe);
  const entries = listTree(commit);
  const removed = entries
    .filter((entry) => isLeftOut(entry.path, leftOut))
    .map((entry) => entry.path);
  for (const path of leftOut) {
    if (!entries.some((entry) => isLeftOut(entry.path, [path]))) {
      throw new Error(`${path} is not in ${commit}; the recipe is stale`);
    }
  }
  writeBlobs(
    entries.filter((entry) => !isLeftOut(entry.path, leftOut)),
    input.out,
  );

  const changed: Array<{ path: string; sha256: string; why: string }> = [];
  const edit = (path: string, why: string, change: (text: string) => string) => {
    const file = NodePath.join(input.out, ...path.split("/"));
    const text = change(NodeFS.existsSync(file) ? NodeFS.readFileSync(file, "utf8") : "");
    NodeFS.mkdirSync(NodePath.dirname(file), { recursive: true });
    NodeFS.writeFileSync(file, text);
    const record = changed.find((entry) => entry.path === path);
    const digest = sha256(Buffer.from(text));
    if (record) {
      record.sha256 = digest;
      record.why = `${record.why}; ${why}`;
    } else changed.push({ path, sha256: digest, why });
  };
  for (const item of input.recipe.items) {
    for (const dependency of item.dependencies) {
      edit(dependency.manifest, `${item.id}: drop ${dependency.field}.${dependency.name}`, (text) =>
        removeDependency(text, dependency.field, dependency.name),
      );
    }
    for (const rewrite of item.rewrites) {
      edit(rewrite.path, `${item.id}: rewrite`, (text) => applyRewrite(text, rewrite));
    }
    for (const add of item.adds) {
      if (entries.some((entry) => entry.path === add.path)) {
        throw new Error(`${add.path} already exists in ${commit}`);
      }
      edit(add.path, `${item.id}: add`, () => add.lines.join("\n"));
    }
  }
  for (const rewrite of input.recipe.upstreamOnly.rewrites ?? []) {
    edit(rewrite.path, "upstream-only: rewrite", (text) => applyRewrite(text, rewrite));
  }

  // pnpm keeps every other resolution of the existing lockfile and drops what nothing depends on.
  const lockfileArgs = ["install", "--lockfile-only", "--ignore-scripts", "--prefer-offline"];
  // pnpm is a .cmd shim on Windows, so it runs through a shell; the command line is fixed text.
  const pnpm = NodeChildProcess.spawnSync(`pnpm ${lockfileArgs.join(" ")}`, {
    cwd: input.out,
    encoding: "utf8",
    shell: true,
    maxBuffer: 64 * 1024 * 1024,
  });
  if (pnpm.status !== 0) {
    throw new Error(`pnpm ${lockfileArgs.join(" ")} failed:\n${pnpm.stdout}\n${pnpm.stderr}`);
  }
  const lockfile = NodeFS.readFileSync(NodePath.join(input.out, "pnpm-lock.yaml"));
  changed.push({ path: "pnpm-lock.yaml", sha256: sha256(lockfile), why: "regenerated" });
  return {
    commit,
    ...(input.allowUnmet.length > 0 ? { allowedUnmet: input.allowUnmet } : {}),
    removed,
    changed,
    lockfile: { command: `pnpm ${lockfileArgs.join(" ")}`, sha256: sha256(lockfile) },
  };
}

/** The public git tree: <commit>'s tree without the left-out paths, with the produced files in place. */
function writeTree(input: {
  readonly report: ProduceReport;
  readonly produced: string;
  readonly gitDir: string;
  readonly message: string | undefined;
}): { readonly tree: string; readonly commit: string | undefined } {
  const objects = NodePath.join(
    git(["rev-parse", "--path-format=absolute", "--git-common-dir"]).trim(),
    "objects",
  );
  if (!NodeFS.existsSync(input.gitDir)) git(["init", "-q", "--bare", input.gitDir]);
  NodeFS.writeFileSync(
    NodePath.join(input.gitDir, "objects", "info", "alternates"),
    `${objects}\n`,
  );
  const workTree = NodePath.join(input.gitDir, "empty-worktree");
  NodeFS.mkdirSync(workTree, { recursive: true });
  const env = {
    ...process.env,
    GIT_DIR: input.gitDir,
    GIT_INDEX_FILE: NodePath.join(input.gitDir, "public-tree.index"),
    GIT_WORK_TREE: workTree,
  };
  const run = (args: ReadonlyArray<string>, stdin?: string) =>
    git(args, { cwd: workTree, env, input: stdin });
  run(["read-tree", input.report.commit]);
  run(
    ["update-index", "-z", "--force-remove", "--stdin"],
    input.report.removed.map((path) => `${path}\0`).join(""),
  );
  for (const file of input.report.changed) {
    const source = NodePath.join(input.produced, ...file.path.split("/"));
    const blob = run(["hash-object", "-w", "--no-filters", source]).trim();
    run(["update-index", "--add", "--cacheinfo", `100644,${blob},${file.path}`]);
  }
  const tree = run(["write-tree"]).trim();
  if (input.message === undefined) return { tree, commit: undefined };
  // Both identities must be given: commit-tree would otherwise take the fork's configured e-mail.
  for (const name of [
    "GIT_AUTHOR_NAME",
    "GIT_AUTHOR_EMAIL",
    "GIT_COMMITTER_NAME",
    "GIT_COMMITTER_EMAIL",
  ]) {
    if (!process.env[name])
      throw new Error(`${name} is not set; the public commit names its identities explicitly`);
  }
  const commit = run(["commit-tree", tree, "-m", input.message]).trim();
  return { tree, commit };
}

function walkFiles(
  root: string,
  skip: ReadonlySet<string> = SKIPPED_DIRECTORIES,
): Array<BuiltFile> {
  const files: Array<BuiltFile> = [];
  const visit = (directory: string) => {
    for (const entry of NodeFS.readdirSync(directory, { withFileTypes: true })) {
      const full = NodePath.join(directory, entry.name);
      if (entry.isDirectory()) {
        if (!skip.has(entry.name)) visit(full);
      } else if (entry.isFile()) {
        files.push({
          path: NodePath.relative(root, full).split(NodePath.sep).join("/"),
          size: NodeFS.statSync(full).size,
          read: () => NodeFS.readFileSync(full),
        });
      }
    }
  };
  if (NodeFS.existsSync(root)) visit(root);
  return files;
}

function findManifests(root: string): Array<{ path: string; text: string }> {
  return walkFiles(root)
    .filter((file) => NodePath.posix.basename(file.path) === "package.json")
    .map((file) => ({ path: file.path, text: file.read().toString("utf8") }));
}

function check(input: {
  readonly tree: string;
  readonly built: boolean;
  readonly layer: string | undefined;
  readonly recipe: PublicTreeRecipe;
  readonly allowUnmet: ReadonlyArray<string>;
}): Array<string> {
  const findings: Array<string> = [];
  findings.push(
    ...preconditionFindings(
      input.recipe,
      (path) => {
        const file = NodePath.join(input.tree, ...path.split("/"));
        return NodeFS.existsSync(file) ? NodeFS.readFileSync(file, "utf8") : undefined;
      },
      input.allowUnmet,
    ).map((finding) => `precondition: ${finding}`),
  );
  findings.push(
    ...runPreconditionRuntimeTests(input.recipe, input.tree, input.allowUnmet, {
      requireRuntime: input.built,
    }).map((finding) => `precondition: ${finding}`),
  );
  const leftOut = leftOutPaths(input.recipe);
  const patterns = input.recipe.items.flatMap((item) => item.packages);

  // Files: no left-out path, and no produced file with a left-out file's bytes.
  const treeFiles = walkFiles(input.tree);
  for (const file of treeFiles) {
    if (isLeftOut(file.path, leftOut)) findings.push(`files: ${file.path} is left out but present`);
  }
  const markers: Array<BuildMarkers> = input.recipe.items.map((item) => ({
    id: item.id,
    fileNames: item.build.fileNames,
    contents: item.build.contents,
    hashes: item.build.files.map((file) => ({
      sha256: file.sha256,
      size: file.size,
      from: file.path,
    })),
  }));
  const hashOnly = markers.map((marker) => ({ ...marker, fileNames: [], contents: [] }));
  findings.push(...buildFindings(treeFiles, hashOnly).map((finding) => `files: ${finding}`));
  const kept = input.recipe.kept ?? [];
  findings.push(...keptFindings(treeFiles, kept, false).map((finding) => `files: ${finding}`));

  // Dependency graph: manifests, the workspace file, the lockfile, and an install if there is one.
  findings.push(
    ...manifestFindings(findManifests(input.tree), patterns).map(
      (finding) => `dependencies: ${finding}`,
    ),
  );
  const workspace = NodeFS.readFileSync(NodePath.join(input.tree, "pnpm-workspace.yaml"), "utf8");
  workspace.split(/\r?\n/u).forEach((line, index) => {
    for (const pattern of patterns) {
      if (line.includes(pattern.replace(/\*$/u, ""))) {
        findings.push(`dependencies: pnpm-workspace.yaml:${index + 1}: ${line.trim()}`);
      }
    }
  });
  findings.push(
    ...lockfileFindings(
      NodeFS.readFileSync(NodePath.join(input.tree, "pnpm-lock.yaml"), "utf8"),
      patterns,
    ).map((finding) => `dependencies: ${finding}`),
  );
  const store = NodePath.join(input.tree, "node_modules", ".pnpm");
  if (NodeFS.existsSync(store)) {
    findings.push(
      ...installedKeptFindings(input.tree, kept).map((finding) => `dependencies: ${finding}`),
    );
    for (const name of NodeFS.readdirSync(store)) {
      if (matchesPackage(pnpmStoreEntryName(name), patterns)) {
        findings.push(`dependencies: node_modules/.pnpm/${name} is installed`);
      }
    }
  }

  // Built bundles: no left-out item in either, and every kept file in at least one.
  if (input.built) {
    const built: Array<BuiltFile> = [];
    for (const output of ["apps/server/dist", "apps/web/dist"]) {
      const root = NodePath.join(input.tree, ...output.split("/"));
      if (!NodeFS.existsSync(root)) {
        findings.push(`build: ${output} does not exist; build before checking with --built`);
        continue;
      }
      built.push(...walkFiles(root).map((file) => ({ ...file, path: `${output}/${file.path}` })));
    }
    findings.push(...buildFindings(built, markers).map((finding) => `build: ${finding}`));
    findings.push(...keptFindings(built, kept, true).map((finding) => `build: ${finding}`));
  }
  if (input.layer !== undefined) {
    const layerFiles = decodedLayerFiles(walkFiles(input.layer, new Set([".git"])));
    for (const file of layerFiles) {
      const nodeModules = /(?:^|\/)node_modules\/((?:@[^/]+\/)?[^/]+)\//u.exec(file.path);
      const name = nodeModules?.[1];
      if (name !== undefined && matchesPackage(name, patterns)) {
        findings.push(`layer: ${file.path} belongs to ${name}`);
      }
    }
    findings.push(...buildFindings(layerFiles, markers).map((finding) => `layer: ${finding}`));
    findings.push(...keptFindings(layerFiles, kept, true).map((finding) => `layer: ${finding}`));
  }
  return [...new Set(findings)];
}

function flag(args: ReadonlyArray<string>, name: string): string | undefined {
  const index = args.indexOf(`--${name}`);
  return index >= 0 ? args[index + 1] : undefined;
}

function required(args: ReadonlyArray<string>, name: string): string {
  const value = flag(args, name);
  if (value === undefined) throw new Error(`--${name} is required`);
  return value;
}

const USAGE = [
  "Usage:",
  "  node scripts/nabla/public-tree.ts produce --commit <rev> --out <dir> [--allow-unmet <id,...>]",
  "      Refuse a <rev> that misses a precondition of the recipe (--allow-unmet waives one for a test).",
  "      Write the tree of <rev> without the left-out paths to <dir>, edit the package manifests and",
  "      pnpm-workspace.yaml, and regenerate pnpm-lock.yaml. Lists what changed in <dir>.produce.json.",
  "  node scripts/nabla/public-tree.ts tree --produced <dir> --git-dir <bare> [--message <text>]",
  "      Write the same tree as a git tree object (and, with --message, one parentless commit whose",
  "      GIT_AUTHOR_* and GIT_COMMITTER_* must be set) in a scratch bare repository.",
  "  node scripts/nabla/public-tree.ts check --tree <dir> [--built] [--layer <dir>] [--allow-unmet <id,...>]",
  "      Fail when a precondition is not met in <dir>, or a left-out item is reachable: manifests, pnpm-workspace.yaml, pnpm-lock.yaml, an",
  "      install, the files, apps/server/dist and apps/web/dist (--built), a baked engine layer (--layer). Fail too when",
  "      the install, the build or the layer lacks a kept file's bytes (pdf.js's Liberation Sans 1.07.4 and its licence), or",
  "      a file named like it has other bytes.",
].join("\n");

function main(args: ReadonlyArray<string>): number {
  const recipe = readRecipe(flag(args, "recipe"));
  const [command] = args;
  const allowUnmet = (flag(args, "allow-unmet") ?? "").split(",").filter((id) => id !== "");
  for (const id of allowUnmet) {
    if (!(recipe.preconditions ?? []).some((precondition) => precondition.id === id)) {
      throw new Error(`--allow-unmet: the recipe has no precondition ${id}`);
    }
    console.error(`Waiving precondition ${id}: the result is a test, not a public release.`);
  }
  if (command === "produce") {
    const out = NodePath.resolve(required(args, "out"));
    const report = produce({ commit: required(args, "commit"), out, recipe, allowUnmet });
    NodeFS.writeFileSync(`${out}.produce.json`, `${JSON.stringify(report, null, 2)}\n`);
    console.log(
      `Produced ${out} from ${report.commit}: ${report.removed.length} paths left out, ${report.changed.length} files changed or added. Report: ${out}.produce.json`,
    );
    return 0;
  }
  if (command === "tree") {
    const produced = NodePath.resolve(required(args, "produced"));
    const report = JSON.parse(
      NodeFS.readFileSync(`${produced}.produce.json`, "utf8"),
    ) as ProduceReport;
    const result = writeTree({
      report,
      produced,
      gitDir: NodePath.resolve(required(args, "git-dir")),
      message: flag(args, "message"),
    });
    console.log(`tree ${result.tree}${result.commit ? `\ncommit ${result.commit}` : ""}`);
    return 0;
  }
  if (command === "check") {
    const layer = flag(args, "layer");
    const findings = check({
      tree: NodePath.resolve(required(args, "tree")),
      built: args.includes("--built"),
      layer: layer === undefined ? undefined : NodePath.resolve(layer),
      recipe,
      allowUnmet,
    });
    for (const finding of findings) console.log(finding);
    console.log(
      findings.length === 0
        ? "No left-out item is reachable in the public tree, and every kept file is there unmodified."
        : `${findings.length} findings: left-out items reachable, or kept files missing or altered.`,
    );
    return findings.length === 0 ? 0 : 1;
  }
  console.error(USAGE);
  return 2;
}

if (import.meta.main) {
  try {
    process.exitCode = main(process.argv.slice(2));
  } catch (cause) {
    console.error(cause instanceof Error ? cause.message : String(cause));
    process.exitCode = 1;
  }
}

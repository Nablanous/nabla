// @effect-diagnostics nodeBuiltinImport:off globalConsole:off - a standalone codemod over the files of a git tree
// Rebrand codemod runner: --check writes nothing and exits 1 on any change or unclassified token;
// --apply writes stages 2-6 and stages them. The tools always run from this checkout's install.
import * as NodeChildProcess from "node:child_process";
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";
import * as NodeModule from "node:module";
import {
  classOf,
  isBinary,
  mapPath,
  matchesAny,
  rewriteFile,
  type AllowList,
  type Data,
  type Finding,
  type RebrandMap,
} from "./lib.ts";

const here = import.meta.dirname;
const require = NodeModule.createRequire(import.meta.url);

export interface RemoveEntry {
  readonly path: string;
  readonly unless_first_line?: string;
  readonly why: string;
}

export interface Loaded extends Data {
  readonly remove: ReadonlyArray<RemoveEntry>;
  /** Per package.json: dependencies only removed code used. */
  readonly droppedDependencies: Readonly<Record<string, ReadonlyArray<string>>>;
  readonly fmt: {
    readonly ignorePatterns: ReadonlyArray<string>;
    readonly sortPackageJson?: unknown;
    readonly overrides?: ReadonlyArray<{
      files: ReadonlyArray<string>;
      options: Record<string, unknown>;
    }>;
  };
}

export function loadData(dir: string = here): Loaded {
  const read = (name: string) => JSON.parse(NodeFS.readFileSync(NodePath.join(dir, name), "utf8"));
  return {
    map: read("map.json") as RebrandMap,
    allow: read("allow.json") as AllowList,
    remove: (read("remove.json") as { paths: RemoveEntry[] }).paths,
    droppedDependencies:
      (read("remove.json") as { dependencies?: Record<string, string[]> }).dependencies ?? {},
    fmt: read("fmt.json"),
  };
}

export interface PlannedFile {
  readonly from: string;
  readonly to: string;
  readonly text?: string;
  readonly changed: boolean;
  readonly binary: boolean;
}

export interface Plan {
  readonly removed: ReadonlyArray<string>;
  readonly files: ReadonlyArray<PlannedFile>;
  readonly unclassified: ReadonlyArray<Finding>;
  readonly refusedPaths: ReadonlyArray<string>;
  readonly collisions: ReadonlyArray<string>;
  readonly ruleCounts: Readonly<Record<string, number>>;
  readonly allowCounts: Readonly<Record<string, number>>;
  readonly allowMismatches: ReadonlyArray<string>;
}

function git(tree: string, args: ReadonlyArray<string>): string {
  return NodeChildProcess.execFileSync("git", ["-C", tree, ...args], {
    encoding: "utf8",
    maxBuffer: 1 << 30,
  });
}

export function listTrackedFiles(tree: string): string[] {
  // `-s` shows the mode, so gitlinks (160000, nested repositories) are left out
  return git(tree, ["ls-files", "-s", "-z"])
    .split("\0")
    .filter((entry) => entry.length > 0 && !entry.startsWith("160000 "))
    .map((entry) => entry.slice(entry.indexOf("\t") + 1))
    .sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
}

export function listFiles(tree: string): string[] {
  return listTrackedFiles(tree).filter((p) => NodeFS.existsSync(NodePath.join(tree, p)));
}

function readFirstLineIfPresent(tree: string, path: string): string | undefined {
  try {
    const text = NodeFS.readFileSync(NodePath.join(tree, path), "utf8");
    const nl = text.indexOf("\n");
    return (nl === -1 ? text : text.slice(0, nl)).replace(/\r$/, "");
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === "ENOENT") return undefined;
    throw err;
  }
}

export function removedPaths(
  tree: string,
  files: ReadonlyArray<string>,
  remove: ReadonlyArray<RemoveEntry>,
): Set<string> {
  const removed = new Set<string>();
  for (const entry of remove) {
    for (const file of files) {
      const hit = entry.path.endsWith("/") ? file.startsWith(entry.path) : file === entry.path;
      if (!hit) continue;
      if (entry.unless_first_line !== undefined) {
        const firstLine = readFirstLineIfPresent(tree, file);
        if (firstLine === undefined || firstLine === entry.unless_first_line) continue;
      } else if (!NodeFS.existsSync(NodePath.join(tree, file))) {
        continue;
      }
      removed.add(file);
    }
  }
  return removed;
}

const decoder = new TextDecoder("utf-8", { fatal: false, ignoreBOM: true });

export interface PlanOptions {
  readonly snapshot?: boolean;
  /** When false, unchanged `PlannedFile` entries omit `text` to reduce memory during checks. */
  readonly keepUnchangedText?: boolean;
  /** Invoked for each existing tracked text file read during planning. */
  readonly onFileText?: (file: string, text: string) => void;
}

interface ProcessedKeptFile {
  readonly file: string;
  readonly mapped: ReturnType<typeof mapPath>;
  readonly planned: PlannedFile;
  readonly unclassified: ReadonlyArray<Finding>;
  readonly ruleCounts?: Readonly<Record<string, number>>;
  readonly allowCounts?: Readonly<Record<string, number>>;
}

function processKeptFile(
  file: string,
  bytes: Uint8Array | undefined,
  skipped: boolean,
  data: Loaded,
  removed: ReadonlySet<string>,
  removedNames: ReadonlyArray<string>,
  roots: ReadonlyArray<string>,
  options: PlanOptions,
): ProcessedKeptFile {
  const mapped = mapPath(file, data);
  const unclassified: Finding[] = [];
  if (mapped.unclassified) {
    unclassified.push({
      path: file,
      line: 0,
      col: 0,
      ctx: "PATH",
      token: mapped.unclassified,
      reason: "path component",
    });
  }
  if (skipped || bytes === undefined || isBinary(bytes)) {
    return {
      file,
      mapped,
      planned: { from: file, to: mapped.to, changed: false, binary: true },
      unclassified,
    };
  }
  const text = decoder.decode(bytes);
  options.onFileText?.(file, text);
  const result = rewriteFile(file, text, data, options);
  if (result.unclassified.length > 0) unclassified.push(...result.unclassified);
  let out = result.text;
  out = structural(
    mapped.to,
    out,
    removed,
    removedNames,
    roots,
    data.droppedDependencies[mapped.to] ?? data.droppedDependencies[file] ?? [],
  );
  out = rewriteRemovedLinks(mapped.to, out, removed);
  const changed = out !== text;
  const keepText = options.keepUnchangedText !== false || changed;
  return {
    file,
    mapped,
    planned: {
      from: file,
      to: mapped.to,
      ...(keepText ? { text: out } : {}),
      changed,
      binary: false,
    },
    unclassified,
    ruleCounts: result.ruleCounts,
    allowCounts: result.allowCounts,
  };
}

function assemblePlan(
  removed: ReadonlySet<string>,
  processed: ReadonlyArray<ProcessedKeptFile | undefined>,
  data: Loaded,
  options: PlanOptions,
): Plan {
  const planned: PlannedFile[] = [];
  const unclassified: Finding[] = [];
  const refused: string[] = [];
  const ruleCounts: Record<string, number> = {};
  const allowCounts: Record<string, number> = {};
  const targets = new Map<string, string>();
  const collisions: string[] = [];
  for (const item of processed) {
    if (item === undefined) continue;
    const { file, mapped } = item;
    if (item.unclassified.length > 0) unclassified.push(...item.unclassified);
    if (mapped.refused) refused.push(mapped.refused);
    const lowerTarget = mapped.to.toLowerCase();
    const prior = targets.get(lowerTarget);
    if (prior !== undefined && prior !== file)
      collisions.push(`${prior} and ${file} -> ${mapped.to}`);
    targets.set(lowerTarget, file);
    if (mapped.to !== file) ruleCounts["path"] = (ruleCounts["path"] ?? 0) + 1;
    if (item.ruleCounts) {
      for (const [id, n] of Object.entries(item.ruleCounts))
        ruleCounts[id] = (ruleCounts[id] ?? 0) + n;
    }
    if (item.allowCounts) {
      for (const [id, n] of Object.entries(item.allowCounts))
        allowCounts[id] = (allowCounts[id] ?? 0) + n;
    }
    planned.push(item.planned);
  }
  const allowMismatches: string[] = [];
  for (const entry of data.allow.entries) {
    if (entry.count === undefined) continue;
    if (entry.scope === "fork" && options.snapshot) {
      if ((allowCounts[entry.id] ?? 0) > 0)
        allowMismatches.push(`${entry.id}: fork entry matches a snapshot`);
      continue;
    }
    if (options.snapshot) continue;
    const got = allowCounts[entry.id] ?? 0;
    if (got !== entry.count)
      allowMismatches.push(`${entry.id}: expected ${entry.count}, matched ${got}`);
  }
  return {
    removed: [...removed],
    files: planned,
    unclassified,
    refusedPaths: refused,
    collisions,
    ruleCounts,
    allowCounts,
    allowMismatches,
  };
}

export function plan(tree: string, data: Loaded, options: PlanOptions = {}): Plan {
  const tracked = listTrackedFiles(tree);
  const removed = removedPaths(tree, tracked, data.remove);
  const existingFiles =
    removed.size > 0 ? tracked.filter((p) => NodeFS.existsSync(NodePath.join(tree, p))) : tracked;
  const kept = existingFiles.filter((file) => !removed.has(file));
  const removedNames = removedPackageNames(data);
  const roots = removed.size > 0 ? removedRoots(existingFiles, removed) : [];
  const processed: Array<ProcessedKeptFile | undefined> = new Array(kept.length);
  for (let i = 0; i < kept.length; i++) {
    const file = kept[i]!;
    const abs = NodePath.join(tree, file);
    const cls = classOf(file, data.allow);
    if (cls && cls.mode === "skip") {
      if (removed.size === 0 && !NodeFS.existsSync(abs)) continue;
      processed[i] = processKeptFile(
        file,
        undefined,
        true,
        data,
        removed,
        removedNames,
        roots,
        options,
      );
      continue;
    }
    let bytes: Uint8Array;
    try {
      bytes = NodeFS.readFileSync(abs);
    } catch (err) {
      if ((err as NodeJS.ErrnoException).code === "ENOENT") continue;
      throw err;
    }
    processed[i] = processKeptFile(file, bytes, false, data, removed, removedNames, roots, options);
  }
  return assemblePlan(removed, processed, data, options);
}

const PLAN_READ_CONCURRENCY = 32;

export async function planAsync(
  tree: string,
  data: Loaded,
  options: PlanOptions = {},
): Promise<Plan> {
  const tracked = listTrackedFiles(tree);
  const removed = removedPaths(tree, tracked, data.remove);
  const existingFiles =
    removed.size > 0 ? tracked.filter((p) => NodeFS.existsSync(NodePath.join(tree, p))) : tracked;
  const kept = existingFiles.filter((file) => !removed.has(file));
  const removedNames = removedPackageNames(data);
  const roots = removed.size > 0 ? removedRoots(existingFiles, removed) : [];
  const processed: Array<ProcessedKeptFile | undefined> = new Array(kept.length);
  let next = 0;
  const workerCount = Math.min(PLAN_READ_CONCURRENCY, Math.max(1, kept.length));
  await Promise.all(
    Array.from({ length: workerCount }, async () => {
      while (next < kept.length) {
        const index = next++;
        const file = kept[index]!;
        const abs = NodePath.join(tree, file);
        const cls = classOf(file, data.allow);
        if (cls && cls.mode === "skip") {
          if (removed.size === 0) {
            try {
              await NodeFS.promises.access(abs);
            } catch (err) {
              if ((err as NodeJS.ErrnoException).code === "ENOENT") continue;
              throw err;
            }
          }
          processed[index] = processKeptFile(
            file,
            undefined,
            true,
            data,
            removed,
            removedNames,
            roots,
            options,
          );
          continue;
        }
        let bytes: Uint8Array;
        try {
          bytes = await NodeFS.promises.readFile(abs);
        } catch (err) {
          if ((err as NodeJS.ErrnoException).code === "ENOENT") continue;
          throw err;
        }
        processed[index] = processKeptFile(
          file,
          bytes,
          false,
          data,
          removed,
          removedNames,
          roots,
          options,
        );
      }
    }),
  );
  return assemblePlan(removed, processed, data, options);
}

function removedPackageNames(data: Loaded): ReadonlyArray<string> {
  return data.map.removedPackages;
}

// stage 5: structural rules (text edits on formatted files, so each keeps its own layout)

export function structural(
  path: string,
  text: string,
  removed: ReadonlySet<string>,
  removedNames: ReadonlyArray<string>,
  roots: ReadonlyArray<string>,
  droppedDependencies: ReadonlyArray<string> = [],
): string {
  if (
    /(^|\/)package\.json$/.test(path) &&
    !path.startsWith(".repos/") &&
    !path.includes("node_modules/")
  ) {
    // dependencies that only removed code used (remove.json lists them, so knip stays clean)
    const kept = text
      .split("\n")
      .filter(
        (line) =>
          !droppedDependencies.some((name) => line.startsWith(`    ${JSON.stringify(name)}: `)),
      );
    return packageJson(fixTrailingCommas(kept).join("\n"), removed, removedNames, roots);
  }
  if (path === "pnpm-workspace.yaml") {
    // drop package globs and allowBuilds keys that name a removed folder, and patchedDependencies
    // entries whose patch file is removed (with the comment lines that describe them)
    const kept = text.split("\n").filter((line) => {
      const glob = /^\s*-\s+["']?([^"'\s]+)["']?\s*$/.exec(line)?.[1];
      if (
        glob &&
        roots.some((root) => glob === `${root}/*` || glob === root || glob.startsWith(`${root}/`))
      )
        return false;
      return !roots.some((root) => line.includes(`:${root}/`) || line.includes(` ${root}/`));
    });
    const out: string[] = [];
    for (const line of kept) {
      const patch = /^ {2}\S.*: (patches\/\S+)\s*$/.exec(line)?.[1];
      if (patch && removed.has(patch)) {
        while (out.length > 0 && /^ {2}#/.test(out[out.length - 1]!)) out.pop();
        continue;
      }
      out.push(line);
    }
    return out.join("\n");
  }
  if (path === "third-party-licenses.config.json") return licensesConfig(text, removed);
  if (path === "knip.jsonc") return knipConfig(text, removed, roots);
  return text;
}

/** knip.jsonc: drop workspaces under a removed folder and entries that name a removed path. */
function knipConfig(
  text: string,
  removed: ReadonlySet<string>,
  roots: ReadonlyArray<string>,
): string {
  const gone = (path: string) => {
    const bare = path.replace(/\/\*\*$|\/\*$/, "");
    return removed.has(bare) || roots.some((root) => bare === root || bare.startsWith(`${root}/`));
  };
  const lines = text.split("\n");
  const out: string[] = [];
  let workspace: string | undefined;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]!;
    const open = /^ {4}"([^"]+)": \{$/.exec(line);
    if (open) {
      workspace = open[1]!;
      if (workspace !== "." && gone(workspace)) {
        while (i < lines.length && !/^ {4}\},?$/.test(lines[i]!)) i++;
        continue;
      }
    }
    if (workspace !== undefined && /^ {4}\},?$/.test(line)) workspace = undefined;
    const prefix = workspace === undefined || workspace === "." ? "" : `${workspace}/`;
    const item = /^\s+"([^"*]+(?:\/\*\*?)?)",?$/.exec(line)?.[1];
    if (item && workspace !== undefined && gone(`${prefix}${item}`)) continue;
    out.push(
      line.replace(/"([^"]+)", /g, (whole, value: string) =>
        workspace !== undefined && /^\s+"ignore": \[/.test(line) && gone(`${prefix}${value}`)
          ? ""
          : whole,
      ),
    );
  }
  // JSONC keeps its trailing commas
  return out.join("\n");
}

/** Folders (one or two levels deep) that the removal empties completely: `infra`, `apps/mobile`. */
export function removedRoots(files: ReadonlyArray<string>, removed: ReadonlySet<string>): string[] {
  const candidates = new Set<string>();
  for (const file of removed) {
    const parts = file.split("/");
    if (parts.length > 1) candidates.add(parts[0]!);
    if (parts.length > 2) candidates.add(`${parts[0]}/${parts[1]}`);
  }
  const kept = files.filter((file) => !removed.has(file));
  return [...candidates]
    .filter((folder) => !kept.some((file) => file.startsWith(`${folder}/`)))
    .filter(
      (folder, _, all) => !all.some((other) => other !== folder && folder.startsWith(`${other}/`)),
    )
    .sort();
}

function packageJson(
  text: string,
  removed: ReadonlySet<string>,
  removedNames: ReadonlyArray<string>,
  roots: ReadonlyArray<string>,
): string {
  let json: Record<string, unknown>;
  try {
    json = JSON.parse(text);
  } catch {
    return text;
  }
  const eol = text.includes("\r\n") ? "\r\n" : "\n";
  let lines = text.split(eol);
  if (json.private !== true) {
    const nameLine = lines.findIndex((line) => /^ {2}"name": /.test(line));
    if (nameLine >= 0) lines.splice(nameLine + 1, 0, '  "private": true,');
  }
  if (json.repository !== undefined) {
    const start = lines.findIndex((line) => /^ {2}"repository": /.test(line));
    if (start >= 0) {
      let end = start;
      if (/\{\s*$/.test(lines[start]!))
        while (end < lines.length && !/^ {2}\},?$/.test(lines[end]!)) end++;
      lines.splice(start, end - start + 1);
    }
  }
  const scripts = json.scripts as Record<string, string> | undefined;
  if (scripts) {
    const escape = (value: string) => value.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");
    const drop = Object.entries(scripts)
      .filter(
        ([, command]) =>
          [...removed].some((file) => command.includes(file)) ||
          roots.some((root) => new RegExp(`(?<![\\w/-])${escape(root)}(?![\\w-])`).test(command)) ||
          removedNames.some((name) =>
            new RegExp(`(?<![\\w@/-])${escape(name)}(?![\\w-])`).test(command),
          ),
      )
      .map(([key]) => key);
    for (const key of drop) {
      const at = lines.findIndex((line) => line.startsWith(`    ${JSON.stringify(key)}: `));
      if (at >= 0) lines.splice(at, 1);
    }
  }
  lines = fixTrailingCommas(lines);
  return lines.join(eol);
}

function fixTrailingCommas(lines: string[]): string[] {
  for (let i = 0; i < lines.length; i++) {
    const next = lines.slice(i + 1).find((line) => line.trim().length > 0);
    if (next && /^\s*[}\]]/.test(next) && /,\s*$/.test(lines[i]!))
      lines[i] = lines[i]!.replace(/,(\s*)$/, "$1");
  }
  return lines;
}

const MOBILE_BUNDLES = new Set(["mobile", "ios", "android"]);

function licensesConfig(text: string, removed: ReadonlySet<string>): string {
  const json = JSON.parse(text) as {
    customNotices?: Array<{ bundles?: string[]; noticeFile?: string }>;
  };
  if (!json.customNotices) return text;
  const lines = text.split("\n");
  // entries are formatted one per block at four spaces: "    {" ... "    },"
  const blocks: Array<[number, number]> = [];
  for (let i = 0; i < lines.length; i++) {
    if (lines[i] === "    {") {
      let j = i;
      while (j < lines.length && !/^ {4}\},?$/.test(lines[j]!)) j++;
      blocks.push([i, j]);
      i = j;
    }
  }
  if (blocks.length !== json.customNotices.length) return text;
  const drop = new Set<number>();
  json.customNotices.forEach((entry, index) => {
    const bundles = entry.bundles ?? [];
    const allMobile = bundles.length > 0 && bundles.every((bundle) => MOBILE_BUNDLES.has(bundle));
    const removedNotice = entry.noticeFile !== undefined && removed.has(entry.noticeFile);
    if (allMobile || removedNotice) drop.add(index);
  });
  if (drop.size === 0) return text;
  const out: string[] = [];
  let cursor = 0;
  blocks.forEach(([s, e], index) => {
    out.push(...lines.slice(cursor, s));
    if (!drop.has(index)) out.push(...lines.slice(s, e + 1));
    cursor = e + 1;
  });
  out.push(...lines.slice(cursor));
  return fixTrailingCommas(out).join("\n");
}

function rewriteRemovedLinks(path: string, text: string, removed: ReadonlySet<string>): string {
  if (!/\.mdx?$/.test(path) || removed.size === 0) return text;
  const dir = NodePath.posix.dirname(path);
  return text.replace(
    /\[([^\]\n]+)\]\(([^)\s#]+)(#[^)\s]*)?\)/g,
    (whole, label: string, target: string) => {
      if (/^[a-z]+:/i.test(target)) return whole;
      const resolved = NodePath.posix
        .normalize(NodePath.posix.join(dir, target))
        .replace(/\/$/, "");
      const hit =
        removed.has(resolved) || [...removed].some((file) => file.startsWith(`${resolved}/`));
      return hit ? label : whole;
    },
  );
}

// stage 6: format with the pinned oxfmt and fmt.json

async function formatFiles(
  tree: string,
  paths: ReadonlyArray<string>,
  data: Loaded,
): Promise<number> {
  const oxfmt = require("oxfmt") as {
    format: (
      file: string,
      text: string,
      options: Record<string, unknown>,
    ) => Promise<{ code: string; errors: ReadonlyArray<{ message: string }> }>;
  };
  let changed = 0;
  const base: Record<string, unknown> = {};
  if (data.fmt.sortPackageJson !== undefined) base.sortPackageJson = data.fmt.sortPackageJson;
  for (const path of paths) {
    if (
      matchesAny(
        path,
        data.fmt.ignorePatterns.flatMap((glob) =>
          glob.includes("/") ? [glob] : [glob, `**/${glob}`, `**/${glob}/**`, `${glob}/**`],
        ),
      )
    )
      continue;
    if (
      !/\.(?:[cm]?[jt]sx?|json|jsonc|json5|md|mdx|ya?ml|css|scss|less|html|toml|graphql|vue)$/.test(
        path,
      )
    )
      continue;
    const options = { ...base };
    for (const override of data.fmt.overrides ?? [])
      if (matchesAny(path, override.files)) Object.assign(options, override.options);
    const abs = NodePath.join(tree, path);
    const text = NodeFS.readFileSync(abs, "utf8");
    // oxfmt can need a second pass on a member chain that a longer name broke, so run it to a
    // fixed point; f(f(x)) = f(x) depends on it
    let code = text;
    let failed = false;
    for (let pass = 0; pass < 4; pass++) {
      const result = await oxfmt.format(path, code, options);
      if (result.errors.length > 0) {
        failed = true;
        break;
      }
      if (result.code === code) break;
      code = result.code;
    }
    if (failed) continue;
    if (code !== text) {
      NodeFS.writeFileSync(abs, code);
      changed++;
    }
  }
  return changed;
}

// stage 2-6 writer

export async function apply(
  tree: string,
  data: Loaded,
  result: Plan,
): Promise<{ formatted: number }> {
  if (
    result.unclassified.length > 0 ||
    result.refusedPaths.length > 0 ||
    result.collisions.length > 0
  ) {
    throw new Error("refusing to apply: unclassified tokens, refused paths or collisions remain");
  }
  // stage 2
  const removedDirs = data.remove
    .filter((entry) => entry.path.endsWith("/"))
    .map((entry) => entry.path);
  if (result.removed.length > 0) {
    const chunks: string[][] = [];
    for (let i = 0; i < result.removed.length; i += 200)
      chunks.push(result.removed.slice(i, i + 200));
    for (const chunk of chunks) git(tree, ["rm", "-q", "--", ...chunk]);
  }
  for (const dir of removedDirs) {
    const abs = NodePath.join(tree, dir);
    if (
      NodeFS.existsSync(abs) &&
      NodePath.resolve(abs).startsWith(NodePath.resolve(tree) + NodePath.sep)
    ) {
      NodeFS.rmSync(abs, { recursive: true, force: true });
    }
  }
  // stage 3: whole folders first (they carry untracked build state), then single files
  for (const [from, to] of Object.entries(data.map.paths)) {
    if (!from.endsWith("/")) continue;
    const absFrom = NodePath.join(tree, from);
    const absTo = NodePath.join(tree, to);
    if (NodeFS.existsSync(absFrom) && !NodeFS.existsSync(absTo)) {
      NodeFS.mkdirSync(NodePath.dirname(absTo), { recursive: true });
      NodeFS.renameSync(absFrom, absTo);
    }
  }
  const touched: string[] = [];
  for (const file of result.files) {
    const absFrom = NodePath.join(tree, file.from);
    const absTo = NodePath.join(tree, file.to);
    if (file.to !== file.from && NodeFS.existsSync(absFrom)) {
      NodeFS.mkdirSync(NodePath.dirname(absTo), { recursive: true });
      NodeFS.renameSync(absFrom, absTo);
      pruneEmptyDirs(tree, NodePath.dirname(file.from));
    }
    // stage 4-5
    if (file.changed && file.text !== undefined) {
      NodeFS.writeFileSync(absTo, file.text);
      touched.push(file.to);
    }
  }
  // stage 6
  const formatted = await formatFiles(tree, touched, data);
  git(tree, ["add", "-A", "--", "."]);
  return { formatted };
}

function pruneEmptyDirs(tree: string, dir: string): void {
  let current = dir;
  while (current && current !== "." && current !== "/") {
    const abs = NodePath.join(tree, current);
    if (!NodeFS.existsSync(abs) || NodeFS.readdirSync(abs).length > 0) return;
    NodeFS.rmdirSync(abs);
    current = NodePath.posix.dirname(current);
  }
}

// CLI

function summarize(result: Plan) {
  const changed = result.files.filter((file) => file.changed).length;
  const renamed = result.files.filter((file) => file.to !== file.from).length;
  return {
    removed: result.removed.length,
    renamed,
    changed,
    unclassified: result.unclassified.length,
    refusedPaths: result.refusedPaths.length,
    collisions: result.collisions.length,
    allowMismatches: result.allowMismatches.length,
  };
}

async function main(argv: ReadonlyArray<string>) {
  const arg = (name: string) => {
    const at = argv.indexOf(name);
    return at === -1 ? undefined : argv[at + 1];
  };
  const tree = NodePath.resolve(arg("--tree") ?? process.cwd());
  const mode = argv.includes("--apply") ? "apply" : "check";
  const snapshot = argv.includes("--snapshot");
  const reportPath = arg("--report");
  const data = loadData();
  const result = await planAsync(tree, data, { snapshot });
  const summary = summarize(result);
  if (reportPath) {
    NodeFS.writeFileSync(
      reportPath,
      JSON.stringify(
        {
          summary,
          ruleCounts: Object.fromEntries(Object.entries(result.ruleCounts).sort()),
          allowCounts: result.allowCounts,
          allowMismatches: result.allowMismatches,
          refusedPaths: result.refusedPaths,
          collisions: result.collisions,
          unclassified: result.unclassified,
          renames: result.files.filter((f) => f.to !== f.from).map((f) => [f.from, f.to]),
        },
        null,
        1,
      ),
    );
  }
  console.log(JSON.stringify(summary));
  for (const finding of result.unclassified.slice(0, 40)) {
    console.log(
      `${finding.path}:${finding.line}:${finding.col} ${finding.ctx} ${finding.token} (${finding.reason})`,
    );
  }
  for (const line of [
    ...result.refusedPaths,
    ...result.collisions,
    ...result.allowMismatches,
  ].slice(0, 40))
    console.log(line);
  if (mode === "check") {
    const dirty = summary.changed > 0 || summary.renamed > 0 || summary.removed > 0;
    process.exitCode =
      dirty ||
      summary.unclassified > 0 ||
      summary.refusedPaths > 0 ||
      summary.collisions > 0 ||
      summary.allowMismatches > 0
        ? 1
        : 0;
    return;
  }
  if (summary.allowMismatches > 0) {
    process.exitCode = 1;
    return;
  }
  const { formatted } = await apply(tree, data, result);
  console.log(JSON.stringify({ applied: true, formatted }));
}

if (import.meta.main) await main(process.argv.slice(2));

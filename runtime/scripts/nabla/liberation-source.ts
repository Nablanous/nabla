// @effect-diagnostics nodeBuiltinImport:off globalConsole:off globalFetch:off - A release tool run by hand with plain Node, before any Effect runtime.
/**
 * Nabla: fetches and checks the corresponding source of pdf.js's Liberation Sans 1.07.4 fonts, which
 * the public tree keeps (Nabla D666). Every release attaches the archive; this tool gets it from
 * Debian and proves it is the one public-tree.json records. Nothing is committed.
 */
import * as NodeCrypto from "node:crypto";
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

import { readRecipe } from "./public-tree.ts";

export interface SourceArchive {
  readonly file: string;
  readonly size: number;
  readonly sha1: string;
  readonly urls: ReadonlyArray<string>;
}

/** The archive record of the kept item `id` in public-tree.json. */
export function sourceArchive(id = "pdfjs-liberation-fonts"): SourceArchive {
  const item = (readRecipe().kept ?? []).find((entry) => entry.id === id);
  if (item?.source === undefined) {
    throw new Error(`public-tree.json has no kept item ${id} with a source`);
  }
  return item.source;
}

/** What is wrong with `bytes` as `archive`; empty when the size and SHA-1 both match. */
export function archiveProblems(bytes: Uint8Array, archive: SourceArchive): Array<string> {
  const problems: Array<string> = [];
  if (bytes.length !== archive.size) {
    problems.push(`size ${bytes.length} B, expected ${archive.size} B`);
  }
  const sha1 = NodeCrypto.createHash("sha1").update(bytes).digest("hex");
  if (sha1 !== archive.sha1) problems.push(`SHA-1 ${sha1}, expected ${archive.sha1}`);
  return problems;
}

/** Downloads the archive into `out`, trying each URL in turn; only a verified file gets its name. */
async function fetchArchive(archive: SourceArchive, out: string): Promise<string> {
  NodeFS.mkdirSync(out, { recursive: true });
  const target = NodePath.join(out, archive.file);
  if (NodeFS.existsSync(target)) {
    const problems = archiveProblems(NodeFS.readFileSync(target), archive);
    if (problems.length === 0) return target;
    throw new Error(`${target} exists and is not the archive: ${problems.join("; ")}`);
  }
  const failures: Array<string> = [];
  for (const url of archive.urls) {
    try {
      const response = await fetch(url, { redirect: "follow" });
      if (!response.ok) {
        failures.push(`${url}: HTTP ${response.status}`);
        continue;
      }
      const bytes = new Uint8Array(await response.arrayBuffer());
      const problems = archiveProblems(bytes, archive);
      if (problems.length > 0) {
        failures.push(`${url}: ${problems.join("; ")}`);
        continue;
      }
      const partial = `${target}.partial`;
      NodeFS.writeFileSync(partial, bytes);
      NodeFS.renameSync(partial, target);
      return target;
    } catch (cause) {
      failures.push(`${url}: ${cause instanceof Error ? cause.message : String(cause)}`);
    }
  }
  throw new Error(`could not fetch ${archive.file}:\n${failures.join("\n")}`);
}

const USAGE = [
  "Usage:",
  "  node scripts/nabla/liberation-source.ts fetch --out <dir>",
  "      Download fonts-liberation_1.07.4.orig.tar.gz from Debian's pool, or else its snapshot archive,",
  "      into <dir>, and keep it only when its size and SHA-1 are the ones public-tree.json records.",
  "  node scripts/nabla/liberation-source.ts verify --file <path>",
  "      Check a copy you already have (the one a release is about to attach).",
].join("\n");

async function main(args: ReadonlyArray<string>): Promise<number> {
  const archive = sourceArchive();
  const value = (name: string) => {
    const index = args.indexOf(`--${name}`);
    return index >= 0 ? args[index + 1] : undefined;
  };
  const [command] = args;
  if (command === "fetch" && value("out") !== undefined) {
    const file = await fetchArchive(archive, NodePath.resolve(value("out")!));
    console.log(`${file}: ${archive.size} B, SHA-1 ${archive.sha1}`);
    return 0;
  }
  if (command === "verify" && value("file") !== undefined) {
    const file = NodePath.resolve(value("file")!);
    const problems = archiveProblems(NodeFS.readFileSync(file), archive);
    for (const problem of problems) console.log(`${file}: ${problem}`);
    if (problems.length === 0) console.log(`${file}: ${archive.size} B, SHA-1 ${archive.sha1}`);
    return problems.length === 0 ? 0 : 1;
  }
  console.error(USAGE);
  return 2;
}

if (import.meta.main) {
  main(process.argv.slice(2)).then(
    (code) => {
      process.exitCode = code;
    },
    (cause: unknown) => {
      console.error(cause instanceof Error ? cause.message : String(cause));
      process.exitCode = 1;
    },
  );
}

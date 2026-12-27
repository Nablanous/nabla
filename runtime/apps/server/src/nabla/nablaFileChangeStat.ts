import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";

type FileChange = Extract<OrchestrationV2TurnItem, { readonly type: "file_change" }>;
interface FileChangeStat {
  readonly additions: number;
  readonly deletions: number;
}

const HUNK = /^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@/u;

/** Counts by the lines each hunk says it has, so a removed line that reads `--- a` counts too. */
function countPatch(patch: string): FileChangeStat | undefined {
  let [additions, deletions, hunks, oldLines, newLines] = [0, 0, 0, 0, 0];
  for (const line of patch.split("\n")) {
    if (oldLines === 0 && newLines === 0) {
      const hunk = HUNK.exec(line);
      if (hunk === null) continue;
      hunks += 1;
      oldLines = Number(hunk[1] ?? 1);
      newLines = Number(hunk[2] ?? 1);
    } else if (line.startsWith("+")) {
      additions += 1;
      newLines -= 1;
    } else if (line.startsWith("-")) {
      deletions += 1;
      oldLines -= 1;
    } else if (!line.startsWith("\\")) {
      oldLines -= 1;
      newLines -= 1;
    }
  }
  return hunks > 0 && oldLines === 0 && newLines === 0 ? { additions, deletions } : undefined;
}

const countLines = (text: string) =>
  text === "" ? 0 : text.split("\n").length - (text.endsWith("\n") ? 1 : 0);

/**
 * How many lines an edit added and removed, for clients that get no patch (Nabla D790). Harnesses
 * send the patch but no count. Undefined for an edit that did not finish, one of several files,
 * whose patch names only the first, and a patch that ends in `cutMark`, since the rest is missing.
 */
export function nablaFileChangeStat(item: FileChange, cutMark: string): FileChangeStat | undefined {
  const { additions, deletions, diffStr, changes = [] } = item;
  if (item.status !== "completed" || additions !== undefined || deletions !== undefined) return;
  if (!diffStr?.trim() || diffStr.endsWith(cutMark) || changes.length > 1) return;
  const counted = countPatch(diffStr);
  if (counted !== undefined) return counted;
  // Codex sends the whole file in place of a patch for one it created or deleted.
  const operation = changes[0]?.operation;
  if (operation === "add") return { additions: countLines(diffStr), deletions: 0 };
  if (operation === "delete") return { additions: 0, deletions: countLines(diffStr) };
}

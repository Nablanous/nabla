import type { OrchestrationV2TurnItem, RunId } from "@nabla-engine/contracts";

type Step = Pick<OrchestrationV2TurnItem, "type" | "runId" | "status">;

const spelled = (path: string) => path.replaceAll("\\", "/").toLowerCase();

const writtenPaths = (step: Step): ReadonlyArray<string> => {
  if (step.type !== "file_change" || step.status !== "completed") return [];
  const { changes, fileName } = step as Extract<OrchestrationV2TurnItem, { type: "file_change" }>;
  if (!changes || changes.length === 0) return [fileName];
  return changes.flatMap(({ path, oldPath }) => (oldPath ? [path, oldPath] : [path]));
};

/**
 * The files of a turn's checkpoint that the chat's own file tools wrote. Agents share the folder of
 * their project, so the checkpoint also holds what the others changed there in the same time.
 */
export function ownChangedFiles<File extends { readonly path: string }>(
  files: ReadonlyArray<File>,
  steps: ReadonlyArray<Step>,
  runId: RunId,
): ReadonlyArray<File> {
  // The longest name first: `/work/shop/public/style.css` is `public/style.css`, not `style.css`.
  const known = files
    .map((file) => ({ file, name: `/${spelled(file.path)}` }))
    .toSorted((left, right) => right.name.length - left.name.length);
  const own = new Set<File>();
  for (const step of steps) {
    if (step.runId !== runId) continue;
    for (const path of writtenPaths(step)) {
      const written = `/${spelled(path)}`;
      const found = known.find(({ name }) => written.endsWith(name));
      if (found) own.add(found.file);
    }
  }
  return files.filter((file) => own.has(file));
}

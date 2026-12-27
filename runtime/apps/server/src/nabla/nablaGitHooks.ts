/**
 * Git the engine runs by itself, such as a checkpoint after every turn, runs no repository hooks.
 * Tools like Husky keep hooks inside the repository, where an agent limited to editing files can
 * write one. Commands a person starts keep their hooks.
 */

// Below a file, where nobody can put a hook. Git for Windows reads `/dev/null` as a folder named
// `nul` inside the repository, which a file tool can create.
export const NO_HOOKS_PATH = process.execPath;

/** Turns hooks off for one command that would otherwise keep them. */
export const NO_HOOKS_ARGS = ["-c", `core.hooksPath=${NO_HOOKS_PATH}`] as const;

const OPTIONS_WITH_VALUE = new Set([
  "-C",
  "-c",
  "--config-env",
  "--git-dir",
  "--namespace",
  "--work-tree",
]);

const STARTED_BY_A_PERSON = new Set([
  "checkout",
  "cherry-pick",
  "clone",
  "commit",
  "hook",
  "merge",
  "pull",
  "push",
  "rebase",
  "revert",
  "switch",
]);

// The commit wrapper asks these for the folder of the person's hooks.
const NAMES_THE_HOOKS_FOLDER = new Set(["config", "rev-parse"]);

export function skipsGitHooks(args: ReadonlyArray<string>): boolean {
  let index = 0;
  while (args[index]?.startsWith("-")) index += OPTIONS_WITH_VALUE.has(args[index]!) ? 2 : 1;
  const command = args[index];
  if (command === undefined) return false;
  if (command === "worktree") return args[index + 1] !== "add";
  return !STARTED_BY_A_PERSON.has(command) && !NAMES_THE_HOOKS_FOLDER.has(command);
}

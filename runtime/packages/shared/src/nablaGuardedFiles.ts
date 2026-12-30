/**
 * Files that start programs by themselves, so an agent that must ask before commands could run
 * one by writing them: Claude Code's protected paths and the folders of other agents' settings.
 * https://code.claude.com/docs/en/permission-modes#protected-paths
 */
const FOLDERS = [
  ".git",
  ".config/git",
  // Where projects keep the hooks that git or a hook manager runs.
  ".githooks",
  ".git-hooks",
  ".hg",
  ".jj",
  ".husky",
  ".vscode",
  ".vs",
  ".idea",
  ".run",
  ".zed",
  ".helix",
  ".vim",
  ".devcontainer",
  ".cargo",
  ".mvn",
  ".yarn",
  ".mise",
  ".config/mise",
  ".agent",
  ".agents",
  "_agent",
  "_agents",
  ".amp",
  ".augment",
  ".claude",
  ".cline",
  ".clinerules",
  ".codex",
  ".continue",
  ".cursor",
  ".devin",
  ".dsh",
  ".factory",
  ".gemini",
  ".github/agents",
  ".github/copilot",
  ".github/hooks",
  ".grok",
  ".hermes",
  ".kilo",
  ".kilocode",
  ".kimi",
  ".kimi-code",
  ".kiro",
  ".omp",
  ".opencode",
  ".pi",
  ".qwen",
  ".roo",
  ".trae",
  ".vibe",
  ".windsurf",
  // Nabla's own, with the rules it gives the agents.
  ".nabla-engine",
  ".nabla-runtime",
  "nabla/data",
  "nabla/engine/userdata",
];
const FILES = [
  // Any folder with one can be a git repository, whose `config` beside it names programs.
  "head",
  // Git runs a file with one of these names in any folder that `core.hooksPath` names.
  "applypatch-msg",
  "pre-applypatch",
  "post-applypatch",
  "pre-commit",
  "pre-merge-commit",
  "prepare-commit-msg",
  "commit-msg",
  "post-commit",
  "pre-rebase",
  "post-checkout",
  "post-merge",
  "pre-push",
  "pre-receive",
  "update",
  "proc-receive",
  "post-receive",
  "post-update",
  "reference-transaction",
  "push-to-checkout",
  "pre-auto-gc",
  "post-rewrite",
  "sendemail-validate",
  "fsmonitor-watchman",
  "p4-changelist",
  "p4-prepare-changelist",
  "p4-post-changelist",
  "p4-pre-submit",
  "post-index-change",
  ".gitconfig",
  ".gitmodules",
  ".pre-commit-config.yaml",
  ".pre-commit-config.yml",
  "prek.toml",
  ".overcommit.yml",
  ".local-overcommit.yml",
  "captainhook.json",
  "grumphp.yml",
  ".bashrc",
  ".bash_profile",
  ".bash_login",
  ".bash_aliases",
  ".bash_logout",
  ".profile",
  ".zshrc",
  ".zshenv",
  ".zprofile",
  ".zlogin",
  ".zlogout",
  "profile.ps1",
  "Microsoft.PowerShell_profile.ps1",
  ".envrc",
  "mise.toml",
  ".mise.toml",
  "mise.local.toml",
  ".mise.local.toml",
  ".npmrc",
  ".pnpmfile.cjs",
  ".pnp.cjs",
  ".pnp.loader.mjs",
  ".yarnrc",
  ".yarnrc.yml",
  "bunfig.toml",
  ".bunfig.toml",
  ".bazelrc",
  ".bazelversion",
  ".bazeliskrc",
  "gradle-wrapper.properties",
  "maven-wrapper.properties",
  ".devcontainer.json",
  ".ripgreprc",
  ".exrc",
  "_exrc",
  ".vimrc",
  "_vimrc",
  ".nvimrc",
  ".nvim.lua",
  // What these tools run first when they start in the folder.
  ".Rprofile",
  ".pdbrc",
  ".gdbinit",
  ".lldbinit",
  ".irbrc",
  ".pryrc",
  ".ghci",
  ".octaverc",
  "pyrightconfig.json",
  ".mcp.json",
  ".claude.json",
  "opencode.json",
  "opencode.jsonc",
  "tui.json",
  "tui.jsonc",
  "kilo.json",
  "kilo.jsonc",
  "crush.json",
  ".crush.json",
  ".aider.conf.yml",
];
/** Names with every ending: a hook manager's commands, and what cmd.exe runs for a tool's name. */
const FAMILIES = [
  {
    names: ["lefthook", ".lefthook", "lefthook-local", ".lefthook-local"],
    endings: ["yml", "yaml", "toml", "json", "jsonc"],
  },
  {
    names: ["git", "gh", "node", "npm", "npx", "pnpm", "yarn", "bun", "python", "py", "pip", "uv"],
    endings: ["bat", "cmd", "com", "exe", "vbs"],
  },
];
/** An editor's file for several folders, which may name tasks and programs as `.vscode` does. */
const ENDING = ".code-workspace";
/** One that only its folder tells: `src/mcp.json` is an ordinary file. */
const PLACE = ".github/mcp.json";

const GUARDED_FILES: ReadonlyArray<string> = [
  ...FILES,
  ...FAMILIES.flatMap(({ names, endings }) =>
    names.flatMap((name) => endings.map((ending) => `${name}.${ending}`)),
  ),
];
const GUARDED_NAMES = new Set(GUARDED_FILES.map((file) => file.toLowerCase()));

// Windows programs open `.git::$INDEX_ALLOCATION`, `.git.` and `.git ` as `.git`.
function openedName(name: string): string {
  const stream = name.indexOf(":");
  let end = stream < 0 ? name.length : stream;
  while (end > 0 && (name[end - 1] === "." || name[end - 1] === " ")) end--;
  return name.slice(0, end).toLowerCase();
}

const openedNames = (path: string) =>
  path
    .split(/[\\/]+/u)
    .map(openedName)
    .filter(Boolean);

/** Whether a file, by its path inside a project, starts programs by itself. */
export function isGuardedFile(relativePath: string): boolean {
  const names = openedNames(relativePath);
  const name = names.at(-1) ?? "";
  const opened = `/${names.join("/")}/`;
  return (
    // A repository without a work folder is named like `app.git`.
    opened.includes(".git/") ||
    FOLDERS.some((folder) => opened.includes(`/${folder}/`)) ||
    opened.endsWith(`/${PLACE}/`) ||
    GUARDED_NAMES.has(name) ||
    name.endsWith(ENDING)
  );
}

/** Whether git reads a file of this name, where a `HEAD` lies beside it, as a repository's settings. */
export function isGitSettingsName(relativePath: string): boolean {
  return /^config(?:\.worktree)?$/u.test(openedNames(relativePath).at(-1) ?? "");
}

/** The files that hold keys by the app's own rule (`_secret_name` in `backend/approval_policy.py`). */
const KEY_FOLDERS = [".ssh", ".aws"];
const KEY_FILE =
  /\.env(?:\.|$)|^(?:\.netrc|\.npmrc|\.pypirc|\.git-credentials|auth\.json|\.?credentials\.json)$|^id_(?:rsa|ed25519)|\.(?:pem|key|p12|pfx)$|(?:secret|token).*\.json$/u;

/** Whether a file, by its path inside a project, holds keys: an agent asks before it reads one. */
export function holdsKeys(relativePath: string): boolean {
  const names = openedNames(relativePath);
  const name = names.at(-1) ?? "";
  return (
    KEY_FOLDERS.some((folder) => names.includes(folder)) ||
    (KEY_FILE.test(name) && !name.endsWith(".env.example"))
  );
}

/**
 * What the path of every such file has in it, for an agent that takes a pattern: some more files
 * have it too, for which Nabla answers. JavaScript, grep and Windows' findstr read these alike.
 */
export const KEY_FILE_PATTERNS: ReadonlyArray<string> = [
  "\\.env",
  "\\.netrc",
  "\\.npmrc",
  "\\.pypirc",
  "\\.git-credentials",
  "auth\\.json",
  "credentials\\.json",
  "id_rsa",
  "id_ed25519",
  "\\.pem",
  "\\.key",
  "\\.p12",
  "\\.pfx",
  "secret.*\\.json",
  "token.*\\.json",
  "\\.ssh",
  "\\.aws",
  // A short name of Windows, such as `ENV~1`, says nothing of the file.
  "~[0-9]",
];

/** Endings of source and prose. A list, since any other ending may be a file with keys. */
const PLAIN_ENDINGS = new Set(
  (
    "astro bat c cc cjs clj cmake cpp cs css csv cts cxx dart ex exs go gradle graphql groovy h hpp " +
    "hs htm html ipynb java jl js jsx kt kts less lua m md mdx mjs ml mm mts nix php pl proto ps1 " +
    "py pyi r rb rs rst sass scala scss sh sql svelte svg swift tex toml ts tsx txt vue xml yaml " +
    "yml zig"
  ).split(" "),
);

/**
 * Whether a search of files that is narrowed to `glob` may read files that hold keys. Without one
 * a search leaves out hidden and ignored files, and with one it reads those that the glob names.
 */
export function globMayHoldKeys(glob: string): boolean {
  const parts = glob
    // `*.{ts,tsx}` is as plain as its endings. Any other choice in braces may be anything.
    .replace(/\{([\w,]+)\}/gu, (_choice, endings: string) =>
      endings.split(",").every((ending) => PLAIN_ENDINGS.has(ending.toLowerCase())) ? "ts" : "*",
    )
    .split(/[\s,]+/u)
    .filter(Boolean);
  return parts.some((part) => {
    const name = part.split("/").at(-1) ?? "";
    const ending = /\.(\w+)$/u.exec(name)?.[1]?.toLowerCase() ?? "";
    if (part.includes("!")) return true;
    if (PLAIN_ENDINGS.has(ending)) return false;
    return !(ending === "json" && /^[\w.-]+$/u.test(name) && !holdsKeys(name));
  });
}

/** Every way to write a name: a rule may mind the case where the folder's file system does not. */
const spellings = (name: string): ReadonlyArray<string> =>
  Array.from(name).reduce<ReadonlyArray<string>>(
    (begun, letter) =>
      begun.flatMap((start) =>
        [...new Set([letter, letter.toUpperCase()])].map((one) => start + one),
      ),
    [""],
  );

const wildcardsIn = (folder: string): ReadonlyArray<string> => {
  if (folder.startsWith(".")) return [`*${folder}/*`];
  // The installed app writes `Nabla`.
  const name = folder.replace(/^nabla/u, "?abla");
  return [`${name}/*`, `*/${name}/*`];
};

/** The same files as wildcards whose `*` also crosses folders, with Windows' other names for them. */
export const GUARDED_FILE_WILDCARDS: ReadonlyArray<string> = [
  ...spellings(".git").flatMap((git) => [`*${git}`, `*${git}/*`]),
  ...FOLDERS.filter((folder) => folder !== ".git").flatMap(wildcardsIn),
  ...GUARDED_FILES.flatMap((file) => (file === "head" ? spellings(file) : [file])).flatMap(
    // `*head` would also name `overhead`.
    (file) => (file.includes(".") ? [`*${file}`] : [file, `*/${file}`]),
  ),
  `*${ENDING}`,
  `*${PLACE}`,
  "*:$*",
  "*~?*",
];

/**
 * These for a program that also compares the folders above the chat's, as OpenCode 1 does without
 * git: Nabla's own folder holds the chats without a project, whose every file it would name.
 */
export function guardedFileWildcardsFor(chatFolder: string | null): ReadonlyArray<string> {
  const above = `/${openedNames(chatFolder ?? "").join("/")}/`;
  const around = FOLDERS.filter(
    (folder) => folder.includes("nabla") && above.includes(`/${folder}/`),
  ).flatMap(wildcardsIn);
  return GUARDED_FILE_WILDCARDS.filter((wildcard) => !around.includes(wildcard));
}

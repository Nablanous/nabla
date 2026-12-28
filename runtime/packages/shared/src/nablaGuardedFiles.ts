/**
 * Files that start programs by themselves, so an agent that must ask before commands could run
 * one by writing them: Claude Code's protected paths and the folders of other agents' settings.
 * https://code.claude.com/docs/en/permission-modes#protected-paths
 */
const FOLDERS = [
  ".git",
  ".config/git",
  ".husky",
  ".vscode",
  ".idea",
  ".devcontainer",
  ".cargo",
  ".mvn",
  ".yarn",
  ".agent",
  ".agents",
  ".claude",
  ".codex",
  ".cursor",
  ".dsh",
  ".factory",
  ".gemini",
  ".grok",
  ".hermes",
  ".kimi",
  ".kimi-code",
  ".opencode",
];
const FILES = [
  ".gitconfig",
  ".gitmodules",
  ".pre-commit-config.yaml",
  "lefthook.yml",
  "lefthook.yaml",
  ".lefthook.yml",
  ".lefthook.yaml",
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
  ".envrc",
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
  "pyrightconfig.json",
  ".mcp.json",
  ".claude.json",
  "opencode.json",
  "opencode.jsonc",
];

// Windows programs open `.git::$INDEX_ALLOCATION`, `.git.` and `.git ` as `.git`.
const openedName = (name: string) =>
  name
    .replace(/:.*$/su, "")
    .replace(/[. ]+$/u, "")
    .toLowerCase();

/** Whether a file, by its path inside a project, starts programs by itself. */
export function isGuardedFile(relativePath: string): boolean {
  const names = relativePath
    .split(/[\\/]+/u)
    .map(openedName)
    .filter(Boolean);
  const opened = `/${names.join("/")}/`;
  return (
    FOLDERS.some((folder) => opened.includes(`/${folder}/`)) || FILES.includes(names.at(-1) ?? "")
  );
}

/** Whether a file, by its path inside a project, holds keys: an agent asks before it reads one. */
export function holdsKeys(relativePath: string): boolean {
  const name = openedName(relativePath.split(/[\\/]+/u).at(-1) ?? "");
  return /\.env(?:\.|$)/u.test(name) && !name.endsWith(".env.example");
}

/** Every way to write `.git`: a rule may mind the case where the folder's file system does not. */
const GIT_NAMES = ["g", "G"].flatMap((g) =>
  ["i", "I"].flatMap((i) => ["t", "T"].map((t) => `.${g}${i}${t}`)),
);

/** The same files as wildcards whose `*` also crosses folders, with Windows' other names for them. */
export const GUARDED_FILE_WILDCARDS: ReadonlyArray<string> = [
  ...GIT_NAMES.flatMap((git) => [`*${git}`, `*${git}/*`]),
  ...FOLDERS.filter((folder) => folder !== ".git").map((folder) => `*${folder}/*`),
  ...FILES.map((file) => `*${file}`),
  "*:$*",
  "*~?*",
];

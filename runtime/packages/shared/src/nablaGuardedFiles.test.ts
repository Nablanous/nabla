import { describe, expect, it } from "vite-plus/test";

import {
  globMayHoldKeys,
  GUARDED_FILE_WILDCARDS,
  guardedFileWildcardsFor,
  holdsKeys,
  isGitSettingsName,
  isGuardedFile,
  KEY_FILE_PATTERNS,
} from "./nablaGuardedFiles.ts";

const GUARDED = [
  ".git",
  ".git/config",
  ".git\\hooks\\pre-commit",
  "vendor/lib/.git/config",
  ".GIT/config",
  ".git::$INDEX_ALLOCATION/config",
  ".husky/pre-commit",
  ".claude/settings.json",
  ".codex/config.toml",
  ".dsh/skills/go/SKILL.md",
  "packages/app/.vscode/tasks.json",
  ".config/git/config",
  ".mcp.json",
  "home/.bashrc",
  // A folder with these is a git repository, and git reads its settings wherever it is run below.
  "docs/HEAD",
  "docs\\Head",
  "fixtures/app.git/config",
  ".hg/hgrc",
  ".jj/repo/config.toml",
  // What an editor starts by itself when the folder is opened, or offers as a task.
  ".zed/settings.json",
  ".vs/tasks.vs.json",
  ".run/build.run.xml",
  "web/.helix/languages.toml",
  ".vim/coc-settings.json",
  ".nvim.lua",
  "src/.exrc",
  "_vimrc",
  ".npmrc::$DATA",
  // Git runs its hooks from any folder that `core.hooksPath` names.
  "scripts/hooks/pre-commit",
  "tools\\Post-Checkout",
  "hooks/update",
  "update",
  ".githooks/lib.sh",
  "lefthook.toml",
  ".config/lefthook-local.json",
  ".overcommit.yml",
  "app.code-workspace",
  ".mise.toml",
  ".config/mise/conf.d/x.toml",
  "analysis/.Rprofile",
  "Documents/PowerShell/Microsoft.PowerShell_profile.ps1",
  // cmd.exe runs these from the open folder when a person types `git` or `npm`.
  "git.bat",
  "web/NPM.CMD",
  ".qwen/settings.json",
  ".github/hooks/start.json",
  ".github/copilot/settings.local.json",
  "web/.github/agents/helper.md",
  "web/tui.jsonc",
  "web/.github/mcp.json",
  ".GitHub\\MCP.json",
  ".cline/hooks/TaskStart",
  ".devin/config.json",
  ".kilo/plugin/start.ts",
  "apps/web/kilo.jsonc",
  ".omp/extensions/start.ts",
  // Antigravity reads these two as it reads `.agents`.
  "_agents/hooks.json",
  "apps/web/_agent/mcp_config.json",
  // A person's home folder as the project holds Nabla's own.
  ".nabla-engine/userdata/providers/antigravity/0a1b/config/hooks.json",
  "AppData/Local/Nabla/engine/userdata/settings.json",
  "AppData/Local/Nabla/data/config/token",
];
const ORDINARY = [
  "src/index.ts",
  "package.json",
  ".github/workflows/ci.yml",
  ".github/mcp.json/readme.md",
  ".github/copilot-instructions.md",
  "src/tui.ts",
  "github/mcp.json",
  ".gitignore",
  ".gitattributes",
  "docs/git/config",
  "docs/config",
  "docs/overhead.md",
  "src/head.ts",
  "docs/.config/app.toml",
  "zed/settings.json",
  "scripts/run/build.xml",
  "claude/settings.json",
  "src/mcp.json",
  "a:b.txt",
  "src/my_agents/hooks.ts",
  "agents/hooks.json",
  "nabla/engine/src/index.ts",
  "mynabla/data/rows.csv",
  "docs/pre-commit.md",
  "src/update.ts",
  "docs/last-update",
  "docs/overhead",
  "src/git.js",
  "scripts/build.bat",
  "docs/lefthook.md",
  "my.workspace",
];

/** OpenCode's own matcher on Windows; elsewhere it minds the case. */
const matches = (path: string, wildcard: string, flags = "si") => {
  const pattern = wildcard.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*");
  return new RegExp(`^${pattern.replace(/\?/g, ".")}$`, flags).test(path.replaceAll("\\", "/"));
};

describe("guarded files", () => {
  it.each(GUARDED)("%s starts programs by itself", (path) => {
    expect(isGuardedFile(path)).toBe(true);
    expect(GUARDED_FILE_WILDCARDS.some((wildcard) => matches(path, wildcard))).toBe(true);
  });

  it.each(ORDINARY)("%s is an ordinary project file", (path) => {
    expect(isGuardedFile(path)).toBe(false);
    expect(GUARDED_FILE_WILDCARDS.some((wildcard) => matches(path, wildcard))).toBe(false);
  });

  it("knows the names Windows opens as a guarded file", () => {
    expect(isGuardedFile(".GIT" + ". ".repeat(10000) + "::$INDEX_ALLOCATION/config")).toBe(true);
    expect(isGuardedFile(".git" + " ".repeat(10000) + "x/config")).toBe(false);
    for (const path of [".git./config", ".git /config", ".npmrc.", ".git/config. ."]) {
      expect(isGuardedFile(path)).toBe(true);
    }
    expect(GUARDED_FILE_WILDCARDS.some((wildcard) => matches("GIT~1/config", wildcard))).toBe(true);
  });

  it("knows the names of a repository's settings", () => {
    for (const path of ["fixtures/repo/config", "Config.", "a\\config.worktree"]) {
      expect(isGitSettingsName(path), path).toBe(true);
    }
    for (const path of ["config/app", "config.toml", "my-config", ""]) {
      expect(isGitSettingsName(path), path).toBe(false);
    }
  });

  it("lets a chat in Nabla's own folder edit the files of that folder", () => {
    // OpenCode 1 names a file from the drive's root where there is no git.
    const guards = (folder: string, path: string) =>
      guardedFileWildcardsFor(folder).some((wildcard) =>
        matches(`${folder}/${path}`, wildcard, "s"),
      );
    const home = "Users/kim";
    for (const folder of [
      `${home}/.nabla-runtime/data-0a1b/nabla`,
      `${home}/.nabla-engine/worktrees/shop`,
      `${home}/AppData/Local/Nabla/data/nabla`,
      `${home}/Library/Application Support/Nabla/data/nabla`,
    ]) {
      expect(guards(folder, "src/a.ts"), folder).toBe(false);
      expect(guards(folder, ".git/config"), folder).toBe(true);
    }
    for (const path of [
      ".nabla-engine/userdata/settings.json",
      "Library/Application Support/Nabla/engine/userdata/settings.json",
    ]) {
      expect(guards(home, path), path).toBe(true);
    }
    expect(guardedFileWildcardsFor(null)).toEqual(GUARDED_FILE_WILDCARDS);
  });

  const KEYS = [
    ".env",
    "app/.ENV.local",
    "prod.env",
    "config.env.local",
    "app\\.env::$DATA",
    ".env. ",
    ".npmrc",
    "web/.netrc",
    ".pypirc",
    ".git-credentials",
    "server.pem",
    "certs/Server.KEY",
    "sign.p12",
    "sign.pfx",
    "id_rsa",
    "keys/id_ed25519.pub",
    ".ssh/config",
    ".ssh",
    ".aws/credentials",
    "auth.json",
    "credentials.json",
    ".credentials.json",
    "client_secret_1.json",
    "app/token.json",
  ];
  const NO_KEYS = [
    "",
    "src/env.ts",
    ".env.example",
    ".envrc",
    "src/.environment",
    ".env/a",
    "src/token.ts",
    "tokens/colors.json",
    "src/oauth.json",
    "keys.ts",
    "ssh/config",
    "package.json",
  ];

  it("knows the files that hold keys", () => {
    for (const path of KEYS) expect(holdsKeys(path), path).toBe(true);
    for (const path of NO_KEYS) expect(holdsKeys(path), path).toBe(false);
  });

  it("gives other programs patterns that find every one of them", () => {
    const found = (path: string) =>
      KEY_FILE_PATTERNS.some((pattern) => new RegExp(pattern, "iu").test(path));
    for (const path of [...KEYS, "config/ENV~1"]) expect(found(path), path).toBe(true);
    for (const path of ["readme.txt", "src/token.ts", "src/index.tsx", "package.json"]) {
      expect(found(path), path).toBe(false);
    }
  });

  it("lets a search run only on endings that never hold keys", () => {
    const plain = [
      "*.ts",
      "*.{ts,tsx}",
      "**/*.{js,jsx} **/*.md",
      "src/**/*.PY,*.rs",
      "package.json",
      "**/tsconfig.build.json",
    ];
    for (const glob of plain) expect(globMayHoldKeys(glob), glob).toBe(false);
    const open = [
      "*",
      "**/*",
      ".e*",
      ".en?",
      ".env",
      "*.env",
      "*.{ts,env}",
      "{.env,x.ts}",
      "*.{e,x}nv",
      "*.[e]nv",
      "*.en\\v",
      "!*.ts",
      "*.ts !*.md",
      "*.ts *.local",
      "*.json",
      "credentials.json",
      "**/token.json",
      "*.production",
      ".ssh/**",
      "Dockerfile",
      "{{ts,env},ts}",
    ];
    for (const glob of open) expect(globMayHoldKeys(glob), glob).toBe(true);
  });
});

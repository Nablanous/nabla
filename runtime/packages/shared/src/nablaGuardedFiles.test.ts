import { describe, expect, it } from "vite-plus/test";

import { GUARDED_FILE_WILDCARDS, holdsKeys, isGuardedFile } from "./nablaGuardedFiles.ts";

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
  ".npmrc::$DATA",
];
const ORDINARY = [
  "src/index.ts",
  "package.json",
  ".github/workflows/ci.yml",
  ".gitignore",
  ".gitattributes",
  "docs/git/config",
  "docs/.config/app.toml",
  "claude/settings.json",
  "src/mcp.json",
  "a:b.txt",
];

/** OpenCode's own matcher on Windows; elsewhere it minds the case. */
const matches = (path: string, wildcard: string) => {
  const pattern = wildcard.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*");
  return new RegExp(`^${pattern.replace(/\?/g, ".")}$`, "si").test(path.replaceAll("\\", "/"));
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
    for (const path of [".git./config", ".git /config", ".npmrc.", ".git/config. ."]) {
      expect(isGuardedFile(path)).toBe(true);
    }
    expect(GUARDED_FILE_WILDCARDS.some((wildcard) => matches("GIT~1/config", wildcard))).toBe(true);
  });

  it("knows the files that hold keys", () => {
    for (const path of [".env", "app/.ENV.local", "prod.env", "app\\.env::$DATA", ".env. "]) {
      expect(holdsKeys(path), path).toBe(true);
    }
    for (const path of ["", "src/env.ts", ".env.example", ".envrc", "src/.environment", ".env/a"]) {
      expect(holdsKeys(path), path).toBe(false);
    }
  });
});

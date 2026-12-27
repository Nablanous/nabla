import { describe, expect, it } from "vite-plus/test";
import * as Schema from "effect/Schema";

import {
  GitCommandError,
  GitPreparePullRequestThreadResult,
  GitRunStackedActionInput,
} from "./git.ts";

const decodeGitCommandError = Schema.decodeUnknownSync(Schema.toCodecJson(GitCommandError));
const decodePreparePullRequestThreadResult = Schema.decodeUnknownSync(
  GitPreparePullRequestThreadResult,
);
const decodeRunStackedActionInput = Schema.decodeUnknownSync(GitRunStackedActionInput);

describe("GitCommandError", () => {
  it("decodes an unknown failure reason as absent", () => {
    const error = decodeGitCommandError({
      _tag: "GitCommandError",
      operation: "GitVcsDriver.createWorktree",
      command: "git",
      cwd: "/repo",
      detail: "git worktree add failed",
      reason: "added_by_a_newer_server",
    });

    expect(error.reason).toBeUndefined();
    expect(error.operation).toBe("GitVcsDriver.createWorktree");
    expect(error.cwd).toBe("/repo");
    expect(error.detail).toBe("git worktree add failed");
    expect(error.message).toBe("Git operation failed. Try again.");
  });

  it("hides filesystem paths in message while keeping curated human details", () => {
    for (const detail of [
      'The worktree location "/workspace" is invalid.',
      'The worktree location "/" is invalid.',
      "Could not write C:\\Users\\dev\\repo",
      "Failed at /my workspace/project",
    ]) {
      const err = new GitCommandError({
        operation: "GitVcsDriver.createWorktree",
        command: "git worktree add",
        cwd: "/repo",
        detail,
      });
      expect(err.message).toBe("Git operation failed. Try again.");
    }

    const curated = new GitCommandError({
      operation: "GitVcsDriver.createWorktree",
      command: "git worktree add",
      cwd: "/repo",
      detail: "Invalid worktree location. Change it in Settings → Worktrees.",
    });
    expect(curated.message).toBe("Invalid worktree location. Change it in Settings → Worktrees.");

    const withUrl = new GitCommandError({
      operation: "GitVcsDriver.fetchRemote",
      command: "git fetch",
      cwd: "/repo",
      detail: "Visit https://docs.nabla.dev/setup for help.",
    });
    expect(withUrl.message).toBe("Visit https://docs.nabla.dev/setup for help.");

    const gitAuthGuidance = new GitCommandError({
      operation: "GitVcsDriver.fetchRemote",
      command: "git fetch",
      cwd: "/repo",
      detail: "Git could not authenticate with the remote.",
    });
    expect(gitAuthGuidance.message).toBe("Git could not authenticate with the remote.");
  });
});

describe("GitPreparePullRequestThreadResult", () => {
  it("defaults legacy responses to the pull request head", () => {
    const parsed = decodePreparePullRequestThreadResult({
      pullRequest: {
        number: 42,
        title: "PR threads",
        url: "https://github.com/example-org/codething-mvp/pull/42",
        baseBranch: "main",
        headBranch: "feature/pr-threads",
        state: "open",
      },
      branch: "feature/pr-threads",
      worktreePath: "/tmp/pr-threads",
    });

    expect(parsed.isOnPullRequestHead).toBe(true);
  });
});

describe("GitRunStackedActionInput", () => {
  it("preserves leading and trailing whitespace in file paths", () => {
    const parsed = decodeRunStackedActionInput({
      actionId: "action-1",
      cwd: "/repo",
      action: "commit",
      filePaths: [" leading.txt", "trailing.txt "],
    });

    expect(parsed.filePaths).toEqual([" leading.txt", "trailing.txt "]);
  });
});

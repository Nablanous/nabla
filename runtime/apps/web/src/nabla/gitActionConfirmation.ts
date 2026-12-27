import {
  GitCommandError,
  type GitRunStackedActionInput,
  type GitStackedAction,
  type VcsStatusResult,
} from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";
import { create } from "zustand";

export function confirmedTarget(
  action: GitStackedAction,
  status: VcsStatusResult | null,
): GitRunStackedActionInput["expected"] {
  if (!status?.revision) return undefined;
  if (action === "push") return { revision: status.revision };
  const prReview =
    (action === "create_pr" || action === "commit_push_pr") && status.prReview
      ? { prReview: status.prReview }
      : {};
  if (action === "create_pr") return { revision: status.revision, ...prReview };
  return {
    revision: status.revision,
    ...prReview,
    ...(status.workingTree.reviewTree ? { reviewTree: status.workingTree.reviewTree } : {}),
    files: status.workingTree.files.flatMap(({ path, revision }) =>
      revision ? [{ path, revision }] : [],
    ),
  };
}

const isGitCommandError = Schema.is(GitCommandError);

export function isTargetChanged(failure: unknown): boolean {
  return isGitCommandError(failure) && failure.reason === "target_changed";
}

export function gitActionFailureDescription(failure: unknown): string {
  if (isGitCommandError(failure)) {
    switch (failure.reason) {
      case "target_changed":
        return failure.detail ===
          "Review incomplete folders or select fewer files before committing." ||
          failure.detail === "Too many changes to review. Reduce the changes and try again."
          ? failure.detail
          : "Review the changes, then try again.";
      case "push_rejected_non_fast_forward":
        return "Pull the latest changes, then try again.";
      case "remote_unreachable":
        return "Check your connection and try again.";
      case "authentication_failed":
        return "Check your source control sign-in and try again.";
      case "config_locked":
        return "Wait for the other repository operation to finish, then try again.";
      default:
        if (failure.detail === "Check the repository's push destination and try again.")
          return failure.detail;
        return "Review the repository changes and try again.";
    }
  }
  if (failure instanceof Error && /detached HEAD/i.test(failure.message)) {
    return "Choose a branch or commit on a new one.";
  }
  return failure instanceof Error && !failure.message.startsWith("Git command failed in ")
    ? failure.message
    : "Review the repository changes and try again.";
}

interface CommitDraft {
  readonly message: string;
  readonly excludedFiles: ReadonlySet<string>;
}

const EMPTY_DRAFT: CommitDraft = { message: "", excludedFiles: new Set() };

const useCommitDrafts = create<Readonly<Record<string, CommitDraft>>>(() => ({}));

export function useCommitDraft(checkout: string) {
  const draft = useCommitDrafts((drafts) => drafts[checkout] ?? EMPTY_DRAFT);
  const update = (change: Partial<CommitDraft>) =>
    useCommitDrafts.setState((drafts) => ({
      [checkout]: { ...(drafts[checkout] ?? EMPTY_DRAFT), ...change },
    }));
  return { ...draft, update, clear: () => update(EMPTY_DRAFT) };
}

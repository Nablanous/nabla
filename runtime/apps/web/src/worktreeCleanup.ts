import { isSameOrInsideProjectPath } from "@nabla-engine/shared/path";

import type { Project, ThreadShell } from "./types";

export function getOrphanedWorktreePathForThread(
  threads: ReadonlyArray<Pick<ThreadShell, "id" | "worktreePath">>,
  threadId: ThreadShell["id"],
  projects: ReadonlyArray<Pick<Project, "workspaceRoot">> = [],
): string | null {
  const targetThread = threads.find((thread) => thread.id === threadId);
  if (!targetThread) {
    return null;
  }

  const targetWorktreePath = targetThread.worktreePath?.trim();
  if (!targetWorktreePath) {
    return null;
  }

  // Confirming deletion force-removes the entire checkout directory, so keep it when
  // another surviving thread checkout or any project root is the same path or nested inside it.
  const hasProtectedThread = threads.some(
    (thread) =>
      thread.id !== threadId &&
      thread.worktreePath !== null &&
      isSameOrInsideProjectPath(thread.worktreePath, targetWorktreePath),
  );
  if (hasProtectedThread) {
    return null;
  }

  const hasProtectedProject = projects.some((project) =>
    isSameOrInsideProjectPath(project.workspaceRoot, targetWorktreePath),
  );

  return hasProtectedProject ? null : targetWorktreePath;
}

export function formatWorktreePathForDisplay(worktreePath: string): string {
  const trimmed = worktreePath.trim();
  if (!trimmed) {
    return worktreePath;
  }

  const normalized = trimmed.replace(/\\/g, "/").replace(/\/+$/, "");
  const parts = normalized.split("/");
  const lastPart = parts[parts.length - 1]?.trim() ?? "";
  return lastPart.length > 0 ? lastPart : trimmed;
}

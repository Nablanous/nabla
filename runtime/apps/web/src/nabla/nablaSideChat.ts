import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type { EnvironmentId, ScopedThreadRef, ThreadId } from "@nabla-engine/contracts";

import { stripRuntimeBasePath } from "../lib/basePath";
import { rightPanelHostRef, useRightPanelStore } from "../rightPanelStore";
import { readThreadShell } from "../state/entities";

function resolveHostRefFromPathname(
  pathname: string | undefined,
  environmentId: EnvironmentId,
): ScopedThreadRef | null {
  if (!pathname) return null;
  const parts = stripRuntimeBasePath(pathname).replace(/\/$/, "").split("/");
  if (parts.length !== 3 || parts[0] !== "") return null;
  try {
    const decodedEnvironmentId = decodeURIComponent(parts[1]!);
    const decodedThreadId = decodeURIComponent(parts[2]!);
    if (decodedEnvironmentId !== environmentId || decodedThreadId.length === 0) return null;
    return scopeThreadRef(environmentId, decodedThreadId as ThreadId);
  } catch {
    return null;
  }
}

/**
 * Opens `threadRef` in the right panel's side-chat surface hosted by `parentRef`.
 * When `parentRef` is omitted, resolves the host from `threadRef`'s side-chat parent lineage or
 * the active thread route pathname on the same environment. Returns whether a side-chat surface
 * was opened.
 */
export function openThreadInSideChat(
  threadRef: ScopedThreadRef,
  parentRef?: ScopedThreadRef | null,
): boolean {
  let hostRef: ScopedThreadRef | null;
  if (parentRef !== undefined) {
    hostRef = parentRef;
  } else {
    const shell = readThreadShell(threadRef);
    const lineageParentId = shell?.lineage.sideChat === true ? shell.lineage.parentThreadId : null;
    hostRef =
      lineageParentId !== null
        ? scopeThreadRef(threadRef.environmentId, lineageParentId)
        : resolveHostRefFromPathname(
            globalThis.window?.location?.pathname,
            threadRef.environmentId,
          );
  }
  const resolvedHost = hostRef === null ? null : rightPanelHostRef(hostRef);
  if (
    resolvedHost === null ||
    resolvedHost.environmentId !== threadRef.environmentId ||
    resolvedHost.threadId === threadRef.threadId
  ) {
    return false;
  }
  useRightPanelStore.getState().openSideChat(resolvedHost, threadRef.threadId);
  return true;
}

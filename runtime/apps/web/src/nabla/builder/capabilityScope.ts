import { useAtomValue } from "@effect/atom-react";
import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type { EnvironmentId, ThreadId } from "@nabla-engine/contracts";

import { appAtomRegistry } from "../../rpc/atomRegistry";
import { readPrimaryEnvironmentId } from "../../state/environments";
import { liveShellEnvironmentIdsAtom } from "../../state/shell";
import { environmentThreadDetails, environmentThreadShells } from "../../state/threads";
import { readChatNabla, useChatNabla } from "./chatNabla";

interface ThreadKind {
  readonly archivedAt: unknown;
  readonly delegatedFrom?: unknown;
  readonly linkOrigin?: unknown;
  readonly lineage: { readonly relationshipToParent?: string | null | undefined };
  readonly interactionMode: string;
}

// 위임·하위 작업·외부 연결·계획 모드·보관한 스레드에서는 동작 카드를 실행하지 않는다.
const takesActions = (thread: ThreadKind | null | undefined) =>
  !!thread &&
  thread.archivedAt === null &&
  !thread.delegatedFrom &&
  !thread.linkOrigin &&
  thread.lineage.relationshipToParent !== "subagent" &&
  thread.interactionMode !== "plan";

const isLive = (environmentId: EnvironmentId) =>
  appAtomRegistry.get(liveShellEnvironmentIdsAtom).has(environmentId);

/** Whether a thread's action cards may run now: a plain chat on this computer's live engine. */
export function capabilityThreadOpen(environmentId: string, threadId: string): boolean {
  const primary = readPrimaryEnvironmentId();
  return (
    primary === environmentId &&
    isLive(primary) &&
    takesActions(
      appAtomRegistry
        .get(environmentThreadShells.quietThreadShellsAtom)
        .find((row) => row.environmentId === environmentId && row.id === threadId),
    )
  );
}

// 채팅 카드는 열린 스레드의 상세로 판단한다. 버튼과 누른 순간의 검사가 같은 값을 봐야 한다.
const openChatAtom = (environmentId: EnvironmentId, threadId: ThreadId) =>
  environmentThreadDetails.threadAtom(scopeThreadRef(environmentId, threadId));

/**
 * `capabilityThreadOpen` for a chat the person has open, as its view loaded the thread. It may run on
 * another of their computers whose Nabla this one can ask (Nabla D886).
 */
export function openChatTakesActions(environmentId: EnvironmentId, threadId: ThreadId): boolean {
  return (
    readChatNabla(environmentId).builder !== null &&
    isLive(environmentId) &&
    takesActions(appAtomRegistry.get(openChatAtom(environmentId, threadId))?.projection.thread)
  );
}

/** `openChatTakesActions` as a chat row renders it, which follows the thread as it changes. */
export function useCapabilityThreadOpen(environmentId: EnvironmentId, threadId: ThreadId) {
  const { builder } = useChatNabla(environmentId);
  const live = useAtomValue(liveShellEnvironmentIdsAtom, (ids) => ids.has(environmentId));
  const open = useAtomValue(openChatAtom(environmentId, threadId), (value) =>
    takesActions(value?.projection.thread),
  );
  return builder !== null && live && open;
}

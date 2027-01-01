import { type ScopedThreadRef, ThreadId } from "@nabla-engine/contracts";

import { readThreadShell } from "../state/entities";
import { usePrimaryEnvironmentId } from "../state/environments";
import { NablaAssistantWork } from "./NablaAssistantWork";
import { readNablaHost } from "./native/host";

/** Whether `threadId` is this conversation or one that its agents opened, however deep. */
function isWithin(conversation: ScopedThreadRef, threadId: string): boolean {
  const seen = new Set<string>();
  let current: string | null = threadId;
  while (current !== null && !seen.has(current)) {
    if (current === conversation.threadId) return true;
    seen.add(current);
    const shell = readThreadShell({
      environmentId: conversation.environmentId,
      threadId: ThreadId.make(current),
    });
    current = shell?.lineage.parentThreadId ?? null;
  }
  return false;
}

/**
 * What Nabla asks the person about the conversation on screen, above its composer (interface 6,
 * `views.threadRequests`). Nabla holds only what this computer's own engine asked, so another
 * computer's conversation shows none.
 */
export function NablaThreadRequests(props: {
  readonly threadRef: ScopedThreadRef | null;
  /** An agent is at work here, so a request may come at any moment. */
  readonly live: boolean;
  readonly showAssistants?: boolean;
}) {
  const { threadRef, live } = props;
  const ownEnvironmentId = usePrimaryEnvironmentId();
  const Requests = readNablaHost()?.views.threadRequests ?? null;
  if (threadRef === null || threadRef.environmentId !== ownEnvironmentId) {
    return null;
  }
  return (
    <>
      {props.showAssistants ? <NablaAssistantWork threadRef={threadRef} inline /> : null}
      {Requests ? <Requests within={(threadId) => isWithin(threadRef, threadId)} live={live} /> : null}
    </>
  );
}

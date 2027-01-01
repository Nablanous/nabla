import type { ScopedThreadRef } from "@nabla-engine/contracts";
import { useSyncExternalStore } from "react";

import { usePrimaryEnvironmentId } from "../state/environments";
import { readNablaHost } from "./native/host";

const idle = () => () => {};

/** Only the local host knows these thread IDs. A namesake on a linked PC is unrelated. */
export function useHasAssistantWork(ref: ScopedThreadRef | null): boolean {
  const primary = usePrimaryEnvironmentId();
  const source = readNablaHost()?.assistantThreads;
  const here = ref !== null && ref.environmentId === primary;
  return useSyncExternalStore(
    source?.subscribe ?? idle,
    () => here && source?.current().includes(ref.threadId) === true,
    () => false,
  );
}

export function NablaAssistantWork(props: {
  readonly threadRef: ScopedThreadRef;
  readonly inline: boolean;
}) {
  const Work = readNablaHost()?.views.assistantWork;
  const present = useHasAssistantWork(props.threadRef);
  if (!present || !Work) return null;
  return <Work threadId={props.threadRef.threadId} inline={props.inline} />;
}

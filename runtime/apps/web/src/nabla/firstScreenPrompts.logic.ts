import { isNablaInstanceId, type ProviderInstanceId } from "@nabla-engine/contracts";
import type { ThreadShell } from "../types";

type ChatOrigin = {
  readonly source: Pick<ThreadShell["source"], "createdBy" | "creationSource">;
  readonly lineage: Pick<ThreadShell["lineage"], "relationshipToParent">;
  readonly delegatedFrom: unknown;
  readonly linkOrigin: unknown;
};

export function isNewChatUser(ready: boolean, threads: readonly ChatOrigin[]): boolean {
  if (!ready) return false;
  let count = 0;
  for (const { source, lineage, delegatedFrom, linkOrigin } of threads) {
    // Routine and CLI starts both carry user/server. Only web and mobile identify a Chat start.
    if (
      source.createdBy === "user" &&
      (source.creationSource === "web" || source.creationSource === "mobile") &&
      lineage.relationshipToParent !== "subagent" &&
      !delegatedFrom &&
      !linkOrigin
    ) {
      count += 1;
      if (count === 5) return false;
    }
  }
  return true;
}

export function allowsPromptSuggestion(input: {
  readonly running: boolean;
  readonly busy: boolean;
  readonly freshSession: boolean;
  readonly frozen: boolean;
  readonly hasContext: boolean;
  readonly approval: boolean;
  readonly question: boolean;
  readonly needsProject: boolean;
  readonly unavailable: boolean;
}): boolean {
  return (
    !input.running &&
    !input.busy &&
    !input.freshSession &&
    !input.frozen &&
    !input.hasContext &&
    !input.approval &&
    !input.question &&
    !input.needsProject &&
    !input.unavailable
  );
}

export function canOfferFirstPrompt(input: {
  readonly insideNabla: boolean;
  readonly draft: boolean;
  readonly idle: boolean;
  readonly empty: boolean;
  readonly recipient: unknown;
  readonly selectedInstanceId: ProviderInstanceId;
  readonly modelCount: number;
}): boolean {
  return (
    input.insideNabla &&
    input.draft &&
    input.idle &&
    input.empty &&
    input.recipient === null &&
    !isNablaInstanceId(input.selectedInstanceId) &&
    input.modelCount < 2
  );
}

export function rotateFirstPrompts(reducedMotion: boolean, visibility: DocumentVisibilityState) {
  return !reducedMotion && visibility === "visible";
}

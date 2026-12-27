import {
  DEFAULT_SERVER_SETTINGS,
  type EnvironmentId,
  type ModelSelection,
  type RuntimeMode,
  type ServerSettings,
} from "@nabla-engine/contracts";
import { resolveProjectSettings } from "@nabla-engine/shared/projectSettings";

import { type DraftId, useComposerDraftStore } from "../composerDraftStore";

/**
 * The mode a send from the draft uses, as ChatView reads it: the composer's pick, else the
 * project's default. Not the draft session's mode, which New thread resets on a reused draft.
 */
export function draftSendRuntimeMode(
  draftId: DraftId,
  settingsFor: (environmentId: EnvironmentId) => ServerSettings | undefined,
): RuntimeMode | null {
  const drafts = useComposerDraftStore.getState();
  const session = drafts.getDraftSession(draftId);
  if (session === null) return null;
  return (
    drafts.getComposerDraft(draftId)?.runtimeMode ??
    resolveProjectSettings(
      settingsFor(session.environmentId) ?? DEFAULT_SERVER_SETTINGS,
      session.projectId,
    ).settings.defaultRuntimeMode
  );
}

/**
 * Picks the agent on the draft as the model picker's Agents tab does; a given mode replaces the
 * draft's.
 */
export function selectDraftAgent(
  draftId: DraftId,
  selection: ModelSelection,
  runtimeMode: RuntimeMode | null,
): void {
  const drafts = useComposerDraftStore.getState();
  drafts.setModelSelection(draftId, selection, { explicit: true, replaceOptions: true });
  if (runtimeMode === null) return;
  drafts.setRuntimeMode(draftId, runtimeMode);
  drafts.setDraftThreadContext(draftId, { runtimeMode });
}

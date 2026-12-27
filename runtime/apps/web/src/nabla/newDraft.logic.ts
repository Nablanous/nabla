import {
  isNablaInstanceId,
  type ModelSelection,
  type ProviderInstanceId,
  type RuntimeMode,
} from "@nabla-engine/contracts";

import type { DraftId } from "../composerDraftStore";

/**
 * While a basic provider is turned on, a new draft never starts on a specialized agent (interface
 * 12): an agent's selection is neither carried over to it nor remembered as the sticky pick, and
 * Nabla's open-agent request is the one way a new draft starts with an agent. Without one it
 * starts on an agent (`useNablaAgentStart`). Drafts and threads that have an agent keep it.
 */
export const basicSelection = <S extends { readonly instanceId: ProviderInstanceId }>(
  selection: S | null,
): S | null => (selection !== null && isNablaInstanceId(selection.instanceId) ? null : selection);

/** The sticky memory without the agents an older build remembered in it. */
export function withoutAgentStickyState<
  T extends {
    readonly stickyModelSelectionByProvider: Partial<Record<ProviderInstanceId, unknown>>;
    readonly stickyOptionsByModelByProvider: Partial<Record<ProviderInstanceId, unknown>>;
    readonly stickyActiveProvider: ProviderInstanceId | null;
  },
>(sticky: T): T {
  const basicEntries = <V>(record: Partial<Record<ProviderInstanceId, V>>) =>
    Object.fromEntries(
      Object.entries(record).filter(([instanceId]) => !isNablaInstanceId(instanceId)),
    ) as Partial<Record<ProviderInstanceId, V>>;
  return {
    ...sticky,
    stickyModelSelectionByProvider: basicEntries(sticky.stickyModelSelectionByProvider),
    stickyOptionsByModelByProvider: basicEntries(sticky.stickyOptionsByModelByProvider),
    stickyActiveProvider:
      sticky.stickyActiveProvider !== null && isNablaInstanceId(sticky.stickyActiveProvider)
        ? null
        : sticky.stickyActiveProvider,
  };
}

/** The draft store calls a restart makes, typed here so this module stays free of the store. */
interface DraftRestartStore {
  readonly getComposerDraft: (
    draftId: DraftId,
  ) => { readonly activeProvider: ProviderInstanceId | null } | null | undefined;
  readonly applyStickyState: (draftId: DraftId) => void;
  readonly setModelSelection: (
    draftId: DraftId,
    selection: ModelSelection,
    options: { readonly replaceOptions: true },
  ) => void;
  readonly setRuntimeMode: (draftId: DraftId, runtimeMode: null) => void;
  readonly setDraftThreadContext: (
    draftId: DraftId,
    options: { readonly runtimeMode: RuntimeMode },
  ) => void;
}

/**
 * New thread reopens a project's empty draft as upstream does, but a new thread never starts on a
 * specialized agent (interface 12): an empty draft whose selection is one starts over as a fresh
 * draft does, on the sticky pick and the selection New thread gives a new draft, with the
 * project's default mode in place of the one the agent's ceiling left. Returns whether it did.
 */
export function restartDraftOnAgent(
  drafts: DraftRestartStore,
  draftId: DraftId,
  fresh: {
    readonly runtimeMode: RuntimeMode;
    readonly modelSelection: () => ModelSelection | null;
  },
): boolean {
  const activeProvider = drafts.getComposerDraft(draftId)?.activeProvider ?? null;
  if (activeProvider === null || !isNablaInstanceId(activeProvider)) return false;
  drafts.applyStickyState(draftId);
  const selection = fresh.modelSelection();
  if (selection !== null) drafts.setModelSelection(draftId, selection, { replaceOptions: true });
  drafts.setRuntimeMode(draftId, null);
  drafts.setDraftThreadContext(draftId, { runtimeMode: fresh.runtimeMode });
  return true;
}

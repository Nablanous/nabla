import {
  type DraftId,
  deriveEffectiveComposerModelState,
  getLabsReselectInstancesForEnvironment,
  useComposerDraftModelState,
  useComposerDraftStore,
} from "../../composerDraftStore";
import { draftModelSelectionApplies } from "../../lib/chatThreadActions";
import {
  type EnvironmentId,
  type ModelSelection,
  type ProjectId,
  ProviderDriverKind,
  type ProviderInstanceId,
  type ScopedThreadRef,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { createModelSelection } from "@nabla-engine/shared/model";
import {
  NO_PROVIDER_MODEL_SELECTION,
  providerInstanceEntriesFor,
  type ProviderInstanceEntry,
} from "../../providerInstances";
import { type UnifiedSettings } from "@nabla-engine/contracts/settings";
import { agentDraftNow, agentSelectionNow } from "../../nabla/agentPicker.logic";
import { useNablaAgents } from "../../nabla/nablaAgents";
import { keepSignedOut, useNablaSignedOut } from "../../nabla/nablaSignIns";
import { getComposerPromptInjectionState, getComposerProviderState } from "./composerProviderState";
import { resolveComposerProviderSelection } from "../ChatView.logic";

const NO_PROVIDER_MODELS: ServerProvider["models"] = [];

type ComposerProviderModelInput = Omit<
  Parameters<typeof resolveComposerProviderSelection>[0],
  "entries"
> & {
  readonly providerStatuses: ReadonlyArray<ServerProvider>;
  readonly settings: UnifiedSettings;
  readonly activeProjectId: ProjectId | null;
  readonly threadModelSelection: ModelSelection | null | undefined;
  readonly projectModelSelection: ModelSelection | null | undefined;
  readonly promptInjectionState: ReturnType<typeof getComposerPromptInjectionState>;
  readonly threadStarted: boolean;
  /** Driver evidence for a started thread; unlike `lockedProvider`, a handoff does not clear it. */
  readonly threadRuntime: Parameters<typeof deriveEffectiveComposerModelState>[0]["threadRuntime"];
};

/**
 * Returns the first enabled Local Models instance awaiting Labs re-selection so a new draft whose
 * default was cleared holds on the re-choose prompt instead of falling through to another provider.
 */
export function resolvePendingLabsReselectInstanceId(input: {
  readonly entries: ReadonlyArray<
    Pick<ProviderInstanceEntry, "instanceId" | "driverKind" | "enabled">
  >;
  readonly labsReselectInstanceIds?: ReadonlyArray<ProviderInstanceId> | null | undefined;
  readonly settings: Pick<UnifiedSettings, "labsModelReselectionInstances">;
  readonly lockedProvider?: ProviderDriverKind | null | undefined;
}): ProviderInstanceId | null {
  if (input.lockedProvider && input.lockedProvider !== "localModel") {
    return null;
  }
  const pendingIds = [
    ...(input.labsReselectInstanceIds ?? []),
    ...(input.settings.labsModelReselectionInstances ?? []),
  ];
  for (const instanceId of pendingIds) {
    const match = input.entries.find(
      (entry) =>
        entry.instanceId === instanceId && entry.driverKind === "localModel" && entry.enabled,
    );
    if (match) return match.instanceId;
  }
  return null;
}

/**
 * The provider instances the composer offers, which one is selected, and the model and options
 * the draft resolves to on it. `selectedModelSelection` names the instance its model belongs to,
 * which is not the selected one when a Local Models key is stranded on an unusable instance.
 */
export function deriveComposerProviderModel(
  input: ComposerProviderModelInput & {
    readonly draftModelState: Parameters<typeof deriveEffectiveComposerModelState>[0]["draft"];
    readonly labsReselectInstanceIds?: ReadonlyArray<ProviderInstanceId> | undefined;
    /** Nabla: the providers that are off because their account is signed out. */
    readonly signedOut?: ReadonlyArray<ProviderInstanceId> | undefined;
  },
) {
  const {
    providerStatuses,
    settings,
    activeProjectId,
    draftModelState,
    labsReselectInstanceIds = [],
    threadModelSelection,
    projectModelSelection,
    promptInjectionState,
    candidateInstanceIds,
    lockedProvider,
    lockedInstanceId,
    threadStarted,
    threadRuntime,
    signedOut = [],
  } = input;
  const providerInstanceEntries: ReadonlyArray<ProviderInstanceEntry> = providerInstanceEntriesFor(
    providerStatuses,
    settings,
    activeProjectId,
  );
  const draftActiveProvider = draftModelSelectionApplies(draftModelState, threadStarted)
    ? draftModelState?.activeProvider
    : null;
  const hasExplicitProviderCandidate =
    Boolean(draftActiveProvider) ||
    candidateInstanceIds.some(
      (candidate) => candidate != null && candidate !== NO_PROVIDER_MODEL_SELECTION.instanceId,
    );
  const pendingLabsReselectInstanceId =
    !threadStarted && !hasExplicitProviderCandidate
      ? resolvePendingLabsReselectInstanceId({
          entries: providerInstanceEntries,
          labsReselectInstanceIds,
          settings,
          lockedProvider,
        })
      : null;
  // Nabla: a started chat stays on its program while that waits for a sign-in (interface 4.1).
  const chatInstanceEntries = threadStarted
    ? keepSignedOut(
        providerInstanceEntries,
        signedOut,
        threadRuntime?.providerInstanceId ?? threadModelSelection?.instanceId,
      )
    : providerInstanceEntries;
  const selection = resolveComposerProviderSelection({
    entries: chatInstanceEntries,
    candidateInstanceIds: [
      draftActiveProvider,
      ...candidateInstanceIds,
      pendingLabsReselectInstanceId,
    ],
    lockedProvider,
    lockedInstanceId,
  });
  const selectedInstanceId =
    selection.selectedProviderEntry?.instanceId ?? NO_PROVIDER_MODEL_SELECTION.instanceId;
  const selectedProvider: ProviderDriverKind =
    selection.selectedProviderEntry?.driverKind ?? selection.requestedDriverKind;
  const waitsForSignIn =
    selection.selectedProviderEntry !== undefined &&
    !providerInstanceEntries.includes(selection.selectedProviderEntry);
  const resolvedModelState = deriveEffectiveComposerModelState({
    draft: draftModelState,
    threadStarted,
    providers: providerStatuses,
    selectedProvider,
    selectedInstanceId,
    requestedInstanceId: selection.requestedInstanceId,
    threadModelSelection,
    projectModelSelection,
    settings,
    labsReselectInstanceIds,
    threadRuntime: threadStarted ? threadRuntime : null,
  });
  // A signed-out program has no models to look the chat's own up in, so that one stands as saved.
  const savedSelection = waitsForSignIn
    ? [
        draftActiveProvider
          ? draftModelState?.modelSelectionByProvider?.[draftActiveProvider]
          : undefined,
        threadModelSelection,
      ].find((saved) => saved?.instanceId === selectedInstanceId)
    : undefined;
  const modelState: typeof resolvedModelState = savedSelection
    ? {
        selectedModel: savedSelection.model,
        modelOptions: { [selectedInstanceId]: savedSelection.options },
      }
    : resolvedModelState;
  const selectedProviderModels = selection.selectedProviderEntry?.models ?? NO_PROVIDER_MODELS;
  const needsLabsModelReselection =
    selectedProvider === "localModel" &&
    modelState.selectedModel === "" &&
    modelState.strandedInstanceId === undefined &&
    (modelState.unresolvedModel !== undefined ||
      labsReselectInstanceIds.includes(selectedInstanceId) ||
      (settings.labsModelReselectionInstances?.includes(selectedInstanceId) ?? false));
  const composerProviderState = getComposerProviderState({
    provider: selectedProvider,
    model: modelState.selectedModel,
    models: selectedProviderModels,
    promptInjectionState,
    modelOptions: modelState.modelOptions?.[selectedInstanceId],
  });
  return {
    providerInstanceEntries,
    ...selection,
    selectedInstanceId,
    selectedProvider,
    selectedProviderModels,
    composerModelOptions: modelState.modelOptions,
    selectedModel: modelState.selectedModel,
    selectedModelUnavailable: modelState.strandedInstanceId !== undefined,
    needsLabsModelReselection,
    waitsForSignIn,
    // The server runs its default model for an empty one, so an unresolved pick goes out as saved.
    selectedModelSelection: createModelSelection(
      modelState.strandedInstanceId ?? selectedInstanceId,
      modelState.unresolvedModel ?? modelState.selectedModel,
      composerProviderState.modelOptionsForDispatch,
    ),
    composerProviderState,
  };
}

/** The hooks come first so every derivation follows them. */
export function useComposerProviderModel(
  input: ComposerProviderModelInput & {
    readonly environmentId?: EnvironmentId | null | undefined;
    readonly threadRef: ScopedThreadRef | DraftId;
  },
) {
  const draftModelState = useComposerDraftModelState(input.threadRef);
  const labsReselectInstanceIds = useComposerDraftStore((state) =>
    getLabsReselectInstancesForEnvironment(state, input.environmentId),
  );
  // Nabla: a chat follows its agent to the model the agent runs on now.
  const agents = useNablaAgents(input.environmentId ?? null);
  const signedOut = useNablaSignedOut(input.environmentId ?? null);
  const { providerStatuses, threadModelSelection, projectModelSelection } = input;
  return deriveComposerProviderModel({
    ...input,
    threadModelSelection: agentSelectionNow(threadModelSelection, agents, providerStatuses),
    projectModelSelection: agentSelectionNow(projectModelSelection, agents, providerStatuses),
    draftModelState: agentDraftNow(draftModelState, agents, providerStatuses),
    labsReselectInstanceIds,
    signedOut,
  });
}

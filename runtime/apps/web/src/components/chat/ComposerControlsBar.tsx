import type { ChatComposerProps } from "./ChatComposer";
import type { PromptUltrathink } from "./TraitsPicker";
import { NO_PROVIDER_MODEL_SELECTION, type ProviderInstanceEntry } from "../../providerInstances";
import { type AppModelOption } from "../../modelSelection";
import { CircleAlertIcon } from "lucide-react";
import { CompactComposerControlsMenu } from "./CompactComposerControlsMenu";
import { ComposerControl } from "./ComposerControl";
import {
  ComposerFooterModeControls,
  ComposerModelPicker,
  type RuntimeModeOption,
} from "./ComposerFooterControls";
import {
  type EnvironmentId,
  type ModelSelection,
  type ProviderDriverKind,
  type ProviderInstanceId,
  type RuntimeMode,
  type ServerProvider,
} from "@nabla-engine/contracts";
import type { EffortDisplay } from "@nabla-engine/contracts/settings";
import { cn } from "~/lib/utils";
import { resolveComposerTraitsInput } from "./composerProviderState";
import { useApplyThreadModelPick } from "./useApplyThreadModelPick";
import { useStableCallback } from "../../hooks/useStableCallback";
import {
  ComposerEffortColumn,
  ComposerPickerFooter,
  describeComposerEffort,
} from "./ComposerModelEffort";
import type { useComposerProviderModel } from "./useComposerProviderModel";
import { resolveComposerControlsOwnership } from "./composerControlsOwnership";
import { scopedThreadKey } from "@nabla-engine/client-runtime/environment";
import {
  agentEffortLock,
  agentSpeedLock,
  selectedAgent,
  withAgentSpeed,
} from "../../nabla/agentPicker.logic";
import { isFixedNablaAgent } from "../../nabla/nablaComposer.logic";
import { useNablaAgents } from "../../nabla/nablaAgents";
import { openInNabla } from "../../nabla/nablaOpen";
import { useNablaEmbedded } from "../../nabla/nablaEmbedded";
import { NablaFolderTrustItem } from "../../nabla/NablaFolderTrust";
import { useNablaAgentPick } from "../../nabla/useNablaAgentPick";
import { getProviderModelCapabilities } from "../../providerModels";

/**
 * The composer footer controls: the model picker (which also holds effort, speed and
 * permissions), mode controls and the overflow menu for blocks that do not fit. Rendered in the
 * expanded footer or the resting controls host.
 */
// Model and effort share one trigger; it stays filled while its popup is open.
const MODEL_TRIGGER_STATES = "data-popup-open:bg-accent data-popup-open:text-foreground";

export function ComposerControlsBar(props: {
  environmentId: EnvironmentId;
  workspaceCwd: string | null;
  routeKind: ChatComposerProps["routeKind"];
  routeThreadRef: ChatComposerProps["routeThreadRef"];
  draftId: ChatComposerProps["draftId"];
  selectedProvider: ProviderDriverKind;
  selectedInstanceId: ProviderInstanceId;
  selectedModel: string;
  selectedProviderModels: ServerProvider["models"];
  composerModelOptions: ReturnType<typeof useComposerProviderModel>["composerModelOptions"];
  reportedModelSelection: ChatComposerProps["reportedModelSelection"];
  promptUltrathink: PromptUltrathink;
  onPromptEdit: (edit: (prompt: string) => string) => void;
  effortDisplay: EffortDisplay;
  /** The strip under a new thread names the permissions, so the row does not repeat them. */
  permissionsShownInStrip: boolean;
  compatibleRuntimeMode: RuntimeMode;
  defaultRuntimeMode: RuntimeMode | undefined;
  compatibleRuntimeModeOptions: ReadonlyArray<RuntimeModeOption>;
  handleRuntimeModeChange: (mode: RuntimeMode) => void;
  composerControlsCollapsed: boolean;
  composerControlsHidden: boolean;
  restingHiddenBlockCount: number;
  iconOnlyBlockCount: number;
  showProviderUnavailable: boolean;
  providerSetupInstanceId: ProviderInstanceId | undefined;
  onOpenProviderSetup: ChatComposerProps["onOpenProviderSetup"];
  providerCatalogPending: boolean;
  isSendBusy: boolean;
  multipleModelsEnabled: boolean;
  multipleModelSelections: ChatComposerProps["multipleModelSelections"];
  onMultipleModelSelectionsChange: ChatComposerProps["onMultipleModelSelectionsChange"];
  selectedModelSelection: ModelSelection;
  onProviderModelSelect: ChatComposerProps["onProviderModelSelect"];
  activeThreadModelSelection: ChatComposerProps["activeThreadModelSelection"];
  selectedModelForPickerWithCustomFallback: string;
  lockedProvider: ChatComposerProps["lockedProvider"];
  lockedContinuationGroupKey: string | null;
  providerInstanceEntries: ReadonlyArray<ProviderInstanceEntry>;
  keybindings: ChatComposerProps["keybindings"];
  modelOptionsByInstance: ReadonlyMap<ProviderInstanceId, ReadonlyArray<AppModelOption>>;
  terminalOpen: boolean;
  modelPickerOpen: boolean;
  onModelPickerOpenChange: (open: boolean) => void;
  modelPickerIconClassName: string | undefined;
  getModelDisabledReason: ChatComposerProps["getModelDisabledReason"];
  needsModelReselection?: boolean | undefined;
}) {
  const {
    environmentId,
    routeKind,
    routeThreadRef,
    draftId,
    selectedProvider,
    selectedInstanceId,
    selectedModel,
    selectedProviderModels,
    composerModelOptions,
    reportedModelSelection,
    promptUltrathink,
    onPromptEdit,
    compatibleRuntimeMode,
    defaultRuntimeMode,
    compatibleRuntimeModeOptions,
    handleRuntimeModeChange,
    composerControlsCollapsed,
    composerControlsHidden,
    restingHiddenBlockCount: measuredHiddenBlockCount,
    iconOnlyBlockCount,
    showProviderUnavailable,
    providerSetupInstanceId,
    onOpenProviderSetup,
    providerCatalogPending,
    isSendBusy,
    multipleModelsEnabled,
    multipleModelSelections,
    onMultipleModelSelectionsChange,
    selectedModelSelection,
    onProviderModelSelect,
    activeThreadModelSelection,
    selectedModelForPickerWithCustomFallback,
    lockedProvider,
    lockedContinuationGroupKey,
    providerInstanceEntries,
    keybindings,
    modelOptionsByInstance,
    terminalOpen,
    modelPickerOpen,
    onModelPickerOpenChange,
    modelPickerIconClassName,
    getModelDisabledReason,
    needsModelReselection,
  } = props;
  // Nabla: inside its Chat tab, permissions stay visible in the in-card toolbar on both draft and
  // active threads, and a missing agent is connected in Agent Hub (`nabla:open`).
  const insideNabla = useNablaEmbedded();
  const accessMatchesDefault = compatibleRuntimeMode === defaultRuntimeMode;
  const {
    accessDisplay,
    showModeBlock,
    hiddenBlockCount: restingHiddenBlockCount,
    hiddenBlockIds: hiddenRestingBlockIds,
    overflowShowsPermissions,
    pickerOwnsModeShortcut,
  } = resolveComposerControlsOwnership({
    matchesDefault: insideNabla ? false : accessMatchesDefault || props.permissionsShownInStrip,
    collapsed: composerControlsCollapsed,
    measuredHiddenBlockCount,
  });
  const controlSize = composerControlsCollapsed ? "xs" : "sm";
  const applyThreadModelPick = useApplyThreadModelPick();
  const applyRouteThreadModelPick = useStableCallback(() => applyThreadModelPick(routeThreadRef));
  // Nabla: an agent sets standard speed and its initial effort (fixed agents like Del lock effort too).
  // The model picker lists the agents on its Agents tab (composer.agent opens it), never in a
  // multi-model selection; every pick goes through useNablaAgentPick.
  const nablaAgents = useNablaAgents(environmentId);
  const nablaAgent = selectedAgent(nablaAgents, selectedInstanceId);
  const fixedNablaAgent = insideNabla && isFixedNablaAgent(nablaAgent);
  const pickerAgents = multipleModelSelections === null ? nablaAgents : undefined;
  const agentsShortcut =
    pickerAgents !== undefined && pickerAgents.length > 0 ? " composer.agent" : "";
  const pickModel = useNablaAgentPick({
    composerKey: scopedThreadKey(routeThreadRef),
    agents: nablaAgents,
    selectedInstanceId,
    instanceEntries: providerInstanceEntries,
    modelOptionsByInstance,
    runtimeMode: compatibleRuntimeMode,
    runtimeModes: compatibleRuntimeModeOptions.map((option) => option.mode),
    defaultRuntimeMode,
    onProviderModelSelect,
    onRuntimeModeChange: handleRuntimeModeChange,
  });
  // O14: Del runs on a fixed model with no user-facing effort or speed controls.
  const traitsInput = fixedNablaAgent
    ? null
    : resolveComposerTraitsInput({
        provider: selectedProvider,
        instanceId: selectedInstanceId,
        ...(routeKind === "server"
          ? { threadRef: routeThreadRef, onDraftModelOptionsChange: applyRouteThreadModelPick }
          : {}),
        ...(routeKind === "draft" && draftId ? { draftId } : {}),
        model: selectedModel,
        models: selectedProviderModels,
        modelOptions: withAgentSpeed(
          composerModelOptions?.[selectedInstanceId],
          nablaAgent === null
            ? []
            : (getProviderModelCapabilities(selectedProviderModels, selectedModel, selectedProvider)
                .optionDescriptors ?? []),
          nablaAgent,
        ),
        reportedModelSelection,
        promptUltrathink,
        onPromptEdit,
      });
  const effort = describeComposerEffort(traitsInput, props.effortDisplay, controlSize);
  const restingBlockDefs = showModeBlock
    ? [
        {
          id: "mode",
          content: (
            <ComposerFooterModeControls
              runtimeMode={compatibleRuntimeMode}
              runtimeModeOptions={compatibleRuntimeModeOptions}
              size={controlSize}
              hidden={composerControlsHidden || restingHiddenBlockCount > 0}
              accessDisplay={accessDisplay}
              emphasized={!accessMatchesDefault}
              onRuntimeModeChange={handleRuntimeModeChange}
            >
              <NablaFolderTrustItem
                environmentId={environmentId}
                folder={props.workspaceCwd}
                picked={providerInstanceEntries.filter(
                  (entry) => entry.instanceId === selectedInstanceId,
                )}
              />
            </ComposerFooterModeControls>
          ),
        },
      ]
    : [];
  const pickerInstanceId = providerCatalogPending
    ? (activeThreadModelSelection?.instanceId ?? selectedInstanceId)
    : selectedModelSelection.instanceId;
  // Nabla: until the server lists its agents, a draft nobody picked one for has none to name.
  const agentUnknown =
    insideNabla &&
    providerCatalogPending &&
    pickerInstanceId === NO_PROVIDER_MODEL_SELECTION.instanceId;
  // Its own element, so typing (which rebuilds the controls around it) leaves it cached.
  const composerModelPicker = (
    <ComposerModelPicker
      environmentId={environmentId}
      workspaceCwd={props.workspaceCwd}
      compact={false}
      isComposerOwned
      // The trigger grows away from this edge when its model or effort label changes.
      popupAlign={composerControlsCollapsed ? "start" : "end"}
      disabled={providerCatalogPending || isSendBusy}
      multipleModelsEnabled={multipleModelsEnabled && nablaAgent === null}
      multipleModelSelections={multipleModelSelections}
      onMultipleModelSelectionsChange={onMultipleModelSelectionsChange}
      selectedModelSelection={selectedModelSelection}
      onProviderModelSelect={pickModel}
      nablaAgents={pickerAgents}
      activeInstanceId={pickerInstanceId}
      model={
        providerCatalogPending
          ? (activeThreadModelSelection?.model ?? selectedModelForPickerWithCustomFallback)
          : selectedModelForPickerWithCustomFallback
      }
      lockedProvider={lockedProvider}
      lockedContinuationGroupKey={lockedContinuationGroupKey}
      instanceEntries={providerInstanceEntries}
      keybindings={keybindings}
      modelOptionsByInstance={modelOptionsByInstance}
      needsModelReselection={needsModelReselection}
      size={controlSize}
      triggerClassName={cn(
        "group/model-trigger",
        MODEL_TRIGGER_STATES,
        composerControlsCollapsed ? "min-w-13 shrink text-xs!" : "min-w-13",
      )}
      triggerSuffix={effort.suffix}
      triggerDetail={effort.detail}
      triggerShortcuts={
        (pickerOwnsModeShortcut ? "composer.effort composer.mode" : "composer.effort") +
        agentsShortcut
      }
      effortColumn={
        <ComposerEffortColumn traits={traitsInput} lockedReason={agentEffortLock(nablaAgent)} />
      }
      footer={
        <ComposerPickerFooter
          traits={traitsInput}
          speedLockedReason={agentSpeedLock(nablaAgent)}
          runtimeMode={compatibleRuntimeMode}
          runtimeModeOptions={compatibleRuntimeModeOptions}
          onRuntimeModeChange={handleRuntimeModeChange}
        />
      }
      terminalOpen={terminalOpen}
      open={modelPickerOpen}
      instanceIndicatorBackground={
        composerControlsCollapsed
          ? "color-mix(in srgb, var(--chat-composer-glass-surface) var(--glass-opacity), transparent)"
          : "var(--contrast-input)"
      }
      {...(modelPickerIconClassName
        ? { activeProviderIconClassName: modelPickerIconClassName }
        : {})}
      onOpenChange={onModelPickerOpenChange}
      getModelDisabledReason={getModelDisabledReason}
      onOpenProviderSetup={onOpenProviderSetup}
    />
  );
  const modeControlsCluster = (
    <>
      {restingBlockDefs.map((def, index) => {
        const hidden = index >= restingBlockDefs.length - restingHiddenBlockCount;
        return (
          <div
            key={def.id}
            data-resting-block={def.id}
            data-composer-block-icon-only={
              index >= restingBlockDefs.length - iconOnlyBlockCount ? "true" : "false"
            }
            aria-hidden={hidden || undefined}
            inert={hidden || undefined}
            className={cn(
              "flex w-max min-w-max shrink-0 items-center gap-1",
              hidden && "pointer-events-none invisible absolute",
              index >= restingBlockDefs.length - iconOnlyBlockCount &&
                "[&_[data-composer-control-label]]:pointer-events-none [&_[data-composer-control-label]]:invisible [&_[data-composer-control-label]]:absolute [&_[data-composer-control-label]]:w-max [&_[data-composer-control-label]]:max-w-none [&_[data-composer-control-compact-icon]]:[visibility:inherit] [&_[data-composer-control-compact-icon]]:relative",
            )}
          >
            {def.content}
          </div>
        );
      })}
      <div
        data-resting-controls-overflow
        aria-hidden={hiddenRestingBlockIds.length === 0 || undefined}
        inert={hiddenRestingBlockIds.length === 0 || undefined}
        className={cn(
          "min-w-0 shrink-0",
          hiddenRestingBlockIds.length === 0 && "pointer-events-none invisible absolute",
        )}
      >
        <CompactComposerControlsMenu
          runtimeMode={compatibleRuntimeMode}
          runtimeModeOptions={compatibleRuntimeModeOptions}
          size={controlSize}
          hidden={composerControlsHidden || hiddenRestingBlockIds.length === 0}
          // Permissions join the overflow only when their normal home is in it.
          showPermissions={overflowShowsPermissions}
          onRuntimeModeChange={handleRuntimeModeChange}
        />
      </div>
    </>
  );
  return showProviderUnavailable && insideNabla ? (
    <>
      <div className="min-w-0 flex-1" aria-hidden="true" />
      <ComposerControl
        type="button"
        onClick={() => openInNabla({ place: "agents", providers: true })}
        data-chat-provider-unavailable="true"
        className="shrink-0"
      >
        <CircleAlertIcon className="size-4" />
        Connect a provider
      </ComposerControl>
    </>
  ) : showProviderUnavailable ? (
    <ComposerControl
      type="button"
      disabled={!providerSetupInstanceId}
      onClick={() => {
        if (providerSetupInstanceId) {
          onOpenProviderSetup(providerSetupInstanceId);
        }
      }}
      data-chat-provider-unavailable="true"
      className="shrink-0"
    >
      <CircleAlertIcon className="size-4" />
      {providerSetupInstanceId ? "Open provider settings" : "No provider available"}
    </ComposerControl>
  ) : insideNabla ? (
    <>
      {modeControlsCluster}
      <div className="min-w-0 flex-1" aria-hidden="true" />
      {agentUnknown ? null : composerModelPicker}
    </>
  ) : (
    <>
      {composerModelPicker}

      {modeControlsCluster}
    </>
  );
}

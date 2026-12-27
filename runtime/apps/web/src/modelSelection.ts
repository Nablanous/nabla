import {
  ANTIGRAVITY_DEFAULT_MODEL,
  DEFAULT_TEXT_GENERATION_MODEL,
  DEFAULT_TEXT_GENERATION_MODEL_BY_PROVIDER,
  defaultInstanceIdForDriver,
  isNablaInstanceId,
  type ModelSelection,
  type ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
  type ServerSettings,
} from "@nabla-engine/contracts";
import {
  type CustomModelDefinition,
  createModelSelection,
  isAmbiguousLocalModelKey,
  isLabsModelKey,
  isReconnectNeededLabsSlug,
  normalizeCustomModelSlug,
  readCustomModelEntries,
  resolveSelectableModel,
  sanitizeLabsDisplayName,
  sanitizeLabsFailingEntryName,
} from "@nabla-engine/shared/model";
import { getComposerProviderState } from "./components/chat/composerProviderState";
import { type ClientSettings, UnifiedSettings } from "@nabla-engine/contracts/settings";
import { resolveModelPreferences } from "@nabla-engine/shared/serverSettings";
import * as Equal from "effect/Equal";
import {
  getDefaultServerModel,
  getProviderModels,
  resolveSelectableProvider,
} from "./providerModels";
import { ModelEsque } from "./components/chat/providerIconUtils";
import {
  type ProviderInstanceEntry,
  deriveProviderInstanceEntries,
  NO_PROVIDER_MODEL_SELECTION,
  resolveDefaultProviderModelSelection,
  resolveProjectDefaultProviderModelSelection,
  strandedLocalModelSelection,
} from "./providerInstances";
import {
  isLabsSelectionKey,
  modelMatchesPreferenceSet,
  sortModelsForProviderInstance,
} from "./modelOrdering";
import { resolveModelShortName } from "@nabla-engine/client-runtime/provider-clients";

export const MAX_CUSTOM_MODEL_LENGTH = 256;
const DEFAULT_TEXT_GENERATION_INSTANCE_ID = ProviderInstanceId.make("codex");

// Legacy per-driver buckets would leak custom-instance models into stock instances.
export function readInstanceCustomModels(
  settings: UnifiedSettings,
  instanceId: ProviderInstanceId,
  driverKind: ProviderDriverKind,
): ReadonlyArray<CustomModelDefinition> {
  if (driverKind === "antigravity") return [];
  const instance = settings.providerInstances?.[instanceId];
  const config = instance?.config;
  if (config !== null && typeof config === "object") {
    const value = (config as Record<string, unknown>).customModels;
    if (Array.isArray(value)) {
      return readCustomModelEntries(value);
    }
  }
  return [];
}

export interface AppModelOption {
  slug: string;
  name: string;
  shortName?: string;
  subProvider?: string;
  aliases?: ReadonlyArray<string>;
  badge?: "new";
  isCustom: boolean;
  isDefault?: boolean;
  isLegacy?: boolean;
  isUnavailable?: boolean;
}

const DYNAMIC_UNAVAILABLE_SELECTION_DRIVERS = new Set<ProviderDriverKind>([
  ProviderDriverKind.make("opencode"),
  ProviderDriverKind.make("antigravity"),
  ProviderDriverKind.make("cursor"),
  ProviderDriverKind.make("localModel"),
]);

function isDefaultModelSentinel(provider: ProviderDriverKind, slug: string): boolean {
  return (
    (provider === "antigravity" && slug === ANTIGRAVITY_DEFAULT_MODEL) ||
    (provider === "localModel" && slug === "default")
  );
}

function appendUnavailableDynamicModelSelection(
  options: AppModelOption[],
  rawModels: ReadonlyArray<ServerProvider["models"][number]>,
  provider: ProviderDriverKind,
  selectedModel: string | null | undefined,
  hiddenModels: ReadonlyArray<string>,
  forceUnavailableSelection = false,
): AppModelOption[] {
  if (!DYNAMIC_UNAVAILABLE_SELECTION_DRIVERS.has(provider)) {
    return options;
  }
  const slug = normalizeCustomModelSlug(selectedModel);
  if (!slug) return options;
  if (isDefaultModelSentinel(provider, slug)) return options;

  if (forceUnavailableSelection) {
    if (options.some((option) => option.slug === slug)) {
      return options.map((option) =>
        option.slug === slug ? { ...option, isUnavailable: true } : option,
      );
    }
    const displayName =
      provider === "localModel" && isLabsModelKey(slug) ? sanitizeLabsDisplayName(slug) : slug;
    return [...options, { slug, name: displayName, isCustom: false, isUnavailable: true }];
  }

  const liveModels =
    provider === "localModel" ? rawModels.filter((model) => !model.isCustom) : rawModels;
  if (resolveSelectableModel(provider, slug, liveModels) !== null) return options;
  if (provider === "localModel" && isLabsModelKey(slug)) {
    // Unresolved legacy/vanished Labs keys are cleared rather than surfaced as raw unavailable rows.
    return options;
  }
  if (provider !== "localModel" && hiddenModels.includes(slug)) return options;
  if (options.some((option) => option.slug === slug)) return options;

  return [...options, { slug, name: slug, isCustom: false, isUnavailable: true }];
}

function toAppModelOption(
  model: ServerProvider["models"][number],
  driverKind: ProviderDriverKind,
): AppModelOption {
  const option: AppModelOption = {
    slug: model.slug,
    name: model.name,
    isCustom: model.isCustom,
  };
  const shortName = resolveModelShortName(model, driverKind);
  if (shortName) option.shortName = shortName;
  if (model.subProvider) option.subProvider = model.subProvider;
  if (model.aliases) option.aliases = model.aliases;
  if (model.badge) option.badge = model.badge;
  if (model.isDefault) option.isDefault = true;
  if (model.isLegacy) option.isLegacy = true;
  return option;
}

function readInstanceModelPreferences(
  settings: UnifiedSettings,
  instanceId: ProviderInstanceId,
): { readonly hiddenModels: ReadonlyArray<string>; readonly modelOrder: ReadonlyArray<string> } {
  return (
    settings.providerModelPreferences?.[instanceId] ?? {
      hiddenModels: [],
      modelOrder: [],
    }
  );
}

function applyInstanceModelPreferences(
  options: ReadonlyArray<AppModelOption>,
  preferences: {
    readonly hiddenModels: ReadonlyArray<string>;
    readonly modelOrder: ReadonlyArray<string>;
  },
): AppModelOption[] {
  const hiddenModels = new Set(preferences.hiddenModels);
  return sortModelsForProviderInstance(
    options.filter((option) => option.isCustom || !modelMatchesPreferenceSet(option, hiddenModels)),
    { modelOrder: preferences.modelOrder },
  );
}

function normalizeCustomModelEntries(
  models: ReadonlyArray<CustomModelDefinition>,
  builtInModelSlugs: ReadonlySet<string>,
): CustomModelDefinition[] {
  const normalizedModels: CustomModelDefinition[] = [];
  const seen = new Set<string>();

  for (const candidate of models) {
    if (
      candidate.slug.length > MAX_CUSTOM_MODEL_LENGTH ||
      builtInModelSlugs.has(candidate.slug) ||
      seen.has(candidate.slug)
    ) {
      continue;
    }

    seen.add(candidate.slug);
    normalizedModels.push(candidate);
  }

  return normalizedModels;
}

function getAppModelOptions(
  settings: UnifiedSettings,
  providers: ReadonlyArray<ServerProvider>,
  provider: ProviderDriverKind,
  selectedModel?: string | null,
): AppModelOption[] {
  const rawModels = getProviderModels(providers, provider);
  const liveBuiltInModels = rawModels.filter((model) => !model.isCustom);
  // Server custom-model snapshots can lag removals; rebuild custom rows from settings.
  const options: AppModelOption[] = liveBuiltInModels.map((model) =>
    toAppModelOption(model, provider),
  );
  const seen = new Set(options.map((option) => option.slug));
  const builtInModelSlugs = new Set(liveBuiltInModels.map((model) => model.slug));

  const defaultInstanceId = defaultInstanceIdForDriver(provider);
  const reconnectNeededModels = providers.find(
    (candidate) => candidate.instanceId === defaultInstanceId || candidate.driver === provider,
  )?.reconnectNeededModels;
  const customModels = readInstanceCustomModels(settings, defaultInstanceId, provider);
  for (const entry of normalizeCustomModelEntries(customModels, builtInModelSlugs)) {
    if (seen.has(entry.slug)) {
      continue;
    }

    seen.add(entry.slug);
    const shortName = resolveModelShortName(entry, provider);
    const reconnectNeeded =
      provider === "localModel" && isReconnectNeededLabsSlug(entry.slug, reconnectNeededModels);
    const vanishedLabsKey =
      provider === "localModel" &&
      (reconnectNeeded || isLabsModelKey(entry.slug) || isLabsSelectionKey(entry.slug)) &&
      resolveSelectableModel(provider, entry.slug, liveBuiltInModels) === null;
    options.push({
      slug: entry.slug,
      name: vanishedLabsKey ? sanitizeLabsFailingEntryName(entry.name || entry.slug) : entry.name,
      isCustom: true,
      ...(shortName ? { shortName } : {}),
      ...(vanishedLabsKey ? { isUnavailable: true } : {}),
    });
  }

  const preferences = readInstanceModelPreferences(settings, defaultInstanceId);
  return appendUnavailableDynamicModelSelection(
    applyInstanceModelPreferences(options, preferences),
    rawModels,
    provider,
    selectedModel,
    preferences.hiddenModels,
  );
}

export function getAppModelOptionsForInstance(
  settings: UnifiedSettings,
  entry: ProviderInstanceEntry,
  selectedModel?: string | null,
  selectionOptions?: { readonly forceUnavailableSelection?: boolean },
): AppModelOption[] {
  const liveBuiltInModels = entry.models.filter((model) => !model.isCustom);
  const options: AppModelOption[] = liveBuiltInModels.map((model) =>
    toAppModelOption(model, entry.driverKind),
  );
  const seen = new Set(options.map((option) => option.slug));
  const builtInModelSlugs = new Set(liveBuiltInModels.map((model) => model.slug));

  const customModels = readInstanceCustomModels(settings, entry.instanceId, entry.driverKind);
  const reconnectNeededModels = entry.snapshot.reconnectNeededModels;
  for (const custom of normalizeCustomModelEntries(customModels, builtInModelSlugs)) {
    if (seen.has(custom.slug)) {
      continue;
    }

    seen.add(custom.slug);
    const shortName = resolveModelShortName(custom, entry.driverKind);
    const reconnectNeeded =
      entry.driverKind === "localModel" &&
      isReconnectNeededLabsSlug(custom.slug, reconnectNeededModels);
    const unusableKey =
      entry.driverKind === "localModel" &&
      (isAmbiguousLocalModelKey(custom.slug, entry.snapshot.localKeyOwners) ||
        ((reconnectNeeded || isLabsModelKey(custom.slug) || isLabsSelectionKey(custom.slug)) &&
          resolveSelectableModel(entry.driverKind, custom.slug, liveBuiltInModels) === null));
    options.push({
      slug: custom.slug,
      name: unusableKey ? sanitizeLabsFailingEntryName(custom.name || custom.slug) : custom.name,
      isCustom: true,
      ...(shortName ? { shortName } : {}),
      ...(unusableKey ? { isUnavailable: true } : {}),
    });
  }

  const preferences = readInstanceModelPreferences(settings, entry.instanceId);
  return appendUnavailableDynamicModelSelection(
    applyInstanceModelPreferences(options, preferences),
    entry.models,
    entry.driverKind,
    selectedModel,
    preferences.hiddenModels,
    selectionOptions?.forceUnavailableSelection === true,
  );
}

export function resolveAppModelSelection(
  provider: ProviderDriverKind,
  settings: UnifiedSettings,
  providers: ReadonlyArray<ServerProvider>,
  selectedModel: string | null | undefined,
): string {
  const resolvedProvider = resolveSelectableProvider(providers, provider);
  const options = getAppModelOptions(settings, providers, resolvedProvider, selectedModel);
  return (
    resolveSelectableModel(resolvedProvider, selectedModel, options) ??
    getDefaultServerModel(providers, resolvedProvider)
  );
}

export function resolveAppModelSelectionForInstance(
  instanceId: ProviderInstanceId,
  settings: UnifiedSettings,
  providers: ReadonlyArray<ServerProvider>,
  selectedModel: string | null | undefined,
  resolutionOptions?: { readonly preserveUnavailableSelection?: boolean },
): string | null {
  const entry = deriveProviderInstanceEntries(providers).find(
    (candidate) => candidate.instanceId === instanceId,
  );
  if (!entry) return null;
  // Nabla: an agent's instance has the one model Nabla chose, whatever name a thread was saved with.
  if (entry.driverKind === "localModel" && isNablaInstanceId(instanceId)) {
    return entry.models[0]?.slug ?? null;
  }
  if (
    entry.driverKind === "localModel" &&
    selectedModel &&
    isAmbiguousLocalModelKey(selectedModel, entry.snapshot.localKeyOwners)
  ) {
    return null;
  }
  const options = getAppModelOptionsForInstance(
    settings,
    entry,
    resolutionOptions?.preserveUnavailableSelection ? selectedModel : null,
  );
  const selectableOptions =
    resolutionOptions?.preserveUnavailableSelection && entry.driverKind !== "localModel"
      ? options
      : options.filter((option) => !option.isUnavailable);
  const resolvedSelection = resolveSelectableModel(
    entry.driverKind,
    selectedModel,
    selectableOptions,
  );
  if (resolvedSelection) {
    return resolvedSelection;
  }
  const normalizedSelection = normalizeCustomModelSlug(selectedModel);
  if (
    entry.driverKind === "localModel" &&
    normalizedSelection &&
    !isDefaultModelSentinel(entry.driverKind, normalizedSelection) &&
    (isLabsModelKey(normalizedSelection) ||
      isReconnectNeededLabsSlug(normalizedSelection, entry.snapshot.reconnectNeededModels))
  ) {
    // Zero-match, ambiguous, or reconnect-needed Labs keys clear so the user must re-choose.
    return null;
  }
  if (
    resolutionOptions?.preserveUnavailableSelection &&
    DYNAMIC_UNAVAILABLE_SELECTION_DRIVERS.has(entry.driverKind)
  ) {
    const unavailableSelection = normalizedSelection;
    const hiddenModels = readInstanceModelPreferences(settings, entry.instanceId).hiddenModels;
    const liveModels =
      entry.driverKind === "localModel"
        ? entry.models.filter((model) => !model.isCustom)
        : entry.models;
    if (
      unavailableSelection &&
      (entry.driverKind === "localModel" || !hiddenModels.includes(unavailableSelection)) &&
      resolveSelectableModel(entry.driverKind, selectedModel, liveModels) === null &&
      !isDefaultModelSentinel(entry.driverKind, unavailableSelection)
    ) {
      return unavailableSelection;
    }
  }
  return (
    options.find((option) => option.isDefault && !option.isUnavailable)?.slug ??
    options.find((option) => !option.isUnavailable)?.slug ??
    null
  );
}

// New drafts carry the stored selection; capabilities resolve its raw options later.
export function resolveEffectiveDefaultModelSelection(
  settings: UnifiedSettings,
  providers: ReadonlyArray<ServerProvider>,
  selection: ModelSelection,
): ModelSelection {
  const entry = deriveProviderInstanceEntries(providers).find(
    (candidate) => candidate.instanceId === selection.instanceId,
  );
  const model = resolveAppModelSelectionForInstance(
    selection.instanceId,
    settings,
    providers,
    selection.model,
    { preserveUnavailableSelection: true },
  );
  if (
    model === null &&
    entry?.driverKind === "localModel" &&
    (isLabsModelKey(selection.model) ||
      isAmbiguousLocalModelKey(selection.model, entry.snapshot.localKeyOwners))
  ) {
    return { ...selection, model: "" };
  }
  return model === null || model === selection.model ? selection : { ...selection, model };
}

export function defaultModelSelectionsAreMixed(
  clientSettings: ClientSettings,
  targets: ReadonlyArray<{
    projectId: ProjectId | null;
    settings: ServerSettings;
    providers: ReadonlyArray<ServerProvider>;
  }>,
): boolean {
  const selections = targets.map(({ projectId, settings, providers }) => {
    const stored = settings.defaultModelSelection;
    const selection =
      stored === null
        ? resolveProjectDefaultProviderModelSelection(providers, settings, projectId)
        : resolveDefaultProviderModelSelection(providers, stored);
    return {
      stored,
      effective: selection
        ? resolveEffectiveDefaultModelSelection(
            {
              ...clientSettings,
              ...settings,
              ...resolveModelPreferences(settings, clientSettings),
            },
            providers,
            selection,
          )
        : null,
    };
  });
  return selections.some((selection) => !Equal.equals(selection, selections[0]));
}

export function getCustomModelOptionsByInstance(
  settings: UnifiedSettings,
  providers: ReadonlyArray<ServerProvider>,
  selectedInstanceId?: ProviderInstanceId | null,
  selectedModel?: string | null,
): ReadonlyMap<ProviderInstanceId, ReadonlyArray<ModelEsque>> {
  const out = new Map<ProviderInstanceId, ReadonlyArray<ModelEsque>>();
  for (const entry of deriveProviderInstanceEntries(providers)) {
    out.set(
      entry.instanceId,
      getAppModelOptionsForInstance(
        settings,
        entry,
        entry.instanceId === selectedInstanceId ? selectedModel : null,
      ),
    );
  }
  return out;
}

function getTextGenerationModelOptionsForInstance(
  settings: UnifiedSettings,
  entry: ProviderInstanceEntry,
  selectedModel?: string | null,
  selectionOptions?: { readonly forceUnavailableSelection?: boolean },
): AppModelOption[] {
  const unsupported = new Set(
    entry.models
      .filter((model) => model.supportsTextGeneration === false)
      .map((model) => model.slug),
  );
  // Filter after custom entries are rebuilt so a display-name override cannot restore a model.
  return getAppModelOptionsForInstance(settings, entry, selectedModel, selectionOptions).filter(
    (option) => !unsupported.has(option.slug),
  );
}

export function getTextGenerationModelOptionsByInstance(
  settings: UnifiedSettings,
  providers: ReadonlyArray<ServerProvider>,
  selectedInstanceId?: ProviderInstanceId | null,
  selectedModel?: string | null,
): ReadonlyMap<ProviderInstanceId, ReadonlyArray<ModelEsque>> {
  return modelOptionsByInstanceForSelection(
    deriveProviderInstanceEntries(
      providers.filter((provider) => provider.supportsTextGeneration !== false),
    ),
    selectedInstanceId ? { instanceId: selectedInstanceId, model: selectedModel ?? "" } : null,
    (entry, model, selectionOptions) =>
      getTextGenerationModelOptionsForInstance(settings, entry, model, selectionOptions),
  );
}

/**
 * Each instance's picker rows. Only the selection's own instance carries its model: unavailable
 * there when that instance cannot run, and as a row of its own when that instance is gone.
 */
export function modelOptionsByInstanceForSelection(
  entries: ReadonlyArray<ProviderInstanceEntry>,
  selection: Pick<ModelSelection, "instanceId" | "model"> | null,
  optionsFor: (
    entry: ProviderInstanceEntry,
    selectedModel: string | null,
    selectionOptions: { readonly forceUnavailableSelection: true } | undefined,
  ) => AppModelOption[],
): Map<ProviderInstanceId, ReadonlyArray<AppModelOption>> {
  const out = new Map<ProviderInstanceId, ReadonlyArray<AppModelOption>>(
    entries.map((entry) => {
      if (entry.instanceId !== selection?.instanceId) {
        return [entry.instanceId, optionsFor(entry, null, undefined)];
      }
      const runnable = entry.enabled && entry.isAvailable;
      return [
        entry.instanceId,
        optionsFor(
          entry,
          selection.model,
          runnable ? undefined : { forceUnavailableSelection: true },
        ),
      ];
    }),
  );
  const model = normalizeCustomModelSlug(selection?.model);
  if (selection && model && !out.has(selection.instanceId)) {
    out.set(selection.instanceId, [
      {
        slug: model,
        name: isLabsModelKey(model) ? sanitizeLabsDisplayName(model) : model,
        isCustom: false,
        isUnavailable: true,
      },
    ]);
  }
  return out;
}

export function selectsPlanAgent(options: ModelSelection["options"]): boolean {
  return options?.some((option) => option.id === "agent" && option.value === "plan") ?? false;
}

export function resolveAppModelSelectionState(
  settings: UnifiedSettings,
  providers: ReadonlyArray<ServerProvider>,
): ModelSelection {
  const selection = settings.textGenerationModelSelection ?? {
    instanceId: DEFAULT_TEXT_GENERATION_INSTANCE_ID,
    model: DEFAULT_TEXT_GENERATION_MODEL,
  };
  const supportedProviders = providers.filter(
    (provider) => provider.supportsTextGeneration !== false,
  );
  const entries = deriveProviderInstanceEntries(supportedProviders);
  const selectedEntry = entries.find(
    (entry) => entry.instanceId === selection.instanceId && entry.enabled && entry.isAvailable,
  );
  const entry =
    selectedEntry ?? entries.find((candidate) => candidate.enabled && candidate.isAvailable);
  if (!selectedEntry) {
    const stranded = strandedLocalModelSelection(selection, entry?.instanceId ?? null, {
      providers,
      settings,
    });
    if (stranded) return stranded;
  }
  if (entry) {
    const selectedModel = selectedEntry ? selection.model : null;
    // Use the cheap generation default; the catalog default is the expensive chat flagship.
    const options = getTextGenerationModelOptionsForInstance(
      settings,
      entry,
      entry.driverKind === "localModel" ? selectedModel : null,
    );
    const availableOptions = options.filter((option) => !option.isUnavailable);
    const resolvedSelected = resolveSelectableModel(
      entry.driverKind,
      selectedModel,
      entry.driverKind === "localModel" ? availableOptions : options,
    );
    if (
      !resolvedSelected &&
      entry.driverKind === "localModel" &&
      selectedModel &&
      !isDefaultModelSentinel(entry.driverKind, selectedModel.trim()) &&
      isLabsModelKey(selectedModel)
    ) {
      return createModelSelection(entry.instanceId, "", []);
    }
    const model =
      resolvedSelected ??
      resolveSelectableModel(
        entry.driverKind,
        DEFAULT_TEXT_GENERATION_MODEL_BY_PROVIDER[entry.driverKind],
        availableOptions,
      ) ??
      availableOptions.find((option) => option.isDefault)?.slug ??
      availableOptions[0]?.slug ??
      entry.models.find((model) => !model.isCustom && model.supportsTextGeneration !== false)
        ?.slug ??
      DEFAULT_TEXT_GENERATION_MODEL_BY_PROVIDER[entry.driverKind];
    if (!model) {
      return createModelSelection(entry.instanceId, "", []);
    }
    const provider = entry.driverKind;
    const { modelOptionsForDispatch } = getComposerProviderState({
      provider,
      model,
      models: entry.models,
      modelOptions: selectedEntry ? selection.options : undefined,
      includePlanAgent: selectsPlanAgent(selection.options),
    });

    return createModelSelection(entry.instanceId, model, modelOptionsForDispatch);
  }

  return NO_PROVIDER_MODEL_SELECTION;
}

/** A first pick for a setting: `preferred`, else its instance's default, else any that runs. */
export function runnableModelSelection(
  settings: UnifiedSettings,
  providers: ReadonlyArray<ServerProvider>,
  preferred: ModelSelection,
): ModelSelection {
  const options = getTextGenerationModelOptionsByInstance(settings, providers);
  const defaults = providers.map((provider) =>
    resolveAppModelSelectionState(
      { ...settings, textGenerationModelSelection: NO_PROVIDER_MODEL_SELECTION },
      [provider],
    ),
  );
  const ownDefault = defaults.filter(({ instanceId }) => instanceId === preferred.instanceId);
  return (
    [preferred, ...ownDefault, ...defaults].find(({ instanceId, model }) =>
      options.get(instanceId)?.some((option) => option.slug === model && !option.isUnavailable),
    ) ?? NO_PROVIDER_MODEL_SELECTION
  );
}

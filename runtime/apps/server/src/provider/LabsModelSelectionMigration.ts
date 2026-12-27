import {
  DEFAULT_SERVER_SETTINGS,
  isNablaInstanceId,
  type ModelSelection,
  type ProjectSettingsOverrides,
  ProviderDriverKind,
  type ProviderInstanceId,
  type ServerProvider,
  type ServerSettings,
  type ServerSettingsPatch,
} from "@nabla-engine/contracts";
import {
  isLabsServerConfig,
  readLocalModelServer,
  reconcileLegacyLabsModelSelection,
} from "@nabla-engine/shared/model";
import * as Effect from "effect/Effect";
import * as Equal from "effect/Equal";
import * as Layer from "effect/Layer";
import * as Stream from "effect/Stream";

import * as ServerSettingsModule from "../serverSettings.ts";
import * as ProviderRegistry from "./ProviderRegistry.ts";

const LOCAL_MODEL_DRIVER = ProviderDriverKind.make("localModel");

function isCheckedLocalProvider(provider: ServerProvider): boolean {
  return (
    provider.driver === LOCAL_MODEL_DRIVER &&
    provider.enabled &&
    provider.status !== "error" &&
    // Nabla chooses the one model of an agent, so nobody has to choose it again.
    !isNablaInstanceId(provider.instanceId)
  );
}

function reconcileModelKeyForProvider(
  settings: ServerSettings,
  provider: ServerProvider,
  model: string,
) {
  const server = readLocalModelServer(settings.providerInstances[provider.instanceId]?.config);
  return reconcileLegacyLabsModelSelection(model, provider.models, {
    isLabsInstance: isLabsServerConfig(server.serverKind, server.baseUrl),
    reconnectNeededModels: provider.reconnectNeededModels,
    keyOwners: provider.localKeyOwners,
    labsCatalogVerified: provider.labsCatalogVerified === true,
  });
}

/**
 * Computes an idempotent `ServerSettingsPatch` migrating uniquely-matched legacy Nabla Labs
 * selection keys to `labs:<endpoint_id>@r<rev>` and clearing zero-match or ambiguous selections.
 * Favorites, hidden models and their order are never cleared.
 * Returns `null` when nothing needs to change so callers never write redundantly.
 */
export function reconcileServerSettingsLabsSelections(
  settings: ServerSettings,
  providers: ReadonlyArray<ServerProvider>,
): ServerSettingsPatch | null {
  const checkedLocalProviders = new Map<ProviderInstanceId, ServerProvider>();
  for (const provider of providers) {
    if (isCheckedLocalProvider(provider)) {
      checkedLocalProviders.set(provider.instanceId, provider);
    }
  }
  if (checkedLocalProviders.size === 0) {
    return null;
  }

  let changed = false;
  const patch: {
    defaultModelSelection?: ModelSelection | null;
    fallbackModelSelection?: ModelSelection | null;
    textGenerationModelSelection?: ModelSelection;
    sourceControlWriterModelSelection?: ModelSelection | null;
    reviewGuideModelSelection?: ModelSelection | null;
    speechPostProcessingModelSelection?: ModelSelection | null;
    projectSettingsOverrides?: Record<string, ProjectSettingsOverrides | null>;
    favorites?: Array<{ provider: ProviderInstanceId; model: string }>;
    providerModelPreferences?: Record<
      ProviderInstanceId,
      { hiddenModels: string[]; modelOrder: string[] }
    >;
    labsModelReselectionInstances?: ProviderInstanceId[];
  } = {};

  const reselectInstances = new Set<ProviderInstanceId>(settings.labsModelReselectionInstances);

  const reconcileNullableSelection = (
    selection: ModelSelection | null,
    markReselect: boolean,
  ): { readonly changed: boolean; readonly next: ModelSelection | null } => {
    if (!selection) return { changed: false, next: selection };
    const provider = checkedLocalProviders.get(selection.instanceId);
    if (!provider) return { changed: false, next: selection };
    const resolution = reconcileModelKeyForProvider(settings, provider, selection.model);
    if (resolution.kind === "unchanged") {
      return { changed: false, next: selection };
    }
    if (resolution.kind === "migrated") {
      return { changed: true, next: { ...selection, model: resolution.model } };
    }
    if (markReselect) {
      reselectInstances.add(selection.instanceId);
    }
    return { changed: true, next: null };
  };

  const defaultRes = reconcileNullableSelection(settings.defaultModelSelection, true);
  if (defaultRes.changed) {
    patch.defaultModelSelection = defaultRes.next;
    changed = true;
  }

  const fallbackRes = reconcileNullableSelection(settings.fallbackModelSelection, true);
  if (fallbackRes.changed) {
    patch.fallbackModelSelection = fallbackRes.next;
    changed = true;
  }

  const textGenProvider = checkedLocalProviders.get(
    settings.textGenerationModelSelection.instanceId,
  );
  if (textGenProvider) {
    const resolution = reconcileModelKeyForProvider(
      settings,
      textGenProvider,
      settings.textGenerationModelSelection.model,
    );
    if (resolution.kind === "migrated") {
      patch.textGenerationModelSelection = {
        ...settings.textGenerationModelSelection,
        model: resolution.model,
      };
      changed = true;
    } else if (resolution.kind === "cleared") {
      patch.textGenerationModelSelection = DEFAULT_SERVER_SETTINGS.textGenerationModelSelection;
      changed = true;
    }
  }

  const scWriterRes = reconcileNullableSelection(settings.sourceControlWriterModelSelection, false);
  if (scWriterRes.changed) {
    patch.sourceControlWriterModelSelection = scWriterRes.next;
    changed = true;
  }

  const reviewGuideRes = reconcileNullableSelection(settings.reviewGuideModelSelection, false);
  if (reviewGuideRes.changed) {
    patch.reviewGuideModelSelection = reviewGuideRes.next;
    changed = true;
  }

  const speechRes = reconcileNullableSelection(settings.speechPostProcessingModelSelection, false);
  if (speechRes.changed) {
    patch.speechPostProcessingModelSelection = speechRes.next;
    changed = true;
  }

  const nextProjectOverrides: Record<string, ProjectSettingsOverrides | null> = {};
  let projectOverridesChanged = false;
  for (const [projectId, override] of Object.entries(settings.projectSettingsOverrides)) {
    let entryChanged = false;
    const nextEntry: Record<string, unknown> = { ...override };

    if (override.defaultModelSelection !== undefined) {
      const res = reconcileNullableSelection(override.defaultModelSelection, true);
      if (res.changed) {
        nextEntry.defaultModelSelection = res.next;
        entryChanged = true;
      }
    }
    if (override.textGenerationModelSelection !== undefined) {
      const provider = checkedLocalProviders.get(override.textGenerationModelSelection.instanceId);
      if (provider) {
        const res = reconcileModelKeyForProvider(
          settings,
          provider,
          override.textGenerationModelSelection.model,
        );
        if (res.kind === "migrated") {
          nextEntry.textGenerationModelSelection = {
            ...override.textGenerationModelSelection,
            model: res.model,
          };
          entryChanged = true;
        } else if (res.kind === "cleared") {
          delete nextEntry.textGenerationModelSelection;
          entryChanged = true;
        }
      }
    }
    if (override.sourceControlWriterModelSelection !== undefined) {
      const res = reconcileNullableSelection(override.sourceControlWriterModelSelection, false);
      if (res.changed) {
        nextEntry.sourceControlWriterModelSelection = res.next;
        entryChanged = true;
      }
    }
    if (override.reviewGuideModelSelection !== undefined) {
      const res = reconcileNullableSelection(override.reviewGuideModelSelection, false);
      if (res.changed) {
        nextEntry.reviewGuideModelSelection = res.next;
        entryChanged = true;
      }
    }

    if (entryChanged) {
      projectOverridesChanged = true;
      nextProjectOverrides[projectId] =
        Object.keys(nextEntry).length === 0 ? null : (nextEntry as ProjectSettingsOverrides);
    }
  }
  if (projectOverridesChanged) {
    patch.projectSettingsOverrides = nextProjectOverrides;
    changed = true;
  }

  if (settings.favorites && settings.favorites.length > 0) {
    let favoritesChanged = false;
    const seen = new Set<string>();
    const nextFavorites: Array<{ provider: ProviderInstanceId; model: string }> = [];
    for (const favorite of settings.favorites) {
      const provider = checkedLocalProviders.get(favorite.provider);
      let nextModel = favorite.model;
      if (provider) {
        const res = reconcileModelKeyForProvider(settings, provider, favorite.model);
        if (res.kind === "migrated") {
          nextModel = res.model;
          favoritesChanged = true;
        }
      }
      const key = `${favorite.provider}\u0000${nextModel}`;
      if (!seen.has(key)) {
        seen.add(key);
        nextFavorites.push({ provider: favorite.provider, model: nextModel });
      } else {
        favoritesChanged = true;
      }
    }
    if (favoritesChanged) {
      patch.favorites = nextFavorites;
      changed = true;
    }
  }

  if (settings.providerModelPreferences) {
    let prefsChanged = false;
    const nextPrefs: Record<ProviderInstanceId, { hiddenModels: string[]; modelOrder: string[] }> =
      {};
    for (const [instanceKey, prefs] of Object.entries(settings.providerModelPreferences)) {
      const instanceId = instanceKey as ProviderInstanceId;
      const provider = checkedLocalProviders.get(instanceId);
      if (!provider) {
        nextPrefs[instanceId] = {
          hiddenModels: [...prefs.hiddenModels],
          modelOrder: [...prefs.modelOrder],
        };
        continue;
      }
      const migrateList = (items: ReadonlyArray<string>): string[] => {
        const out: string[] = [];
        const seen = new Set<string>();
        for (const item of items) {
          const res = reconcileModelKeyForProvider(settings, provider, item);
          const next = res.kind === "migrated" ? res.model : item;
          if (!seen.has(next)) {
            seen.add(next);
            out.push(next);
          }
        }
        return out;
      };
      const hiddenModels = migrateList(prefs.hiddenModels);
      const modelOrder = migrateList(prefs.modelOrder);
      if (
        !Equal.equals(hiddenModels, prefs.hiddenModels) ||
        !Equal.equals(modelOrder, prefs.modelOrder)
      ) {
        prefsChanged = true;
      }
      nextPrefs[instanceId] = { hiddenModels, modelOrder };
    }
    if (prefsChanged) {
      patch.providerModelPreferences = nextPrefs;
      changed = true;
    }
  }

  const nextReselectList = [...reselectInstances];
  if (!Equal.equals(nextReselectList, settings.labsModelReselectionInstances)) {
    changed = true;
  }
  if (nextReselectList.length > 0) {
    // Always sent: a saved selection without it would end the prompt as if the user had picked.
    patch.labsModelReselectionInstances = nextReselectList;
  }

  return changed ? (patch as ServerSettingsPatch) : null;
}

export const reconcileOnce = Effect.fn("LabsModelSelectionMigration.reconcileOnce")(
  function* (providers: ReadonlyArray<ServerProvider>) {
    if (!providers.some(isCheckedLocalProvider)) {
      return false;
    }
    const serverSettings = yield* ServerSettingsModule.ServerSettingsService;
    if (serverSettings.reconcileSettings) {
      return yield* serverSettings.reconcileSettings((current) =>
        reconcileServerSettingsLabsSelections(current, providers),
      );
    }
    const settings = yield* serverSettings.getSettings;
    const patch = reconcileServerSettingsLabsSelections(settings, providers);
    if (!patch) {
      return false;
    }
    yield* serverSettings.updateSettings(patch);
    return true;
  },
  Effect.catchCause((cause) =>
    Effect.logWarning("Failed to reconcile legacy Nabla Labs model selections.", cause).pipe(
      Effect.as(false),
    ),
  ),
);

export const layer = Layer.effectDiscard(
  Effect.gen(function* () {
    const providerRegistry = yield* ProviderRegistry.ProviderRegistry;
    const initialProviders = yield* providerRegistry.getProviders;
    yield* reconcileOnce(initialProviders);
    yield* providerRegistry.streamChanges.pipe(
      Stream.runForEach((providers) => reconcileOnce(providers)),
      Effect.forkScoped,
    );
  }),
);

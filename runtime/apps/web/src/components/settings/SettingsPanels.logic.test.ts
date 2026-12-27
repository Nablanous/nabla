import {
  DEFAULT_UNIFIED_SETTINGS,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { createModelSelection } from "@nabla-engine/shared/model";
import * as Duration from "effect/Duration";
import { describe, expect, it } from "vite-plus/test";
import {
  getTextGenerationModelOptionsByInstance,
  resolveAppModelSelectionState,
} from "../../modelSelection";
import { scopeProviderSnapshots } from "../../textGenerators";
import {
  backgroundActivitySharedPolicySettings,
  getChangedBrowserSettingLabels,
  hasChangedBackgroundActivitySettings,
  hasTextGenerationModelChoice,
} from "./SettingsPanels.logic";

describe("background activity settings restore", () => {
  it("detects legacy interval values even when the structured setting is at its default", () => {
    expect(
      hasChangedBackgroundActivitySettings({
        backgroundActivity: DEFAULT_UNIFIED_SETTINGS.backgroundActivity,
        backgroundActivityProfile: DEFAULT_UNIFIED_SETTINGS.backgroundActivityProfile,
        automaticGitFetchInterval: Duration.seconds(45),
        providerHealthRefreshInterval: DEFAULT_UNIFIED_SETTINGS.providerHealthRefreshInterval,
      }),
    ).toBe(true);
    expect(
      hasChangedBackgroundActivitySettings({
        backgroundActivity: DEFAULT_UNIFIED_SETTINGS.backgroundActivity,
        backgroundActivityProfile: DEFAULT_UNIFIED_SETTINGS.backgroundActivityProfile,
        automaticGitFetchInterval: DEFAULT_UNIFIED_SETTINGS.automaticGitFetchInterval,
        providerHealthRefreshInterval: Duration.minutes(7),
      }),
    ).toBe(true);
    expect(hasChangedBackgroundActivitySettings(DEFAULT_UNIFIED_SETTINGS)).toBe(false);
  });

  it("preserves advanced overrides when the shared policy changes", () => {
    const automaticGitFetchInterval = Duration.seconds(42);
    expect(
      backgroundActivitySharedPolicySettings(
        {
          ...DEFAULT_UNIFIED_SETTINGS,
          backgroundActivity: {
            schemaVersion: 1,
            profile: "custom",
            baseProfile: "balanced",
            overrides: {
              automaticGitFetchInterval,
              pauseWhenOnBattery: true,
            },
          },
        },
        "performance",
      ),
    ).toEqual({
      schemaVersion: 1,
      profile: "custom",
      baseProfile: "performance",
      overrides: {
        automaticGitFetchInterval,
        pauseWhenOnBattery: true,
      },
    });
  });

  it("materializes legacy advanced overrides before changing the shared policy", () => {
    const automaticGitFetchInterval = Duration.seconds(42);
    expect(
      backgroundActivitySharedPolicySettings(
        {
          ...DEFAULT_UNIFIED_SETTINGS,
          automaticGitFetchInterval,
        },
        "battery-saver",
      ),
    ).toEqual({
      schemaVersion: 1,
      profile: "custom",
      baseProfile: "battery-saver",
      overrides: {
        automaticGitFetchInterval,
      },
    });
  });
});

describe("getChangedBrowserSettingLabels", () => {
  it("counts a retained custom search URL so restore clears it", () => {
    expect(
      getChangedBrowserSettingLabels({
        ...DEFAULT_UNIFIED_SETTINGS,
        browserCustomSearchUrl: "https://search.example/?q=%s",
      }),
    ).toEqual(["Search engine"]);
  });
});

describe("hasTextGenerationModelChoice", () => {
  it("keeps the picker for a pick on the only text generation instance, turned off for the project", () => {
    const localDriver = ProviderDriverKind.make("localModel");
    const localId = ProviderInstanceId.make("localModel");
    const projectId = ProjectId.make("project-1");
    const key = "labs:ep_1111111111111111@r7";
    const snapshot: ServerProvider = {
      instanceId: localId,
      driver: localDriver,
      enabled: true,
      installed: true,
      version: null,
      status: "ready",
      auth: { status: "authenticated" },
      checkedAt: "2026-01-01T00:00:00.000Z",
      models: [{ slug: key, name: key, isCustom: false, isDefault: true, capabilities: {} }],
      slashCommands: [],
      skills: [],
    };
    const projectSettings = {
      ...DEFAULT_UNIFIED_SETTINGS,
      providerInstances: { [localId]: { driver: localDriver } },
      projectSettingsOverrides: {
        [projectId]: { providerInstances: { [localId]: { enabled: false } } },
      },
    };
    const { providers, entries } = scopeProviderSnapshots([snapshot], projectSettings, projectId);

    const saved = {
      ...projectSettings,
      textGenerationModelSelection: createModelSelection(localId, key),
    };
    const selection = resolveAppModelSelectionState(saved, providers);
    expect(selection).toMatchObject({ instanceId: localId, model: key });
    expect(hasTextGenerationModelChoice(entries, selection)).toBe(true);
    expect(
      getTextGenerationModelOptionsByInstance(
        saved,
        providers,
        selection.instanceId,
        selection.model,
      ).get(localId),
    ).toEqual([expect.objectContaining({ slug: key, isUnavailable: true })]);

    // Nothing to keep: the empty state shows instead of a picker.
    expect(
      hasTextGenerationModelChoice(
        entries,
        resolveAppModelSelectionState(projectSettings, providers),
      ),
    ).toBe(false);
  });
});

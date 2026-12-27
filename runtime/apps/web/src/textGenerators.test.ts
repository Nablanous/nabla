import {
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { DEFAULT_UNIFIED_SETTINGS } from "@nabla-engine/contracts/settings";
import { createModelSelection } from "@nabla-engine/shared/model";
import { describe, expect, it } from "vite-plus/test";

import {
  getTextGenerationModelOptionsByInstance,
  resolveAppModelSelectionState,
} from "./modelSelection";
import { nextTextGeneratorId, scopeProviderSnapshots, textGeneratorBrand } from "./textGenerators";

describe("nextTextGeneratorId", () => {
  it("skips ids that would make a selection name another target", () => {
    const settings = {
      providerInstances: {
        [ProviderInstanceId.make("openai")]: { driver: ProviderDriverKind.make("codex") },
      },
      textGenerators: {
        [ProviderInstanceId.make("openai-2")]: {
          kind: "openaiCompatible" as const,
          baseUrl: "https://api.openai.com/v1",
          apiKey: "",
          enabled: true,
        },
      },
    };
    const providers = [{ instanceId: ProviderInstanceId.make("openai-3") }];

    expect(nextTextGeneratorId("openai", settings, providers)).toBe("openai-4");
    // A driver's default instance id is taken even before it has a snapshot or config.
    expect(nextTextGeneratorId("opencode", settings, [])).toBe("opencode-2");
    expect(nextTextGeneratorId("openrouter", settings, providers)).toBe("openrouter");
  });
});

describe("textGeneratorBrand", () => {
  it.each([
    ["anthropic", "https://proxy.example/v1", "anthropic"],
    ["openaiCompatible", "https://openrouter.ai/api/v1", "openrouter"],
    ["openaiCompatible", "https://api.openai.com/v1", "openai"],
    ["openaiCompatible", "http://localhost:11434/v1", "ollama"],
    ["openaiCompatible", "http://localhost:1234/v1", "openaiCompatible"],
  ] as const)("%s at %s shows the %s icon", (kind, baseUrl, brand) => {
    expect(textGeneratorBrand({ kind, baseUrl })).toBe(brand);
  });
});

describe("scopeProviderSnapshots", () => {
  it("shows a text generation pick on a Local Models instance the project turns off as unavailable", () => {
    const localDriver = ProviderDriverKind.make("localModel");
    const localId = ProviderInstanceId.make("localModel");
    const altId = ProviderInstanceId.make("localModel_alt");
    const projectId = ProjectId.make("project-1");
    const key = "labs:ep_1111111111111111@r7";
    const snapshot = (instanceId: ProviderInstanceId, slug: string): ServerProvider => ({
      instanceId,
      driver: localDriver,
      enabled: true,
      installed: true,
      version: null,
      status: "ready",
      auth: { status: "authenticated" },
      checkedAt: "2026-01-01T00:00:00.000Z",
      models: [{ slug, name: slug, isCustom: false, isDefault: true, capabilities: {} }],
      slashCommands: [],
      skills: [],
    });
    const settings = {
      ...DEFAULT_UNIFIED_SETTINGS,
      providerInstances: {
        [localId]: { driver: localDriver },
        [altId]: { driver: localDriver },
      },
      projectSettingsOverrides: {
        [projectId]: { providerInstances: { [localId]: { enabled: false } } },
      },
      textGenerationModelSelection: createModelSelection(localId, key),
    };
    const { providers } = scopeProviderSnapshots(
      [snapshot(localId, key), snapshot(altId, "labs:ep_2222222222222222@r7")],
      settings,
      projectId,
    );

    const selection = resolveAppModelSelectionState(settings, providers);
    expect(selection).toMatchObject({ instanceId: localId, model: key });
    expect(
      getTextGenerationModelOptionsByInstance(
        settings,
        providers,
        selection.instanceId,
        selection.model,
      ).get(localId),
    ).toEqual([expect.objectContaining({ slug: key, isUnavailable: true })]);
  });
});

import { describe, expect, it } from "vite-plus/test";

import {
  groupModelsForDisplay,
  nextHiddenModelsForBulkToggle,
  toggleProviderModelHidden,
} from "./ProviderModelsSection";

describe("ProviderModelsSection legacy Labs alias preferences", () => {
  const labsSlug = "labs:ep_1111111111111111@r7";
  const legacyAlias = "cad-qwen-4b@r7";
  const legacyLabsAlias = "cad-qwen-4b@r7@labs";
  const ollamaSlug = "qwen3:4b";

  const models = [
    {
      slug: ollamaSlug,
      isCustom: false,
      aliases: ["default"],
    },
    {
      slug: labsSlug,
      isCustom: false,
      aliases: [legacyAlias, legacyLabsAlias],
    },
  ] as const;

  it("groups and orders Labs models using saved legacy alias preferences while ignoring sentinel aliases", () => {
    const groupedHidden = groupModelsForDisplay(models, {
      favoriteModels: new Set(),
      hiddenModels: new Set([legacyAlias]),
      modelOrder: [],
    });
    expect(groupedHidden.map((model) => model.slug)).toEqual([ollamaSlug, labsSlug]);

    const groupedOrdered = groupModelsForDisplay(models, {
      favoriteModels: new Set(),
      hiddenModels: new Set(["default"]),
      modelOrder: [legacyAlias, ollamaSlug],
    });
    expect(groupedOrdered.map((model) => model.slug)).toEqual([labsSlug, ollamaSlug]);
  });

  it("recognizes and clears legacy alias entries when unhiding a migrated Labs model", () => {
    expect(toggleProviderModelHidden(models, [legacyAlias], labsSlug, true)).toBeNull();

    const unhide = toggleProviderModelHidden(models, [legacyAlias, "other-model"], labsSlug, false);
    expect(unhide).toEqual({
      next: ["other-model"],
      affectedModels: [labsSlug, legacyAlias],
    });

    const hideAgain = toggleProviderModelHidden(models, ["other-model"], labsSlug, true);
    expect(hideAgain).toEqual({
      next: ["other-model", labsSlug],
      affectedModels: [labsSlug],
    });
  });

  it("treats legacy-hidden built-in models as hidden in bulk toggles and clears stale legacy entries", () => {
    const enableAll = nextHiddenModelsForBulkToggle(models, [ollamaSlug, legacyAlias, "retired"]);
    expect(enableAll).toEqual({
      next: ["retired"],
      affectedModels: [ollamaSlug, labsSlug, legacyAlias],
    });

    const disableAll = nextHiddenModelsForBulkToggle(models, [legacyLabsAlias, "retired"]);
    expect(disableAll).toEqual({
      next: ["retired", ollamaSlug, labsSlug],
      affectedModels: [ollamaSlug, labsSlug, legacyLabsAlias],
    });
  });
});

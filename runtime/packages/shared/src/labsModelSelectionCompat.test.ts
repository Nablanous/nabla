import { describe, expect, it } from "vite-plus/test";
import {
  DEFAULT_LABS_MODEL_DISPLAY_NAME,
  buildLabsPublishUrl,
  findRecoveredLiveLabsModel,
  isAllowedAgentModel,
  isCanonicalLabsModelSlug,
  isLabsModelKey,
  isRawErrorLikeModelText,
  isRawLabsOrLegacyKey,
  reconcileLegacyLabsModelSelection,
  sanitizeLabsDisplayName,
  sanitizeLabsFailingEntryName,
  sanitizeLocalModelDisplayName,
  unlistedModelName,
} from "./labsModelSelectionCompat.ts";

const EP1 = "labs:ep_1111111111111111@r7";
const EP2 = "labs:ep_2222222222222222@r7";

describe("labsModelSelectionCompat", () => {
  it("migrates a legacy key that uniquely matches one live canonical Labs model and is idempotent", () => {
    const models = [
      {
        slug: EP1,
        name: "cad-qwen-4b@r7 (Labs)",
        aliases: [
          "default",
          "cad-qwen-4b@r7",
          "cad-qwen-4b@r7@labs",
          "ep_1111111111111111@r7",
          "ep_1111111111111111",
        ],
      },
    ];

    // Explicit Labs origin markers migrate on any Local Models instance.
    for (const legacy of ["cad-qwen-4b@r7@labs", "ep_1111111111111111@r7", "ep_1111111111111111"]) {
      const migrated = reconcileLegacyLabsModelSelection(legacy, models);
      expect(migrated).toEqual({ kind: "migrated", model: EP1, previousModel: legacy });

      // Second pass on the already-migrated canonical key is a no-op (idempotent).
      expect(reconcileLegacyLabsModelSelection(EP1, models)).toEqual({
        kind: "unchanged",
        model: EP1,
      });
    }

    // Bare `<alias>@r<rev>` migrates when the instance is confirmed to be a Labs instance.
    expect(
      reconcileLegacyLabsModelSelection("cad-qwen-4b@r7", models, { isLabsInstance: true }),
    ).toEqual({
      kind: "migrated",
      model: EP1,
      previousModel: "cad-qwen-4b@r7",
    });
  });

  it("clears when a confirmed Labs key matches zero live models", () => {
    const models = [
      {
        slug: EP2,
        name: "other-model@r3 (Labs)",
        aliases: ["default", "other-model@r3", "other-model@r3@labs", "ep_2222222222222222"],
      },
    ];

    for (const unmatched of [
      EP1,
      "cad-qwen-4b@r7@labs",
      "ep_1111111111111111@r7",
      "ep_1111111111111111",
    ]) {
      expect(reconcileLegacyLabsModelSelection(unmatched, models)).toEqual({
        kind: "cleared",
        reason: "zero_match",
        previousModel: unmatched,
      });
    }

    // Bare revision or non-revision legacy names on an explicit Labs instance clear on zero match.
    for (const labsInstanceKey of ["cad-qwen-4b@r7", "cad-qwen-4b"]) {
      expect(
        reconcileLegacyLabsModelSelection(labsInstanceKey, models, { isLabsInstance: true }),
      ).toEqual({
        kind: "cleared",
        reason: "zero_match",
        previousModel: labsInstanceKey,
      });
    }
  });

  it("clears a bare legacy key owned by Labs in keyOwners on zero match while leaving non-Labs owners untouched", () => {
    const models = [
      {
        slug: EP2,
        name: "other-model@r3 (Labs)",
        aliases: ["default", "other-model@r3", "other-model@r3@labs", "ep_2222222222222222"],
      },
    ];

    // v0.4.8 persisted a bare `<alias>@r<rev>` key on auto-discovered Labs selections; cached Labs ownership clears it on zero match.
    expect(
      reconcileLegacyLabsModelSelection("cad-qwen-4b@r7", models, {
        keyOwners: { "cad-qwen-4b@r7": { serverKind: "labs" } },
      }),
    ).toEqual({
      kind: "cleared",
      reason: "zero_match",
      previousModel: "cad-qwen-4b@r7",
    });
    expect(
      reconcileLegacyLabsModelSelection("cad-qwen-4b@r7", models, {
        isLabsInstance: false,
        keyOwners: { "cad-qwen-4b@r7": { serverKind: "labs" } },
      }),
    ).toEqual({
      kind: "cleared",
      reason: "zero_match",
      previousModel: "cad-qwen-4b@r7",
    });

    // The same bare key owned by a non-Labs server or with no keyOwners stays untouched.
    expect(
      reconcileLegacyLabsModelSelection("cad-qwen-4b@r7", models, {
        keyOwners: { "cad-qwen-4b@r7": { serverKind: "ollama" } },
      }),
    ).toEqual({
      kind: "unchanged",
      model: "cad-qwen-4b@r7",
    });
    expect(reconcileLegacyLabsModelSelection("cad-qwen-4b@r7", models)).toEqual({
      kind: "unchanged",
      model: "cad-qwen-4b@r7",
    });
  });

  it("clears when a confirmed Labs key is ambiguous across multiple Labs endpoints", () => {
    // LocalModelDiscovery withholds colliding aliases when two endpoints share a model name.
    const collidingModels = [
      {
        slug: EP1,
        name: "cad-qwen-4b@r7 (Labs)",
        aliases: ["default", "ep_1111111111111111@r7", "ep_1111111111111111"],
      },
      {
        slug: EP2,
        name: "cad-qwen-4b@r7 (Labs)",
        aliases: ["ep_2222222222222222@r7", "ep_2222222222222222"],
      },
    ];

    expect(reconcileLegacyLabsModelSelection("cad-qwen-4b@r7@labs", collidingModels)).toEqual({
      kind: "cleared",
      reason: "ambiguous",
      previousModel: "cad-qwen-4b@r7@labs",
    });
    for (const ambiguous of ["cad-qwen-4b@r7", "cad-qwen-4b"]) {
      expect(
        reconcileLegacyLabsModelSelection(ambiguous, collidingModels, { isLabsInstance: true }),
      ).toEqual({
        kind: "cleared",
        reason: "ambiguous",
        previousModel: ambiguous,
      });
    }

    // Even if aliases were explicitly duplicated on two models, multi-match clears on confirmed Labs.
    const duplicateAliasModels = [
      { slug: EP1, name: "model-a (Labs)", aliases: ["shared-alias"] },
      { slug: EP2, name: "model-b (Labs)", aliases: ["shared-alias"] },
    ];
    expect(
      reconcileLegacyLabsModelSelection("shared-alias", duplicateAliasModels, {
        isLabsInstance: true,
      }),
    ).toEqual({
      kind: "cleared",
      reason: "ambiguous",
      previousModel: "shared-alias",
    });
  });

  it("leaves non-Labs generic local models and default sentinel untouched", () => {
    const models = [
      { slug: "qwen3:4b", name: "qwen3:4b (Ollama)", aliases: ["default"] },
      { slug: EP1, name: "cad-qwen-4b@r7 (Labs)", aliases: ["cad-qwen-4b@r7"] },
    ];

    expect(reconcileLegacyLabsModelSelection("default", models)).toEqual({
      kind: "unchanged",
      model: "default",
    });
    expect(reconcileLegacyLabsModelSelection("qwen3:4b", models)).toEqual({
      kind: "unchanged",
      model: "qwen3:4b",
    });
    for (const custom of ["my-custom-gguf", "constructor"]) {
      expect(reconcileLegacyLabsModelSelection(custom, models, { keyOwners: {} })).toEqual({
        kind: "unchanged",
        model: custom,
      });
    }
  });

  it("sanitizes Labs display names without leaking raw key strings or error text", () => {
    expect(sanitizeLabsDisplayName("cad-qwen-4b@r7 (Labs)")).toBe("cad-qwen-4b");
    expect(sanitizeLabsDisplayName("cad-qwen-4b@r7@labs")).toBe("cad-qwen-4b");
    expect(sanitizeLabsDisplayName(EP1)).toBe(DEFAULT_LABS_MODEL_DISPLAY_NAME);
    expect(sanitizeLabsDisplayName("ep_1111111111111111@r7")).toBe(DEFAULT_LABS_MODEL_DISPLAY_NAME);
    expect(sanitizeLabsDisplayName("ep_1111111111111111")).toBe(DEFAULT_LABS_MODEL_DISPLAY_NAME);
    expect(sanitizeLabsDisplayName("Error: ECONNREFUSED http://127.0.0.1:18765")).toBe(
      DEFAULT_LABS_MODEL_DISPLAY_NAME,
    );
    expect(sanitizeLabsDisplayName("invalid descriptor")).toBe(DEFAULT_LABS_MODEL_DISPLAY_NAME);
    expect(sanitizeLabsDisplayName("Model labs:ep_1111111111111111@r7")).toBe(
      DEFAULT_LABS_MODEL_DISPLAY_NAME,
    );
    expect(sanitizeLabsDisplayName("My Fine-Tuned Model")).toBe("My Fine-Tuned Model");

    expect(sanitizeLabsFailingEntryName("cad-qwen-4b")).toBe("cad-qwen-4b");
    expect(sanitizeLabsFailingEntryName("cad-qwen-4b@r7")).toBe("cad-qwen-4b");
    expect(sanitizeLabsFailingEntryName("Model labs:ep_1111111111111111@r7")).toBe(
      DEFAULT_LABS_MODEL_DISPLAY_NAME,
    );
    expect(sanitizeLabsFailingEntryName("My Arbitrary Label")).toBe(
      DEFAULT_LABS_MODEL_DISPLAY_NAME,
    );
    expect(sanitizeLabsFailingEntryName("cad-qwen-4b", "Translated Default")).toBe("cad-qwen-4b");
    expect(sanitizeLabsFailingEntryName(EP1, "Translated Default")).toBe("Translated Default");

    expect(isCanonicalLabsModelSlug(EP1)).toBe(true);
    expect(isCanonicalLabsModelSlug("cad-qwen-4b@r7")).toBe(false);
    expect(isLabsModelKey("cad-qwen-4b@r7")).toBe(true);
    expect(isRawLabsOrLegacyKey("ep_1111111111111111")).toBe(true);
    expect(isRawLabsOrLegacyKey("Model labs:ep_1111111111111111@r7")).toBe(true);
    expect(isRawLabsOrLegacyKey("qwen3:4b")).toBe(false);

    // Local model row sanitizer preserves clean tags while redacting key-less raw errors and raw keys.
    expect(sanitizeLocalModelDisplayName("cad-qwen-4b (Labs · #1)", "Local model")).toBe(
      "cad-qwen-4b (Labs · #1)",
    );
    expect(sanitizeLocalModelDisplayName("qwen3:4b (Ollama)", "Local model")).toBe(
      "qwen3:4b (Ollama)",
    );
    expect(
      sanitizeLocalModelDisplayName("Error: ECONNREFUSED 127.0.0.1:47600", "Local model"),
    ).toBe("Local model");
    expect(sanitizeLocalModelDisplayName("Failed to fetch models", "Local model")).toBe(
      "Local model",
    );
    expect(sanitizeLocalModelDisplayName(EP1, "Nabla Labs model")).toBe("Nabla Labs model");
    expect(isRawErrorLikeModelText("Error: ECONNREFUSED 127.0.0.1:47600")).toBe(true);
    expect(isRawErrorLikeModelText("qwen3:4b")).toBe(false);
    expect(isRawErrorLikeModelText("TypeError: fetch failed")).toBe(true);

    // A name that only contains an error word, or is long, is still a model's name.
    const longId =
      "lmstudio-community/DeepSeek-R1-Distill-Qwen-32B-GGUF/DeepSeek-R1-Distill-Qwen-32B-Q4_K_M.gguf";
    for (const name of ["Error Correction Model", "error-detector:7b (Ollama)", longId]) {
      expect(sanitizeLocalModelDisplayName(name, "Local model")).toBe(name);
    }
    expect(sanitizeLabsDisplayName("error-correction@r3 (Labs)")).toBe("error-correction");
  });

  it("keeps plain/unconfirmed @r<rev> selections untouched instead of clearing or migrating them to Labs", () => {
    // Scenario 1: saved key `runner@r1` when only a namespaced Ollama model is visible -> keep untouched.
    const onlyNamespacedOllama = [
      { slug: "ollama:runner@r1", name: "runner@r1 (Ollama)", aliases: [] },
      { slug: EP2, name: "other-model (Labs)", aliases: ["other-model@r7", "other-model@r7@labs"] },
    ];
    expect(reconcileLegacyLabsModelSelection("runner@r1", onlyNamespacedOllama)).toEqual({
      kind: "unchanged",
      model: "runner@r1",
    });

    // Scenario 2: Ollama is down and Labs publishes the same name, but the server lists the bare key nowhere.
    const labsRunner = {
      slug: "labs:ep_1111111111111111@r1",
      name: "runner (Labs)",
      aliases: ["default", "runner@r1@labs", "ep_1111111111111111@r1"],
    };
    expect(reconcileLegacyLabsModelSelection("runner@r1", [labsRunner])).toEqual({
      kind: "unchanged",
      model: "runner@r1",
    });

    // A key the server lists on one Labs model migrates on any instance.
    const listedRunner = { ...labsRunner, aliases: [...labsRunner.aliases, "runner@r1"] };
    for (const listed of ["runner@r1", "runner@r1@labs"]) {
      expect(reconcileLegacyLabsModelSelection(listed, [listedRunner])).toEqual({
        kind: "migrated",
        model: "labs:ep_1111111111111111@r1",
        previousModel: listed,
      });
    }
  });

  it("never silently swaps a confirmed Labs-origin key onto a generic non-Labs server exposing the same slug", () => {
    const collidingAutoModels = [
      { slug: "cad-qwen-4b@r7", name: "cad-qwen-4b@r7 (Ollama)", aliases: [] },
      {
        slug: EP1,
        name: "cad-qwen-4b (Labs)",
        aliases: ["cad-qwen-4b@r7@labs", "ep_1111111111111111@r7", "ep_1111111111111111"],
      },
    ];

    // On a confirmed Labs instance, bare `<alias>@r<rev>` conflicting with a generic server clears rather than swapping.
    expect(
      reconcileLegacyLabsModelSelection("cad-qwen-4b@r7", collidingAutoModels, {
        isLabsInstance: true,
      }),
    ).toEqual({
      kind: "cleared",
      reason: "ambiguous",
      previousModel: "cad-qwen-4b@r7",
    });

    // Explicit `@labs` origin resolves uniquely to Labs despite Ollama sharing the model name.
    expect(reconcileLegacyLabsModelSelection("cad-qwen-4b@r7@labs", collidingAutoModels)).toEqual({
      kind: "migrated",
      model: EP1,
      previousModel: "cad-qwen-4b@r7@labs",
    });

    // Disambiguated Ollama slug remains unchanged once explicitly selected by the user.
    const disambiguatedAutoModels = [
      { slug: "ollama:cad-qwen-4b@r7", name: "cad-qwen-4b@r7 (Ollama)", aliases: [] },
      {
        slug: EP1,
        name: "cad-qwen-4b (Labs)",
        aliases: ["cad-qwen-4b@r7@labs", "ep_1111111111111111@r7", "ep_1111111111111111"],
      },
    ];
    expect(
      reconcileLegacyLabsModelSelection("ollama:cad-qwen-4b@r7", disambiguatedAutoModels),
    ).toEqual({
      kind: "unchanged",
      model: "ollama:cad-qwen-4b@r7",
    });

    // Duplicate Labs endpoints with user-facing display names classify confirmed Labs keys as ambiguous.
    const duplicateUserFacingLabs = [
      {
        slug: EP1,
        name: "cad-qwen-4b (Labs · #1)",
        aliases: ["default", "ep_1111111111111111@r7", "ep_1111111111111111"],
      },
      {
        slug: EP2,
        name: "cad-qwen-4b (Labs · #2)",
        aliases: ["ep_2222222222222222@r7", "ep_2222222222222222"],
      },
    ];
    expect(
      reconcileLegacyLabsModelSelection("cad-qwen-4b@r7", duplicateUserFacingLabs, {
        isLabsInstance: true,
      }),
    ).toEqual({
      kind: "cleared",
      reason: "ambiguous",
      previousModel: "cad-qwen-4b@r7",
    });
    expect(
      reconcileLegacyLabsModelSelection("cad-qwen-4b@r7@labs", duplicateUserFacingLabs),
    ).toEqual({
      kind: "cleared",
      reason: "ambiguous",
      previousModel: "cad-qwen-4b@r7@labs",
    });
  });

  it("builds fixed Labs publish URLs strictly from verified loopback origins", () => {
    expect(buildLabsPublishUrl("http://127.0.0.1:47600")).toBe("http://127.0.0.1:47600/publish");
    expect(buildLabsPublishUrl("http://127.0.0.1:47600/labs/v1?foo=bar#baz")).toBe(
      "http://127.0.0.1:47600/publish",
    );
    expect(buildLabsPublishUrl("https://remote.example")).toBeUndefined();
    expect(buildLabsPublishUrl("http://user:pass@127.0.0.1:47600")).toBeUndefined();
  });

  it("recovers a saved Labs entry only through its own endpoint", () => {
    const live = [
      {
        slug: "labs:ep_1111111111111111@r8",
        name: "cad-qwen-4b@r8 (Labs)",
        aliases: ["cad-qwen-4b@r8", "cad-qwen-4b@r8@labs", "ep_1111111111111111@r8"],
      },
    ];

    for (const recovered of [EP1, "ep_1111111111111111"]) {
      expect(findRecoveredLiveLabsModel({ slug: recovered }, live)).toBe(live[0]);
    }
    for (const missing of [
      "labs:ep_9999999999999999@r1",
      "cad-qwen-4b@r8",
      "cad-qwen-4b@r8@labs",
      "cad-qwen-4b@r7",
    ]) {
      expect(findRecoveredLiveLabsModel({ slug: missing }, live)).toBeNull();
    }
  });

  it("names a model that no provider lists by its id, but never by a raw Labs key", () => {
    expect(unlistedModelName("qwen3:8b")).toBe("qwen3:8b");
    expect(unlistedModelName("cad-qwen-4b@r7")).toBe("cad-qwen-4b");
    for (const key of ["ep_1111111111111111", EP1]) {
      expect(unlistedModelName(key), key).toBe("Nabla Labs model");
    }
  });

  it("lets an agent run any revision of its own Labs endpoint, and no other model", () => {
    expect(isAllowedAgentModel([], "claude-opus-5-5")).toBe(true);
    expect(isAllowedAgentModel(["qwen3:8b"], "qwen3:8b")).toBe(true);
    expect(isAllowedAgentModel(["qwen3:8b"], "qwen3")).toBe(false);
    for (const key of ["ep_1111111111111111", EP1, "labs:ep_1111111111111111@r8"]) {
      expect(isAllowedAgentModel(["ep_1111111111111111"], key), key).toBe(true);
    }
    // A name can move to another endpoint, so only the endpoint's own id counts.
    for (const key of [EP2, "cad-qwen-4b@r7", "qwen3:8b"]) {
      expect(isAllowedAgentModel(["ep_1111111111111111"], key), key).toBe(false);
    }
  });
});

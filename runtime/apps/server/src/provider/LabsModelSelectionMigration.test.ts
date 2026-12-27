import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import {
  DEFAULT_SERVER_SETTINGS,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
  ServerSettings,
} from "@nabla-engine/contracts";
import { createModelSelection } from "@nabla-engine/shared/model";
import { assert, describe, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Schema from "effect/Schema";

import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as ServerConfig from "../config.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ManagedPolicy from "../policy/ManagedPolicy.ts";
import * as ServerSettingsModule from "../serverSettings.ts";
import {
  reconcileOnce,
  reconcileServerSettingsLabsSelections,
} from "./LabsModelSelectionMigration.ts";
import { hydrateCachedProvider } from "./providerStatusCache.ts";

const LOCAL_DRIVER = ProviderDriverKind.make("localModel");
const LOCAL_INSTANCE = ProviderInstanceId.make("localModel");
const PROJECT_ID = ProjectId.make("project-1");
const EP1 = "labs:ep_1111111111111111@r7";
const EP2 = "labs:ep_2222222222222222@r7";

const decodeSettingsJson = Schema.decodeUnknownEffect(Schema.fromJsonString(ServerSettings));

const layerTestSettings = () =>
  ServerSettingsModule.layer.pipe(
    Layer.provide(ServerSecretStore.layer),
    Layer.provide(ManagedPolicy.layerTest()),
    Layer.provideMerge(Layer.fresh(SqlitePersistence.layerMemory)),
    Layer.provideMerge(
      Layer.fresh(
        ServerConfig.layerTest(process.cwd(), {
          prefix: "nabla-labs-selection-migration-test-",
        }),
      ),
    ),
    Layer.provideMerge(NodeServices.layer),
    Layer.provideMerge(NodeCrypto.layer),
  );

function makeLocalProvider(
  models: ServerProvider["models"],
  overrides: Partial<ServerProvider> = {},
): ServerProvider {
  return {
    instanceId: LOCAL_INSTANCE,
    driver: LOCAL_DRIVER,
    enabled: true,
    installed: true,
    version: null,
    status: "ready",
    auth: { status: "authenticated", label: "Nabla Labs" },
    checkedAt: "2026-01-01T00:00:00.000Z",
    message: "Nabla Labs · 1 agent model",
    models,
    labsCatalogVerified: true,
    slashCommands: [],
    skills: [],
    ...overrides,
  };
}

describe("LabsModelSelectionMigration", () => {
  it.effect(
    "migrates a unique-match legacy selection key, persists it to disk, and is idempotent",
    () =>
      Effect.gen(function* () {
        const settingsService = yield* ServerSettingsModule.ServerSettingsService;
        const config = yield* ServerConfig.ServerConfig;
        const fs = yield* FileSystem.FileSystem;

        yield* settingsService.updateSettings({
          providerInstances: {
            [LOCAL_INSTANCE]: {
              driver: LOCAL_DRIVER,
              enabled: true,
              config: { serverKind: "labs" },
            },
          },
          defaultModelSelection: createModelSelection(LOCAL_INSTANCE, "cad-qwen-4b@r7@labs"),
          fallbackModelSelection: createModelSelection(LOCAL_INSTANCE, "ep_1111111111111111"),
          textGenerationModelSelection: createModelSelection(LOCAL_INSTANCE, "cad-qwen-4b@r7"),
          projectSettingsOverrides: {
            [PROJECT_ID]: {
              defaultModelSelection: createModelSelection(LOCAL_INSTANCE, "ep_1111111111111111@r7"),
            },
          },
          favorites: [{ provider: LOCAL_INSTANCE, model: "cad-qwen-4b@r7@labs" }],
          providerModelPreferences: {
            [LOCAL_INSTANCE]: {
              hiddenModels: ["cad-qwen-4b@r7"],
              modelOrder: ["cad-qwen-4b@r7@labs"],
            },
          },
        });

        const providers = [
          makeLocalProvider([
            {
              slug: EP1,
              name: "cad-qwen-4b@r7 (Labs)",
              isCustom: false,
              isDefault: true,
              aliases: [
                "default",
                "cad-qwen-4b@r7",
                "cad-qwen-4b@r7@labs",
                "ep_1111111111111111@r7",
                "ep_1111111111111111",
              ],
              capabilities: {},
            },
          ]),
        ];

        const firstChanged = yield* reconcileOnce(providers);
        assert.isTrue(firstChanged);

        const persistedRaw = yield* fs.readFileString(config.settingsPath);
        const persisted = yield* decodeSettingsJson(persistedRaw);
        assert.strictEqual(persisted.defaultModelSelection?.model, EP1);
        assert.strictEqual(persisted.fallbackModelSelection?.model, EP1);
        assert.strictEqual(persisted.textGenerationModelSelection.model, EP1);
        assert.strictEqual(
          persisted.projectSettingsOverrides[PROJECT_ID]?.defaultModelSelection?.model,
          EP1,
        );
        assert.deepStrictEqual(persisted.favorites, [{ provider: LOCAL_INSTANCE, model: EP1 }]);
        assert.deepStrictEqual(persisted.providerModelPreferences?.[LOCAL_INSTANCE], {
          hiddenModels: [EP1],
          modelOrder: [EP1],
        });
        assert.deepStrictEqual(persisted.labsModelReselectionInstances, []);

        // Second run is a strict no-op (idempotent).
        const secondChanged = yield* reconcileOnce(providers);
        assert.isFalse(secondChanged);
      }).pipe(Effect.provide(layerTestSettings())),
  );

  it.effect(
    "clears a zero-match legacy selection key, persists null, and marks the instance for re-selection",
    () =>
      Effect.gen(function* () {
        const settingsService = yield* ServerSettingsModule.ServerSettingsService;
        const config = yield* ServerConfig.ServerConfig;
        const fs = yield* FileSystem.FileSystem;

        yield* settingsService.updateSettings({
          providerInstances: {
            [LOCAL_INSTANCE]: {
              driver: LOCAL_DRIVER,
              enabled: true,
              config: { serverKind: "labs" },
            },
          },
          defaultModelSelection: createModelSelection(LOCAL_INSTANCE, "gone-model@r7@labs"),
          fallbackModelSelection: createModelSelection(LOCAL_INSTANCE, "ep_1111111111111111@r7"),
          textGenerationModelSelection: createModelSelection(LOCAL_INSTANCE, EP1),
          projectSettingsOverrides: {
            [PROJECT_ID]: {
              defaultModelSelection: createModelSelection(LOCAL_INSTANCE, "gone-model@r7"),
            },
          },
          favorites: [{ provider: LOCAL_INSTANCE, model: "gone-model@r7@labs" }],
        });

        const providers = [
          makeLocalProvider([
            {
              slug: EP2,
              name: "other-model@r2 (Labs)",
              isCustom: false,
              isDefault: true,
              aliases: ["default", "other-model@r2", "other-model@r2@labs"],
              capabilities: {},
            },
          ]),
        ];

        const changed = yield* reconcileOnce(providers);
        assert.isTrue(changed);

        const persistedRaw = yield* fs.readFileString(config.settingsPath);
        const persisted = yield* decodeSettingsJson(persistedRaw);
        assert.isNull(persisted.defaultModelSelection);
        assert.isNull(persisted.fallbackModelSelection);
        assert.deepStrictEqual(
          persisted.textGenerationModelSelection,
          DEFAULT_SERVER_SETTINGS.textGenerationModelSelection,
        );
        assert.isNull(persisted.projectSettingsOverrides[PROJECT_ID]?.defaultModelSelection);
        assert.deepStrictEqual(persisted.favorites, [
          { provider: LOCAL_INSTANCE, model: "gone-model@r7@labs" },
        ]);
        assert.deepStrictEqual(persisted.labsModelReselectionInstances, [LOCAL_INSTANCE]);

        // Idempotent after clearing.
        assert.isFalse(yield* reconcileOnce(providers));
      }).pipe(Effect.provide(layerTestSettings())),
  );

  it.effect(
    "clears an ambiguous multi-match legacy selection key and persists the cleared state",
    () =>
      Effect.gen(function* () {
        const settingsService = yield* ServerSettingsModule.ServerSettingsService;
        const config = yield* ServerConfig.ServerConfig;
        const fs = yield* FileSystem.FileSystem;

        yield* settingsService.updateSettings({
          providerInstances: {
            [LOCAL_INSTANCE]: { driver: LOCAL_DRIVER, enabled: true, config: {} },
          },
          defaultModelSelection: createModelSelection(LOCAL_INSTANCE, "cad-qwen-4b@r7@labs"),
        });

        // Two Labs endpoints share the same model name, so discovery withholds legacy aliases.
        const providers = [
          makeLocalProvider([
            {
              slug: EP1,
              name: "cad-qwen-4b@r7 (Labs)",
              isCustom: false,
              isDefault: true,
              aliases: ["default", "ep_1111111111111111@r7", "ep_1111111111111111"],
              capabilities: {},
            },
            {
              slug: EP2,
              name: "cad-qwen-4b@r7 (Labs)",
              isCustom: false,
              aliases: ["ep_2222222222222222@r7", "ep_2222222222222222"],
              capabilities: {},
            },
          ]),
        ];

        const changed = yield* reconcileOnce(providers);
        assert.isTrue(changed);

        const persistedRaw = yield* fs.readFileString(config.settingsPath);
        const persisted = yield* decodeSettingsJson(persistedRaw);
        assert.isNull(persisted.defaultModelSelection);
        assert.deepStrictEqual(persisted.labsModelReselectionInstances, [LOCAL_INSTANCE]);

        // Choosing a new default model clears labsModelReselectionInstances automatically.
        yield* settingsService.updateSettings({
          defaultModelSelection: createModelSelection(LOCAL_INSTANCE, EP2),
        });
        const afterChoice = yield* settingsService.getSettings;
        assert.strictEqual(afterChoice.defaultModelSelection?.model, EP2);
        assert.deepStrictEqual(afterChoice.labsModelReselectionInstances, []);
      }).pipe(Effect.provide(layerTestSettings())),
  );

  it("keeps what was saved for an endpoint that needs reconnecting and moves it to the new revision", () => {
    const saved = (model: string) => ({
      ...DEFAULT_SERVER_SETTINGS,
      providerInstances: {
        [LOCAL_INSTANCE]: { driver: LOCAL_DRIVER, enabled: true, config: { serverKind: "labs" } },
      },
      defaultModelSelection: createModelSelection(LOCAL_INSTANCE, model),
      favorites: [{ provider: LOCAL_INSTANCE, model }],
      providerModelPreferences: {
        [LOCAL_INSTANCE]: { hiddenModels: [model], modelOrder: [model] },
      },
    });
    const stopped = makeLocalProvider([], {
      reconnectNeededModels: [
        {
          id: "labs-reconnect:ep_1111111111111111",
          name: "cad-qwen-4b",
          savedSlugs: ["cad-qwen-4b@r7"],
        },
      ],
    });
    assert.isNull(reconcileServerSettingsLabsSelections(saved(EP1), [stopped]));
    assert.isNull(reconcileServerSettingsLabsSelections(saved("cad-qwen-4b@r7"), [stopped]));
    // A descriptor that names no endpoint may be the saved one's.
    const unidentified = makeLocalProvider([], {
      reconnectNeededModels: [
        { id: "labs-reconnect:http://127.0.0.1:47600:0", name: "Nabla Labs model" },
      ],
    });
    assert.isNull(reconcileServerSettingsLabsSelections(saved(EP1), [unidentified]));

    const republished = "labs:ep_1111111111111111@r8";
    const { defaultModelSelection, favorites, providerModelPreferences } = saved(republished);
    const moved = { defaultModelSelection, favorites, providerModelPreferences };
    const live = makeLocalProvider([
      { slug: republished, name: "cad-qwen-4b (Labs)", isCustom: false, capabilities: {} },
    ]);
    assert.deepStrictEqual(reconcileServerSettingsLabsSelections(saved(EP1), [live]), moved);
    // Only a pick ends a pending re-choose prompt, not this move.
    const pending = { labsModelReselectionInstances: [LOCAL_INSTANCE] };
    assert.deepStrictEqual(
      reconcileServerSettingsLabsSelections({ ...saved(EP1), ...pending }, [live]),
      { ...moved, ...pending },
    );
  });

  it("asks again for a key that no local server is known to own and keeps its preferences", () => {
    const saved: ServerSettings = {
      ...DEFAULT_SERVER_SETTINGS,
      defaultModelSelection: createModelSelection(LOCAL_INSTANCE, "qwen2.5"),
      fallbackModelSelection: createModelSelection(LOCAL_INSTANCE, "llama3"),
      favorites: [{ provider: LOCAL_INSTANCE, model: "qwen2.5" }],
      providerModelPreferences: {
        [LOCAL_INSTANCE]: { hiddenModels: ["qwen2.5"], modelOrder: ["qwen2.5"] },
      },
    };
    const ollama = makeLocalProvider(
      [{ slug: "qwen2.5@ollama", name: "qwen2.5 (Ollama)", isCustom: false, capabilities: {} }],
      {
        labsCatalogVerified: false,
        localKeyOwners: { "qwen2.5": {}, llama3: { serverKind: "lmstudio" } },
      },
    );
    assert.deepStrictEqual(reconcileServerSettingsLabsSelections(saved, [ollama]), {
      defaultModelSelection: null,
      labsModelReselectionInstances: [LOCAL_INSTANCE],
    });
    const onlyFallback = {
      ...saved,
      defaultModelSelection: null,
      fallbackModelSelection: saved.defaultModelSelection,
    };
    assert.deepStrictEqual(reconcileServerSettingsLabsSelections(onlyFallback, [ollama]), {
      fallbackModelSelection: null,
      labsModelReselectionInstances: [LOCAL_INSTANCE],
    });
  });

  it("never asks again for the model of one of Nabla's agents", () => {
    const agent = ProviderInstanceId.make("nabla-desk_helper");
    const bound = makeLocalProvider(
      [{ slug: EP1, name: "Desk helper (Labs)", isCustom: false, capabilities: {} }],
      { instanceId: agent },
    );
    const settings: ServerSettings = {
      ...DEFAULT_SERVER_SETTINGS,
      defaultModelSelection: createModelSelection(agent, EP2),
    };
    assert.isNull(reconcileServerSettingsLabsSelections(settings, [bound]));
  });

  it("defers reconciliation while local servers are still scanning or unreachable", () => {
    const settings: ServerSettings = {
      ...DEFAULT_SERVER_SETTINGS,
      defaultModelSelection: createModelSelection(LOCAL_INSTANCE, "cad-qwen-4b@r7@labs"),
    };

    const scanning = makeLocalProvider([], {
      status: "warning",
      labsCatalogVerified: false,
      message: "Scanning local model servers on 127.0.0.1…",
    });
    const unreachable = makeLocalProvider([], {
      status: "warning",
      labsCatalogVerified: false,
      message:
        "No local model server responded on 127.0.0.1. Start Ollama, LM Studio, llama.cpp, vLLM, or Nabla Labs.",
    });
    const errored = makeLocalProvider([], {
      status: "error",
      labsCatalogVerified: false,
      message: "Local Models only connects to loopback URLs.",
    });

    assert.isNull(reconcileServerSettingsLabsSelections(settings, [scanning]));
    assert.isNull(reconcileServerSettingsLabsSelections(settings, [unreachable]));
    assert.isNull(reconcileServerSettingsLabsSelections(settings, [errored]));
  });

  it("never clears valid Labs selections on ready Ollama-only auto snapshots or hydrated cache snapshots", () => {
    const settings: ServerSettings = {
      ...DEFAULT_SERVER_SETTINGS,
      defaultModelSelection: createModelSelection(LOCAL_INSTANCE, EP1),
      favorites: [{ provider: LOCAL_INSTANCE, model: "cad-qwen-4b@r7@labs" }],
    };

    // Local Models on `auto` with only Ollama up: status is "ready", but Labs fetch failed (`labsCatalogVerified` false).
    const ollamaOnlyReady = makeLocalProvider(
      [
        {
          slug: "qwen3:4b",
          name: "qwen3:4b (Ollama)",
          isCustom: false,
          isDefault: true,
          aliases: ["default"],
          capabilities: {},
        },
      ],
      {
        labsCatalogVerified: false,
        message: "Ollama · 1 agent model",
      },
    );
    assert.isNull(reconcileServerSettingsLabsSelections(settings, [ollamaOnlyReady]));

    // Cached snapshot hydrated from disk strips labsCatalogVerified and must not trigger migration/clearing.
    const hydratedFromCache = hydrateCachedProvider({
      cachedProvider: makeLocalProvider(
        [
          {
            slug: EP2,
            name: "other-model (Labs)",
            isCustom: false,
            isDefault: true,
            aliases: ["default"],
            capabilities: {},
          },
        ],
        { labsCatalogVerified: true },
      ),
      fallbackProvider: makeLocalProvider([], {
        status: "warning",
        labsCatalogVerified: false,
      }),
    });
    assert.strictEqual(hydratedFromCache.labsCatalogVerified, undefined);
    assert.isNull(reconcileServerSettingsLabsSelections(settings, [hydratedFromCache]));
  });

  it.effect(
    "reconciles inside the settings write lock so concurrent user edits are not overwritten",
    () =>
      Effect.gen(function* () {
        const settingsService = yield* ServerSettingsModule.ServerSettingsService;
        const claudeInstance = ProviderInstanceId.make("claudeAgent");

        yield* settingsService.updateSettings({
          providerInstances: {
            [LOCAL_INSTANCE]: { driver: LOCAL_DRIVER, enabled: true, config: {} },
          },
          defaultModelSelection: createModelSelection(LOCAL_INSTANCE, "gone-model@r7@labs"),
          fallbackModelSelection: createModelSelection(LOCAL_INSTANCE, "cad-qwen-4b@r7@labs"),
        });

        const providers = [
          makeLocalProvider([
            {
              slug: EP1,
              name: "cad-qwen-4b (Labs)",
              isCustom: false,
              isDefault: true,
              aliases: ["default", "cad-qwen-4b@r7", "cad-qwen-4b@r7@labs"],
              capabilities: {},
            },
          ]),
        ];

        // Run a user edit changing defaultModelSelection to Claude concurrently with reconcileOnce.
        yield* Effect.all(
          [
            settingsService.updateSettings({
              defaultModelSelection: createModelSelection(claudeInstance, "claude-sonnet-4-6"),
            }),
            reconcileOnce(providers),
          ],
          { concurrency: "unbounded" },
        );

        const finalSettings = yield* settingsService.getSettings;
        // The user's concurrent switch to Claude must survive, and the untouched Labs fallback still migrates.
        assert.strictEqual(finalSettings.defaultModelSelection?.instanceId, claudeInstance);
        assert.strictEqual(finalSettings.defaultModelSelection?.model, "claude-sonnet-4-6");
        assert.strictEqual(finalSettings.fallbackModelSelection?.model, EP1);
      }).pipe(Effect.provide(layerTestSettings())),
  );

  it("moves a bare key on an auto instance only to the Labs model that lists it", () => {
    const autoSettings: ServerSettings = {
      ...DEFAULT_SERVER_SETTINGS,
      providerInstances: {
        [LOCAL_INSTANCE]: { driver: LOCAL_DRIVER, enabled: true, config: { serverKind: "auto" } },
      },
      defaultModelSelection: createModelSelection(LOCAL_INSTANCE, "runner@r1"),
    };

    const labsRunner = (aliases: ReadonlyArray<string>) =>
      makeLocalProvider([
        {
          slug: "labs:ep_1111111111111111@r1",
          name: "runner (Labs)",
          isCustom: false,
          aliases: ["default", "runner@r1@labs", ...aliases],
          capabilities: {},
        },
      ]);
    assert.isNull(reconcileServerSettingsLabsSelections(autoSettings, [labsRunner([])]));
    assert.deepStrictEqual(
      reconcileServerSettingsLabsSelections(autoSettings, [labsRunner(["runner@r1"])]),
      {
        defaultModelSelection: createModelSelection(LOCAL_INSTANCE, "labs:ep_1111111111111111@r1"),
      },
    );

    const namespacedOllamaOnly = makeLocalProvider([
      {
        slug: "ollama:runner@r1",
        name: "runner@r1 (Ollama)",
        isCustom: false,
        capabilities: {},
      },
      {
        slug: EP2,
        name: "other-model (Labs)",
        isCustom: false,
        aliases: ["other-model@r7"],
        capabilities: {},
      },
    ]);
    assert.isNull(reconcileServerSettingsLabsSelections(autoSettings, [namespacedOllamaOnly]));
  });
});

import {
  LocalModelSettings,
  ProviderDriverKind,
  TextGenerationError,
  settingsSecretLiteral,
  type ProviderInstanceId,
  type ServerProvider,
  type ServerProviderModel,
  type ServerProviderReconnectNeededModel,
} from "@nabla-engine/contracts";
import {
  buildLabsPublishUrl,
  extractLabsEndpointId,
  findRecoveredLiveLabsModel,
  isAllowedAgentModel,
  isLabsModelKey,
  isLabsServerConfig,
  isReservedLabsModelKey,
  readCustomModelEntries,
  sanitizeLabsFailingEntryName,
} from "@nabla-engine/shared/model";
import * as ProviderHost from "@nabla-engine/provider-core/server/ProviderHost";
import { McpProviderSessions } from "@nabla-engine/provider-core/server/McpProviderSessions";
import {
  defaultProviderContinuationIdentity,
  type ProviderDriver,
  type ProviderInstance,
} from "@nabla-engine/provider-core/server/driver";
import { withInstanceIdentity } from "@nabla-engine/provider-core/server/instanceIdentity";
import { makeManualOnlyProviderMaintenanceCapabilities } from "@nabla-engine/provider-core/server/maintenanceResolver";
import { makeManagedServerProvider } from "@nabla-engine/provider-core/server/managedProvider";
import {
  buildServerProvider,
  providerModelsFromSettings,
} from "@nabla-engine/provider-core/server/snapshotProbe";
import * as TextGenerationOperations from "@nabla-engine/provider-core/server/textGenerationOperations";
import * as Clock from "effect/Clock";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import type * as FileSystem from "effect/FileSystem";
import { FetchHttpClient, HttpClient, HttpClientRequest } from "effect/http";
import * as Option from "effect/Option";
import type * as Path from "effect/Path";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";

import { NablaAgentOverlayResolver } from "../../nabla/NablaAgentOverlayResolver.ts";
import { ProviderDriverError } from "../Errors.ts";
import { readProviderStatusCache, resolveProviderStatusCachePath } from "../providerStatusCache.ts";
import { type LocalModelAdapterOptions, makeLocalModelAdapterV2 } from "./LocalModelAdapterV2.ts";
import {
  apiKeyForEndpoint,
  discoverLocalChatModels,
  isLoopbackUrl,
  type LocalModelEndpointInfo,
  loopbackFetchInit,
  readSavedKeyOwners,
  resolveLocalModelEndpoint,
  savedLabsEndpointOf,
} from "./LocalModelDiscovery.ts";

const DRIVER = ProviderDriverKind.make("localModel");
/** Labs gives a restarted model a new address, so a turn on one starts from a list this fresh. */
const LABS_LIST_FRESH_MS = 5_000;
/** How soon an agent whose model someone just started is ready again. */
const STOPPED_MODEL_RECHECK = "10 seconds";
/** The servers known to take an effort of `none`; another may refuse the whole request for it. */
const TAKES_NO_THINKING: ReadonlySet<string> = new Set(["labs", "ollama"]);
const decodeSettings = Schema.decodeSync(LocalModelSettings);
const LocalChatCompletionSchema = Schema.Struct({
  choices: Schema.Array(
    Schema.Struct({
      message: Schema.Struct({
        content: Schema.optional(Schema.NullOr(Schema.String)),
      }),
    }),
  ),
});
const decodeLocalChatCompletion = Schema.decodeUnknownEffect(LocalChatCompletionSchema);

/**
 * How each instance finds a model now. A chat outlives the instance that opened it: another model
 * for an agent, or another server address, builds the instance again, and the next turn asks that one.
 */
const latestResolvers = new Map<ProviderInstanceId, LocalModelAdapterOptions["resolveEndpoint"]>();

/** The endpoint a key names now. Ollama's `name` is its `name:latest`. */
const findEndpoint = (
  endpoints: ReadonlyMap<string, LocalModelEndpointInfo>,
  key: string,
): LocalModelEndpointInfo | undefined =>
  resolveLocalModelEndpoint(endpoints, key).endpoint ?? endpoints.get(`${key}:latest`);

export type LocalModelDriverEnv =
  | FileSystem.FileSystem
  | HttpClient.HttpClient
  | Path.Path
  | ProviderHost.ProviderHost;

export const LocalModelDriver: ProviderDriver<LocalModelSettings, LocalModelDriverEnv> = {
  driverKind: DRIVER,
  metadata: { displayName: "Local Models", supportsMultipleInstances: true },
  configSchema: LocalModelSettings,
  defaultConfig: () => decodeSettings({}),
  create: Effect.fn("LocalModelDriver.create")(function* ({
    instanceId,
    displayName,
    accentColor,
    enabled,
    config,
  }) {
    const httpClient = yield* HttpClient.HttpClient;
    const host = yield* ProviderHost.ProviderHost;
    const settings: LocalModelSettings = { ...config, enabled };
    const apiKey = settingsSecretLiteral(settings.apiKey);
    const continuationIdentity = defaultProviderContinuationIdentity({
      driverKind: DRIVER,
      instanceId,
    });
    const stampIdentity = withInstanceIdentity({
      instanceId,
      driverKind: DRIVER,
      displayName,
      accentColor,
      continuationGroupKey: continuationIdentity.continuationKey,
    });
    const endpointsRef = yield* Ref.make<ReadonlyMap<string, LocalModelEndpointInfo>>(new Map());
    const listedAtRef = yield* Ref.make(0);
    const savedSnapshot = yield* readProviderStatusCache(
      yield* resolveProviderStatusCachePath({
        cacheDir: host.paths.providerStatusCacheDir,
        instanceId,
      }),
    );
    const lastSnapshot =
      savedSnapshot?.instanceId === instanceId && savedSnapshot.driver === DRIVER
        ? savedSnapshot
        : undefined;
    const keyOwners = new Map(lastSnapshot ? readSavedKeyOwners(lastSnapshot) : []);
    if (settings.serverKind !== "auto" || settings.baseUrl.trim()) {
      // An instance that reads one server has no other one a key could be from.
      for (const [key, { serverKind }] of keyOwners) if (!serverKind) keyOwners.delete(key);
    }
    const withKeyOwners = (snapshot: ServerProvider): ServerProvider => ({
      ...snapshot,
      localKeyOwners: Object.fromEntries(keyOwners),
    });

    /** A Nabla agent's one model, by the name Nabla binds it with. */
    const asBound = (model: Omit<ServerProviderModel, "slug">): ServerProviderModel => ({
      ...model,
      slug: settings.boundModel,
      isDefault: true,
    });
    // As last seen: listed also while it isn't running, so a chat with the agent stays on it.
    const boundModelRef = yield* Ref.make(
      asBound(
        lastSnapshot?.models.find((model) => model.slug === settings.boundModel) ?? {
          name: settings.boundModel,
          isCustom: false,
          capabilities: null,
        },
      ),
    );
    const boundModels = Ref.get(boundModelRef).pipe(
      Effect.map((model) => (settings.boundModel ? [model] : [])),
    );

    const buildInitialSnapshot = (current: LocalModelSettings): Effect.Effect<ServerProvider> =>
      Effect.all([DateTime.now, boundModels]).pipe(
        Effect.map(([now, models]) =>
          stampIdentity({
            ...buildServerProvider({
              driver: DRIVER,
              presentation: {
                displayName: "Local Models",
                showInteractionModeToggle: true,
                supportedRuntimeModes: ["approval-required", "auto-accept-edits", "full-access"],
              },
              enabled: current.enabled,
              checkedAt: DateTime.formatIso(now),
              models,
              probe: {
                installed: true,
                version: null,
                status: "warning",
                auth: { status: "authenticated", label: "Local loopback" },
                message: current.enabled
                  ? "Scanning local model servers on 127.0.0.1…"
                  : "Local Models is off. Turn it on in Agent Hub to chat with local models.",
              },
            }),
            supportsTextGeneration: true,
          }),
        ),
      );

    /** A Nabla agent's instance: the agent's one model, or why it cannot run now. */
    const boundSnapshot = (
      models: ReadonlyArray<ServerProviderModel>,
      running: boolean,
      discovered: { readonly labsCatalogVerified: boolean },
      checkedAt: string,
    ): ServerProvider =>
      stampIdentity({
        ...buildServerProvider({
          driver: DRIVER,
          presentation: {
            displayName: "Local Models",
            showInteractionModeToggle: true,
            supportedRuntimeModes: ["approval-required", "auto-accept-edits", "full-access"],
          },
          enabled: true,
          checkedAt,
          models,
          ...(discovered.labsCatalogVerified ? { labsCatalogVerified: true } : {}),
          probe: {
            installed: true,
            version: null,
            status: running ? "ready" : "error",
            auth: { status: "authenticated", label: "Local loopback" },
            ...(running ? {} : { message: "Its model isn't running." }),
          },
        }),
        supportsTextGeneration: false,
      });

    const checkProvider: Effect.Effect<ServerProvider> = Effect.gen(function* () {
      const checkedAt = DateTime.formatIso(yield* DateTime.now);
      if (!settings.enabled) {
        return stampIdentity({
          ...buildServerProvider({
            driver: DRIVER,
            presentation: {
              displayName: "Local Models",
              showInteractionModeToggle: true,
              supportedRuntimeModes: ["approval-required", "auto-accept-edits", "full-access"],
            },
            enabled: false,
            checkedAt,
            models: [],
            probe: {
              installed: true,
              version: null,
              status: "warning",
              auth: { status: "authenticated", label: "Local loopback" },
              message: "Local Models is off. Turn it on in Agent Hub to chat with local models.",
            },
          }),
          supportsTextGeneration: true,
        });
      }

      const savedCustomEntries = readCustomModelEntries(settings.customModels);
      const isLabsInstance = isLabsServerConfig(settings.serverKind, settings.baseUrl);
      const savedLabsSlugs = new Set(
        savedCustomEntries
          .map((entry) => entry.slug)
          .filter(
            (slug) =>
              isLabsInstance ||
              isReservedLabsModelKey(slug) ||
              (isLabsModelKey(slug) && keyOwners.get(slug.toLowerCase())?.serverKind === "labs"),
          ),
      );
      // A saved name follows only an endpoint an earlier check gave it; this one matches by name.
      const confirmedEndpointOf = new Map(
        [...savedLabsSlugs].map((slug) => [slug, savedLabsEndpointOf(keyOwners, slug)]),
      );
      const discovered = yield* Effect.promise(() =>
        discoverLocalChatModels({
          serverKind: settings.serverKind,
          baseUrl: settings.baseUrl,
          apiKey,
          keyOwners,
          savedLabsKeys: [...savedLabsSlugs].filter((slug) => !extractLabsEndpointId(slug)),
          onlyModel: settings.boundModel,
        }),
      );
      yield* Ref.set(endpointsRef, discovered.endpointsBySlug);
      yield* Ref.set(listedAtRef, yield* Clock.currentTimeMillis);
      for (const [key, owner] of discovered.keyOwners) keyOwners.set(key, owner);

      if (settings.boundModel) {
        const endpoint = findEndpoint(discovered.endpointsBySlug, settings.boundModel);
        const running = discovered.models.find((model) => model.slug === endpoint?.slug);
        if (running) yield* Ref.set(boundModelRef, asBound(running));
        return boundSnapshot(yield* boundModels, running !== undefined, discovered, checkedAt);
      }

      if (discovered.validationError) {
        return stampIdentity({
          ...buildServerProvider({
            driver: DRIVER,
            presentation: {
              displayName: "Local Models",
              showInteractionModeToggle: true,
              supportedRuntimeModes: ["approval-required", "auto-accept-edits", "full-access"],
            },
            enabled: true,
            checkedAt,
            models: [],
            probe: {
              installed: true,
              version: null,
              status: "error",
              auth: { status: "unknown" },
              message: discovered.validationError,
            },
          }),
          supportsTextGeneration: false,
        });
      }

      // Keep previously saved Labs entries stored in settings.customModels (never delete),
      // exclude entries failing validation from active models, and surface them for reconnect
      // until a valid descriptor is republished.
      const verifiedLabsReconnectUrl = buildLabsPublishUrl(
        discovered.reachableServers.find((server) => server.kind === "labs")?.baseUrl,
      );
      const activeCustomSlugs = new Set<string>();
      const reconnectById = new Map<
        string,
        {
          readonly id: string;
          readonly name: string;
          readonly savedSlugs: string[];
          readonly aliases?: ReadonlyArray<string> | undefined;
          readonly reconnectUrl: string | undefined;
        }
      >();
      for (const { id, name, aliases, reconnectUrl } of discovered.reconnectNeededLabs) {
        const label = sanitizeLabsFailingEntryName(name);
        reconnectById.set(id, { id, name: label, savedSlugs: [], aliases, reconnectUrl });
      }

      for (const [index, { slug, name }] of savedCustomEntries.entries()) {
        if (!savedLabsSlugs.has(slug)) {
          activeCustomSlugs.add(slug);
          continue;
        }
        const endpointId = extractLabsEndpointId(slug) ?? confirmedEndpointOf.get(slug);
        if (endpointId && findRecoveredLiveLabsModel({ slug: endpointId }, discovered.models)) {
          // Recovered via a passing republished endpoint; represented by the live model.
          continue;
        }
        const id = `labs-reconnect:${endpointId ?? `saved:${index}`}`;
        const existing = reconnectById.get(id);
        if (existing) {
          existing.savedSlugs.push(slug);
          continue;
        }
        reconnectById.set(id, {
          id,
          name: sanitizeLabsFailingEntryName(name || slug),
          savedSlugs: [slug],
          reconnectUrl: verifiedLabsReconnectUrl,
        });
      }

      const reconnectNeededModels: ServerProviderReconnectNeededModel[] = [
        ...reconnectById.values(),
      ].map((entry) => ({
        id: entry.id,
        name: entry.name,
        ...(entry.savedSlugs.length > 0 ? { savedSlugs: entry.savedSlugs } : {}),
        ...(entry.aliases !== undefined ? { aliases: entry.aliases } : {}),
        ...(entry.reconnectUrl !== undefined ? { reconnectUrl: entry.reconnectUrl } : {}),
      }));

      const activeCustomModels = settings.customModels.filter((entry) => {
        const slug = typeof entry === "string" ? entry.trim() : entry.slug.trim();
        return activeCustomSlugs.has(slug);
      });
      const models = providerModelsFromSettings(discovered.models, activeCustomModels, null);
      const serverNames = discovered.reachableServers.map((s) => s.label);
      const hasAgents = models.length > 0;
      const excludedNote =
        discovered.excludedSpecializedCount > 0
          ? ` (${discovered.excludedSpecializedCount} specialized ${discovered.excludedSpecializedCount === 1 ? "model" : "models"} excluded)`
          : "";

      const status = hasAgents ? ("ready" as const) : ("warning" as const);
      const message = hasAgents
        ? `${serverNames.join(" · ")} · ${models.length} agent ${models.length === 1 ? "model" : "models"}${excludedNote}`
        : reconnectNeededModels.length > 0
          ? "Nabla Labs models need to be reconnected."
          : discovered.reachableServers.length > 0
            ? `${serverNames.join(" · ")} responded, but no agent-capable LLM was found${excludedNote}. Pull a chat/tool model or configure embeddings in Settings › Memory.`
            : "No local model server responded on 127.0.0.1. Start Ollama, LM Studio, llama.cpp, vLLM, or Nabla Labs.";

      return stampIdentity({
        ...buildServerProvider({
          driver: DRIVER,
          presentation: {
            displayName: "Local Models",
            showInteractionModeToggle: true,
            supportedRuntimeModes: ["approval-required", "auto-accept-edits", "full-access"],
          },
          enabled: true,
          checkedAt,
          models,
          ...(reconnectNeededModels.length > 0 ? { reconnectNeededModels } : {}),
          ...(discovered.labsCatalogVerified ? { labsCatalogVerified: true } : {}),
          probe: {
            installed: true,
            version: null,
            status,
            auth: {
              status: "authenticated",
              label: serverNames.length > 0 ? serverNames.join(" · ") : "Local loopback",
            },
            message,
          },
        }),
        supportsTextGeneration: hasAgents,
      });
    });

    const snapshot = yield* makeManagedServerProvider({
      resolveMaintenance: () =>
        Effect.succeed(
          makeManualOnlyProviderMaintenanceCapabilities({
            provider: DRIVER,
            packageName: null,
          }),
        ),
      getSettings: Effect.succeed(settings),
      streamSettings: Stream.empty,
      haveSettingsChanged: () => false,
      initialSnapshot: (current) => buildInitialSnapshot(current).pipe(Effect.map(withKeyOwners)),
      checkProvider: checkProvider.pipe(Effect.map(withKeyOwners)),
      refreshInterval: "60 seconds",
    }).pipe(
      Effect.mapError(
        (cause) =>
          new ProviderDriverError({
            driver: DRIVER,
            instanceId,
            detail: "Failed to initialize Local Models provider.",
            cause,
          }),
      ),
    );

    if (settings.boundModel) {
      const lookAgain = Effect.gen(function* () {
        if ((yield* snapshot.getSnapshot).status !== "error") return;
        if (!(yield* host.shouldRunBackgroundWork({ type: "provider-status" }))) return;
        yield* snapshot.refresh;
      });
      yield* Effect.sleep(STOPPED_MODEL_RECHECK).pipe(
        Effect.andThen(lookAgain),
        Effect.ignoreCause({ log: true }),
        Effect.forever,
        Effect.forkScoped,
      );
    }

    const findRunningModel = Effect.fn("LocalModelDriver.findRunningModel")(function* (
      modelSlug: string,
    ): Effect.fn.Return<LocalModelEndpointInfo | undefined> {
      // An agent's thread may name an older address of the agent's model, never another model.
      if (settings.boundModel && !isAllowedAgentModel([settings.boundModel], modelSlug)) {
        return undefined;
      }
      const key = settings.boundModel || modelSlug;
      const known = findEndpoint(yield* Ref.get(endpointsRef), key);
      const listedMsAgo = (yield* Clock.currentTimeMillis) - (yield* Ref.get(listedAtRef));
      // The model may have been started, stopped or given a new address since the last list.
      if (!known || (known.serverKind === "labs" && listedMsAgo > LABS_LIST_FRESH_MS)) {
        yield* snapshot.refresh.pipe(Effect.ignore);
      }
      const map = yield* Ref.get(endpointsRef);
      const endpoint = findEndpoint(map, key);
      // Some servers answer any name with the model they have loaded, never the agent's own.
      if (endpoint || settings.boundModel) return endpoint;
      if (!resolveLocalModelEndpoint(map, modelSlug).allowCustomUrlFallback) return undefined;

      const fallbackUrl = settings.baseUrl.trim();
      if (
        fallbackUrl &&
        isLoopbackUrl(fallbackUrl) &&
        !isLabsServerConfig(settings.serverKind, fallbackUrl)
      ) {
        const trimmed = modelSlug.trim();
        return {
          slug: trimmed,
          modelId: trimmed,
          displayName: trimmed,
          baseUrl: fallbackUrl.replace(/\/+$/, ""),
          serverKind: settings.serverKind === "auto" ? "ollama" : settings.serverKind,
          serverLabel: "Local server",
          role: "agent",
          agentCapable: true,
          capabilities: ["completion"],
          supportsTools: false,
          supportsThinking: false,
          supportsVision: false,
        };
      }
      return undefined;
    });

    const resolveEndpoint: LocalModelAdapterOptions["resolveEndpoint"] = (modelSlug) =>
      findRunningModel(modelSlug).pipe(
        Effect.map(
          (endpoint) =>
            endpoint && {
              ...endpoint,
              apiKey: apiKeyForEndpoint(endpoint.baseUrl, settings.baseUrl, apiKey),
            },
        ),
      );
    latestResolvers.set(instanceId, resolveEndpoint);
    yield* Effect.addFinalizer(() =>
      Effect.sync(() => {
        if (latestResolvers.get(instanceId) === resolveEndpoint) latestResolvers.delete(instanceId);
      }),
    );

    const orchestrationAdapter = makeLocalModelAdapterV2({
      instanceId,
      sessions: Option.getOrUndefined(yield* Effect.serviceOption(McpProviderSessions)),
      nablaOverlays: yield* NablaAgentOverlayResolver,
      resolveEndpoint: (modelSlug) =>
        (latestResolvers.get(instanceId) ?? resolveEndpoint)(modelSlug),
    });

    const textGeneration = TextGenerationOperations.fromRunner(
      "LocalModel",
      TextGenerationOperations.withoutInvestigation("Local Models", (request) =>
        Effect.gen(function* () {
          const endpoint = yield* resolveEndpoint(request.modelSelection.model);
          if (!endpoint || !isLoopbackUrl(endpoint.baseUrl)) {
            return yield* new TextGenerationError({
              operation: request.operation,
              detail: "No reachable local model is available for text generation.",
            });
          }
          let req = HttpClientRequest.post(
            `${endpoint.baseUrl.replace(/\/+$/, "")}/chat/completions`,
          ).pipe(
            HttpClientRequest.bodyJsonUnsafe({
              model: endpoint.modelId,
              messages: [{ role: "user", content: request.prompt }],
              // Left to think first, a 4B model spent 6,500 tokens and 70 seconds on one title.
              ...(endpoint.supportsThinking && TAKES_NO_THINKING.has(endpoint.serverKind)
                ? { reasoning_effort: "none" }
                : {}),
            }),
          );
          if (endpoint.apiKey) req = HttpClientRequest.bearerToken(req, endpoint.apiKey);
          const response = yield* httpClient.execute(req).pipe(
            Effect.provideService(FetchHttpClient.RequestInit, {
              ...loopbackFetchInit(endpoint.baseUrl),
              redirect: "error",
            }),
            Effect.provideService(HttpClient.TracerPropagationEnabled, false),
            Effect.mapError(
              (cause) =>
                new TextGenerationError({
                  operation: request.operation,
                  detail: "Could not reach local model server for text generation.",
                  cause,
                }),
            ),
          );
          if (response.status < 200 || response.status >= 300) {
            return yield* new TextGenerationError({
              operation: request.operation,
              detail: `Local model server returned HTTP ${response.status}.`,
            });
          }
          const rawJson = yield* response.json.pipe(
            Effect.mapError(
              (cause) =>
                new TextGenerationError({
                  operation: request.operation,
                  detail: "Local model server returned invalid JSON.",
                  cause,
                }),
            ),
          );
          const doc = yield* decodeLocalChatCompletion(rawJson).pipe(
            Effect.mapError(
              (cause) =>
                new TextGenerationError({
                  operation: request.operation,
                  detail: "Local model server returned an unexpected response shape.",
                  cause,
                }),
            ),
          );
          const rawText = doc.choices[0]?.message.content?.trim();
          if (!rawText) {
            return yield* new TextGenerationError({
              operation: request.operation,
              detail: "Empty reply from local model.",
            });
          }
          return yield* TextGenerationOperations.decodeJsonReply(request, "Local Models", rawText);
        }),
      ),
    );

    return {
      instanceId,
      driverKind: DRIVER,
      continuationIdentity,
      displayName,
      accentColor,
      enabled,
      snapshot,
      refreshModels: () => snapshot.refresh.pipe(Effect.asVoid),
      orchestrationAdapter,
      textGeneration,
    } satisfies ProviderInstance;
  }),
};

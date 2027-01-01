import {
  canonicalTeamAgent,
  defaultInstanceIdForDriver,
  isProviderDriverKind,
  NABLA_HARNESS_DRIVER,
  NablaInstanceId,
  type NablaAgentsSnapshot,
  type NablaEngineAgent,
  type NablaEngineLaunch,
  type NablaReason,
  type ProviderInstanceConfig,
  type ProviderInstanceId,
  type ServerSettings,
} from "@nabla-engine/contracts";
import { writeFileStringAtomically } from "@nabla-engine/shared/atomicWrite";
import * as NodeUtil from "node:util";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";
import * as Stream from "effect/Stream";

import * as ServerConfig from "../config.ts";
import * as CodexInstallation from "../provider/CodexInstallation.ts";
import { isLoopbackUrl } from "../provider/Drivers/LocalModelDiscovery.ts";
import * as ServerSettingsService from "../serverSettings.ts";
import { withoutAgentLimitLaunchArgs } from "./agentLaunchArgs.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import { pollNablaList } from "./NablaListPoll.ts";

/** Interface 4.1: the bases the engine runs agents on. Nabla lists any other with a refusal. */
const SUPPORTED_BASE_DRIVERS: ReadonlySet<string> = new Set([
  "claudeAgent",
  "codex",
  "antigravity",
  "localModel",
  NABLA_HARNESS_DRIVER,
]);
const MANIFEST_FILE = "nabla-agent-instances.json";

const RegistryManifest = Schema.Struct({
  version: Schema.Literal(1),
  /** The `nabla-*` provider instances this registry created. It removes no others. */
  instanceIds: Schema.Array(NablaInstanceId),
});
const RegistryManifestJson = Schema.fromJsonString(RegistryManifest);
const decodeManifest = Schema.decodeUnknownEffect(RegistryManifestJson);
const encodeManifest = Schema.encodeEffect(RegistryManifestJson);

/** The list where no Nabla is: a client reads it as "there are none". */
const WITHOUT_NABLA: NablaAgentsSnapshot = { revision: "none", agents: [], installed: [] };

const isRecord = (value: unknown): value is Readonly<Record<string, unknown>> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/**
 * A Codex agent's config. An agent with its own account home runs Codex directly on it, without
 * the default's shadow home; over a managed default, on the executable the installation resolves.
 * One without shares the default's home and account, so never a managed default's sign-in.
 */
export const codexAgentConfig = (
  config: Readonly<Record<string, unknown>>,
  homePath: string | null,
  codexExecutable: string | undefined,
): Readonly<Record<string, unknown>> | undefined => {
  if (homePath === null) return config.setupMode === "managed" ? undefined : config;
  const { shadowHomePath: _shadowHomePath, ...direct } = config;
  const managed = config.setupMode === "managed";
  return {
    ...direct,
    ...(managed ? { setupMode: "existing" } : {}),
    ...(managed && codexExecutable !== undefined ? { binaryPath: codexExecutable } : {}),
    homePath,
  };
};

/**
 * An Antigravity agent uses a Google account (interface 9b). The default instance's sign-in
 * method, API key and GCP project never carry over: an API key or Agent Platform bills usage,
 * which Nabla's cost door cannot cap (D320).
 */
const ANTIGRAVITY_SIGN_IN_FIELDS: ReadonlySet<string> = new Set([
  "authMethod",
  "apiKey",
  "gcpProject",
  "gcpLocation",
]);

const withoutCopiedCredentials = (
  driver: string,
  config: Readonly<Record<string, unknown>>,
): Readonly<Record<string, unknown>> =>
  driver !== "antigravity"
    ? config
    : Object.fromEntries(
        Object.entries(config).filter(([key]) => !ANTIGRAVITY_SIGN_IN_FIELDS.has(key)),
      );

/** Whether an agent runs Codex on its own home over a managed default instance. */
const needsCodexExecutable = (
  agent: NablaEngineAgent,
  settings: Pick<ServerSettings, "providerInstances">,
): boolean => {
  const driver = agent.baseDriver;
  if (!isProviderDriverKind(driver) || driver !== "codex" || agent.homePath === null) return false;
  const id = defaultInstanceIdForDriver(driver);
  const instance = Object.hasOwn(settings.providerInstances, id)
    ? settings.providerInstances[id]
    : undefined;
  return instance?.driver === "codex" && isRecord(instance.config)
    ? instance.config.setupMode === "managed"
    : false;
};

const customModelSlug = (entry: unknown): string | undefined =>
  typeof entry === "string"
    ? entry
    : isRecord(entry) && typeof entry.slug === "string"
      ? entry.slug
      : undefined;

/**
 * A built-in Codex agent's config with its bound models among the instance's custom models. Its
 * provider can serve a model under a name Codex does not list, as Nabla's relay does for Del
 * (interface 11): listed, the picker selects that model instead of the instance's default.
 */
const withBoundCodexModels = (
  config: Readonly<Record<string, unknown>>,
  agent: NablaEngineAgent,
): Readonly<Record<string, unknown>> => {
  if (!agent.builtIn || agent.allowedModels.length === 0) return config;
  const listed = Array.isArray(config.customModels) ? config.customModels : [];
  const known = new Set(listed.map(customModelSlug));
  const added = agent.allowedModels.filter((model) => !known.has(model));
  return added.length === 0 ? config : { ...config, customModels: [...listed, ...added] };
};

/**
 * A local model agent's config: its one server on this computer and its one model there. Nothing of
 * the user's own Local Models instance carries over, so the agent never meets another server.
 */
const localModelAgentConfig = (
  agent: NablaEngineAgent,
): Readonly<Record<string, unknown>> | undefined =>
  agent.model !== null && agent.serverUrl && isLoopbackUrl(agent.serverUrl)
    ? { serverKind: "auto", baseUrl: agent.serverUrl, boundModel: agent.model }
    : undefined;

/**
 * How a coding agent that Nabla starts itself runs (D880): Nabla's launcher and nothing else, never
 * through a shell. The harness id picks its rules and its logo.
 */
export const harnessConfig = (harness: string, launch: NablaEngineLaunch) => ({
  source: "local",
  harness,
  commandPath: launch.command,
  commandArgs: [...launch.args],
});

/** The config of an agent on such a coding agent, from its own row: no instance's settings carry over. */
const harnessAgentConfig = (
  agent: NablaEngineAgent,
): Readonly<Record<string, unknown>> | undefined =>
  agent.harness == null || agent.launch == null
    ? undefined
    : harnessConfig(agent.harness, agent.launch);

/**
 * The provider instance an agent runs as, or undefined when it must not run on the engine. The
 * config is the base driver's default instance's, so the agent starts like the user's own; its
 * environment is never copied, launch arguments that would override the agent's limits are
 * dropped, and the agent's account home replaces the default one.
 */
const desiredProviderInstance = (
  agent: NablaEngineAgent,
  settings: Pick<ServerSettings, "providerInstances">,
  codexExecutable?: string,
): ProviderInstanceConfig | undefined => {
  if (!agent.enabled || agent.refusal !== null) return undefined;
  if (!isProviderDriverKind(agent.baseDriver) || !SUPPORTED_BASE_DRIVERS.has(agent.baseDriver)) {
    return undefined;
  }
  const driver = agent.baseDriver;
  const defaultInstanceId = defaultInstanceIdForDriver(driver);
  const defaultInstance = Object.hasOwn(settings.providerInstances, defaultInstanceId)
    ? settings.providerInstances[defaultInstanceId]
    : undefined;
  // A disabled default instance must not switch the agent off; `enabled: true` below decides.
  const { enabled: _enabled, ...defaultConfig } =
    defaultInstance?.driver === driver && isRecord(defaultInstance.config)
      ? defaultInstance.config
      : {};
  const config = withoutAgentLimitLaunchArgs(
    driver,
    withoutCopiedCredentials(driver, defaultConfig),
  );
  const codexConfig = (direct: Readonly<Record<string, unknown>> | undefined) =>
    direct === undefined ? undefined : withBoundCodexModels(direct, agent);
  const agentConfig =
    driver === "localModel"
      ? localModelAgentConfig(agent)
      : driver === NABLA_HARNESS_DRIVER
        ? harnessAgentConfig(agent)
        : driver === "codex"
          ? codexConfig(codexAgentConfig(config, agent.homePath, codexExecutable))
          : agent.homePath === null
            ? config
            : { ...config, homePath: agent.homePath };
  if (agentConfig === undefined) return undefined;
  return {
    driver,
    displayName: agent.name.trim() || agent.agentId,
    ...(agent.accentColor === null ? {} : { accentColor: agent.accentColor }),
    enabled: true,
    config: agentConfig,
  };
};

/** An agent as a client sees it: how this computer starts it is nobody else's business. */
const forClient = ({ launch: _launch, ...agent }: NablaEngineAgent): NablaEngineAgent =>
  canonicalTeamAgent(agent);

/**
 * What `nabla.subscribeAgents` streams: nothing before Nabla has listed its agents once, so a
 * client waits instead of reading "not known yet" as "there are none" (the contract cannot carry
 * the directory's empty revision: it ended the subscription until the page was loaded again).
 * Compositions without Nabla, such as tests, see none.
 */
export const subscribeAgents: Stream.Stream<NablaAgentsSnapshot> = Stream.unwrap(
  Effect.serviceOption(NablaAgentDirectory.NablaAgentDirectory).pipe(
    Effect.map(
      Option.match({
        onNone: () => Stream.make(WITHOUT_NABLA),
        onSome: (directory) =>
          directory.changes.pipe(
            Stream.filter(NablaAgentDirectory.hasListed),
            Stream.map((snapshot) => ({
              ...snapshot,
              agents: snapshot.agents.map(forClient),
            })),
          ),
      }),
    ),
  ),
);

/** Failed reads in a row (a minute at the default 10 s poll) before the listed agents read as refused. */
export const STALE_READ_LIMIT = 6;
/** How long the first list waits for its agents to be registered: clients show no agent until then. */
const FIRST_REGISTRATION_LIMIT = Duration.seconds(3);
const NABLA_UNREACHABLE: NablaReason = {
  code: "nabla_unreachable",
  message: "Nabla has not answered for a while. This agent comes back when it does.",
};
const NABLA_REFUSED: NablaReason = {
  code: "nabla_refused",
  message: "Nabla no longer lets this engine run its agents.",
};

export class NablaAgentRegistry extends Context.Service<
  NablaAgentRegistry,
  {
    /** One poll: reads `/agents`, publishes it, then reconciles the instances. One at a time. */
    readonly sync: Effect.Effect<void>;
  }
>()("@nabla-engine/server/nabla/NablaAgentRegistry") {}

export const make = Effect.gen(function* () {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
  const serverSettings = yield* ServerSettingsService.ServerSettingsService;
  const { stateDir } = yield* ServerConfig.ServerConfig;
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const codexInstallation = yield* Effect.serviceOption(CodexInstallation.CodexInstallation);
  const manifestPath = path.join(stateDir, MANIFEST_FILE);
  // Every poll repeats a failure, so one is logged when it starts or changes.
  const lastFailure = yield* Ref.make<string | undefined>(undefined);
  const failedReads = yield* Ref.make(0);
  const reportedForeign = yield* Ref.make<ReadonlySet<ProviderInstanceId>>(new Set());
  const reportedUnregistrable = yield* Ref.make<ReadonlySet<ProviderInstanceId>>(new Set());

  const reportFailure = (
    summary: string,
    error: { readonly _tag: string; readonly message: string },
  ) =>
    Ref.getAndSet(lastFailure, `${summary} ${error.message}`).pipe(
      Effect.flatMap((previous) =>
        previous === `${summary} ${error.message}`
          ? Effect.void
          : Effect.logWarning(summary, { error: error._tag, message: error.message }),
      ),
    );

  const readManifest = fileSystem.readFileString(manifestPath).pipe(
    Effect.flatMap(decodeManifest),
    Effect.map((manifest): ReadonlySet<ProviderInstanceId> => new Set(manifest.instanceIds)),
    Effect.catchTags({
      PlatformError: (error) =>
        error.reason._tag === "NotFound"
          ? Effect.succeed<ReadonlySet<ProviderInstanceId>>(new Set())
          : Effect.fail(error),
    }),
  );

  const writeManifest = (instanceIds: ReadonlySet<ProviderInstanceId>) =>
    encodeManifest({ version: 1, instanceIds: [...instanceIds].toSorted() }).pipe(
      Effect.flatMap((contents) => writeFileStringAtomically({ filePath: manifestPath, contents })),
    );

  const reconcile = Effect.fn("NablaAgentRegistry.reconcile")(function* (
    agents: ReadonlyArray<NablaEngineAgent>,
  ) {
    const settings = yield* serverSettings.getSettings;
    const created = yield* readManifest;
    const desired = new Map<ProviderInstanceId, ProviderInstanceConfig>();
    // Resolved without a lease or a download: a missing Codex leaves the agent on PATH lookup,
    // where the provider says Codex is missing.
    const codexExecutable =
      Option.isSome(codexInstallation) &&
      agents.some((agent) => needsCodexExecutable(agent, settings))
        ? yield* codexInstallation.value.resolve().pipe(
            Effect.map((executable): string | undefined => executable.executablePath),
            Effect.orElseSucceed((): string | undefined => undefined),
          )
        : undefined;
    // 선택 목록에는 새 이름 하나만 보이고 저장된 스레드는 원래 instance로 재개한다.
    const registrations = agents.flatMap(NablaAgentDirectory.agentInstances);
    for (const agent of registrations) {
      const instance = desiredProviderInstance(agent, settings, codexExecutable);
      if (instance === undefined) {
        // Nabla lists such an agent as runnable, so say once why chat cannot pick it.
        const reported = yield* Ref.get(reportedUnregistrable);
        if (agent.enabled && agent.refusal === null && !reported.has(agent.instanceId)) {
          yield* Ref.set(reportedUnregistrable, new Set([...reported, agent.instanceId]));
          yield* Effect.logWarning("This engine cannot run a Nabla agent on its base instance", {
            instanceId: agent.instanceId,
            baseDriver: agent.baseDriver,
          });
        }
        continue;
      }
      // A `nabla-*` instance this registry did not create is the user's own and stays as it is.
      if (
        !created.has(agent.instanceId) &&
        Object.hasOwn(settings.providerInstances, agent.instanceId)
      ) {
        const reported = yield* Ref.get(reportedForeign);
        if (!reported.has(agent.instanceId)) {
          yield* Ref.set(reportedForeign, new Set([...reported, agent.instanceId]));
          yield* Effect.logWarning("A provider instance already uses this Nabla agent's id", {
            instanceId: agent.instanceId,
          });
        }
        continue;
      }
      desired.set(agent.instanceId, instance);
    }

    // Recorded before the settings write, so a crash between the two never strands an instance.
    const owned = new Set([...created, ...desired.keys()]);
    if (owned.size !== created.size) yield* writeManifest(owned);

    for (const [instanceId, instance] of desired) {
      const current = Object.hasOwn(settings.providerInstances, instanceId)
        ? settings.providerInstances[instanceId]
        : undefined;
      if (NodeUtil.isDeepStrictEqual(current, instance)) continue;
      yield* serverSettings
        .updateProviderInstance({ operation: "upsert", instanceId, instance })
        .pipe(
          Effect.catchTags({
            ServerSettingsError: (error) =>
              Effect.logWarning("Could not register a Nabla agent", {
                instanceId,
                operation: error.operation,
              }),
          }),
        );
    }

    for (const instanceId of created) {
      if (desired.has(instanceId)) continue;
      if (Object.hasOwn(settings.providerInstances, instanceId)) {
        const removed = yield* serverSettings
          .updateProviderInstance({ operation: "remove", instanceId })
          .pipe(
            Effect.as(true),
            Effect.catchTags({
              ServerSettingsError: (error) =>
                Effect.logWarning("Could not remove a Nabla agent", {
                  instanceId,
                  operation: error.operation,
                }).pipe(Effect.as(false)),
            }),
          );
        // It stays recorded, so the next poll removes it.
        if (!removed) continue;
      }
      owned.delete(instanceId);
    }
    if ([...created].some((instanceId) => !owned.has(instanceId))) yield* writeManifest(owned);
  });

  // A refused list keeps the agents' names for the clients but makes none of them pickable.
  const publishRefused = Effect.fn("NablaAgentRegistry.publishRefused")(function* (
    reason: NablaReason,
  ) {
    const current = yield* directory.snapshot;
    // Each failed poll publishes nothing new once the list already reads as refused.
    if (current.revision.endsWith(`:${reason.code}`)) return current;
    const refused: NablaAgentsSnapshot = {
      ...current,
      revision: `${current.revision}:${reason.code}`,
      agents: current.agents.map((agent) => ({ ...agent, refusal: reason })),
    };
    yield* directory.replace(refused);
    return refused;
  });

  const sync = Effect.fn("NablaAgentRegistry.sync")(function* () {
    const listed = yield* controlPlane.listAgents().pipe(
      Effect.asSome,
      Effect.tap(() => Ref.set(failedReads, 0)),
      // A brief outage keeps the last good state; a refusal or a long one makes the agents unpickable.
      Effect.catch((error) =>
        Effect.gen(function* () {
          yield* reportFailure("Could not read the Nabla agent list", error);
          const failures = yield* Ref.updateAndGet(failedReads, (count) => count + 1);
          if (
            error._tag === "NablaControlPlaneHttpError" &&
            (error.status === 401 || error.status === 403)
          ) {
            // Nabla turned this engine away: its agents' instances go, as for refused agents.
            const refused = yield* publishRefused(NABLA_REFUSED);
            yield* reconcile(refused.agents).pipe(
              Effect.catch((cause) =>
                reportFailure("Could not reconcile Nabla agents with provider instances", cause),
              ),
            );
          } else if (
            failures >= STALE_READ_LIMIT &&
            NablaAgentDirectory.hasListed(yield* directory.snapshot)
          ) {
            // Instances stay registered until Nabla answers again; nothing can pick them meanwhile.
            // Without a list yet there is nothing to refuse, and the clients keep waiting for one.
            yield* publishRefused(NABLA_UNREACHABLE);
          }
          return Option.none<NablaAgentsSnapshot>();
        }),
      ),
    );
    if (Option.isNone(listed)) return;
    // Every subscribed client receives each published list, so an unchanged one is skipped. No client
    // reads `connectable`: the tool that does asks Nabla each time.
    const { connectable: _, ...published } = listed.value;
    const current = yield* directory.snapshot;
    const register = reconcile(listed.value.agents).pipe(
      Effect.andThen(Ref.set(lastFailure, undefined)),
      Effect.catch((error) =>
        reportFailure("Could not reconcile Nabla agents with provider instances", error),
      ),
    );
    if (!NablaAgentDirectory.hasListed(current)) {
      // A start that waits for this list reads its agent's instance the moment it comes, and the
      // saved one may name the account or provider the agent had before the engine stopped.
      const registering = yield* Effect.forkChild(register);
      yield* Fiber.await(registering).pipe(Effect.timeoutOption(FIRST_REGISTRATION_LIMIT));
      yield* directory.replace(published);
      return yield* Fiber.join(registering);
    }
    if (!NodeUtil.isDeepStrictEqual(current, published)) yield* directory.replace(published);
    yield* register;
  });

  const oneAtATime = yield* Semaphore.make(1);
  return NablaAgentRegistry.of({
    sync: sync().pipe(
      Effect.provideService(FileSystem.FileSystem, fileSystem),
      Effect.provideService(Path.Path, path),
      oneAtATime.withPermit,
    ),
  });
});

/**
 * Registers Nabla's specialized agents as `nabla-*` provider instances, through the settings
 * mutation Settings uses (interface section 8). Polls at start, then every
 * NABLA_AGENT_POLL_SECONDS, and sooner until the first list; does nothing while the control plane
 * is not configured.
 */
export const layer = Layer.effect(
  NablaAgentRegistry,
  Effect.gen(function* () {
    const config = yield* NablaConfig.NablaConfig;
    const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
    if (!config.configured) {
      yield* directory.replace(WITHOUT_NABLA);
      return NablaAgentRegistry.of({ sync: Effect.void });
    }
    const registry = yield* make;
    yield* pollNablaList({
      sync: registry.sync,
      answered: Effect.map(directory.snapshot, NablaAgentDirectory.hasListed),
      interval: config.agentPollInterval,
    }).pipe(Effect.forkScoped);
    return registry;
  }),
);

import {
  defaultInstanceIdForDriver,
  isNablaHubInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  resolveProviderInstanceEnabled,
  type NablaEngineRow,
  type NablaEnginesResponse,
  type ProviderInstanceConfig,
  type ServerSettings,
} from "@nabla-engine/contracts";
import { writeFileStringAtomically } from "@nabla-engine/shared/atomicWrite";
import * as NodeUtil from "node:util";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";
import * as SqlClient from "effect/sql/SqlClient";

import * as ServerConfig from "../config.ts";
import { BUILT_IN_DRIVERS } from "../provider/builtInDrivers.ts";
import * as CodexInstallation from "../provider/CodexInstallation.ts";
import * as ServerSettingsService from "../serverSettings.ts";
import { codexAgentConfig, harnessConfig } from "./NablaAgentRegistry.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import { pollNablaList } from "./NablaListPoll.ts";

const MANIFEST_FILE = "nabla-engine-instances.json";

const RegistryManifest = Schema.Struct({
  version: Schema.Literal(1),
  /** The `hub-*` provider instances this registry created. It removes no others. */
  instanceIds: Schema.Array(ProviderInstanceId),
  /** The names this registry gave default instances. It takes no other name away. */
  names: Schema.optionalKey(Schema.Record(ProviderInstanceId, Schema.String)),
});
const RegistryManifestJson = Schema.fromJsonString(RegistryManifest);
const decodeManifest = Schema.decodeUnknownEffect(RegistryManifestJson);
const encodeManifest = Schema.encodeEffect(RegistryManifestJson);

const isRecord = (value: unknown): value is Readonly<Record<string, unknown>> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Drivers of this build that have a default instance: only they can be a default row (4.8). */
const DEFAULT_DRIVERS: ReadonlySet<string> = new Set(
  BUILT_IN_DRIVERS.flatMap((driver) =>
    driver.metadata.hasDefaultInstance === false ? [] : [String(driver.driverKind)],
  ),
);

/** What the engine last made of Nabla's list, for `GET /api/nabla/engines` (interface 6c). */
export interface NablaEngineRegistryState {
  readonly appliedRevision: string | null;
  /** Every instance Nabla's last applied list names and the engine could apply. */
  readonly listed: ReadonlySet<ProviderInstanceId>;
  /** Nabla's state for an instance that waits for the turn running on it to end. */
  readonly pending: ReadonlyMap<ProviderInstanceId, boolean>;
}

const EMPTY_STATE: NablaEngineRegistryState = {
  appliedRevision: null,
  listed: new Set(),
  pending: new Map(),
};

/**
 * Instances with a run that has not ended: preparing, queued, starting, running or waiting on a
 * person. The registry changes none of them until the run ends. None when they cannot be read.
 */
export class NablaRunningInstances extends Context.Service<
  NablaRunningInstances,
  { readonly read: Effect.Effect<Option.Option<ReadonlySet<ProviderInstanceId>>> }
>()("@nabla-engine/server/nabla/NablaEngineRegistry/NablaRunningInstances") {}

const layerRunningInstances = Layer.effect(
  NablaRunningInstances,
  Effect.gen(function* () {
    const sql = yield* SqlClient.SqlClient;
    return NablaRunningInstances.of({
      read: sql<{ readonly instanceId: string | null }>`
        SELECT DISTINCT provider_instance_id AS "instanceId"
        FROM orchestration_v2_projection_runs
        WHERE status IN ('preparing', 'queued', 'starting', 'running', 'waiting')
      `.pipe(
        Effect.map(
          (rows): ReadonlySet<ProviderInstanceId> =>
            new Set(
              rows.flatMap(({ instanceId }) =>
                instanceId === null ? [] : [ProviderInstanceId.make(instanceId)],
              ),
            ),
        ),
        Effect.asSome,
        Effect.catch((error) =>
          Effect.logWarning("Could not read which provider instances run a turn", {
            error: error.message,
          }).pipe(Effect.as(Option.none<ReadonlySet<ProviderInstanceId>>())),
        ),
      ),
    });
  }),
);

export class NablaEngineRegistry extends Context.Service<
  NablaEngineRegistry,
  {
    readonly state: Effect.Effect<NablaEngineRegistryState>;
    /** One poll: read `/engines` and apply it. One at a time. */
    readonly sync: Effect.Effect<void>;
  }
>()("@nabla-engine/server/nabla/NablaEngineRegistry") {}

/** An instance switched on: both flags, as hydration resolves a project's override. */
const switchedOn = (instance: ProviderInstanceConfig): ProviderInstanceConfig => ({
  ...instance,
  enabled: true,
  ...(isRecord(instance.config) && instance.config.enabled === false
    ? { config: { ...instance.config, enabled: true } }
    : {}),
});

/** A default instance under the name its account has in Nabla, or back under its own (null). */
const called = (instance: ProviderInstanceConfig, name: string | null): ProviderInstanceConfig => {
  const { displayName: _displayName, ...unnamed } = instance;
  return name === null ? unnamed : { ...unnamed, displayName: name };
};

/** Whether the default Codex instance is the engine's managed install (its sign-in Nabla never shares). */
const managedDefaultCodex = (settings: Pick<ServerSettings, "providerInstances">): boolean => {
  const id = defaultInstanceIdForDriver(ProviderDriverKind.make("codex"));
  const instance = Object.hasOwn(settings.providerInstances, id)
    ? settings.providerInstances[id]
    : undefined;
  return instance?.driver === "codex" && isRecord(instance.config)
    ? instance.config.setupMode === "managed"
    : false;
};

/** The refusal of an account whose sign-in Nabla has not finished checking (4.8). */
const STILL_CHECKING = "account_unverified";
/**
 * How long an engine that was on stays on while Nabla still checks its account. After each start
 * Nabla lists every account off until its first check answers, and a busy computer delays that
 * check: switching off meanwhile dropped the turns a restart cut and refused new messages.
 */
export const CHECKING_GRACE = Duration.minutes(5);

/**
 * A second account's instance: the driver's default instance's config without its environment and
 * on/off flags, on the account's home. A Codex account runs Codex directly on its home (section 8),
 * over a managed default on the executable the installation resolves, as Nabla's Codex agents do
 * (section 11).
 */
const secondAccountInstance = (
  row: NablaEngineRow & { readonly homePath: string },
  settings: Pick<ServerSettings, "providerInstances">,
  codexExecutable: string | undefined,
): ProviderInstanceConfig | undefined => {
  const defaultId = defaultInstanceIdForDriver(row.driver);
  const defaultInstance = Object.hasOwn(settings.providerInstances, defaultId)
    ? settings.providerInstances[defaultId]
    : undefined;
  const { enabled: _enabled, ...defaultConfig } =
    defaultInstance?.driver === row.driver && isRecord(defaultInstance.config)
      ? defaultInstance.config
      : {};
  const config =
    row.driver === "codex"
      ? codexAgentConfig(defaultConfig, row.homePath, codexExecutable)
      : { ...defaultConfig, homePath: row.homePath };
  if (config === undefined) return undefined;
  return {
    driver: row.driver,
    ...(row.displayName === null ? {} : { displayName: row.displayName }),
    enabled: row.enabled,
    config,
  };
};

/**
 * The instance of a coding agent that Nabla starts (D880). Its name, its command and its switch are
 * Nabla's; the harness id picks the agent's own rules and logo.
 */
const harnessInstance = (row: NablaEngineRow): ProviderInstanceConfig | undefined =>
  row.harness == null || row.launch == null
    ? undefined
    : {
        driver: row.driver,
        ...(row.displayName === null ? {} : { displayName: row.displayName }),
        enabled: row.enabled,
        config: harnessConfig(row.harness, row.launch),
      };

export const make = Effect.gen(function* () {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const serverSettings = yield* ServerSettingsService.ServerSettingsService;
  const running = yield* NablaRunningInstances;
  const { stateDir } = yield* ServerConfig.ServerConfig;
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const manifestPath = path.join(stateDir, MANIFEST_FILE);
  const state = yield* Ref.make(EMPTY_STATE);
  const codexInstallation = yield* Effect.serviceOption(CodexInstallation.CodexInstallation);
  /** Since when Nabla lists an instance as still being checked. */
  const checkingSince = yield* Ref.make<ReadonlyMap<ProviderInstanceId, number>>(new Map());
  // Every poll repeats a failure or a skipped row, so each is logged when it first shows.
  const lastFailure = yield* Ref.make<string | undefined>(undefined);
  const reported = yield* Ref.make<ReadonlySet<string>>(new Set());

  const reportOnce = (key: string, message: string, annotations: Record<string, unknown>) =>
    Ref.modify(reported, (seen) =>
      seen.has(key) ? [false, seen] : [true, new Set([...seen, key])],
    ).pipe(
      Effect.flatMap((first) => (first ? Effect.logWarning(message, annotations) : Effect.void)),
    );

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
    Effect.catchTags({
      PlatformError: (error) =>
        error.reason._tag === "NotFound"
          ? Effect.succeed<typeof RegistryManifest.Type>({ version: 1, instanceIds: [] })
          : Effect.fail(error),
    }),
    Effect.map((manifest) => ({
      created: new Set<ProviderInstanceId>(manifest.instanceIds) as ReadonlySet<ProviderInstanceId>,
      names: new Map(
        Object.entries(manifest.names ?? {}).map(
          ([instanceId, name]) => [ProviderInstanceId.make(instanceId), name] as const,
        ),
      ),
    })),
  );

  const writeManifest = (
    instanceIds: ReadonlySet<ProviderInstanceId>,
    names: ReadonlyMap<ProviderInstanceId, string>,
  ) =>
    encodeManifest({
      version: 1,
      instanceIds: [...instanceIds].toSorted(),
      ...(names.size === 0 ? {} : { names: Object.fromEntries(names) }),
    }).pipe(
      Effect.flatMap((contents) => writeFileStringAtomically({ filePath: manifestPath, contents })),
    );

  const write = (
    instanceId: ProviderInstanceId,
    mutation:
      | { readonly operation: "upsert"; readonly instance: ProviderInstanceConfig }
      | { readonly operation: "remove" },
  ) =>
    serverSettings.updateProviderInstance({ ...mutation, instanceId }).pipe(
      Effect.as(true),
      Effect.catchTags({
        ServerSettingsError: (error) =>
          Effect.logWarning("Could not apply a Nabla engine", {
            instanceId,
            operation: error.operation,
          }).pipe(Effect.as(false)),
      }),
    );

  const reconcile = Effect.fn("NablaEngineRegistry.reconcile")(function* (
    listed: NablaEnginesResponse,
  ) {
    const settings = yield* serverSettings.getSettings;
    // Unknown counts as busy everywhere: no instance changes until the read works again.
    const runningNow = yield* running.read;
    const busy = {
      has: (instanceId: ProviderInstanceId) =>
        Option.isNone(runningNow) || runningNow.value.has(instanceId),
    };
    const { created, names } = yield* readManifest;
    const pending = new Map<ProviderInstanceId, boolean>();
    const applied = new Set<ProviderInstanceId>();

    const now = yield* Clock.currentTimeMillis;
    const since = yield* Ref.get(checkingSince);
    const checking = new Map(
      listed.engines
        .filter((row) => row.refusal?.code === STILL_CHECKING)
        .map((row) => [row.instanceId, since.get(row.instanceId) ?? now] as const),
    );
    yield* Ref.set(checkingSince, checking);
    // Only one switched on before: an account Nabla has never confirmed waits for its first check.
    const staysOn = (instanceId: ProviderInstanceId) => {
      const from = checking.get(instanceId);
      return (
        from !== undefined &&
        now - from < Duration.toMillis(CHECKING_GRACE) &&
        Object.hasOwn(settings.providerInstances, instanceId) &&
        settings.providerInstances[instanceId]?.enabled === true
      );
    };

    if (listed.keepAwake !== null && settings.keepAwakeWhileAgentsWork !== listed.keepAwake) {
      yield* serverSettings.updateSettings({ keepAwakeWhileAgentsWork: listed.keepAwake }).pipe(
        Effect.catchTags({
          ServerSettingsError: (error) =>
            Effect.logWarning("Could not apply Nabla's keep-awake switch", {
              operation: error.operation,
            }),
        }),
      );
    }

    // Default and added instances: only their on/off switch and the name the person gave a default
    // instance's account in Nabla, each only when it differs.
    for (const row of listed.engines) {
      if (row.account === "second" || row.account === "harness") continue;
      // A bare `{driver}` of a driver without a default (acpRegistry) or of a driver this build
      // lacks would be a broken instance, so such a default row is left out.
      if (row.account === "default" && !DEFAULT_DRIVERS.has(String(row.driver))) {
        yield* reportOnce(
          `no-default:${row.instanceId}`,
          "Nabla lists a default this build lacks",
          {
            instanceId: row.instanceId,
            driver: row.driver,
          },
        );
        continue;
      }
      const current = Object.hasOwn(settings.providerInstances, row.instanceId)
        ? settings.providerInstances[row.instanceId]
        : undefined;
      if (current !== undefined && current.driver !== row.driver) {
        yield* reportOnce(`driver:${row.instanceId}`, "A Nabla engine names another driver", {
          instanceId: row.instanceId,
          driver: row.driver,
        });
        continue;
      }
      if (current === undefined && row.account === "added") {
        yield* reportOnce(`missing:${row.instanceId}`, "Nabla lists an engine this engine lacks", {
          instanceId: row.instanceId,
        });
        continue;
      }
      applied.add(row.instanceId);
      const instance = current ?? { driver: row.driver };
      const switches =
        resolveProviderInstanceEnabled(instance) !== row.enabled && !staysOn(row.instanceId);
      const name = row.account === "default" ? row.displayName : null;
      const given = names.get(row.instanceId);
      // Without a name in Nabla only one that Nabla gave goes: any other is the person's own.
      const renames =
        name === null
          ? given !== undefined && instance.displayName === given
          : instance.displayName !== name;
      if (!switches && !renames) continue;
      if (busy.has(row.instanceId)) {
        if (switches) pending.set(row.instanceId, row.enabled);
        continue;
      }
      if (renames && name !== null) {
        names.set(row.instanceId, name);
        yield* writeManifest(created, names);
      }
      const next = renames ? called(instance, name) : instance;
      const written = yield* write(row.instanceId, {
        operation: "upsert",
        instance: !switches ? next : row.enabled ? switchedOn(next) : { ...next, enabled: false },
      });
      if (renames && name === null && written) {
        names.delete(row.instanceId);
        yield* writeManifest(created, names);
      }
    }

    // Second accounts and harnesses: `hub-*` instances this registry creates, updates and removes.
    const desired = new Map<ProviderInstanceId, ProviderInstanceConfig>();
    // Resolved without a lease or a download, as the agent registry does: a missing Codex leaves
    // the account on PATH lookup, where the provider says Codex is missing.
    const codexExecutable =
      Option.isSome(codexInstallation) &&
      managedDefaultCodex(settings) &&
      listed.engines.some((row) => row.account === "second" && row.driver === "codex")
        ? yield* codexInstallation.value.resolve().pipe(
            Effect.map((executable): string | undefined => executable.executablePath),
            Effect.orElseSucceed((): string | undefined => undefined),
          )
        : undefined;
    for (const row of listed.engines) {
      if (!isNablaHubInstanceId(row.instanceId)) continue;
      const enabled = row.enabled || staysOn(row.instanceId);
      const instance =
        row.account === "harness"
          ? harnessInstance({ ...row, enabled })
          : row.account === "second" && row.homePath !== null
            ? secondAccountInstance(
                { ...row, homePath: row.homePath, enabled },
                settings,
                codexExecutable,
              )
            : undefined;
      if (instance === undefined) continue;
      // A `hub-*` instance this registry did not create is the user's own and stays as it is.
      if (
        !created.has(row.instanceId) &&
        Object.hasOwn(settings.providerInstances, row.instanceId)
      ) {
        yield* reportOnce(
          `foreign:${row.instanceId}`,
          "A provider instance already uses this Nabla account's id",
          { instanceId: row.instanceId },
        );
        continue;
      }
      desired.set(row.instanceId, instance);
      applied.add(row.instanceId);
    }

    // Recorded before the settings write, so a crash between the two never strands an instance.
    const owned = new Set([...created, ...desired.keys()]);
    if (owned.size !== created.size) yield* writeManifest(owned, names);

    for (const [instanceId, instance] of desired) {
      const current = Object.hasOwn(settings.providerInstances, instanceId)
        ? settings.providerInstances[instanceId]
        : undefined;
      if (NodeUtil.isDeepStrictEqual(current, instance)) continue;
      if (busy.has(instanceId)) {
        pending.set(instanceId, instance.enabled !== false);
        continue;
      }
      yield* write(instanceId, { operation: "upsert", instance });
    }

    for (const instanceId of created) {
      if (desired.has(instanceId)) continue;
      if (Object.hasOwn(settings.providerInstances, instanceId)) {
        if (busy.has(instanceId)) {
          pending.set(instanceId, false);
          continue;
        }
        // It stays recorded when the write fails, so the next poll removes it.
        if (!(yield* write(instanceId, { operation: "remove" }))) continue;
      }
      owned.delete(instanceId);
    }
    if ([...created].some((instanceId) => !owned.has(instanceId))) {
      yield* writeManifest(owned, names);
    }

    yield* Ref.set(state, { appliedRevision: listed.revision, listed: applied, pending });
  });

  const sync = Effect.fn("NablaEngineRegistry.sync")(function* () {
    const listed = yield* controlPlane.listEngines().pipe(
      Effect.asSome,
      Effect.catch((error) =>
        // A Nabla without the route does not own enablement: the engine keeps its own switches.
        (error._tag === "NablaControlPlaneHttpError" && error.status === 404
          ? reportOnce("not-offered", "Nabla does not list engines; the engine keeps its own", {})
          : reportFailure("Could not read the Nabla engine list", error)
        ).pipe(Effect.as(Option.none<NablaEnginesResponse>())),
      ),
    );
    // The last good state stays: nothing changes until Nabla answers again.
    if (Option.isNone(listed)) return;
    yield* reconcile(listed.value).pipe(
      Effect.andThen(Ref.set(lastFailure, undefined)),
      Effect.catch((error) => reportFailure("Could not apply the Nabla engine list", error)),
    );
  });

  const oneAtATime = yield* Semaphore.make(1);
  return NablaEngineRegistry.of({
    state: Ref.get(state),
    sync: sync().pipe(
      Effect.provideService(FileSystem.FileSystem, fileSystem),
      Effect.provideService(Path.Path, path),
      oneAtATime.withPermit,
    ),
  });
});

/**
 * Switches the engines Nabla lists on and off and keeps second accounts and harnesses as `hub-*`
 * instances, through the settings mutation Settings uses (interface 8a). Polls at start, then every
 * NABLA_AGENT_POLL_SECONDS, and sooner until the first list; while the control plane is not
 * configured it applies nothing.
 */
export const layer = Layer.effect(
  NablaEngineRegistry,
  Effect.gen(function* () {
    const config = yield* NablaConfig.NablaConfig;
    if (!config.configured) {
      return NablaEngineRegistry.of({ state: Effect.succeed(EMPTY_STATE), sync: Effect.void });
    }
    const registry = yield* make;
    yield* pollNablaList({
      sync: registry.sync,
      answered: Effect.map(registry.state, (state) => state.appliedRevision !== null),
      interval: config.agentPollInterval,
    }).pipe(Effect.forkScoped);
    return registry;
  }),
).pipe(Layer.provideMerge(layerRunningInstances));

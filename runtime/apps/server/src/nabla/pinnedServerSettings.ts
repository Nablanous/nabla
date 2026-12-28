import {
  globalIdleCompaction,
  type IdleCompactionMode,
  type ProjectSettingsOverrides,
  type ProviderInstanceConfig,
  type ProviderInstanceId,
  type ServerSettings,
  withIdleCompaction,
} from "@nabla-engine/contracts";

/**
 * Thread settings Nabla no longer offers (D752). Every reader sees these values; the stored
 * document keeps whatever an older build wrote, so a downgrade still finds its own choices.
 */
export const PINNED_SERVER_SETTINGS = {
  autoResumeLimitedThreads: false,
  snoozeLimitedThreads: false,
  sidebarAutoSettleOnMerge: true,
  sidebarAutoSettleAfterDays: 7,
  sidebarAutoSettleKeepPullRequests: false,
} as const satisfies Partial<ServerSettings>;

/** Only the environment-wide default; each Claude instance can still pick its own mode. */
export const PINNED_IDLE_COMPACTION: IdleCompactionMode = "onReturn";

const PINNED_ENTRIES = Object.entries(PINNED_SERVER_SETTINGS) as ReadonlyArray<
  readonly [keyof ServerSettings, unknown]
>;

const PINNED_PROJECT_KEYS = [
  "sidebarAutoSettleOnMerge",
  "sidebarAutoSettleAfterDays",
  "sidebarAutoSettleKeepPullRequests",
] as const satisfies ReadonlyArray<keyof ProjectSettingsOverrides>;

type StoredOverrides = Readonly<Record<string, ProjectSettingsOverrides>>;

const hasPinnedOverride = (entry: ProjectSettingsOverrides) =>
  PINNED_PROJECT_KEYS.some((key) => entry[key] !== undefined);

function withoutPinnedOverrides(
  overrides: ServerSettings["projectSettingsOverrides"],
): ServerSettings["projectSettingsOverrides"] {
  return Object.fromEntries(
    Object.entries(overrides as StoredOverrides).flatMap(([projectId, entry]) => {
      if (!hasPinnedOverride(entry)) return [[projectId, entry]];
      const {
        sidebarAutoSettleOnMerge: _onMerge,
        sidebarAutoSettleAfterDays: _afterDays,
        sidebarAutoSettleKeepPullRequests: _keepPullRequests,
        ...rest
      } = entry;
      // An entry that held nothing else is no override at all to a reader.
      return Object.keys(rest).length === 0 ? [] : [[projectId, rest]];
    }),
  ) as ServerSettings["projectSettingsOverrides"];
}

/** Returns the same object when nothing differs, so cached snapshots keep their references. */
export function pinServerSettings(settings: ServerSettings): ServerSettings {
  let pinned = settings;
  if (PINNED_ENTRIES.some(([key, value]) => settings[key] !== value)) {
    pinned = { ...pinned, ...PINNED_SERVER_SETTINGS };
  }
  if (globalIdleCompaction(pinned) !== PINNED_IDLE_COMPACTION) {
    pinned = withIdleCompaction(pinned, PINNED_IDLE_COMPACTION);
  }
  if (Object.values(pinned.projectSettingsOverrides).some(hasPinnedOverride)) {
    pinned = {
      ...pinned,
      projectSettingsOverrides: withoutPinnedOverrides(pinned.projectSettingsOverrides),
    };
  }
  return pinned;
}

const PINNED_KEYS = PINNED_ENTRIES.map(([key]) => key);

const pinnedPart = (entry: ProjectSettingsOverrides | undefined) =>
  Object.fromEntries(
    PINNED_PROJECT_KEYS.flatMap((key) => (entry?.[key] === undefined ? [] : [[key, entry[key]]])),
  ) as ProjectSettingsOverrides;

function storedProjectOverrides(
  stored: ServerSettings["projectSettingsOverrides"],
  next: ServerSettings["projectSettingsOverrides"],
): ServerSettings["projectSettingsOverrides"] {
  const storedEntries = stored as StoredOverrides;
  const nextEntries = next as StoredOverrides;
  const projectIds = new Set([...Object.keys(nextEntries), ...Object.keys(storedEntries)]);
  const differs = (projectId: string) =>
    PINNED_PROJECT_KEYS.some(
      (key) => nextEntries[projectId]?.[key] !== storedEntries[projectId]?.[key],
    );
  if (![...projectIds].some(differs)) return next;
  const kept: Record<string, ProjectSettingsOverrides> = {};
  for (const projectId of projectIds) {
    const nextEntry = nextEntries[projectId];
    if (!differs(projectId)) {
      if (nextEntry !== undefined) kept[projectId] = nextEntry;
      continue;
    }
    const storedEntry = storedEntries[projectId];
    const {
      sidebarAutoSettleOnMerge: _onMerge,
      sidebarAutoSettleAfterDays: _afterDays,
      sidebarAutoSettleKeepPullRequests: _keepPullRequests,
      ...rest
    } = nextEntry ?? ({} as ProjectSettingsOverrides);
    const entry = { ...rest, ...pinnedPart(storedEntry) };
    // A write that named only these keys for a project the file did not list adds nothing.
    if (Object.keys(entry).length > 0 || (nextEntry !== undefined && storedEntry !== undefined)) {
      kept[projectId] = entry;
    }
  }
  return kept as ServerSettings["projectSettingsOverrides"];
}

/**
 * Nabla offers none of these settings, so no write changes what the file holds for them: not one
 * built from what readers see (which lacks a project's keys), not an older client that still sends
 * them, not a reset or a removed project's cleanup. Nothing is changed, removed or added.
 */
export function keepStoredPinnedSettings(
  stored: ServerSettings,
  next: ServerSettings,
): ServerSettings {
  let kept = next;
  if (PINNED_KEYS.some((key) => next[key] !== stored[key])) {
    kept = {
      ...kept,
      ...(Object.fromEntries(
        PINNED_KEYS.map((key) => [key, stored[key]]),
      ) as Partial<ServerSettings>),
    };
  }
  if (
    next.idleCompaction !== stored.idleCompaction ||
    next.compactIdleThreads !== stored.compactIdleThreads
  ) {
    const { idleCompaction: _sent, ...rest } = kept;
    kept = {
      ...rest,
      compactIdleThreads: stored.compactIdleThreads,
      ...(stored.idleCompaction === undefined ? {} : { idleCompaction: stored.idleCompaction }),
    };
  }
  const overrides = storedProjectOverrides(
    stored.projectSettingsOverrides,
    next.projectSettingsOverrides,
  );
  return overrides === next.projectSettingsOverrides
    ? kept
    : { ...kept, projectSettingsOverrides: overrides };
}

type HarnessConfig = Readonly<Record<string, unknown>> & { readonly harness: string };

/** The config of an agent that Nabla starts (D880): its harness and the command Nabla wrote. */
const harnessConfig = (instance: ProviderInstanceConfig | undefined): HarnessConfig | undefined => {
  const config = instance?.driver === "acpRegistry" ? instance.config : undefined;
  return typeof config === "object" &&
    config !== null &&
    "harness" in config &&
    typeof config.harness === "string" &&
    config.harness.trim() !== ""
    ? (config as HarnessConfig)
    : undefined;
};

const mapHarnessConfigs = (
  settings: ServerSettings,
  map: (config: HarnessConfig, instanceId: ProviderInstanceId) => HarnessConfig,
): ServerSettings => {
  let changed = false;
  const providerInstances = Object.fromEntries(
    Object.entries(settings.providerInstances).map(([id, instance]) => {
      const config = harnessConfig(instance);
      const next = config === undefined ? undefined : map(config, id as ProviderInstanceId);
      if (next === undefined || next === config) return [id, instance];
      changed = true;
      return [id, { ...instance, config: next }];
    }),
  ) as ServerSettings["providerInstances"];
  return changed ? { ...settings, providerInstances } : settings;
};

/** The command names folders of this computer, and no screen needs it. */
export const withoutHarnessCommands = (settings: ServerSettings): ServerSettings =>
  mapHarnessConfigs(settings, (config) => {
    const { commandPath: _path, commandArgs: _args, ...shown } = config;
    return shown as HarnessConfig;
  });

/** A client sends an agent back as it was shown, without its command; the stored one stays. */
export const keepStoredHarnessCommands = (
  stored: ServerSettings,
  next: ServerSettings,
): ServerSettings =>
  mapHarnessConfigs(next, (config, instanceId) => {
    const before = harnessConfig(stored.providerInstances[instanceId]);
    return config.commandPath === undefined && before?.harness === config.harness
      ? { ...config, commandPath: before.commandPath, commandArgs: before.commandArgs }
      : config;
  });

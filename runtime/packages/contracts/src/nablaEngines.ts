import * as Schema from "effect/Schema";

import { ForwardCompatibleNullable, IsoDateTime, TrimmedNonEmptyString } from "./baseSchemas.ts";
import { isNablaInstanceId, NablaEngineLaunch, NablaHarnessId, NablaReason } from "./nabla.ts";
import { ProviderDriverKind, ProviderInstanceId } from "./providerInstance.ts";
import type { RuntimeMode } from "./providerPolicy.ts";

/**
 * Interface 8a: the provider instance of a second account Nabla lists, `hub-` plus the Agent Hub
 * account's id. Nabla computes it; the engine never derives it.
 */
export const NablaHubInstanceId = ProviderInstanceId.check(
  Schema.isPattern(/^hub-[A-Za-z0-9_-]+$/u),
);
export type NablaHubInstanceId = typeof NablaHubInstanceId.Type;

export const isNablaHubInstanceId = Schema.is(NablaHubInstanceId);

/** Drivers whose second accounts Nabla lists (D173 accounts of Claude Code and Codex). */
export const NABLA_SECOND_ACCOUNT_DRIVERS: ReadonlyArray<string> = ["claudeAgent", "codex"];

/** The driver of the coding agents Nabla starts itself and lists as `harness` (D880). */
export const NABLA_HARNESS_DRIVER = "acpRegistry";

interface NamedInstance {
  readonly driver: string;
  readonly instanceId: string;
}

/**
 * Whether this is a harness Nabla starts itself (DeepSeek), or an agent on one: its turns spend the
 * person's API key, so only the person starts them.
 */
export const isNablaHarness = ({ driver, instanceId }: NamedInstance): boolean =>
  driver === NABLA_HARNESS_DRIVER &&
  (isNablaHubInstanceId(instanceId) || isNablaInstanceId(instanceId));

/** Whether a person added this agent themselves. */
export const isPersonAddedAgent = (instance: NamedInstance): boolean =>
  instance.driver === NABLA_HARNESS_DRIVER && !isNablaHarness(instance);

/** Whether an agent keeps its own rules about when it asks, as Nabla cannot make it ask (D881). */
export const asksByItsOwnRules = (
  agent: NamedInstance & { readonly asksFirst?: boolean },
): boolean => isPersonAddedAgent(agent) && agent.asksFirst !== true;

/** What the access levels are for such an agent. Nabla answers only what it asks. */
export const ADDED_AGENT_ACCESS: Partial<Record<RuntimeMode, string>> = {
  "approval-required":
    "This agent decides when to ask, and may read files or go online without asking.",
  "auto-accept-edits":
    "Auto-approve edits; this agent may also read files or go online without asking.",
};

const HARNESS_ICON = "nabla-harness:";

/** The icon address of a harness, whose logo the web app carries; null without one. */
export const nablaHarnessIconUrl = (harness: string): string | null =>
  harness === "" ? null : `${HARNESS_ICON}${harness}`;

/** The harness an icon address names, or null for any other address. */
export const nablaHarnessOfIconUrl = (iconUrl: string | null | undefined): string | null =>
  iconUrl?.startsWith(HARNESS_ICON) === true ? iconUrl.slice(HARNESS_ICON.length) : null;

// 4.8 GET /engines (Nabla serves, the engine applies)

/**
 * `default`: a driver's default instance, whose id is the driver's own. `second`: a `hub-*`
 * instance the engine creates for a second account. `harness`: a `hub-*` instance the engine
 * creates for a coding agent that Nabla starts with `launch`. `added`: an instance a person added
 * in the engine's add page, which the engine neither creates nor removes for Nabla.
 */
export const NablaEngineAccount = Schema.Literals(["default", "second", "added", "harness"]);
export type NablaEngineAccount = typeof NablaEngineAccount.Type;

export const NablaEngineRow = Schema.Struct({
  instanceId: ProviderInstanceId,
  driver: ProviderDriverKind,
  /**
   * The name a `second` or `harness` instance shows in the model picker. On a `default` one, the
   * name the person gave that account in Nabla, or null. Ignored on `added`.
   */
  displayName: Schema.NullOr(TrimmedNonEmptyString),
  /** A `second` instance's account folder (D173); null for the others. */
  homePath: Schema.NullOr(TrimmedNonEmptyString),
  /** Whether Nabla enables this engine after applying Agent Hub's preference and setup checks. */
  enabled: Schema.Boolean,
  account: NablaEngineAccount,
  /** The catalog id of a `harness`; absent for the others. */
  harness: Schema.optionalKey(Schema.NullOr(NablaHarnessId)),
  /** How a `harness` starts; absent for the others. */
  launch: Schema.optionalKey(Schema.NullOr(NablaEngineLaunch)),
  refusal: Schema.optionalKey(ForwardCompatibleNullable(NablaReason)),
});
export type NablaEngineRow = typeof NablaEngineRow.Type;

export const NablaEnginesResponse = Schema.Struct({
  /** Changes whenever any listed engine changes. */
  revision: TrimmedNonEmptyString,
  engines: Schema.Array(NablaEngineRow),
  /** Nabla's Power switch for the engine's keep-awake; null leaves the engine's own value. */
  keepAwake: Schema.NullOr(Schema.Boolean),
});
export type NablaEnginesResponse = typeof NablaEnginesResponse.Type;

// 6c GET /api/nabla/engines (the engine serves, Nabla reads)

export const NablaEngineDriver = Schema.Struct({
  driver: ProviderDriverKind,
  displayName: Schema.String,
  /** Null for a driver without a default instance (the agent registry's). */
  defaultInstanceId: Schema.NullOr(ProviderInstanceId),
  /** Whether Nabla may list `second` instances of it. */
  secondAccounts: Schema.Boolean,
  /** Whether Nabla may list `harness` instances of it; an engine before D880 leaves it out. */
  harnesses: Schema.optionalKey(Schema.Boolean),
});
export type NablaEngineDriver = typeof NablaEngineDriver.Type;

export const NablaEngineStatus = Schema.Literals([
  "ready",
  "warning",
  "error",
  "disabled",
  "unknown",
]);
export type NablaEngineStatus = typeof NablaEngineStatus.Type;

export const NablaEngineAuth = Schema.Literals(["authenticated", "unauthenticated", "unknown"]);
export type NablaEngineAuth = typeof NablaEngineAuth.Type;

export const NablaEngineUsageWindow = Schema.Struct({
  id: TrimmedNonEmptyString,
  label: TrimmedNonEmptyString,
  usedPercent: Schema.Number.check(Schema.isBetween({ minimum: 0, maximum: 100 })),
  resetsAt: Schema.optionalKey(IsoDateTime),
});
export type NablaEngineUsageWindow = typeof NablaEngineUsageWindow.Type;

export const NablaEngineUsageLimits = Schema.Struct({
  checkedAt: IsoDateTime,
  windows: Schema.Array(NablaEngineUsageWindow),
});
export type NablaEngineUsageLimits = typeof NablaEngineUsageLimits.Type;

/** Closer cause of an account refusal, when the provider's text tells. */
export const NablaEngineClosedBecause = Schema.Literals(["plan"]);
export type NablaEngineClosedBecause = typeof NablaEngineClosedBecause.Type;

/** Why an account takes no work from agents now, for any of its models (D906). */
export const NablaEngineClosed = Schema.Struct({
  /** `limit`: its plan is used up. `refused`: its provider turned it away at its last run. */
  why: Schema.Literals(["limit", "refused"]),
  /** When it takes work again; null when nothing tells. */
  until: Schema.NullOr(IsoDateTime),
  /** Closer cause of a refusal, when known. Absent otherwise. */
  because: Schema.optionalKey(NablaEngineClosedBecause),
});
export type NablaEngineClosed = typeof NablaEngineClosed.Type;

export const NablaEngineInstanceState = Schema.Struct({
  instanceId: ProviderInstanceId,
  driver: ProviderDriverKind,
  kind: NablaEngineAccount,
  displayName: Schema.NullOr(Schema.String),
  /** Whether the instance is on now, as the engine resolves it. */
  enabled: Schema.Boolean,
  installed: Schema.Boolean,
  version: Schema.NullOr(Schema.String),
  /** `unknown` until the engine has probed the instance. */
  status: NablaEngineStatus,
  /** When the provider measured this snapshot; null when none exists. */
  checkedAt: Schema.optionalKey(Schema.NullOr(IsoDateTime)),
  message: Schema.NullOr(Schema.String),
  auth: NablaEngineAuth,
  /** The provider's server ended the login, so the CLI's own sign-in check is out of date. */
  authEnded: Schema.optionalKey(Schema.Boolean),
  /** The account's label as the provider reports it, never its e-mail. */
  authLabel: Schema.NullOr(Schema.String),
  /** Whether the engine's setup page (`/nabla/engines/<instanceId>`) can sign it in. */
  signInInChat: Schema.Boolean,
  /** A turn runs, waits or is queued on it now. */
  running: Schema.Boolean,
  /** Nabla's last applied list names it. */
  listed: Schema.Boolean,
  /** Nabla's state for it that waits for the running turn to end; null when none waits. */
  pendingEnabled: Schema.NullOr(Schema.Boolean),
  /** Latest measured usage windows, without account identity, reset credits or fingerprints. */
  usageLimits: Schema.optionalKey(NablaEngineUsageLimits),
  /** Left out while the account has room for one of its models. */
  closed: Schema.optionalKey(NablaEngineClosed),
});
export type NablaEngineInstanceState = typeof NablaEngineInstanceState.Type;

export const NablaEngineListing = Schema.Struct({
  drivers: Schema.Array(NablaEngineDriver),
  instances: Schema.Array(NablaEngineInstanceState),
  /** The engine's keep-awake setting now. */
  keepAwake: Schema.Boolean,
  /**
   * Whether the engine could read which instances run a turn. When false, every `running` is
   * false because it is unknown, and the registry defers every change (`pendingEnabled`).
   */
  runningKnown: Schema.Boolean,
  /** The revision of the last `/engines` list the engine applied, or null. */
  appliedRevision: Schema.NullOr(Schema.String),
});
export type NablaEngineListing = typeof NablaEngineListing.Type;

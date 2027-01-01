import {
  defaultInstanceIdForDriver,
  isNablaHubInstanceId,
  isNablaInstanceId,
  NABLA_HARNESS_DRIVER,
  NABLA_SECOND_ACCOUNT_DRIVERS,
  ProviderInstanceId,
  resolveProviderInstanceEnabled,
  type NablaEngineDriver,
  type NablaEngineInstanceState,
  type NablaEngineListing,
  type NablaEngineUsageLimits,
  type ProviderInstanceConfig,
  type ServerProvider,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import { HttpRouter, HttpServerRequest } from "effect/http";

import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import { BUILT_IN_DRIVERS } from "../provider/builtInDrivers.ts";
import * as ServerSettingsService from "../serverSettings.ts";
import * as AntigravityCliSignIn from "./antigravityCliSignIn.ts";
import * as NablaHttp from "./http.ts";
import { closedForAll, NablaAccountRoom } from "./NablaAccountRoom.ts";
import * as NablaAgentRegistry from "./NablaAgentRegistry.ts";
import * as NablaEngineRegistry from "./NablaEngineRegistry.ts";
import { checkedStatus } from "./providerCheck.ts";

const ENGINES_ROUTE = "/api/nabla/engines";
const READ_LISTS_ROUTE = "/api/nabla/lists/read";

const DRIVERS: ReadonlyArray<NablaEngineDriver> = BUILT_IN_DRIVERS.map((driver) => ({
  driver: driver.driverKind,
  displayName: driver.metadata.displayName,
  defaultInstanceId:
    driver.metadata.hasDefaultInstance === false
      ? null
      : defaultInstanceIdForDriver(driver.driverKind),
  secondAccounts: NABLA_SECOND_ACCOUNT_DRIVERS.includes(driver.driverKind),
  harnesses: driver.driverKind === NABLA_HARNESS_DRIVER,
}));

const isRecord = (value: unknown): value is Readonly<Record<string, unknown>> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/**
 * Whether the engine's setup page signs the instance in: a driver that reports it, Antigravity on a
 * sign-in of its own, Codex on its managed sign-in, or an installed agent of the agent registry
 * (interface 6c). Antigravity on the agy CLI uses the computer's, which Agent Hub signs in, as it
 * does a harness that Nabla starts.
 */
const signsInInChat = (
  instanceId: ProviderInstanceId,
  instance: ProviderInstanceConfig,
  provider: ServerProvider | undefined,
  usesComputerSignIn: boolean,
): boolean =>
  !usesComputerSignIn &&
  (instance.driver === "antigravity" ||
    (instance.driver === "codex" &&
      isRecord(instance.config) &&
      instance.config.setupMode === "managed") ||
    provider?.setup?.canAuthenticate === true ||
    (instance.driver === "acpRegistry" &&
      !isNablaHubInstanceId(instanceId) &&
      provider?.installed === true));

// A driver's status for an instance that is off names the settings that turn it on; inside Nabla
// that is Agent Hub's Use in Chat (interface 8a), as the rest of the fork's Nabla copy says.
const SETTINGS_OFF_SENTENCE =
  /^(.+?) is disabled in (?:Nabla|Nabla|Nabla chat engine) settings\.(.*)$/su;

/** A provider's status message as this listing reports it inside Nabla. */
export const statusMessageInNabla = (message: string | null): string | null =>
  message === null
    ? null
    : message.replace(SETTINGS_OFF_SENTENCE, "$1 is turned off in Agent Hub.$2");

const usageLimitsOf = (
  limits: ServerProvider["usageLimits"],
): NablaEngineUsageLimits | undefined => {
  if (limits === undefined || limits.unavailable !== undefined || limits.windows.length === 0) {
    return undefined;
  }
  return {
    checkedAt: limits.checkedAt,
    windows: limits.windows.map((window) => ({
      id: window.id,
      label: window.label,
      usedPercent: window.usedPercent,
      ...(window.resetsAt !== undefined ? { resetsAt: window.resetsAt } : {}),
    })),
  };
};

/** Every engine driver and every instance but Nabla's agents, with their state (interface 6c). */
export const listEngines = Effect.fn("NablaEngineApi.listEngines")(function* () {
  const settings = yield* (yield* ServerSettingsService.ServerSettingsService).getSettings;
  const providers = yield* (yield* ProviderRegistry.ProviderRegistry).getProviders;
  const closedFor = yield* (yield* NablaAccountRoom).closedFor;
  const registry = yield* (yield* NablaEngineRegistry.NablaEngineRegistry).state;
  const running = yield* (yield* NablaEngineRegistry.NablaRunningInstances).read;
  const agyCli = yield* Effect.serviceOption(AntigravityCliSignIn.AntigravityCliSignIn);
  const onAgyCli = Option.isSome(agyCli) ? yield* agyCli.value.members : new Set<string>();
  const defaults = new Set(DRIVERS.flatMap(({ defaultInstanceId }) => defaultInstanceId ?? []));
  // Every configured instance and each driver's default, as Settings lists them; a project's own
  // switch does not count, so `enabled` is the machine-wide one Nabla sets.
  const configured: Record<string, ProviderInstanceConfig> = { ...settings.providerInstances };
  for (const { driver, defaultInstanceId } of DRIVERS) {
    if (defaultInstanceId !== null && !Object.hasOwn(configured, defaultInstanceId)) {
      configured[defaultInstanceId] = { driver };
    }
  }
  const instances = Object.entries(configured).flatMap(
    ([rawId, instance]): ReadonlyArray<NablaEngineInstanceState> => {
      const instanceId = ProviderInstanceId.make(rawId);
      if (isNablaInstanceId(instanceId)) return [];
      const provider = providers.find(
        (candidate) => candidate.instanceId === instanceId && candidate.driver === instance.driver,
      );
      const enabled = resolveProviderInstanceEnabled(instance);
      const usageLimits = enabled ? usageLimitsOf(provider?.usageLimits) : undefined;
      const closed = enabled && provider ? closedForAll(provider, closedFor) : undefined;
      return [
        {
          instanceId,
          driver: instance.driver,
          kind: isNablaHubInstanceId(instanceId)
            ? instance.driver === NABLA_HARNESS_DRIVER
              ? "harness"
              : "second"
            : defaults.has(instanceId) && instanceId === instance.driver
              ? "default"
              : "added",
          displayName: instance.displayName ?? provider?.displayName ?? null,
          enabled,
          installed: provider?.installed ?? false,
          version: provider?.version ?? null,
          status: checkedStatus(provider),
          checkedAt: provider?.checkedAt ?? null,
          message: statusMessageInNabla(provider?.message ?? null),
          auth: provider?.auth.status ?? "unknown",
          ...(provider?.auth.ended === true ? { authEnded: true } : {}),
          authLabel: provider?.auth.label ?? null,
          signInInChat: signsInInChat(instanceId, instance, provider, onAgyCli.has(instanceId)),
          running: Option.match(running, {
            onNone: () => false,
            onSome: (ids) => ids.has(instanceId),
          }),
          listed: registry.listed.has(instanceId),
          pendingEnabled: registry.pending.get(instanceId) ?? null,
          ...(usageLimits !== undefined ? { usageLimits } : {}),
          ...(closed !== undefined
            ? {
                closed: {
                  why: closed.why,
                  until:
                    closed.until === null
                      ? null
                      : DateTime.formatIso(DateTime.makeUnsafe(closed.until)),
                },
              }
            : {}),
        },
      ];
    },
  );
  return {
    drivers: DRIVERS,
    instances: instances.toSorted((left, right) =>
      left.instanceId < right.instanceId ? -1 : left.instanceId > right.instanceId ? 1 : 0,
    ),
    keepAwake: settings.keepAwakeWhileAgentsWork,
    runningKnown: Option.isSome(running),
    appliedRevision: registry.appliedRevision,
  } satisfies NablaEngineListing;
});

/** `GET /api/nabla/engines`: loopback and the embed secret, as the thread API (interface 6c). */
const layerListEngines = HttpRouter.add(
  "GET",
  ENGINES_ROUTE,
  Effect.gen(function* () {
    const request = yield* HttpServerRequest.HttpServerRequest;
    const refused = yield* NablaHttp.embedSecretRefusal(request);
    if (refused !== undefined) return refused;
    return NablaHttp.jsonResponse(yield* listEngines());
  }),
);

/**
 * Tries the harnesses again that did not start. What a person does about it, such as installing
 * Node.js, shows in no list, and the engine looks again by itself only minutes later.
 */
const retryFailedHarnesses = Effect.gen(function* () {
  const registry = yield* ProviderRegistry.ProviderRegistry;
  const failed = (yield* registry.getProviders).filter(
    ({ driver, enabled, instanceId, status }) =>
      enabled &&
      (status === "warning" || status === "error") &&
      driver === NABLA_HARNESS_DRIVER &&
      isNablaHubInstanceId(instanceId),
  );
  yield* Effect.forEach(failed, ({ instanceId }) => registry.refreshInstance(instanceId), {
    concurrency: "unbounded",
    discard: true,
  });
});

/**
 * `POST /api/nabla/lists/read`: reads Nabla's agents and engines (4.1, 4.8) now, not at the next
 * poll. Nabla asks after a person changed one, so that person's next message meets the change.
 */
const layerReadLists = HttpRouter.add(
  "POST",
  READ_LISTS_ROUTE,
  Effect.gen(function* () {
    const request = yield* HttpServerRequest.HttpServerRequest;
    const refused = yield* NablaHttp.embedSecretRefusal(request);
    if (refused !== undefined) return refused;
    const agents = yield* NablaAgentRegistry.NablaAgentRegistry;
    const engines = yield* NablaEngineRegistry.NablaEngineRegistry;
    yield* Effect.all([agents.sync, engines.sync], { concurrency: "unbounded", discard: true });
    yield* retryFailedHarnesses;
    return NablaHttp.jsonResponse({ ok: true });
  }),
);

export const layerRoutes = Layer.merge(layerListEngines, layerReadLists);

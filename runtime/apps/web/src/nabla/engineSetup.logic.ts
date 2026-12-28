import {
  isNablaHubInstanceId,
  isNablaInstanceId,
  NABLA_HARNESS_DRIVER,
  resolveProviderInstanceEnabled,
  type ProviderInstanceConfig,
  type ServerProvider,
} from "@nabla-engine/contracts";

/**
 * What the engine's setup page (`/nabla/engines/<instanceId>`, interface 6c) shows for one
 * instance. Nabla's Agent Hub owns the on/off switch, so the page never offers one: an instance
 * that is off shows only how to turn it on there.
 */
export type EngineSetupView =
  | { readonly kind: "agent" }
  | { readonly kind: "missing" }
  | { readonly kind: "off" }
  | { readonly kind: "antigravity" }
  | { readonly kind: "codex-managed" }
  | { readonly kind: "sign-in" }
  | { readonly kind: "cursor-api-key" }
  | { readonly kind: "not-in-build"; readonly message: string }
  | { readonly kind: "outside" };

const CURSOR_NOT_IN_BUILD = "Cursor is not available in this build.";

/** Whether a person added this agent themselves. It keeps its own rules about when it asks. */
export const isPersonAddedAgent = (
  provider: Pick<ServerProvider, "driver" | "instanceId"> | undefined,
): boolean =>
  provider?.driver === NABLA_HARNESS_DRIVER && !isNablaHubInstanceId(provider.instanceId);

const isRecord = (value: unknown): value is Readonly<Record<string, unknown>> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export function engineSetupView(input: {
  readonly instanceId: string;
  readonly instance: ProviderInstanceConfig | undefined;
  readonly provider: ServerProvider | undefined;
}): EngineSetupView {
  const { instance, provider } = input;
  if (isNablaInstanceId(input.instanceId)) return { kind: "agent" };
  if (instance === undefined) return { kind: "missing" };
  if (!resolveProviderInstanceEnabled(instance)) return { kind: "off" };
  if (instance.driver === "antigravity") return { kind: "antigravity" };
  // Cursor runs in-process on its SDK: an instance that is on but not installed is a build without
  // the SDK (the public tree, interface 2a.1), so its sign-in says that instead of pointing elsewhere.
  if (instance.driver === "cursor" && provider?.installed === false) {
    return { kind: "not-in-build", message: provider.message ?? CURSOR_NOT_IN_BUILD };
  }
  if (
    instance.driver === "codex" &&
    isRecord(instance.config) &&
    instance.config.setupMode === "managed"
  ) {
    return { kind: "codex-managed" };
  }
  if (
    provider !== undefined &&
    (provider.setup?.canAuthenticate === true ||
      (provider.installed && isPersonAddedAgent(provider)))
  ) {
    return { kind: "sign-in" };
  }
  if (instance.driver === "cursor" && provider?.setup?.canAuthenticate === false) {
    return { kind: "cursor-api-key" };
  }
  return { kind: "outside" };
}

/**
 * Which of 6c's kinds an instance is: a driver's default, a `hub-*` second account the registry
 * keeps (its settings are the default's, so the page does not edit them), a `hub-*` coding agent
 * that Nabla starts, or one the add page made.
 */
export type EngineInstanceKind = "default" | "second" | "added" | "harness";

export function engineInstanceKind(instanceId: string, driver: string): EngineInstanceKind {
  if (isNablaHubInstanceId(instanceId)) {
    return driver === NABLA_HARNESS_DRIVER ? "harness" : "second";
  }
  return instanceId === driver ? "default" : "added";
}

/**
 * What the setup page saves for an edit: the edit, on the same driver, with Use in Chat as Agent
 * Hub set it. Only Nabla's list switches an instance (8a), so no edit here can.
 */
export function keepNablaSwitch(
  previous: ProviderInstanceConfig,
  next: ProviderInstanceConfig,
): ProviderInstanceConfig {
  const on = resolveProviderInstanceEnabled(previous);
  const { config, ...rest } = next;
  return {
    ...rest,
    driver: previous.driver,
    enabled: on,
    ...(config === undefined
      ? {}
      : { config: isRecord(config) && "enabled" in config ? { ...config, enabled: on } : config }),
  };
}

/** Reset: the driver's defaults, with Use in Chat as Agent Hub set it. */
export function resetKeepingNablaSwitch(previous: ProviderInstanceConfig): ProviderInstanceConfig {
  return { driver: previous.driver, enabled: resolveProviderInstanceEnabled(previous) };
}

/** Whether a configured default holds anything a reset would clear. */
export function canResetEngine(configured: ProviderInstanceConfig | undefined): boolean {
  return (
    configured !== undefined &&
    Object.keys(configured).some((key) => key !== "driver" && key !== "enabled")
  );
}

const SETUP_PAGE = /^\/nabla\/engines\/([^/]+)\/?$/;

/**
 * Whether a navigation from a setup page Agent Hub frames (6c) may happen. The frame stays on the
 * page Agent Hub opened: a thread, a draft, the start page, the engine's Settings or another setup
 * page (a link, the command palette, a shortcut or Back) is refused. The one way on is the add
 * page continuing on the setup page of the agent it created.
 */
export function engineSetupNavigationAllowed(fromPathname: string, toPathname: string): boolean {
  const from = SETUP_PAGE.exec(fromPathname)?.[1];
  const to = SETUP_PAGE.exec(toPathname)?.[1];
  if (from === undefined || to === undefined) return false;
  return to === from || (from === "add" && to !== "add");
}

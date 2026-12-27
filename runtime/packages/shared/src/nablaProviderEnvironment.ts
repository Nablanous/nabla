/**
 * The engine's own `NABLA_*` names (interface section 3), which no child process may see. The
 * owner's other `NABLA_*` variables, such as `NABLA_VAULT`, are not the engine's and reach agent
 * sessions like any other variable.
 */
export const NABLA_ENGINE_ENV_NAMES = [
  "NABLA_CONTROL_PLANE_URL",
  "NABLA_CONNECTION_ID",
  "NABLA_CONNECTION_KEY_FILE",
  "NABLA_EMBED_SECRET_FILE",
  "NABLA_AGENT_POLL_SECONDS",
  "NABLA_FRAME_ANCESTORS",
  "NABLA_APP_ORIGINS",
  "NABLA_ENGINE_INSTANCE",
  "NABLA_REMOTE_ORIGIN",
  "NABLA_REMOTE_LOGINS",
  "NABLA_CONNECT_TUNNEL_SECRET_FILE",
  "NABLA_CONNECT_DIRECT_MODE",
  "NABLA_PROVIDER_LOGIN_READS",
  "NABLA_ENGINE_DEV_HANDOFF",
  "NABLA_RUNTIME_BASE_PATH",
  "NABLA_SHELL_ENV_PREPARED",
] as const;
export type NablaEngineEnvName = (typeof NABLA_ENGINE_ENV_NAMES)[number];

const ENGINE_NAMES: ReadonlySet<string> = new Set(NABLA_ENGINE_ENV_NAMES);

// Windows reads names without regard to case, so `nabla_control_plane_url` is the same variable.
const engineName = (name: string): NablaEngineEnvName | undefined => {
  const upper = name.toUpperCase();
  return ENGINE_NAMES.has(upper) ? (upper as NablaEngineEnvName) : undefined;
};

/**
 * The environment without the engine's own names, in any case. An environment without one comes
 * back as the same object.
 */
export const withoutNablaVariables = (environment: NodeJS.ProcessEnv): NodeJS.ProcessEnv => {
  const names = Object.keys(environment).filter((name) => engineName(name) !== undefined);
  if (names.length === 0) return environment;
  const next = { ...environment };
  for (const name of names) delete next[name];
  return next;
};

let taken: Readonly<Partial<Record<NablaEngineEnvName, string>>> = {};

/**
 * Moves the engine's own names out of `env`, the server's `process.env` at entry, into the
 * values `nablaEngineEnvironment` returns. A child then never sees them, whether it starts from
 * `process.env` or merges it back in (`extendEnv`). Runs once, before any config is read.
 */
export function takeNablaEngineEnvironment(env: NodeJS.ProcessEnv): void {
  const values: Partial<Record<NablaEngineEnvName, string>> = {};
  for (const name of Object.keys(env)) {
    const canonical = engineName(name);
    if (canonical === undefined) continue;
    const value = env[name];
    if (value !== undefined) values[canonical] = value;
    delete env[name];
  }
  taken = values;
}

/** The engine's own names as the server received them; empty where the server never took them. */
export const nablaEngineEnvironment = (): Readonly<Partial<Record<NablaEngineEnvName, string>>> =>
  taken;

/** `NABLA_APP_ORIGINS`: every origin the Nabla app opens on, which the engine's browser refuses. */
export const NABLA_APP_ORIGINS_ENV = "NABLA_APP_ORIGINS";

/** `NABLA_SHELL_ENV_PREPARED=1`: the process that starts the engine already built its PATH. */
export const NABLA_SHELL_ENV_PREPARED_ENV = "NABLA_SHELL_ENV_PREPARED";

/**
 * `NABLA_PROVIDER_LOGIN_READS`: `on` lets usage probes and the telemetry identity read a provider
 * CLI's stored login.
 */
export const NABLA_PROVIDER_LOGIN_READS_ENV = "NABLA_PROVIDER_LOGIN_READS";
export const NABLA_PROVIDER_LOGIN_READS_VALUES = ["on", "off"] as const;

/**
 * Whether a usage probe, or the telemetry identity, may read a provider CLI's stored login file
 * (interface 3). Under Nabla (a control-plane URL was taken) only when
 * `NABLA_PROVIDER_LOGIN_READS` is `on`.
 */
export const providerLoginReadsAllowed = (
  environment: Readonly<Partial<Record<NablaEngineEnvName, string>>> = taken,
): boolean => {
  const underNabla = (environment.NABLA_CONTROL_PLANE_URL ?? "").trim().length > 0;
  return !underNabla || environment.NABLA_PROVIDER_LOGIN_READS?.trim().toLowerCase() === "on";
};

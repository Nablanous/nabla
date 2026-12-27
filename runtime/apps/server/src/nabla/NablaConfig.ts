import { NABLA_DEFAULT_FRAME_ANCESTORS } from "@nabla-engine/shared/nablaIdentity";
import {
  NABLA_PROVIDER_LOGIN_READS_ENV,
  NABLA_PROVIDER_LOGIN_READS_VALUES,
  type NablaEngineEnvName,
  nablaEngineEnvironment,
} from "@nabla-engine/shared/nablaProviderEnvironment";
import {
  NABLA_CONNECT_DIRECT_MODE_ENV,
  NABLA_CONNECT_DIRECT_MODES,
  NABLA_CONNECT_TUNNEL_SECRET_FILE_ENV,
  NABLA_REMOTE_ACCESS_PROBLEM_MESSAGE,
  NABLA_REMOTE_ACCESS_PROBLEM_VARIABLE,
  NABLA_REMOTE_LOGINS_EMPTY_MESSAGE,
  type NablaConnectDirectMode,
  type NablaRemoteAccess,
  type NablaRemoteAccessProblem,
  parseNablaRemoteAccess,
} from "@nabla-engine/shared/nablaRemoteAccess";
import * as Config from "effect/Config";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";

const DEFAULT_CONNECTION_ID = "chat-engine";
const DEFAULT_AGENT_POLL_SECONDS = 10;
const DEFAULT_FRAME_ANCESTORS = NABLA_DEFAULT_FRAME_ANCESTORS.split(" ");
const LOOPBACK_HOSTNAMES: ReadonlySet<string> = new Set(["127.0.0.1", "localhost", "[::1]"]);
// The id becomes a path segment of every control-plane route.
const CONNECTION_ID_PATTERN = /^[A-Za-z0-9_-]+$/;
// The health route reports it; a supervisor compares it, so it stays one plain token.
const ENGINE_INSTANCE_PATTERN = /^[A-Za-z0-9_-]{1,64}$/;

export class NablaConfigError extends Schema.TaggedError<NablaConfigError>()("NablaConfigError", {
  variable: Schema.String,
  problem: Schema.Literals([
    "not_loopback_origin",
    "not_absolute_path",
    "invalid_connection_id",
    "invalid_poll_seconds",
    "invalid_frame_ancestor",
    "invalid_engine_instance",
    "remote_origin_missing",
    "invalid_remote_origin",
    "invalid_remote_login",
    "remote_needs_embed_secret",
    "remote_needs_frame_ancestor",
    "invalid_provider_login_reads",
    "invalid_connect_direct_mode",
  ]),
}) {
  override get message(): string {
    switch (this.problem) {
      case "remote_origin_missing":
      case "invalid_remote_origin":
      case "invalid_remote_login":
      case "remote_needs_embed_secret":
      case "remote_needs_frame_ancestor":
        return NABLA_REMOTE_ACCESS_PROBLEM_MESSAGE[this.problem];
      case "not_loopback_origin":
        return `${this.variable} must be a loopback origin on 127.0.0.1, localhost or [::1], such as http://127.0.0.1:8100.`;
      case "not_absolute_path":
        return `${this.variable} must be an absolute path.`;
      case "invalid_connection_id":
        return `${this.variable} may only contain letters, digits, "_" and "-".`;
      case "invalid_poll_seconds":
        return `${this.variable} must be a whole number of seconds, at least 1.`;
      case "invalid_frame_ancestor":
        return `${this.variable} must list origins separated by spaces, without ";" or ",".`;
      case "invalid_engine_instance":
        return `${this.variable} must be 1 to 64 letters, digits, "_" or "-".`;
      case "invalid_provider_login_reads":
        return `${this.variable} must be on or off.`;
      case "invalid_connect_direct_mode":
        return `${this.variable} must be off or private.`;
    }
  }
}

/** The engine's link to Nabla (interface section 3), read once at startup. */
export class NablaConfig extends Context.Service<
  NablaConfig,
  {
    /** False when the control-plane URL or the connection key file is unset. */
    readonly configured: boolean;
    /** Origin of the Nabla backend, always loopback. */
    readonly controlPlaneUrl: string | undefined;
    readonly connectionId: string;
    /** Only the path: the key is read per request and never held in config. */
    readonly connectionKeyFile: string | undefined;
    readonly agentPollInterval: Duration.Duration;
    readonly embedSecretFile: string | undefined;
    readonly frameAncestors: ReadonlyArray<string>;
    /** What the process that started the engine named this start; the health route reports it. */
    readonly engineInstance: string | undefined;
    /** Remote browsers over the owner's tailnet (interface 6b); undefined while that is off. */
    readonly remote?: NablaRemoteAccess | undefined;
    /** Per-boot secret file for Nabla Connect tunneled requests (D684); only the path. */
    readonly connectTunnelSecretFile?: string | undefined;
    /** Direct private-network mode for Nabla Connect (D684): `"private"` or default `"off"`. */
    readonly connectDirectMode?: NablaConnectDirectMode | undefined;
  }
>()("@nabla-engine/server/nabla/NablaConfig") {}

/**
 * One of the engine's own variables. The server moves them out of `process.env` at entry
 * (`takeNablaEngineEnvironment`), so the value comes from what it took there unless the config
 * provider has one, as a test's does.
 */
export const nablaEngineVariable = (name: NablaEngineEnvName) =>
  Config.String(name).pipe(
    Config.option,
    Config.map(Option.orElse(() => Option.fromUndefinedOr(nablaEngineEnvironment()[name]))),
  );

const optionalTrimmed = (name: NablaEngineEnvName) =>
  nablaEngineVariable(name).pipe(
    Config.map(Option.map((value) => value.trim())),
    Config.map(Option.filter((value) => value.length > 0)),
    Config.map(Option.getOrUndefined),
  );

/** Set when Nabla's Chat tab embeds this engine and signs in to it with embed tickets. */
export const embedSecretFileConfig = optionalTrimmed("NABLA_EMBED_SECRET_FILE");

const NablaEnvironment = Config.all({
  controlPlaneUrl: optionalTrimmed("NABLA_CONTROL_PLANE_URL"),
  connectionId: optionalTrimmed("NABLA_CONNECTION_ID"),
  connectionKeyFile: optionalTrimmed("NABLA_CONNECTION_KEY_FILE"),
  agentPollSeconds: optionalTrimmed("NABLA_AGENT_POLL_SECONDS"),
  embedSecretFile: embedSecretFileConfig,
  frameAncestors: optionalTrimmed("NABLA_FRAME_ANCESTORS"),
  engineInstance: optionalTrimmed("NABLA_ENGINE_INSTANCE"),
  remoteOrigin: optionalTrimmed("NABLA_REMOTE_ORIGIN"),
  remoteLogins: optionalTrimmed("NABLA_REMOTE_LOGINS"),
  connectTunnelSecretFile: optionalTrimmed(NABLA_CONNECT_TUNNEL_SECRET_FILE_ENV),
  connectDirectMode: optionalTrimmed(NABLA_CONNECT_DIRECT_MODE_ENV),
  providerLoginReads: optionalTrimmed(NABLA_PROVIDER_LOGIN_READS_ENV),
});

const loopbackOrigin = (raw: string): string | undefined => {
  if (!URL.canParse(raw)) return undefined;
  const url = new URL(raw);
  const isOrigin =
    (url.protocol === "http:" || url.protocol === "https:") &&
    url.username === "" &&
    url.password === "" &&
    url.pathname === "/" &&
    url.search === "" &&
    url.hash === "";
  return isOrigin && LOOPBACK_HOSTNAMES.has(url.hostname) ? url.origin : undefined;
};

const make = Effect.gen(function* () {
  const environment = yield* NablaEnvironment;
  const path = yield* Path.Path;
  const refuse = (variable: string, problem: NablaConfigError["problem"]) =>
    Effect.fail(new NablaConfigError({ variable, problem }));
  const absolutePath = (variable: string, value: string | undefined) =>
    value === undefined || path.isAbsolute(value)
      ? Effect.succeed(value)
      : refuse(variable, "not_absolute_path");

  const controlPlaneUrl =
    environment.controlPlaneUrl === undefined
      ? undefined
      : (loopbackOrigin(environment.controlPlaneUrl) ??
        (yield* refuse("NABLA_CONTROL_PLANE_URL", "not_loopback_origin")));
  const connectionId = environment.connectionId ?? DEFAULT_CONNECTION_ID;
  if (!CONNECTION_ID_PATTERN.test(connectionId)) {
    return yield* refuse("NABLA_CONNECTION_ID", "invalid_connection_id");
  }
  const connectionKeyFile = yield* absolutePath(
    "NABLA_CONNECTION_KEY_FILE",
    environment.connectionKeyFile,
  );
  const embedSecretFile = yield* absolutePath(
    "NABLA_EMBED_SECRET_FILE",
    environment.embedSecretFile,
  );
  const agentPollSeconds =
    environment.agentPollSeconds === undefined
      ? DEFAULT_AGENT_POLL_SECONDS
      : /^\d+$/.test(environment.agentPollSeconds)
        ? Number(environment.agentPollSeconds)
        : 0;
  if (agentPollSeconds < 1) {
    return yield* refuse("NABLA_AGENT_POLL_SECONDS", "invalid_poll_seconds");
  }
  const frameAncestors =
    environment.frameAncestors === undefined
      ? DEFAULT_FRAME_ANCESTORS
      : environment.frameAncestors.split(/\s+/u);
  // The list becomes a CSP frame-ancestors value, where these would end the directive.
  if (frameAncestors.some((origin) => /[;,]/u.test(origin))) {
    return yield* refuse("NABLA_FRAME_ANCESTORS", "invalid_frame_ancestor");
  }
  const engineInstance = environment.engineInstance;
  if (engineInstance !== undefined && !ENGINE_INSTANCE_PATTERN.test(engineInstance)) {
    return yield* refuse("NABLA_ENGINE_INSTANCE", "invalid_engine_instance");
  }
  const remote = parseNablaRemoteAccess({
    origin: environment.remoteOrigin,
    logins: environment.remoteLogins,
    frameAncestors: environment.frameAncestors,
    embedSecretFile,
  });
  if (remote.problem !== undefined) {
    const problem: NablaRemoteAccessProblem = remote.problem;
    return yield* refuse(NABLA_REMOTE_ACCESS_PROBLEM_VARIABLE[problem], problem);
  }
  if (remote.loginsEmpty) yield* Effect.logInfo(NABLA_REMOTE_LOGINS_EMPTY_MESSAGE);
  const connectTunnelSecretFile = yield* absolutePath(
    NABLA_CONNECT_TUNNEL_SECRET_FILE_ENV,
    environment.connectTunnelSecretFile,
  );
  const rawConnectDirectMode = environment.connectDirectMode?.toLowerCase() ?? "off";
  if (!(NABLA_CONNECT_DIRECT_MODES as ReadonlyArray<string>).includes(rawConnectDirectMode)) {
    return yield* refuse(NABLA_CONNECT_DIRECT_MODE_ENV, "invalid_connect_direct_mode");
  }
  const connectDirectMode = rawConnectDirectMode as NablaConnectDirectMode;
  // Only validated here. The probes ask `providerLoginReadsAllowed` (packages/shared), the one
  // answer to whether they may read a login, so no config field repeats it.
  const providerLoginReads = environment.providerLoginReads?.toLowerCase() ?? "off";
  if (!(NABLA_PROVIDER_LOGIN_READS_VALUES as ReadonlyArray<string>).includes(providerLoginReads)) {
    return yield* refuse(NABLA_PROVIDER_LOGIN_READS_ENV, "invalid_provider_login_reads");
  }

  return NablaConfig.of({
    configured: controlPlaneUrl !== undefined && connectionKeyFile !== undefined,
    controlPlaneUrl,
    connectionId,
    connectionKeyFile,
    agentPollInterval: Duration.seconds(agentPollSeconds),
    embedSecretFile,
    frameAncestors,
    engineInstance,
    remote: remote.access,
    connectTunnelSecretFile,
    connectDirectMode,
  });
});

export const layer = Layer.effect(NablaConfig, make);

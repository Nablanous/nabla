import * as HostProcess from "./HostProcess.ts";
import {
  ENGINE_ENV_PREFIX,
  LIVE_INSTALL_ENV_PREFIX,
  LIVE_INSTALL_HOME_DIR_NAME,
  LIVE_INSTALL_PORTS,
} from "./nablaIdentity.ts";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";

/** What a live T3 Code server hands its agent shells; none of it may steer the fork. */
const LIVE_INSTALL_ENV_NAMES = [
  "T3CODE_CLI_PATH",
  "T3CODE_THREAD_ID",
  "T3CODE_DESKTOP_HOST_SCOPE",
  "T3CODE_HOME",
  "T3CODE_PORT",
  "T3CODE_HOST",
  "T3CODE_LAN",
] as const;

/**
 * The dev runner lists here the variables it set for the server it starts. The server deletes
 * the marker at entry, so nothing the server starts inherits the exemption.
 */
export const DEV_RUNNER_HANDOFF_ENV = "NABLA_ENGINE_DEV_HANDOFF";
/** Only the engine's own names can be handed off; the live install's are always dropped. */
const HANDOFF_NAMES: ReadonlySet<string> = new Set(
  ["HOME", "PORT", "HOST"].map((suffix) => `${ENGINE_ENV_PREFIX}${suffix}`),
);
/** The same seven names under the engine's own prefix, which an engine agent's shell hands on. */
const SCRUBBED_ENV_NAMES: ReadonlyArray<string> = [
  ...new Set([
    ...LIVE_INSTALL_ENV_NAMES,
    ...LIVE_INSTALL_ENV_NAMES.map(
      (name) => `${ENGINE_ENV_PREFIX}${name.slice(LIVE_INSTALL_ENV_PREFIX.length)}`,
    ),
  ]),
];

/** Deletes the inherited names in place and returns the ones it removed. */
export function scrubInheritedEnvironment(env: NodeJS.ProcessEnv): ReadonlyArray<string> {
  const handedOff = new Set(
    (env[DEV_RUNNER_HANDOFF_ENV] ?? "")
      .split(",")
      .map((name) => name.trim())
      .filter((name) => HANDOFF_NAMES.has(name)),
  );
  delete env[DEV_RUNNER_HANDOFF_ENV];
  const removed: Array<string> = [];
  for (const name of SCRUBBED_ENV_NAMES) {
    if (handedOff.has(name) || env[name] === undefined) continue;
    delete env[name];
    removed.push(name);
  }
  return removed;
}

export class LiveInstallHomeRefusedError extends Schema.TaggedError<LiveInstallHomeRefusedError>()(
  "LiveInstallHomeRefusedError",
  { baseDir: Schema.String, liveHome: Schema.String },
) {
  override get message(): string {
    return `Refusing to start: ${this.baseDir} is the live T3 Code home ${this.liveHome} or inside it. Choose a Nabla engine home with --base-dir (server) or --home-dir (dev runner).`;
  }
}

export class LiveInstallPortRefusedError extends Schema.TaggedError<LiveInstallPortRefusedError>()(
  "LiveInstallPortRefusedError",
  { port: Schema.Number },
) {
  override get message(): string {
    return `Refusing to start on port ${this.port}: the live T3 Code install uses ports ${LIVE_INSTALL_PORTS.join(" and ")}. Choose another --port.`;
  }
}

// The enclosing guard owns the span; this runs a few times per startup.
const canonicalPath = Effect.fnUntraced(function* (target: string) {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  // A home that does not exist yet resolves through its nearest existing ancestor.
  const missing: Array<string> = [];
  let existing = path.resolve(target);
  for (;;) {
    const real = yield* fileSystem.realPath(existing).pipe(Effect.option);
    if (Option.isSome(real)) return path.join(real.value, ...[...missing].reverse());
    const parent = path.dirname(existing);
    if (parent === existing) return path.resolve(target);
    missing.push(path.basename(existing));
    existing = parent;
  }
});

/**
 * Refuses the live install's home (`<OS user home>/.t3`, or anything inside it, also through
 * links) and its ports. The lexical check runs first so a refused home is never touched.
 */
export const assertNotLiveInstall = Effect.fn("nablaLiveInstallGuard.assertNotLiveInstall")(
  function* (input: { readonly baseDir: string; readonly port: number | undefined }) {
    if (input.port !== undefined && LIVE_INSTALL_PORTS.includes(input.port)) {
      return yield* new LiveInstallPortRefusedError({ port: input.port });
    }
    const path = yield* Path.Path;
    const platform = yield* HostProcess.Platform;
    const homeDirectory = yield* HostProcess.HomeDirectory;
    const foldCase = platform === "win32" || platform === "darwin";
    const comparable = (value: string) => {
      const resolved = path.resolve(value);
      const trimmed =
        resolved.length > 1 && resolved.endsWith(path.sep) ? resolved.slice(0, -1) : resolved;
      return foldCase ? trimmed.toLowerCase() : trimmed;
    };
    const liveHome = path.join(homeDirectory, LIVE_INSTALL_HOME_DIR_NAME);
    const insideLiveHome = (candidate: string, live: string) => {
      const child = comparable(candidate);
      const parent = comparable(live);
      return child === parent || child.startsWith(`${parent}${path.sep}`);
    };
    const refuse = () => new LiveInstallHomeRefusedError({ baseDir: input.baseDir, liveHome });

    const liveHomes = [
      liveHome,
      path.join(yield* canonicalPath(homeDirectory), LIVE_INSTALL_HOME_DIR_NAME),
    ];
    if (liveHomes.some((live) => insideLiveHome(input.baseDir, live))) return yield* refuse();
    const canonicalBaseDir = yield* canonicalPath(input.baseDir);
    if (liveHomes.some((live) => insideLiveHome(canonicalBaseDir, live))) return yield* refuse();
  },
);

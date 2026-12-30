import { resolveProviderProbeTimeoutMs } from "@nabla-engine/provider-core/server/snapshotProbe";
// One OpenCode 2 process serves all directories; share it across instance threads.
import type { OpenCodeClient } from "@opencode/client/effect";
import * as Context from "effect/Context";
import * as SecureRandom from "effect/crypto/SecureRandom";
import * as Effect from "effect/Effect";
import * as Base64Url from "effect/encoding/Base64Url";
import * as P from "effect/Predicate";
import * as PubSub from "effect/PubSub";
import * as Redacted from "effect/Redacted";
import * as Stream from "effect/Stream";
import * as HttpClientError from "effect/http/HttpClientError";

import type * as ProviderHost from "@nabla-engine/provider-core/server/ProviderHost";
import * as OpenCodeRuntime from "../OpenCodeRuntime.ts";
import * as OpenCodeServerOwner from "../OpenCodeServerOwner.ts";
import * as NablaFolders from "../nablaFolders.ts";
import * as OpenCode2Client from "./OpenCode2Client.ts";

const INFO_TIMEOUT_MS = 5_000;

export interface OpenCode2Connection extends OpenCode2Client.OpenCode2Api {
  readonly url: string;
  readonly version: string;
  readonly external: boolean;
  /** Only owned processes have an authoritative lifetime signal. */
  readonly processExit?: Effect.Effect<void>;
  /** Nabla: comes before a chat runs in a folder, and before a folder's lists are read. */
  readonly enter?: NablaFolders.Enter;
  /** Nabla: `events` with those of the server that leaves a project's settings out. */
  readonly allEvents?: OpenCode2Client.OpenCode2Api["events"];
}

export class OpenCode2Server extends Context.Service<
  OpenCode2Server,
  {
    readonly withConnection: <A, E, R>(
      use: (connection: OpenCode2Connection) => Effect.Effect<A, E, R>,
    ) => Effect.Effect<A, E | OpenCodeRuntime.OpenCodeRuntimeError, R>;
    /** Drops a configured server's verified connection, so the next use reads its version again. */
    readonly forget: Effect.Effect<void>;
    /** Each newly verified connection; borrowing a running server publishes nothing. */
    readonly connections: Stream.Stream<OpenCode2Connection>;
  }
>()("@nabla-engine/provider-opencode/server/v2/OpenCode2Server") {}

/**
 * OpenCode 2 always requires one and prints a generated one to stdout
 * otherwise, so Nabla supplies its own and keeps it in memory.
 */
const generatePassword = Effect.gen(function* () {
  const random = yield* SecureRandom.SecureRandom;
  const bytes = yield* random.randomBytes(32);
  return Redacted.make(Base64Url.encode(bytes), { label: "OPENCODE_PASSWORD" });
});

/** OPENCODE_PASSWORD overrides OPENCODE_SERVER_PASSWORD; drop the inherited 1.x variable. */
export const serverEnvironment = (
  environment: NodeJS.ProcessEnv,
  password: Redacted.Redacted,
): NodeJS.ProcessEnv => {
  const { OPENCODE_SERVER_PASSWORD: _inherited, ...rest } = environment;
  return { ...rest, OPENCODE_PASSWORD: Redacted.value(password) };
};

export const httpFailureOf = (cause: unknown): HttpClientError.HttpClientError | undefined => {
  if (HttpClientError.isHttpClientError(cause)) return cause;
  if (
    P.isTagged(cause, "ClientError") &&
    P.hasProperty(cause, "cause") &&
    HttpClientError.isHttpClientError(cause.cause)
  ) {
    return cause.cause;
  }
  return undefined;
};

// Empty 401s still reject passwords; undecodable 2xx may be 1.x HTML, not OpenCode 2.
const describeInfoFailure = (cause: unknown) => {
  const failure = httpFailureOf(cause);
  if (failure?.reason._tag === "TransportError") {
    return "Could not reach the OpenCode server.";
  }
  const status = failure?.response?.status;
  if (status === 401) return "The OpenCode server rejected the server password.";
  if (status !== undefined && (status < 200 || status >= 300)) {
    return `The OpenCode server returned HTTP ${status}.`;
  }
  return "The server is not an OpenCode 2 server.";
};

/** Only server info proves readiness; keep credential-bearing failure details out of client text. */
export const verifyServer = (client: OpenCodeClient, environment?: NodeJS.ProcessEnv) =>
  client.server.info().pipe(
    Effect.timeoutOrElse({
      duration: resolveProviderProbeTimeoutMs("opencode", INFO_TIMEOUT_MS, environment),
      orElse: () =>
        Effect.fail(
          new OpenCodeRuntime.OpenCodeRuntimeError({
            operation: "server.info",
            detail: "Timed out waiting for the OpenCode server.",
          }),
        ),
    }),
    Effect.catchTags({
      UnauthorizedError: (cause) =>
        Effect.fail(
          new OpenCodeRuntime.OpenCodeRuntimeError({
            operation: "server.info",
            detail: "The OpenCode server rejected the server password.",
            cause,
          }),
        ),
    }),
    Effect.mapError((cause) =>
      OpenCodeRuntime.isOpenCodeRuntimeError(cause)
        ? cause
        : new OpenCodeRuntime.OpenCodeRuntimeError({
            operation: "server.info",
            detail: describeInfoFailure(cause),
            cause,
          }),
    ),
    Effect.map((info) => info.version),
  );

/** Nabla: the server that leaves every project's settings out. It starts when it is first needed. */
const secondServer = Effect.fn("OpenCode2Server.secondServer")(function* (input: {
  readonly binaryPath: string;
  readonly directory: string;
  readonly environment: NodeJS.ProcessEnv;
  readonly connect: (
    url: string,
  ) => Effect.Effect<OpenCode2Connection, OpenCodeRuntime.OpenCodeRuntimeError>;
}) {
  let verified: OpenCode2Connection | undefined;
  let lent: OpenCodeRuntime.OpenCodeServerProcess | undefined;
  const owner = yield* OpenCodeServerOwner.make({
    binaryPath: input.binaryPath,
    directory: input.directory,
    environment: input.environment,
    verify: (url) =>
      input.connect(url).pipe(
        Effect.tap((connection) =>
          Effect.sync(() => {
            verified = connection;
          }),
        ),
        Effect.map((connection) => connection.version),
      ),
  });
  const second: NablaFolders.SecondServer = {
    use: (use) =>
      owner.withServer((server) => {
        if (verified?.url !== server.url) {
          return Effect.die(new Error("OpenCode 2 server was lent before verification."));
        }
        lent = server;
        return use({ url: server.url, api: verified });
      }),
    running: Effect.suspend(() =>
      lent === undefined || verified?.url !== lent.url
        ? Effect.undefined
        : Effect.map(lent.isRunning, (runs) =>
            runs && verified !== undefined ? { url: verified.url, api: verified } : undefined,
          ),
    ),
  };
  return second;
});

export const make = Effect.fn("OpenCode2Server.make")(function* (input: {
  readonly binaryPath: string;
  readonly serverUrl: string;
  readonly serverPassword: string;
  readonly directory: string;
  readonly environment: NodeJS.ProcessEnv;
  /** Nabla: without it the server reads the settings of every folder, as upstream. */
  readonly folderTrust?: ProviderHost.NablaFolderTrustShape;
}) {
  const opencode = yield* OpenCode2Client.OpenCode2Client;
  const { folderTrust } = input;
  const foldersWith = (second: NablaFolders.SecondServer | undefined) =>
    folderTrust === undefined
      ? Effect.undefined
      : NablaFolders.make({
          trust: folderTrust,
          ownFolder: input.directory,
          environment: input.environment,
          second,
        });
  const connectTo = Effect.fn("OpenCode2Server.connectTo")(function* (
    url: string,
    password: Redacted.Redacted,
    external: boolean,
    folders?: Effect.Success<ReturnType<typeof foldersWith>>,
  ) {
    const api = yield* opencode.connect({
      baseUrl: url,
      password,
      ...(folders === undefined ? {} : { through: folders.through }),
    });
    const version = yield* verifyServer(api.client, input.environment);
    return {
      ...api,
      url,
      version,
      external,
      ...folders?.on({ url, api }),
    } satisfies OpenCode2Connection;
  });
  let latest: OpenCode2Connection | undefined;
  const verified = yield* Effect.acquireRelease(
    PubSub.unbounded<OpenCode2Connection>(),
    PubSub.shutdown,
  );
  const connections = Stream.fromPubSub(verified);
  const remember = (connection: OpenCode2Connection) =>
    Effect.suspend(() => {
      latest = connection;
      return PubSub.publish(verified, connection);
    }).pipe(Effect.as(connection.version));

  const serverUrl = input.serverUrl.trim();
  if (serverUrl.length > 0) {
    const connect = connectTo(
      serverUrl,
      Redacted.make(input.serverPassword),
      true,
      yield* foldersWith(undefined),
    ).pipe(Effect.tap(remember));
    return OpenCode2Server.of({
      withConnection: Effect.fn("OpenCode2Server.withConnection")(function (use) {
        return Effect.suspend(() => (latest === undefined ? connect : Effect.succeed(latest))).pipe(
          Effect.flatMap(use),
        );
      }),
      forget: Effect.sync(() => {
        latest = undefined;
      }),
      connections,
    });
  }

  const password = yield* generatePassword;
  const folders =
    folderTrust === undefined
      ? undefined
      : yield* foldersWith(
          yield* secondServer({
            binaryPath: input.binaryPath,
            directory: input.directory,
            environment: serverEnvironment(
              NablaFolders.withoutProjectEnvironment(input.environment),
              password,
            ),
            connect: (url) => connectTo(url, password, false),
          }),
        );
  const owner = yield* OpenCodeServerOwner.make({
    binaryPath: input.binaryPath,
    directory: input.directory,
    environment: serverEnvironment(
      folders === undefined ? input.environment : NablaFolders.usualEnvironment(input.environment),
      password,
    ),
    verify: (url) => connectTo(url, password, false, folders).pipe(Effect.flatMap(remember)),
  });
  return OpenCode2Server.of({
    withConnection: Effect.fn("OpenCode2Server.withConnection")(function (use) {
      return owner.withServer((server) =>
        latest?.url === server.url
          ? use({ ...latest, processExit: server.exitCode.pipe(Effect.asVoid) })
          : Effect.die(new Error("OpenCode 2 server was lent before verification.")),
      );
    }),
    forget: Effect.void,
    connections,
  });
});

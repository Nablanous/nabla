import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Effect from "effect/Effect";
import { HttpServer } from "effect/http";

import * as ServerConfig from "../config.ts";
import { resolveHeadlessConnectionString, resolveListeningHost } from "../startupAccess.ts";
import { embedSecretFileConfig } from "./NablaConfig.ts";

const listeningPort = (address: unknown, fallback: number): number =>
  typeof address === "object" &&
  address !== null &&
  "port" in address &&
  typeof address.port === "number"
    ? address.port
    : fallback;

// Unreadable config counts as embedded: printing no credential is the safe side.
const embeddedByNabla = Effect.gen(function* () {
  return (yield* embedSecretFileConfig) !== undefined;
}).pipe(Effect.orElseSucceed(() => true));

const embeddedReadyOutput = Effect.gen(function* () {
  const serverConfig = yield* ServerConfig.ServerConfig;
  const httpServer = yield* HttpServer.HttpServer;
  const platform = yield* HostProcess.Platform;
  const connectionString = resolveHeadlessConnectionString(
    resolveListeningHost(httpServer.address, serverConfig.host),
    listeningPort(httpServer.address, serverConfig.port),
    { privateNetworkOnly: serverConfig.privateNetworkOnly, platform },
  );
  return [
    "Nabla chat engine is ready.",
    `Connection string: ${connectionString}`,
    "No pairing token was issued: Nabla's Chat tab signs in with embed tickets.",
    "",
  ].join("\n");
});

/**
 * What headless `serve` prints at startup (interface section 6). An engine Nabla embeds never
 * runs `upstream`, so it mints no administrative pairing credential, URL or QR code.
 */
export const headlessServeOutput = Effect.fn("embeddedServe.headlessServeOutput")(function* <E, R>(
  upstream: Effect.Effect<string, E, R>,
) {
  if (yield* embeddedByNabla) return yield* embeddedReadyOutput;
  return yield* upstream;
});

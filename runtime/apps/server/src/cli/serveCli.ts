import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeRuntime from "@effect/platform-node/NodeRuntime";
import * as NodeServices from "@effect/platform-node/NodeServices";
import * as NetService from "@nabla-engine/shared/Net";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import { Command } from "effect/cli";

import packageJson from "../../package.json" with { type: "json" };
import { extendConnectionAttemptTimeout, keepOutboundFetchOnHttp1 } from "../outboundHttp.ts";
import { serveCommand } from "./server.ts";

export const layerCliRuntime = Layer.mergeAll(
  NodeServices.layer,
  NodeCrypto.layer,
  NetService.layer,
);

/** `nabla-engine serve` without the other subcommands' module graph (see `isServeFastPathArgs`). */
export function runServeCli() {
  extendConnectionAttemptTimeout();
  keepOutboundFetchOnHttp1();
  Command.run(Command.make("nabla-engine").pipe(Command.withSubcommands([serveCommand])), {
    version: packageJson.version,
  }).pipe(Effect.scoped, Effect.provide(layerCliRuntime), NodeRuntime.runMain);
}

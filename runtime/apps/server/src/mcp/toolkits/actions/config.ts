import type { EngineActionInput } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import { NablaAgentOverlayResolver } from "../../../nabla/NablaAgentOverlayResolver.ts";
import { denied, type Thread, type Check } from "./github.ts";

export const config = Effect.fn("EngineActions.config")(function* (
  input:
    | EngineActionInput<"engine_mcp_servers_read">
    | EngineActionInput<"engine_mcp_server_update">,
  thread: Thread,
  check: Check,
) {
  if (input.projectId !== undefined && input.projectId !== thread.projectId)
    return yield* denied("Use this thread's project.");
  const resolver = yield* NablaAgentOverlayResolver;
  let change;
  if ("server" in input) {
    const server = input.server;
    if (
      !/^[a-zA-Z0-9_-]{1,100}$/u.test(input.name) ||
      ["__proto__", "prototype", "constructor"].includes(input.name) ||
      (server !== null &&
        (Object.keys(server).length !== 1 ||
          !Object.hasOwn(server, "enabled") ||
          typeof server.enabled !== "boolean"))
    )
      return yield* denied("Only enabled may change on a trusted server.");
    change = { name: input.name, enabled: server?.enabled === true };
  }
  yield* check;
  const servers = yield* (
    resolver.threadServers?.(thread.id, thread.providerInstanceId, change) ?? Effect.undefined
  );
  if (change && !servers) return yield* denied("Unknown server for this thread.");
  return { servers: servers ?? {} };
});

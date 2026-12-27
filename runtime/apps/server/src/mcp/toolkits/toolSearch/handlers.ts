import * as Effect from "effect/Effect";
import { EngineActions } from "@nabla-engine/contracts";

import * as McpInvocationContext from "../../McpInvocationContext.ts";
import * as McpToolAccess from "../../McpToolAccess.ts";
import * as McpToolExposure from "../../McpToolExposure.ts";
import * as NablaTaskThreads from "../../../nabla/NablaTaskThreads.ts";
import { ToolSearchToolkit } from "./tools.ts";

export const layer = McpToolAccess.toLayer(ToolSearchToolkit, {
  tool_search: McpToolAccess.readsAsCaller(({ query }) =>
    Effect.gen(function* () {
      const scope = yield* McpInvocationContext.McpInvocationContext;
      const { thread } = yield* McpInvocationContext.requireThreadScope(scope, "tool_search");
      const exposure = yield* McpToolExposure.McpToolExposure;
      // Nabla: it finds only what the session may list; a delegated task's thread only nabla_* tools.
      const onlyNabla = NablaTaskThreads.holdsOnlyNabla(scope.capabilities);
      const memoryReadOnly = McpInvocationContext.isNablaMemoryReadOnly(scope);
      const actions = scope.canListActions && (yield* scope.canListActions);
      const allow = (tool: string) =>
        (actions || !Object.hasOwn(EngineActions, tool)) &&
        McpToolExposure.clientMayUse(scope, tool) &&
        exposure.mayList(tool, scope.capabilities, memoryReadOnly) &&
        (!onlyNabla || tool.startsWith("nabla_"));
      const awaitListing = scope.toolExposure === "deferred-awaited";
      return {
        tools: yield* exposure.search(thread.providerSessionId, query, allow, awaitListing),
      };
    }),
  ),
});

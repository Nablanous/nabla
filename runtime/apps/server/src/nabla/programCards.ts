import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";
import { McpSchema } from "effect/ai";

import * as McpInvocationContext from "../mcp/McpInvocationContext.ts";
import { toolOutcome } from "../telemetry/ProviderDimensions.ts";

// Capture the server's sessions at registration and the authenticated caller at invocation.
export const programCardRecorder = Effect.gen(function* () {
  const sessions = Option.getOrUndefined(
    yield* Effect.serviceOption(McpProviderSessions.McpProviderSessions),
  );
  return (
    name: string,
    input: unknown,
    result: McpSchema.CallToolResult | McpSchema.InputRequired,
  ) => {
    if (
      !sessions ||
      !McpProviderSessions.CARD_RESULT_TOOLS.has(name) ||
      result instanceof McpSchema.InputRequired ||
      toolOutcome(result).outcome !== "ok"
    )
      return Effect.void;
    return Effect.gen(function* () {
      const caller = Option.getOrUndefined(
        yield* Effect.serviceOption(McpInvocationContext.McpInvocationContext),
      )?.thread;
      if (caller) yield* sessions.recordCardResult(caller, name, input, result.structuredContent);
    });
  };
});

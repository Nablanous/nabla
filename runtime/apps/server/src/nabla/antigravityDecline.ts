/**
 * Antigravity ends its turn without a word when a request is declined. On Claude Code and Codex a
 * "no" only drops that one step, so the same session gets one more prompt and goes on from there.
 */
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import type * as AcpSessionRuntime from "@nabla-engine/provider-acp/server/AcpSessionRuntime";
import * as Effect from "effect/Effect";

export const AFTER_DECLINE_PROMPT =
  "That request was declined. Carry on without it, and say so if the work needs it.";

/** A rule can decline by itself, so a model that asks for the same thing again and again must end. */
const MAX_FOLLOW_UPS = 10;

/** Updates that mean the agent went on by itself after the answer. */
const NEW_WORK: ReadonlySet<string> = new Set([
  "agent_message_chunk",
  "agent_thought_chunk",
  "tool_call",
]);

type Runtime = AcpSessionRuntime.AcpSessionRuntime["Service"];
type Parts = Pick<Runtime, "prompt" | "cancel" | "handleRequestPermission" | "handleSessionUpdate">;

function addUsage(before: EffectAcpSchema.Usage, after: EffectAcpSchema.Usage) {
  const sum = (key: "thoughtTokens" | "cachedReadTokens" | "cachedWriteTokens") =>
    before[key] == null && after[key] == null
      ? {}
      : { [key]: (before[key] ?? 0) + (after[key] ?? 0) };
  return {
    totalTokens: before.totalTokens + after.totalTokens,
    inputTokens: before.inputTokens + after.inputTokens,
    outputTokens: before.outputTokens + after.outputTokens,
    ...sum("thoughtTokens"),
    ...sum("cachedReadTokens"),
    ...sum("cachedWriteTokens"),
  } satisfies EffectAcpSchema.Usage;
}

/** The parts of a session a declined request touches; the caller spreads them over the rest. */
export function continueAfterDecline(runtime: Parts): Parts {
  let turn = { declined: false, stopped: false };
  return {
    prompt: (payload, options) =>
      Effect.suspend(() => {
        const mine = { declined: false, stopped: false };
        turn = mine;
        const send = (request: typeof payload, left: number): ReturnType<Runtime["prompt"]> =>
          runtime.prompt(request, options).pipe(
            Effect.flatMap((ended) => {
              if (!mine.declined || mine.stopped || left === 0 || ended.stopReason !== "end_turn")
                return Effect.succeed(ended);
              mine.declined = false;
              return send(
                { prompt: [{ type: "text", text: AFTER_DECLINE_PROMPT }] },
                left - 1,
              ).pipe(
                Effect.map((next) =>
                  ended.usage && next.usage
                    ? { ...next, usage: addUsage(ended.usage, next.usage) }
                    : next,
                ),
              );
            }),
          );
        return send(payload, MAX_FOLLOW_UPS);
      }),
    cancel: Effect.suspend(() => {
      turn.stopped = true;
      return runtime.cancel;
    }),
    handleRequestPermission: (handler) =>
      runtime.handleRequestPermission((request, context) => {
        const asked = turn;
        return handler(request, context).pipe(
          Effect.tap(({ outcome }) =>
            Effect.sync(() => {
              if (outcome.outcome !== "selected") return;
              const chosen = request.options.find(({ optionId }) => optionId === outcome.optionId);
              if (chosen?.kind.startsWith("reject") === true) asked.declined = true;
            }),
          ),
        );
      }),
    handleSessionUpdate: (handler) =>
      runtime.handleSessionUpdate((notification) => {
        if (NEW_WORK.has(notification.update.sessionUpdate)) turn.declined = false;
        return handler(notification);
      }),
  };
}

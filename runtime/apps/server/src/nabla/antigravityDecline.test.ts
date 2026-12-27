import { describe, expect, it } from "@effect/vitest";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import * as Effect from "effect/Effect";

import { AFTER_DECLINE_PROMPT, continueAfterDecline } from "./antigravityDecline.ts";

type Parts = Parameters<typeof continueAfterDecline>[0];
type PermissionHandler = Parameters<Parts["handleRequestPermission"]>[0];
type UpdateHandler = Parameters<Parts["handleSessionUpdate"]>[0];

const OPTIONS = [
  { optionId: "allow", name: "Allow", kind: "allow_once" as const },
  { optionId: "deny", name: "Deny", kind: "reject_once" as const },
];

/** A session whose every prompt runs `steps[n]` and then ends, as agy ends a turn on a refusal. */
const session = Effect.fnUntraced(function* (
  answer: EffectAcpSchema.RequestPermissionResponse["outcome"],
  ...steps: ReadonlyArray<ReadonlyArray<"ask" | "text" | "stop">>
) {
  const prompts: Array<string> = [];
  let ask: PermissionHandler | undefined;
  let update: UpdateHandler | undefined;
  const parts: Parts = continueAfterDecline({
    prompt: ({ prompt }) =>
      Effect.gen(function* () {
        const [first] = prompt;
        prompts.push(first?.type === "text" ? first.text : "");
        for (const step of steps[Math.min(prompts.length, steps.length) - 1] ?? []) {
          if (step === "stop") yield* parts.cancel;
          else if (step === "ask")
            yield* ask!(
              {
                sessionId: "session-1",
                toolCall: { toolCallId: "call-1", title: "git push" },
                options: OPTIONS,
              },
              { requestId: "request-1", method: "session/request_permission" },
            );
          else
            yield* update!({
              sessionId: "session-1",
              update: {
                sessionUpdate: "agent_message_chunk",
                content: { type: "text", text: "Here is the rest." },
              },
            });
        }
        return {
          stopReason: "end_turn" as const,
          usage: { totalTokens: 12, inputTokens: 10, outputTokens: 2, cachedReadTokens: 5 },
        };
      }),
    cancel: Effect.void,
    handleRequestPermission: (handler) =>
      Effect.sync(() => {
        ask = handler;
      }),
    handleSessionUpdate: (handler) =>
      Effect.sync(() => {
        update = handler;
      }),
  });
  yield* parts.handleRequestPermission(() => Effect.succeed({ outcome: answer }));
  yield* parts.handleSessionUpdate(() => Effect.void);
  const ended = yield* parts.prompt({ prompt: [{ type: "text", text: "Ship it" }] });
  return { prompts, ended };
});

const DECLINED = { outcome: "selected", optionId: "deny" } as const;

describe("a declined request on Antigravity", () => {
  it.effect("goes on without it, and counts both prompts as one turn", () =>
    Effect.gen(function* () {
      const { prompts, ended } = yield* session(DECLINED, ["ask"], ["text"]);
      expect(prompts).toEqual(["Ship it", AFTER_DECLINE_PROMPT]);
      expect(ended).toEqual({
        stopReason: "end_turn",
        usage: { totalTokens: 24, inputTokens: 20, outputTokens: 4, cachedReadTokens: 10 },
      });
    }),
  );

  it.effect("says nothing when the agent went on by itself", () =>
    Effect.gen(function* () {
      expect((yield* session(DECLINED, ["ask", "text"])).prompts).toEqual(["Ship it"]);
    }),
  );

  it.effect("stays stopped after Stop, and after an approval or a cancelled card", () =>
    Effect.gen(function* () {
      expect((yield* session(DECLINED, ["ask", "stop"])).prompts).toEqual(["Ship it"]);
      expect((yield* session({ outcome: "selected", optionId: "allow" }, ["ask"])).prompts).toEqual(
        ["Ship it"],
      );
      expect((yield* session({ outcome: "cancelled" }, ["ask"])).prompts).toEqual(["Ship it"]);
    }),
  );

  it.effect("ends with an agent that only asks again", () =>
    Effect.gen(function* () {
      expect((yield* session(DECLINED, ["ask"])).prompts).toHaveLength(11);
    }),
  );
});

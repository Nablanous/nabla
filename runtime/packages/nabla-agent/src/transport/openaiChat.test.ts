// @effect-diagnostics nodeBuiltinImport:off - fixtures are read from disk.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

import * as Effect from "effect/Effect";
import * as Result from "effect/Result";
import * as Stream from "effect/Stream";
import { assert, describe, it } from "@effect/vitest";

import { NablaErrorCode } from "../errors.ts";
import { STREAM_DONE } from "../model/ModelChannel.ts";
import {
  classifyEndpointError,
  decodeOpenAiChatStream,
  makeOpenAiChatDecoder,
  type ModelEvent,
} from "./openaiChat.ts";

/** Fixtures are raw Ollama 0.40.16 `/v1/chat/completions` SSE recordings, `[DONE]` included. */
const fixturePayloads = (name: string): ReadonlyArray<string> =>
  NodeFS.readFileSync(NodePath.join(import.meta.dirname, "fixtures", name), "utf8")
    .split("\n")
    .filter((line) => line.startsWith("data: "))
    .map((line) => line.slice("data: ".length));

const decode = (payloads: ReadonlyArray<string>) =>
  Stream.runCollect(decodeOpenAiChatStream(Stream.fromArray(payloads)));

const summarize = (events: ReadonlyArray<ModelEvent>) => ({
  text: events.flatMap((event) => (event.type === "text_delta" ? [event.text] : [])).join(""),
  reasoning: events
    .flatMap((event) => (event.type === "reasoning_delta" ? [event.text] : []))
    .join(""),
  toolCalls: events.flatMap((event) =>
    event.type === "tool_call"
      ? [{ index: event.index, id: event.id, name: event.name, args: event.argumentsText }]
      : [],
  ),
  tail: events
    .filter(
      (event) => event.type === "tool_call" || event.type === "finish" || event.type === "usage",
    )
    .map((event) => event.type),
  usage: events.flatMap((event) =>
    event.type === "usage" ? [[event.promptTokens, event.completionTokens, event.totalTokens]] : [],
  ),
  finish: events.flatMap((event) => (event.type === "finish" ? [event.reason] : [])),
});

const chunk = (delta: unknown, finishReason: string | null = null) =>
  JSON.stringify({ choices: [{ index: 0, delta, finish_reason: finishReason }] });
const USAGE = JSON.stringify({
  choices: [],
  usage: { prompt_tokens: 20, completion_tokens: 8, total_tokens: 28 },
});
const call = (index: number, id: string) =>
  chunk({
    tool_calls: [
      { index, id, type: "function", function: { name: "cad__extrude", arguments: "{}" } },
    ],
  });

describe("openai_chat transport", () => {
  it.effect("assembles recorded Ollama streams", () =>
    Effect.gen(function* () {
      const plain = summarize(yield* decode(fixturePayloads("granite4_3b_v1default.plain.sse")));
      assert.strictEqual(plain.text.length, 420);
      assert.isTrue(plain.text.startsWith("A fillet in CAD (Computer-Aided Design) is a rounded"));
      assert.deepStrictEqual(plain.toolCalls, []);
      assert.deepStrictEqual(plain.tail, ["finish", "usage"]);
      assert.deepStrictEqual(plain.usage, [[43, 82, 125]]);
      assert.deepStrictEqual(plain.finish, ["stop"]);

      const single = summarize(
        yield* decode(fixturePayloads("granite4_3b_v1default.tool_single.sse")),
      );
      assert.deepStrictEqual(single.toolCalls, [
        {
          index: 0,
          id: "call_s1v3qbti",
          name: "get_weather",
          args: '{"city":"Seoul","unit":"celsius"}',
        },
      ]);
      assert.deepStrictEqual(single.tail, ["tool_call", "finish", "usage"]);
      assert.deepStrictEqual(single.usage, [[190, 37, 227]]);
      assert.deepStrictEqual(single.finish, ["tool_calls"]);

      const final = summarize(
        yield* decode(fixturePayloads("granite4_3b_v1default.tool_result_final.sse")),
      );
      // granite puts a no-break space between the number and the unit.
      assert.strictEqual(
        final.text.replace(/\s/g, " "),
        "The current weather in Seoul is **17 °C** with cloudy conditions.",
      );
      assert.deepStrictEqual(final.usage, [[248, 17, 265]]);
    }),
  );

  it.effect("keeps qwen3 reasoning apart from the answer and orders parallel calls", () =>
    Effect.gen(function* () {
      const parallel = summarize(
        yield* decode(fixturePayloads("qwen3_4b_v1default_e.parallel_turn0.sse")),
      );
      assert.strictEqual(parallel.text, "");
      assert.strictEqual(parallel.reasoning.length, 3363);
      assert.isTrue(parallel.reasoning.startsWith("Okay, the user is asking for the weather"));
      assert.deepStrictEqual(parallel.toolCalls, [
        {
          index: 0,
          id: "call_jz2ygnu6",
          name: "get_weather",
          args: '{"city":"Seoul","unit":"celsius"}',
        },
        {
          index: 1,
          id: "call_ftpknyct",
          name: "get_weather",
          args: '{"city":"Tokyo","unit":"celsius"}',
        },
      ]);
      assert.deepStrictEqual(parallel.tail, ["tool_call", "tool_call", "finish", "usage"]);
      assert.deepStrictEqual(parallel.usage, [[160, 851, 1011]]);

      const events = yield* decode(fixturePayloads("qwen3_4b_v1default.tool_result_final.sse"));
      const answer = summarize(events);
      assert.strictEqual(answer.reasoning.length, 982);
      assert.strictEqual(
        answer.text,
        "The current weather in Seoul is cloudy with a temperature of 17°C.",
      );
      const firstText = events.findIndex((event) => event.type === "text_delta");
      const lastReasoning = events.findLastIndex((event) => event.type === "reasoning_delta");
      assert.isTrue(lastReasoning < firstText);
    }),
  );

  it.effect("joins tool call fragments by index", () =>
    Effect.gen(function* () {
      const events = yield* decode([
        chunk({ role: "assistant", reasoning_content: "Need two extrusions." }),
        chunk({
          tool_calls: [
            {
              index: 0,
              id: "call_a",
              type: "function",
              function: { name: "extrude", arguments: "" },
            },
          ],
        }),
        chunk({ tool_calls: [{ index: 0, function: { arguments: '{"dista' } }] }),
        chunk({
          tool_calls: [
            { index: 1, id: "call_b", function: { name: "fillet", arguments: '{"radius' } },
          ],
        }),
        // A fragment may repeat its call's id and name; only a different one breaks the call.
        chunk({
          tool_calls: [
            { index: 0, id: "call_a", function: { name: "extrude", arguments: 'nce_mm": 5}' } },
          ],
        }),
        chunk({ tool_calls: [{ index: 1, function: { arguments: '_mm": 2.5}' } }] }),
        chunk({}, "tool_calls"),
        JSON.stringify({
          choices: [],
          usage: { prompt_tokens: 10, completion_tokens: 4, total_tokens: 14 },
          timings: { predicted_n: 4 },
        }),
        STREAM_DONE,
      ]);
      const summary = summarize(events);
      assert.strictEqual(summary.reasoning, "Need two extrusions.");
      assert.deepStrictEqual(summary.toolCalls, [
        { index: 0, id: "call_a", name: "extrude", args: '{"distance_mm": 5}' },
        { index: 1, id: "call_b", name: "fillet", args: '{"radius_mm": 2.5}' },
      ]);
      assert.deepStrictEqual(summary.usage, [[10, 4, 14]]);

      // Ollama's own endpoint sends the arguments as an object.
      const whole = summarize(
        yield* decode([
          chunk({
            tool_calls: [
              {
                index: 0,
                id: "call_b",
                function: { name: "list_bodies", arguments: { all: true } },
              },
            ],
          }),
          chunk({}, "tool_calls"),
          USAGE,
          STREAM_DONE,
        ]),
      );
      assert.deepStrictEqual(whole.toolCalls, [
        { index: 0, id: "call_b", name: "list_bodies", args: '{"all":true}' },
      ]);
    }),
  );

  it.effect("fails with a typed error on chunks it cannot read", () =>
    Effect.gen(function* () {
      const cases: ReadonlyArray<readonly [ReadonlyArray<string>, string]> = [
        [["{not json"], NablaErrorCode.modelStreamMalformed],
        [[JSON.stringify({ choices: { index: 0 } })], NablaErrorCode.modelStreamMalformed],
        [[chunk({ content: 42 })], NablaErrorCode.modelStreamMalformed],
        [
          [chunk({ tool_calls: [{ index: 0, function: { arguments: "{}" } }] }, "tool_calls")],
          NablaErrorCode.modelStreamMalformed,
        ],
        [
          [
            JSON.stringify({
              error: { message: 'model "qwen9:4b" not found, try pulling it first' },
            }),
          ],
          NablaErrorCode.modelNotFound,
        ],
        // One choice per stream: a second would mix its text and tool calls into the answer.
        [
          [
            JSON.stringify({
              choices: [
                { index: 0, delta: { content: "A" } },
                { index: 1, delta: { content: "B" } },
              ],
            }),
          ],
          NablaErrorCode.modelStreamMalformed,
        ],
        [
          [JSON.stringify({ choices: [{ index: 1, delta: { content: "B" } }] })],
          NablaErrorCode.modelStreamMalformed,
        ],
        // A stream that ends with no model output is not an empty answer.
        [[], NablaErrorCode.modelStreamIncomplete],
        [["{}", chunk({ role: "assistant" })], NablaErrorCode.modelStreamIncomplete],
      ];
      for (const [payloads, code] of cases) {
        const failure = yield* Effect.flip(decode(payloads));
        assert.strictEqual(failure.code, code);
      }
      const notFound = yield* Effect.flip(
        decode([JSON.stringify({ error: { message: 'model "qwen9:4b" not found' } })]),
      );
      assert.strictEqual(notFound.message, 'model "qwen9:4b" not found');
    }),
  );

  it("refuses a reply whose tool calls share an id, or whose call has none", () => {
    const decoder = makeOpenAiChatDecoder();
    const call = (index: number, id: string | undefined) => ({
      index,
      ...(id === undefined ? {} : { id }),
      type: "function",
      function: { name: "cad__extrude", arguments: "{}" },
    });
    const reply = (calls: ReadonlyArray<unknown>) =>
      JSON.stringify({
        choices: [{ index: 0, delta: { tool_calls: calls }, finish_reason: "tool_calls" }],
      });
    const repeated = decoder.push(reply([call(0, "call_1"), call(1, "call_1")]));
    assert.isTrue(Result.isFailure(repeated));
    if (Result.isFailure(repeated)) {
      assert.strictEqual(repeated.failure.code, NablaErrorCode.modelStreamMalformed);
    }
    // The agent makes up no id: a call that came without one cannot be answered.
    const anonymous = makeOpenAiChatDecoder().push(reply([call(0, undefined)]));
    assert.isTrue(Result.isFailure(anonymous));
    if (Result.isFailure(anonymous)) {
      assert.strictEqual(anonymous.failure.code, NablaErrorCode.modelStreamMalformed);
    }
  });

  it("classifies endpoint errors", () => {
    assert.strictEqual(classifyEndpointError({ status: 404 }), NablaErrorCode.modelNotFound);
    assert.strictEqual(
      classifyEndpointError({
        status: 400,
        text: "This model's maximum context length is 16384 tokens.",
      }),
      NablaErrorCode.contextOverflow,
    );
    assert.strictEqual(classifyEndpointError({ status: 500 }), NablaErrorCode.endpointUnreachable);
  });
});

const FINISH = chunk({}, "tool_calls");
const usageWith = (fields: Record<string, unknown>) => JSON.stringify(fields);

/**
 * Binding map 5.3: what a stream must hold before its reply counts, at the decoder. A whole
 * stream ends in exactly this order: the finish chunk, one chunk of `choices: []` and a valid
 * `usage`, `[DONE]`, and nothing after it. The rows named `E` break that order one way each;
 * E1 to E6 are the six shapes the review found the decoder accepting.
 */
const STREAM_ENDS: ReadonlyArray<{
  readonly row: string;
  readonly name: string;
  readonly payloads: ReadonlyArray<string>;
  /** Undefined: the reply counts, with its one call. */
  readonly code?: string;
  readonly retryable?: boolean;
}> = [
  {
    row: "1",
    name: "finish, then a usage chunk, then [DONE]",
    payloads: [call(0, "call_1"), FINISH, USAGE, STREAM_DONE],
  },
  {
    row: "E1",
    name: "usage before the finish chunk",
    payloads: [call(0, "call_1"), USAGE, FINISH, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E2",
    name: "finish and usage in one chunk",
    payloads: [
      call(0, "call_1"),
      usageWith({
        choices: [{ index: 0, delta: {}, finish_reason: "tool_calls" }],
        usage: { prompt_tokens: 20, completion_tokens: 8, total_tokens: 28 },
      }),
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E3",
    name: "two usage chunks",
    payloads: [call(0, "call_1"), FINISH, USAGE, USAGE, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E4",
    name: "a usage chunk without choices: []",
    payloads: [
      call(0, "call_1"),
      FINISH,
      usageWith({ usage: { prompt_tokens: 20, completion_tokens: 8, total_tokens: 28 } }),
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E5",
    name: "a usage with prompt_tokens only",
    payloads: [
      call(0, "call_1"),
      FINISH,
      usageWith({ choices: [], usage: { prompt_tokens: 20 } }),
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E6",
    name: "an empty choice chunk between the finish chunk and usage",
    payloads: [
      call(0, "call_1"),
      FINISH,
      JSON.stringify({ choices: [{ index: 0, delta: { content: "" }, finish_reason: null }] }),
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E7",
    name: "a usage chunk whose choices are not empty",
    payloads: [
      call(0, "call_1"),
      FINISH,
      usageWith({
        choices: [{ index: 0, delta: {} }],
        usage: { prompt_tokens: 20, completion_tokens: 8, total_tokens: 28 },
      }),
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E8",
    name: "a usage whose total_tokens is not a number",
    payloads: [
      call(0, "call_1"),
      FINISH,
      usageWith({
        choices: [],
        usage: { prompt_tokens: 20, completion_tokens: 8, total_tokens: "28" },
      }),
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E8b",
    name: "a usage whose count is not a whole number of tokens",
    payloads: [
      call(0, "call_1"),
      FINISH,
      usageWith({
        choices: [],
        usage: { prompt_tokens: -1, completion_tokens: 8, total_tokens: 7 },
      }),
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E9",
    name: "an empty choice chunk between usage and [DONE]",
    payloads: [call(0, "call_1"), FINISH, USAGE, chunk({}), STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E10",
    name: "an empty data event after [DONE]",
    payloads: [call(0, "call_1"), FINISH, USAGE, STREAM_DONE, ""],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E11",
    name: "an empty data event before [DONE]",
    payloads: [call(0, "call_1"), FINISH, USAGE, "", STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "6",
    name: "no finish, no usage, no [DONE]",
    payloads: [call(0, "call_1")],
    code: NablaErrorCode.modelStreamIncomplete,
    retryable: true,
  },
  {
    row: "7",
    name: "usage and [DONE] but no finish",
    payloads: [call(0, "call_1"), USAGE, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "7b",
    name: "[DONE] with neither finish nor usage",
    payloads: [call(0, "call_1"), STREAM_DONE],
    code: NablaErrorCode.modelStreamIncomplete,
    retryable: false,
  },
  {
    row: "8",
    name: "finish and [DONE] but no usage",
    payloads: [call(0, "call_1"), chunk({}, "tool_calls"), STREAM_DONE],
    code: NablaErrorCode.modelStreamIncomplete,
    retryable: false,
  },
  {
    row: "9",
    name: "finish and usage but no [DONE]",
    payloads: [call(0, "call_1"), chunk({}, "tool_calls"), USAGE],
    code: NablaErrorCode.modelStreamIncomplete,
    retryable: true,
  },
  {
    row: "10",
    name: "a tool call fragment after the finish chunk",
    payloads: [call(0, "call_1"), chunk({}, "tool_calls"), call(1, "call_2"), USAGE, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "10b",
    name: "text after the finish chunk",
    payloads: [
      call(0, "call_1"),
      chunk({}, "tool_calls"),
      chunk({ content: "More." }),
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "10c",
    name: "reasoning after the finish chunk",
    payloads: [
      call(0, "call_1"),
      chunk({}, "tool_calls"),
      chunk({ reasoning_content: "Wait." }),
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "10d",
    name: "a second finish chunk",
    payloads: [call(0, "call_1"), chunk({}, "length"), chunk({}, "tool_calls"), USAGE, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "11",
    name: "a chunk after [DONE]",
    payloads: [call(0, "call_1"), chunk({}, "tool_calls"), USAGE, STREAM_DONE, USAGE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "11b",
    name: "a second [DONE]",
    payloads: [call(0, "call_1"), chunk({}, "tool_calls"), USAGE, STREAM_DONE, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "12",
    name: "an error line after a tool call fragment",
    payloads: [
      call(0, "call_1"),
      JSON.stringify({ error: { code: "validation_failed", message: "Failed.", detail: {} } }),
    ],
    code: NablaErrorCode.endpointUnreachable,
  },
  {
    row: "16",
    name: "two calls on one id",
    payloads: [call(0, "call_1"), call(1, "call_1"), chunk({}, "tool_calls"), USAGE, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "16b",
    name: "a call without a name",
    payloads: [
      chunk({ tool_calls: [{ index: 0, id: "call_1", function: { arguments: "{}" } }] }),
      chunk({}, "tool_calls"),
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "16c",
    name: "a call without an id",
    payloads: [
      chunk({ tool_calls: [{ index: 0, function: { name: "cad__extrude", arguments: "{}" } }] }),
      FINISH,
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "16d",
    name: "one call, at index 3",
    payloads: [call(3, "call_1"), FINISH, USAGE, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "16e",
    name: "calls at indexes 0 and 2",
    payloads: [call(0, "call_1"), call(2, "call_2"), FINISH, USAGE, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "16f",
    name: "one index whose id changes between fragments",
    payloads: [
      chunk({
        tool_calls: [
          { index: 0, id: "call_1", function: { name: "cad__extrude", arguments: '{"a":' } },
        ],
      }),
      chunk({ tool_calls: [{ index: 0, id: "call_2", function: { arguments: "1}" } }] }),
      FINISH,
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "16g",
    name: "one index whose name changes between fragments",
    payloads: [
      chunk({
        tool_calls: [
          { index: 0, id: "call_1", function: { name: "cad__extrude", arguments: '{"a":' } },
        ],
      }),
      chunk({ tool_calls: [{ index: 0, function: { name: "cad__fillet", arguments: "1}" } }] }),
      FINISH,
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
];

describe("openai_chat stream ends (binding map 5.3)", () => {
  it.effect.each(STREAM_ENDS)("#$row $name", (end) =>
    Effect.gen(function* () {
      if (end.code === undefined) {
        const summary = summarize(yield* decode(end.payloads));
        assert.deepStrictEqual(
          summary.toolCalls.map((toolCall) => toolCall.id),
          ["call_1"],
        );
        assert.deepStrictEqual(summary.finish, ["tool_calls"]);
        assert.strictEqual(summary.usage.length, 1);
        return;
      }
      const failure = yield* Effect.flip(decode(end.payloads));
      assert.strictEqual(failure.code, end.code);
      if (end.retryable !== undefined) assert.strictEqual(failure.retryable, end.retryable);
    }),
  );
});

describe("openai_chat finish reasons (binding map 5.3, rows 2-5)", () => {
  it.effect("hands the loop the finish reason and, for length, why the reply stopped", () =>
    Effect.gen(function* () {
      const finishOf = Effect.fnUntraced(function* (choice: Record<string, unknown>) {
        const events = yield* decode([
          call(0, "call_1"),
          JSON.stringify({ choices: [{ index: 0, delta: {}, ...choice }] }),
          USAGE,
          STREAM_DONE,
        ]);
        return events.flatMap((event) => (event.type === "finish" ? [event] : []));
      });
      assert.deepStrictEqual(yield* finishOf({ finish_reason: "stop" }), [
        { type: "finish", reason: "stop" },
      ]);
      assert.deepStrictEqual(
        yield* finishOf({ finish_reason: "length", length_cause: "context_window" }),
        [{ type: "finish", reason: "length", lengthCause: "context_window" }],
      );
      assert.deepStrictEqual(yield* finishOf({ finish_reason: "content_filter" }), [
        { type: "finish", reason: "content_filter" },
      ]);
    }),
  );

  it("reads a context the runtime shifted as an overflow, by its code or its text", () => {
    assert.strictEqual(
      classifyEndpointError({ status: 502, text: '{"error":{"code":"context_shifted"}}' }),
      NablaErrorCode.contextOverflow,
    );
    assert.strictEqual(
      classifyEndpointError({ status: 502, text: '{"error":{"code":"usage_missing"}}' }),
      NablaErrorCode.endpointUnreachable,
    );
  });
});

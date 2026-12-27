import * as Cause from "effect/Cause";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as Option from "effect/Option";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import { assert, describe, it } from "@effect/vitest";

import * as AcpAgent from "@nabla-engine/effect-acp/agent";
import type * as AcpError from "@nabla-engine/effect-acp/errors";

import { isTurnFailure, NablaErrorCode } from "../errors.ts";
import { decodeOpenAiChatStream } from "../transport/openaiChat.ts";
import {
  MAX_EARLY_PAYLOAD_CHARS,
  makeHostModelChannel,
  ModelChannelMethod,
} from "./hostChannel.ts";
import { STREAM_DONE } from "./ModelChannel.ts";

/**
 * The host side of the channel without a connection: `start` answers what `answer` returns, and
 * a test delivers `data` and `end` the way the agent's input reader would. A real client cannot
 * stand in here, because its reader waits on a handler that never answers.
 */
const makeHost = (answer: (callId: string) => Effect.Effect<unknown, AcpError.AcpError>) =>
  Effect.gen(function* () {
    const handlers = new Map<
      string,
      (params: unknown) => Effect.Effect<void, Schema.SchemaError | AcpError.AcpError>
    >();
    const started: Array<string> = [];
    const cancels: Array<string> = [];
    const asked = yield* Deferred.make<string>();
    /** Every call id in the order its `start` was sent. */
    const asks = yield* Queue.unbounded<string>();
    const service = {
      handleExtNotification: <A, I>(
        method: string,
        schema: Schema.Codec<A, I>,
        handler: (payload: A) => Effect.Effect<void, AcpError.AcpError>,
      ) =>
        Effect.sync(() => {
          handlers.set(method, (params) =>
            Schema.decodeUnknownEffect(schema)(params).pipe(Effect.flatMap(handler)),
          );
        }),
      client: {
        extRequest: (_method: string, params: unknown) =>
          Effect.suspend(() => {
            const { callId } = params as { readonly callId: string };
            started.push(callId);
            return Deferred.succeed(asked, callId).pipe(
              Effect.andThen(Queue.offer(asks, callId)),
              Effect.andThen(answer(callId)),
            );
          }),
        extNotification: (method: string, params: unknown) =>
          Effect.sync(() => {
            if (method === ModelChannelMethod.cancel) {
              cancels.push((params as { readonly callId: string }).callId);
            }
          }),
      },
    } as unknown as AcpAgent.AcpAgent["Service"];
    const channel = yield* makeHostModelChannel({ startTimeout: "30 seconds" }).pipe(
      Effect.provideService(AcpAgent.AcpAgent, service),
    );
    const deliver = (method: string, params: unknown) => handlers.get(method)!(params);
    return {
      channel,
      started,
      cancels,
      asked,
      nextAsk: Queue.take(asks),
      data: (callId: string, seq: number, payloads: ReadonlyArray<string>) =>
        deliver(ModelChannelMethod.data, { callId, seq, payloads }),
      end: (callId: string) => deliver(ModelChannelMethod.end, { callId, outcome: "done" }),
      fail: (callId: string, error: unknown) =>
        deliver(ModelChannelMethod.end, { callId, outcome: "error", error }),
    };
  });

const call = {
  sessionId: "session-1",
  modelHint: undefined,
  request: { messages: [{ role: "user", content: "Hi." }] },
} as const;

const failureCode = (exit: Exit.Exit<unknown, unknown>) => {
  if (Exit.isSuccess(exit)) return "success";
  const failure = Cause.findErrorOption(exit.cause).pipe(Option.getOrUndefined);
  return isTurnFailure(failure) ? failure.code : "other";
};

/** A `start` answer that waits until the test opens `gate`. */
const acceptWhenOpen = (gate: Deferred.Deferred<void>) => () =>
  Deferred.await(gate).pipe(Effect.as({ accepted: true }));

describe("host model channel", () => {
  it.effect(
    "keeps data up to exactly the early cap before start, and fails one character over",
    () =>
      Effect.gen(function* () {
        // Each payload counts its length plus one; one payload of `total - 1` characters is `total`.
        for (const [total, kept] of [
          [MAX_EARLY_PAYLOAD_CHARS - 1, true],
          [MAX_EARLY_PAYLOAD_CHARS, true],
          [MAX_EARLY_PAYLOAD_CHARS + 1, false],
        ] as const) {
          const gate = yield* Deferred.make<void>();
          const host = yield* makeHost(acceptWhenOpen(gate));
          const reading = yield* Stream.runCollect(Stream.unwrap(host.channel.start(call))).pipe(
            Effect.exit,
            Effect.forkChild,
          );
          const callId = yield* Deferred.await(host.asked);
          const payload = "x".repeat(total - 1);
          yield* host.data(callId, 0, [payload]);
          if (kept) {
            yield* host.end(callId);
            yield* Deferred.succeed(gate, undefined);
            const exit = yield* Fiber.join(reading);
            // The payload, then the end the host's `done` stands for.
            assert.isTrue(Exit.isSuccess(exit) && exit.value.length === 2, `${total}`);
            assert.deepStrictEqual(host.cancels, [], `${total}`);
          } else {
            const exit = yield* Fiber.join(reading);
            assert.strictEqual(failureCode(exit), NablaErrorCode.modelStreamMalformed, `${total}`);
            assert.deepStrictEqual(host.cancels, [callId], `${total}`);
          }
        }
      }),
  );

  it.effect("keeps two calls apart: one call's broken data leaves the other's chunks alone", () =>
    Effect.gen(function* () {
      const gate = yield* Deferred.make<void>();
      const host = yield* makeHost(acceptWhenOpen(gate));
      const first = yield* Stream.runCollect(Stream.unwrap(host.channel.start(call))).pipe(
        Effect.exit,
        Effect.forkChild,
      );
      const firstId = yield* host.nextAsk;
      const second = yield* Stream.runCollect(Stream.unwrap(host.channel.start(call))).pipe(
        Effect.exit,
        Effect.forkChild,
      );
      const secondId = yield* host.nextAsk;
      assert.notStrictEqual(firstId, secondId);

      yield* host.data(firstId, 0, ["a1"]);
      yield* host.data(secondId, 0, ["b1"]);
      // A gap in the first call fails it; its later data and its end are ignored.
      yield* host.data(firstId, 2, ["a3"]);
      yield* host.data(firstId, 1, ["a2"]);
      yield* host.end(firstId);
      yield* host.data(secondId, 1, ["b2"]);
      yield* host.end(secondId);
      yield* Deferred.succeed(gate, undefined);

      assert.strictEqual(
        failureCode(yield* Fiber.join(first)),
        NablaErrorCode.modelStreamMalformed,
      );
      const secondExit = yield* Fiber.join(second);
      assert.isTrue(Exit.isSuccess(secondExit));
      if (Exit.isSuccess(secondExit)) {
        assert.deepStrictEqual([...secondExit.value], ["b1", "b2", STREAM_DONE]);
      }
      assert.deepStrictEqual(host.cancels, [firstId]);
    }),
  );

  it.effect("fails a call whose start is never answered, after the deadline, with one cancel", () =>
    Effect.gen(function* () {
      const host = yield* makeHost(() => Effect.never);
      const reading = yield* Stream.runCollect(Stream.unwrap(host.channel.start(call))).pipe(
        Effect.exit,
        Effect.forkChild,
      );
      const callId = yield* Deferred.await(host.asked);
      yield* TestClock.adjust("29 seconds");
      assert.isUndefined(reading.pollUnsafe());
      yield* TestClock.adjust("1 second");
      const exit = yield* Fiber.join(reading);
      assert.strictEqual(failureCode(exit), NablaErrorCode.endpointUnreachable);
      assert.deepStrictEqual(host.cancels, [callId]);
    }),
  );

  it.effect("stops waiting for start as soon as the data before it breaks a rule", () =>
    Effect.gen(function* () {
      const host = yield* makeHost(() => Effect.never);
      const reading = yield* Stream.runCollect(Stream.unwrap(host.channel.start(call))).pipe(
        Effect.exit,
        Effect.forkChild,
      );
      const callId = yield* Deferred.await(host.asked);
      yield* host.data(callId, 1, ["{}"]);
      // No clock moves: the sequence gap alone ends the wait.
      const exit = yield* Fiber.join(reading);
      assert.strictEqual(failureCode(exit), NablaErrorCode.modelStreamMalformed);
      assert.deepStrictEqual(host.cancels, [callId]);
    }),
  );
});

describe("host model channel ends (binding map 5.3)", () => {
  const toolCall = JSON.stringify({
    choices: [
      {
        index: 0,
        delta: {
          tool_calls: [
            {
              index: 0,
              id: "call_1",
              type: "function",
              function: { name: "cad__extrude", arguments: "{}" },
            },
          ],
        },
        finish_reason: null,
      },
    ],
  });
  const finish = JSON.stringify({
    choices: [{ index: 0, delta: {}, finish_reason: "tool_calls" }],
  });
  const usage = JSON.stringify({
    choices: [],
    usage: { prompt_tokens: 20, completion_tokens: 8, total_tokens: 28 },
  });
  const accept = () => Effect.succeed({ accepted: true });

  /** One call: `drive` plays the host's side, and the agent decodes what the channel yields. */
  const run = Effect.fnUntraced(function* (
    answer: (callId: string) => Effect.Effect<unknown, AcpError.AcpError>,
    drive: (
      host: Effect.Success<ReturnType<typeof makeHost>>,
      callId: string,
    ) => Effect.Effect<void, Schema.SchemaError | AcpError.AcpError>,
  ) {
    const host = yield* makeHost(answer);
    const reading = yield* Stream.runCollect(
      decodeOpenAiChatStream(Stream.unwrap(host.channel.start(call))),
    ).pipe(Effect.exit, Effect.forkChild);
    const callId = yield* Deferred.await(host.asked);
    yield* drive(host, callId);
    const exit = yield* Fiber.join(reading);
    const failure = Exit.isFailure(exit)
      ? Cause.findErrorOption(exit.cause).pipe(Option.getOrUndefined)
      : undefined;
    return {
      exit,
      failure: isTurnFailure(failure) ? failure : undefined,
      cancels: host.cancels,
    };
  });

  it.effect("reads a call the host ended with done after a finish and usage", () =>
    Effect.gen(function* () {
      const { exit } = yield* run(accept, (host, callId) =>
        host.data(callId, 0, [toolCall, finish, usage]).pipe(Effect.andThen(host.end(callId))),
      );
      assert.isTrue(Exit.isSuccess(exit));
      if (Exit.isSuccess(exit)) {
        assert.deepStrictEqual(
          exit.value.map((event) => event.type),
          ["tool_call", "finish", "usage"],
        );
      }
    }),
  );

  it.effect("checks a host's done itself: no finish, no usage, or usage first fails the call", () =>
    Effect.gen(function* () {
      for (const [payloads, code] of [
        [[toolCall], NablaErrorCode.modelStreamIncomplete],
        [[toolCall, finish], NablaErrorCode.modelStreamIncomplete],
        // The same order rule as the dev channel: usage comes after the finish chunk.
        [[toolCall, usage], NablaErrorCode.modelStreamMalformed],
        [[toolCall, usage, finish], NablaErrorCode.modelStreamMalformed],
      ] as const) {
        const { failure, cancels } = yield* run(accept, (host, callId) =>
          host.data(callId, 0, payloads).pipe(Effect.andThen(host.end(callId))),
        );
        assert.strictEqual(failure?.code, code, `${payloads.length}`);
        assert.strictEqual(failure?.retryable, false);
        // The host ended the call; it gets no cancel.
        assert.deepStrictEqual(cancels, []);
      }
    }),
  );

  it.effect("fails a call whose host sent more after its end, read before the start answer", () =>
    Effect.gen(function* () {
      const late = JSON.stringify({ error: { code: "validation_failed", message: "Failed." } });
      type Host = Effect.Success<ReturnType<typeof makeHost>>;
      const after: ReadonlyArray<
        readonly [
          string,
          (
            host: Host,
            callId: string,
          ) => Effect.Effect<void, Schema.SchemaError | AcpError.AcpError>,
        ]
      > = [
        ["an error line", (host, callId) => host.data(callId, 1, [late])],
        ["an empty data notification", (host, callId) => host.data(callId, 1, [])],
        ["a second end", (host, callId) => host.end(callId)],
      ];
      for (const [label, more] of after) {
        const gate = yield* Deferred.make<void>();
        const { failure, cancels } = yield* run(acceptWhenOpen(gate), (host, callId) =>
          host.data(callId, 0, [toolCall, finish, usage]).pipe(
            // `done` is early: the host had more of this call to send.
            Effect.andThen(host.end(callId)),
            Effect.andThen(more(host, callId)),
            Effect.andThen(Deferred.succeed(gate, undefined)),
            Effect.orDie,
          ),
        );
        assert.strictEqual(failure?.code, NablaErrorCode.modelStreamMalformed, label);
        // The host ended the call; it gets no cancel.
        assert.deepStrictEqual(cancels, [], label);
      }
    }),
  );

  it.effect("fails a call whose host forwards [DONE] as data", () =>
    Effect.gen(function* () {
      const { failure } = yield* run(accept, (host, callId) =>
        host
          .data(callId, 0, [toolCall, finish, usage, STREAM_DONE])
          .pipe(Effect.andThen(host.end(callId))),
      );
      assert.strictEqual(failure?.code, NablaErrorCode.modelStreamMalformed);
    }),
  );

  it.effect("#12 fails a call whose stream closes with an error line, or ends in error", () =>
    Effect.gen(function* () {
      const line = yield* run(accept, (host, callId) =>
        host
          .data(callId, 0, [
            toolCall,
            JSON.stringify({
              error: { code: "validation_failed", message: "Failed.", detail: {} },
            }),
          ])
          .pipe(Effect.andThen(host.end(callId))),
      );
      assert.strictEqual(line.failure?.code, NablaErrorCode.endpointUnreachable);

      const ended = yield* run(accept, (host, callId) =>
        host.data(callId, 0, [toolCall]).pipe(
          Effect.andThen(
            host.fail(callId, {
              code: "nabla.endpoint_unreachable",
              message: "The connection to the model was lost.",
              retryable: true,
            }),
          ),
        ),
      );
      assert.strictEqual(ended.failure?.code, NablaErrorCode.endpointUnreachable);
      assert.strictEqual(ended.failure?.message, "The connection to the model was lost.");
    }),
  );

  it.effect("#13 #14 fails a start the host refused with 412 or 429, keeping its status", () =>
    Effect.gen(function* () {
      for (const [status, retryable] of [
        [412, false],
        [429, true],
      ] as const) {
        const { failure, cancels } = yield* run(
          () =>
            Effect.succeed({
              accepted: false,
              error: {
                code: "nabla.endpoint_unreachable",
                message: `Refused with ${status}.`,
                retryable,
                status,
              },
            }),
          () => Effect.void,
        );
        assert.strictEqual(failure?.code, NablaErrorCode.endpointUnreachable, `${status}`);
        assert.strictEqual(failure?.status, status, `${status}`);
        assert.strictEqual(failure?.retryable, retryable, `${status}`);
        assert.deepStrictEqual(cancels, [], `${status}`);
      }
    }),
  );
});

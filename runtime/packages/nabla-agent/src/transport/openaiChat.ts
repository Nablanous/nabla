import * as Effect from "effect/Effect";
import * as Result from "effect/Result";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";

import { NablaErrorCode, TurnFailure } from "../errors.ts";
import { STREAM_DONE } from "../model/ModelChannel.ts";

/** Normalized events of one `openai_chat` model call, in stream order. */
export type ModelEvent =
  | { readonly type: "text_delta"; readonly text: string }
  | { readonly type: "reasoning_delta"; readonly text: string }
  | {
      readonly type: "tool_call";
      readonly index: number;
      readonly id: string;
      readonly name: string;
      readonly argumentsText: string;
    }
  | {
      readonly type: "usage";
      readonly promptTokens: number;
      readonly completionTokens: number;
      readonly totalTokens: number;
    }
  | {
      readonly type: "finish";
      readonly reason: string;
      /** Labs: why a `length` reply stopped, `max_tokens` or `context_window`. */
      readonly lengthCause?: string;
    };

const OptionalString = Schema.optionalKey(Schema.NullOr(Schema.String));

const ToolCallDelta = Schema.Struct({
  index: Schema.optionalKey(Schema.Number),
  id: OptionalString,
  function: Schema.optionalKey(
    Schema.NullOr(
      Schema.Struct({
        name: OptionalString,
        // Ollama's native endpoint sends an object; OpenAI-compatible servers send JSON text.
        arguments: Schema.optionalKey(
          Schema.NullOr(
            Schema.Union([Schema.String, Schema.Record(Schema.String, Schema.Unknown)]),
          ),
        ),
      }),
    ),
  ),
});

const Delta = Schema.Struct({
  content: OptionalString,
  reasoning: OptionalString,
  reasoning_content: OptionalString,
  tool_calls: Schema.optionalKey(Schema.NullOr(Schema.Array(ToolCallDelta))),
});

const Choice = Schema.Struct({
  index: Schema.optionalKey(Schema.Number),
  delta: Schema.optionalKey(Schema.NullOr(Delta)),
  finish_reason: OptionalString,
  length_cause: OptionalString,
});

const Usage = Schema.Struct({
  prompt_tokens: Schema.optionalKey(Schema.Number),
  completion_tokens: Schema.optionalKey(Schema.Number),
  total_tokens: Schema.optionalKey(Schema.Number),
});

const StreamError = Schema.Struct({
  message: OptionalString,
  code: Schema.optionalKey(Schema.NullOr(Schema.Union([Schema.String, Schema.Number]))),
});

const Chunk = Schema.Struct({
  choices: Schema.optionalKey(Schema.NullOr(Schema.Array(Choice))),
  usage: Schema.optionalKey(Schema.NullOr(Usage)),
  error: Schema.optionalKey(Schema.NullOr(StreamError)),
});

const decodeChunk = Schema.decodeUnknownResult(Schema.fromJsonString(Chunk));

/** `context_shifted`: the runtime dropped the start of the context and went on writing. */
const CONTEXT_OVERFLOW_TEXT =
  /context[ _-]?(length|window|shifted)|maximum context|too many tokens|prompt is too long/i;
const MODEL_NOT_FOUND_TEXT = /model\b.*\bnot found|not found.*\bmodel\b|unknown model/i;

/** Maps an endpoint's HTTP status and error text to a turn failure code. */
export const classifyEndpointError = (input: {
  readonly status?: number | undefined;
  readonly text?: string | undefined;
}): NablaErrorCode => {
  const text = input.text ?? "";
  if (CONTEXT_OVERFLOW_TEXT.test(text)) return NablaErrorCode.contextOverflow;
  if (input.status === 404 || MODEL_NOT_FOUND_TEXT.test(text)) return NablaErrorCode.modelNotFound;
  return NablaErrorCode.endpointUnreachable;
};

const malformed = (cause: unknown) =>
  new TurnFailure({ code: NablaErrorCode.modelStreamMalformed, retryable: false, cause });

interface PendingToolCall {
  id: string | undefined;
  name: string;
  argumentsText: string;
}

export interface OpenAiChatDecoder {
  /** Reads one SSE `data:` payload; `STREAM_DONE` is the provider's end of the stream. */
  readonly push: (payload: string) => Result.Result<ReadonlyArray<ModelEvent>, TurnFailure>;
  /** Fails a stream that ended without a finish reason, usage, or `STREAM_DONE`. */
  readonly end: () => Result.Result<void, TurnFailure>;
}

/** A token count a server reported: a whole number, zero or more. */
const isTokenCount = (value: unknown): value is number =>
  typeof value === "number" && Number.isInteger(value) && value >= 0;

/**
 * The one chunk that may follow the finish chunk: `choices: []`, stated, and a usage with all
 * three counts.
 */
const usageEvent = (
  chunk: typeof Chunk.Type,
): Result.Result<Extract<ModelEvent, { readonly type: "usage" }>, TurnFailure> => {
  if (!Array.isArray(chunk.choices) || chunk.choices.length > 0) {
    return Result.fail(
      malformed({ reason: "the chunk after the finish chunk is not a usage chunk" }),
    );
  }
  const usage = chunk.usage;
  if (
    usage == null ||
    !isTokenCount(usage.prompt_tokens) ||
    !isTokenCount(usage.completion_tokens) ||
    !isTokenCount(usage.total_tokens)
  ) {
    return Result.fail(malformed({ reason: "a usage without its three token counts", usage }));
  }
  return Result.succeed({
    type: "usage",
    promptTokens: usage.prompt_tokens,
    completionTokens: usage.completion_tokens,
    totalTokens: usage.total_tokens,
  });
};

/**
 * Tool calls come out complete, in index order, just before `finish`. Nothing counts until the
 * stream ends in exactly this order: the `finish_reason` chunk, one `choices: []` chunk with a
 * valid `usage`, `[DONE]`, the end of the payloads. Anything else in between fails the call.
 */
export const makeOpenAiChatDecoder = (): OpenAiChatDecoder => {
  const pending = new Map<number, PendingToolCall>();
  /** The finish chunk came. */
  let finished = false;
  /** The usage chunk came, right after the finish chunk. */
  let counted = false;
  let done = false;

  const flushToolCalls = (): Result.Result<ReadonlyArray<ModelEvent>, TurnFailure> => {
    const events: Array<ModelEvent> = [];
    const indexes = [...pending.keys()].toSorted((a, b) => a - b);
    // A reply numbers its calls 0, 1, 2, ...: a gap means a call that never came whole.
    if (indexes.some((index, position) => index !== position)) {
      return Result.fail(
        malformed({ reason: "tool call indexes do not count up from 0", indexes }),
      );
    }
    const ids = new Set<string>();
    for (const index of indexes) {
      const call = pending.get(index)!;
      if (call.name.length === 0) {
        return Result.fail(malformed({ reason: "tool call without a name", index }));
      }
      // A tool message answers its call by id, so a call without one cannot be answered.
      if (call.id === undefined) {
        return Result.fail(malformed({ reason: "tool call without an id", index }));
      }
      if (ids.has(call.id)) {
        return Result.fail(malformed({ reason: "two tool calls share an id", index }));
      }
      ids.add(call.id);
      events.push({
        type: "tool_call",
        index,
        id: call.id,
        name: call.name,
        argumentsText: call.argumentsText,
      });
    }
    pending.clear();
    return Result.succeed(events);
  };

  const push = (payload: string): Result.Result<ReadonlyArray<ModelEvent>, TurnFailure> => {
    if (done) return Result.fail(malformed({ reason: "data after [DONE]" }));
    if (payload === STREAM_DONE) {
      done = true;
      return Result.succeed([]);
    }
    const decoded = decodeChunk(payload);
    if (Result.isFailure(decoded)) return Result.fail(malformed(decoded.failure));
    const chunk = decoded.success;
    if (chunk.error != null) {
      const { code, message } = chunk.error;
      const text = message ?? undefined;
      const hostMessage = TurnFailure.boundHostMessage(text);
      return Result.fail(
        new TurnFailure({
          // Labs names the failure in `code` (`context_shifted`), not always in the message.
          code: classifyEndpointError({ text: code == null ? text : `${code} ${text ?? ""}` }),
          retryable: false,
          ...(hostMessage === undefined ? {} : { hostMessage }),
          cause: chunk.error,
        }),
      );
    }
    if (counted) return Result.fail(malformed({ reason: "a chunk between usage and [DONE]" }));
    if (finished) {
      const usage = usageEvent(chunk);
      if (Result.isFailure(usage)) return Result.fail(usage.failure);
      counted = true;
      return Result.succeed([usage.success]);
    }
    const choices = chunk.choices ?? [];
    if (chunk.usage != null) {
      return Result.fail(
        malformed({
          reason: choices.some((choice) => choice.finish_reason)
            ? "usage in the finish chunk"
            : "usage before the finish chunk",
        }),
      );
    }
    // The agent asks for one choice; a second one would mix into the first's answer.
    if (choices.length > 1 || choices.some((choice) => (choice.index ?? 0) !== 0)) {
      return Result.fail(malformed({ reason: "more than one choice", choices: choices.length }));
    }
    const events: Array<ModelEvent> = [];
    for (const [position, choice] of choices.entries()) {
      const delta = choice.delta;
      const reasoning = delta?.reasoning ?? delta?.reasoning_content;
      const fragments = delta?.tool_calls ?? [];
      if (reasoning) events.push({ type: "reasoning_delta", text: reasoning });
      if (delta?.content) events.push({ type: "text_delta", text: delta.content });
      for (const [offset, fragment] of fragments.entries()) {
        const index = fragment.index ?? position + offset;
        const call = pending.get(index) ?? { id: undefined, name: "", argumentsText: "" };
        // Fragments of one index are one call: they may repeat its id and name, not change them.
        if (fragment.id) {
          if (call.id !== undefined && call.id !== fragment.id) {
            return Result.fail(malformed({ reason: "a tool call's id changed", index }));
          }
          call.id = fragment.id;
        }
        const name = fragment.function?.name;
        if (name) {
          if (call.name.length > 0 && call.name !== name) {
            return Result.fail(malformed({ reason: "a tool call's name changed", index }));
          }
          call.name = name;
        }
        const args = fragment.function?.arguments;
        if (typeof args === "string") call.argumentsText += args;
        else if (args != null) call.argumentsText = JSON.stringify(args);
        pending.set(index, call);
      }
      if (choice.finish_reason) {
        const flushed = flushToolCalls();
        if (Result.isFailure(flushed)) return flushed;
        events.push(...flushed.success, {
          type: "finish",
          reason: choice.finish_reason,
          ...(choice.length_cause ? { lengthCause: choice.length_cause } : {}),
        });
        finished = true;
      }
    }
    return Result.succeed(events);
  };

  const end = (): Result.Result<void, TurnFailure> => {
    const missing = [
      ...(finished ? [] : ["finish_reason"]),
      ...(counted ? [] : ["usage"]),
      ...(done ? [] : ["[DONE]"]),
    ];
    if (missing.length === 0) return Result.succeed(undefined);
    // A stream cut before `[DONE]` may come whole next time; one that ends without the rest will not.
    return Result.fail(
      new TurnFailure({
        code: NablaErrorCode.modelStreamIncomplete,
        retryable: !done,
        cause: { missing },
      }),
    );
  };

  return { push, end };
};

/** Decodes a channel's raw payload stream into model events. */
export const decodeOpenAiChatStream = <E, R>(
  payloads: Stream.Stream<string, E, R>,
): Stream.Stream<ModelEvent, E | TurnFailure, R> =>
  Stream.suspend(() => {
    const decoder = makeOpenAiChatDecoder();
    return payloads.pipe(
      Stream.mapEffect((payload) => Effect.fromResult(decoder.push(payload))),
      Stream.flattenIterable,
      Stream.concat(
        Stream.fromEffect(Effect.suspend(() => Effect.fromResult(decoder.end()))).pipe(
          Stream.drain,
        ),
      ),
    );
  });

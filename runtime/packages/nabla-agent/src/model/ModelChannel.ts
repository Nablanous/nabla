import * as Effect from "effect/Effect";
import type * as Scope from "effect/Scope";
import type * as Stream from "effect/Stream";

import { NablaErrorCode, type TurnCancelled, TurnFailure } from "../errors.ts";

export interface ChatToolCall {
  readonly id: string;
  readonly type: "function";
  readonly function: { readonly name: string; readonly arguments: string };
}

/** OpenAI Chat Completions message. Kept JSON-plain because session state is persisted as is. */
export type ChatMessage =
  | { readonly role: "system"; readonly content: string }
  | { readonly role: "user"; readonly content: string }
  | {
      readonly role: "assistant";
      readonly content: string | null;
      readonly tool_calls?: ReadonlyArray<ChatToolCall>;
    }
  | { readonly role: "tool"; readonly tool_call_id: string; readonly content: string };

export interface ChatTool {
  readonly type: "function";
  readonly function: {
    readonly name: string;
    readonly description?: string;
    readonly parameters: Readonly<Record<string, unknown>>;
  };
}

/** The request body minus what the channel owns: the model name and the streaming switches. */
export interface ChatRequest {
  readonly messages: ReadonlyArray<ChatMessage>;
  readonly tools?: ReadonlyArray<ChatTool>;
  readonly tool_choice?: "auto";
  /** A request only: a server may still send several calls, and the loop runs them in turn. */
  readonly parallel_tool_calls?: false;
  readonly max_tokens?: number;
}

export interface ModelCall {
  readonly sessionId: string;
  readonly request: ChatRequest;
  /** A hint only: the host pins the model it actually calls. */
  readonly modelHint: string | undefined;
}

/** The provider's last SSE `data:` value: the stream is complete. */
export const STREAM_DONE = "[DONE]";

/**
 * `start` ends once the call is accepted and yields its data: the provider's stream chunks raw,
 * one element per SSE `data:` line, then `STREAM_DONE` once the provider marked the stream
 * complete. A stream that ends without it was cut short. Closing the scope cancels the call.
 */
export interface ModelChannel {
  readonly protocol: "openai_chat";
  readonly start: (
    call: ModelCall,
  ) => Effect.Effect<
    Stream.Stream<string, TurnFailure | TurnCancelled>,
    TurnFailure | TurnCancelled,
    Scope.Scope
  >;
}

/** A channel that fails every call with `code`; the agent never falls back to another path. */
export const refusingModelChannel = (code: NablaErrorCode): ModelChannel => ({
  protocol: "openai_chat",
  start: () => Effect.fail(new TurnFailure({ code, retryable: false })),
});

/** Used when the host offered no channel and no dev model is configured. */
export const unavailableModelChannel = refusingModelChannel(NablaErrorCode.modelChannelUnavailable);

import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Sse from "effect/encoding/Sse";
import { FetchHttpClient, HttpClient, HttpClientRequest } from "effect/http";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";

import { NablaErrorCode, TurnFailure } from "../errors.ts";
import { classifyEndpointError } from "../transport/openaiChat.ts";
import { DEFAULT_START_TIMEOUT } from "./hostChannel.ts";
import type { ModelCall, ModelChannel } from "./ModelChannel.ts";

/** A local server sends its headers with the first data, which a cold model delays for long. */
const DEFAULT_RESPONSE_TIMEOUT: Duration.Duration = Duration.seconds(300);

const unreachable = (cause: unknown) =>
  new TurnFailure({ code: NablaErrorCode.endpointUnreachable, retryable: true, cause });

/** OpenAI-compatible servers answer `{error: {message}}`; Ollama's own API answers `{error}`. */
const decodeErrorBody = Schema.decodeUnknownOption(
  Schema.fromJsonString(
    Schema.Struct({
      error: Schema.Union([Schema.String, Schema.Struct({ message: Schema.String })]),
    }),
  ),
);

/**
 * Development only: calls an OpenAI-compatible server on this machine directly. It sends no
 * credentials and refuses redirects; `config.ts` admits loopback URLs only.
 */
export const makeDevLoopbackChannel = Effect.fn("NablaAgent.makeDevLoopbackChannel")(
  function* (options: {
    readonly baseUrl: string;
    readonly model: string;
    /** How long the server may take to send its response headers. Default 300 seconds. */
    readonly responseTimeout?: Duration.Input | undefined;
    /** How long an error response may take to deliver its body. Default 30 seconds. */
    readonly errorBodyTimeout?: Duration.Input | undefined;
  }) {
    const http = HttpClient.withScope(yield* HttpClient.HttpClient);
    const responseTimeout = Duration.fromInputUnsafe(
      options.responseTimeout ?? DEFAULT_RESPONSE_TIMEOUT,
    );
    const errorBodyTimeout = options.errorBodyTimeout ?? DEFAULT_START_TIMEOUT;
    const start: ModelChannel["start"] = Effect.fnUntraced(function* (call: ModelCall) {
      const request = yield* HttpClientRequest.post(`${options.baseUrl}/chat/completions`).pipe(
        HttpClientRequest.setHeader("accept", "text/event-stream"),
        HttpClientRequest.bodyJson({
          ...call.request,
          model: options.model,
          stream: true,
          stream_options: { include_usage: true },
        }),
        Effect.mapError(unreachable),
      );
      const response = yield* http.execute(request).pipe(
        Effect.provideService(FetchHttpClient.RequestInit, { redirect: "error" }),
        Effect.provideService(HttpClient.TracerPropagationEnabled, false),
        Effect.mapError(unreachable),
        // Without a deadline a server that accepts the connection and sends nothing keeps
        // the turn open for good: the data deadlines only start once there is a response.
        Effect.timeoutOrElse({
          duration: responseTimeout,
          orElse: () =>
            Effect.fail(
              new TurnFailure({
                code: NablaErrorCode.endpointUnreachable,
                retryable: true,
                hostMessage: `The model server sent no response within ${Duration.format(responseTimeout)}.`,
              }),
            ),
        }),
      );
      if (response.status < 200 || response.status >= 300) {
        // The status already says the call failed, so a body that does not come is read as empty.
        const text = yield* response.text.pipe(
          Effect.orElseSucceed(() => ""),
          Effect.timeoutOrElse({ duration: errorBodyTimeout, orElse: () => Effect.succeed("") }),
        );
        // The body classifies the failure; the user reads only the server's own message.
        const hostMessage = TurnFailure.boundHostMessage(
          decodeErrorBody(text).pipe(
            Option.map(({ error }) => (typeof error === "string" ? error : error.message)),
            Option.getOrUndefined,
          ),
        );
        return yield* new TurnFailure({
          code: classifyEndpointError({ status: response.status, text }),
          retryable: response.status === 429 || response.status >= 500,
          status: response.status,
          ...(hostMessage === undefined ? {} : { hostMessage }),
        });
      }
      return response.stream.pipe(
        Stream.decodeText,
        Stream.pipeThroughChannel(Sse.decode()),
        Stream.mapError(unreachable),
        // Every data event goes on, `[DONE]` and an empty `data:` included: the decoder judges
        // each against the end order. A comment line is no event and never reaches here.
        Stream.map((event) => event.data),
      );
    });
    return { protocol: "openai_chat", start } satisfies ModelChannel;
  },
);

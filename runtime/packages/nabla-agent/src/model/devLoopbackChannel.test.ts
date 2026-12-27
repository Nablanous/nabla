// @effect-diagnostics nodeBuiltinImport:off - the test serves a recorded stream from a real loopback HTTP server.
import * as NodeFS from "node:fs";
import * as NodeHttp from "node:http";
import type * as NodeNet from "node:net";
import * as NodePath from "node:path";

import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import { FetchHttpClient, HttpClient, HttpClientResponse } from "effect/http";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import { assert, describe, it } from "@effect/vitest";

import { isTurnFailure, NablaErrorCode, type TurnCancelled, type TurnFailure } from "../errors.ts";
import { makeDevLoopbackChannel } from "./devLoopbackChannel.ts";
import { STREAM_DONE } from "./ModelChannel.ts";

/** A raw Ollama 0.40.16 `/v1/chat/completions` recording, served as is. */
const recording = NodeFS.readFileSync(
  NodePath.join(import.meta.dirname, "../transport/fixtures/granite4_3b_v1default.plain.sse"),
  "utf8",
);

interface Seen {
  readonly path: string;
  readonly headers: NodeHttp.IncomingHttpHeaders;
  readonly body: Record<string, unknown>;
}

/** Routes: `/ok` streams the recording, `/moved` redirects to `/ok`, `/missing` answers 404. */
const loopbackServer = Effect.acquireRelease(
  Effect.callback<{
    readonly origin: string;
    readonly seen: Array<Seen>;
    readonly server: NodeHttp.Server;
  }>((resume) => {
    const seen: Array<Seen> = [];
    const server = NodeHttp.createServer((request, response) => {
      let body = "";
      request.setEncoding("utf8");
      request.on("data", (chunk: string) => (body += chunk));
      request.on("end", () => {
        const path = request.url ?? "";
        seen.push({ path, headers: request.headers, body: JSON.parse(body || "{}") });
        if (path.startsWith("/ok/")) {
          response.writeHead(200, { "content-type": "text/event-stream" });
          response.end(recording);
        } else if (path.startsWith("/moved/")) {
          response.writeHead(302, { location: "/ok/v1/chat/completions" });
          response.end();
        } else if (path.startsWith("/broken/")) {
          response.writeHead(500, { "content-type": "text/html" });
          response.end("<html><body>Traceback (most recent call last): ...</body></html>");
        } else {
          response.writeHead(404, { "content-type": "application/json" });
          response.end(
            JSON.stringify({
              error: {
                message: "model 'nabla-does-not-exist' not found",
                type: "api_error",
                param: null,
                code: null,
              },
            }),
          );
        }
      });
    });
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address() as NodeNet.AddressInfo;
      resume(Effect.succeed({ origin: `http://127.0.0.1:${port}`, seen, server }));
    });
  }),
  ({ server }) =>
    Effect.callback<void>((resume) => {
      server.close(() => resume(Effect.void));
      server.closeAllConnections();
    }),
);

const turnFailure = (error: TurnFailure | TurnCancelled): TurnFailure =>
  isTurnFailure(error) ? error : assert.fail(`expected a TurnFailure, got ${error._tag}`);

const call = {
  sessionId: "session-1",
  modelHint: undefined,
  request: { messages: [{ role: "user", content: "What is a fillet?" }] },
} as const;

describe("dev loopback model channel", () => {
  it.live("streams over real HTTP with no credentials and follows no redirect", () =>
    Effect.gen(function* () {
      const { origin, seen } = yield* loopbackServer;
      const channel = (base: string) =>
        makeDevLoopbackChannel({ baseUrl: `${origin}/${base}/v1`, model: "granite4:3b" });

      const payloads = yield* Stream.runCollect(Stream.unwrap((yield* channel("ok")).start(call)));
      assert.strictEqual(payloads.length, 84);
      assert.isTrue(payloads.slice(0, -1).every((payload) => payload.startsWith("{")));
      // The server's end of the stream reaches the decoder, which tells a whole stream by it.
      assert.strictEqual(payloads.at(-1), STREAM_DONE);
      const sent = seen[0]!;
      assert.strictEqual(sent.path, "/ok/v1/chat/completions");
      assert.isUndefined(sent.headers.authorization);
      assert.isUndefined(sent.headers.cookie);
      assert.deepStrictEqual(
        { model: sent.body.model, stream: sent.body.stream, options: sent.body.stream_options },
        { model: "granite4:3b", stream: true, options: { include_usage: true } },
      );

      const moved = turnFailure(
        yield* Effect.flip(Stream.runCollect(Stream.unwrap((yield* channel("moved")).start(call)))),
      );

      assert.strictEqual(moved.code, NablaErrorCode.endpointUnreachable);

      const missing = turnFailure(
        yield* Effect.flip(
          Stream.runCollect(Stream.unwrap((yield* channel("missing")).start(call))),
        ),
      );
      assert.strictEqual(missing.code, NablaErrorCode.modelNotFound);
      assert.strictEqual(missing.status, 404);
      // The user reads the server's error message, not its whole JSON body.
      assert.strictEqual(missing.message, "model 'nabla-does-not-exist' not found (HTTP 404)");

      const broken = turnFailure(
        yield* Effect.flip(
          Stream.runCollect(Stream.unwrap((yield* channel("broken")).start(call))),
        ),
      );
      assert.strictEqual(broken.code, NablaErrorCode.endpointUnreachable);
      assert.strictEqual(broken.message, "The model endpoint could not be reached. (HTTP 500)");

      // The redirect was refused, not followed: `/ok` was asked once, by the first call.
      assert.deepStrictEqual(
        seen.map((request) => request.path.split("/")[1]),
        ["ok", "moved", "missing", "broken"],
      );
    }).pipe(Effect.scoped, Effect.provide(FetchHttpClient.layer)),
  );

  it.effect("hands on every SSE data event, an empty one included, and no comment", () =>
    Effect.gen(function* () {
      const payloadsOf = Effect.fnUntraced(function* (body: string) {
        const client = HttpClient.make((request) =>
          Effect.succeed(
            HttpClientResponse.fromWeb(
              request,
              new Response(body, { headers: { "content-type": "text/event-stream" } }),
            ),
          ),
        );
        const channel = yield* makeDevLoopbackChannel({
          baseUrl: "http://127.0.0.1:1/v1",
          model: "granite4:3b",
        }).pipe(Effect.provideService(HttpClient.HttpClient, client));
        return [...(yield* Stream.runCollect(Stream.unwrap(channel.start(call))))];
      });
      const finish = JSON.stringify({ choices: [{ index: 0, delta: {}, finish_reason: "stop" }] });
      const usage = JSON.stringify({
        choices: [],
        usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 },
      });
      const whole = `data: ${finish}\n\ndata: ${usage}\n\ndata: [DONE]\n\n`;
      // An empty `data:` is an event; the decoder, not the channel, judges it.
      assert.deepStrictEqual(yield* payloadsOf(`${whole}data:\n\n`), [
        finish,
        usage,
        STREAM_DONE,
        "",
      ]);
      assert.deepStrictEqual(yield* payloadsOf(`data: ${finish}\n\ndata:\n\ndata: ${usage}\n\n`), [
        finish,
        "",
        usage,
      ]);
      // A comment line is no event, so a server's keep-alive changes nothing.
      assert.deepStrictEqual(yield* payloadsOf(`: keep-alive\n\n${whole}: bye\n\n`), [
        finish,
        usage,
        STREAM_DONE,
      ]);
    }),
  );

  it.effect("gives up on a server that sends no response, or no end to an error body", () =>
    Effect.gen(function* () {
      /** The failure of one call through a channel over `client`, started and left running. */
      const failing = Effect.fnUntraced(function* (client: HttpClient.HttpClient) {
        const channel = yield* makeDevLoopbackChannel({
          baseUrl: "http://127.0.0.1:1/v1",
          model: "granite4:3b",
        }).pipe(Effect.provideService(HttpClient.HttpClient, client));
        return yield* Stream.runCollect(Stream.unwrap(channel.start(call))).pipe(
          Effect.flip,
          Effect.forkChild,
        );
      });

      // No response at all: a local server sends its headers once the model is loaded, with
      // the first data, so they have the first-data deadline.
      const silent = yield* failing(HttpClient.make(() => Effect.never));
      yield* TestClock.adjust("299 seconds");
      assert.isUndefined(silent.pollUnsafe());
      yield* TestClock.adjust("1 second");
      const unanswered = turnFailure(yield* Fiber.join(silent));
      assert.strictEqual(unanswered.code, NablaErrorCode.endpointUnreachable);
      assert.strictEqual(unanswered.message, "The model server sent no response within 5m.");

      // An error status whose body never ends: after the start deadline it is read as empty.
      const stuck = yield* failing(
        HttpClient.make((request) =>
          Effect.succeed(
            HttpClientResponse.fromWeb(
              request,
              new Response(new ReadableStream<Uint8Array>(), { status: 503 }),
            ),
          ),
        ),
      );
      yield* TestClock.adjust("30 seconds");
      const halted = turnFailure(yield* Fiber.join(stuck));
      assert.strictEqual(halted.code, NablaErrorCode.endpointUnreachable);
      assert.strictEqual(halted.message, "The model endpoint could not be reached. (HTTP 503)");
    }).pipe(Effect.scoped),
  );
});

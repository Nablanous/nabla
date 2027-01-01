import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { describe, expect, it } from "@effect/vitest";
import type { NablaRestartPause } from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Redacted from "effect/Redacted";
import { HttpClient, HttpClientRequest, HttpRouter } from "effect/http";

import * as EmbedTicket from "./EmbedTicket.ts";
import { RestartPause } from "./restartPause.ts";
import { layer as layerRestartPauseRoutes } from "./restartPauseRoutes.ts";

const SECRET = "right-secret";
const ROUTE = "/api/nabla/restart-pause";
const off: NablaRestartPause = { state: "off", waiting: 0, paused: 0, until: null };

/** The routes over a stand-in pause, and what reached it. */
const serve = Effect.gen(function* () {
  const asked: Array<string> = [];
  const services = yield* Layer.build(
    HttpRouter.serve(
      layerRestartPauseRoutes.pipe(
        HttpRouter.provideRequest(
          Layer.mergeAll(
            Layer.mock(EmbedTicket.EmbedTicket)({
              verifySecret: (presented) =>
                presented !== undefined && Redacted.value(presented) === SECRET
                  ? Effect.void
                  : Effect.fail(
                      new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }),
                    ),
            }),
            Layer.mock(RestartPause)({
              begin: (limit) =>
                Effect.sync(() => {
                  asked.push(`begin ${Duration.toSeconds(limit)}`);
                  return { ...off, state: "resting" as const, waiting: 2 };
                }),
              status: Effect.sync(() => (asked.push("status"), off)),
              end: Effect.sync(() => (asked.push("end"), off)),
            }),
          ),
        ),
      ),
      { disableListenLog: true, disableLogger: true },
    ).pipe(Layer.provideMerge(NodeHttpServer.layerTest), Layer.provide(NodeServices.layer)),
  );
  return { asked, client: Context.get(services, HttpClient.HttpClient) };
});

const withSecret = HttpClientRequest.setHeaders({ "x-nabla-embed-secret": SECRET });

describe("the pause ahead of a restart", () => {
  it.effect("begins, answers and ends for Nabla's server", () =>
    Effect.gen(function* () {
      const { asked, client } = yield* serve;
      const post = (body: unknown) =>
        client.execute(
          HttpClientRequest.post(ROUTE).pipe(withSecret, HttpClientRequest.bodyJsonUnsafe(body)),
        );
      const begun = yield* post({ seconds: 30 });
      expect(begun.status).toBe(200);
      expect(yield* begun.json).toEqual({ ...off, state: "resting", waiting: 2 });
      expect(begun.headers["cache-control"]).toBe("no-store");
      yield* post({});
      yield* client.execute(HttpClientRequest.get(ROUTE).pipe(withSecret));
      const ended = yield* client.execute(HttpClientRequest.delete(ROUTE).pipe(withSecret));
      expect(yield* ended.json).toEqual(off);
      expect(asked).toEqual(["begin 30", "begin 90", "status", "end"]);

      for (const body of [{ seconds: 4 }, { seconds: 301 }, { seconds: 9.5 }, { minutes: 1 }]) {
        const refused = yield* post(body);
        expect(refused.status, JSON.stringify(body)).toBe(400);
      }
      expect(asked).toHaveLength(4);
    }),
  );

  it.effect("answers the embed secret alone, and nobody through a proxy", () =>
    Effect.gen(function* () {
      const { asked, client } = yield* serve;
      const proxied = { "x-nabla-embed-secret": SECRET, "x-forwarded-for": "203.0.113.9" };
      const signedIn = {
        "x-nabla-embed-secret": SECRET,
        cookie: "nabla_engine_session=synthetic-session",
      };
      for (const request of [
        HttpClientRequest.get(ROUTE),
        HttpClientRequest.post(ROUTE).pipe(HttpClientRequest.bodyJsonUnsafe({})),
        HttpClientRequest.delete(ROUTE),
      ])
        for (const [headers, status] of [
          [{}, 401],
          [{ "x-nabla-embed-secret": "synthetic-wrong-secret" }, 401],
          [signedIn, 401],
          [proxied, 403],
        ] as const) {
          const refused = yield* client.execute(
            request.pipe(HttpClientRequest.setHeaders(headers)),
          );
          expect(refused.status, `${request.method} ${JSON.stringify(headers)}`).toBe(status);
        }
      expect(asked).toEqual([]);
    }),
  );
});

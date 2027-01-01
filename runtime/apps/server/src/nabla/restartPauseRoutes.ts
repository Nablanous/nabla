import { type NablaRestartPause, NablaRestartPauseRequest } from "@nabla-engine/contracts";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import { HttpRouter, HttpServerRequest, type HttpServerResponse } from "effect/http";

import { NABLA_RESTART_PAUSE_ROUTE } from "./corsFreeRoutes.ts";
import * as NablaHttp from "./http.ts";
import { RestartPause } from "./restartPause.ts";

const DEFAULT_LIMIT = Duration.seconds(90);

const route = (
  method: "GET" | "POST" | "DELETE",
  handle: (
    request: HttpServerRequest.HttpServerRequest,
  ) => Effect.Effect<NablaRestartPause, HttpServerResponse.HttpServerResponse, RestartPause>,
) =>
  HttpRouter.add(
    method,
    NABLA_RESTART_PAUSE_ROUTE,
    Effect.gen(function* () {
      const request = yield* HttpServerRequest.HttpServerRequest;
      const refused = yield* NablaHttp.embedSecretOnlyRefusal(request);
      if (refused !== undefined) return refused;
      const outcome = yield* handle(request).pipe(Effect.result);
      return outcome._tag === "Success" ? NablaHttp.jsonResponse(outcome.success) : outcome.failure;
    }),
  );

/** Interface 6a: Nabla's server lets the chats rest before the app restarts. */
export const layer = Layer.mergeAll(
  route("GET", () => RestartPause.use((pause) => pause.status)),
  route("POST", (request) =>
    NablaHttp.decodeJsonBody(NablaRestartPauseRequest, request).pipe(
      Effect.flatMap(({ seconds }) =>
        RestartPause.use((pause) =>
          pause.begin(seconds === undefined ? DEFAULT_LIMIT : Duration.seconds(seconds)),
        ),
      ),
    ),
  ),
  route("DELETE", () => RestartPause.use((pause) => pause.end)),
);

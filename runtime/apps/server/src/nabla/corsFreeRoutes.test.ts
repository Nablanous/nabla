import * as NodeServices from "@effect/platform-node/NodeServices";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import { HttpRouter, HttpServerResponse } from "effect/http";
import { describe, expect, it } from "vite-plus/test";

import * as ServerConfig from "../config.ts";
import * as ServerHttp from "../http.ts";
import {
  NABLA_ACTIVE_THREADS_ROUTE,
  NABLA_OPEN_CARDS_DISMISS_ROUTE,
  NABLA_OPEN_CARDS_ROUTE,
  NABLA_RESTART_PAUSE_ROUTE,
} from "./corsFreeRoutes.ts";

// Interface 6a: only Nabla's server calls these, so no browser may read them.
const routes = [
  NABLA_ACTIVE_THREADS_ROUTE,
  NABLA_RESTART_PAUSE_ROUTE,
  NABLA_OPEN_CARDS_ROUTE,
  NABLA_OPEN_CARDS_DISMISS_ROUTE,
] as const;

describe("routes only Nabla's server calls", () => {
  it("answer without CORS headers while the engine's own API keeps them", async () => {
    const layerRoutes = Layer.effectDiscard(
      Effect.gen(function* () {
        const router = yield* HttpRouter.HttpRouter;
        yield* router.add("GET", "/api/environment", HttpServerResponse.empty());
        for (const route of routes) yield* router.add("GET", route, HttpServerResponse.empty());
      }),
    );
    const layerApp = Layer.merge(layerRoutes, ServerHttp.layerBrowserApiCors).pipe(
      Layer.provide(ServerConfig.layerTest(process.cwd(), { prefix: "nabla-cors-test-" })),
      Layer.provide(NodeServices.layer),
    );
    const { handler, dispose } = HttpRouter.toWebHandler(layerApp, { disableLogger: true });
    const origin = "https://page.example";
    const request = (path: string, method: "GET" | "OPTIONS") =>
      handler(
        new Request(`http://127.0.0.1${path}`, {
          method,
          headers: {
            origin,
            ...(method === "OPTIONS"
              ? {
                  "access-control-request-method": "GET",
                  "access-control-request-headers": "authorization",
                }
              : {}),
          },
        }),
      );
    try {
      expect(
        (await request("/api/environment", "GET")).headers.get("access-control-allow-origin"),
      ).toBe("*");
      for (const route of routes)
        for (const method of ["GET", "OPTIONS"] as const) {
          const { headers } = await request(`${route}?x=1`, method);
          expect(headers.get("access-control-allow-origin"), `${method} ${route}`).toBeNull();
          expect(headers.get("access-control-allow-headers"), `${method} ${route}`).toBeNull();
        }
    } finally {
      await dispose();
    }
  });
});

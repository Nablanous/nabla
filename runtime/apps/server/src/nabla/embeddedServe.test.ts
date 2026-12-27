import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as ConfigProvider from "effect/ConfigProvider";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Ref from "effect/Ref";
import { HttpServer } from "effect/http";
import * as NetAddress from "effect/net/NetAddress";
import { describe } from "vite-plus/test";

import * as ServerConfig from "../config.ts";
import * as EmbeddedServe from "./embeddedServe.ts";

const UPSTREAM_BLOCK = "Nabla chat engine is ready.\nToken: upstream-token";

/** The headless output for `env`, and how often the upstream pairing block was issued. */
const headless = (env: Record<string, string>) =>
  Effect.gen(function* () {
    const issued = yield* Ref.make(0);
    const upstream = Ref.update(issued, (count) => count + 1).pipe(Effect.as(UPSTREAM_BLOCK));
    const output = yield* EmbeddedServe.headlessServeOutput(upstream);
    return { output, issued: yield* Ref.get(issued) };
  }).pipe(
    Effect.provide(
      Layer.mergeAll(
        ConfigProvider.layer(ConfigProvider.fromEnv({ env })),
        Layer.mock(HttpServer.HttpServer)({
          address: NetAddress.inetAddressFromIpStringUnsafe("127.0.0.1", 47222),
        }),
        ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-embedded-serve-" }).pipe(
          Layer.provide(NodeServices.layer),
        ),
      ),
    ),
    Effect.provideService(HostProcess.Platform, "win32"),
  );

describe("serve's startup output for an engine Nabla embeds", () => {
  it.effect("issues no pairing credential and prints none when the embed secret file is set", () =>
    Effect.gen(function* () {
      const { output, issued } = yield* headless({
        NABLA_EMBED_SECRET_FILE: "C:\\nabla\\config\\engine\\embed-secret",
      });
      expect(issued).toBe(0);
      expect(output).toContain("Nabla chat engine is ready.");
      expect(output).toContain("Connection string: http://");
      expect(output).toContain(":47222");
      // Nothing a reader of the log could sign in with, in any of the forms Nabla's launchers hide.
      expect(output).not.toMatch(/^\s*(?:token|pairing ?url|app link)\s*:/imu);
      expect(output).not.toMatch(/[#?&]token=/iu);
      expect(output).not.toMatch(/[\u2580\u2584\u2588]/u);
    }),
  );

  it.effect("keeps the upstream pairing block for an engine nothing embeds", () =>
    Effect.gen(function* () {
      for (const env of [{}, { NABLA_EMBED_SECRET_FILE: "  " }]) {
        const { output, issued } = yield* headless(env);
        expect(issued, JSON.stringify(env)).toBe(1);
        expect(output).toBe(UPSTREAM_BLOCK);
      }
    }),
  );
});

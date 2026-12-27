// @effect-diagnostics processEnvInEffect:off - the spawn test needs the server's real process.env.
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import { mergeProviderInstanceEnvironment } from "@nabla-engine/provider-core/server/instanceEnvironment";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import {
  nablaEngineEnvironment,
  takeNablaEngineEnvironment,
  withoutNablaVariables,
} from "@nabla-engine/shared/nablaProviderEnvironment";
import * as Effect from "effect/Effect";
import * as Stream from "effect/Stream";
import * as ChildProcess from "effect/process/ChildProcess";
import * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";
import { describe } from "vite-plus/test";

import { providerHostEnvironment } from "../policy/managedProviders.ts";

const host = {
  PATH: "/usr/bin",
  NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100",
  NABLA_CONNECTION_KEY_FILE: "C:/nabla/engine.key",
  nabla_embed_secret_file: "C:/nabla/embed.secret",
  NABLA_VAULT: "C:/vault",
  NABLAENGINE_CODEX_LAUNCH_ARGS: "--flag",
  NABLAISH: "kept",
};
const hostWithoutNabla = {
  PATH: "/usr/bin",
  NABLA_VAULT: "C:/vault",
  NABLAENGINE_CODEX_LAUNCH_ARGS: "--flag",
  NABLAISH: "kept",
};

describe("provider host environment", () => {
  it("drops the engine's NABLA_ names, in any case, with or without a managed policy", () => {
    expect(providerHostEnvironment(undefined, host)).toEqual(hostWithoutNabla);
    expect(
      providerHostEnvironment({ organization: "Example Corp", limits: {} } as never, host),
    ).toEqual({ PATH: "/usr/bin", NABLA_VAULT: "C:/vault", NABLAISH: "kept" });
    expect(host.NABLA_CONTROL_PLANE_URL).toBe("http://127.0.0.1:8100");
  });

  it("returns an environment without the engine's names as the same object", () => {
    const clean = { PATH: "/usr/bin", NABLA_VAULT: "C:/vault" };
    expect(withoutNablaVariables(clean)).toBe(clean);
    expect(providerHostEnvironment(undefined, clean)).toBe(clean);
  });

  // Every driver, its probes and text generation, installation and usage readers merge here.
  it.effect("merges an instance's variables over the host environment, without NABLA_", () =>
    Effect.gen(function* () {
      const configured = [{ name: "CUSTOM_VALUE", value: "on", sensitive: false }];
      expect(yield* mergeProviderInstanceEnvironment(configured, host)).toEqual({
        ...hostWithoutNabla,
        CUSTOM_VALUE: "on",
      });
      // Without a base, the host environment in context, not the server's own process.env.
      expect(
        yield* mergeProviderInstanceEnvironment(undefined).pipe(
          Effect.provideService(HostProcess.Environment, host),
        ),
      ).toEqual(hostWithoutNabla);
    }),
  );
});

const PRINT_ENVIRONMENT = `process.stdout.write(JSON.stringify({
  url: process.env.NABLA_CONTROL_PLANE_URL ?? null,
  key: process.env.NABLA_CONNECTION_KEY_FILE ?? null,
  vault: process.env.NABLA_VAULT ?? null,
}))`;

describe("the server's process environment after entry", () => {
  // ACP agents, Codex probes and provider installs spawn with extendEnv, which merges the
  // server's process.env back over a scrubbed environment; only taking the names out helps.
  it.live("keeps the engine's names from a child that merges process.env back in", () =>
    Effect.acquireUseRelease(
      Effect.sync(() => {
        const before = { ...process.env };
        process.env.NABLA_CONTROL_PLANE_URL = "http://127.0.0.1:8100";
        process.env.NABLA_CONNECTION_KEY_FILE = "C:/nabla/engine.key";
        process.env.NABLA_VAULT = "C:/vault";
        return before;
      }),
      () =>
        Effect.gen(function* () {
          const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
          const printed = (options: ChildProcess.CommandOptions) =>
            spawner
              .spawn(ChildProcess.make(process.execPath, ["-e", PRINT_ENVIRONMENT], options))
              .pipe(
                Effect.flatMap((child) =>
                  child.stdout.pipe(
                    Stream.decodeText(),
                    Stream.mkString,
                    Effect.map((text): unknown => JSON.parse(text)),
                  ),
                ),
                Effect.scoped,
              );
          const scrubbed = withoutNablaVariables({ ...process.env });
          const afterEntry = { url: null, key: null, vault: "C:/vault" };

          // The leak the scrub alone leaves: extendEnv merges process.env back.
          expect(yield* printed({ env: scrubbed, extendEnv: true })).toMatchObject({
            url: "http://127.0.0.1:8100",
          });

          takeNablaEngineEnvironment(process.env);

          expect(yield* printed({ env: scrubbed, extendEnv: true })).toEqual(afterEntry);
          expect(
            yield* printed({ env: { PATH: process.env.PATH ?? "" }, extendEnv: true }),
          ).toEqual(afterEntry);
          expect(nablaEngineEnvironment()).toEqual({
            NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100",
            NABLA_CONNECTION_KEY_FILE: "C:/nabla/engine.key",
          });
        }),
      (before) =>
        Effect.sync(() => {
          for (const name of [
            "NABLA_CONTROL_PLANE_URL",
            "NABLA_CONNECTION_KEY_FILE",
            "NABLA_VAULT",
          ]) {
            if (before[name] === undefined) delete process.env[name];
            else process.env[name] = before[name];
          }
        }),
    ).pipe(Effect.provide(NodeServices.layer)),
  );
});

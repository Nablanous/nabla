import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import { takeNablaEngineEnvironment } from "@nabla-engine/shared/nablaProviderEnvironment";
import * as ConfigProvider from "effect/ConfigProvider";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Logger from "effect/Logger";
import { describe } from "vite-plus/test";

import * as NablaConfig from "./NablaConfig.ts";

const keyFile = `${import.meta.dirname}/connection.key`;
const secretFile = `${import.meta.dirname}/embed.secret`;
const remoteEmptyLine = "Remote access is off: NABLA_REMOTE_LOGINS is empty.";

const load = (env: Record<string, string>) =>
  NablaConfig.NablaConfig.pipe(
    Effect.provide(
      NablaConfig.layer.pipe(
        Layer.provide(ConfigProvider.layer(ConfigProvider.fromEnv({ env }))),
        Layer.provide(NodeServices.layer),
      ),
    ),
  );

describe("NablaConfig", () => {
  it.effect("is unconfigured with contract defaults when no Nabla variable is set", () =>
    Effect.gen(function* () {
      const config = yield* load({});
      expect(config).toMatchObject({
        configured: false,
        controlPlaneUrl: undefined,
        connectionId: "chat-engine",
        connectionKeyFile: undefined,
        embedSecretFile: undefined,
        frameAncestors: ["http://127.0.0.1:5273", "http://localhost:5273"],
        engineInstance: undefined,
      });
      expect(Duration.toSeconds(config.agentPollInterval)).toBe(10);
    }),
  );

  it.effect("accepts NABLA_PROVIDER_LOGIN_READS only as on or off", () =>
    Effect.gen(function* () {
      // What the value allows is providerLoginReadsAllowed's (providerLoginReads.test.ts).
      for (const value of ["on", " ON ", "off", "  "]) {
        expect((yield* load({ NABLA_PROVIDER_LOGIN_READS: value })).configured, value).toBe(false);
      }
      for (const value of ["yes", "1", "true", "on off"]) {
        const error = yield* load({ NABLA_PROVIDER_LOGIN_READS: value }).pipe(Effect.flip);
        expect(error, value).toMatchObject({
          _tag: "NablaConfigError",
          variable: "NABLA_PROVIDER_LOGIN_READS",
          problem: "invalid_provider_login_reads",
        });
        expect(error.message).toBe("NABLA_PROVIDER_LOGIN_READS must be on or off.");
      }
    }),
  );

  it.effect("reads the instance the process that started the engine gave it", () =>
    Effect.gen(function* () {
      const instance = "4f0c2a8e-6b1d-4c3e-9a7f-0d2b5e8c1a36";
      expect((yield* load({ NABLA_ENGINE_INSTANCE: ` ${instance} ` })).engineInstance).toBe(
        instance,
      );
      expect((yield* load({ NABLA_ENGINE_INSTANCE: "  " })).engineInstance).toBeUndefined();
      for (const value of ["two words", "a;b", "line\nbreak", "é", "x".repeat(65)]) {
        const error = yield* load({ NABLA_ENGINE_INSTANCE: value }).pipe(Effect.flip);
        expect(error, value).toMatchObject({
          _tag: "NablaConfigError",
          variable: "NABLA_ENGINE_INSTANCE",
          problem: "invalid_engine_instance",
        });
      }
    }),
  );

  it.effect("reads every value and keeps only the origin of a loopback URL", () =>
    Effect.gen(function* () {
      const config = yield* load({
        NABLA_CONTROL_PLANE_URL: " http://localhost:8100/ ",
        NABLA_CONNECTION_ID: "engine_2",
        NABLA_CONNECTION_KEY_FILE: keyFile,
        NABLA_AGENT_POLL_SECONDS: "3",
        NABLA_EMBED_SECRET_FILE: secretFile,
        NABLA_FRAME_ANCESTORS: "http://127.0.0.1:5273  http://127.0.0.1:6000",
      });
      expect(config).toMatchObject({
        configured: true,
        controlPlaneUrl: "http://localhost:8100",
        connectionId: "engine_2",
        connectionKeyFile: keyFile,
        embedSecretFile: secretFile,
        frameAncestors: ["http://127.0.0.1:5273", "http://127.0.0.1:6000"],
      });
      expect(Duration.toSeconds(config.agentPollInterval)).toBe(3);
      expect((yield* load({ NABLA_CONTROL_PLANE_URL: "http://[::1]:8100" })).controlPlaneUrl).toBe(
        "http://[::1]:8100",
      );
    }),
  );

  it.effect("stays unconfigured while the URL or the key file is missing", () =>
    Effect.gen(function* () {
      expect((yield* load({ NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100" })).configured).toBe(
        false,
      );
      expect((yield* load({ NABLA_CONNECTION_KEY_FILE: keyFile })).configured).toBe(false);
      expect((yield* load({ NABLA_CONTROL_PLANE_URL: "  " })).controlPlaneUrl).toBeUndefined();
    }),
  );

  it.effect("refuses a control-plane URL that is not a loopback origin", () =>
    Effect.gen(function* () {
      for (const url of [
        "http://192.168.1.10:8100",
        "http://example.com",
        "http://127.0.0.1.example.com:8100",
        "http://127.0.0.1:8100/api",
        "http://127.0.0.1:8100/?x=1",
        "http://user:secret@127.0.0.1:8100",
        "ftp://127.0.0.1:8100",
        "127.0.0.1:8100",
      ]) {
        const error = yield* load({ NABLA_CONTROL_PLANE_URL: url }).pipe(Effect.flip);
        expect(error, url).toMatchObject({
          _tag: "NablaConfigError",
          variable: "NABLA_CONTROL_PLANE_URL",
          problem: "not_loopback_origin",
        });
      }
    }),
  );

  it.effect("refuses relative file paths, unsafe ids, bad intervals and CSP separators", () =>
    Effect.gen(function* () {
      const cases = [
        [{ NABLA_CONNECTION_KEY_FILE: "keys/engine.key" }, "not_absolute_path"],
        [{ NABLA_EMBED_SECRET_FILE: "embed.secret" }, "not_absolute_path"],
        [{ NABLA_CONNECT_TUNNEL_SECRET_FILE: "connect/tunnel-secret" }, "not_absolute_path"],
        [{ NABLA_CONNECT_DIRECT_MODE: "public" }, "invalid_connect_direct_mode"],
        [{ NABLA_CONNECT_DIRECT_MODE: "true" }, "invalid_connect_direct_mode"],
        [{ NABLA_CONNECTION_ID: "../admin" }, "invalid_connection_id"],
        [{ NABLA_AGENT_POLL_SECONDS: "0" }, "invalid_poll_seconds"],
        [{ NABLA_AGENT_POLL_SECONDS: "1.5" }, "invalid_poll_seconds"],
        [{ NABLA_FRAME_ANCESTORS: "http://127.0.0.1:5273;script-src *" }, "invalid_frame_ancestor"],
      ] as const;
      for (const [env, problem] of cases) {
        const error = yield* load(env).pipe(Effect.flip);
        expect(error, JSON.stringify(env)).toMatchObject({ _tag: "NablaConfigError", problem });
      }
    }),
  );

  it.effect("keeps remote access off unless an origin and a login are set, and says so once", () =>
    Effect.gen(function* () {
      const messages: Array<unknown> = [];
      const logger = Logger.make(({ message }) => {
        messages.push(Array.isArray(message) ? message[0] : message);
      });
      const remoteOrigin = "https://my-pc.my-tailnet.ts.net:8444";
      expect((yield* load({}).pipe(Effect.withLogger(logger))).remote).toBeUndefined();
      expect(
        (yield* load({ NABLA_REMOTE_LOGINS: "  " }).pipe(Effect.withLogger(logger))).remote,
      ).toBeUndefined();
      expect(messages).toEqual([]);
      for (const logins of [undefined, "", "   "]) {
        const env: Record<string, string> = { NABLA_REMOTE_ORIGIN: remoteOrigin };
        if (logins !== undefined) env.NABLA_REMOTE_LOGINS = logins;
        const config = yield* load(env).pipe(Effect.withLogger(logger));
        expect(config.remote, String(logins)).toBeUndefined();
      }
      expect(messages).toEqual(Array.from({ length: 3 }, () => remoteEmptyLine));
    }),
  );

  it.effect("reads remote access, and refuses a remote setting the server could not keep", () =>
    Effect.gen(function* () {
      const remoteOrigin = "https://my-pc.my-tailnet.ts.net:8444";
      const shellOrigin = "https://my-pc.my-tailnet.ts.net:8443";
      const remote = {
        NABLA_REMOTE_ORIGIN: remoteOrigin,
        NABLA_REMOTE_LOGINS: "synthetic-owner@example.com synthetic-other@example.com",
        NABLA_EMBED_SECRET_FILE: secretFile,
        NABLA_FRAME_ANCESTORS: `http://127.0.0.1:5273 ${shellOrigin}`,
      };
      expect((yield* load(remote)).remote).toEqual({
        origin: remoteOrigin,
        host: "my-pc.my-tailnet.ts.net:8444",
        hostname: "my-pc.my-tailnet.ts.net",
        logins: new Set(["synthetic-owner@example.com", "synthetic-other@example.com"]),
        shellOrigins: ["http://127.0.0.1:5273", shellOrigin],
      });
      const cases = [
        [
          { NABLA_REMOTE_LOGINS: "synthetic-owner@example.com" },
          "NABLA_REMOTE_ORIGIN",
          "remote_origin_missing",
        ],
        [
          { ...remote, NABLA_REMOTE_ORIGIN: "http://my-pc.my-tailnet.ts.net:8444" },
          "NABLA_REMOTE_ORIGIN",
          "invalid_remote_origin",
        ],
        [
          { ...remote, NABLA_REMOTE_ORIGIN: "https://127.0.0.1:8444" },
          "NABLA_REMOTE_ORIGIN",
          "invalid_remote_origin",
        ],
        [
          { ...remote, NABLA_REMOTE_LOGINS: "synthetic-owner" },
          "NABLA_REMOTE_LOGINS",
          "invalid_remote_login",
        ],
        [
          { ...remote, NABLA_EMBED_SECRET_FILE: "" },
          "NABLA_EMBED_SECRET_FILE",
          "remote_needs_embed_secret",
        ],
        [
          { ...remote, NABLA_FRAME_ANCESTORS: "" },
          "NABLA_FRAME_ANCESTORS",
          "remote_needs_frame_ancestor",
        ],
        [
          { ...remote, NABLA_FRAME_ANCESTORS: remoteOrigin },
          "NABLA_FRAME_ANCESTORS",
          "remote_needs_frame_ancestor",
        ],
      ] as const;
      for (const [env, variable, problem] of cases) {
        const error = yield* load(env).pipe(Effect.flip);
        expect(error, JSON.stringify(env)).toMatchObject({
          _tag: "NablaConfigError",
          variable,
          problem,
        });
        // The message names the variables, never a value.
        expect(error.message).not.toContain("synthetic");
        expect(error.message).not.toContain("127.0.0.1");
      }
    }),
  );

  it.effect("reads what the server took out of process.env at entry", () =>
    Effect.gen(function* () {
      takeNablaEngineEnvironment({
        NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100",
        NABLA_CONNECTION_KEY_FILE: keyFile,
        NABLA_FRAME_ANCESTORS: "http://127.0.0.1:6000",
      });
      expect(yield* load({})).toMatchObject({
        configured: true,
        controlPlaneUrl: "http://127.0.0.1:8100",
        connectionKeyFile: keyFile,
        frameAncestors: ["http://127.0.0.1:6000"],
      });
      // A config provider that has a value, as a test's does, still wins.
      expect(
        (yield* load({ NABLA_CONTROL_PLANE_URL: "http://localhost:8200" })).controlPlaneUrl,
      ).toBe("http://localhost:8200");
    }).pipe(Effect.ensuring(Effect.sync(() => takeNablaEngineEnvironment({})))),
  );

  it.effect("reads NABLA_CONNECT_TUNNEL_SECRET_FILE and NABLA_CONNECT_DIRECT_MODE (D684)", () =>
    Effect.gen(function* () {
      const defaults = yield* load({});
      expect(defaults.connectTunnelSecretFile).toBeUndefined();
      expect(defaults.connectDirectMode).toBe("off");

      const tunnelFile = `${import.meta.dirname}/tunnel.secret`;
      const privateCfg = yield* load({
        NABLA_CONNECT_TUNNEL_SECRET_FILE: ` ${tunnelFile} `,
        NABLA_CONNECT_DIRECT_MODE: " PRIVATE ",
      });
      expect(privateCfg.connectTunnelSecretFile).toBe(tunnelFile);
      expect(privateCfg.connectDirectMode).toBe("private");
    }),
  );
});

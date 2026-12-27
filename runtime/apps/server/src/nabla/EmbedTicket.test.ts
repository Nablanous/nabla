import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import { getPairingTokenFromUrl, stripPairingTokenFromUrl } from "@nabla-engine/shared/remote";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Redacted from "effect/Redacted";
import { describe } from "vite-plus/test";

import * as EnvironmentAuth from "../auth/EnvironmentAuth.ts";
import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as ServerConfig from "../config.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ManagedPolicy from "../policy/ManagedPolicy.ts";
import * as EmbedTicket from "./EmbedTicket.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaRemoteAccess from "./NablaRemoteAccess.ts";

// A fixture in the format Nabla writes: 32 random bytes as hex.
const SECRET = "3f9c0a7e".repeat(8);
const WEB_ORIGIN = "http://127.0.0.1:43733";
const browser = { deviceType: "desktop", ipAddress: "127.0.0.1" } as const;

const layerEnvironmentAuth = EnvironmentAuth.layer.pipe(
  Layer.provide(ManagedPolicy.layerTest()),
  Layer.provide(SqlitePersistence.layerMemory),
  Layer.provide(ServerSecretStore.layer),
  Layer.provideMerge(ServerEnvironment.layerIdentity),
  Layer.provide(ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-nabla-embed-" })),
);

/** `secretFile`: the file's content, `missing` for a path with no file, or `unset`. */
const makeEmbedTicket = Effect.fn(function* (secretFile: string | "missing" | "unset") {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const directory = yield* fileSystem.makeTempDirectoryScoped({
    prefix: "nabla-engine-nabla-embed-",
  });
  const secretPath = path.join(directory, "embed.secret");
  if (secretFile !== "missing" && secretFile !== "unset") {
    yield* fileSystem.writeFileString(secretPath, secretFile);
  }
  const context = yield* Layer.build(
    EmbedTicket.layer.pipe(
      Layer.provideMerge(layerEnvironmentAuth),
      Layer.provide(
        Layer.succeed(
          NablaConfig.NablaConfig,
          NablaConfig.NablaConfig.of({
            configured: false,
            controlPlaneUrl: undefined,
            connectionId: "chat-engine",
            connectionKeyFile: undefined,
            agentPollInterval: Duration.seconds(10),
            embedSecretFile: secretFile === "unset" ? undefined : secretPath,
            frameAncestors: [],
            engineInstance: undefined,
          }),
        ),
      ),
    ),
  );
  return {
    embedTicket: Context.get(context, EmbedTicket.EmbedTicket),
    environmentAuth: Context.get(context, EnvironmentAuth.EnvironmentAuth),
    environmentId: yield* Context.get(context, ServerEnvironment.ServerEnvironmentIdentity)
      .getEnvironmentId,
  };
});

const layerPlatform = Layer.mergeAll(NodeServices.layer, NodeCrypto.layer);

describe("EmbedTicket", () => {
  it.effect("mints a standard one-time credential that a browser can sign in with once", () =>
    Effect.gen(function* () {
      const { embedTicket, environmentAuth } = yield* makeEmbedTicket(`${SECRET}\n`);

      const ticket = yield* embedTicket.issue(Redacted.make(SECRET));

      expect(ticket.path).toMatch(/^\/#token=[^&]+$/u);
      expect(ticket.expiresAt).toBe("1970-01-01T00:02:00.000Z");
      // The same helpers the web's auth gate uses to read and then strip the token.
      const pageUrl = new URL(ticket.path, WEB_ORIGIN);
      const credential = getPairingTokenFromUrl(pageUrl);
      expect(credential).not.toBeNull();
      expect(stripPairingTokenFromUrl(pageUrl).href).toBe(`${WEB_ORIGIN}/`);
      expect(yield* environmentAuth.listPairingLinks()).toEqual([
        expect.objectContaining({ subject: "nabla-embed", label: "Nabla Chat tab" }),
      ]);

      const signedIn = yield* environmentAuth.createBrowserSession(credential!, browser);
      expect(signedIn.response.authenticated).toBe(true);
      expect(yield* environmentAuth.listSessions()).toEqual([
        expect.objectContaining({
          subject: "nabla-embed",
          method: "browser-session-cookie",
          client: expect.objectContaining({ label: "Nabla Chat tab" }),
        }),
      ]);
      expect(
        yield* environmentAuth.createBrowserSession(credential!, browser).pipe(Effect.flip),
      ).toMatchObject({ _tag: "ServerAuthInvalidCredentialError" });
    }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect("opens a thread at the engine web's own path for it, with the same credential", () =>
    Effect.gen(function* () {
      const { embedTicket, environmentAuth, environmentId } = yield* makeEmbedTicket(SECRET);
      // An engine-made id holds `:` and `%`, which the router keeps encoded in the path.
      const threadId = "thread:project:p%2F1:t 1";

      const ticket = yield* embedTicket.issue(Redacted.make(SECRET), { threadId });

      const pageUrl = new URL(ticket.path, WEB_ORIGIN);
      expect(pageUrl.pathname).toBe(
        `/${encodeURIComponent(environmentId)}/${encodeURIComponent(threadId)}`,
      );
      expect(pageUrl.pathname.split("/").map(decodeURIComponent)).toEqual([
        "",
        environmentId,
        threadId,
      ]);
      const credential = getPairingTokenFromUrl(pageUrl);
      expect(credential).not.toBeNull();
      expect(stripPairingTokenFromUrl(pageUrl).href).toBe(`${WEB_ORIGIN}${pageUrl.pathname}`);
      const signedIn = yield* environmentAuth.createBrowserSession(credential!, browser);
      expect(signedIn.response.authenticated).toBe(true);
      // Without a thread the web opens on its start page, as before.
      expect((yield* embedTicket.issue(Redacted.make(SECRET), {})).path).toMatch(
        /^\/#token=[^&]+$/u,
      );
    }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect("opens a framed settings page at its own path, with the same standard credential", () =>
    Effect.gen(function* () {
      const { embedTicket, environmentAuth } = yield* makeEmbedTicket(SECRET);

      const ticket = yield* embedTicket.issue(Redacted.make(SECRET), { page: "projects-git" });

      const pageUrl = new URL(ticket.path, WEB_ORIGIN);
      expect(pageUrl.pathname).toBe("/nabla/settings/projects-git");
      const credential = getPairingTokenFromUrl(pageUrl);
      expect(stripPairingTokenFromUrl(pageUrl).href).toBe(
        `${WEB_ORIGIN}/nabla/settings/projects-git`,
      );
      expect(yield* environmentAuth.listPairingLinks()).toEqual([
        expect.objectContaining({ subject: "nabla-embed", label: "Nabla Chat tab" }),
      ]);
      const signedIn = yield* environmentAuth.createBrowserSession(credential!, browser);
      expect(signedIn.response.authenticated).toBe(true);
    }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect("opens an engine's setup page or the add page (interface 6c)", () =>
    Effect.gen(function* () {
      const { embedTicket, environmentAuth } = yield* makeEmbedTicket(SECRET);

      const setup = new URL(
        (yield* embedTicket.issue(Redacted.make(SECRET), { engine: "hub-claude_work" })).path,
        WEB_ORIGIN,
      );
      expect(setup.pathname).toBe("/nabla/engines/hub-claude_work");
      const credential = getPairingTokenFromUrl(setup);
      expect(credential).not.toBeNull();
      expect(
        (yield* environmentAuth.createBrowserSession(credential!, browser)).response,
      ).toMatchObject({ authenticated: true });
      expect(
        new URL(
          (yield* embedTicket.issue(Redacted.make(SECRET), { engine: "add" })).path,
          WEB_ORIGIN,
        ).pathname,
      ).toBe("/nabla/engines/add");
    }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect("refuses a missing or wrong secret without minting anything", () =>
    Effect.gen(function* () {
      const { embedTicket, environmentAuth } = yield* makeEmbedTicket(SECRET);
      const cases = [
        [undefined, "missing"],
        [Redacted.make("   "), "missing"],
        [Redacted.make(SECRET.slice(1)), "mismatch"],
        [Redacted.make(`${SECRET}0`), "mismatch"],
        [Redacted.make(SECRET.toUpperCase()), "mismatch"],
      ] as const;

      for (const [secret, reason] of cases) {
        expect(yield* embedTicket.issue(secret).pipe(Effect.flip)).toMatchObject({
          _tag: "NablaEmbedSecretRejectedError",
          reason,
        });
        expect(
          yield* embedTicket.issue(secret, { threadId: "thread-1" }).pipe(Effect.flip),
        ).toMatchObject({ _tag: "NablaEmbedSecretRejectedError", reason });
        // The thread API (interface 6a) checks the same secret the same way.
        expect(yield* embedTicket.verifySecret(secret).pipe(Effect.flip)).toMatchObject({
          _tag: "NablaEmbedSecretRejectedError",
          reason,
        });
      }
      expect(yield* environmentAuth.listPairingLinks()).toEqual([]);
      yield* embedTicket.verifySecret(Redacted.make(` ${SECRET} `));
      expect(yield* environmentAuth.listPairingLinks()).toEqual([]);
    }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect("remembers what it issues for a remote sign-in only while remote access is on", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const directory = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-nabla-embed-",
      });
      const secretPath = path.join(directory, "embed.secret");
      yield* fileSystem.writeFileString(secretPath, SECRET);
      const remote = {
        origin: "https://my-pc.my-tailnet.ts.net:8444",
        host: "my-pc.my-tailnet.ts.net:8444",
        hostname: "my-pc.my-tailnet.ts.net",
        logins: new Set(["synthetic-owner@example.com"]),
        shellOrigins: ["https://my-pc.my-tailnet.ts.net:8443"],
      };
      const issueAndTake = Effect.fn(function* (
        access: typeof remote | undefined,
        runtimeBasePath = "",
      ) {
        const layerBaseConfig = ServerConfig.layerTest(process.cwd(), {
          prefix: "nabla-engine-nabla-embed-",
        });
        const layerServerConfig =
          runtimeBasePath === ""
            ? layerBaseConfig
            : Layer.effect(
                ServerConfig.ServerConfig,
                Effect.map(ServerConfig.ServerConfig, (base) =>
                  ServerConfig.ServerConfig.of({ ...base, runtimeBasePath }),
                ),
              ).pipe(Layer.provide(layerBaseConfig));
        const layerScopedAuth = EnvironmentAuth.layer.pipe(
          Layer.provide(ManagedPolicy.layerTest()),
          Layer.provide(SqlitePersistence.layerMemory),
          Layer.provide(ServerSecretStore.layer),
          Layer.provideMerge(ServerEnvironment.layerIdentity),
          Layer.provide(layerServerConfig),
        );
        const context = yield* Layer.build(
          EmbedTicket.layer.pipe(
            Layer.provideMerge(layerScopedAuth),
            Layer.provideMerge(NablaRemoteAccess.layer),
            Layer.provide(
              Layer.succeed(
                NablaConfig.NablaConfig,
                NablaConfig.NablaConfig.of({
                  configured: false,
                  controlPlaneUrl: undefined,
                  connectionId: "chat-engine",
                  connectionKeyFile: undefined,
                  agentPollInterval: Duration.seconds(10),
                  embedSecretFile: secretPath,
                  frameAncestors: [],
                  engineInstance: undefined,
                  remote: access,
                }),
              ),
            ),
            Layer.provide(layerServerConfig),
          ),
        );
        const ticket = yield* Context.get(context, EmbedTicket.EmbedTicket).issue(
          Redacted.make(SECRET),
        );
        const credential = getPairingTokenFromUrl(new URL(ticket.path, WEB_ORIGIN))!;
        const remoteAccess = Context.get(context, NablaRemoteAccess.NablaRemoteAccess);
        return [
          yield* remoteAccess.take(credential),
          yield* remoteAccess.take(credential),
          yield* remoteAccess.take("synthetic-not-a-ticket"),
        ];
      });

      // Taken once: a second sign-in with the same ticket is refused.
      expect(yield* issueAndTake(remote)).toEqual([true, false, false]);
      expect(yield* issueAndTake(undefined)).toEqual([false, false, false]);
      // Single-origin mounted runtime also remembers one-time embed tickets.
      expect(yield* issueAndTake(undefined, "/api/runtime")).toEqual([true, false, false]);
    }).pipe(Effect.provide(layerPlatform)),
  );

  it.effect("is unavailable until the secret file is set, readable and not empty", () =>
    Effect.gen(function* () {
      const cases = [
        ["unset", "secret_file_unset"],
        ["missing", "secret_file_unreadable"],
        [" \n", "secret_file_empty"],
      ] as const;

      for (const [secretFile, reason] of cases) {
        const { embedTicket } = yield* makeEmbedTicket(secretFile);
        expect(yield* embedTicket.issue(Redacted.make(SECRET)).pipe(Effect.flip)).toMatchObject({
          _tag: "NablaEmbedUnavailableError",
          reason,
        });
        expect(
          yield* embedTicket.verifySecret(Redacted.make(SECRET)).pipe(Effect.flip),
        ).toMatchObject({ _tag: "NablaEmbedUnavailableError", reason });
      }
    }).pipe(Effect.provide(layerPlatform)),
  );
});

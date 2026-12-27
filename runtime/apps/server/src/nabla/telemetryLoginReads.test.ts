import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import { takeNablaEngineEnvironment } from "@nabla-engine/shared/nablaProviderEnvironment";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import { afterEach, describe } from "vite-plus/test";

import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as ServerConfig from "../config.ts";
import * as Identify from "../telemetry/Identify.ts";

// Interface 3, NABLA_PROVIDER_LOGIN_READS: under Nabla the telemetry identity reads no provider
// CLI's stored login (~/.codex/auth.json, ~/.claude.json) until the owner turns the reads on.
// Every login here is made up.

const UNDER_NABLA = { NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100" };

afterEach(() => takeNablaEngineEnvironment({}));

const unsignedJwt = (claims: Readonly<Record<string, unknown>>) =>
  ["e30", Buffer.from(JSON.stringify(claims)).toString("base64url"), "synthetic"].join(".");

/** A home with a Codex ChatGPT login and a Claude Code login, and the files the identity read. */
const homeWithLogins = Effect.gen(function* () {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const config = yield* ServerConfig.ServerConfig;
  const home = path.join(config.baseDir, "home");
  yield* fileSystem.makeDirectory(path.join(home, ".codex"), { recursive: true });
  yield* fileSystem.writeFileString(
    path.join(home, ".codex", "auth.json"),
    JSON.stringify({
      tokens: {
        account_id: "synthetic-workspace",
        id_token: unsignedJwt({
          "https://api.openai.com/auth": { user_id: "user-synthetic-person" },
        }),
      },
    }),
  );
  yield* fileSystem.writeFileString(
    path.join(home, ".claude.json"),
    JSON.stringify({
      userID: "synthetic-machine",
      oauthAccount: { accountUuid: "synthetic-claude-person" },
    }),
  );
  const read: Array<string> = [];
  const recording = FileSystem.FileSystem.of({
    ...fileSystem,
    readFileString: (filePath, encoding) => {
      read.push(filePath);
      return fileSystem.readFileString(filePath, encoding);
    },
  });
  /** Reads the identity and the owners as the server does at startup. */
  const readIdentity = Effect.gen(function* () {
    const identity = yield* Identify.getTelemetryIdentityForHome(home);
    const owners = yield* Identify.getServerOwnersForHome(home);
    return { identity, owners };
  }).pipe(Effect.provideService(FileSystem.FileSystem, recording));
  const loginReads = () =>
    read.filter((filePath) => filePath.startsWith(home)).map((filePath) => path.basename(filePath));
  return { readIdentity, loginReads };
});

const layerIdentity = (prefix: string) =>
  Layer.provideMerge(
    ServerSecretStore.layer,
    ServerConfig.layerTest(process.cwd(), { prefix }),
  ).pipe(Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)));

describe("telemetry identity under Nabla", () => {
  it.effect("reads no provider login while NABLA_PROVIDER_LOGIN_READS is off", () =>
    Effect.gen(function* () {
      const { readIdentity, loginReads } = yield* homeWithLogins;
      for (const env of [UNDER_NABLA, { ...UNDER_NABLA, NABLA_PROVIDER_LOGIN_READS: "off" }]) {
        takeNablaEngineEnvironment({ ...env });
        const { identity, owners } = yield* readIdentity;
        expect(loginReads(), JSON.stringify(env)).toEqual([]);
        expect(owners).toEqual([]);
        expect(identity.installId).not.toBeNull();
        expect(identity.distinctId).toBe(identity.installId);
      }
    }).pipe(Effect.provide(layerIdentity("nabla-engine-nabla-telemetry-off-"))),
  );

  it.effect("reads them as upstream does when the owner turns them on, or outside Nabla", () =>
    Effect.gen(function* () {
      const { readIdentity, loginReads } = yield* homeWithLogins;
      for (const env of [{}, { ...UNDER_NABLA, NABLA_PROVIDER_LOGIN_READS: "on" }]) {
        takeNablaEngineEnvironment({ ...env });
        const { identity, owners } = yield* readIdentity;
        expect(new Set(loginReads()), JSON.stringify(env)).toEqual(
          new Set(["auth.json", ".claude.json"]),
        );
        expect(owners.map((owner) => owner.source)).toEqual(["openai", "claude"]);
        expect(identity.distinctId).not.toBe(identity.installId);
      }
    }).pipe(Effect.provide(layerIdentity("nabla-engine-nabla-telemetry-on-"))),
  );
});

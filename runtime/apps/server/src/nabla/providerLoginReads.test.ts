import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { takeNablaEngineEnvironment } from "@nabla-engine/shared/nablaProviderEnvironment";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import { HttpClient, HttpClientResponse } from "effect/http";
import { afterEach, describe } from "vite-plus/test";

// The package reader is not exported; the server's usage test reaches packages the same way.
import { readOpenCodeGoUsageLimits } from "../../../../packages/provider-opencode/src/server/usageLimits.ts";
import { makeAntigravityUsageProbe } from "../provider/antigravityUsageLimits.ts";
import * as ClaudeResetCredits from "../provider/claudeResetCredits.ts";

// Interface 3, NABLA_PROVIDER_LOGIN_READS: under Nabla the usage probes that read a provider CLI's
// stored login send nothing until the owner turns them on. Every login here is made up.

const UNDER_NABLA = { NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100" };

afterEach(() => takeNablaEngineEnvironment({}));

/** A provider that answers 500 to everything, counting what reached it. */
const countingClient = () => {
  const urls: Array<string> = [];
  const client = HttpClient.make((request) =>
    Effect.sync(() => {
      urls.push(request.url);
      return HttpClientResponse.fromWeb(request, Response.json({}, { status: 500 }));
    }),
  );
  return { urls, client };
};

const logins = Effect.gen(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-nabla-login-reads-" });
  yield* fs.writeFileString(
    path.join(root, ".credentials.json"),
    JSON.stringify({ claudeAiOauth: { accessToken: "synthetic-claude-token" } }),
  );
  yield* fs.makeDirectory(path.join(root, "antigravity-acp"));
  yield* fs.writeFileString(
    path.join(root, "antigravity-acp", "acp_token.json"),
    JSON.stringify({
      client_id: "synthetic-client",
      client_secret: "synthetic-secret",
      refresh_token: "synthetic-refresh",
    }),
  );
  return root;
});

/** Runs every probe once and answers how many calls reached a provider. */
const probeAll = (root: string) =>
  Effect.gen(function* () {
    const { urls, client } = countingClient();
    const provided = <A, E, R>(effect: Effect.Effect<A, E, R>) =>
      effect.pipe(
        Effect.provideService(HttpClient.HttpClient, client),
        Effect.provideService(HostProcess.Platform, "linux"),
      );
    const claude = yield* provided(ClaudeResetCredits.readClaudeResetCredits(root, "2.1.0"));
    const opencode = yield* provided(
      readOpenCodeGoUsageLimits({
        enabled: true,
        serverUrl: "",
        environment: {
          XDG_DATA_HOME: root,
          OPENCODE_DB: ":memory:",
          OPENCODE_AUTH_CONTENT: JSON.stringify({
            "opencode-go": { type: "api", key: "synthetic-opencode-key" },
          }),
        },
      }),
    );
    const antigravity = yield* provided(
      makeAntigravityUsageProbe({ profileDirectory: root, authMethod: "oauth-personal" }).pipe(
        Effect.flatMap(({ probe }) => probe),
      ),
    ).pipe(Effect.orElseSucceed(() => undefined));
    return { urls, claude, opencode, antigravity };
  });

const services = Layer.mergeAll(NodeServices.layer, NodeCrypto.layer);

describe("usage probes that read a provider CLI's login", () => {
  it.effect("send nothing under Nabla while NABLA_PROVIDER_LOGIN_READS is off", () =>
    Effect.gen(function* () {
      const root = yield* logins;
      for (const env of [UNDER_NABLA, { ...UNDER_NABLA, NABLA_PROVIDER_LOGIN_READS: "off" }]) {
        takeNablaEngineEnvironment({ ...env });
        const { urls, claude, opencode, antigravity } = yield* probeAll(root);
        expect(urls).toEqual([]);
        expect(claude).toBeUndefined();
        expect(opencode.unavailable?.reason).toBe("unsupported");
        expect(antigravity?.unavailable?.reason).toBe("unsupported");
      }
    }).pipe(Effect.scoped, Effect.provide(services)),
  );

  it.effect("read them as upstream does when the owner turns them on, or outside Nabla", () =>
    Effect.gen(function* () {
      const root = yield* logins;
      for (const env of [{}, { ...UNDER_NABLA, NABLA_PROVIDER_LOGIN_READS: "on" }]) {
        takeNablaEngineEnvironment({ ...env });
        const { urls } = yield* probeAll(root);
        const hosts = new Set(urls.map((url) => new URL(url).host));
        expect([...hosts].toSorted(), JSON.stringify(env)).toEqual([
          "api.anthropic.com",
          "oauth2.googleapis.com",
          "opencode.ai",
        ]);
      }
    }).pipe(Effect.scoped, Effect.provide(services)),
  );
});

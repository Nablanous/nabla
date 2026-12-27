import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import { HttpClient, HttpClientResponse } from "effect/http";
import { describe } from "vite-plus/test";

import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";

// A fixture, not a real key.
const KEY = "connection-key-synthetic-7a2c";

const codex = {
  instanceId: "codex",
  driver: "codex",
  displayName: null,
  homePath: null,
  enabled: true,
  account: "default",
};
const work = {
  instanceId: "hub-claude_work",
  driver: "claudeAgent",
  displayName: "Claude Code (work)",
  homePath: "C:/Users/me/.claude-work",
  enabled: true,
  account: "second",
};
const kimi = {
  instanceId: "kimi_acp",
  driver: "acpRegistry",
  displayName: null,
  homePath: null,
  enabled: false,
  account: "added",
};

const deepseek = {
  instanceId: "hub-deepseek",
  driver: "acpRegistry",
  displayName: "DeepSeek",
  homePath: null,
  enabled: true,
  account: "harness",
  harness: "dsh",
  launch: { command: "C:/nabla/python.exe", args: ["-I", "C:/nabla/harness_launch.py", "dsh"] },
};

const makeControlPlane = Effect.fn(function* (replies: Array<unknown>) {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const directory = yield* fileSystem.makeTempDirectoryScoped({
    prefix: "nabla-engine-nabla-engines-",
  });
  const keyFile = path.join(directory, "engine.key");
  yield* fileSystem.writeFileString(keyFile, `${KEY}\n`);
  const sent: Array<{ method: string; url: URL; key: string | undefined }> = [];
  const httpClient = HttpClient.make((request, url) => {
    sent.push({ method: request.method, url, key: request.headers["x-nabla-connection-key"] });
    const reply = replies.shift();
    const response =
      reply instanceof Response
        ? reply
        : new Response(JSON.stringify(reply), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
    return Effect.succeed(HttpClientResponse.fromWeb(request, response));
  });
  const context = yield* Layer.build(
    NablaControlPlane.layer.pipe(
      Layer.provide(Layer.succeed(HttpClient.HttpClient, httpClient)),
      Layer.provide(
        Layer.succeed(
          NablaConfig.NablaConfig,
          NablaConfig.NablaConfig.of({
            configured: true,
            controlPlaneUrl: "http://127.0.0.1:8100",
            connectionId: "chat-engine",
            connectionKeyFile: keyFile,
            agentPollInterval: Duration.seconds(10),
            embedSecretFile: undefined,
            frameAncestors: [],
            engineInstance: undefined,
          }),
        ),
      ),
    ),
  );
  return { controlPlane: Context.get(context, NablaControlPlane.NablaControlPlane), sent };
});

describe("NablaControlPlane.listEngines", () => {
  it.effect("reads GET /engines with the connection key", () =>
    Effect.gen(function* () {
      const listed = { revision: "e1", engines: [codex, work, kimi], keepAwake: false };
      const { controlPlane, sent } = yield* makeControlPlane([listed]);

      expect(yield* controlPlane.listEngines()).toEqual(listed);
      expect(sent).toHaveLength(1);
      expect(sent[0]?.method).toBe("GET");
      expect(sent[0]?.url.pathname).toBe("/api/connections/chat-engine/engine/engines");
      expect(sent[0]?.key).toBe(KEY);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("keeps setup refusals on disabled rows and tolerates unknown metadata", () =>
    Effect.gen(function* () {
      const listed = {
        revision: "blocked",
        keepAwake: null,
        engines: [
          {
            ...codex,
            enabled: false,
            refusal: { code: "not_installed", message: "Install the CLI." },
          },
          { ...work, enabled: false, refusal: { code: "signed_out", message: "Sign in first." } },
          { ...kimi, refusal: "unrecognized" },
        ],
      };
      const { controlPlane } = yield* makeControlPlane([listed]);
      expect(yield* controlPlane.listEngines()).toEqual({
        ...listed,
        engines: [listed.engines[0], listed.engines[1], { ...kimi, refusal: null }],
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("leaves out a row it cannot read and a second account it cannot place", () =>
    Effect.gen(function* () {
      const { controlPlane } = yield* makeControlPlane([
        {
          revision: "e2",
          keepAwake: null,
          engines: [
            codex,
            { ...kimi, enabled: "yes" },
            { ...work, instanceId: "hub-claude_home", homePath: null },
            { ...work, instanceId: "hub-cursor_work", driver: "cursor" },
            work,
            // A harness without an id, or without a way to start it.
            { ...deepseek, instanceId: "hub-one", harness: null },
            { ...deepseek, instanceId: "hub-two", launch: undefined },
            { ...deepseek, instanceId: "hub-three", harness: "../dsh" },
            { ...deepseek, instanceId: "hub-four", launch: { command: "", args: [] } },
            deepseek,
          ],
        },
      ]);

      expect(yield* controlPlane.listEngines()).toEqual({
        revision: "e2",
        keepAwake: null,
        engines: [codex, work, deepseek],
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("rejects a list with a row that could switch the wrong instance", () =>
    Effect.gen(function* () {
      const lists = [
        // A Nabla agent's instance belongs to section 8, never to this list.
        [codex, { ...kimi, instanceId: "nabla-del" }],
        // A default row must name its driver's own default instance.
        [{ ...codex, instanceId: "claudeAgent" }],
        // A second account is always `hub-*`, and an added instance never is.
        [{ ...work, instanceId: "claude_work" }],
        [{ ...kimi, instanceId: "hub-kimi" }],
        // A harness is always `hub-*`, on the driver that starts it.
        [{ ...deepseek, instanceId: "deepseek" }],
        [{ ...deepseek, driver: "claudeAgent" }],
        // One instance listed twice would apply whichever row came last.
        [codex, { ...codex, enabled: false }],
        // Without the keys the engine cannot tell which instance a row means.
        [{ ...codex, account: undefined }],
      ];
      const { controlPlane } = yield* makeControlPlane([
        ...lists.map((engines) => ({ revision: "e3", engines, keepAwake: null })),
        new Response("not json", { status: 200 }),
      ]);

      for (let index = 0; index <= lists.length; index += 1) {
        expect(yield* controlPlane.listEngines().pipe(Effect.flip)).toMatchObject({
          _tag: "NablaControlPlaneDecodeError",
          operation: "listEngines",
        });
      }
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("turns a 404 from an older Nabla into an HttpError the registry can read", () =>
    Effect.gen(function* () {
      const { controlPlane } = yield* makeControlPlane([
        new Response(JSON.stringify({ detail: "Not Found" }), { status: 404 }),
      ]);

      expect(yield* controlPlane.listEngines().pipe(Effect.flip)).toMatchObject({
        _tag: "NablaControlPlaneHttpError",
        operation: "listEngines",
        status: 404,
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );
});

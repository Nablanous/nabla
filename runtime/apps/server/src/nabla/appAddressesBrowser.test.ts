// @effect-diagnostics nodeBuiltinImport:off - Real local servers and a real browser stand in for the app and its agents.
import * as NodeHttp from "node:http";
import type * as NodeNet from "node:net";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  EnvironmentId,
  type PreviewAutomationStatus,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import { takeNablaEngineEnvironment } from "@nabla-engine/shared/nablaProviderEnvironment";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Stream from "effect/Stream";
import { chromium } from "playwright-core";

import * as ServerConfig from "../config.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as Broker from "../mcp/PreviewAutomationBroker.ts";
import * as DesktopBrowserChannel from "../preview/DesktopBrowserChannel.ts";
import * as Manager from "../preview/Manager.ts";
import * as PreviewAgentActivity from "../preview/PreviewAgentActivity.ts";
import * as PreviewBrowser from "../preview/PreviewBrowser.ts";
import * as ServerBrowser from "../preview/ServerBrowser.ts";

// Ubuntu 23.10+ keeps an unprivileged Chromium from making its sandbox. This one opens only the two
// servers below.
process.env.NABLAENGINE_SERVER_BROWSER_SANDBOX = "0";

const environmentId = EnvironmentId.make("app-address-test-environment");
const threadId = ThreadId.make("app-address-test-thread");
const scope = {
  environmentId,
  thread: {
    threadId,
    providerSessionId: "agent-a",
    providerInstanceId: ProviderInstanceId.make("codex"),
  },
  client: undefined,
  requestNamespace: "app-address-test",
  capabilities: new Set(["preview"] as const),
  issuedAt: 1,
};

/** The pinned headless browser's file, which Playwright names only for a browser it started. */
const executable = Effect.promise(async () => {
  const server = await chromium.launchServer({ headless: true });
  const path = server.process().spawnfile;
  await server.close();
  return path;
});

const layer = ServerBrowser.layer.pipe(
  Layer.provideMerge(
    Layer.mergeAll(
      Broker.layer,
      Manager.layer,
      DesktopBrowserChannel.layer,
      PreviewAgentActivity.layer,
      Layer.succeed(ServerEnvironment.ServerEnvironment, {
        getEnvironmentId: Effect.succeed(environmentId),
        getDescriptor: Effect.die("unused descriptor"),
      }),
      Layer.succeed(PreviewBrowser.PreviewBrowser, {
        executable,
        installed: Effect.die("unused lookup"),
        installing: Effect.succeedNone,
      }),
    ),
  ),
  Layer.provideMerge(ServerConfig.layerTest(process.cwd(), { prefix: "nabla-app-address-" })),
  Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
);

const listen = (answer: NodeHttp.RequestListener) =>
  Effect.acquireRelease(
    Effect.promise(async () => {
      const server = NodeHttp.createServer(answer);
      await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
      return server;
    }),
    (server) =>
      Effect.sync(() => {
        server.close();
        server.closeAllConnections();
      }),
  ).pipe(Effect.map((server) => (server.address() as NodeNet.AddressInfo).port));

it.live("an agent's browser never opens the Nabla app that runs its thread", () =>
  Effect.gen(function* () {
    const reached: Array<string> = [];
    const app = yield* listen((request, response) => {
      reached.push(request.url ?? "");
      response.end("<title>app</title>");
    });
    const other = yield* listen((request, response) => {
      const to = new URL(request.url ?? "/", "http://other").searchParams.get("to");
      if (to) response.writeHead(302, { location: to }).end();
      else response.setHeader("content-type", "text/html").end("<title>other</title>");
    });
    yield* Effect.acquireRelease(
      Effect.sync(() =>
        takeNablaEngineEnvironment({ NABLA_CONTROL_PLANE_URL: `http://127.0.0.1:${app}` }),
      ),
      () => Effect.sync(() => takeNablaEngineEnvironment({})),
    );
    yield* Effect.gen(function* () {
      const broker = yield* Broker.PreviewAutomationBroker;
      const manager = yield* Manager.PreviewManager;
      yield* ServerBrowser.ServerBrowser;
      yield* Effect.yieldNow;
      const refused = "is Nabla's own app, which this browser does not open";

      const opening = yield* broker
        .invoke<PreviewAutomationStatus>({
          scope,
          operation: "open",
          input: { url: `localhost:${app}`, reuseExistingTab: false },
        })
        .pipe(Effect.flip);
      expect(opening.message).toContain(refused);
      expect((yield* manager.list({ threadId })).sessions).toEqual([]);

      const opened = yield* broker.invoke<PreviewAutomationStatus>({
        scope,
        operation: "open",
        input: { url: `http://127.0.0.1:${other}/`, reuseExistingTab: false },
      });
      expect(opened.title).toBe("other");
      const tabId = opened.tabId!;
      const navigate = (input: object) =>
        broker
          .invoke<PreviewAutomationStatus>({ scope, tabId, operation: "navigate", input })
          .pipe(Effect.flip);
      const status = broker.invoke<PreviewAutomationStatus>({
        scope,
        tabId,
        operation: "status",
        input: {},
      });
      const byPort = yield* navigate({ target: { kind: "environment-port", port: app } });
      expect(byPort.message).toContain(refused);
      expect((yield* status).title).toBe("other");

      // Another server can send the browser on; the browser itself refuses that request.
      const events = yield* manager.subscribeEvents;
      yield* navigate({
        url: `http://127.0.0.1:${other}/?to=${encodeURIComponent(`http://127.0.0.1:${app}/runs`)}`,
      });
      const failed = yield* Stream.fromSubscription(events).pipe(
        Stream.filter((event) => event.type === "failed" && event.tabId === tabId),
        Stream.runHead,
      );
      expect(Option.getOrThrow(failed)).toMatchObject({
        url: `http://127.0.0.1:${app}/runs`,
        description: "ERR_BLOCKED_BY_CLIENT",
      });
      expect(reached).toEqual([]);
    }).pipe(Effect.provide(layer));
  }).pipe(Effect.scoped),
);

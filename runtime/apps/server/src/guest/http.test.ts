// @effect-diagnostics-next-line nodeBuiltinImport:off -- Drives the real Node HTTP response writer.
import * as NodeHttp from "node:http";
import * as NodeNet from "node:net";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeHttpPlatform from "@effect/platform-node/NodeHttpPlatform";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as NodeServices from "@effect/platform-node/NodeServices";
import {
  CommandId,
  EventId,
  GUEST_MESSAGE_MAX_LENGTH,
  GuestShareId,
  guestSessionCookieName,
  MessageId,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import { assert, it } from "@effect/vitest";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import { HttpRouter, HttpServerRequest } from "effect/http";

import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import { CloudManagedEndpointRuntime } from "../cloud/ManagedEndpointRuntime.ts";
import * as ServerConfig from "../config.ts";
import { CodexProviderCapabilitiesV2 } from "../orchestration-v2/Adapters/CodexAdapterV2.ts";
import * as CommandOutputHub from "../orchestration-v2/CommandOutputHub.ts";
import * as EffectOutbox from "../orchestration-v2/EffectOutbox.ts";
import * as EventSink from "../orchestration-v2/EventSink.ts";
import * as Orchestrator from "../orchestration-v2/Orchestrator.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ProviderAdapterRegistry from "../orchestration-v2/ProviderAdapterRegistry.ts";
import * as ResourceCleanupService from "../orchestration-v2/ResourceCleanupService.ts";
import * as ProviderReplayHarness from "../orchestration-v2/testkit/ProviderReplayHarness.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as DocumentText from "../provider/DocumentText.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as AnalyticsService from "../telemetry/AnalyticsService.ts";
import * as GuestShareServiceModule from "./GuestShareService.ts";
import { GuestShareService } from "./GuestShareService.ts";
import { layer as guestHttpLayer, readSubmission } from "./http.ts";

it.effect("keeps a JSON file a guest attaches as a file, not a form field", () =>
  Effect.gen(function* () {
    const form = new FormData();
    form.append("shareId", "share-1");
    form.append("text", "");
    form.append("file", new File(['{"a":1}'], "data.json", { type: "application/json" }));
    const request = HttpServerRequest.fromWeb(
      new Request("http://localhost/api/guest/messages?share=share-1", {
        method: "POST",
        body: form,
      }),
    );
    const submission = yield* readSubmission.pipe(
      Effect.provideService(HttpServerRequest.HttpServerRequest, request),
    );
    assert.deepEqual(
      submission?.uploads.map((upload) => [upload.name, upload.contentType]),
      [["data.json", "application/json"]],
    );
  }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
);

it.effect("keeps a multi-line form message within the length limit as the guest typed it", () =>
  Effect.gen(function* () {
    // At the limit with LF, over it once each line break is counted as CRLF.
    const lines = Array.from({ length: 50 }, () => "x".repeat(79));
    const text = lines.join("\n").padEnd(GUEST_MESSAGE_MAX_LENGTH, "x");
    const form = new FormData();
    form.append("shareId", "share-1");
    form.append("text", text);
    const request = HttpServerRequest.fromWeb(
      new Request("http://localhost/api/guest/messages?share=share-1", {
        method: "POST",
        body: form,
      }),
    );
    const submission = yield* readSubmission.pipe(
      Effect.provideService(HttpServerRequest.HttpServerRequest, request),
    );
    assert.strictEqual(submission?.fields.text, text);
  }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
);

const redeemCookiePath = (input: {
  readonly runtimeBasePath?: string;
  readonly headers?: Record<string, string>;
  readonly peerAddress?: string;
}) =>
  Effect.gen(function* () {
    const handler = yield* HttpRouter.toHttpEffect(guestHttpLayer);
    const base = HttpServerRequest.fromWeb(
      new Request("http://127.0.0.1:43773/api/guest/redeem", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...input.headers,
        },
        body: JSON.stringify({ credential: "share-1.sig", name: "Sam" }),
      }),
    );
    const request =
      input.peerAddress === undefined
        ? base
        : (Object.create(base, {
            peerAddress: { value: Option.some(input.peerAddress), enumerable: true },
          }) as HttpServerRequest.HttpServerRequest);
    const response = yield* handler.pipe(
      Effect.provideService(HttpServerRequest.HttpServerRequest, request),
    );
    return response.cookies.cookies[guestSessionCookieName("share-1")]?.options?.path;
  }).pipe(
    Effect.scoped,
    Effect.provide(
      Layer.mergeAll(
        Layer.mock(GuestShareService)({
          redeem: () =>
            Effect.succeed({ token: "guest-session-token", shareId: GuestShareId.make("share-1") }),
        }),
        input.runtimeBasePath === undefined
          ? ServerConfig.layerTest(process.cwd(), { prefix: "nabla-guest-http-" })
          : Layer.effect(
              ServerConfig.ServerConfig,
              Effect.map(ServerConfig.ServerConfig, (config) => ({
                ...config,
                runtimeBasePath: input.runtimeBasePath,
              })),
            ).pipe(
              Layer.provide(ServerConfig.layerTest(process.cwd(), { prefix: "nabla-guest-http-" })),
            ),
      ).pipe(Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeHttpPlatform.layer))),
    ),
  );

it.effect("scopes guest session cookies to configured or trusted mounted prefixes", () =>
  Effect.gen(function* () {
    assert.strictEqual(yield* redeemCookiePath({}), "/api/guest");
    assert.strictEqual(
      yield* redeemCookiePath({ runtimeBasePath: "/api/runtime" }),
      "/api/runtime/api/guest",
    );
    assert.strictEqual(
      yield* redeemCookiePath({
        headers: { "x-nabla-runtime-base-url": "https://host.example/api/runtime" },
        peerAddress: "127.0.0.1",
      }),
      "/api/runtime/api/guest",
    );
    // Untrusted non-loopback peers cannot spoof the cookie path.
    assert.strictEqual(
      yield* redeemCookiePath({
        headers: { "x-forwarded-prefix": "/evil" },
        peerAddress: "192.168.1.50",
      }),
      "/api/guest",
    );
  }),
);

const instanceId = ProviderInstanceId.make("codex");

const guestRuntimeLayer = (name: string) => {
  const adapter = {
    instanceId,
    driver: ProviderDriverKind.make("codex"),
    getCapabilities: () => Effect.succeed(CodexProviderCapabilitiesV2),
    planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" as const }),
    openSession: () => Effect.die("No provider process needed for guest HTTP tests"),
  } as ProviderAdapter.ProviderAdapterV2["Service"];
  const layerDatabase = SqlitePersistence.layerMemory;
  const layerOrchestration = Layer.mergeAll(
    layerDatabase,
    ProjectionStore.layer.pipe(Layer.provide(layerDatabase)),
    EffectOutbox.layer.pipe(Layer.provide(layerDatabase)),
    ProviderReplayHarness.layerWithRegistry(
      { name },
      ProviderAdapterRegistry.layerFromAdapters([adapter]),
      { databaseLayer: layerDatabase, runEffectWorker: false },
    ),
  );
  const layerCleanup = Layer.succeed(ResourceCleanupService.ResourceCleanupService, {
    cleanupScheduledTasks: () => Effect.void,
    cleanupTerminals: () => Effect.void,
    cleanupPreviews: () => Effect.void,
    cleanupDevices: () => Effect.void,
    cleanupAttachments: () => Effect.void,
  });
  const layerConnect = Layer.mock(CloudManagedEndpointRuntime)({
    inspectConnector: Effect.succeed({
      pid: 1,
      readyConnections: 1,
      hostname: "env.nabla-engine.test",
      origin: null,
      protocol: "http2",
    }),
  });
  const layerProviders = Layer.mock(ProviderRegistry.ProviderRegistry)({
    getProviders: Effect.succeed([]),
  });
  const layerAnalytics = Layer.succeed(
    AnalyticsService.AnalyticsService,
    AnalyticsService.AnalyticsService.of({
      record: () => Effect.void,
      flush: Effect.void,
      recordOwners: () => Effect.void,
    }),
  );
  return GuestShareServiceModule.layer.pipe(
    Layer.provideMerge(
      CommandOutputHub.layer.pipe(
        Layer.provideMerge(layerOrchestration.pipe(Layer.provide(layerCleanup))),
      ),
    ),
    Layer.provide(layerProviders),
    Layer.provideMerge(ServerSettings.layerTest({ guestSharingEnabled: true })),
    Layer.provide(layerConnect),
    Layer.provide(layerAnalytics),
    Layer.provide(ServerSecretStore.layer),
    Layer.provide(DocumentText.layer),
    Layer.provideMerge(ServerConfig.layerTest(process.cwd(), { prefix: `nabla-${name}-` })),
    Layer.provideMerge(
      Layer.mergeAll(NodeServices.layer, NodeCrypto.layer, NodeHttpPlatform.layer),
    ),
  );
};

it.live(
  "destroys a guest SSE response waiting on a backpressured Node socket when Guest links are disabled",
  () =>
    Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const guestShares = yield* GuestShareService;
      const settings = yield* ServerSettings.ServerSettingsService;
      const threadId = ThreadId.make("thread:guest-http-node-drain");
      yield* orchestrator.dispatch({
        type: "thread.create",
        commandId: CommandId.make("create:guest-http-node-drain"),
        threadId,
        projectId: ProjectId.make("project:guest-http-node-drain"),
        title: "Node drain thread",
        modelSelection: { instanceId, model: "gpt-5.1-codex" },
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: null,
        createdBy: "user",
        creationSource: "web",
      });
      const { url } = yield* guestShares.create({ threadId });
      const credential = url.slice(url.indexOf("#") + 1);
      const { token: session, shareId } = yield* guestShares.redeem({ credential, name: "Sam" });

      // A one-byte high-water mark makes every response write report backpressure, and holding
      // the socket's writes from the parked frame on stands in for a guest that stopped reading.
      const server = NodeHttp.createServer(
        { highWaterMark: 1 },
        yield* NodeHttpServer.makeHandler(yield* HttpRouter.toHttpEffect(guestHttpLayer), {
          scope: yield* Effect.scope,
        }),
      );
      let holding = false;
      const held: Array<() => void> = [];
      const sockets: Array<NodeNet.Socket> = [];
      const parked = yield* Deferred.make<void>();
      const socketClosed = yield* Deferred.make<void>();
      server.on("connection", (socket: NodeNet.Socket) => {
        sockets.push(socket);
        socket.once("close", () => Deferred.doneUnsafe(socketClosed, Exit.void));
        const gate = (data: string, send: () => void) => {
          if (!holding && !data.includes("Parked in the socket secret")) return send();
          holding = true;
          held.push(send);
          Deferred.doneUnsafe(parked, Exit.void);
        };
        const write = socket._write;
        socket._write = (chunk, encoding, callback) =>
          gate(String(chunk), () => write.call(socket, chunk, encoding, callback));
        const writev = socket._writev!;
        socket._writev = (chunks, callback) =>
          gate(chunks.map(({ chunk }) => String(chunk)).join(""), () =>
            writev.call(socket, chunks, callback),
          );
      });
      yield* Effect.acquireRelease(
        Effect.callback<void>((resume) => {
          server.listen(0, "127.0.0.1", () => resume(Effect.void));
        }),
        () =>
          Effect.callback<void>((resume) => {
            server.closeAllConnections();
            server.close(() => resume(Effect.void));
          }),
      );
      const { port } = server.address() as NodeNet.AddressInfo;

      const sawSnapshot = yield* Deferred.make<void>();
      const guest = yield* Effect.callback<string>((resume) => {
        const request = NodeHttp.get(
          {
            host: "127.0.0.1",
            port,
            path: `/api/guest/stream?share=${shareId}`,
            headers: { cookie: `${guestSessionCookieName(shareId)}=${session}` },
            agent: false,
          },
          (response) => {
            let text = "";
            response.setEncoding("utf8");
            response.on("data", (chunk: string) => {
              text += chunk;
              if (text.includes('"kind":"snapshot"')) Deferred.doneUnsafe(sawSnapshot, Exit.void);
            });
            response.on("error", () => undefined);
            response.on("close", () => resume(Effect.succeed(text)));
          },
        );
        request.on("error", (cause) => resume(Effect.die(cause)));
        return Effect.sync(() => request.destroy());
      }).pipe(Effect.forkChild);
      yield* Deferred.await(sawSnapshot);

      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("parked-in-socket"),
        threadId,
        messageId: MessageId.make("message:parked-in-socket"),
        text: "Parked in the socket secret",
        attachments: [],
        dispatchMode: { type: "defer_start" },
        createdBy: "user",
        creationSource: "web",
      });
      yield* Deferred.await(parked);
      assert.isTrue(sockets[0]!.writableNeedDrain);

      yield* settings.updateSettings({ guestSharingEnabled: false });
      yield* Deferred.await(socketClosed);
      holding = false;
      for (const send of held.splice(0)) send();

      const received = yield* Fiber.join(guest);
      assert.include(received, '"kind":"snapshot"');
      assert.notInclude(received, "Parked in the socket secret");
    }).pipe(Effect.scoped, Effect.provide(guestRuntimeLayer("guest-http-node-drain"))),
);

it.effect(
  "closes an open guest SSE response immediately when Guest links are disabled and rejects reconnects",
  () =>
    Effect.gen(function* () {
      const handler = yield* HttpRouter.toHttpEffect(guestHttpLayer);
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const guestShares = yield* GuestShareService;
      const settings = yield* ServerSettings.ServerSettingsService;
      const threadId = ThreadId.make("thread:guest-http-sse");
      yield* orchestrator.dispatch({
        type: "thread.create",
        commandId: CommandId.make("create:guest-http-sse"),
        threadId,
        projectId: ProjectId.make("project:guest-http-sse"),
        title: "Live SSE thread",
        modelSelection: { instanceId, model: "gpt-5.1-codex" },
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: null,
        createdBy: "user",
        creationSource: "web",
      });
      const { url } = yield* guestShares.create({ threadId });
      const credential = url.slice(url.indexOf("#") + 1);
      const { token: session, shareId } = yield* guestShares.redeem({ credential, name: "Sam" });

      const streamRequest = () =>
        HttpServerRequest.fromWeb(
          new Request(`http://127.0.0.1:43773/api/guest/stream?share=${shareId}`, {
            method: "GET",
            headers: { cookie: `${guestSessionCookieName(shareId)}=${session}` },
          }),
        );

      const response = yield* handler.pipe(
        Effect.provideService(HttpServerRequest.HttpServerRequest, streamRequest()),
      );
      assert.strictEqual(response.status, 200);
      assert.strictEqual(response.body._tag, "Stream");
      if (response.body._tag !== "Stream") return assert.fail("Expected SSE stream body.");

      const decoder = new TextDecoder();
      const sawSnapshot = yield* Deferred.make<void>();
      const sseBody = yield* response.body.stream.pipe(
        Stream.orDie,
        Stream.map((chunk) => decoder.decode(chunk, { stream: true })),
        Stream.tap((text) =>
          text.includes('"kind":"snapshot"')
            ? Deferred.succeed(sawSnapshot, undefined)
            : Effect.void,
        ),
        Stream.runCollect,
        Effect.forkChild,
      );
      yield* Deferred.await(sawSnapshot);

      // Disable Guest links, then dispatch an event immediately without advancing TestClock.
      yield* settings.updateSettings({ guestSharingEnabled: false });
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("sse-post-disable"),
        threadId,
        messageId: MessageId.make("message:sse-post-disable"),
        text: "Post-disable SSE secret",
        attachments: [],
        dispatchMode: { type: "defer_start" },
        createdBy: "user",
        creationSource: "web",
      });

      const chunks = Array.from(yield* Fiber.join(sseBody)).join("");
      assert.include(chunks, '"kind":"snapshot"');
      assert.notInclude(chunks, "Post-disable SSE secret");

      // Reconnecting after Guest links are disabled is immediately refused with 403.
      const reconnect = yield* handler.pipe(
        Effect.provideService(HttpServerRequest.HttpServerRequest, streamRequest()),
      );
      assert.strictEqual(reconnect.status, 403);
    }).pipe(Effect.scoped, Effect.provide(guestRuntimeLayer("guest-http-sse"))),
);

it.effect(
  "closes an open guest command-output SSE response immediately when Guest links are disabled and rejects reconnects",
  () =>
    Effect.gen(function* () {
      const handler = yield* HttpRouter.toHttpEffect(guestHttpLayer);
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const eventSink = yield* EventSink.EventSinkV2;
      const commandOutputs = yield* CommandOutputHub.CommandOutputHub;
      const guestShares = yield* GuestShareService;
      const settings = yield* ServerSettings.ServerSettingsService;
      const threadId = ThreadId.make("thread:guest-http-cmd-sse");
      yield* orchestrator.dispatch({
        type: "thread.create",
        commandId: CommandId.make("create:guest-http-cmd-sse"),
        threadId,
        projectId: ProjectId.make("project:guest-http-cmd-sse"),
        title: "Live command SSE thread",
        modelSelection: { instanceId, model: "gpt-5.1-codex" },
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: null,
        createdBy: "user",
        creationSource: "web",
      });
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("cmd-sse-message"),
        threadId,
        messageId: MessageId.make("message:cmd-sse"),
        text: "Run logs",
        attachments: [],
        dispatchMode: { type: "defer_start" },
        createdBy: "user",
        creationSource: "web",
      });
      const runId = (yield* orchestrator.getThreadRecords(threadId, ["runs"])).runs[0]!.id;
      const now = yield* DateTime.now;
      const commandId = TurnItemId.make("item:cmd-sse");
      yield* eventSink.write({
        events: [
          {
            id: EventId.make("event:cmd-sse"),
            type: "turn-item.updated",
            threadId,
            driver: ProviderDriverKind.make("codex"),
            providerInstanceId: instanceId,
            occurredAt: now,
            payload: {
              id: commandId,
              threadId,
              runId,
              nodeId: null,
              providerThreadId: null,
              providerTurnId: null,
              nativeItemRef: null,
              parentItemId: null,
              ordinal: 1,
              title: null,
              startedAt: now,
              completedAt: null,
              updatedAt: now,
              type: "command_execution",
              status: "running",
              input: "tail -f app.log",
              output: "initial line\n",
            },
          },
        ],
      });

      const { url } = yield* guestShares.create({ threadId });
      const credential = url.slice(url.indexOf("#") + 1);
      const { token: session, shareId } = yield* guestShares.redeem({ credential, name: "Sam" });

      const commandStreamRequest = () =>
        HttpServerRequest.fromWeb(
          new Request(
            `http://127.0.0.1:43773/api/guest/command-output?share=${shareId}&item=${commandId}`,
            {
              method: "GET",
              headers: { cookie: `${guestSessionCookieName(shareId)}=${session}` },
            },
          ),
        );

      const response = yield* handler.pipe(
        Effect.provideService(HttpServerRequest.HttpServerRequest, commandStreamRequest()),
      );
      assert.strictEqual(response.status, 200);
      assert.strictEqual(response.body._tag, "Stream");
      if (response.body._tag !== "Stream") return assert.fail("Expected SSE stream body.");

      const decoder = new TextDecoder();
      const sawInitial = yield* Deferred.make<void>();
      const sseBody = yield* response.body.stream.pipe(
        Stream.orDie,
        Stream.map((chunk) => decoder.decode(chunk, { stream: true })),
        Stream.tap((text) =>
          text.includes("initial line") ? Deferred.succeed(sawInitial, undefined) : Effect.void,
        ),
        Stream.runCollect,
        Effect.forkChild,
      );
      yield* Deferred.await(sawInitial);

      // Clear the hub's 100ms throttle cooldown before disabling, then advance past it after
      // disabling so the test proves suppression is not merely due to hub throttling.
      yield* TestClock.adjust("100 millis");
      yield* settings.updateSettings({ guestSharingEnabled: false });
      yield* commandOutputs.append({
        threadId,
        itemId: commandId,
        chunk: "post-disable command secret\n",
      });
      yield* TestClock.adjust("200 millis");

      const chunks = Array.from(yield* Fiber.join(sseBody)).join("");
      assert.include(chunks, "initial line");
      assert.notInclude(chunks, "post-disable command secret");

      const reconnect = yield* handler.pipe(
        Effect.provideService(HttpServerRequest.HttpServerRequest, commandStreamRequest()),
      );
      assert.strictEqual(reconnect.status, 403);
    }).pipe(Effect.scoped, Effect.provide(guestRuntimeLayer("guest-http-command-sse"))),
);

it.effect(
  "discards buffered SSE thread events parked in the HTTP response stream when Guest links are disabled under backpressure",
  () =>
    Effect.gen(function* () {
      const handler = yield* HttpRouter.toHttpEffect(guestHttpLayer);
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const guestShares = yield* GuestShareService;
      const settings = yield* ServerSettings.ServerSettingsService;
      const threadId = ThreadId.make("thread:guest-http-sse-bp");
      yield* orchestrator.dispatch({
        type: "thread.create",
        commandId: CommandId.make("create:guest-http-sse-bp"),
        threadId,
        projectId: ProjectId.make("project:guest-http-sse-bp"),
        title: "Backpressured SSE thread",
        modelSelection: { instanceId, model: "gpt-5.1-codex" },
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: null,
        createdBy: "user",
        creationSource: "web",
      });
      const { url } = yield* guestShares.create({ threadId });
      const credential = url.slice(url.indexOf("#") + 1);
      const { token: session, shareId } = yield* guestShares.redeem({ credential, name: "Sam" });

      const request = HttpServerRequest.fromWeb(
        new Request(`http://127.0.0.1:43773/api/guest/stream?share=${shareId}`, {
          method: "GET",
          headers: { cookie: `${guestSessionCookieName(shareId)}=${session}` },
        }),
      );
      const response = yield* handler.pipe(
        Effect.provideService(HttpServerRequest.HttpServerRequest, request),
      );
      assert.strictEqual(response.status, 200);
      if (response.body._tag !== "Stream") return assert.fail("Expected SSE stream body.");

      const decoder = new TextDecoder();
      const sawSnapshot = yield* Deferred.make<void>();
      const releaseBackpressure = yield* Deferred.make<void>();
      const writtenChunks: Array<string> = [];
      let pausedOnce = false;
      const writerFiber = yield* response.body.stream.pipe(
        Stream.orDie,
        Stream.runForEach((chunk) =>
          Effect.gen(function* () {
            const text = decoder.decode(chunk, { stream: true });
            writtenChunks.push(text);
            if (!pausedOnce && text.includes('"kind":"snapshot"')) {
              pausedOnce = true;
              yield* Deferred.succeed(sawSnapshot, undefined);
              // Simulate a slow HTTP socket waiting for `drain` before pulling the next chunk.
              yield* Deferred.await(releaseBackpressure);
            }
          }),
        ),
        Effect.forkChild,
      );
      yield* Deferred.await(sawSnapshot);

      // While the writer is backpressured and Guest links are still enabled, dispatch an event so
      // it passes auth, encodes into SSE text, and parks in the heartbeat merge queue.
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("buffered-before-disable"),
        threadId,
        messageId: MessageId.make("message:buffered-before-disable"),
        text: "Buffered before disable secret",
        attachments: [],
        dispatchMode: { type: "defer_start" },
        createdBy: "user",
        creationSource: "web",
      });
      yield* TestClock.adjust("100 millis");
      yield* Effect.yieldNow;

      // Disable Guest links before the socket drains, then release backpressure.
      yield* settings.updateSettings({ guestSharingEnabled: false });
      yield* Deferred.succeed(releaseBackpressure, undefined);
      yield* Fiber.join(writerFiber);

      const written = writtenChunks.join("");
      assert.include(written, '"kind":"snapshot"');
      assert.notInclude(written, "Buffered before disable secret");
    }).pipe(Effect.scoped, Effect.provide(guestRuntimeLayer("guest-http-sse-backpressure"))),
);

it.effect(
  "discards buffered SSE command-output frames parked in the HTTP response stream when Guest links are disabled under backpressure",
  () =>
    Effect.gen(function* () {
      const handler = yield* HttpRouter.toHttpEffect(guestHttpLayer);
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const eventSink = yield* EventSink.EventSinkV2;
      const commandOutputs = yield* CommandOutputHub.CommandOutputHub;
      const guestShares = yield* GuestShareService;
      const settings = yield* ServerSettings.ServerSettingsService;
      const threadId = ThreadId.make("thread:guest-http-cmd-bp");
      yield* orchestrator.dispatch({
        type: "thread.create",
        commandId: CommandId.make("create:guest-http-cmd-bp"),
        threadId,
        projectId: ProjectId.make("project:guest-http-cmd-bp"),
        title: "Backpressured command SSE thread",
        modelSelection: { instanceId, model: "gpt-5.1-codex" },
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: null,
        createdBy: "user",
        creationSource: "web",
      });
      yield* orchestrator.dispatch({
        type: "message.dispatch",
        commandId: CommandId.make("cmd-bp-message"),
        threadId,
        messageId: MessageId.make("message:cmd-bp"),
        text: "Run logs",
        attachments: [],
        dispatchMode: { type: "defer_start" },
        createdBy: "user",
        creationSource: "web",
      });
      const runId = (yield* orchestrator.getThreadRecords(threadId, ["runs"])).runs[0]!.id;
      const now = yield* DateTime.now;
      const commandId = TurnItemId.make("item:cmd-bp");
      yield* eventSink.write({
        events: [
          {
            id: EventId.make("event:cmd-bp"),
            type: "turn-item.updated",
            threadId,
            driver: ProviderDriverKind.make("codex"),
            providerInstanceId: instanceId,
            occurredAt: now,
            payload: {
              id: commandId,
              threadId,
              runId,
              nodeId: null,
              providerThreadId: null,
              providerTurnId: null,
              nativeItemRef: null,
              parentItemId: null,
              ordinal: 1,
              title: null,
              startedAt: now,
              completedAt: null,
              updatedAt: now,
              type: "command_execution",
              status: "running",
              input: "tail -f app.log",
              output: "initial line\n",
            },
          },
        ],
      });

      const { url } = yield* guestShares.create({ threadId });
      const credential = url.slice(url.indexOf("#") + 1);
      const { token: session, shareId } = yield* guestShares.redeem({ credential, name: "Sam" });

      const request = HttpServerRequest.fromWeb(
        new Request(
          `http://127.0.0.1:43773/api/guest/command-output?share=${shareId}&item=${commandId}`,
          {
            method: "GET",
            headers: { cookie: `${guestSessionCookieName(shareId)}=${session}` },
          },
        ),
      );
      const response = yield* handler.pipe(
        Effect.provideService(HttpServerRequest.HttpServerRequest, request),
      );
      assert.strictEqual(response.status, 200);
      if (response.body._tag !== "Stream") return assert.fail("Expected SSE stream body.");

      const decoder = new TextDecoder();
      const sawInitial = yield* Deferred.make<void>();
      const releaseBackpressure = yield* Deferred.make<void>();
      const writtenChunks: Array<string> = [];
      let pausedOnce = false;
      const writerFiber = yield* response.body.stream.pipe(
        Stream.orDie,
        Stream.runForEach((chunk) =>
          Effect.gen(function* () {
            const text = decoder.decode(chunk, { stream: true });
            writtenChunks.push(text);
            if (!pausedOnce && text.includes("initial line")) {
              pausedOnce = true;
              yield* Deferred.succeed(sawInitial, undefined);
              yield* Deferred.await(releaseBackpressure);
            }
          }),
        ),
        Effect.forkChild,
      );
      yield* Deferred.await(sawInitial);

      // While backpressured and still enabled, clear the hub throttle and emit a frame so it is
      // encoded and parked inside `eventStreamResponse`'s heartbeat merge queue.
      yield* TestClock.adjust("100 millis");
      yield* commandOutputs.append({
        threadId,
        itemId: commandId,
        chunk: "buffered command secret\n",
      });
      yield* TestClock.adjust("100 millis");
      yield* Effect.yieldNow;

      // Disable Guest links before the socket drains, then release backpressure.
      yield* settings.updateSettings({ guestSharingEnabled: false });
      yield* Deferred.succeed(releaseBackpressure, undefined);
      yield* Fiber.join(writerFiber);

      const written = writtenChunks.join("");
      assert.include(written, "initial line");
      assert.notInclude(written, "buffered command secret");
    }).pipe(Effect.scoped, Effect.provide(guestRuntimeLayer("guest-http-cmd-backpressure"))),
);

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import * as Layer from "effect/Layer";
import { expect, it } from "@effect/vitest";
import { EnvironmentId, EventId, ProviderInstanceId, ThreadId } from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import { HttpServer } from "effect/http";
import * as NetAddress from "effect/net/NetAddress";
import * as TestClock from "effect/testing/TestClock";

import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as EventSink from "../orchestration-v2/EventSink.ts";
import * as EventStore from "../orchestration-v2/EventStore.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as Sqlite from "../persistence/Sqlite.ts";
import * as McpSessionRegistry from "./McpSessionRegistry.ts";
import { liveThreadShell } from "./McpToolAccess.testkit.ts";

const environmentId = EnvironmentId.make("environment-1");
const makeFakeHttpServer = (hostname: string, port = 43123) =>
  HttpServer.HttpServer.of({
    address: NetAddress.inetAddressFromIpStringUnsafe(hostname, port),
    serve: (() => Effect.void) as HttpServer.HttpServer["Service"]["serve"],
  });
const fakeHttpServer = makeFakeHttpServer("127.0.0.1");
const fakeEnvironment = ServerEnvironment.ServerEnvironment.of({
  getEnvironmentId: Effect.succeed(environmentId),
  getDescriptor: Effect.die("unused"),
});

// Without `now`, the registry reads the Effect Clock (TestClock in these tests).
const makeRegistry = (now: (() => number) | undefined, httpServer = fakeHttpServer) =>
  McpSessionRegistry.__testing
    .make({
      ...(now ? { now } : {}),
      livenessWindowMs: 100,
    })
    .pipe(
      Effect.provideService(HttpServer.HttpServer, httpServer),
      Effect.provideService(ServerEnvironment.ServerEnvironment, fakeEnvironment),
      Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
    );

it.effect("stores only a token hash, resolves the bearer token, and revokes by thread", () =>
  Effect.gen(function* () {
    let timestamp = 1_000;
    const registry = yield* makeRegistry(() => timestamp);
    const threadId = ThreadId.make("thread-1");
    const issued = yield* registry.issue({
      threadId,
      providerInstanceId: ProviderInstanceId.make("codex"),
      capabilities: new Set(["preview"]),
    });
    expect(issued.config.endpoint).toBe("http://127.0.0.1:43123/mcp");
    const token = issued.config.authorizationHeader.replace(/^Bearer\s+/, "");
    expect(token.length).toBeGreaterThan(20);

    const resolved = yield* registry.resolve(token);
    expect(resolved?.thread.threadId).toBe(threadId);
    expect(resolved?.capabilities).toEqual(
      new Set(["preview", "orchestration", "worktree", "pull-requests"]),
    );

    yield* registry.revokeThread(threadId);
    expect(yield* registry.resolve(token)).toBeUndefined();

    timestamp += 2_000;
  }),
);

it.effect("always grants pull-requests and gates browser and device access independently", () =>
  Effect.gen(function* () {
    const registry = yield* makeRegistry(() => 1_000);
    const withPreview = yield* registry.issue({
      threadId: ThreadId.make("thread-preview"),
      providerInstanceId: ProviderInstanceId.make("codex"),
      capabilities: new Set(["preview"]),
    });
    const withoutPreview = yield* registry.issue({
      threadId: ThreadId.make("thread-no-preview"),
      providerInstanceId: ProviderInstanceId.make("codex"),
      capabilities: new Set(),
    });
    const withDevice = yield* registry.issue({
      threadId: ThreadId.make("thread-device"),
      providerInstanceId: ProviderInstanceId.make("codex"),
      capabilities: new Set(["device"]),
    });
    const capabilitiesOf = (issued: typeof withPreview) =>
      registry
        .resolve(issued.config.authorizationHeader.replace(/^Bearer\s+/, ""))
        .pipe(Effect.map((scope) => [...(scope?.capabilities ?? [])].sort()));

    expect(yield* capabilitiesOf(withPreview)).toEqual([
      "orchestration",
      "preview",
      "pull-requests",
      "worktree",
    ]);
    expect(yield* capabilitiesOf(withoutPreview)).toEqual([
      "orchestration",
      "pull-requests",
      "worktree",
    ]);
    expect(yield* capabilitiesOf(withDevice)).toEqual([
      "device",
      "orchestration",
      "pull-requests",
      "worktree",
    ]);
  }),
);

it.effect("issues only the capabilities named when the grant is exact (Nabla task threads)", () =>
  Effect.gen(function* () {
    const registry = yield* makeRegistry(() => 1_000);
    const issued = yield* registry.issue({
      threadId: ThreadId.make("thread-nabla-task"),
      providerInstanceId: ProviderInstanceId.make("claudeAgent"),
      capabilities: new Set(["nabla"]),
      exactCapabilities: true,
    });
    const scope = yield* registry.resolve(
      issued.config.authorizationHeader.replace(/^Bearer\s+/, ""),
    );
    expect([...(scope?.capabilities ?? [])]).toEqual(["nabla"]);
    expect(issued.config.capabilities).toEqual(new Set(["nabla"]));
    expect(issued.config.browserToolsAvailable).toBe(false);
  }),
);

// regression: #3114 use bound host for MCP endpoint
it.effect("builds MCP endpoints from the bound server host", () =>
  Effect.gen(function* () {
    const cases = [
      ["100.64.0.40", "http://100.64.0.40:43123/mcp"],
      ["0.0.0.0", "http://127.0.0.1:43123/mcp"],
      ["::", "http://127.0.0.1:43123/mcp"],
      ["::1", "http://[::1]:43123/mcp"],
      ["127.0.0.1", "http://127.0.0.1:43123/mcp"],
    ] as const;

    for (const [hostname, expectedEndpoint] of cases) {
      const registry = yield* makeRegistry(() => 1_000, makeFakeHttpServer(hostname));
      const issued = yield* registry.issue({
        threadId: ThreadId.make(`thread-${hostname}`),
        providerInstanceId: ProviderInstanceId.make("codex"),
        capabilities: new Set(["preview"]),
      });
      expect(issued.config.endpoint).toBe(expectedEndpoint);
    }
  }),
);

it.effect("expires credentials once their session stops showing signs of life", () =>
  Effect.gen(function* () {
    let timestamp = 1_000;
    const registry = yield* makeRegistry(() => timestamp);
    const issued = yield* registry.issue({
      threadId: ThreadId.make("thread-2"),
      providerInstanceId: ProviderInstanceId.make("claude"),
      capabilities: new Set(["preview"]),
    });
    const token = issued.config.authorizationHeader.replace(/^Bearer\s+/, "");
    timestamp += 101;
    expect(yield* registry.resolve(token)).toBeUndefined();
    // Once a request found it expired, clocks moving back don't bring it back; a provider turn does.
    timestamp = 1_000;
    expect(yield* registry.resolve(token)).toBeUndefined();
    yield* registry.touch(ThreadId.make("thread-2"));
    expect((yield* registry.resolve(token))?.thread.threadId).toBe("thread-2");
  }),
);

it.effect("a backward wall clock step neither extends nor revives credentials", () =>
  Effect.gen(function* () {
    const registry = yield* makeRegistry(undefined);
    const issueToken = (threadId: string) =>
      registry
        .issue({
          threadId: ThreadId.make(threadId),
          providerInstanceId: ProviderInstanceId.make("codex"),
          capabilities: new Set(["preview"]),
        })
        .pipe(Effect.map((issued) => issued.config.authorizationHeader.replace(/^Bearer\s+/, "")));

    yield* TestClock.setTime(10_000);
    const extended = yield* issueToken("thread-extended");
    // setTime backwards moves wall time only; adjust moves both clocks.
    yield* TestClock.setTime(1_000);
    yield* TestClock.adjust(101);
    expect(yield* registry.resolve(extended)).toBeUndefined();

    const revived = yield* issueToken("thread-revived");
    yield* TestClock.adjust(101);
    expect(yield* registry.resolve(revived)).toBeUndefined();
    const active = yield* issueToken("thread-active");
    yield* TestClock.setTime(0);
    expect(yield* registry.resolve(revived)).toBeUndefined();
    expect((yield* registry.resolve(active))?.thread.threadId).toBe("thread-active");
  }),
);

it.effect("does not keep credentials of other threads alive", () =>
  Effect.gen(function* () {
    let timestamp = 1_000;
    const registry = yield* makeRegistry(() => timestamp);
    const issued = yield* registry.issue({
      threadId: ThreadId.make("thread-4"),
      providerInstanceId: ProviderInstanceId.make("codex"),
      capabilities: new Set(["preview"]),
    });
    const token = issued.config.authorizationHeader.replace(/^Bearer\s+/, "");

    timestamp += 99;
    yield* registry.touch(ThreadId.make("thread-unrelated"));
    timestamp += 2;

    expect(yield* registry.resolve(token)).toBeUndefined();
  }),
);

it.effect.each(["read", "touch"] as const)(
  "forgets an idle listing on %s even before the next MCP request",
  (first) =>
    Effect.gen(function* () {
      let now = 0;
      const registry = yield* makeRegistry(() => now);
      const threadId = ThreadId.make("idle-list");
      const { config } = yield* registry.issue({
        threadId,
        providerInstanceId: ProviderInstanceId.make("antigravity"),
      });
      const token = config.authorizationHeader.slice("Bearer ".length);
      const scope = (yield* registry.resolve(token))!;
      const list = () => scope.recordListedTools!(scope.thread, [{ name: "task_status" }]);
      list();
      now = 100;
      yield* registry.touch(threadId);
      expect(config.listedTools!()).toEqual(new Set(["task_status"]));
      now = 201;
      if (first === "read") expect(config.listedTools!()).toBeUndefined();
      yield* registry.touch(threadId);
      expect(config.listedTools!()).toBeUndefined();
      list();
      expect(config.listedTools!()).toBeUndefined();
      const fresh = (yield* registry.resolve(token))!;
      fresh.recordListedTools!(fresh.thread, [{ name: "task_status" }]);
      expect(config.listedTools!()).toEqual(new Set(["task_status"]));
    }),
);

it.effect.each(["thread.runtime-mode-updated", "thread.interaction-mode-updated"] as const)(
  "forgets the action listing as soon as %s commits, even with memory already read-only",
  (type) =>
    Effect.gen(function* () {
      const registry = yield* makeRegistry(() => 0);
      const threadId = ThreadId.make("mode-list");
      const thread = { ...liveThreadShell(threadId), lastVisitedAt: null };
      const { config } = yield* registry.issue({
        threadId,
        providerInstanceId: thread.providerInstanceId,
        nablaMemoryReadOnly: true,
      });
      const token = config.authorizationHeader.slice("Bearer ".length);
      const scope = (yield* registry.resolve(token))!;
      const list = () => scope.recordListedTools!(scope.thread, [{ name: "engine_workflow" }]);
      const services = yield* Layer.build(
        EventSink.layer.pipe(
          Layer.provide(Layer.merge(EventStore.layer, ProjectionStore.layer)),
          Layer.provide(Sqlite.layerMemory),
          Layer.provide(Layer.succeed(McpSessionRegistry.McpSessionRegistry, registry)),
        ),
      );
      const sink = Context.get(services, EventSink.EventSinkV2);
      const event = { threadId, occurredAt: thread.createdAt };
      yield* sink.write({
        events: [
          { ...event, id: EventId.make("created"), type: "thread.created", payload: thread },
        ],
      });
      list();
      expect(config.listedTools!()).toEqual(new Set(["engine_workflow"]));
      const payload =
        type === "thread.runtime-mode-updated"
          ? { ...thread, runtimeMode: "approval-required" as const }
          : { ...thread, interactionMode: "plan" as const };
      const update = (id: string) =>
        sink.write({
          events: [{ ...event, id: EventId.make(id), type, payload }],
        });
      yield* update("changed");
      expect(config.listedTools!()).toBeUndefined();
      list();
      expect(config.listedTools!()).toBeUndefined();
      const fresh = (yield* registry.resolve(token))!;
      fresh.recordListedTools!(fresh.thread, [{ name: "task_status" }]);
      expect(config.listedTools!()).toEqual(new Set(["task_status"]));
      yield* update("same-policy");
      yield* config.syncToolListing!(payload);
      expect(config.listedTools!()).toEqual(new Set(["task_status"]));
      yield* config.syncToolListing!(payload, true);
      expect(config.listedTools!()).toBeUndefined();
      fresh.recordListedTools!(fresh.thread, [{ name: "engine_workflow" }]);
      expect(config.listedTools!()).toBeUndefined();
      const started = (yield* registry.resolve(token))!;
      started.recordListedTools!(started.thread, [{ name: "task_status" }]);
      expect(config.listedTools!()).toEqual(new Set(["task_status"]));
    }),
);

it.effect("only a trusted touch restores an expired token with its original scope", () =>
  Effect.gen(function* () {
    let timestamp = 1_000;
    const registry = yield* makeRegistry(() => timestamp);
    const threadId = ThreadId.make("thread-idle");
    const issued = yield* registry.issue({
      threadId,
      providerInstanceId: ProviderInstanceId.make("claude"),
      capabilities: new Set(["preview"]),
    });
    const token = issued.config.authorizationHeader.replace(/^Bearer\s+/, "");
    const scope = yield* registry.resolve(token);
    expect(scope).toBeDefined();
    scope?.recordListedTools?.(scope.thread, [{ name: "task_status" }]);
    expect(issued.config.listedTools?.()).toEqual(new Set(["task_status"]));

    timestamp += 101;
    expect(yield* registry.resolve(token)).toBeUndefined();
    const otherThreadId = ThreadId.make("thread-active");
    const other = yield* registry.issue({
      threadId: otherThreadId,
      providerInstanceId: ProviderInstanceId.make("codex"),
      capabilities: new Set(["device"]),
    });
    yield* registry.touch(otherThreadId);
    expect(
      (yield* registry.resolve(other.config.authorizationHeader.replace(/^Bearer\s+/, "")))?.thread
        .threadId,
    ).toBe(otherThreadId);
    expect(yield* registry.resolve("unknown-token")).toBeUndefined();
    expect(yield* registry.resolve(token)).toBeUndefined();

    expect(issued.config.listedTools?.()).toBeUndefined();
    yield* registry.touch(threadId);
    expect(yield* registry.resolve(token)).toEqual(scope);
    expect(issued.config.listedTools?.()).toBeUndefined();
    timestamp += 101;
    expect(yield* registry.resolve(token)).toBeUndefined();
  }),
);

it.effect.each(["provider-session", "thread", "all"] as const)(
  "never restores an expired token after %s revocation",
  (revocation) =>
    Effect.gen(function* () {
      let timestamp = 1_000;
      const registry = yield* makeRegistry(() => timestamp);
      const threadId = ThreadId.make("thread-revoked");
      const issued = yield* registry.issue({
        threadId,
        providerInstanceId: ProviderInstanceId.make("codex"),
        capabilities: new Set(["preview"]),
      });
      const token = issued.config.authorizationHeader.replace(/^Bearer\s+/, "");

      const scope = yield* registry.resolve(token);
      const publish = () =>
        scope?.recordListedTools?.(scope.thread, [{ name: "nabla_memory_write" }]);
      publish();
      expect(issued.config.listedTools?.()).toEqual(new Set(["nabla_memory_write"]));
      yield* registry.setNablaMemoryReadOnly!(threadId, true);
      publish();
      expect(issued.config.listedTools?.()).toBeUndefined();
      const latest = yield* registry.resolve(token);
      const relist = () =>
        latest?.recordListedTools?.(latest.thread, [{ name: "nabla_memory_read" }]);
      relist();
      expect(issued.config.listedTools?.()).toEqual(new Set(["nabla_memory_read"]));
      timestamp += 101;
      yield* {
        "provider-session": registry.revokeProviderSession(issued.config.providerSessionId),
        thread: registry.revokeThread(threadId),
        all: registry.revokeAll,
      }[revocation];
      relist();
      expect(issued.config.listedTools?.()).toBeUndefined();
      yield* registry.touch(threadId);
      expect(yield* registry.resolve(token)).toBeUndefined();
    }),
);

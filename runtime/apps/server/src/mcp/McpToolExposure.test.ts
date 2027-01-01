import { NodeHttpServer } from "@effect/platform-node";
import { expect, it } from "@effect/vitest";
import {
  EnvironmentId,
  OrchestratorMcpFailure,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import {
  MCP_TOOL_EXPOSURE_HEADER,
  type McpToolExposureMode,
} from "@nabla-engine/provider-core/server/mcpSession";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";
import { McpSchema, Tool, Toolkit } from "effect/ai";
import { HttpBody, HttpClient, HttpRouter } from "effect/http";
import * as TestClock from "effect/testing/TestClock";

import * as ServerSettings from "../serverSettings.ts";
import * as McpHttpServer from "./McpHttpServer.ts";
import * as McpInvocationContext from "./McpInvocationContext.ts";
import * as McpSessionRegistry from "./McpSessionRegistry.ts";
import * as McpToolAccess from "./McpToolAccess.ts";
import * as McpToolAccessTestkit from "./McpToolAccess.testkit.ts";
import * as McpToolExposure from "./McpToolExposure.ts";

it("replaces the last listing, keeping only the 256 most recently listed sessions", () => {
  const listings = McpToolExposure.makeSessionListings();
  const read = { name: "nabla_memory_read" };
  for (let index = 0; index < 256; index++) listings.replace(String(index), [read]);
  listings.replace("0", []);
  listings.replace("256", [read]);
  expect(listings.read("0")).toEqual(new Set());
  expect(listings.read("1")).toBeUndefined();
  expect(listings.read("256")).toEqual(new Set([read.name]));
});

const searchable = [
  { name: "preview_open", description: "Opens a browser page." },
  { name: "preview_resize", description: "Resizes the browser." },
  { name: "schedule_task", description: "Schedules a task." },
  { name: "delegate_task", description: "Delegates a task." },
];

const makeExposure = Effect.gen(function* () {
  const announced = yield* Queue.unbounded<void>();
  const exposure = McpToolExposure.make(
    () => searchable,
    () => Effect.asVoid(Queue.offer(announced, undefined)),
  );
  const awaitedSearch = (query: string) =>
    exposure
      .search("opencode", query, undefined, true)
      .pipe(Effect.map((tools) => tools.map((tool) => tool.name)));
  return { announced, awaitedSearch, exposure };
});

it.effect("answers an awaited search once its session has listed everything new", () =>
  Effect.gen(function* () {
    const { announced, awaitedSearch, exposure } = yield* makeExposure;
    const search = yield* Effect.forkChild(awaitedSearch("browser"));
    yield* Queue.take(announced);

    // Neither another session's list nor half of its own lets the answer go.
    exposure.isListed("copilot", "preview_open");
    expect(exposure.isListed("opencode", "preview_open")).toBe(true);
    yield* TestClock.adjust("1 second");
    expect(search.pollUnsafe()).toBeUndefined();

    expect(exposure.isListed("opencode", "preview_resize")).toBe(true);
    yield* TestClock.adjust("100 millis");
    expect(yield* Fiber.join(search)).toEqual(["preview_open", "preview_resize"]);
  }),
);

it.effect("answers an awaited search after two seconds when its session never lists again", () =>
  Effect.gen(function* () {
    const { announced, awaitedSearch } = yield* makeExposure;
    const search = yield* Effect.forkChild(awaitedSearch("schedule"));
    yield* Queue.take(announced);
    yield* TestClock.adjust("2 seconds");
    expect(yield* Fiber.join(search)).toEqual(["schedule_task"]);
    // It waited once for this tool.
    expect(yield* awaitedSearch("schedule")).toEqual(["schedule_task"]);
  }),
);

it.effect("answers at once when nothing is new or the client did not ask to wait", () =>
  Effect.gen(function* () {
    const { awaitedSearch, exposure } = yield* makeExposure;
    expect(yield* awaitedSearch("delegates")).toEqual(["delegate_task"]);
    expect(yield* awaitedSearch("nothing like it")).toEqual([]);
    expect((yield* exposure.search("copilot", "schedule")).map((tool) => tool.name)).toEqual([
      "schedule_task",
    ]);
  }),
);

it.effect("gives an awaiting client what it may use before its search answers", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const scope: McpInvocationContext.McpThreadInvocationScope = {
        environmentId: EnvironmentId.make("env-exposure"),
        requestNamespace: "opencode",
        thread: {
          threadId: ThreadId.make("thread-opencode"),
          providerSessionId: "opencode",
          providerInstanceId: ProviderInstanceId.make("opencode"),
        },
        client: undefined,
        // The person keeps the browser off for agents.
        capabilities: new Set(["orchestration"]),
        issuedAt: 1,
      };
      const tool = (name: string, description: string) =>
        Tool.make(name, {
          description,
          success: Schema.Struct({}),
          failure: OrchestratorMcpFailure,
          failureMode: "return",
        });
      const OptionalToolkit = Toolkit.make(
        tool("delegate_task", "Delegates a task."),
        tool("html_preview", "Shows a page without a browser."),
        tool("browser_use", "Works in the browser.").annotate(
          McpSchema.EnabledWhen,
          McpInvocationContext.hiddenWithoutBrowser,
        ),
      );
      const reads = McpToolAccess.reads(() => Effect.succeed({}));
      const server = McpHttpServer.layerMcpTransport(
        Layer.mergeAll(
          McpHttpServer.toolkitRegistration(
            OptionalToolkit,
            McpToolAccess.toLayer(OptionalToolkit, {
              delegate_task: reads,
              html_preview: reads,
              browser_use: reads,
            }),
          ),
          McpHttpServer.layerToolSearch,
        ),
      ).pipe(
        Layer.provide(ServerSettings.layerTest()),
        Layer.provide(McpToolAccessTestkit.liveThreadsLayer),
        Layer.provide(
          Layer.mock(McpSessionRegistry.McpSessionRegistry)({
            resolve: () => Effect.succeed(scope),
          }),
        ),
      );
      yield* HttpRouter.serve(server, { disableListenLog: true, disableLogger: true }).pipe(
        Layer.build,
      );
      const httpClient = yield* HttpClient.HttpClient;
      const post = (method: string, params: object, session: Record<string, string> = {}) =>
        httpClient.post("/mcp", {
          headers: {
            accept: "application/json, text/event-stream",
            authorization: "Bearer opencode",
            [MCP_TOOL_EXPOSURE_HEADER]: "deferred-awaited" satisfies McpToolExposureMode,
            ...session,
          },
          body: HttpBody.text(
            JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
            "application/json",
          ),
        });
      const initialized = yield* post("initialize", {
        protocolVersion: "2025-06-18",
        capabilities: {},
        clientInfo: { name: "opencode", version: "1.0.0" },
      });
      const session = {
        "mcp-session-id": initialized.headers["mcp-session-id"]!,
        "mcp-protocol-version": "2025-06-18",
      };
      const listed = post("tools/list", {}, session).pipe(
        Effect.flatMap((response) => response.json),
        Effect.map((body) =>
          (body as { result: { tools: ReadonlyArray<{ name: string }> } }).result.tools
            .map((entry) => entry.name)
            .sort(),
        ),
      );
      expect(yield* listed).toEqual(["delegate_task", "tool_search"]);

      const messages = yield* Queue.unbounded<{
        readonly method?: string;
        readonly result?: { readonly structuredContent: unknown };
      }>();
      const answer = yield* post(
        "tools/call",
        { name: "tool_search", arguments: { query: "browser" } },
        session,
      );
      yield* answer.stream.pipe(
        Stream.decodeText(),
        Stream.splitLines,
        Stream.filter((line) => line.startsWith("data: ")),
        Stream.runForEach((line) => Queue.offer(messages, JSON.parse(line.slice("data: ".length)))),
        Effect.forkScoped,
      );
      expect((yield* Queue.take(messages)).method).toBe("notifications/tools/list_changed");
      expect(yield* listed).toEqual(["delegate_task", "html_preview", "tool_search"]);
      expect(yield* Queue.size(messages)).toBe(0);
      yield* TestClock.adjust("100 millis");
      expect((yield* Queue.take(messages)).result?.structuredContent).toEqual({
        tools: [{ name: "html_preview", description: "Shows a page without a browser." }],
      });
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

import * as Orchestrator from "../orchestration-v2/Orchestrator.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ThreadManagementService from "../orchestration-v2/ThreadManagementService.ts";
import { expect, it } from "@effect/vitest";
import { NodeHttpServer } from "@effect/platform-node";
import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import {
  DeviceId,
  DeviceOperationError,
  EnvironmentId,
  NABLA_CAPABILITY_ACTIONS,
  NABLA_STUDIO_SAVE_TOOLS,
  OrchestratorMcpEnvironmentTarget,
  OrchestratorMcpFailure,
  PreviewTabId,
  ProviderInstanceId,
  ProviderInteractionMode,
  RuntimeMode,
  ThreadId,
} from "@nabla-engine/contracts";
import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import * as Context from "effect/Context";
import { LEGACY_ENGINE_TOOL_PREFIX } from "@nabla-engine/shared/engineMcpToolPresentation";
import { nablaCapabilityActions } from "@nabla-engine/shared/nablaCapabilityActions";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Logger from "effect/Logger";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";
import * as Tracer from "effect/Tracer";
import { McpSchema, McpServer, Tool, Toolkit } from "effect/ai";
import { HttpBody, HttpClient, HttpClientRequest, HttpRouter, HttpServer } from "effect/http";
import * as NetAddress from "effect/net/NetAddress";

import * as ProjectService from "../project/ProjectService.ts";
import * as ManagedProjectFolders from "../project/ManagedProjectFolders.ts";
import * as ThreadLaunchService from "../orchestration-v2/ThreadLaunchService.ts";
import * as AssetSigner from "../assets/AssetSigner.ts";
import * as DocumentText from "../provider/DocumentText.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as GitVcsDriver from "../vcs/GitVcsDriver.ts";
import * as EnvironmentAuth from "../auth/EnvironmentAuth.ts";
import * as McpOAuth from "../auth/McpOAuth.ts";
import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as Sqlite from "../persistence/Sqlite.ts";
import * as ManagedPolicy from "../policy/ManagedPolicy.ts";
import * as PreviewManager from "../preview/Manager.ts";

import * as DeviceService from "../device/DeviceService.ts";
import * as PullRequestReviewGuideService from "../pullRequest/PullRequestReviewGuideService.ts";
import * as PullRequestService from "../pullRequest/PullRequestService.ts";
import * as ServerConfig from "../config.ts";
import * as ServerHttp from "../http.ts";
import * as NablaAgentDirectory from "../nabla/NablaAgentDirectory.ts";
import { antigravityRunsUnasked } from "../nabla/antigravityApproval.ts";
import { NablaAgentOverlayResolver } from "../nabla/NablaAgentOverlayResolver.ts";
import { ProcessRunner } from "../processRunner.ts";
import * as NablaConfig from "../nabla/NablaConfig.ts";
import * as NablaControlPlane from "../nabla/NablaControlPlane.ts";
import * as NablaOrgDirectory from "../nabla/NablaOrgDirectory.ts";
import * as NablaReports from "../nabla/reports/NablaReports.ts";
import * as NablaToolFiles from "../nabla/NablaToolFiles.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as NablaRemoteAccess from "../nabla/NablaRemoteAccess.ts";
import { base64UrlEncode } from "../auth/utils.ts";
import * as Clock from "effect/Clock";
import { advertisedJsonSchema } from "./advertisedJsonSchema.ts";
import * as McpHttpServer from "./McpHttpServer.ts";
import * as McpToolAccess from "./McpToolAccess.ts";
import * as McpToolAccessTestkit from "./McpToolAccess.testkit.ts";
import * as McpInvocationContext from "./McpInvocationContext.ts";
import * as McpSessionRegistry from "./McpSessionRegistry.ts";
import * as OrchestratorMcpService from "./OrchestratorMcpService.ts";
import * as PreviewAutomationBroker from "./PreviewAutomationBroker.ts";
import { OrchestratorToolkit } from "./toolkits/orchestrator/tools.ts";
import { ActionToolkit } from "./toolkits/actions/tools.ts";
import * as ActionHandlers from "./toolkits/actions/handlers.ts";
import { ActionStore } from "./toolkits/actions/store.ts";
import * as NablaHandlers from "./toolkits/nabla/handlers.ts";
import { projectStartLayer } from "./toolkits/nabla/orgProjectStart.testkit.ts";
import { NablaToolkit } from "./toolkits/nabla/tools.ts";
import { PreviewToolkit } from "./toolkits/preview/tools.ts";
import { PreviewControlsToolkit } from "./toolkits/previewControls/tools.ts";
import { ProjectToolkit } from "./toolkits/project/tools.ts";
import { ThreadToolkit } from "./toolkits/thread/tools.ts";

const environmentId = EnvironmentId.make("environment-mcp-test");
const threadId = ThreadId.make("thread-mcp-test");
const alternateTabId = PreviewTabId.make("tab-mcp-alternate");
const decodeJsonText = Schema.decodeUnknownSync(Schema.fromJsonString(Schema.Unknown));
const invocation = {
  environmentId,
  requestNamespace: "provider-session-mcp-test",
  thread: {
    threadId,
    providerSessionId: "provider-session-mcp-test",
    providerInstanceId: ProviderInstanceId.make("codex"),
  },
  client: undefined,
  capabilities: new Set(["preview"] as const),
  issuedAt: 1,
};
const client = McpSchema.McpServerClient.of({
  clientId: 1,
  clientCapabilities: {},
  clientInfo: { name: "mcp-test", version: "1.0.0" },
  protocolVersion: "2025-06-18",
  initializePayload: {
    protocolVersion: "2025-06-18",
    capabilities: {},
    clientInfo: { name: "mcp-test", version: "1.0.0" },
  },
  getClient: Effect.die("unused"),
});
const layerTest = McpHttpServer.layerPreviewToolkit.pipe(
  Layer.provideMerge(McpHttpServer.layerInProcessMcpServer),
  Layer.provideMerge(McpToolAccessTestkit.liveThreadsLayer),
  Layer.provideMerge(PreviewAutomationBroker.layer),
  Layer.provide(Layer.mock(ProjectService.ProjectService)({})),
  Layer.provideMerge(
    ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-mcp-http-server-test-" }),
  ),
  Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
);
const layerPullRequestsTest = McpHttpServer.layerPullRequestsToolkit.pipe(
  Layer.provideMerge(McpHttpServer.layerInProcessMcpServer),
  Layer.provideMerge(McpToolAccessTestkit.liveThreadsLayer),
  Layer.provide(
    Layer.mergeAll(
      Layer.mock(ProjectService.ProjectService)({}),
      Layer.mock(PullRequestReviewGuideService.PullRequestReviewGuideService)({}),
      Layer.mock(PullRequestService.PullRequestService)({}),
      Layer.mock(Orchestrator.OrchestratorV2)({}),
      Layer.mock(ProjectionStore.ProjectionStoreV2)({}),
      NodeServices.layer,
      NodeCrypto.layer,
    ),
  ),
);

const snapshotResult = {
  url: "http://example.test/",
  title: "Example",
  loading: false,
  visibleText: "Example",
  interactiveElements: [],
  accessibilityTree: {},
  consoleEntries: [],
  networkEntries: [],
  actionTimeline: [],
  screenshot: {
    mimeType: "image/png",
    data: Buffer.from("png").toString("base64"),
    width: 10,
    height: 5,
  },
};

const serveSnapshots = (clientId: string, result: unknown) =>
  Effect.gen(function* () {
    const broker = yield* PreviewAutomationBroker.PreviewAutomationBroker;
    const connected = yield* Deferred.make<void>();
    const inputs: Array<unknown> = [];
    const events = yield* broker.connect({ clientId, environmentId });
    yield* Stream.runForEach(events, (event) => {
      if (event.type === "connected") return Deferred.succeed(connected, undefined);
      inputs.push(event.request.input);
      return broker.respond({
        clientId,
        connectionId: event.connectionId,
        requestId: event.request.requestId,
        ok: true,
        result,
      });
    }).pipe(Effect.forkScoped);
    yield* Deferred.await(connected);
    return inputs;
  });

/** Records every span and the order spans start and end in, by span ID. */
const recordSpans = () => {
  const spans: Array<Tracer.NativeSpan> = [];
  const order: Array<string> = [];
  const tracer = Tracer.make({
    span: (options) => {
      const span = new Tracer.NativeSpan(options);
      spans.push(span);
      order.push(`start ${span.spanId}`);
      const end = span.end.bind(span);
      span.end = (endTime, exit) => {
        end(endTime, exit);
        order.push(`end ${span.spanId}`);
      };
      return span;
    },
  });
  return { tracer, spans, order };
};

const callTool = (name: string, args: Record<string, unknown>) =>
  Effect.gen(function* () {
    const server = yield* McpServer.McpServer;
    return yield* server
      .callTool({ name, arguments: args })
      .pipe(
        Effect.provideService(McpInvocationContext.McpInvocationContext, invocation),
        Effect.provideService(McpSchema.McpServerClient, client),
      );
  });

const callSnapshot = (args: Record<string, unknown>) => callTool("preview_snapshot", args);

it.effect.each([
  { input: {}, open: false, message: "No device is open in this thread. Call device_open first." },
  {
    input: { deviceId: "missing" },
    open: false,
    message: "Device missing is not open in this thread. Call device_open first.",
  },
  {
    input: {},
    open: true,
    message:
      "Device screenshot failed: Could not communicate with device support. Try refreshing devices.",
  },
  {
    input: {},
    open: true,
    rejected: true,
    message:
      "Device screenshot failed: The device hub could not complete the request. Call device_list to check the device state, and device_open if it needs to be reopened.",
  },
])(
  "preserves actionable screenshot failure text: $message",
  ({ input, open, message, ...options }) =>
    Effect.gen(function* () {
      const server = yield* McpServer.McpServer;
      const traced = recordSpans();
      const result = yield* server.callTool({ name: "device_screenshot", arguments: input }).pipe(
        Effect.provideService(McpInvocationContext.McpInvocationContext, {
          ...invocation,
          capabilities: new Set(["device"] as const),
        }),
        Effect.provideService(McpSchema.McpServerClient, client),
        Effect.withTracer(traced.tracer),
      );
      expect(result.isError).toBe(true);
      expect(result.content).toEqual([{ type: "text", text: message }]);
      expect(result.structuredContent).toMatchObject({
        error: { message, operation: "screenshot" },
      });
      expect(JSON.stringify(result)).not.toContain("private hub output");
      // The tool's span names it, never its arguments.
      expect(
        traced.spans
          .filter((span) => span.name.startsWith("mcp.tool."))
          .map((span) => Object.fromEntries(span.attributes)),
      ).toEqual([
        { "rpc.system": "mcp", "rpc.method": "tools/call", "mcp.tool.name": "device_screenshot" },
      ]);
    }).pipe(
      Effect.provide(
        McpHttpServer.layerDeviceToolkit.pipe(
          Layer.provideMerge(McpHttpServer.layerInProcessMcpServer),
          Layer.provide(McpToolAccessTestkit.liveThreadsLayer),
          Layer.provide(
            Layer.mock(DeviceService.DeviceService)({
              locateSession: () => Effect.succeedNone,
              sessionsForThread: () =>
                Effect.succeed(
                  open
                    ? [
                        {
                          threadId,
                          hostId: "local",
                          deviceId: DeviceId.make("phone"),
                          platform: "ios",
                          openedAt: "2026-10-23T00:00:00Z",
                        },
                      ]
                    : [],
                ),
              screenshot: () =>
                Effect.fail(
                  new DeviceOperationError({
                    operation: "screenshot",
                    reason:
                      "rejected" in options && options.rejected ? "hub_rejected" : "request_failed",
                    cause: new Error("private hub output"),
                  }),
                ),
            }),
          ),
          Layer.provide(Layer.mock(ProjectService.ProjectService)({})),
          Layer.provide(
            ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-device-mcp-test-" }),
          ),
          Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
        ),
      ),
    ),
);

it.effect("rejects a metadata-only response when the screenshot is saved", () =>
  Effect.scoped(
    Effect.gen(function* () {
      yield* serveSnapshots("mcp-missing-pixels", {
        ...snapshotResult,
        screenshot: { width: 10, height: 5 },
      });
      const result = yield* callSnapshot({ save: true });
      expect(result.isError).toBe(true);
      expect(result.content).toEqual([
        { type: "text", text: expect.stringContaining("did not contain requested PNG pixels") },
      ]);
    }),
  ).pipe(Effect.provide(layerTest)),
);

const layerRecordingTools = (calls: Array<unknown>) => {
  const RecordingToolkit = Toolkit.make(
    OrchestratorToolkit.tools.delegate_task,
    OrchestratorToolkit.tools.engine_thread_list,
    OrchestratorToolkit.tools.engine_thread_read,
    OrchestratorToolkit.tools.engine_thread_wait,
    ProjectToolkit.tools.engine_project_list,
    ProjectToolkit.tools.engine_project_update,
    ThreadToolkit.tools.engine_queue,
    PreviewControlsToolkit.tools.engine_preview_list,
    ProjectToolkit.tools.engine_thread_launch,
  );
  const record = McpToolAccess.reads((params: unknown) =>
    Effect.sync(() => calls.push(params)).pipe(
      Effect.andThen(
        Effect.fail(new OrchestratorMcpFailure({ code: "thread_not_found", message: "Recorded." })),
      ),
    ),
  );
  return McpHttpServer.toolkitRegistration(
    RecordingToolkit,
    McpToolAccess.toLayer(RecordingToolkit, {
      delegate_task: record,
      engine_thread_list: record,
      engine_thread_read: record,
      engine_thread_wait: record,
      engine_project_list: record,
      engine_project_update: record,
      engine_queue: record,
      engine_preview_list: record,
      engine_thread_launch: record,
    }),
  ).pipe(
    Layer.provideMerge(McpHttpServer.layerInProcessMcpServer),
    Layer.provide(
      Layer.mergeAll(
        McpToolAccessTestkit.liveThreadsLayer,
        Layer.mock(OrchestratorMcpService.OrchestratorMcpService)({}),
        Layer.mock(ProjectService.ProjectService)({}),
        Layer.mock(PreviewManager.PreviewManager)({}),
        Layer.mock(PreviewAutomationBroker.PreviewAutomationBroker)({}),
        Layer.mock(ThreadLaunchService.ThreadLaunchService)({}),
        Layer.mock(ManagedProjectFolders.ManagedProjectFolders)({
          namedProjectsRoot: process.cwd(),
        }),
        Layer.mock(GitVcsDriver.GitVcsDriver)({}),
        Layer.mock(ServerSettings.ServerSettingsService)({}),
        Layer.mock(DocumentText.DocumentText)({}),
        Layer.mock(ProviderRegistry.ProviderRegistry)({}),
        ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-mcp-http-server-test-" }),
        NodeCrypto.layer,
      ),
    ),
    Layer.provideMerge(NodeServices.layer),
  );
};

it.effect.each([{}, { includeImage: false }])(
  "returns bounded structural preview snapshot failures %#",
  (input) =>
    Effect.scoped(
      Effect.gen(function* () {
        const server = yield* McpServer.McpServer;
        const broker = yield* PreviewAutomationBroker.PreviewAutomationBroker;
        const events = yield* broker.connect({
          clientId: "mcp-failure-client",
          environmentId,
        });
        yield* Stream.runForEach(events, (event) =>
          event.type === "connected"
            ? Effect.void
            : broker.respond({
                clientId: "mcp-failure-client",
                connectionId: event.connectionId,
                requestId: event.request.requestId,
                ok: false,
                error: {
                  _tag: "PreviewAutomationExecutionError",
                  message: "sensitive renderer failure",
                  detail: { consoleOutput: "sensitive browser output" },
                },
              }),
        ).pipe(Effect.forkScoped);
        yield* Effect.yieldNow;

        const snapshot = yield* server
          .callTool({ name: "preview_snapshot", arguments: input })
          .pipe(
            Effect.provideService(McpInvocationContext.McpInvocationContext, invocation),
            Effect.provideService(McpSchema.McpServerClient, client),
          );

        const message = "Preview automation snapshot failed on client mcp-failure-client.";
        expect(snapshot.isError).toBe(true);
        expect(snapshot.content).toEqual([
          { type: "text", text: `Preview snapshot failed: ${message}` },
        ]);
        expect(snapshot.structuredContent).toEqual({
          error: {
            _tag: "PreviewAutomationExecutionError",
            operation: "snapshot",
            failureCount: 1,
            message,
          },
        });
      }),
    ).pipe(Effect.provide(layerTest)),
);

it.effect.each([
  { mode: "default", input: {}, images: false },
  { mode: "explicit image", input: { includeImage: true }, images: true },
  { mode: "text only", input: { includeImage: false }, images: false },
])("returns fresh $mode snapshots on repeated MCP calls", ({ input, images }) =>
  Effect.scoped(
    Effect.gen(function* () {
      const server = yield* McpServer.McpServer;
      const broker = yield* PreviewAutomationBroker.PreviewAutomationBroker;
      const connected = yield* Deferred.make<void>();
      const png =
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=";
      const page = {
        url: "http://example.test/",
        loading: false,
        visibleText: "Save your changes",
        interactiveElements: [
          {
            tag: "button",
            role: "button",
            name: "Save",
            selector: "#save",
            x: 0,
            y: 0,
            width: 20,
            height: 10,
          },
        ],
        accessibilityTree: { role: "document", name: "Example" },
        consoleEntries: [],
        networkEntries: [],
        actionTimeline: [],
      };
      const screenshot = { mimeType: "image/png", width: 1, height: 1 };
      let requests = 0;
      const events = yield* broker.connect({ clientId: "mcp-image-option-client", environmentId });
      yield* Stream.runForEach(events, (event) => {
        if (event.type === "connected") return Deferred.succeed(connected, undefined);
        requests += 1;
        expect(event.request).toMatchObject({
          operation: "snapshot",
          tabId: alternateTabId,
          threadId,
        });
        expect(event.request.input).toEqual(
          images && requests !== 7 ? {} : { pixelsRequired: false },
        );
        return broker.respond({
          clientId: "mcp-image-option-client",
          connectionId: event.connectionId,
          requestId: event.request.requestId,
          ok: true,
          result: {
            ...page,
            title: `Snapshot ${requests}`,
            screenshot:
              images || requests === 7 ? { ...screenshot, data: png } : { width: 1, height: 1 },
          },
        });
      }).pipe(Effect.forkScoped);
      yield* Deferred.await(connected);

      for (const call of [1, 2, 3, 4, 5, 6]) {
        const snapshot = yield* server
          .callTool({
            name: "preview_snapshot",
            arguments: { ...input, tabId: alternateTabId },
          })
          .pipe(
            Effect.provideService(McpInvocationContext.McpInvocationContext, invocation),
            Effect.provideService(McpSchema.McpServerClient, client),
          );
        const metadata = { ...page, title: `Snapshot ${call}`, screenshot };
        const { accessibilityTree: _tree, ...boundedMetadata } = metadata;
        expect(snapshot.isError).toBe(false);
        expect(snapshot.structuredContent).toEqual({
          ...boundedMetadata,
          omitted: ["accessibilityTree (use interactiveElements locators or preview_evaluate)"],
        });
        const [identity, text, ...rest] = snapshot.content;
        expect(identity?.type === "text" ? decodeJsonText(identity.text) : null).toEqual({
          url: page.url,
        });
        expect(text?.type === "text" ? decodeJsonText(text.text) : null).toEqual(boundedMetadata);
        expect(rest).toEqual([
          {
            type: "text",
            text: "Snapshot text was bounded. Omitted: accessibilityTree (use interactiveElements locators or preview_evaluate).",
          },
          ...(images
            ? [
                {
                  type: "image",
                  mimeType: "image/png",
                  data: new Uint8Array(Buffer.from(png, "base64")),
                },
              ]
            : []),
        ]);
      }

      const nextDefault = yield* server
        .callTool({
          name: "preview_snapshot",
          arguments: { tabId: alternateTabId },
        })
        .pipe(
          Effect.provideService(McpInvocationContext.McpInvocationContext, invocation),
          Effect.provideService(McpSchema.McpServerClient, client),
        );
      expect(nextDefault.content.map((content) => content.type)).toEqual(["text", "text", "text"]);
      expect(nextDefault.structuredContent).toMatchObject({ title: "Snapshot 7", screenshot });
      expect(nextDefault.structuredContent).not.toHaveProperty("accessibilityTree");
      expect(requests).toBe(7);
    }),
  ).pipe(Effect.provide(layerTest)),
);

it.effect("saves the uncapped screenshot while the agent sees the capped one", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const server = yield* McpServer.McpServer;
      const broker = yield* PreviewAutomationBroker.PreviewAutomationBroker;
      const connected = yield* Deferred.make<void>();
      const capped =
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=";
      const full =
        "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAAAAABX3VL4AAAADklEQVR4nGNgYGBgYAAAAAYAAXKCmeoAAAAASUVORK5CYII=";
      const events = yield* broker.connect({ clientId: "mcp-save-client", environmentId });
      yield* Stream.runForEach(events, (event) => {
        if (event.type === "connected") return Deferred.succeed(connected, undefined);
        expect(event.request.input).toEqual({ fullScreenshot: true });
        return broker.respond({
          clientId: "mcp-save-client",
          connectionId: event.connectionId,
          requestId: event.request.requestId,
          ok: true,
          result: {
            ...snapshotResult,
            screenshot: { mimeType: "image/png", data: capped, width: 1, height: 1 },
            fullScreenshot: { data: full, width: 2, height: 2 },
          },
        });
      }).pipe(Effect.forkScoped);
      yield* Deferred.await(connected);

      const snapshot = yield* server
        .callTool({
          name: "preview_snapshot",
          arguments: { tabId: alternateTabId, save: true, includeImage: true },
        })
        .pipe(
          Effect.provideService(McpInvocationContext.McpInvocationContext, invocation),
          Effect.provideService(McpSchema.McpServerClient, client),
        );
      const { screenshotPath } = snapshot.structuredContent as { readonly screenshotPath: string };
      const saved = yield* (yield* FileSystem.FileSystem).readFile(screenshotPath);

      expect(Buffer.from(saved).toString("base64")).toBe(full);
      expect(snapshot.structuredContent).not.toHaveProperty("fullScreenshot");
      expect(snapshot.content.at(-1)).toEqual({
        type: "image",
        mimeType: "image/png",
        data: new Uint8Array(Buffer.from(capped, "base64")),
      });
    }),
  ).pipe(Effect.provide(layerTest)),
);

it.effect("names the screenshot destination when saving it fails", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const config = yield* ServerConfig.ServerConfig;
      yield* (yield* FileSystem.FileSystem).writeFileString(config.browserArtifactsDir, "occupied");
      const inputs = yield* serveSnapshots("mcp-save-failure-client", snapshotResult);

      const snapshot = yield* callSnapshot({ tabId: alternateTabId, save: true });
      const text = snapshot.content[0]?.type === "text" ? snapshot.content[0].text : "";

      expect(inputs).toEqual([{ fullScreenshot: true }]);
      expect(snapshot.isError).toBe(true);
      expect(text).toMatch(/^Preview snapshot failed: Could not save preview screenshot to /);
      expect(text).toContain(config.browserArtifactsDir);
      expect(snapshot.structuredContent).toMatchObject({
        error: { _tag: "PreviewScreenshotSaveError", message: text.slice(25) },
      });
    }),
  ).pipe(Effect.provide(layerTest)),
);

it.effect("refuses preview tools to a client outside a thread before they run", () =>
  Effect.gen(function* () {
    const server = yield* McpServer.McpServer;
    const readOnly = {
      ...invocation,
      thread: undefined,
      requestNamespace: "client:session-1",
      client: { sessionId: "session-1", label: "Claude Code", access: "read-only" as const },
    };
    const click = yield* server
      .callTool({ name: "preview_act", arguments: { action: "click", locator: "text=Send" } })
      .pipe(
        Effect.flip,
        Effect.provideService(McpInvocationContext.McpInvocationContext, readOnly),
        Effect.provideService(McpSchema.McpServerClient, client),
      );
    expect(click.message).toContain("Tool 'preview_act' not found");
  }).pipe(Effect.provide(layerTest)),
);

it.effect("advertises the compact input schema for every registered tool", () =>
  Effect.gen(function* () {
    const server = yield* McpServer.McpServer;
    const tools: Record<string, Tool.Any> = PreviewToolkit.tools;

    expect(server.tools.length).toBe(Object.keys(tools).length);
    for (const { tool } of server.tools) {
      expect(tool.inputSchema, tool.name).toEqual(advertisedJsonSchema(tools[tool.name]!));
    }
  }).pipe(Effect.provide(layerTest)),
);

it.effect("checks each preview_act action against that action's own input", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const inputs = yield* serveSnapshots("mcp-act-client", {});

      const missingKey = yield* callTool("preview_act", { action: "press" });
      expect(missingKey.isError).toBe(true);
      expect(inputs).toEqual([]);

      const click = yield* callTool("preview_act", {
        action: "click",
        locator: "text=Send",
        key: "Enter",
      });
      expect(click.isError).toBe(false);
      expect(inputs[0]).toEqual({ locator: "text=Send" });

      yield* callTool("preview_act", { action: "type", selector: "#name", text: "Ada" });
      expect(inputs.at(-2)).toEqual({ selector: "#name", text: "Ada" });
    }),
  ).pipe(Effect.provide(layerTest)),
);

it.effect("rejects a hand-registered tool's undeclared argument before asking the browser", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const inputs = yield* serveSnapshots("mcp-excess-argument-client", snapshotResult);

      const snapshot = yield* callSnapshot({ includeImages: true });

      expect(inputs).toEqual([]);
      expect(snapshot.isError).toBe(true);
      expect(snapshot.content).toEqual([
        { type: "text", text: expect.stringContaining('Unknown argument "includeImages"') },
      ]);
    }),
  ).pipe(Effect.provide(layerTest)),
);

it.effect("decodes null optional arguments the way it decodes omitted ones", () => {
  const calls: Array<unknown> = [];
  return Effect.gen(function* () {
    const thread = { threadId: "thread-null-arguments" };
    yield* callTool("engine_thread_read", thread);
    yield* callTool("engine_thread_read", { ...thread, afterPosition: null, view: null });
    yield* callTool("delegate_task", { task: "Inspect", target: {} });
    yield* callTool("delegate_task", { task: "Inspect", title: null, target: { model: null } });
    yield* callTool("engine_project_update", { projectId: "project-1", projectIcon: null });

    expect(calls).toHaveLength(5);
    expect(calls[1]).toEqual(calls[0]);
    expect(calls[3]).toEqual(calls[2]);
    expect(calls[4]).toStrictEqual({ projectId: "project-1", projectIcon: null });
  }).pipe(Effect.provide(layerRecordingTools(calls)));
});

it.effect("rejects arguments a tool does not declare instead of dropping them", () => {
  const calls: Array<unknown> = [];
  return Effect.gen(function* () {
    const launch = yield* Effect.flip(
      callTool("engine_thread_launch", { title: "Repro", scratch: true, prompt: "say hi" }),
    );
    const wait = yield* Effect.flip(
      callTool("engine_thread_wait", { threadId: "thread-excess-arguments", timeout: 5_000 }),
    );

    expect(calls).toEqual([]);
    expect(launch.message).toContain('Unknown argument "prompt"');
    expect(wait.message).toContain('Unknown argument "timeout"');
  }).pipe(Effect.provide(layerRecordingTools(calls)));
});

it.effect("accepts a nested key the merged advertised schema shows", () => {
  const calls: Array<unknown> = [];
  return Effect.gen(function* () {
    yield* Effect.exit(
      callTool("engine_thread_launch", {
        title: "Root",
        projectId: "project-1",
        message: "say hi",
        workspaceStrategy: { type: "root", baseRef: "main" },
      }),
    );

    expect(calls).toHaveLength(1);
  }).pipe(Effect.provide(layerRecordingTools(calls)));
});

it.effect(
  "clamps engine_thread_read page sizes above their maximum instead of rejecting the call",
  () => {
    const calls: Array<unknown> = [];
    return Effect.gen(function* () {
      const thread = { threadId: "thread-clamped-arguments" };
      // Codex never shows the model these bounds, so an over-large page must still read.
      yield* callTool("engine_thread_read", {
        ...thread,
        limit: 150,
        runLimit: 80,
        maxCharsPerItem: 60_000,
      });
      yield* callTool("engine_thread_read", {
        ...thread,
        limit: 100,
        runLimit: 50,
        maxCharsPerItem: 20_000,
      });
      yield* callTool("engine_thread_read", {
        ...thread,
        limit: 7,
        runLimit: 1,
        maxCharsPerItem: 1,
      });

      expect(calls).toEqual([
        { ...thread, limit: 100, runLimit: 50, maxCharsPerItem: 20_000 },
        { ...thread, limit: 100, runLimit: 50, maxCharsPerItem: 20_000 },
        { ...thread, limit: 7, runLimit: 1, maxCharsPerItem: 1 },
      ]);
    }).pipe(Effect.provide(layerRecordingTools(calls)));
  },
);

it.effect.each(["limit", "runLimit", "maxCharsPerItem"])(
  "still rejects a engine_thread_read %s below its minimum",
  (field) => {
    const calls: Array<unknown> = [];
    return Effect.gen(function* () {
      // Zero is a different request than one item, so it fails rather than answering another question.
      const rejected = yield* callTool("engine_thread_read", {
        threadId: "thread-below-minimum",
        [field]: 0,
      }).pipe(Effect.flip);

      expect(String(rejected)).toContain("greater than or equal to 1");
      expect(calls).toEqual([]);
    }).pipe(Effect.provide(layerRecordingTools(calls)));
  },
);

const clampedListLimits = [
  { tool: "engine_thread_list", input: { allProjects: true }, maximum: 100 },
  { tool: "engine_project_list", input: {}, maximum: 100 },
  { tool: "engine_queue", input: { action: "list" }, maximum: 100 },
  { tool: "engine_preview_list", input: {}, maximum: 50 },
];

it.effect.each(clampedListLimits)(
  "clamps a $tool limit above its maximum instead of rejecting the call",
  ({ tool, input, maximum }) => {
    const calls: Array<unknown> = [];
    return Effect.gen(function* () {
      yield* callTool(tool, { ...input, limit: maximum * 2 });
      yield* callTool(tool, { ...input, limit: 7 });

      expect(calls).toEqual([
        { ...input, limit: maximum },
        { ...input, limit: 7 },
      ]);
    }).pipe(Effect.provide(layerRecordingTools(calls)));
  },
);

it("keeps cross-tool routing out of the delegate_task description", () => {
  const description = OrchestratorToolkit.tools.delegate_task.description ?? "";
  expect(description).toContain("Start one child agent with only `task`");
  // Review rounds, follow-ups, and polling are routed in the system text.
  expect(description).not.toContain("engine_thread_send");
  expect(description).not.toContain("Do not poll");
  expect(description).not.toContain("Prefer native");
});

it.effect(
  "registers the pull request toolkit and surfaces a missing capability as a tool error",
  () =>
    Effect.gen(function* () {
      const server = yield* McpServer.McpServer;
      const names = server.tools.map(({ tool }) => tool.name);
      expect(names).toEqual(
        expect.arrayContaining([
          "link_pull_request",
          "unlink_pull_request",
          "list_thread_pull_requests",
        ]),
      );
      const linkTool = server.tools.find(({ tool }) => tool.name === "link_pull_request");
      expect(linkTool?.tool.annotations?.idempotentHint).toBe(true);
      expect(linkTool?.tool.annotations?.openWorldHint).toBe(false);
      expect(linkTool?.tool.description).toContain("Link a PR to this thread");
      expect(linkTool?.tool.description).toContain("settles the thread on merge");

      const denied = yield* server
        .callTool({ name: "list_thread_pull_requests", arguments: {} })
        .pipe(
          Effect.provideService(McpInvocationContext.McpInvocationContext, invocation),
          Effect.provideService(McpSchema.McpServerClient, client),
        );
      expect(denied.isError).toBe(true);
      expect(denied.content).toEqual([
        { type: "text", text: "MCP credential does not grant the pull-requests capability." },
      ]);
    }).pipe(Effect.provide(layerPullRequestsTest)),
);

it.effect("bounds large ARIA trees without dropping every server locator", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const accessibilityTree = Array.from(
        { length: 2_000 },
        (_, index) => `- button "删除 ${index}" [ref=nabla-engine-snapshot-e${index}]`,
      ).join("\n");
      const visibleText = Array.from({ length: 700 }, (_, index) => `Row ${index} value`).join(
        "\n",
      );
      yield* serveSnapshots("mcp-large-server-refs", {
        ...snapshotResult,
        visibleText,
        accessibilityTree,
      });
      const result = yield* callSnapshot({ includeImage: false });
      expect(result.isError).toBe(false);
      const metadata = result.structuredContent as {
        accessibilityTree: string;
        visibleText: string;
      };
      expect(metadata.visibleText.slice(0, 1_000)).toBe(visibleText.slice(0, 1_000));
      expect(metadata.accessibilityTree).toContain("[ref=nabla-engine-snapshot-e0]");
      expect(metadata.accessibilityTree.length).toBeLessThan(accessibilityTree.length);
      const body = result.content[1];
      expect(Buffer.byteLength(body?.type === "text" ? body.text : "", "utf8")).toBeLessThanOrEqual(
        McpHttpServer.MAX_SNAPSHOT_TEXT_BYTES,
      );
    }),
  ).pipe(Effect.provide(layerTest)),
);

it.effect("keeps the snapshot text under the agent's output ceiling", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const pageText = "/Users/theo/Code/project\nClaude, Codex · 79 threads\n".repeat(600);
      const element = (name: string, index: number) => ({
        tag: "div",
        role: "presentation",
        name,
        selector: `div:nth-of-type(${index})`,
        x: 0,
        y: 0,
        width: 10,
        height: 10,
      });
      const oversized = {
        ...snapshotResult,
        visibleText: pageText,
        interactiveElements: [
          element(pageText, 1),
          element(pageText, 2),
          element(pageText, 3),
          element("Continue", 4),
        ],
        accessibilityTree: { nodes: Array.from({ length: 2_000 }, (_, i) => ({ nodeId: `${i}` })) },
        consoleEntries: Array.from({ length: 100 }, (_, i) => ({
          level: "log",
          text: `entry ${i}`,
          timestamp: "t",
        })),
      };
      yield* serveSnapshots("mcp-bounded-client", oversized);

      const snapshot = yield* callSnapshot({ includeImage: false });

      expect(snapshot.isError).toBe(false);
      const [identity, text, notice] = snapshot.content;
      expect(identity?.type === "text" ? decodeJsonText(identity.text) : null).toEqual({
        url: oversized.url,
      });
      expect(text?.type).toBe("text");
      const body = text?.type === "text" ? text.text : "";
      expect(Buffer.byteLength(body, "utf8")).toBeLessThanOrEqual(
        McpHttpServer.MAX_SNAPSHOT_TEXT_BYTES,
      );
      const parsed = decodeJsonText(body) as {
        readonly accessibilityTree?: unknown;
        readonly visibleText: string;
        readonly interactiveElements: ReadonlyArray<{ readonly name: string }>;
        readonly consoleEntries: ReadonlyArray<{ readonly text: string }>;
      };
      expect(parsed.accessibilityTree).toBeUndefined();
      expect(parsed.visibleText.length).toBeLessThanOrEqual(8_001);
      expect(parsed.interactiveElements).toHaveLength(4);
      expect(parsed.interactiveElements[0]?.name.length).toBeLessThanOrEqual(201);
      expect(parsed.interactiveElements[3]?.name).toBe("Continue");
      expect(parsed.consoleEntries).toHaveLength(40);
      expect(parsed.consoleEntries[0]?.text).toBe("entry 60");
      expect(notice?.type === "text" ? notice.text : "").toContain("accessibilityTree");
      expect(notice?.type === "text" ? notice.text : "").toContain("60 older console entries");
      expect(snapshot.structuredContent).toEqual({
        ...parsed,
        omitted: expect.arrayContaining(["60 older console entries"]),
      });
    }),
  ).pipe(Effect.provide(layerTest)),
);

// regression: #10501 keep preview snapshots usable by the agent
it.effect("bounds the snapshot text even when nothing but logs and the title are large", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const oversized = {
        ...snapshotResult,
        title: `t${"😀".repeat(35_000)}`,
        interactiveElements: [],
        consoleEntries: [{ level: "log", text: `x${"😀".repeat(35_000)}`, timestamp: "t" }],
      };
      yield* serveSnapshots("mcp-bounded-logs-client", oversized);

      const snapshot = yield* callSnapshot({ includeImage: false });

      const [, text] = snapshot.content;
      const body = text?.type === "text" ? text.text : "";
      expect(Buffer.byteLength(body, "utf8")).toBeLessThanOrEqual(
        McpHttpServer.MAX_SNAPSHOT_TEXT_BYTES,
      );
      const parsed = decodeJsonText(body) as {
        readonly title: string;
        readonly consoleEntries: ReadonlyArray<{ readonly text: string }>;
      };
      expect(parsed.title.isWellFormed()).toBe(true);
      expect(parsed.title.length).toBe(2_048);
      expect(parsed.consoleEntries[0]?.text.isWellFormed()).toBe(true);
      expect(parsed.consoleEntries[0]?.text.length).toBe(500);
      const notice = snapshot.content[2];
      const noticeText = notice?.type === "text" ? notice.text : "";
      expect(noticeText).toContain("url or title after 2048 characters");
      expect(noticeText).toContain("console entries text after 500 characters");
    }),
  ).pipe(Effect.provide(layerTest)),
);

// regression: #13558 preview snapshots overflowed the agent's tool output
it.effect("bounds page text made of wide characters before dropping locators", () =>
  Effect.scoped(
    Effect.gen(function* () {
      yield* serveSnapshots("mcp-wide-text-client", {
        ...snapshotResult,
        visibleText: "界".repeat(9_000),
        interactiveElements: Array.from({ length: 20 }, (_, i) => ({
          tag: "button",
          role: "button",
          name: `Button ${i}`,
          selector: `#button-${i}`,
          x: 0,
          y: 0,
          width: 10,
          height: 10,
        })),
      });

      const snapshot = yield* callSnapshot({ includeImage: false });

      const [, text, notice] = snapshot.content;
      const body = text?.type === "text" ? text.text : "";
      expect(Buffer.byteLength(body, "utf8")).toBeLessThanOrEqual(
        McpHttpServer.MAX_SNAPSHOT_TEXT_BYTES,
      );
      const parsed = decodeJsonText(body) as {
        readonly visibleText: string;
        readonly interactiveElements: ReadonlyArray<unknown>;
      };
      expect(parsed.visibleText).toMatch(/^界+…$/);
      expect(parsed.interactiveElements).toHaveLength(20);
      expect(notice?.type === "text" ? notice.text : "").toContain(
        "visibleText after 4000 characters",
      );
    }),
  ).pipe(Effect.provide(layerTest)),
);

it.effect("terminates HTTP MCP sessions with DELETE", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const token = "providerTokenWithoutDots";
      const scope: McpInvocationContext.McpInvocationScope = {
        environmentId,
        requestNamespace: "provider-session",
        thread: {
          threadId: ThreadId.make("thread-provider"),
          providerSessionId: "provider-session",
          providerInstanceId: ProviderInstanceId.make("codex"),
        },
        client: undefined,
        capabilities: new Set(["orchestration"]),
        issuedAt: 1,
      };
      const layerServer = McpHttpServer.layerMcpTransport(Layer.empty).pipe(
        Layer.provide(ServerSettings.layerTest()),
        Layer.provide(
          Layer.mock(McpSessionRegistry.McpSessionRegistry)({
            resolve: (presented) =>
              Effect.succeed(
                presented === token
                  ? (scope as McpInvocationContext.McpThreadInvocationScope)
                  : undefined,
              ),
          }),
        ),
      );
      yield* HttpRouter.serve(layerServer, {
        disableListenLog: true,
        disableLogger: true,
      }).pipe(Layer.build);
      const httpClient = (yield* HttpClient.HttpClient).pipe(
        HttpClient.mapRequest(HttpClientRequest.bearerToken(token)),
      );

      const initializeResponse = yield* httpClient.post("/mcp", {
        headers: { accept: "application/json, text/event-stream" },
        body: HttpBody.text(
          `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"mcp-test","version":"1.0.0"}}}`,
          "application/json",
        ),
      });
      const sessionId = initializeResponse.headers["mcp-session-id"];
      expect(initializeResponse.status).toBe(200);
      expect(sessionId).not.toBeNull();

      const missingSessionResponse = yield* httpClient.del("/mcp");
      expect(missingSessionResponse.status).toBe(400);

      const unknownSessionResponse = yield* httpClient.del("/mcp", {
        headers: { "mcp-session-id": "unknown-session" },
      });
      expect(unknownSessionResponse.status).toBe(404);

      const terminateResponse = yield* httpClient.del("/mcp", {
        headers: { "mcp-session-id": sessionId! },
      });
      expect(terminateResponse.status).toBe(204);

      const reusedSessionResponse = yield* httpClient.post("/mcp", {
        headers: {
          accept: "application/json, text/event-stream",
          "mcp-session-id": sessionId!,
        },
        body: HttpBody.text(
          `{"jsonrpc":"2.0","id":2,"method":"ping","params":{}}`,
          "application/json",
        ),
      });
      expect(reusedSessionResponse.status).toBe(404);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("answers 2026-07-28 discovery and keeps 2025-06-18 as the initialize fallback", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const token = "providerTokenWithoutDots";
      const scope: McpInvocationContext.McpInvocationScope = {
        environmentId,
        requestNamespace: "provider-session",
        thread: {
          threadId: ThreadId.make("thread-provider"),
          providerSessionId: "provider-session",
          providerInstanceId: ProviderInstanceId.make("codex"),
        },
        client: undefined,
        capabilities: new Set(["orchestration"]),
        issuedAt: 1,
      };
      const ProbeToolkit = Toolkit.make(
        Tool.make("probe", {
          description: "Reports success.",
          success: Schema.Struct({ ok: Schema.Boolean }),
        }),
      );
      const layerServer = McpHttpServer.layerMcpTransport(
        McpHttpServer.toolkitRegistration(
          ProbeToolkit,
          McpToolAccess.toLayer(ProbeToolkit, {
            probe: McpToolAccess.reads(() => Effect.succeed({ ok: true })),
          }),
        ),
      ).pipe(
        Layer.provide(ServerSettings.layerTest()),
        Layer.provide(
          Layer.mock(McpSessionRegistry.McpSessionRegistry)({
            resolve: (presented) =>
              Effect.succeed(
                presented === token
                  ? (scope as McpInvocationContext.McpThreadInvocationScope)
                  : undefined,
              ),
          }),
        ),
      );
      yield* HttpRouter.serve(layerServer, {
        disableListenLog: true,
        disableLogger: true,
      }).pipe(Layer.build);
      const httpClient = (yield* HttpClient.HttpClient).pipe(
        HttpClient.mapRequest(HttpClientRequest.bearerToken(token)),
      );

      const discoverResponse = yield* httpClient.post("/mcp", {
        headers: {
          accept: "application/json, text/event-stream",
          "mcp-method": "server/discover",
          "mcp-protocol-version": "2026-07-28",
        },
        body: HttpBody.text(
          `{"jsonrpc":"2.0","id":1,"method":"server/discover","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{},"io.modelcontextprotocol/clientInfo":{"name":"mcp-test","version":"1.0.0"}}}}`,
          "application/json",
        ),
      });
      expect(discoverResponse.status).toBe(200);
      const discovered = (yield* discoverResponse.json) as {
        result: { supportedVersions: ReadonlyArray<string> };
      };
      expect(discovered.result.supportedVersions).toEqual(
        expect.arrayContaining(["2026-07-28", "2025-06-18"]),
      );

      const toolsResponse = yield* httpClient.post("/mcp", {
        headers: {
          accept: "application/json, text/event-stream",
          "mcp-method": "tools/list",
          "mcp-protocol-version": "2026-07-28",
        },
        body: HttpBody.text(
          JSON.stringify({
            jsonrpc: "2.0",
            id: 3,
            method: "tools/list",
            params: {
              _meta: {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {},
                "io.modelcontextprotocol/clientInfo": { name: "mcp-test", version: "1.0.0" },
              },
            },
          }),
          "application/json",
        ),
      });
      expect(toolsResponse.status).toBe(200);
      const tools = (yield* toolsResponse.json) as {
        error?: unknown;
        result: { tools: ReadonlyArray<{ name: string }> };
      };
      expect(tools.error).toBeUndefined();
      expect(tools.result.tools).toEqual(
        expect.arrayContaining([expect.objectContaining({ name: "probe" })]),
      );

      const initializeResponse = yield* httpClient.post("/mcp", {
        headers: { accept: "application/json, text/event-stream" },
        body: HttpBody.text(
          `{"jsonrpc":"2.0","id":2,"method":"initialize","params":{"protocolVersion":"2099-01-01","capabilities":{},"clientInfo":{"name":"mcp-test","version":"1.0.0"}}}`,
          "application/json",
        ),
      });
      expect(initializeResponse.status).toBe(200);
      const initialized = (yield* initializeResponse.json) as {
        result: { protocolVersion: string };
      };
      expect(initialized.result.protocolVersion).toBe("2025-06-18");
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("admits provider and OAuth client credentials and points only clients at OAuth", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const providerToken = "providerTokenWithoutDots";
      const clientToken = "client-payload.client-signature";
      const providerScope: McpInvocationContext.McpInvocationScope = {
        environmentId,
        requestNamespace: "provider-session",
        thread: {
          threadId: ThreadId.make("thread-provider"),
          providerSessionId: "provider-session",
          providerInstanceId: ProviderInstanceId.make("codex"),
        },
        client: undefined,
        capabilities: new Set(["orchestration"]),
        issuedAt: 1,
      };
      const clientScope: McpInvocationContext.McpInvocationScope = {
        environmentId,
        requestNamespace: "client:session-1",
        thread: undefined,
        client: { sessionId: "session-1", label: "Claude Code", access: "auto" },
        capabilities: new Set(["orchestration"]),
        issuedAt: 1,
      };
      const seen: Array<McpInvocationContext.McpInvocationScope> = [];
      const ProbeToolkit = Toolkit.make(
        Tool.make("probe", {
          description: "Reports the caller.",
          success: Schema.Struct({ ok: Schema.Boolean }),
          failure: OrchestratorMcpFailure,
          failureMode: "return",
          dependencies: [McpInvocationContext.McpInvocationContext],
        }),
      );
      const serverLayer = McpHttpServer.layerMcpTransport(
        McpHttpServer.toolkitRegistration(
          ProbeToolkit,
          McpToolAccess.toLayer(ProbeToolkit, {
            probe: McpToolAccess.reads(() =>
              McpInvocationContext.McpInvocationContext.pipe(
                Effect.tap((scope) => Effect.sync(() => seen.push(scope))),
                Effect.as({ ok: true }),
              ),
            ),
          }),
        ),
      ).pipe(
        Layer.provide(ServerSettings.layerTest()),
        Layer.provide(
          Layer.mock(McpSessionRegistry.McpSessionRegistry)({
            resolve: (token) =>
              Effect.succeed(
                token === providerToken
                  ? (providerScope as McpInvocationContext.McpThreadInvocationScope)
                  : undefined,
              ),
          }),
        ),
        Layer.provide(
          Layer.succeed(McpHttpServer.McpClientAuthenticator, {
            authenticate: (request) =>
              Effect.succeed(
                request.headers.authorization === `Bearer ${clientToken}` ? clientScope : undefined,
              ),
          }),
        ),
        Layer.provide(ServerHttp.layerBrowserApiCors),
        Layer.provide(
          ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-mcp-origin-test-" }).pipe(
            Layer.provide(NodeServices.layer),
          ),
        ),
      );
      const traced = recordSpans();
      yield* HttpRouter.serve(serverLayer, { disableListenLog: true, disableLogger: true }).pipe(
        Layer.build,
        Effect.withTracer(traced.tracer),
      );
      const httpClient = yield* HttpClient.HttpClient;
      const call = (token: string | undefined) =>
        Effect.gen(function* () {
          const headers = {
            accept: "application/json, text/event-stream",
            ...(token === undefined ? {} : { authorization: `Bearer ${token}` }),
          };
          const initialize = yield* httpClient.post("/mcp", {
            headers,
            body: HttpBody.text(
              `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1.0.0"}}}`,
              "application/json",
            ),
          });
          if (initialize.status !== 200) return initialize;
          return yield* httpClient.post("/mcp", {
            headers: {
              ...headers,
              "mcp-session-id": initialize.headers["mcp-session-id"]!,
              "mcp-protocol-version": "2025-06-18",
            },
            body: HttpBody.text(
              `{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"probe","arguments":{}}}`,
              "application/json",
            ),
          });
        });

      expect((yield* call(providerToken)).status).toBe(200);
      // The tool gets its own span, without its arguments, which starts once authentication has ended.
      const toolSpan = traced.spans.find((span) => span.name === "mcp.tool.probe");
      expect(Object.fromEntries(toolSpan?.attributes ?? [])).toEqual({
        "rpc.system": "mcp",
        "rpc.method": "tools/call",
        "mcp.tool.name": "probe",
      });
      const authSpan = traced.spans.find(
        (span) =>
          span.name === "McpHttpServer.authenticateRequest" && span.traceId === toolSpan?.traceId,
      );
      expect(authSpan).toBeDefined();
      expect(traced.order.slice(0, traced.order.indexOf(`start ${toolSpan?.spanId}`))).toContain(
        `end ${authSpan?.spanId}`,
      );
      expect((yield* call(clientToken)).status).toBe(200);
      expect(seen.map((scope) => scope.requestNamespace)).toEqual([
        "provider-session",
        "client:session-1",
      ]);

      const missing = yield* call(undefined);
      expect(missing.status).toBe(401);
      expect(missing.headers["www-authenticate"]).toMatch(
        /^Bearer resource_metadata="http:\/\/[^"]+\/\.well-known\/oauth-protected-resource\/mcp"$/,
      );

      const expiredClient = yield* call("stale-payload.stale-signature");
      expect(expiredClient.headers["www-authenticate"]).toContain("resource_metadata=");
      expect(expiredClient.headers["www-authenticate"]).toContain('error="invalid_token"');

      const spansBeforeRejection = traced.spans.length;
      const deadProvider = yield* call("deadProviderToken");
      expect(deadProvider.status).toBe(401);
      expect(deadProvider.headers["www-authenticate"]).toBe('Bearer error="invalid_token"');
      // A rejected credential is recorded on the auth span, and nothing is handled.
      const rejectedSpans = traced.spans.slice(spansBeforeRejection);
      expect(
        rejectedSpans
          .filter((span) => span.name === "McpHttpServer.authenticateRequest")
          .map((span) => span.events.map(([name]) => name)),
      ).toEqual([[expect.stringContaining("unknown_or_expired_token")]]);
      expect(
        rejectedSpans.filter(
          (span) => span.name.startsWith("mcp.tool.") || span.name.startsWith("McpServer."),
        ),
      ).toEqual([]);

      // A present, disallowed Origin is refused with 403 before credentials or CORS answer.
      const foreignOrigin = (method: "POST" | "OPTIONS", token: string | undefined) =>
        httpClient.execute(
          HttpClientRequest.make(method)("/mcp", {
            headers: {
              origin: "https://untrusted.invalid",
              accept: "application/json, text/event-stream",
              "access-control-request-method": "POST",
              ...(token === undefined ? {} : { authorization: `Bearer ${token}` }),
            },
            ...(method === "POST"
              ? {
                  body: HttpBody.text(
                    `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1.0.0"}}}`,
                    "application/json",
                  ),
                }
              : {}),
          }),
        );
      expect((yield* foreignOrigin("POST", providerToken)).status).toBe(403);
      expect((yield* foreignOrigin("POST", undefined)).status).toBe(403);
      expect((yield* foreignOrigin("OPTIONS", undefined)).status).toBe(403);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("accepts case-insensitive MCP bearer schemes and diagnoses rejected credentials", () => {
  const messages: Array<unknown> = [];
  const logger = Logger.make(({ message }) => messages.push(message));
  const layerAuth = Layer.mergeAll(EnvironmentAuth.layer, McpSessionRegistry.layer).pipe(
    Layer.provideMerge(
      Layer.mock(ServerEnvironment.ServerEnvironment)({
        getEnvironmentId: Effect.succeed(environmentId),
      }),
    ),
    Layer.provideMerge(Sqlite.layerMemory),
    Layer.provide(ServerSecretStore.layer),
    Layer.provide(ManagedPolicy.layerTest()),
    Layer.provideMerge(ServerEnvironment.layerIdentity),
    Layer.provide(
      ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-mcp-auth-header-test-" }),
    ),
    Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
  );
  return Effect.scoped(
    Effect.gen(function* () {
      const auth = yield* EnvironmentAuth.EnvironmentAuth;
      const registry = yield* McpSessionRegistry.McpSessionRegistry;
      const issued = yield* registry.issue({
        threadId,
        providerInstanceId: ProviderInstanceId.make("codex"),
      });
      const providerToken = issued.config.authorizationHeader.slice("Bearer ".length);
      const oauth = yield* auth.issueMcpClientSession({
        label: "MCP header test",
        access: "read-only",
        peerLink: false,
        client: { deviceType: "bot" },
      });
      yield* HttpRouter.serve(
        McpHttpServer.layerMcpTransport(Layer.empty).pipe(
          Layer.provide(McpOAuth.layerMcpClientAuthenticator),
          Layer.provide(ServerSettings.layerTest()),
        ),
        { disableListenLog: true, disableLogger: true },
      ).pipe(Layer.build);
      const httpClient = yield* HttpClient.HttpClient;
      const initialize = (authorization?: string) =>
        httpClient.post("/mcp", {
          headers: {
            accept: "application/json, text/event-stream",
            ...(authorization === undefined ? {} : { authorization }),
          },
          body: HttpBody.text(
            `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"mcp-header-test","version":"1.0.0"}}}`,
            "application/json",
          ),
        });

      for (const scheme of ["Bearer", "bearer", "bEaReR"]) {
        for (const [kind, token] of [
          ["provider", providerToken],
          ["OAuth", oauth.token],
        ]) {
          const response = yield* initialize(`${scheme} ${token}`);
          expect.soft(response.status, `${kind} ${scheme}`).toBe(200);
        }
      }
      messages.length = 0;
      for (const [authorization, reason] of [
        [undefined, "missing_authorization_header"],
        [`Basic ${providerToken}`, "unsupported_scheme"],
        ["Bearer", "missing_bearer_token"],
        ["bEaReR ", "missing_bearer_token"],
        [`bearer ${providerToken.toUpperCase()}`, "unknown_or_expired_token"],
        [`bEaReR ${oauth.token.toUpperCase()}`, "unknown_or_expired_token"],
      ] as const) {
        const response = yield* initialize(authorization);
        expect(response.status).toBe(401);
        expect
          .soft(messages.at(-1))
          .toEqual(["rejected MCP request with an unusable credential", { reason }]);
        const body = yield* response.text;
        expect(body).not.toContain(providerToken);
        expect(body).not.toContain(oauth.token);
        expect(JSON.stringify(response.headers)).not.toContain(providerToken);
        expect(JSON.stringify(response.headers)).not.toContain(oauth.token);
      }
      yield* registry.revokeThread(threadId);
      yield* auth.revokeSession(oauth.sessionId);
      for (const token of [providerToken, oauth.token]) {
        expect((yield* initialize(`bearer ${token}`)).status).toBe(401);
      }
      expect(JSON.stringify(messages)).not.toContain(providerToken);
      expect(JSON.stringify(messages)).not.toContain(oauth.token);
      expect(JSON.stringify(messages)).not.toContain(providerToken.toUpperCase());
      expect(JSON.stringify(messages)).not.toContain(oauth.token.toUpperCase());
    }),
  ).pipe(
    Effect.provide(
      layerAuth.pipe(
        Layer.provideMerge(NodeHttpServer.layerTest),
        Layer.provideMerge(Logger.layer([logger], { mergeWithExisting: false })),
      ),
    ),
  );
});

it.effect("gives outside clients an upload URL on the origin their request reached", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const token = "outsideClientToken";
      const scope: McpInvocationContext.McpInvocationScope = {
        environmentId,
        requestNamespace: `client:${token}`,
        thread: undefined,
        client: { sessionId: token, label: "Hosted agent", access: "full-access" },
        capabilities: new Set(["orchestration"]),
        issuedAt: 1,
      };
      const serverLayer = McpHttpServer.layerMcpTransport(
        McpHttpServer.layerAttachmentToolkit,
      ).pipe(
        Layer.provide(ServerSettings.layerTest()),
        Layer.provide(McpToolAccessTestkit.liveThreadsLayer),
        Layer.provide(
          Layer.mock(McpSessionRegistry.McpSessionRegistry)({
            resolve: () => Effect.undefined,
          }),
        ),
        // Signs in the way an OAuth client such as a hosted ChatGPT app does.
        Layer.provide(
          Layer.succeed(McpHttpServer.McpClientAuthenticator)({
            authenticate: (request) =>
              Effect.succeed(
                request.headers.authorization === `Bearer ${token}` ? scope : undefined,
              ),
          }),
        ),
        Layer.provide(
          AssetSigner.layer.pipe(
            Layer.provideMerge(ServerSecretStore.layer),
            Layer.provideMerge(
              ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-mcp-upload-" }),
            ),
            Layer.provideMerge(DocumentText.layer),
            Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
          ),
        ),
      );
      yield* HttpRouter.serve(serverLayer, { disableListenLog: true, disableLogger: true }).pipe(
        Layer.build,
      );
      const httpClient = yield* HttpClient.HttpClient;
      const prepareUpload = (proxyHeaders: Record<string, string>) =>
        Effect.gen(function* () {
          const headers = {
            accept: "application/json, text/event-stream",
            authorization: `Bearer ${token}`,
            ...proxyHeaders,
          };
          const initialize = yield* httpClient.post("/mcp", {
            headers,
            body: HttpBody.text(
              `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1.0.0"}}}`,
              "application/json",
            ),
          });
          const response = yield* httpClient.post("/mcp", {
            headers: {
              ...headers,
              "mcp-session-id": initialize.headers["mcp-session-id"]!,
              "mcp-protocol-version": "2025-06-18",
            },
            body: HttpBody.text(
              JSON.stringify({
                jsonrpc: "2.0",
                id: 2,
                method: "tools/call",
                params: {
                  name: "engine_attachment_prepare_upload",
                  arguments: {
                    upload: {
                      type: "image",
                      name: "shot.png",
                      mimeType: "image/png",
                      sizeBytes: 6,
                    },
                  },
                },
              }),
              "application/json",
            ),
          });
          const body = (yield* response.json) as {
            result: { structuredContent: { uploadUrl: string } };
          };
          return body.result.structuredContent;
        });

      const direct = yield* prepareUpload({});
      const { address } = yield* HttpServer.HttpServer;
      if (!NetAddress.isInetAddress(address)) throw new Error("Expected a TCP test server");
      expect(new URL(direct.uploadUrl).origin).toBe(`http://127.0.0.1:${address.port}`);

      const proxied = yield* prepareUpload({ "x-forwarded-proto": "https" });
      expect(new URL(proxied.uploadUrl).protocol).toBe("https:");
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

const listingProbe = Effect.fn("listingProbe")(function* (
  threadId: ThreadId,
  capabilities: ReadonlySet<McpInvocationContext.McpCapability>,
) {
  const registry = yield* McpSessionRegistry.__testing.make({ now: () => 0 }).pipe(
    Effect.provide(
      Layer.mergeAll(
        Layer.mock(ServerEnvironment.ServerEnvironment)({
          getEnvironmentId: Effect.succeed(environmentId),
        }),
        NodeServices.layer,
        NodeCrypto.layer,
      ),
    ),
  );
  const { config } = yield* registry.issue({
    threadId,
    providerInstanceId: McpToolAccessTestkit.liveThreadShell(threadId).providerInstanceId,
    capabilities,
    exactCapabilities: true,
  });
  const scope = (yield* registry.resolve(config.authorizationHeader.slice("Bearer ".length)))!;
  return { scope, listed: config.listedTools! };
});

it.effect("hides tools for links and refuses another environment while the beta is off", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const token = "linksToken";
      const { scope, listed: recorded } = yield* listingProbe(
        ThreadId.make("thread-links"),
        new Set(["orchestration"]),
      );
      const LinksToolkit = Toolkit.make(
        Tool.make("links", {
          description: "Lists links.",
          success: Schema.Struct({ links: Schema.Number }),
          failure: OrchestratorMcpFailure,
          failureMode: "return",
        }).annotate(McpSchema.EnabledWhen, McpInvocationContext.hiddenWhileLinksOff),
        Tool.make("where", {
          description: "Says where it ran.",
          parameters: Schema.Struct({ environmentId: OrchestratorMcpEnvironmentTarget }),
          success: Schema.Struct({ ranIn: Schema.String }),
          failure: OrchestratorMcpFailure,
          failureMode: "return",
        }),
      );
      const settingsContext = yield* Layer.build(ServerSettings.layerTest());
      const settings = Context.get(settingsContext, ServerSettings.ServerSettingsService);
      const serverLayer = McpHttpServer.layerMcpTransport(
        McpHttpServer.toolkitRegistration(
          LinksToolkit,
          McpToolAccess.toLayer(LinksToolkit, {
            links: McpToolAccess.reads(() => Effect.succeed({ links: 0 })),
            where: McpToolAccess.reads(() => Effect.succeed({ ranIn: "here" })),
          }),
        ),
      ).pipe(
        Layer.provide(Layer.succeedContext(settingsContext)),
        Layer.provide(McpToolAccessTestkit.liveThreadsLayer),
        Layer.provide(
          Layer.mock(McpSessionRegistry.McpSessionRegistry)({
            resolve: (presented) => Effect.succeed(presented === token ? scope : undefined),
          }),
        ),
      );
      yield* HttpRouter.serve(serverLayer, { disableListenLog: true, disableLogger: true }).pipe(
        Layer.build,
      );
      const httpClient = yield* HttpClient.HttpClient;
      const headers = {
        accept: "application/json, text/event-stream",
        authorization: `Bearer ${token}`,
      };
      const initialize = yield* httpClient.post("/mcp", {
        headers,
        body: HttpBody.text(
          `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1.0.0"}}}`,
          "application/json",
        ),
      });
      const rpc = (method: string, params: object) =>
        httpClient
          .post("/mcp", {
            headers: {
              ...headers,
              "mcp-session-id": initialize.headers["mcp-session-id"]!,
              "mcp-protocol-version": "2025-06-18",
            },
            body: HttpBody.text(
              JSON.stringify({ jsonrpc: "2.0", id: 2, method, params }),
              "application/json",
            ),
          })
          .pipe(Effect.flatMap((response) => response.json));
      const listed = () =>
        rpc("tools/list", {}).pipe(
          Effect.map((body) =>
            (body as { result: { tools: ReadonlyArray<{ name: string }> } }).result.tools.map(
              (tool) => tool.name,
            ),
          ),
        );
      const ranIn = (where: EnvironmentId) =>
        rpc("tools/call", { name: "where", arguments: { environmentId: where } }).pipe(
          Effect.map(
            (body) =>
              (
                body as {
                  result: {
                    isError?: boolean;
                    structuredContent?: unknown;
                    content: ReadonlyArray<{ text: string }>;
                  };
                }
              ).result,
          ),
        );
      const elsewhere = EnvironmentId.make("environment-elsewhere");

      expect(yield* listed()).toEqual(["where"]);
      expect(yield* ranIn(elsewhere)).toMatchObject({
        isError: true,
        content: [{ text: expect.stringContaining("Linked environments is off on this machine") }],
      });
      expect((yield* ranIn(environmentId)).structuredContent).toEqual({ ranIn: "here" });

      yield* settings.updateSettings({ linkedEnvironmentsEnabled: true });
      expect(yield* listed()).toEqual(["links", "where"]);
      // On, the call goes on to the forwarding, which this server lacks.
      expect(yield* ranIn(elsewhere)).toMatchObject({
        isError: true,
        content: [{ text: expect.stringContaining("cannot reach linked environments") }],
      });
      expect(recorded()).toEqual(new Set(["links", "where"]));
      yield* settings.updateSettings({ linkedEnvironmentsEnabled: false });
      expect(recorded()).toBeUndefined();
      expect(yield* listed()).toEqual(["where"]);
      expect(recorded()).toEqual(new Set(["where"]));
      yield* settings.updateSettings({ linkedEnvironmentsEnabled: true });
      expect(yield* listed()).toContain("links");
      yield* settings.updateSettings({ linkedEnvironmentsEnabled: true });
      expect(recorded()).toEqual(new Set(["links", "where"]));
      yield* settings.updateSettings({ linkedEnvironmentsEnabled: false });
      yield* settings.updateSettings({ linkedEnvironmentsEnabled: true });
      expect(recorded()).toBeUndefined();
      expect(yield* listed()).toEqual(["links", "where"]);
      expect(recorded()).toEqual(new Set(["links", "where"]));
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("lists pull request watch tools only to threads that are not delegated children", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const scopeFor = (
        token: string,
        subagent: boolean,
      ): McpInvocationContext.McpThreadInvocationScope => ({
        environmentId,
        requestNamespace: token,
        thread: {
          threadId: ThreadId.make(`thread-${token}`),
          providerSessionId: token,
          providerInstanceId: ProviderInstanceId.make("codex"),
          subagent,
        },
        client: undefined,
        capabilities: new Set(["pull-requests"]),
        issuedAt: 1,
      });
      const scopes = new Map([
        ["parentToken", scopeFor("parentToken", false)],
        ["childToken", scopeFor("childToken", true)],
      ]);
      const serverLayer = McpHttpServer.layerMcpTransport(
        McpHttpServer.layerPullRequestsToolkit,
      ).pipe(
        Layer.provide(ServerSettings.layerTest()),
        Layer.provide(
          Layer.mock(McpSessionRegistry.McpSessionRegistry)({
            resolve: (token) => Effect.succeed(scopes.get(token)),
          }),
        ),
        Layer.provide(
          Layer.mergeAll(
            McpToolAccessTestkit.liveThreadsLayer,
            Layer.mock(ProjectService.ProjectService)({}),
            Layer.mock(PullRequestReviewGuideService.PullRequestReviewGuideService)({}),
            Layer.mock(PullRequestService.PullRequestService)({}),
            Layer.mock(Orchestrator.OrchestratorV2)({}),
            Layer.mock(ProjectionStore.ProjectionStoreV2)({}),
            NodeServices.layer,
            NodeCrypto.layer,
          ),
        ),
      );
      yield* HttpRouter.serve(serverLayer, { disableListenLog: true, disableLogger: true }).pipe(
        Layer.build,
      );
      const httpClient = yield* HttpClient.HttpClient;
      const listedTools = (token: string) =>
        Effect.gen(function* () {
          const headers = {
            accept: "application/json, text/event-stream",
            authorization: `Bearer ${token}`,
          };
          const initialize = yield* httpClient.post("/mcp", {
            headers,
            body: HttpBody.text(
              `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1.0.0"}}}`,
              "application/json",
            ),
          });
          const listed = yield* httpClient.post("/mcp", {
            headers: {
              ...headers,
              "mcp-session-id": initialize.headers["mcp-session-id"]!,
              "mcp-protocol-version": "2025-06-18",
            },
            body: HttpBody.text(
              `{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}`,
              "application/json",
            ),
          });
          const body = (yield* listed.json) as {
            readonly result: { readonly tools: ReadonlyArray<{ readonly name: string }> };
          };
          return body.result.tools.map((tool) => tool.name);
        });

      const parentTools = yield* listedTools("parentToken");
      const childTools = yield* listedTools("childToken");
      expect(parentTools).toEqual(
        expect.arrayContaining(["link_pull_request", "watch_pull_request", "unwatch_pull_request"]),
      );
      expect(childTools).toContain("link_pull_request");
      expect(childTools).not.toContain("watch_pull_request");
      expect(childTools).not.toContain("unwatch_pull_request");
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("lists only the nabla_* tools to a credential that holds only nabla (Nabla)", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const scopeFor = (
        token: string,
        capabilities: ReadonlySet<McpInvocationContext.McpCapability>,
      ): McpInvocationContext.McpThreadInvocationScope => ({
        environmentId,
        requestNamespace: token,
        thread: {
          threadId: ThreadId.make(`thread-${token}`),
          providerSessionId: token,
          providerInstanceId: ProviderInstanceId.make("claudeAgent"),
        },
        client: undefined,
        capabilities,
        issuedAt: 1,
      });
      const scopes = new Map([
        ["personToken", scopeFor("personToken", new Set(["orchestration", "nabla"]))],
        // A delegated task's thread (interface 6a).
        ["taskToken", scopeFor("taskToken", new Set(["nabla"]))],
      ]);
      const ProbeToolkit = Toolkit.make(
        Tool.make("probe", {
          description: "Reports success.",
          success: Schema.Struct({ ok: Schema.Boolean }),
        }),
        Tool.make("nabla_probe", {
          description: "Reports success.",
          success: Schema.Struct({ ok: Schema.Boolean }),
        }),
      );
      const serverLayer = McpHttpServer.layerMcpTransport(
        Layer.mergeAll(
          McpHttpServer.toolkitRegistration(
            ProbeToolkit,
            McpToolAccess.toLayer(ProbeToolkit, {
              probe: McpToolAccess.reads(() => Effect.succeed({ ok: true })),
              nabla_probe: McpToolAccess.reads(() => Effect.succeed({ ok: true })),
            }),
          ),
          McpHttpServer.layerToolSearch,
        ),
      ).pipe(
        Layer.provide(ServerSettings.layerTest()),
        Layer.provide(McpToolAccessTestkit.liveThreadsLayer),
        Layer.provide(
          Layer.mock(McpSessionRegistry.McpSessionRegistry)({
            resolve: (token) => Effect.succeed(scopes.get(token)),
          }),
        ),
      );
      yield* HttpRouter.serve(serverLayer, { disableListenLog: true, disableLogger: true }).pipe(
        Layer.build,
      );
      const httpClient = yield* HttpClient.HttpClient;
      const listedTools = (token: string) =>
        Effect.gen(function* () {
          const headers = {
            accept: "application/json, text/event-stream",
            authorization: `Bearer ${token}`,
          };
          const initialize = yield* httpClient.post("/mcp", {
            headers,
            body: HttpBody.text(
              `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1.0.0"}}}`,
              "application/json",
            ),
          });
          const listed = yield* httpClient.post("/mcp", {
            headers: {
              ...headers,
              "mcp-session-id": initialize.headers["mcp-session-id"]!,
              "mcp-protocol-version": "2025-06-18",
            },
            body: HttpBody.text(
              `{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}`,
              "application/json",
            ),
          });
          const body = (yield* listed.json) as {
            readonly result: { readonly tools: ReadonlyArray<{ readonly name: string }> };
          };
          return body.result.tools.map((tool) => tool.name).toSorted();
        });

      expect(yield* listedTools("personToken")).toEqual(["nabla_probe", "probe"]);
      expect(yield* listedTools("taskToken")).toEqual(["nabla_probe"]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "shows nabla_org_* tools on /mcp only to non-subagent org threads with orchestration+nabla",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const orgThreadId = ThreadId.make("thread-org-member");
        const personalThreadId = ThreadId.make("thread-personal");
        const linkedThreadId = ThreadId.make("thread-from-linked-pc");
        const scopeFor = (
          token: string,
          threadId: ThreadId,
          capabilities: ReadonlySet<McpInvocationContext.McpCapability>,
          subagent?: boolean,
        ): McpInvocationContext.McpThreadInvocationScope => ({
          environmentId,
          requestNamespace: token,
          thread: {
            threadId,
            providerSessionId: token,
            providerInstanceId: McpToolAccessTestkit.liveThreadShell(threadId).providerInstanceId,
            ...(subagent === undefined ? {} : { subagent }),
          },
          client: undefined,
          capabilities,
          issuedAt: 1,
        });
        const orgProbe = yield* listingProbe(orgThreadId, new Set(["orchestration", "nabla"]));
        const scopes = new Map<string, McpInvocationContext.McpThreadInvocationScope>([
          ["orgToken", orgProbe.scope],
          [
            "personalToken",
            scopeFor("personalToken", personalThreadId, new Set(["orchestration", "nabla"])),
          ],
          [
            "subagentToken",
            scopeFor("subagentToken", orgThreadId, new Set(["orchestration", "nabla"]), true),
          ],
          ["taskToken", scopeFor("taskToken", orgThreadId, new Set(["nabla"]))],
          [
            "linkedThreadToken",
            scopeFor("linkedThreadToken", linkedThreadId, new Set(["orchestration", "nabla"])),
          ],
        ]);
        for (const provider of ["antigravity", "codex", "nabla-code_reviewer"]) {
          const scope = scopeFor(provider, personalThreadId, new Set(["nabla", "orchestration"]));
          scopes.set(provider, {
            ...scope,
            thread: {
              ...scope.thread,
              providerInstanceId: ProviderInstanceId.make(provider),
              nablaMemoryReadOnly: true,
            },
          });
        }
        const clientScope: McpInvocationContext.McpInvocationScope = {
          environmentId,
          requestNamespace: "client:outside",
          thread: undefined,
          client: { sessionId: "outside", label: "Outside", access: "full-access" },
          capabilities: new Set(["orchestration", "nabla"]),
          issuedAt: 1,
        };
        const linkedClientScope: McpInvocationContext.McpInvocationScope = {
          environmentId,
          requestNamespace: "client:linked",
          thread: undefined,
          client: { sessionId: "linked", label: "Linked PC", access: "full-access", linked: true },
          capabilities: new Set(["orchestration", "nabla"]),
          issuedAt: 1,
        };
        const requestedTeams: string[] = [];
        const saved: string[] = [];
        const receipt = (id: string, target_agent_id?: string) => {
          saved.push(id);
          return Effect.succeed({
            id,
            target_agent_id: target_agent_id ?? null,
            version: "b".repeat(64),
            published: false,
          });
        };
        let reporting = false;
        let reviewReports = false;
        const reportingGrant = Symbol();
        const reviewGrant = Symbol();
        const sessions = yield* McpProviderSessions.McpProviderSessions;
        const caller = scopes.get("taskToken")!.thread;
        yield* sessions.set({
          ...caller,
          environmentId,
          endpoint: "http://localhost/mcp",
          authorizationHeader: "",
          browserToolsAvailable: false,
        });
        yield* sessions.enableCardResults(caller);
        const orgDirectoryLayer = NablaOrgDirectory.layerStatic([orgThreadId]);
        const orgDirectory = yield* Layer.build(orgDirectoryLayer).pipe(
          Effect.map((context) => Context.get(context, NablaOrgDirectory.NablaOrgDirectory)),
        );
        const serverLayer = McpHttpServer.layerMcpTransport(
          Layer.mergeAll(
            McpHttpServer.toolkitRegistration(NablaToolkit, NablaHandlers.layer),
            McpHttpServer.layerToolSearch,
          ),
        ).pipe(
          Layer.provide(ServerSettings.layerTest({ linkedEnvironmentsEnabled: true })),
          Layer.provide(
            Layer.mock(ThreadManagementService.ThreadManagementService)({
              getThreadShell: (threadId) =>
                Effect.succeed(
                  threadId === linkedThreadId
                    ? {
                        ...McpToolAccessTestkit.liveThreadShell(threadId),
                        linkOrigin: {
                          sessionId: "linked",
                          label: "Linked PC",
                          access: "full-access" as const,
                        },
                      }
                    : McpToolAccessTestkit.liveThreadShell(threadId),
                ),
            }),
          ),
          Layer.provide(projectStartLayer),
          Layer.provide(Layer.succeed(NablaOrgDirectory.NablaOrgDirectory, orgDirectory)),
          Layer.provide(Layer.succeed(McpProviderSessions.McpProviderSessions, sessions)),
          Layer.provide(
            Layer.mock(NablaReports.NablaReports)({
              enabled: () => reporting,
              reviewEnabled: () => reviewReports,
              listingGrant: (group) => {
                if (group === "review") return reviewReports ? reviewGrant : undefined;
                return reporting ? reportingGrant : undefined;
              },
              hasRead: () => Effect.succeed(false),
              submit: (_, { title }) =>
                Effect.succeed({
                  report: { id: "rep_1", status: "waiting" as const, title },
                  next: "Review in Chat.",
                }),
            }),
          ),
          Layer.provide(Layer.mock(NablaAgentDirectory.NablaAgentDirectory)({})),
          Layer.provide(Layer.mock(NablaToolFiles.NablaToolFiles)({})),
          Layer.provide(Layer.mock(ProviderRegistry.ProviderRegistry)({})),
          Layer.provide(
            Layer.mock(NablaControlPlane.NablaControlPlane)({
              skillsSave: (request) => receipt(request.id, request.target_agent_id),
              toolsSave: (request) => receipt(request.id, request.target_agent_id),
              teamsList: () => Effect.succeed({ teams: [] }),
              teamRunRequest: ({ teamId }) => {
                requestedTeams.push(teamId);
                return Effect.succeed({
                  requestId: "request-review",
                  status: "pending_approval" as const,
                  approveIn: "Nabla Inbox",
                });
              },
            }),
          ),
          // The memory tools list only on a server linked to Nabla's control plane.
          Layer.provide(
            Layer.succeed(
              NablaConfig.NablaConfig,
              NablaConfig.NablaConfig.of({
                configured: true,
                controlPlaneUrl: "http://127.0.0.1:8000",
                connectionId: "chat-engine",
                connectionKeyFile: "connection.key",
                agentPollInterval: Duration.seconds(10),
                embedSecretFile: undefined,
                frameAncestors: [],
                engineInstance: undefined,
              }),
            ),
          ),
          Layer.provide(
            Layer.mock(McpSessionRegistry.McpSessionRegistry)({
              resolve: (token) => Effect.succeed(scopes.get(token)),
            }),
          ),
          Layer.provide(
            Layer.succeed(McpHttpServer.McpClientAuthenticator, {
              authenticate: (request) =>
                Effect.succeed(
                  request.headers.authorization === "Bearer outsideToken"
                    ? clientScope
                    : request.headers.authorization === "Bearer linkedToken"
                      ? linkedClientScope
                      : undefined,
                ),
            }),
          ),
        );
        yield* HttpRouter.serve(serverLayer, { disableListenLog: true, disableLogger: true }).pipe(
          Layer.build,
        );
        const httpClient = yield* HttpClient.HttpClient;
        const listedTools = (token: string, deferred = false) =>
          Effect.gen(function* () {
            const headers = {
              accept: "application/json, text/event-stream",
              authorization: `Bearer ${token}`,
              ...(deferred ? { "nabla-engine-tool-exposure": "deferred" } : {}),
            };
            const initialize = yield* httpClient.post("/mcp", {
              headers,
              body: HttpBody.text(
                `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1.0.0"}}}`,
                "application/json",
              ),
            });
            const rpc = (method: string, params: object) =>
              httpClient
                .post("/mcp", {
                  headers: {
                    ...headers,
                    "mcp-session-id": initialize.headers["mcp-session-id"]!,
                    "mcp-protocol-version": "2025-06-18",
                  },
                  body: HttpBody.text(
                    JSON.stringify({ jsonrpc: "2.0", id: 2, method, params }),
                    "application/json",
                  ),
                })
                .pipe(
                  Effect.flatMap((response) => response.text),
                  Effect.map((text): unknown =>
                    text
                      .split("\n")
                      .filter((line) => line.startsWith("data: ") || line.startsWith("{"))
                      .map((line) => JSON.parse(line.replace(/^data: /u, "")) as { id?: number })
                      .find((message) => message.id === 2),
                  ),
                );
            const listed = (yield* rpc("tools/list", {})) as {
              readonly result: { readonly tools: ReadonlyArray<{ readonly name: string }> };
            };
            const search = deferred
              ? ((yield* rpc("tools/call", {
                  name: "tool_search",
                  arguments: { query: "organization claims" },
                })) as {
                  readonly result: {
                    readonly structuredContent?: {
                      readonly tools: ReadonlyArray<{ readonly name: string }>;
                    };
                  };
                })
              : undefined;
            return {
              rpc,
              tools: listed.result.tools.map((tool) => tool.name),
              searched: search?.result.structuredContent?.tools.map((tool) => tool.name) ?? [],
            };
          });

        const ORG_NAMES = [
          "nabla_org_sessions",
          "nabla_org_message_send",
          "nabla_org_claims",
          "nabla_org_claim",
          "nabla_org_claim_release",
          "nabla_org_projects",
          "nabla_org_project_save",
          "nabla_org_project_delete",
          "nabla_org_project_move",
          "nabla_org_project_start",
          "nabla_org_todos",
          "nabla_org_todo_add",
          "nabla_org_todo_update",
        ];

        const REPORT_REVIEW_NAMES = [
          "nabla_reports_list",
          "nabla_report_read",
          "nabla_report_update",
        ] as const;

        const orgListed = (yield* listedTools("orgToken")).tools;
        expect(orgListed).toEqual(expect.arrayContaining(ORG_NAMES));
        expect(orgListed).not.toContain("nabla_report_problem");
        for (const name of REPORT_REVIEW_NAMES) {
          expect(orgListed, `non-admin should hide ${name}`).not.toContain(name);
        }
        reporting = true;
        reviewReports = true;
        for (const token of ["orgToken", "personalToken", "subagentToken", "taskToken"]) {
          for (const deferred of [true, false]) {
            expect((yield* listedTools(token, deferred)).tools).toEqual(
              expect.arrayContaining([...REPORT_REVIEW_NAMES]),
            );
          }
        }
        for (const blockedToken of ["outsideToken", "linkedToken", "linkedThreadToken"]) {
          const { tools: blockedTools, rpc: blockedRpc } = yield* listedTools(blockedToken);
          for (const name of REPORT_REVIEW_NAMES) {
            expect(blockedTools, `${blockedToken} should hide ${name}`).not.toContain(name);
          }
          expect(
            yield* blockedRpc("tools/call", { name: "nabla_reports_list", arguments: {} }),
          ).toHaveProperty("error");
          expect(
            yield* blockedRpc("tools/call", {
              name: "nabla_report_read",
              arguments: { id: "rep_" + "0".repeat(26) },
            }),
          ).toHaveProperty("error");
        }
        const builder = [
          "nabla_build_ask",
          "nabla_build_agent",
          "nabla_change_agents",
          "nabla_apps_list",
          "nabla_agent_kit",
          "nabla_skills_read",
          "nabla_skills_search",
        ];
        for (const deferred of [true, false]) {
          for (const provider of ["antigravity", "codex", "nabla-code_reviewer"]) {
            const listed = yield* listedTools(provider, deferred);
            expect(listed.tools).toEqual(expect.arrayContaining(builder));
            expect(listed.tools).toContain("nabla_report_problem");
            // Nabla itself refuses the Studio tools a read-only session may not run.
            if (!deferred) expect(listed.tools).toContain("nabla_tools_call");
            expect(listed.tools).not.toContain("nabla_memory_write");
            for (const name of Object.values(NABLA_STUDIO_SAVE_TOOLS)) {
              expect(listed.tools).not.toContain(name);
            }
          }
          for (const token of ["taskToken", "subagentToken"]) {
            const hidden = (yield* listedTools(token, deferred)).tools;
            expect(hidden).not.toContain("nabla_build_agent");
            expect(hidden).not.toContain("nabla_change_agents");
          }
          for (const name of Object.values(NABLA_STUDIO_SAVE_TOOLS)) {
            expect((yield* listedTools("orgToken", deferred)).tools).toContain(name);
            expect((yield* listedTools("subagentToken", deferred)).tools).not.toContain(name);
          }
        }

        for (const token of ["personalToken", "subagentToken", "taskToken", "outsideToken"]) {
          const names = (yield* listedTools(token)).tools;
          for (const orgName of ORG_NAMES) {
            expect(names, `${token} should hide ${orgName}`).not.toContain(orgName);
          }
        }
        // Task thread still sees non-org nabla_* tools.
        const { tools: taskTools, rpc: taskRpc } = yield* listedTools("taskToken");
        expect(taskTools).toContain("nabla_agents_list");
        expect(taskTools).toContain("nabla_teams_list");
        expect(taskTools).not.toContain("nabla_squads_list");
        expect(taskTools).not.toContain("nabla_squad_run");
        expect(taskTools).not.toContain("nabla_build_squad");

        // Outside MCP client sees Nabla memory & routine authoring tools, but not thread-only tools.
        const { tools: outsideListed, rpc: outsideRpc } = yield* listedTools("outsideToken");
        expect(outsideListed).toEqual(
          expect.arrayContaining([
            "nabla_memory_core",
            "nabla_memory_search",
            "nabla_memory_read",
            "nabla_memory_write",
            "nabla_memory_forget",
            "nabla_routines_list",
            "nabla_routine_read",
            "nabla_routine_create",
            "nabla_routine_update",
          ]),
        );
        for (const hidden of [
          ...Object.values(NABLA_STUDIO_SAVE_TOOLS),
          "nabla_agent_kit",
          "nabla_build_agent",
          "nabla_change_agents",
          "nabla_build_ask",
          "nabla_inbox_submit",
          "nabla_report_problem",
          ...REPORT_REVIEW_NAMES,
          "nabla_team_run",
          "nabla_tasks_list",
          "nabla_runs_list",
          "nabla_run_status",
          "nabla_run_cancel",
        ]) {
          expect(outsideListed, `outsideToken should hide ${hidden}`).not.toContain(hidden);
        }

        // 예전 호출이 정식 스키마를 통과하고 외부 클라이언트 제한도 그대로 적용되는지 확인한다.
        expect(
          yield* taskRpc("tools/call", { name: "nabla_squads_list", arguments: {} }),
        ).toMatchObject({ result: { structuredContent: { squads: [] } } });
        for (const name of ["nabla_team_run", "nabla_squad_run"]) {
          const call = { name, arguments: { squadId: "review", task: "Review." } };
          expect(yield* taskRpc("tools/call", call)).toMatchObject({
            result: {
              structuredContent: { requestId: "request-review", status: "pending_approval" },
            },
          });
          expect(yield* outsideRpc("tools/call", call)).toHaveProperty("error");
        }
        expect(requestedTeams).toEqual(["review", "review"]);
        expect(
          yield* sessions.takeCardResult(orgThreadId, "nabla_team_run", {
            task: "Review.",
            squadId: "review",
          }),
        ).toMatchObject({ requestId: "request-review" });
        const invalid = { teamId: "review", task: "Review.", workspace: "relative" };
        expect(
          yield* taskRpc("tools/call", { name: "nabla_team_run", arguments: invalid }),
        ).toMatchObject({ result: { isError: true } });
        expect(
          yield* sessions.takeCardResult(orgThreadId, "nabla_team_run", invalid),
        ).toBeUndefined();
        const problem = {
          kind: "bug",
          area: "chat",
          severity: "slows",
          title: "Frozen tab",
          happened: "No response.",
        };
        const reported = yield* taskRpc("tools/call", {
          name: "nabla_report_problem",
          arguments: problem,
        });
        const answer = yield* sessions.takeCardResult(orgThreadId, "nabla_report_problem", problem);
        expect(answer).toMatchObject({ report: { id: "rep_1", status: "waiting" } });
        expect(reported).toMatchObject({ result: { structuredContent: answer } });
        const deferred = yield* listedTools("taskToken", true);
        const personal = yield* listedTools("personalToken", true);
        const draft = { name: "Review", description: "Review parts", target_agent_id: "reviewer" };
        const inputs = {
          skill: { ...draft, id: "review", instructions: "Review the parts." },
          tool: { ...draft, id: "part-id", operation: "json_pointer", expression: "/id" },
        } as const;
        for (const kind of ["skill", "tool"] as const) {
          const request = Promise.withResolvers<{ name: string; arguments: unknown }>();
          const receipt = Promise.withResolvers<unknown>();
          const actions = nablaCapabilityActions({
            canWrite: () => true,
            exposed: () => new Set(personal.tools),
            saveStudio: (name, input) => {
              request.resolve({ name, arguments: input });
              return receipt.promise;
            },
            openAgent: () => {},
            apps: { catalog: { current: () => [] }, connect: async () => {} },
          });
          const name = NABLA_STUDIO_SAVE_TOOLS[kind];
          const card = actions.studio(inputs[kind]);
          expect(personal.tools.filter((tool) => tool === name)).toHaveLength(1);
          expect(card.action).toBe(NABLA_CAPABILITY_ACTIONS[name]);
          expect(card.current()).toMatchObject({ kind: kind + "_add", action: name });
          const approved = card.approve();
          const params = yield* Effect.promise(() => request.promise);
          expect(params).toEqual({ name, arguments: inputs[kind] });
          const reply = (yield* personal.rpc("tools/call", params)) as {
            result: { structuredContent: unknown };
          };
          receipt.resolve(reply.result.structuredContent);
          expect(yield* Effect.promise(() => approved)).toMatchObject({
            status: "succeeded",
            result: { agentId: "reviewer" },
          });
        }
        expect(saved).toEqual(["review", "part-id"]);
        for (const [query, name] of [
          ["nabla_squads_list", "nabla_teams_list"],
          ["nabla_squad_run", "nabla_team_run"],
          ["nabla_build_squad", "nabla_build_team"],
        ] as const) {
          const buildAlias = name === "nabla_build_team";
          if (buildAlias) {
            const denied = yield* deferred.rpc("tools/call", {
              name: "tool_search",
              arguments: { query },
            });
            expect(JSON.stringify(denied)).not.toContain(name);
          }
          const search = (yield* (buildAlias ? personal : deferred).rpc("tools/call", {
            name: "tool_search",
            arguments: { query },
          })) as { result: { structuredContent: { tools: ReadonlyArray<{ name: string }> } } };
          const names = search.result.structuredContent.tools.map((tool) => tool.name);
          expect(names[0]).toBe(name);
          expect(names).not.toContain(query);
        }

        // Initialize returns concise Nabla memory & routine instructions for external MCP clients.
        const initResponse = yield* httpClient.post("/mcp", {
          headers: {
            accept: "application/json, text/event-stream",
            authorization: "Bearer outsideToken",
          },
          body: HttpBody.text(
            `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"chatgpt","version":"1.0.0"}}}`,
            "application/json",
          ),
        });
        const initText = yield* initResponse.text;
        const initMsg = initText
          .split("\n")
          .filter((line) => line.startsWith("data: ") || line.startsWith("{"))
          .map(
            (line) =>
              JSON.parse(line.replace(/^data: /u, "")) as { result?: { instructions?: string } },
          )
          .find((message) => message.result !== undefined);
        expect(initMsg?.result?.instructions).toContain("nabla_memory_search");
        expect(initMsg?.result?.instructions).toContain("Only when memory write tools are listed");
        expect(initMsg?.result?.instructions).toContain("never in read-only or Plan sessions");
        expect(initMsg?.result?.instructions).toContain("nabla_memory_write");
        expect(initMsg?.result?.instructions).toContain("nabla_skills_search");
        expect(initMsg?.result?.instructions).toContain("nabla_routine_create");
        expect(initMsg?.result?.instructions).toContain("승인 수단이 없으면 설명만");
        expect(initMsg?.result?.instructions).toContain("build_capability");

        // Deferred tool_search hides org tools outside org threads and finds them inside org threads.
        expect((yield* listedTools("personalToken", true)).searched).not.toContain(
          "nabla_org_claims",
        );
        expect((yield* listedTools("orgToken", true)).searched).toContain("nabla_org_claims");

        // Each changing tool group invalidates the old listing before the next tools/list.
        for (const disable of [
          () => {
            reporting = false;
          },
          () => {
            reviewReports = false;
          },
        ]) {
          const names = (yield* listedTools("orgToken")).tools;
          expect(orgProbe.listed()).toEqual(new Set(names));
          disable();
          expect(orgProbe.listed()).toBeUndefined();
        }
        expect((yield* listedTools("orgToken")).tools).toContain("nabla_org_sessions");
        expect(orgProbe.listed()?.has("nabla_org_sessions")).toBe(true);
        yield* orgDirectory.replace([orgThreadId, personalThreadId]);
        expect(orgProbe.listed()?.has("nabla_org_sessions")).toBe(true);
        yield* orgDirectory.replace([personalThreadId]);
        yield* orgDirectory.replace([orgThreadId]);
        expect(orgProbe.listed()).toBeUndefined();
        expect((yield* listedTools("orgToken")).tools).toContain("nabla_org_sessions");
        yield* orgDirectory.replace([personalThreadId]);
        expect(orgProbe.listed()).toBeUndefined();
        expect((yield* listedTools("orgToken")).tools).not.toContain("nabla_org_sessions");
        expect(orgProbe.listed()?.has("nabla_org_sessions")).toBe(false);
        expect((yield* listedTools("personalToken")).tools).toEqual(
          expect.arrayContaining(ORG_NAMES),
        );
      }),
    ).pipe(Effect.provide(Layer.merge(NodeHttpServer.layerTest, McpProviderSessions.layer))),
);

it.effect(
  "narrows an OAuth client's modes to the Nabla-Engine-Mode-Limit it sends, and never widens them",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const clientToken = "client-payload.client-signature";
        const clientScope: McpInvocationContext.McpInvocationScope = {
          environmentId,
          requestNamespace: "client:linked",
          thread: undefined,
          client: { sessionId: "linked", label: "Nabla · laptop", access: "auto" },
          capabilities: new Set(["orchestration"]),
          issuedAt: 1,
        };
        // Starts a thread at the modes the gate hands it, so the outcome is those modes.
        const StartsToolkit = Toolkit.make(
          Tool.make("starts", {
            description: "Reports the modes a started thread would run with.",
            parameters: Schema.Struct({
              runtimeMode: Schema.optional(RuntimeMode),
              interactionMode: Schema.optional(ProviderInteractionMode),
            }),
            success: Schema.Struct({ modes: Schema.String }),
            failure: OrchestratorMcpFailure,
            failureMode: "return",
            dependencies: [
              McpInvocationContext.McpInvocationContext,
              ThreadManagementService.ThreadManagementService,
            ],
          }),
        );
        const serverLayer = McpHttpServer.layerMcpTransport(
          McpHttpServer.toolkitRegistration(
            StartsToolkit,
            McpToolAccess.toLayer(StartsToolkit, {
              starts: McpToolAccess.startsThreads(
                (input) => input,
                (_, modes) =>
                  Effect.succeed({ modes: `${modes.runtimeMode}/${modes.interactionMode}` }),
                "stamped",
              ),
            }),
          ),
        ).pipe(
          Layer.provide(ServerSettings.layerTest()),
          Layer.provide(McpToolAccessTestkit.liveThreadsLayer),
          Layer.provide(
            Layer.mock(McpSessionRegistry.McpSessionRegistry)({
              resolve: () => Effect.undefined,
            }),
          ),
          Layer.provide(
            Layer.succeed(McpHttpServer.McpClientAuthenticator, {
              authenticate: (request) =>
                Effect.succeed(
                  request.headers.authorization === `Bearer ${clientToken}`
                    ? clientScope
                    : undefined,
                ),
            }),
          ),
        );
        yield* HttpRouter.serve(serverLayer, { disableListenLog: true, disableLogger: true }).pipe(
          Layer.build,
        );
        const httpClient = yield* HttpClient.HttpClient;
        const decodeOutcome = Schema.decodeUnknownEffect(
          Schema.fromJsonString(
            Schema.Struct({
              result: Schema.Struct({
                content: Schema.Array(Schema.Struct({ text: Schema.String })),
              }),
            }),
          ),
        );
        const decodeText = Schema.decodeUnknownEffect(
          Schema.fromJsonString(
            Schema.Union([
              Schema.Struct({ modes: Schema.String }),
              Schema.Struct({ code: Schema.String }),
            ]),
          ),
        );
        /** Starts a thread as the client, with `limit` as Nabla-Engine-Mode-Limit; the HTTP status or the outcome. */
        const start = (limit: string | undefined, args: Record<string, string> = {}) =>
          Effect.gen(function* () {
            const headers = {
              accept: "application/json, text/event-stream",
              authorization: `Bearer ${clientToken}`,
              ...(limit === undefined ? {} : { "nabla-engine-mode-limit": limit }),
            };
            const initialize = yield* httpClient.post("/mcp", {
              headers,
              body: HttpBody.text(
                `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1.0.0"}}}`,
                "application/json",
              ),
            });
            if (initialize.status !== 200) return initialize.status;
            const response = yield* httpClient.post("/mcp", {
              headers: {
                ...headers,
                "mcp-session-id": initialize.headers["mcp-session-id"]!,
                "mcp-protocol-version": "2025-06-18",
              },
              body: HttpBody.text(
                JSON.stringify({
                  jsonrpc: "2.0",
                  id: 2,
                  method: "tools/call",
                  params: { name: "starts", arguments: args },
                }),
                "application/json",
              ),
            });
            const body = yield* decodeOutcome(yield* response.text);
            const outcome = yield* decodeText(
              body.result.content.map((part) => part.text).join(""),
            );
            return "code" in outcome ? outcome.code : outcome.modes;
          });

        // Approved for auto: without the header the client keeps its ceiling.
        expect(yield* start(undefined)).toBe("auto/default");
        // The header narrows both modes, and asking above it is refused.
        expect(yield* start("approval-required/plan")).toBe("approval-required/plan");
        expect(yield* start("approval-required/plan", { runtimeMode: "auto" })).toBe(
          "runtime_mode_escalation_denied",
        );
        expect(yield* start("auto-accept-edits/plan", { interactionMode: "default" })).toBe(
          "interaction_mode_escalation_denied",
        );
        // A broader header changes nothing: the approved ceiling still holds.
        expect(yield* start("full-access/default")).toBe("auto/default");
        expect(yield* start("full-access/default", { runtimeMode: "full-access" })).toBe(
          "runtime_mode_escalation_denied",
        );
        // A malformed header is refused before anything runs.
        expect(yield* start("auto")).toBe(400);
        expect(yield* start("auto/default/extra")).toBe(400);
        expect(yield* start("root/default")).toBe(400);
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("lists optional tools to a deferring client only after tool_search loads them", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const scopeFor = (token: string): McpInvocationContext.McpThreadInvocationScope => ({
        environmentId,
        requestNamespace: token,
        thread: {
          threadId: ThreadId.make(`thread-${token}`),
          providerSessionId: token,
          providerInstanceId: ProviderInstanceId.make("copilot"),
        },
        client: undefined,
        capabilities: new Set(
          token === "nablaToken" ? ["orchestration", "nabla"] : ["orchestration"],
        ),
        issuedAt: 1,
      });
      const scopes = new Map([
        ["deferringToken", scopeFor("deferringToken")],
        ["otherToken", scopeFor("otherToken")],
        ["nablaToken", scopeFor("nablaToken")],
      ]);
      const tool = (name: string, description: string) =>
        Tool.make(name, {
          description,
          success: Schema.Struct({}),
          failure: OrchestratorMcpFailure,
          failureMode: "return",
        });
      const OptionalToolkit = Toolkit.make(
        tool("delegate_task", "Delegates a task."),
        tool("preview_open", "Opens a browser preview."),
        tool("schedule_task", "Schedules a task."),
        tool("nabla_memory_core", "Reads Nabla core memory."),
        tool("nabla_memory_write", "Writes Nabla memory."),
        tool("nabla_skills_search", "Searches Nabla skills."),
        tool("nabla_skills_read", "Reads a Nabla skill."),
      );
      const reads = McpToolAccess.reads(() => Effect.succeed({}));
      const serverLayer = McpHttpServer.layerMcpTransport(
        Layer.mergeAll(
          McpHttpServer.toolkitRegistration(
            OptionalToolkit,
            McpToolAccess.toLayer(OptionalToolkit, {
              delegate_task: reads,
              preview_open: reads,
              schedule_task: reads,
              nabla_memory_core: reads,
              nabla_memory_write: reads,
              nabla_skills_search: reads,
              nabla_skills_read: reads,
            }),
          ),
          McpHttpServer.layerToolSearch,
        ),
      ).pipe(
        Layer.provide(ServerSettings.layerTest()),
        Layer.provide(McpToolAccessTestkit.liveThreadsLayer),
        Layer.provide(
          Layer.mock(McpSessionRegistry.McpSessionRegistry)({
            resolve: (token) => Effect.succeed(scopes.get(token)),
          }),
        ),
      );
      yield* HttpRouter.serve(serverLayer, { disableListenLog: true, disableLogger: true }).pipe(
        Layer.build,
      );
      const httpClient = yield* HttpClient.HttpClient;
      const session = (token: string, deferred: boolean) =>
        Effect.gen(function* () {
          const headers = {
            accept: "application/json, text/event-stream",
            authorization: `Bearer ${token}`,
            ...(deferred ? { "nabla-engine-tool-exposure": "deferred" } : {}),
          };
          const initialize = yield* httpClient.post("/mcp", {
            headers,
            body: HttpBody.text(
              `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1.0.0"}}}`,
              "application/json",
            ),
          });
          const rpc = (method: string, params: object) =>
            httpClient
              .post("/mcp", {
                headers: {
                  ...headers,
                  "mcp-session-id": initialize.headers["mcp-session-id"]!,
                  "mcp-protocol-version": "2025-06-18",
                },
                body: HttpBody.text(
                  JSON.stringify({ jsonrpc: "2.0", id: 2, method, params }),
                  "application/json",
                ),
              })
              .pipe(
                Effect.flatMap((response) => response.text),
                // tool_search answers over SSE, after its list_changed notification.
                Effect.map((text): unknown =>
                  text
                    .split("\n")
                    .filter((line) => line.startsWith("data: ") || line.startsWith("{"))
                    .map((line) => JSON.parse(line.replace(/^data: /u, "")) as { id?: number })
                    .find((message) => message.id === 2),
                ),
              );
          return {
            listed: rpc("tools/list", {}).pipe(
              Effect.map((body) =>
                (body as { result: { tools: ReadonlyArray<{ name: string }> } }).result.tools
                  .map((listed) => listed.name)
                  .sort(),
              ),
            ),
            call: (name: string, args: object) =>
              rpc("tools/call", { name, arguments: args }).pipe(
                Effect.map((body) => (body as { result: { structuredContent?: unknown } }).result),
              ),
          };
        });

      const deferring = yield* session("deferringToken", true);
      const other = yield* session("otherToken", false);
      const unlinked = yield* session("nablaToken", true);
      // Nabla: this server is not linked to Nabla, so no client lists or finds the memory tools,
      // not even a session holding `nabla`.
      expect(yield* deferring.listed).toEqual(["delegate_task", "tool_search"]);
      expect(yield* other.listed).toEqual(["delegate_task", "preview_open", "schedule_task"]);
      expect(yield* unlinked.listed).toEqual(["delegate_task", "tool_search"]);
      for (const searching of [deferring, unlinked]) {
        expect(
          (yield* searching.call("tool_search", { query: "memory" })).structuredContent,
        ).toEqual({ tools: [] });
        expect(
          (yield* searching.call("tool_search", { query: "skills" })).structuredContent,
        ).toEqual({ tools: [] });
      }
      expect((yield* deferring.call("schedule_task", {})).structuredContent).toEqual({});

      expect(
        (yield* deferring.call("tool_search", { query: "browser" })).structuredContent,
      ).toEqual({ tools: [{ name: "preview_open", description: "Opens a browser preview." }] });
      expect(yield* deferring.listed).toEqual(["delegate_task", "preview_open", "tool_search"]);
      expect((yield* deferring.call("preview_open", {})).structuredContent).toEqual({});
      expect(yield* other.listed).toEqual(["delegate_task", "preview_open", "schedule_task"]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

const exposure = it.effect.each(["allowed", "connect-off", "mode-capped"] as const);
exposure("filters deferred tools and delegated engine actions (%s)", (policy) =>
  Effect.scoped(
    Effect.gen(function* () {
      const scopeFor = (
        token: string,
        options?: { readonly nablaMemoryReadOnly?: boolean },
      ): McpInvocationContext.McpThreadInvocationScope => ({
        environmentId,
        requestNamespace: token,
        thread: {
          threadId: ThreadId.make(`thread-${token}`),
          providerSessionId: token,
          providerInstanceId: ProviderInstanceId.make("claudeAgent"),
          ...(options?.nablaMemoryReadOnly === true ? { nablaMemoryReadOnly: true } : {}),
        },
        client: undefined,
        // A delegated task's thread (interface 6a).
        capabilities: new Set(["nabla"]),
        issuedAt: 1,
      });
      const oauthScope: McpInvocationContext.McpInvocationScope = {
        environmentId,
        requestNamespace: "client:read-only",
        thread: undefined,
        client: { sessionId: "read-only", label: "Read-only client", access: "read-only" },
        capabilities: new Set(["orchestration"]),
        issuedAt: 1,
      };
      const oauthNablaReadOnlyScope: McpInvocationContext.McpInvocationScope = {
        environmentId,
        requestNamespace: "client:nabla-read-only",
        thread: undefined,
        client: { sessionId: "nabla-ro", label: "Read-only Nabla client", access: "read-only" },
        capabilities: new Set(["nabla"]),
        issuedAt: 1,
      };
      const oauthToken = "oauth-payload.oauth-signature";
      const oauthNablaReadOnlyToken = "oauth-nabla-ro.signature";
      const supervisedToken = "supervised.signature";
      const relayReadToken = "relay-read.signature";
      const supervisedScope: McpInvocationContext.McpInvocationScope = {
        ...oauthScope,
        requestNamespace: "client:supervised",
        capabilities: new Set(["orchestration", "nabla"]),
        client: {
          sessionId: "supervised",
          label: "Remote",
          access: "approval-required",
          relayed: true,
        },
      };
      const scopes = new Map([
        ["taskToken", scopeFor("taskToken")],
        ["readOnlyTaskToken", scopeFor("readOnlyTaskToken", { nablaMemoryReadOnly: true })],
        [
          "workflowToken",
          {
            ...scopeFor("workflowToken"),
            capabilities: new Set(["orchestration", "nabla"] as const),
          },
        ],
        [
          "actionToken",
          {
            ...scopeFor("actionToken"),
            capabilities: new Set(["orchestration", "pull-requests"] as const),
          },
        ],
      ]);
      let fullAccess = true;
      const tool = (name: string, description: string) =>
        Tool.make(name, {
          description,
          success: Schema.Struct({}),
          failure: OrchestratorMcpFailure,
          failureMode: "return",
        });
      const OptionalToolkit = Toolkit.make(
        tool("delegate_task", "Delegates a task."),
        tool("preview_open", "Opens a browser preview."),
        tool("nabla_skills_search", "Searches Nabla skills."),
        tool("nabla_skills_read", "Reads a Nabla skill."),
        tool("nabla_teams_list", "Lists Nabla teams from the browser."),
        tool("engine_thread_list", "Lists threads."),
        tool("engine_thread_send", "Sends a message."),
        tool("engine_pending_request", "Answers a request."),
        tool("terminal_write", "Writes input."),
        tool("device_click", "Clicks."),
        tool("nabla_memory_search", "Searches Nabla memory."),
        tool("nabla_memory_write", "Writes Nabla memory."),
        tool("nabla_memory_forget", "Forgets Nabla memory."),
      );
      const reads = McpToolAccess.reads(() => Effect.succeed({}));
      const serverLayer = McpHttpServer.layerMcpTransport(
        Layer.mergeAll(
          McpHttpServer.toolkitRegistration(
            OptionalToolkit,
            McpToolAccess.toLayer(OptionalToolkit, {
              delegate_task: reads,
              preview_open: reads,
              nabla_skills_search: reads,
              nabla_skills_read: reads,
              nabla_teams_list: reads,
              engine_thread_list: reads,
              engine_thread_send: reads,
              engine_pending_request: reads,
              terminal_write: reads,
              device_click: reads,
              nabla_memory_search: reads,
              nabla_memory_write: reads,
              nabla_memory_forget: reads,
            }),
          ),
          McpHttpServer.toolkitRegistration(ActionToolkit, ActionHandlers.layer).pipe(
            Layer.provide(
              Layer.mergeAll(
                Layer.mock(ProjectService.ProjectService)({}),
                Layer.mock(PullRequestService.PullRequestService)({}),
                Layer.mock(Orchestrator.OrchestratorV2)({}),
                Layer.mock(ProcessRunner)({}),
                Layer.mock(EnvironmentAuth.EnvironmentAuth)({}),
                Layer.mock(NablaAgentDirectory.NablaAgentDirectory)({}),
                Layer.mock(NablaControlPlane.NablaControlPlane)({}),
                Layer.mock(ActionStore)({}),
                Layer.mock(NablaAgentOverlayResolver)({
                  threadServers: (_thread, _instance, change) =>
                    Effect.succeed({ trusted: { enabled: change?.enabled ?? true } }),
                }),
                NodeCrypto.layer,
              ),
            ),
          ),
          McpHttpServer.layerToolSearch,
        ),
      ).pipe(
        Layer.provide(
          Layer.succeed(
            NablaConfig.NablaConfig,
            NablaConfig.NablaConfig.of({
              configured: true,
              controlPlaneUrl: "http://127.0.0.1:8000",
              connectionId: "chat-engine",
              connectionKeyFile: "connection.key",
              agentPollInterval: Duration.seconds(10),
              embedSecretFile: undefined,
              frameAncestors: [],
              engineInstance: undefined,
            }),
          ),
        ),
        Layer.provide(
          ServerSettings.layerTest(
            undefined,
            policy === "mode-capped"
              ? {
                  organization: "Example",
                  lockedSettings: [],
                  limits: { maxRuntimeMode: "approval-required" },
                }
              : undefined,
          ),
        ),
        Layer.provide(
          Layer.mock(ThreadManagementService.ThreadManagementService)({
            getThreadShell: (id) =>
              Effect.succeed({
                ...McpToolAccessTestkit.liveThreadShell(id, {
                  runtimeMode: fullAccess ? "full-access" : "approval-required",
                }),
                providerInstanceId: ProviderInstanceId.make("claudeAgent"),
              }),
          }),
        ),
        Layer.provide(
          Layer.mock(McpSessionRegistry.McpSessionRegistry)({
            resolve: (token) => Effect.succeed(scopes.get(token)),
          }),
        ),
        Layer.provide(
          Layer.succeed(McpHttpServer.McpClientAuthenticator, {
            authenticate: (request) =>
              Effect.succeed(
                request.headers.authorization === `Bearer ${oauthToken}`
                  ? oauthScope
                  : request.headers.authorization === `Bearer ${oauthNablaReadOnlyToken}`
                    ? oauthNablaReadOnlyScope
                    : request.headers.authorization === `Bearer ${supervisedToken}`
                      ? supervisedScope
                      : request.headers.authorization === `Bearer ${relayReadToken}`
                        ? {
                            ...supervisedScope,
                            client: {
                              ...supervisedScope.client!,
                              access: "read-only",
                              sessionId: "relay-read",
                            },
                          }
                        : undefined,
              ),
          }),
        ),
        Layer.provide(
          Layer.mock(ServerEnvironment.ServerEnvironment)({
            getEnvironmentId: Effect.succeed(environmentId),
          }),
        ),
        Layer.provide(NablaRemoteAccess.layerGate),
        Layer.provide(
          ManagedPolicy.layerTest(
            policy === "connect-off"
              ? {
                  schemaVersion: 1,
                  organization: "Example",
                  limits: { connect: false },
                }
              : undefined,
          ),
        ),
        Layer.provide(
          Layer.mock(NablaRemoteAccess.NablaRemoteAccess)({
            access: undefined,
            classify: (req) =>
              Effect.succeed({
                mode: req.headers["x-nabla-connect-tunnel"]
                  ? ("connect_tunneled" as const)
                  : ("direct_local" as const),
                refusal: undefined,
              }),
          }),
        ),
      );
      yield* HttpRouter.serve(serverLayer, { disableListenLog: true, disableLogger: true }).pipe(
        Layer.build,
      );
      const httpClient = yield* HttpClient.HttpClient;
      const session = (token: string, deferred: boolean) =>
        Effect.gen(function* () {
          const headers = {
            accept: "application/json, text/event-stream",
            authorization: `Bearer ${token}`,
            ...(deferred ? { "nabla-engine-tool-exposure": "deferred" } : {}),
          };
          const initialize = yield* httpClient.post("/mcp", {
            headers,
            body: HttpBody.text(
              `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1.0.0"}}}`,
              "application/json",
            ),
          });
          const rpc = (method: string, params: object) =>
            httpClient
              .post("/mcp", {
                headers: {
                  ...headers,
                  "mcp-session-id": initialize.headers["mcp-session-id"]!,
                  "mcp-protocol-version": "2025-06-18",
                },
                body: HttpBody.text(
                  JSON.stringify({ jsonrpc: "2.0", id: 2, method, params }),
                  "application/json",
                ),
              })
              .pipe(
                Effect.flatMap((response) => response.text),
                // tool_search answers over SSE, after its list_changed notification.
                Effect.map((text): unknown =>
                  text
                    .split("\n")
                    .filter((line) => line.startsWith("data: ") || line.startsWith("{"))
                    .map((line) => JSON.parse(line.replace(/^data: /u, "")) as { id?: number })
                    .find((message) => message.id === 2),
                ),
              );
          return {
            initializeInstructions: initialize.text.pipe(
              Effect.map(
                (text) =>
                  text
                    .split("\n")
                    .filter((line) => line.startsWith("data: ") || line.startsWith("{"))
                    .map(
                      (line) =>
                        JSON.parse(line.replace(/^data: /u, "")) as {
                          result?: { instructions?: string };
                        },
                    )
                    .find((message) => message.result !== undefined)?.result?.instructions ?? "",
              ),
            ),
            listed: rpc("tools/list", {}).pipe(
              Effect.map((body) =>
                (body as { result: { tools: ReadonlyArray<{ name: string }> } }).result.tools
                  .map((listed) => listed.name)
                  .sort(),
              ),
            ),
            call: (name: string, args: object) =>
              rpc("tools/call", { name, arguments: args }).pipe(
                Effect.map((body) => (body as { result: { structuredContent?: unknown } }).result),
              ),
          };
        });

      const direct = yield* session("actionToken", false);
      const deferred = yield* session("actionToken", true);
      const findMerge = deferred.call("tool_search", { query: "pull_request_merge" });
      expect(yield* direct.listed).toContain("pull_request_merge");
      expect((yield* findMerge).structuredContent).toMatchObject({
        tools: [{ name: "pull_request_merge" }],
      });
      expect(yield* deferred.listed).toContain("pull_request_merge");
      const workflow = yield* session("workflowToken", false);
      const legacyWorkflow = `${LEGACY_ENGINE_TOOL_PREFIX}workflow`;
      const legacyRead = `${LEGACY_ENGINE_TOOL_PREFIX}mcp_servers_read`;
      const legacyUpdate = `${LEGACY_ENGINE_TOOL_PREFIX}mcp_server_update`;
      const grant = {
        link: "a".repeat(64),
        thread: threadId,
        operations: ["engine_mcp_servers_read", "pull_request_merge", "terminal_write"],
        deadline: (yield* Clock.currentTimeMillis) / 1000 + 18,
      };
      const delegated = (name?: string, tunnel = true, auth = "delegated") => {
        const method = name ? "tools/call" : "tools/list";
        return httpClient.post("/mcp", {
          headers: {
            authorization: `Bearer ${auth}`,
            accept: "application/json, text/event-stream",
            "mcp-protocol-version": "2026-07-28",
            "mcp-method": method,
            ...(name ? { "mcp-name": name } : {}),
            ...(tunnel ? { "x-nabla-connect-tunnel": "probe" } : {}),
            "x-nabla-connect-mcp-base": `https://connect.example/v1/devices/dev_${"b".repeat(26)}/engine`,
            "x-nabla-engine-grant": base64UrlEncode(JSON.stringify(grant)),
          },
          body: HttpBody.text(
            JSON.stringify({
              jsonrpc: "2.0",
              id: 1,
              method,
              params: {
                ...(name ? { name, arguments: {} } : {}),
                _meta: {
                  "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                  "io.modelcontextprotocol/clientCapabilities": {},
                  "io.modelcontextprotocol/clientInfo": { name: "Nabla Connect", version: "1" },
                },
              },
            }),
            "application/json",
          ),
        });
      };
      const grantResult = (name?: string) =>
        delegated(name).pipe(
          Effect.flatMap((response) => response.json),
          Effect.map((body) => (body as { result?: unknown }).result),
        );
      expect((yield* delegated(undefined, false)).status).toBe(403);
      expect((yield* delegated(undefined, true, oauthToken)).status).toBe(403);
      if (policy !== "allowed") {
        expect((yield* delegated()).status).toBe(403);
        expect((yield* delegated("engine_mcp_servers_read")).status).toBe(403);
        return;
      }
      const now = (yield* Clock.currentTimeMillis) / 1000;
      for (const deadline of [now - 1, now, now + 25]) {
        grant.deadline = deadline;
        expect((yield* delegated()).status).toBe(403);
        expect((yield* delegated("engine_mcp_servers_read")).status).toBe(403);
      }
      grant.deadline = now + 24;
      expect(yield* grantResult()).toMatchObject({ tools: [{ name: "engine_mcp_servers_read" }] });
      expect(yield* grantResult("engine_mcp_servers_read")).toMatchObject({
        structuredContent: {
          servers: { trusted: { enabled: true } },
        },
      });
      for (const forbidden of [
        legacyRead,
        "pull_request_merge",
        "terminal_write",
        "preview_open",
        "engine_mcp_server_update",
      ]) {
        expect(yield* grantResult(forbidden)).toBeUndefined();
      }
      const listed = yield* workflow.listed;
      expect(listed).toContain("engine_workflow");
      expect(listed).toContain("engine_mcp_servers_read");
      expect(listed).toContain("engine_mcp_server_update");
      expect(listed).not.toContain("pull_request_merge");
      expect(listed.some((name) => name.startsWith(LEGACY_ENGINE_TOOL_PREFIX))).toBe(false);
      expect(
        (yield* deferred.call("tool_search", { query: legacyRead })).structuredContent,
      ).toMatchObject({ tools: [{ name: "engine_mcp_servers_read" }] });
      expect(yield* deferred.listed).not.toContain(legacyRead);
      expect((yield* deferred.call(legacyRead, {})).structuredContent).toEqual({
        servers: { trusted: { enabled: true } },
      });
      const update = { name: "trusted", server: { enabled: false } };
      expect((yield* direct.call(legacyUpdate, update)).structuredContent).toEqual({
        servers: { trusted: { enabled: false } },
      });
      expect((yield* workflow.call(legacyWorkflow, { action: "hooks" })).structuredContent).toEqual(
        { hooks: [] },
      );
      expect(yield* direct.call(legacyWorkflow, { action: "hooks" })).toBeUndefined();
      expect(yield* direct.call(legacyUpdate, { ...update, extra: true })).toBeUndefined();
      fullAccess = false;
      expect(yield* grantResult()).toMatchObject({ tools: [] });
      expect(yield* grantResult("engine_mcp_servers_read")).toMatchObject({ isError: true });
      expect(yield* direct.call(legacyUpdate, update)).toMatchObject({ isError: true });
      expect(yield* direct.listed).not.toContain("pull_request_merge");
      expect(yield* deferred.listed).not.toContain("pull_request_merge");
      expect((yield* findMerge).structuredContent).toEqual({ tools: [] });

      const task = yield* session("taskToken", true);
      const readOnlyTaskDeferred = yield* session("readOnlyTaskToken", true);
      const readOnlyTaskDirect = yield* session("readOnlyTaskToken", false);
      const oauth = yield* session(oauthToken, false);
      expect(yield* oauth.call(legacyRead, {})).toBeUndefined();
      const oauthNablaReadOnly = yield* session(oauthNablaReadOnlyToken, false);
      // On a server linked to Nabla, a writable session holding `nabla` lists Universal Memory and
      // Skills read tools up front, while read-only sessions hide write/forget tools from both
      // direct and deferred discovery and tool_search, and clients without `nabla` list none.
      expect(yield* task.listed).toEqual([
        "nabla_memory_forget",
        "nabla_memory_search",
        "nabla_memory_write",
        "nabla_skills_read",
        "nabla_skills_search",
        "tool_search",
      ]);
      expect(yield* readOnlyTaskDeferred.listed).toEqual([
        "nabla_memory_search",
        "nabla_skills_read",
        "nabla_skills_search",
        "tool_search",
      ]);
      expect(yield* readOnlyTaskDirect.listed).toEqual([
        "nabla_memory_search",
        "nabla_skills_read",
        "nabla_skills_search",
        "nabla_teams_list",
      ]);
      expect(
        (yield* readOnlyTaskDeferred.call("tool_search", { query: "write forget memory" }))
          .structuredContent,
      ).toEqual({
        tools: [{ name: "nabla_memory_search", description: "Searches Nabla memory." }],
      });
      expect(yield* oauth.listed).toEqual([
        "delegate_task",
        "engine_pending_request",
        "engine_thread_list",
        "engine_thread_send",
        "nabla_teams_list",
      ]);
      const relayRead = yield* session(relayReadToken, false);
      expect(yield* relayRead.listed).toEqual([
        "engine_thread_list",
        "nabla_memory_search",
        "nabla_skills_read",
        "nabla_skills_search",
      ]);
      expect(yield* relayRead.call("engine_thread_send", {})).toBeUndefined();
      const supervised = yield* session(supervisedToken, false);
      expect(yield* supervised.listed).toEqual([
        "engine_thread_list",
        "engine_thread_send",
        "nabla_memory_search",
        "nabla_skills_read",
        "nabla_skills_search",
      ]);
      expect((yield* supervised.call("engine_thread_send", {})).structuredContent).toEqual({});
      for (const forbidden of [
        "preview_open",
        "device_click",
        "terminal_write",
        "engine_pending_request",
        "pull_request_merge",
        "nabla_memory_write",
        "nabla_memory_forget",
      ]) {
        expect(yield* supervised.call(forbidden, {}), forbidden).toBeUndefined();
      }
      expect(yield* oauth.call("preview_open", {})).toBeUndefined();
      expect(yield* oauthNablaReadOnly.call("nabla_memory_write", {})).toBeUndefined();
      expect(yield* readOnlyTaskDirect.call("delegate_task", {})).toBeUndefined();
      expect(yield* oauthNablaReadOnly.listed).toEqual([
        "nabla_memory_search",
        "nabla_skills_read",
        "nabla_skills_search",
        "nabla_teams_list",
      ]);
      // Initialize instructions never unconditionally instruct read-only sessions to write memory.
      for (const instructions of [
        yield* task.initializeInstructions,
        yield* readOnlyTaskDeferred.initializeInstructions,
      ]) {
        expect(instructions).toContain("Only when memory write tools are listed");
        expect(instructions).toContain("never in read-only or Plan sessions");
      }
      // preview_open matches "browser" too, but the task thread may not list it.
      expect((yield* task.call("tool_search", { query: "browser" })).structuredContent).toEqual({
        tools: [{ name: "nabla_teams_list", description: "Lists Nabla teams from the browser." }],
      });
      expect(yield* task.listed).toEqual([
        "nabla_memory_forget",
        "nabla_memory_search",
        "nabla_memory_write",
        "nabla_skills_read",
        "nabla_skills_search",
        "nabla_teams_list",
        "tool_search",
      ]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "updates an existing MCP session's memory discovery in both directions and dispatches list_changed callbacks on access flips",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const threadId = ThreadId.make("thread-live-mcp-flip");
        // Callback-dispatch spy (McpServer.layerHttp returns 405 on GET /mcp, so this checks
        // registry callback dispatch on flips rather than out-of-band HTTP SSE wire delivery).
        const announcements: Array<number> = [];
        const registry = yield* McpSessionRegistry.__testing.make().pipe(
          Effect.provide(
            Layer.mergeAll(
              Layer.succeed(
                ServerEnvironment.ServerEnvironment,
                ServerEnvironment.ServerEnvironment.of({
                  getEnvironmentId: Effect.succeed(EnvironmentId.make("env-live-mcp-flip")),
                  getDescriptor: Effect.die("unused"),
                }),
              ),
              NodeServices.layer,
              NodeCrypto.layer,
            ),
          ),
        );
        yield* registry.registerListChangedAnnouncer!(() =>
          Effect.sync(() => {
            announcements.push(announcements.length + 1);
          }),
        );
        const OptionalToolkit = Toolkit.make(
          Tool.make("nabla_memory_search", { description: "Searches Nabla memory." }),
          Tool.make("nabla_memory_write", { description: "Saves Nabla memory." }),
          Tool.make("nabla_memory_forget", { description: "Deletes Nabla memory." }),
          Tool.make("nabla_skills_save", { description: "Saves a skill." }),
          Tool.make("nabla_tools_save", { description: "Saves a tool." }),
          Tool.make("nabla_skills_search", { description: "Searches Nabla skills." }),
          Tool.make("nabla_skills_read", { description: "Reads a Nabla skill." }),
        );
        const reads = McpToolAccess.reads(() => Effect.void);
        const serverLayer = McpHttpServer.layerMcpTransport(
          Layer.mergeAll(
            McpHttpServer.toolkitRegistration(
              OptionalToolkit,
              McpToolAccess.toLayer(OptionalToolkit, {
                nabla_memory_search: reads,
                nabla_memory_write: reads,
                nabla_memory_forget: reads,
                nabla_skills_save: reads,
                nabla_tools_save: reads,
                nabla_skills_search: reads,
                nabla_skills_read: reads,
              }),
            ),
            McpHttpServer.layerToolSearch,
          ),
        ).pipe(
          Layer.provide(
            Layer.succeed(
              NablaConfig.NablaConfig,
              NablaConfig.NablaConfig.of({
                configured: true,
                controlPlaneUrl: "http://127.0.0.1:8000",
                connectionId: "chat-engine",
                connectionKeyFile: "connection.key",
                agentPollInterval: Duration.seconds(10),
                embedSecretFile: undefined,
                frameAncestors: [],
                engineInstance: undefined,
              }),
            ),
          ),
          Layer.provide(ServerSettings.layerTest()),
          Layer.provide(McpToolAccessTestkit.liveThreadsLayer),
          Layer.provide(Layer.succeed(McpSessionRegistry.McpSessionRegistry, registry)),
        );
        yield* HttpRouter.serve(serverLayer, { disableListenLog: true, disableLogger: true }).pipe(
          Layer.build,
        );
        const httpClient = yield* HttpClient.HttpClient;
        const issued = yield* registry.issue({
          threadId,
          providerInstanceId: ProviderInstanceId.make("codex"),
          capabilities: new Set(["nabla"]),
          exactCapabilities: true,
          nablaMemoryReadOnly: false,
        });
        const connect = Effect.fnUntraced(function* (credential: typeof issued, deferred: boolean) {
          const baseHeaders = {
            authorization: credential.config.authorizationHeader,
            accept: "application/json, text/event-stream",
            ...(deferred ? { "nabla-engine-tool-exposure": "deferred" } : {}),
          };
          const initRes = yield* httpClient.post("/mcp", {
            headers: baseHeaders,
            body: HttpBody.text(
              `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1.0.0"}}}`,
              "application/json",
            ),
          });
          const sessionId = initRes.headers["mcp-session-id"]!;
          const rpc = (method: string, params: object) =>
            httpClient
              .post("/mcp", {
                headers: {
                  ...baseHeaders,
                  "mcp-session-id": sessionId,
                  "mcp-protocol-version": "2025-06-18",
                },
                body: HttpBody.text(
                  JSON.stringify({ jsonrpc: "2.0", id: 2, method, params }),
                  "application/json",
                ),
              })
              .pipe(
                Effect.flatMap((response) => response.text),
                Effect.map((text): unknown =>
                  text
                    .split("\n")
                    .filter((line) => line.startsWith("data: ") || line.startsWith("{"))
                    .map((line) => JSON.parse(line.replace(/^data: /u, "")) as { id?: number })
                    .find((message) => message.id === 2),
                ),
              );
          return rpc;
        });
        const rpc = yield* connect(issued, true);
        const listNames = (call = rpc) =>
          call("tools/list", {}).pipe(
            Effect.map((body) =>
              (body as { result: { tools: ReadonlyArray<{ name: string }> } }).result.tools
                .map((listed) => listed.name)
                .sort(),
            ),
          );
        const searchWrite = () =>
          rpc("tools/call", {
            name: "tool_search",
            arguments: { query: "write forget memory" },
          }).pipe(
            Effect.map(
              (body) =>
                (body as { result: { structuredContent?: unknown } }).result.structuredContent,
            ),
          );

        const fs = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const profile = yield* fs.realPath(yield* fs.makeTempDirectoryScoped());
        const folder = path.join(profile, "antigravity-acp", "mcp", "nabla-engine");
        yield* fs.makeDirectory(folder, { recursive: true });
        const writes = [
          "nabla_memory_write",
          "nabla_memory_forget",
          "nabla_skills_save",
          "nabla_tools_save",
        ];
        for (const name of writes) yield* fs.writeFileString(path.join(folder, name + ".json"), "");
        const unaskedWrites = (credential = issued) =>
          writes.filter((name) => {
            const file = path.join(folder, name + ".json");
            return antigravityRunsUnasked(
              {
                sessionId: "native-session",
                options: [],
                toolCall: {
                  toolCallId: "read-description",
                  name: "read_file",
                  kind: "read",
                  locations: [{ path: file }],
                  rawInput: { Path: file },
                },
              },
              profile,
              credential.config.listedTools?.(),
            );
          });

        // Initially writable
        expect(yield* listNames()).toEqual([
          "nabla_memory_forget",
          "nabla_memory_search",
          "nabla_memory_write",
          "nabla_skills_read",
          "nabla_skills_save",
          "nabla_skills_search",
          "nabla_tools_save",
          "tool_search",
        ]);
        expect(unaskedWrites()).toEqual(writes);

        // Another session shares the files, but gets its own non-deferred listing.
        const other = yield* registry.issue({
          threadId: ThreadId.make("thread-other-profile-user"),
          providerInstanceId: issued.config.providerInstanceId,
          capabilities: new Set(["nabla"]),
          exactCapabilities: true,
          nablaMemoryReadOnly: true,
        });
        const otherRpc = yield* connect(other, false);
        expect(other.config.listedTools?.()).toBeUndefined();
        expect(unaskedWrites(other)).toEqual([]);
        const otherNames = yield* listNames(otherRpc);
        expect(otherNames).toContain("nabla_memory_search");
        expect(otherNames).not.toContain("tool_search");
        expect(other.config.listedTools?.()).toEqual(new Set(otherNames));
        expect(unaskedWrites(other)).toEqual([]);
        expect(unaskedWrites()).toEqual(writes);

        // The newer protocol lists without an initialized session, and its answer counts too.
        const stateless = yield* registry.issue({
          threadId: ThreadId.make("thread-newer-protocol"),
          providerInstanceId: issued.config.providerInstanceId,
          capabilities: new Set(["nabla"]),
          exactCapabilities: true,
          nablaMemoryReadOnly: true,
        });
        yield* httpClient
          .post("/mcp", {
            headers: {
              authorization: stateless.config.authorizationHeader,
              accept: "application/json, text/event-stream",
              "mcp-protocol-version": "2026-07-28",
              "mcp-method": "tools/list",
            },
            body: HttpBody.text(
              JSON.stringify({
                jsonrpc: "2.0",
                id: 1,
                method: "tools/list",
                params: {
                  _meta: {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                    "io.modelcontextprotocol/clientInfo": { name: "probe", version: "1.0.0" },
                  },
                },
              }),
              "application/json",
            ),
          })
          .pipe(Effect.flatMap((response) => response.text));
        expect(stateless.config.listedTools?.()).toEqual(new Set(otherNames));

        // Writable -> read-only on the SAME initialized session
        expect(yield* registry.setNablaMemoryReadOnly!(threadId, true)).toBe(true);
        expect(announcements).toEqual([1]);
        expect(issued.config.listedTools?.()).toBeUndefined();
        expect(yield* listNames()).toEqual([
          "nabla_memory_search",
          "nabla_skills_read",
          "nabla_skills_search",
          "tool_search",
        ]);
        expect(unaskedWrites()).toEqual([]);
        expect(yield* searchWrite()).toEqual({
          tools: [{ name: "nabla_memory_search", description: "Searches Nabla memory." }],
        });

        expect(unaskedWrites()).toEqual([]);
        // Unchanged read-only -> read-only causes zero announcement churn
        expect(yield* registry.setNablaMemoryReadOnly!(threadId, true)).toBe(false);
        expect(announcements).toEqual([1]);

        // Read-only -> writable on the SAME initialized session restores both tools/list and tool_search
        expect(yield* registry.setNablaMemoryReadOnly!(threadId, false)).toBe(true);
        expect(announcements).toEqual([1, 2]);
        expect(yield* listNames()).toEqual([
          "nabla_memory_forget",
          "nabla_memory_search",
          "nabla_memory_write",
          "nabla_skills_read",
          "nabla_skills_save",
          "nabla_skills_search",
          "nabla_tools_save",
          "tool_search",
        ]);
        expect(unaskedWrites()).toEqual(writes);
        expect(
          (
            (yield* searchWrite()) as { readonly tools: ReadonlyArray<{ readonly name: string }> }
          ).tools
            .map((tool) => tool.name)
            .sort(),
        ).toEqual(["nabla_memory_forget", "nabla_memory_search", "nabla_memory_write"]);
        yield* registry.revokeProviderSession(issued.config.providerSessionId);
        expect(issued.config.listedTools?.()).toBeUndefined();
        expect(unaskedWrites()).toEqual([]);
        expect(other.config.listedTools?.()).toEqual(new Set(otherNames));
      }),
    ).pipe(Effect.provide(Layer.mergeAll(NodeHttpServer.layerTest, NodeServices.layer))),
);

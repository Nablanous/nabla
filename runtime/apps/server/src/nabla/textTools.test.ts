import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import {
  EnvironmentId,
  GuestMessageId,
  MessageId,
  nablaRoutineTaskId,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  type OrchestrationV2ThreadShell,
  ProviderInstanceId,
  RunId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import { McpSchema, McpServer } from "effect/ai";
import { describe } from "vite-plus/test";

import * as ServerConfig from "../config.ts";
import * as McpHttpServer from "../mcp/McpHttpServer.ts";
import * as McpInvocationContext from "../mcp/McpInvocationContext.ts";
import { idleThreadProjection, liveThreadShell } from "../mcp/McpToolAccess.testkit.ts";
import { OrchestratorProjectionError } from "../orchestration-v2/Orchestrator.ts";
import * as ThreadManagementService from "../orchestration-v2/ThreadManagementService.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as BrowserUse from "./browser/BrowserUse.ts";
import { BrowserUseError } from "./browser/BrowserUseError.ts";
import * as ComputerUse from "./computer/ComputerUse.ts";
import { ComputerUseError } from "./computer/ComputerUseError.ts";

const threadId = ThreadId.make("thread-tool-test");
const scopeWith = (
  capabilities: ReadonlyArray<McpInvocationContext.McpCapability>,
): McpInvocationContext.McpInvocationScope => ({
  environmentId: EnvironmentId.make("environment-tool-test"),
  requestNamespace: "provider-session-tool-test",
  thread: {
    threadId,
    providerSessionId: "provider-session-tool-test",
    providerInstanceId: ProviderInstanceId.make("codex"),
  },
  client: undefined,
  capabilities: new Set(capabilities),
  issuedAt: 1,
});
const clientInfo = { name: "mcp-test", version: "1.0.0" };
const client = McpSchema.McpServerClient.of({
  clientId: 1,
  clientCapabilities: {},
  clientInfo,
  protocolVersion: "2025-06-18",
  initializePayload: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo },
  getClient: Effect.die("unused"),
});

const active = liveThreadShell(threadId);
const activeRun: OrchestrationV2Run = {
  id: active.activeRunId!,
  threadId,
  ordinal: 3,
  providerInstanceId: active.providerInstanceId,
  modelSelection: active.modelSelection,
  providerThreadId: null,
  userMessageId: MessageId.make("message"),
  rootNodeId: null,
  activeAttemptId: null,
  status: "running",
  requestedAt: active.createdAt,
  startedAt: active.createdAt,
  completedAt: null,
  checkpointId: null,
  contextHandoffId: null,
};

interface Call {
  readonly input?: Record<string, unknown>;
  readonly capabilities?: ReadonlyArray<McpInvocationContext.McpCapability>;
  readonly shell?: () => OrchestrationV2ThreadShell;
  readonly messages?: ReadonlyArray<OrchestrationV2ConversationMessage>;
  readonly runs?: ReadonlyArray<OrchestrationV2Run>;
  readonly unreadable?: RunId;
}

/** Calls the one tool a toolkit registers, as an agent in a thread does. */
const callTool = <E, R>(
  name: string,
  toolkit: Layer.Layer<never, E, R>,
  {
    capabilities = [],
    input = {},
    shell = () => liveThreadShell(threadId),
    messages = [],
    runs = [activeRun],
    unreadable,
  }: Call,
) =>
  Effect.gen(function* () {
    const server = yield* McpServer.McpServer;
    assert.deepStrictEqual(
      server.tools.map(({ tool }) => tool.name),
      [name],
    );
    return yield* server
      .callTool({ name, arguments: input })
      .pipe(
        Effect.provideService(McpInvocationContext.McpInvocationContext, scopeWith(capabilities)),
        Effect.provideService(McpSchema.McpServerClient, client),
      );
  }).pipe(
    Effect.provide(
      toolkit.pipe(
        Layer.provideMerge(McpHttpServer.layerInProcessMcpServer),
        Layer.provide(
          Layer.mergeAll(
            Layer.mock(ThreadManagementService.ThreadManagementService)({
              getThreadShell: () => Effect.sync(shell),
              getThreadRecords: (_, __, filter) => {
                if (unreadable && filter?.runIds?.includes(unreadable)) {
                  return Effect.fail(new OrchestratorProjectionError({ threadId }));
                }
                return Effect.succeed({
                  ...idleThreadProjection(shell()),
                  runs: runs.filter((run) => filter?.runIds?.includes(run.id)),
                  messages: messages.filter(
                    (message) =>
                      message.runId !== null &&
                      filter?.messageRunIds?.includes(message.runId) &&
                      filter.messageRoles?.includes(message.role),
                  ),
                });
              },
            }),
            Layer.mock(ProjectService.ProjectService)({}),
            ServerConfig.layerTest(process.cwd(), { prefix: "nabla-text-tools-" }),
          ),
        ),
        Layer.provide(NodeServices.layer),
      ),
    ),
    Effect.scoped,
  );

/** Whether a tool with this rule is in the list that an agent gets. */
const isListed = (rule: () => boolean, scope: McpInvocationContext.McpInvocationScope) =>
  Effect.sync(rule).pipe(Effect.provideService(McpInvocationContext.McpInvocationContext, scope));

const picture = { mimeType: "image/png", data: "AAEC" };
const shown = { type: "image" as const, mimeType: "image/png", data: new Uint8Array([0, 1, 2]) };

describe("browser_use", () => {
  type Use = BrowserUse.BrowserUse["Service"]["use"];
  const callWith = (use: Use, call: Call = {}) =>
    callTool(
      "browser_use",
      McpHttpServer.layerBrowserToolkit.pipe(
        Layer.provide(Layer.mock(BrowserUse.BrowserUse)({ use })),
      ),
      { capabilities: ["preview"], ...call },
    );

  it.effect("answers with what the page shows, and with its picture", () =>
    Effect.gen(function* () {
      const input = {
        url: "localhost:5173",
        actions: [{ fill: "Kim", into: "Name" }, { click: 4 }, { drag: [5, [10, 20]] }],
        screenshot: true,
      };
      const result = yield* callWith(
        (caller, given) => {
          assert.strictEqual(caller.scope.thread.threadId, threadId);
          assert.isFalse(caller.readOnly);
          assert.deepStrictEqual(given, input);
          return Effect.succeed({ text: "Visit", picture });
        },
        { input },
      );
      assert.isFalse(result.isError);
      assert.deepStrictEqual(result.content, [{ type: "text", text: "Visit" }, shown]);
    }),
  );

  it.effect("tells the agent in words why something did not work", () =>
    Effect.gen(function* () {
      const failed = yield* callWith(() =>
        Effect.fail(new BrowserUseError({ detail: "Nothing on the page is called Save." })),
      );
      assert.isTrue(failed.isError);
      assert.deepStrictEqual(failed.content, [
        { type: "text", text: "Nothing on the page is called Save." },
      ]);

      const never: Use = () => Effect.die("must not run");
      const malformed = yield* callWith(never, { input: { actions: [{ scroll: "sideways" }] } });
      assert.isTrue(malformed.isError);
      assert.include(JSON.stringify(malformed.content), "scroll");

      const off = yield* Effect.flip(callWith(never, { capabilities: ["computer"] }));
      assert.strictEqual(off.message, "Tool 'browser_use' not found");
    }),
  );

  it.effect("only looks for a thread in Plan mode", () =>
    Effect.gen(function* () {
      const result = yield* callWith(
        ({ readOnly }) => Effect.succeed({ text: `${readOnly}`, picture: undefined }),
        { shell: () => liveThreadShell(threadId, { interactionMode: "plan" }) },
      );
      assert.deepStrictEqual(result.content, [{ type: "text", text: "true" }]);
    }),
  );

  it.effect("is listed only for threads that may use the browser", () =>
    Effect.gen(function* () {
      const listed = (scope: McpInvocationContext.McpInvocationScope) =>
        isListed(McpInvocationContext.hiddenWithoutBrowser, scope);
      assert.isTrue(yield* listed(scopeWith(["preview"])));
      assert.isFalse(yield* listed(scopeWith(["computer"])));
      assert.isFalse(yield* listed({ ...scopeWith(["preview"]), thread: undefined }));
    }),
  );
});

describe("computer_use", () => {
  type Use = ComputerUse.ComputerUse["Service"]["use"];
  const callWith = (use: Use, call: Call = {}) =>
    callTool(
      "computer_use",
      McpHttpServer.layerComputerToolkit.pipe(
        Layer.provide(Layer.mock(ComputerUse.ComputerUse)({ use })),
      ),
      { capabilities: ["computer"], ...call },
    );

  it.effect("answers with what the window shows, and with its picture", () =>
    Effect.gen(function* () {
      const input = { app: "Paint", actions: [{ click: 4 }, { fill: "Kim", into: 7 }] };
      const result = yield* callWith(
        (caller, given) => {
          assert.strictEqual(caller.threadId, threadId);
          assert.isFalse(caller.readOnly);
          assert.deepStrictEqual(given, input);
          return Effect.succeed({ text: "Untitled - Paint", picture });
        },
        { input },
      );
      assert.isFalse(result.isError);
      assert.deepStrictEqual(result.content, [{ type: "text", text: "Untitled - Paint" }, shown]);
    }),
  );

  it.effect("tells the agent in words why something did not work", () =>
    Effect.gen(function* () {
      const failed = yield* callWith(() =>
        Effect.fail(new ComputerUseError({ detail: "The person did not allow Paint." })),
      );
      assert.isTrue(failed.isError);
      assert.deepStrictEqual(failed.content, [
        { type: "text", text: "The person did not allow Paint." },
      ]);

      const never: Use = () => Effect.die("must not run");
      const malformed = yield* callWith(never, { input: { actions: [{ scroll: "sideways" }] } });
      assert.isTrue(malformed.isError);
      assert.include(JSON.stringify(malformed.content), "scroll");

      const off = yield* Effect.flip(callWith(never, { capabilities: ["preview"] }));
      assert.strictEqual(off.message, "Tool 'computer_use' not found");
    }),
  );

  const message: OrchestrationV2ConversationMessage = {
    id: activeRun.userMessageId,
    threadId,
    runId: activeRun.id,
    nodeId: null,
    role: "user",
    createdBy: "user",
    creationSource: "web",
    text: "Open Paint",
    attachments: [],
    streaming: false,
    createdAt: active.createdAt,
    updatedAt: active.createdAt,
  };
  const check = (options: Call, expected: boolean) =>
    callWith(
      ({ fullAccess }) => Effect.succeed({ text: String(fullAccess), picture: undefined }),
      options,
    ).pipe(
      Effect.map((result) =>
        assert.deepStrictEqual(result.content, [{ type: "text", text: String(expected) }]),
      ),
    );

  it.effect("skips app approval only for a person's active Full access turn", () =>
    Effect.gen(function* () {
      yield* check({ messages: [message] }, true);
      yield* check({ messages: [{ ...message, creationSource: "mobile" }] }, true);
      const guest = {
        guestMessageId: GuestMessageId.make("guest"),
        name: "Sam",
        text: "Open Paint",
      };
      yield* check(
        { messages: [{ ...message, context: { version: 1, records: [], guest } }] },
        false,
      );
      // Nabla's server hands over the words of someone else in an organization as "user" too.
      yield* check({ messages: [{ ...message, creationSource: "server" }] }, false);
      yield* check(
        {
          messages: [
            message,
            { ...message, id: MessageId.make("other"), creationSource: "server" },
          ],
        },
        false,
      );
      for (const runtimeMode of ["approval-required", "auto-accept-edits", "auto"] as const) {
        yield* check(
          { shell: () => liveThreadShell(threadId, { runtimeMode }), messages: [message] },
          false,
        );
      }
      const routine = {
        ...message,
        creationSource: "server" as const,
        scheduledTaskId: nablaRoutineTaskId("nightly"),
      };
      yield* check({ messages: [routine, { ...message, runId: RunId.make("other") }] }, false);
      yield* check({ messages: [{ ...message, createdBy: "agent" }] }, false);
      yield* check({ messages: [] }, false);
    }),
  );

  it.effect(
    "checks every turn behind Resume and asks on missing, unreadable or cyclic history",
    () =>
      Effect.gen(function* () {
        const original: OrchestrationV2Run = {
          ...activeRun,
          id: RunId.make("original"),
          userMessageId: MessageId.make("first"),
          ordinal: 1,
          status: "interrupted",
        };
        const middle = {
          ...original,
          id: RunId.make("middle"),
          userMessageId: MessageId.make("second"),
          ordinal: 2,
          manualContinuationOfRunId: original.id,
        };
        const current = { ...activeRun, manualContinuationOfRunId: middle.id };
        const runs = [original, middle, current];
        const messages = runs.map((run) => ({
          ...message,
          id: run.userMessageId,
          runId: run.id,
          text: run === original ? message.text : "",
        }));
        const checkResume = (options: Call, expected: boolean) =>
          check({ runs, messages, ...options }, expected);
        yield* checkResume({}, true);
        const scheduled = { ...messages[0]!, scheduledTaskId: nablaRoutineTaskId("nightly") };
        yield* checkResume({ messages: [scheduled, ...messages.slice(1)] }, false);
        yield* checkResume(
          { messages: [...messages, { ...scheduled, id: MessageId.make("steer") }] },
          false,
        );
        yield* checkResume(
          {
            messages: [messages[0]!, { ...messages[1]!, createdBy: "agent" }, messages[2]!],
          },
          false,
        );
        yield* checkResume({ messages: messages.slice(1) }, false);
        yield* checkResume(
          {
            messages: [{ ...messages[0]!, id: MessageId.make("only-steer") }, ...messages.slice(1)],
          },
          false,
        );
        yield* checkResume({ runs: [middle, current] }, false);
        yield* checkResume({ unreadable: original.id }, false);
        yield* checkResume(
          { runs: [{ ...original, manualContinuationOfRunId: middle.id }, middle, current] },
          false,
        );
      }),
  );

  it.effect("only looks for a thread in Plan mode, and ends with the turn that asked", () =>
    Effect.gen(function* () {
      let run: RunId | null = RunId.make("run-1");
      const seen: Array<boolean> = [];
      yield* callWith(
        (caller) =>
          Effect.gen(function* () {
            assert.isTrue(caller.readOnly);
            seen.push(yield* caller.isRunning);
            run = RunId.make("run-2");
            seen.push(yield* caller.isRunning);
            run = null;
            seen.push(yield* caller.isRunning);
            return { text: "", picture: undefined };
          }),
        { shell: () => liveThreadShell(threadId, { interactionMode: "plan", activeRunId: run }) },
      );
      assert.deepStrictEqual(seen, [true, false, false]);
    }),
  );

  it.effect("is listed only for threads where the person turned it on", () =>
    Effect.gen(function* () {
      const listed = (scope: McpInvocationContext.McpInvocationScope) =>
        isListed(McpInvocationContext.hiddenWithoutComputerUse, scope);
      assert.isTrue(yield* listed(scopeWith(["preview", "computer"])));
      assert.isFalse(yield* listed(scopeWith(["preview"])));
      assert.isFalse(yield* listed({ ...scopeWith(["computer"]), thread: undefined }));
    }),
  );
});

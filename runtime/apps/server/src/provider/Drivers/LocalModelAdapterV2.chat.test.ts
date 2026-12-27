// @effect-diagnostics nodeBuiltinImport:off - the workspace tools under test use Node fs directly.
import * as NodeFS from "node:fs";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";

import { it } from "@effect/vitest";
import {
  EnvironmentId,
  MessageId,
  type NablaOverlay,
  NodeId,
  type OrchestrationV2AppThread,
  type OrchestrationV2ProviderThread,
  type OrchestrationV2RuntimeRequest,
  ProjectId,
  ProviderInstanceId,
  ProviderSessionId,
  RunAttemptId,
  RunId,
  ThreadId,
} from "@nabla-engine/contracts";
import { knownProviderFailureMessage } from "@nabla-engine/provider-core/server/failure";
import type {
  ProviderAdapterV2Event,
  ProviderAdapterV2RuntimePolicy,
  ProviderAdapterV2SessionRuntime,
} from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Stream from "effect/Stream";
import { describe, expect, vi } from "vite-plus/test";

import { makeLocalModelAdapterV2 } from "./LocalModelAdapterV2.ts";
import type { LocalModelEndpointInfo } from "./LocalModelDiscovery.ts";
import { LOCAL_MODEL_REASONS } from "./LocalModelFailure.ts";
import type { OpenAIChatMessage } from "./LocalModelHistory.ts";

const instanceId = ProviderInstanceId.make("nabla-writer");
const modelSelection = { instanceId, model: "ep_0123456789abcdef" };
const baseUrl = "http://127.0.0.1:47600/serve/ep_0123456789abcdef@r1/v1";
const mcpEndpoint = "http://127.0.0.1:8001/mcp";
const profile = { id: "writer", revision: 1 };
const WRITE_TOOLS = ["write_file", "edit_file", "run_command"];
const READ_TOOLS = ["list_files", "read_file", "search_files"];
const LOOK_UP_TOOLS = ["nabla_memory_search", "nabla_memory_read", "nabla_memory_core"];

const endpoint: LocalModelEndpointInfo = {
  slug: "labs:ep_0123456789abcdef@r1",
  modelId: "writer@r1",
  displayName: "Writer",
  baseUrl,
  serverKind: "labs",
  serverLabel: "Nabla Labs",
  role: "agent",
  agentCapable: true,
  capabilities: [],
  supportsTools: true,
  supportsThinking: false,
  supportsVision: false,
  endpointId: "ep_0123456789abcdef",
  revision: 1,
};

const agentOverlay = (fields: Partial<NablaOverlay> = {}): NablaOverlay => ({
  agentId: "writer",
  revision: 1,
  instructions: "Write plainly.",
  mcpServers: {},
  allowedTools: [],
  disallowedTools: [],
  additionalDirectories: [],
  model: "ep_0123456789abcdef",
  effort: null,
  runtimeModeCeiling: null,
  refusal: null,
  ...fields,
});
const tagTool = {
  id: "tag",
  name: "Tagger",
  description: "Tags a ticket.",
  parameters: { type: "object", properties: { value: { type: "string" } }, required: ["value"] },
};

interface ModelRequest {
  readonly model: string;
  readonly messages: ReadonlyArray<OpenAIChatMessage>;
  readonly tools?: ReadonlyArray<{ readonly function: { readonly name: string } }>;
}
type Reply = string | { readonly call: string; readonly args?: unknown; readonly id?: string };

const chunk = (delta: unknown) => `data: ${JSON.stringify({ choices: [{ delta }] })}\n\n`;
const answer = (reply: Reply): Response =>
  new Response(
    chunk(
      typeof reply === "string"
        ? { content: reply }
        : {
            tool_calls: [
              {
                index: 0,
                id: reply.id ?? "call_0",
                function: { name: reply.call, arguments: JSON.stringify(reply.args ?? {}) },
              },
            ],
          },
    ),
    { status: 200, headers: { "content-type": "text/event-stream" } },
  );

/** A model server that gives `replies` in turn, and Nabla's MCP server beside it. */
function serve(
  replies: Iterable<Reply | ((signal: AbortSignal) => Response)>,
  studio: (params: unknown) => unknown = () => ({}),
) {
  const requests: ModelRequest[] = [];
  const next = replies[Symbol.iterator]();
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
    const body = JSON.parse(String(init?.body ?? "{}"));
    if (String(url) === mcpEndpoint) {
      if (body.method === "notifications/initialized") return new Response(null, { status: 202 });
      return Response.json({
        jsonrpc: "2.0",
        id: body.id ?? null,
        result: body.method === "tools/call" ? studio(body.params) : {},
      });
    }
    expect(String(url)).toBe(`${baseUrl}/chat/completions`);
    requests.push(body);
    const reply = next.next().value;
    return typeof reply === "function" ? reply(init!.signal!) : answer(reply ?? "Done.");
  });
  return { requests, [Symbol.dispose]: () => spy.mockRestore() };
}

function openChat(
  options: {
    readonly overlay?: NablaOverlay;
    readonly endpoint?: Partial<LocalModelEndpointInfo> | null;
    readonly capabilities?: ReadonlyArray<string>;
    readonly policy?: Partial<ProviderAdapterV2RuntimePolicy>;
    readonly delegated?: boolean;
    readonly readOnlyMemory?: boolean;
  } = {},
) {
  const adapter = makeLocalModelAdapterV2({
    instanceId,
    sessions: {
      read: (threadId) =>
        Effect.succeed({
          threadId,
          providerInstanceId: instanceId,
          providerSessionId: "session-1",
          environmentId: EnvironmentId.make("local"),
          endpoint: mcpEndpoint,
          authorizationHeader: "",
          capabilities: new Set(options.capabilities ?? ["nabla", "orchestration"]),
          nablaMemory: true,
          nablaMemoryReadOnly: options.readOnlyMemory ?? false,
          browserToolsAvailable: false,
        }),
    },
    nablaOverlays: {
      resolve: ({ runtimePolicy }) => Effect.succeed(runtimePolicy),
      overlayFor: () => Effect.succeed(options.overlay),
    },
    resolveEndpoint: () =>
      Effect.succeed(
        options.endpoint === null ? undefined : { ...endpoint, ...options.endpoint, apiKey: "" },
      ),
  });
  const runtimePolicy: ProviderAdapterV2RuntimePolicy = {
    runtimeMode: "full-access",
    interactionMode: "default",
    cwd: process.cwd(),
    ...(options.overlay ? { agentProfile: profile } : {}),
    ...options.policy,
  };
  const open = (name: string) =>
    adapter.openSession({
      threadId: ThreadId.make("thread-1"),
      providerSessionId: ProviderSessionId.make(name),
      modelSelection,
      runtimePolicy,
    });
  const startThread = (session: ProviderAdapterV2SessionRuntime, name = "thread-1") =>
    session.ensureThread({ threadId: ThreadId.make(name), modelSelection, runtimePolicy });
  let runs = 0;
  /** Sends one message and gives the turn's events, or fails as the start did. */
  const send = Effect.fn(function* (
    session: ProviderAdapterV2SessionRuntime,
    providerThread: OrchestrationV2ProviderThread,
    text: string,
    onEvent: (event: ProviderAdapterV2Event) => Effect.Effect<void> = () => Effect.void,
  ) {
    const run = String(++runs);
    const threadId = providerThread.appThreadId!;
    const now = yield* DateTime.now;
    const appThread: OrchestrationV2AppThread = {
      id: threadId,
      projectId: ProjectId.make("project-1"),
      title: "Chat",
      providerInstanceId: instanceId,
      modelSelection,
      runtimeMode: runtimePolicy.runtimeMode,
      interactionMode: runtimePolicy.interactionMode,
      branch: null,
      worktreePath: null,
      activeProviderThreadId: providerThread.id,
      lineage: {
        parentThreadId: options.delegated ? ThreadId.make("parent") : null,
        relationshipToParent: options.delegated ? "subagent" : null,
        rootThreadId: threadId,
      },
      forkedFrom: null,
      createdAt: now,
      updatedAt: now,
      archivedAt: null,
      lastVisitedAt: null,
      deletedAt: null,
      settledOverride: null,
      settledAt: null,
      createdBy: "user",
      creationSource: "web",
    };
    const receiving = yield* session.events.pipe(
      Stream.filter(
        (event) => !("providerThreadId" in event) || event.providerThreadId === providerThread.id,
      ),
      Stream.tap(onEvent),
      Stream.takeUntil((event) => event.type === "turn.terminal"),
      Stream.runCollect,
      Effect.forkScoped,
    );
    yield* Effect.yieldNow;
    yield* session.startTurn({
      appThread,
      threadId,
      runId: RunId.make(`run-${run}`),
      runOrdinal: runs,
      providerTurnOrdinal: runs,
      attemptId: RunAttemptId.make(`attempt-${run}`),
      rootNodeId: NodeId.make(`node-${run}`),
      providerThread,
      message: {
        messageId: MessageId.make(`message-${run}`),
        text,
        attachments: [],
        createdBy: "user",
        creationSource: "web",
      },
      modelSelection,
      runtimePolicy,
    });
    return Array.from(yield* Fiber.join(receiving));
  });
  return { open, startThread, send };
}

const names = (request: ModelRequest | undefined) =>
  request?.tools?.map((tool) => tool.function.name) ?? [];
/** What a request holds after its system prompt. */
const chatOf = (request: ModelRequest | undefined) =>
  request?.messages.filter((message) => message.role !== "system");
const user = (content: string) => ({ role: "user", content });
const assistant = (content: string) => ({ role: "assistant", content });
const turnOf = (events: ReadonlyArray<ProviderAdapterV2Event>) => {
  const last = events.findLast((event) => event.type === "provider_turn.updated");
  return last!.type === "provider_turn.updated" ? last!.providerTurn : undefined!;
};
const backTo = (events: ReadonlyArray<ProviderAdapterV2Event>) => ({
  type: "provider_turn" as const,
  checkpointId: "checkpoint-1" as never,
  appRunOrdinal: 1,
  providerTurn: turnOf(events),
});

describe("a Nabla agent on a local model", () => {
  it.live("runs on its own instructions and tools, and reads a tool's output alone", () =>
    Effect.gen(function* () {
      const studioCalls: unknown[] = [];
      using servers = serve(
        [{ call: "tag", args: { value: "issue", weight: 2 } }, "Tagged."],
        (params) => {
          studioCalls.push(params);
          return {
            content: [{ type: "text", text: "{}" }],
            structuredContent: { id: "tag", version: "a".repeat(64), output: "#issue" },
          };
        },
      );
      const chat = openChat({
        overlay: agentOverlay({ tools: [tagTool], disallowedTools: WRITE_TOOLS }),
      });
      const session = yield* chat.open("session-1");
      const events = yield* chat.send(session, yield* chat.startThread(session), "Tag it");

      const [first, second] = servers.requests;
      expect(first!.model).toBe("writer@r1");
      expect(first!.messages[0]).toEqual({
        role: "system",
        content: `Write plainly.\n\nYour file tools work in the folder ${process.cwd()}.`,
      });
      // Neither the engine's own guide nor its builder tools reach an agent.
      expect(names(first)).toEqual([...READ_TOOLS, ...LOOK_UP_TOOLS, "nabla_memory_write", "tag"]);
      const call = { id: "tag", arguments: { value: "issue", weight: "2" } };
      expect(studioCalls).toEqual([{ name: "nabla_tools_call", arguments: call }]);
      expect(second!.messages.at(-1)).toEqual({
        role: "tool",
        tool_call_id: "call_0",
        content: "#issue",
      });
      expect(events).toContainEqual(
        expect.objectContaining({
          turnItem: expect.objectContaining({
            type: "dynamic_tool",
            toolName: "nabla-engine.nabla_tools_call",
            status: "completed",
            input: { ...call, studioTool: "Tagger" },
            output: "#issue",
          }),
        }),
      );
    }).pipe(Effect.scoped),
  );

  it.live("tells the model why a Studio tool failed", () =>
    Effect.gen(function* () {
      const failed = (text: string) => ({ isError: true, content: [{ type: "text", text }] });
      // The engine's MCP server sends Nabla's own refusal as the JSON of its error.
      const refused = (reason: { readonly message: string; readonly hint?: string }) =>
        failed(JSON.stringify({ _tag: "NablaMcpFailure", code: "invalid_request", ...reason }));
      const failures = [
        refused({ message: "This model isn't turned on in Labs." }),
        refused({ message: "Nabla is busy.", hint: "Try again." }),
        failed("Tool execution failed."),
        {},
      ];
      const call = { call: "tag" };
      using servers = serve([call, call, call, call, "No tag."], () => failures.shift());
      const chat = openChat({ overlay: agentOverlay({ tools: [tagTool] }) });
      const session = yield* chat.open("session-1");
      yield* chat.send(session, yield* chat.startThread(session), "Tag it");
      expect(
        servers.requests
          .at(-1)!
          .messages.flatMap((message) => (message.role === "tool" ? [message.content] : [])),
      ).toEqual([
        "This model isn't turned on in Labs.",
        "Nabla is busy. Try again.",
        "Tool execution failed.",
        "Nabla could not run this tool.",
      ]);
    }).pipe(Effect.scoped),
  );

  it.live("keeps its Studio tools in a thread another agent delegated to it", () =>
    Effect.gen(function* () {
      using servers = serve(["Done."]);
      const chat = openChat({
        overlay: agentOverlay({ tools: [tagTool] }),
        capabilities: ["nabla"],
        delegated: true,
        policy: { interactionMode: "plan" },
      });
      const session = yield* chat.open("session-1");
      yield* chat.send(session, yield* chat.startThread(session), "Go");
      expect(names(servers.requests[0])).toEqual([...READ_TOOLS, ...LOOK_UP_TOOLS, "tag"]);
      expect(servers.requests[0]!.messages[0]!.content).toContain("This is Plan mode");
    }).pipe(Effect.scoped),
  );

  it.live("looks up the memories it needs, and shows that it did", () =>
    Effect.gen(function* () {
      const calls: unknown[] = [];
      const found = { structuredContent: { entries: [{ id: "m1", title: "Ports" }] } };
      using servers = serve(
        [
          { call: "nabla_memory_search", args: { query: "staging port" } },
          { call: "nabla_build_agent" },
          "It is 8443.",
        ],
        (params) => {
          calls.push(params);
          return found;
        },
      );
      const chat = openChat({ overlay: agentOverlay() });
      const session = yield* chat.open("session-1");
      const events = yield* chat.send(session, yield* chat.startThread(session), "Which port?");
      expect(calls).toEqual([
        { name: "nabla_memory_search", arguments: { query: "staging port" } },
      ]);
      expect(
        servers.requests
          .at(-1)!
          .messages.flatMap((message) => (message.role === "tool" ? [message.content] : [])),
      ).toEqual([
        JSON.stringify(found),
        "Refused: nabla_build_agent is not a tool offered in this request.",
      ]);
      expect(events).toContainEqual(
        expect.objectContaining({
          turnItem: expect.objectContaining({
            type: "dynamic_tool",
            toolName: "nabla-engine.nabla_memory_search",
            status: "completed",
          }),
        }),
      );
    }).pipe(Effect.scoped),
  );

  it.live("can look memories up only when its model can call tools", () =>
    Effect.gen(function* () {
      using servers = serve(["Done.", "Done."]);
      const readOnly = openChat({ overlay: agentOverlay(), readOnlyMemory: true });
      const session = yield* readOnly.open("session-1");
      yield* readOnly.send(session, yield* readOnly.startThread(session), "Go");
      expect(names(servers.requests[0])).toEqual([...READ_TOOLS, ...WRITE_TOOLS, ...LOOK_UP_TOOLS]);
      expect(yield* session.canLookUpMemories!(modelSelection)).toBe(true);

      const talker = openChat({ overlay: agentOverlay(), endpoint: { supportsTools: false } });
      const talking = yield* talker.open("session-2");
      yield* talker.send(talking, yield* talker.startThread(talking), "Go");
      expect(names(servers.requests[1])).toEqual([]);
      expect(yield* talking.canLookUpMemories!(modelSelection)).toBe(false);
    }).pipe(Effect.scoped),
  );

  it.live.each([
    ["on this computer", { serverKind: "ollama", modelId: "qwen4:32b" }, true],
    ["in Ollama's cloud", { serverKind: "ollama", modelId: "gpt-oss:120b-cloud" }, false],
    ["in Labs, on this computer", { serverKind: "labs", elsewhere: false }, true],
    ["in Labs, on another computer", { serverKind: "labs", elsewhere: true }, false],
    ["in Labs, which does not say where", { serverKind: "labs" }, false],
    ["nowhere now", null, false],
  ] as const)("knows whether its model runs here: %s", ([, endpoint, here]) =>
    Effect.gen(function* () {
      const session = yield* openChat({ endpoint }).open("session-1");
      expect(yield* session.runsOnThisComputer!(modelSelection)).toBe(here);
    }).pipe(Effect.scoped),
  );

  it.live.each([
    [
      "its model isn't running",
      { overlay: agentOverlay(), endpoint: null },
      LOCAL_MODEL_REASONS.notRunning,
    ],
    [
      "its model can't use the tools it has",
      { overlay: agentOverlay({ tools: [tagTool] }), endpoint: { supportsTools: false } },
      LOCAL_MODEL_REASONS.toolsUnsupported,
    ],
    [
      "the chat can't reach Nabla's tools",
      { overlay: agentOverlay({ tools: [tagTool] }), capabilities: ["orchestration"] },
      LOCAL_MODEL_REASONS.toolsNotReady,
    ],
  ] as const)("says so and asks nothing of a model when %s", ([, options, said]) =>
    Effect.gen(function* () {
      using servers = serve([]);
      const chat = openChat(options);
      const session = yield* chat.open("session-1");
      const failure = yield* chat
        .send(session, yield* chat.startThread(session), "Go")
        .pipe(Effect.flip);
      expect(failure).toMatchObject({ _tag: "ProviderAdapterTurnStartError" });
      expect(knownProviderFailureMessage(failure)).toBe(said);
      expect(servers.requests).toEqual([]);
    }).pipe(Effect.scoped),
  );
});

describe("a chat on a local model", () => {
  it.live("goes back to a turn and forgets the ones after it", () =>
    Effect.gen(function* () {
      using servers = serve(["1", "2", "3"]);
      const chat = openChat();
      const session = yield* chat.open("session-1");
      const thread = yield* chat.startThread(session);
      const first = yield* chat.send(session, thread, "One");
      yield* chat.send(session, thread, "Two");
      const rolledBack = yield* session.rollbackThread({
        providerThread: thread,
        target: backTo(first),
        providerThreadTurns: [],
      });
      expect(rolledBack.providerThread.nativeThreadRef).toEqual(thread.nativeThreadRef);
      yield* chat.send(session, thread, "Three");
      expect(chatOf(servers.requests[1])).toEqual([user("One"), assistant("1"), user("Two")]);
      expect(chatOf(servers.requests[2])).toEqual([user("One"), assistant("1"), user("Three")]);

      const start = yield* session.rollbackThread({
        providerThread: thread,
        target: { type: "thread_start", checkpointId: "checkpoint-0" as never, appRunOrdinal: 0 },
        providerThreadTurns: [],
      });
      yield* chat.send(session, start.providerThread, "Again");
      expect(chatOf(servers.requests[3])).toEqual([user("Again")]);
    }).pipe(Effect.scoped),
  );

  it.live("has Nabla replay a chat this process no longer holds", () =>
    Effect.gen(function* () {
      using servers = serve(["1"]);
      const chat = openChat();
      const before = yield* chat.open("session-1");
      const thread = yield* chat.startThread(before);
      const first = yield* chat.send(before, thread, "One");
      expect(yield* before.resumeThread({ providerThread: thread })).toMatchObject({
        id: thread.id,
        nativeThreadRef: thread.nativeThreadRef,
      });

      // After a restart or an idle release the engine opens a new session on the same row.
      const after = yield* chat.open("session-2");
      expect(yield* after.resumeThread({ providerThread: thread }).pipe(Effect.flip)).toMatchObject(
        { _tag: "ProviderAdapterResumeThreadError", providerThreadId: thread.id },
      );
      const fresh = yield* after.ensureThread({
        threadId: thread.appThreadId!,
        modelSelection,
        runtimePolicy: { runtimeMode: "full-access", interactionMode: "default", cwd: null },
        existingProviderThread: { ...thread, nativeThreadRef: null },
        forceNewNativeThread: true,
      });
      expect(fresh.id).toBe(thread.id);
      expect(fresh.nativeThreadRef?.nativeId).toEqual(expect.any(String));
      const replayed = (kind: "user_message" | "assistant_message" | "error", text: string) =>
        ({ role: kind === "user_message" ? "user" : "assistant", kind, text }) as never;
      const replay = (...messages: ReadonlyArray<never>) =>
        after.injectHistory!({ providerThread: fresh, context: "Selected 3 items.", messages });
      // With nothing that was said, Nabla sends what it has along with the next message instead.
      expect(yield* replay(replayed("error", "The model stopped."))).toBe(false);
      expect(
        yield* replay(
          replayed("user_message", "One"),
          replayed("assistant_message", "1"),
          replayed("user_message", "And?"),
          replayed("error", "The model stopped."),
        ),
      ).toBe(true);
      yield* chat.send(after, fresh, "Two");
      expect(chatOf(servers.requests.at(-1))).toEqual([
        user("One"),
        assistant("1"),
        user("And?\n\nTwo"),
      ]);

      // Going back to a turn from before the restart starts over with what Nabla replays.
      const rolledBack = yield* after.rollbackThread({
        providerThread: fresh,
        target: backTo(first),
        providerThreadTurns: [],
      });
      expect(rolledBack.providerThread.nativeThreadRef).not.toEqual(fresh.nativeThreadRef);
      expect(
        yield* after.resumeThread({ providerThread: rolledBack.providerThread }).pipe(Effect.flip),
      ).toMatchObject({ _tag: "ProviderAdapterResumeThreadError" });
    }).pipe(Effect.scoped),
  );

  it.live("asks before an edits-only chat writes a file that starts programs", () =>
    Effect.gen(function* () {
      const cwd = NodeFS.mkdtempSync(NodePath.join(NodeOS.tmpdir(), "nabla-engine-local-chat-"));
      yield* Effect.addFinalizer(() =>
        Effect.sync(() => NodeFS.rmSync(cwd, { recursive: true, force: true })),
      );
      const write = (path: string) => ({ call: "write_file", args: { path, content: "x" } });
      using _servers = serve([write("notes.md"), write(".git/config"), "Done."]);
      const chat = openChat({ policy: { runtimeMode: "auto-accept-edits", cwd } });
      const session = yield* chat.open("session-1");
      const events = yield* chat.send(
        session,
        yield* chat.startThread(session),
        "Write",
        (event) =>
          event.type === "runtime_request.updated" && event.runtimeRequest.status === "pending"
            ? session
                .respondToRuntimeRequest({
                  requestId: event.runtimeRequest.id,
                  decision: "decline",
                })
                .pipe(Effect.orDie)
            : Effect.void,
      );
      const asked = events.flatMap((event) =>
        event.type === "turn_item.updated" && event.turnItem.type === "approval_request"
          ? [event.turnItem.prompt]
          : [],
      );
      expect(asked).toEqual(["write_file: .git/config"]);
      // The request wakes whoever answers it, so its words have to be there first.
      const card = events.find(
        (event) =>
          event.type === "runtime_request.updated" ||
          (event.type === "turn_item.updated" && event.turnItem.type === "approval_request"),
      );
      expect(card?.type).toBe("turn_item.updated");
      expect(NodeFS.readdirSync(cwd)).toEqual(["notes.md"]);
    }).pipe(Effect.scoped),
  );

  it.live("keeps another chat's approval open when one is stopped", () =>
    Effect.gen(function* () {
      const write = { call: "run_command", args: { command: "echo fixture" } };
      using _servers = serve([write, write, "Done."]);
      const chat = openChat({ policy: { runtimeMode: "approval-required" } });
      const session = yield* chat.open("session-1");
      const [one, two] = [
        yield* chat.startThread(session, "thread-1"),
        yield* chat.startThread(session, "thread-2"),
      ];
      const asked = new Map<string, OrchestrationV2RuntimeRequest>();
      const ended = yield* Effect.forEach(
        [one, two],
        (thread) =>
          chat.send(
            session,
            thread,
            "Run it",
            Effect.fn(function* (event) {
              if (event.type !== "runtime_request.updated") return;
              if (event.runtimeRequest.status !== "pending") return;
              if (event.threadId !== thread.appThreadId) return;
              asked.set(thread.id, event.runtimeRequest);
              if (asked.size < 2) return;
              yield* session.interruptTurn({
                providerThread: one,
                providerTurnId: asked.get(one.id)!.providerTurnId!,
              });
              yield* session.respondToRuntimeRequest({
                requestId: asked.get(two.id)!.id,
                decision: "decline",
              });
            }, Effect.orDie),
          ),
        { concurrency: "unbounded" },
      );
      expect(ended.map((events) => events.at(-1))).toEqual([
        expect.objectContaining({ type: "turn.terminal", status: "interrupted" }),
        expect.objectContaining({ type: "turn.terminal", status: "completed" }),
      ]);
    }).pipe(Effect.scoped),
  );

  it.live("leaves out the oldest messages of a long chat and says so once", () =>
    Effect.gen(function* () {
      using servers = serve(["1", "2", "3", "4"]);
      const chat = openChat({
        overlay: agentOverlay(),
        endpoint: { supportsTools: false, contextLength: 1_000 },
      });
      const session = yield* chat.open("session-1");
      const thread = yield* chat.startThread(session);
      const long = "a".repeat(1_200);
      const notices: number[] = [];
      for (const text of [`One ${long}`, `Two ${long}`, `Three ${long}`]) {
        const events = yield* chat.send(session, thread, text);
        notices.push(
          events.filter(
            (event) =>
              event.type === "turn_item.updated" && event.turnItem.type === "system_notice",
          ).length,
        );
      }
      expect(servers.requests.map((request) => chatOf(request)!.length)).toEqual([1, 1, 1]);
      expect(chatOf(servers.requests[2])).toEqual([user(`Three ${long}`)]);
      expect(notices).toEqual([0, 1, 0]);
    }).pipe(Effect.scoped),
  );

  it.live("asks for the answer itself in the last request of a long turn", () =>
    Effect.gen(function* () {
      using servers = serve(
        (function* (): Generator<Reply> {
          for (let round = 0; round < 11; round += 1) yield { call: "list_files" };
          yield "Here it is.";
        })(),
      );
      const chat = openChat({ overlay: agentOverlay() });
      const session = yield* chat.open("session-1");
      const events = yield* chat.send(session, yield* chat.startThread(session), "Look");
      expect(servers.requests).toHaveLength(12);
      expect(names(servers.requests[10])).toEqual([
        ...READ_TOOLS,
        ...WRITE_TOOLS,
        ...LOOK_UP_TOOLS,
        "nabla_memory_write",
      ]);
      expect(servers.requests[11]).not.toHaveProperty("tools");
      expect(events).toContainEqual(
        expect.objectContaining({
          type: "message.updated",
          message: expect.objectContaining({ text: "Here it is.", streaming: false }),
        }),
      );
    }).pipe(Effect.scoped),
  );

  it.live("remembers what a stopped answer had said", () =>
    Effect.gen(function* () {
      const half = (signal: AbortSignal) =>
        new Response(
          new ReadableStream({
            start(controller) {
              controller.enqueue(new TextEncoder().encode(chunk({ content: "Half an" })));
              signal.addEventListener("abort", () => controller.error(signal.reason));
            },
          }),
          { status: 200 },
        );
      using servers = serve([half, "Whole."]);
      const chat = openChat({ overlay: agentOverlay() });
      const session = yield* chat.open("session-1");
      const thread = yield* chat.startThread(session);
      const stopped = yield* chat.send(session, thread, "Write", (event) =>
        event.type === "turn_item.updated" && event.turnItem.type === "assistant_message"
          ? session
              .interruptTurn({
                providerThread: thread,
                providerTurnId: event.turnItem.providerTurnId!,
              })
              .pipe(Effect.orDie)
          : Effect.void,
      );
      expect(stopped.at(-1)).toMatchObject({ type: "turn.terminal", status: "interrupted" });
      yield* chat.send(session, thread, "Go on");
      expect(chatOf(servers.requests[1])).toEqual([
        user("Write"),
        assistant("Half an"),
        user("Go on"),
      ]);
    }).pipe(Effect.scoped),
  );

  const sayingNo = (status: number, message: string) => () =>
    Response.json({ error: { code: status, message } }, { status });
  const cutOff = () =>
    new Response(
      new ReadableStream({
        pull: (controller) => controller.error(new TypeError("terminated")),
      }),
    );
  const nobodyThere = (): Response => {
    throw new TypeError("fetch failed");
  };
  it.live.each([
    ["nothing answers at its address", nobodyThere, LOCAL_MODEL_REASONS.notRunning],
    ["it goes away halfway", cutOff, LOCAL_MODEL_REASONS.cutOff],
    [
      "the chat doesn't fit",
      sayingNo(400, "the request exceeds the available context size"),
      LOCAL_MODEL_REASONS.chatTooLong,
    ],
    [
      "the computer has too little memory",
      sayingNo(500, "model requires more system memory (8.2 GiB) than is available (5.1 GiB)"),
      LOCAL_MODEL_REASONS.outOfMemory,
    ],
    [
      "it answers someone else",
      sayingNo(429, "endpoint ep_0 stayed busy for 120 seconds"),
      LOCAL_MODEL_REASONS.busy,
    ],
    [
      "it says something else",
      sayingNo(500, "grammar parse error"),
      "Local model server returned HTTP 500: grammar parse error",
    ],
  ] as const)("tells why the model didn't answer when %s", ([, reply, message]) =>
    Effect.gen(function* () {
      using _servers = serve([reply]);
      const chat = openChat();
      const session = yield* chat.open("session-1");
      const events = yield* chat.send(session, yield* chat.startThread(session), "Go");
      expect(events.at(-1)).toMatchObject({
        type: "turn.terminal",
        status: "failed",
        failure: { message },
      });
    }).pipe(Effect.scoped),
  );

  it.live("asks for a shorter message when the chat was already cut to the model", () =>
    Effect.gen(function* () {
      using _servers = serve([sayingNo(400, "Input exceeds the context window of this model")]);
      const chat = openChat({ endpoint: { contextLength: 4_096 } });
      const session = yield* chat.open("session-1");
      const events = yield* chat.send(session, yield* chat.startThread(session), "Go");
      expect(events.at(-1)).toMatchObject({
        failure: { message: LOCAL_MODEL_REASONS.messageTooLong },
      });
    }).pipe(Effect.scoped),
  );
});

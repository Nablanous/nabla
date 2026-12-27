// @effect-diagnostics nodeBuiltinImport:off - the real MCP test gives its servers this process's environment.
import * as NodeProcess from "node:process";

import * as Cause from "effect/Cause";
import * as Console from "effect/Console";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as PlatformError from "effect/PlatformError";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as Scope from "effect/Scope";
import * as Sink from "effect/Sink";
import * as Stdio from "effect/Stdio";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, describe, it } from "@effect/vitest";

import * as AcpClient from "@nabla-engine/effect-acp/client";
import type * as AcpCompat from "@nabla-engine/effect-acp/compat";
import * as AcpError from "@nabla-engine/effect-acp/errors";

import { NablaErrorCode } from "./errors.ts";
import { DEFAULT_MAX_TOOL_ROUNDS } from "./loop.ts";
import { MAX_EARLY_PAYLOAD_CHARS, ModelChannelMethod } from "./model/hostChannel.ts";
import { type ModelChannel, STREAM_DONE } from "./model/ModelChannel.ts";
import { fakeMcpServer } from "./testing/fakeMcpServer.ts";
import {
  connectStdioTools,
  inheritedEnvironment,
  type StdioServerConfig,
} from "./tools/mcpToolHost.ts";
import { callAtBoundary, type ServerTools, type ToolHost, toolCatalog } from "./tools/ToolHost.ts";
import {
  type AgentConfig,
  makeAgentTransport,
  runAgent,
  type ServeOptions,
  serve,
} from "./server.ts";

const config: AgentConfig = {
  devModel: undefined,
  devInstructions: undefined,
  devMcpServers: [],
  devContextSize: undefined,
  devMaxOutputTokens: undefined,
  devMaxToolResultChars: undefined,
  maxToolRounds: DEFAULT_MAX_TOOL_ROUNDS,
  exposeEngineTools: false,
  stateDir: undefined,
  modelStartTimeout: undefined,
  modelFirstDataTimeout: undefined,
  modelStallTimeout: undefined,
  dedupeHostInstructions: false,
  saveTimeout: undefined,
  openTimeout: undefined,
};

const chunk = (delta: unknown, finishReason: string | null = null) =>
  JSON.stringify({ choices: [{ index: 0, delta, finish_reason: finishReason }] });
const usageChunk = (prompt: number, completion: number) =>
  JSON.stringify({
    choices: [],
    usage: {
      prompt_tokens: prompt,
      completion_tokens: completion,
      total_tokens: prompt + completion,
    },
  });
/** Replies as the host forwards them: without `[DONE]`, which its `end: done` stands for. */
const textReply = (text: string, usage = usageChunk(10, 5)) => [
  chunk({ content: text }),
  chunk({}, "stop"),
  usage,
];
const extrudeReply = (id: string, args: string, usage = usageChunk(20, 8)) => [
  chunk({
    tool_calls: [
      { index: 0, id, type: "function", function: { name: "cad__extrude", arguments: args } },
    ],
  }),
  chunk({}, "tool_calls"),
  usage,
];

/** Two in-memory stdios wired back to back, so the client and the agent talk without a process. */
const makeConnection = Effect.gen(function* () {
  const encoder = new TextEncoder();
  const decoder = new TextDecoder();
  const toAgent = yield* Queue.unbounded<Uint8Array, Cause.Done>();
  const toClient = yield* Queue.unbounded<Uint8Array, Cause.Done>();
  /** Every chunk the agent wrote, in order: whole frames, one per line. */
  const agentWrote: Array<string> = [];
  const writer = (queue: Queue.Queue<Uint8Array, Cause.Done>, wrote?: Array<string>) => () =>
    Sink.forEach((chunk: string | Uint8Array) => {
      wrote?.push(typeof chunk === "string" ? chunk : decoder.decode(chunk));
      return Queue.offer(queue, typeof chunk === "string" ? encoder.encode(chunk) : chunk);
    });
  const side = (
    input: Queue.Queue<Uint8Array, Cause.Done>,
    output: Queue.Queue<Uint8Array, Cause.Done>,
    wrote?: Array<string>,
  ) =>
    Stdio.make({
      args: Effect.succeed([]),
      stdin: Stream.fromQueue(input),
      stdout: writer(output, wrote),
      stderr: () => Sink.drain,
    });
  return {
    agent: side(toAgent, toClient, agentWrote),
    client: side(toClient, toAgent),
    /** The agent's answer to the request with this id, when it has written one. */
    answerTo: (id: string) =>
      agentWrote
        .join("")
        .split("\n")
        .flatMap((line) => (line.trim().length === 0 ? [] : [JSON.parse(line) as RawAnswer]))
        .find((message) => message.id === id && message.method === undefined),
    /** The id of the last request the agent wrote for `method`. */
    requestIdOf: (method: string) =>
      agentWrote
        .join("")
        .split("\n")
        .flatMap((line) => (line.trim().length === 0 ? [] : [JSON.parse(line) as RawAnswer]))
        .findLast((message) => message.method === method)?.id,
    /** What the host closing the agent's stdin looks like from inside the agent. */
    endAgentInput: Queue.end(toAgent),
    /** Writes frames to the agent's stdin as one chunk, bypassing the client. */
    writeToAgent: (text: string) => Queue.offer(toAgent, encoder.encode(text)),
  };
});

/** A JSON-RPC answer as the agent wrote it: `result` or `error`. */
interface RawAnswer {
  readonly id?: unknown;
  readonly method?: unknown;
  readonly result?: unknown;
  readonly error?: { readonly code: number; readonly message: string };
}

const StartPayload = Schema.Struct({
  callId: Schema.String,
  sessionId: Schema.String,
  protocol: Schema.String,
  request: Schema.Record(Schema.String, Schema.Unknown),
  modelHint: Schema.optionalKey(Schema.String),
});
type StartPayload = typeof StartPayload.Type;

/** The engine's side of the model channel, as a test drives it. */
interface HostChannel {
  readonly data: (
    callId: string,
    seq: number,
    payloads: ReadonlyArray<string>,
  ) => Effect.Effect<void, AcpError.AcpError>;
  readonly end: (
    callId: string,
    outcome: "done" | "error" | "cancelled",
    error?: unknown,
  ) => Effect.Effect<void, AcpError.AcpError>;
}

/** Answers the `index`-th `_nabla/model/start`; what it returns is the start response. */
type StartHandler = (
  payload: StartPayload,
  host: HostChannel,
  index: number,
) => Effect.Effect<unknown, AcpError.AcpError>;

/** Sends the whole reply and `end` before answering `start`, as a fast host may. */
const replay =
  (replies: ReadonlyArray<ReadonlyArray<string>>): StartHandler =>
  (payload, host, index) =>
    host
      .data(payload.callId, 0, replies[index] ?? [])
      .pipe(Effect.andThen(host.end(payload.callId, "done")), Effect.as({ accepted: true }));

const allowOnce = () =>
  Effect.succeed({ outcome: { outcome: "selected", optionId: "allow_once" } } as const);

const extrudeTool = {
  name: "extrude",
  inputSchema: {
    type: "object",
    properties: { distance_mm: { type: "number" } },
    required: ["distance_mm"],
  },
};

const extruded: ToolHost["call"] = () =>
  Effect.succeed({ content: [{ type: "text", text: "Extruded body b1." }] });

/**
 * Tool servers as the session asks for them: one connection per call, with the servers it was
 * given (each offering `extrude` unless `tools` says otherwise), under the session's policy.
 * Records every connection and every connection whose scope closed.
 */
const makeFakeTools = (
  input: {
    readonly tools?: (server: string) => ServerTools["tools"];
    readonly call?: ToolHost["call"];
    /** Runs while connection `index` is being opened, inside its scope. */
    readonly connecting?: (index: number) => Effect.Effect<void>;
  } = {},
) => {
  const connected: Array<ReadonlyArray<string>> = [];
  const closed: Array<number> = [];
  const connectTools: ServeOptions["connectTools"] = (servers, { policy }) =>
    Effect.gen(function* () {
      const index = connected.length;
      connected.push(servers.map((server) => server.name));
      yield* Effect.addFinalizer(() => Effect.sync(() => closed.push(index)));
      if (input.connecting !== undefined) yield* input.connecting(index);
      const catalog = toolCatalog(
        servers.map((server) => ({
          server: server.name,
          tools: input.tools?.(server.name) ?? [extrudeTool],
        })),
        policy,
      );
      return {
        host: {
          tools: catalog.tools,
          // In memory, a call reaches its server the moment it starts.
          call: (tool, args, boundary) =>
            callAtBoundary(tool, boundary, (input.call ?? extruded)(tool, args, boundary)),
        },
        failures: [],
        collisions: catalog.collisions,
        hidden: catalog.hidden,
      };
    });
  return { connectTools, connected, closed };
};

/** A tool host with no tools, whose connection records its close in `closed`. */
const emptyTools =
  (closed: Array<string>): ServeOptions["connectTools"] =>
  () =>
    Effect.addFinalizer(() => Effect.sync(() => closed.push("cad"))).pipe(
      Effect.as({
        host: { tools: [], call: () => Effect.die("unused") },
        failures: [],
        collisions: [],
        hidden: [],
      }),
    );

const cadServer = { name: "cad", command: "/cad", args: [], env: [] };

/** Answers every permission request with `optionId` and counts the requests in `asked`. */
const answerWith = (optionId: string, asked: Array<string>) => () =>
  Effect.sync(() => {
    asked.push("asked");
    return { outcome: { outcome: "selected", optionId } } as const;
  });

/** What a turn the user stopped leaves at its end in the history. */
const STOPPED_TURN = {
  role: "user",
  content:
    "[The user stopped the request above before it was finished. Do not continue it unless the user asks for it again.]",
};

const modelRoles = (payload: StartPayload | undefined) =>
  (payload?.request.messages as ReadonlyArray<{ readonly role: string }> | undefined)?.map(
    (message) => message.role,
  );

/** Starts the agent and a client acting as the engine. `stop` ends the agent, as its process exiting would. */
const start = (
  input: {
    readonly replies?: ReadonlyArray<ReadonlyArray<string>>;
    readonly onStart?: StartHandler;
    readonly offerModelChannel?: boolean;
    readonly config?: Partial<AgentConfig>;
    readonly options?: Partial<ServeOptions>;
    readonly tools?: ReturnType<typeof makeFakeTools>;
    /** Replaces file system calls the agent makes, for saves that fail. */
    readonly wrapFileSystem?: (fileSystem: FileSystem.FileSystem) => FileSystem.FileSystem;
    readonly permission?: (
      request: AcpCompat.RequestPermissionRequest,
    ) => Effect.Effect<AcpCompat.RequestPermissionResponse, AcpError.AcpError>;
  } = {},
) =>
  Effect.gen(function* () {
    // A child of the test's scope: the agent and its tool servers close before the test's
    // own resources (temporary folders) are released, or earlier with `stop`.
    const scope = yield* Scope.fork(yield* Effect.scope);
    const connection = yield* makeConnection;
    const transport = makeAgentTransport(connection.agent);
    const agentContext = yield* Layer.build(transport.layer).pipe(Scope.provide(scope));
    const tools = input.tools ?? makeFakeTools();
    const realFileSystem = yield* FileSystem.FileSystem;
    const fileSystem = input.wrapFileSystem?.(realFileSystem) ?? realFileSystem;
    const served = yield* serve(
      { ...config, ...input.config },
      {
        devChannel: undefined,
        connectTools: tools.connectTools,
        ...input.options,
      },
      transport.arrivals,
    ).pipe(
      Effect.provide(agentContext),
      Effect.provideService(FileSystem.FileSystem, fileSystem),
      Scope.provide(scope),
    );

    const client = yield* AcpClient.make(connection.client).pipe(Scope.provide(scope));
    const starts: Array<StartPayload> = [];
    const cancels: Array<string> = [];
    const updates: Array<AcpCompat.SessionUpdate> = [];
    const idles = yield* Queue.unbounded<AcpCompat.SessionUpdate>();
    const arrived = yield* Queue.unbounded<AcpCompat.SessionUpdate>();
    const host: HostChannel = {
      data: (callId, seq, payloads) =>
        client.raw.notify(ModelChannelMethod.data, { callId, seq, payloads }),
      end: (callId, outcome, error) =>
        client.raw.notify(ModelChannelMethod.end, {
          callId,
          outcome,
          ...(error === undefined ? {} : { error }),
        }),
    };
    const onStart = input.onStart ?? replay(input.replies ?? []);
    yield* client.handleExtRequest(ModelChannelMethod.start, StartPayload, (payload) =>
      Effect.suspend(() => {
        starts.push(payload);
        return onStart(payload, host, starts.length - 1);
      }),
    );
    yield* client.handleExtNotification(
      ModelChannelMethod.cancel,
      Schema.Struct({ callId: Schema.String }),
      (payload) =>
        Effect.sync(() => {
          cancels.push(payload.callId);
        }),
    );
    yield* client.handleRequestPermission(input.permission ?? allowOnce);
    yield* client.handleSessionUpdate((notification) =>
      Effect.suspend(() => {
        updates.push(notification.update);
        const update = notification.update as { readonly state?: string };
        return Queue.offer(arrived, notification.update).pipe(
          Effect.andThen(
            update.state === "idle" ? Queue.offer(idles, notification.update) : Effect.void,
          ),
        );
      }),
    );
    const initialized = yield* client.agent.initialize({
      protocolVersion: 2,
      clientInfo: { name: "test-host", version: "0.0.0" },
      clientCapabilities:
        (input.offerModelChannel ?? true)
          ? { _meta: { nabla: { modelChannel: { protocols: ["openai_chat"] } } } }
          : {},
    });
    return {
      client,
      initialized,
      starts,
      cancels,
      updates,
      connected: tools.connected,
      closed: tools.closed,
      /** The next idle update, in order. */
      nextIdle: Queue.take(idles),
      /** The next update of any kind, in order. */
      nextUpdate: Queue.take(arrived),
      writeToAgent: connection.writeToAgent,
      answerTo: connection.answerTo,
      requestIdOf: connection.requestIdOf,
      stop: Scope.close(scope, Exit.void),
      /** The host closes the agent's stdin; the agent shuts down as `runAgent` does, then exits. */
      endInput: connection.endAgentInput.pipe(
        Effect.andThen(served.untilInputEnds),
        Effect.andThen(Scope.close(scope, Exit.void)),
      ),
    };
  });

const prompt = (
  client: AcpClient.AcpClient["Service"],
  sessionId: string,
  text: string,
): Effect.Effect<AcpCompat.PromptResponse, AcpError.AcpError> =>
  client.agent.prompt({ sessionId, prompt: [{ type: "text", text }] });

const errorCode = (response: AcpCompat.PromptResponse) =>
  (response.error?.data as { readonly code?: string } | undefined)?.code;

/** The message of the error a request was refused with. */
const refusalOf = (exit: Exit.Exit<unknown, AcpError.AcpError>) =>
  Exit.isFailure(exit) ? (Cause.squash(exit.cause) as { readonly message: string }).message : "";

const noticesOf = (updates: ReadonlyArray<AcpCompat.SessionUpdate>) =>
  updates.flatMap((update) =>
    update.sessionUpdate === "notice"
      ? [(update as { readonly title: string; readonly description: string }).title]
      : [],
  );

/** One JSON-RPC frame as the host writes it. String ids keep answers away from the client. */
const frame = (message: Record<string, unknown>) =>
  `${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`;
const promptFrame = (sessionId: string, id: string, text: string) =>
  frame({
    id,
    method: "session/prompt",
    params: { sessionId, prompt: [{ type: "text", text }] },
  });
const cancelFrame = (sessionId: string) =>
  frame({ method: "session/cancel", params: { sessionId } });

/** The turn boundaries the host saw, in order: `running` and `idle:<stop reason>`. */
const turnStates = (updates: ReadonlyArray<AcpCompat.SessionUpdate>) =>
  updates.flatMap((update) => {
    if (update.sessionUpdate !== "state_update") return [];
    const state = update as { readonly state: string; readonly stopReason?: string };
    return [state.state === "idle" ? `idle:${state.stopReason}` : state.state];
  });

/**
 * A file system whose renames onto `<sessionId>.json` wait while `held` is set: a save of that
 * session that has written its temporary file and cannot finish. `landed` lists the history
 * length of every save that reached a session file, in the order they got there.
 */
const makeHeldSaves = Effect.gen(function* () {
  const started = yield* Queue.unbounded<void>();
  const release = yield* Deferred.make<void>();
  const control = { held: undefined as string | undefined };
  const landed: Array<number> = [];
  const wrap = (fileSystem: FileSystem.FileSystem): FileSystem.FileSystem => ({
    ...fileSystem,
    rename: (from, to) =>
      Effect.gen(function* () {
        const saved = JSON.parse(yield* fileSystem.readFileString(from)) as {
          readonly history: ReadonlyArray<unknown>;
        };
        if (control.held !== undefined && to.endsWith(`${control.held}.json`)) {
          yield* Queue.offer(started, undefined);
          yield* Deferred.await(release);
        }
        yield* fileSystem.rename(from, to);
        landed.push(saved.history.length);
      }),
  });
  return {
    wrap,
    control,
    landed,
    started: Queue.take(started),
    release: Deferred.succeed(release, undefined),
  };
});

describe("nabla-agent over ACP", () => {
  it.effect("runs a tool turn with the model behind the host's channel", () =>
    Effect.gen(function* () {
      const { client, initialized, starts, updates, connected } = yield* start({
        replies: [
          extrudeReply("call_1", '{"distance_mm":5}', usageChunk(120, 30)),
          textReply("Extruded 5 mm.", usageChunk(160, 6)),
        ],
      });
      assert.strictEqual(initialized.agentInfo?.name, "nabla-agent");
      assert.isFalse(initialized.agentCapabilities?.loadSession ?? false);

      const session = yield* client.agent.createSession({
        cwd: "/work",
        mcpServers: [
          { name: "nabla-engine", command: "/engine", args: ["acp-mcp-bridge"], env: [] },
          { name: "cad", command: "/cad", args: [], env: [] },
        ],
        _meta: {
          nabla: { instructions: "You are a CAD agent.", models: ["qwen3:4b"], contextSize: 16384 },
        },
      });
      assert.deepStrictEqual(connected, [["cad"]]);
      const modelOption = session.configOptions?.[0] as {
        readonly id?: string;
        readonly currentValue?: unknown;
      };
      assert.strictEqual(modelOption.id, "model");
      assert.strictEqual(modelOption.currentValue, "qwen3:4b");

      const response = yield* prompt(client, session.sessionId, "Extrude the sketch by 5 mm.");
      assert.strictEqual(response.stopReason, "end_turn");
      assert.deepStrictEqual(response.usage, {
        inputTokens: 280,
        outputTokens: 36,
        totalTokens: 316,
      });

      assert.strictEqual(starts.length, 2);
      assert.strictEqual(starts[0]!.protocol, "openai_chat");
      assert.strictEqual(starts[0]!.modelHint, "qwen3:4b");
      assert.strictEqual(starts[0]!.request.stream, true);
      assert.deepStrictEqual(starts[0]!.request.stream_options, { include_usage: true });
      assert.isUndefined(starts[0]!.request.model);
      assert.deepStrictEqual(
        (starts[1]!.request.messages as ReadonlyArray<{ readonly role: string }>).map(
          (message) => message.role,
        ),
        ["system", "user", "assistant", "tool"],
      );

      const tool = updates.find(
        (update) => update.sessionUpdate === "tool_call_update" && update.status === "completed",
      ) as Extract<AcpCompat.SessionUpdate, { readonly sessionUpdate: "tool_call_update" }>;
      assert.deepStrictEqual(tool.rawOutput, {
        result: { content: [{ type: "text", text: "Extruded body b1." }] },
      });
      const started = updates.find(
        (update) => update.sessionUpdate === "tool_call_update" && update.status === "pending",
      ) as Extract<AcpCompat.SessionUpdate, { readonly sessionUpdate: "tool_call_update" }>;
      assert.deepStrictEqual(started._meta, { is_mcp_tool_call: true });
      assert.deepStrictEqual(started.rawInput, {
        server: "cad",
        tool: "extrude",
        arguments: { distance_mm: 5 },
      });
      assert.isTrue(
        updates.some(
          (update) =>
            update.sessionUpdate === "usage_update" && update.used === 166 && update.size === 16384,
        ),
      );
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.live("runs a real stdio MCP tool end to end, leaving out servers that fail to connect", () =>
    Effect.gen(function* () {
      const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const cwd = yield* fileSystem.makeTempDirectoryScoped();
      const { client, starts, updates } = yield* start({
        replies: [extrudeReply("call_1", '{"distance_mm":5}'), textReply("Extruded 5 mm.")],
        options: {
          connectTools: (servers, options) =>
            connectStdioTools(servers, {
              ...options,
              inheritedEnv: inheritedEnvironment(NodeProcess.env, NodeProcess.platform),
              platform: NodeProcess.platform,
            }).pipe(Effect.provideService(ChildProcessSpawner.ChildProcessSpawner, spawner)),
        },
      });
      const acpServer = (server: StdioServerConfig) => ({
        name: server.name,
        command: server.command,
        args: [...server.args],
        env: [],
      });
      const { sessionId } = yield* client.agent.createSession({
        cwd,
        mcpServers: [
          acpServer(fakeMcpServer("cad")),
          // Cannot start, and speaks only an older MCP revision.
          { name: "missing", command: path.join(cwd, "no-such-server.exe"), args: [], env: [] },
          acpServer(fakeMcpServer("old", { protocolVersion: "2024-11-05" })),
        ],
      });
      const response = yield* prompt(client, sessionId, "Extrude the sketch by 5 mm.");

      assert.strictEqual(response.stopReason, "end_turn");
      assert.deepStrictEqual(noticesOf(updates), [
        'MCP server "missing" is unavailable',
        'MCP server "old" is unavailable',
      ]);
      // A short reason per server, not the MCP client's error text.
      assert.deepStrictEqual(
        updates.flatMap((update) =>
          update.sessionUpdate === "notice"
            ? [(update as { readonly description: string }).description]
            : [],
        ),
        [
          "Its tools are not offered to the model. It could not be started.",
          "Its tools are not offered to the model. It did not complete the MCP handshake on protocol revision 2025-11-25.",
        ],
      );
      assert.deepStrictEqual(
        (
          starts[0]!.request.tools as ReadonlyArray<{
            readonly function: { readonly name: string };
          }>
        ).map((tool) => tool.function.name),
        ["cad__extrude", "cad__environment", "cad__wait"],
      );
      const statuses = updates.flatMap((update) =>
        update.sessionUpdate === "tool_call_update" ? [update.status] : [],
      );
      assert.deepStrictEqual(statuses, ["pending", "in_progress", "completed"]);
      const completed = updates.find(
        (update) => update.sessionUpdate === "tool_call_update" && update.status === "completed",
      ) as Extract<AcpCompat.SessionUpdate, { readonly sessionUpdate: "tool_call_update" }>;
      assert.deepStrictEqual(
        (completed.rawOutput as { readonly result: Record<string, unknown> }).result.content,
        [{ type: "text", text: "Extruded 5 mm." }],
      );
      assert.deepStrictEqual(
        (completed.rawOutput as { readonly result: Record<string, unknown> }).result
          .structuredContent,
        { distance_mm: 5 },
      );
      // The engine's adapter reads `result._meta.source` to label MCP tool rows.
      assert.deepStrictEqual(
        (completed.rawOutput as { readonly result: Record<string, unknown> }).result._meta,
        { source: { kind: "fake-cad" } },
      );
      assert.deepStrictEqual((starts[1]!.request.messages as ReadonlyArray<unknown>).at(-1), {
        role: "tool",
        tool_call_id: "call_1",
        content: "Extruded 5 mm.",
      });
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("cancels a turn over ACP during a model call, an approval, and a tool run", () =>
    Effect.gen(function* () {
      const cancelAt = Effect.fnUntraced(function* (
        host: Effect.Success<ReturnType<typeof start>>,
        reached: Deferred.Deferred<void>,
      ) {
        const { sessionId } = yield* host.client.agent.createSession({
          cwd: "/work",
          mcpServers: [cadServer],
        });
        const turn = yield* prompt(host.client, sessionId, "Extrude.").pipe(Effect.forkChild);
        yield* Deferred.await(reached);
        yield* host.client.agent.cancel({ sessionId });
        const response = yield* Fiber.join(turn);
        assert.strictEqual(response.stopReason, "cancelled");
        return sessionId;
      });
      const statuses = (updates: ReadonlyArray<AcpCompat.SessionUpdate>) =>
        updates.flatMap((update) =>
          update.sessionUpdate === "tool_call_update" ? [update.status] : [],
        );

      // While the host streams the model call: the agent cancels that call.
      const modelStarted = yield* Deferred.make<void>();
      const streaming = yield* start({
        onStart: () =>
          Deferred.succeed(modelStarted, undefined).pipe(Effect.as({ accepted: true })),
      });
      yield* cancelAt(streaming, modelStarted);
      assert.deepStrictEqual(streaming.cancels, [streaming.starts[0]!.callId]);

      // While the user decides on a tool call: the call never runs.
      const asked = yield* Deferred.make<void>();
      const ran: Array<string> = [];
      const approving = yield* start({
        replies: [extrudeReply("call_1", '{"distance_mm":5}')],
        permission: () => Deferred.succeed(asked, undefined).pipe(Effect.andThen(Effect.never)),
        tools: makeFakeTools({
          call: () =>
            Effect.sync(() => {
              ran.push("extrude");
              return { content: [] };
            }),
        }),
      });
      yield* cancelAt(approving, asked);
      assert.deepStrictEqual(ran, []);
      assert.deepStrictEqual(statuses(approving.updates), ["pending", "cancelled"]);

      // While the tool runs: the next turn's model reads that the result is unknown.
      const toolRunning = yield* Deferred.make<void>();
      const running = yield* start({
        replies: [extrudeReply("call_1", '{"distance_mm":5}'), textReply("Not extruded.")],
        tools: makeFakeTools({
          call: () => Deferred.succeed(toolRunning, undefined).pipe(Effect.andThen(Effect.never)),
        }),
      });
      const sessionId = yield* cancelAt(running, toolRunning);
      assert.deepStrictEqual(statuses(running.updates), ["pending", "in_progress", "cancelled"]);
      yield* prompt(running.client, sessionId, "Did it work?");
      assert.deepStrictEqual(
        (running.starts[1]!.request.messages as ReadonlyArray<unknown>).slice(-3),
        [
          {
            role: "tool",
            tool_call_id: "call_1",
            content: "Cancelled while running: the result is unknown.",
          },
          STOPPED_TURN,
          { role: "user", content: "Did it work?" },
        ],
      );
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("closes the call and ends the turn when the host fails the approval request", () =>
    Effect.gen(function* () {
      const ran: Array<string> = [];
      const host = yield* start({
        replies: [extrudeReply("call_1", '{"distance_mm":5}'), textReply("It did not run.")],
        // A JSON-RPC error instead of an answer.
        permission: () => Effect.fail(AcpError.AcpRequestError.internalError("The host failed.")),
        tools: makeFakeTools({
          call: () =>
            Effect.sync(() => {
              ran.push("extrude");
              return { content: [] };
            }),
        }),
      });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [cadServer],
      });
      const response = yield* prompt(host.client, sessionId, "Extrude.");
      assert.strictEqual(response.stopReason, "error");
      assert.deepStrictEqual(ran, []);
      // The card the host opened is closed, once.
      assert.deepStrictEqual(
        host.updates.flatMap((update) =>
          update.sessionUpdate === "tool_call_update" ? [update.status] : [],
        ),
        ["pending", "failed"],
      );
      // The next turn's model reads that the call did not run.
      yield* prompt(host.client, sessionId, "What happened?");
      assert.deepStrictEqual(
        (host.starts[1]!.request.messages as ReadonlyArray<unknown>).slice(-2),
        [
          {
            role: "tool",
            tool_call_id: "call_1",
            content: "Not run: the approval request failed.",
          },
          { role: "user", content: "What happened?" },
        ],
      );
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("applies a cancel read right after a prompt to that prompt", () =>
    Effect.gen(function* () {
      const host = yield* start({ replies: [textReply("Hi.")] });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [],
      });
      // One chunk: the agent reads both frames before the prompt's handler can run. The string
      // id keeps the prompt's answer away from the client, which drops answers it did not ask for.
      const frame = (message: Record<string, unknown>) =>
        `${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`;
      yield* host.writeToAgent(
        frame({
          id: "raw-prompt",
          method: "session/prompt",
          params: { sessionId, prompt: [{ type: "text", text: "Hello" }] },
        }) + frame({ method: "session/cancel", params: { sessionId } }),
      );
      const idle = (yield* host.nextIdle) as { readonly stopReason?: string };
      assert.strictEqual(idle.stopReason, "cancelled");
      assert.strictEqual(host.starts.length, 0);

      // A cancel read before a prompt is not that prompt's: the next turn runs.
      const response = yield* prompt(host.client, sessionId, "Hello again");
      assert.strictEqual(response.stopReason, "end_turn");
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("applies a cancel to the prompts read before it and to no other", () =>
    Effect.gen(function* () {
      const open = Effect.fnUntraced(function* (input: Parameters<typeof start>[0]) {
        const host = yield* start(input);
        const { sessionId } = yield* host.client.agent.createSession({
          cwd: "/work",
          mcpServers: [],
        });
        return { host, sessionId };
      });
      const reply = { replies: [textReply("Hi.")] };

      // Prompt, then cancel, in one chunk: the cancel is that prompt's.
      const first = yield* open(reply);
      yield* first.host.writeToAgent(
        promptFrame(first.sessionId, "raw-1", "Hello") + cancelFrame(first.sessionId),
      );
      yield* first.host.nextIdle;
      assert.deepStrictEqual(turnStates(first.host.updates), ["running", "idle:cancelled"]);
      assert.strictEqual(first.host.starts.length, 0);

      // Cancel, then prompt, in one chunk: the cancel was read first, so the prompt runs.
      const second = yield* open(reply);
      yield* second.host.writeToAgent(
        cancelFrame(second.sessionId) + promptFrame(second.sessionId, "raw-1", "Hello"),
      );
      yield* second.host.nextIdle;
      assert.deepStrictEqual(turnStates(second.host.updates), ["running", "idle:end_turn"]);
      assert.strictEqual(second.host.starts.length, 1);

      // The same order in two chunks.
      const third = yield* open(reply);
      yield* third.host.writeToAgent(cancelFrame(third.sessionId));
      yield* third.host.writeToAgent(promptFrame(third.sessionId, "raw-1", "Hello"));
      yield* third.host.nextIdle;
      assert.deepStrictEqual(turnStates(third.host.updates), ["running", "idle:end_turn"]);
      assert.strictEqual(third.host.starts.length, 1);

      // Prompt, then cancel, in two chunks: the turn is in its model call when the cancel is read.
      const calling = yield* Deferred.make<void>();
      const fourth = yield* open({
        onStart: () => Deferred.succeed(calling, undefined).pipe(Effect.as({ accepted: true })),
      });
      yield* fourth.host.writeToAgent(promptFrame(fourth.sessionId, "raw-1", "Hello"));
      yield* Deferred.await(calling);
      yield* fourth.host.writeToAgent(cancelFrame(fourth.sessionId));
      yield* fourth.host.nextIdle;
      assert.deepStrictEqual(turnStates(fourth.host.updates), ["running", "idle:cancelled"]);
      assert.deepStrictEqual(fourth.host.cancels, [fourth.host.starts[0]!.callId]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("applies only a cancel ACP accepts, to the prompt whose request id came first", () =>
    Effect.gen(function* () {
      const open = Effect.fnUntraced(function* () {
        const host = yield* start({ replies: [textReply("Hi."), textReply("Hi again.")] });
        const { sessionId } = yield* host.client.agent.createSession({
          cwd: "/work",
          mcpServers: [],
        });
        return { host, sessionId };
      });

      // `_meta` must be an object: ACP refuses this cancel and never calls the cancel handler,
      // so it must not cancel the prompt read before it either.
      const refused = yield* open();
      yield* refused.host.writeToAgent(
        promptFrame(refused.sessionId, "raw-1", "Hello") +
          frame({ method: "session/cancel", params: { sessionId: refused.sessionId, _meta: [] } }),
      );
      yield* refused.host.nextIdle;
      assert.deepStrictEqual(turnStates(refused.host.updates), ["running", "idle:end_turn"]);
      assert.strictEqual(refused.host.starts.length, 1);

      // A later frame reusing a request id that is still in use does not take over its place in
      // the input: the cancel read after the first prompt still cancels that prompt.
      const reused = yield* open();
      yield* reused.host.writeToAgent(
        promptFrame(reused.sessionId, "raw-1", "Hello") +
          cancelFrame(reused.sessionId) +
          promptFrame(reused.sessionId, "raw-1", "Again"),
      );
      yield* reused.host.nextIdle;
      assert.deepStrictEqual(turnStates(reused.host.updates).slice(0, 2), [
        "running",
        "idle:cancelled",
      ]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("refuses a prompt read before the turn before it sent its idle update", () =>
    Effect.gen(function* () {
      /** A session whose first turn is in a model call that sends nothing. */
      const open = Effect.fnUntraced(function* () {
        const calling = yield* Deferred.make<void>();
        const host = yield* start({
          // The first call is accepted and sends nothing; the second answers.
          onStart: (payload, channel, index) =>
            index === 0
              ? Deferred.succeed(calling, undefined).pipe(Effect.as({ accepted: true }))
              : replay([[], textReply("Second.")])(payload, channel, index),
        });
        const { sessionId } = yield* host.client.agent.createSession({
          cwd: "/work",
          mcpServers: [],
        });
        yield* host.writeToAgent(promptFrame(sessionId, "raw-1", "One"));
        yield* Deferred.await(calling);
        return { host, sessionId };
      });
      const active = "A turn is still active";
      const oneStoppedThenOne = ["running", "idle:cancelled", "running", "idle:end_turn"];

      // The engine's client ends its one waiting prompt on the session's next idle update. A
      // prompt accepted during the first turn would be ended by that turn's idle update, with
      // that turn's stop reason and usage. It is refused instead.
      const engine = yield* open();
      const second = yield* Effect.forkChild(
        Effect.exit(prompt(engine.host.client, engine.sessionId, "Two")),
        { startImmediately: true },
      );
      yield* engine.host.client.agent.cancel({ sessionId: engine.sessionId });
      assert.include(refusalOf(yield* Fiber.join(second)), active);
      yield* engine.host.nextIdle;
      // After the idle update the next prompt runs, and its outcome is its own.
      const third = yield* prompt(engine.host.client, engine.sessionId, "Three");
      assert.strictEqual(third.stopReason, "end_turn");
      // The idle update that ended it has reached the update handler too.
      yield* engine.host.nextIdle;
      assert.deepStrictEqual(turnStates(engine.host.updates), oneStoppedThenOne);
      // The model reads the first request as stopped, not as one still to be done.
      assert.deepStrictEqual(engine.host.starts[1]!.request.messages, [
        { role: "user", content: "One" },
        STOPPED_TURN,
        { role: "user", content: "Three" },
      ]);

      // Stop, then a new message at once, in one chunk: the cancel ends the running turn, and
      // the prompt is refused because that turn's idle update is not out yet.
      const stopFirst = yield* open();
      yield* stopFirst.host.writeToAgent(
        cancelFrame(stopFirst.sessionId) + promptFrame(stopFirst.sessionId, "raw-2", "Two"),
      );
      // The other order: the prompt is refused, and the cancel read after it reaches the
      // running turn, whose prompt was read before it.
      const promptFirst = yield* open();
      yield* promptFirst.host.writeToAgent(
        promptFrame(promptFirst.sessionId, "raw-2", "Two") + cancelFrame(promptFirst.sessionId),
      );
      for (const { host, sessionId } of [stopFirst, promptFirst]) {
        yield* host.nextIdle;
        // One turn ran and was stopped, and the session takes a prompt again.
        assert.strictEqual((yield* prompt(host.client, sessionId, "Three")).stopReason, "end_turn");
        yield* host.nextIdle;
        assert.include(host.answerTo("raw-2")?.error?.message, active);
        assert.deepStrictEqual(turnStates(host.updates), oneStoppedThenOne);
        assert.deepStrictEqual(host.cancels, [host.starts[0]!.callId]);
      }
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("takes nothing for the next turn before the turn before it sent its idle update", () =>
    Effect.gen(function* () {
      const stateDir = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
      const saves = yield* makeHeldSaves;
      const host = yield* start({
        config: { stateDir },
        replies: [textReply("One."), textReply("Two.")],
        wrapFileSystem: saves.wrap,
      });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [cadServer],
      });
      saves.control.held = sessionId;
      const send = (text: string) =>
        host.client.raw.request("session/prompt", {
          sessionId,
          prompt: [{ type: "text", text }],
        });
      yield* send("First");
      // The first turn's body has ended; its save cannot finish, so its idle update waits.
      yield* saves.started;
      // Until that idle update is out the session takes no prompt, and no resume with other
      // servers either.
      assert.include(refusalOf(yield* Effect.exit(send("Second"))), "A turn is still active");
      const resumed = yield* Effect.exit(
        host.client.agent.resumeSession({ sessionId, cwd: "/work", mcpServers: [] }),
      );
      assert.isTrue(Exit.isFailure(resumed));
      assert.deepStrictEqual(turnStates(host.updates), ["running"]);
      assert.strictEqual(host.starts.length, 1);

      saves.control.held = undefined;
      yield* saves.release;
      yield* host.nextIdle;
      assert.strictEqual((yield* prompt(host.client, sessionId, "Third")).stopReason, "end_turn");
      yield* host.nextIdle;
      assert.deepStrictEqual(turnStates(host.updates), [
        "running",
        "idle:end_turn",
        "running",
        "idle:end_turn",
      ]);
      assert.strictEqual(host.starts.length, 2);
      assert.strictEqual(host.connected.length, 1);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("ends a turn whose save does not finish, without holding other requests", () =>
    Effect.gen(function* () {
      const realFileSystem = yield* FileSystem.FileSystem;
      const stateDir = yield* realFileSystem.makeTempDirectoryScoped();
      const saves = yield* makeHeldSaves;
      const calling = yield* Deferred.make<void>();
      const host = yield* start({
        config: { stateDir, saveTimeout: "10 seconds" },
        // The first call is accepted and sends nothing; the later ones answer.
        onStart: (payload, channel, index) =>
          index === 0
            ? Deferred.succeed(calling, undefined).pipe(Effect.as({ accepted: true }))
            : replay([[], textReply("Two."), textReply("Three.")])(payload, channel, index),
        wrapFileSystem: saves.wrap,
      });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [],
      });
      saves.control.held = sessionId;
      const turn = yield* Effect.forkChild(prompt(host.client, sessionId, "One"));
      yield* Deferred.await(calling);
      yield* host.client.agent.cancel({ sessionId });
      // The cancelled turn is saving, and the disk does not answer.
      yield* saves.started;
      // Neither the cancel nor the stuck save holds the agent's input: another request is answered.
      const other = yield* host.client.agent.createSession({ cwd: "/work", mcpServers: [] });
      assert.notStrictEqual(other.sessionId, sessionId);
      assert.deepStrictEqual(turnStates(host.updates), ["running"]);

      // At the deadline the turn ends, and says that it was not saved.
      yield* TestClock.adjust("10 seconds");
      assert.strictEqual((yield* Fiber.join(turn)).stopReason, "cancelled");
      assert.deepStrictEqual(noticesOf(host.updates), ["The session could not be saved"]);

      // The disk answers while the next turns run. The old write lands before any newer
      // snapshot, never after one (`sessionStore.test.ts` holds the writes to show the order).
      const second = yield* Effect.forkChild(prompt(host.client, sessionId, "Two"));
      saves.control.held = undefined;
      yield* saves.release;
      assert.strictEqual((yield* Fiber.join(second)).stopReason, "end_turn");
      assert.strictEqual((yield* prompt(host.client, sessionId, "Three")).stopReason, "end_turn");
      assert.deepStrictEqual(noticesOf(host.updates), ["The session could not be saved"]);
      assert.deepStrictEqual(
        saves.landed,
        saves.landed.toSorted((a, b) => a - b),
      );
      const saved = JSON.parse(
        yield* realFileSystem.readFileString(`${stateDir}/${sessionId}.json`),
      ) as { readonly history: ReadonlyArray<{ readonly content: string }> };
      // The stopped turn is saved with its note, so a resume reads it as stopped too.
      assert.deepStrictEqual(
        saved.history.map((message) => message.content),
        ["One", STOPPED_TURN.content, "Two", "Two.", "Three", "Three."],
      );
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("drops a token count that a turn on the previous model reports after a change", () =>
    Effect.gen(function* () {
      const calling = yield* Deferred.make<{
        readonly callId: string;
        readonly channel: HostChannel;
      }>();
      const host = yield* start({
        // The first call is accepted and answered later; the second answers at once.
        onStart: (payload, channel, index) =>
          index === 0
            ? Deferred.succeed(calling, { callId: payload.callId, channel }).pipe(
                Effect.as({ accepted: true }),
              )
            : replay([[], textReply("Two.")])(payload, channel, index),
      });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [],
        _meta: { nabla: { models: ["model-a", "model-b"], contextSize: 16384 } },
      });
      const first = yield* Effect.forkChild(prompt(host.client, sessionId, "One"));
      const { callId, channel } = yield* Deferred.await(calling);
      // The model changes while model A's call is out.
      yield* host.client.agent.setSessionConfigOption({
        sessionId,
        configId: "model",
        value: "model-b",
      });
      // Model A then reports its input as nearly the whole window, in its own tokens.
      yield* channel.data(callId, 0, textReply("One.", usageChunk(16_380, 5)));
      yield* channel.end(callId, "done");
      assert.strictEqual((yield* Fiber.join(first)).stopReason, "end_turn");

      // Model B's first request is measured without that count, and fits.
      const second = yield* prompt(host.client, sessionId, "Two");
      assert.strictEqual(second.stopReason, "end_turn");
      assert.strictEqual(host.starts[1]!.modelHint, "model-b");
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect(
    "answers a close at once, and closes the tool servers after the turn's idle update",
    () =>
      Effect.gen(function* () {
        const calling = yield* Deferred.make<void>();
        const host = yield* start({
          onStart: () => Deferred.succeed(calling, undefined).pipe(Effect.as({ accepted: true })),
        });
        const { sessionId } = yield* host.client.agent.createSession({
          cwd: "/work",
          mcpServers: [cadServer],
        });
        yield* host.writeToAgent(promptFrame(sessionId, "raw-1", "One"));
        yield* Deferred.await(calling);
        yield* host.client.agent.closeSession({ sessionId });
        // To the host the session is gone from the moment its close was answered.
        assert.isTrue(Exit.isFailure(yield* Effect.exit(prompt(host.client, sessionId, "Two"))));
        yield* host.nextIdle;
        assert.deepStrictEqual(turnStates(host.updates), ["running", "idle:cancelled"]);
        assert.deepStrictEqual(host.cancels, [host.starts[0]!.callId]);
        // Requests are handled in order, so this answer comes after the connections closed.
        yield* Effect.exit(host.client.agent.closeSession({ sessionId }));
        assert.deepStrictEqual(host.closed, [0]);
      }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("ends the turn with a coded error when no model channel may be used", () =>
    Effect.gen(function* () {
      const devCalls: Array<unknown> = [];
      const devChannel: ModelChannel = {
        protocol: "openai_chat",
        start: (call) =>
          Effect.sync(() => {
            devCalls.push(call);
            return Stream.fromArray([...textReply("From the dev server."), STREAM_DONE]);
          }),
      };
      const cases = [
        {
          offerModelChannel: false,
          devChannel: undefined,
          code: NablaErrorCode.modelChannelUnavailable,
        },
        // Direct HTTP never wins over a channel the host offers.
        { offerModelChannel: true, devChannel, code: NablaErrorCode.devChannelConflict },
      ];
      for (const { offerModelChannel, devChannel, code } of cases) {
        const { client, starts } = yield* start({ offerModelChannel, options: { devChannel } });
        const session = yield* client.agent.createSession({ cwd: "/work", mcpServers: [] });
        const response = yield* prompt(client, session.sessionId, "Hello");
        assert.strictEqual(response.stopReason, "error");
        assert.strictEqual(errorCode(response), code);
        assert.strictEqual(starts.length, 0);
      }
      assert.deepStrictEqual(devCalls, []);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect(
    "ends each host channel call the right way, cancelling it only when the agent ended it",
    () =>
      Effect.gen(function* () {
        const accepted = { accepted: true };
        const hostError = (code: string) => ({
          code,
          message: "The host says no.",
          retryable: false,
          status: 404,
        });
        const bulk = Array.from({ length: MAX_EARLY_PAYLOAD_CHARS / 10_000 + 1 }, () =>
          chunk({ content: "x".repeat(10_000) }),
        );
        const cases: ReadonlyArray<{
          readonly name: string;
          readonly onStart: StartHandler;
          readonly stopReason: string;
          readonly code?: string;
          readonly cancels: number;
        }> = [
          {
            name: "data and end before the start answer",
            onStart: replay([textReply("Hello.")]),
            stopReason: "end_turn",
            cancels: 0,
          },
          {
            name: "a skipped seq",
            onStart: (payload, host) =>
              host
                .data(payload.callId, 0, [chunk({ content: "Hel" })])
                .pipe(
                  Effect.andThen(host.data(payload.callId, 2, [chunk({ content: "lo" })])),
                  Effect.as(accepted),
                ),
            stopReason: "error",
            code: NablaErrorCode.modelStreamMalformed,
            cancels: 1,
          },
          {
            name: "a repeated seq",
            onStart: (payload, host) =>
              host
                .data(payload.callId, 0, [chunk({ content: "Hel" })])
                .pipe(
                  Effect.andThen(host.data(payload.callId, 0, [chunk({ content: "Hel" })])),
                  Effect.as(accepted),
                ),
            stopReason: "error",
            code: NablaErrorCode.modelStreamMalformed,
            cancels: 1,
          },
          {
            name: "too much data before the start answer",
            onStart: (payload, host) =>
              host
                .data(payload.callId, 0, bulk)
                .pipe(Effect.andThen(host.end(payload.callId, "done")), Effect.as(accepted)),
            stopReason: "error",
            code: NablaErrorCode.modelStreamMalformed,
            cancels: 1,
          },
          {
            name: "end with an error",
            onStart: (payload, host) =>
              host
                .end(payload.callId, "error", hostError(NablaErrorCode.modelNotFound))
                .pipe(Effect.as(accepted)),
            stopReason: "error",
            code: NablaErrorCode.modelNotFound,
            cancels: 0,
          },
          {
            name: "end cancelled by the host",
            onStart: (payload, host) =>
              host.end(payload.callId, "cancelled").pipe(Effect.as(accepted)),
            stopReason: "cancelled",
            cancels: 0,
          },
          {
            name: "a refused start",
            onStart: () =>
              Effect.succeed({
                accepted: false,
                error: hostError(NablaErrorCode.contextOverflow),
              }),
            stopReason: "error",
            code: NablaErrorCode.contextOverflow,
            cancels: 0,
          },
          {
            name: "a refused start with a code the agent does not know",
            onStart: () => Effect.succeed({ accepted: false, error: hostError("gateway.busy") }),
            stopReason: "error",
            code: NablaErrorCode.modelChannelUnavailable,
            cancels: 0,
          },
        ];
        for (const { name, onStart, stopReason, code, cancels } of cases) {
          const host = yield* start({ onStart });
          const { sessionId } = yield* host.client.agent.createSession({
            cwd: "/work",
            mcpServers: [],
          });
          const response = yield* prompt(host.client, sessionId, "Hello");
          assert.strictEqual(response.stopReason, stopReason, name);
          assert.strictEqual(errorCode(response), code, name);
          // The agent sends `cancel` before its idle update, and the host reads both in order.
          assert.deepStrictEqual(
            host.cancels,
            host.starts.slice(0, cancels).map((payload) => payload.callId),
            name,
          );
          yield* host.stop;
        }
      }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("refuses MCP servers that share a name, and says so on the next turn", () =>
    Effect.gen(function* () {
      const devServer = (name: string) => ({ name, command: `/dev/${name}`, args: [], env: {} });
      const { client, updates, connected } = yield* start({
        replies: [textReply("Hi.")],
        config: { devMcpServers: [devServer("cad"), devServer("nabla-engine")] },
      });
      const session = yield* client.agent.createSession({
        cwd: "/work",
        mcpServers: [
          // A second `cad` would take calls approved against the first one's schema.
          cadServer,
          // A separator in a server name is fine; only colliding model names hide tools.
          { name: "cad__part", command: "/cad-part", args: [], env: [] },
          { name: "sketch", command: "/sketch", args: [], env: [] },
        ],
      });
      // The engine's server stays hidden wherever it is declared.
      assert.deepStrictEqual(connected, [["cad__part", "sketch"]]);
      yield* prompt(client, session.sessionId, "Hello");
      assert.deepStrictEqual(noticesOf(updates), ['MCP server "cad" was not started']);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("starts no server and offers no tool whose name holds a control character", () =>
    Effect.gen(function* () {
      const nul = String.fromCharCode(0);
      const { client, updates, connected, starts } = yield* start({
        replies: [textReply("Hi.")],
        tools: makeFakeTools({
          tools: () => [extrudeTool, { ...extrudeTool, name: `ex${nul}trude` }],
        }),
      });
      const session = yield* client.agent.createSession({
        cwd: "/work",
        mcpServers: [cadServer, { ...cadServer, name: `cad${nul}x` }],
      });
      assert.deepStrictEqual(connected, [["cad"]]);
      yield* prompt(client, session.sessionId, "Hello");
      // A notice shows the name without the character.
      assert.deepStrictEqual(noticesOf(updates), [
        'MCP server "cad?x" was not started',
        '1 tool of MCP server "cad" is hidden',
      ]);
      assert.deepStrictEqual(
        (
          starts[0]!.request.tools as ReadonlyArray<{
            readonly function: { readonly name: string };
          }>
        ).map((tool) => tool.function.name),
        ["cad__extrude"],
      );
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("caps a notice's text at 500 characters, whatever the names in it", () =>
    Effect.gen(function* () {
      const { client, updates } = yield* start({ replies: [textReply("Hi.")] });
      const long = { name: "n".repeat(600), command: "/long", args: [], env: [] };
      const session = yield* client.agent.createSession({
        cwd: "/work",
        mcpServers: [long, long],
      });
      yield* prompt(client, session.sessionId, "Hello");
      const notice = updates.find((update) => update.sessionUpdate === "notice") as {
        readonly title: string;
        readonly description: string;
      };
      assert.strictEqual(notice.title.length, 500);
      assert.isAtMost(notice.description.length, 500);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.live(
    "hides every tool that shares a model name, and runs the others by their exact pair",
    () =>
      Effect.gen(function* () {
        const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
        const cwd = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
        const call = (id: string, name: string) => ({
          index: Number(id.slice(-1)),
          id,
          type: "function",
          function: { name, arguments: "{}" },
        });
        const { client, starts, updates } = yield* start({
          replies: [
            [
              chunk({
                tool_calls: [
                  call("call_0", "cad___inspect"),
                  call("call_1", "cad__part__inspect"),
                  call("call_2", "sketch__v2__draw"),
                ],
              }),
              chunk({}, "tool_calls"),
              usageChunk(20, 8),
            ],
            textReply("Drew it."),
          ],
          options: {
            connectTools: (servers, options) =>
              connectStdioTools(servers, {
                ...options,
                inheritedEnv: inheritedEnvironment(NodeProcess.env, NodeProcess.platform),
                platform: NodeProcess.platform,
              }).pipe(Effect.provideService(ChildProcessSpawner.ChildProcessSpawner, spawner)),
          },
        });
        const acpServer = (server: StdioServerConfig) => ({
          name: server.name,
          command: server.command,
          args: [...server.args],
          env: [],
        });
        const { sessionId } = yield* client.agent.createSession({
          cwd,
          mcpServers: [
            // `cad_` + `inspect` and `cad` + `_inspect` are both `cad___inspect`.
            acpServer(fakeMcpServer("cad_", { tools: ["inspect"] })),
            // `cad` + `part__inspect` and `cad__part` + `inspect` are both `cad__part__inspect`.
            acpServer(fakeMcpServer("cad", { tools: ["_inspect", "part__inspect"] })),
            acpServer(fakeMcpServer("cad__part", { tools: ["inspect"] })),
            acpServer(fakeMcpServer("sketch__v2", { tools: ["draw"] })),
          ],
        });
        const response = yield* prompt(client, sessionId, "Inspect the part, then draw.");
        assert.strictEqual(response.stopReason, "end_turn");

        const offered = (
          starts[0]!.request.tools as ReadonlyArray<{
            readonly function: { readonly name: string };
          }>
        ).map((tool) => tool.function.name);
        assert.deepStrictEqual(offered, ["sketch__v2__draw"]);
        assert.deepStrictEqual(noticesOf(updates), [
          'Tools named "cad___inspect" are hidden',
          'Tools named "cad__part__inspect" are hidden',
        ]);
        // Only the visible pair ran; a hidden name is an unknown tool, whichever pair it could mean.
        const ran = updates.flatMap((update) =>
          update.sessionUpdate === "tool_call_update" && update.status === "completed"
            ? [
                (update.rawOutput as { readonly result: { readonly content: unknown } }).result
                  .content,
              ]
            : [],
        );
        assert.deepStrictEqual(ran, [[{ type: "text", text: "sketch__v2 ran draw" }]]);
        const answers = (starts[1]!.request.messages as ReadonlyArray<{ readonly content: string }>)
          .slice(-3)
          .map((message) => message.content);
        assert.include(answers[0], 'no tool is named "cad___inspect"');
        assert.include(answers[1], 'no tool is named "cad__part__inspect"');
        assert.strictEqual(answers[2], "sketch__v2 ran draw");
      }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("asks again for a tool after the agent restarts and resumes the session", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const stateDir = yield* fileSystem.makeTempDirectoryScoped();
      const asked: Array<string> = [];
      const first = yield* start({
        config: { stateDir },
        replies: [extrudeReply("call_1", '{"distance_mm":5}'), textReply("Done.")],
        permission: answerWith("allow_always", asked),
      });
      const { sessionId } = yield* first.client.agent.createSession({
        cwd: "/work",
        mcpServers: [cadServer],
      });
      yield* prompt(first.client, sessionId, "Extrude by 5 mm.");
      assert.strictEqual(asked.length, 1);
      // The turn saves after its idle update; stopping waits for that, as a process exit would not.
      yield* first.stop;
      const saved = JSON.parse(
        yield* fileSystem.readFileString(path.join(stateDir, `${sessionId}.json`)),
      ) as Record<string, unknown>;
      assert.notProperty(saved, "allowAlways");
      assert.strictEqual((saved["history"] as ReadonlyArray<unknown>).length, 4);

      // A new process over the same directory: the history comes back, the approval does not.
      const second = yield* start({
        config: { stateDir },
        replies: [extrudeReply("call_2", '{"distance_mm":2}'), textReply("Done again.")],
        permission: answerWith("allow_once", asked),
      });
      yield* second.client.agent.resumeSession({
        sessionId,
        cwd: "/work",
        mcpServers: [cadServer],
      });
      const response = yield* prompt(second.client, sessionId, "Now 2 mm.");
      assert.strictEqual(response.stopReason, "end_turn");
      assert.strictEqual(asked.length, 2);
      assert.deepStrictEqual(modelRoles(second.starts[0]), [
        "user",
        "assistant",
        "tool",
        "assistant",
        "user",
      ]);

      // A file whose content names another session is not that session.
      yield* fileSystem.writeFileString(
        path.join(stateDir, "session-b.json"),
        JSON.stringify({ ...saved, sessionId: "session-c" }),
      );
      const misnamed = yield* Effect.exit(
        second.client.agent.resumeSession({ sessionId: "session-b", cwd: "/work", mcpServers: [] }),
      );
      assert.isTrue(Exit.isFailure(misnamed));
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect('does not read an "Always allow" an older saved file still carries', () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const stateDir = yield* fileSystem.makeTempDirectoryScoped();
      const asked: Array<string> = [];
      const sessionId = "saved-with-approvals";
      // As an agent before approvals stopped being saved wrote the file.
      yield* fileSystem.writeFileString(
        path.join(stateDir, `${sessionId}.json`),
        JSON.stringify({
          version: 1,
          sessionId,
          cwd: "/work",
          meta: {},
          history: [],
          allowAlways: ["cad\u0000extrude"],
        }),
      );
      const host = yield* start({
        config: { stateDir },
        replies: [extrudeReply("call_1", '{"distance_mm":5}'), textReply("Done.")],
        permission: answerWith("allow_once", asked),
      });
      yield* host.client.agent.resumeSession({
        sessionId,
        cwd: "/work",
        mcpServers: [cadServer],
        _meta: { nabla: {} },
      });
      const response = yield* prompt(host.client, sessionId, "Extrude.");
      assert.strictEqual(response.stopReason, "end_turn");
      assert.strictEqual(asked.length, 1);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("keeps an older file's model until the host sends a list to check it against", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const stateDir = yield* fileSystem.makeTempDirectoryScoped();
      const sessionId = "saved-by-format-1";
      const file = path.join(stateDir, `${sessionId}.json`);
      yield* fileSystem.writeFileString(
        file,
        JSON.stringify({
          version: 1,
          sessionId,
          model: "model-b",
          history: [
            { role: "user", content: "Hello" },
            { role: "assistant", content: "Hi." },
          ],
        }),
      );
      const host = yield* start({
        config: { stateDir },
        replies: [textReply("Still here."), textReply("Again.")],
      });
      const resume = (models?: ReadonlyArray<string>) =>
        host.client.agent.resumeSession({
          sessionId,
          cwd: "/work",
          mcpServers: [],
          ...(models === undefined ? {} : { _meta: { nabla: { models } } }),
        });
      const selected = (response: AcpCompat.ResumeSessionResponse) => {
        const [option] = response.configOptions ?? [];
        return (option as { readonly currentValue?: unknown } | undefined)?.currentValue;
      };

      // Without `_meta.nabla` the agent has no list of models, so it offers no choice. A turn
      // in between saves the session without losing the selection it could not check.
      assert.isUndefined(selected(yield* resume()));
      assert.strictEqual((yield* prompt(host.client, sessionId, "Still?")).stopReason, "end_turn");
      const saved = JSON.parse(yield* fileSystem.readFileString(file)) as {
        readonly model?: string;
      };
      assert.strictEqual(saved.model, "model-b");

      // The host then sends its list. The saved selection is on it, so it stands.
      assert.strictEqual(selected(yield* resume(["model-a", "model-b"])), "model-b");
      assert.strictEqual((yield* prompt(host.client, sessionId, "Again?")).stopReason, "end_turn");
      assert.strictEqual(host.starts[1]!.modelHint, "model-b");
      // A list without it falls back to the list's first model.
      assert.strictEqual(selected(yield* resume(["model-c", "model-a"])), "model-c");
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("applies new servers or tool policy when a live session resumes", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const stateDir = yield* fileSystem.makeTempDirectoryScoped();
      const asked: Array<string> = [];
      const turn = [extrudeReply("call_1", '{"distance_mm":5}'), textReply("Done.")];
      const { client, connected, starts } = yield* start({
        config: { stateDir },
        replies: [...turn, ...turn, ...turn, textReply("I cannot extrude.")],
        permission: answerWith("allow_always", asked),
      });
      const cad = { name: "cad", command: "/cad", args: [], env: [] };
      const { sessionId } = yield* client.agent.createSession({ cwd: "/work", mcpServers: [cad] });
      yield* prompt(client, sessionId, "Extrude.");
      assert.strictEqual(asked.length, 1);

      // The same setup keeps the connection and the approval.
      yield* client.agent.resumeSession({ sessionId, cwd: "/work", mcpServers: [cad] });
      yield* prompt(client, sessionId, "Again.");
      assert.strictEqual(connected.length, 1);
      assert.strictEqual(asked.length, 1);

      // Another executable behind the same name is another tool: reconnect and ask again.
      yield* client.agent.resumeSession({
        sessionId,
        cwd: "/work",
        mcpServers: [{ ...cad, command: "/other-cad" }],
      });
      assert.strictEqual(connected.length, 2);
      yield* prompt(client, sessionId, "Once more.");
      assert.strictEqual(asked.length, 2);

      yield* client.agent.resumeSession({
        sessionId,
        cwd: "/work",
        mcpServers: [{ ...cad, command: "/other-cad" }],
        _meta: { nabla: { toolPolicy: { deny: [{ server: "cad", tool: "extrude" }] } } },
      });
      assert.strictEqual(connected.length, 3);
      yield* prompt(client, sessionId, "And again.");
      assert.isUndefined(starts.at(-1)!.request.tools);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("closes a session, then resumes it from disk without listing or replaying", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const stateDir = yield* fileSystem.makeTempDirectoryScoped();
      const closed: Array<string> = [];
      const host = yield* start({
        config: { stateDir },
        replies: [textReply("Hi."), textReply("Hi again.")],
        options: {
          connectTools: emptyTools(closed),
        },
      });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [],
      });
      yield* prompt(host.client, sessionId, "Hello");
      yield* host.client.agent.closeSession({ sessionId });
      assert.deepStrictEqual(closed, ["cad"]);
      assert.isTrue(Exit.isFailure(yield* Effect.exit(prompt(host.client, sessionId, "Still?"))));

      // The engine restores the chat it saved; the agent continues only the model's history.
      const listed = yield* host.client.agent.listSessions({ cwd: "/work" });
      assert.deepStrictEqual(listed.sessions, []);
      const seen = host.updates.length;
      // `loadSession` is ACP v2's `session/resume` with `replayFrom: {type: "start"}`.
      yield* host.client.agent.loadSession({ sessionId, cwd: "/work", mcpServers: [] });
      assert.strictEqual(host.updates.length, seen);
      const response = yield* prompt(host.client, sessionId, "Again.");
      assert.strictEqual(response.stopReason, "end_turn");
      assert.deepStrictEqual(modelRoles(host.starts[1]), ["user", "assistant", "user"]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("resumes a closed session from its newest history while its save is still out", () =>
    Effect.gen(function* () {
      const realFileSystem = yield* FileSystem.FileSystem;
      const stateDir = yield* realFileSystem.makeTempDirectoryScoped();
      const saves = yield* makeHeldSaves;
      const host = yield* start({
        config: { stateDir, saveTimeout: "10 seconds" },
        replies: [textReply("One."), textReply("Two.")],
        wrapFileSystem: saves.wrap,
      });
      const meta = { nabla: { models: ["model-a", "model-b"] } };
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [],
        _meta: meta,
      });
      saves.control.held = sessionId;
      const turn = yield* Effect.forkChild(prompt(host.client, sessionId, "One"));
      // The turn's save cannot finish; at the deadline the turn ends and says so.
      yield* saves.started;
      yield* TestClock.adjust("10 seconds");
      assert.strictEqual((yield* Fiber.join(turn)).stopReason, "end_turn");
      assert.deepStrictEqual(noticesOf(host.updates), ["The session could not be saved"]);
      // A model change right before the close is saved in the background, behind that write.
      yield* host.client.agent.setSessionConfigOption({
        sessionId,
        configId: "model",
        value: "model-b",
      });
      yield* host.client.agent.closeSession({ sessionId });

      // The file still holds the empty history `session/new` wrote. The resume continues from
      // the turn and the model the agent holds, not from that file.
      const resumed = yield* host.client.agent.resumeSession({
        sessionId,
        cwd: "/work",
        mcpServers: [],
        _meta: meta,
      });
      const [modelOption] = resumed.configOptions ?? [];
      assert.strictEqual(
        (modelOption as { readonly currentValue?: unknown } | undefined)?.currentValue,
        "model-b",
      );
      saves.control.held = undefined;
      yield* saves.release;
      assert.strictEqual((yield* prompt(host.client, sessionId, "Two")).stopReason, "end_turn");
      assert.strictEqual(host.starts[1]!.modelHint, "model-b");
      assert.deepStrictEqual(
        (host.starts[1]!.request.messages as ReadonlyArray<{ readonly content: string }>).map(
          (message) => message.content,
        ),
        ["One", "One.", "Two"],
      );
      // Nothing was lost on the way to the disk either: the late writes landed in order.
      const saved = JSON.parse(
        yield* realFileSystem.readFileString(`${stateDir}/${sessionId}.json`),
      ) as {
        readonly model: string;
        readonly history: ReadonlyArray<{ readonly content: string }>;
      };
      assert.strictEqual(saved.model, "model-b");
      assert.deepStrictEqual(
        saved.history.map((message) => message.content),
        ["One", "One.", "Two", "Two."],
      );
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("refuses to resume a session whose newest history never reached the disk", () =>
    Effect.gen(function* () {
      const stateDir = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
      const disk = { refuses: false };
      const host = yield* start({
        config: { stateDir },
        replies: [textReply("One.")],
        wrapFileSystem: (fileSystem) => ({
          ...fileSystem,
          rename: (from, to) =>
            disk.refuses
              ? Effect.fail(
                  PlatformError.systemError({
                    _tag: "NotFound",
                    module: "FileSystem",
                    method: "rename",
                  }),
                )
              : fileSystem.rename(from, to),
        }),
      });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [],
      });
      disk.refuses = true;
      assert.strictEqual((yield* prompt(host.client, sessionId, "One")).stopReason, "end_turn");
      assert.deepStrictEqual(noticesOf(host.updates), ["The session could not be saved"]);
      yield* host.client.agent.closeSession({ sessionId });

      // The file is the one `session/new` wrote, without the turn. Continuing from it would
      // drop the turn without a word, so the resume is refused, and says why.
      const resumed = yield* Effect.exit(
        host.client.agent.resumeSession({ sessionId, cwd: "/work", mcpServers: [] }),
      );
      assert.include(refusalOf(resumed), "was not saved");
      assert.strictEqual(host.connected.length, 1);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("saves a turn before its idle update, trying a refused rename again", () =>
    Effect.gen(function* () {
      const realFileSystem = yield* FileSystem.FileSystem;
      const stateDir = yield* realFileSystem.makeTempDirectoryScoped();
      const temporaries: Array<string> = [];
      const refused = yield* Queue.unbounded<void>();
      let refusals = 0;
      const host = yield* start({
        config: { stateDir },
        replies: [textReply("Hi."), textReply("Hi again.")],
        wrapFileSystem: (fileSystem) => ({
          ...fileSystem,
          rename: (from, to) =>
            Effect.suspend(() => {
              temporaries.push(from);
              if (refusals === 0) return fileSystem.rename(from, to);
              refusals -= 1;
              // What Node reports for EPERM, as Windows answers while the target is held open.
              return Queue.offer(refused, undefined).pipe(
                Effect.andThen(
                  Effect.fail(
                    PlatformError.systemError({
                      _tag: "PermissionDenied",
                      module: "FileSystem",
                      method: "rename",
                    }),
                  ),
                ),
              );
            }),
        }),
      });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [],
      });

      refusals = 2;
      const turn = yield* Effect.forkChild(prompt(host.client, sessionId, "Hello"));
      yield* Queue.take(refused);
      // The save waits to try again, and the idle update waits for the save.
      const isIdle = (update: AcpCompat.SessionUpdate) =>
        (update as { readonly state?: string }).state === "idle";
      assert.isFalse(host.updates.some(isIdle));
      yield* TestClock.adjust("1 second");
      assert.strictEqual((yield* Fiber.join(turn)).stopReason, "end_turn");
      // The second refusal of this save, so the next take waits for the next save.
      yield* Queue.take(refused);
      assert.deepStrictEqual(noticesOf(host.updates), []);
      const saved = JSON.parse(
        yield* realFileSystem.readFileString(`${stateDir}/${sessionId}.json`),
      ) as { readonly history: ReadonlyArray<unknown> };
      assert.strictEqual(saved.history.length, 2);

      // A save that keeps failing is reported before the idle update, and leaves no temporary.
      refusals = Number.POSITIVE_INFINITY;
      const failing = yield* Effect.forkChild(prompt(host.client, sessionId, "Again"));
      yield* Queue.take(refused);
      yield* TestClock.adjust("1 second");
      assert.strictEqual((yield* Fiber.join(failing)).stopReason, "end_turn");
      // Both idle updates have reached the update handler.
      yield* host.nextIdle;
      yield* host.nextIdle;
      assert.deepStrictEqual(noticesOf(host.updates), ["The session could not be saved"]);
      const notice = host.updates.findIndex((update) => update.sessionUpdate === "notice");
      assert.isBelow(notice, host.updates.findLastIndex(isIdle));
      assert.deepStrictEqual(yield* realFileSystem.readDirectory(stateDir), [`${sessionId}.json`]);

      // Every save went through a temporary file of its own.
      const distinct = [...new Set(temporaries)];
      assert.isAbove(distinct.length, 2);
      assert.isTrue(distinct.every((name) => name.endsWith(".tmp")));
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("keeps no session, and no tool servers, when its first save fails", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const dir = yield* fileSystem.makeTempDirectoryScoped();
      const blocker = path.join(dir, "not-a-directory");
      yield* fileSystem.writeFileString(blocker, "");
      const closed: Array<string> = [];
      const { client } = yield* start({
        config: { stateDir: path.join(blocker, "state") },
        options: {
          connectTools: emptyTools(closed),
        },
      });
      const created = yield* Effect.exit(
        client.agent.createSession({ cwd: "/work", mcpServers: [] }),
      );
      assert.isTrue(Exit.isFailure(created));
      assert.deepStrictEqual(closed, ["cad"]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("leaves no file for a session whose first save passed its deadline", () =>
    Effect.gen(function* () {
      const realFileSystem = yield* FileSystem.FileSystem;
      const stateDir = yield* realFileSystem.makeTempDirectoryScoped();
      const writing = yield* Deferred.make<void>();
      const release = yield* Deferred.make<void>();
      /** The stuck write is over: its temporary file was renamed into place, or removed. */
      const settled = yield* Deferred.make<void>();
      const settle = Deferred.succeed(settled, undefined).pipe(Effect.asVoid);
      const closed: Array<string> = [];
      const host = yield* start({
        config: { stateDir, saveTimeout: "10 seconds" },
        options: { connectTools: emptyTools(closed) },
        wrapFileSystem: (fileSystem) => ({
          ...fileSystem,
          // The disk takes the temporary file's content and does not answer.
          writeFileString: (path, data, options) =>
            Deferred.succeed(writing, undefined).pipe(
              Effect.andThen(Deferred.await(release)),
              Effect.andThen(fileSystem.writeFileString(path, data, options)),
            ),
          rename: (from, to) => fileSystem.rename(from, to).pipe(Effect.ensuring(settle)),
          remove: (path, options) => fileSystem.remove(path, options).pipe(Effect.ensuring(settle)),
        }),
      });
      const created = yield* Effect.forkChild(
        Effect.exit(host.client.agent.createSession({ cwd: "/work", mcpServers: [] })),
      );
      yield* Deferred.await(writing);
      yield* TestClock.adjust("10 seconds");
      assert.include(refusalOf(yield* Fiber.join(created)), "Could not save the session");
      assert.deepStrictEqual(closed, ["cad"]);

      // The disk answers after all. The host was never given this session's id, so the write
      // must not leave a file under it.
      yield* Deferred.succeed(release, undefined);
      yield* Deferred.await(settled);
      assert.deepStrictEqual(yield* realFileSystem.readDirectory(stateDir), []);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("closes every session and its tool servers when the host closes stdin", () =>
    Effect.gen(function* () {
      const connection = yield* makeConnection;
      const closed: Array<string> = [];
      const agent = yield* runAgent(connection.agent, config, {
        devChannel: undefined,
        connectTools: emptyTools(closed),
      }).pipe(Effect.forkChild);
      const client = yield* AcpClient.make(connection.client);
      yield* client.agent.initialize({
        protocolVersion: 2,
        clientInfo: { name: "test-host", version: "0.0.0" },
        clientCapabilities: {},
      });
      yield* client.agent.createSession({ cwd: "/work", mcpServers: [] });
      assert.deepStrictEqual(closed, []);

      yield* connection.endAgentInput;
      yield* Fiber.join(agent);
      assert.deepStrictEqual(closed, ["cad"]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("keeps one set of tool servers when two resumes of one session overlap", () =>
    Effect.gen(function* () {
      const stateDir = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
      const firstResumeConnecting = yield* Deferred.make<void>();
      const release = yield* Deferred.make<void>();
      // Connection 0 is `session/new`; connection 1, the first resume, waits until released.
      const tools = makeFakeTools({
        connecting: (index) =>
          index === 1
            ? Deferred.succeed(firstResumeConnecting, undefined).pipe(
                Effect.andThen(Deferred.await(release)),
              )
            : Effect.void,
      });
      const host = yield* start({ config: { stateDir }, tools, replies: [textReply("Hi.")] });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [cadServer],
      });
      yield* host.client.agent.closeSession({ sessionId });

      // Both resumes in one chunk: the agent holds the second before the first is handled.
      const resumeFrame = (id: string) =>
        frame({
          id,
          method: "session/resume",
          params: { sessionId, cwd: "/work", mcpServers: [{ type: "stdio", ...cadServer }] },
        });
      yield* host.writeToAgent(resumeFrame("raw-1") + resumeFrame("raw-2"));
      yield* Deferred.await(firstResumeConnecting);
      yield* Deferred.succeed(release, undefined);
      // A session's requests are answered in order, so this answer comes after those two.
      yield* Effect.exit(
        host.client.agent.setSessionConfigOption({ sessionId, configId: "model", value: "none" }),
      );

      const open = tools.connected.flatMap((_, index) =>
        tools.closed.includes(index) ? [] : [index],
      );
      assert.deepStrictEqual(open, [1]);
      const response = yield* prompt(host.client, sessionId, "Hello");
      assert.strictEqual(response.stopReason, "end_turn");
      yield* host.stop;
      assert.deepStrictEqual(tools.closed.toSorted(), [0, 1]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("answers every resume it kept while the session was closing", () =>
    Effect.gen(function* () {
      const resumeDuringClose = Effect.fnUntraced(function* (firstConnection: Effect.Effect<void>) {
        const stateDir = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
        const saves = yield* makeHeldSaves;
        // Connection 0 is `session/new`; connection 1 is the first resume's.
        const tools = makeFakeTools({
          connecting: (index) => (index === 1 ? firstConnection : Effect.void),
        });
        const host = yield* start({
          config: { stateDir },
          tools,
          replies: [textReply("One.")],
          wrapFileSystem: saves.wrap,
        });
        const { sessionId } = yield* host.client.agent.createSession({
          cwd: "/work",
          mcpServers: [cadServer],
        });
        saves.control.held = sessionId;
        yield* host.client.raw.request("session/prompt", {
          sessionId,
          prompt: [{ type: "text", text: "One" }],
        });
        // The turn's body has ended and its save cannot finish: the close is answered at once,
        // and the session disconnects only after the save.
        yield* saves.started;
        yield* host.client.agent.closeSession({ sessionId });
        const resumeFrame = (id: string) =>
          frame({
            id,
            method: "session/resume",
            params: { sessionId, cwd: "/work", mcpServers: [{ type: "stdio", ...cadServer }] },
          });
        yield* host.writeToAgent(resumeFrame("raw-1") + resumeFrame("raw-2"));
        // Requests are read in order: once this one is refused, the session holds both resumes.
        assert.isTrue(Exit.isFailure(yield* Effect.exit(prompt(host.client, sessionId, "Two"))));
        saves.control.held = undefined;
        yield* saves.release;
        yield* host.nextIdle;
        // The session handles what it kept before anything sent now, so this answer comes last.
        yield* Effect.exit(
          host.client.agent.setSessionConfigOption({ sessionId, configId: "model", value: "none" }),
        );
        const open = tools.connected.flatMap((_, index) =>
          tools.closed.includes(index) ? [] : [index],
        );
        return { first: host.answerTo("raw-1"), second: host.answerTo("raw-2"), open };
      });

      // The first resume opens the session; the second finds it open with the same setup.
      const opened = yield* resumeDuringClose(Effect.void);
      assert.isDefined(opened.first?.result);
      assert.isDefined(opened.second?.result);
      assert.deepStrictEqual(opened.open, [1]);

      // The first resume fails to connect: it is answered with the error, and the second,
      // judged against a session that is closed again, opens it.
      const failed = yield* resumeDuringClose(Effect.die("The tool server broke."));
      assert.isDefined(failed.first?.error);
      assert.isDefined(failed.second?.result);
      assert.deepStrictEqual(failed.open, [2]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("gives up on a session that does not open in 60 seconds, and answers what waited", () =>
    Effect.gen(function* () {
      const resumeFrame = (sessionId: string, id: string) =>
        frame({
          id,
          method: "session/resume",
          params: { sessionId, cwd: "/work", mcpServers: [{ type: "stdio", ...cadServer }] },
        });
      /**
       * Closes a new session, then resumes it while `stuck` holds the open, with a prompt and a
       * second resume behind it in the same chunk. Returns once the deadline has passed.
       */
      const openStuck = Effect.fnUntraced(function* (
        input: Pick<Parameters<typeof start>[0] & object, "tools" | "wrapFileSystem">,
        reached: Deferred.Deferred<void>,
        hold: (sessionId: string) => void,
      ) {
        const stateDir = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
        const host = yield* start({ config: { stateDir }, replies: [textReply("Hi.")], ...input });
        const { sessionId } = yield* host.client.agent.createSession({
          cwd: "/work",
          mcpServers: [cadServer],
        });
        yield* host.client.agent.closeSession({ sessionId });
        hold(sessionId);
        yield* host.writeToAgent(
          resumeFrame(sessionId, "raw-resume") +
            promptFrame(sessionId, "raw-prompt", "Hello") +
            resumeFrame(sessionId, "raw-again"),
        );
        yield* Deferred.await(reached);
        yield* TestClock.adjust("59 seconds");
        assert.isUndefined(host.answerTo("raw-resume"));
        yield* TestClock.adjust("1 second");
        // Another session's request, saved to disk before it is answered: by then the agent has
        // written whatever it had to say about the first one.
        yield* host.client.agent.createSession({ cwd: "/work", mcpServers: [] });
        return { host, sessionId };
      });

      // A tool server that never finishes connecting. Connection 0 is `session/new`.
      const connecting = yield* Deferred.make<void>();
      const tools = makeFakeTools({
        connecting: (index) =>
          index === 1
            ? Deferred.succeed(connecting, undefined).pipe(Effect.andThen(Effect.never))
            : Effect.void,
      });
      const servers = yield* openStuck({ tools }, connecting, () => undefined);
      assert.include(servers.host.answerTo("raw-resume")?.error?.message, "did not open in time");
      // What waited behind it is answered too, not left for another 60 seconds each.
      assert.include(servers.host.answerTo("raw-prompt")?.error?.message, "did not open in time");
      assert.include(servers.host.answerTo("raw-again")?.error?.message, "did not open in time");
      // The servers it was starting are closed, and nothing was started for the second resume.
      assert.deepStrictEqual(tools.closed, [0, 1]);
      // The session is not stuck: a resume whose servers connect opens it.
      yield* servers.host.client.agent.resumeSession({
        sessionId: servers.sessionId,
        cwd: "/work",
        mcpServers: [cadServer],
      });
      const response = yield* prompt(servers.host.client, servers.sessionId, "Hello");
      assert.strictEqual(response.stopReason, "end_turn");

      // A disk that never answers the read of the saved file.
      const reading = yield* Deferred.make<void>();
      const held = { file: "none" };
      const disk = yield* openStuck(
        {
          wrapFileSystem: (fileSystem) => ({
            ...fileSystem,
            readFileString: (path, encoding) =>
              path.endsWith(held.file)
                ? Deferred.succeed(reading, undefined).pipe(Effect.andThen(Effect.never))
                : fileSystem.readFileString(path, encoding),
          }),
        },
        reading,
        (sessionId) => {
          held.file = `${sessionId}.json`;
        },
      );
      assert.include(disk.host.answerTo("raw-resume")?.error?.message, "did not open in time");
      assert.include(disk.host.answerTo("raw-prompt")?.error?.message, "did not open in time");
      assert.include(disk.host.answerTo("raw-again")?.error?.message, "did not open in time");
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("closes tool servers still being connected when the host closes stdin", () =>
    Effect.gen(function* () {
      const connection = yield* makeConnection;
      const connecting = yield* Deferred.make<void>();
      const tools = makeFakeTools({
        connecting: () =>
          Deferred.succeed(connecting, undefined).pipe(Effect.andThen(Effect.never)),
      });
      const agent = yield* runAgent(connection.agent, config, {
        devChannel: undefined,
        connectTools: tools.connectTools,
      }).pipe(Effect.forkChild);
      const client = yield* AcpClient.make(connection.client);
      yield* client.agent.initialize({
        protocolVersion: 2,
        clientInfo: { name: "test-host", version: "0.0.0" },
        clientCapabilities: {},
      });
      yield* client.agent
        .createSession({ cwd: "/work", mcpServers: [cadServer] })
        .pipe(Effect.exit, Effect.forkChild);
      yield* Deferred.await(connecting);

      yield* connection.endAgentInput;
      yield* Fiber.join(agent);
      assert.deepStrictEqual(tools.closed, [0]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("writes its logs to stderr, keeping stdout for ACP frames", () =>
    Effect.gen(function* () {
      const connection = yield* makeConnection;
      const written: { log: Array<string>; error: Array<string> } = { log: [], error: [] };
      const line = (args: ReadonlyArray<unknown>) => args.map(String).join(" ");
      const console: Console.Console = {
        ...globalThis.console,
        log: (...args) => written.log.push(line(args)),
        error: (...args) => written.error.push(line(args)),
      };
      yield* runAgent(connection.agent, config, {
        devChannel: undefined,
        connectTools: emptyTools([]),
      }).pipe(Effect.provideService(Console.Console, console), Effect.forkChild);
      const client = yield* AcpClient.make(connection.client);
      yield* client.agent.initialize({
        protocolVersion: 2,
        clientInfo: { name: "test-host", version: "0.0.0" },
        clientCapabilities: {},
      });
      // The transport warns about a notification it cannot decode.
      yield* client.raw.notify("session/update", {
        sessionId: "s",
        update: { sessionUpdate: "usage_update", cost: { amount: 1 } },
      });
      // The agent reads its input in order, so the warning is out before this answer arrives.
      yield* client.agent.createSession({ cwd: "/work", mcpServers: [] });

      assert.deepStrictEqual(written.log, []);
      assert.isTrue(written.error.some((entry) => entry.includes("failed to decode")));
    }).pipe(Effect.provide(NodeServices.layer)),
  );
});

describe("tool call policy over ACP (binding map 5.3, rows 24 and 25)", () => {
  it.effect("reads a session's per-call approval and one-call-per-reply switches", () =>
    Effect.gen(function* () {
      const offered: Array<ReadonlyArray<string>> = [];
      const host = yield* start({
        replies: [extrudeReply("call_1", '{"distance_mm":5}'), textReply("Extruded.")],
        permission: (request) =>
          Effect.sync(() => {
            offered.push(request.options.map((option) => option.optionId));
            return { outcome: { outcome: "selected", optionId: "allow_once" } } as const;
          }),
      });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [cadServer],
        _meta: { nabla: { toolPolicy: { approveEveryCall: true, parallelToolCalls: false } } },
      });
      assert.strictEqual(
        (yield* prompt(host.client, sessionId, "Extrude.")).stopReason,
        "end_turn",
      );
      assert.strictEqual(host.starts[0]!.request["parallel_tool_calls"], false);
      assert.deepStrictEqual(offered, [["allow_once", "reject_once"]]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("#25 shows the first card after each resume as the session's policy then says", () =>
    Effect.gen(function* () {
      const stateDir = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
      const offered: Array<ReadonlyArray<string>> = [];
      const ran: Array<string> = [];
      const host = yield* start({
        config: { stateDir },
        replies: [1, 2, 3, 4].flatMap((turn) => [
          extrudeReply(`call_${turn}`, `{"distance_mm":${turn}}`),
          textReply(`Turn ${turn}.`),
        ]),
        tools: makeFakeTools({
          call: (_tool, args) =>
            Effect.sync(() => {
              ran.push(JSON.stringify(args));
              return { content: [{ type: "text", text: "Extruded body b1." }] };
            }),
        }),
        // The first card is answered "Always allow"; every later one, "Allow once".
        permission: (request) =>
          Effect.sync(() => {
            offered.push(request.options.map((option) => option.optionId));
            const optionId = offered.length === 1 ? "allow_always" : "allow_once";
            return { outcome: { outcome: "selected", optionId } } as const;
          }),
      });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [cadServer],
      });
      const resume = (meta: { readonly toolPolicy: { approveEveryCall: boolean } } | undefined) =>
        meta === undefined
          ? host.client.agent.resumeSession({ sessionId, cwd: "/work", mcpServers: [cadServer] })
          : host.client.agent.resumeSession({
              sessionId,
              cwd: "/work",
              mcpServers: [cadServer],
              _meta: { nabla: meta },
            });
      const turn = (text: string) =>
        prompt(host.client, sessionId, text).pipe(Effect.map((response) => response.stopReason));

      // Off: the card offers "Always allow", and the user takes it.
      assert.strictEqual(yield* turn("Extrude by 1 mm."), "end_turn");
      // On: the session reconnects, so the grant is gone, and the card offers no "Always allow".
      yield* resume({ toolPolicy: { approveEveryCall: true } });
      assert.strictEqual(yield* turn("Extrude by 2 mm."), "end_turn");
      // A resume without settings keeps the session's own: still on.
      yield* resume(undefined);
      assert.strictEqual(yield* turn("Extrude by 3 mm."), "end_turn");
      // Off again: another reconnect, so it asks again, offering "Always allow" again.
      yield* resume({ toolPolicy: { approveEveryCall: false } });
      assert.strictEqual(yield* turn("Extrude by 4 mm."), "end_turn");

      assert.deepStrictEqual(offered, [
        ["allow_once", "allow_always", "reject_once"],
        ["allow_once", "reject_once"],
        ["allow_once", "reject_once"],
        ["allow_once", "allow_always", "reject_once"],
      ]);
      assert.strictEqual(ran.length, 4);
    }).pipe(Effect.provide(NodeServices.layer)),
  );
});

/** A tool host that records each run, and a permission request the host never answers. */
const approvalNeverAnswered = Effect.gen(function* () {
  const asked = yield* Deferred.make<void>();
  const ran: Array<string> = [];
  return {
    asked,
    ran,
    tools: makeFakeTools({
      call: () =>
        Effect.sync(() => {
          ran.push("extrude");
          return { content: [{ type: "text", text: "Extruded body b1." }] };
        }),
    }),
    permission: () => Deferred.succeed(asked, undefined).pipe(Effect.andThen(Effect.never)),
  };
});

/** What a resumed session's model reads of a turn that ended while its call waited for approval. */
const ENDED_DURING_APPROVAL = [
  { role: "user", content: "Extrude by 5 mm." },
  {
    role: "assistant",
    content: null,
    tool_calls: [
      {
        id: "call_1",
        type: "function",
        function: { name: "cad__extrude", arguments: '{"distance_mm":5}' },
      },
    ],
  },
  { role: "tool", tool_call_id: "call_1", content: "Not run: the turn ended before this call." },
  STOPPED_TURN,
  { role: "user", content: "Did it run?" },
];

describe("tool call contract over ACP (binding map 5.3)", () => {
  it.effect("#22 runs nothing when the session closes during an approval; a resume reads why", () =>
    Effect.gen(function* () {
      const stateDir = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
      const waiting = yield* approvalNeverAnswered;
      const host = yield* start({
        config: { stateDir },
        replies: [extrudeReply("call_1", '{"distance_mm":5}'), textReply("It did not.")],
        permission: waiting.permission,
        tools: waiting.tools,
      });
      const { sessionId } = yield* host.client.agent.createSession({
        cwd: "/work",
        mcpServers: [cadServer],
      });
      yield* prompt(host.client, sessionId, "Extrude by 5 mm.").pipe(Effect.forkChild);
      yield* Deferred.await(waiting.asked);
      yield* host.client.agent.closeSession({ sessionId });
      yield* host.client.agent.resumeSession({ sessionId, cwd: "/work", mcpServers: [cadServer] });
      yield* prompt(host.client, sessionId, "Did it run?");
      assert.deepStrictEqual(waiting.ran, []);
      assert.deepStrictEqual(host.starts[1]!.request.messages, ENDED_DURING_APPROVAL);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("#22 runs nothing when stdin ends during an approval; a new process reads why", () =>
    Effect.gen(function* () {
      const stateDir = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
      const waiting = yield* approvalNeverAnswered;
      const first = yield* start({
        config: { stateDir },
        replies: [extrudeReply("call_1", '{"distance_mm":5}')],
        permission: waiting.permission,
        tools: waiting.tools,
      });
      const { sessionId } = yield* first.client.agent.createSession({
        cwd: "/work",
        mcpServers: [cadServer],
      });
      yield* prompt(first.client, sessionId, "Extrude by 5 mm.").pipe(Effect.forkChild);
      yield* Deferred.await(waiting.asked);
      // The host closes the agent's input, and the agent shuts down and exits.
      yield* first.endInput;
      const second = yield* start({ config: { stateDir }, replies: [textReply("It did not.")] });
      yield* second.client.agent.resumeSession({
        sessionId,
        cwd: "/work",
        mcpServers: [cadServer],
      });
      yield* prompt(second.client, sessionId, "Did it run?");
      assert.deepStrictEqual(waiting.ran, []);
      assert.deepStrictEqual(second.starts[0]!.request.messages, ENDED_DURING_APPROVAL);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("#22 saves a turn whose model call was streaming when stdin ended", () =>
    Effect.gen(function* () {
      const stateDir = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
      const shown = "A fillet rounds the edge where two faces meet, with a radius you choose.";
      // The call is accepted and sends one piece of text; its end never comes.
      const first = yield* start({
        config: { stateDir },
        onStart: (payload, host) =>
          host
            .data(payload.callId, 0, [chunk({ content: shown })])
            .pipe(Effect.as({ accepted: true })),
      });
      const { sessionId } = yield* first.client.agent.createSession({
        cwd: "/work",
        mcpServers: [],
      });
      yield* prompt(first.client, sessionId, "What is a fillet?").pipe(Effect.forkChild);
      // Once the text reached the host, the call was accepted and is streaming.
      let update = yield* first.nextUpdate;
      while (update.sessionUpdate !== "agent_message_chunk") update = yield* first.nextUpdate;
      yield* first.endInput;
      const second = yield* start({ config: { stateDir }, replies: [textReply("Sure.")] });
      yield* second.client.agent.resumeSession({ sessionId, cwd: "/work", mcpServers: [] });
      yield* prompt(second.client, sessionId, "Go on.");
      assert.deepStrictEqual(second.starts[0]!.request.messages, [
        { role: "user", content: "What is a fillet?" },
        { role: "assistant", content: shown },
        STOPPED_TURN,
        { role: "user", content: "Go on." },
      ]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("#23 sends no tool call once the Stop right after its approval was read", () =>
    Effect.gen(function* () {
      // Repeated, because the window is a matter of which fiber runs first.
      for (let attempt = 0; attempt < 5; attempt++) {
        const waiting = yield* approvalNeverAnswered;
        const host = yield* start({
          replies: [extrudeReply("call_1", '{"distance_mm":5}')],
          permission: waiting.permission,
          tools: waiting.tools,
        });
        const { sessionId } = yield* host.client.agent.createSession({
          cwd: "/work",
          mcpServers: [cadServer],
        });
        const turn = yield* prompt(host.client, sessionId, "Extrude by 5 mm.").pipe(
          Effect.forkChild,
        );
        yield* Deferred.await(waiting.asked);
        // The approval and the Stop after it reach the agent in one read.
        const id = host.requestIdOf("session/request_permission");
        yield* host.writeToAgent(
          frame({ id, result: { outcome: { outcome: "selected", optionId: "allow_once" } } }) +
            cancelFrame(sessionId),
        );
        assert.strictEqual((yield* Fiber.join(turn)).stopReason, "cancelled", `${attempt}`);
        assert.deepStrictEqual(waiting.ran, [], `${attempt}`);
        yield* host.stop;
      }
    }).pipe(Effect.provide(NodeServices.layer)),
  );
});

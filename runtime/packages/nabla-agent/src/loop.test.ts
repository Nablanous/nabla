import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import { HttpClient, HttpClientResponse } from "effect/http";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import { assert, describe, it } from "@effect/vitest";

import * as AcpError from "@nabla-engine/effect-acp/errors";
import type * as AcpSchema from "@nabla-engine/effect-acp/schema";

import { NablaErrorCode, TurnFailure } from "./errors.ts";
import {
  type AcpPeer,
  type Conversation,
  idleUpdate,
  runTurnBody,
  type TurnContext,
} from "./loop.ts";
import { makeDevLoopbackChannel } from "./model/devLoopbackChannel.ts";
import {
  type ChatMessage,
  type ModelCall,
  type ModelChannel,
  STREAM_DONE,
  unavailableModelChannel,
} from "./model/ModelChannel.ts";
import {
  callAtBoundary,
  makeToolPairMap,
  type ToolCallResult,
  type ToolHost,
  type ToolPolicy,
  toolCatalog,
} from "./tools/ToolHost.ts";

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
const textReply = (text: string) => [
  chunk({ role: "assistant", content: text }),
  chunk({}, "stop"),
  usageChunk(10, 5),
  STREAM_DONE,
];
const toolReply = (...calls: ReadonlyArray<readonly [id: string, name: string, args: string]>) => [
  ...calls.map(([id, name, args], index) =>
    chunk({ tool_calls: [{ index, id, type: "function", function: { name, arguments: args } }] }),
  ),
  chunk({}, "tool_calls"),
  usageChunk(20, 8),
  STREAM_DONE,
];

type Reply = ReadonlyArray<string> | { readonly hangAfter: ReadonlyArray<string> };

/** Plays one scripted reply per model call and records each request as sent. */
const makeChannel = (replies: ReadonlyArray<Reply>) =>
  Effect.gen(function* () {
    const requests: Array<ModelCall> = [];
    const streaming = yield* Deferred.make<void>();
    const cancelled = yield* Deferred.make<void>();
    const channel: ModelChannel = {
      protocol: "openai_chat",
      start: (call) =>
        Effect.sync(() => {
          requests.push(JSON.parse(JSON.stringify(call)));
          const reply = replies[requests.length - 1];
          if (reply === undefined) return Stream.die(new Error("unexpected model call"));
          if (!("hangAfter" in reply)) return Stream.fromArray(reply);
          return Stream.fromArray(reply.hangAfter).pipe(
            Stream.concat(
              Stream.fromEffect(Deferred.succeed(streaming, undefined)).pipe(Stream.drain),
            ),
            Stream.concat(Stream.never),
            Stream.ensuring(Deferred.succeed(cancelled, undefined)),
          );
        }),
    };
    return { channel, requests, streaming, cancelled };
  });

const makeTools = (
  log: Array<string>,
  options: {
    readonly policy?: ToolPolicy | undefined;
    readonly result?: ((tool: string) => ToolCallResult) | undefined;
    /** Calls to this tool never return. */
    readonly hang?: string | undefined;
    readonly running?: Deferred.Deferred<void> | undefined;
  } = {},
) => {
  const calls: Array<{ readonly tool: string; readonly args: unknown }> = [];
  const servers = [
    {
      server: "cad",
      tools: [
        {
          name: "extrude",
          description: "Extrude the selected sketch.",
          inputSchema: {
            type: "object",
            properties: {
              distance_mm: { type: "number" },
              direction: { type: "string", enum: ["up", "down"] },
            },
            required: ["distance_mm"],
          },
        },
        {
          name: "fillet",
          inputSchema: {
            type: "object",
            properties: { radius_mm: { type: "number" } },
            required: ["radius_mm"],
          },
        },
        { name: "list_bodies", inputSchema: { type: "object", properties: {} } },
      ],
    },
  ];
  const host: ToolHost = {
    tools: toolCatalog(servers, options.policy ?? {}).tools,
    // In memory, a call reaches its server the moment it starts.
    call: (tool, args, boundary) =>
      callAtBoundary(
        tool,
        boundary,
        Effect.suspend(() => {
          log.push(`call:${tool.tool}`);
          calls.push({ tool: tool.tool, args });
          if (tool.tool === options.hang) {
            return (
              options.running === undefined
                ? Effect.never
                : Deferred.succeed(options.running, undefined).pipe(Effect.andThen(Effect.never))
            ) as Effect.Effect<ToolCallResult>;
          }
          return Effect.succeed(
            options.result?.(tool.tool) ?? {
              content: [{ type: "text", text: `${tool.tool} ok` }],
            },
          );
        }),
      ),
  };
  return { host, calls };
};

/**
 * Answers permission requests in order; "hang" never answers, "error" fails, "dismiss" closes the
 * card unanswered. The send at `cutAtSend` never returns: the turn is cancelled before it. The
 * send at `holdSend` is one uninterruptible step that waits for `releaseSend`, as the real
 * transport's is: the turn is cancelled while the host takes that update.
 */
const makePeer = (
  answers: ReadonlyArray<string>,
  log: Array<string>,
  cutAtSend: number | undefined = undefined,
  holdSend: number | undefined = undefined,
) =>
  Effect.gen(function* () {
    const updates: Array<AcpSchema.SessionUpdate> = [];
    const permissions: Array<AcpSchema.RequestPermissionRequest> = [];
    const waiting = yield* Deferred.make<void>();
    const release = yield* Deferred.make<void>();
    let sends = 0;
    const peer: AcpPeer = {
      sessionUpdate: (notification, accepted) =>
        Effect.suspend(() => {
          const index = sends++;
          if (index === cutAtSend) {
            return Deferred.succeed(waiting, undefined).pipe(Effect.andThen(Effect.never));
          }
          const take = Effect.sync(() => {
            updates.push(notification.update);
            const update = notification.update as {
              readonly sessionUpdate: string;
              readonly status?: string;
            };
            log.push(`${update.sessionUpdate}${update.status ? `:${update.status}` : ""}`);
            accepted?.();
          });
          return index === holdSend
            ? Effect.uninterruptible(
                Deferred.succeed(waiting, undefined).pipe(
                  Effect.andThen(Deferred.await(release)),
                  Effect.andThen(take),
                ),
              )
            : take;
        }),
      requestPermission: (request) => {
        permissions.push(request);
        log.push(`permission:${request.title}`);
        const answer = answers[permissions.length - 1];
        if (answer === undefined) return Effect.die(new Error("unexpected permission request"));
        if (answer === "hang")
          return Deferred.succeed(waiting, undefined).pipe(Effect.andThen(Effect.never));
        if (answer === "error") {
          return Effect.fail(AcpError.AcpRequestError.internalError("The host failed."));
        }
        if (answer === "dismiss") return Effect.succeed({ outcome: { outcome: "cancelled" } });
        return Effect.succeed({ outcome: { outcome: "selected", optionId: answer } });
      },
    };
    return {
      peer,
      updates,
      permissions,
      waiting,
      releaseSend: Deferred.succeed(release, undefined),
    };
  });

const setup = (input: {
  readonly replies: ReadonlyArray<Reply>;
  readonly answers?: ReadonlyArray<string>;
  readonly maxToolRounds?: number;
  readonly channel?: ModelChannel;
  readonly policy?: ToolPolicy;
  readonly toolResult?: (tool: string) => ToolCallResult;
  readonly maxToolResultChars?: number;
  readonly cutAtSend?: number;
  readonly holdSend?: number;
  readonly hangTool?: string;
  /** Replaces the CAD tools. */
  readonly host?: ToolHost;
  readonly dedupeHostInstructions?: boolean;
  /** The system message; "You are a CAD agent." unless given. */
  readonly instructions?: string | undefined;
  readonly approveEveryCall?: boolean;
  readonly parallelToolCalls?: boolean;
  /** Says a Stop was read once `permissions` requests were answered: never unless given. */
  readonly stopReadAfter?: number;
  /** Replaces `stopReadAfter`: whether a Stop was read, asked each time. */
  readonly stopRead?: () => boolean;
}) =>
  Effect.gen(function* () {
    const log: Array<string> = [];
    const model = yield* makeChannel(input.replies);
    const toolRunning = yield* Deferred.make<void>();
    const tools = makeTools(log, {
      policy: input.policy,
      result: input.toolResult,
      hang: input.hangTool,
      running: toolRunning,
    });
    const acp = yield* makePeer(input.answers ?? [], log, input.cutAtSend, input.holdSend);
    let nextId = 0;
    const context: TurnContext = {
      sessionId: "session-1",
      stopRead:
        input.stopRead ??
        (() => input.stopReadAfter !== undefined && acp.permissions.length >= input.stopReadAfter),
      channel: input.channel ?? model.channel,
      tools: input.host ?? tools.host,
      peer: acp.peer,
      modelHint: "qwen3:4b",
      contextSize: 16384,
      maxToolRounds: input.maxToolRounds ?? 16,
      maxOutputTokens: 8192,
      maxToolResultChars: input.maxToolResultChars ?? 12_000,
      modelFirstDataTimeout: "300 seconds",
      modelStallTimeout: "120 seconds",
      dedupeHostInstructions: input.dedupeHostInstructions ?? false,
      approveEveryCall: input.approveEveryCall ?? false,
      parallelToolCalls: input.parallelToolCalls ?? true,
      modelGeneration: 0,
      nextId: (prefix) => `${prefix}-${nextId++}`,
    };
    const conversation: Conversation = {
      instructions: "instructions" in input ? input.instructions : "You are a CAD agent.",
      history: [],
      allowAlways: makeToolPairMap(),
      usageAnchor: undefined,
      modelGeneration: 0,
    };
    // As the session's actor does, without the save in between: the body, then its idle update.
    const turn = (text: string) =>
      runTurnBody(context, conversation, [{ type: "text", text }], (outcome) =>
        acp.peer
          .sessionUpdate({ sessionId: context.sessionId, update: idleUpdate(outcome) })
          .pipe(Effect.ignore),
      );
    return { log, model, tools, toolRunning, acp, context, conversation, turn };
  });

/** Streamed text as runs of one kind, joined: what the user saw, in order. */
const streamedRuns = (updates: ReadonlyArray<AcpSchema.SessionUpdate>) => {
  const runs: Array<[kind: "thought" | "message", text: string]> = [];
  for (const update of updates) {
    if (
      update.sessionUpdate !== "agent_message_chunk" &&
      update.sessionUpdate !== "agent_thought_chunk"
    ) {
      continue;
    }
    const kind = update.sessionUpdate === "agent_thought_chunk" ? "thought" : "message";
    const text = (update.content as { readonly text: string }).text;
    const last = runs.at(-1);
    if (last?.[0] === kind) last[1] += text;
    else runs.push([kind, text]);
  }
  return runs;
};

/** Per tool call id the host was sent anything for: its statuses, in order. */
const statusesByCall = (updates: ReadonlyArray<AcpSchema.SessionUpdate>) => {
  const byCall = new Map<string, Array<string>>();
  for (const update of updates) {
    if (update.sessionUpdate !== "tool_call_update") continue;
    const call = update as AcpSchema.ToolCallUpdate;
    byCall.set(call.toolCallId, [...(byCall.get(call.toolCallId) ?? []), call.status ?? ""]);
  }
  return [...byCall.values()];
};
const TERMINAL = new Set(["completed", "failed", "cancelled"]);

/** Every assistant tool call has its tool message right after it, so the next request is valid. */
const unpairedToolCalls = (history: ReadonlyArray<ChatMessage>): ReadonlyArray<string> =>
  history.flatMap((message, index) => {
    if (message.role !== "assistant" || message.tool_calls === undefined) return [];
    const next = history.slice(index + 1);
    const end = next.findIndex((later) => later.role !== "tool");
    const answered = new Set(
      (end < 0 ? next : next.slice(0, end)).map(
        (later) => (later as { readonly tool_call_id: string }).tool_call_id,
      ),
    );
    return message.tool_calls.flatMap((call) => (answered.has(call.id) ? [] : [call.id]));
  });

const idleOf = (updates: ReadonlyArray<AcpSchema.SessionUpdate>) => {
  const last = updates.at(-1) as {
    readonly sessionUpdate: string;
    readonly state?: string;
    readonly stopReason?: string;
    readonly usage?: unknown;
    readonly error?: { readonly code: number; readonly data?: { readonly code?: string } };
  };
  assert.strictEqual(last.sessionUpdate, "state_update");
  assert.strictEqual(last.state, "idle");
  assert.strictEqual(
    updates.filter((update) => (update as { state?: string }).state === "idle").length,
    1,
  );
  return last;
};

const lastMessage = (call: ModelCall | undefined): ChatMessage | undefined =>
  call?.request.messages.at(-1);

/** What a turn the user stopped leaves at its end in the history. */
const STOPPED_TURN: ChatMessage = {
  role: "user",
  content:
    "[The user stopped the request above before it was finished. Do not continue it unless the user asks for it again.]",
};

describe("agent loop", () => {
  it.effect("runs an approved MCP tool, feeds its result back, and remembers Always allow", () =>
    Effect.gen(function* () {
      const { log, model, tools, acp, conversation, turn } = yield* setup({
        replies: [
          toolReply(["call_1", "cad__extrude", '{"distance_mm":5}']),
          textReply("Extruded 5 mm."),
          toolReply(["call_2", "cad__extrude", '{"distance_mm":2}']),
          textReply("Done again."),
        ],
        answers: ["allow_always"],
      });
      yield* turn("Extrude the sketch by 5 mm.");

      assert.deepStrictEqual(log, [
        "state_update",
        "usage_update",
        "tool_call_update:pending",
        "permission:Run cad.extrude",
        "tool_call_update:in_progress",
        "call:extrude",
        "tool_call_update:completed",
        "agent_message_chunk",
        "usage_update",
        "state_update",
      ]);
      const pending = acp.updates[2] as AcpSchema.ToolCallUpdate;
      assert.deepStrictEqual(pending.rawInput, {
        server: "cad",
        tool: "extrude",
        arguments: { distance_mm: 5 },
      });
      assert.deepStrictEqual(pending._meta, { is_mcp_tool_call: true });
      assert.deepStrictEqual((acp.updates[4] as AcpSchema.ToolCallUpdate).rawOutput, {
        result: { content: [{ type: "text", text: "extrude ok" }] },
      });
      assert.deepStrictEqual(
        acp.permissions[0]!.options.map((option) => option.kind),
        ["allow_once", "allow_always", "reject_once"],
      );
      assert.deepStrictEqual(idleOf(acp.updates).usage, {
        inputTokens: 30,
        outputTokens: 13,
        totalTokens: 43,
      });
      assert.deepStrictEqual(
        model.requests[0]!.request.tools?.map((tool) => tool.function.name),
        ["cad__extrude", "cad__fillet", "cad__list_bodies"],
      );
      assert.deepStrictEqual(model.requests[1]!.request.messages, [
        { role: "system", content: "You are a CAD agent." },
        { role: "user", content: "Extrude the sketch by 5 mm." },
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
        { role: "tool", tool_call_id: "call_1", content: "extrude ok" },
      ]);

      yield* turn("Now 2 mm.");
      assert.strictEqual(acp.permissions.length, 1);
      assert.deepStrictEqual(
        tools.calls.map((call) => call.args),
        [{ distance_mm: 5 }, { distance_mm: 2 }],
      );
      assert.deepStrictEqual(conversation.history.at(-1), {
        role: "assistant",
        content: "Done again.",
      });
    }),
  );

  it.effect('keeps "Always allow" to the exact server and tool it was given for', () =>
    Effect.gen(function* () {
      // Joined with a NUL, these two pairs were once one key.
      const nul = String.fromCharCode(0);
      const tool = (server: string, name: string, modelName: string) => ({
        server,
        tool: name,
        modelName,
        description: undefined,
        inputSchema: { type: "object", properties: {} },
      });
      const { acp, turn } = yield* setup({
        host: {
          tools: [tool("cad", `x${nul}y`, "first"), tool(`cad${nul}x`, "y", "second")],
          call: (ref, _args, boundary) =>
            callAtBoundary(
              ref,
              boundary,
              Effect.succeed({ content: [{ type: "text", text: "ok" }] }),
            ),
        },
        replies: [
          toolReply(["call_1", "first", "{}"]),
          textReply("Ok."),
          toolReply(["call_2", "second", "{}"]),
          textReply("Ok."),
          toolReply(["call_3", "first", "{}"]),
          textReply("Ok."),
        ],
        answers: ["allow_always", "allow_once"],
      });
      yield* turn("Run the first.");
      yield* turn("Run the second.");
      yield* turn("Run the first again.");
      // The second pair was asked for; the first, allowed always, was not asked for again.
      assert.deepStrictEqual(
        acp.permissions.map((request) => request.title),
        ["Run cad.x\u0000y", "Run cad\u0000x.y"],
      );
    }),
  );

  it.effect("hands control back without running a rejected tool", () =>
    Effect.gen(function* () {
      const { model, tools, acp, conversation, turn } = yield* setup({
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
        answers: ["reject_once"],
      });
      yield* turn("Extrude.");
      assert.deepStrictEqual(tools.calls, []);
      assert.strictEqual(model.requests.length, 1);
      const failed = acp.updates.find(
        (update) => (update as AcpSchema.ToolCallUpdate).status === "failed",
      ) as AcpSchema.ToolCallUpdate;
      assert.deepStrictEqual(failed.rawOutput, {
        error: { message: "The user rejected this tool call." },
      });
      assert.strictEqual(idleOf(acp.updates).stopReason, "end_turn");
      assert.deepStrictEqual(conversation.history.at(-1), {
        role: "tool",
        tool_call_id: "call_1",
        content: "The user rejected this tool call.",
      });
    }),
  );

  it.effect("returns invalid arguments to the model once, then runs the corrected call", () =>
    Effect.gen(function* () {
      const { model, tools, acp, turn } = yield* setup({
        replies: [
          toolReply(["call_1", "cad__extrude", '{"distance_mm":"five"}']),
          toolReply(["call_2", "cad__extrude", '{"distance_mm":5}']),
          textReply("Extruded."),
        ],
        answers: ["allow_once"],
      });
      yield* turn("Extrude by five.");
      assert.deepStrictEqual(tools.calls, [{ tool: "extrude", args: { distance_mm: 5 } }]);
      const retry = lastMessage(model.requests[1]);
      assert.strictEqual(retry?.role, "tool");
      assert.include(
        (retry as { readonly content: string }).content,
        "arguments.distance_mm: expected number",
      );
      assert.strictEqual(
        acp.updates.filter((update) => (update as AcpSchema.ToolCallUpdate).status === "pending")
          .length,
        1,
      );
      assert.strictEqual(idleOf(acp.updates).stopReason, "end_turn");
    }),
  );

  it.effect("reads empty arguments as {} only for a tool that requires nothing", () =>
    Effect.gen(function* () {
      const { model, tools, turn } = yield* setup({
        replies: [
          toolReply(["call_1", "cad__list_bodies", "  "], ["call_2", "cad__fillet", ""]),
          textReply("Listed."),
        ],
        answers: ["allow_once"],
      });
      yield* turn("List the bodies, then fillet.");
      assert.deepStrictEqual(tools.calls, [{ tool: "list_bodies", args: {} }]);
      assert.include(
        (lastMessage(model.requests[1]) as { readonly content: string }).content,
        "arguments are empty, but the tool requires radius_mm",
      );
    }),
  );

  it.effect("ends the turn when the same tool's arguments are invalid twice", () =>
    Effect.gen(function* () {
      const { model, tools, acp, turn } = yield* setup({
        replies: [
          toolReply(["call_1", "cad__extrude", '{"distance_mm": 5']),
          toolReply(["call_2", "cad__extrude", '{"direction":"left"}']),
        ],
      });
      yield* turn("Extrude.");
      assert.deepStrictEqual(tools.calls, []);
      assert.include(
        (lastMessage(model.requests[1]) as { readonly content: string }).content,
        "arguments are not valid JSON",
      );
      const idle = idleOf(acp.updates);
      assert.strictEqual(idle.stopReason, "error");
      assert.strictEqual(idle.error?.data?.code, NablaErrorCode.toolArgsInvalid);
    }),
  );

  it.effect("runs two calls from one reply in order, asking before each", () =>
    Effect.gen(function* () {
      const { log, model, acp, turn } = yield* setup({
        replies: [
          toolReply(
            ["call_1", "cad__extrude", '{"distance_mm":5}'],
            ["call_2", "cad__fillet", '{"radius_mm":2.5}'],
          ),
          textReply("Both done."),
        ],
        answers: ["allow_once", "allow_once"],
      });
      yield* turn("Extrude, then fillet.");
      assert.deepStrictEqual(
        log.filter((entry) => entry.startsWith("permission:") || entry.startsWith("call:")),
        ["permission:Run cad.extrude", "call:extrude", "permission:Run cad.fillet", "call:fillet"],
      );
      assert.deepStrictEqual(model.requests[1]!.request.messages.slice(-2), [
        { role: "tool", tool_call_id: "call_1", content: "extrude ok" },
        { role: "tool", tool_call_id: "call_2", content: "fillet ok" },
      ]);
      assert.strictEqual(idleOf(acp.updates).stopReason, "end_turn");
    }),
  );

  it.effect("stops at the tool round limit", () =>
    Effect.gen(function* () {
      const { model, tools, acp, conversation, turn } = yield* setup({
        replies: [1, 2, 3].map((n) =>
          toolReply([`call_${n}`, "cad__extrude", `{"distance_mm":${n}}`]),
        ),
        answers: ["allow_always"],
        maxToolRounds: 2,
      });
      yield* turn("Keep extruding.");
      assert.strictEqual(tools.calls.length, 2);
      assert.strictEqual(model.requests.length, 3);
      const idle = idleOf(acp.updates);
      assert.strictEqual(idle.stopReason, "error");
      assert.strictEqual(idle.error?.data?.code, NablaErrorCode.toolRoundLimit);
      assert.strictEqual(conversation.history.at(-1)?.role, "tool");
    }),
  );

  it.effect("cancels a streaming model call", () =>
    Effect.gen(function* () {
      const { model, acp, conversation, turn } = yield* setup({
        replies: [{ hangAfter: [chunk({ reasoning: "Thinking" }), chunk({ content: "Partial" })] }],
      });
      const fiber = yield* Effect.forkChild(turn("Explain."));
      yield* Deferred.await(model.streaming);
      yield* Fiber.interrupt(fiber);
      yield* Deferred.await(model.cancelled);
      assert.strictEqual(idleOf(acp.updates).stopReason, "cancelled");
      assert.deepStrictEqual(conversation.history.slice(-2), [
        { role: "assistant", content: "Partial" },
        STOPPED_TURN,
      ]);
      // What the history keeps, the user was shown, even below the batch size.
      assert.deepStrictEqual(streamedRuns(acp.updates), [
        ["thought", "Thinking"],
        ["message", "Partial"],
      ]);
    }),
  );

  it.effect("keeps in the history exactly the text the host took, when a send is cut off", () =>
    Effect.gen(function* () {
      // 70 one-character pieces: the first batch goes out at 64, the rest at the end.
      const pieces = Array.from({ length: 70 }, (_, index) =>
        String.fromCharCode(97 + (index % 26)),
      );
      const { acp, conversation, turn } = yield* setup({
        replies: [{ hangAfter: pieces.map((piece) => chunk({ content: piece })) }],
        // Send 0 is `running`, send 1 the first batch: it never reaches the host.
        cutAtSend: 1,
      });
      const fiber = yield* Effect.forkChild(turn("Write."));
      yield* Deferred.await(acp.waiting);
      yield* Fiber.interrupt(fiber);
      const shown = streamedRuns(acp.updates)
        .map(([, text]) => text)
        .join("");
      assert.strictEqual(shown, pieces.slice(0, 64).join(""));
      assert.deepStrictEqual(conversation.history.slice(-2), [
        { role: "assistant", content: shown },
        STOPPED_TURN,
      ]);
      assert.strictEqual(idleOf(acp.updates).stopReason, "cancelled");
    }),
  );

  it.effect("counts an update as taken when the stop lands while the host is taking it", () =>
    Effect.gen(function* () {
      /** Stops the turn while the held send is under way, then lets the host finish taking it. */
      const stopDuringSend = Effect.fnUntraced(function* (
        run: Effect.Success<ReturnType<typeof setup>>,
        prompt: string,
      ) {
        const fiber = yield* Effect.forkChild(run.turn(prompt));
        yield* Deferred.await(run.acp.waiting);
        // The stop is in before the send ends; it can only take effect once the send is over.
        const stop = yield* Effect.forkChild(Fiber.interrupt(fiber), { startImmediately: true });
        yield* run.acp.releaseSend;
        yield* Fiber.join(stop);
        assert.strictEqual(idleOf(run.acp.updates).stopReason, "cancelled");
      });

      // 70 one-character pieces: the first batch goes out at 64, and that send is held. Send 0
      // is `running`.
      const pieces = Array.from({ length: 70 }, (_, index) =>
        String.fromCharCode(97 + (index % 26)),
      );
      const text = yield* setup({
        replies: [{ hangAfter: pieces.map((piece) => chunk({ content: piece })) }],
        holdSend: 1,
      });
      yield* stopDuringSend(text, "Write.");
      // The host took the batch, so it is not sent a second time on the way out.
      const batch = pieces.slice(0, 64).join("");
      assert.deepStrictEqual(streamedRuns(text.acp.updates), [["message", batch]]);
      assert.deepStrictEqual(text.conversation.history.slice(-2), [
        { role: "assistant", content: batch },
        STOPPED_TURN,
      ]);

      // The same while the host takes a tool call's `pending` (send 0 is `running`, 1 the usage
      // update): the host has the card, so the card is closed.
      const call = yield* setup({
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
        answers: ["allow_once"],
        holdSend: 2,
      });
      yield* stopDuringSend(call, "Extrude.");
      assert.deepStrictEqual(statusesByCall(call.acp.updates), [["pending", "cancelled"]]);
      assert.deepStrictEqual(call.tools.calls, []);
    }),
  );

  it.effect("ends a model call that sends nothing for the stall timeout, and closes it", () =>
    Effect.gen(function* () {
      const { model, acp, conversation, turn } = yield* setup({
        replies: [{ hangAfter: [chunk({ content: "Partial" })] }],
      });
      const fiber = yield* Effect.forkChild(turn("Explain."));
      yield* Deferred.await(model.streaming);
      yield* TestClock.adjust("119 seconds");
      assert.isUndefined(fiber.pollUnsafe());
      yield* TestClock.adjust("1 second");
      yield* Fiber.join(fiber);
      // The channel's stream was closed, which for the host channel sends `cancel`.
      yield* Deferred.await(model.cancelled);
      const idle = idleOf(acp.updates);
      assert.strictEqual(idle.stopReason, "error");
      assert.strictEqual(idle.error?.data?.code, NablaErrorCode.modelStreamStalled);
      assert.deepStrictEqual(conversation.history.at(-1), {
        role: "assistant",
        content: "Partial",
      });
    }),
  );

  it.effect("sends streamed text in batches, in order, without losing any", () =>
    Effect.gen(function* () {
      const pieces = (prefix: string, count: number) =>
        Array.from({ length: count }, (_, index) => `${prefix}${index} `);
      const runs: ReadonlyArray<readonly ["thought" | "message", ReadonlyArray<string>]> = [
        ["thought", pieces("r", 150)],
        ["message", pieces("a", 3)],
        ["thought", pieces("s", 70)],
        ["message", pieces("b", 100)],
      ];
      const { acp, turn } = yield* setup({
        replies: [
          [
            ...runs.flatMap(([kind, texts]) =>
              texts.map((text) =>
                chunk(kind === "thought" ? { reasoning: text } : { content: text }),
              ),
            ),
            chunk({}, "stop"),
            usageChunk(10, 5),
            STREAM_DONE,
          ],
        ],
      });
      yield* turn("Think, answer, think, answer.");
      assert.deepStrictEqual(
        streamedRuns(acp.updates),
        runs.map(([kind, texts]) => [kind, texts.join("")]),
      );
      // Within a run, every update but the last carries at least 64 characters.
      const chunks = acp.updates.flatMap((update) =>
        update.sessionUpdate === "agent_message_chunk" ||
        update.sessionUpdate === "agent_thought_chunk"
          ? [(update.content as { readonly text: string }).text]
          : [],
      );
      assert.isBelow(chunks.length, 40);
      assert.isBelow(chunks.filter((text) => text.length < 64).length, runs.length + 1);
    }),
  );

  it.effect("cancels a turn waiting for approval", () =>
    Effect.gen(function* () {
      const { tools, acp, conversation, turn } = yield* setup({
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
        answers: ["hang"],
      });
      const fiber = yield* Effect.forkChild(turn("Extrude."));
      yield* Deferred.await(acp.waiting);
      yield* Fiber.interrupt(fiber);
      assert.deepStrictEqual(tools.calls, []);
      assert.strictEqual((acp.updates.at(-2) as AcpSchema.ToolCallUpdate).status, "cancelled");
      assert.strictEqual(idleOf(acp.updates).stopReason, "cancelled");
      assert.deepStrictEqual(conversation.history.slice(-2), [
        {
          role: "tool",
          tool_call_id: "call_1",
          content: "Not run: the turn ended before this call.",
        },
        STOPPED_TURN,
      ]);
    }),
  );

  it.effect("closes a call as failed when the approval request itself fails", () =>
    Effect.gen(function* () {
      const { tools, acp, conversation, turn } = yield* setup({
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
        answers: ["error"],
      });
      yield* turn("Extrude.");
      assert.deepStrictEqual(tools.calls, []);
      // The card the host opened is closed, and the model reads why the call did not run.
      assert.deepStrictEqual(statusesByCall(acp.updates), [["pending", "failed"]]);
      assert.deepStrictEqual(conversation.history.at(-1), {
        role: "tool",
        tool_call_id: "call_1",
        content: "Not run: the approval request failed.",
      });
      assert.strictEqual(idleOf(acp.updates).stopReason, "error");
    }),
  );

  it.effect("sends no status for a call the host was never shown", () =>
    Effect.gen(function* () {
      const { acp, conversation, turn } = yield* setup({
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
        answers: ["allow_once"],
        // Send 0 is `running`, 1 the usage update, 2 the call's `pending`: it never arrives.
        cutAtSend: 2,
      });
      const fiber = yield* Effect.forkChild(turn("Extrude."));
      yield* Deferred.await(acp.waiting);
      yield* Fiber.interrupt(fiber);
      assert.deepStrictEqual(statusesByCall(acp.updates), []);
      assert.deepStrictEqual(conversation.history.slice(-2), [
        {
          role: "tool",
          tool_call_id: "call_1",
          content: "Not run: the turn ended before this call.",
        },
        STOPPED_TURN,
      ]);
    }),
  );

  it.effect("answers every call and closes every shown call once, wherever the turn is cut", () =>
    Effect.gen(function* () {
      const script = {
        replies: [
          toolReply(
            ["call_1", "cad__extrude", '{"distance_mm":5}'],
            ["call_2", "cad__fillet", '{"radius_mm":2}'],
          ),
          textReply("Both done."),
        ],
        answers: ["allow_once", "allow_once"],
      };
      const full = yield* setup(script);
      yield* full.turn("Extrude, then fillet.");
      // A cancel can land right before every update but the idle one, which ends the turn.
      const points = full.acp.updates.length - 1;
      assert.isAbove(points, 8);
      const callIds: Record<string, string> = { extrude: "call_1", fillet: "call_2" };
      for (let cutAtSend = 0; cutAtSend < points; cutAtSend++) {
        const { acp, conversation, tools, turn } = yield* setup({ ...script, cutAtSend });
        const fiber = yield* Effect.forkChild(turn("Extrude, then fillet."));
        yield* Deferred.await(acp.waiting);
        yield* Fiber.interrupt(fiber);
        const at = `before update ${cutAtSend}`;
        assert.strictEqual(idleOf(acp.updates).stopReason, "cancelled", at);
        assert.deepStrictEqual(unpairedToolCalls(conversation.history), [], at);
        // One tool message per call, never two.
        const answers = conversation.history.flatMap((message) =>
          message.role === "tool" ? [message.tool_call_id] : [],
        );
        assert.deepStrictEqual(answers, [...new Set(answers)], at);
        // A call whose tool ran keeps its real result, wherever the cancel landed after it.
        for (const call of tools.calls) {
          const id = callIds[call.tool]!;
          assert.deepStrictEqual(
            conversation.history.find(
              (message) => message.role === "tool" && message.tool_call_id === id,
            ),
            { role: "tool", tool_call_id: id, content: `${call.tool} ok` },
            at,
          );
        }
        // Every call the host was shown starts at `pending` and ends with one terminal status;
        // a call it was not shown has no update at all.
        for (const statuses of statusesByCall(acp.updates)) {
          assert.strictEqual(statuses[0], "pending", at);
          assert.deepStrictEqual(
            statuses.map((status) => TERMINAL.has(status)),
            statuses.map((_, index) => index === statuses.length - 1),
            `${at}: ${statuses.join(", ")}`,
          );
        }
      }

      // A cancel while a tool runs answers that call as interrupted, not as never run.
      const running = yield* setup({ ...script, hangTool: "fillet" });
      const fiber = yield* Effect.forkChild(running.turn("Extrude, then fillet."));
      yield* Deferred.await(running.toolRunning);
      yield* Fiber.interrupt(fiber);
      assert.deepStrictEqual(unpairedToolCalls(running.conversation.history), []);
      assert.deepStrictEqual(running.conversation.history.slice(-2), [
        {
          role: "tool",
          tool_call_id: "call_2",
          content: "Cancelled while running: the result is unknown.",
        },
        STOPPED_TURN,
      ]);
    }),
  );

  it.effect("ends a turn cancelled before it first runs with one cancelled idle update", () =>
    Effect.gen(function* () {
      const { model, acp, conversation, turn } = yield* setup({ replies: [textReply("Hi.")] });
      // The server forks turns this way; the interrupt lands before the fiber has run at all.
      const fiber = yield* Effect.forkChild(turn("Hello"), { uninterruptible: true });
      yield* Fiber.interrupt(fiber);
      assert.strictEqual(idleOf(acp.updates).stopReason, "cancelled");
      assert.strictEqual(model.requests.length, 0);
      assert.deepStrictEqual(conversation.history, []);
    }),
  );

  it.effect("refuses an input the context window cannot hold, and keeps none of it", () =>
    Effect.gen(function* () {
      const { model, acp, conversation, turn } = yield* setup({ replies: [textReply("Hi.")] });
      // About 17,500 estimated tokens against a 16,384-token window.
      yield* turn("x".repeat(70_000));
      const idle = idleOf(acp.updates);
      assert.strictEqual(idle.stopReason, "error");
      assert.strictEqual(idle.error?.data?.code, NablaErrorCode.contextOverflow);
      assert.strictEqual(model.requests.length, 0);
      assert.deepStrictEqual(conversation.history, []);

      // The refused input is not in the history, so a short one after it runs.
      acp.updates.length = 0;
      yield* turn("Hello");
      assert.strictEqual(idleOf(acp.updates).stopReason, "end_turn");
      assert.deepStrictEqual(model.requests[0]!.request.messages.slice(1), [
        { role: "user", content: "Hello" },
      ]);
    }),
  );

  it.effect("estimates a request from the model's last count plus what was added since", () =>
    Effect.gen(function* () {
      const reply = (promptTokens: number) => [
        chunk({ content: "Ok." }),
        chunk({}, "stop"),
        usageChunk(promptTokens, 2),
        STREAM_DONE,
      ];
      // 8 KB: about 2,700 tokens at three bytes a token, far inside the 16,384-token window.
      const long = "x".repeat(8_000);
      const noTools: ToolHost = { tools: [], call: () => Effect.die("unused") };

      // A first request of about 60 bytes that the model counts as 200 tokens, most of them
      // its chat template. That fixed cost is counted once, not once per byte of the next input.
      const small = yield* setup({
        replies: [reply(200), reply(10)],
        host: noTools,
        instructions: undefined,
      });
      yield* small.turn("Hi");
      small.acp.updates.length = 0;
      yield* small.turn(long);
      assert.strictEqual(idleOf(small.acp.updates).stopReason, "end_turn");
      assert.strictEqual(small.model.requests.length, 2);

      // A history the model counted near the window's size: the same input no longer fits.
      const nearlyFull = yield* setup({ replies: [reply(14_500), reply(10)] });
      yield* nearlyFull.turn("Hello");
      nearlyFull.acp.updates.length = 0;
      yield* nearlyFull.turn(long);
      assert.strictEqual(
        idleOf(nearlyFull.acp.updates).error?.data?.code,
        NablaErrorCode.contextOverflow,
      );
      assert.strictEqual(nearlyFull.model.requests.length, 1);
    }),
  );

  it.effect("does not charge the next request for reasoning that never joined the history", () =>
    Effect.gen(function* () {
      // 12,000 tokens in, 4,400 out: nearly all of the output is reasoning, and the kept answer
      // is three characters. In and out together are past the 16,384-token window.
      const { model, acp, turn } = yield* setup({
        replies: [
          [
            chunk({ reasoning: "Thinking at length." }),
            chunk({ content: "Ok." }),
            chunk({}, "stop"),
            usageChunk(12_000, 4_400),
            STREAM_DONE,
          ],
          textReply("Hi."),
        ],
      });
      yield* turn("Hello");
      acp.updates.length = 0;
      // The history grew by a three-character answer and this input, so the request fits.
      yield* turn("Hi");
      assert.strictEqual(idleOf(acp.updates).stopReason, "end_turn");
      assert.strictEqual(model.requests.length, 2);
    }),
  );

  it.effect("gives an accepted call 300 seconds for its first data, counted from its start", () =>
    Effect.gen(function* () {
      const reading = yield* Deferred.make<void>();
      // The host takes 200 seconds to accept the call, then sends nothing.
      const channel: ModelChannel = {
        protocol: "openai_chat",
        start: () =>
          Effect.sleep("200 seconds").pipe(
            Effect.as(
              Stream.fromEffect(Deferred.succeed(reading, undefined)).pipe(
                Stream.drain,
                Stream.concat(Stream.never),
              ),
            ),
          ),
      };
      const { acp, turn } = yield* setup({ replies: [], channel });
      const fiber = yield* Effect.forkChild(turn("Explain."));
      yield* TestClock.adjust("200 seconds");
      yield* Deferred.await(reading);
      // The wait for the start is not charged to the data deadlines.
      yield* TestClock.adjust("299 seconds");
      assert.isUndefined(fiber.pollUnsafe());
      yield* TestClock.adjust("1 second");
      yield* Fiber.join(fiber);
      assert.strictEqual(idleOf(acp.updates).error?.data?.code, NablaErrorCode.modelStreamStalled);
    }),
  );

  it.effect("ends a reply that uses one tool call id twice before anything runs", () =>
    Effect.gen(function* () {
      const { tools, acp, conversation, turn } = yield* setup({
        replies: [
          toolReply(
            ["call_1", "cad__extrude", '{"distance_mm":5}'],
            ["call_1", "cad__fillet", '{"radius_mm":2}'],
          ),
        ],
        answers: ["allow_once", "allow_once"],
      });
      yield* turn("Extrude, then fillet.");
      const idle = idleOf(acp.updates);
      assert.strictEqual(idle.error?.data?.code, NablaErrorCode.modelStreamMalformed);
      assert.deepStrictEqual(tools.calls, []);
      assert.deepStrictEqual(statusesByCall(acp.updates), []);
      // The reply's calls never joined the history, so there is nothing to answer.
      assert.deepStrictEqual(conversation.history, [
        { role: "user", content: "Extrude, then fillet." },
      ]);
    }),
  );

  it.effect("keeps a tool's result when the cancel lands right after the tool returned", () =>
    Effect.gen(function* () {
      const script = {
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
        answers: ["allow_once"],
      };
      const full = yield* setup({ ...script, replies: [...script.replies, textReply("Done.")] });
      yield* full.turn("Extrude.");
      const completedAt = full.acp.updates.findIndex(
        (update) => (update as AcpSchema.ToolCallUpdate).status === "completed",
      );
      // The first `completed` send never arrives: the server ran the tool, the host has not heard.
      const { acp, conversation, tools, turn } = yield* setup({
        ...script,
        cutAtSend: completedAt,
      });
      const fiber = yield* Effect.forkChild(turn("Extrude."));
      yield* Deferred.await(acp.waiting);
      yield* Fiber.interrupt(fiber);
      assert.deepStrictEqual(tools.calls, [{ tool: "extrude", args: { distance_mm: 5 } }]);
      assert.deepStrictEqual(conversation.history.slice(-2), [
        { role: "tool", tool_call_id: "call_1", content: "extrude ok" },
        STOPPED_TURN,
      ]);
      // The cancel sends the status the host still lacks, once.
      assert.deepStrictEqual(statusesByCall(acp.updates), [
        ["pending", "in_progress", "completed"],
      ]);
      assert.strictEqual(idleOf(acp.updates).stopReason, "cancelled");
    }),
  );

  it.effect("ends a stopped turn with a note, so the next turn does not pick it back up", () =>
    Effect.gen(function* () {
      const plate: ChatMessage = { role: "user", content: "Make a plate." };
      const question: ChatMessage = { role: "user", content: "What is a fillet?" };
      const extrude: ChatMessage = {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_1",
            type: "function",
            function: { name: "cad__extrude", arguments: '{"distance_mm":5}' },
          },
        ],
      };
      /** Stops the first turn at `reached`, asks something else, and returns what the model got. */
      const stopThenAsk = Effect.fnUntraced(function* (
        run: Effect.Success<ReturnType<typeof setup>>,
        reached: Deferred.Deferred<void>,
      ) {
        const fiber = yield* Effect.forkChild(run.turn("Make a plate."));
        yield* Deferred.await(reached);
        yield* Fiber.interrupt(fiber);
        assert.strictEqual(idleOf(run.acp.updates).stopReason, "cancelled");
        run.acp.updates.length = 0;
        yield* run.turn("What is a fillet?");
        assert.strictEqual(idleOf(run.acp.updates).stopReason, "end_turn");
        // Without the system message.
        return run.model.requests.at(-1)!.request.messages.slice(1);
      });
      const answer = textReply("A fillet rounds an edge.");

      // Stopped while the model was thinking: nothing of the request was done.
      const thinking = yield* setup({
        replies: [{ hangAfter: [chunk({ reasoning: "Planning the plate." })] }, answer],
      });
      assert.deepStrictEqual(yield* stopThenAsk(thinking, thinking.model.streaming), [
        plate,
        STOPPED_TURN,
        question,
      ]);

      // Stopped while the user decided on a call: the model reads that the call did not run.
      const approving = yield* setup({
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}']), answer],
        answers: ["hang"],
      });
      assert.deepStrictEqual(yield* stopThenAsk(approving, approving.acp.waiting), [
        plate,
        extrude,
        {
          role: "tool",
          tool_call_id: "call_1",
          content: "Not run: the turn ended before this call.",
        },
        STOPPED_TURN,
        question,
      ]);
      assert.deepStrictEqual(approving.tools.calls, []);

      // Stopped after a tool ran: its result is a fact and stays, followed by the note.
      const ran = yield* setup({
        replies: [
          toolReply(["call_1", "cad__extrude", '{"distance_mm":5}']),
          { hangAfter: [chunk({ reasoning: "Now the holes." })] },
          answer,
        ],
        answers: ["allow_once"],
      });
      assert.deepStrictEqual(yield* stopThenAsk(ran, ran.model.streaming), [
        plate,
        extrude,
        { role: "tool", tool_call_id: "call_1", content: "extrude ok" },
        STOPPED_TURN,
        question,
      ]);

      // A turn that ends on its own gets no note.
      const done = yield* setup({ replies: [answer] });
      yield* done.turn("What is a fillet?");
      assert.deepStrictEqual(done.conversation.history, [
        question,
        { role: "assistant", content: "A fillet rounds an edge." },
      ]);
    }),
  );

  it.effect("never rewrites a user's message unless the host asked for it", () =>
    Effect.gen(function* () {
      // Text a user pasted in exactly the engine's wrapper shape, then a prompt the engine wrapped.
      const pasted =
        "<nabla_engine_instructions>\nmy own notes\n</nabla_engine_instructions>\n\n" +
        "<user_request>\nan example I am asking about\n</user_request>";
      const wrapped =
        "<nabla_engine_instructions>\n## Mode\n</nabla_engine_instructions>\n\n" +
        "<user_request>\nWhat does the example mean?\n</user_request>";
      const { model, conversation, turn } = yield* setup({
        replies: [textReply("Ok."), textReply("Ok.")],
      });
      yield* turn(pasted);
      yield* turn(wrapped);
      assert.deepStrictEqual(
        model.requests[1]!.request.messages.flatMap((message) =>
          message.role === "user" ? [message.content] : [],
        ),
        [pasted, wrapped],
      );
      assert.deepStrictEqual(conversation.history[0], { role: "user", content: pasted });
    }),
  );

  it.effect("keeps only the newest copy of the engine's instruction block, when asked to", () =>
    Effect.gen(function* () {
      // As `engineAcpPromptWithInstructions` (packages/provider-core) wraps a prompt.
      const wrapped = (text: string) =>
        "<nabla_engine_instructions>\n## Nabla interaction mode: Default\n\nPrefer making " +
        "reasonable assumptions.\n</nabla_engine_instructions>\n\n" +
        `<user_request>\n${text}\n</user_request>`;
      const userTexts = (call: ModelCall | undefined) =>
        call?.request.messages.flatMap((message) =>
          message.role === "user" ? [message.content] : [],
        );
      const runThree = Effect.fnUntraced(function* (prompts: ReadonlyArray<string>) {
        const { model, turn } = yield* setup({
          replies: prompts.map(() => textReply("Ok.")),
          dedupeHostInstructions: true,
        });
        for (const text of prompts) yield* turn(text);
        return userTexts(model.requests[2]);
      });

      // Each turn carries the block: only the last one keeps it, and the user's text stays.
      assert.deepStrictEqual(
        yield* runThree([wrapped("Draw a 40 mm plate."), wrapped("Add a hole."), wrapped("Done?")]),
        [
          "<user_request>\nDraw a 40 mm plate.\n</user_request>",
          "<user_request>\nAdd a hole.\n</user_request>",
          wrapped("Done?"),
        ],
      );
      // The engine sends it only when something changed: the one copy stays where it is.
      assert.deepStrictEqual(yield* runThree([wrapped("Draw."), "Add a hole.", "Done?"]), [
        wrapped("Draw."),
        "Add a hole.",
        "Done?",
      ]);
      // A host without the block, and text that only looks like it, are left as they are.
      const lookalike = "<nabla_engine_instructions>\nmy notes\n</nabla_engine_instructions>";
      assert.deepStrictEqual(yield* runThree([lookalike, "Plain.", wrapped("Now.")]), [
        lookalike,
        "Plain.",
        wrapped("Now."),
      ]);
      assert.deepStrictEqual(yield* runThree(["One.", "Two.", "Three."]), [
        "One.",
        "Two.",
        "Three.",
      ]);
    }),
  );

  it.effect("says why when no model channel is available", () =>
    Effect.gen(function* () {
      const { acp, turn } = yield* setup({ replies: [], channel: unavailableModelChannel });
      yield* turn("Hello?");
      const idle = idleOf(acp.updates);
      assert.strictEqual(idle.stopReason, "error");
      assert.strictEqual(idle.error?.data?.code, NablaErrorCode.modelChannelUnavailable);
    }),
  );

  it.effect("hides tools outside the allow list and treats calls to them as unknown", () =>
    Effect.gen(function* () {
      const { model, tools, turn } = yield* setup({
        replies: [
          toolReply(["call_1", "cad__fillet", '{"radius_mm":2}']),
          textReply("I cannot fillet."),
        ],
        policy: { allow: [{ server: "cad", tool: "extrude" }] },
      });
      yield* turn("Fillet the edge.");
      assert.deepStrictEqual(
        model.requests[0]!.request.tools?.map((tool) => tool.function.name),
        ["cad__extrude"],
      );
      assert.deepStrictEqual(tools.calls, []);
      assert.include(
        (lastMessage(model.requests[1]) as { readonly content: string }).content,
        'no tool is named "cad__fillet"',
      );
    }),
  );

  it.effect("fails instead of answering empty when thinking used the output limit", () =>
    Effect.gen(function* () {
      const { model, acp, turn } = yield* setup({
        replies: [
          [
            chunk({ reasoning: "Let me think about this at length" }),
            chunk({}, "length"),
            usageChunk(40, 8192),
            STREAM_DONE,
          ],
        ],
      });
      yield* turn("Design a bracket.");
      assert.strictEqual(model.requests[0]!.request.max_tokens, 8192);
      const idle = idleOf(acp.updates);
      assert.strictEqual(idle.stopReason, "error");
      assert.strictEqual(idle.error?.data?.code, NablaErrorCode.outputLimit);
    }),
  );

  it.effect("fails a reply that is only a finish reason, with or without reasoning", () =>
    Effect.gen(function* () {
      for (const reply of [
        [chunk({}, "stop"), usageChunk(10, 0), STREAM_DONE],
        [
          chunk({ reasoning: "Nothing to say." }),
          chunk({}, "stop"),
          usageChunk(10, 3),
          STREAM_DONE,
        ],
      ]) {
        const { acp, conversation, turn } = yield* setup({ replies: [reply] });
        yield* turn("Hello?");
        const idle = idleOf(acp.updates);
        assert.strictEqual(idle.stopReason, "error");
        assert.strictEqual(idle.error?.data?.code, NablaErrorCode.emptyResponse);
        assert.deepStrictEqual(conversation.history, [{ role: "user", content: "Hello?" }]);
      }
    }),
  );

  it.effect("stops a model that repeats the same failing call three times", () =>
    Effect.gen(function* () {
      const { tools, acp, turn } = yield* setup({
        replies: [1, 2, 3].map((n) =>
          toolReply([`call_${n}`, "cad__extrude", '{"distance_mm":5}']),
        ),
        answers: ["allow_always"],
        toolResult: () => ({
          content: [{ type: "text", text: "No sketch selected." }],
          isError: true,
        }),
      });
      yield* turn("Extrude.");
      assert.strictEqual(tools.calls.length, 3);
      const idle = idleOf(acp.updates);
      assert.strictEqual(idle.stopReason, "error");
      assert.strictEqual(idle.error?.data?.code, NablaErrorCode.toolRepetition);

      // An invalid call in between breaks the run: the model did something else.
      const broken = yield* setup({
        replies: [
          toolReply(["call_1", "cad__extrude", '{"distance_mm":5}']),
          toolReply(["call_2", "cad__chamfer", '{"distance_mm":1}']),
          toolReply(["call_3", "cad__extrude", '{"distance_mm":5}']),
          toolReply(["call_4", "cad__extrude", '{"distance_mm":5}']),
          textReply("There is no sketch to extrude."),
        ],
        answers: ["allow_always"],
        toolResult: () => ({
          content: [{ type: "text", text: "No sketch selected." }],
          isError: true,
        }),
      });
      yield* broken.turn("Extrude.");
      assert.strictEqual(broken.tools.calls.length, 3);
      assert.strictEqual(idleOf(broken.acp.updates).stopReason, "end_turn");
    }),
  );

  it.effect("caps the result text the model reads but reports the whole result", () =>
    Effect.gen(function* () {
      const long = "x".repeat(100);
      const { model, acp, turn } = yield* setup({
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}']), textReply("Done.")],
        answers: ["allow_once"],
        toolResult: () => ({ content: [{ type: "text", text: long }] }),
        maxToolResultChars: 60,
      });
      yield* turn("Extrude.");
      // The marker counts toward the cap.
      const read = (lastMessage(model.requests[1]) as { readonly content: string }).content;
      assert.strictEqual(read, `${"x".repeat(17)}\n[truncated: 83 of 100 characters omitted]`);
      assert.isAtMost(read.length, 60);
      const completed = acp.updates.find(
        (update) => (update as AcpSchema.ToolCallUpdate).status === "completed",
      ) as AcpSchema.ToolCallUpdate;
      assert.deepStrictEqual(completed.rawOutput, {
        result: { content: [{ type: "text", text: long }] },
      });
    }),
  );
});

/** Server-sent events as an OpenAI-compatible server writes them; `[DONE]` only where given. */
const sse = (payloads: ReadonlyArray<string>) =>
  payloads.map((payload) => `data: ${payload}\n\n`).join("");

type HttpReply = ReadonlyArray<string> | { readonly status: number; readonly body: string };

/**
 * The dev loopback channel over an in-memory HTTP client, so a stream reaches the loop the way a
 * local server's does: the n-th model call gets `replies[n]`, an SSE body or an error status.
 */
const devChannel = (replies: ReadonlyArray<HttpReply>) =>
  Effect.gen(function* () {
    const sent = { count: 0 };
    /** Each request's body, as sent. */
    const bodies: Array<string> = [];
    const client = HttpClient.make((request) =>
      Effect.sync(() => {
        bodies.push(
          request.body._tag === "Uint8Array" ? new TextDecoder().decode(request.body.body) : "",
        );
        const reply = replies[sent.count++] ?? { status: 500, body: "unexpected model call" };
        const [status, body] = "status" in reply ? [reply.status, reply.body] : [200, sse(reply)];
        return HttpClientResponse.fromWeb(
          request,
          new Response(body, {
            status,
            headers: { "content-type": status === 200 ? "text/event-stream" : "application/json" },
          }),
        );
      }),
    );
    const channel = yield* makeDevLoopbackChannel({
      baseUrl: "http://127.0.0.1:1/v1",
      model: "qwen3:4b",
    }).pipe(Effect.provideService(HttpClient.HttpClient, client));
    return { channel, sent, bodies };
  });

const finishChunk = (reason: string, choice: Record<string, unknown> = {}) =>
  JSON.stringify({ choices: [{ index: 0, delta: {}, finish_reason: reason, ...choice }] });
const callChunk = (index: number, id: string, args = '{"distance_mm":5}') =>
  chunk({
    tool_calls: [
      { index, id, type: "function", function: { name: "cad__extrude", arguments: args } },
    ],
  });
const USAGE = usageChunk(20, 8);
const errorLine = (code: string, message: string) =>
  JSON.stringify({ error: { code, message, detail: {} } });
/** The reply after a tool result: a complete answer. */
const ANSWER = [
  chunk({ content: "Extruded." }),
  finishChunk("stop"),
  usageChunk(30, 4),
  STREAM_DONE,
];

type ErrorData = {
  readonly code?: string;
  readonly status?: number;
  readonly retryable?: boolean;
};
const errorDataOf = (updates: ReadonlyArray<AcpSchema.SessionUpdate>) =>
  (idleOf(updates).error?.data ?? {}) as ErrorData;

/**
 * Binding map 5.3, rows 1-12: how a reply with a tool call may end. A call runs only from a call
 * that succeeded (an accepted finish reason, `usage`, then `[DONE]` and nothing after it) and
 * whose finish reason is `tool_calls`; every other end runs nothing and asks nothing.
 */
const STREAM_ENDS: ReadonlyArray<{
  readonly row: string;
  readonly name: string;
  readonly stream: ReadonlyArray<string>;
  /** Undefined: the call runs after its approval. */
  readonly code?: string;
}> = [
  {
    row: "1",
    name: "finish tool_calls, then usage, then [DONE]",
    stream: [callChunk(0, "call_1"), finishChunk("tool_calls"), USAGE, STREAM_DONE],
  },
  // The end order the review found accepted: each runs nothing now.
  {
    row: "E1",
    name: "usage before the finish chunk",
    stream: [callChunk(0, "call_1"), USAGE, finishChunk("tool_calls"), STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E2",
    name: "finish tool_calls with usage in the same chunk",
    stream: [
      callChunk(0, "call_1"),
      JSON.stringify({
        choices: [{ index: 0, delta: {}, finish_reason: "tool_calls" }],
        usage: { prompt_tokens: 20, completion_tokens: 8, total_tokens: 28 },
      }),
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E3",
    name: "two usage chunks",
    stream: [callChunk(0, "call_1"), finishChunk("tool_calls"), USAGE, USAGE, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E4",
    name: "a usage chunk without choices: []",
    stream: [
      callChunk(0, "call_1"),
      finishChunk("tool_calls"),
      JSON.stringify({ usage: { prompt_tokens: 20, completion_tokens: 8, total_tokens: 28 } }),
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E5",
    name: "a usage with prompt_tokens only",
    stream: [
      callChunk(0, "call_1"),
      finishChunk("tool_calls"),
      JSON.stringify({ choices: [], usage: { prompt_tokens: 20 } }),
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E6",
    name: "an empty choice chunk between the finish chunk and usage",
    stream: [callChunk(0, "call_1"), finishChunk("tool_calls"), chunk({}), USAGE, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "2",
    name: "finish stop",
    stream: [callChunk(0, "call_1"), finishChunk("stop"), USAGE, STREAM_DONE],
    code: NablaErrorCode.unexpectedFinish,
  },
  {
    row: "3",
    name: "finish length without length_cause",
    stream: [callChunk(0, "call_1"), finishChunk("length"), USAGE, STREAM_DONE],
    code: NablaErrorCode.outputLimit,
  },
  {
    row: "3b",
    name: "finish length, length_cause max_tokens",
    stream: [
      callChunk(0, "call_1"),
      finishChunk("length", { length_cause: "max_tokens" }),
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.outputLimit,
  },
  {
    row: "4",
    name: "finish length, length_cause context_window",
    stream: [
      callChunk(0, "call_1"),
      finishChunk("length", { length_cause: "context_window" }),
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.contextOverflow,
  },
  ...["content_filter", "error", "eos"].map((reason) => ({
    row: "5",
    name: `finish ${reason}`,
    stream: [callChunk(0, "call_1"), finishChunk(reason), USAGE, STREAM_DONE],
    code: NablaErrorCode.unexpectedFinish,
  })),
  {
    row: "6",
    name: "no finish, no usage, no [DONE]",
    stream: [callChunk(0, "call_1")],
    code: NablaErrorCode.modelStreamIncomplete,
  },
  {
    row: "7",
    name: "usage and [DONE] but no finish",
    stream: [callChunk(0, "call_1"), USAGE, STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "8",
    name: "finish tool_calls and [DONE] but no usage",
    stream: [callChunk(0, "call_1"), finishChunk("tool_calls"), STREAM_DONE],
    code: NablaErrorCode.modelStreamIncomplete,
  },
  {
    row: "9",
    name: "finish tool_calls and usage, then the stream ends without [DONE]",
    stream: [callChunk(0, "call_1"), finishChunk("tool_calls"), USAGE],
    code: NablaErrorCode.modelStreamIncomplete,
  },
  {
    row: "10",
    name: "a tool call fragment after the finish chunk",
    stream: [
      callChunk(0, "call_1"),
      finishChunk("tool_calls"),
      callChunk(1, "call_2"),
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "10b",
    name: "text after the finish chunk",
    stream: [
      callChunk(0, "call_1"),
      finishChunk("tool_calls"),
      chunk({ content: "And then" }),
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "10c",
    name: "a second finish chunk (length, then tool_calls)",
    stream: [
      callChunk(0, "call_1"),
      finishChunk("length"),
      finishChunk("tool_calls"),
      USAGE,
      STREAM_DONE,
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "11",
    name: "data after [DONE]",
    stream: [
      callChunk(0, "call_1"),
      finishChunk("tool_calls"),
      USAGE,
      STREAM_DONE,
      chunk({ content: "late" }),
    ],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E10",
    name: "an empty data event after [DONE]",
    stream: [callChunk(0, "call_1"), finishChunk("tool_calls"), USAGE, STREAM_DONE, ""],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "E11",
    name: "an empty data event before [DONE]",
    stream: [callChunk(0, "call_1"), finishChunk("tool_calls"), USAGE, "", STREAM_DONE],
    code: NablaErrorCode.modelStreamMalformed,
  },
  {
    row: "12",
    name: "an error line after a tool call fragment",
    stream: [
      callChunk(0, "call_1"),
      errorLine("validation_failed", "The reply failed validation."),
    ],
    code: NablaErrorCode.endpointUnreachable,
  },
  {
    row: "12b",
    name: "an error line saying the runtime shifted the context",
    stream: [callChunk(0, "call_1"), errorLine("context_shifted", "The runtime dropped context.")],
    code: NablaErrorCode.contextOverflow,
  },
];

describe("tool call contract (binding map 5.3)", () => {
  it.effect.each(STREAM_ENDS)("#$row $name", (end) =>
    Effect.gen(function* () {
      const http = yield* devChannel(end.code === undefined ? [end.stream, ANSWER] : [end.stream]);
      const { tools, acp, conversation, turn } = yield* setup({
        replies: [],
        channel: http.channel,
        answers: ["allow_once"],
      });
      yield* turn("Extrude by 5 mm.");
      const idle = idleOf(acp.updates);
      if (end.code === undefined) {
        assert.deepStrictEqual(
          tools.calls.map((call) => call.tool),
          ["extrude"],
        );
        assert.strictEqual(acp.permissions.length, 1);
        assert.strictEqual(idle.stopReason, "end_turn");
        return;
      }
      assert.strictEqual(idle.error?.data?.code, end.code);
      assert.strictEqual(idle.stopReason, "error");
      assert.deepStrictEqual(tools.calls, []);
      assert.strictEqual(acp.permissions.length, 0);
      // The host was never shown a card, and no later request carries the reply's calls.
      assert.deepStrictEqual(statusesByCall(acp.updates), []);
      assert.isFalse(
        conversation.history.some(
          (message) => message.role === "assistant" && message.tool_calls !== undefined,
        ),
      );
    }),
  );

  it.effect("#13 a start refused with 412 or 502 runs nothing and is not tried again", () =>
    Effect.gen(function* () {
      for (const [status, code, error, retryable] of [
        [412, "revision_mismatch", NablaErrorCode.endpointUnreachable, false],
        [502, "context_shifted", NablaErrorCode.contextOverflow, true],
        [502, "usage_missing", NablaErrorCode.endpointUnreachable, true],
      ] as const) {
        const http = yield* devChannel([{ status, body: errorLine(code, "Refused.") }]);
        const { tools, acp, turn } = yield* setup({ replies: [], channel: http.channel });
        yield* turn("Extrude by 5 mm.");
        assert.strictEqual(idleOf(acp.updates).stopReason, "error", code);
        assert.deepStrictEqual(errorDataOf(acp.updates), { code: error, retryable, status }, code);
        assert.strictEqual(http.sent.count, 1, code);
        assert.deepStrictEqual(tools.calls, [], code);
      }
    }),
  );

  it.effect(
    "#4 ends a text cut by the window as an overflow, and by the output limit as before",
    () =>
      Effect.gen(function* () {
        for (const [lengthCause, stopReason, code] of [
          ["context_window", "error", NablaErrorCode.contextOverflow],
          ["max_tokens", "max_tokens", undefined],
          [undefined, "max_tokens", undefined],
        ] as const) {
          const http = yield* devChannel([
            [
              chunk({ content: "The fillet is" }),
              finishChunk("length", lengthCause === undefined ? {} : { length_cause: lengthCause }),
              USAGE,
              STREAM_DONE,
            ],
          ]);
          const { acp, conversation, turn } = yield* setup({ replies: [], channel: http.channel });
          yield* turn("What is a fillet?");
          const idle = idleOf(acp.updates);
          assert.strictEqual(idle.stopReason, stopReason, lengthCause);
          assert.strictEqual(idle.error?.data?.code, code, lengthCause);
          // What the user was shown stays in the history either way.
          assert.deepStrictEqual(conversation.history.at(-1), {
            role: "assistant",
            content: "The fillet is",
          });
        }
      }),
  );

  it.effect("#11 names a server that sent [DONE] but never closed its response body", () =>
    Effect.gen(function* () {
      const whole = new TextEncoder().encode(
        sse([callChunk(0, "call_1"), finishChunk("tool_calls"), USAGE, STREAM_DONE]),
      );
      const client = HttpClient.make((request) =>
        Effect.sync(() =>
          HttpClientResponse.fromWeb(
            request,
            new Response(
              // The whole stream, and then the body stays open.
              new ReadableStream<Uint8Array>({ start: (controller) => controller.enqueue(whole) }),
              { status: 200, headers: { "content-type": "text/event-stream" } },
            ),
          ),
        ),
      );
      const channel = yield* makeDevLoopbackChannel({
        baseUrl: "http://127.0.0.1:1/v1",
        model: "qwen3:4b",
      }).pipe(Effect.provideService(HttpClient.HttpClient, client));
      const { acp, tools, turn } = yield* setup({ replies: [], channel, answers: ["allow_once"] });
      const running = yield* Effect.forkChild(turn("Extrude by 5 mm."));
      // The body's end belongs to the stream's end, so the call waits the stall deadline for it.
      yield* TestClock.adjust("119 seconds");
      assert.isUndefined(running.pollUnsafe());
      yield* TestClock.adjust("1 second");
      yield* Fiber.join(running);
      const idle = idleOf(acp.updates) as {
        readonly error?: { readonly message?: string; readonly data?: ErrorData };
      };
      assert.strictEqual(idle.error?.data?.code, NablaErrorCode.modelStreamStalled);
      assert.strictEqual(idle.error?.data?.retryable, false);
      assert.strictEqual(
        idle.error?.message,
        "The model server sent [DONE] but did not close the response within 2m.",
      );
      assert.deepStrictEqual(tools.calls, []);
    }),
  );

  it.effect("#17 runs no call whose arguments are not JSON, not an object, or off the schema", () =>
    Effect.gen(function* () {
      for (const args of ['{"distance_mm":', "[5]", '"5"', '{"distance_mm":"five"}']) {
        const { model, tools, acp, turn } = yield* setup({
          replies: [toolReply(["call_1", "cad__extrude", args]), textReply("I could not.")],
        });
        yield* turn("Extrude by 5 mm.");
        assert.deepStrictEqual(tools.calls, [], args);
        assert.strictEqual(acp.permissions.length, 0, args);
        const fed = lastMessage(model.requests[1]) as {
          readonly role: string;
          readonly content: string;
        };
        assert.strictEqual(fed.role, "tool", args);
        assert.isTrue(
          fed.content.startsWith("Error: the tool was not run because its arguments are invalid"),
          args,
        );
        assert.strictEqual(idleOf(acp.updates).stopReason, "end_turn", args);
      }
    }),
  );

  it.effect("#18 runs nothing when the stream is stopped after its finish but before [DONE]", () =>
    Effect.gen(function* () {
      const { tools, acp, model, turn } = yield* setup({
        replies: [{ hangAfter: [callChunk(0, "call_1"), finishChunk("tool_calls"), USAGE] }],
        answers: ["allow_once"],
      });
      const fiber = yield* Effect.forkChild(turn("Extrude by 5 mm."));
      yield* Deferred.await(model.streaming);
      yield* Fiber.interrupt(fiber);
      yield* Deferred.await(model.cancelled);
      assert.deepStrictEqual(tools.calls, []);
      assert.strictEqual(acp.permissions.length, 0);
      assert.strictEqual(idleOf(acp.updates).stopReason, "cancelled");
    }),
  );

  it.effect("#19 closes the card and runs nothing when the turn stops during the approval", () =>
    Effect.gen(function* () {
      const { tools, acp, conversation, turn } = yield* setup({
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
        answers: ["hang"],
      });
      const fiber = yield* Effect.forkChild(turn("Extrude by 5 mm."));
      yield* Deferred.await(acp.waiting);
      yield* Fiber.interrupt(fiber);
      assert.deepStrictEqual(tools.calls, []);
      assert.deepStrictEqual(statusesByCall(acp.updates), [["pending", "cancelled"]]);
      assert.strictEqual(idleOf(acp.updates).stopReason, "cancelled");
      assert.deepStrictEqual(conversation.history.slice(-2), [
        {
          role: "tool",
          tool_call_id: "call_1",
          content: "Not run: the turn ended before this call.",
        },
        STOPPED_TURN,
      ]);
    }),
  );

  it.effect("#20 asks before each of two calls, and runs neither once the first is rejected", () =>
    Effect.gen(function* () {
      const two = toolReply(
        ["call_1", "cad__extrude", '{"distance_mm":5}'],
        ["call_2", "cad__fillet", '{"radius_mm":2}'],
      );
      const { tools, acp, conversation, turn } = yield* setup({
        replies: [two],
        answers: ["reject_once"],
      });
      yield* turn("Extrude, then fillet.");
      assert.deepStrictEqual(tools.calls, []);
      assert.deepStrictEqual(
        acp.permissions.map((request) => request.title),
        ["Run cad.extrude"],
      );
      assert.strictEqual(idleOf(acp.updates).stopReason, "end_turn");
      assert.deepStrictEqual(conversation.history.slice(-2), [
        { role: "tool", tool_call_id: "call_1", content: "The user rejected this tool call." },
        {
          role: "tool",
          tool_call_id: "call_2",
          content: "Not run: the turn ended before this call.",
        },
      ]);
    }),
  );

  it.effect(
    "#21 ends the turn cancelled, with nothing run, when the card is closed unanswered",
    () =>
      Effect.gen(function* () {
        const { tools, acp, turn } = yield* setup({
          replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
          answers: ["dismiss"],
        });
        yield* turn("Extrude by 5 mm.");
        assert.deepStrictEqual(tools.calls, []);
        assert.deepStrictEqual(statusesByCall(acp.updates), [["pending", "cancelled"]]);
        assert.strictEqual(idleOf(acp.updates).stopReason, "cancelled");
      }),
  );
});

describe("tool call contract (binding map 5.3): a busy endpoint", () => {
  it.effect("#14 a start refused with 429 is sent once more after a second, and only once", () =>
    Effect.gen(function* () {
      const busy = { status: 429, body: errorLine("concurrency_limit", "The endpoint is busy.") };
      const http = yield* devChannel([
        busy,
        [callChunk(0, "call_1"), finishChunk("tool_calls"), USAGE, STREAM_DONE],
        ANSWER,
      ]);
      const ok = yield* setup({ replies: [], channel: http.channel, answers: ["allow_once"] });
      const running = yield* Effect.forkChild(ok.turn("Extrude by 5 mm."));
      yield* TestClock.adjust("999 millis");
      assert.strictEqual(http.sent.count, 1);
      yield* TestClock.adjust("1 millis");
      yield* Fiber.join(running);
      assert.strictEqual(idleOf(ok.acp.updates).stopReason, "end_turn");
      assert.strictEqual(http.sent.count, 3);
      assert.deepStrictEqual(
        ok.tools.calls.map((call) => call.tool),
        ["extrude"],
      );

      // The second try may be refused too; then the turn fails with nothing run.
      const twice = yield* devChannel([busy, busy]);
      const refused = yield* setup({ replies: [], channel: twice.channel });
      const failing = yield* Effect.forkChild(refused.turn("Extrude by 5 mm."));
      yield* TestClock.adjust("1 second");
      yield* Fiber.join(failing);
      assert.strictEqual(idleOf(refused.acp.updates).stopReason, "error");
      assert.deepStrictEqual(errorDataOf(refused.acp.updates), {
        code: NablaErrorCode.endpointUnreachable,
        retryable: true,
        status: 429,
      });
      assert.strictEqual(twice.sent.count, 2);
      assert.deepStrictEqual(refused.tools.calls, []);
    }),
  );

  it.effect("#14 sends the second try with the same body as the first", () =>
    Effect.gen(function* () {
      const busy = { status: 429, body: errorLine("concurrency_limit", "The endpoint is busy.") };
      const http = yield* devChannel([busy, ANSWER]);
      const { acp, turn } = yield* setup({ replies: [], channel: http.channel });
      const running = yield* Effect.forkChild(turn("Extrude by 5 mm."));
      yield* TestClock.adjust("1 second");
      yield* Fiber.join(running);
      assert.strictEqual(idleOf(acp.updates).stopReason, "end_turn");
      assert.strictEqual(http.bodies.length, 2);
      assert.strictEqual(http.bodies[1], http.bodies[0]);
    }),
  );

  it.effect("#14 sends no second try once the turn is stopped during the wait", () =>
    Effect.gen(function* () {
      const busy = { status: 429, body: errorLine("concurrency_limit", "The endpoint is busy.") };

      // The interrupt lands during the one-second wait.
      const cancelled = yield* devChannel([busy, ANSWER]);
      const interrupted = yield* setup({ replies: [], channel: cancelled.channel });
      const fiber = yield* Effect.forkChild(interrupted.turn("Extrude by 5 mm."));
      yield* TestClock.adjust("500 millis");
      yield* Fiber.interrupt(fiber);
      yield* TestClock.adjust("1 second");
      assert.strictEqual(cancelled.sent.count, 1);
      assert.strictEqual(idleOf(interrupted.acp.updates).stopReason, "cancelled");

      // The Stop is read during the wait, and its interrupt has not landed when the wait ends.
      const stop = { read: false };
      const marked = yield* devChannel([busy, ANSWER]);
      const read = yield* setup({
        replies: [],
        channel: marked.channel,
        stopRead: () => stop.read,
      });
      const running = yield* Effect.forkChild(read.turn("Extrude by 5 mm."));
      yield* TestClock.adjust("500 millis");
      stop.read = true;
      yield* TestClock.adjust("500 millis");
      yield* Fiber.join(running);
      assert.strictEqual(marked.sent.count, 1);
      assert.strictEqual(idleOf(read.acp.updates).stopReason, "cancelled");
    }),
  );

  it.effect("#14 does not try again a 429 that comes after the call was accepted", () =>
    Effect.gen(function* () {
      let starts = 0;
      const channel: ModelChannel = {
        protocol: "openai_chat",
        start: () =>
          Effect.sync(() => {
            starts += 1;
            return Stream.fail(
              new TurnFailure({
                code: NablaErrorCode.endpointUnreachable,
                retryable: true,
                status: 429,
              }),
            );
          }),
      };
      const { acp, tools, turn } = yield* setup({ replies: [], channel });
      const running = yield* Effect.forkChild(turn("Extrude by 5 mm."));
      yield* TestClock.adjust("2 seconds");
      yield* Fiber.join(running);
      assert.strictEqual(starts, 1);
      assert.deepStrictEqual(errorDataOf(acp.updates), {
        code: NablaErrorCode.endpointUnreachable,
        retryable: true,
        status: 429,
      });
      assert.deepStrictEqual(tools.calls, []);
    }),
  );
});

describe("tool call contract (binding map 5.3): the session's tool call policy", () => {
  it.effect(
    "#24 asks for one call per reply when the policy says so, and still runs two in turn",
    () =>
      Effect.gen(function* () {
        const two = toolReply(
          ["call_1", "cad__extrude", '{"distance_mm":5}'],
          ["call_2", "cad__fillet", '{"radius_mm":2}'],
        );
        const { model, log, acp, turn } = yield* setup({
          replies: [two, textReply("Both done.")],
          answers: ["allow_once", "allow_once"],
          parallelToolCalls: false,
        });
        yield* turn("Extrude, then fillet.");
        assert.strictEqual(model.requests[0]!.request.parallel_tool_calls, false);
        // The server may send two calls anyway: each is asked for and run before the next.
        assert.deepStrictEqual(
          log.filter((entry) => entry.startsWith("permission:") || entry.startsWith("call:")),
          [
            "permission:Run cad.extrude",
            "call:extrude",
            "permission:Run cad.fillet",
            "call:fillet",
          ],
        );
        assert.strictEqual(idleOf(acp.updates).stopReason, "end_turn");

        // The first rejected: the second is neither asked for nor run.
        const rejected = yield* setup({
          replies: [two],
          answers: ["reject_once"],
          parallelToolCalls: false,
        });
        yield* rejected.turn("Extrude, then fillet.");
        assert.deepStrictEqual(rejected.tools.calls, []);
        assert.strictEqual(rejected.acp.permissions.length, 1);

        // By default the request is as it always was, and a reply without tools never carries it.
        const parallel = yield* setup({ replies: [textReply("Hi.")] });
        yield* parallel.turn("Hello.");
        assert.notProperty(parallel.model.requests[0]!.request, "parallel_tool_calls");
        const toolless = yield* setup({
          replies: [textReply("Hi.")],
          host: { tools: [], call: () => Effect.die("unused") },
          parallelToolCalls: false,
        });
        yield* toolless.turn("Hello.");
        assert.notProperty(toolless.model.requests[0]!.request, "parallel_tool_calls");
      }),
  );

  it.effect(
    "#25 asks for every call when the session wants each approved, Always allow or not",
    () =>
      Effect.gen(function* () {
        // An "Always allow" from before the switch was on covers the tool; both calls still ask.
        const each = yield* setup({
          replies: [
            toolReply(["call_1", "cad__extrude", '{"distance_mm":5}']),
            toolReply(["call_2", "cad__extrude", '{"distance_mm":2}']),
            textReply("Done."),
          ],
          answers: ["allow_once", "allow_once"],
          approveEveryCall: true,
        });
        const extrude = each.tools.host.tools.find((tool) => tool.tool === "extrude")!;
        each.conversation.allowAlways.set(extrude, true);
        yield* each.turn("Extrude by 5 mm, then 2 mm.");
        assert.strictEqual(each.acp.permissions.length, 2);
        assert.deepStrictEqual(
          each.tools.calls.map((call) => call.args),
          [{ distance_mm: 5 }, { distance_mm: 2 }],
        );
        // The card offers no "Always allow": choosing it could not hold.
        for (const request of each.acp.permissions) {
          assert.deepStrictEqual(
            request.options.map((option) => option.optionId),
            ["allow_once", "reject_once"],
          );
        }

        // An answer the card did not offer approves nothing.
        const unoffered = yield* setup({
          replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
          answers: ["allow_always"],
          approveEveryCall: true,
        });
        yield* unoffered.turn("Extrude by 5 mm.");
        assert.deepStrictEqual(unoffered.tools.calls, []);
        assert.strictEqual(idleOf(unoffered.acp.updates).stopReason, "end_turn");

        // Off, as by default: the earlier "Always allow" holds and nothing is asked.
        const off = yield* setup({
          replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}']), textReply("Done.")],
        });
        off.conversation.allowAlways.set(extrude, true);
        yield* off.turn("Extrude by 5 mm.");
        assert.strictEqual(off.acp.permissions.length, 0);
        assert.strictEqual(off.tools.calls.length, 1);
      }),
  );
});

describe("tool call contract (binding map 5.3): a Stop read before its interrupt", () => {
  it.effect("#23 sends no call once a Stop was read after its approval or its Always allow", () =>
    Effect.gen(function* () {
      // The Stop is read as the approval comes back, before the interrupt that applies it.
      const approved = yield* setup({
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
        answers: ["allow_once"],
        stopReadAfter: 1,
      });
      yield* approved.turn("Extrude by 5 mm.");
      assert.deepStrictEqual(approved.tools.calls, []);
      assert.deepStrictEqual(statusesByCall(approved.acp.updates), [["pending", "cancelled"]]);
      assert.strictEqual(idleOf(approved.acp.updates).stopReason, "cancelled");
      assert.deepStrictEqual(approved.conversation.history.slice(-2), [
        {
          role: "tool",
          tool_call_id: "call_1",
          content: "Not run: the turn ended before this call.",
        },
        STOPPED_TURN,
      ]);

      // An earlier "Always allow" asks nothing, and still sends nothing after the Stop.
      const always = yield* setup({
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
        stopReadAfter: 0,
      });
      always.conversation.allowAlways.set(
        always.tools.host.tools.find((tool) => tool.tool === "extrude")!,
        true,
      );
      yield* always.turn("Extrude by 5 mm.");
      assert.deepStrictEqual(always.tools.calls, []);
      assert.strictEqual(idleOf(always.acp.updates).stopReason, "cancelled");
    }),
  );

  it.effect("#23 records a call the Stop reached at its send boundary as not run", () =>
    Effect.gen(function* () {
      // The request waits at its boundary, as a frame waits for the server's stdin.
      const reached = yield* Deferred.make<void>();
      const release = yield* Deferred.make<void>();
      const stop = { read: false };
      const ran: Array<string> = [];
      const host: ToolHost = {
        tools: makeTools([]).host.tools,
        call: (tool, _args, boundary) =>
          Deferred.succeed(reached, undefined).pipe(
            Effect.andThen(Deferred.await(release)),
            Effect.andThen(
              callAtBoundary(
                tool,
                boundary,
                Effect.sync(() => {
                  ran.push(tool.tool);
                  return { content: [{ type: "text", text: "Extruded." }] };
                }),
              ),
            ),
          ),
      };
      const { acp, conversation, turn } = yield* setup({
        host,
        replies: [toolReply(["call_1", "cad__extrude", '{"distance_mm":5}'])],
        answers: ["allow_once"],
        stopRead: () => stop.read,
      });
      const running = yield* Effect.forkChild(turn("Extrude by 5 mm."));
      yield* Deferred.await(reached);
      // Read after `in_progress` went out, before the request left: no interrupt is needed.
      stop.read = true;
      yield* Deferred.succeed(release, undefined);
      yield* Fiber.join(running);
      assert.deepStrictEqual(ran, []);
      assert.deepStrictEqual(statusesByCall(acp.updates), [
        ["pending", "in_progress", "cancelled"],
      ]);
      assert.strictEqual(idleOf(acp.updates).stopReason, "cancelled");
      // Nothing reached the server, so the model is told the call did not run.
      assert.deepStrictEqual(conversation.history.slice(-2), [
        {
          role: "tool",
          tool_call_id: "call_1",
          content: "Not run: the turn ended before this call.",
        },
        STOPPED_TURN,
      ]);
    }),
  );
});

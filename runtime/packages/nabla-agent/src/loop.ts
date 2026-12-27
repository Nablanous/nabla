import * as Cause from "effect/Cause";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";

import type * as AcpError from "@nabla-engine/effect-acp/errors";
import type * as AcpSchema from "@nabla-engine/effect-acp/schema";

import {
  boundMessage,
  isTurnCancelled,
  isTurnFailure,
  NablaErrorCode,
  TurnCancelled,
  TurnFailure,
} from "./errors.ts";
import type { TurnOutcome } from "./lifecycle.ts";
import {
  type ChatMessage,
  type ChatRequest,
  type ChatToolCall,
  type ModelChannel,
  STREAM_DONE,
} from "./model/ModelChannel.ts";
import {
  NOT_RUN,
  type Terminal,
  type ToolCallEvent,
  type ToolCallState,
  toolCallTransition,
} from "./toolCall.ts";
import { checkToolArguments, requiredKeys } from "./tools/argumentCheck.ts";
import {
  chatTools,
  type SendBoundary,
  ToolCallNotSent,
  type ToolCallResult,
  type ToolDefinition,
  type ToolHost,
  type ToolPairMap,
} from "./tools/ToolHost.ts";
import { decodeOpenAiChatStream } from "./transport/openaiChat.ts";

/**
 * What a turn needs from the ACP client. `sessionUpdate` runs `accepted` in the step the host's
 * transport takes the update. A stop that arrives during a send replaces the send's result when
 * it ends, so what must be remembered of an accepted update goes in `accepted`, not after it.
 */
export interface AcpPeer {
  readonly sessionUpdate: (
    notification: AcpSchema.SessionNotification,
    accepted?: () => void,
  ) => Effect.Effect<void, AcpError.AcpError>;
  readonly requestPermission: (
    request: AcpSchema.RequestPermissionRequest,
  ) => Effect.Effect<AcpSchema.RequestPermissionResponse, AcpError.AcpError>;
}

export interface TurnContext {
  readonly sessionId: string;
  /** Whether a Stop for this turn was read: true before its interrupt lands, so nothing is sent. */
  readonly stopRead: () => boolean;
  readonly channel: ModelChannel;
  readonly tools: ToolHost;
  readonly peer: AcpPeer;
  readonly modelHint: string | undefined;
  readonly contextSize: number | undefined;
  readonly maxToolRounds: number;
  /** Sent as `max_tokens`; thinking models spend much of it before answering. */
  readonly maxOutputTokens: number;
  /** Caps the result text the model reads back; the engine still gets the whole result. */
  readonly maxToolResultChars: number;
  /** How long an accepted model call may take to send its first data. */
  readonly modelFirstDataTimeout: Duration.Input;
  /** How long a model call may send nothing between two pieces of data. */
  readonly modelStallTimeout: Duration.Input;
  /** Drop the engine's instruction block from older user messages when an input carries it. */
  readonly dedupeHostInstructions: boolean;
  /**
   * Ask for every call and offer no "Always allow": for a model whose tool calling is declared
   * but was never measured. An earlier "Always allow" then skips nothing.
   */
  readonly approveEveryCall: boolean;
  /** `false` sends `parallel_tool_calls: false` with the tools. */
  readonly parallelToolCalls: boolean;
  /** The session's `modelGeneration` when this turn started: the model the turn's calls go to. */
  readonly modelGeneration: number;
  /** Ids for messages and tool calls; unique for the session's lifetime, across restarts. */
  readonly nextId: (prefix: string) => string;
}

/**
 * Input tokens the model itself counted for a request that held the first `messages` messages of
 * the history. Its output is not part of the count: what stayed of a reply is in the history after
 * those messages, and reasoning never joins the history at all.
 */
export interface UsageAnchor {
  readonly tokens: number;
  readonly messages: number;
}

/** Mutable conversation state of one session. */
export interface Conversation {
  readonly instructions: string | undefined;
  readonly history: Array<ChatMessage>;
  /** The `(server, tool)` pairs the user answered "Always allow" for. */
  readonly allowAlways: ToolPairMap<true>;
  /**
   * The last model call's reported input tokens. Undefined before the first report, after a
   * model change, and after older messages were rewritten.
   */
  usageAnchor: UsageAnchor | undefined;
  /**
   * Counts the session's model changes. Another model counts tokens its own way, so a turn
   * that started before the newest change may no longer set `usageAnchor`.
   */
  modelGeneration: number;
}

interface TurnUsage {
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  reported: boolean;
}

export const DEFAULT_MAX_TOOL_ROUNDS = 16;
export const DEFAULT_MAX_OUTPUT_TOKENS = 8192;
export const DEFAULT_MAX_TOOL_RESULT_CHARS = 12_000;
/** Loading a large context cold has taken a local model well over 20 seconds. */
export const DEFAULT_MODEL_FIRST_DATA_TIMEOUT: Duration.Duration = Duration.seconds(300);
export const DEFAULT_MODEL_STALL_TIMEOUT: Duration.Duration = Duration.seconds(120);
const REPETITION_LIMIT = 3;
/** Labs answers an endpoint at its concurrency limit with 429 and `Retry-After: 1`. */
const BUSY_RETRY_AFTER: Duration.Duration = Duration.seconds(1);
/** Streamed text and reasoning characters per update; a 4B model sends one token per chunk. */
const STREAM_BATCH_CHARS = 64;

const PERMISSION_OPTIONS: ReadonlyArray<AcpSchema.PermissionOption> = [
  { optionId: "allow_once", name: "Allow once", kind: "allow_once" },
  { optionId: "allow_always", name: "Always allow", kind: "allow_always" },
  { optionId: "reject_once", name: "Reject", kind: "reject_once" },
];
const EACH_CALL_OPTIONS = PERMISSION_OPTIONS.filter((option) => option.kind !== "allow_always");

const promptText = (prompt: ReadonlyArray<AcpSchema.ContentBlock>): string =>
  prompt
    .flatMap((block) => {
      switch (block.type) {
        case "text":
          return [(block as Extract<AcpSchema.ContentBlock, { type: "text" }>).text];
        case "resource_link": {
          const link = block as Extract<AcpSchema.ContentBlock, { type: "resource_link" }>;
          return [`[${link.name}](${link.uri})`];
        }
        case "resource": {
          const { resource } = block as Extract<AcpSchema.ContentBlock, { type: "resource" }>;
          return "text" in resource ? [`${resource.uri}\n${resource.text}`] : [];
        }
        default:
          return [];
      }
    })
    .join("\n\n");

const ENGINE_INSTRUCTIONS_OPEN = "<nabla_engine_instructions>\n";
const ENGINE_INSTRUCTIONS_CLOSE = "\n</nabla_engine_instructions>\n\n";

/**
 * A user message without the engine's instruction block, or undefined when it has none. The block
 * is matched only as the engine writes it (`engineAcpPromptWithInstructions`): first in the
 * message, closed right before `<user_request>`. Nothing after the block is touched.
 */
const withoutEngineInstructions = (content: string): string | undefined => {
  if (!content.startsWith(ENGINE_INSTRUCTIONS_OPEN)) return undefined;
  const close = content.indexOf(`${ENGINE_INSTRUCTIONS_CLOSE}<user_request>\n`);
  return close < 0 ? undefined : content.slice(close + ENGINE_INSTRUCTIONS_CLOSE.length);
};

/**
 * The history with `input` appended. With `dedupe`, an input that carries the engine's block
 * drops it from the older user messages, so only the newest copy stays; `rewritten` says so.
 * A user can type text in that same shape, which is why `dedupe` is off unless asked for.
 */
const appendInput = (
  history: ReadonlyArray<ChatMessage>,
  input: ChatMessage & { readonly role: "user" },
  dedupe: boolean,
): { readonly history: ReadonlyArray<ChatMessage>; readonly rewritten: boolean } => {
  if (!dedupe || withoutEngineInstructions(input.content) === undefined) {
    return { history: [...history, input], rewritten: false };
  }
  let rewritten = false;
  const older = history.map((message) => {
    const stripped =
      message.role === "user" ? withoutEngineInstructions(message.content) : undefined;
    if (message.role !== "user" || stripped === undefined) return message;
    rewritten = true;
    return { ...message, content: stripped };
  });
  return { history: [...older, input], rewritten };
};

const conversationMessages = (
  instructions: string | undefined,
  history: ReadonlyArray<ChatMessage>,
): ReadonlyArray<ChatMessage> =>
  instructions === undefined || instructions.trim().length === 0
    ? [...history]
    : [{ role: "system", content: instructions }, ...history];

/** Plain text the model reads back as the tool's result. */
const toolResultText = (result: ToolCallResult): string => {
  const parts = result.content.flatMap((block) => {
    const record = block as { readonly type?: unknown; readonly text?: unknown };
    if (record.type === "text" && typeof record.text === "string") return [record.text];
    return [`[${typeof record.type === "string" ? record.type : "unknown"} content]`];
  });
  const text =
    parts.length > 0
      ? parts.join("\n")
      : result.structuredContent === undefined
        ? ""
        : JSON.stringify(result.structuredContent);
  return result.isError === true ? `Error: ${text}` : text;
};

/** Keeps `text` within `limit` characters, the truncation marker included. */
const capText = (text: string, limit: number): string => {
  if (text.length <= limit) return text;
  const marker = (omitted: number) =>
    `\n[truncated: ${omitted} of ${text.length} characters omitted]`;
  // Sized for the most digits the count can have, so the final marker is never longer.
  const keep = limit - marker(text.length).length;
  return keep < 0 ? text.slice(0, limit) : `${text.slice(0, keep)}${marker(text.length - keep)}`;
};

/** UTF-8 bytes of a value's JSON. */
const jsonBytes = (value: unknown): number =>
  new TextEncoder().encode(JSON.stringify(value)).length;

/** Without a count from the model: one token per four bytes of the whole request. */
const UNANCHORED_BYTES_PER_TOKEN = 4;
/** For messages added after the model's last count: one token per three bytes, the safer side. */
const ADDED_BYTES_PER_TOKEN = 3;

/**
 * Prompt tokens `request` will take. The model's own last count stands for the request it was
 * sent, fixed costs like the chat template included; only the messages added since are guessed,
 * the kept part of its reply among them.
 */
const estimateTokens = (
  request: ChatRequest,
  history: ReadonlyArray<ChatMessage>,
  anchor: UsageAnchor | undefined,
): number =>
  anchor === undefined || anchor.messages > history.length
    ? Math.ceil(jsonBytes(request) / UNANCHORED_BYTES_PER_TOKEN)
    : anchor.tokens + Math.ceil(jsonBytes(history.slice(anchor.messages)) / ADDED_BYTES_PER_TOKEN);

/** JSON with object keys sorted, so equal values compare equal as strings. */
export const stableJson = (value: unknown): string =>
  JSON.stringify(value, (_key, nested: unknown) =>
    nested !== null && typeof nested === "object" && !Array.isArray(nested)
      ? Object.fromEntries(
          Object.entries(nested as Record<string, unknown>).toSorted(([a], [b]) =>
            a.localeCompare(b),
          ),
        )
      : nested,
  );

/**
 * Answers the calls of the newest assistant message that have no tool message yet. Each round
 * answers all of its calls before the next model call, so only the newest one can be open, and
 * a reply's call ids are distinct (the decoder refuses a reply that repeats one).
 */
export const answerOpenCalls = (history: Array<ChatMessage>) => {
  const at = history.findLastIndex((message) => message.role === "assistant");
  const assistant = history[at];
  if (assistant?.role !== "assistant" || assistant.tool_calls === undefined) return;
  const answered = new Set(
    history
      .slice(at + 1)
      .flatMap((message) => (message.role === "tool" ? [message.tool_call_id] : [])),
  );
  for (const call of assistant.tool_calls) {
    if (!answered.has(call.id))
      history.push({ role: "tool", tool_call_id: call.id, content: NOT_RUN });
  }
};

/** Whether a turn ended because it was stopped: interrupted, or cancelled from inside. */
const isStopped = (exit: Exit.Exit<unknown, unknown>): boolean =>
  Exit.isFailure(exit) &&
  (Cause.hasInterrupts(exit.cause) ||
    isTurnCancelled(Cause.findErrorOption(exit.cause).pipe(Option.getOrUndefined)));

/**
 * The last message of a stopped turn in the history. It follows whatever the turn left: the
 * request, the text the user was shown, and each tool call with its result or with the reason
 * it did not run, so the model can tell what was done from what was not.
 */
const STOPPED_TURN_NOTE =
  "[The user stopped the request above before it was finished. Do not continue it unless the user asks for it again.]";

/**
 * The finish reasons whose reply may have its tool calls run. Labs ends a reply with a tool call
 * in `tool_calls` (or `length` when cut), never `stop`; this set is the one place to change that.
 */
const TOOL_CALL_FINISHES: ReadonlySet<string> = new Set(["tool_calls"]);
/** The finish reasons a reply may end with at all; `length` is judged on its own. */
const ACCEPTED_FINISHES: ReadonlySet<string> = new Set(["stop", "tool_calls"]);

/** What a whole reply lets the turn do: run its tool calls, end with a stop reason, or fail. */
type ReplyVerdict =
  | { readonly tag: "run_tools" }
  | { readonly tag: "end"; readonly stopReason: AcpSchema.StopReason }
  | { readonly tag: "fail"; readonly failure: TurnFailure };

const failWith = (failure: TurnFailure): ReplyVerdict => ({ tag: "fail", failure });

/** The only reader of a reply's finish reason. */
const judgeReply = (
  finish: { readonly reason: string; readonly lengthCause?: string },
  hasCalls: boolean,
  answered: boolean,
): ReplyVerdict => {
  if (hasCalls && TOOL_CALL_FINISHES.has(finish.reason)) return { tag: "run_tools" };
  if (finish.reason === "length") {
    // The window ran out, not the output limit: the conversation itself no longer fits.
    if (finish.lengthCause === "context_window") {
      return failWith(new TurnFailure({ code: NablaErrorCode.contextOverflow, retryable: false }));
    }
    // A reply cut short may have cut its tool calls too.
    if (!hasCalls && answered) return { tag: "end", stopReason: "max_tokens" };
    return failWith(new TurnFailure({ code: NablaErrorCode.outputLimit, retryable: false }));
  }
  if (hasCalls || !ACCEPTED_FINISHES.has(finish.reason)) {
    const hostMessage = TurnFailure.boundHostMessage(
      `The model's reply ended with finish_reason ${JSON.stringify(finish.reason)}, which the agent does not accept here, so no tool call in it ran.`,
    );
    return failWith(
      new TurnFailure({
        code: NablaErrorCode.unexpectedFinish,
        retryable: false,
        ...(hostMessage === undefined ? {} : { hostMessage }),
      }),
    );
  }
  // A finish reason alone (or with reasoning only) is not an answer.
  if (!answered) {
    return failWith(new TurnFailure({ code: NablaErrorCode.emptyResponse, retryable: true }));
  }
  return { tag: "end", stopReason: "end_turn" };
};

type CallResolution =
  | {
      readonly valid: true;
      readonly tool: ToolDefinition;
      readonly args: Readonly<Record<string, unknown>>;
    }
  | { readonly valid: false; readonly issues: ReadonlyArray<string> };

const resolveToolCall = (tools: ToolHost, call: ChatToolCall): CallResolution => {
  const tool = tools.tools.find((candidate) => candidate.modelName === call.function.name);
  if (tool === undefined) {
    return { valid: false, issues: [`no tool is named "${call.function.name}"`] };
  }
  const text = call.function.arguments.trim();
  // A call to a tool that requires nothing may arrive with empty arguments; any other may not.
  if (text.length === 0) {
    const required = requiredKeys(tool.inputSchema);
    if (required.length > 0) {
      return {
        valid: false,
        issues: [`arguments are empty, but the tool requires ${required.join(", ")}`],
      };
    }
  }
  let args: unknown;
  try {
    args = text.length === 0 ? {} : JSON.parse(text);
  } catch {
    return { valid: false, issues: ["arguments are not valid JSON"] };
  }
  if (typeof args !== "object" || args === null || Array.isArray(args)) {
    return { valid: false, issues: ["arguments must be a JSON object"] };
  }
  const issues = checkToolArguments(tool.inputSchema, args);
  return issues.length > 0
    ? { valid: false, issues }
    : { valid: true, tool, args: args as Record<string, unknown> };
};

const invalidCallMessage = (issues: ReadonlyArray<string>) =>
  `Error: the tool was not run because its arguments are invalid: ${issues.join("; ")}. ` +
  "Fix the arguments and call the tool again.";

const isToolCallNotSent = Schema.is(ToolCallNotSent);

const toJson = (value: unknown): Schema.Json => JSON.parse(JSON.stringify(value ?? null));

/**
 * Ends `data` when a pull waits too long: `first` for the first data of the call, `between` for
 * each piece after it. The clock starts at the first pull, which is after the call was accepted.
 */
const withDataDeadlines = <E>(
  data: Stream.Stream<string, E>,
  deadlines: { readonly first: Duration.Input; readonly between: Duration.Input },
): Stream.Stream<string, E | TurnFailure> =>
  Stream.transformPull(data, (pull) =>
    Effect.sync(() => {
      let received = false;
      /** The last data was `[DONE]`: only the end of the data may follow. */
      let marked = false;
      const stalled = () => {
        if (!marked) {
          return new TurnFailure({ code: NablaErrorCode.modelStreamStalled, retryable: true });
        }
        // The same server keeps the same body open, so trying again would wait the same way.
        const waited = Duration.format(Duration.fromInputUnsafe(deadlines.between));
        return new TurnFailure({
          code: NablaErrorCode.modelStreamStalled,
          retryable: false,
          hostMessage: `The model server sent [DONE] but did not close the response within ${waited}.`,
        });
      };
      return Effect.suspend(() =>
        pull.pipe(
          Effect.timeoutOrElse({
            duration: received ? deadlines.between : deadlines.first,
            orElse: () => Effect.fail(stalled()),
          }),
          Effect.tap((chunk) =>
            Effect.sync(() => {
              received = true;
              marked = chunk.at(-1) === STREAM_DONE;
            }),
          ),
        ),
      );
    }),
  );

export const runTurn = Effect.fn("NablaAgent.runTurn")(
  function* (
    context: TurnContext,
    conversation: Conversation,
    prompt: ReadonlyArray<AcpSchema.ContentBlock>,
    usage: TurnUsage,
  ): Effect.fn.Return<AcpSchema.StopReason, TurnFailure | TurnCancelled | AcpError.AcpError> {
    const { sessionId, peer } = context;
    const update = (update: AcpSchema.SessionUpdate, accepted?: () => void) =>
      peer.sessionUpdate({ sessionId, update }, accepted);
    const tools = chatTools(context.tools.tools);
    const requestFor = (history: ReadonlyArray<ChatMessage>) => ({
      messages: conversationMessages(conversation.instructions, history),
      max_tokens: context.maxOutputTokens,
      ...(tools.length === 0 ? {} : { tools, tool_choice: "auto" as const }),
      ...(tools.length === 0 || context.parallelToolCalls
        ? {}
        : { parallel_tool_calls: false as const }),
    });
    // Some servers cut an oversized prompt without saying so; refuse it instead.
    const refuseOverflow = (
      history: ReadonlyArray<ChatMessage>,
      anchor: UsageAnchor | undefined,
    ): Effect.Effect<void, TurnFailure> =>
      context.contextSize !== undefined &&
      estimateTokens(requestFor(history), history, anchor) > context.contextSize
        ? Effect.fail(new TurnFailure({ code: NablaErrorCode.contextOverflow, retryable: false }))
        : Effect.void;

    // Per-chunk work shares the turn's span.
    const callModel = Effect.fnUntraced(function* () {
      const messageId = context.nextId("msg");
      const thoughtId = context.nextId("thought");
      /** Answer text the model sent, and the part of it the host has accepted. */
      let text = "";
      let shown = "";
      const toolCalls: Array<ChatToolCall> = [];
      let finish: { readonly reason: string; readonly lengthCause?: string } | undefined;
      let lastUsage: { readonly prompt: number; readonly completion: number } | undefined;
      yield* refuseOverflow(conversation.history, conversation.usageAnchor);
      const request = requestFor(conversation.history);
      /** The messages of the history this request holds: what the model's input count covers. */
      const requested = conversation.history.length;
      // The channel's own deadline covers the wait for the call to be accepted; these two cover
      // the data after it. Closing the stream, as a deadline does, sends the host its cancel.
      const start = context.channel.start({ sessionId, modelHint: context.modelHint, request });
      const payloads = Stream.unwrap(
        start.pipe(
          // A busy endpoint refuses before any data, so the one more try repeats nothing. A Stop
          // read during the wait ends the turn there, even before its interrupt lands.
          Effect.catchIf(
            (failure) => isTurnFailure(failure) && failure.status === 429,
            () =>
              Effect.sleep(BUSY_RETRY_AFTER).pipe(
                Effect.andThen(
                  Effect.suspend(() =>
                    context.stopRead() ? Effect.fail(new TurnCancelled()) : start,
                  ),
                ),
              ),
          ),
          Effect.map((data) =>
            withDataDeadlines(data, {
              first: context.modelFirstDataTimeout,
              between: context.modelStallTimeout,
            }),
          ),
        ),
      );
      // Pieces of one kind go out together: at STREAM_BATCH_CHARS, when the kind changes, or
      // when the stream ends however it ends. Size, not time, decides, so tests stay exact.
      let batch: { readonly kind: "text" | "reasoning"; text: string } | undefined;
      // A batch is emptied in the step the host accepts it: a send cut off before that leaves it
      // for the finalizer below to send again, so the history never holds text the user missed,
      // and one the host took is never sent twice.
      const flush = Effect.suspend(() => {
        const sending = batch;
        if (sending === undefined) return Effect.void;
        return update(
          sending.kind === "text"
            ? {
                sessionUpdate: "agent_message_chunk",
                messageId,
                content: { type: "text", text: sending.text },
              }
            : {
                sessionUpdate: "agent_thought_chunk",
                messageId: thoughtId,
                content: { type: "text", text: sending.text },
              },
          () => {
            if (batch === sending) batch = undefined;
            if (sending.kind === "text") shown += sending.text;
          },
        );
      });
      const emit = (kind: "text" | "reasoning", piece: string) =>
        (batch !== undefined && batch.kind !== kind ? flush : Effect.void).pipe(
          Effect.andThen(
            Effect.suspend(() => {
              if (batch === undefined) batch = { kind, text: piece };
              else batch.text += piece;
              return batch.text.length >= STREAM_BATCH_CHARS ? flush : Effect.void;
            }),
          ),
        );
      const verdict = yield* decodeOpenAiChatStream(payloads).pipe(
        Stream.runForEach((event) => {
          switch (event.type) {
            case "text_delta":
              text += event.text;
              return emit("text", event.text);
            case "reasoning_delta":
              return emit("reasoning", event.text);
            case "tool_call":
              toolCalls.push({
                id: event.id,
                type: "function",
                function: { name: event.name, arguments: event.argumentsText },
              });
              return Effect.void;
            case "usage":
              usage.inputTokens += event.promptTokens;
              usage.outputTokens += event.completionTokens;
              usage.totalTokens += event.totalTokens;
              usage.reported = true;
              lastUsage = { prompt: event.promptTokens, completion: event.completionTokens };
              return Effect.void;
            case "finish":
              finish = event;
              return Effect.void;
          }
        }),
        // The last batch goes out as a normal, cancellable update, or from the finalizer when
        // the call fails or is cancelled.
        Effect.andThen(flush),
        // The decoder fails a stream without a finish reason, so a whole one has it.
        Effect.map(() => judgeReply(finish!, toolCalls.length > 0, text.length > 0)),
        Effect.onError(() => flush.pipe(Effect.ignore)),
        // The history keeps exactly the answer text the host accepted, however the call ended,
        // and the reply's tool calls only when they may run: a cut call must not reach a request.
        Effect.onExit((exit) =>
          Effect.sync(() => {
            const calls = Exit.isSuccess(exit) && exit.value.tag === "run_tools" ? toolCalls : [];
            if (shown.length > 0 || calls.length > 0) {
              conversation.history.push({
                role: "assistant",
                content: shown.length === 0 ? null : shown,
                ...(calls.length === 0 ? {} : { tool_calls: calls }),
              });
            }
            // The input count covers the request only. The output count would also charge the
            // reasoning, which the next request does not carry: one long thought near the window's
            // end would then refuse every later input, and a refused input brings no new count.
            if (
              lastUsage !== undefined &&
              lastUsage.prompt > 0 &&
              context.modelGeneration === conversation.modelGeneration
            ) {
              conversation.usageAnchor = { tokens: lastUsage.prompt, messages: requested };
            }
          }),
        ),
      );
      if (context.contextSize !== undefined && lastUsage !== undefined) {
        yield* update({
          sessionUpdate: "usage_update",
          used: lastUsage.prompt + lastUsage.completion,
          size: context.contextSize,
        });
      }
      return { toolCalls, verdict };
    });

    /**
     * Asks for and runs one call by `toolCall.ts`'s table. An update's acceptance is applied to
     * the call's state in the step the host takes it, and whatever ends the call applies `cut`,
     * which records and sends only what the state still owes.
     */
    const runToolCall = Effect.fnUntraced(function* (
      callId: string,
      tool: ToolDefinition,
      args: Readonly<Record<string, unknown>>,
    ) {
      const toolCallId = context.nextId("tool");
      const title = `${tool.server}.${tool.tool}`;
      const toolCall = {
        toolCallId,
        title,
        kind: "other",
        status: "pending",
        rawInput: toJson({ server: tool.server, tool: tool.tool, arguments: args }),
        // The engine's ACP adapter recognizes an MCP call by this marker plus `rawInput.server/tool`.
        _meta: { is_mcp_tool_call: true },
      } satisfies AcpSchema.ToolCallUpdate;
      let state: ToolCallState = { tag: "unannounced" };
      /** Applies `event`, writing the tool message it records; returns the status to send. */
      const apply = (event: ToolCallEvent): Terminal | undefined => {
        const step = toolCallTransition(state, event);
        state = step.state;
        if (step.record !== undefined) {
          conversation.history.push({ role: "tool", tool_call_id: callId, content: step.record });
        }
        return step.send;
      };
      const sendThen = (sending: AcpSchema.SessionUpdate, accepted: ToolCallEvent) =>
        update(sending, () => void apply(accepted));
      const sendTerminal = (terminal: Terminal | undefined) =>
        terminal === undefined
          ? Effect.void
          : sendThen(
              {
                sessionUpdate: "tool_call_update",
                toolCallId,
                status: terminal.status,
                ...(terminal.rawOutput === undefined
                  ? {}
                  : { rawOutput: toJson(terminal.rawOutput) }),
              },
              { tag: "terminal_accepted" },
            );
      /** Applies an event that ends the call and sends the terminal status it asks for. */
      const close = (event: ToolCallEvent) => Effect.suspend(() => sendTerminal(apply(event)));

      return yield* Effect.gen(function* () {
        yield* sendThen(
          { sessionUpdate: "tool_call_update", ...toolCall },
          { tag: "pending_accepted" },
        );

        if (!context.approveEveryCall && conversation.allowAlways.has(tool)) {
          apply({ tag: "approval_skipped" });
        } else {
          apply({ tag: "approval_requested" });
          const options = context.approveEveryCall ? EACH_CALL_OPTIONS : PERMISSION_OPTIONS;
          const response = yield* peer
            .requestPermission({
              sessionId,
              title: `Run ${title}`,
              subject: { type: "tool_call", toolCall },
              options,
            })
            // A request the host answered with an error still closes the card it opened.
            .pipe(Effect.tapError(() => close({ tag: "approval_failed" }).pipe(Effect.ignore)));
          const outcome = response.outcome as {
            readonly outcome: string;
            readonly optionId?: string;
          };
          if (outcome.outcome !== "selected") {
            yield* close({ tag: "dismissed" });
            return yield* new TurnCancelled();
          }
          // An option the card did not offer is no approval.
          const chosen = options.find((option) => option.optionId === outcome.optionId)?.kind;
          if (chosen !== "allow_once" && chosen !== "allow_always") {
            yield* close({ tag: "rejected" });
            return { rejected: true, failure: undefined };
          }
          if (chosen === "allow_always") conversation.allowAlways.set(tool, true);
          apply({ tag: "approved" });
        }

        // A Stop read after the approval (or the Always allow) ends the turn before anything goes
        // out; one read later is caught at the send boundary below.
        if (context.stopRead()) return yield* new TurnCancelled();
        yield* sendThen(
          { sessionUpdate: "tool_call_update", toolCallId, status: "in_progress" },
          { tag: "in_progress_accepted" },
        );
        // The one place the call counts as sent. The host runs it where its request leaves (for a
        // stdio server, as the frame is handed to its stdin), so a Stop or a cut that came first
        // sends nothing; only after it does a cut leave the result unknown.
        const boundary: SendBoundary = {
          cross: Effect.sync(() => {
            if (state.tag !== "running" || context.stopRead()) return false;
            apply({ tag: "request_sent" });
            return true;
          }),
        };
        // The server may have changed something, so its answer is recorded the moment it returns,
        // with no point in between where a cancel could leave the call looking "not run".
        let terminal: Terminal | undefined;
        const exit = yield* Effect.uninterruptibleMask((restore) =>
          restore(context.tools.call(tool, args, boundary)).pipe(
            Effect.exit,
            Effect.tap((exit) =>
              Effect.sync(() => {
                if (Exit.isSuccess(exit)) {
                  const result = exit.value;
                  terminal = apply({
                    tag: "server_returned",
                    content: capText(toolResultText(result), context.maxToolResultChars),
                    isError: result.isError === true,
                    rawOutput: { result },
                  });
                  return;
                }
                const failure = Cause.findErrorOption(exit.cause).pipe(Option.getOrUndefined);
                // An interrupted call, and one its boundary kept back, are answered by `cut`.
                if (failure === undefined || isToolCallNotSent(failure)) return;
                terminal = apply({
                  tag: "server_failed",
                  message: boundMessage(failure.message),
                });
              }),
            ),
          ),
        );
        yield* sendTerminal(terminal);
        if (Exit.isSuccess(exit)) {
          return {
            rejected: false,
            failure: exit.value.isError === true ? toolResultText(exit.value) : undefined,
          };
        }
        // Kept back because the turn was stopped: it ends as stopped, with the call not run.
        if (Cause.findErrorOption(exit.cause).pipe(Option.exists(isToolCallNotSent))) {
          return yield* new TurnCancelled();
        }
        return yield* Effect.failCause(exit.cause).pipe(
          Effect.mapError(
            (failure) =>
              new TurnFailure({
                code: NablaErrorCode.mcpServerFailed,
                retryable: true,
                tool: title,
                cause: failure,
              }),
          ),
        );
      }).pipe(Effect.onExit(() => close({ tag: "cut" }).pipe(Effect.ignore)));
    });

    /** Runs the model's calls one by one, in the order it sent them. */
    const runToolCalls = Effect.fnUntraced(function* (
      calls: ReadonlyArray<ChatToolCall>,
      invalidByTool: Map<string, number>,
    ) {
      for (const call of calls) {
        const resolution = resolveToolCall(context.tools, call);
        if (!resolution.valid) {
          const attempts = (invalidByTool.get(call.function.name) ?? 0) + 1;
          invalidByTool.set(call.function.name, attempts);
          if (attempts >= 2) {
            return yield* new TurnFailure({
              code: NablaErrorCode.toolArgsInvalid,
              retryable: false,
              tool: call.function.name,
            });
          }
          conversation.history.push({
            role: "tool",
            tool_call_id: call.id,
            content: invalidCallMessage(resolution.issues),
          });
          // The model did something else in between, so the run of identical failures ends.
          repetition.last = undefined;
          repetition.count = 0;
          continue;
        }
        invalidByTool.delete(call.function.name);
        const outcome = yield* runToolCall(call.id, resolution.tool, resolution.args);
        if (outcome.rejected) return "rejected" as const;
        // Small models can loop on one failing call and then invent a value; stop them instead.
        const failed =
          outcome.failure === undefined
            ? undefined
            : {
                tool: resolution.tool,
                args: stableJson(resolution.args),
                failure: outcome.failure,
              };
        const repeated =
          failed !== undefined &&
          repetition.last !== undefined &&
          failed.tool === repetition.last.tool &&
          failed.args === repetition.last.args &&
          failed.failure === repetition.last.failure;
        repetition.count = repeated ? repetition.count + 1 : 1;
        repetition.last = failed;
        if (failed !== undefined && repetition.count >= REPETITION_LIMIT) {
          return yield* new TurnFailure({
            code: NablaErrorCode.toolRepetition,
            retryable: false,
            tool: call.function.name,
          });
        }
      }
      return "continue" as const;
    });

    // Checked before the input joins the history: a refused input leaves no trace, so a shorter
    // one after it runs normally.
    const next = appendInput(
      conversation.history,
      { role: "user", content: promptText(prompt) },
      context.dedupeHostInstructions,
    );
    // Rewritten older messages are no longer what the model counted.
    const anchor = next.rewritten ? undefined : conversation.usageAnchor;
    yield* refuseOverflow(next.history, anchor);
    conversation.usageAnchor = anchor;
    conversation.history.splice(0, conversation.history.length, ...next.history);
    const invalidByTool = new Map<string, number>();
    /** The last failed call, compared field by field: its tool, its arguments, its error. */
    const repetition: {
      last:
        | { readonly tool: ToolDefinition; readonly args: string; readonly failure: string }
        | undefined;
      count: number;
    } = { last: undefined, count: 0 };
    let toolRounds = 0;
    while (true) {
      const { toolCalls, verdict } = yield* callModel();
      if (verdict.tag === "fail") return yield* verdict.failure;
      if (verdict.tag === "end") return verdict.stopReason;
      if (toolRounds >= context.maxToolRounds) {
        return yield* new TurnFailure({ code: NablaErrorCode.toolRoundLimit, retryable: false });
      }
      toolRounds += 1;
      // A rejected call hands control back to the user instead of letting the model retry.
      if ((yield* runToolCalls(toolCalls, invalidByTool)) === "rejected") return "end_turn";
    }
  },
  (turn, _context, conversation) =>
    Effect.suspend(() => {
      const before = conversation.history.length;
      return Effect.onExit(turn, (exit) =>
        Effect.sync(() => {
          // Every call the assistant message names needs a tool message, or the next request is
          // invalid. A call that began answers itself; this answers the ones the turn never reached.
          answerOpenCalls(conversation.history);
          // A stopped request with nothing after it reads as one still to be done, and the next
          // turn's model goes on with it. A turn stopped before its input joined adds nothing.
          if (isStopped(exit) && conversation.history.length > before) {
            conversation.history.push({ role: "user", content: STOPPED_TURN_NOTE });
          }
        }),
      );
    }),
);

const turnErrorPayload = (cause: Cause.Cause<unknown>): NonNullable<TurnOutcome["error"]> => {
  const failure = Cause.findErrorOption(cause).pipe(Option.getOrUndefined);
  if (isTurnFailure(failure)) {
    return {
      code: -32000,
      message: failure.message,
      data: {
        code: failure.code,
        retryable: failure.retryable,
        ...(failure.status === undefined ? {} : { status: failure.status }),
        ...(failure.tool === undefined ? {} : { tool: failure.tool }),
      },
    };
  }
  return { code: -32603, message: "The agent hit an internal error." };
};

const turnOutcome = (
  exit: Exit.Exit<AcpSchema.StopReason, TurnFailure | TurnCancelled | AcpError.AcpError>,
  usage: TurnUsage,
): TurnOutcome => {
  const stopReason: AcpSchema.StopReason = Exit.isSuccess(exit)
    ? exit.value
    : isStopped(exit)
      ? "cancelled"
      : "error";
  return {
    stopReason,
    ...(usage.reported
      ? {
          usage: {
            inputTokens: usage.inputTokens,
            outputTokens: usage.outputTokens,
            totalTokens: usage.totalTokens,
          },
        }
      : {}),
    ...(stopReason === "error" && Exit.isFailure(exit)
      ? { error: turnErrorPayload(exit.cause) }
      : {}),
  };
};

/** The idle update that ends a turn. ACP's has no error field yet; the engine reads this one. */
export const idleUpdate = (outcome: TurnOutcome): AcpSchema.SessionUpdate =>
  ({ sessionUpdate: "state_update", state: "idle", ...outcome }) as AcpSchema.SessionUpdate;

export const RUNNING_UPDATE: AcpSchema.SessionUpdate = {
  sessionUpdate: "state_update",
  state: "running",
};

/**
 * Runs one prompt's turn: the `running` update, the body, then `finish` with how the body ended.
 * Only the body can be interrupted, so a caller that forks this uninterruptibly gets `finish`
 * even for a cancel that lands before the fiber first runs. It never fails.
 */
export const runTurnBody = (
  context: TurnContext,
  conversation: Conversation,
  prompt: ReadonlyArray<AcpSchema.ContentBlock>,
  finish: (outcome: TurnOutcome) => Effect.Effect<void>,
): Effect.Effect<void> => {
  const usage: TurnUsage = { inputTokens: 0, outputTokens: 0, totalTokens: 0, reported: false };
  return context.peer.sessionUpdate({ sessionId: context.sessionId, update: RUNNING_UPDATE }).pipe(
    Effect.andThen(Effect.interruptible(runTurn(context, conversation, prompt, usage))),
    Effect.onExit((exit) => finish(turnOutcome(exit, usage))),
    Effect.exit,
    Effect.asVoid,
  );
};

import * as Cause from "effect/Cause";
import * as SecureRandom from "effect/crypto/SecureRandom";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as Logger from "effect/Logger";
import * as Option from "effect/Option";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as Scope from "effect/Scope";
import * as Stdio from "effect/Stdio";
import * as Stream from "effect/Stream";

import * as AcpAgent from "@nabla-engine/effect-acp/agent";
import * as AcpError from "@nabla-engine/effect-acp/errors";
import * as AcpProtocol from "@nabla-engine/effect-acp/protocol";
import * as AcpSchema from "@nabla-engine/effect-acp/schema";

import {
  type Arrival,
  makeLifecycle,
  type Refusal,
  type SessionCommand,
  type SessionEvent,
  type SessionState,
} from "./lifecycle.ts";
import {
  type AcpPeer,
  answerOpenCalls,
  type Conversation,
  DEFAULT_MAX_OUTPUT_TOKENS,
  DEFAULT_MAX_TOOL_RESULT_CHARS,
  DEFAULT_MODEL_FIRST_DATA_TIMEOUT,
  DEFAULT_MODEL_STALL_TIMEOUT,
  idleUpdate,
  RUNNING_UPDATE,
  runTurnBody,
  stableJson,
  type TurnContext,
} from "./loop.ts";
import { hostOffersModelChannel, makeHostModelChannel } from "./model/hostChannel.ts";
import { boundMessage, NablaErrorCode } from "./errors.ts";
import {
  type ChatMessage,
  type ModelChannel,
  refusingModelChannel,
  unavailableModelChannel,
} from "./model/ModelChannel.ts";
import {
  makeSessionStore,
  type SavedSession,
  SessionMeta,
  type SessionStore,
} from "./sessionStore.ts";
import { AGENT_VERSION, type ConnectedTools, type StdioServerConfig } from "./tools/mcpToolHost.ts";
import {
  hasControlCharacter,
  makeToolPairMap,
  type NameCollision,
  printableName,
  type ToolHost,
  type ToolPolicy,
  type ToolRef,
} from "./tools/ToolHost.ts";

export interface AgentConfig {
  /** Set only by both dev flags; otherwise the host must offer the model channel. */
  readonly devModel: { readonly url: string; readonly model: string } | undefined;
  readonly devInstructions: string | undefined;
  readonly devMcpServers: ReadonlyArray<StdioServerConfig>;
  readonly devContextSize: number | undefined;
  readonly devMaxOutputTokens: number | undefined;
  readonly devMaxToolResultChars: number | undefined;
  readonly maxToolRounds: number;
  readonly exposeEngineTools: boolean;
  readonly stateDir: string | undefined;
  /** How long the host may take to answer a model call's `start`. Default 30 seconds. */
  readonly modelStartTimeout: Duration.Input | undefined;
  /** How long an accepted model call may take to send its first data. Default 300 seconds. */
  readonly modelFirstDataTimeout: Duration.Input | undefined;
  /** How long a model call may send nothing between two pieces of data. Default 120 seconds. */
  readonly modelStallTimeout: Duration.Input | undefined;
  /** Drop the engine's instruction block from older user messages. Off unless asked for. */
  readonly dedupeHostInstructions: boolean;
  /** How long a turn waits for its save before its idle update goes out anyway. Default 10 seconds. */
  readonly saveTimeout: Duration.Input | undefined;
  /** How long a session may take to open: its saved file read, its MCP servers connected. Default 60 seconds. */
  readonly openTimeout: Duration.Input | undefined;
}

export interface ServeOptions {
  readonly devChannel: ModelChannel | undefined;
  readonly connectTools: (
    servers: ReadonlyArray<StdioServerConfig>,
    options: { readonly cwd: string; readonly policy: ToolPolicy },
  ) => Effect.Effect<ConnectedTools, never, Scope.Scope>;
}

export const DEFAULT_SAVE_TIMEOUT: Duration.Duration = Duration.seconds(10);
export const DEFAULT_OPEN_TIMEOUT: Duration.Duration = Duration.seconds(60);
/** What the end of stdin waits beyond the save deadline for the turns it closes. */
const SHUTDOWN_GRACE: Duration.Duration = Duration.seconds(1);

/** The engine's own MCP server; its dozens of tools stay hidden from small models by default. */
const ENGINE_MCP_SERVER = "nabla-engine";

const decodeSessionMeta = Schema.decodeUnknownEffect(SessionMeta);

const SESSION_ID = /^[A-Za-z0-9-]{1,128}$/;

interface Notice {
  readonly title: string;
  readonly description: string;
}

/** A failed save is reported, never passed over: a resume would continue from an older history. */
const SAVE_FAILED: Notice = {
  title: "The session could not be saved",
  description: "Its saved history is older than this chat, so a resume would continue from there.",
};

/** A file from an older agent: its history is kept, its tool policy cannot be trusted. */
const LEGACY_SETTINGS: Notice = {
  title: "The session's saved settings were not read",
  description:
    "They were saved by an older agent version. Tools stay hidden until the host sends the session's settings again.",
};
/** Hides every tool: what a session resumed from an older file runs with until the host says. */
const NO_TOOLS: SessionMeta = { toolPolicy: { allow: [] } };

/** What a session's MCP connections and model settings were opened with. */
interface SessionSetup {
  readonly cwd: string;
  readonly mcpServers: ReadonlyArray<AcpSchema.McpServer>;
  readonly meta: SessionMeta;
}

/** A connected session: its MCP servers, its settings, its conversation. */
interface Session {
  readonly id: string;
  readonly cwd: string;
  readonly meta: SessionMeta;
  /** `stableJson` of the session's `SessionSetup`; a resume with another one reconnects. */
  readonly setup: string;
  readonly models: ReadonlyArray<string>;
  model: string | undefined;
  /**
   * A saved selection the session could not check, having no list of models: an older file
   * resumed without settings. It is kept, and saved, until a resume brings a list.
   */
  readonly unverifiedModel: string | undefined;
  readonly conversation: Conversation;
  readonly tools: ToolHost;
  /** A child of the server's scope: owns the MCP connections and the session's turns. */
  readonly scope: Scope.Closeable;
  /** Sent at the start of the next turn. */
  readonly notices: Array<Notice>;
}

const setupKey = (setup: SessionSetup): string =>
  stableJson({ cwd: setup.cwd, mcpServers: setup.mcpServers, meta: setup.meta });

const nablaMeta = (meta: AcpSchema.NewSessionRequest["_meta"]) =>
  decodeSessionMeta(meta?.["nabla"] ?? {}).pipe(
    Effect.mapError(() => AcpError.AcpRequestError.invalidParams("_meta.nabla is malformed.")),
  );

/** The servers a session connects, and a notice for each one it leaves out before connecting. */
const sessionServers = (
  servers: ReadonlyArray<AcpSchema.McpServer>,
  config: AgentConfig,
): {
  readonly stdio: ReadonlyArray<StdioServerConfig>;
  readonly notices: ReadonlyArray<Notice>;
} => {
  const stdio: Array<StdioServerConfig> = [];
  const notices: Array<Notice> = [];
  for (const server of servers) {
    if (server.type !== "stdio") {
      notices.push({
        title: `MCP server "${printableName(server.name as string)}" is not supported`,
        description: "This agent connects to stdio MCP servers only.",
      });
      continue;
    }
    const known = server as Extract<AcpSchema.McpServer, { readonly type: "stdio" }>;
    stdio.push({
      name: known.name,
      command: known.command,
      args: known.args ?? [],
      env: Object.fromEntries((known.env ?? []).map((variable) => [variable.name, variable.value])),
    });
  }
  // Rules apply to the merged list: a dev config must not reintroduce what the host list may not.
  const merged = [...stdio, ...config.devMcpServers].filter(
    (server) => server.name !== ENGINE_MCP_SERVER || config.exposeEngineTools,
  );
  const counts = new Map<string, number>();
  for (const server of merged) counts.set(server.name, (counts.get(server.name) ?? 0) + 1);
  const accepted: Array<StdioServerConfig> = [];
  const refused = new Set<string>();
  const refuse = (name: string, description: string) => {
    if (refused.has(name)) return;
    refused.add(name);
    notices.push({ title: `MCP server "${printableName(name)}" was not started`, description });
  };
  for (const server of merged) {
    if (hasControlCharacter(server.name)) {
      refuse(server.name, "Its name holds a control character.");
    } else if (counts.get(server.name)! > 1) {
      // Calls are routed by server name, so either copy could run a call approved for the other.
      refuse(server.name, "More than one MCP server has this name, so none of them was started.");
    } else {
      accepted.push(server);
    }
  }
  return { stdio: accepted, notices };
};

/** Tools the catalog hid because two of them would reach the model under one name. */
const collisionNotices = (collisions: ReadonlyArray<NameCollision>): ReadonlyArray<Notice> =>
  collisions.map(({ modelName, tools }) => ({
    title: `Tools named "${modelName}" are hidden`,
    description: `${tools
      .map(({ server, tool }) => `"${tool}" of MCP server "${server}"`)
      .join(", ")} would share this name, so none of them is offered to the model.`,
  }));

/** Tools the catalog hid because their names hold a control character, one notice per server. */
const hiddenNotices = (hidden: ReadonlyArray<ToolRef>): ReadonlyArray<Notice> =>
  [...new Set(hidden.map(({ server }) => server))].map((server) => {
    const count = hidden.filter((tool) => tool.server === server).length;
    return {
      title: `${count} ${count === 1 ? "tool" : "tools"} of MCP server "${server}" ${count === 1 ? "is" : "are"} hidden`,
      description:
        "A tool name with a control character is never offered to the model, and never runs.",
    };
  });

/**
 * The order the agent read its input in. ACP handles a cancel on its input reader and a prompt
 * in a handler that starts later, so the two can be handled out of order; the transport's log
 * sees every chunk's frames in order before any of them is handled, and numbers them here.
 */
export interface Arrivals {
  readonly observe: NonNullable<AcpAgent.AcpAgentOptions["logger"]>;
  /** A prompt's place in the input, and whether a cancel was read after it. Forgets the prompt. */
  readonly takePrompt: (requestId: string) => {
    readonly arrival: Arrival;
    readonly cancelled: boolean;
  };
  /** `listener` hears every `session/cancel` in input order, with that frame's place. */
  readonly onCancel: (listener: (sessionId: string, arrival: Arrival) => void) => void;
  /**
   * `listener` hears the end of the input, after every frame was read and before ACP fails the
   * requests still waiting for an answer.
   */
  readonly onInputEnd: (listener: () => void) => void;
}

/** ACP's own check of a cancel: one it refuses never reaches the cancel handler. */
const isCancel = Schema.is(AcpSchema.CancelNotification);

/** `ended` is for the transport alone: it marks the end of the input. */
const makeArrivals = (): { readonly arrivals: Arrivals; readonly ended: () => void } => {
  let read = 0;
  // Prompts read whose handlers have not taken them yet, by request id.
  const prompts = new Map<
    string,
    { readonly sessionId: string; readonly arrival: Arrival; cancelled: boolean }
  >();
  /** Prompts a handler took and the agent has not answered yet, by request id. */
  const handling = new Set<string>();
  let listener: ((sessionId: string, arrival: Arrival) => void) | undefined;
  let inputEnd: (() => void) | undefined;

  const incoming = (message: Record<string, unknown>) => {
    const arrival = ++read;
    if (message["_tag"] !== "Request") return;
    const params = message["payload"] as { readonly sessionId?: unknown } | null;
    const id = message["id"];
    if (typeof params?.sessionId !== "string") return;
    if (message["tag"] === "session/cancel" && id === "") {
      // A cancel takes effect here, ahead of its handler, so it has to pass here what the
      // handler's decoder would refuse.
      if (!isCancel(params)) return;
      // A prompt read after this frame is not in the map yet, so the cancel cannot reach it.
      for (const prompt of prompts.values()) {
        if (prompt.sessionId === params.sessionId) prompt.cancelled = true;
      }
      listener?.(params.sessionId, arrival);
      return;
    }
    if (message["tag"] !== "session/prompt" || id === "") return;
    if (typeof id !== "string" && typeof id !== "number") return;
    const requestId = AcpProtocol.acpRequestIdentity(id);
    // A request id keeps its first place until it is answered: a later frame that reuses it
    // must not move a cancel off the prompt it was read after.
    if (prompts.has(requestId) || handling.has(requestId)) return;
    prompts.set(requestId, { sessionId: params.sessionId, arrival, cancelled: false });
  };

  const arrivals: Arrivals = {
    observe: (event) =>
      Effect.sync(() => {
        if (event.stage !== "decoded") return;
        if (event.direction === "incoming") {
          if (!Array.isArray(event.payload)) return;
          for (const message of event.payload as ReadonlyArray<Record<string, unknown>>) {
            incoming(message);
          }
          return;
        }
        // An answered request is over, also one whose payload never reached its handler.
        const answer = event.payload as { readonly _tag?: unknown; readonly requestId?: unknown };
        if (answer._tag !== "Exit") return;
        if (typeof answer.requestId !== "string" && typeof answer.requestId !== "number") return;
        const requestId = AcpProtocol.acpRequestIdentity(answer.requestId);
        if (!handling.delete(requestId)) prompts.delete(requestId);
      }),
    takePrompt: (requestId) => {
      const prompt = prompts.get(requestId);
      prompts.delete(requestId);
      handling.add(requestId);
      // Unseen by the log, or a frame that reused an id still in use: read just now.
      return prompt ?? { arrival: ++read, cancelled: false };
    },
    onCancel: (heard) => {
      listener = heard;
    },
    onInputEnd: (heard) => {
      inputEnd = heard;
    },
  };
  return { arrivals, ended: () => inputEnd?.() };
};

/** The ACP agent on `stdio`, reading its input through the `Arrivals` that `serve` uses. */
export const makeAgentTransport = (stdio: Stdio.Stdio) => {
  const { arrivals, ended } = makeArrivals();
  // On the reader's own fiber, as the input ends: ahead of ACP's termination of the connection.
  const watched = Stdio.make({
    args: stdio.args,
    stdinIsTerminal: stdio.stdinIsTerminal,
    stdoutIsTerminal: stdio.stdoutIsTerminal,
    stderrIsTerminal: stdio.stderrIsTerminal,
    stdout: (sinkOptions) => stdio.stdout(sinkOptions),
    stderr: (sinkOptions) => stdio.stderr(sinkOptions),
    stdin: stdio.stdin.pipe(Stream.ensuring(Effect.sync(ended))),
  });
  return {
    layer: AcpAgent.layer(watched, {
      logIncoming: true,
      logOutgoing: true,
      logger: arrivals.observe,
    }),
    arrivals,
  };
};

type Reply = Deferred.Deferred<Session | undefined, AcpError.AcpRequestError>;

/** A request waiting for its session's actor to answer it. */
type Pending =
  | { readonly kind: "create"; readonly reply: Reply; readonly setup: SessionSetup }
  | {
      readonly kind: "resume";
      readonly reply: Reply;
      readonly cwd: string;
      readonly mcpServers: ReadonlyArray<AcpSchema.McpServer>;
      /** Undefined: the request sent no `_meta.nabla`, so the session keeps its settings. */
      readonly meta: SessionMeta | undefined;
    }
  | { readonly kind: "prompt" | "close"; readonly reply: Reply }
  | {
      readonly kind: "set_model";
      readonly reply: Reply;
      readonly configId: string;
      readonly value: unknown;
    };

type State = SessionState<Session, Pending>;
type Event = SessionEvent<Session, Pending>;
type Command = SessionCommand<Session, Pending>;
/** What handlers queue: an event, or an open request the actor completes with `sameSetup`. */
type Input =
  | Exclude<Event, { readonly tag: "open" }>
  | { readonly tag: "open"; readonly request: Pending };

const REFUSALS: Record<Refusal, (sessionId: string) => AcpError.AcpRequestError> = {
  unknown_session: (sessionId) =>
    AcpError.AcpRequestError.resourceNotFound(`Unknown session ${sessionId}.`),
  turn_running: () =>
    AcpError.AcpRequestError.invalidRequest(
      "A turn is running. Cancel it before resuming with other MCP servers or settings.",
    ),
  turn_active: () =>
    AcpError.AcpRequestError.invalidRequest(
      "A turn is still active in this session. Send the next prompt after its idle update.",
    ),
  open_timed_out: (sessionId) =>
    AcpError.AcpRequestError.internalError(`Session ${sessionId} did not open in time.`),
  unexpected: (sessionId) =>
    AcpError.AcpRequestError.internalError(
      `Session ${sessionId} could not take this request in its current state.`,
    ),
};

/**
 * Registers the agent's ACP handlers. Every handler only queues an event for its session's
 * actor and waits for the answer; `lifecycle.ts` decides what the session does with it.
 */
export const serve = Effect.fn("NablaAgent.serve")(function* (
  config: AgentConfig,
  options: ServeOptions,
  arrivals: Arrivals,
) {
  const agent = yield* AcpAgent.AcpAgent;
  const hostChannel = yield* makeHostModelChannel(
    config.modelStartTimeout === undefined ? {} : { startTimeout: config.modelStartTimeout },
  );
  const store: SessionStore | undefined =
    config.stateDir === undefined ? undefined : yield* makeSessionStore(config.stateDir);
  const saveTimeout = config.saveTimeout ?? DEFAULT_SAVE_TIMEOUT;
  const openTimeout = config.openTimeout ?? DEFAULT_OPEN_TIMEOUT;
  // Every session's scope is a child of this one, registered or not: when the host closes the
  // connection, a connection still being opened closes too.
  const serverScope = yield* Effect.scope;
  const lifecycle = makeLifecycle<Session, Pending>();
  const idPrefix = SecureRandom.uuidV4Unsafe().slice(0, 8);
  let idCount = 0;
  let channel: ModelChannel = unavailableModelChannel;
  /** The host closed stdin: nothing it was asked can be answered any more. */
  let hostGone = false;
  const inputEnded = Deferred.makeUnsafe<void>();

  // One uninterruptible step per update, `accepted` included: it runs exactly when the
  // transport took the update, so no cancel lands between the host seeing an update and the
  // turn knowing that it did. With the host gone an update is dropped, not taken, and fails
  // nothing, so the turn ends and is saved as a session/close would leave it.
  const peer: AcpPeer = {
    sessionUpdate: (notification, accepted) =>
      Effect.suspend(() =>
        hostGone
          ? Effect.void
          : Effect.uninterruptible(
              agent.client
                .sessionUpdate(notification)
                .pipe(Effect.andThen(Effect.sync(() => accepted?.()))),
            ),
      ),
    // With the host gone the card can never be answered, so it reads as dismissed: what ACP has
    // a client answer to the requests still open when it cancels their turn.
    requestPermission: (request) =>
      agent.client.requestPermission(request).pipe(
        Effect.catch((error) =>
          hostGone
            ? Effect.succeed<AcpSchema.RequestPermissionResponse>({
                outcome: { outcome: "cancelled" },
              })
            : Effect.fail(error),
        ),
      ),
  };
  const send = (sessionId: string, update: AcpSchema.SessionUpdate) =>
    peer.sessionUpdate({ sessionId, update }).pipe(Effect.ignore);
  const sendNotice = (sessionId: string, notice: Notice) =>
    // Names in a notice come from the host and the servers, so its text is capped too.
    send(sessionId, {
      sessionUpdate: "notice",
      severity: "warning",
      title: boundMessage(notice.title),
      description: boundMessage(notice.description),
    });

  const configOptions = (session: Session): ReadonlyArray<AcpSchema.SessionConfigOption> =>
    session.models.length === 0
      ? []
      : [
          {
            configId: "model",
            name: "Model",
            category: "model",
            type: "select",
            currentValue: session.model ?? session.models[0]!,
            options: session.models.map((model) => ({ value: model, name: model })),
          },
        ];

  /**
   * Saves the session as it is now, waiting at most the save deadline. The snapshot is taken
   * here, so a turn that starts while the disk is slow cannot leak into it.
   */
  const persist = (session: Session): Effect.Effect<boolean> => {
    if (store === undefined) return Effect.succeed(true);
    const model = session.model ?? session.unverifiedModel;
    const record: SavedSession = {
      version: 2,
      sessionId: session.id,
      cwd: session.cwd,
      ...(model === undefined ? {} : { model }),
      meta: session.meta,
      history: [...session.conversation.history],
    };
    return store.save(record).pipe(
      Effect.as(true),
      Effect.timeoutOrElse({ duration: saveTimeout, orElse: () => Effect.succeed(false) }),
      Effect.orElseSucceed(() => false),
    );
  };

  /**
   * Connects the session's MCP servers in a new child of the server's scope, and closes that
   * scope on every way out but success. Approvals start empty on every connection.
   */
  const connect = Effect.fnUntraced(function* (
    input: SessionSetup & {
      readonly id: string;
      readonly model: string | undefined;
      readonly history: ReadonlyArray<ChatMessage>;
      readonly notices: ReadonlyArray<Notice>;
    },
  ) {
    const scope = yield* Scope.fork(serverScope);
    return yield* Effect.gen(function* () {
      const servers = sessionServers(input.mcpServers, config);
      const connected = yield* options
        .connectTools(servers.stdio, { cwd: input.cwd, policy: input.meta.toolPolicy ?? {} })
        .pipe(Effect.provideService(Scope.Scope, scope));
      const models =
        input.meta.models ?? (config.devModel === undefined ? [] : [config.devModel.model]);
      const history = [...input.history];
      // A file saved in the middle of a turn may end on calls nothing answered.
      answerOpenCalls(history);
      const session: Session = {
        id: input.id,
        cwd: input.cwd,
        meta: input.meta,
        setup: setupKey(input),
        models,
        model: input.model !== undefined && models.includes(input.model) ? input.model : models[0],
        unverifiedModel: models.length === 0 ? input.model : undefined,
        conversation: {
          instructions: input.meta.instructions ?? config.devInstructions,
          history,
          allowAlways: makeToolPairMap(),
          usageAnchor: undefined,
          modelGeneration: 0,
        },
        tools: connected.host,
        scope,
        notices: [
          ...input.notices,
          ...servers.notices,
          ...connected.failures.map((failure) => ({
            title: `MCP server "${failure.server}" is unavailable`,
            description: `Its tools are not offered to the model. ${failure.message}`,
          })),
          ...collisionNotices(connected.collisions),
          ...hiddenNotices(connected.hidden),
        ],
      };
      return session;
    }).pipe(
      Effect.onExit((exit) => (Exit.isSuccess(exit) ? Effect.void : Scope.close(scope, exit))),
    );
  });

  /** Opens the session a `session/new` or `session/resume` asks for. */
  const open = Effect.fnUntraced(function* (
    sessionId: string,
    request: Extract<Pending, { readonly kind: "create" | "resume" }>,
    previous: Session | undefined,
  ) {
    if (request.kind === "create") {
      const session = yield* connect({
        ...request.setup,
        id: sessionId,
        model: undefined,
        history: [],
        notices: [],
      });
      // The host gets no id for a session that failed to save, so nothing of it may stay: no
      // open connection, and no file from a write that lands late. That holds when the save
      // fails or passes its deadline, and when the open deadline cuts in while it waits.
      const abandon = (store?.discard(session.id) ?? Effect.void).pipe(
        Effect.andThen(Scope.close(session.scope, Exit.void)),
      );
      const saved = yield* persist(session).pipe(Effect.onInterrupt(() => abandon));
      if (!saved) {
        yield* abandon;
        return yield* AcpError.AcpRequestError.internalError("Could not save the session.");
      }
      return session;
    }
    const loaded =
      previous !== undefined
        ? {
            meta: previous.meta,
            model: previous.model ?? previous.unverifiedModel,
            history: previous.conversation.history,
          }
        : store === undefined
          ? undefined
          : yield* store.load(sessionId).pipe(
              Effect.catchTags({ SessionNotSaved: () => Effect.undefined }),
              // The file is older than the session was: continuing from it would drop turns
              // without a word.
              Effect.mapError(() =>
                AcpError.AcpRequestError.internalError(
                  `Session ${sessionId} cannot be resumed: its newest history was not saved.`,
                ),
              ),
            );
    if (loaded === undefined) {
      return yield* AcpError.AcpRequestError.resourceNotFound(`No saved session ${sessionId}.`);
    }
    // Other servers or settings: reconnect, which also forgets every "Always allow".
    if (previous !== undefined) yield* Scope.close(previous.scope, Exit.void);
    // Settings an older agent saved are not read; without new ones, no tool is offered.
    const legacy = loaded.meta === undefined && request.meta === undefined;
    return yield* connect({
      cwd: request.cwd,
      mcpServers: request.mcpServers,
      meta: request.meta ?? loaded.meta ?? NO_TOOLS,
      id: sessionId,
      model: loaded.model,
      history: loaded.history,
      notices: legacy ? [LEGACY_SETTINGS] : [],
    });
  });

  /**
   * Each session's running turn, and whether a Stop for it was read. The input reader sets it as
   * it reads the frame, ahead of the actor's interrupt, so no tool call goes out in between.
   */
  const runningTurns = new Map<string, { readonly arrival: Arrival; stopRead: boolean }>();
  /** Each session's turn from its start until its idle update went out, its save included. */
  const activeTurns = new Map<string, Deferred.Deferred<void>>();
  /** Sessions whose actor is in an open: it reads no other event until the open settles. */
  const opening = new Set<string>();

  const turnContext = (session: Session, stopRead: () => boolean): TurnContext => ({
    sessionId: session.id,
    stopRead,
    channel,
    tools: session.tools,
    peer,
    modelHint: session.model,
    contextSize: session.meta.contextSize ?? config.devContextSize,
    maxToolRounds: config.maxToolRounds,
    maxOutputTokens:
      session.meta.maxOutputTokens ?? config.devMaxOutputTokens ?? DEFAULT_MAX_OUTPUT_TOKENS,
    maxToolResultChars:
      session.meta.maxToolResultChars ??
      config.devMaxToolResultChars ??
      DEFAULT_MAX_TOOL_RESULT_CHARS,
    modelFirstDataTimeout: config.modelFirstDataTimeout ?? DEFAULT_MODEL_FIRST_DATA_TIMEOUT,
    modelStallTimeout: config.modelStallTimeout ?? DEFAULT_MODEL_STALL_TIMEOUT,
    dedupeHostInstructions: config.dedupeHostInstructions,
    approveEveryCall: session.meta.toolPolicy?.approveEveryCall ?? false,
    parallelToolCalls: session.meta.toolPolicy?.parallelToolCalls ?? true,
    modelGeneration: session.conversation.modelGeneration,
    nextId: (prefix) => `${prefix}-${idPrefix}-${idCount++}`,
  });

  /** One actor per session id that has anything to do: its queue of events, read in order. */
  const actors = new Map<string, Queue.Queue<Input>>();

  /**
   * Runs one session id's events one at a time until it is closed with nothing queued. All of a
   * session's state is `state`; `body` is the one handle beside it, the running turn's fiber.
   */
  const runActor = Effect.fnUntraced(function* (sessionId: string, mailbox: Queue.Queue<Input>) {
    let state: State = { tag: "closed" };
    let body: { readonly arrival: Arrival; readonly fiber: Fiber.Fiber<void> } | undefined;
    /** What to handle before reading the queue again, in order. */
    const front: Array<Input> = [];
    const post = (event: Input) => Effect.sync(() => void Queue.offerUnsafe(mailbox, event));
    const sessionOf = (current: State) =>
      current.tag === "closed" || current.tag === "opening" ? undefined : current.session;

    /** A resume changes nothing when the open session was set up with exactly what it asks for. */
    const toEvent = (input: Input): Event => {
      if (input.tag !== "open") return input;
      const request = input.request;
      const session = sessionOf(state);
      const sameSetup =
        request.kind === "resume" &&
        session !== undefined &&
        session.setup ===
          setupKey({
            cwd: request.cwd,
            mcpServers: request.mcpServers,
            meta: request.meta ?? session.meta,
          });
      return { tag: "open", request, sameSetup };
    };

    const execute = (command: Command): Effect.Effect<void> => {
      switch (command.tag) {
        case "reply":
          return command.refusal === undefined
            ? Deferred.succeed(command.request.reply, sessionOf(state)).pipe(Effect.asVoid)
            : Deferred.fail(command.request.reply, REFUSALS[command.refusal](sessionId)).pipe(
                Effect.asVoid,
              );
        case "connect": {
          const request = command.request;
          if (request.kind !== "create" && request.kind !== "resume") return Effect.void;
          return Effect.gen(function* () {
            opening.add(sessionId);
            const settled = yield* Deferred.make<Session, AcpError.AcpRequestError>();
            // The open runs beside the actor so that the deadline can give up on it: a file read
            // or a server that never answers cannot be waited out. The actor still reads no
            // other event until `settled`.
            const openFiber = yield* open(sessionId, request, command.previous).pipe(
              Effect.exit,
              Effect.flatMap((exit) => {
                const result: Exit.Exit<Session, AcpError.AcpRequestError> = Exit.isSuccess(exit)
                  ? exit
                  : Exit.fail(
                      Cause.findErrorOption(exit.cause).pipe(
                        Option.getOrElse(() =>
                          AcpError.AcpRequestError.internalError("Could not open the session."),
                        ),
                      ),
                    );
                return Deferred.done(settled, result).pipe(
                  // The deadline settled it first, so the host was told the session did not
                  // open: one that opened after all is closed again.
                  Effect.flatMap((first) =>
                    first || !Exit.isSuccess(exit)
                      ? Effect.void
                      : Scope.close(exit.value.scope, Exit.void),
                  ),
                );
              }),
              Effect.forkIn(serverScope),
            );
            const inTime = yield* Deferred.await(settled).pipe(
              Effect.exit,
              Effect.timeoutOption(openTimeout),
            );
            // Decided in one step: either the open settled it, or the deadline does now.
            const timedOut =
              Option.isNone(inTime) &&
              (yield* Deferred.fail(settled, REFUSALS.open_timed_out(sessionId)));
            // Not awaited: closing what the open had started may take as long as it takes.
            if (timedOut) yield* Fiber.interrupt(openFiber).pipe(Effect.forkIn(serverScope));
            const exit = yield* Effect.exit(Deferred.await(settled));
            // The very next event: a resume kept for after the close must not be judged
            // against a session that is still opening.
            if (Exit.isSuccess(exit)) {
              front.unshift({ tag: "opened", session: exit.value });
            } else {
              front.unshift({ tag: "open_failed", timedOut });
            }
            yield* Deferred.done(request.reply, exit);
          }).pipe(Effect.ensuring(Effect.sync(() => opening.delete(sessionId))));
        }
        case "start_turn": {
          const { session, ticket } = command;
          const notices = session.notices.splice(0);
          const turn = { arrival: ticket.arrival, stopRead: false };
          runningTurns.set(session.id, turn);
          activeTurns.set(session.id, Deferred.makeUnsafe<void>());
          const ended = Effect.sync(() => {
            if (runningTurns.get(session.id) === turn) runningTurns.delete(session.id);
          });
          // Uninterruptible until the turn's body, so a cancel at any point still ends in
          // `body_ended`, and with it in the turn's idle update.
          return Effect.forEach(notices, (notice) => sendNotice(session.id, notice), {
            discard: true,
          }).pipe(
            Effect.andThen(
              runTurnBody(
                turnContext(session, () => turn.stopRead),
                session.conversation,
                ticket.prompt,
                (outcome) =>
                  ended.pipe(
                    Effect.andThen(post({ tag: "body_ended", arrival: ticket.arrival, outcome })),
                  ),
              ),
            ),
            Effect.forkIn(session.scope, { uninterruptible: true }),
            Effect.map((fiber) => {
              body = { arrival: ticket.arrival, fiber };
            }),
          );
        }
        case "skip_turn":
          return send(command.session.id, RUNNING_UPDATE).pipe(
            Effect.andThen(send(command.session.id, idleUpdate({ stopReason: "cancelled" }))),
          );
        case "interrupt_turn":
          // Not awaited: the body's cleanup may take as long as it takes.
          return body?.arrival === command.arrival
            ? Fiber.interrupt(body.fiber).pipe(Effect.forkIn(serverScope), Effect.asVoid)
            : Effect.void;
        case "save_turn":
          return persist(command.session).pipe(
            Effect.flatMap((saved) => post({ tag: "save_ended", arrival: command.arrival, saved })),
            Effect.forkIn(command.session.scope),
            Effect.asVoid,
          );
        case "send_idle":
          return (command.saved ? Effect.void : sendNotice(command.session.id, SAVE_FAILED)).pipe(
            Effect.andThen(send(command.session.id, idleUpdate(command.outcome))),
            Effect.andThen(
              Effect.sync(() => {
                const settled = activeTurns.get(command.session.id);
                activeTurns.delete(command.session.id);
                if (settled !== undefined) Deferred.doneUnsafe(settled, Effect.void);
              }),
            ),
          );
        case "set_model": {
          const { session, request } = command;
          if (
            request.kind !== "set_model" ||
            request.configId !== "model" ||
            typeof request.value !== "string" ||
            !session.models.includes(request.value)
          ) {
            return Deferred.fail(
              request.reply,
              AcpError.AcpRequestError.invalidParams("Unknown config option or value."),
            ).pipe(Effect.asVoid);
          }
          session.model = request.value;
          // Another model counts tokens its own way: the count is dropped, and a turn still
          // running on the old model may not bring it back.
          session.conversation.usageAnchor = undefined;
          session.conversation.modelGeneration += 1;
          // The change holds either way; the next turn says when it was not saved.
          return persist(session).pipe(
            Effect.map((saved) => {
              if (!saved) session.notices.push(SAVE_FAILED);
            }),
            Effect.forkIn(session.scope),
            Effect.andThen(Deferred.succeed(request.reply, session)),
            Effect.asVoid,
          );
        }
        case "disconnect":
          body = undefined;
          return Scope.close(command.session.scope, Exit.void);
        case "refuse_queued":
          return Queue.clear(mailbox).pipe(
            Effect.flatMap((queued) =>
              Effect.forEach(
                [...front.splice(0), ...queued],
                (input) =>
                  "request" in input
                    ? Deferred.fail(input.request.reply, REFUSALS[command.refusal](sessionId))
                    : Effect.void,
                { discard: true },
              ),
            ),
          );
        case "redeliver":
          // As requests, not events: `toEvent` compares each with the session of its moment.
          front.push(...command.requests.map((request): Input => ({ tag: "open", request })));
          return Effect.void;
        case "report_impossible":
          return Effect.logError(
            `Session ${sessionId} got "${command.event}" while "${command.state}"; it was dropped.`,
          );
      }
    };

    while (true) {
      let input = front.shift();
      if (input === undefined) {
        // Closed with nothing queued: the actor ends, and the next request starts a new one.
        if (state.tag === "closed" && Queue.sizeUnsafe(mailbox) === 0) {
          actors.delete(sessionId);
          return;
        }
        input = yield* Queue.take(mailbox);
      }
      const step = lifecycle.transition(state, toEvent(input));
      state = step.state;
      for (const command of step.commands) yield* execute(command);
    }
  });

  /**
   * Queues what `make` builds for the session's actor, starting one when the session has none.
   * `make` runs in the same synchronous step as the offer: a prompt takes its place in the input
   * and joins the queue with no point in between where a cancel could be read and queued first.
   */
  const post = (sessionId: string, make: () => Input): Effect.Effect<void> =>
    Effect.suspend(() => {
      const existing = actors.get(sessionId);
      if (existing !== undefined) {
        Queue.offerUnsafe(existing, make());
        return Effect.void;
      }
      return Queue.unbounded<Input>().pipe(
        Effect.flatMap((mailbox) => {
          // Another request may have started the actor while the queue was made.
          const started = actors.get(sessionId);
          if (started !== undefined) {
            Queue.offerUnsafe(started, make());
            return Effect.void;
          }
          actors.set(sessionId, mailbox);
          Queue.offerUnsafe(mailbox, make());
          return runActor(sessionId, mailbox).pipe(Effect.forkIn(serverScope), Effect.asVoid);
        }),
      );
    });

  /** Queues the request `make` builds around a reply, and waits for the actor's answer. */
  const ask = (sessionId: string, make: (reply: Reply) => Input) =>
    Deferred.make<Session | undefined, AcpError.AcpRequestError>().pipe(
      Effect.tap((reply) => post(sessionId, () => make(reply))),
      Effect.flatMap(Deferred.await),
    );
  const opened = (session: Session | undefined) =>
    session === undefined
      ? Effect.fail(AcpError.AcpRequestError.internalError("The session did not open."))
      : Effect.succeed(session);

  // A cancel is queued where it stood in the input, whatever handler runs first.
  arrivals.onCancel((sessionId, arrival) => {
    const turn = runningTurns.get(sessionId);
    // The lifecycle's own rule: a cancel reaches the turn whose prompt it was read after.
    if (turn !== undefined && turn.arrival < arrival) turn.stopRead = true;
    const mailbox = actors.get(sessionId);
    if (mailbox !== undefined) Queue.offerUnsafe(mailbox, { tag: "cancel", before: arrival });
  });

  // The end of the input is read after every frame, so it reaches every running turn as a Stop
  // read last would: no tool call starts after it.
  arrivals.onInputEnd(() => {
    hostGone = true;
    for (const turn of runningTurns.values()) turn.stopRead = true;
    Deferred.doneUnsafe(inputEnded, Effect.void);
  });

  yield* agent.handleInitialize((request) =>
    Effect.sync(() => {
      const offered = hostOffersModelChannel(request);
      // A dev flag left in a host's command line must not let a direct HTTP call bypass the host.
      channel =
        options.devChannel === undefined
          ? offered
            ? hostChannel
            : unavailableModelChannel
          : offered
            ? refusingModelChannel(NablaErrorCode.devChannelConflict)
            : options.devChannel;
      return {
        protocolVersion: 2,
        info: { name: "nabla-agent", title: "Nabla Agent", version: AGENT_VERSION },
        // The engine reads any `session` capability as resumable, so it is offered only with a store.
        capabilities: config.stateDir === undefined ? {} : { session: { mcp: { stdio: {} } } },
      };
    }),
  );

  yield* agent.handleCreateSession((request) =>
    Effect.gen(function* () {
      const meta = yield* nablaMeta(request._meta);
      const sessionId = SecureRandom.uuidV4Unsafe();
      const setup: SessionSetup = { cwd: request.cwd, mcpServers: request.mcpServers ?? [], meta };
      const session = yield* ask(sessionId, (reply) => ({
        tag: "open",
        request: { kind: "create", reply, setup },
      })).pipe(Effect.flatMap(opened));
      return { sessionId: session.id, configOptions: configOptions(session) };
    }),
  );

  if (config.stateDir !== undefined) {
    // The engine reads a store as `session/list` support too, but it keeps its own chat list.
    yield* agent.handleListSessions(() => Effect.succeed({ sessions: [] }));

    yield* agent.handleResumeSession((request) =>
      Effect.gen(function* () {
        if (!SESSION_ID.test(request.sessionId)) {
          return yield* AcpError.AcpRequestError.invalidParams("Malformed session id.");
        }
        const meta =
          request._meta?.["nabla"] === undefined ? undefined : yield* nablaMeta(request._meta);
        const session = yield* ask(request.sessionId, (reply) => ({
          tag: "open",
          request: {
            kind: "resume",
            reply,
            cwd: request.cwd,
            mcpServers: request.mcpServers ?? [],
            meta,
          },
        })).pipe(Effect.flatMap(opened));
        return { configOptions: configOptions(session) };
      }),
    );
  }

  yield* agent.handleSetSessionConfigOption((request) =>
    ask(request.sessionId, (reply) => ({
      tag: "set_model",
      request: { kind: "set_model", reply, configId: request.configId, value: request.value },
    })).pipe(
      Effect.flatMap(opened),
      Effect.map((session) => ({ configOptions: configOptions(session) })),
    ),
  );

  // ACP v2: the prompt response only accepts the turn; the idle state_update ends it.
  yield* agent.handlePrompt((request, context) =>
    ask(request.sessionId, (reply) => ({
      tag: "prompt",
      request: { kind: "prompt", reply },
      // Taken as the event is queued, in one step: a cancel read before this point is in the
      // ticket, and one read after it finds the prompt in the session's queue.
      ticket: { ...arrivals.takePrompt(context.requestId), prompt: request.prompt },
    })).pipe(Effect.as({})),
  );

  yield* agent.handleCloseSession((request) =>
    ask(request.sessionId, (reply) => ({ tag: "close", request: { kind: "close", reply } })).pipe(
      Effect.as({}),
    ),
  );

  /**
   * Closes every session as `session/close` does, then waits until each turn that was active has
   * been saved. An actor answers its close after what it had queued, so a turn a queued prompt
   * starts is active by then; one in an open reads nothing until the open settles, so its answer
   * is not waited for, and nothing of it can be lost.
   */
  const closeEverySession = Effect.gen(function* () {
    const answered: Array<Effect.Effect<unknown>> = [];
    // A copy: an actor takes itself out of the map once it handled its close.
    const sessions = Array.from(actors.keys());
    for (const sessionId of sessions) {
      const reply = yield* Deferred.make<Session | undefined, AcpError.AcpRequestError>();
      if (!opening.has(sessionId)) answered.push(Effect.exit(Deferred.await(reply)));
      yield* post(sessionId, () => ({ tag: "close", request: { kind: "close", reply } }));
    }
    yield* Effect.all(answered, { discard: true });
    yield* Effect.forEach([...activeTurns.values()], Deferred.await, { discard: true });
  });
  /** Waits for the end of the input, then closes every session, for at most the save deadline and a second. */
  const untilInputEnds = Deferred.await(inputEnded).pipe(
    Effect.andThen(
      closeEverySession.pipe(
        Effect.timeoutOption(Duration.sum(Duration.fromInputUnsafe(saveTimeout), SHUTDOWN_GRACE)),
      ),
    ),
    Effect.asVoid,
  );
  return { untilInputEnds };
});

/**
 * Serves ACP on `stdio` until the host closes its input, then closes every session and so every
 * MCP server the agent started. The transport alone ends on EOF without ending the process.
 * Logs go to stderr: stdout carries ACP frames only, and a log line there breaks the host's reader.
 */
export const runAgent = Effect.fn("NablaAgent.runAgent")(
  function* (stdio: Stdio.Stdio, config: AgentConfig, options: ServeOptions) {
    const transport = makeAgentTransport(stdio);
    yield* Effect.scoped(
      serve(config, options, transport.arrivals).pipe(
        Effect.flatMap((served) => served.untilInputEnds),
      ),
    ).pipe(Effect.provide(transport.layer));
  },
  Effect.provideService(Logger.LogToStderr, true),
);

import type * as AcpSchema from "@nabla-engine/effect-acp/schema";

/**
 * One session id's lifecycle as a pure state machine. Its events are handled one at a time, in
 * queue order; `server.ts` runs the commands, and nothing else decides what comes next.
 * `S` is the connected session and `R` a request awaiting its answer: both are the runner's.
 */

/** Where a frame stood in the order the agent read its input; a later frame has a larger one. */
export type Arrival = number;

/** A prompt, from its arrival until its turn's idle update went out. */
export interface Ticket {
  readonly arrival: Arrival;
  /** A cancel was read after this prompt and before it was handled: it runs no model call. */
  readonly cancelled: boolean;
  readonly prompt: ReadonlyArray<AcpSchema.ContentBlock>;
}

/** How a turn's body ended: the content of its idle update. */
export interface TurnOutcome {
  readonly stopReason: AcpSchema.StopReason;
  readonly usage?: {
    readonly inputTokens: number;
    readonly outputTokens: number;
    readonly totalTokens: number;
  };
  readonly error?: {
    readonly code: number;
    readonly message: string;
    readonly data?: Readonly<Record<string, unknown>>;
  };
}

/** Set once the host closed the session while a turn was still ending. */
interface Closing<R> {
  /**
   * Resumes that arrived meanwhile, as the requests they are. Each is judged once the connections
   * are closed, against the session as it is then: what was true on arrival no longer is.
   */
  readonly resumes: ReadonlyArray<R>;
}

interface ActiveTurn<S, R> {
  readonly session: S;
  /** The prompt whose turn this is. Never a cancelled ticket: those are skipped, not started. */
  readonly turn: Ticket;
  readonly closing: Closing<R> | undefined;
}

export type SessionState<S, R> =
  /** Not connected: never opened, closed, or failed to open. A resume may open it. */
  | { readonly tag: "closed" }
  /** Connecting MCP servers for `request`. The runner reads no other event until this ends. */
  | { readonly tag: "opening"; readonly request: R }
  /** Connected, no turn. */
  | { readonly tag: "idle"; readonly session: S }
  /** A turn's body runs: its notices, `running`, model calls, approvals, tool calls. */
  | ({ readonly tag: "running"; readonly cancelRequested: boolean } & ActiveTurn<S, R>)
  /** The body ended; the session is being saved. The idle update goes out when this ends. */
  | ({ readonly tag: "saving"; readonly outcome: TurnOutcome } & ActiveTurn<S, R>);

export type SessionEvent<S, R> =
  /** `session/new` or `session/resume`. `sameSetup`: the open session already matches it. */
  | { readonly tag: "open"; readonly request: R; readonly sameSetup: boolean }
  | { readonly tag: "opened"; readonly session: S }
  /** `timedOut`: the open deadline passed before the session was read and connected. */
  | { readonly tag: "open_failed"; readonly timedOut: boolean }
  | { readonly tag: "prompt"; readonly request: R; readonly ticket: Ticket }
  /** `session/cancel`. It reaches the turn whose prompt arrived before it, and no other. */
  | { readonly tag: "cancel"; readonly before: Arrival }
  | { readonly tag: "body_ended"; readonly arrival: Arrival; readonly outcome: TurnOutcome }
  /** `saved: false` when the save failed or passed its deadline. */
  | { readonly tag: "save_ended"; readonly arrival: Arrival; readonly saved: boolean }
  | { readonly tag: "set_model"; readonly request: R }
  | { readonly tag: "close"; readonly request: R };

export type Refusal =
  | "unknown_session"
  | "turn_running"
  /** A prompt before the idle update of the turn before it: that update would end the wrong prompt. */
  | "turn_active"
  /** The session the request waited for did not open before its deadline. */
  | "open_timed_out"
  /** The request reached a state that cannot take it: a bug, but its caller still gets an answer. */
  | "unexpected";

export type SessionCommand<S, R> =
  /** Answers `request`: accepted when `refusal` is undefined. */
  | { readonly tag: "reply"; readonly request: R; readonly refusal: Refusal | undefined }
  /**
   * Opens the session `request` asks for (closing `previous`'s connections first), answers the
   * request, and feeds `opened` or `open_failed` as the very next event.
   */
  | { readonly tag: "connect"; readonly request: R; readonly previous: S | undefined }
  /** Runs the turn's body in the background; `body_ended` follows. */
  | { readonly tag: "start_turn"; readonly session: S; readonly ticket: Ticket }
  /** A turn cancelled before it started: `running`, then a cancelled idle, nothing else. */
  | { readonly tag: "skip_turn"; readonly session: S; readonly ticket: Ticket }
  /** Interrupts the running body without waiting for it. */
  | { readonly tag: "interrupt_turn"; readonly arrival: Arrival }
  /** Saves the session in the background, within the save deadline; `save_ended` follows. */
  | { readonly tag: "save_turn"; readonly session: S; readonly arrival: Arrival }
  /** Sends the turn's idle update, after a notice when the save did not succeed. */
  | {
      readonly tag: "send_idle";
      readonly session: S;
      readonly outcome: TurnOutcome;
      readonly saved: boolean;
    }
  /** Validates and applies the model change, and answers `request`. */
  | { readonly tag: "set_model"; readonly session: S; readonly request: R }
  /** Closes the session's MCP connections. */
  | { readonly tag: "disconnect"; readonly session: S }
  /** Refuses every request queued for the session at this moment. */
  | { readonly tag: "refuse_queued"; readonly refusal: Refusal }
  /** Handles `requests` as new `open` requests, in order, before anything queued. */
  | { readonly tag: "redeliver"; readonly requests: ReadonlyArray<R> }
  /** An event the state cannot receive arrived; the state is unchanged. */
  | { readonly tag: "report_impossible"; readonly state: StateTag; readonly event: EventTag };

export interface Step<S, R> {
  readonly state: SessionState<S, R>;
  readonly commands: ReadonlyArray<SessionCommand<S, R>>;
}

export type StateTag = SessionState<unknown, unknown>["tag"];
export type EventTag = SessionEvent<unknown, unknown>["tag"];

/**
 * A cell of the transition table. `ignored`: the event may arrive and changes nothing.
 * `impossible`: nothing can deliver the event in this state; it is reported and dropped, and
 * a request it carries is refused, so that no caller waits for an answer that never comes.
 */
type Cell<S, R, T extends StateTag, E extends EventTag> =
  | ((
      state: Extract<SessionState<S, R>, { readonly tag: T }>,
      event: Extract<SessionEvent<S, R>, { readonly tag: E }>,
    ) => Step<S, R>)
  | "ignored"
  | "impossible";

export type TransitionTable<S, R> = {
  readonly [T in StateTag]: { readonly [E in EventTag]: Cell<S, R, T, E> };
};

export const STATE_TAGS: ReadonlyArray<StateTag> = [
  "closed",
  "opening",
  "idle",
  "running",
  "saving",
];
export const EVENT_TAGS: ReadonlyArray<EventTag> = [
  "open",
  "opened",
  "open_failed",
  "prompt",
  "cancel",
  "body_ended",
  "save_ended",
  "set_model",
  "close",
];

export interface Lifecycle<S, R> {
  readonly table: TransitionTable<S, R>;
  readonly transition: (state: SessionState<S, R>, event: SessionEvent<S, R>) => Step<S, R>;
}

export const makeLifecycle = <S, R>(): Lifecycle<S, R> => {
  type State = SessionState<S, R>;
  type Event = SessionEvent<S, R>;
  type Command = SessionCommand<S, R>;
  type Turn = Extract<State, { readonly tag: "running" | "saving" }>;

  const accept = (request: R): Command => ({ tag: "reply", request, refusal: undefined });
  const refuse = (request: R, refusal: Refusal): Command => ({ tag: "reply", request, refusal });
  const stay = (state: State, ...commands: ReadonlyArray<Command>): Step<S, R> => ({
    state,
    commands,
  });

  /**
   * What follows a turn's idle update: the session is idle again, or, when the host closed it
   * meanwhile, disconnects. Nothing here can run before that idle update, because the caller
   * puts `send_idle` ahead of these commands.
   */
  const afterIdle = (session: S, closing: Closing<R> | undefined): Step<S, R> =>
    closing === undefined
      ? { state: { tag: "idle", session }, commands: [] }
      : {
          state: { tag: "closed" },
          commands: [
            { tag: "disconnect", session },
            ...(closing.resumes.length === 0
              ? []
              : [{ tag: "redeliver", requests: closing.resumes } satisfies Command]),
          ],
        };

  /** A resume while a turn is active: kept for after the close, a no-op, or refused. */
  const openDuringTurn = (state: Turn, event: Extract<Event, { readonly tag: "open" }>) =>
    state.closing !== undefined
      ? stay({ ...state, closing: { resumes: [...state.closing.resumes, event.request] } })
      : stay(
          state,
          event.sameSetup ? accept(event.request) : refuse(event.request, "turn_running"),
        );

  /**
   * A prompt while a turn is active is refused, in the turn's body and in its save alike. The
   * engine's ACP client ends its one waiting prompt on the session's next idle update, so a
   * prompt accepted now would be ended by this turn's idle, with this turn's outcome.
   */
  const promptDuringTurn = (state: Turn, event: Extract<Event, { readonly tag: "prompt" }>) =>
    stay(
      state,
      refuse(event.request, state.closing !== undefined ? "unknown_session" : "turn_active"),
    );

  const setModelDuringTurn = (state: Turn, event: Extract<Event, { readonly tag: "set_model" }>) =>
    state.closing !== undefined
      ? stay(state, refuse(event.request, "unknown_session"))
      : stay(state, { tag: "set_model", session: state.session, request: event.request });

  /** The session disconnects after the turn's idle update. */
  const closeDuringTurn = <T extends Turn>(state: T): T => ({ ...state, closing: { resumes: [] } });

  const table: TransitionTable<S, R> = {
    closed: {
      open: (_state, event) => ({
        state: { tag: "opening", request: event.request },
        commands: [{ tag: "connect", request: event.request, previous: undefined }],
      }),
      opened: "impossible",
      open_failed: "impossible",
      prompt: (state, event) => stay(state, refuse(event.request, "unknown_session")),
      cancel: "ignored",
      body_ended: "impossible",
      save_ended: "impossible",
      set_model: (state, event) => stay(state, refuse(event.request, "unknown_session")),
      close: (state, event) => stay(state, refuse(event.request, "unknown_session")),
    },
    opening: {
      open: "impossible",
      opened: (_state, event) => ({ state: { tag: "idle", session: event.session }, commands: [] }),
      // Whatever waited behind an open that never came back would wait on the same thing
      // again, one deadline each. It is answered now instead.
      open_failed: (_state, event) => ({
        state: { tag: "closed" },
        commands: event.timedOut ? [{ tag: "refuse_queued", refusal: "open_timed_out" }] : [],
      }),
      prompt: "impossible",
      cancel: "impossible",
      body_ended: "impossible",
      save_ended: "impossible",
      set_model: "impossible",
      close: "impossible",
    },
    idle: {
      open: (state, event) =>
        event.sameSetup
          ? stay(state, accept(event.request))
          : {
              state: { tag: "opening", request: event.request },
              commands: [{ tag: "connect", request: event.request, previous: state.session }],
            },
      opened: "impossible",
      open_failed: "impossible",
      prompt: (state, event) =>
        event.ticket.cancelled
          ? stay(state, accept(event.request), {
              tag: "skip_turn",
              session: state.session,
              ticket: event.ticket,
            })
          : {
              state: {
                tag: "running",
                session: state.session,
                turn: event.ticket,
                cancelRequested: false,
                closing: undefined,
              },
              commands: [
                accept(event.request),
                { tag: "start_turn", session: state.session, ticket: event.ticket },
              ],
            },
      cancel: "ignored",
      body_ended: "impossible",
      save_ended: "impossible",
      set_model: (state, event) =>
        stay(state, { tag: "set_model", session: state.session, request: event.request }),
      close: (state, event) => ({
        state: { tag: "closed" },
        commands: [{ tag: "disconnect", session: state.session }, accept(event.request)],
      }),
    },
    running: {
      open: openDuringTurn,
      opened: "impossible",
      open_failed: "impossible",
      prompt: promptDuringTurn,
      // A cancel read before the turn's prompt belongs to an earlier turn.
      cancel: (state, event) =>
        state.turn.arrival < event.before && !state.cancelRequested
          ? stay(
              { ...state, cancelRequested: true },
              { tag: "interrupt_turn", arrival: state.turn.arrival },
            )
          : stay(state),
      body_ended: (state, event) =>
        event.arrival === state.turn.arrival
          ? {
              state: {
                tag: "saving",
                session: state.session,
                turn: state.turn,
                outcome: event.outcome,
                closing: state.closing,
              },
              commands: [{ tag: "save_turn", session: state.session, arrival: event.arrival }],
            }
          : stay(state, { tag: "report_impossible", state: "running", event: "body_ended" }),
      save_ended: "impossible",
      set_model: setModelDuringTurn,
      close: (state, event) =>
        state.closing !== undefined
          ? stay(state, refuse(event.request, "unknown_session"))
          : stay(
              { ...closeDuringTurn(state), cancelRequested: true },
              accept(event.request),
              ...(state.cancelRequested
                ? []
                : [{ tag: "interrupt_turn", arrival: state.turn.arrival } satisfies Command]),
            ),
    },
    saving: {
      open: openDuringTurn,
      opened: "impossible",
      open_failed: "impossible",
      prompt: promptDuringTurn,
      // The body has ended: the idle update carries the stop reason it ended with.
      cancel: "ignored",
      body_ended: "impossible",
      save_ended: (state, event) => {
        if (event.arrival !== state.turn.arrival) {
          return stay(state, { tag: "report_impossible", state: "saving", event: "save_ended" });
        }
        const after = afterIdle(state.session, state.closing);
        return {
          state: after.state,
          commands: [
            {
              tag: "send_idle",
              session: state.session,
              outcome: state.outcome,
              saved: event.saved,
            },
            ...after.commands,
          ],
        };
      },
      set_model: setModelDuringTurn,
      close: (state, event) =>
        state.closing !== undefined
          ? stay(state, refuse(event.request, "unknown_session"))
          : stay(closeDuringTurn(state), accept(event.request)),
    },
  };

  const transition = (state: State, event: Event): Step<S, R> => {
    // The table is indexed by both tags, which the compiler cannot follow across the two lookups.
    const cell = table[state.tag][event.tag] as Cell<S, R, StateTag, EventTag>;
    if (cell === "ignored") return { state, commands: [] };
    if (cell === "impossible") {
      const report: Command = { tag: "report_impossible", state: state.tag, event: event.tag };
      return {
        state,
        commands: "request" in event ? [report, refuse(event.request, "unexpected")] : [report],
      };
    }
    return cell(state as never, event as never);
  };

  return { table, transition };
};

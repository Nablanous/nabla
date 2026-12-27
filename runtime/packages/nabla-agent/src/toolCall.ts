/**
 * One tool call's lifecycle as a pure state machine, driven by `loop.ts`. On every path the
 * history gets exactly one tool message for the call (the server's answer when it gave one), and
 * a call whose `pending` the host accepted gets exactly one terminal status; an unseen call, none.
 */

export type TerminalStatus = "completed" | "failed" | "cancelled";

/** A terminal `tool_call_update`: its status and, when there is one, its `rawOutput`. */
export interface Terminal {
  readonly status: TerminalStatus;
  readonly rawOutput?: unknown;
}

export type ToolCallState =
  /** Nothing was sent. The host does not know the call. */
  | { readonly tag: "unannounced" }
  /** The host accepted `pending`. */
  | { readonly tag: "announced" }
  /** The permission request is out. */
  | { readonly tag: "awaiting_approval" }
  /** Allowed to run; `in_progress` is not accepted yet. */
  | { readonly tag: "approved" }
  /** The host accepted `in_progress`; the request has not crossed the tool host's send boundary. */
  | { readonly tag: "running" }
  /** The request crossed the send boundary: the server may be running the tool. */
  | { readonly tag: "sent" }
  /** The call is answered in the history; the host has not accepted `terminal` yet. */
  | { readonly tag: "closing"; readonly terminal: Terminal }
  /** Nothing is owed: the host accepted the terminal status, or never saw the call. */
  | { readonly tag: "settled" };

export type ToolCallEvent =
  | { readonly tag: "pending_accepted" }
  | { readonly tag: "approval_requested" }
  /** The user answered "Always allow" earlier, so nothing is asked. */
  | { readonly tag: "approval_skipped" }
  | { readonly tag: "approved" }
  | { readonly tag: "rejected" }
  /** The request came back without a selected option. */
  | { readonly tag: "dismissed" }
  /** The permission request itself failed. */
  | { readonly tag: "approval_failed" }
  | { readonly tag: "in_progress_accepted" }
  /** The request crossed the tool host's send boundary. */
  | { readonly tag: "request_sent" }
  /** The server answered; `content` is what the model reads back. */
  | {
      readonly tag: "server_returned";
      readonly content: string;
      readonly isError: boolean;
      readonly rawOutput: unknown;
    }
  /** The server failed on the call, or the host did before it could send it. */
  | { readonly tag: "server_failed"; readonly message: string }
  | { readonly tag: "terminal_accepted" }
  /** The turn ended here: cancelled, or failed on something else. */
  | { readonly tag: "cut" };

export interface ToolCallStep {
  readonly state: ToolCallState;
  /** The tool message to add to the history now. */
  readonly record?: string;
  /** The terminal status to send now; `terminal_accepted` follows when the host took it. */
  readonly send?: Terminal;
}

export const NOT_RUN = "Not run: the turn ended before this call.";
export const INTERRUPTED = "Cancelled while running: the result is unknown.";
export const REJECTED = "The user rejected this tool call.";
export const APPROVAL_FAILED = "Not run: the approval request failed.";

export type ToolCallStateTag = ToolCallState["tag"];
export type ToolCallEventTag = ToolCallEvent["tag"];

type Cell<T extends ToolCallStateTag, E extends ToolCallEventTag> = (
  state: Extract<ToolCallState, { readonly tag: T }>,
  event: Extract<ToolCallEvent, { readonly tag: E }>,
) => ToolCallStep;

type Row<T extends ToolCallStateTag> = { readonly [E in ToolCallEventTag]?: Cell<T, E> };

const to =
  (tag: "announced" | "awaiting_approval" | "approved" | "running" | "sent" | "settled") => () => ({
    state: { tag },
  });

/** Answers the call in the history and owes the host `terminal`. */
const close = (record: string, terminal: Terminal): ToolCallStep => ({
  state: { tag: "closing", terminal },
  record,
  send: terminal,
});

const failed = (message: string): Terminal => ({
  status: "failed",
  rawOutput: { error: { message } },
});

/** Cut before the server was asked: the tool did not run, and the host's card is closed. */
const cutBeforeRun = () => close(NOT_RUN, { status: "cancelled" });

/** A pair a row does not list cannot happen: the driver never sends that event in that state. */
export const TOOL_CALL_TRANSITIONS: { readonly [T in ToolCallStateTag]: Row<T> } = {
  unannounced: {
    pending_accepted: to("announced"),
    // The host never saw the call, so it gets no terminal status for it.
    cut: () => ({ state: { tag: "settled" }, record: NOT_RUN }),
  },
  announced: {
    approval_requested: to("awaiting_approval"),
    approval_skipped: to("approved"),
    cut: cutBeforeRun,
  },
  awaiting_approval: {
    approved: to("approved"),
    rejected: () => close(REJECTED, failed(REJECTED)),
    dismissed: cutBeforeRun,
    approval_failed: () => close(APPROVAL_FAILED, failed(APPROVAL_FAILED)),
    cut: cutBeforeRun,
  },
  approved: {
    in_progress_accepted: to("running"),
    cut: cutBeforeRun,
  },
  // Nothing reached the server: a cut here leaves the call not run.
  running: {
    request_sent: to("sent"),
    server_failed: (_state, event) => close(`Error: ${event.message}`, failed(event.message)),
    cut: cutBeforeRun,
  },
  sent: {
    server_returned: (_state, event) =>
      close(event.content, {
        status: event.isError ? "failed" : "completed",
        rawOutput: event.rawOutput,
      }),
    server_failed: (_state, event) => close(`Error: ${event.message}`, failed(event.message)),
    // The server may have done anything, so the model is told the result is unknown.
    cut: () => close(INTERRUPTED, { status: "cancelled" }),
  },
  closing: {
    terminal_accepted: to("settled"),
    // The answer is recorded already; only the status the host has not accepted is sent again.
    cut: (state) => ({ state, send: state.terminal }),
  },
  settled: {
    cut: (state) => ({ state }),
  },
};

export const TOOL_CALL_STATE_TAGS = Object.keys(
  TOOL_CALL_TRANSITIONS,
) as ReadonlyArray<ToolCallStateTag>;

export const TOOL_CALL_EVENT_TAGS: ReadonlyArray<ToolCallEventTag> = [
  "pending_accepted",
  "approval_requested",
  "approval_skipped",
  "approved",
  "rejected",
  "dismissed",
  "approval_failed",
  "in_progress_accepted",
  "request_sent",
  "server_returned",
  "server_failed",
  "terminal_accepted",
  "cut",
];

/** Throws for a pair the table does not list: that is a bug in the driver, not an input. */
export const toolCallTransition = (state: ToolCallState, event: ToolCallEvent): ToolCallStep => {
  // The table is indexed by both tags, which the compiler cannot follow across the two lookups.
  const cell = (TOOL_CALL_TRANSITIONS[state.tag] as Row<ToolCallStateTag>)[event.tag] as
    | Cell<ToolCallStateTag, ToolCallEventTag>
    | undefined;
  if (cell === undefined) {
    throw new Error(`A tool call in state "${state.tag}" cannot receive "${event.tag}".`);
  }
  return cell(state as never, event as never);
};

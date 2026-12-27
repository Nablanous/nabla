import { assert, describe, it } from "@effect/vitest";

import {
  APPROVAL_FAILED,
  INTERRUPTED,
  NOT_RUN,
  REJECTED,
  type TerminalStatus,
  TOOL_CALL_EVENT_TAGS,
  TOOL_CALL_STATE_TAGS,
  TOOL_CALL_TRANSITIONS,
  type ToolCallEvent,
  type ToolCallEventTag,
  type ToolCallState,
  type ToolCallStateTag,
  toolCallTransition,
} from "./toolCall.ts";

const returned: ToolCallEvent = {
  tag: "server_returned",
  content: "Extruded body b1.",
  isError: false,
  rawOutput: { result: { content: [] } },
};

const events: Record<ToolCallEventTag, ToolCallEvent> = {
  pending_accepted: { tag: "pending_accepted" },
  approval_requested: { tag: "approval_requested" },
  approval_skipped: { tag: "approval_skipped" },
  approved: { tag: "approved" },
  rejected: { tag: "rejected" },
  dismissed: { tag: "dismissed" },
  approval_failed: { tag: "approval_failed" },
  in_progress_accepted: { tag: "in_progress_accepted" },
  request_sent: { tag: "request_sent" },
  server_returned: returned,
  server_failed: { tag: "server_failed", message: "The server crashed." },
  terminal_accepted: { tag: "terminal_accepted" },
  cut: { tag: "cut" },
};

const states: Record<ToolCallStateTag, ToolCallState> = {
  unannounced: { tag: "unannounced" },
  announced: { tag: "announced" },
  awaiting_approval: { tag: "awaiting_approval" },
  approved: { tag: "approved" },
  running: { tag: "running" },
  sent: { tag: "sent" },
  closing: { tag: "closing", terminal: { status: "completed", rawOutput: { result: {} } } },
  settled: { tag: "settled" },
};

/**
 * Plays `sequence` as the driver does: a terminal status the table asks for is sent at once and
 * accepted, unless `hostTakes` says the host is gone. Returns what the host and the history got.
 */
const play = (sequence: ReadonlyArray<ToolCallEvent>, hostTakes: (send: number) => boolean) => {
  let state: ToolCallState = { tag: "unannounced" };
  const history: Array<string> = [];
  const shown: Array<string> = [];
  let sends = 0;
  for (const event of sequence) {
    if (event.tag === "pending_accepted") shown.push("pending");
    if (event.tag === "in_progress_accepted") shown.push("in_progress");
    const step = toolCallTransition(state, event);
    state = step.state;
    if (step.record !== undefined) history.push(step.record);
    if (step.send !== undefined && hostTakes(sends++)) {
      shown.push(step.send.status);
      state = toolCallTransition(state, { tag: "terminal_accepted" }).state;
    }
  }
  return { state, history, shown };
};

describe("tool call lifecycle", () => {
  it("has one outcome for every state and event", () => {
    /** Next state, tool message, and terminal status; a pair that is absent cannot happen. */
    const expected: Record<
      ToolCallStateTag,
      Partial<
        Record<
          ToolCallEventTag,
          readonly [next: ToolCallStateTag, record?: string | undefined, send?: TerminalStatus]
        >
      >
    > = {
      unannounced: {
        pending_accepted: ["announced"],
        cut: ["settled", NOT_RUN],
      },
      announced: {
        approval_requested: ["awaiting_approval"],
        approval_skipped: ["approved"],
        cut: ["closing", NOT_RUN, "cancelled"],
      },
      awaiting_approval: {
        approved: ["approved"],
        rejected: ["closing", REJECTED, "failed"],
        dismissed: ["closing", NOT_RUN, "cancelled"],
        approval_failed: ["closing", APPROVAL_FAILED, "failed"],
        cut: ["closing", NOT_RUN, "cancelled"],
      },
      approved: {
        in_progress_accepted: ["running"],
        cut: ["closing", NOT_RUN, "cancelled"],
      },
      // Nothing reached the server yet: a cut leaves the call not run.
      running: {
        request_sent: ["sent"],
        server_failed: ["closing", "Error: The server crashed.", "failed"],
        cut: ["closing", NOT_RUN, "cancelled"],
      },
      sent: {
        server_returned: ["closing", "Extruded body b1.", "completed"],
        server_failed: ["closing", "Error: The server crashed.", "failed"],
        cut: ["closing", INTERRUPTED, "cancelled"],
      },
      closing: {
        terminal_accepted: ["settled"],
        cut: ["closing", undefined, "completed"],
      },
      settled: {
        cut: ["settled"],
      },
    };
    for (const state of TOOL_CALL_STATE_TAGS) {
      for (const event of TOOL_CALL_EVENT_TAGS) {
        const cell = `${state} x ${event}`;
        const outcome = expected[state][event];
        if (outcome === undefined) {
          assert.isUndefined(
            (TOOL_CALL_TRANSITIONS[state] as Record<string, unknown>)[event],
            cell,
          );
          assert.throws(
            () => toolCallTransition(states[state], events[event]),
            undefined,
            undefined,
            cell,
          );
          continue;
        }
        const step = toolCallTransition(states[state], events[event]);
        assert.strictEqual(step.state.tag, outcome[0], cell);
        assert.strictEqual(step.record, outcome[1], cell);
        assert.strictEqual(step.send?.status, outcome[2], cell);
      }
    }
  });

  it("answers the call once and closes a shown call once, wherever the turn is cut", () => {
    const start: ReadonlyArray<ToolCallEvent> = [
      events.pending_accepted,
      events.approval_requested,
      events.approved,
      events.in_progress_accepted,
      events.request_sent,
      returned,
    ];
    const always = () => true;
    const cases: ReadonlyArray<{
      readonly name: string;
      readonly sequence: ReadonlyArray<ToolCallEvent>;
      readonly hostTakes?: (send: number) => boolean;
      readonly shown: ReadonlyArray<string>;
      readonly history: string;
    }> = [
      { name: "before pending", sequence: [events.cut], shown: [], history: NOT_RUN },
      {
        name: "after pending",
        sequence: [...start.slice(0, 1), events.cut],
        shown: ["pending", "cancelled"],
        history: NOT_RUN,
      },
      {
        name: "during the approval",
        sequence: [...start.slice(0, 2), events.cut],
        shown: ["pending", "cancelled"],
        history: NOT_RUN,
      },
      {
        name: "the approval request failed",
        sequence: [...start.slice(0, 2), events.approval_failed, events.cut],
        shown: ["pending", "failed"],
        history: APPROVAL_FAILED,
      },
      {
        name: "the user rejected",
        sequence: [...start.slice(0, 2), events.rejected, events.cut],
        shown: ["pending", "failed"],
        history: REJECTED,
      },
      {
        name: "approved, before in_progress",
        sequence: [...start.slice(0, 3), events.cut],
        shown: ["pending", "cancelled"],
        history: NOT_RUN,
      },
      {
        name: "after in_progress, before the request reached the server",
        sequence: [...start.slice(0, 4), events.cut],
        shown: ["pending", "in_progress", "cancelled"],
        history: NOT_RUN,
      },
      {
        name: "the host failed before the request reached the server",
        sequence: [...start.slice(0, 4), events.server_failed, events.cut],
        shown: ["pending", "in_progress", "failed"],
        history: "Error: The server crashed.",
      },
      {
        name: "while the tool runs",
        sequence: [...start.slice(0, 5), events.cut],
        shown: ["pending", "in_progress", "cancelled"],
        history: INTERRUPTED,
      },
      {
        name: "right after the result, before its status was accepted",
        sequence: [...start, events.cut],
        // The first terminal send never arrives; the cut sends the same status again.
        hostTakes: (send) => send > 0,
        shown: ["pending", "in_progress", "completed"],
        history: "Extruded body b1.",
      },
      {
        name: "right after the status was accepted",
        sequence: [...start, events.cut],
        shown: ["pending", "in_progress", "completed"],
        history: "Extruded body b1.",
      },
      {
        name: "the server failed",
        sequence: [...start.slice(0, 5), events.server_failed, events.cut],
        shown: ["pending", "in_progress", "failed"],
        history: "Error: The server crashed.",
      },
      {
        name: "the host is gone",
        sequence: [...start, events.cut],
        hostTakes: () => false,
        shown: ["pending", "in_progress"],
        history: "Extruded body b1.",
      },
    ];
    for (const { name, sequence, hostTakes, shown, history } of cases) {
      const played = play(sequence, hostTakes ?? always);
      assert.deepStrictEqual(played.shown, shown, name);
      assert.deepStrictEqual(played.history, [history], name);
      // A second cut (the turn's own cleanup after the call's) adds nothing.
      const again = toolCallTransition(played.state, events.cut);
      assert.isUndefined(again.record, name);
      if (played.state.tag === "settled") assert.isUndefined(again.send, name);
    }
  });
});

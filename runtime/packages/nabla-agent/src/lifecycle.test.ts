import { assert, describe, it } from "@effect/vitest";

import {
  EVENT_TAGS,
  type EventTag,
  makeLifecycle,
  type SessionCommand,
  type SessionEvent,
  type SessionState,
  STATE_TAGS,
  type StateTag,
  type Ticket,
  type TurnOutcome,
} from "./lifecycle.ts";

type State = SessionState<string, string>;
type Event = SessionEvent<string, string>;
type Command = SessionCommand<string, string>;

const { table, transition } = makeLifecycle<string, string>();

const ticket = (arrival: number, cancelled = false): Ticket => ({
  arrival,
  cancelled,
  prompt: [{ type: "text", text: `prompt ${arrival}` }],
});
const ended: TurnOutcome = { stopReason: "end_turn" };

const running = (overrides: Partial<Extract<State, { tag: "running" }>> = {}): State => ({
  tag: "running",
  session: "s",
  turn: ticket(5),
  cancelRequested: false,
  closing: undefined,
  ...overrides,
});
const saving = (overrides: Partial<Extract<State, { tag: "saving" }>> = {}): State => ({
  tag: "saving",
  session: "s",
  turn: ticket(5),
  outcome: ended,
  closing: undefined,
  ...overrides,
});

const states: Record<StateTag, State> = {
  closed: { tag: "closed" },
  opening: { tag: "opening", request: "opening" },
  idle: { tag: "idle", session: "s" },
  running: running(),
  saving: saving(),
};

const events: Record<EventTag, Event> = {
  open: { tag: "open", request: "r", sameSetup: false },
  opened: { tag: "opened", session: "s2" },
  open_failed: { tag: "open_failed", timedOut: false },
  prompt: { tag: "prompt", request: "r", ticket: ticket(9) },
  // After prompt 5, the running turn's, and before prompt 9.
  cancel: { tag: "cancel", before: 8 },
  body_ended: { tag: "body_ended", arrival: 5, outcome: ended },
  save_ended: { tag: "save_ended", arrival: 5, saved: true },
  set_model: { tag: "set_model", request: "r" },
  close: { tag: "close", request: "r" },
};

const tags = (commands: ReadonlyArray<Command>) => commands.map((command) => command.tag);

/** Follows `sequence` from `state`, returning the last state and every command in order. */
const follow = (state: State, sequence: ReadonlyArray<Event>) => {
  const commands: Array<Command> = [];
  let current = state;
  for (const event of sequence) {
    const step = transition(current, event);
    current = step.state;
    commands.push(...step.commands);
  }
  return { state: current, commands };
};

describe("session lifecycle", () => {
  it("has one outcome for every state and event", () => {
    const impossible = "impossible";
    const same = [] as const;
    /** Next state and commands for the states and events above; every cell of the table. */
    const expected: Record<
      StateTag,
      Record<EventTag, typeof impossible | readonly [StateTag, ReadonlyArray<Command["tag"]>]>
    > = {
      closed: {
        open: ["opening", ["connect"]],
        opened: impossible,
        open_failed: impossible,
        prompt: ["closed", ["reply"]],
        cancel: ["closed", same],
        body_ended: impossible,
        save_ended: impossible,
        set_model: ["closed", ["reply"]],
        close: ["closed", ["reply"]],
      },
      opening: {
        open: impossible,
        opened: ["idle", same],
        open_failed: ["closed", same],
        prompt: impossible,
        cancel: impossible,
        body_ended: impossible,
        save_ended: impossible,
        set_model: impossible,
        close: impossible,
      },
      idle: {
        open: ["opening", ["connect"]],
        opened: impossible,
        open_failed: impossible,
        prompt: ["running", ["reply", "start_turn"]],
        cancel: ["idle", same],
        body_ended: impossible,
        save_ended: impossible,
        set_model: ["idle", ["set_model"]],
        close: ["closed", ["disconnect", "reply"]],
      },
      running: {
        open: ["running", ["reply"]],
        opened: impossible,
        open_failed: impossible,
        prompt: ["running", ["reply"]],
        cancel: ["running", ["interrupt_turn"]],
        body_ended: ["saving", ["save_turn"]],
        save_ended: impossible,
        set_model: ["running", ["set_model"]],
        close: ["running", ["reply", "interrupt_turn"]],
      },
      saving: {
        open: ["saving", ["reply"]],
        opened: impossible,
        open_failed: impossible,
        prompt: ["saving", ["reply"]],
        cancel: ["saving", same],
        body_ended: impossible,
        save_ended: ["idle", ["send_idle"]],
        set_model: ["saving", ["set_model"]],
        close: ["saving", ["reply"]],
      },
    };
    for (const state of STATE_TAGS) {
      for (const event of EVENT_TAGS) {
        const cell = `${state} x ${event}`;
        const step = transition(states[state], events[event]);
        const outcome = expected[state][event];
        if (outcome === impossible) {
          assert.strictEqual(table[state][event], "impossible", cell);
          assert.deepStrictEqual(step.state, states[state], cell);
          // Reported, and a request it carries is refused: no caller is left without an answer.
          const sent = events[event];
          assert.deepStrictEqual(
            step.commands,
            [
              { tag: "report_impossible", state, event },
              ...("request" in sent
                ? [{ tag: "reply", request: sent.request, refusal: "unexpected" } satisfies Command]
                : []),
            ],
            cell,
          );
          continue;
        }
        assert.notStrictEqual(table[state][event], "impossible", cell);
        assert.strictEqual(step.state.tag, outcome[0], cell);
        assert.deepStrictEqual(tags(step.commands), outcome[1], cell);
      }
    }
  });

  it("applies a cancel to the running turn when its prompt arrived before the cancel", () => {
    const state = running();
    const cancelled = transition(state, { tag: "cancel", before: 8 });
    assert.deepStrictEqual(cancelled, {
      state: running({ cancelRequested: true }),
      commands: [{ tag: "interrupt_turn", arrival: 5 }],
    });

    // A cancel that arrived before the running turn's prompt belongs to an earlier turn.
    assert.deepStrictEqual(transition(state, { tag: "cancel", before: 4 }), {
      state,
      commands: [],
    });
    // A turn is interrupted once, however many cancels reach it.
    assert.deepStrictEqual(transition(cancelled.state, { tag: "cancel", before: 8 }).commands, []);
    // Once the body has ended, a cancel changes nothing: the idle update says how it ended.
    assert.deepStrictEqual(transition(saving(), { tag: "cancel", before: 8 }), {
      state: saving(),
      commands: [],
    });
  });

  it("refuses a prompt until the turn before it sent its idle update", () => {
    const next: Event = { tag: "prompt", request: "next", ticket: ticket(9) };
    const refused: ReadonlyArray<Command> = [
      { tag: "reply", request: "next", refusal: "turn_active" },
    ];
    // While the body runs, and while the session is being saved after it.
    for (const state of [running(), running({ cancelRequested: true }), saving()]) {
      assert.deepStrictEqual(transition(state, next), { state, commands: refused });
    }

    // The idle update is the first command of the step that makes the session idle again, so
    // a prompt can only be accepted once the idle update before it is out.
    const { state, commands } = follow(running(), [
      { tag: "cancel", before: 8 },
      next,
      { tag: "body_ended", arrival: 5, outcome: { stopReason: "cancelled" } },
      next,
      { tag: "save_ended", arrival: 5, saved: false },
      next,
    ]);
    assert.deepStrictEqual(commands, [
      { tag: "interrupt_turn", arrival: 5 },
      ...refused,
      { tag: "save_turn", session: "s", arrival: 5 },
      ...refused,
      { tag: "send_idle", session: "s", outcome: { stopReason: "cancelled" }, saved: false },
      { tag: "reply", request: "next", refusal: undefined },
      { tag: "start_turn", session: "s", ticket: ticket(9) },
    ]);
    assert.deepStrictEqual(state, running({ turn: ticket(9) }));
  });

  it("keeps a resume with other settings out until the turn's idle update went out", () => {
    const other: Event = { tag: "open", request: "resume", sameSetup: false };
    for (const state of [running(), saving()]) {
      assert.deepStrictEqual(transition(state, other), {
        state,
        commands: [{ tag: "reply", request: "resume", refusal: "turn_running" }],
      });
      // The same settings change nothing, so that resume is answered at once.
      assert.deepStrictEqual(transition(state, { ...other, sameSetup: true }).commands, [
        { tag: "reply", request: "resume", refusal: undefined },
      ]);
    }
    assert.deepStrictEqual(transition({ tag: "idle", session: "s" }, other), {
      state: { tag: "opening", request: "resume" },
      commands: [{ tag: "connect", request: "resume", previous: "s" }],
    });
  });

  it("gives a prompt cancelled before it started its running and idle, and stays idle", () => {
    const idle: State = { tag: "idle", session: "s" };
    assert.deepStrictEqual(
      transition(idle, { tag: "prompt", request: "r", ticket: ticket(3, true) }),
      {
        state: idle,
        commands: [
          { tag: "reply", request: "r", refusal: undefined },
          { tag: "skip_turn", session: "s", ticket: ticket(3, true) },
        ],
      },
    );
  });

  it("answers a close at once, and disconnects after the last idle update", () => {
    const resume: Event = { tag: "open", request: "resume", sameSetup: false };
    const { state, commands } = follow(running(), [
      { tag: "close", request: "close" },
      { tag: "prompt", request: "late", ticket: ticket(11) },
      { tag: "close", request: "again" },
      { tag: "set_model", request: "model" },
      resume,
      { tag: "body_ended", arrival: 5, outcome: { stopReason: "cancelled" } },
      { tag: "save_ended", arrival: 5, saved: true },
    ]);
    assert.deepStrictEqual(commands, [
      { tag: "reply", request: "close", refusal: undefined },
      { tag: "interrupt_turn", arrival: 5 },
      // To the host the session is closed from the moment its close was answered.
      { tag: "reply", request: "late", refusal: "unknown_session" },
      { tag: "reply", request: "again", refusal: "unknown_session" },
      { tag: "reply", request: "model", refusal: "unknown_session" },
      { tag: "save_turn", session: "s", arrival: 5 },
      { tag: "send_idle", session: "s", outcome: { stopReason: "cancelled" }, saved: true },
      { tag: "disconnect", session: "s" },
      // A resume that arrived meanwhile is judged again now, as the request it is.
      { tag: "redeliver", requests: ["resume"] },
    ]);
    assert.deepStrictEqual(state, { tag: "closed" });

    // A close while the session is being saved interrupts nothing: the body has ended.
    assert.deepStrictEqual(
      tags(transition(saving(), { tag: "close", request: "close" }).commands),
      ["reply"],
    );
  });

  it("refuses what waited behind an open that passed its deadline", () => {
    const opening: State = { tag: "opening", request: "resume" };
    assert.deepStrictEqual(transition(opening, { tag: "open_failed", timedOut: true }), {
      state: { tag: "closed" },
      commands: [{ tag: "refuse_queued", refusal: "open_timed_out" }],
    });
    // An open that failed on its own leaves what waited to be handled against a closed session.
    assert.deepStrictEqual(transition(opening, { tag: "open_failed", timedOut: false }), {
      state: { tag: "closed" },
      commands: [],
    });
  });

  it("drops a body or save result that is not the running turn's", () => {
    assert.deepStrictEqual(
      transition(running(), { tag: "body_ended", arrival: 4, outcome: ended }).commands,
      [{ tag: "report_impossible", state: "running", event: "body_ended" }],
    );
    assert.deepStrictEqual(
      transition(saving(), { tag: "save_ended", arrival: 4, saved: true }).commands,
      [{ tag: "report_impossible", state: "saving", event: "save_ended" }],
    );
  });
});

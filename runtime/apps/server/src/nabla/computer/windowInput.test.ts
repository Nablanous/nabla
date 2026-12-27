import { assert, it } from "@effect/vitest";
import * as Effect from "effect/Effect";

import { finish } from "../finish.testkit.ts";
import { brief } from "./ComputerUse.testkit.ts";
import type { HandCall, HandResult } from "./windowHandProgram.ts";
import { CUT_SHORT, makeWindowInput } from "./windowInput.ts";
import { byHand, type DriverStep, type Step } from "./windowSteps.ts";

const WINDOW = { id: 7, pid: 70 };
const FRAME = { x: 0, y: 0, w: 20, h: 20 };
const tap = (otherwise?: ReadonlyArray<Step>) =>
  byHand({ hand: "click", args: { frame: FRAME } }, otherwise);
const press = (index: number): DriverStep => ({ click: { element_token: `s1:${index}` } });

type Failure = { readonly index: number; readonly code: string; readonly message: string };

/** The input of a window whose driver and hand answer as they are told to. */
const setUp = (answers: {
  readonly hand?: (call: HandCall, turn: number) => HandResult | undefined;
  /** Why a step of a request fails. */
  readonly driver?: (turn: number) => Failure | undefined;
  readonly says?: string;
  /** Nabla's own windows. */
  readonly own?: ReadonlyArray<number>;
}) => {
  const done: Array<string> = [];
  let handTurns = 0;
  let driverTurns = 0;
  const input = makeWindowInput<never>({
    session: "agent",
    ownWindows: () => answers.own ?? [],
    appOf: (window) => (window === 5 ? "Zoom" : undefined),
    hand: {
      warm: Effect.void,
      stop: Effect.void,
      use: ({ id }, step) =>
        Effect.sync(() => {
          done.push(id === WINDOW.id ? brief(step) : `${brief(step)} in ${id}`);
          return answers.hand?.(step, handTurns++) ?? { ok: true };
        }),
    },
    call: (_tool, args) =>
      Effect.sync(() => {
        const steps = args.steps as ReadonlyArray<DriverStep>;
        done.push(steps.map(brief).join(" + "));
        const failure = answers.driver?.(driverTurns++);
        const message = answers.says;
        return {
          run: 1,
          pid: 1,
          text: failure?.message ?? "",
          isError: failure !== undefined,
          image: undefined,
          structured: {
            ok: failure === undefined,
            steps: [
              failure === undefined ? { index: 0, ok: true, message } : { ...failure, ok: false },
            ],
          },
        };
      }),
  });
  /** Each step belongs to an action of its own, unless `owners` says otherwise. */
  const run = (steps: ReadonlyArray<Step>, owners = steps.map((_, index) => index)) =>
    finish(input.run(WINDOW, { steps, owners, end: (owners.at(-1) ?? -1) + 1 }));
  return { done, input, run };
};
const no = (code: NonNullable<HandResult["code"]>): HandResult => ({ ok: false, code });

it.effect("sends what the driver does between two steps of the hand in one request", () =>
  Effect.gen(function* () {
    const { done, run } = setUp({});
    const sent = yield* run([press(1), press(2), ...tap(), press(3)]);
    assert.deepStrictEqual(sent, { end: 4, broken: undefined, isBusy: false, isInMenu: false });
    assert.deepStrictEqual(done, ["click s1:1 + click s1:2", "~click 10,10", "click s1:3"]);
  }),
);

it.effect("does something else where the hand finds nothing, and stops where it is refused", () =>
  Effect.gen(function* () {
    const other = setUp({ hand: () => no("nothing") });
    assert.isUndefined((yield* other.run([...tap([press(1), press(2)]), press(3)])).broken);
    assert.deepStrictEqual(other.done, [
      "~click 10,10 else click s1:1; click s1:2",
      "click s1:1 + click s1:2 + click s1:3",
    ]);

    const none = setUp({ hand: () => no("nothing") });
    const { broken } = yield* none.run([...tap(), press(1)]);
    assert.deepStrictEqual(broken, { owner: 0, code: "nothing", text: "" });

    const off = setUp({ hand: () => no("element_disabled") });
    const stopped = yield* off.run([press(1), ...tap([press(2)]), press(3)]);
    assert.strictEqual(stopped.broken?.owner, 1);
    assert.strictEqual(stopped.broken?.code, "element_disabled");
    assert.deepStrictEqual(off.done, ["click s1:1", "~click 10,10 else click s1:2"]);
  }),
);

it.effect("goes on where only the tidying up fails, as what a step was for is done already", () =>
  Effect.gen(function* () {
    const hand = setUp({ hand: () => no("app_unresponsive") });
    const close = byHand({ hand: "drop", args: { frame: FRAME, close: true } });
    const sent = yield* hand.run([...byHand({ hand: "toEnd", args: {} }), ...close, press(1)]);
    assert.isUndefined(sent.broken);
    assert.deepStrictEqual(hand.done, ["~toEnd", "~drop 10,10 close", "click s1:1"]);
    const open = yield* hand.run([...byHand({ hand: "drop", args: { frame: FRAME } }), press(1)]);
    assert.strictEqual(open.broken?.code, "app_unresponsive");

    // The list of a box in a page stays open after its value was set.
    const page = setUp({
      driver: (turn) =>
        turn === 0 ? { index: 1, code: "element_disabled", message: "Refused." } : undefined,
    });
    const set: DriverStep = { set_value: { element_token: "s1:0", value: "Red" } };
    assert.isUndefined((yield* page.run([set, press(1), press(2)], [0, 0, 1])).broken);
    assert.deepStrictEqual(page.done, [
      "set_value s1:0 Red + click s1:1 + click s1:2",
      "click s1:2",
    ]);
  }),
);

it.effect("shows a window that others cover once for an action, and puts it back", () =>
  Effect.gen(function* () {
    let isCovered = true;
    const { done, input, run } = setUp({
      hand: ({ hand }) => {
        if (hand !== "show") return isCovered ? no("background_occluded") : undefined;
        isCovered = false;
        return { ok: true, under: [3, 4] };
      },
    });
    assert.isUndefined((yield* run([...tap(), ...tap()])).broken);
    assert.deepStrictEqual(done, ["~click 10,10", "~show 10,10", "~click 10,10", "~click 10,10"]);
    done.length = 0;
    yield* finish(input.putBack);
    assert.deepStrictEqual(done, ["~hide 3,4"]);
    // It is where it was, so there is nothing more to put back.
    yield* finish(input.putBack);
    assert.strictEqual(done.length, 1);

    const stuck = setUp({ hand: () => no("background_occluded") });
    const { broken } = yield* stuck.run(tap());
    assert.strictEqual(broken?.code, "background_occluded");
    assert.deepStrictEqual(stuck.done, ["~click 10,10", "~show 10,10"]);

    const pinned = setUp({ hand: () => ({ ...no("background_occluded"), over: 5 }) });
    const { broken: held } = yield* pinned.run(tap());
    assert.deepStrictEqual(held, { owner: 0, code: "covered_by", text: "Zoom" });

    const talk = setUp({
      hand: ({ hand }) => no(hand === "show" ? "screen_in_use" : "background_occluded"),
    });
    assert.strictEqual((yield* talk.run(tap())).broken?.code, "screen_in_use");
  }),
);

it.effect("lets the hand move Nabla's own windows out of the way", () =>
  Effect.gen(function* () {
    const shows: Array<HandCall> = [];
    const { input, run } = setUp({
      hand: (step, turn) => {
        if (step.hand === "show") shows.push(step);
        return turn === 0 ? no("background_occluded") : undefined;
      },
      own: [9],
    });
    assert.isUndefined((yield* run(tap())).broken);
    yield* finish(input.uncover(WINDOW));
    assert.deepStrictEqual(shows, [
      { hand: "show", args: { at: FRAME, aside: [9] } },
      { hand: "show", args: { aside: [9] } },
    ]);
  }),
);

it.effect("puts windows back in the turn opposite to the one they were shown in", () =>
  Effect.gen(function* () {
    const { done, input } = setUp({
      hand: ({ hand }) => (hand === "show" ? { ok: true, under: [1] } : undefined),
    });
    yield* finish(input.show(WINDOW));
    yield* finish(input.show({ id: 8, pid: 70 }));
    done.length = 0;
    yield* finish(input.putBack);
    assert.deepStrictEqual(done, ["~hide 1 in 8", "~hide 1"]);
  }),
);

it.effect("shows a page for the driver too, and asks no more of one that stays covered", () =>
  Effect.gen(function* () {
    const occluded = { index: 1, code: "background_occluded", message: "Fully occluded." };
    const page = setUp({
      driver: (turn) => (turn === 0 ? occluded : undefined),
      hand: () => ({ ok: true, under: [1] }),
    });
    assert.isUndefined((yield* page.run([press(1), press(2)])).broken);
    assert.deepStrictEqual(page.done, ["click s1:1 + click s1:2", "~show", "click s1:2"]);

    const { done, input } = setUp({ hand: () => no("background_occluded") });
    yield* finish(input.uncover(WINDOW));
    yield* finish(input.uncover(WINDOW));
    assert.deepStrictEqual(done, ["~show"]);
    yield* finish(input.putBack);
    yield* finish(input.uncover(WINDOW));
    assert.deepStrictEqual(done, ["~show", "~show"]);
  }),
);

it.effect("counts a press that was broken off as done, and no other step", () =>
  Effect.gen(function* () {
    const message = "input interrupted: desktop changed after target validation";
    assert.match(message, CUT_SHORT);
    const cut = (index: number) =>
      setUp({ driver: (turn) => (turn === 0 ? { index, code: "action", message } : undefined) });
    const pressed = cut(0);
    // What comes after it was planned for a window that may be another one now.
    const sent = yield* pressed.run([press(1), press(2), press(3)], [0, 0, 1]);
    assert.deepStrictEqual(sent, { end: 1, broken: undefined, isBusy: false, isInMenu: false });
    assert.deepStrictEqual(pressed.done, ["click s1:1 + click s1:2 + click s1:3", "click s1:2"]);

    const typed = cut(1);
    const { broken } = yield* typed.run([press(1), { type_text: { text: "a" } }]);
    assert.strictEqual(broken?.owner, 1);
    assert.strictEqual(typed.done.length, 1);
  }),
);

it.effect("goes on after a press that opened a menu, and tells of an app that is busy", () =>
  Effect.gen(function* () {
    const message = "input interrupted: target opened a menu";
    const menu = setUp({
      driver: (turn) => (turn === 0 ? { index: 0, code: "action", message } : undefined),
    });
    const sent = yield* menu.run([press(1), press(2)]);
    assert.deepStrictEqual(sent, { end: 2, broken: undefined, isBusy: false, isInMenu: true });
    assert.deepStrictEqual(menu.done, ["click s1:1 + click s1:2", "click s1:2"]);

    const busy = setUp({ says: "The app's handler had not returned after 4s." });
    assert.isTrue((yield* busy.run([press(1)])).isBusy);
  }),
);

it.effect("says in plain words what is wrong with a single step", () =>
  Effect.gen(function* () {
    const { input } = setUp({ hand: () => no("keyboard_kept") });
    assert.match(
      (yield* finish(input.runOne(WINDOW, tap()))) ?? "",
      /^did not run, as the app keeps the keyboard in another field\./u,
    );
    const fine = setUp({});
    assert.isUndefined(yield* finish(fine.input.runOne(WINDOW, tap())));
  }),
);

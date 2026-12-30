import * as Effect from "effect/Effect";

import type { DriverReply } from "./ComputerDriver.ts";
import { stepsReportOf } from "./driverReplies.ts";
import type { WindowHand } from "./windowHand.ts";
import type { HandFrame, HandResult } from "./windowHandProgram.ts";
import { problemOf } from "./windowProblems.ts";
import { type HandStep, isByHand, onlyTidiesUp, type Step, type StepBatch } from "./windowSteps.ts";

interface Target {
  readonly id: number;
  readonly pid: number;
}

export interface WindowInputOptions<E> {
  readonly hand: WindowHand;
  /** Keeps what the driver remembers for one agent apart from the others. */
  readonly session: string;
  readonly call: (
    tool: string,
    args: Readonly<Record<string, unknown>>,
    timeout?: string,
  ) => Effect.Effect<DriverReply, E>;
  /** Nabla's own windows. One that is always in front of the others makes room for a step. */
  readonly ownWindows: () => ReadonlyArray<number>;
  /** The name of the app that a window belongs to. */
  readonly appOf: (window: number) => string | undefined;
}

export interface Sent {
  /** The first action that did not run. */
  readonly end: number;
  /** Why the action at `owner` did not work. */
  readonly broken:
    | { readonly owner: number; readonly code: string; readonly text: string }
    | undefined;
  /** Permission changed between inputs. Do not retry this action. */
  readonly stopped?: string;
  /** The app was not done with a step after seconds. */
  readonly isBusy: boolean;
  /** A step of the driver opened a menu that Windows draws. */
  readonly isInMenu: boolean;
}

const BATCH_TIMEOUT = "65 seconds";
/** How long a page takes to draw itself once its window shows again. */
const PAGE_WAIT_MS = 120;
/**
 * The app moved, opened or closed something while a step was under way, or the person went to
 * another window. The driver then sends nothing more. The number is Windows' for a window gone.
 */
export const CUT_SHORT =
  /input interrupted: (?:desktop changed|focus moved|target closed|target opened a modal)|0x80070578/iu;

const frameOf = (step: HandStep): HandFrame | undefined => {
  switch (step.hand) {
    case "choose":
    case "click":
    case "drop":
    case "enter":
      return step.args.frame;
    case "keys":
    case "type":
      return step.args.into?.frame;
    default:
      return undefined;
  }
};

/** Gives the steps of a plan to the driver and to the hand, and shows a window where that takes it. */
export const makeWindowInput = <E>(options: WindowInputOptions<E>) => {
  const { appOf, call, hand, ownWindows, session } = options;
  /** The windows that were shown for a step, each with those that were in front of it. */
  const shown = new Map<Target, ReadonlyArray<number>>();
  /** Those that something always in front covers all of. */
  const covered = new Set<Target>();

  /** Brings a window in front of those that cover it, or back when it is minimised. */
  const show = Effect.fn("WindowInput.show")(function* (view: Target, at?: HandFrame) {
    const aside = ownWindows();
    const args = { ...(at && { at }), ...(aside.length > 0 && { aside }) };
    const result = yield* hand.use(view, { hand: "show", args });
    const { under = [] } = result;
    if (under.length > 0 && !shown.has(view)) shown.set(view, under);
    return result;
  });

  /** Why a window could not be shown, when something that is always in front is to blame. */
  const blockOf = (result: HandResult | undefined) => {
    const app = result?.over === undefined ? undefined : appOf(result.over);
    return app === undefined ? undefined : { code: "covered_by", text: app };
  };

  /** A page is only drawn and listed while some of its window shows. */
  const uncover = Effect.fn("WindowInput.uncover")(function* (view: Target) {
    if (covered.has(view)) return;
    const { ok, under } = yield* show(view);
    if (!ok) covered.add(view);
    else if (under !== undefined) yield* Effect.sleep(PAGE_WAIT_MS);
  });

  /** Puts these windows back where they were, once a call of the agent is over. */
  const putBack = Effect.suspend(() => {
    const raised = [...shown].toReversed();
    shown.clear();
    covered.clear();
    return Effect.forEach(
      raised,
      ([view, under]) => hand.use(view, { hand: "hide", args: { under } }),
      { discard: true },
    );
  });

  /** Runs steps in order and stops at the first that does not work. */
  const run = Effect.fn("WindowInput.run")(function* (
    view: Target,
    batch: Pick<StepBatch, "steps" | "owners" | "end">,
    refusal?: () => string | undefined,
  ) {
    const steps = [...batch.steps];
    const owners = [...batch.owners];
    let { end } = batch;
    let isBusy = false;
    let isInMenu = false;
    /** The action that the window was shown for. */
    let shownFor: number | undefined;
    let at = 0;
    /** Whether a step that was kept off by other windows is worth another try. */
    const showFor = Effect.fnUntraced(function* (owner: number, frame?: HandFrame) {
      if (shownFor === owner) return undefined;
      shownFor = owner;
      return yield* show(view, frame);
    });
    const sent = (broken?: Sent["broken"]): Sent => ({ end, broken, isBusy, isInMenu });

    while (at < steps.length) {
      const step = steps[at]!;
      const owner = owners[at]!;
      const reason = refusal?.();
      if (reason !== undefined) return { ...sent(), end: owner, stopped: reason };
      if (isByHand(step)) {
        const { ok, code = "nothing", names = [] }: HandResult = yield* hand.use(view, step);
        if (ok) at += 1;
        else if (code === "nothing" && step.otherwise !== undefined) {
          steps.splice(at, 1, ...step.otherwise);
          owners.splice(at, 1, ...step.otherwise.map(() => owner));
        } else if (onlyTidiesUp({ steps, owners }, at)) at += 1;
        else {
          const again =
            code === "background_occluded" ? yield* showFor(owner, frameOf(step)) : undefined;
          if (again?.ok !== true) {
            const said = { code: again?.code ?? code, text: names.join("\n") };
            return sent({ owner, ...said, ...blockOf(again) });
          }
        }
        continue;
      }

      // The driver cannot recall a request. Keep the steps of one action together.
      const next = steps.findIndex(
        (other, index) =>
          index > at && (isByHand(other) || (refusal !== undefined && owners[index] !== owner)),
      );
      const part = steps.slice(at, next < 0 ? undefined : next);
      const reply = yield* call(
        "run_steps",
        {
          pid: view.pid,
          window_id: view.id,
          session,
          steps: part,
          foreground_fallback: true,
        },
        BATCH_TIMEOUT,
      );
      const { steps: told = [] } = stepsReportOf(reply.structured);
      isBusy ||= told.some(({ message }) => /had not returned/iu.test(message ?? ""));
      const failed = told.find((entry) => entry.ok === false);
      if (failed === undefined && !reply.isError) {
        at += part.length;
        continue;
      }
      const stopped = at + (failed?.index ?? 0);
      const text = failed?.message ?? reply.text;
      const code = failed?.code ?? "";
      const stoppedFor = owners[stopped] ?? owner;
      // A press that opened a menu did what it should, and the driver stops there to say so.
      const opened = /target opened a menu/iu.test(text);
      isInMenu ||= opened;
      if (opened || onlyTidiesUp({ steps, owners }, stopped)) {
        at = stopped + 1;
      } else if (CUT_SHORT.test(text) && "click" in (steps[stopped] ?? {})) {
        // It is through by the time the driver says so, and sent again it would count twice.
        at = stopped + 1;
        steps.length = owners.lastIndexOf(stoppedFor) + 1;
        end = stoppedFor + 1;
      } else {
        const isCovered = code === "background_occluded" || text.includes("background_occluded");
        const again = isCovered ? yield* showFor(stoppedFor) : undefined;
        if (again?.ok !== true) {
          return sent({ owner: stoppedFor, code, text, ...blockOf(again) });
        }
        yield* Effect.sleep(PAGE_WAIT_MS);
        at = stopped;
      }
    }
    return sent();
  });

  /** Runs the steps of one action, and says what is wrong when they do not work. */
  const runOne = (view: Target, steps: ReadonlyArray<Step>) =>
    run(view, { steps, owners: steps.map(() => 0), end: 1 }).pipe(
      Effect.map(({ broken }) => broken && problemOf(broken.code, broken.text)),
    );

  return { show, uncover, putBack, run, runOne };
};
export type WindowInput<E> = ReturnType<typeof makeWindowInput<E>>;

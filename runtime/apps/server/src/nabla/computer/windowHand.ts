// @effect-diagnostics nodeBuiltinImport:off - finds the native module for a process of its own.
import * as NodeModule from "node:module";

import * as HostProcess from "@nabla-engine/shared/HostProcess";
import type * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";

import { makeToolProcess } from "./ComputerDriver.ts";
import {
  type HandCall,
  type HandResult,
  loadHand,
  makeHand,
  serveHand,
} from "./windowHandProgram.ts";

/**
 * Presses and types where the driver's own ways do not get through or go unnoticed by the app: in
 * windows behind others, and in fields whose app only takes what is in them when they are left.
 */
export interface WindowHand {
  /** Starts it ahead of the first step. */
  readonly warm: Effect.Effect<void>;
  readonly use: (
    window: { readonly id: number; readonly pid: number },
    call: HandCall,
  ) => Effect.Effect<HandResult>;
  readonly stop: Effect.Effect<void>;
}

/** The steps wait a few seconds at most for an app that hangs, some of them more than once. */
const STEP_TIMEOUT = "20 seconds";

const nodeRequire = NodeModule.createRequire(import.meta.url);

/** Inline, as a bundle has no file for it. */
const handCode = () => {
  const ffi = JSON.stringify(nodeRequire.resolve("ffi-rs"));
  return `(${serveHand})(${makeHand},require(${ffi}))`;
};

/**
 * It runs in a process of its own, as Windows lends the keyboard of another app to a thread, and
 * waits for apps that are busy.
 */
export const makeWindowHand = Effect.fn("WindowHand.make")(function* (options: {
  readonly home: string;
  readonly idleTimeToLive?: Duration.Input;
}) {
  const process = yield* makeToolProcess({
    ...options,
    title: "The hand for other windows",
    executable: HostProcess.ExecutablePath,
    args: ["-e", `(${loadHand})()`],
    code: handCode,
    environment: { ELECTRON_RUN_AS_NODE: "1" },
  });

  const use: WindowHand["use"] = Effect.fn("WindowHand.use")(function* (window, { hand, args }) {
    yield* Effect.annotateCurrentSpan({ "computer.hand": hand });
    const run = process.call(hand, { ...args, window: window.id, pid: window.pid }, STEP_TIMEOUT);
    return yield* Effect.uninterruptibleMask((restore) =>
      restore(process.start).pipe(
        Effect.matchEffect({
          onFailure: (cause) =>
            Effect.logWarning("Could not start what presses and types in windows.", { cause }).pipe(
              Effect.as<HandResult>({ ok: false, code: "hand_missing" }),
            ),
          // Broken off in the middle, it would leave the keys held that it holds in the app.
          onSuccess: () =>
            run.pipe(
              Effect.map(({ structured }) => structured as HandResult),
              Effect.orElseSucceed((): HandResult => ({ ok: false, code: "app_unresponsive" })),
            ),
        }),
      ),
    );
  });

  return {
    warm: Effect.ignore(process.start),
    use,
    stop: process.stop,
  } satisfies WindowHand;
});

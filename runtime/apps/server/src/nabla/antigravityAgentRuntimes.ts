import * as Effect from "effect/Effect";

import type { AntigravityAuth } from "../provider/AntigravityAuth.ts";

/**
 * A runtime of a Nabla agent belongs to the chat that opened it, as with Claude and Codex. An agent
 * that a person moves or renames gets a new provider instance (Nabla D848), and the turn it is in
 * ends where it began. Nobody signs in on such an instance, so it has no reason to stop one.
 */
export const runInItsChat: AntigravityAuth["withProcess"] = (_stop, task) => task;

const held = new Map<string, number>();

/** Holds the temp folder of an instance's runtimes for as long as the scope lives. */
export const holdRuntimeTemp = (directory: string) =>
  Effect.acquireRelease(
    Effect.sync(() => {
      held.set(directory, (held.get(directory) ?? 0) + 1);
    }),
    () =>
      Effect.sync(() => {
        const left = (held.get(directory) ?? 1) - 1;
        if (left > 0) held.set(directory, left);
        else held.delete(directory);
      }),
  );

/** Whether a runtime still works in there, so the instance made next must not sweep it. */
export const isRuntimeTempHeld = (directory: string) => Effect.sync(() => held.has(directory));

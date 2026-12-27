import * as Effect from "effect/Effect";
import { Flag } from "effect/cli";

/** `serve --exit-on-stdin-eof` (interface section 3). */
export const exitOnStdinEofFlag = Flag.Boolean("exit-on-stdin-eof").pipe(
  Flag.withDescription(
    "Stop the server, as on SIGTERM, when its standard input closes. A supervisor that starts it keeps the other end of a pipe open.",
  ),
  Flag.withDefault(false),
);

const awaitInputEnd = (input: NodeJS.ReadableStream) =>
  Effect.callback<void>((resume) => {
    const { readableEnded, destroyed } = input as Partial<{
      readableEnded: boolean;
      destroyed: boolean;
    }>;
    if (readableEnded === true || destroyed === true) {
      resume(Effect.void);
      return;
    }
    const drop = () => {};
    const detach = () => {
      input.off("data", drop);
      input.off("end", ended);
      input.off("close", ended);
      input.off("error", ended);
      input.pause();
    };
    function ended() {
      detach();
      resume(Effect.void);
    }
    // Flowing mode: the end only arrives once what was written is read, and nothing is kept.
    input.on("data", drop);
    input.on("end", ended);
    input.on("close", ended);
    input.on("error", ended);
    input.resume();
    return Effect.sync(detach);
  });

/**
 * With the flag, the server runs only while `input` is open: its end interrupts the server like
 * SIGTERM, so the server's finalizers run before the process exits.
 */
export const endWithInput =
  (enabled: boolean, input: NodeJS.ReadableStream = process.stdin) =>
  <A, E, R>(server: Effect.Effect<A, E, R>): Effect.Effect<A, E, R> =>
    enabled
      ? Effect.raceFirst(
          server,
          awaitInputEnd(input).pipe(
            Effect.andThen(Effect.logWarning("standard input closed; shutting down the server")),
            Effect.andThen(Effect.interrupt),
          ),
        )
      : server;

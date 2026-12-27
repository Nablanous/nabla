import * as Effect from "effect/Effect";

/** The agent's turn that called a tool, for tools that work for a while. */
export interface CallingTurn {
  /** In Plan mode an agent looks and changes nothing. */
  readonly readOnly: boolean;
  /** Whether that turn still runs. The person's Stop ends it. */
  readonly isRunning: Effect.Effect<boolean>;
}

export const LOOKS_ONLY = "Plan mode only looks at what is there.";

const STOP_POLL = "400 millis";

/** Gives work up once the person stops the turn that asked for it. */
export const whileRunning =
  <Stopped>({ isRunning }: CallingTurn, stopped: () => Effect.Effect<never, Stopped>) =>
  <A, E, R>(work: Effect.Effect<A, E, R>): Effect.Effect<A, E | Stopped, R> =>
    work.pipe(
      Effect.raceFirst(
        isRunning.pipe(
          Effect.flatMap((running) => (running ? Effect.sleep(STOP_POLL) : stopped())),
          Effect.forever,
        ),
      ),
    );

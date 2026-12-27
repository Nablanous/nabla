import * as HostProcess from "@nabla-engine/shared/HostProcess";
import type * as Cause from "effect/Cause";
import * as Deferred from "effect/Deferred";
import type * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as FileSystem from "effect/FileSystem";
import * as Predicate from "effect/Predicate";
import * as Queue from "effect/Queue";
import * as RcRef from "effect/RcRef";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";
import * as Stream from "effect/Stream";
import { ChildProcess, ChildProcessSpawner } from "effect/process";

import { withoutProgramLookupSwitch } from "../programLookup.ts";

export class ComputerDriverError extends Schema.TaggedError<ComputerDriverError>()(
  "ComputerDriverError",
  { detail: Schema.String, cause: Schema.optional(Schema.Defect()) },
) {
  override get message(): string {
    return this.detail;
  }
}

export interface DriverReply {
  readonly text: string;
  readonly isError: boolean;
  readonly structured: unknown;
  readonly image: { readonly mimeType: string; readonly data: string } | undefined;
  /** Counts the driver's starts. What it knew about windows is gone once this moves on. */
  readonly run: number;
  /** The process that answered. */
  readonly pid: number;
}

export interface ComputerDriver<E> {
  readonly call: (
    tool: string,
    args: Readonly<Record<string, unknown>>,
    timeout?: Duration.Input,
  ) => Effect.Effect<DriverReply, ComputerDriverError | E>;
  /** Ends the process. The next call starts it again. */
  readonly stop: Effect.Effect<void>;
}

export interface ComputerDriverOptions<E> {
  readonly executable: Effect.Effect<string, E>;
  /** Where the driver keeps its own settings, apart from one the person may have installed. */
  readonly home: string;
  readonly idleTimeToLive?: Duration.Input;
}

/** A program that takes requests like the driver, one JSON message a line. */
export interface ToolProcess<E> extends ComputerDriver<E> {
  /** Starts it ahead of the first call. */
  readonly start: Effect.Effect<void, ComputerDriverError | E>;
}

export interface ToolProcessOptions<E> extends ComputerDriverOptions<E> {
  /** What it is called where it fails. */
  readonly title: string;
  readonly args: ReadonlyArray<string>;
  /** What it reads as the first line of its input, before any request. */
  readonly code?: () => string;
  /** Its own variables, beside the ones of the person. */
  readonly environment: Readonly<Record<string, string>>;
}

// `--direct` keeps it one process that ends with its input, and `--legacy-mcp` answers `initialize`.
const ARGS = ["mcp", "--direct", "--embedded", "--legacy-mcp"];
const START_TIMEOUT = "30 seconds";
const CALL_TIMEOUT = "30 seconds";

/** The driver opens apps, and those inherit its environment, so Nabla's own variables stay out. */
const personsEnvironment = (base: NodeJS.ProcessEnv): Record<string, string> => {
  const env: Record<string, string> = {};
  for (const [name, value] of Object.entries(withoutProgramLookupSwitch(base))) {
    if (value === undefined || /^(?:NABLA|ELECTRON|VITE|CUA)_/iu.test(name)) continue;
    env[name] = value;
  }
  return env;
};

const encodeMessage = Schema.encodeUnknownSync(Schema.fromJsonString(Schema.Unknown));
const decodeMessage = Schema.decodeUnknownOption(Schema.fromJsonString(Schema.Unknown));

const isImage = (
  part: unknown,
): part is { readonly type: "image"; readonly data: string; readonly mimeType: string } =>
  Predicate.isObject(part) &&
  part.type === "image" &&
  typeof part.data === "string" &&
  typeof part.mimeType === "string";

const readReply = (
  result: unknown,
  { run, pid }: Pick<DriverReply, "run" | "pid">,
): DriverReply => {
  const fields = Predicate.isObject(result) ? result : {};
  const content: ReadonlyArray<unknown> = Array.isArray(fields.content) ? fields.content : [];
  const image = content.find(isImage);
  return {
    text: content
      .flatMap((part) =>
        Predicate.isObject(part) && part.type === "text" && typeof part.text === "string"
          ? [part.text]
          : [],
      )
      .join("\n"),
    isError: fields.isError === true,
    structured: fields.structuredContent,
    image: image === undefined ? undefined : { mimeType: image.mimeType, data: image.data },
    run,
    pid,
  };
};

/**
 * One process, started by the first call and ended after a while without any. It answers one
 * request at a time and ignores cancellation, so a call that is interrupted or takes too long ends
 * the process: that is also what makes Stop take effect at once.
 */
export const makeToolProcess = Effect.fn("ComputerDriver.make")(function* <E>(
  options: ToolProcessOptions<E>,
) {
  const { title } = options;
  const fs = yield* FileSystem.FileSystem;
  const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
  const baseEnvironment = yield* HostProcess.Environment;
  let starts = 0;

  const start = Effect.gen(function* () {
    const program = yield* options.executable;
    const failed = (cause: unknown) =>
      new ComputerDriverError({ detail: `${title} did not start.`, cause });
    yield* fs
      .makeDirectory(options.home, { recursive: true })
      .pipe(Effect.mapError((cause) => failed(cause)));
    const code = yield* Effect.try({ try: () => options.code?.(), catch: failed });
    const child = yield* spawner
      .spawn(
        ChildProcess.make(program, options.args, {
          cwd: options.home,
          env: { ...personsEnvironment(baseEnvironment), ...options.environment },
          extendEnv: false,
          shell: false,
          detached: false,
          windowsHide: true,
        }),
      )
      .pipe(Effect.mapError((cause) => failed(cause)));
    // Ends this one process. The spawner's own way takes most of a second, and ends every process
    // whose parent once had this id.
    yield* Effect.addFinalizer(() =>
      child.isRunning.pipe(
        Effect.tap((running) =>
          Effect.sync(() => {
            if (running) globalThis.process.kill(child.pid);
          }),
        ),
        Effect.andThen(child.exitCode),
        Effect.timeoutOption("5 seconds"),
        Effect.ignoreCause,
      ),
    );

    const outgoing = yield* Queue.unbounded<string, Cause.Done<void>>();
    const waiting = new Map<number, Deferred.Deferred<unknown, ComputerDriverError>>();
    let ended: ComputerDriverError | undefined;
    let nextId = 1;
    let line: Array<string> = [];

    const settle = (text: string) =>
      Effect.suspend(() => {
        const message = decodeMessage(text);
        if (message._tag === "None" || !Predicate.isObject(message.value)) return Effect.void;
        const { id, result, error } = message.value;
        const waiter = typeof id === "number" ? waiting.get(id) : undefined;
        if (waiter === undefined) return Effect.void;
        return error === undefined
          ? Deferred.succeed(waiter, result)
          : Deferred.fail(
              waiter,
              new ComputerDriverError({
                detail:
                  Predicate.isObject(error) && typeof error.message === "string"
                    ? error.message
                    : `${title} refused the request.`,
              }),
            );
      });

    yield* Stream.fromQueue(outgoing).pipe(
      Stream.encodeText,
      Stream.run(child.stdin),
      Effect.ignoreCause,
      Effect.forkScoped,
    );
    yield* child.stderr.pipe(Stream.runDrain, Effect.ignoreCause, Effect.forkScoped);
    yield* child.stdout.pipe(
      Stream.decodeText(),
      Stream.runForEach((chunk) =>
        Effect.suspend(() => {
          const parts = chunk.split("\n");
          if (parts.length === 1) {
            line.push(chunk);
            return Effect.void;
          }
          const complete = [[...line, parts[0]].join(""), ...parts.slice(1, -1)];
          line = [parts.at(-1) ?? ""];
          return Effect.forEach(complete, settle, { discard: true });
        }),
      ),
      Effect.ignoreCause,
      Effect.andThen(
        Effect.suspend(() => {
          const stopped = new ComputerDriverError({ detail: `${title} stopped.` });
          ended = stopped;
          return Effect.forEach([...waiting.values()], (waiter) => Deferred.fail(waiter, stopped), {
            discard: true,
          });
        }),
      ),
      Effect.forkScoped,
    );

    const send = (message: Readonly<Record<string, unknown>>) =>
      Queue.offer(outgoing, `${encodeMessage({ jsonrpc: "2.0", ...message })}\n`);
    const request = Effect.fn("ComputerDriver.request")(function* (
      method: string,
      params: Readonly<Record<string, unknown>>,
    ) {
      if (ended !== undefined) return yield* ended;
      const id = nextId++;
      const reply = yield* Deferred.make<unknown, ComputerDriverError>();
      waiting.set(id, reply);
      yield* send({ id, method, params });
      return yield* Deferred.await(reply);
    });

    if (code !== undefined) yield* Queue.offer(outgoing, `${encodeMessage(code)}\n`);
    yield* request("initialize", {
      protocolVersion: "2025-06-18",
      capabilities: {},
      clientInfo: { name: "nabla-engine", version: "1" },
    }).pipe(
      Effect.timeoutOrElse({
        duration: START_TIMEOUT,
        orElse: () => Effect.fail(failed(undefined)),
      }),
    );
    yield* send({ method: "notifications/initialized" });
    starts += 1;
    return { run: starts, pid: child.pid, request, hasEnded: () => ended !== undefined };
  }).pipe(Effect.withSpan("ComputerDriver.start"));

  const process = yield* RcRef.make({
    acquire: start,
    idleTimeToLive: options.idleTimeToLive ?? "10 minutes",
  });
  const gate = yield* Semaphore.make(1);
  const live = Effect.gen(function* () {
    const running = yield* RcRef.get(process);
    if (!running.hasEnded()) return running;
    yield* RcRef.invalidate(process);
    return yield* RcRef.get(process);
  });

  const call: ComputerDriver<E>["call"] = Effect.fn("ComputerDriver.call")(
    function* (tool, args, timeout = CALL_TIMEOUT) {
      yield* Effect.annotateCurrentSpan({ "computer.tool": tool });
      const running = yield* live;
      const result = yield* running.request("tools/call", { name: tool, arguments: args }).pipe(
        Effect.timeoutOrElse({
          duration: timeout,
          orElse: () =>
            Effect.fail(new ComputerDriverError({ detail: "The app took too long to answer." })),
        }),
        Effect.onExit((exit) => (Exit.isSuccess(exit) ? Effect.void : RcRef.invalidate(process))),
      );
      return readReply(result, running);
    },
    Effect.scoped,
    gate.withPermit,
  );

  return {
    call,
    start: live.pipe(Effect.asVoid, Effect.scoped, gate.withPermit),
    stop: RcRef.invalidate(process),
  } satisfies ToolProcess<E>;
});

export const makeComputerDriver = <E>(options: ComputerDriverOptions<E>) =>
  makeToolProcess({
    ...options,
    title: "The computer use driver",
    args: ARGS,
    environment: {
      CUA_DRIVER_RS_TELEMETRY_ENABLED: "false",
      CUA_TELEMETRY_ENABLED: "false",
      CUA_DRIVER_RS_UPDATE_CHECK: "false",
      CUA_DRIVER_RS_HOME: options.home,
      CUA_DRIVER_EMBEDDED: "1",
    },
  });

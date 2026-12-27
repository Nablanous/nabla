import type * as Cause from "effect/Cause";
import * as SecureRandom from "effect/crypto/SecureRandom";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";

import * as AcpAgent from "@nabla-engine/effect-acp/agent";
import type * as AcpSchema from "@nabla-engine/effect-acp/schema";

import { isNablaErrorCode, NablaErrorCode, TurnCancelled, TurnFailure } from "../errors.ts";
import { type ModelCall, type ModelChannel, STREAM_DONE } from "./ModelChannel.ts";

/** ACP extension methods of the host model channel. The README is the wire contract. */
export const ModelChannelMethod = {
  start: "_nabla/model/start",
  data: "_nabla/model/data",
  end: "_nabla/model/end",
  cancel: "_nabla/model/cancel",
} as const;

const ChannelError = Schema.Struct({
  code: Schema.String,
  message: Schema.String,
  retryable: Schema.Boolean,
  status: Schema.optionalKey(Schema.Number),
});
type ChannelError = typeof ChannelError.Type;

const StartResponse = Schema.Struct({
  accepted: Schema.Boolean,
  error: Schema.optionalKey(ChannelError),
});
const decodeStartResponse = Schema.decodeUnknownEffect(StartResponse);

const DataNotification = Schema.Struct({
  callId: Schema.String,
  seq: Schema.Number,
  payloads: Schema.Array(Schema.String),
});

const EndNotification = Schema.Struct({
  callId: Schema.String,
  /**
   * `done`: the host read the provider's stream until it closed and saw it end in order. The
   * agent checks what reached it: `done` hands the decoder `[DONE]`, and a frame for the call
   * after its `end`, read before the `start` answer, fails it.
   */
  outcome: Schema.Literals(["done", "error", "cancelled"]),
  error: Schema.optionalKey(ChannelError),
});

const HostCapabilities = Schema.Struct({
  nabla: Schema.Struct({
    modelChannel: Schema.Struct({ protocols: Schema.Array(Schema.String) }),
  }),
});
const decodeHostCapabilities = Schema.decodeUnknownOption(HostCapabilities);

/** The host offers the channel in `initialize` as `capabilities._meta.nabla.modelChannel`. */
export const hostOffersModelChannel = (request: AcpSchema.InitializeRequest): boolean =>
  decodeHostCapabilities(request.capabilities?._meta).pipe(
    Option.exists((meta) => meta.nabla.modelChannel.protocols.includes("openai_chat")),
  );

const failureFromHost = (error: ChannelError | undefined, fallback: NablaErrorCode) => {
  const hostMessage = TurnFailure.boundHostMessage(error?.message);
  return new TurnFailure({
    code: error !== undefined && isNablaErrorCode(error.code) ? error.code : fallback,
    retryable: error?.retryable ?? false,
    ...(error?.status === undefined ? {} : { status: error.status }),
    ...(hostMessage === undefined ? {} : { hostMessage }),
  });
};

/**
 * Payload characters (plus one per payload) a host may send before it answers `start`. Data that
 * races the answer is kept, but a host that streams without answering cannot fill memory.
 */
export const MAX_EARLY_PAYLOAD_CHARS = 1_000_000;

/** How long the host may take to answer `start` before the turn fails. */
export const DEFAULT_START_TIMEOUT: Duration.Duration = Duration.seconds(30);

interface ActiveCall {
  readonly queue: Queue.Queue<string, TurnFailure | TurnCancelled | Cause.Done>;
  /** Fails when the agent stops reading the call itself; the `start` wait races it. */
  readonly localFailure: Deferred.Deferred<never, TurnFailure>;
  nextSeq: number;
  accepted: boolean;
  earlyChars: number;
  /** The host ended the call (`end` or a refused `start`), so the agent owes it no `cancel`. */
  hostEnded: boolean;
}

const malformed = (cause: unknown) =>
  new TurnFailure({ code: NablaErrorCode.modelStreamMalformed, retryable: false, cause });

/**
 * Model calls the agent asks its host (the engine) to make. The agent holds no endpoint, no
 * credential, and no network access; the host pins the model and streams the provider's chunks back.
 */
export const makeHostModelChannel = Effect.fn("NablaAgent.makeHostModelChannel")(function* (
  options: { readonly startTimeout?: Duration.Input } = {},
) {
  const agent = yield* AcpAgent.AcpAgent;
  const startTimeout = Duration.fromInputUnsafe(options.startTimeout ?? DEFAULT_START_TIMEOUT);
  const calls = new Map<string, ActiveCall>();
  const callPrefix = `model-${SecureRandom.uuidV4Unsafe().slice(0, 8)}`;
  let callCount = 0;

  /** Stops reading the call. The stream's finalizer then sends the one `cancel` the host gets. */
  const failLocally = (callId: string, call: ActiveCall, failure: TurnFailure) => {
    calls.delete(callId);
    return Deferred.fail(call.localFailure, failure).pipe(
      Effect.andThen(Queue.fail(call.queue, failure)),
    );
  };

  yield* agent.handleExtNotification(ModelChannelMethod.data, DataNotification, (data) =>
    Effect.gen(function* () {
      const call = calls.get(data.callId);
      if (call === undefined) return;
      // Its `done` vouched for a whole stream, so whatever comes after it says the end was early.
      if (call.hostEnded) {
        yield* failLocally(data.callId, call, malformed({ reason: "data after the call's end" }));
        return;
      }
      if (data.seq !== call.nextSeq) {
        yield* failLocally(
          data.callId,
          call,
          malformed({
            reason: data.seq < call.nextSeq ? "repeated sequence number" : "sequence gap",
            expected: call.nextSeq,
            received: data.seq,
          }),
        );
        return;
      }
      call.nextSeq += 1;
      if (!call.accepted) {
        for (const payload of data.payloads) call.earlyChars += payload.length + 1;
        if (call.earlyChars > MAX_EARLY_PAYLOAD_CHARS) {
          yield* failLocally(
            data.callId,
            call,
            malformed({ reason: "too much data before the start answer" }),
          );
          return;
        }
      }
      yield* Queue.offerAll(call.queue, data.payloads);
    }),
  );

  yield* agent.handleExtNotification(ModelChannelMethod.end, EndNotification, (end) =>
    Effect.gen(function* () {
      const call = calls.get(end.callId);
      if (call === undefined) return;
      if (call.hostEnded) {
        yield* failLocally(end.callId, call, malformed({ reason: "a second end" }));
        return;
      }
      call.hostEnded = true;
      // Kept until `start` is answered, so that more frames for it can still fail it.
      if (call.accepted) calls.delete(end.callId);
      switch (end.outcome) {
        case "done":
          yield* Queue.offer(call.queue, STREAM_DONE);
          yield* Queue.end(call.queue);
          return;
        case "cancelled":
          yield* Queue.fail(call.queue, new TurnCancelled());
          return;
        case "error":
          yield* Queue.fail(
            call.queue,
            failureFromHost(end.error, NablaErrorCode.endpointUnreachable),
          );
      }
    }),
  );

  const start: ModelChannel["start"] = Effect.fnUntraced(function* (modelCall: ModelCall) {
    const callId = `${callPrefix}-${callCount++}`;
    const call: ActiveCall = {
      queue: yield* Queue.unbounded<string, TurnFailure | TurnCancelled | Cause.Done>(),
      localFailure: yield* Deferred.make<never, TurnFailure>(),
      nextSeq: 0,
      accepted: false,
      earlyChars: 0,
      hostEnded: false,
    };
    // Registered before the request goes out, so chunks that race its response are kept.
    calls.set(callId, call);
    // Runs once however the stream ends: interrupted, failed here, or failed in the decoder.
    yield* Effect.addFinalizer(() => {
      calls.delete(callId);
      if (call.hostEnded) return Effect.void;
      return agent.client
        .extNotification(ModelChannelMethod.cancel, { callId })
        .pipe(Effect.ignore);
    });
    const response = yield* agent.client
      .extRequest(ModelChannelMethod.start, {
        callId,
        sessionId: modelCall.sessionId,
        protocol: "openai_chat",
        request: {
          ...modelCall.request,
          stream: true,
          stream_options: { include_usage: true },
        },
        ...(modelCall.modelHint === undefined ? {} : { modelHint: modelCall.modelHint }),
      })
      .pipe(
        Effect.flatMap(decodeStartResponse),
        Effect.mapError(
          (cause) =>
            new TurnFailure({
              code: NablaErrorCode.modelChannelUnavailable,
              retryable: false,
              cause,
            }),
        ),
        // Data that broke a rule before the answer ends the wait at once; so does silence.
        Effect.raceFirst(Deferred.await(call.localFailure)),
        Effect.timeoutOrElse({
          duration: startTimeout,
          orElse: () =>
            Effect.fail(
              new TurnFailure({
                code: NablaErrorCode.endpointUnreachable,
                retryable: true,
                hostMessage: `The host did not answer the model call within ${Duration.format(startTimeout)}.`,
              }),
            ),
        }),
      );
    // A rule broken before this answer was taken fails the call, whichever wait the race saw end.
    if (Deferred.isDoneUnsafe(call.localFailure)) return yield* Deferred.await(call.localFailure);
    if (!response.accepted) {
      call.hostEnded = true;
      return yield* failureFromHost(response.error, NablaErrorCode.modelChannelUnavailable);
    }
    call.accepted = true;
    // An ended call is judged now: its frames up to this answer were all read.
    if (call.hostEnded) calls.delete(callId);
    return Stream.fromQueue(call.queue);
  });

  return { protocol: "openai_chat", start } satisfies ModelChannel;
});

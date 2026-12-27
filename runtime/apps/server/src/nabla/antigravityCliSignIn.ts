import type { AntigravityAuthMethod, ProviderInstanceId } from "@nabla-engine/contracts";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import type * as AcpSessionRuntime from "@nabla-engine/provider-acp/server/AcpSessionRuntime";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Semaphore from "effect/Semaphore";

/** What a session opened without a prompt told: the account's models, or that nobody is signed in. */
export type AntigravityCliAnswer =
  | { readonly signedIn: false }
  | {
      readonly signedIn: true;
      readonly started: AcpSessionRuntime.AcpSessionRuntimeStartResult;
      /** The options the session offered with each model selected, the account's own choice last. */
      readonly configOptions: ReadonlyArray<ReadonlyArray<EffectAcpSchema.SessionConfigOption>>;
    };

/** A new model of the account shows within the hour; a sign-in at the next health check. */
const SIGNED_IN_FOR_MS = 60 * 60_000;
const SIGNED_OUT_FOR_MS = 60_000;

interface Member {
  readonly hear: (answer: AntigravityCliAnswer) => Effect.Effect<void>;
  readonly since: number;
}

/**
 * This computer's Google sign-in as the agy CLI has it (Nabla D847). The operating system keeps it,
 * so one answer holds for the default Antigravity instance and every Nabla agent on it: one of them
 * asks, by opening a session without a prompt, and the others hear it.
 */
export class AntigravityCliSignIn extends Context.Service<
  AntigravityCliSignIn,
  {
    /** The instances that run the agy CLI, so they sign in with the computer (interface 6c). */
    readonly members: Effect.Effect<ReadonlySet<ProviderInstanceId>>;
    readonly join: (instanceId: ProviderInstanceId, hear: Member["hear"]) => Effect.Effect<void>;
    /** Leaves only as the one that joined, so an instance made again under the same id stays. */
    readonly leave: (instanceId: ProviderInstanceId, hear: Member["hear"]) => Effect.Effect<void>;
    /** What a member found out, for the others. */
    readonly tell: (
      instanceId: ProviderInstanceId,
      answer: AntigravityCliAnswer,
    ) => Effect.Effect<void>;
    /** Runs `look`, which tells what it finds, when no answer holds. One member looks at a time. */
    readonly ask: <E>(
      instanceId: ProviderInstanceId,
      look: Effect.Effect<void, E>,
    ) => Effect.Effect<void, E>;
  }
>()("@nabla-engine/server/nabla/antigravityCliSignIn") {}

export const make = Effect.gen(function* () {
  const members = new Map<ProviderInstanceId, Member>();
  const looking = yield* Semaphore.make(1);
  let last: { readonly at: number; readonly answer?: AntigravityCliAnswer } | undefined;

  const holds = (since: number, now: number) => {
    if (last === undefined) return false;
    if (last.answer?.signedIn === true) return now - last.at < SIGNED_IN_FOR_MS;
    // An instance made after that answer may be there because the person has just signed in.
    return now - last.at < SIGNED_OUT_FOR_MS && last.at >= since;
  };

  return AntigravityCliSignIn.of({
    members: Effect.sync(() => new Set(members.keys())),
    join: Effect.fn("AntigravityCliSignIn.join")(function* (instanceId, hear) {
      if (members.get(instanceId)?.hear === hear) return;
      members.set(instanceId, { hear, since: yield* Clock.currentTimeMillis });
      if (last?.answer?.signedIn === true) yield* hear(last.answer);
    }),
    leave: Effect.fn("AntigravityCliSignIn.leave")((instanceId, hear) =>
      Effect.sync(() => {
        if (members.get(instanceId)?.hear === hear) members.delete(instanceId);
      }),
    ),
    tell: Effect.fn("AntigravityCliSignIn.tell")(function* (instanceId, answer) {
      if (!members.has(instanceId)) return;
      last = { at: yield* Clock.currentTimeMillis, answer };
      for (const [other, member] of members) {
        if (other !== instanceId) yield* member.hear(answer);
      }
    }),
    ask: Effect.fn("AntigravityCliSignIn.ask")(
      function* <E>(instanceId: ProviderInstanceId, look: Effect.Effect<void, E>) {
        const member = members.get(instanceId);
        const now = yield* Clock.currentTimeMillis;
        if (member === undefined || holds(member.since, now)) return;
        // Counted before it ends, so an unreachable network is not tried once per agent.
        const before = last;
        last = { ...last, at: now };
        yield* look.pipe(
          Effect.onInterrupt(() =>
            Effect.sync(() => {
              last = before;
            }),
          ),
        );
      },
      (effect) => looking.withPermits(1)(effect),
    ),
  });
});

export const layer = Layer.effect(AntigravityCliSignIn, make);

/**
 * One Antigravity instance's side of it. Without Nabla, or on a sign-in method with its own
 * credentials, the instance keeps upstream's way and both calls do nothing.
 */
export const forInstance = Effect.fn("AntigravityCliSignIn.forInstance")(function* <E>(input: {
  readonly instanceId: ProviderInstanceId;
  readonly authMethod: AntigravityAuthMethod;
  readonly hear: (answer: AntigravityCliAnswer) => Effect.Effect<void>;
  readonly look: Effect.Effect<void, E>;
}) {
  const { instanceId, hear } = input;
  const shared =
    input.authMethod === "oauth-personal"
      ? Option.getOrUndefined(yield* Effect.serviceOption(AntigravityCliSignIn))
      : undefined;
  const scope = yield* Effect.scope;
  if (shared !== undefined) yield* Effect.addFinalizer(() => shared.leave(instanceId, hear));
  return {
    /** A health check found the executable. The agy CLI answers in seconds, so it is asked too. */
    onExecutable: (executable: { readonly harnessPath: string | null }): Effect.Effect<void> =>
      shared === undefined
        ? Effect.void
        : executable.harnessPath !== null
          ? shared.leave(instanceId, hear)
          : shared
              .join(instanceId, hear)
              .pipe(
                Effect.andThen(
                  shared
                    .ask(instanceId, input.look)
                    .pipe(Effect.ignore({ log: true }), Effect.forkIn(scope)),
                ),
                Effect.asVoid,
              ),
    tell: (answer: AntigravityCliAnswer): Effect.Effect<void> =>
      shared === undefined ? Effect.void : shared.tell(instanceId, answer),
  };
});

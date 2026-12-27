import type {
  OrchestrationV2ConversationMessage,
  OrchestrationV2ProviderThread,
  OrchestrationV2ProviderTurn,
} from "@nabla-engine/contracts";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Cause from "effect/Cause";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";

/**
 * A provider started this turn by itself (interface 4.3, provider self-started turns): the native
 * turn was already running when its continuation asked the cost door. Settling the refused run
 * leaves that native turn going, so its provider thread's runtime is restarted, the call the
 * engine also uses to recover an abandoned turn. Best effort: a failure is logged, not raised.
 */
export const stopRefusedProviderWake = Effect.fn("NablaAdmission.stopRefusedProviderWake")(
  function* <E>(input: {
    readonly message: Pick<OrchestrationV2ConversationMessage, "creationSource">;
    readonly providerThread: OrchestrationV2ProviderThread;
    readonly providerTurns: ReadonlyArray<OrchestrationV2ProviderTurn>;
    readonly session: Effect.Effect<
      Option.Option<ProviderAdapter.ProviderAdapterV2SessionRuntime>,
      E
    >;
  }) {
    if (input.message.creationSource !== "provider") return;
    const latestTurn = input.providerTurns
      .filter((turn) => turn.providerThreadId === input.providerThread.id)
      .reduce<OrchestrationV2ProviderTurn | undefined>(
        (latest, turn) => (latest === undefined || turn.ordinal > latest.ordinal ? turn : latest),
        undefined,
      );
    // A wake comes from a process an earlier turn opened, so without one there is nothing running.
    if (latestTurn === undefined) return;
    yield* input.session.pipe(
      Effect.flatMap(
        Option.match({
          onNone: () => Effect.void,
          onSome: (session) =>
            session.interruptTurn({
              providerThread: input.providerThread,
              providerTurnId: latestTurn.id,
              requestRuntimeRestart: true,
            }),
        }),
      ),
      Effect.catchCauseIf(
        (cause) => !Cause.hasInterruptsOnly(cause),
        (cause) =>
          Effect.logWarning("Could not stop a provider wake Nabla refused", {
            providerThreadId: input.providerThread.id,
            cause,
          }),
      ),
    );
  },
);

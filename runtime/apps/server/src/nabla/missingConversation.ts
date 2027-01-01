/**
 * Whether a CLI said that it has no record of the conversation it was to resume. Every other
 * failure, such as a login or a CLI that does not answer, can reach all sessions of that account.
 */
import type { OrchestrationV2ProviderFailure, OrchestrationV2Run } from "@nabla-engine/contracts";
import * as CodexErrors from "@nabla-engine/effect-codex-app-server/errors";
import { makeProviderFailure } from "@nabla-engine/provider-core/server/failure";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Cause from "effect/Cause";
import * as Predicate from "effect/Predicate";
import * as Schema from "effect/Schema";

const isRequestError = Schema.is(CodexErrors.CodexAppServerRequestError);
const isProtocolError = Schema.is(ProviderAdapter.ProviderAdapterProtocolError);
const isResumeError = Schema.is(ProviderAdapter.ProviderAdapterResumeThreadError);

// The older SDK wraps the named response in an Error. Its generic 404 is specific to a session
// only on session.get, not on another request made while resuming.
const isMissingSessionResponse = Schema.is(
  Schema.TaggedStruct("OpenCodeRuntimeError", {
    operation: Schema.Literal("session.get"),
    cause: Schema.Struct({
      cause: Schema.Struct({
        status: Schema.Literal(404),
        body: Schema.Struct({ name: Schema.Literal("NotFoundError") }),
      }),
    }),
  }),
);

export const isConversationMissing = (error: unknown): boolean =>
  // Codex refuses the request; Claude's adapter looks for the transcript before it resumes.
  (isResumeError(error) &&
    error.driver === "opencode" &&
    (Predicate.isTagged(error.cause, "SessionNotFoundError") ||
      isMissingSessionResponse(error.cause))) ||
  (isRequestError(error) &&
    error.code === -32600 &&
    /^(no rollout found|thread not found)\b/.test(error.errorMessage)) ||
  (isProtocolError(error) &&
    error.driver === "claudeAgent" &&
    /\bhas no conversation\b/.test(error.detail)) ||
  // Claude can also say so itself, once it has started.
  Predicate.isTagged(error, "ClaudeConversationNotFoundError") ||
  (Cause.isCause(error) && isConversationMissing(Cause.squash(error))) ||
  (Predicate.hasProperty(error, "cause") && isConversationMissing(error.cause));

/**
 * How a turn beside the conversation ends when the session that woke is gone. The class keeps the
 * queue going: what waits there runs in the conversation's own session. Undefined for any other turn
 * and any other reason, which stop the queue as they always did.
 */
export const lostSideTurnFailure = (
  run: Pick<OrchestrationV2Run, "besideConversation">,
  missing: boolean,
): OrchestrationV2ProviderFailure | undefined =>
  run.besideConversation === true && missing
    ? makeProviderFailure({
        message:
          "The session whose background work ended can't be resumed. Your conversation is not affected.",
        class: "validation_error",
        fromNabla: true,
      })
    : undefined;

/** The same for a CLI that says so after it accepted the turn. */
export const withLostSideTurn = <Event extends ProviderAdapter.ProviderAdapterV2Event>(
  run: Pick<OrchestrationV2Run, "besideConversation">,
  event: Event,
): Event => {
  if (event.type !== "turn.terminal" || event.status !== "failed") return event;
  const failure = lostSideTurnFailure(run, event.conversationMissing === true);
  return failure === undefined ? event : { ...event, failure };
};

import * as Effect from "effect/Effect";
import * as Schema from "effect/Schema";

/** Why `nabla-engine triage` does not run in the Nabla engine. */
export class NablaTriageOffError extends Schema.TaggedError<NablaTriageOffError>()(
  "NablaTriageOffError",
  {},
) {
  override get message(): string {
    return "Triage is off in the Nabla engine: it would start claude or codex with a prompt Nabla never admitted. Report engine problems in Nabla instead.";
  }
}

/**
 * `nabla-engine triage` starts the person's own claude or codex with a prompt, a model call outside the
 * cost door (interface 4.3), to file an issue upstream. The command fails with this first, before
 * it writes a session or looks for an agent.
 */
export const refuseNablaTriage: Effect.Effect<void, NablaTriageOffError> = Effect.fail(
  new NablaTriageOffError(),
);

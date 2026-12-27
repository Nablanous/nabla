import * as Schema from "effect/Schema";

/** What an agent reads when its computer use call did nothing. */
export class ComputerUseError extends Schema.TaggedError<ComputerUseError>()("ComputerUseError", {
  detail: Schema.String,
}) {
  override get message(): string {
    return this.detail;
  }
}

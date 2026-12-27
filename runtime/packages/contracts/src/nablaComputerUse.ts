import * as Schema from "effect/Schema";

import {
  IsoDateTime,
  NonNegativeInt,
  PositiveInt,
  ThreadId,
  TrimmedNonEmptyString,
} from "./baseSchemas.ts";

/** Streams whether agents can use this computer's apps, and which app one waits to use. */
export const NABLA_SUBSCRIBE_COMPUTER_USE_METHOD = "nabla.subscribeComputerUse";
/** The person's answer to an agent that asked to use an app. */
export const NABLA_ANSWER_COMPUTER_USE_METHOD = "nabla.answerComputerUse";
/** Fetches the driver again after a download that failed. */
export const NABLA_INSTALL_COMPUTER_USE_METHOD = "nabla.installComputerUse";

/**
 * An app an agent may use. `id` is in lower case: the file name of its program (`excel.exe`), the
 * family of its package (`microsoft.paint_8wekyb3d8bbwe`), `store:` and the app's title for a Store
 * app that Windows does not list, or the full path of a program an agent starts by its path.
 */
export const ComputerUseApp = Schema.Struct({
  id: TrimmedNonEmptyString.check(Schema.isMaxLength(200)),
  name: TrimmedNonEmptyString.check(Schema.isMaxLength(120)),
});
export type ComputerUseApp = typeof ComputerUseApp.Type;

/** The program that moves the apps, fetched once when the person turns computer use on. */
export const ComputerUseDriver = Schema.Union([
  /** Not a computer Nabla can drive yet. */
  Schema.Struct({ status: Schema.Literal("unsupported") }),
  Schema.Struct({ status: Schema.Literal("missing") }),
  Schema.Struct({
    status: Schema.Literal("installing"),
    receivedBytes: NonNegativeInt,
    totalBytes: PositiveInt,
  }),
  Schema.Struct({ status: Schema.Literal("ready"), version: TrimmedNonEmptyString }),
  Schema.Struct({ status: Schema.Literal("failed"), message: TrimmedNonEmptyString }),
]);
export type ComputerUseDriver = typeof ComputerUseDriver.Type;

export const ComputerUseRequest = Schema.Struct({
  id: TrimmedNonEmptyString,
  threadId: ThreadId,
  app: ComputerUseApp,
  createdAt: IsoDateTime,
});
export type ComputerUseRequest = typeof ComputerUseRequest.Type;

/** What `nabla.subscribeComputerUse` streams. */
export const ComputerUseSnapshot = Schema.Struct({
  driver: ComputerUseDriver,
  requests: Schema.Array(ComputerUseRequest),
});
export type ComputerUseSnapshot = typeof ComputerUseSnapshot.Type;

/** `allow` lasts for the thread, `always` until the person removes the app in Settings. */
export const ComputerUseAnswer = Schema.Literals(["allow", "always", "deny"]);
export type ComputerUseAnswer = typeof ComputerUseAnswer.Type;

export const ComputerUseAnswerInput = Schema.Struct({
  requestId: TrimmedNonEmptyString,
  answer: ComputerUseAnswer,
});
export type ComputerUseAnswerInput = typeof ComputerUseAnswerInput.Type;

/** False when the request already ended, so the card can go without an error. */
export const ComputerUseAnswerResult = Schema.Struct({ answered: Schema.Boolean });
export type ComputerUseAnswerResult = typeof ComputerUseAnswerResult.Type;

export class ComputerUseSettingsError extends Schema.TaggedError<ComputerUseSettingsError>()(
  "ComputerUseSettingsError",
  { cause: Schema.optionalKey(Schema.Defect()) },
) {
  override get message(): string {
    return "Could not save the allowed app.";
  }
}

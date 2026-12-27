import type { PreviewAutomationError } from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";

/** What an agent reads when its browser use call, or a step of it, did not do what it asked for. */
export class BrowserUseError extends Schema.TaggedError<BrowserUseError>()("BrowserUseError", {
  detail: Schema.String,
  /** What the caller can do about it itself. */
  reason: Schema.optional(
    Schema.Literals(["step", "dialog", "stale", "moving", "closed", "locked", "timeout", "file"]),
  ),
}) {
  override get message(): string {
    return this.detail;
  }
}

/** Says what went wrong with one step; it follows `Action 3`. */
export const stepProblem = (detail: string) => new BrowserUseError({ detail, reason: "step" });

const oneLine = (text: string) => text.replace(/\s+/gu, " ").trim();

/** The browser's errors in the words of `browser_use`. */
export const browserError = (error: PreviewAutomationError): BrowserUseError => {
  const other = (detail: string) => new BrowserUseError({ detail });
  switch (error._tag) {
    case "PreviewAutomationControlInterruptedError":
      switch (error.reason) {
        case "dialogPending":
          return new BrowserUseError({
            detail: "A dialog of the browser is open.",
            reason: "dialog",
          });
        case "interrupted":
          return new BrowserUseError({ detail: error.message, reason: "stale" });
        case "closed":
          return new BrowserUseError({ detail: "The tab was closed.", reason: "closed" });
        case "humanControl":
          return other(
            "The person has control of this tab. Read it without `actions`, or ask them to give it back.",
          );
        case "agentMismatch":
        case "unclaimedTab":
          return other(
            'This tab belongs to another agent. Pass `tab`: "new" with a `url` to work in your own.',
          );
        case "tabLimit":
          return other("Too many tabs are open. Leave out `tab` to go on in one of yours.");
        default:
          return other(error.message);
      }
    case "PreviewAutomationInvalidSelectorError":
      return new BrowserUseError({ detail: error.message, reason: "stale" });
    case "PreviewAutomationTabNotFoundError":
      return new BrowserUseError({ detail: "The tab was closed.", reason: "closed" });
    case "PreviewAutomationTargetNotEditableError":
      return new BrowserUseError({
        detail: "This is no field that takes text.",
        reason: "locked",
      });
    case "PreviewAutomationTimeoutError": {
      const seen = /Playwright last saw: (.+?)\.?$/su.exec(error.reason ?? error.message)?.[1];
      return new BrowserUseError({
        detail:
          seen === undefined
            ? `The browser did not finish this in ${Math.round(error.timeoutMs / 1_000)} s.`
            : `It cannot be used now: ${oneLine(seen).slice(0, 200)}.`,
        reason: "timeout",
      });
    }
    case "PreviewAutomationNoAvailableHostError":
      return other("The browser is still starting. Try again in a few seconds.");
    case "PreviewAutomationExecutionError": {
      const detail = oneLine(error.reason ?? error.message).slice(0, 300);
      if (detail.includes("so it was downloaded instead")) {
        return new BrowserUseError({
          detail: "This address is a file, so it was saved and not shown.",
          reason: "file",
        });
      }
      return /page changed while/iu.test(detail)
        ? new BrowserUseError({ detail, reason: "moving" })
        : other(detail);
    }
    default:
      return other(error.message);
  }
};

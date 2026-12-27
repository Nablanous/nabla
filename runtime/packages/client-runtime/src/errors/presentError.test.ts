import * as Schema from "effect/Schema";
import { describe, expect, it } from "vite-plus/test";

import { originalErrorText, presentError } from "./presentError.ts";

// A tagged error of the test's own, so a source that already writes a sentence (such as GitCommandError) cannot hide the swap.
class ToolError extends Schema.TaggedError<ToolError>()("ToolError", {
  operation: Schema.String,
  detail: Schema.String,
}) {
  override get message(): string {
    return `Command failed in ${this.operation} (/repo): ${this.detail}`;
  }
}

const isToolError = Schema.is(ToolError);

describe("presentError", () => {
  it("replaces only the message, so code can still tell the error apart", () => {
    const error = new ToolError({
      operation: "GitManager.push",
      detail: "Codex CLI exited with code 1",
    });

    const presented = presentError(error);

    expect(isToolError(presented)).toBe(true);
    expect(presented).toMatchObject({ _tag: "ToolError", operation: "GitManager.push" });
    const sentence = presented instanceof Error ? presented.message : "";
    expect(sentence).toBe("Codex CLI stopped.");
    expect(originalErrorText(sentence)).toBe(error.message);
  });

  it("returns errors that already read well, and browser exceptions, as they are", () => {
    for (const error of [
      new Error("Choose a folder first."),
      new DOMException("Failed to fetch", "NetworkError"),
      "exited with code 1",
    ]) {
      expect(presentError(error)).toBe(error);
    }
  });
});

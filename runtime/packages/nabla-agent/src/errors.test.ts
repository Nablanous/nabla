import { assert, describe, it } from "@effect/vitest";

import { boundMessage, NablaErrorCode, TurnFailure } from "./errors.ts";

describe("turn failure text", () => {
  it("keeps the whole shown message within 500 characters, details included", () => {
    const fromHost = new TurnFailure({
      code: NablaErrorCode.modelNotFound,
      retryable: false,
      status: 404,
      hostMessage: TurnFailure.boundHostMessage("m".repeat(600)) ?? "",
    });
    assert.strictEqual(fromHost.message.length, 500);
    assert.isTrue(fromHost.message.endsWith("… (HTTP 404)"));

    // A tool name longer than the cap still cannot push the text past it.
    const longTool = new TurnFailure({
      code: NablaErrorCode.mcpServerFailed,
      retryable: true,
      tool: "t".repeat(600),
    });
    assert.strictEqual(longTool.message.length, 500);

    const short = new TurnFailure({ code: NablaErrorCode.emptyResponse, retryable: true });
    assert.strictEqual(short.message, "The model ended its reply without any text or tool call.");
  });

  it("caps notice and tool error text at 500 characters", () => {
    assert.strictEqual(boundMessage("x".repeat(499)), "x".repeat(499));
    assert.strictEqual(boundMessage("x".repeat(500)), "x".repeat(500));
    assert.strictEqual(boundMessage("x".repeat(501)), `${"x".repeat(499)}…`);
  });
});

import * as EffectAcpErrors from "@nabla-engine/effect-acp/errors";
import { describe, expect, it } from "@effect/vitest";

import {
  harnessExitCause,
  harnessStartError,
  isNablaHarness,
  nablaHarnessFlavor,
} from "./nablaHarness.ts";

const reason = "DeepSeek isn't installed on this computer. Install it in Agent Hub › Providers.";

describe("isNablaHarness", () => {
  it("is an agent that Nabla starts, never one from the registry or a command a person added", () => {
    expect(isNablaHarness({ source: "local", harness: "dsh" })).toBe(true);
    expect(isNablaHarness({ source: "registry", harness: "dsh" })).toBe(false);
    expect(isNablaHarness({ source: "local", harness: "" })).toBe(false);
  });
});

describe("harnessExitCause", () => {
  it("is the launcher's one line, wherever it stands in the output", () => {
    for (const stderr of [
      `nabla: ${reason}`,
      `nabla: ${reason}\r\n`,
      `(node:1) Warning: something else\nnabla: ${reason}\n`,
    ]) {
      expect(harnessExitCause({ code: 2, stderr })).toMatchObject({ reason, retryable: false });
    }
  });

  it("is what Nabla's plugin refuses, inside the agent's own report", () => {
    const refused =
      "DeepSeek isn't using its sandbox here, so Nabla did not start it. Check your own dsh settings.";
    const stderr = [
      "dsh: startup failed: 1 required plugin did not activate",
      "Failed plugins (1):",
      "  nabla-access",
      `    Error: nabla: ${refused}`,
      "        at new apply (file:///C:/nabla/backend/harness_patches/dsh-access.mjs:20:11)",
    ].join("\n");
    expect(harnessExitCause({ code: 1, stderr })).toMatchObject({
      reason: refused,
      retryable: false,
    });
  });

  it("can be tried again only when the launcher says so", () => {
    const retryable = (code: number | undefined) =>
      harnessExitCause({ code, stderr: `nabla: ${reason}` })?.retryable;
    expect([retryable(3), retryable(2), retryable(1), retryable(undefined)]).toEqual([
      true,
      false,
      false,
      false,
    ]);
  });

  it("is nothing for an agent that ended for a reason of its own", () => {
    for (const stderr of [
      "",
      "nabla:",
      "nabla: ",
      "dsh: startup failed",
      `The log says nabla: ${reason}`,
      `nabla: ${"x".repeat(600)}`,
    ]) {
      expect(harnessExitCause({ code: 2, stderr })).toBeUndefined();
    }
  });
});

describe("nablaHarnessFlavor", () => {
  it("does not start again and again what waits for a person", () => {
    const exited = (code: number, stderr: string) => {
      const cause = harnessExitCause({ code, stderr });
      return new EffectAcpErrors.AcpProcessExitedError({
        code,
        stderr,
        ...(cause === undefined ? {} : { cause }),
      });
    };
    expect(harnessStartError(exited(2, `nabla: ${reason}`))?.reason).toBe(reason);
    expect(nablaHarnessFlavor.requiresSignIn(exited(2, `nabla: ${reason}`))).toBe(true);
    expect(nablaHarnessFlavor.requiresSignIn(exited(3, `nabla: ${reason}`))).toBe(false);
    expect(nablaHarnessFlavor.requiresSignIn(exited(2, "out of memory"))).toBe(false);
    expect(nablaHarnessFlavor.requiresSignIn(undefined)).toBe(false);
  });
});

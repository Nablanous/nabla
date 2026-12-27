import * as Result from "effect/Result";
import { assert, describe, it } from "@effect/vitest";

import { parseArgs } from "./config.ts";

const failure = (argv: ReadonlyArray<string>) => {
  const parsed = parseArgs(argv, {});
  assert.isTrue(Result.isFailure(parsed));
  return Result.isFailure(parsed) ? parsed.failure.message : "";
};

describe("nabla-agent flags", () => {
  it("reads the deadlines and leaves the instruction block alone unless asked", () => {
    const defaults = parseArgs(["acp"], {});
    const given = parseArgs(
      [
        "acp",
        "--model-first-data-timeout",
        "600",
        "--model-stall-timeout=90",
        "--save-timeout",
        "5",
        "--open-timeout=45",
        "--dedupe-host-instructions",
      ],
      {},
    );
    assert.isTrue(Result.isSuccess(defaults) && Result.isSuccess(given));
    if (Result.isSuccess(defaults) && Result.isSuccess(given)) {
      assert.isFalse(defaults.success.dedupeHostInstructions);
      assert.isUndefined(defaults.success.saveTimeoutSeconds);
      assert.isUndefined(defaults.success.openTimeoutSeconds);
      assert.deepStrictEqual(
        [
          given.success.modelFirstDataTimeoutSeconds,
          given.success.modelStallTimeoutSeconds,
          given.success.saveTimeoutSeconds,
          given.success.openTimeoutSeconds,
          given.success.dedupeHostInstructions,
        ],
        [600, 90, 5, 45, true],
      );
    }
    assert.include(failure(["acp", "--save-timeout", "0"]), "positive integer");
  });

  it("enables the dev model only with both flags and a loopback URL", () => {
    const parsed = parseArgs(
      ["acp", "--dev-model-url", "http://127.0.0.1:11434/v1/", "--dev-model=qwen3:4b"],
      {},
    );
    assert.isTrue(Result.isSuccess(parsed));
    if (Result.isSuccess(parsed)) {
      assert.deepStrictEqual(parsed.success.devModel, {
        baseUrl: "http://127.0.0.1:11434/v1",
        model: "qwen3:4b",
      });
    }
    for (const url of ["http://localhost:8080/v1", "http://[::1]:11434/v1"]) {
      assert.isTrue(
        Result.isSuccess(parseArgs(["acp", "--dev-model-url", url, "--dev-model", "m"], {})),
      );
    }

    assert.include(failure(["acp", "--dev-model-url", "http://127.0.0.1:11434/v1"]), "together");
    assert.include(failure(["acp", "--dev-model", "qwen3:4b"]), "together");
    for (const url of [
      "http://192.168.0.10:11434/v1",
      "https://api.example.com/v1",
      "http://127.0.0.1.example.com/v1",
      "http://user:secret@127.0.0.1:11434/v1",
      "file:///tmp/model",
    ]) {
      assert.isTrue(failure(["acp", "--dev-model-url", url, "--dev-model", "m"]).length > 0, url);
    }
  });

  it("reads limits, the state directory, and rejects what it does not know", () => {
    const parsed = parseArgs(["acp", "--max-tool-rounds", "4", "--expose-engine-tools"], {
      NABLA_AGENT_STATE_DIR: "/state",
    });
    assert.isTrue(Result.isSuccess(parsed));
    if (Result.isSuccess(parsed)) {
      assert.strictEqual(parsed.success.maxToolRounds, 4);
      assert.isTrue(parsed.success.exposeEngineTools);
      assert.strictEqual(parsed.success.stateDir, "/state");
      assert.isUndefined(parsed.success.devModel);
    }
    assert.include(failure(["serve"]), "acp");
    assert.include(failure(["acp", "--max-tool-rounds", "0"]), "positive integer");
    assert.include(failure(["acp", "--unknown"]), "Unknown option");
  });
});

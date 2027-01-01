import { describe, expect, it } from "vite-plus/test";

import * as CodexErrors from "@nabla-engine/effect-codex-app-server/errors";
import {
  ProviderDriverKind,
  ProviderSessionId,
  ProviderThreadId,
  RunId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Cause from "effect/Cause";

import { isConversationMissing, lostSideTurnFailure } from "./missingConversation.ts";

const refused = (errorMessage: string, code = -32600) =>
  new CodexErrors.CodexAppServerRequestError({ code, errorMessage });
const resume = (cause: unknown, driver = "codex") =>
  new ProviderAdapter.ProviderAdapterResumeThreadError({
    driver: ProviderDriverKind.make(driver),
    providerSessionId: ProviderSessionId.make("session"),
    providerThreadId: ProviderThreadId.make("thread"),
    cause,
  });
const claude = (detail: string) =>
  new ProviderAdapter.ProviderAdapterProtocolError({
    driver: ProviderDriverKind.make("claudeAgent"),
    detail,
  });

describe("isConversationMissing", () => {
  it("requires OpenCode's session error tag on resume", () => {
    const missing = { _tag: "SessionNotFoundError", sessionID: "R" };
    expect(isConversationMissing(resume(missing, "acp"))).toBe(false);
    expect(isConversationMissing(resume(new Error("SessionNotFoundError"), "opencode"))).toBe(
      false,
    );
    expect(isConversationMissing(resume({ _tag: "TimeoutError" }, "opencode"))).toBe(false);
    expect(isConversationMissing(resume(missing, "opencode"))).toBe(true);
  });

  it("only accepts the older OpenCode SDK's named 404 for session.get", () => {
    const sdk = (operation: string, status: number, name: string) =>
      resume(
        {
          _tag: "OpenCodeRuntimeError",
          operation,
          cause: new Error("Request failed", { cause: { status, body: { name } } }),
        },
        "opencode",
      );
    expect(isConversationMissing(sdk("model.get", 404, "NotFoundError"))).toBe(false);
    expect(isConversationMissing(sdk("session.get", 401, "NotFoundError"))).toBe(false);
    expect(isConversationMissing(sdk("session.get", 404, "UnknownError"))).toBe(false);
    expect(isConversationMissing(sdk("session.get", 404, "NotFoundError"))).toBe(true);
  });

  it.each([
    ["Codex has no rollout", resume(refused("no rollout found for thread id 0198")), true],
    ["Codex does not know the thread", resume(refused("thread not found: 0198")), true],
    ["Claude found no conversation", claude("Claude Code has no conversation 1 to resume."), true],
    ["Claude's file is empty", claude("Claude session 1 has no conversation to resume."), true],
    [
      "Claude says so once it has started",
      new ProviderAdapter.ProviderAdapterTurnStartError({
        driver: ProviderDriverKind.make("claudeAgent"),
        threadId: ThreadId.make("chat"),
        providerThreadId: ProviderThreadId.make("thread"),
        runId: RunId.make("run"),
        cause: new ProviderAdapter.ProviderAdapterProtocolError({
          driver: ProviderDriverKind.make("claudeAgent"),
          detail: "The query ended before the turn.",
          cause: Cause.fail({ _tag: "ClaudeConversationNotFoundError" }),
        }),
      }),
      true,
    ],
    ["Codex refuses something else", resume(refused("invalid model")), false],
    [
      "Codex fails by itself",
      resume(refused("no rollout found for thread id 0198", -32603)),
      false,
    ],
    ["the CLI does not answer", resume({ _tag: "CodexAppServerUnresponsiveError" }), false],
    ["the account needs a login", resume(new Error("Sign in again.")), false],
    ["Claude's query ended", claude("The query ended before the turn."), false],
  ])("%s", (_name, error, missing) => {
    expect(isConversationMissing(error)).toBe(missing);
  });
});

describe("lostSideTurnFailure", () => {
  it("only answers for a turn beside the conversation whose session is gone", () => {
    expect(lostSideTurnFailure({ besideConversation: true }, true)?.class).toBe("validation_error");
    expect(lostSideTurnFailure({ besideConversation: true }, false)).toBeUndefined();
    expect(lostSideTurnFailure({}, true)).toBeUndefined();
  });
});

import {
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import {
  failedAccountName,
  nablaProviderNotice,
  nablaProviderSentence,
  nablaVersionNotice,
  needsSignIn,
  recoveryStep,
} from "./providerTrouble";

const claude: ServerProvider = {
  instanceId: ProviderInstanceId.make("claudeAgent"),
  driver: ProviderDriverKind.make("claudeAgent"),
  displayName: "Claude",
  enabled: true,
  installed: true,
  version: null,
  status: "error",
  auth: { status: "unknown" },
  checkedAt: "2026-12-25T00:00:00Z",
  models: [],
  skills: [],
  slashCommands: [],
};
const codexAgent: ServerProvider = {
  ...claude,
  instanceId: ProviderInstanceId.make("nabla-shop-bug-fixer"),
  driver: ProviderDriverKind.make("codex"),
  displayName: "Shop Bug Fixer",
};
const signedOut = { auth: { status: "unauthenticated" } } as const;

describe("the account on a failed turn", () => {
  const second = {
    ...claude,
    instanceId: ProviderInstanceId.make("hub-claude-2"),
    displayName: "Claude Code (Work)",
  };
  const lead = { ...codexAgent, driver: claude.driver };

  it("counts only enabled accounts of this program and never follows a saved agent", () => {
    const providers = [claude, lead, codexAgent, { ...second, enabled: false }];
    expect(failedAccountName(providers, claude.instanceId)).toBeNull();
    expect(failedAccountName([claude, second, lead], lead.instanceId)).toBeNull();
    expect(failedAccountName([claude, second], claude.instanceId)).toBe("Claude Code (Account 1)");
    expect(failedAccountName([claude, second], second.instanceId)).toBe("Claude Code (Work)");
    const home = { ...claude, displayName: "Claude Code (Home)" };
    expect(failedAccountName([home, second], home.instanceId)).toBe("Claude Code (Home)");
  });

  it("replaces email labels with account numbers even when the default comes last", () => {
    const providers = [second, claude].map((row) => ({
      ...row,
      displayName: "Claude Code (private@example.test)",
    }));
    expect(failedAccountName(providers, claude.instanceId)).toBe("Claude Code (Account 1)");
    expect(failedAccountName(providers, second.instanceId)).toBe("Claude Code (Account 2)");
  });

  it("does not offer sign-in for refusals with a generic sign-in message", () => {
    const message = "Sign in and try again.";
    expect(needsSignIn(message, "api_error_403")).toBe(false);
    expect(needsSignIn(message, "PERMISSION_DENIED")).toBe(false);
    expect(needsSignIn(message, "api_error_401")).toBe(true);
  });
});

describe("what Chat says about a provider that cannot answer", () => {
  it("names the state, and with a saved agent the program behind it", () => {
    const command = "Codex CLI is not authenticated. Run `codex login` with CODEX_HOME set to X.";
    for (const [status, words] of [
      [{ ...claude, ...signedOut, message: command }, "Claude Code is signed out."],
      [
        { ...codexAgent, ...signedOut, message: command },
        "Shop Bug Fixer is signed out. It runs on Codex.",
      ],
      [
        {
          ...codexAgent,
          auth: { status: "unauthenticated", ended: true },
          message: "OpenAI ended this sign-in. Sign in again.",
        },
        "Shop Bug Fixer is signed out. OpenAI ended this sign-in. Sign in again.",
      ],
      [
        { ...claude, installed: false, message: "Claude Agent CLI (`claude`) was not found." },
        "Claude Code is not installed.",
      ],
      [
        { ...codexAgent, installed: false, message: "Codex not found. Check binary path." },
        "Shop Bug Fixer is unavailable. Codex is not installed.",
      ],
      ...[
        "Error: claude native binary not installed. Reinstall Claude Code with optional dependencies and install scripts enabled.",
        "Claude Agent CLI could not start (ENOEXEC). Check the executable path.",
        "Claude Agent CLI is installed but failed to run.",
        "Failed to execute Claude Agent CLI health check.",
      ].map(
        (message) =>
          [{ ...claude, message }, "Claude Code does not start. Install it again."] as const,
      ),
      [
        {
          ...claude,
          message:
            "Claude Agent CLI is installed but failed to run. Timed out while running command.",
        },
        "Claude Code did not answer.",
      ],
      [
        { ...codexAgent, message: "Codex check timed out. Try again." },
        "Shop Bug Fixer is unavailable. Codex did not answer.",
      ],
    ] satisfies ReadonlyArray<readonly [ServerProvider, string]>) {
      expect(nablaProviderSentence(status)).toBe(words);
    }
  });

  it("leaves a state it has no words for to the engine's sentence", () => {
    expect(nablaProviderNotice({ ...claude, message: "Something new." })).toBeNull();
    expect(nablaProviderNotice({ ...claude, status: "warning" })).toBeNull();
  });

  it("says which version to get instead of one that is not supported", () => {
    const old = { ...claude, version: "1.0.30" };
    const advisory = {
      status: "unsupported",
      message: "This provider version is outside the supported range for this Nabla release.",
      recommendedVersion: null,
      recommendedRange: ">=2.1.301",
    } as const;
    const title = "Claude Code 1.0.30 is not supported";
    expect(nablaVersionNotice(old, advisory)).toEqual({
      title,
      detail: "Update it to 2.1.301 or later.",
    });
    expect(nablaVersionNotice(old, { ...advisory, recommendedVersion: "1.14.19" }).detail).toBe(
      "Use version 1.14.19.",
    );
    expect(nablaVersionNotice(old, { ...advisory, recommendedRange: ">=1.5.1 <2" })).toEqual({
      title,
      detail: advisory.message,
    });
  });

  it("opens the one step that mends a provider", () => {
    const old = {
      status: "unsupported",
      message: "This provider version is outside the supported range for this Nabla release.",
      recommendedVersion: null,
      recommendedRange: ">=2.1.301",
    } as const;
    const signedOut = { ...claude, auth: { status: "unauthenticated" } } as const;
    expect(recoveryStep(claude, false, old)).toEqual({ update: true });
    expect(recoveryStep(signedOut, false, old)).toEqual({ signIn: true });
    expect(recoveryStep(undefined, true, null)).toEqual({ signIn: true });
    // The newest version is not the one to get, so its update would not mend it.
    expect(recoveryStep(claude, false, { ...old, recommendedVersion: "1.14.19" })).toEqual({});
    expect(recoveryStep(claude, false, null)).toEqual({});
  });

  it("knows a turn that failed for want of a sign-in", () => {
    expect(needsSignIn("Sign in to Codex and try again.")).toBe(true);
    expect(needsSignIn("Sign in and try again.")).toBe(true);
    expect(needsSignIn("Connection lost. Try again.")).toBe(false);
  });
});

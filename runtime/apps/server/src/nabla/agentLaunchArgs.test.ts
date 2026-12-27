import { tokenizeCliArgs } from "@nabla-engine/shared/cliArgs";
import { describe, expect, it } from "vite-plus/test";

import { withoutAgentLimitLaunchArgs, withoutClaudeAgentLimitFlags } from "./agentLaunchArgs.ts";

describe("withoutClaudeAgentLimitFlags", () => {
  it("drops every flag that would set an agent's limits, with its values", () => {
    const launchArgs = [
      "--chrome",
      "--permission-mode bypassPermissions",
      "--dangerously-skip-permissions",
      "--allow-dangerously-skip-permissions",
      "--permission-prompt-tool mcp__approver__ok",
      "--allowedTools Bash Edit",
      "--allowed-tools=Read",
      "--disallowedTools WebFetch",
      "--disallowed-tools Task",
      "--tools Bash",
      "--model opus",
      "--fallback-model=sonnet",
      `--agents '{"helper":{"model":"opus"}}'`,
      "--settings ./settings.json",
      "--setting-sources user,project",
      "--mcp-config a.json b.json",
      "--strict-mcp-config",
      "--plugin-dir ./plugins",
      "--append-system-prompt --not-a-flag",
      "--append-system-prompt-file ./append.md",
      "--system-prompt hi",
      "--system-prompt-file ./prompt.md",
      "--add-dir /a /b",
      "--debug api",
    ].join(" ");
    expect(withoutClaudeAgentLimitFlags(launchArgs)).toBe("--chrome --debug api");
  });

  it("returns arguments without such a flag exactly as given", () => {
    for (const launchArgs of ["", "--chrome  --debug 'api,hooks'", "--chrome -- --model opus"]) {
      expect(withoutClaudeAgentLimitFlags(launchArgs)).toBe(launchArgs);
    }
  });

  it("quotes what it keeps, so the adapter reads the same tokens as before", () => {
    const launchArgs = String.raw`--model opus --name "a b" --dir 'C:\Users\me' --text "it's \"q\" \$HOME" --empty "" -- --model x`;
    const kept = withoutClaudeAgentLimitFlags(launchArgs);
    expect(tokenizeCliArgs(kept)).toEqual(tokenizeCliArgs(launchArgs).slice(2));
  });
});

describe("withoutAgentLimitLaunchArgs", () => {
  it("keeps a Claude config's other launch arguments and drops a Codex config's", () => {
    const claude = { binaryPath: "claude", launchArgs: "--chrome --model opus" };
    expect(withoutAgentLimitLaunchArgs("claudeAgent", claude)).toEqual({
      binaryPath: "claude",
      launchArgs: "--chrome",
    });
    expect(
      withoutAgentLimitLaunchArgs("codex", {
        homePath: "~/.codex",
        launchArgs: "-c sandbox_mode=danger-full-access",
      }),
    ).toEqual({ homePath: "~/.codex" });
  });

  it("returns a config with nothing to drop as the same object", () => {
    const claude = { binaryPath: "claude", launchArgs: "--chrome" };
    const codex = { homePath: "~/.codex" };
    expect(withoutAgentLimitLaunchArgs("claudeAgent", claude)).toBe(claude);
    expect(withoutAgentLimitLaunchArgs("codex", codex)).toBe(codex);
  });
});

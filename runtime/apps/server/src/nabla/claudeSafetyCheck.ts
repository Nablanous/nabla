import type { CanUseTool } from "@anthropic-ai/claude-agent-sdk";
import * as NodeUtil from "node:util";

export function claudeSafetyDenial(toolName: string, options: Parameters<CanUseTool>[2]) {
  if (toolName !== "Bash" && toolName !== "PowerShell") return null;
  if (options.matchedAskRule !== undefined) return null;

  // SDK 0.3.321 forwards the reason type at runtime but omits it from CanUseTool.
  // A simultaneous hook ask is indistinguishable from a safety check in this callback.
  const type = "decisionReasonType" in options ? options.decisionReasonType : undefined;
  const reason = NodeUtil.stripVTControlCharacters(options.decisionReason ?? "").trim();
  // Nabla has always denied these removal warnings in Full access, whatever type they carry.
  const removalWarning =
    toolName === "Bash" &&
    (/^Dangerous rm(?:dir)?\b/i.test(reason) ||
      reason === "This shell -c script runs rm and could not be checked" ||
      reason === "A permission rule denies a command in this shell -c script");
  if (type !== "safetyCheck" && !removalWarning) return null;

  return (
    "Claude Code's safety check stopped this command. The command did not run. The user did not reject it. " +
    "Do not bypass the check with a script, another tool or another shell. " +
    "If the shell syntax was unclear and the command deletes nothing, split it into simpler commands and try again. Use Write for long text. " +
    "If any part deletes anything, do not retry that part by any means. Continue the other work and tell the user what you needed to delete and why." +
    (reason ? `\nClaude Code warning: ${reason}` : "")
  );
}

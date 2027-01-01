import type { CanUseTool, PermissionMode } from "@anthropic-ai/claude-agent-sdk";
import { isDelegatedAppThread } from "@nabla-engine/contracts";
import type { ProviderAdapterV2TurnInput } from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as NodeUtil from "node:util";

import { claudeSafetyDenial } from "./claudeSafetyCheck.ts";
import { releasesOnItsOwn } from "./stoppedChat.ts";

function canAskPerson(input: ProviderAdapterV2TurnInput): boolean {
  // A resumed turn's own message is an empty stand-in that always looks like the person's.
  const startedBy = input.resumedBy ?? (input.resume ? undefined : input.message);
  // A child's lineage identifies the parent thread, not the message that started its turn.
  return (
    startedBy !== undefined &&
    !isDelegatedAppThread(input.appThread) &&
    (startedBy.creationSource === "web" ||
      startedBy.creationSource === "mobile" ||
      startedBy.creationSource === "server") &&
    startedBy.senderThreadId === undefined &&
    !releasesOnItsOwn(startedBy, false)
  );
}

/** A forwarded request needs a card unless the active mode requires a denial. */
export function claudeForwardedDenial(
  input: ProviderAdapterV2TurnInput,
  mode: PermissionMode,
  toolName: string,
  options: Parameters<CanUseTool>[2],
  isApp: boolean,
): string | null {
  const { approvalPolicy, runtimeMode } = input.runtimePolicy;
  // An explicit "never" can map Auto to bypassPermissions when the SDK query opens.
  const disabled = approvalPolicy === "never" && (runtimeMode === "auto" || mode === "auto");
  if (disabled || (mode === "auto" && !canAskPerson(input))) {
    const reason = NodeUtil.stripVTControlCharacters(options.decisionReason ?? "").trim();
    return (
      "No one is available to approve this action in this run. The tool did not run. " +
      "Do not retry this action with another tool, command or method. " +
      "Continue the other work and tell the user what you skipped and why." +
      `\nClaude Code: ${reason || toolName}`
    );
  }
  return mode === "bypassPermissions" && !isApp ? claudeSafetyDenial(toolName, options) : null;
}

import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";

/** Nearly every command fits: a lead that reads half of one cannot say what it does. */
const MAX_ACTION_CHARS = 4_000;
const MAX_REASON_CHARS = 240;
const MAX_APP_NAME_CHARS = 80;

const cut = (text: string, limit: number) =>
  text.length <= limit ? text : `${text.slice(0, limit - 1)}…`;
const oneLine = (text: string | undefined, limit: number) =>
  cut((text ?? "").replace(/\s+/gu, " ").trim(), limit);

/**
 * What a member asks to do, for the agent that leads it. The action keeps its lines: a script
 * joined into one line reads as something else.
 */
export function memberApproval(item: OrchestrationV2TurnItem | undefined): {
  readonly detail?: string;
  readonly reason?: string;
  readonly appName?: string;
} {
  if (item?.type !== "approval_request") return {};
  const detail = cut((item.prompt ?? "").trim(), MAX_ACTION_CHARS);
  const reason = oneLine(item.reason, MAX_REASON_CHARS);
  const appName = oneLine(item.appName, MAX_APP_NAME_CHARS);
  return { ...(detail && { detail }), ...(reason && { reason }), ...(appName && { appName }) };
}

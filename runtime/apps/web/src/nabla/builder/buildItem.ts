import {
  isNablaBuildToolName,
  type NablaBuildToolName,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import { resolveEngineMcpToolId } from "@nabla-engine/shared/engineMcpToolPresentation";
import { compactDynamicToolOutput } from "@nabla-engine/shared/toolOutput";

import { nablaCommandAsTyped } from "../nablaSlashCommands";

/** Starts the id of a message that a builder card sent. */
export const REPLY_PREFIX = "nabla-build:";
/** Starts the id of a request a card's part sent, which leaves the card open (`useAskChat`). */
export const ASK_PREFIX = "nabla-ask:";
/** Starts the id of a message written where the chat's cards can't be pressed (`composerMessageId`). */
export const AWAY_PREFIX = "nabla-away:";

/**
 * A message as the person reads it. Only the agent reads what a card sent past its first line, and
 * what one of Nabla's slash commands says around the person's own words.
 */
export const shownText = ({
  messageId,
  text,
}: {
  readonly messageId: string | null;
  readonly text: string;
}) =>
  messageId?.startsWith(REPLY_PREFIX) || messageId?.startsWith(ASK_PREFIX)
    ? text.replace(/\n.*/su, "")
    : nablaCommandAsTyped(text);

/** The `nabla_build_*` tool a call ran, once Nabla accepted it: its row is a card, not a log line. */
export function buildToolOf(item: OrchestrationV2TurnItem): NablaBuildToolName | undefined {
  if (item.type !== "dynamic_tool" || item.status !== "completed") return undefined;
  const tool = resolveEngineMcpToolId(item.toolName);
  if (tool === null || !isNablaBuildToolName(tool)) return undefined;
  return compactDynamicToolOutput(item.output)?.isError === true ? undefined : tool;
}

type TimelineRowLike =
  | {
      readonly kind: "turn-fold";
      readonly runId: string;
      readonly expanded: boolean;
      readonly label: string;
    }
  | {
      readonly kind: "message";
      readonly message: { readonly id: string; readonly role: string };
    }
  | {
      readonly kind: "event";
      readonly projectedItem: { readonly item: OrchestrationV2TurnItem };
    }
  | { readonly kind: string };

/**
 * Hides collapsed `Worked for …` fold summaries on turns that show a builder card or immediately
 * follow a card's approval reply, keeping post-creation screens free of technical timing labels.
 */
export function hideBuilderTurnFolds<Row extends TimelineRowLike>(rows: Array<Row>): Array<Row> {
  const builderRunIds = new Set<string>();
  let hasBuildReply = false;
  for (const row of rows) {
    if (
      row.kind === "event" &&
      "projectedItem" in row &&
      buildToolOf(row.projectedItem.item) !== undefined
    ) {
      const runId = row.projectedItem.item.runId;
      if (runId !== null && runId !== undefined) builderRunIds.add(String(runId));
    } else if (
      row.kind === "message" &&
      "message" in row &&
      row.message.role === "user" &&
      row.message.id.startsWith(REPLY_PREFIX)
    ) {
      hasBuildReply = true;
    }
  }
  if (builderRunIds.size === 0 && !hasBuildReply) return rows;

  let afterBuildReply = false;
  const filtered: Array<Row> = [];
  for (const row of rows) {
    if (row.kind === "message" && "message" in row && row.message.role === "user") {
      afterBuildReply = row.message.id.startsWith(REPLY_PREFIX);
      filtered.push(row);
      continue;
    }
    if (row.kind === "turn-fold" && "runId" in row && !row.expanded) {
      const baseRunId = String(row.runId).split(":steer:")[0] ?? "";
      const isStopped = row.label.startsWith("You stopped");
      if (!isStopped && (afterBuildReply || builderRunIds.has(baseRunId))) {
        continue;
      }
    }
    filtered.push(row);
  }
  return filtered.length === rows.length ? rows : filtered;
}

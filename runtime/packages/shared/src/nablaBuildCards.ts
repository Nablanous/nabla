import {
  isNablaBuildToolName,
  NABLA_BUILD_INPUTS,
  teamToolArguments,
  type NablaBuildToolName,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";

import { resolveEngineMcpToolId } from "./engineMcpToolPresentation.ts";
import { compactDynamicToolOutput } from "./toolOutput.ts";

/** Starts the id of a message that a builder card sent. */
export const REPLY_PREFIX = "nabla-build:";
/** Starts the id of a request a card's part sent, which leaves the card open. */
export const ASK_PREFIX = "nabla-ask:";
/** Starts the id of a message written where the chat's cards can't be pressed. */
export const AWAY_PREFIX = "nabla-away:";

/** Marks a message as the reply to one card, so the card knows it was answered. */
export const replyPrefix = (itemId: string) => `${REPLY_PREFIX}${itemId}:`;

/** The `nabla_build_*` tool a call ran, once Nabla accepted it: its row is a card, not a log line. */
export function buildToolOf(item: OrchestrationV2TurnItem): NablaBuildToolName | undefined {
  if (item.type !== "dynamic_tool" || item.status !== "completed") return undefined;
  const tool = resolveEngineMcpToolId(item.toolName);
  if (tool === null || !isNablaBuildToolName(tool)) return undefined;
  return compactDynamicToolOutput(item.output)?.isError === true ? undefined : tool;
}

const call = <Tool extends NablaBuildToolName>(tool: Tool) =>
  Schema.Struct({ tool: Schema.Literal(tool), input: NABLA_BUILD_INPUTS[tool] });

// The codec the server reads a call with: a model may send null for a field it leaves out.
const decodeCall = Schema.decodeUnknownOption(
  Schema.toCodecJson(
    Schema.Union([
      call("nabla_build_ask"),
      call("nabla_build_agent"),
      call("nabla_change_agents"),
      call("nabla_build_team"),
      call("nabla_build_workflow"),
      call("nabla_build_tools"),
      call("nabla_build_evals"),
      call("nabla_build_summary"),
      call("nabla_build_swarm"),
      call("nabla_build_test"),
      call("nabla_build_provider"),
    ]),
  ),
);

/** What a builder row asks for; null when the row isn't one, or doesn't carry its whole call. */
export const buildCallOf = (item: OrchestrationV2TurnItem | null | undefined) => {
  if (item?.type !== "dynamic_tool") return null;
  const tool = buildToolOf(item);
  if (!tool || !item.input || typeof item.input !== "object" || Array.isArray(item.input))
    return null;
  const input = teamToolArguments(tool, item.input as Record<string, unknown>);
  return Option.getOrNull(decodeCall({ tool, input }));
};

export type NablaBuildCall = NonNullable<ReturnType<typeof buildCallOf>>;

export type CardMessageRelation = "reply" | "other" | "ignore";

export interface CardMessageTarget {
  readonly itemId: string;
  readonly tool: NablaBuildToolName;
}

export interface CardUserMessage {
  readonly messageId: string;
  readonly createdBy: string;
  readonly creationSource: string;
  readonly idleCompaction?: unknown;
}

/**
 * Classifies a later user message relative to a builder card: its own reply, another relevant
 * person message, or unrelated (another agent, `nabla-ask:`, compaction, server-originated runs,
 * or off-web messages for plans). Shared by web `answerTo` and server `OpenCards`.
 */
export function classifyCardMessage(
  card: CardMessageTarget,
  message: CardUserMessage,
): CardMessageRelation {
  if (message.createdBy !== "user") return "ignore";
  const { messageId } = message;
  if (messageId.startsWith(ASK_PREFIX) || message.idleCompaction != null) return "ignore";
  if (messageId.startsWith(replyPrefix(card.itemId))) return "reply";
  if (card.tool === "nabla_build_ask") {
    return message.creationSource === "server" ? "ignore" : "other";
  }
  const beside = message.creationSource === "web" && !messageId.startsWith(AWAY_PREFIX);
  return beside ? "other" : "ignore";
}

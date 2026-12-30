import {
  type NablaOrgMessageFrame,
  type OrchestrationV2TurnItem,
  ThreadId,
} from "@nabla-engine/contracts";
import { resolveEngineMcpToolId } from "@nabla-engine/shared/engineMcpToolPresentation";
import { compactDynamicToolOutput } from "@nabla-engine/shared/toolOutput";

import { isNablaEmbedded } from "./nablaEmbedded";

/** A message an agent sent to another session of its organization, and what became of it. */
export interface SentOrgMessage {
  /** The session it went to, `thread:<id>` or `shared:<id>`. */
  readonly to: string;
  readonly words: string;
  /** `held`: its owner decides first. `refused`: it went nowhere. */
  readonly state: "delivered" | "held" | "refused";
  readonly note: string;
}

const isRecord = (value: unknown): value is Readonly<Record<string, unknown>> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/**
 * The organization message a call sent, which the chat shows as a line of its own (Nabla D899).
 * Undefined for every other call, and for one whose words did not reach the page whole.
 */
export function sentOrgMessageOf(item: OrchestrationV2TurnItem): SentOrgMessage | undefined {
  if (item.type !== "dynamic_tool" || item.status !== "completed") return undefined;
  if (resolveEngineMcpToolId(item.toolName) !== "nabla_org_message_send") return undefined;
  if (!isNablaEmbedded()) return undefined;
  const answer = compactDynamicToolOutput(item.output)?.orgMessage;
  const { input } = item;
  if (answer === undefined || !isRecord(input)) return undefined;
  const { to, text } = input;
  if (typeof to !== "string" || typeof text !== "string" || text.trim() === "") return undefined;
  return { to: to.trim(), words: text.trim(), state: answer.state, note: answer.note ?? "" };
}

const idAfter = (address: string | null, kind: "thread" | "shared") =>
  address?.startsWith(`${kind}:`) === true && address.length > kind.length + 1
    ? address.slice(kind.length + 1)
    : null;

/** The thread of this engine an address names. */
export function orgMessageThread(address: NablaOrgMessageFrame["from"]): ThreadId | null {
  const id = idAfter(address, "thread");
  return id === null ? null : ThreadId.make(id);
}

/** The member's session an address names, by the id the organization region lists it under. */
export const orgMessageSession = (address: NablaOrgMessageFrame["from"]): string | null =>
  idAfter(address, "shared");

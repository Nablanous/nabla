import { resolveUserMessagePresentation } from "@nabla-engine/client-runtime/user-message";
import {
  EnvironmentId,
  NABLA_NETWORK_ENVIRONMENT_ID,
  NABLA_ORG_NOTICES_ROW,
  nablaOrgMessageFrame,
  type NablaOrgMessageFrame,
  type OrchestrationV2LinkedSender,
  type OrchestrationV2TurnItem,
  ThreadId,
} from "@nabla-engine/contracts";
import { resolveEngineMcpToolId } from "@nabla-engine/shared/engineMcpToolPresentation";
import { compactDynamicToolOutput } from "@nabla-engine/shared/toolOutput";

import { isNablaEmbedded } from "./nablaEmbedded";

/** A message an agent sent to another agent, and what became of it. */
export interface SentOrgMessage {
  /**
   * Where it went: a chat (`thread:<id>`), a member's session (`shared:<id>`) or an assistant
   * (`pa:<id>`, `chat:<id>`). For a recipient Nabla did not find, what the sender called it.
   */
  readonly to: string;
  /** What Nabla calls an assistant, else what the sender called the recipient. */
  readonly called?: string;
  readonly words: string;
  /** `waiting`: it is read in that session's next turn. `held`: its owner decides first. `refused`: it went nowhere. */
  readonly state: "delivered" | "held" | "waiting" | "refused";
  readonly note: string;
  /** When the sender asked for an answer by, ISO timestamp (`ask` only). */
  readonly deadlineAt?: string;
}

const isRecord = (value: unknown): value is Readonly<Record<string, unknown>> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const textOf = (value: unknown): string => (typeof value === "string" ? value.trim() : "");

/** An address of the Nabla network, or of a session of the organization. */
const ADDRESS = /^(?:thread|shared|pa|chat):\S+$/;

/**
 * The messages a call sent to other agents, one for each recipient, which the chat shows as lines of
 * their own (Nabla D899, D909). Undefined for every other call, and for one whose words did not
 * reach the page whole.
 */
export function sentOrgMessagesOf(
  item: OrchestrationV2TurnItem,
): ReadonlyArray<SentOrgMessage> | undefined {
  if (item.type !== "dynamic_tool" || item.status !== "completed") return undefined;
  const tool = resolveEngineMcpToolId(item.toolName);
  if (tool !== "nabla_org_message_send" && tool !== "nabla_network_send") return undefined;
  if (!isNablaEmbedded()) return undefined;
  const { input } = item;
  if (!isRecord(input)) return undefined;
  const to = textOf(input.to);
  const answer = compactDynamicToolOutput(item.output);
  if (tool === "nabla_org_message_send") {
    const words = textOf(input.text);
    const sent = answer?.orgMessage;
    if (sent === undefined || to === "" || words === "") return undefined;
    return [
      {
        to,
        words,
        state: sent.state,
        note: sent.note ?? "",
        ...(sent.deadlineAt === undefined ? {} : { deadlineAt: sent.deadlineAt }),
      },
    ];
  }
  const words = textOf(input.message);
  const sent = answer?.networkMessages;
  if (sent === undefined || to === "" || words === "") return undefined;
  // The sender may have written names: the answer has an address for each, in the same order.
  const written = to.split(",").map((one) => one.trim().replace(/^@/, ""));
  return sent.map(({ to: address, name, state, note }, index) => {
    const wrote = written.length === sent.length ? written[index]! : "";
    const called = name ?? (ADDRESS.test(wrote) ? undefined : wrote || undefined);
    return {
      to: address,
      ...(called === undefined ? {} : { called }),
      words,
      state: state === "sent" ? "delivered" : "refused",
      note: note ?? "",
    };
  });
}

/** A notice or answer prepended to a turn in an organization chat (Nabla D915). */
export interface ReceivedOrgNotice {
  readonly id: string;
  readonly kind: "tell" | "answer";
  /** Where the sender is (`thread:<id>`, `shared:<id>`), or null when unknown. */
  readonly from: string | null;
  readonly called: string | null;
  readonly sentAt: string;
  readonly words: string;
  /** The full block prepended to the turn for the agent. */
  readonly read: string;
}

/**
 * The notices and answers prepended to a turn (`nabla_org_notices`), one row per message, which
 * the chat shows like other organization messages (Nabla D915). Undefined outside Nabla or when
 * no readable notices reached the page.
 */
export function receivedOrgNoticesOf(
  item: OrchestrationV2TurnItem,
): ReadonlyArray<ReceivedOrgNotice> | undefined {
  if (item.type !== "dynamic_tool" || item.status !== "completed") return undefined;
  if (resolveEngineMcpToolId(item.toolName) !== NABLA_ORG_NOTICES_ROW) return undefined;
  if (!isNablaEmbedded()) return undefined;
  if (!isRecord(item.output) || !Array.isArray(item.output.notices)) return undefined;
  const read = typeof item.output.text === "string" ? item.output.text : "";
  const rows: Array<ReceivedOrgNotice> = [];
  for (const entry of item.output.notices) {
    if (!isRecord(entry)) continue;
    const id = textOf(entry.id);
    const kind = entry.kind === "answer" ? "answer" : entry.kind === "tell" ? "tell" : null;
    const words = typeof entry.text === "string" ? entry.text : "";
    const sentAt = textOf(entry.sentAt);
    const sender = isRecord(entry.from) ? entry.from : undefined;
    const address = textOf(sender?.address);
    const agent = textOf(sender?.agent);
    if (id === "" || kind === null || words.trim() === "") continue;
    rows.push({
      id,
      kind,
      from: address === "" ? null : address,
      called: agent === "" ? null : agent,
      sentAt,
      words,
      read,
    });
  }
  return rows.length === 0 ? undefined : rows;
}

/** A message of a chat, as its timeline and its queue hold it. */
type ChatWords = Parameters<typeof resolveUserMessagePresentation>[0] & {
  readonly linkedSender?: OrchestrationV2LinkedSender | undefined;
  readonly attachments?: ReadonlyArray<unknown> | undefined;
  readonly context?: { readonly records: ReadonlyArray<unknown> } | undefined;
};

/** What another agent, or a person of the organization, wrote into a chat. */
export interface ReceivedOrgMessage {
  /** Where the writer is, as `SentOrgMessage.to` says it; null when a person wrote it. */
  readonly from: string | null;
  /** The computer the writer's chat is on, where it is not the reader's. */
  readonly environmentId?: EnvironmentId;
  /** What the message calls its writer; null when a person wrote it, or it does not say. */
  readonly called: string | null;
  readonly words: string;
}

/**
 * The words of another agent in a user message: a session of the organization (Nabla D899), an
 * assistant such as Claude Duet, or another chat (Nabla D909). Null for the person's own message,
 * and for one that brings files, which only a bubble shows.
 */
export function receivedOrgMessageOf(message: ChatWords): ReceivedOrgMessage | null {
  const frame = nablaOrgMessageFrame(message);
  if (frame !== null) {
    const words = message.text.slice(frame.start, frame.end);
    return { from: frame.from, called: frame.agent, words };
  }
  const { linkedSender } = message;
  const senderThreadId = message.senderThreadId ?? undefined;
  if (linkedSender === undefined && senderThreadId === undefined) return null;
  if ((message.attachments?.length ?? 0) > 0 || (message.context?.records.length ?? 0) > 0) {
    return null;
  }
  const { attribution, text: words } = resolveUserMessagePresentation(message);
  if (attribution !== "agent" || words.trim() === "") return null;
  if (linkedSender === undefined) {
    return { from: `thread:${senderThreadId}`, called: null, words };
  }
  const called = linkedSender.title.trim() || null;
  // Nabla names an assistant by its address, and another computer's chat by its thread.
  return linkedSender.environmentId === NABLA_NETWORK_ENVIRONMENT_ID
    ? { from: linkedSender.threadId, called, words }
    : {
        from: `thread:${linkedSender.threadId}`,
        environmentId: linkedSender.environmentId,
        called,
        words,
      };
}

const idAfter = (address: string | null, kind: "thread" | "shared") =>
  address?.startsWith(`${kind}:`) === true && address.length > kind.length + 1
    ? address.slice(kind.length + 1)
    : null;

/** The thread an address names, on the computer the message came from. */
export function orgMessageThread(address: NablaOrgMessageFrame["from"]): ThreadId | null {
  const id = idAfter(address, "thread");
  return id === null ? null : ThreadId.make(id);
}

/** The member's session an address names, by the id the organization region lists it under. */
export const orgMessageSession = (address: NablaOrgMessageFrame["from"]): string | null =>
  idAfter(address, "shared");

/** An assistant's address, which only Nabla can draw; null for a chat's and a session's. */
export const orgMessageAssistant = (address: string | null): string | null =>
  address !== null && /^(?:pa|chat):\S+$/.test(address) ? address : null;

/** What an assistant is called when nobody gave its name: `pa:claude-duet` reads "Claude duet". */
export const assistantNameFrom = (address: string): string => {
  const words = address
    .slice(address.indexOf(":") + 1)
    .replace(/[._-]+/g, " ")
    .trim();
  return words === "" ? "Assistant" : words[0]!.toUpperCase() + words.slice(1);
};

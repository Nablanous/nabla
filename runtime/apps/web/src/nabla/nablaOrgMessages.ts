import { useAtomValue } from "@effect/atom-react";
import { Atom } from "effect/reactivity";

import { appAtomRegistry } from "../rpc/atomRegistry";
import { isNablaEmbedded, useNablaEmbedded } from "./nablaEmbedded";

export interface NablaOrgMessagePerson {
  readonly name: string;
  readonly initials: string;
}

/** One organization message Nabla reports (interface 6, `nabla:org-messages`). */
export type NablaOrgMessage =
  | {
      readonly messageId: string;
      readonly threadId: string;
      readonly kind: "agent";
      readonly person: NablaOrgMessagePerson;
      readonly you: boolean;
      readonly agent: { readonly name: string };
      readonly bodyStart: number;
      readonly bodyEnd: number;
    }
  | {
      readonly messageId: string;
      readonly threadId: string;
      readonly kind: "person";
      readonly person: NablaOrgMessagePerson;
      readonly you: boolean;
      readonly agent: null;
      readonly bodyStart: number;
      readonly bodyEnd: number;
    };

const NABLA_ORG_MESSAGES_LIMITS = {
  messages: 500,
  messageId: 512,
  threadId: 512,
  personName: 60,
  initials: 3,
  agentName: 60,
  bodyEnd: 120_000,
} as const;

// Same control and bidi character ban as `nablaOrgs.ts`, written with escapes only.
const CONTROL_CHARACTERS =
  /[\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]/;

type Fields = { readonly [key: string]: unknown };

function exactRecord(value: unknown, keys: ReadonlyArray<string>): Fields | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
  const prototype = Object.getPrototypeOf(value);
  if (prototype !== Object.prototype && prototype !== null) return null;
  const own = Object.keys(value);
  if (own.length !== keys.length || !keys.every((key) => Object.hasOwn(value, key))) return null;
  return value as Fields;
}

function text(value: unknown, max: number): string | null {
  if (typeof value !== "string") return null;
  const length = [...value].length;
  return length > 0 && length <= max && value.trim() === value && !CONTROL_CHARACTERS.test(value)
    ? value
    : null;
}

function readMessage(item: unknown): NablaOrgMessage | null {
  const fields = exactRecord(item, [
    "messageId",
    "threadId",
    "kind",
    "person",
    "you",
    "agent",
    "bodyStart",
    "bodyEnd",
  ]);
  if (fields === null) return null;
  const L = NABLA_ORG_MESSAGES_LIMITS;
  const messageId = text(fields.messageId, L.messageId);
  const threadId = text(fields.threadId, L.threadId);
  const kind = fields.kind;
  const personFields = exactRecord(fields.person, ["name", "initials"]);
  const personName = text(personFields?.name, L.personName);
  const initials = text(personFields?.initials, L.initials);
  const you = fields.you;
  const bodyStart = fields.bodyStart;
  const bodyEnd = fields.bodyEnd;
  if (
    messageId === null ||
    threadId === null ||
    personName === null ||
    initials === null ||
    typeof you !== "boolean" ||
    typeof bodyStart !== "number" ||
    typeof bodyEnd !== "number" ||
    !Number.isInteger(bodyStart) ||
    !Number.isInteger(bodyEnd) ||
    bodyStart < 0 ||
    bodyStart >= bodyEnd ||
    bodyEnd > L.bodyEnd
  ) {
    return null;
  }
  const person: NablaOrgMessagePerson = { name: personName, initials };
  if (kind === "person") {
    if (fields.agent !== null) return null;
    return { messageId, threadId, kind, person, you, agent: null, bodyStart, bodyEnd };
  }
  if (kind === "agent") {
    const agentFields = exactRecord(fields.agent, ["name"]);
    const agentName = text(agentFields?.name, L.agentName);
    if (agentName === null) return null;
    return {
      messageId,
      threadId,
      kind,
      person,
      you,
      agent: { name: agentName },
      bodyStart,
      bodyEnd,
    };
  }
  return null;
}

/**
 * The organization messages of a `nabla:org-messages` payload from Nabla's host (interface 6), else
 * null. Strict: any unexpected key, invalid field, out-of-range offset, duplicate `messageId`, or
 * list over 500 entries drops the whole message.
 */
export function readNablaOrgMessagesPayload(data: unknown): ReadonlyArray<NablaOrgMessage> | null {
  const message = exactRecord(data, ["type", "version", "messages"]);
  if (message === null || message.type !== "nabla:org-messages" || message.version !== 1) {
    return null;
  }
  if (
    !Array.isArray(message.messages) ||
    message.messages.length > NABLA_ORG_MESSAGES_LIMITS.messages
  ) {
    return null;
  }
  const out: NablaOrgMessage[] = [];
  const seen = new Set<string>();
  for (const item of message.messages) {
    const parsed = readMessage(item);
    if (parsed === null || seen.has(parsed.messageId)) return null;
    seen.add(parsed.messageId);
    out.push(parsed);
  }
  return out;
}

interface StoredOrgMessages {
  readonly list: ReadonlyArray<NablaOrgMessage>;
  readonly byId: ReadonlyMap<string, NablaOrgMessage>;
}

const nablaOrgMessagesAtom = Atom.make<StoredOrgMessages | null>(null).pipe(
  Atom.keepAlive,
  Atom.withLabel("nabla:org-messages"),
);

export function readNablaOrgMessages(): ReadonlyArray<NablaOrgMessage> | null {
  return appAtomRegistry.get(nablaOrgMessagesAtom)?.list ?? null;
}

export function setNablaOrgMessages(messages: ReadonlyArray<NablaOrgMessage> | null): void {
  if (messages === null) {
    appAtomRegistry.set(nablaOrgMessagesAtom, null);
    return;
  }
  const byId = new Map<string, NablaOrgMessage>();
  for (const message of messages) byId.set(message.messageId, message);
  appAtomRegistry.set(nablaOrgMessagesAtom, { list: messages, byId });
}

function matchMessage(
  stored: StoredOrgMessages | null,
  messageId: string,
  threadId?: string | null,
): NablaOrgMessage | null {
  const found = stored?.byId.get(messageId) ?? null;
  if (found === null) return null;
  if (threadId !== undefined && threadId !== null && found.threadId !== threadId) return null;
  return found;
}

/** The org-message record for `messageId` when inside Nabla, else null (standalone invariant). */
export function nablaOrgMessageFor(
  messageId: string,
  threadId?: string | null,
): NablaOrgMessage | null {
  if (!isNablaEmbedded()) return null;
  return matchMessage(appAtomRegistry.get(nablaOrgMessagesAtom), messageId, threadId);
}

export function useNablaOrgMessage(
  messageId: string,
  threadId?: string | null,
): NablaOrgMessage | null {
  const embedded = useNablaEmbedded();
  const stored = useAtomValue(nablaOrgMessagesAtom);
  if (!embedded) return null;
  return matchMessage(stored, messageId, threadId);
}

/** Event-line sender label (multiplayer spec 5.2). */
export function nablaOrgMessageLabel(message: NablaOrgMessage): string {
  if (message.kind === "agent") {
    return message.you
      ? `Your ${message.agent.name} agent sent a message`
      : `${message.person.name}'s ${message.agent.name} agent sent a message`;
  }
  return message.you ? "You sent a message" : `${message.person.name} sent a message`;
}

export function nablaOrgMessageFirstLine(body: string): string {
  return (
    body
      .split(/\r?\n/)
      .find((line) => line.trim().length > 0)
      ?.trim() ?? ""
  );
}

export function nablaOrgMessageToggleLabel(message: NablaOrgMessage, firstLine: string): string {
  const label = nablaOrgMessageLabel(message);
  return firstLine.length > 0 ? `${label}, ${firstLine}` : label;
}

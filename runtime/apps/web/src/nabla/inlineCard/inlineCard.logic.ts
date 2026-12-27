import {
  isCredentialFreeText,
  isNablaCapabilityText,
  NABLA_CAPABILITY_CONNECTION_STATUS,
  type NablaBuildCapabilityInput,
  type NablaCapabilityActionCard,
  type NablaCapabilityActionStatus,
  type NablaCapabilityDecision,
} from "@nabla-engine/contracts";

import type { NablaApp } from "../connectApps/appConnections";

export type InlineCardLang = "en" | "ko";

/** The card's language: Korean for a Korean app, else English. */
export const inlineCardLang = (locale: string): InlineCardLang =>
  locale.toLowerCase().startsWith("ko") ? "ko" : "en";

const SECRET_FIELD = /"(?:token|password|secret|api[_-]?key|authorization|cookie)"\s*:/iu;

// 빌더의 계획·거절 사유와 채팅의 원문 폴백은 검증된 표시 카드를 거치지 않을 수도 있다.
export function cardText(value: string, fallback: string): string {
  return isNablaCapabilityText(value) &&
    !SECRET_FIELD.test(value) &&
    !/\b[a-z][a-z0-9+.-]*:\/\/|\bwww\./iu.test(value)
    ? value
    : fallback;
}

/**
 * What a decision covers, for the window that shows all of it. Addresses stay, as plain text: the
 * person must see where an agent is told to go. A line that looks like a secret is hidden with the
 * one after it, where its value may stand.
 */
export function reviewText(value: string, hidden: string): string {
  const safe = (text: string) => isCredentialFreeText(text) && !SECRET_FIELD.test(text);
  if (safe(value)) return value;
  const lines = value.split("\n");
  const hides = (index: number) =>
    !safe(lines[index] ?? "") || (index > 0 && !safe(`${lines[index - 1]}\n${lines[index]}`));
  return lines
    .flatMap((line, index) =>
      !hides(index) ? [line] : index > 0 && hides(index - 1) ? [] : [hidden],
    )
    .join("\n");
}

export interface Shown {
  readonly status: NablaCapabilityActionStatus;
  readonly error_message?: string;
}

interface ProposalMessage {
  readonly threadId: string;
  readonly messageId: string;
}

/** The one agent a proposal adds to, when it doesn't create one. */
export function targetOf(suggestion: NablaBuildCapabilityInput): string | undefined {
  if (suggestion.agent) return undefined;
  return suggestion.items.find(({ target_agent_id }) => target_agent_id !== undefined)
    ?.target_agent_id;
}

/** A new agent's one decision: the installed agent it runs on and every item the person kept. */
export function agentDecision(
  suggestion: NablaBuildCapabilityInput,
  message: ProposalMessage,
  kept: ReadonlyArray<string>,
  baseAgent: string | undefined,
): NablaCapabilityDecision | null {
  if (!suggestion.agent || baseAgent === undefined) return null;
  return {
    ...message,
    suggestion,
    action: "accept",
    baseAgent,
    ...(kept.length > 0 ? { selected_ids: [...kept] } : {}),
  };
}

/** One item's own decision, for the agent the proposal adds to. */
export function itemDecision(
  suggestion: NablaBuildCapabilityInput,
  message: ProposalMessage,
  itemId: string,
): NablaCapabilityDecision | null {
  const target = targetOf(suggestion);
  if (target === undefined) return null;
  return {
    ...message,
    suggestion,
    action: "accept",
    target_agent_id: target,
    selected_ids: [itemId],
  };
}

/** An app's state on one agent, as a card shows it. */
export function appStatusOf(
  catalog: ReadonlyArray<NablaApp> | null,
  appId: string,
  agentId: string,
): Shown {
  const status = catalog?.find(({ id }) => id === appId)?.agents[agentId];
  if (status === undefined) return { status: "pending" };
  if (status.state === "failed") return { status: "failed", error_message: status.reason };
  return { status: NABLA_CAPABILITY_CONNECTION_STATUS[status.state] };
}

/**
 * What a proposal's card shows. A card this device saw settle keeps that, unless its handle here
 * says the same and can still open what it made. An app nobody pressed shows where Connect Apps has it.
 */
export function shownCard(
  display: NablaCapabilityActionCard,
  live: NablaCapabilityActionCard | undefined,
  stored: NablaCapabilityActionCard | null,
  app?: Shown,
): NablaCapabilityActionCard {
  if (stored !== null && live?.status !== stored.status) return stored;
  const card = live ?? display;
  if (app === undefined || card.status !== "pending" || card.action === "unsupported") return card;
  return app.status === "pending" ? card : { ...card, ...app };
}

/** The card a person put away after it failed: Nabla keeps what it recorded. */
export function closedCard(card: NablaCapabilityActionCard): NablaCapabilityActionCard {
  const { error_message: _error, result: _result, ...rest } = card;
  return { ...rest, status: "declined" };
}

/** Which of a card's names its reply made (after ✓) and left out (after ✕). */
function outcomeOf(
  reply: string,
  names: ReadonlyArray<string>,
): ReadonlyMap<string, "made" | "left"> {
  const [line = ""] = reply.split("\n");
  const [made = "", left = ""] = line.startsWith("✕ ")
    ? ["", line.slice(2)]
    : line.replace(/^✓ /u, "").split("  ✕ ");
  const listed = (part: string, name: string) =>
    part === name ||
    part.startsWith(`${name}, `) ||
    part.endsWith(`, ${name}`) ||
    part.includes(`, ${name}, `);
  const outcome = new Map<string, "made" | "left">();
  for (const name of names) {
    if (made !== "" && listed(made, name)) outcome.set(name, "made");
    else if (left !== "" && listed(left, name)) outcome.set(name, "left");
  }
  return outcome;
}

/** The reply a builder card sends when the person cancels it, which saves nothing. */
export const CANCELLED_REPLY = "Cancelled";

/**
 * How a builder card's reply reads for `name`: made, left out, cancelled, or a failure the agent was
 * told. A reply the timeline doesn't hold yet reads as still on its way.
 */
export function replyShown(reply: string, name: string): Shown {
  if (reply === CANCELLED_REPLY) return { status: "declined" };
  switch (outcomeOf(reply, [name]).get(name)) {
    case "made":
      return { status: "succeeded" };
    case "left":
      return { status: "declined" };
  }
  const [line = ""] = reply.split("\n");
  if (line.startsWith("✓")) return { status: "succeeded" };
  return line.startsWith("✕ ")
    ? { status: "failed", error_message: line.slice(2) }
    : { status: "running" };
}

/** Where a builder card stands: its reply once given, else its save. */
export function builderShown(
  card: {
    readonly reply: string | null;
    readonly busy: boolean;
    readonly problem: { readonly title: string } | null;
  },
  name: string,
): Shown {
  if (card.reply !== null) return replyShown(card.reply, name);
  if (card.busy) return { status: "running" };
  return card.problem === null
    ? { status: "pending" }
    : { status: "failed", error_message: card.problem.title };
}

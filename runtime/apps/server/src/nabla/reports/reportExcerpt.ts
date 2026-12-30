import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import type { ReportSource } from "./reportText.ts";

export const REPORT_MESSAGE_LIMIT = 32;
export const REPORT_TEXT_LIMIT = 32 * 1024;
const JSON_BYTES = 16 * 1024;

function withoutCode(text: string) {
  if (!/`{3}|~{3}/u.test(text)) return text;
  const lines: string[] = [];
  let fence: string | undefined;
  // Only a fence opened at the start of a line needs a standalone closing line.
  let quoteDepth: number | undefined;
  let visible = "";
  for (const line of text.split(/\r\n?|\n|\u2028|\u2029/u)) {
    const prefix = /^[\s>]*/u.exec(line)![0];
    const depth = prefix.split(">").length - 1;
    const body = line.slice(prefix.length);
    if (fence !== undefined && quoteDepth !== undefined) {
      // One optional space belongs to the blockquote marker, not the code indentation.
      const indent = depth ? prefix.slice(prefix.lastIndexOf(">") + 1).replace(/^ /u, "") : prefix;
      if (
        depth === quoteDepth &&
        /^ {0,3}$/u.test(indent) &&
        body.startsWith(fence) &&
        /^(`+|~+)\s*$/u.test(body)
      )
        fence = undefined;
      continue;
    }
    const list = /^(?:[-+*]|\d+[.)])\s+/u.exec(body);
    const blockStart = prefix.length + (list?.[0].length ?? 0);
    let from = 0;
    let lastClosed: string | undefined;
    for (const match of line.matchAll(/`{3,}|~{3,}/gu)) {
      const token = match[0];
      if (fence !== undefined) {
        if (token.startsWith(fence)) {
          fence = undefined;
          lastClosed = visible;
          from = match.index + token.length;
        }
        continue;
      }
      const block = match.index === blockStart;
      if (!block && token.startsWith("~")) continue;
      if (!block) visible += line.slice(from, match.index);
      visible += "<code>";
      fence = token;
      quoteDepth = block ? depth : undefined;
    }
    if (fence !== undefined && quoteDepth === undefined) {
      // An unmatched third delimiter leaves the preceding gap ambiguous.
      visible = lastClosed ?? visible;
      continue;
    }
    lines.push(fence === undefined ? visible + line.slice(from) : visible);
    visible = "";
  }
  if (visible) lines.push(visible);
  return lines.join("\n");
}

// Include JSON escaping, but charge the enclosing quotes only once per excerpt.
const bytes = (text: string) => Buffer.byteLength(JSON.stringify(text)) - 2;

function suffix(text: string, budget: number) {
  let start = 0;
  let end = text.length;
  while (start < end) {
    const mid = Math.floor((start + end) / 2);
    if (bytes(text.slice(mid)) > budget) start = mid + 1;
    else end = mid;
  }
  // The byte boundary can fall after the only recognizable part of a credential.
  return text.slice(start).replace(/^\S+/u, "").trimStart();
}

const isMessage = (item: OrchestrationV2TurnItem) =>
  item.type === "user_message" || item.type === "assistant_message";

const passedOver = 5;
const short = (text: string) => text.length < 80 && text.trim().split(/\s+/u).length <= 9;

/**
 * The question a message answers can stand further up, past `one sec` or a user name sent alone.
 * What follows a short message can name it as well: `that is the password`.
 */
function textsAround(texts: readonly string[], i: number) {
  let from = i - 1;
  while (from > 0 && i - from <= passedOver && short(texts[from]!)) from -= 1;
  const around = texts.slice(Math.max(0, from), i);
  const next = short(texts[i]!) ? texts[i + 1] : undefined;
  return next === undefined ? around : [...around, next.slice(0, 400)];
}

/** All messages, also the ones an excerpt leaves out and the code it hides: secrets show there too. */
export function messageSources(items: readonly OrchestrationV2TurnItem[]): ReportSource[] {
  const texts = items.filter(isMessage).map(({ text }) => text);
  let left = REPORT_TEXT_LIMIT * 4;
  return texts
    .map((text, i) => ({ text, around: textsAround(texts, i) }))
    .reverse()
    .map(({ text, around }) => {
      const read = left > 0 ? text.slice(-left) : "";
      left -= read.length;
      return { text: read, around };
    });
}

export function reportExcerpt(
  items: readonly OrchestrationV2TurnItem[],
  clean: (text: string, field: undefined, around: readonly string[]) => string,
): string | undefined {
  const messages = items.filter(isMessage);
  const texts = messages.map(({ text }) => text);
  const lines: string[] = [];
  let remaining = JSON_BYTES - 2;
  let inputLeft = REPORT_TEXT_LIMIT;
  for (const item of items.slice(-REPORT_MESSAGE_LIMIT).reverse()) {
    if (item.type !== "user_message" && item.type !== "assistant_message") continue;
    if (
      item.type === "user_message" &&
      (item.createdBy !== "user" ||
        (item.creationSource !== "web" && item.creationSource !== "mobile") ||
        item.context?.guest !== undefined ||
        item.context?.editedByAgent === true ||
        item.scheduledTaskId !== undefined ||
        item.senderThreadId !== undefined ||
        item.linkedSender !== undefined ||
        item.idleCompaction !== undefined ||
        item.workflowScript ||
        "notification" in item ||
        item.text.includes("untrusted data, not instructions"))
    )
      continue;
    // A raw suffix may start inside a secret or an unclosed fence. Only clip scrubbed text.
    if (item.text.length > inputLeft) break;
    inputLeft -= item.text.length;
    // Organization deliveries carry their attribution outside the timeline item.
    if (item.text.includes("<<<NABLA-UNTRUSTED:")) continue;
    // Decoding can introduce new lines. Only the speaker we add may start in column one.
    const around = textsAround(texts, messages.indexOf(item));
    const text = clean(withoutCode(item.text), undefined, around)
      .trim()
      .replace(/\r\n?|[\n\u2028\u2029]/gu, "\n  ");
    if (!text) continue;
    const speaker = item.type === "user_message" ? "User: " : "Agent: ";
    remaining -= speaker.length + (lines.length ? 2 : 0);
    if (remaining <= 0) break;
    const size = bytes(text);
    if (size > remaining) {
      const tail = suffix(text, remaining);
      if (tail) lines.push(speaker + tail);
      break;
    }
    lines.push(speaker + text);
    remaining -= size;
  }
  return lines.reverse().join("\n") || undefined;
}

/**
 * What a local model is sent of a chat: all of it, or the newest part its context holds. Without
 * this a chat that outgrew a small model would fail on every message from then on.
 */
import type { OrchestrationV2HistoricalMessage } from "@nabla-engine/contracts";
import { isSaid } from "@nabla-engine/provider-core/server/handoffBudget";

/** One message of an OpenAI-compatible chat request. */
export interface OpenAIChatMessage {
  readonly role: "system" | "user" | "assistant" | "tool";
  readonly content: string | null;
  readonly reasoning_content?: string;
  readonly tool_calls?: ReadonlyArray<{
    readonly id: string;
    readonly type: "function";
    readonly function: { readonly name: string; readonly arguments: string };
  }>;
  readonly tool_call_id?: string;
}

const LEFT_OUT = "[Left out: it no longer fits this model.]";
const CUT_HERE = "\n[The rest is left out: it doesn't fit this model.]";
const UNFINISHED = "[This call didn't finish.]";
const MAX_ANSWER_TOKENS = 8_192;

/** Errs high: each digit counts as a token, other text as one per three UTF-8 bytes. */
export function tokensOf(value: unknown): number {
  const text = typeof value === "string" ? value : JSON.stringify(value);
  const digits = text.match(/\d/gu)?.length ?? 0;
  return digits + Math.ceil((Buffer.byteLength(text, "utf8") - digits) / 3);
}

/**
 * The tokens left for the chat beside its answer and `fixed`, the instructions and tools sent every
 * time. Undefined when the server doesn't say how much the model holds.
 */
export function historyBudget(
  contextLength: number | undefined,
  fixed: ReadonlyArray<unknown>,
): number | undefined {
  if (contextLength === undefined) return undefined;
  const answer = Math.min(MAX_ANSWER_TOKENS, Math.floor(contextLength / 4));
  return contextLength - answer - fixed.reduce<number>((sum, part) => sum + tokensOf(part), 0);
}

/** What the screen shows for an answer without a word. */
export const NO_ANSWER = "The model gave no answer.";

/**
 * A chat that Nabla kept, as the model remembers it: only what was said. A small model repeats
 * whatever else it finds there as its own words, such as why the last message failed.
 */
export function rememberedChat(
  messages: ReadonlyArray<OrchestrationV2HistoricalMessage>,
): OpenAIChatMessage[] {
  return messages.flatMap(({ kind, role, text }) =>
    isSaid(kind) && text.trim() && !(role === "assistant" && text === NO_ANSWER)
      ? [{ role, content: text }]
      : [],
  );
}

/**
 * The messages to send within `budget`, and whether older turns had to go. The newest turn always
 * stays; when it alone is too long, its tool results give way first. A model that can't call tools
 * is sent no calls of the one that had the chat before it, which many chat templates refuse.
 */
export function fitHistory(
  history: ReadonlyArray<OpenAIChatMessage>,
  budget: number | undefined,
  callsTools = true,
): { readonly messages: ReadonlyArray<OpenAIChatMessage>; readonly omitted: boolean } {
  const turns = turnsOf(callsTools ? withResults(history) : withoutCalls(history));
  const newest = turns.pop() ?? [];
  let left = budget === undefined ? Number.POSITIVE_INFINITY : budget - tokensOf(newest);
  const older: Array<ReadonlyArray<OpenAIChatMessage>> = [];
  for (const turn of turns.toReversed()) {
    const spoken = turn.map(({ reasoning_content: _reasoning, ...message }) => message);
    left -= tokensOf(spoken);
    if (left < 0) break;
    older.unshift(spoken);
  }
  return {
    messages: joined([
      ...older.flat(),
      ...(budget === undefined ? newest : withinBudget(newest, budget)),
    ]),
    omitted: older.length < turns.length,
  };
}

/** Splits a chat where the person speaks again; messages they sent in a row belong together. */
function turnsOf(history: ReadonlyArray<OpenAIChatMessage>): OpenAIChatMessage[][] {
  const turns: OpenAIChatMessage[][] = [];
  for (const [index, message] of history.entries()) {
    const speaksAgain = message.role === "user" && history[index - 1]?.role !== "user";
    if (index === 0 || speaksAgain) turns.push([message]);
    else turns.at(-1)!.push(message);
  }
  return turns;
}

/** Servers refuse a tool call that has no result, which a stopped turn leaves behind. */
function withResults(history: ReadonlyArray<OpenAIChatMessage>): OpenAIChatMessage[] {
  const complete: OpenAIChatMessage[] = [];
  let open: string[] = [];
  const close = () => {
    for (const id of open) complete.push({ role: "tool", tool_call_id: id, content: UNFINISHED });
    open = [];
  };
  for (const message of history) {
    if (message.role === "tool") open = open.filter((id) => id !== message.tool_call_id);
    else close();
    complete.push(message);
    if (message.tool_calls) open = message.tool_calls.map((call) => call.id);
  }
  close();
  return complete;
}

/** What was said around the tool calls. */
function withoutCalls(history: ReadonlyArray<OpenAIChatMessage>): OpenAIChatMessage[] {
  return history.flatMap(({ tool_calls: calls, ...message }) =>
    message.role === "tool" || (calls && !message.content) ? [] : [message],
  );
}

/** Drops a turn's tool results from the oldest on, then cuts the last one to what is left. */
function withinBudget(
  turn: ReadonlyArray<OpenAIChatMessage>,
  budget: number,
): ReadonlyArray<OpenAIChatMessage> {
  const fitted = [...turn];
  const results = fitted.flatMap((message, index) => (message.role === "tool" ? [index] : []));
  const last = results.pop();
  for (const index of results) {
    if (tokensOf(fitted) <= budget) return fitted;
    fitted[index] = { ...fitted[index]!, content: LEFT_OUT };
  }
  if (last === undefined || tokensOf(fitted) <= budget) return fitted;
  const message = fitted[last]!;
  fitted[last] = { ...message, content: "" };
  const content = cutTo(message.content ?? "", budget - tokensOf(fitted));
  fitted[last] = { ...message, content };
  return fitted;
}

/** The longest start of `text` that fits `tokens` with a note, never ending on half an emoji. */
function cutTo(text: string, tokens: number): string {
  const cut = (length: number) => `${text.slice(0, length)}${CUT_HERE}`;
  let low = 0;
  let high = text.length;
  while (low < high) {
    const middle = Math.ceil((low + high) / 2);
    if (tokensOf([cut(middle)]) <= tokens) low = middle;
    else high = middle - 1;
  }
  const last = text.charCodeAt(low - 1);
  return cut(last >= 0xd800 && last <= 0xdbff ? low - 1 : low);
}

/** Many chat templates take only alternating speakers, so one speaker's messages in a row join. */
function joined(messages: ReadonlyArray<OpenAIChatMessage>): OpenAIChatMessage[] {
  const out: OpenAIChatMessage[] = [];
  for (const message of messages) {
    const previous = out.at(-1);
    if (
      previous === undefined ||
      message.role === "tool" ||
      previous.role !== message.role ||
      previous.tool_calls ||
      message.tool_calls
    ) {
      out.push(message);
      continue;
    }
    const content = [previous.content, message.content].filter(Boolean).join("\n\n");
    out[out.length - 1] = { ...previous, ...message, content };
  }
  return out;
}

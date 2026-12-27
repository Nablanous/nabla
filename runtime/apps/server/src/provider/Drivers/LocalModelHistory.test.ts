import { describe, expect, it } from "vite-plus/test";

import {
  fitHistory,
  historyBudget,
  NO_ANSWER,
  type OpenAIChatMessage,
  rememberedChat,
  tokensOf,
} from "./LocalModelHistory.ts";

const user = (content: string): OpenAIChatMessage => ({ role: "user", content });
const assistant = (content: string, reasoning?: string): OpenAIChatMessage => ({
  role: "assistant",
  content,
  ...(reasoning === undefined ? {} : { reasoning_content: reasoning }),
});
const calls = (...ids: ReadonlyArray<string>): OpenAIChatMessage => ({
  role: "assistant",
  content: null,
  tool_calls: ids.map((id) => ({
    id,
    type: "function",
    function: { name: "read_file", arguments: "{}" },
  })),
});
const result = (id: string, content: string): OpenAIChatMessage => ({
  role: "tool",
  tool_call_id: id,
  content,
});

describe("tokensOf", () => {
  it("counts every digit and every three other bytes", () => {
    expect(tokensOf("")).toBe(0);
    expect(tokensOf("abcdef")).toBe(2);
    expect(tokensOf("2026")).toBe(4);
    // One Korean syllable is three UTF-8 bytes.
    expect(tokensOf("안녕")).toBe(2);
    expect(tokensOf({ a: "b" })).toBe(Math.ceil('{"a":"b"}'.length / 3));
  });
});

describe("historyBudget", () => {
  it("leaves room for the answer, the instructions and the tools", () => {
    expect(historyBudget(undefined, ["abc"])).toBeUndefined();
    expect(historyBudget(4_000, ["abcdef"])).toBe(4_000 - 1_000 - 2);
    // A large model keeps a fixed share for its answer.
    expect(historyBudget(131_072, [])).toBe(131_072 - 8_192);
  });
});

describe("rememberedChat", () => {
  it("keeps what was said, and nothing a model would repeat as its own words", () => {
    const kept = (kind: string, text: string) =>
      ({ role: kind === "user_message" ? "user" : "assistant", kind, text }) as never;
    expect(
      rememberedChat([
        kept("user_message", "Run it"),
        kept("command_execution", "Command: npm test\nExit code: 1\nfailed"),
        kept("file_change", "File change: a.txt"),
        kept("assistant_message", "One test fails."),
        kept("proposed_plan", "1. Fix it"),
        kept("user_message", "Fix it"),
        kept("error", "This model isn't running."),
        kept("run_interrupt_result", "Interrupted"),
        kept("user_message", "Again"),
        kept("assistant_message", NO_ANSWER),
        kept("user_message", " "),
      ]),
    ).toEqual([
      user("Run it"),
      assistant("One test fails."),
      assistant("1. Fix it"),
      user("Fix it"),
      user("Again"),
    ]);
  });
});

describe("fitHistory", () => {
  it("sends the whole chat when it fits or when the size is unknown", () => {
    const history = [user("One"), assistant("1"), user("Two"), assistant("2"), user("Three")];
    for (const budget of [undefined, 10_000]) {
      expect(fitHistory(history, budget)).toEqual({ messages: history, omitted: false });
    }
  });

  it("drops the oldest turns whole and always keeps the newest", () => {
    const history = [
      user("a".repeat(300)),
      assistant("b".repeat(300)),
      user("c".repeat(300)),
      calls("call_1"),
      result("call_1", "d".repeat(300)),
      assistant("e"),
      user("Now"),
    ];
    const newest = tokensOf([user("Now")]);
    const second = tokensOf(history.slice(2, 6));
    expect(fitHistory(history, newest + second)).toEqual({
      messages: history.slice(2),
      omitted: true,
    });
    // A turn is kept or dropped as one: a tool result never loses its call.
    expect(fitHistory(history, newest + second - 1)).toEqual({
      messages: [user("Now")],
      omitted: true,
    });
    expect(fitHistory(history, -5)).toEqual({ messages: [user("Now")], omitted: true });
  });

  it("sends the thinking of the newest turn only", () => {
    const { messages } = fitHistory(
      [user("One"), assistant("1", "older thought"), user("Two"), assistant("2", "new thought")],
      undefined,
    );
    expect(messages).toEqual([
      user("One"),
      assistant("1"),
      user("Two"),
      assistant("2", "new thought"),
    ]);
  });

  it("gives up the newest turn's tool results from the oldest, then cuts the last", () => {
    const turn = [
      user("Read them"),
      calls("call_1", "call_2"),
      result("call_1", "x".repeat(3_000)),
      result("call_2", "y".repeat(3_000)),
    ];
    const first = fitHistory(turn, 1_200);
    expect(first.omitted).toBe(false);
    expect(first.messages[2]!.content).toBe("[Left out: it no longer fits this model.]");
    expect(first.messages[3]).toEqual(turn[3]);

    const { messages } = fitHistory(turn, 500);
    const cut = messages[3]!.content!;
    expect(cut).toMatch(/^y+\n\[The rest is left out: it doesn't fit this model\.\]$/u);
    expect(tokensOf(messages)).toBeLessThanOrEqual(500);
    expect(tokensOf(messages)).toBeGreaterThan(480);
    // Even with no room at all the model learns that something is missing.
    expect(fitHistory(turn, 0).messages[3]!.content).toBe(
      "\n[The rest is left out: it doesn't fit this model.]",
    );
  });

  it("never cuts an emoji in half", () => {
    const turn = [user("Read"), calls("call_1"), result("call_1", "😀".repeat(500))];
    for (let budget = 200; budget < 212; budget += 1) {
      expect(fitHistory(turn, budget).messages[2]!.content!.isWellFormed()).toBe(true);
    }
  });

  it("answers a tool call that a stopped turn left open", () => {
    const stopped = "[This call didn't finish.]";
    expect(
      fitHistory(
        [user("Go"), calls("call_1", "call_2"), result("call_1", "done"), user("Go on")],
        undefined,
      ).messages,
    ).toEqual([
      user("Go"),
      calls("call_1", "call_2"),
      result("call_1", "done"),
      result("call_2", stopped),
      user("Go on"),
    ]);
    // Some servers number the calls of every request from zero again.
    expect(
      fitHistory([user("Go"), calls("call_0"), result("call_0", "done"), calls("call_0")], 10_000)
        .messages,
    ).toEqual([
      user("Go"),
      calls("call_0"),
      result("call_0", "done"),
      calls("call_0"),
      result("call_0", stopped),
    ]);
  });

  it("leaves the tool calls out for a model that can't call tools", () => {
    const history = [
      user("Read it"),
      calls("call_1"),
      result("call_1", "text"),
      { ...calls("call_2"), content: "One more." },
      result("call_2", "more"),
      assistant("Done"),
      user("Thanks"),
    ];
    expect(fitHistory(history, undefined, false).messages).toEqual([
      user("Read it"),
      assistant("One more.\n\nDone"),
      user("Thanks"),
    ]);
  });

  it("joins what one speaker says in a row, which many chat templates refuse", () => {
    expect(
      fitHistory(
        [
          user("Earlier messages:"),
          user("Hello"),
          assistant("Hi"),
          assistant("Welcome"),
          user("?"),
        ],
        undefined,
      ).messages,
    ).toEqual([user("Earlier messages:\n\nHello"), assistant("Hi\n\nWelcome"), user("?")]);
  });
});

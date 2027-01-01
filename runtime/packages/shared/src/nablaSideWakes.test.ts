import { describe, expect, it } from "vite-plus/test";
import { type OrchestrationV2Run, ProviderThreadId } from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";

import { isBesideConversation, latestConversationRun } from "./nablaSideWakes.ts";

const person = ProviderThreadId.make("person");
const round = ProviderThreadId.make("round");

const run = (
  ordinal: number,
  providerThreadId: ProviderThreadId,
  changes: Partial<OrchestrationV2Run> = {},
) =>
  ({
    ordinal,
    providerThreadId,
    status: "completed",
    startedAt: DateTime.makeUnsafe(ordinal),
    completedAt: DateTime.makeUnsafe(ordinal),
    ...changes,
  }) as OrchestrationV2Run;

const chat = [run(1, person), run(2, round), run(3, person)];
const woken = run(4, round, { besideConversation: true });

describe("isBesideConversation", () => {
  it.each([
    ["the side turn's own news", round, 4, true],
    ["news from before the side turn", round, 2, true],
    ["news of a session that ran nothing yet", round, null, true],
    ["the session's next turn of the conversation", round, 5, false],
    ["news of another session", person, 3, false],
  ])("%s", (_case, id, lastRunOrdinal, beside) => {
    expect(isBesideConversation({ id, lastRunOrdinal }, [...chat, woken])).toBe(beside);
  });

  it("leaves a thread without side turns alone", () => {
    expect(isBesideConversation({ id: round, lastRunOrdinal: 2 }, chat)).toBe(false);
  });
});

describe("latestConversationRun", () => {
  const failed = (lastRunOrdinal: number) => ({
    runs: [...chat, run(4, round, { status: "failed", startedAt: null })],
    providerThreads: [
      { id: round, lastRunOrdinal },
      { id: person, lastRunOrdinal: 3 },
    ],
  });

  it.each([
    ["a side turn ran last", { runs: [...chat, woken], providerThreads: [] }, 3],
    [
      "the last turn was rolled back",
      {
        runs: [...chat.slice(0, 2), run(3, person, { status: "rolled_back" })],
        providerThreads: [],
      },
      2,
    ],
    ["the last turn left the queue but never reached its session", failed(2), 3],
    ["the last turn reached its session and failed to start", failed(4), 4],
    ["nothing ran yet", { runs: [], providerThreads: [] }, undefined],
  ])("%s", (_case, thread, ordinal) => {
    expect(latestConversationRun(thread)?.ordinal).toBe(ordinal);
  });
});

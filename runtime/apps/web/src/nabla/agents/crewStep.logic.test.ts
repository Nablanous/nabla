import type { OrchestrationV2ProjectedTurnItem } from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import { expect, it } from "vite-plus/test";

import { nablaCrewStep } from "./crewStep.logic";

const NOW = DateTime.makeUnsafe(Date.parse("2026-12-23T09:00:00Z"));

const rows = (...items: ReadonlyArray<Record<string, unknown>>) =>
  items.map((item, position) => ({
    position,
    visibility: "local",
    sourceThreadId: "thread-1",
    sourceItemId: `item-${position}`,
    item: {
      id: `item-${position}`,
      threadId: "thread-1",
      runId: "run-1",
      title: null,
      status: "completed",
      startedAt: NOW,
      completedAt: null,
      updatedAt: NOW,
      ...item,
    },
  })) as unknown as ReadonlyArray<OrchestrationV2ProjectedTurnItem>;

const read = { type: "file_search", pattern: "session", results: [] };
const command = { type: "command_execution", input: "npm test" };

it("says the step that runs now, the latest of several", () => {
  expect(nablaCrewStep(rows(read, { ...command, status: "running" }), undefined)).toBe(
    "Running npm test",
  );
  const both = rows(
    { ...command, input: "npm run build", status: "running" },
    { ...command, status: "running" },
  );
  expect(nablaCrewStep(both, undefined)).toBe("Running npm test");
});

it("says nothing while the agent thinks, writes or is done", () => {
  expect(nablaCrewStep([], undefined)).toBeNull();
  expect(nablaCrewStep(rows(command), undefined)).toBeNull();
  const thought = { type: "reasoning", text: "Two places read it", status: "running" };
  const answer = { type: "assistant_message", text: "I found", status: "running" };
  expect(nablaCrewStep(rows(command, thought, answer), undefined)).toBeNull();
});

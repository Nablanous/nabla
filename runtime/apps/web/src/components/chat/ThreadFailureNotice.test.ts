import type { ThreadStructure } from "@nabla-engine/client-runtime/state/shell";
import * as DateTime from "effect/DateTime";
import { expect, it } from "vite-plus/test";

import { findThreadErrorRowId, shortFailureReason } from "./ThreadFailureNotice";

type Turn = "completed" | "working" | { readonly class: string; readonly message: string };

function threadWithTurns(turns: ReadonlyArray<Turn>) {
  return {
    runs: turns.map((turn, index) => ({
      id: `run-${index}`,
      ordinal: index,
      completedAt: turn === "working" ? null : DateTime.makeUnsafe(index),
    })),
    visibleTurnItems: turns.flatMap((turn, index) =>
      typeof turn === "string"
        ? []
        : [
            {
              item: {
                id: `error-${index}`,
                runId: `run-${index}`,
                type: "error",
                status: "failed",
                failure: turn,
              },
            },
          ],
    ),
  } as unknown as ThreadStructure;
}

const LOST = { class: "provider_error", message: "Connection lost" };
const LIMIT = { class: "usage_limit", message: "Usage limit reached" };

it.each<[string, ReadonlyArray<Turn>, string, string | null]>([
  ["the last turn's row has its failure", [LOST, LOST], LOST.message, "error-1"],
  ["the row keeps it while a new turn starts", [LOST, "working"], LOST.message, "error-0"],
  ["no row has a later crash between turns", [LOST, "completed"], LOST.message, null],
  ["no row prints a usage limit", [LIMIT], LIMIT.message, null],
  ["no row has another error", [LOST], "Could not send the message", null],
])("%s", (_name, turns, error, rowId) => {
  expect(findThreadErrorRowId(threadWithTurns(turns), error)).toBe(rowId);
});

it.each<[string, string, string | null]>([
  ["a short reason is the row's line", "Connection lost", "Connection lost"],
  [
    "an API error becomes one plain sentence",
    '{"error":{"message":"Overloaded"}}',
    "The service had a problem.",
  ],
  [
    "raw output becomes one plain sentence while details stay folded",
    "Connection lost\nexit code: 1",
    "Could not connect.",
  ],
  ["a long reason keeps its first sentence", "Connection lost. ".repeat(10), "Connection lost."],
  ["an unbroken long reason stays folded", "Unable to reach the remote workspace ".repeat(4), null],
])("%s", (_name, message, line) => {
  expect(shortFailureReason(message)).toBe(line);
});

import { RunId } from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import type { MessagesTimelineRow } from "../components/chat/MessagesTimeline.logic";
import { nablaAuthorRows, nablaFoldRunId } from "./nablaAuthorRows";

const person = (id: string) => ({ kind: "message", id, message: { id, role: "user" } });
const reply = (id: string, runId: string | null) => ({
  kind: "message",
  id,
  message: { id, role: "assistant", runId },
});
const fold = (runId: string) => ({ kind: "turn-fold", id: `turn-fold:${runId}`, runId });
const running = { kind: "working", id: "working-indicator-row" };
const work = (id: string) => ({ kind: "work-toggle", id });
const sent = (id: string) => ({ kind: "sent-message", id });
const event = (runId: string, toolName: string) => ({
  kind: "event",
  id: toolName,
  projectedItem: { item: { type: "dynamic_tool", status: "completed", toolName, runId } },
});
const card = (runId: string) => event(runId, "mcp__nabla-engine__nabla_build_team");

const marks = (rows: ReadonlyArray<object>) =>
  nablaAuthorRows(rows as MessagesTimelineRow[]).map((row) => row.nablaAuthor ?? "-");

describe("who names the agent", () => {
  it("lets the fold name the agent, so the answer below it does not", () => {
    expect(marks([person("u"), fold("run-1"), reply("a", "run-1")])).toEqual([
      "-",
      "here",
      "above",
    ]);
  });

  it("names the agent once in an opened turn with several replies", () => {
    expect(
      marks([
        person("u"),
        fold("run-1"),
        reply("a1", "run-1"),
        work("w"),
        reply("a2", "run-1"),
        sent("s"),
      ]),
    ).toEqual(["-", "here", "above", "-", "above", "above"]);
  });

  it("keeps the name on the running line while the turn works", () => {
    expect(marks([person("u"), running, reply("a1", "run-1"), work("w"), sent("s")])).toEqual([
      "-",
      "-",
      "above",
      "-",
      "above",
    ]);
  });

  it("names it on the answer when nothing stands above it", () => {
    const rows = [person("u"), reply("a", "run-1"), person("u2"), reply("b", "run-2")];
    expect(marks(rows)).toEqual(["-", "-", "-", "-"]);
    expect(nablaAuthorRows(rows as MessagesTimelineRow[])).toBe(rows);
  });

  it("names it above a card that opens the turn, and not on another tool's row", () => {
    expect(marks([person("u"), card("run-1"), reply("a", "run-1")])).toEqual([
      "-",
      "here",
      "above",
    ]);
    expect(marks([person("u"), reply("a", "run-1"), card("run-1")])).toEqual(["-", "-", "-"]);
    expect(marks([person("u"), running, card("run-1")])).toEqual(["-", "-", "-"]);
    expect(marks([person("u"), event("run-1", "Read"), reply("a", "run-1")])).toEqual([
      "-",
      "-",
      "-",
    ]);
  });

  it("names it again after a steer and when another run answers", () => {
    expect(
      marks([
        person("u"),
        fold("run-1"),
        person("steer"),
        fold("run-1:steer:steer"),
        reply("a", "run-1"),
        reply("b", "run-2"),
      ]),
    ).toEqual(["-", "here", "-", "here", "above", "-"]);
  });

  it("reads the run of a fold after a steer", () => {
    expect(nablaFoldRunId(RunId.make("run-1:steer:m"))).toBe("run-1");
    expect(nablaFoldRunId(RunId.make("run-1"))).toBe("run-1");
  });
});

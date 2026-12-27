import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import { afterEach, describe, expect, it } from "vite-plus/test";

import { makeTestNablaHost } from "../../../test/nablaHost";
import { setNablaHost } from "../native/host";
import { readNablaRoutine, routineCardItems, savedRoutineOf } from "./routineCard.logic";

const routine = {
  name: "Monday thesis check",
  owner: { kind: "agent", id: "thesis_checker", name: "Thesis Checker", driver: "claudeAgent" },
  when: "Every Monday at 09:00",
  permission: "Supervised",
  task: "Read the newest chapter.",
  on: true,
  running: false,
  next: "2026-12-28T00:00:00Z",
  threadId: "thread-1",
  facts: [{ title: "Task", text: "Read the newest chapter." }],
};

describe("what Nabla says of a Routine", () => {
  it("is read as it is", () => {
    const { driver, ...owner } = routine.owner;
    expect(readNablaRoutine(routine)).toEqual({
      ...routine,
      owner: { ...owner, driverKind: driver },
      next: new Date(routine.next),
    });
  });

  it("is null while Nabla has not read it, where it has no such one, and for nonsense", () => {
    for (const value of [undefined, null, "on", [], {}, { ...routine, owner: null }])
      expect(readNablaRoutine(value)).toBeNull();
    expect(readNablaRoutine({ ...routine, name: " " })).toBeNull();
  });

  it("says no next time while it is off, and drops what it cannot read", () => {
    const read = readNablaRoutine({
      ...routine,
      owner: { kind: "squad", id: "a", name: 7 },
      on: "yes",
      facts: [null, { title: "Task", text: "" }, { title: "Report", text: "Never" }],
      threadId: 5,
    });
    expect(read).toMatchObject({
      owner: { kind: "agent", id: "a", name: "a", driverKind: null },
      on: false,
      next: null,
      threadId: null,
      facts: [{ title: "Report", text: "Never" }],
    });
    expect(readNablaRoutine({ ...routine, next: "soon" })?.next).toBeNull();
  });
});

describe("the calls that saved a Routine", () => {
  afterEach(() => setNablaHost(null));
  const save = (id: string, routineId: string, over: object = {}) =>
    ({
      id,
      type: "dynamic_tool",
      status: "completed",
      toolName: "mcp__nabla-engine__nabla_routine_create",
      output: [{ type: "text", text: JSON.stringify({ routine: { ...routine, id: routineId } }) }],
      ...over,
    }) as unknown as OrchestrationV2TurnItem;
  const insideNabla = () =>
    setNablaHost(
      makeTestNablaHost({
        routines: {
          follow: () => ({ current: () => undefined, subscribe: () => () => {} }),
          turnOn: async () => {},
          run: async () => {},
        },
      }),
    );

  it("are known by the Routine they answer with, new or changed", () => {
    insideNabla();
    expect(savedRoutineOf(save("a", "monday"))).toBe("monday");
    const changed = { toolName: "mcp__nabla-engine__nabla_routine_update" };
    expect(savedRoutineOf(save("a", "monday", changed))).toBe("monday");
    for (const other of [
      { status: "running" },
      { status: "failed" },
      { output: { isError: true, routine: { id: "monday" } } },
      { output: "ok" },
      { toolName: "mcp__nabla-engine__nabla_routine_read" },
      { type: "command_execution" },
    ])
      expect(savedRoutineOf(save("a", "monday", other))).toBeUndefined();
  });

  it("stay tool lines on a page without Nabla's Routines", () => {
    expect(savedRoutineOf(save("a", "monday"))).toBeUndefined();
    setNablaHost(makeTestNablaHost());
    expect(savedRoutineOf(save("a", "monday"))).toBeUndefined();
  });

  it("give each Routine one card, at the last of them", () => {
    insideNabla();
    const rows = [
      save("made", "monday"),
      save("other", "daily"),
      save("changed", "monday", { toolName: "mcp__nabla-engine__nabla_routine_update" }),
      save("refused", "monday", { status: "failed" }),
    ].map((item) => ({ item }));
    expect([...routineCardItems(rows)].toSorted()).toEqual(["changed", "other"]);
  });
});

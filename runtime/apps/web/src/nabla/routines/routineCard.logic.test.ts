import { RunId, TurnItemId, type OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import { afterEach, describe, expect, it } from "vite-plus/test";

import { makeTestNablaHost } from "../../../test/nablaHost";
import { makeStreamingTimelineFixture } from "../../test-fixtures";
import { deriveTimelineEntriesFromVisibleTurnItemsWithState } from "../../session-logic";
import {
  computeStableMessagesTimelineRows,
  deriveMessagesTimelineRows,
} from "../../components/chat/MessagesTimeline.logic";
import { inlineCardCopy } from "../inlineCard/inlineCardCopy";
import { setNablaEmbedded } from "../nablaEmbedded";
import { setNablaHost } from "../native/host";
import { sentOrgMessagesOf } from "../orgMessage.logic";
import {
  readNablaRoutine,
  readRoutineSetup,
  visibleSetupFields,
  routineCardItems,
  routineCardOf,
  savedRoutineOf,
} from "./routineCard.logic";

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
      turnedOff: null,
    });
  });

  it("reviews the full reason before limiting it to 200 characters, only while off", () => {
    const off = { ...routine, on: false };
    const turnedOff = { by: "Claude", reason: "😀".repeat(201) };
    expect(readNablaRoutine(off)?.turnedOff).toBeNull();
    expect(readNablaRoutine({ ...routine, turnedOff })?.turnedOff).toBeNull();
    expect(readNablaRoutine({ ...off, turnedOff })?.turnedOff).toEqual({
      by: "Claude",
      reason: "😀".repeat(200),
    });
    const edited = { by: "Claude", reason: "Pause", changed: true };
    expect(readNablaRoutine({ ...off, turnedOff: edited })?.turnedOff).toEqual(edited);
    const unsafe = { ...turnedOff, reason: "x".repeat(201) + " Password: " };
    expect(readNablaRoutine({ ...off, turnedOff: unsafe }, "Hidden")?.turnedOff?.reason).toBe(
      "Hidden",
    );
  });

  it("is null while Nabla has not read it, where it has no such one, and for nonsense", () => {
    for (const value of [undefined, null, "on", [], {}, { ...routine, owner: null }])
      expect(readNablaRoutine(value)).toBeNull();
    expect(readNablaRoutine({ ...routine, name: " " })).toBeNull();
  });

  it("keeps all 17 facts through Report on a full routine card", () => {
    const facts = [
      ...Array.from({ length: 13 }, (_, i) => ({ title: `Fact ${i + 1}`, text: "Value" })),
      { title: "Time limit", text: "1 hour" },
      { title: "Runs per day", text: "3" },
      { title: "Calls per run", text: "12" },
      { title: "Report", text: "After every run" },
    ];
    expect(readNablaRoutine({ ...routine, on: false, facts })?.facts).toEqual(facts);
  });

  it("keeps the full fixed Decision input in the saved routine's details", () => {
    const input = "a".repeat(65_535) + "b";
    const read = readNablaRoutine({ ...routine, facts: [{ title: "Fixed text", text: input }] });
    expect(read?.facts[0]?.text.length).toBe(input.length);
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

describe("the choices on a local request", () => {
  const { routine: words, hidden } = inlineCardCopy("en");
  const fields = Object.entries({
    task: routine.task,
    schedule: routine.when,
    permission: routine.permission,
    time_limit: "1 hour",
  }).map(([key, after]) => ({ key, before: after, after, raised: false }));
  const read = (choices?: unknown) =>
    readRoutineSetup(
      {
        state: "pending",
        routine,
        fields,
        choices,
        create: false,
        turnsOn: false,
        problem: null,
      },
      words.setup.fields,
      hidden,
    );
  it("shows an unchanged Decision and recipient when enabling a saved routine", () => {
    const name = "Bug report";
    const source = "body.title → Google";
    const review = readRoutineSetup(
      {
        state: "pending",
        routine,
        fields: [
          ...fields,
          { key: "condition", before: name, after: name, raised: false },
          { key: "sends", before: source, after: source, raised: false },
          { key: "equals", before: "Old", after: "Bug", raised: false },
        ],
        create: false,
        turnsOn: true,
        problem: null,
      },
      words.setup.fields,
      hidden,
    );
    if (review?.state !== "pending") throw new Error("Expected a review");
    expect(visibleSetupFields(review)).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ key: "condition", after: name }),
        expect.objectContaining({ key: "sends", after: source }),
      ]),
    );
    expect(visibleSetupFields(review).some(({ key }) => key === "equals")).toBe(false);
  });

  const permission = {
    value: "ask",
    options: [
      { value: "ask", label: "Supervised" },
      { value: "auto", label: "Auto" },
    ],
  };
  const time = { value: 3600, options: [{ value: 3600, label: "1 hour" }] };

  it("allows older displays, time alone and unchanged fields the person can edit", () => {
    for (const input of [undefined, null]) expect(read(input)).toMatchObject({ choices: null });
    expect(read({ time_limit: time })).toMatchObject({ choices: { time_limit: time } });
    // The agent may have asked for a time outside Nabla's own six.
    const asked = { ...time, options: [...time.options, { value: 5400, label: "90 minutes" }] };
    expect(read({ time_limit: asked })).toMatchObject({ choices: { time_limit: asked } });
    const result = read({ permission, time_limit: time });
    if (result?.state !== "pending") throw new Error("Missing review");
    expect(visibleSetupFields(result)).toEqual([]);
    expect(visibleSetupFields(result, true).map((f) => f.key)).toEqual([
      "permission",
      "time_limit",
    ]);
  });

  it("rejects malformed options, unknown keys and choices inconsistent with the review", () => {
    for (const bad of [
      [],
      {},
      { owner: permission },
      { permission: null },
      { permission: time },
      { time_limit: permission },
      { permission: { ...permission, value: "auto" } },
      { time_limit: { ...time, value: "3600" } },
      { time_limit: { ...time, options: [] } },
      ...[0, 90.5, "7200"].map((value) => ({
        time_limit: { ...time, options: [...time.options, { value, label: "2 hours" }] },
      })),
      ...[
        null,
        permission.options[0],
        { value: "full", label: "Full access" },
        { value: "plan", label: "Auto" },
        { value: "plan", label: "Password:" },
        { value: "plan", label: " " },
      ].map((extra) => ({
        permission: { ...permission, options: [...permission.options, extra] },
      })),
    ])
      expect(read(bad)).toBeNull();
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

  it("reads OpenCode program items with their original inputs and structured answers", () => {
    insideNabla();
    setNablaEmbedded(true);
    try {
      const id = "sur_" + "a".repeat(32);
      const request = save("create", "daily", {
        threadId: "chat",
        toolName: "nabla-engine.nabla_routine_create",
        input: { name: "Daily", task: "Review", turnOn: true },
        output: { request: { id, routineId: "daily" } },
      });
      const message = save("send", "daily", {
        threadId: "chat",
        toolName: "nabla-engine.nabla_org_message_send",
        input: { to: "thread:quality", text: "Ready?", requestId: "r1" },
        output: { id: "om_1", state: "delivered", note: "Delivered." },
      });
      expect(routineCardOf(request)).toEqual({
        routineId: "daily",
        request: { id, threadId: "chat" },
      });
      expect(sentOrgMessagesOf(message)).toEqual([
        { to: "thread:quality", words: "Ready?", state: "delivered", note: "Delivered." },
      ]);
    } finally {
      setNablaEmbedded(false);
    }
  });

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

  it("places saves and requests together and trusts no decision in the output", () => {
    const id = "sur_" + "a".repeat(32);
    const ask = (routineId: string, over: object = {}) =>
      save("ask", routineId, {
        threadId: "chat",
        toolName: "mcp__nabla-engine__nabla_routine_update",
        output: { request: { id, routineId, state: "applied", mark: "ignore" } },
        ...over,
      });
    expect(routineCardOf(ask("daily"))).toBeUndefined();
    insideNabla();
    expect(routineCardOf(ask("daily"))).toEqual({
      routineId: "daily",
      request: { id, threadId: "chat" },
    });
    const items = [
      save("old", "daily"),
      ask("daily"),
      ask("weekly", { id: "earlier" }),
      save("saved", "weekly"),
    ];
    expect([...routineCardItems(items.map((item) => ({ item }))).keys()].toSorted()).toEqual([
      "ask",
      "saved",
    ]);
    for (const other of [
      { status: "failed" },
      { toolName: "nabla_routine_read" },
      { output: { isError: true, request: { id, routineId: "daily" } } },
      { output: { request: { id: "..", routineId: "daily" } } },
      { output: { request: { id, routineId: "daily" }, routine: { id: "weekly" } } },
    ])
      expect(routineCardOf(ask("daily", other))).toBeUndefined();
  });

  it("keeps each request in place across later unknown requests, repeats and saves", () => {
    insideNabla();
    const ask = (itemId: string, letter: string) =>
      save(itemId, "daily", {
        threadId: "chat",
        output: { request: { id: "sur_" + letter.repeat(32), routineId: "daily" } },
      });
    const rows = [save("old", "daily"), ask("real", "a"), ask("unknown", "b")];
    const cards = () => [...routineCardItems(rows.map((item) => ({ item }))).keys()].toSorted();
    expect(cards()).toEqual(["real", "unknown"]);
    rows.push(ask("repeat", "a"), save("saved", "daily"));
    expect(cards()).toEqual(["real", "saved", "unknown"]);
  });

  it("groups only the same run, in conversation order, with no repeated requests or saves", () => {
    insideNabla();
    const runId = "one";
    const request = { id: "sur_" + "a".repeat(32), routineId: "daily" };
    const ask = { runId, output: { request }, threadId: "chat" };
    const rows = [
      save("a", "monday", { runId }),
      save("b", "daily", ask),
      save("c", "daily", ask),
      save("d", "weekly", { runId: "two" }),
      save("again", "monday", { runId }),
      save("e", "monthly", { runId }),
      save("f", "monthly", { runId }),
      save("g", "morning", { runId: null }),
      save("h", "evening", { runId: null }),
    ].map((item) => ({ item }));
    const cards = routineCardItems(rows);
    expect([...cards.keys()]).toEqual(["a", "d", "g", "h"]);
    expect(cards.get(rows[0]!.item.id)).toMatchObject([
      { routineId: "monday" },
      { routineId: "daily", request: { id: request.id, threadId: "chat" } },
      { routineId: "monthly" },
    ]);
  });

  it("keeps one row for the answer when a routine arrives, finishes or moves to a later answer", () => {
    insideNabla();
    const { visibleTurnItems, runId, time } = makeStreamingTimelineFixture();
    const source = visibleTurnItems[0]!;
    const row = (id: string, status = "completed") => ({
      ...source,
      sourceItemId: TurnItemId.make(id),
      item: save(id, id, {
        ...source.item,
        type: "dynamic_tool",
        id: TurnItemId.make(id),
        runId,
        status,
        title: "Save routine",
      }),
    });
    const first = row("monday");
    const second = row("daily");
    const project = (
      visible: typeof visibleTurnItems,
      previous?: ReturnType<typeof deriveTimelineEntriesFromVisibleTurnItemsWithState>,
    ) =>
      deriveTimelineEntriesFromVisibleTurnItemsWithState(
        { visibleTurnItems: visible, optimisticMessages: [] },
        previous,
      );
    const rows = (projection: ReturnType<typeof project>) =>
      deriveMessagesTimelineRows({
        timelineEntries: projection.entries,
        isWorking: true,
        runningRunId: runId,
        activeTurnStartedAt: time(0),
        turnDiffSummaries: [],
        supportsConversationRollback: false,
      }).filter((entry) => entry.kind === "event");
    const previous = {
      ...first,
      item: { ...first.item, runId: RunId.make("earlier"), id: TurnItemId.make("old") },
    };
    const repeat = { ...first, item: { ...first.item, id: TurnItemId.make("repeat") } };
    const later = {
      ...first,
      item: { ...first.item, runId: RunId.make("later"), id: TurnItemId.make("changed") },
    };
    const card = `routine:${runId}`;
    const entries = (visible: typeof visibleTurnItems) =>
      project(visible).entries.map(({ id, kind }) => [id, kind]);
    expect(entries([previous, first, second, repeat])).toEqual([
      ["old", "work"],
      [card, "event"],
      ["repeat", "work"],
    ]);
    expect(entries([first, second, later])).toEqual([
      ["monday", "work"],
      [card, "event"],
      ["routine:later", "event"],
    ]);
    for (const initial of [[first], [first, row("daily", "running")]]) {
      const before = project(initial);
      const stable = computeStableMessagesTimelineRows(rows(before), {
        result: [],
        byId: new Map(),
      });
      expect(stable.result).toMatchObject([{ id: card }]);
      const after = project([first, second], before);
      expect(after.entries.map(({ id }) => id)).toEqual([card]);
      const updated = computeStableMessagesTimelineRows(rows(after), stable);
      expect(updated.result).toMatchObject([
        { id: card, routineRows: [{ routineId: "monday" }, { routineId: "daily" }] },
      ]);
      expect(updated.result[0]).not.toBe(stable.result[0]);
    }
  });

  it("give each Routine one card, at the last of them", () => {
    insideNabla();
    const rows = [
      save("made", "monday"),
      save("other", "daily"),
      save("changed", "monday", { toolName: "mcp__nabla-engine__nabla_routine_update" }),
      save("refused", "monday", { status: "failed" }),
    ].map((item) => ({ item }));
    expect([...routineCardItems(rows).keys()].toSorted()).toEqual(["changed", "other"]);
  });
});

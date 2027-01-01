import {
  NodeId,
  RunId,
  ThreadId,
  type OrchestrationV2Subagent,
  type OrchestrationV2ThreadShell,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import { describe, expect, it } from "vite-plus/test";

import {
  keepNablaCrew,
  nablaCrew,
  nablaCrewCount,
  nablaCrewIsCurrent,
  nablaCrewLines,
  nablaCrewMembers,
  nablaCrewTells,
  nablaCrewList,
  nablaCrewOfItem,
  nablaCrewShells,
  nablaCrewSplit,
  nablaCrewTurn,
  type NablaCrewItem,
} from "./crew.logic";

const NOW = Date.parse("2026-12-23T09:00:00Z");
const at = (minutes: number) => DateTime.makeUnsafe(NOW + minutes * 60_000);
const run = RunId.make("run-1");

const agent = (id: string, extra: Partial<OrchestrationV2Subagent> = {}) =>
  ({
    id: NodeId.make(id),
    threadId: ThreadId.make("lead"),
    runId: run,
    origin: "app_owned",
    driver: "claudeAgent",
    providerInstanceId: "nabla-researcher",
    childThreadId: ThreadId.make(`${id}-thread`),
    nativeTaskRef: null,
    prompt: "Collect the numbers and report back",
    title: "Collect the numbers",
    model: "claude-opus-4-6",
    status: "running",
    result: null,
    startedAt: at(0),
    completedAt: null,
    updatedAt: at(0),
    ...extra,
  }) as unknown as OrchestrationV2Subagent;

const thread = (id: string, parent: string | null, extra: Record<string, unknown> = {}) =>
  ({
    id: ThreadId.make(id),
    title: `Title of ${id}`,
    providerInstanceId: "claudeAgent",
    modelSelection: { instanceId: "claudeAgent", model: "claude-opus-4-6" },
    creationSource: "provider",
    lineage: {
      rootThreadId: ThreadId.make("lead"),
      parentThreadId: parent,
      relationshipToParent: parent === null ? null : "subagent",
    },
    status: "running",
    activityRunStatus: "running",
    activityRunStartedAt: at(1),
    latestRunRequestedAt: at(1),
    latestRunStartedAt: at(1),
    latestRunCompletedAt: null,
    latestVisibleMessage: null,
    createdAt: at(1),
    ...extra,
  }) as unknown as OrchestrationV2ThreadShell;

describe("nablaCrew", () => {
  it("names a harness's subagents by their task and team members as agents of their own", () => {
    const crew = nablaCrew(
      [
        agent("member"),
        agent("helper", { origin: "provider_native", title: null, progress: "Reading a.ts" }),
      ],
      [],
    );
    expect(crew.map(({ native, task, news }) => ({ native, task, news }))).toEqual([
      { native: false, task: "Collect the numbers", news: null },
      { native: true, task: "Collect the numbers and report back", news: "Reading a.ts" },
    ]);
  });

  it("says what a member without progress of its own said last", () => {
    const words = { role: "assistant", text: "Found **eleven** sources" };
    const shell = thread("member-thread", "lead", { latestVisibleMessage: words });
    expect(nablaCrew([agent("member")], [shell])[0]).toMatchObject({
      task: "Title of member-thread",
      news: "Found eleven sources",
    });
    const asked = { role: "user", text: "Collect the numbers" };
    const quiet = thread("member-thread", "lead", { latestVisibleMessage: asked });
    expect(nablaCrew([agent("member")], [quiet])[0]!.news).toBeNull();
  });

  it("says what came of the work in the words a reader sees, not in Markdown", () => {
    const result = "## Report\n\n- **1. One paper** ([source](https://example.com/a))\n- `b.py`";
    const finished = agent("member", { status: "completed", result });
    expect(nablaCrew([finished], [])[0]!.news).toBe("Report 1. One paper (source) b.py");
    // The progress of a harness is no Markdown, so its signs stay.
    const running = agent("member", { progress: "Reading src/__init__.py and src/**/*.ts" });
    expect(nablaCrew([running], [])[0]!.news).toBe("Reading src/__init__.py and src/**/*.ts");
  });

  it.each([
    ["Renamed snake_case_name and read_only", "Renamed snake_case_name and read_only"],
    ["Runs `a_b * c_d` twice, *not* _once_", "Runs a_b * c_d twice, not once"],
    ["__Done__: 2 * 3 * 4, ~~old~~ **new** ~5 min", "Done: 2 * 3 * 4, old new ~5 min"],
    ["> 1. See ![plan](a.png)\n```ts\nconst a_b = 1;\n```\nEnd", "1. See plan End"],
    ["Cut off in ```ts\nconst a", "Cut off in"],
  ])("keeps the signs of names and code in the preview of %j", (result, news) => {
    const finished = agent("member", { status: "completed", result });
    expect(nablaCrew([finished], [])[0]!.news).toBe(news);
  });

  it("follows the newer run of a member that was asked again", () => {
    const finished = agent("member", { status: "completed", completedAt: at(2), result: "Done" });
    const again = thread("member-thread", "lead", {
      latestRunRequestedAt: at(5),
      activityRunStartedAt: at(5),
    });
    expect(nablaCrew([finished], [again])[0]).toMatchObject({
      state: "working",
      startedAt: DateTime.formatIso(at(5)),
      completedAt: null,
    });
    const idle = thread("member-thread", "lead", {
      status: "completed",
      activityRunStatus: null,
      latestRunRequestedAt: at(0),
    });
    expect(nablaCrew([finished], [idle])[0]).toMatchObject({ state: "done", news: "Done" });
  });

  it("nests the agents its agents put to work", () => {
    const crew = nablaCrew(
      [agent("member")],
      [
        thread("member-thread", "lead"),
        thread("second", "member-thread", { createdAt: at(3) }),
        thread("first", "member-thread", { createdAt: at(2) }),
        thread("deep", "first"),
        thread("fork", "member-thread", {
          lineage: { parentThreadId: "member-thread", relationshipToParent: "fork" },
        }),
      ],
    );
    expect(crew[0]!.crew.map(({ key }) => key)).toEqual(["first", "second"]);
    expect(nablaCrewList(crew).map(({ key }) => key)).toEqual([
      "member",
      "first",
      "deep",
      "second",
    ]);
  });

  it("holds a workflow as one agent with its own agents inside", () => {
    const workflow = {
      name: "Review the change",
      phases: [{ index: 0, title: "Review" }],
      agents: [
        { index: 0, label: "Security", state: "completed", phaseIndex: 0, result: "Two notes" },
        { index: 1, label: "Tests", state: "running", phaseIndex: 0, childThreadId: "tests" },
      ],
    } as unknown as OrchestrationV2Subagent["workflow"];
    const [only] = nablaCrew([agent("flow", { origin: "provider_native", workflow })], []);
    expect(only).toMatchObject({ task: "Review the change", workflow: true });
    expect(only!.crew.map(({ task, state, news }) => ({ task, state, news }))).toEqual([
      { task: "Security", state: "done", news: "Two notes" },
      { task: "Tests", state: "working", news: null },
    ]);
  });

  it("offers Stop only for work this server can stop", () => {
    const strong = { driver: "claudeAgent", nativeId: "task", strength: "strong" };
    const stops = (subagent: OrchestrationV2Subagent) => nablaCrew([subagent], [])[0]!.stop;
    expect(stops(agent("member"))).toBe("member");
    expect(stops(agent("member", { status: "completed" }))).toBeNull();
    expect(stops(agent("member", { startedAt: null, status: "pending" }))).toBeNull();
    expect(stops(agent("native", { origin: "provider_native" }))).toBeNull();
    const known = { origin: "provider_native", nativeTaskRef: strong } as never;
    expect(stops(agent("native", known))).toBe("native");
    const remoteChild = { environmentId: "other", threadId: "there", label: "Studio" } as never;
    expect(stops(agent("away", { childThreadId: null, remoteChild }))).toBeNull();
  });
});

describe("an agent that was asked again", () => {
  const title = "Props for the key frames";
  const childThreadId = ThreadId.make("props");
  const shell = thread("props", "lead", { title, activityRunStartedAt: at(5) });
  const first = agent("first", {
    childThreadId,
    title,
    status: "completed",
    completedAt: at(2),
    result: "Nine props",
  });
  const again = (id: string, extra: Partial<OrchestrationV2Subagent> = {}) =>
    agent(id, {
      childThreadId,
      title,
      prompt: "Make the lamp smaller\nIt hides the cup",
      ...extra,
    });

  it("keeps every task as it ended, under its own words", () => {
    const crew = nablaCrew([first, again("second")], [shell]);
    expect(crew.map(({ task, state, news }) => ({ task, state, news }))).toEqual([
      { task: title, state: "done", news: "Nine props" },
      { task: "Make the lamp smaller", state: "working", news: null },
    ]);
    const ended = again("second", { status: "completed", completedAt: at(4) });
    expect(nablaCrew([first, ended], [shell]).map(({ state }) => state)).toEqual([
      "done",
      "working",
    ]);
  });

  it("stands once among the agents, with the task it is at", () => {
    const members = (...agents: OrchestrationV2Subagent[]) =>
      nablaCrewMembers(nablaCrew(agents, [shell])).map(({ key }) => key);
    expect(members(first, agent("other"), again("second"))).toEqual(["second", "other"]);
    const queued = again("third", { status: "pending" });
    expect(members(first, again("second"), queued)).toEqual(["second"]);
    expect(members(first, queued)).toEqual(["third"]);
  });
});

it("finds every thread below one, and none beside it", () => {
  const threads = [
    thread("a", "lead"),
    thread("b", "a"),
    thread("other", null),
    thread("c", "other"),
  ];
  const found = nablaCrewShells(ThreadId.make("lead"), threads).map(({ id }) => id);
  expect(found).toEqual(["a", "b"]);
});

it("keeps the agents that did not change", () => {
  const members = [agent("one"), agent("two")];
  const before = nablaCrew(members, []);
  expect(keepNablaCrew(before, nablaCrew(members, []))).toBe(before);
  const after = keepNablaCrew(before, nablaCrew([members[0]!, agent("two", { result: "x" })], []));
  expect(after[0]).toBe(before[0]);
  expect(after[1]).not.toBe(before[1]);
});

const crewOf = (...agents: OrchestrationV2Subagent[]) => nablaCrew(agents, []);
const names = (list: ReadonlyArray<{ readonly key: string }>) => list.map(({ key }) => key);
const done = { status: "completed", completedAt: at(1) } as const;

describe("which agents show", () => {
  const older = { ...done, runId: RunId.make("run-0") };

  const split = (...agents: OrchestrationV2Subagent[]) => {
    const { shown, folded } = nablaCrewSplit(crewOf(...agents), run);
    return [names(shown), names(folded)];
  };

  it("is a matter of the present while someone works or in the turn that called them", () => {
    const current = (...agents: OrchestrationV2Subagent[]) =>
      nablaCrewIsCurrent(crewOf(...agents), run);
    expect(current(agent("a", older))).toBe(false);
    expect(current(agent("a", done))).toBe(true);
    expect(current(agent("a", { runId: RunId.make("run-0") }))).toBe(true);
    expect(current()).toBe(false);
  });

  it("folds earlier turns away, and the finished while others work", () => {
    expect(split(agent("old", older), agent("a", done))).toEqual([["a"], ["old"]]);
    expect(split(agent("a", done), agent("b", done))).toEqual([["a", "b"], []]);
    const failed = agent("c", { ...done, status: "failed" });
    expect(split(agent("a", done), agent("b", done), failed, agent("d"))).toEqual([
      ["c", "d"],
      ["a", "b"],
    ]);
  });

  it("keeps a lone finished agent in sight", () => {
    expect(split(agent("a", done), agent("b"))).toEqual([["a", "b"], []]);
  });

  it("counts who works, else everyone", () => {
    expect(nablaCrewCount(crewOf(agent("a", done), agent("b")))).toBe("1 working");
    expect(nablaCrewCount(crewOf(agent("a", done)))).toBe("1 agent");
    expect(nablaCrewCount(crewOf(agent("a", done), agent("b", done)))).toBe("2 agents");
  });
});

it("is at the latest turn that began", () => {
  const turn = (id: string, status: "completed" | "running" | "queued" | "rolled_back") => ({
    id: RunId.make(id),
    status,
  });
  expect(nablaCrewTurn([turn("one", "completed"), turn("two", "running")])).toBe("two");
  expect(nablaCrewTurn([turn("one", "running"), turn("two", "queued")])).toBe("one");
  expect(nablaCrewTurn([turn("one", "completed"), turn("two", "rolled_back")])).toBe("one");
  expect(nablaCrewTurn([])).toBeNull();
});

describe("the lines a group takes in the conversation", () => {
  const lines = (...agents: OrchestrationV2Subagent[]) => {
    const { shown, more } = nablaCrewLines(crewOf(...agents), nablaCrewTells);
    return [names(shown), more];
  };
  const finished = (...ids: string[]) => ids.map((id) => agent(id, done));

  it("shows a small group whole", () => {
    expect(lines(...finished("a", "b", "c", "d", "e"))).toEqual([["a", "b", "c", "d", "e"], 0]);
  });

  it("keeps who works and what failed in sight in a large one, in the order they started", () => {
    const group = [
      ...finished("a", "b", "c"),
      agent("d", { ...done, status: "failed" }),
      agent("e"),
      agent("f"),
    ];
    expect(lines(...group)).toEqual([["a", "d", "e", "f"], 2]);
    expect(lines(...finished("a", "b", "c", "d", "e", "f"))).toEqual([["a", "b", "c", "d"], 2]);
  });
});

it("knows an agent from the line that named it, when the thread has no record of it", () => {
  const { id, updatedAt, ...record } = agent("member", { ...done, result: "Eleven sources" });
  const item = { ...record, id: "item-1", type: "subagent", nodeId: null, subagentId: id };
  expect(nablaCrewOfItem({ ...item, updatedAt } as unknown as NablaCrewItem)).toMatchObject({
    key: "member",
    threadId: "member-thread",
    task: "Collect the numbers",
    state: "done",
    news: "Eleven sources",
    stop: null,
  });
});

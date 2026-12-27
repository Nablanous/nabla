import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import { afterEach, describe, expect, it } from "vite-plus/test";

import { makeTestNablaHost } from "../../../test/nablaHost";
import { setNablaHost } from "../native/host";
import {
  readNablaTeamRun,
  teamRunClock,
  teamRunHead,
  teamRunRequestOf,
  teamRunWord,
  type NablaTeamRun,
  type NablaTeamRunState,
} from "./teamRun.logic";

const step = {
  id: "find",
  title: "Research",
  name: "Market Researcher",
  agentId: "finder",
  driver: "codex",
  state: "running",
  now: "Reading market.md",
  seconds: 20,
  since: 1000,
};
const run = { state: "running", word: "", team: "Release team", runId: "run-1", agents: [step] };

describe("what Nabla says of a team run", () => {
  it("is read as it is", () => {
    const { driver, ...known } = step;
    expect(readNablaTeamRun(run)).toEqual({ ...run, agents: [{ ...known, driverKind: driver }] });
  });

  it("is null while Nabla has not read it, for a request of another computer, and for nonsense", () => {
    for (const value of [undefined, null, "running", [], {}, { ...run, state: "paused" }])
      expect(readNablaTeamRun(value)).toBeNull();
  });

  it("drops an agent it cannot place, and keeps a field it cannot read empty", () => {
    const agents = [
      null,
      { ...step, id: "" },
      { ...step, state: "napping" },
      { id: "ship", title: "Approve the release", name: "You", state: "waiting", since: "soon" },
    ];
    expect(readNablaTeamRun({ ...run, team: 7, runId: null, agents })).toEqual({
      ...run,
      team: "",
      runId: null,
      agents: [
        {
          id: "ship",
          title: "Approve the release",
          name: "You",
          agentId: null,
          driverKind: null,
          state: "waiting",
          now: "",
          seconds: 0,
          since: null,
        },
      ],
    });
  });
});

it("says on its head how the run stands", () => {
  const head = (state: NablaTeamRunState, team = "Release team") => teamRunHead({ state, team });
  expect(head("asked")).toBe("Release team waits for your approval");
  expect(head("asked", "")).toBe("The team waits for your approval");
  expect(head("starting")).toBe("Starting Release team");
  expect(head("running", "")).toBe("Working with the team");
  expect(head("failed")).toBe("Worked with Release team");
  expect(head("closed")).toBe("Asked for Release team");
});

it("says how it ended once: at the agent it ended at, else on the head", () => {
  const ended = (over: object) =>
    teamRunWord(readNablaTeamRun({ ...run, ...over }) as NablaTeamRun);
  const agents = [{ ...step, state: "failed" }];
  expect(ended({ state: "failed", agents })).toBe("");
  expect(ended({ state: "failed", agents: [{ ...step, state: "done" }] })).toBe("Failed");
  expect(ended({ state: "stopped", agents })).toBe("Stopped");
  expect(ended({ state: "closed", word: "Expired", agents: [] })).toBe("Expired");
  expect(ended({ state: "running" })).toBe("");
});

it("counts an agent's earlier turns into the time of the one that runs", () => {
  expect(teamRunClock({ seconds: 20, since: 50_000 })).toEqual({
    status: "running",
    startedAt: new Date(30_000).toISOString(),
    completedAt: null,
  });
  const { startedAt, completedAt, status } = teamRunClock({ seconds: 34, since: null });
  expect([status, Date.parse(completedAt!) - Date.parse(startedAt!)]).toEqual([
    "completed",
    34_000,
  ]);
});

describe("the call that asked for a run", () => {
  afterEach(() => setNablaHost(null));
  const receipt = { requestId: "task_1", status: "pending_approval", approveIn: "Nabla Inbox" };
  const call = (over: object = {}) =>
    ({
      type: "dynamic_tool",
      status: "completed",
      toolName: "mcp__nabla-engine__nabla_team_run",
      input: { teamId: "release", task: "Ship it" },
      output: receipt,
      ...over,
    }) as unknown as OrchestrationV2TurnItem;
  const follow = () => ({ current: () => undefined, subscribe: () => () => {} });

  it("is known by its receipt, under both names of the tool", () => {
    setNablaHost(makeTestNablaHost({ teamRuns: { follow, review: () => {} } }));
    expect(teamRunRequestOf(call())).toBe("task_1");
    expect(teamRunRequestOf(call({ toolName: "mcp__nabla-engine__nabla_squad_run" }))).toBe(
      "task_1",
    );
    for (const other of [
      { status: "running" },
      { output: { isError: true, requestId: "task_1" } },
      { output: "ok" },
      { toolName: "mcp__nabla-engine__nabla_run_status" },
      { type: "command_execution" },
    ])
      expect(teamRunRequestOf(call(other))).toBeUndefined();
  });

  it("stays a plain step where nothing follows team runs", () => {
    expect(teamRunRequestOf(call())).toBeUndefined();
    setNablaHost(makeTestNablaHost());
    expect(teamRunRequestOf(call())).toBeUndefined();
  });
});

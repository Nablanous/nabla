import type { NablaBuildSwarmInput } from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import type { SwarmAgent, SwarmCrew, SwarmRun } from "./builderHost";
import {
  agentsIn,
  choiceFor,
  choose,
  expertPick,
  firstPicks,
  isWider,
  leadPick,
  orderOf,
  pickModel,
  planOf,
  pointsIn,
  runsOn,
  settled,
  shownAgents,
  standing,
  startedText,
} from "./swarmCard.logic";

const input: NablaBuildSwarmInput = {
  question: "Go ahead with this goal?",
  title: "Python 3 port",
  goal: "Port every module to Python 3.",
  doneWhen: ["All tests pass", "No module needs Python 2"],
  specialists: [
    { name: "Port checker", does: "Checks each ported module", instructions: "Run its tests." },
    { name: "Type reader", does: "Reads the C extensions", instructions: "Follow the headers." },
  ],
};

const agent = (id: string, more: Partial<SwarmAgent> = {}): SwarmAgent => ({
  id,
  name: id,
  model: null,
  effort: null,
  why: [],
  left: null,
  metered: false,
  joins: true,
  easier: false,
  ...more,
});

const crew: SwarmCrew = {
  agents: [agent("codex"), agent("claude"), agent("paid_api", { metered: true, joins: false })],
  away: [],
  joined: ["codex", "claude"],
  lead: "codex",
  specialists: [],
  missing: [],
  atOnce: 6,
  problem: null,
};

const ids = (agents: ReadonlyArray<SwarmAgent>) => agents.map(({ id }) => id);

describe("a swarm's plan", () => {
  it("takes one point a line, without the marks people put in front", () => {
    expect(
      pointsIn("- All tests pass\n\n  2) No Python 2\n• Docs build \n-O2 still works"),
    ).toEqual(["All tests pass", "No Python 2", "Docs build", "-O2 still works"]);
  });

  it("changes once the person is done typing", () => {
    const edits = { draft: { goal: " Port only the API. ", doneWhen: "- API tests pass" } };
    expect(planOf(input, edits)).toEqual({ goal: input.goal, doneWhen: input.doneWhen });
    expect(settled(edits)).toEqual({ goal: "Port only the API.", doneWhen: ["API tests pass"] });
    expect(settled({ access: "read" })).toEqual({ access: "read" });
  });
});

describe("who takes part", () => {
  it("starts with whoever joins and every specialist", () => {
    const picked = firstPicks(crew, input);
    expect(agentsIn(picked)).toEqual(["claude", "codex"]);
    expect(picked.has(expertPick("Port checker"))).toBe(true);
    expect(firstPicks(null, { ...input, specialists: [] }).size).toBe(0);
  });

  it("folds away the others, but nobody the person leaves out", () => {
    const { main, rest } = shownAgents(crew, input, new Set(["codex"]));
    expect(ids(main)).toEqual(["codex", "claude"]);
    expect(ids(rest)).toEqual(["paid_api"]);
    const added = shownAgents(crew, input, new Set(["codex", "paid_api"]));
    expect(ids(added.main)).toEqual(["codex", "claude", "paid_api"]);
    const asked = shownAgents(crew, { ...input, agents: ["claude"] }, new Set(["claude"]));
    expect(ids(asked.rest)).toEqual(["codex", "paid_api"]);
  });

  it("shows everyone when nobody would join", () => {
    const away = { ...crew, agents: [agent("paid_api", { joins: false })], joined: [] };
    expect(ids(shownAgents(away, input, new Set()).main)).toEqual(["paid_api"]);
  });

  it("orders the plan with what the person kept", () => {
    const picked = new Set(["codex", expertPick("Type reader")]);
    expect(
      orderOf(
        { ...input, tools: ["port_check"], checkPieces: true },
        { goal: "Port the API." },
        picked,
        "edits",
      ),
    ).toEqual({
      title: "Python 3 port",
      goal: "Port the API.",
      doneWhen: input.doneWhen,
      agents: ["codex"],
      access: "edits",
      specialists: [input.specialists?.[1]],
      tools: ["port_check"],
      checkPieces: true,
    });
    expect(orderOf(input, {}, new Set(["codex"]), "read")).not.toHaveProperty("specialists");
  });

  it("keeps the pieces of a specialist the person leaves out", () => {
    const [checker, reader] = (input.specialists ?? []).map((expert, index) => ({
      ...expert,
      pieces: [`piece ${index}`],
    }));
    const listed = { ...input, pieces: ["any"], specialists: [checker!, reader!] };
    const orderWith = (...names: ReadonlyArray<string>) =>
      orderOf(listed, {}, new Set(["codex", ...names.map(expertPick)]), "edits");
    expect(orderWith(checker!.name, reader!.name)).toMatchObject({
      pieces: ["any"],
      specialists: [checker, reader],
    });
    expect(orderWith(reader!.name)).toMatchObject({
      pieces: ["any", "piece 0"],
      specialists: [reader],
    });
  });
});

describe("what the person wants it to run on", () => {
  const nabla = { model: undefined, effort: undefined };
  const small = { id: "opus-small", name: "Opus Small", efforts: ["low", "high"] };
  const big = { id: "opus-big", name: "Opus Big", efforts: ["high", "max"] };
  const claude = agent("claude", {
    model: "Opus Big",
    modelId: "opus-big",
    effort: "max",
    models: [big, small, { id: "opus-old", name: "Opus Old", efforts: [] }],
  });

  it("changes one agent's pieces and leaves the rest as it was", () => {
    const codex = { agent: "codex", effort: "low" };
    const picked = choose([codex], "claude", { ...nabla, model: "opus-small" });
    expect(picked).toEqual([codex, { agent: "claude", model: "opus-small" }]);
    expect(choose(picked, "claude", nabla)).toEqual([codex]);

    const lead = { agent: "claude", model: "Opus Big", only: "lead" } as const;
    const apart = choose([lead], "claude", { ...nabla, effort: "low" });
    expect(apart).toEqual([lead, { agent: "claude", effort: "low", only: "pieces" }]);
    expect(choiceFor([lead], "claude")).toBeUndefined();
    expect(choose(apart, "claude", nabla)).toEqual([lead]);
  });

  it("reads as they named it until Nabla has answered", () => {
    const choice = { agent: "claude", model: "opus-small", effort: "low" };
    const words = ({ model, effort, efforts }: ReturnType<typeof runsOn>) => [
      model,
      effort,
      efforts,
    ];
    expect(words(runsOn(claude, choice, false))).toEqual(["Opus Small", "low", small.efforts]);
    expect(words(runsOn(claude, choice, true))).toEqual(["Opus Big", "max", big.efforts]);
    expect(words(runsOn(claude, undefined, false))).toEqual(["Opus Big", "max", big.efforts]);
    const unknown = { agent: "claude", model: "Opus 9" };
    expect(words(runsOn(claude, unknown, false))).toEqual(["Opus 9", "max", []]);
    const plain = { agent: "claude", model: "opus-old" };
    expect(words(runsOn(claude, plain, false))).toEqual(["Opus Old", null, []]);
  });

  it("keeps an effort they chose if the next model takes it", () => {
    const now = { ...runsOn(claude, undefined, true), effort: "high" };
    const choice = { agent: "claude", effort: "high" };
    expect(pickModel(now, choice, "opus-small")).toEqual({ model: "opus-small", effort: "high" });
    expect(pickModel(now, choice, "opus-old")).toEqual({ ...nabla, model: "opus-old" });
    expect(pickModel(now, choice, undefined)).toEqual({ ...nabla, effort: "high" });
    expect(pickModel(now, undefined, "opus-small")).toEqual({ ...nabla, model: "opus-small" });
  });

  it("starts with it, for whoever takes part", () => {
    const chosen = [
      { agent: "claude", model: "Opus Small", effort: "low" },
      { agent: "paid_api", model: "GLM 5" },
    ];
    const plan = { ...input, specialists: [], chosen, atOnce: 10 };
    expect(ids(shownAgents(crew, plan, new Set()).main)).toContain("paid_api");
    const order = orderOf(plan, {}, new Set(["claude", "codex"]), "edits");
    expect(order).toMatchObject({ chosen: chosen.slice(0, 1), atOnce: 10 });
    expect(startedText("run-1", order, plan)).toContain(
      "What the person chose: claude Opus Small low effort.",
    );
    expect(orderOf(plan, { chosen: [] }, new Set(["claude"]), "edits")).not.toHaveProperty(
      "chosen",
    );
  });

  it("gives an agent they named only to lead no pieces", () => {
    const chosen = [{ agent: "codex", model: "Astra", only: "lead" }] as const;
    const plan = { ...input, specialists: [], agents: ["claude"], chosen };
    const picked = firstPicks(crew, plan);
    expect([...picked]).toEqual([leadPick("codex"), "claude"]);
    const order = orderOf(plan, {}, picked, "edits");
    expect(order).toMatchObject({ agents: ["claude"], chosen });
    expect(startedText("run-1", order, plan)).toContain("codex Astra for lead.");
    expect(orderOf(plan, {}, new Set(["claude"]), "edits")).not.toHaveProperty("chosen");
    // It joins by itself, and nobody said who else does.
    expect([...firstPicks(crew, { ...plan, agents: undefined })]).toEqual(["codex", "claude"]);
  });
});

it("tells the person the title and the agent everything that changed", () => {
  const picked = firstPicks(crew, input);
  const same = startedText("run-1", orderOf(input, {}, picked, "full"), input);
  expect(same.split("\n")[0]).toBe("✓ Python 3 port");
  expect(same).toContain("run run-1, access full, agents claude, codex, specialists Port checker");
  expect(same).not.toContain("They changed");
  const edits = { goal: "Port the API.", doneWhen: [] };
  const changed = startedText("run-1", orderOf(input, edits, picked, "full"), input);
  expect(changed).toContain("They changed the goal: Port the API.");
  expect(changed).toContain("what has to be true at the end: nothing");
});

it("knows which access is wider", () => {
  expect(isWider("full", "edits")).toBe(true);
  expect(isWider("edits", "edits")).toBe(false);
  expect(isWider("read", "full")).toBe(false);
});

describe("where a swarm stands", () => {
  const run: SwarmRun = {
    id: "run-1",
    goal: input.goal,
    status: "running",
    phase: "working",
    paused: false,
    held: null,
    done: 3,
    total: 8,
    points: [
      { text: "All tests pass", state: "met", why: null },
      { text: "No module needs Python 2", state: "unmet", why: "two do" },
    ],
    error: null,
    resetsAt: null,
    canResume: false,
  };

  it("is done only when every point of the goal is true", () => {
    expect(standing(run)).toBe("running");
    expect(standing({ ...run, paused: true })).toBe("paused");
    expect(standing({ ...run, status: "completed" })).toBe("finished");
    expect(standing({ ...run, status: "completed", points: run.points.slice(0, 1) })).toBe("met");
    expect(standing({ ...run, status: "completed", points: [] })).toBe("met");
    expect(standing({ ...run, status: "usage_limited" })).toBe("limited");
    expect(standing({ ...run, status: "stopped", paused: true })).toBe("stopped");
  });
});

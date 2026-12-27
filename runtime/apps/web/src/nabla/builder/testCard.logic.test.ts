import type { NablaBuildTestInput } from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import { inlineCardCopy } from "../inlineCard/inlineCardCopy";
import type { TestPlan, TestRun, TestSetup } from "./builderHost";
import {
  appliedWord,
  applyWord,
  askOf,
  countOf,
  firstSetups,
  orderOf,
  planTexts,
  resultTexts,
  resultWords,
  runsOn,
  setupName,
  shownSetups,
  startedText,
} from "./testCard.logic";

const copy = inlineCardCopy("en");

const input: NablaBuildTestInput = {
  question: "Test the Integrator on these tasks?",
  agent: "integrator",
  name: "Definite integrals",
  evalId: "definite_integrals",
  tasks: [{ id: "beta", task: "Integrate x²(1−x)³ from 0 to 1.", answer: ["1/60"] }],
  compare: [{ agent: "codex" }],
  stakes: "critical",
};

const setup = (id: string, more: Partial<TestSetup> = {}): TestSetup => ({
  id,
  kind: "other",
  agent: "integrator",
  harness: "Claude",
  model: "Claude Opus 5.5",
  effort: "high",
  differs: [],
  ...more,
});

const planned = (id: string, more: Partial<TestPlan["setups"][number]> = {}) => ({
  ...setup(id),
  picked: true,
  blocked: null,
  left: null,
  metered: false,
  behind: false,
  why: [],
  without: [],
  ...more,
});

const plan: TestPlan = {
  name: "Definite integrals",
  agent: "Integrator",
  tasks: [
    {
      id: "beta",
      task: "Integrate x²(1−x)³ from 0 to 1.",
      expected: "1/60",
      judged: false,
      source: "DLMF 5.12.1",
    },
    {
      id: "why",
      task: "Why does it converge?",
      expected: "Names the bound",
      judged: true,
      source: "",
    },
  ],
  setups: [
    planned("own", { kind: "own" }),
    planned("plain", { kind: "plain", without: ["its skill Beta function"] }),
    planned("codex", {
      harness: "Codex",
      differs: ["harness"],
      why: ["Close behind in public tests"],
    }),
    planned("max", { effort: "max", differs: ["effort"], picked: false }),
  ],
  checker: "Codex · GPT-6.3 Astra",
  repeat: 2,
  most: 500,
  refused: [],
  problem: null,
};

const run: TestRun = {
  id: "evr_1",
  name: plan.name,
  tasks: plan.tasks,
  setups: [
    { ...setup("own", { kind: "own" }), right: 1, graded: 2 },
    { ...setup("codex", { harness: "Codex", differs: ["harness"] }), right: 1, graded: 1 },
  ],
  pick: null,
  notes: [],
  missed: [
    { task: "why", setup: "own", state: "wrong", answer: "It just does", reason: "Names no bound" },
    { task: "why", setup: "codex", state: "lost", answer: "", reason: "Timed out" },
  ],
  use: null,
  used: null,
};

const ids = (setups: ReadonlyArray<TestSetup>) => setups.map(({ id }) => id);

it("asks and starts without what only the card says", () => {
  expect(askOf(input, "read")).toEqual({
    agent: "integrator",
    name: "Definite integrals",
    evalId: "definite_integrals",
    tasks: input.tasks,
    compare: [{ agent: "codex" }],
    stakes: "critical",
    access: "read",
  });
  const order = orderOf(input, "edits", [setup("own"), setup("codex")]);
  expect(order).toMatchObject({ access: "edits", setups: ["own", "codex"], stakes: "critical" });
  expect(order).not.toHaveProperty("compare");
});

describe("what is compared", () => {
  it("folds away what isn't picked, but nothing the person leaves out", () => {
    expect([...firstSetups(plan)]).toEqual(["own", "plain", "codex"]);
    expect(firstSetups(null).size).toBe(0);
    const left = shownSetups(plan, new Set(["own"]));
    expect(ids(left.main)).toEqual(["own", "plain", "codex"]);
    expect(ids(left.rest)).toEqual(["max"]);
    const none = { ...plan, setups: [planned("max", { picked: false })] };
    expect(ids(shownSetups(none, new Set()).main)).toEqual(["max"]);
  });

  it("counts an answer for every task, and a check where a model grades it", () => {
    expect(countOf(plan, 3)).toEqual({ answers: 12, checks: 6 });
    expect(countOf(plan, 0)).toEqual({ answers: 0, checks: 0 });
    expect(copy.test.count(12, 6)).toBe("12 answers, 6 checks");
    expect(copy.test.count(1, 0)).toBe("1 answer");
  });

  it("names a setup by what sets it apart", () => {
    const named = (more: Partial<TestSetup>) => setupName(copy, setup("x", more));
    expect(named({ kind: "own" })).toBe("Its own setup");
    expect(named({ kind: "plain" })).toBe("Without its instructions");
    expect(named({ harness: "Codex", differs: ["harness", "model"] })).toBe("On Codex");
    expect(named({ differs: ["model", "effort"] })).toBe("With Claude Opus 5.5");
    expect(named({ differs: ["effort"], effort: "max" })).toBe("Max effort");
    expect(runsOn(copy, setup("x", { model: null }))).toBe("Claude · High");
  });
});

describe("what the person can read in full", () => {
  it("has every task with its answer, who checks, and why a setup is there", () => {
    const texts = planTexts(copy, plan);
    expect(texts.map(({ title }) => title)).toEqual([
      "1. beta",
      "2. why",
      "Checks the answers",
      "Without its instructions · Claude Opus 5.5 · High",
      "On Codex · Claude Opus 5.5 · High",
    ]);
    expect(texts[0]?.text).toContain("Expected: 1/60\n\nSource: DLMF 5.12.1");
    expect(texts[1]?.text).toContain("Another model checks: Names the bound");
    expect(texts[3]?.text).toBe("Without: its skill Beta function");
  });

  it("starts with the tasks somebody missed", () => {
    const [first, second] = resultTexts(copy, run);
    expect(first?.title).toBe("2. why");
    expect(first?.text).toContain("Its own setup · Wrong\nAnswered: It just does\nNames no bound");
    expect(first?.text).toContain("On Codex · No answer\nTimed out");
    expect(second?.text).not.toContain("Wrong");
  });
});

it("says what the numbers mean, and leaves out what it doesn't know", () => {
  expect(resultWords(copy, run)).toEqual([]);
  expect(
    resultWords(copy, {
      ...run,
      pick: { setup: "own", because: "chance", tasks: 30 },
      notes: [
        { kind: "few", count: 1 },
        { kind: "something_new", count: 2 },
        { kind: "all_wrong", count: 3 },
      ],
    }),
  ).toEqual([
    "The difference may be chance",
    "About 30 tasks would tell",
    "Only 1 task, so take this as a hint",
    "Nobody got 3 tasks right. Check the expected answers",
  ]);
});

it("offers the setup a test recommends and says what came of it", () => {
  expect([applyWord(copy, run), appliedWord(copy, run)]).toEqual([null, null]);
  const change = { setup: "own", how: "change" } as const;
  const other = { setup: "codex", how: "copy" } as const;
  expect(applyWord(copy, { ...run, use: change })).toBe("Use this setup");
  expect(applyWord(copy, { ...run, use: other })).toBe("New agent on Codex");
  const made = { agent: "new", name: "Integrator (Codex)", without: [] };
  expect(appliedWord(copy, { ...run, used: { ...change, ...made } })).toBe(
    "Changed to Claude Opus 5.5 · High",
  );
  expect(appliedWord(copy, { ...run, used: { ...other, ...made } })).toBe(
    "Created Integrator (Codex)",
  );
});

it("tells the person the name and the agent what runs", () => {
  const order = orderOf(input, "read", [setup("own"), setup("codex")]);
  const [line, told] = startedText(copy, "run-1", plan, order).split("\n");
  expect(line).toBe("✓ Definite integrals");
  expect(told).toBe(
    "The person started the test: run run-1, access read. Compared: " +
      "Its own setup (Claude Opus 5.5 · High); On Codex (Claude Opus 5.5 · High).",
  );
});

it("has Korean words for everything a test says", () => {
  const ko = inlineCardCopy("ko").test;
  expect(Object.keys(ko.notes)).toEqual(Object.keys(copy.test.notes));
  expect(Object.keys(ko.because)).toEqual(Object.keys(copy.test.because));
  expect(ko.count(24, 0)).toBe("답 24개");
});

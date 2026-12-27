import type { NablaBuildTestInput } from "@nabla-engine/contracts";

import { effortName, type InlineCardCopy } from "../inlineCard/inlineCardCopy";
import { outcomeText } from "./buildCard.logic";
import type {
  SwarmAccess,
  TestAsk,
  TestOrder,
  TestPlan,
  TestRun,
  TestSetup,
  TestTask,
} from "./builderHost";
import type { BuildText } from "./parts";

/** What Nabla is asked to plan: the call without what only the card says. */
export function askOf(input: NablaBuildTestInput, access: SwarmAccess): TestAsk {
  const { question: _question, ...test } = input;
  return { ...test, access };
}

export function orderOf(
  input: NablaBuildTestInput,
  access: SwarmAccess,
  setups: ReadonlyArray<Pick<TestSetup, "id">>,
): TestOrder {
  const { compare: _compare, ...test } = askOf(input, access);
  return { ...test, setups: setups.map(({ id }) => id) };
}

/** What is compared until the person says otherwise. */
export const firstSetups = (plan: TestPlan | null): ReadonlySet<string> =>
  new Set(plan?.setups.filter(({ picked }) => picked).map(({ id }) => id));

/** The setups in sight from the start, and those folded away; a press hides none of the first. */
export function shownSetups({ setups }: TestPlan, picked: ReadonlySet<string>) {
  const main = setups.filter((setup) => setup.picked || picked.has(setup.id));
  return main.length === 0
    ? { main: setups, rest: [] }
    : { main, rest: setups.filter((setup) => !main.includes(setup)) };
}

/** How often models are asked: once for every answer, and once more where one checks it. */
export function countOf({ tasks, repeat }: TestPlan, setups: number) {
  const judged = tasks.filter((task) => task.judged).length;
  return { answers: tasks.length * setups * repeat, checks: judged * setups * repeat };
}

/** A setup by what sets it apart from the agent as it is. */
export function setupName(copy: InlineCardCopy, setup: TestSetup): string {
  const { test } = copy;
  if (setup.kind !== "other") return test[setup.kind];
  const { differs, harness, model, effort } = setup;
  if (differs.includes("harness")) return test.on(harness);
  return !differs.includes("model") && effort !== null
    ? test.atEffort(effortName(copy, effort))
    : test.withModel(model ?? harness);
}

/** What a setup runs on, such as `GPT-6.3 Astra · High`. Its logo and name say where. */
export const runsOn = (copy: InlineCardCopy, { harness, model, effort }: TestSetup) =>
  [model ?? harness, effort && effortName(copy, effort)].filter(Boolean).join(" · ");

const taskText = ({ test }: InlineCardCopy, task: TestTask, index: number): BuildText => ({
  title: `${index + 1}. ${task.id}`,
  text: [
    task.task,
    (task.judged ? test.judged : test.expected)(task.expected),
    ...(task.source ? [test.source(task.source)] : []),
  ].join("\n\n"),
});

/** Everything the person agrees to, in full. */
export const planTexts = (copy: InlineCardCopy, plan: TestPlan): ReadonlyArray<BuildText> => [
  ...plan.tasks.map((task, index) => taskText(copy, task, index)),
  ...(plan.checker === null ? [] : [{ title: copy.test.checker, text: plan.checker }]),
  ...plan.setups
    .filter(({ why, without }) => why.length + without.length > 0)
    .map((setup) => ({
      title: [setupName(copy, setup), runsOn(copy, setup)].join(" · "),
      text: [
        ...setup.why,
        ...(setup.without.length === 0 ? [] : [copy.test.without(setup.without.join(", "))]),
      ].join("\n"),
    })),
];

/** Every task with the answers that weren't right, those tasks first. */
export function resultTexts(copy: InlineCardCopy, run: TestRun): ReadonlyArray<BuildText> {
  const { test } = copy;
  const names = new Map(run.setups.map((setup) => [setup.id, setupName(copy, setup)]));
  const texts = run.tasks.map((task, index) => {
    const { title, text } = taskText(copy, task, index);
    const missed = run.missed
      .filter((miss) => miss.task === task.id)
      .map(({ setup, state, answer, reason }) =>
        [
          [names.get(setup), test.missed[state]].filter(Boolean).join(" · "),
          ...(answer ? [test.answered(answer)] : []),
          ...(reason ? [reason] : []),
        ].join("\n"),
      );
    return { title, text: [text, ...missed].join("\n\n"), right: missed.length === 0 };
  });
  return texts.toSorted((a, b) => Number(a.right) - Number(b.right));
}

/** What the result says beyond its numbers, in the order that matters. */
export function resultWords({ test }: InlineCardCopy, run: TestRun): ReadonlyArray<string> {
  const words: Readonly<Record<string, (count: number) => string>> = test.notes;
  const { pick } = run;
  return [
    ...(pick === null ? [] : [test.because[pick.because]]),
    ...(pick?.tasks ? [test.settles(pick.tasks)] : []),
    ...run.notes.flatMap(({ kind, count }) => words[kind]?.(count) ?? []),
  ];
}

/** The button for what a test recommends. */
export function applyWord({ test }: InlineCardCopy, run: TestRun): string | null {
  if (run.use === null) return null;
  const { setup, how } = run.use;
  return how === "change"
    ? test.change
    : test.copy(run.setups.find(({ id }) => id === setup)?.harness ?? "");
}

/** What came of that button. */
export function appliedWord(copy: InlineCardCopy, run: TestRun): string | null {
  if (run.used === null) return null;
  const { setup, how, name } = run.used;
  const chosen = run.setups.find(({ id }) => id === setup);
  return how === "copy"
    ? copy.test.copied(name)
    : copy.test.changed(chosen ? runsOn(copy, chosen) : name);
}

/** The card's answer once its test runs: the name for the person, the rest for the agent. */
export const startedText = (
  copy: InlineCardCopy,
  runId: string,
  plan: TestPlan,
  order: TestOrder,
) => {
  const chosen = plan.setups.filter(({ id }) => order.setups.includes(id));
  return [
    outcomeText([plan.name]),
    `The person started the test: run ${runId}, access ${order.access}. Compared: ${chosen
      .map((setup) => `${setupName(copy, setup)} (${runsOn(copy, setup)})`)
      .join("; ")}.`,
    "It works by itself, and its result comes back to this chat. Never poll it or answer the tasks yourself. Say in one short sentence that it runs, then end your turn.",
  ].join("\n");
};

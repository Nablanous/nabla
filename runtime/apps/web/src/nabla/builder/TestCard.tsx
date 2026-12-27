import type { EnvironmentId, NablaBuildTestInput } from "@nabla-engine/contracts";
import { CheckIcon, ChevronDownIcon } from "lucide-react";
import { useState } from "react";

import { Button } from "../../components/ui/button";
import { Skeleton } from "../../components/ui/skeleton";
import { cn } from "../../lib/utils";
import { CardFoot } from "../inlineCard/CardFoot";
import { cardText } from "../inlineCard/inlineCard.logic";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { openInNabla } from "../nablaOpen";
import { NablaApprovalActions, NablaErrorState } from "../ui";
import { outcomeText, toggled } from "./buildCard.logic";
import type { NablaTestHost, SwarmCardRef, TestPlan, TestRun } from "./builderHost";
import { BuilderAgentIcon, BuildFrame, BuildTexts, Note, PickRow, Working } from "./parts";
import {
  AccessControl,
  ApproveCost,
  Heading,
  type Looked,
  StartedRun,
  useKept,
  useStartedRun,
} from "./startedRun";
import { isWider } from "./swarmCard.logic";
import { useAgentLooks } from "./TeamCard";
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
import type { BuildCardState } from "./useBuildCard";
import { useHostSource } from "./useHostSource";

interface TestCardProps {
  readonly input: NablaBuildTestInput;
  readonly card: BuildCardState;
  readonly environmentId: EnvironmentId;
  readonly at: SwarmCardRef;
}

/**
 * A test of an agent on tasks with known answers (`nabla_build_test`): a checklist of what it is
 * compared with, then how many answers each got right. The agent reads the result as a message.
 */
export function TestCard(props: TestCardProps) {
  const { input, card, at, environmentId } = props;
  const copy = useInlineCardCopy();
  const looked = useStartedRun(card, at);
  if (!looked.started) return <Plan {...props} looked={looked} />;
  const test = looked.run?.test ?? null;
  const apply = card.builder?.test?.apply;
  const label = test && applyWord(copy, test);
  return (
    <StartedRun
      tool="nabla_build_test"
      title={cardText(test?.name ?? input.name, copy.hidden)}
      card={card}
      at={at}
      looked={looked}
      words={copy.test}
      texts={test === null ? [] : resultTexts(copy, test)}
      next={
        test && apply && label
          ? { label, failed: copy.test.applyFailed, press: () => apply(at, test.id) }
          : undefined
      }
    >
      {test === null ? null : (
        <>
          <Scores
            test={test}
            over={looked.run?.status !== "running"}
            environmentId={environmentId}
          />
          <Used test={test} />
        </>
      )}
    </StartedRun>
  );
}

function Plan(props: TestCardProps & { readonly looked: Looked }) {
  const { input, card, environmentId, at, looked } = props;
  const { look } = looked;
  const copy = useInlineCardCopy();
  const words = copy.test;
  const lookOf = useAgentLooks(environmentId);
  const { edits, open, problem } = card;
  const host = card.builder?.test;
  const access = edits.access ?? input.access ?? "read";
  const source = open && host ? host.plan(askOf(input, access)) : undefined;
  const read = useHostSource(source);
  const plan = useKept(read?.data ?? null);

  const name = cardText(plan?.name ?? input.name, copy.hidden);
  const picked = card.picked ?? firstSetups(plan);
  const chosen = plan?.setups.filter(({ id, blocked }) => blocked === null && picked.has(id)) ?? [];
  const count = plan && countOf(plan, chosen.length);
  const tooMany = plan !== null && count !== null && count.answers + count.checks > plan.most;
  const tasks = plan?.tasks.length ?? input.tasks?.length;
  const skip = {
    label: copy.skip,
    onClick: () => card.answer(outcomeText([], [input.name])),
  };

  const start = (test: NablaTestHost, shown: TestPlan) =>
    void card.save(async () => {
      const order = orderOf(input, access, chosen);
      const runId = await test.start(at, order);
      card.edit({ approval: runId === null });
      return runId === null ? null : startedText(copy, runId, shown, order);
    });

  return (
    <BuildFrame
      tool="nabla_build_test"
      foot={
        open && host ? (
          <CardFoot
            answers={
              card.busy ? (
                <Working word={copy.swarm.starting} />
              ) : plan !== null && plan.problem !== null ? (
                <NablaApprovalActions
                  approve={{
                    label: words.fix,
                    onClick: () => card.answer(outcomeText([], [input.name], [plan.problem ?? ""])),
                  }}
                  reject={skip}
                />
              ) : (
                <NablaApprovalActions
                  approve={{
                    label: copy.swarm.start,
                    onClick: () => plan && start(host, plan),
                    disabled: chosen.length === 0 || tooMany,
                  }}
                  reject={skip}
                />
              )
            }
          >
            {plan === null ? null : <BuildTexts texts={planTexts(copy, plan)} />}
            <AccessControl
              access={access}
              onChange={card.busy ? undefined : (value) => card.edit({ access: value })}
            />
          </CardFoot>
        ) : undefined
      }
    >
      {open ? (
        <p className="text-sm font-medium break-keep wrap-anywhere text-foreground">
          {cardText(input.question, copy.hidden)}
        </p>
      ) : null}
      <div className="flex min-w-0 flex-col gap-0.5">
        <p className="truncate text-base font-medium text-foreground">{name}</p>
        <p className="truncate text-sm text-muted-foreground">
          {[
            plan?.agent ?? lookOf(input.agent).name,
            ...(tasks === undefined ? [] : [words.tasks(tasks)]),
          ].join(" · ")}
        </p>
      </div>
      {!open ? null : host === undefined ? (
        <Note title={copy.notHere} />
      ) : plan === null ? (
        read?.phase === "failed" ? (
          <NablaErrorState title={words.loadFailed} onRetry={source?.retry} />
        ) : (
          <Skeleton className="h-24" aria-label="Loading" />
        )
      ) : plan.setups.length === 0 ? null : (
        <Setups
          plan={plan}
          picked={picked}
          count={count}
          environmentId={environmentId}
          onPick={card.busy ? undefined : (id) => card.pick(toggled(picked, id))}
        />
      )}
      {!open ? null : problem !== null ? (
        <NablaErrorState title={problem.title} detail={problem.detail} onRetry={card.resend} />
      ) : plan?.problem ? (
        <NablaErrorState title={plan.problem} className="whitespace-pre-line" />
      ) : edits.approval === true ? (
        <ApproveCost />
      ) : plan !== null && tooMany ? (
        <Note title={words.tooMany(plan.most)} />
      ) : look !== null && isWider(access, look.access) ? (
        <Note title={copy.swarm.wider} />
      ) : null}
    </BuildFrame>
  );
}

/** What is compared, each with what it runs on. A press leaves it out or takes it in. */
function Setups(props: {
  readonly plan: TestPlan;
  readonly picked: ReadonlySet<string>;
  readonly count: ReturnType<typeof countOf> | null;
  readonly environmentId: EnvironmentId;
  readonly onPick: ((id: string) => void) | undefined;
}) {
  const { plan, picked, count, onPick } = props;
  const copy = useInlineCardCopy();
  const words = copy.test;
  const lookOf = useAgentLooks(props.environmentId);
  const [unfolded, setUnfolded] = useState(false);
  const { main, rest } = shownSetups(plan, picked);
  return (
    <section className="flex min-w-0 flex-col gap-1">
      <Heading note={count?.answers ? words.count(count.answers, count.checks) : undefined}>
        {words.compare}
      </Heading>
      <div role="group" aria-label={words.compare} className="-mx-2 flex flex-col">
        {[...main, ...(unfolded ? rest : [])].map((setup) => (
          <div key={setup.id} className={cn(setup.blocked !== null && "opacity-60")}>
            <PickRow
              data-test-setup={setup.id}
              name={setupName(copy, setup)}
              sub={setup.blocked ?? runsOn(copy, setup)}
              mark={setup.behind ? words.behind : undefined}
              icon={
                <BuilderAgentIcon
                  agentId={setup.agent}
                  name={setup.harness}
                  driver={lookOf(setup.agent).driver}
                  size={32}
                />
              }
              picked={setup.blocked === null && picked.has(setup.id)}
              onPick={onPick && setup.blocked === null ? () => onPick(setup.id) : undefined}
            >
              <span className="shrink-0 text-xs whitespace-nowrap text-muted-foreground tabular-nums">
                {setup.metered
                  ? copy.swarm.metered
                  : setup.left === null
                    ? null
                    : copy.swarm.left(Math.round(setup.left))}
              </span>
            </PickRow>
          </div>
        ))}
      </div>
      {rest.length > 0 && !unfolded ? (
        <Button
          variant="ghost-muted"
          size="sm"
          className="-ml-3 self-start"
          onClick={() => setUnfolded(true)}
        >
          {copy.swarm.more(rest.length)}
          <ChevronDownIcon aria-hidden />
        </Button>
      ) : null}
      {plan.refused.map((reason) => (
        <Note key={reason} title={reason} />
      ))}
    </section>
  );
}

/** How many answers each setup got right, and what that says. */
function Scores(props: {
  readonly test: TestRun;
  /** Until then the shares jump with every answer, so only their numbers show. */
  readonly over: boolean;
  readonly environmentId: EnvironmentId;
}) {
  const { test, over } = props;
  const copy = useInlineCardCopy();
  const words = copy.test;
  const lookOf = useAgentLooks(props.environmentId);
  // What may be chance recommends nothing.
  const best = test.pick?.because === "chance" ? null : test.pick?.setup;
  return (
    <section className="flex min-w-0 flex-col gap-1">
      <Heading note={words.tasks(test.tasks.length)}>{words.right}</Heading>
      <ul className="flex min-w-0 flex-col">
        {test.setups.map((setup) => (
          <li
            key={setup.id}
            data-test-setup={setup.id}
            className="flex min-h-11 min-w-0 items-center gap-3 py-1"
          >
            <span aria-hidden className="flex size-8 shrink-0 items-center justify-center">
              <BuilderAgentIcon
                agentId={setup.agent}
                name={setup.harness}
                driver={lookOf(setup.agent).driver}
                size={32}
              />
            </span>
            <span className="flex min-w-0 flex-1 flex-col">
              <span className="flex min-w-0 items-baseline gap-1.5 text-sm">
                <span className="truncate text-foreground">{setupName(copy, setup)}</span>
                {best === setup.id ? (
                  <span className="shrink-0 text-xs text-muted-foreground">{words.best}</span>
                ) : null}
              </span>
              <span className="truncate text-xs text-muted-foreground">{runsOn(copy, setup)}</span>
            </span>
            {setup.graded === 0 ? null : (
              <>
                {over ? (
                  <span
                    aria-hidden
                    className="h-1 w-16 shrink-0 overflow-hidden rounded-full bg-muted"
                  >
                    <span
                      className="block h-full rounded-full bg-foreground/60"
                      style={{ width: `${(100 * setup.right) / setup.graded}%` }}
                    />
                  </span>
                ) : null}
                <span className="w-10 shrink-0 text-right text-sm text-foreground tabular-nums">
                  <span aria-hidden>{`${setup.right}/${setup.graded}`}</span>
                  <span className="sr-only">{words.share(setup.right, setup.graded)}</span>
                </span>
              </>
            )}
          </li>
        ))}
      </ul>
      {resultWords(copy, test).map((line, index) => (
        <p
          key={line}
          className={cn(
            "text-sm break-keep wrap-anywhere",
            index === 0 && test.pick !== null ? "text-foreground" : "text-muted-foreground",
          )}
        >
          {line}
        </p>
      ))}
    </section>
  );
}

/** What the person had done about it, until that is no longer how it is. */
function Used({ test }: { readonly test: TestRun }) {
  const copy = useInlineCardCopy();
  const { use, used } = test;
  if (use !== null || used === null) return null;
  return (
    <div className="flex min-w-0 items-center gap-3">
      <div className="flex min-w-0 flex-1 flex-col">
        <p role="status" className="flex min-w-0 items-center gap-1.5 text-sm text-foreground">
          <CheckIcon aria-hidden className="size-4 shrink-0 text-success" />
          <span className="min-w-0 wrap-anywhere">{appliedWord(copy, test)}</span>
        </p>
        {used.without.length === 0 ? null : (
          <p className="text-xs wrap-anywhere text-muted-foreground">
            {copy.test.without(used.without.join(", "))}
          </p>
        )}
      </div>
      <Button
        variant="outline"
        size="sm"
        onClick={() => openInNabla({ place: "agents", agentId: used.agent })}
      >
        <span className="text-sm">{copy.test.openAgent}</span>
      </Button>
    </div>
  );
}

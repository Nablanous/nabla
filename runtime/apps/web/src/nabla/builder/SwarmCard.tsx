import { type EnvironmentId, type NablaBuildSwarmInput, ThreadId } from "@nabla-engine/contracts";
import {
  CheckIcon,
  ChevronDownIcon,
  CircleHelpIcon,
  CircleIcon,
  type LucideIcon,
  WrenchIcon,
  XIcon,
} from "lucide-react";
import { useState } from "react";

import { Button } from "../../components/ui/button";
import { MenuRadioGroup, MenuRadioItem } from "../../components/ui/menu";
import { Skeleton } from "../../components/ui/skeleton";
import { Textarea } from "../../components/ui/textarea";
import { cn } from "../../lib/utils";
import { ensureLocalApi } from "../../localApi";
import { usePartAsks } from "../inlineCard/askChat";
import { CardFoot } from "../inlineCard/CardFoot";
import { cardText } from "../inlineCard/inlineCard.logic";
import { effortName, type InlineCardCopy, useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { NablaApprovalActions, NablaErrorState } from "../ui";
import { toggled } from "./buildCard.logic";
import type {
  NablaSwarmHost,
  SwarmAgent,
  SwarmBilling,
  SwarmCardRef,
  SwarmChoice,
  SwarmCrew,
  SwarmPoint,
} from "./builderHost";
import {
  BuilderAgentIcon,
  BuildFrame,
  type BuildText,
  BuildTexts,
  Control,
  Note,
  PickRow,
  Working,
} from "./parts";
import {
  AccessControl,
  ApproveCost,
  Heading,
  type Looked,
  PressFailed,
  StartedRun,
  useKept,
  useStartedRun,
} from "./startedRun";
import {
  agentsIn,
  choiceFor,
  choicesIn,
  choose,
  expertPick,
  firstPicks,
  isWider,
  leadPick,
  onlyLeads,
  orderOf,
  pickModel,
  planOf,
  runsOn,
  settled,
  shownAgents,
  startedText,
  type SwarmDraft,
  type SwarmPick,
} from "./swarmCard.logic";
import { useAgentLooks } from "./TeamCard";
import { type BuildCardState, reasonOf } from "./useBuildCard";
import { useHostSource } from "./useHostSource";
import { useNewFaces } from "./useNewFaces";

interface SwarmCardProps {
  readonly input: NablaBuildSwarmInput;
  readonly card: BuildCardState;
  readonly environmentId: EnvironmentId;
  readonly at: SwarmCardRef;
}

/**
 * A swarm, from the goal the person agrees to until its result (`nabla_build_swarm`): the plan with
 * a checklist of the agents for it, then how far the work is. The result itself comes as a message.
 */
export function SwarmCard(props: SwarmCardProps) {
  const { input, card, at } = props;
  const words = useInlineCardCopy().swarm;
  const looked = useStartedRun(card, at);
  return looked.started ? (
    <StartedRun
      tool="nabla_build_swarm"
      title={input.title}
      card={card}
      at={at}
      looked={looked}
      words={words}
    >
      {looked.run === null ? null : <Points points={looked.run.points} />}
    </StartedRun>
  ) : (
    <Plan {...props} looked={looked} />
  );
}

function Plan(props: SwarmCardProps & { readonly looked: Looked }) {
  const { input, card, environmentId, at, looked } = props;
  const { host, look } = looked;
  const copy = useInlineCardCopy();
  const words = copy.swarm;
  const { computer, edits, open, problem } = card;
  const { draft } = edits;
  const plan = planOf(input, edits);
  const { pieces, specialists, tools } = input;
  const chosen = edits.chosen ?? input.chosen ?? [];
  const wanted = card.picked === null ? chosen : choicesIn(input, edits, card.picked);
  const crewSource =
    open && host
      ? host.crew({
          goal: plan.goal,
          agents: card.picked === null ? (input.agents ?? null) : agentsIn(card.picked),
          ...(wanted.length === 0 ? {} : { chosen: wanted }),
          ...(pieces === undefined ? {} : { pieces }),
          ...(specialists === undefined ? {} : { specialists }),
          ...(tools === undefined ? {} : { tools }),
        })
      : undefined;
  const read = useHostSource(crewSource);
  const crew = useKept(read?.data ?? null);
  const picked = card.picked ?? firstPicks(crew, input);
  const access = edits.access ?? input.access ?? look?.access ?? "read";
  const order = orderOf(input, settled(edits), picked, access);
  const ready =
    look !== null &&
    crew !== null &&
    crew.problem === null &&
    order.goal !== "" &&
    order.agents.length > 0;

  const start = (swarm: NablaSwarmHost) =>
    void card.save(async () => {
      const runId = await swarm.start(at, order);
      card.edit({ ...settled(edits), draft: undefined, approval: runId === null });
      return runId === null ? null : startedText(runId, order, input);
    });

  return (
    <BuildFrame
      tool="nabla_build_swarm"
      reopen={card.reopen}
      place={computer && copy.runsOn(computer.name)}
      foot={
        open && host ? (
          <CardFoot
            answers={
              card.busy ? (
                <Working word={words.starting} />
              ) : (
                <NablaApprovalActions
                  approve={{ label: words.start, onClick: () => start(host), disabled: !ready }}
                  reject={
                    draft === undefined
                      ? {
                          label: words.edit,
                          onClick: () =>
                            card.edit({
                              draft: { goal: plan.goal, doneWhen: plan.doneWhen.join("\n") },
                            }),
                        }
                      : {
                          label: words.done,
                          onClick: () => card.edit({ ...settled(edits), draft: undefined }),
                        }
                  }
                />
              )
            }
          >
            <BuildTexts texts={planTexts(copy, input, plan, crew)} />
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
      <div className="flex min-w-0 flex-col gap-1">
        <p className="truncate text-base font-medium text-foreground">{input.title}</p>
        {draft === undefined ? (
          <p className="line-clamp-4 text-sm break-keep wrap-anywhere whitespace-pre-wrap text-muted-foreground">
            {plan.goal}
          </p>
        ) : null}
      </div>
      {draft === undefined ? (
        <Points
          points={plan.doneWhen.map((text) => ({ text, state: "unchecked", why: null }))}
          planned
        />
      ) : (
        <Draft
          draft={draft}
          disabled={card.busy}
          onChange={(change) => card.edit({ draft: { ...draft, ...change } })}
        />
      )}
      {!open ? null : host === undefined ? (
        <Note title={copy.notHere} />
      ) : looked.failed ? (
        <NablaErrorState title={looked.why || words.lookFailed} onRetry={looked.retry} />
      ) : crew === null ? (
        read?.phase === "failed" ? (
          <NablaErrorState
            title={reasonOf(read.error) || words.loadFailed}
            onRetry={crewSource?.retry}
          />
        ) : (
          <Skeleton className="h-24" aria-label="Loading" />
        )
      ) : (
        <Crew
          crew={crew}
          input={input}
          card={card}
          picked={picked}
          chosen={chosen}
          answered={read?.data === crew && crew.problem === null}
          environmentId={environmentId}
          at={at}
          onPick={card.busy ? undefined : (id) => card.pick(toggled(picked, id))}
          onChoose={
            card.busy ? undefined : (id, pick) => card.edit({ chosen: choose(chosen, id, pick) })
          }
          onBill={
            host.bill &&
            (async (id, billing) => {
              await host.bill?.(id, billing);
              if (billing === "subscription" && card.picked !== null && !card.picked.has(id)) {
                card.pick(toggled(card.picked, id));
              }
              crewSource?.retry();
            })
          }
        />
      )}
      {!open ? null : problem !== null ? (
        <PressFailed problem={problem} onRetry={card.resend} />
      ) : crew?.problem ? (
        <NablaErrorState title={crew.problem} />
      ) : edits.approval === true ? (
        <ApproveCost computer={computer} />
      ) : look !== null && isWider(access, look.access) ? (
        <Note title={words.wider} />
      ) : null}
    </BuildFrame>
  );
}

function Draft(props: {
  readonly draft: SwarmDraft;
  readonly disabled: boolean;
  readonly onChange: (change: Partial<SwarmDraft>) => void;
}) {
  const { swarm } = useInlineCardCopy();
  return (
    <>
      <div className="flex min-w-0 flex-col gap-1.5">
        <Heading>{swarm.goal}</Heading>
        <Textarea
          aria-label={swarm.goal}
          value={props.draft.goal}
          disabled={props.disabled}
          onChange={(event) => props.onChange({ goal: event.currentTarget.value })}
        />
      </div>
      <div className="flex min-w-0 flex-col gap-1.5">
        <Heading note={swarm.onePerLine}>{swarm.doneWhen}</Heading>
        <Textarea
          aria-label={swarm.doneWhen}
          value={props.draft.doneWhen}
          disabled={props.disabled}
          onChange={(event) => props.onChange({ doneWhen: event.currentTarget.value })}
        />
      </div>
    </>
  );
}

const POINT_ICONS: Readonly<Record<SwarmPoint["state"], readonly [LucideIcon, string]>> = {
  met: [CheckIcon, "text-success"],
  unmet: [XIcon, "text-destructive-foreground"],
  unsure: [CircleHelpIcon, "text-warning"],
  unchecked: [CircleIcon, "text-muted-foreground opacity-60"],
};

/** What has to be true at the end, and whether it is once somebody checked. */
function Points(props: {
  readonly points: ReadonlyArray<SwarmPoint>;
  /** Nothing has been checked yet, so no point needs a word for it. */
  readonly planned?: boolean;
}) {
  const { swarm } = useInlineCardCopy();
  if (props.points.length === 0) return null;
  return (
    <section className="flex min-w-0 flex-col gap-1.5">
      <Heading>{swarm.doneWhen}</Heading>
      <ul className="flex min-w-0 flex-col gap-1">
        {props.points.map(({ text, state, why }) => {
          const [Icon, tone] = POINT_ICONS[state];
          return (
            <li key={text} data-swarm-point={state} className="flex min-w-0 gap-2 text-sm">
              <Icon aria-hidden className={cn("mt-0.5 size-4 shrink-0 p-px", tone)} />
              <span className="flex min-w-0 flex-col break-keep wrap-anywhere">
                <span className="text-foreground">
                  {text}
                  {props.planned ? null : (
                    <span className="sr-only">{` · ${swarm.points[state]}`}</span>
                  )}
                </span>
                {why && state !== "met" ? (
                  <span className="text-xs text-muted-foreground">{why}</span>
                ) : null}
              </span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

// One agent alone takes the whole row, so its box stands at the edge of the card.
const PICKS = "-mx-2 grid grid-cols-1 gap-x-4 @[30rem]:grid-cols-2 [&>:only-child]:col-span-full";

/** An account Nabla can't tell the billing of. It takes part once the person says it is a plan. */
function BillingAsk(props: {
  readonly agent: string;
  readonly name: string;
  readonly driver: ReturnType<ReturnType<typeof useAgentLooks>>["driver"];
  readonly onAnswer: (billing: SwarmBilling) => Promise<void>;
}) {
  const { agent, name } = props;
  const { swarm } = useInlineCardCopy();
  const [state, setState] = useState<"asking" | "saving" | "failed">("asking");
  const answer = (billing: SwarmBilling) => {
    setState("saving");
    props.onAnswer(billing).catch(() => setState("failed"));
  };
  return (
    <div
      role="group"
      aria-label={`${name}: ${swarm.billing}`}
      data-swarm-asks={agent}
      className="col-span-full flex min-h-11 min-w-0 flex-wrap items-center gap-x-3 gap-y-1 rounded-md px-2 py-1"
    >
      <BuilderAgentIcon agentId={agent} name={name} driver={props.driver} size={32} />
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="truncate text-sm text-foreground">{name}</span>
        <span className="truncate text-xs text-muted-foreground">
          {state === "failed" ? swarm.billingFailed : swarm.billing}
        </span>
      </span>
      <span className="flex shrink-0 gap-1.5">
        <Button
          size="xs"
          variant="outline"
          disabled={state === "saving"}
          onClick={() => answer("subscription")}
        >
          {swarm.subscription}
        </Button>
        <Button
          size="xs"
          variant="outline"
          disabled={state === "saving"}
          onClick={() => answer("metered")}
        >
          {swarm.metered}
        </Button>
      </span>
    </div>
  );
}

/** What an agent runs on, in words the person presses to change them until the swarm starts. */
function RunsOn(props: {
  readonly agent: SwarmAgent;
  readonly choice: SwarmChoice | undefined;
  readonly answered: boolean;
  readonly onChoose: (pick: SwarmPick) => void;
}) {
  const { agent, choice, onChoose } = props;
  const copy = useInlineCardCopy();
  const now = runsOn(agent, choice, props.answered);
  const model = cardText(now.model ?? copy.swarm.letNablaPick, copy.hidden);
  const effort = now.effort === null ? copy.effortUnset : effortName(copy, now.effort);
  const byNabla = (
    <MenuRadioItem value="" closeOnClick>
      {copy.swarm.letNablaPick}
    </MenuRadioItem>
  );
  return (
    <span className="-ml-1 flex min-w-0 items-center text-xs text-muted-foreground [&>button]:relative [&>button]:z-10">
      <Control
        place="row"
        label={model}
        name={`${agent.name} ${copy.model}: ${model}`}
        menu={
          now.models.length > 0 && (
            <MenuRadioGroup
              value={choice?.model === undefined ? "" : (now.modelId ?? "")}
              onValueChange={(id: string) => onChoose(pickModel(now, choice, id || undefined))}
            >
              {byNabla}
              {now.models.map(({ id, name }) => (
                <MenuRadioItem key={id} value={id} closeOnClick>
                  {cardText(name, copy.hidden)}
                </MenuRadioItem>
              ))}
            </MenuRadioGroup>
          )
        }
      />
      {now.effort === null && now.efforts.length === 0 ? null : (
        <>
          <span aria-hidden>·</span>
          <Control
            place="row"
            label={effort}
            name={`${agent.name} ${copy.effort}: ${effort}`}
            menu={
              now.efforts.length > 0 && (
                <MenuRadioGroup
                  value={choice?.effort === undefined ? "" : (now.effort ?? "")}
                  onValueChange={(id: string) =>
                    onChoose({
                      model: choice?.model === undefined ? undefined : (now.modelId ?? undefined),
                      effort: id || undefined,
                    })
                  }
                >
                  {byNabla}
                  {now.efforts.map((id) => (
                    <MenuRadioItem key={id} value={id} closeOnClick>
                      {effortName(copy, id)}
                    </MenuRadioItem>
                  ))}
                </MenuRadioGroup>
              )
            }
          />
        </>
      )}
    </span>
  );
}

/** Who does the work: the agents the person has, and the experts made for this goal. */
function Crew(props: {
  readonly crew: SwarmCrew;
  readonly input: NablaBuildSwarmInput;
  readonly card: BuildCardState;
  readonly picked: ReadonlySet<string>;
  readonly chosen: ReadonlyArray<SwarmChoice>;
  /** Whether `crew` is what comes of `chosen`. */
  readonly answered: boolean;
  readonly environmentId: EnvironmentId;
  readonly at: SwarmCardRef;
  readonly onPick: ((id: string) => void) | undefined;
  readonly onChoose: ((id: string, pick: SwarmPick) => void) | undefined;
  readonly onBill: ((id: string, billing: SwarmBilling) => Promise<void>) | undefined;
}) {
  const { crew, input, picked, chosen, answered, onPick, onChoose, onBill } = props;
  const { computer } = props.card;
  const copy = useInlineCardCopy();
  const words = copy.swarm;
  const lookOf = useAgentLooks(props.environmentId);
  const [unfolded, setUnfolded] = useState(false);
  const experts = input.specialists ?? [];
  const faces = useNewFaces(
    props.card.builder,
    experts.map(({ name, does }, index) => ({
      id: `expert_${index + 1}`,
      name,
      description: does,
    })),
    true,
  );
  const { main, rest } = shownAgents(crew, input, picked);
  const folded = rest.length + crew.away.length;
  const leader = onlyLeads(crew, input);

  const row = (agent: SwarmAgent) => {
    const pick = agent.id === leader ? leadPick(agent.id) : agent.id;
    return (
      <PickRow
        key={agent.id}
        data-swarm-agent={agent.id}
        name={agent.name}
        sub={
          onChoose && picked.has(agent.id) && agent.models?.length ? (
            <RunsOn
              agent={agent}
              choice={choiceFor(chosen, agent.id)}
              answered={answered}
              onChoose={(pick) => onChoose(agent.id, pick)}
            />
          ) : (
            modelText(copy, (picked.has(leadPick(agent.id)) && crew.leadsOn) || agent)
          )
        }
        mark={[
          ...(agent.id === crew.lead ? [copy.lead] : []),
          ...(agent.easier ? [words.easier] : []),
        ].join(" · ")}
        icon={lookOf(agent.id).face(32)}
        picked={picked.has(pick)}
        onPick={onPick && (() => onPick(pick))}
      >
        <span className="shrink-0 text-xs whitespace-nowrap text-muted-foreground tabular-nums">
          {agent.metered
            ? words.metered
            : agent.left === null
              ? null
              : words.left(Math.round(agent.left))}
        </span>
      </PickRow>
    );
  };

  return (
    <>
      <section className="flex min-w-0 flex-col gap-1">
        <Heading
          note={
            input.atOnce !== undefined
              ? words.atMost(input.atOnce)
              : crew.atOnce === null
                ? undefined
                : words.atOnce(crew.atOnce)
          }
        >
          {words.agents}
        </Heading>
        <div role="group" aria-label={words.agents} className={PICKS}>
          {main.map(row)}
          {onBill && crew.asks
            ? crew.asks.map(({ id, name }) => (
                <BillingAsk
                  key={id}
                  agent={id}
                  name={name}
                  driver={lookOf(id).driver}
                  onAnswer={(billing) => onBill(id, billing)}
                />
              ))
            : null}
          {/* How an account of another computer is paid for is said there. */}
          {computer !== null && crew.asks
            ? crew.asks.map(({ id, name }) => (
                <PickRow
                  key={id}
                  data-swarm-agent={id}
                  name={name}
                  sub={words.billingThere}
                  icon={lookOf(id).face(32)}
                  picked={false}
                  onPick={undefined}
                />
              ))
            : null}
          {unfolded ? rest.map(row) : null}
          {unfolded
            ? crew.away.map(({ id, name, reason }) => (
                <div key={id} className="opacity-60">
                  <PickRow
                    data-swarm-agent={id}
                    name={name}
                    sub={reason}
                    icon={lookOf(id).face(32)}
                    picked={false}
                    onPick={undefined}
                  />
                </div>
              ))
            : null}
        </div>
        {folded > 0 && !unfolded ? (
          <Button
            variant="ghost-muted"
            size="sm"
            className="-ml-3 self-start"
            onClick={() => setUnfolded(true)}
          >
            {words.more(folded)}
            <ChevronDownIcon aria-hidden />
          </Button>
        ) : null}
      </section>
      {experts.length > 0 ? (
        <section className="flex min-w-0 flex-col gap-1">
          <Heading>{words.specialists}</Heading>
          <div role="group" aria-label={words.specialists} className={PICKS}>
            {experts.map(({ name, does }, index) => {
              const runsOn = crew.specialists.find((expert) => expert.name === name)?.agent;
              const face = faces?.[index];
              return (
                <PickRow
                  key={name}
                  data-swarm-expert={name}
                  name={cardText(name, copy.hidden)}
                  sub={cardText(does, "")}
                  icon={
                    <BuilderAgentIcon
                      agentId={`expert_${index + 1}`}
                      name={name}
                      driver={runsOn === undefined ? null : lookOf(runsOn).driver}
                      profileIcon={face?.profileIcon}
                      profileColor={face?.profileColor}
                      profileHead={face?.profileHead}
                      away={computer !== null}
                      size={32}
                    />
                  }
                  picked={picked.has(expertPick(name))}
                  onPick={onPick && (() => onPick(expertPick(name)))}
                />
              );
            })}
          </div>
        </section>
      ) : null}
      <MissingTools {...props} />
    </>
  );
}

/** Tools this work wants. One the person asks for here leaves the list once this computer has it. */
function MissingTools({
  crew,
  input,
  card: { builder, computer },
  environmentId,
  at,
}: Pick<Parameters<typeof Crew>[0], "crew" | "input" | "card" | "environmentId" | "at">) {
  const copy = useInlineCardCopy();
  const words = copy.swarm;
  const asks = usePartAsks({
    builder,
    environmentId,
    threadId: ThreadId.make(at.thread),
    cardId: at.item,
    skills: crew.missing.map(({ id = "", name }) => ({ id, title: name })),
    computer,
  });
  const missing = crew.missing.filter(
    (tool) => !asks.programs.some(({ id, here }) => here && id === tool.id),
  );
  if (missing.length === 0) return null;
  return (
    <section className="flex min-w-0 flex-col gap-1">
      <Heading>{words.missing}</Heading>
      {missing.map(({ id = "", name, does, cost, link }) => {
        const Mark = builder?.knownTool?.(id, name)?.icon;
        const ask = asks.install({ id, title: name }, input.title);
        return (
          <div key={name} data-swarm-missing={name} className="flex min-w-0 items-center gap-3">
            <span aria-hidden className="flex size-8 shrink-0 items-center justify-center">
              {Mark ? (
                <Mark size={22} variant="bare" />
              ) : (
                <WrenchIcon size={18} strokeWidth={1.75} />
              )}
            </span>
            <span className="flex min-w-0 flex-1 flex-col">
              <span className="truncate text-sm text-foreground">{name}</span>
              <span className="truncate text-xs text-muted-foreground">
                {[does, cost].filter(Boolean).join(" · ")}
              </span>
            </span>
            {ask?.working ? (
              <Working word={ask.working} />
            ) : (
              <Button
                variant="ghost"
                size="sm"
                aria-label={copy.action(ask?.label ?? words.get, name)}
                onClick={ask?.onAsk ?? (() => void ensureLocalApi().shell.openExternal(link))}
              >
                {ask?.label ?? words.get}
              </Button>
            )}
          </div>
        );
      })}
    </section>
  );
}

const modelText = (copy: InlineCardCopy, { model, effort }: Pick<SwarmAgent, "model" | "effort">) =>
  [model, effort && effortName(copy, effort)].filter(Boolean).join(" · ");

/** Everything the person agrees to, in full: the card itself shows only what decides. */
function planTexts(
  copy: InlineCardCopy,
  input: NablaBuildSwarmInput,
  plan: { readonly goal: string; readonly doneWhen: ReadonlyArray<string> },
  crew: SwarmCrew | null,
): ReadonlyArray<BuildText> {
  const words = copy.swarm;
  const listed = (lines: ReadonlyArray<string>) => lines.map((line) => `• ${line}`).join("\n");
  const counted = (lines: ReadonlyArray<string>) =>
    `${words.pieces(lines.length)}\n${listed(lines)}`;
  const named = (name: string, runsOn: string) => [name, runsOn].filter(Boolean).join(" · ");
  const { pieces = [], specialists = [] } = input;
  const lead = crew?.leadsOn && crew.agents.find(({ id }) => id === crew.lead);
  return [
    { title: words.goal, text: plan.goal },
    ...(plan.doneWhen.length > 0 ? [{ title: words.doneWhen, text: listed(plan.doneWhen) }] : []),
    ...(pieces.length > 0 ? [{ title: words.pieces(pieces.length), text: listed(pieces) }] : []),
    ...(crew?.tools?.length ? [{ title: words.tools, text: listed(crew.tools) }] : []),
    ...(input.checkPieces ? [{ title: words.checked, text: "" }] : []),
    ...specialists.map(({ name, does, instructions, pieces: own = [] }) => {
      const cast = crew?.specialists.find((expert) => expert.name === name);
      return {
        title: named(name, cast ? modelText(copy, cast) : ""),
        text: [does, instructions, ...(own.length > 0 ? [counted(own)] : [])].join("\n\n"),
      };
    }),
    ...(crew?.leadsOn && lead
      ? [
          {
            title: named(`${copy.lead} · ${lead.name}`, modelText(copy, crew.leadsOn)),
            text: crew.leadsOn.why.join("\n"),
          },
        ]
      : []),
    ...(crew?.agents ?? [])
      .filter(({ why }) => why.length > 0)
      .map((agent) => ({
        title: named(agent.name, modelText(copy, agent)),
        text: agent.why.join("\n"),
      })),
  ];
}

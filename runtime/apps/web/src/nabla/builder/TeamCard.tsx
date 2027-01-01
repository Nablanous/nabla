import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import {
  type EnvironmentId,
  type NablaBuildTeamInput,
  type NablaBuildSummaryInput,
  type NablaBuildWorkflowInput,
  type NablaCapabilityActionCard,
  type OrchestrationV2TurnItem,
  savedTeamAgentId,
} from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";
import { type ReactNode, useEffect } from "react";

import { Button } from "../../components/ui/button";
import { Separator } from "../../components/ui/separator";
import { Skeleton } from "../../components/ui/skeleton";
import {
  readLocalStorageValue,
  useLocalStorage,
  writeLocalStorageValue,
} from "../../hooks/useLocalStorage";
import { usePrimaryEnvironmentId } from "../../state/environments";
import { useChatActions } from "../inlineCard/chatActions";
import type { InlineCardText } from "../inlineCard/CardName";
import { CANCELLED_REPLY, cardText, replyShown, type Shown } from "../inlineCard/inlineCard.logic";
import { type InlineCardCopy, useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { NablaInlineCard } from "../inlineCard/NablaInlineCard";
import { nablaAgentLook } from "../agentNames";
import { useNablaAgentsSnapshot } from "../nablaAgents";
import { openInNabla } from "../nablaOpen";
import { useChatRouter } from "../native/chatRouter";
import { createNablaAgentOpener } from "../openAgent";
import { NablaErrorState } from "../ui";
import { flowColumns, outcomeText } from "./buildCard.logic";
import type { BuildDisplay } from "./BuildInlineCard";
import { plannedWorkflow, saveTeam } from "./capabilityActions";
import type { NablaBuilder, SavedBuild } from "./builderHost";
import { BuilderAgentIcon, BuildFrame, Note } from "./parts";
import { FlowPicture, LeadPicture } from "./TeamPicture";
import { type BuildCardState, reasonOf } from "./useBuildCard";
import { useHostSource } from "./useHostSource";
import { useModelName } from "./useModelName";

interface CardProps<Input> {
  readonly input: Input;
  readonly card: BuildCardState;
  readonly environmentId: EnvironmentId;
}

/** An agent as the pictures show it: its Agent Hub face, its name and the model it runs. */
export function useAgentLooks(environmentId: EnvironmentId) {
  const { agents, installed } = useNablaAgentsSnapshot(environmentId);
  const modelName = useModelName(environmentId);
  const away = usePrimaryEnvironmentId() !== environmentId;
  return (id: string) => {
    const agent = agents.find((candidate) => candidate.agentId === id);
    const base = installed.find((candidate) => candidate.agentId === id);
    const name = agent?.name ?? base?.name ?? id;
    const driver = agent?.baseDriver ?? base?.driver ?? null;
    return {
      name,
      driver,
      model: agent && (agent.modelLabel ?? modelName(agent.baseDriver, agent.model)),
      face: (size: number) => (
        <BuilderAgentIcon
          agentId={id}
          name={name}
          driver={driver}
          harness={agent?.harness}
          {...nablaAgentLook(agent)}
          away={away}
          size={size}
        />
      ),
    };
  };
}

export function Team(props: {
  readonly environmentId: EnvironmentId;
  readonly lead: string;
  readonly members: ReadonlyArray<{ readonly agent: string; readonly role?: string | undefined }>;
}) {
  const copy = useInlineCardCopy();
  const lookOf = useAgentLooks(props.environmentId);
  const memberOf = (id: string, role: string | undefined) => {
    const { name, model, face } = lookOf(id);
    return { id, name, sub: role ?? model, face };
  };
  const roles = new Map(props.members.map(({ agent, role }) => [agent, role]));
  roles.delete(props.lead);
  return (
    <LeadPicture
      label={copy.members}
      lead={memberOf(props.lead, copy.lead)}
      members={[...roles].map(([id, role]) => memberOf(id, role && cardText(role, "")))}
    />
  );
}

function Workflow(props: {
  readonly environmentId: EnvironmentId;
  readonly steps: SavedBuild["nodes"];
}) {
  const copy = useInlineCardCopy();
  const lookOf = useAgentLooks(props.environmentId);
  return (
    <FlowPicture
      label={copy.steps}
      steps={props.steps.map((step) => {
        const { name, face } = lookOf(step.agent);
        return {
          ...step,
          name: cardText(step.name, step.id),
          sub: step.when ? `If ${step.when}` : name,
          face,
        };
      })}
    />
  );
}

function DecisionFields({
  builder,
  decision,
  label,
}: {
  readonly builder: NablaBuilder | null;
  readonly decision: NonNullable<SavedBuild["nodes"][number]["decision"]>;
  readonly label: string;
}) {
  const { tool, version, input } = decision;
  const saved = useHostSource(builder?.decisionTool?.({ tool, version }));
  const fallback = cardText(tool, "Decision");
  const destination =
    saved?.data?.destination ?? (saved?.phase === "loading" ? "…" : "Unavailable");
  return (
    <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs wrap-anywhere">
      <dt className="text-muted-foreground">{label}</dt>
      <dd>{cardText(saved?.data?.name ?? fallback, fallback)}</dd>
      <dt className="text-muted-foreground">Sends</dt>
      <dd>{`${input === "handoff" ? "Handoff" : "Query"} → ${destination}`}</dd>
    </dl>
  );
}

const workflowTexts = (
  copy: InlineCardCopy,
  workflow: ReturnType<typeof plannedWorkflow>,
  agentName: (id: string) => string,
) => {
  const names = new Map(workflow.steps.map((step) => [step.id, cardText(step.name, step.id)]));
  return [
    { title: workflow.id, text: workflow.description },
    ...flowColumns(workflow.steps).flatMap((column, index) =>
      column.map((step) => ({
        title: `${index + 1}. ${names.get(step.id)} · ${agentName(step.agent)}`,
        text: [
          ...(column.length > 1 ? [copy.parallel] : []),
          ...(step.after.length
            ? [copy.after(step.after.map((id) => names.get(id) ?? id).join(", "))]
            : []),
          ...(step.decision
            ? [
                `Decision ${step.decision.tool}`,
                `Input ${step.decision.input}`,
                ...(step.decision.equals ? [`Equals ${step.decision.equals}`] : []),
              ]
            : []),
          ...(step.when ? [`If ${step.when}`] : []),
          ...(step.approval ? [copy.asks(step.approval)] : []),
          ...(step.sendBack
            ? [
                copy.sendsBack(
                  names.get(step.sendBack.to) ?? step.sendBack.to,
                  step.sendBack.rounds ?? 2,
                ),
              ]
            : []),
          step.task,
        ],
      })),
    ),
  ];
};

/** The plan's card from Nabla's cards for the call, or the same shape from the plan itself. */
function displayIn(
  shared: ReadonlyArray<NablaCapabilityActionCard>,
  plan: BuildDisplay,
): BuildDisplay {
  return shared.find(({ id, kind }) => id === plan.id && kind === plan.kind) ?? plan;
}

const workflowDisplay = (workflow: NablaBuildWorkflowInput): BuildDisplay => ({
  id: workflow.id,
  kind: "workflow_create",
  mode: "create",
  title: workflow.name,
  icon: "workflow",
  action: "save_structure",
});

const Decision = Schema.Literals(["succeeded", "declined", "failed"]);
const StructureDecisions = Schema.Struct({
  team: Schema.optional(Decision),
  workflow: Schema.optional(Decision),
  working: Schema.optional(Schema.Literals(["team", "workflow", "reply"])),
  verify: Schema.optional(Schema.Literals(["team", "workflow"])),
  expires: Schema.optional(Schema.Number),
  sent: Schema.optional(Schema.Union([Schema.Boolean, Schema.String])),
});
type Decisions = typeof StructureDecisions.Type;
const NO_DECISIONS: Decisions = {};

const readDecisions = (key: string) => readLocalStorageValue(key, NO_DECISIONS, StructureDecisions);
const writeDecisions = (key: string, next: Decisions) =>
  writeLocalStorageValue(key, next, NO_DECISIONS, StructureDecisions);

const settled = (status: Decisions["team"]) => status === "succeeded" || status === "declined";

// Web Locks가 없는 창에서는 살아 있는 요청만 진행 표시를 연장한다.
const LEASE_MS = 15_000;
function workingOn(current: Decisions, working: NonNullable<Decisions["working"]>) {
  return { ...current, working, ...(!navigator.locks ? { expires: Date.now() + LEASE_MS } : {}) };
}

async function withStructureLock(key: string, run: () => Promise<void>) {
  if (navigator.locks) return navigator.locks.request(key, run);
  const timer = window.setInterval(() => {
    const current = readDecisions(key);
    if (current.working) writeDecisions(key, workingOn(current, current.working));
  }, LEASE_MS / 3);
  try {
    await run();
  } finally {
    window.clearInterval(timer);
  }
}

type StructureInput = NablaBuildTeamInput | NablaBuildWorkflowInput;
type StructurePart = {
  readonly key: "team" | "workflow";
  readonly display: BuildDisplay;
  /** What it is for, in a line or two. */
  readonly about: string;
  readonly picture: ReactNode;
  readonly details: ReadonlyArray<InlineCardText>;
  readonly save: (builder: NablaBuilder) => Promise<void>;
};

async function recoverDecision(
  key: string,
  input: StructureInput,
  builder: NablaBuilder | null,
  retry = false,
) {
  const { working, expires, verify, ...current } = readDecisions(key);
  const part = retry ? verify : working;
  if (!part) return;
  if (!navigator.locks && expires && expires > Date.now()) return;
  const workflow = "steps" in input ? input : input.workflow;
  const plan =
    part === "team" && !("steps" in input)
      ? input
      : part === "workflow" && workflow
        ? plannedWorkflow(workflow)
        : undefined;
  if (part === "reply" || settled(current[part]) || !plan) {
    writeDecisions(key, current);
    return;
  }
  if (!builder) return;
  if (!builder.matchesStructure) {
    writeDecisions(key, current);
    return;
  }
  // 서버가 쓰기를 마치고 응답을 보내기 전에 창이 닫혔을 수 있다. 조회 실패는 미생성과 다르다.
  try {
    const saved = await builder.matchesStructure(plan);
    writeDecisions(key, saved ? { ...current, [part]: "succeeded" } : current);
  } catch {
    writeDecisions(key, { ...current, verify: part });
  }
}

// 쉼표나 구분 문자가 들어간 이름도 복원할 수 있도록 저장과 과거 답장 대조에 같은 표를 쓴다.
function structureOutcomes(
  parts: ReadonlyArray<StructurePart>,
  nameOf: (part: StructurePart) => string,
): ReadonlyArray<Decisions & { text: string }> {
  const [first, second] = parts;
  if (!first) return [];
  if (!second)
    return [
      { [first.key]: "succeeded", text: outcomeText([nameOf(first)]) },
      { [first.key]: "declined", text: CANCELLED_REPLY },
    ];
  const team = nameOf(first);
  const workflow = nameOf(second);
  return [
    { team: "succeeded", workflow: "succeeded", text: outcomeText([team, workflow]) },
    { team: "succeeded", workflow: "declined", text: outcomeText([team], [workflow]) },
    { team: "declined", workflow: "succeeded", text: outcomeText([workflow], [team]) },
    { team: "declined", workflow: "declined", text: CANCELLED_REPLY },
  ];
}

/** 팀과 워크플로는 별도로 승인하되 같은 빌더 호출에는 한 번만 답한다. */
export function StructureCard({
  input,
  card,
  environmentId,
  item,
}: CardProps<StructureInput> & { readonly item: OrchestrationV2TurnItem }) {
  const copy = useInlineCardCopy();
  const openAgent = createNablaAgentOpener(useChatRouter(), {
    waitForAgent: true,
    fresh: true,
    from: scopeThreadRef(environmentId, item.threadId),
  });
  const lookOf = useAgentLooks(environmentId);
  const agentName = (id: string) => lookOf(id).name;
  const team = "steps" in input ? undefined : input;
  const flow = "steps" in input ? input : input.workflow;
  const shared = useChatActions(environmentId, item.threadId).actions.cardsFor(item);
  const parts: StructurePart[] = [];
  if (team) {
    parts.push({
      key: "team",
      display: displayIn(shared, {
        id: team.id,
        kind: "team_create",
        mode: "create",
        title: team.name,
        icon: "users",
        action: "save_structure",
      }),
      about: team.goal,
      picture: <Team environmentId={environmentId} lead={team.lead} members={team.members} />,
      details: [
        { title: `${copy.lead} · ${agentName(team.lead)}`, text: team.goal },
        ...team.members.map(({ agent, role, task }) => ({
          title: `${agentName(agent)} · ${role}`,
          text: task ?? "",
        })),
      ],
      save: (builder) => saveTeam(builder, team),
    });
  }
  if (flow) {
    const workflow = plannedWorkflow(flow);
    const decisions = workflow.steps.flatMap(({ id, name, decision }) =>
      decision ? [{ id, name, decision }] : [],
    );
    parts.push({
      key: "workflow",
      display: displayIn(shared, workflowDisplay(workflow)),
      about: workflow.description,
      picture: (
        <>
          <Workflow environmentId={environmentId} steps={workflow.steps} />
          {decisions.map((step) => (
            <DecisionFields
              key={step.id}
              builder={card.builder}
              decision={step.decision}
              label={decisions.length > 1 ? cardText(step.name, step.id) : "Decision"}
            />
          ))}
        </>
      ),
      details: workflowTexts(copy, workflow, agentName),
      save: (builder) => builder.saveWorkflow(workflow),
    });
  }
  const storageKey =
    "nabla:inline-card:structure:v1:" +
    JSON.stringify([environmentId, item.threadId, item.id, team?.id, flow?.id]);
  const [stored, store] = useLocalStorage(storageKey, NO_DECISIONS, StructureDecisions);
  const { builder, cancelledReply, computer } = card;
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- 닫힌 탭의 저장 결과를 잠금 해제 뒤 서버와 대조한다.
  useEffect(() => {
    if (!stored.working) return;
    const recover = () =>
      void withStructureLock(storageKey, () => recoverDecision(storageKey, input, builder));
    if (navigator.locks) return recover();
    const timer = window.setTimeout(recover, Math.max(0, (stored.expires ?? 0) - Date.now()) + 1);
    return () => window.clearTimeout(timer);
  }, [storageKey, stored.working, stored.expires, input, builder]);
  const [first, second] = parts;
  const sameName =
    !!first &&
    !!second &&
    cardText(first.display.title, copy.hidden) === cardText(second.display.title, copy.hidden);
  const nameOf = ({ key, display }: StructurePart) => {
    const name = cardText(display.title, display.id);
    if (!sameName) return name;
    return `${name} (${team?.id === flow?.id ? key : display.id})`;
  };
  const outcomes = structureOutcomes(parts, nameOf);
  const answerFor = ({ team, workflow }: Decisions) =>
    outcomes.find((result) => result.team === team && result.workflow === workflow)?.text ?? null;
  // 저장소를 쓸 수 없는 창에서도 이 호출에서 이미 마친 결정은 되돌리지 않는다.
  const local = (key: StructurePart["key"]) =>
    stored[key] ??
    (card.saved.has(key) ? "succeeded" : card.picked?.has(key) ? "declined" : undefined);
  const decisions: Decisions = { team: local("team"), workflow: local("workflow") };
  const completed = answerFor(decisions);
  const reply = card.reply;
  const answered =
    reply === null || reply === completed
      ? decisions
      : outcomes.find((result) => result.text === reply);
  const busy = card.busy || stored.working !== undefined;
  // 이전 판은 수락 여부만 기록했다. 새 답장은 취소한 대기 메시지의 ID와 일치할 때만 다시 보낸다.
  const delivered = ({ sent }: Decisions) =>
    !!sent && !(cancelledReply && (sent === true || sent === cancelledReply));
  const decide = (part: StructurePart, action: "create" | "cancel" | "reply") => {
    const { key } = part;
    void withStructureLock(storageKey, async () => {
      // 클릭 직후에도 다른 탭이 먼저 끝냈을 수 있다. 잠금을 얻은 뒤 다시 읽는다.
      const current = { ...decisions, ...readDecisions(storageKey) };
      if (delivered(current) || current.working) return;
      if (current.verify === key) {
        await recoverDecision(storageKey, input, builder, true);
        return;
      }
      if (action === "reply" ? answerFor(current) === null : settled(current[key])) return;
      const next: Decisions =
        action === "reply"
          ? current
          : { ...current, [key]: action === "create" ? "succeeded" : "declined" };
      const text = answerFor(next);
      const sent = await card.save(async () => {
        if (action === "create") {
          if (!builder) throw new Error("Open on this chat's computer");
          store(workingOn(current, key));
          try {
            await card.once(key, () => part.save(builder));
          } catch (error) {
            store({ ...current, [key]: "failed" });
            throw error;
          }
        } else if (action === "cancel") {
          card.pick(new Set([...(card.picked ?? []), key]));
        }
        store(text === null ? next : workingOn(next, "reply"));
        return text;
      }, key);
      if (sent) store({ ...next, sent });
      else if (readDecisions(storageKey).working === "reply") store(next);
    });
  };
  return (
    <div
      data-nabla-build={team ? "nabla_build_team" : "nabla_build_workflow"}
      className="flex min-w-0 flex-col gap-2"
    >
      {parts.map((part) => {
        const { key, display } = part;
        const active = card.activePart === key;
        const problem = active ? card.problem : null;
        const checking = stored.verify === key;
        const status = checking ? "failed" : answered?.[key];
        const shown: Shown =
          reply !== null && !answered
            ? replyShown(reply, nameOf(part))
            : (stored.working === key || (active && card.busy)) && !settled(status)
              ? { status: "running" }
              : { status: status ?? (problem ? "failed" : "pending") };
        const canChoose = card.open && !busy && !settled(status);
        const sendReply =
          part === parts.at(-1) && completed !== null && card.open && !busy && !delivered(stored)
            ? () => decide(part, "reply")
            : undefined;
        return (
          <NablaInlineCard
            key={key}
            item={display.id}
            card={{ ...display, ...shown }}
            look={{
              distinguish: sameName ? key : undefined,
              about: part.about,
              details: problem?.detail
                ? [{ title: problem.title, text: problem.detail }, ...part.details]
                : part.details,
              note: !card.builder && canChoose ? copy.notHere : undefined,
              computer: computer?.name,
              // Whether that computer heard of it is for the person to know, not for the plan.
              reason:
                computer === null || problem === null
                  ? undefined
                  : problem.unreached
                    ? problem.detail
                    : problem.detail === ""
                      ? problem.title
                      : undefined,
            }}
            onAction={canChoose && card.builder ? () => decide(part, "create") : undefined}
            onDismiss={canChoose && !checking ? () => decide(part, "cancel") : undefined}
            onReopen={busy ? undefined : card.reopen}
            onTry={
              key === "team" && card.builder
                ? () => openAgent(savedTeamAgentId(display.id))
                : undefined
            }
            onSendReply={sendReply}
          >
            <div className="px-4 pt-1 pb-3">{part.picture}</div>
          </NablaInlineCard>
        );
      })}
    </div>
  );
}

/** What was built, as Nabla has it now: who is in the team, on which models, and its workflow. */
export function SummaryCard({ input, card, environmentId }: CardProps<NablaBuildSummaryInput>) {
  const copy = useInlineCardCopy();
  const { builder, computer } = card;
  const source = builder?.saved(input);
  const saved = useHostSource(source);
  if (saved === null) return <Note title={copy.notHere} />;
  if (saved.phase === "failed") {
    return (
      <NablaErrorState
        title={reasonOf(saved.error) || "Couldn't load the team"}
        onRetry={source?.retry}
      />
    );
  }
  if (saved.data === null) return <Skeleton shape="card" className="h-40" aria-label="Loading" />;
  const { team, workflow } = saved.data;
  if (team === undefined) return <Note title="Team deleted" />;
  return (
    <BuildFrame tool="nabla_build_summary" place={computer && copy.on(computer.name)}>
      <div className="flex min-w-0 items-center gap-2">
        <p className="min-w-0 flex-1 truncate text-base font-medium text-foreground">{team.name}</p>
        {/* Nabla opens only this computer's teams. */}
        {computer === null ? (
          <Button
            size="sm"
            variant="outline"
            className="-mr-3"
            onClick={() =>
              openInNabla(
                workflow === undefined
                  ? { place: "teams", teamId: team.id }
                  : { place: "studio", teamId: workflow.id },
              )
            }
          >
            <span className="text-sm">Open</span>
          </Button>
        ) : null}
      </div>
      {team.lead === null ? (
        <Workflow environmentId={environmentId} steps={team.nodes} />
      ) : (
        <Team environmentId={environmentId} lead={team.lead} members={team.nodes} />
      )}
      {workflow === undefined ? null : (
        <>
          <Separator />
          <p className="truncate text-sm font-medium text-foreground">{workflow.name}</p>
          <Workflow environmentId={environmentId} steps={workflow.nodes} />
        </>
      )}
    </BuildFrame>
  );
}

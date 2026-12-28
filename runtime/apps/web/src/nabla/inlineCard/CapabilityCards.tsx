import {
  type EnvironmentId,
  NABLA_HARNESS_DRIVER,
  type NablaBuildCapabilityInput,
  type NablaCapabilityActionCard,
  type NablaCapabilityItem,
  nablaCapabilityOf,
  type OrchestrationV2TurnItem,
  ProviderDriverKind,
} from "@nabla-engine/contracts";
import { proposalCards } from "@nabla-engine/shared/nablaCapabilityCards";
import * as Schema from "effect/Schema";
import { type ReactNode, use } from "react";

import { TimelineRowCtx } from "../../components/chat/timelineRowContext";
import { useLocalStorage } from "../../hooks/useLocalStorage";
import { appStanding, type ChatModel, resolveAgentPlacement } from "../builder/buildCard.logic";
import type { NablaBuilder } from "../builder/builderHost";
import { useCapabilityThreadOpen } from "../builder/capabilityScope";
import { useChatNabla } from "../builder/chatNabla";
import { AgentParts, blockedLook, BuilderAgentIcon, controlLook, partLook } from "../builder/parts";
import { nablaAgentLook } from "../agentNames";
import type { NablaApp, NablaAppTarget } from "../connectApps/appConnections";
import { useNablaAgentsSnapshot } from "../nablaAgents";
import type { NablaComputer } from "../nablaComputers";
import { reasonOf } from "../builder/useBuildCard";
import { useHostSource } from "../builder/useHostSource";
import { useModelName } from "../builder/useModelName";
import { useNewFaces } from "../builder/useNewFaces";
import {
  type CardHandle,
  type ChatActions,
  storedCardKey,
  useChatActions,
  useHandleCard,
  useStoredCard,
} from "./chatActions";
import {
  agentDecision,
  appStatusOf,
  cardText,
  closedCard,
  itemDecision,
  type Shown,
  shownCard,
  targetOf,
} from "./inlineCard.logic";
import { type PartAsks, usePartAsks } from "./askChat";
import type { InlineCardHandlers } from "./cardAnswers";
import type { InlineCardText } from "./CardName";
import { CardPlace } from "./CardPlace";
import { effortName, type InlineCardCopy, useInlineCardCopy } from "./inlineCardCopy";
import { NablaCardItem } from "./NablaCardItem";
import { type InlineCardLook, NablaInlineCard } from "./NablaInlineCard";

type AssistantMessage = Extract<OrchestrationV2TurnItem, { type: "assistant_message" }>;
type NewAgentPlan = NonNullable<NablaBuildCapabilityInput["agent"]>;

interface Proposal {
  readonly suggestion: NablaBuildCapabilityInput;
  readonly chat: ChatActions;
  readonly builder: NablaBuilder | null;
  /** The person's other computer that the chat runs on and `builder` saves to. Null for this one. */
  readonly computer: NablaComputer | null;
  readonly environmentId: EnvironmentId;
  readonly message: { readonly threadId: string; readonly messageId: string };
  /** What a part that isn't ready asks the chat for. */
  readonly asks: PartAsks;
  /** What a new agent runs on unless the proposal names a model. */
  readonly chatModel: ChatModel;
  /** The person may answer this chat's cards, but not on this computer. */
  readonly elsewhere: boolean;
  /** The person may answer this chat's cards here, and Nabla can run what they choose. */
  readonly canAct: boolean;
}

const LeftOut = Schema.Array(Schema.String);
const NOTHING_LEFT_OUT: ReadonlyArray<string> = [];

/**
 * A finished `nabla-capability` answer as the cards `cardsFor` gives it. Presses run through one
 * approval handle per card, which outlives the row; without cards the message reads as it was sent.
 */
export default function CapabilityCards(props: {
  readonly item: AssistantMessage;
  readonly fallback: ReactNode;
}) {
  const { item } = props;
  const ctx = use(TimelineRowCtx);
  const environmentId = ctx.activeThreadEnvironmentId;
  const chat = useChatActions(environmentId, item.threadId);
  const { computer } = useChatNabla(environmentId);
  const open = useCapabilityThreadOpen(environmentId, item.threadId);
  const cards = chat.actions.cardsFor(item);
  const suggestion =
    cards.length === 0
      ? undefined
      : nablaCapabilityOf({ role: "assistant", text: item.text, completed: true });
  const { builder } = chat;
  const asks = usePartAsks({
    builder,
    environmentId,
    threadId: item.threadId,
    cardId: item.messageId,
    skills: suggestion?.items.filter(({ kind }) => kind === "skill") ?? [],
    computer,
  });
  const [first] = cards;
  if (suggestion === undefined || first === undefined) return props.fallback;
  const question = cardText(suggestion.question, "");
  const proposal: Proposal = {
    suggestion,
    chat,
    builder,
    computer,
    environmentId,
    message: { threadId: item.threadId, messageId: item.messageId },
    asks,
    chatModel: {
      driver: item.nativeItemRef?.driver,
      model: ctx.runs.find((run) => run.id === item.runId)?.modelSelection.model,
    },
    elsewhere: ctx.canOperateThread && builder === null,
    canAct: ctx.canOperateThread && builder !== null && open,
  };
  return (
    <div data-nabla-capability={suggestion.id} className="flex min-w-0 flex-col gap-2">
      {question ? <p className="text-sm text-foreground">{question}</p> : null}
      {suggestion.agent ? (
        <NewAgent proposal={proposal} agent={suggestion.agent} display={first} />
      ) : (
        <Additions proposal={proposal} cards={cards} />
      )}
    </div>
  );
}

const agentTexts = (copy: InlineCardCopy, agent: NewAgentPlan): ReadonlyArray<InlineCardText> => [
  { title: agent.id, text: agent.description },
  {
    title: copy.permissions,
    text: [copy.access[agent.access ?? "read"], ...(agent.delegatable ? [copy.delegatable] : [])],
  },
  { title: copy.instructions, text: agent.instructions },
];

function itemTexts(
  copy: InlineCardCopy,
  item: NablaCapabilityItem | undefined,
  target: string | undefined,
): ReadonlyArray<InlineCardText> {
  if (!item) return [];
  const change =
    item.mode === "create"
      ? copy.createAndAdd
      : item.kind === "app" || item.provider === "app"
        ? copy.connect
        : copy.attach;
  const { skill } = item;
  return [
    { title: `${change} · ${item.id}`, text: item.description },
    ...(target ? [{ title: copy.target, text: target }] : []),
    ...(item.template ? [{ title: copy.template, text: item.template }] : []),
    ...(skill
      ? [
          {
            title: copy.instructions,
            text: [skill.whenToUse, skill.tools, skill.task, skill.procedure, skill.checks],
          },
        ]
      : []),
  ];
}

// 새 에이전트 카드의 항목은 따로 승인하지 않는다. 표시용 카드만 공유 투영에서 받는다.
function planCards(
  { agent: _agent, ...plan }: NablaBuildCapabilityInput,
  exposed: ReadonlySet<string>,
  agentId: string,
): ReadonlyArray<NablaCapabilityActionCard> {
  try {
    return proposalCards(plan, exposed, agentId);
  } catch {
    return [];
  }
}

/** Where a new agent would run, as the card shows it before the person approves it. */
function usePlacement(
  proposal: Proposal,
  agent: NewAgentPlan,
): { readonly base: string | undefined; readonly look: InlineCardLook } {
  const { builder, computer, suggestion } = proposal;
  const copy = useInlineCardCopy();
  const modelName = useModelName(proposal.environmentId);
  const bases = useHostSource(builder?.bases);
  if (builder === null || bases === null) {
    return { base: undefined, look: proposal.elsewhere ? { note: copy.notHere } : {} };
  }
  if (bases.data === null) {
    return {
      base: undefined,
      look:
        bases.phase === "failed"
          ? {
              note: reasonOf(bases.error) || copy.loadFailed,
              fix: { label: copy.retry, onClick: builder.bases.retry },
            }
          : { disabled: true },
    };
  }
  const placed = resolveAgentPlacement(
    bases.data.filter(({ kind }) => kind !== "api"),
    { model: suggestion.model, delegatable: agent.delegatable },
    proposal.chatModel,
  );
  if (!placed.ok) {
    return { base: undefined, look: blockedLook(copy, builder, placed.blocked, computer) };
  }
  const { base, driver, provider, model } = placed.placement;
  // 모델을 정하지 않은 제안은 기반 에이전트의 기본 모델로 저장된다.
  const runsOn =
    !suggestion.model && driver === NABLA_HARNESS_DRIVER
      ? (bases.data.find(({ id }) => id === base)?.name ?? "")
      : modelName(driver, suggestion.model ? model : null);
  return {
    base,
    look: {
      driver: driver === null ? null : ProviderDriverKind.make(driver),
      harness: provider ?? null,
      controls: [
        cardText(runsOn, copy.hidden),
        ...(suggestion.effort ? [effortName(copy, suggestion.effort)] : []),
        copy.access[agent.access ?? "read"],
      ].map((word) => (
        <span key={word} className={controlLook("head")}>
          <span className="truncate">{word}</span>
        </span>
      )),
    },
  };
}

/** A proposal that creates an agent: one decision for the agent and every part the person keeps. */
function NewAgent({
  proposal,
  agent,
  display,
}: {
  readonly proposal: Proposal;
  readonly agent: NewAgentPlan;
  readonly display: NablaCapabilityActionCard;
}) {
  const { suggestion, chat, builder, computer, message, canAct } = proposal;
  const copy = useInlineCardCopy();
  const placement = usePlacement(proposal, agent);
  const catalog = useHostSource(builder?.apps.catalog);
  const key = storedCardKey(message, proposal.environmentId, display.id);
  const planned = { ...display, action: "capability" as const };
  const [stored, store] = useStoredCard(key, planned, computer !== null);
  const [left, setLeft] = useLocalStorage(`${key}:left`, NOTHING_LEFT_OUT, LeftOut);
  const parts = planCards(suggestion, chat.exposed(), agent.id);
  const kept = parts
    .filter(({ id, action }) => action !== "unsupported" && !left.includes(id))
    .map(({ id }) => id);
  const decision = canAct ? agentDecision(suggestion, message, kept, placement.base) : null;
  const handle = chat.handle(
    key,
    JSON.stringify([kept, placement.base ?? null]),
    decision && ((actions) => actions.proposal(decision)),
  );
  const live = useHandleCard(handle);
  // 빠진 항목은 사람이 뺀 것이라 에이전트 자체는 승인할 수 있다. 실행 여부는 핸들이 정한다.
  const card = shownCard(planned, live, stored);
  const settled = stored !== null && card === stored;
  const choosing = canAct && !settled && card.status === "pending";
  const agentId = card.result?.agentId ?? agent.id;
  // Nabla이 저장하면서 고를 얼굴을 저장 전에도 같은 얼굴로 보인다.
  const face = useNewFaces(builder, [agent])?.[0];
  return (
    <NablaInlineCard
      card={{
        ...card,
        icon: face?.profileIcon ?? card.icon,
        ...(face?.profileColor ? { color: face.profileColor } : {}),
        ...(face?.profileHead ? { head: face.profileHead } : {}),
      }}
      look={{
        ...placement.look,
        about: agent.description,
        computer: computer?.name,
        reason: computer === null ? undefined : card.error_message,
        disabled: placement.look.disabled === true || (canAct && handle === null),
        details: agentTexts(copy, agent),
      }}
      {...answers(card, handle, canAct && !settled, store)}
    >
      {parts.length === 0 ? null : (
        <AgentParts>
          {parts.map((part) => (
            <AgentPart
              key={part.id}
              builder={builder}
              part={part}
              agent={card}
              cancelling={handle?.declining === true}
              item={suggestion.items.find(({ id }) => id === part.id)}
              catalog={catalog}
              target={{ appId: part.id, agentId }}
              asks={proposal.asks}
              away={computer !== null}
              leftOut={left.includes(part.id)}
              {...(choosing
                ? {
                    toggle: () =>
                      setLeft(
                        left.includes(part.id)
                          ? left.filter((id) => id !== part.id)
                          : [...left, part.id],
                      ),
                  }
                : {})}
              {...(canAct && builder !== null && computer === null
                ? { connect: (target: NablaAppTarget) => void builder.apps.connect([target]) }
                : {})}
            />
          ))}
        </AgentParts>
      )}
    </NablaInlineCard>
  );
}

/**
 * One part of a new agent. It goes with the agent's decision; once the agent exists, an app part
 * shows where Connect Apps has it and connects from here. One that isn't ready asks the chat.
 */
function AgentPart(props: {
  readonly builder: NablaBuilder | null;
  readonly part: NablaCapabilityActionCard;
  /** The agent's card as it shows. */
  readonly agent: NablaCapabilityActionCard;
  readonly cancelling: boolean;
  readonly item: NablaCapabilityItem | undefined;
  readonly catalog: ReadonlyArray<NablaApp> | null;
  readonly target: NablaAppTarget;
  readonly asks: PartAsks;
  /** The agent is on the person's other computer, where its apps have to be connected. */
  readonly away: boolean;
  readonly leftOut: boolean;
  /** Leaves the part out of the agent, or puts it back, while the person chooses. */
  readonly toggle?: () => void;
  readonly connect?: (target: NablaAppTarget) => void;
}) {
  const { part, agent, asks, catalog, target, toggle, connect } = props;
  const copy = useInlineCardCopy();
  const app = part.action === "connect_app";
  const standing = app ? appStanding(catalog, target) : null;
  const reconnect = connect && (() => connect(target));
  const install = asks.install(part, agent.title);
  const row = ((): { shown: Shown; handlers?: InlineCardHandlers } => {
    if (part.action === "unsupported") return { shown: { status: "pending" } };
    if (props.leftOut) return { shown: { status: "declined" }, handlers: { onAddBack: toggle } };
    switch (agent.status) {
      case "pending":
      case "failed":
        return {
          shown: { status: "pending" },
          handlers: { onLeaveOut: toggle, ask: install },
        };
      case "running":
      case "declined":
        return { shown: { status: agent.status } };
      case "succeeded": {
        if (!app) return { shown: { status: "succeeded" }, handlers: { ask: install } };
        const shown = appStatusOf(catalog, target.appId, target.agentId);
        if (shown.status === "pending") return { shown, handlers: { onAction: reconnect } };
        if (shown.status === "failed") {
          const problem = shown.error_message ?? "";
          const on = { id: target.agentId, name: agent.title };
          const ask = standing?.canRetry
            ? asks.connect(part, on, problem)
            : asks.replace(part, on, problem, false);
          return {
            shown,
            handlers: ask ? { ask } : standing?.canRetry ? { onAction: reconnect } : {},
          };
        }
        if (shown.status === "declined") return { shown, handlers: { onReconnect: reconnect } };
        return { shown };
      }
    }
  })();
  const { title, look } = lookOf(part, props.item, standing?.app, props.builder);
  return (
    <NablaCardItem
      item={part.id}
      card={{ ...part, title, ...row.shown }}
      cancelling={props.cancelling}
      look={{
        ...look,
        shared: true,
        choosing: toggle !== undefined,
        problem:
          row.shown.status === "failed"
            ? cardText(row.shown.error_message ?? "", "")
            : props.away && !props.leftOut
              ? (standing?.problem ?? undefined)
              : undefined,
        away: props.away,
        details: itemTexts(copy, props.item, target.agentId),
      }}
      {...row.handlers}
    />
  );
}

const lookOf = (
  { id, title }: NablaCapabilityActionCard,
  item: NablaCapabilityItem | undefined,
  app: NablaApp | undefined,
  builder: NablaBuilder | null,
) =>
  partLook(
    { id, title, kind: item?.kind ?? "tool" },
    { app, server: item?.provider === "mcp", builder },
  );

/** What a proposal adds to an agent that exists, each part with a decision of its own. */
function Additions({
  proposal,
  cards,
}: {
  readonly proposal: Proposal;
  readonly cards: ReadonlyArray<NablaCapabilityActionCard>;
}) {
  const copy = useInlineCardCopy();
  const { agents } = useNablaAgentsSnapshot(proposal.environmentId);
  const agent = agents.find(({ agentId }) => agentId === targetOf(proposal.suggestion));
  const { computer } = proposal;
  return (
    <div className="@container flex min-w-0 flex-col rounded-lg border border-border bg-card py-2">
      {agent ? (
        <div className="flex min-w-0 items-center gap-3 px-5 pt-2 pb-1">
          <BuilderAgentIcon
            agentId={agent.agentId}
            name={agent.name}
            driver={agent.baseDriver}
            harness={agent.harness}
            {...nablaAgentLook(agent)}
            away={computer !== null}
            size={32}
          />
          <span className="truncate text-sm font-medium text-foreground">{agent.name}</span>
        </div>
      ) : null}
      <AgentParts>
        {cards.map((card) => (
          <ItemCard key={card.id} proposal={proposal} display={card} />
        ))}
      </AgentParts>
      {computer ? <CardPlace className="px-5 pt-1 pb-2">{copy.on(computer.name)}</CardPlace> : null}
      {proposal.elsewhere ? (
        <p className="px-5 pt-1 pb-2 text-xs text-muted-foreground">{copy.notHere}</p>
      ) : null}
    </div>
  );
}

/** A proposal's part for an agent that exists: its own decision, or Connect for an app. */
function ItemCard({
  proposal,
  display,
}: {
  readonly proposal: Proposal;
  readonly display: NablaCapabilityActionCard;
}) {
  const { suggestion, chat, builder, computer, message, canAct } = proposal;
  const copy = useInlineCardCopy();
  const catalog = useHostSource(builder?.apps.catalog);
  const key = storedCardKey(message, proposal.environmentId, display.id);
  const [stored, store] = useStoredCard(key, display, computer !== null);
  const target = targetOf(suggestion);
  const isApp = display.action === "connect_app";
  const item = suggestion.items.find(({ id }) => id === display.id);
  // 연결 동작을 지원하지 않아도 카탈로그에 있는 앱은 같은 마크를 쓴다.
  const listed =
    item?.kind === "app" || item?.provider === "app"
      ? catalog?.find(({ id }) => id === display.id)
      : undefined;
  const { title, look } = lookOf(display, item, listed, builder);
  // 앱 카드는 연결 목록을 읽은 뒤에 만든다. 목록 없이 만든 카드는 사용할 수 없음으로 굳는다.
  const known = catalog?.some(({ id, unavailable }) => id === display.id && unavailable === null);
  const decision =
    canAct && (!isApp || catalog !== null) ? itemDecision(suggestion, message, display.id) : null;
  const handle = chat.handle(
    key,
    String(known === true),
    decision && ((actions) => actions.proposal(decision)),
  );
  const live = useHandleCard(handle);
  const app = isApp && target !== undefined ? appStatusOf(catalog, display.id, target) : undefined;
  const card = shownCard(display, live, stored, app);
  const settled = stored !== null && card === stored;
  const ask = proposal.asks.install(display, target);
  return (
    <NablaCardItem
      item={display.id}
      card={{ ...card, title }}
      look={{
        ...look,
        disabled: canAct && handle === null,
        problem: computer === null ? undefined : (listed?.unavailable ?? card.error_message),
        away: computer !== null,
        details: itemTexts(copy, item, target),
      }}
      {...answers(card, handle, canAct && !settled, store)}
      ask={ask}
    />
  );
}

/**
 * What the person can press on a proposal's card. A failed card closes here only: Nabla keeps the
 * decision it failed, and a different one for the same card is refused.
 */
function answers(
  card: NablaCapabilityActionCard,
  handle: CardHandle | null,
  canAnswer: boolean,
  store: (card: NablaCapabilityActionCard) => void,
): InlineCardHandlers {
  if (!canAnswer) return {};
  const approve = () => void handle?.approve();
  const close = () => store(closedCard(card));
  switch (card.status) {
    case "pending":
      return {
        onAction: approve,
        onDismiss: handle === null ? close : () => void handle.decline(),
      };
    case "running":
      return { cancelling: handle?.declining === true };
    case "failed":
      return handle?.declining
        ? { cancelling: true, onAction: () => void handle.decline(), onDismiss: close }
        : { onAction: approve, onDismiss: close };
    case "succeeded":
      return { onTry: () => void handle?.tryNow() };
    default:
      return {};
  }
}

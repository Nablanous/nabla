import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import {
  buildItemsFor,
  type EnvironmentId,
  type NablaBuildAgentInput,
  type NablaCapabilityActionCard,
  type OrchestrationV2TurnItem,
  proposalBinding,
  proposalKey,
  ProviderDriverKind,
  RuntimeMode,
} from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";

import { Fragment, useEffect, useRef, useState } from "react";

import { runtimeModeConfig } from "../../components/chat/runtimeModeConfig";
import { Separator } from "../../components/ui/separator";
import {
  readLocalStorageValue,
  useLocalStorage,
  writeLocalStorageValue,
} from "../../hooks/useLocalStorage";
import { useEnvironmentProviders } from "../../state/environments";
import { useManagedPolicy } from "../../state/managedPolicy";
import type { NablaAppTarget } from "../connectApps/appConnections";
import { usePartAsks } from "../inlineCard/askChat";
import { useChatActions } from "../inlineCard/chatActions";
import type { InlineCardText } from "../inlineCard/CardName";
import { replyShown, type Shown } from "../inlineCard/inlineCard.logic";
import { type InlineCardCopy, useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { type InlineCardLook, NablaInlineCard } from "../inlineCard/NablaInlineCard";
import { useNablaAgents } from "../nablaAgents";
import { useChatRouter } from "../native/chatRouter";
import { createNablaAgentOpener } from "../openAgent";
import { listsAgentForChat } from "../openAgent.logic";
import { AgentItems } from "./AgentApps";
import { AgentControls } from "./AgentControls";
import {
  agentReview,
  approvedAgent,
  resolveAgentRuntimeMode,
  supportedRuntimeModesFor,
} from "./agentReview";
import {
  type AgentPlacementBlocked,
  appStanding,
  type ChatModel,
  outcomeText,
  placePicked,
  reasonFor,
} from "./buildCard.logic";
import { type BuildDisplay, BuildInlineCard } from "./BuildInlineCard";
import type { NablaBuilder } from "./builderHost";
import { registerAgent } from "./capabilityActions";
import { blockedLook } from "./parts";
import { type BuildCardState, reasonOf } from "./useBuildCard";
import { useHostSource } from "./useHostSource";
import { useModelName } from "./useModelName";
import { useNewFaces } from "./useNewFaces";

type Planned = ReturnType<typeof agentReview>;

// 승인한 모델·추론 강도·권한과 항목별 선택만 남긴다. 등록 영수증과 계획 원문은 보관하지 않는다.
const SavedItems = Schema.Record(
  Schema.String,
  Schema.Struct({
    model: Schema.optional(Schema.NullOr(Schema.String)),
    effort: Schema.optional(Schema.NullOr(Schema.String)),
    runtimeMode: Schema.optional(RuntimeMode),
    kept: Schema.Array(Schema.String),
    skipped: Schema.Array(Schema.String),
    unsupported: Schema.optional(Schema.Array(Schema.String)),
  }),
);
const NO_ITEMS: typeof SavedItems.Type = {};

const Registration = Schema.Struct({
  agentId: Schema.String,
  base: Schema.String,
  kind: Schema.Literals(["engine", "api"]),
  provider: Schema.optional(Schema.String),
  model: Schema.NullOr(Schema.String),
  effort: Schema.NullOr(Schema.String),
  runtimeMode: Schema.optional(RuntimeMode),
  kept: Schema.Array(Schema.String),
  unsupported: Schema.Array(Schema.String),
});
type Registration = typeof Registration.Type;
const selectionOf = ({ model, effort, runtimeMode, kept, unsupported }: Registration) => ({
  model,
  effort,
  ...(runtimeMode ? { runtimeMode } : {}),
  kept,
  unsupported,
  skipped: [],
});
const readItems = (key: string) => readLocalStorageValue(key, NO_ITEMS, SavedItems);

function onceCallback(fn: () => void) {
  let called = false;
  return () => {
    if (called) return;
    called = true;
    fn();
  };
}

// 등록 응답을 놓쳐도 원문은 저장하지 않는다. 대화에 남은 제안과 승인한 선택을 합쳐 저장본과 대조한다.
async function restoreRegistration(
  itemsKey: string,
  agents: NablaBuildAgentInput["agents"],
  builder: NablaBuilder,
  pending: Registration,
) {
  const { agentId, base, kind, provider, model, effort, runtimeMode, kept } = pending;
  if (Object.hasOwn(readItems(itemsKey), agentId)) return true;
  const input = agents.find(({ id }) => id === agentId);
  if (!input || !builder.matchesAgent) throw new Error("Couldn't check the registration");
  const items = buildItemsFor(input).map((item) => ({
    ...item,
    selected: kept.includes(proposalKey(item)),
  }));
  const agent = approvedAgent(
    input,
    items,
    model,
    effort,
    kind === "api" ? undefined : runtimeMode,
  );
  const found = await builder.matchesAgent(agent, {
    base,
    kind,
    model,
    effort,
    ...(kind === "api" || !runtimeMode ? {} : { runtimeMode }),
    ...(provider ? { provider } : {}),
  });
  if (found)
    writeLocalStorageValue(
      itemsKey,
      (previous) => ({ ...previous, [agentId]: selectionOf(pending) }),
      NO_ITEMS,
      SavedItems,
    );
  return found;
}

// 같은 호출을 연 창들은 등록부터 연결과 답장 수락까지 한 번만 진행한다.
// 로그인 창이 닫혀도 서버에는 needs_sign_in이 남으므로 실제 작업의 수명은 잠금으로 구분한다.
const AgentActivity = Schema.Struct({
  pending: Schema.optional(Registration),
  working: Schema.optional(
    Schema.Union([
      Schema.Literals(["saving", "reply"]),
      Schema.Struct({ agentId: Schema.String, appId: Schema.String }),
    ]),
  ),
  expires: Schema.optional(Schema.Number),
  sent: Schema.optional(Schema.String),
});
const IDLE: typeof AgentActivity.Type = {};
const LEASE_MS = 15_000;
const readActivity = (key: string) => readLocalStorageValue(key, IDLE, AgentActivity);

function useAgentActivity(
  itemsKey: string,
  source: BuildCardState,
  agents: NablaBuildAgentInput["agents"],
  loadFailed: string,
) {
  const key = itemsKey + ":activity";
  const [savedItems, storeItems] = useLocalStorage(itemsKey, NO_ITEMS, SavedItems);
  const [activity, store] = useLocalStorage(key, IDLE, AgentActivity);
  const queued = useRef(false);
  const [waiting, setWaiting] = useState(false);
  // 확인하지 못한 까닭 - 다른 컴퓨터가 꺼졌다는 말처럼 Nabla 가 한 줄로 말한 것만 있다.
  const [unchecked, setUnchecked] = useState("");
  const working = !!activity.working;
  const { builder, cancelledReply } = source;
  const peer = working && !source.busy && source.reply === null;
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- 다른 탭이 끝내거나 닫힌 후 해당 탭의 연결 결과를 다시 읽는다.
  useEffect(() => {
    if (!peer || !builder) return;
    const recover = async () => {
      const current = readActivity(key);
      if (!navigator.locks && current.expires && current.expires > Date.now()) return;
      if (current.working && current.pending) {
        try {
          await restoreRegistration(itemsKey, agents, builder, current.pending);
        } catch (error) {
          // 조회 실패는 미등록이 아니다. 선택을 유지하고 저장 대신 조회만 다시 시도한다.
          setUnchecked(reasonOf(error));
          writeLocalStorageValue(key, { pending: current.pending }, IDLE, AgentActivity);
          return;
        }
      }
      await builder.apps.refresh?.().catch(() => {});
      if (current.working && readActivity(key).working)
        writeLocalStorageValue(key, IDLE, IDLE, AgentActivity);
    };
    if (navigator.locks) {
      void navigator.locks.request(key, recover);
      return;
    }
    const timer = window.setTimeout(
      () => void recover(),
      Math.max(0, (activity.expires ?? 0) - Date.now()) + 1,
    );
    return () => window.clearTimeout(timer);
  }, [peer, key, itemsKey, agents, builder, activity.expires]);

  const mark = (part: NonNullable<typeof activity.working>, pending?: Registration) =>
    store({
      working: part,
      pending,
      ...(!navigator.locks ? { expires: Date.now() + LEASE_MS } : {}),
    });
  const delivered = (sent: string | undefined) => sent !== undefined && sent !== cancelledReply;
  const handleFailure = async (error: unknown) => {
    const { pending } = readActivity(key);
    if (!pending) throw error;
    // 호스트가 명시적으로 거절한 경우에만 원인 문자열을 준다. 응답 유실은 잠금 안에서 먼저 확인한다.
    const reason = reasonOf(error) || undefined;
    if (reason === undefined && builder?.matchesAgent) {
      try {
        if (await restoreRegistration(itemsKey, agents, builder, pending)) return null;
      } catch (unread) {
        setUnchecked(reasonOf(unread));
        store({ pending });
        return null;
      }
    }
    source.review(pending.agentId, {
      failure: {
        key: "agent",
        message: error instanceof Error ? error.message : "Couldn't save",
        reason,
      },
    });
    throw error;
  };
  const save: BuildCardState["save"] = async (work) => {
    const run = async () => {
      const current = readActivity(key);
      if (current.working || current.pending || delivered(current.sent)) return;
      // 대기 중 다른 탭이 등록을 끝냈다면 이전 화면의 생성·취소를 실행하지 않는다.
      if (Object.keys(readItems(itemsKey)).length !== Object.keys(savedItems).length) return;
      mark("saving");
      const timer = !navigator.locks
        ? window.setInterval(() => {
            const { working, pending } = readActivity(key);
            if (working) mark(working, pending);
          }, LEASE_MS / 3)
        : undefined;
      return source
        .save(async () => {
          const text = await work().catch(handleFailure);
          if (text !== null) mark("reply");
          return text;
        })
        .then((sent) => {
          if (sent) store({ sent });
          return sent;
        })
        .finally(() => {
          window.clearInterval(timer);
          if (readActivity(key).working) store(IDLE);
        });
    };
    if (!navigator.locks) return run();
    // 잠금을 기다리는 동안 같은 동작을 두 번 예약하지 않는다. 렌더 전의 연속 클릭도 막는다.
    if (queued.current) return;
    queued.current = true;
    setWaiting(true);
    return navigator.locks.request(key, run).finally(() => {
      queued.current = false;
      setWaiting(false);
    });
  };
  const answer = (text: string) => void save(async () => text);
  const unsent = source.problem?.unsent;
  const verify = !working && activity.pending;
  const card: BuildCardState = {
    ...source,
    open: source.open && !working && !delivered(activity.sent),
    reopen: working || delivered(activity.sent) ? undefined : source.reopen,
    busy: source.busy || peer || waiting,
    problem: verify ? { title: loadFailed, detail: unchecked } : source.problem,
    save,
    answer,
    resend: verify
      ? () => store({ working: "saving", pending: verify })
      : unsent === undefined
        ? undefined
        : () => answer(unsent),
  };
  return {
    card,
    mark,
    pending: activity.pending,
    savedItems,
    storeItems,
    active: typeof activity.working === "object" ? activity.working : undefined,
  };
}

function textsOf(
  copy: InlineCardCopy,
  { agent, place, runtimeMode }: Planned,
  grouped: boolean,
): ReadonlyArray<InlineCardText> {
  const api = place?.kind === "api";
  const section = (label: string) => (grouped ? `${label} · ${agent.id}` : label);
  return [
    { title: `${agent.name} (${agent.id})`, text: agent.description },
    {
      title: section(copy.permissions),
      text: [
        api ? copy.apiAgent : runtimeModeConfig[runtimeMode].label,
        ...(place?.modelStatus === "unverified" ? [copy.unverified] : []),
        ...(agent.delegatable === true && !api ? [copy.delegatable] : []),
        ...(agent.tools?.length ? [`${copy.servers}: ${agent.tools.join(", ")}`] : []),
        ...(agent.skills?.length ? [`${copy.skills}: ${agent.skills.join(", ")}`] : []),
        ...(agent.apps ?? []).map((app) => `${app.name} (${app.id})`),
      ],
    },
    ...(agent.check
      ? [{ title: section(copy.checks), text: [agent.check.title, agent.check.how] }]
      : []),
    {
      title: section(copy.notIncluded),
      text: [copy.notIncludedNote, ...(agent.leftOut?.length ? [agent.leftOut.join(", ")] : [])],
    },
    { title: section(copy.instructions), text: agent.instructions },
    ...(agent.items ?? []).flatMap((item) =>
      item.selected && item.template
        ? [{ title: `${item.title} (studio_${item.id})`, text: item.template }]
        : [],
    ),
    ...(agent.newSkills ?? []).map(({ title, ...skill }) => ({
      title,
      text: [
        skill.description,
        skill.whenToUse,
        skill.tools,
        skill.task,
        skill.procedure,
        skill.checks,
      ],
    })),
    ...(agent.newTools ?? []).map((tool) => ({
      title: tool.name,
      text: [
        tool.description,
        {
          template: copy.template,
          json_pointer: "JSON Pointer",
          mcp: "MCP",
          model: copy.localModel,
        }[tool.operation],
        ...(tool.model ? [tool.model] : []),
        tool.expression ?? (tool.model ? "" : `${tool.serverId} / ${tool.toolName}`),
      ],
    })),
  ];
}

/**
 * New agents on one card, read from the call as Nabla shows it: each with its face, what it comes
 * with and what it runs on, and one save for them all. Before saving, a person picks the model, the
 * effort and the permissions, and leaves parts out.
 */
export function AgentCard(props: {
  readonly input: NablaBuildAgentInput;
  readonly card: BuildCardState;
  readonly environmentId: EnvironmentId;
  readonly chat: ChatModel;
  /** The whole call, which Nabla's cards are read from. */
  readonly item: OrchestrationV2TurnItem;
}) {
  const { chat } = props;
  const storageKey =
    "nabla:inline-card:agent:v1:" +
    JSON.stringify([props.environmentId, props.item.threadId, props.item.id]);
  const copy = useInlineCardCopy();
  const { card, mark, active, pending, savedItems, storeItems } = useAgentActivity(
    storageKey,
    props.card,
    props.input.agents,
    copy.loadFailed,
  );
  const router = useChatRouter();
  const openAgent = createNablaAgentOpener(router, {
    waitForAgent: true,
    fresh: true,
    from: scopeThreadRef(props.environmentId, props.item.threadId),
  });
  const { agents } = props.input;
  const listed = useNablaAgents(props.environmentId);
  const bases = useHostSource(card.builder?.bases);
  const faces = useNewFaces(card.builder, agents);
  const providers = useEnvironmentProviders().get(props.environmentId) ?? [];
  const managedPolicy = useManagedPolicy(props.environmentId);
  const modelName = useModelName(props.environmentId);
  const hasApps = agents.some((agent) =>
    buildItemsFor(agent).some((item) => proposalBinding(item) === "app"),
  );
  const connections = hasApps ? card.builder?.apps : undefined;
  const catalog = useHostSource(connections?.catalog);
  const planned = agents.map((agent, index) =>
    agentReview(
      { ...agent, ...faces?.[index] },
      card,
      chat,
      bases?.data ?? [],
      catalog,
      Object.hasOwn(savedItems, agent.id) ? savedItems[agent.id] : undefined,
      pending?.agentId === agent.id ? pending : undefined,
      providers,
      managedPolicy,
    ),
  );
  const asks = usePartAsks({
    builder: card.builder,
    environmentId: props.environmentId,
    threadId: props.item.threadId,
    cardId: props.item.id,
    skills: planned.flatMap(({ items }) =>
      items.filter((item) => item.kind === "skill" && item.selected),
    ),
    computer: card.computer,
  });
  const unsaved = planned.filter((entry) => !entry.registered);
  // 만들 수 없는 에이전트는 제 줄에 까닭을 보이고, 나머지를 만드는 것을 막지 않는다.
  const stuck = bases?.data ? unsaved.filter(({ blocked }) => blocked !== null) : [];
  const loading = bases !== null && !bases.data && bases.phase !== "failed";
  const remaining = unsaved.filter((entry) => !stuck.includes(entry));
  const saved = planned.length - unsaved.length;
  const registered = remaining.length === 0 && saved > 0;
  const markSkipped = (agentId: string, appId: string, skipped: boolean) => {
    storeItems((previous) => {
      const entry = previous[agentId];
      if (!entry || entry.skipped.includes(appId) === skipped) return previous;
      const ids = skipped ? [...entry.skipped, appId] : entry.skipped.filter((id) => id !== appId);
      return { ...previous, [agentId]: { ...entry, skipped: ids } };
    });
  };
  /** What stands in the way when not one of the agents can be made. */
  const firstBlocked = remaining.length === 0 && saved === 0 ? (stuck[0]?.blocked ?? null) : null;
  const apps = planned
    .filter((entry) => !stuck.includes(entry))
    .flatMap(({ agent }) =>
      (agent.apps ?? []).map(({ id, name }) => ({
        name,
        target: { appId: id, agentId: agent.id },
      })),
    );
  const waitingForApps =
    (registered ? apps.length > 0 : hasApps) && catalog === null && card.picked === null;
  const isApi = (id: string) => planned.find(({ agent }) => agent.id === id)?.place?.kind === "api";
  const shared = useChatActions(props.environmentId, props.item.threadId).actions.cardsFor(
    props.item,
    isApi,
  );

  const connectApp = async (builder: NablaBuilder, target: NablaAppTarget) => {
    mark(target);
    const controller = new AbortController();
    card.review(target.agentId, { connecting: { appId: target.appId, controller } });
    await builder.apps
      .connect([target], { signal: controller.signal })
      .finally(() => card.review(target.agentId, { connecting: null }));
    const { state } = appStanding(builder.apps.catalog.current(), target);
    if (state === "cancelled" || state === "connected") {
      markSkipped(target.agentId, target.appId, state === "cancelled");
    }
  };

  const create = async (builder: NablaBuilder) => {
    for (const { agent, place, items, model, effort, runtimeMode, invalidEffort } of remaining) {
      if (!place || invalidEffort) throw new Error("Check the model and effort");
      card.review(agent.id, { failure: null });
      await card.once(`agent:${agent.id}`, async () => {
        const kept = items.filter((item) => item.selected).map(proposalKey);
        const unsupported = items
          .filter((item) => !item.selected && item.status === "failed")
          .map(proposalKey);
        const pending: Registration = {
          agentId: agent.id,
          base: place.base,
          kind: place.kind ?? "engine",
          provider: place.provider,
          model,
          effort,
          ...(place.kind === "api" ? {} : { runtimeMode }),
          kept,
          unsupported,
        };
        mark("saving", pending);
        const onRegistered = onceCallback(() => {
          storeItems((previous) => ({
            ...previous,
            [agent.id]: selectionOf(pending),
          }));
        });
        const receipt = await registerAgent(
          builder,
          {
            ...agent,
            items: items.map((item) => ({
              ...item,
              selectable: false,
              status: item.selected ? "accepted" : "dismissed",
            })),
          },
          place,
          onRegistered,
        );
        // 이전 호스트는 목록 갱신을 마친 뒤에만 결과를 돌려준다.
        onRegistered();
        card.review(agent.id, { receipt });
      });
    }
    // 한 번의 연결 요청이 받은 신호는 그 요청의 모든 앱을 중단한다.
    for (const { target } of apps) {
      if (
        savedItems[target.agentId]?.skipped.includes(target.appId) ||
        appStanding(builder.apps.catalog.current(), target).state === "connected"
      )
        continue;
      await connectApp(builder, target);
    }
    return outcome(builder);
  };

  const outcome = (builder: NablaBuilder) => {
    const standings = apps.map(({ name, target }) => ({
      name,
      ...appStanding(builder.apps.catalog.current(), target),
    }));
    const left = standings.filter(({ state }) => state !== "connected");
    const connected = standings.filter(({ state }) => state === "connected");
    return outcomeText(
      [...agents.filter(({ id }) => !stuck.some(({ agent }) => agent.id === id)), ...connected].map(
        ({ name }) => name,
      ),
      [...stuck.map(({ agent }) => agent), ...left].map(({ name }) => name),
      [
        ...stuck.flatMap(({ agent, blocked }) =>
          blocked ? [reasonFor(agent.name, blocked.title)] : [],
        ),
        ...left.flatMap(({ name, problem }) =>
          problem === null ? [] : [reasonFor(name, problem)],
        ),
        // 답을 읽은 에이전트가 이어서 설치를 권한다.
        ...asks.programs
          .filter(({ here }) => here === false)
          .map(({ name }) => `${name} isn't on this computer yet. Offer to install it.`),
      ],
    );
  };

  // 등록 후 창이 닫혔다면 남은 앱은 각 행에서 연결하고 현재 결과만 답장한다.
  const resume = card.builder;
  const sendReply =
    registered &&
    resume &&
    card.open &&
    !card.busy &&
    !card.problem &&
    !waitingForApps &&
    !apps.some(({ target }) => {
      const { state } = appStanding(catalog, target);
      return (
        state === "connecting" ||
        (state === "needs_sign_in" && !savedItems[target.agentId]?.skipped.includes(target.appId))
      );
    })
      ? () => void card.save(async () => outcome(resume))
      : undefined;

  const isUnsupported = (blocked: Planned["blocked"]) =>
    blocked !== null && blocked.action === undefined;
  const computer = card.computer?.name;
  const fixFor = (blocked: AgentPlacementBlocked) =>
    blockedLook(copy, card.builder, blocked, card.computer);
  // Nabla 이 링크나 인증값이 섞인 계획을 카드로 내지 않으면 계획에서 같은 모양을 만든다.
  const displayOf = ({ agent, place }: Planned): BuildDisplay => {
    const planCard: BuildDisplay = {
      id: agent.id,
      kind: "agent_create",
      mode: "create",
      title: agent.name,
      icon: "bot",
      action: place?.kind === "api" ? "register_api_agent" : "register_agent",
    };
    const found = shared.find(({ id, kind }) => kind === "agent_create" && id === agent.id);
    return {
      ...(found ?? planCard),
      icon: agent.profileIcon ?? found?.icon ?? planCard.icon,
      ...(agent.profileColor ? { color: agent.profileColor } : {}),
      ...(agent.profileHead ? { head: agent.profileHead } : {}),
      ...(planned.length === 1 && isUnsupported(firstBlocked)
        ? { action: "unsupported" as const }
        : {}),
    };
  };
  const launchOf = ({ agent: { id }, receipt }: Planned) => {
    // 등록 영수증은 만든 화면에만 있다. 다시 연 대화에서는 엔진의 목록이 말한다(D844).
    const opens = receipt?.chatAvailable ?? listsAgentForChat(id, { agents: listed });
    if (!opens || card.builder === null || card.busy) return undefined;
    const instanceId = receipt?.instanceId ?? `nabla-${id}`;
    return {
      result: {
        id,
        agentId: id,
        launch: { action: "openAgent" as const, agentId: id, instanceId },
      },
      onTry: () => openAgent(id),
    };
  };
  const handleModelChange = (each: Planned, nextModel: string) => {
    const resolvedNext = placePicked(bases?.data ?? [], each.agent, nextModel, chat);
    const nextPlace = resolvedNext.ok ? resolvedNext.placement : null;
    const nextRuntimeMode =
      nextPlace && nextPlace.kind !== "api"
        ? resolveAgentRuntimeMode(
            each.runtimeMode,
            supportedRuntimeModesFor(nextPlace, bases?.data ?? [], providers),
            managedPolicy,
          ).runtimeMode
        : undefined;
    const efforts = each.models.find(({ id }) => id === nextModel)?.efforts ?? [];
    card.review(each.agent.id, {
      model: nextModel,
      effort: each.effort !== null && efforts.includes(each.effort) ? each.effort : null,
      ...(nextRuntimeMode ? { runtimeMode: nextRuntimeMode } : {}),
    });
  };
  const isChoosing = (each: Planned) =>
    card.open && !card.busy && !each.registered && pending?.agentId !== each.agent.id;
  const lookOf = (each: Planned): InlineCardLook => ({
    // 줄마다 일의 단계가 서면 그것이 무엇을 하는 에이전트인지 말한다. 설명은 이름을 누른 창에 있다.
    about: each.items.some(({ step }) => step) ? undefined : each.agent.description,
    driver: each.place?.driver ? ProviderDriverKind.make(each.place.driver) : null,
    harness: each.place?.provider ?? null,
    computer,
    controls: (
      <AgentControls
        planned={each}
        loading={loading}
        modelName={modelName}
        named={planned.length > 1}
        choosing={isChoosing(each) && !each.locked}
        onModel={(model) => handleModelChange(each, model)}
        onEffort={(effort) => card.review(each.agent.id, { effort })}
        onRuntimeMode={
          isChoosing(each) && !each.locked && each.blocked === null
            ? (runtimeMode) => card.review(each.agent.id, { runtimeMode })
            : undefined
        }
      />
    ),
    // 목록이 오기 전에는 어떤 강도가 되는지 모른다.
    warning: !bases?.data
      ? undefined
      : each.invalidEffort
        ? copy.checkEffort
        : each.place?.modelStatus === "unverified"
          ? copy.unverified
          : undefined,
  });
  const saving = (): Omit<InlineCardLook, "details"> => {
    const { builder } = card;
    if (builder === null) return {};
    if (bases?.phase === "failed") {
      return {
        note: reasonOf(bases.error) || copy.loadFailed,
        fix: { label: copy.retry, onClick: builder.bases.retry },
      };
    }
    if (!bases?.data) return { disabled: true };
    if (firstBlocked !== null)
      return planned.length === 1 ? fixFor(firstBlocked) : { disabled: true };
    if (waitingForApps) {
      return {
        note: copy.loadingApps,
        fix: { label: copy.skipApps, onClick: () => card.pick(new Set()) },
      };
    }
    const signIns = new Set(
      remaining.flatMap(({ items }) =>
        items.flatMap((item) => {
          if (!item.selected || proposalBinding(item) !== "app") return [];
          const app = catalog?.find(({ id }) => id === item.id);
          return app?.needsSignIn ? [app.name] : [];
        }),
      ),
    );
    return {
      next: signIns.size > 0 ? copy.signInNext([...signIns]) : undefined,
      disabled: remaining.some(
        (entry) =>
          entry.invalidEffort ||
          entry.items.some((item) => item.selected && item.status === "failed"),
      ),
    };
  };
  // 저장이 실패하면 이미 만든 에이전트가 있어도 카드는 다시 시도를 보인다.
  const statusOf = ({ agent, registered }: Planned): Shown | undefined => {
    if (card.reply !== null) return replyShown(card.reply, agent.name);
    if (card.problem !== null) return undefined;
    return registered ? { status: "succeeded" } : undefined;
  };
  const texts = planned.flatMap((each) => textsOf(copy, each, planned.length > 1));
  const rowsOf = (each: Planned) => (
    <AgentItems
      builder={card.builder}
      away={card.computer !== null}
      parent={displayOf(each).action}
      items={each.items}
      check={each.agent.check}
      leftOut={each.agent.leftOut}
      catalog={catalog}
      connections={connections}
      registered={each.registered || each.unconfirmed}
      unconfirmed={each.unconfirmed}
      cancelled={statusOf(each)?.status === "declined"}
      skipped={savedItems[each.agent.id]?.skipped}
      markSkipped={(appId, skipped) => markSkipped(each.agent.id, appId, skipped)}
      busy={card.busy}
      activeAppId={active?.agentId === each.agent.id ? active.appId : undefined}
      resume={
        resume && card.open
          ? (target, skip) =>
              void card.save(async () => {
                if (skip) markSkipped(target.agentId, target.appId, true);
                else {
                  // 다른 창에서 그 사이 취소한 연결은 새로 누른 '다시 연결'만 시작할 수 있다.
                  const wasSkipped = savedItems[target.agentId]?.skipped.includes(target.appId);
                  const skipped = readItems(storageKey)[target.agentId]?.skipped.includes(
                    target.appId,
                  );
                  if (skipped && !wasSkipped) return null;
                  if (appStanding(resume.apps.catalog.current(), target).state !== "connected")
                    await connectApp(resume, target);
                }
                return null;
              })
          : undefined
      }
      choose={each.choose}
      choosing={isChoosing(each)}
      connecting={card.reviews.get(each.agent.id)?.connecting}
      asks={asks}
    />
  );

  const [single] = planned;
  if (single !== undefined && planned.length === 1) {
    const launch = launchOf(single);
    return (
      <div data-nabla-build="nabla_build_agent" className="min-w-0">
        <BuildInlineCard
          card={card}
          display={displayOf(single)}
          name={single.agent.name}
          save={create}
          texts={texts}
          look={{ ...lookOf(single), ...saving() }}
          loading={loading}
          shown={statusOf(single)}
          onSendReply={sendReply}
          result={launch?.result}
          onTry={launch?.onTry}
        >
          {rowsOf(single)}
        </BuildInlineCard>
      </div>
    );
  }
  return (
    <div data-nabla-build="nabla_build_agent" className="min-w-0">
      <BuildInlineCard
        layout="group"
        card={card}
        display={{
          id: planned.map(({ agent }) => agent.id).join("-"),
          kind: "agent_create",
          mode: "create",
          title: copy.agents(planned.length),
          icon: "users",
          action: planned.some(({ place }) => place?.kind === "api")
            ? "register_api_agent"
            : "register_agent",
          ...(isUnsupported(firstBlocked) ? { action: "unsupported" as const } : {}),
        }}
        name={agents.map(({ name }) => name).join(", ")}
        save={create}
        texts={texts}
        look={{
          computer,
          ...saving(),
          // 어느 에이전트가 왜 실패했는지는 그 에이전트의 줄이 말한다.
          ...(planned.some(({ agent }) => card.reviews.get(agent.id)?.failure)
            ? { reason: undefined }
            : {}),
        }}
        partiallySaved={saved > 0}
        loading={loading}
        shown={registered && !card.problem ? { status: "succeeded" } : undefined}
        onSendReply={sendReply}
      >
        {planned.map((each, index) => {
          const launch = launchOf(each);
          const failure = card.reviews.get(each.agent.id)?.failure;
          const shown: Shown =
            statusOf(each) ??
            (failure
              ? { status: "failed", error_message: failure.message }
              : { status: card.busy ? "running" : "pending" });
          const display = displayOf(each);
          const agentCard: NablaCapabilityActionCard = {
            ...display,
            ...(display.action === "unsupported" && shown.status !== "declined"
              ? { status: "pending" }
              : shown),
            ...(launch && shown.status === "succeeded" ? { result: launch.result } : {}),
          };
          return (
            <Fragment key={each.agent.id}>
              {index === 0 ? null : <Separator />}
              <NablaInlineCard
                layout="section"
                card={agentCard}
                look={{
                  ...lookOf(each),
                  reason: failure?.reason,
                  ...(each.blocked !== null && stuck.includes(each) ? fixFor(each.blocked) : {}),
                }}
                {...(launch && !card.open ? { onTry: launch.onTry } : {})}
              >
                {rowsOf(each)}
              </NablaInlineCard>
            </Fragment>
          );
        })}
      </BuildInlineCard>
    </div>
  );
}

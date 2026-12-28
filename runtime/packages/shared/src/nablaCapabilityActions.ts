import {
  NABLA_CAPABILITY_ENDPOINT,
  NABLA_CAPABILITY_ACTIONS,
  NABLA_CAPABILITY_ITEM_STATUS,
  NABLA_CAPABILITY_ITEM_KINDS,
  NABLA_CAPABILITY_CONNECTION_STATUS,
  NABLA_STUDIO_SAVE_TOOLS,
  NablaMcpSkillSaveInput,
  NablaMcpToolSaveInput,
  NablaSkillSaveResponse,
  NablaToolSaveResponse,
  isNablaCapabilityText,
  isNablaLabelText,
  type NablaCapabilityActionCard,
  type NablaCapabilityActionStatus,
  type OrchestrationV2TurnItem,
  decodeNablaCapabilityActionCard,
  nablaStudioAction,
  NablaCapabilityDecision,
  NablaCapabilityResult,
} from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";
import {
  nablaCapabilityTurnOf,
  proposalCards,
  proposalItemAction,
} from "./nablaCapabilityCards.ts";

// 호스트의 세션 요청과 기존 Connect Apps를 사용한다. 모델이나 메시지 파서에서 호출하지 않는다.
type Card = NablaCapabilityActionCard;
type Receipt = NonNullable<Card["result"]>;
type Pending = Omit<Card, "status" | "result" | "error_message">;
type StudioTool = (typeof NABLA_STUDIO_SAVE_TOOLS)[keyof typeof NABLA_STUDIO_SAVE_TOOLS];

type StudioSaveInput = NablaMcpSkillSaveInput | NablaMcpToolSaveInput;
const decodeStudio = Schema.decodeUnknownOption(
  Schema.Union([NablaMcpSkillSaveInput, NablaMcpToolSaveInput]),
  { onExcessProperty: "error" },
);
const decodeSkillReceipt = Schema.decodeUnknownOption(NablaSkillSaveResponse, {
  onExcessProperty: "error",
});
const decodeToolReceipt = Schema.decodeUnknownOption(NablaToolSaveResponse, {
  onExcessProperty: "error",
});

export interface CapabilityHost {
  readonly threadId?: string;
  readonly canWrite: () => boolean;
  readonly exposed: () => ReadonlySet<string> | undefined;
  readonly saveStudio?: (name: StudioTool, input: StudioSaveInput) => Promise<unknown>;
  readonly post?: (path: string, decision: NablaCapabilityDecision) => Promise<unknown>;
  readonly apps: {
    readonly connect: (
      targets: ReadonlyArray<{ readonly appId: string; readonly agentId: string }>,
    ) => Promise<void>;
    readonly catalog: {
      readonly subscribe?: (change: () => void) => () => void;
      readonly current: () => ReadonlyArray<{
        readonly id: string;
        readonly unavailable?: string | null;
        readonly agents: Readonly<Record<string, { readonly state: string }>>;
      }> | null;
    };
  };
  readonly openAgent: (agentId: string) => void;
}

const readDecision = Schema.decodeUnknownOption(NablaCapabilityDecision, {
  onExcessProperty: "error",
});
const decode = Schema.decodeUnknownOption(NablaCapabilityResult, { onExcessProperty: "error" });
function validate(input: unknown) {
  const parsed = readDecision(input);
  if (parsed._tag === "None") throw new Error("Invalid approval request");
  return parsed.value;
}

type Outcome = { readonly status: NablaCapabilityActionStatus; readonly result?: Receipt };

const FAILED = "Couldn't complete this action.";
/**
 * Why Nabla on the chat's computer never heard of an approval, as Nabla says it in one line for the
 * person (Nabla D886). A card shows no other error: its body may hold more than it should.
 */
const unreachedLine = (error: unknown) => {
  if (!(error instanceof Error) || !("unreached" in error) || typeof error.cause !== "string") {
    return FAILED;
  }
  const line = error.cause.trim();
  return line !== "" && isNablaLabelText(line, 160) && isNablaCapabilityText(line) ? line : FAILED;
};

// 실행은 검토한 입력을 닫아 둔 함수로만 한다. 화면에서 받은 카드나 주소로 실행할 수 없다.
export function bindCapabilityAction(
  host: Pick<CapabilityHost, "canWrite" | "openAgent">,
  input: Pending,
  perform: () => Promise<Outcome>,
  dismiss?: () => Promise<void>,
  observe?: (change: (status: NablaCapabilityActionStatus) => void) => () => void,
) {
  const base = Object.freeze(decodeNablaCapabilityActionCard({ ...input, status: "pending" }));
  let card = base;
  let approvedLaunch: string | undefined;
  let pending: Promise<Card> | undefined;
  // 거절이 서버에 닿고 응답만 끊겼을 수도 있다. 이 핸들로 승인을 새로 보내지 않는다.
  let declining = false;
  let stop: (() => void) | undefined;
  const subscribers = new Set<() => void>();
  function publish({ status, result }: Outcome, failure = FAILED) {
    if (status !== "running") {
      stop?.();
      stop = undefined;
    }
    card = decodeNablaCapabilityActionCard({
      ...base,
      status,
      ...(result ? { result } : {}),
      ...(status === "failed" ? { error_message: failure } : {}),
    });
    approvedLaunch = card.result?.launch?.agentId;
    Object.freeze(card);
    for (const change of subscribers) change();
    return card;
  }
  function answer(accept: boolean) {
    if (pending) return pending;
    if (
      !host.canWrite() ||
      (accept && (declining || base.action === "unsupported")) ||
      (card.status !== "pending" && card.status !== "failed")
    )
      return Promise.resolve(card);
    declining = !accept;
    const run = async () => {
      if (base.action === "unsupported") return publish({ status: "declined" });
      if (!host.canWrite()) throw new Error("Approval unavailable");
      if (!accept) {
        await dismiss?.();
        return publish({ status: "declined" });
      }
      const outcome = await perform();
      if (observe && outcome.status === "running") {
        stop = observe((status) => {
          if (card.status === "running" && status !== "pending" && status !== "running")
            publish({
              status,
              ...(status === "succeeded"
                ? {
                    result: {
                      id: base.id,
                      ...(base.target_agent_id ? { agentId: base.target_agent_id } : {}),
                    },
                  }
                : {}),
            });
        });
      }
      return publish(outcome);
    };
    pending = Promise.resolve()
      .then(run)
      .catch((error: unknown) => publish({ status: "failed" }, unreachedLine(error)))
      .finally(() => {
        pending = undefined;
      });
    if (base.action !== "unsupported") publish({ status: "running" });
    return pending;
  }
  return {
    action: NABLA_CAPABILITY_ACTIONS[base.action],
    current: () => card,
    get declining() {
      return declining;
    },
    subscribe: (change: () => void) => {
      subscribers.add(change);
      return () => subscribers.delete(change);
    },
    approve: () => answer(true),
    decline: () => answer(false),
    tryNow() {
      if (!host.canWrite() || !approvedLaunch) return false;
      host.openAgent(approvedLaunch);
      return true;
    },
  };
}

/** 한 호스트에서 두 번 누른 요청은 진행 중인 작업 하나를 공유한다. 새로고침 뒤의 재시도는 서버가 판정한다. */
export function nablaCapabilityActions(host: CapabilityHost) {
  const launches = new WeakMap<NablaCapabilityResult, string>();
  const running = new Map<string, Promise<NablaCapabilityResult>>();
  async function save(input: NablaCapabilityDecision): Promise<NablaCapabilityResult> {
    if (!host.canWrite() || !host.post || !canUseDecision(input))
      throw new Error("Approval unavailable");
    const receipt = decode(await host.post(NABLA_CAPABILITY_ENDPOINT, input));
    if (receipt._tag === "None") throw new Error("Invalid approval receipt");
    const result = receipt.value;
    const agentId = input.suggestion.agent?.id ?? input.target_agent_id;
    if (
      result.id !== input.suggestion.id ||
      (result.status === "applied" &&
        (input.action !== "accept" ||
          result.agentId !== agentId ||
          (result.launch && (!input.suggestion.agent || result.launch.agentId !== agentId))))
    ) {
      throw new Error("Unexpected approval receipt");
    }
    if (result.status !== "applied") return result;
    const connections = result.connections ?? [];
    const status = (id: string) =>
      host.apps.catalog.current()?.find((app) => app.id === id)?.agents[agentId ?? ""]?.state;
    const targets = connections
      .filter(
        (row) =>
          row.action === "connect" &&
          row.agentId === agentId &&
          input.selected_ids?.includes(row.id) &&
          input.suggestion.items.some(
            (item) => item.id === row.id && (item.kind === "app" || item.provider === "app"),
          ) &&
          !["connecting", "needs_sign_in", "connected"].includes(status(row.id) ?? "idle"),
      )
      .map(({ agentId, id }) => ({ agentId, appId: id }));
    if (targets.length && host.canWrite()) {
      try {
        await host.apps.connect(targets);
      } catch {
        return {
          ...result,
          items: result.items.map((item) =>
            targets.some((target) => target.appId === item.id)
              ? {
                  ...item,
                  status: "failed" as const,
                  error_message: "Check the connection in Agent Hub.",
                }
              : item,
          ),
          error_message: "Agent saved. Check the connections in Agent Hub.",
        };
      }
    }
    const items = result.items.map((item) => {
      if (!connections.some((row) => row.id === item.id && row.action === "connect")) return item;
      switch (status(item.id)) {
        case "connected":
          return { ...item, status: "applied" as const };
        case "failed":
          return { ...item, status: "failed" as const };
        case "cancelled":
          return { ...item, status: "dismissed" as const };
        default:
          return item;
      }
    });
    return { ...result, items };
  }
  function decide(input: NablaCapabilityDecision) {
    const decision = validate(input);
    const key = JSON.stringify(decision);
    const previous = running.get(key);
    if (previous) return previous;
    const request = save(decision)
      .then((result) => {
        if (result.status === "applied" && result.launch)
          launches.set(result, result.launch.agentId);
        return result;
      })
      .finally(() => running.delete(key));
    running.set(key, request);
    return request;
  }

  function canUseDecision(input: NablaCapabilityDecision) {
    if (host.threadId !== undefined && input.threadId !== host.threadId) return false;
    return input.suggestion.items.every((item) => {
      if (!input.selected_ids?.includes(item.id)) return true;
      return proposalItemAction(item, host.exposed()) !== "unsupported";
    });
  }

  // 기존 앱 창의 상태만 읽는다. 다른 에이전트의 연결, 인증 응답, 오류 본문은 전달하지 않는다.
  function connection(item: Pending) {
    const { id: appId, target_agent_id: agentId } = item;
    const lookup = () => host.apps.catalog.current()?.find((app) => app.id === appId);
    const state = () => {
      const value = lookup()?.agents[agentId ?? ""]?.state ?? "idle";
      const states: Readonly<Record<string, NablaCapabilityActionStatus>> =
        NABLA_CAPABILITY_CONNECTION_STATUS;
      return Object.hasOwn(states, value) ? states[value]! : "failed";
    };
    const available = () => Boolean(agentId && lookup() && !lookup()?.unavailable);
    return bindCapabilityAction(
      host,
      { ...item, action: available() ? "connect_app" : "unsupported" },
      async () => {
        if (!agentId || !available()) return { status: "failed" };
        if (!["running", "succeeded"].includes(state()))
          await host.apps.connect([{ agentId, appId }]);
        const status = state();
        if (status === "running" && !host.apps.catalog.subscribe) return { status: "failed" };
        return status === "succeeded"
          ? { status, result: { id: appId, agentId } }
          : { status: status === "pending" ? "failed" : status };
      },
      undefined,
      (change) => host.apps.catalog.subscribe?.(() => change(state())) ?? (() => {}),
    );
  }

  function proposal(input: NablaCapabilityDecision) {
    const d = validate(structuredClone(input));
    const { suggestion, selected_ids = [], target_agent_id } = d;
    if ((host.threadId !== undefined && d.threadId !== host.threadId) || d.action !== "accept")
      throw new Error("Expected a proposal");
    const agent = suggestion.agent;
    const items = suggestion.items.filter((entry) => selected_ids.includes(entry.id));
    const [view] = proposalCards({ ...suggestion, items }, host.exposed(), target_agent_id);
    if (!view || (!agent && (!target_agent_id || items.length !== 1)))
      throw new Error("Select one item");
    if (view.action === "connect_app") return connection(view);
    const scope = agent ? {} : { item_id: view.id };
    const supported = host.post && view.action !== "unsupported";
    return bindCapabilityAction(
      host,
      { ...view, action: supported ? view.action : "unsupported" },
      async () => {
        const receipt = await decide({ ...d, ...scope });
        if (
          receipt.status !== "applied" ||
          !receipt.agentId ||
          (!agent &&
            (!receipt.attached_ids?.includes(view.id) ||
              !receipt.items.some(
                (r) => r.id === view.id && NABLA_CAPABILITY_ITEM_STATUS[r.status] === "succeeded",
              )))
        )
          return { status: "failed" };
        return {
          status: "succeeded",
          result: {
            id: view.id,
            agentId: receipt.agentId,
            ...(agent && receipt.launch ? { launch: receipt.launch, defaultProjectId: null } : {}),
          },
        };
      },
      supported
        ? async () => {
            const result = await decide({
              threadId: d.threadId,
              messageId: d.messageId,
              suggestion,
              action: "dismiss",
              ...scope,
            });
            if (result.status !== "dismissed") throw new Error("Unexpected dismissal receipt");
          }
        : undefined,
    );
  }

  function studio(input: StudioSaveInput) {
    const checked = decodeStudio(input);
    if (
      checked._tag === "None" ||
      !Object.values(checked.value).every(
        (value) => typeof value === "string" && isNablaCapabilityText(value),
      )
    ) {
      throw new Error("Invalid Studio input");
    }
    const draft = checked.value;
    const kind = "instructions" in draft ? "skill" : "tool";
    const name = NABLA_STUDIO_SAVE_TOOLS[kind];
    const supported = () => host.saveStudio && nablaStudioAction(kind, host.exposed()) === name;
    return bindCapabilityAction(
      host,
      {
        id: draft.id,
        kind: NABLA_CAPABILITY_ITEM_KINDS[kind],
        mode: draft.baseVersion ? "attach" : "create",
        title: Array.from(draft.name).slice(0, 60).join("").trimEnd(),
        subtitle: draft.description,
        icon:
          draft.icon && /^[a-z][a-z0-9-]{0,31}$/u.test(draft.icon)
            ? draft.icon
            : kind === "tool"
              ? "wrench"
              : "book",
        ...(draft.target_agent_id ? { target_agent_id: draft.target_agent_id } : {}),
        action: supported() ? name : "unsupported",
      },
      async () => {
        if (!supported()) return { status: "failed" };
        const readReceipt = kind === "skill" ? decodeSkillReceipt : decodeToolReceipt;
        const receipt = readReceipt(await host.saveStudio!(name, draft));
        if (
          receipt._tag === "None" ||
          receipt.value.id !== draft.id ||
          (receipt.value.target_agent_id ?? undefined) !== draft.target_agent_id
        )
          return { status: "failed" };
        return {
          status: "succeeded",
          result: {
            id: draft.id,
            ...(draft.target_agent_id ? { agentId: draft.target_agent_id } : {}),
          },
        };
      },
    );
  }

  return {
    cardsFor(item: OrchestrationV2TurnItem, apiAgent?: (id: string) => boolean) {
      if (host.threadId !== undefined && host.threadId !== item.threadId) return [];
      return nablaCapabilityTurnOf(item, host.exposed(), apiAgent).capabilityCards ?? [];
    },
    decide,
    proposal,
    studio,
    tryNow(result: NablaCapabilityResult) {
      if (
        !host.canWrite() ||
        result.status !== "applied" ||
        launches.get(result) !== result.agentId ||
        !result.launch ||
        result.launch.agentId !== result.agentId ||
        result.launch.instanceId !== "nabla-" + result.agentId
      )
        return false;
      host.openAgent(result.launch.agentId);
      return true;
    },
  };
}

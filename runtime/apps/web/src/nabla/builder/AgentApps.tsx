import {
  NABLA_CAPABILITY_ITEM_KINDS,
  type NablaCapabilityAction,
  type NablaProposalItem,
  proposalBinding,
  proposalKey,
} from "@nabla-engine/contracts";

import type { NablaApp, NablaAppTarget } from "../connectApps/appConnections";
import type { PartAsks } from "../inlineCard/askChat";
import type { InlineCardHandlers } from "../inlineCard/cardAnswers";
import { appStatusOf, cardText, type Shown } from "../inlineCard/inlineCard.logic";
import { NablaCardItem } from "../inlineCard/NablaCardItem";
import { appStanding } from "./buildCard.logic";
import type { NablaBuilder } from "./builderHost";
import { AgentParts, inOrder, partLook } from "./parts";
import type { AgentReview } from "./useBuildCard";

/**
 * What a new agent comes with, a line each: its skills, its tools, then its apps. Before it is saved
 * the person leaves a part out or puts it back; after, an app shows where Connect Apps has it and
 * connects from here. A part that isn't ready asks the chat for what it needs.
 */
export function AgentItems(props: {
  readonly builder: NablaBuilder | null;
  /** The agent is for the person's other computer. */
  readonly away: boolean;
  /** The agent's own action, which saves every part it keeps. */
  readonly parent: NablaCapabilityAction;
  readonly items: ReadonlyArray<NablaProposalItem>;
  readonly catalog: ReadonlyArray<NablaApp> | null;
  /** Undefined for an agent without apps, whose list nobody has to read. */
  readonly connections: NablaBuilder["apps"] | undefined;
  /** The agent exists. */
  readonly registered: boolean;
  readonly unconfirmed: boolean;
  readonly cancelled: boolean;
  readonly skipped: ReadonlyArray<string> | undefined;
  readonly markSkipped: (appId: string, skipped: boolean) => void;
  readonly busy: boolean;
  readonly activeAppId: string | undefined;
  readonly resume: ((target: NablaAppTarget, skip: boolean) => void) | undefined;
  readonly choose: (key: string, selected: boolean) => void;
  /** The person may still choose what the agent comes with. */
  readonly choosing: boolean;
  readonly connecting: AgentReview["connecting"];
  readonly asks: PartAsks;
}) {
  const { asks, registered, catalog, connections } = props;
  const items = inOrder(props.items);
  if (!items.length) return null;
  const steps = items.some(({ step }) => step);
  return (
    <AgentParts steps={steps}>
      {items.map((item, at) => {
        const key = proposalKey(item);
        const target = { agentId: item.target_agent_id, appId: item.id };
        const app = proposalBinding(item) === "app" ? appStanding(catalog, target) : null;
        const connect =
          connections && !props.busy
            ? () => {
                if (props.resume) return props.resume(target, false);
                void connections.connect([target]).then(() => {
                  const { state } = appStanding(connections.catalog.current(), target);
                  if (state === "cancelled" || state === "connected") {
                    props.markSkipped(item.id, state === "cancelled");
                  }
                });
              }
            : undefined;
        // 고를 수 없는데 빠진 채 실패로 표시된 항목은 쓸 수 없는 앱이나 도구다.
        const unusable = !item.selected && item.status === "failed";
        const unconfirmed = props.unconfirmed && (app === null || app.state === "idle");
        const agent = { id: item.target_agent_id, name: item.target_agent_name };
        const problem = item.error_message ?? "";
        // 이 PC 에 없는 도구를 쓰는 스킬 - 저장은 돼도 설치하기 전에는 쓸 수 없다.
        const install = asks.install(item, agent.name);
        const row = ((): { shown: Shown; handlers?: InlineCardHandlers } => {
          if (unusable) {
            // An app of the other computer is for the person to connect there, not for the chat.
            const theirs = props.away && app !== null;
            const ask = theirs ? undefined : asks.replace(item, agent, problem, !registered);
            return { shown: { status: "pending" }, handlers: { ask } };
          }
          if (unconfirmed) return { shown: { status: "pending" } };
          if (registered) {
            if (!item.selected) return { shown: { status: "declined" } };
            if (app !== null) {
              const shown = appStatusOf(catalog, item.id, item.target_agent_id);
              const active = props.connecting?.appId === item.id ? props.connecting : null;
              const signingIn = app.state === "needs_sign_in";
              if (props.activeAppId === item.id && !active) return { shown: { status: "running" } };
              // 목록 갱신 중 건너뛰면 Connect Apps는 임시 기록을 지워 상태가 pending으로 돌아온다.
              if (
                shown.status === "declined" ||
                (shown.status === "running" && active?.controller.signal.aborted) ||
                (!active &&
                  (shown.status === "pending" || signingIn) &&
                  props.skipped?.includes(item.id))
              ) {
                return { shown: { status: "declined" }, handlers: { onReconnect: connect } };
              }
              if (signingIn && !active && connect) {
                return {
                  shown: { status: "pending" },
                  handlers: {
                    onSignIn: connect,
                    onSkip: props.resume ? () => props.resume?.(target, true) : undefined,
                  },
                };
              }
              if (shown.status === "pending") return { shown, handlers: { onAction: connect } };
              if (shown.status === "failed") {
                const reason = shown.error_message ?? "";
                const ask = app.canRetry
                  ? asks.connect(item, agent, reason)
                  : asks.replace(item, agent, reason, false);
                return {
                  shown,
                  handlers: ask ? { ask } : app.canRetry ? { onAction: connect } : {},
                };
              }
              if (shown.status === "running" && active) {
                return {
                  shown,
                  handlers: {
                    onSkip: () => {
                      active.controller.abort();
                      props.markSkipped(item.id, true);
                    },
                  },
                };
              }
              return { shown };
            }
            return { shown: { status: "succeeded" }, handlers: { ask: install } };
          }
          if (props.cancelled) return { shown: { status: "declined" } };
          const choose = (selected: boolean) =>
            item.selectable ? () => props.choose(key, selected) : undefined;
          if (!item.selected) {
            return { shown: { status: "declined" }, handlers: { onAddBack: choose(true) } };
          }
          if (item.status === "failed") {
            return {
              shown: { status: "failed", error_message: item.error_message ?? "" },
              handlers: { onLeaveOut: choose(false) },
            };
          }
          return {
            shown: { status: props.busy && app === null ? "running" : "pending" },
            handlers: { onLeaveOut: choose(false), ask: install },
          };
        })();
        const { title, look } = partLook(item, {
          app: app?.app,
          server: proposalBinding(item) === "mcp",
          builder: props.builder,
        });
        return (
          <NablaCardItem
            key={key}
            item={key}
            card={{
              id: item.id,
              kind: NABLA_CAPABILITY_ITEM_KINDS[item.kind],
              mode: item.mode,
              title,
              subtitle: item.description,
              icon: item.icon,
              action: unusable ? "unsupported" : app !== null ? "connect_app" : props.parent,
              ...row.shown,
            }}
            look={{
              ...look,
              ...(steps && {
                step: {
                  label: cardText(item.step ?? "", ""),
                  again: item.step !== undefined && item.step === items[at - 1]?.step,
                },
              }),
              reason: item.reason && cardText(item.reason, ""),
              // 저장이 실패한 까닭은 카드의 아래 줄이 말한다.
              problem:
                unusable || (registered && row.shown.status === "failed")
                  ? cardText(row.shown.error_message ?? problem, "")
                  : undefined,
              away: props.away,
              shared: true,
              choosing: props.choosing,
              unconfirmed,
            }}
            {...row.handlers}
          />
        );
      })}
    </AgentParts>
  );
}

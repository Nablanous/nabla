import {
  NABLA_CAPABILITY_ACTIONS,
  type NablaCapabilityActionCard,
  type NablaCapabilityActionKind,
} from "@nabla-engine/contracts";

import type { InlineCardCopy } from "./inlineCardCopy";

const KIND_VERB: Record<NablaCapabilityActionKind, keyof InlineCardCopy["running"]> = {
  agent_create: "create",
  team_create: "create",
  workflow_create: "create",
  tool_add: "add",
  skill_add: "add",
  plugin_add: "add",
  app_connect: "connect",
};

/** What the person can press. A card without a handler shows no button for it. */
export interface InlineCardHandlers {
  readonly cancelling?: boolean;
  /** The card's action while pending, and Retry once it failed. */
  readonly onAction?: (() => void) | undefined;
  readonly onDismiss?: (() => void) | undefined;
  /** Opens a card again that a later message closed. Nothing else can be pressed until then. */
  readonly onReopen?: (() => void) | undefined;
  readonly onTry?: (() => void) | undefined;
  readonly onSignIn?: (() => void) | undefined;
  /** Skips what is left of a running action. */
  readonly onSkip?: (() => void) | undefined;
  /** Leaves a part of a plan out before the plan is saved, and puts it back. */
  readonly onLeaveOut?: (() => void) | undefined;
  readonly onAddBack?: (() => void) | undefined;
  /** Asks this chat's agent for what a part still needs, such as its program. */
  readonly ask?: CardAsk | undefined;
  readonly onReconnect?: (() => void) | undefined;
  readonly onSendReply?: (() => void) | undefined;
}

export interface CardAsk {
  readonly label: string;
  readonly onAsk: () => void;
  /** Says so while the agent is at it. */
  readonly working?: string | undefined;
}

export interface CardButton {
  readonly label: string;
  /** What a screen reader hears where the label alone could be another card's. */
  readonly name?: string | undefined;
  readonly onClick: () => void;
  readonly disabled?: boolean;
}

export interface CardState {
  readonly is:
    | "waiting"
    | "working"
    | "done"
    | "failed"
    | "cancelled"
    | "unavailable"
    | "unconfirmed";
  readonly word: string;
  /** A button beside it says as much, so only a screen reader hears the word. */
  readonly spoken?: boolean;
}

/** Where a card or a part of one stands, and what the person can press there. */
export interface CardAnswers {
  readonly state: CardState | null;
  /** The main one first. */
  readonly buttons: ReadonlyArray<CardButton>;
  /** The card waits for no decision, so its main button is as quiet as any other. */
  readonly settled?: boolean;
  /** Puts the card away: cancels it, or skips what is left of it. */
  readonly dismiss?: CardButton | undefined;
  /** Leaves a part out of a plan, or puts back one that is left out. */
  readonly keep?:
    | { readonly name: string; readonly kept: boolean; readonly onClick: () => void }
    | undefined;
}

export function cardAnswers({
  card,
  title,
  copy,
  unconfirmed = false,
  distinguish = false,
  disabled = false,
  fix,
  onSendReply,
  ...on
}: {
  readonly card: Pick<NablaCapabilityActionCard, "action" | "kind" | "status" | "result">;
  readonly title: string;
  readonly copy: InlineCardCopy;
  readonly unconfirmed?: boolean;
  /** Another card here has the same name, so a button's name says which card it is on. */
  readonly distinguish?: boolean;
  readonly disabled?: boolean;
  /** Puts right what keeps the action from running, in its place. */
  readonly fix?: { readonly label: string; readonly onClick: () => void } | undefined;
} & InlineCardHandlers): CardAnswers {
  const { action, status } = card;
  // 빌더 항목은 부모의 저장 동작을 공유한다. 앱을 연결하는 플러그인만 동작으로 구분한다.
  const verb = action === "connect_app" ? "connect" : KIND_VERB[card.kind];
  const label =
    action === "save_structure" && (card.kind === "team_create" || card.kind === "workflow_create")
      ? copy.createStructure[card.kind]
      : copy.label(NABLA_CAPABILITY_ACTIONS[action].label);
  const button = (
    text: string,
    onClick: (() => void) | undefined,
    rest: Pick<CardButton, "name" | "disabled"> = {},
  ): ReadonlyArray<CardButton> =>
    onClick
      ? [{ label: text, onClick, ...(distinguish && { name: copy.action(text, title) }), ...rest }]
      : [];
  const reply = button(copy.sendReply, onSendReply, { name: undefined });
  const skip = on.onSkip && {
    label: copy.skip,
    name: copy.skipOne(title),
    onClick: on.onSkip,
  };
  const cancel = on.onDismiss && {
    label: copy.cancel,
    name: copy.dismiss(title),
    onClick: on.onDismiss,
  };
  const keep =
    !cancel && !skip && on.onLeaveOut
      ? { name: copy.leaveOut(title), kept: true, onClick: on.onLeaveOut }
      : undefined;
  const ask = button(on.ask?.label ?? "", on.ask?.onAsk, {
    name: on.ask && copy.action(on.ask.label, title),
  });

  if (unconfirmed) {
    return { state: { is: "unconfirmed", word: copy.unconfirmed }, buttons: reply };
  }
  if (on.onReopen && (status === "pending" || status === "failed")) {
    return {
      state: status === "failed" ? { is: "failed", word: copy.failed, spoken: true } : null,
      buttons: button(copy.reopen, on.onReopen),
      settled: true,
    };
  }
  if (status === "declined") {
    return {
      state: { is: "cancelled", word: copy.declined },
      buttons: [
        ...button(copy.reconnect, on.onReconnect, { name: copy.action(copy.reconnect, title) }),
        ...reply,
      ],
      keep: on.onAddBack && { name: copy.addBack(title), kept: false, onClick: on.onAddBack },
    };
  }
  if (on.ask?.working !== undefined) {
    return { state: { is: "working", word: on.ask.working }, buttons: reply, keep };
  }
  if (action === "unsupported") {
    return {
      state: { is: "unavailable", word: label },
      buttons: [...ask, ...reply],
      dismiss: status === "pending" ? cancel : undefined,
    };
  }
  switch (status) {
    case "pending": {
      const answers = on.onSignIn
        ? button(copy.signIn, on.onSignIn, { name: copy.action(copy.signIn, title) })
        : fix
          ? button(fix.label, fix.onClick, { name: undefined })
          : on.ask
            ? ask
            : button(label, on.onAction, { disabled });
      const waiting = answers.length === 0 && !cancel && !keep;
      return {
        state: waiting ? { is: "waiting", word: copy.waiting } : null,
        buttons: [...answers, ...reply],
        dismiss: skip || cancel,
        keep,
      };
    }
    case "running":
      return {
        state: { is: "working", word: on.cancelling ? copy.cancelling : copy.running[verb] },
        buttons: reply,
        dismiss: skip,
      };
    case "succeeded": {
      // 저장은 됐어도 아직 쓸 수 없는 것은 다 됐다고 하지 않는다.
      if (on.ask) return { state: null, buttons: [...ask, ...reply] };
      // 팀에는 등록 영수증이 없다. 저장된 팀은 언제나 대화할 수 있다.
      const opens = card.kind === "team_create" || card.result?.launch !== undefined;
      const launch = button(copy.tryIt, opens ? on.onTry : undefined, { name: undefined });
      return {
        state: { is: "done", word: copy.done[verb], spoken: launch.length > 0 },
        buttons: [...launch, ...reply],
      };
    }
    case "failed":
      return {
        state: { is: "failed", word: copy.failed, spoken: on.onAction !== undefined },
        buttons: [
          ...button(on.cancelling ? copy.retryCancel : copy.retry, on.onAction),
          ...ask,
          ...reply,
        ],
        dismiss: cancel,
        keep,
      };
  }
}

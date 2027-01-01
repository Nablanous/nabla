import type { NablaCapabilityActionCard } from "@nabla-engine/contracts";

import type { ReactNode } from "react";

import type { InlineCardHandlers } from "../inlineCard/cardAnswers";
import type { InlineCardText } from "../inlineCard/CardName";
import { builderShown, CANCELLED_REPLY, type Shown } from "../inlineCard/inlineCard.logic";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { type InlineCardLook, NablaInlineCard } from "../inlineCard/NablaInlineCard";
import type { NablaBuilder } from "./builderHost";
import type { BuildCardState } from "./useBuildCard";

/** A builder plan's card as Nabla shows it before anything is saved. */
export type BuildDisplay = Omit<NablaCapabilityActionCard, "status" | "error_message" | "result">;

/**
 * A builder card's plan as one inline card: its one save, and the reply that closes the card. Cancel
 * answers `Cancelled`, which saves nothing, so the agent doesn't wait on it.
 */
export function BuildInlineCard(props: {
  readonly card: BuildCardState;
  readonly display: BuildDisplay;
  /** The name the card's reply gives this plan. */
  readonly name: string;
  readonly save: (builder: NablaBuilder) => Promise<string>;
  readonly texts: ReadonlyArray<InlineCardText>;
  readonly look?: Omit<InlineCardLook, "details">;
  /** Where the plan stands when the card knows better than its reply, such as a saved agent. */
  readonly shown?: Shown | undefined;
  readonly result?: NablaCapabilityActionCard["result"];
  readonly onTry?: (() => void) | undefined;
  readonly onSendReply?: (() => void) | undefined;
  readonly partiallySaved?: boolean;
  /** Host lists are still on their way, so the card holds Cancel until the primary action settles. */
  readonly loading?: boolean;
  /** Set for a plan that makes several agents, which `children` shows one by one. */
  readonly layout?: "group";
  /** What the plan comes with. */
  readonly children?: ReactNode;
}) {
  const copy = useInlineCardCopy();
  const { card, display } = props;
  const { builder, problem } = card;
  const shown = props.shown ?? builderShown(card, props.name);
  const save =
    builder === null || display.action === "unsupported"
      ? undefined
      : () => card.save(() => props.save(builder));
  const cancel = () => card.answer(CANCELLED_REPLY);
  // 일부가 이미 저장됐으면 "Cancelled" 는 거짓이 된다. 그때는 다시 시도만 남긴다.
  const cancellable =
    !props.loading && card.resend === undefined && card.saved.size === 0 && !props.partiallySaved;
  const handlers: InlineCardHandlers = !card.open
    ? shown.status === "succeeded" && builder !== null
      ? { onTry: props.onTry }
      : { onReopen: card.reopen }
    : shown.status === "pending"
      ? { onAction: save, onDismiss: cancellable ? cancel : undefined }
      : shown.status === "failed"
        ? { onAction: card.resend ?? save, ...(cancellable ? { onDismiss: cancel } : {}) }
        : {};
  return (
    <NablaInlineCard
      card={{
        ...display,
        ...shown,
        ...(shown.status === "succeeded" && props.result ? { result: props.result } : {}),
      }}
      look={{
        reason: problem?.detail,
        ...props.look,
        ...(builder === null && card.open ? { note: copy.notHere } : {}),
        details:
          problem === null || problem.detail === ""
            ? props.texts
            : [{ title: problem.title, text: problem.detail }, ...props.texts],
      }}
      layout={props.layout ?? "card"}
      {...handlers}
      onSendReply={props.onSendReply}
    >
      {props.children}
    </NablaInlineCard>
  );
}

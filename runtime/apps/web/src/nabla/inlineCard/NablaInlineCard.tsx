import type { NablaCapabilityActionCard, ProviderDriverKind } from "@nabla-engine/contracts";
import { CheckIcon, CircleAlertIcon } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "../../components/ui/button";
import { Spinner } from "../../components/ui/spinner";
import { cn } from "../../lib/utils";
import { AgentFace, HarnessMark } from "../AgentFace";
import { NablaApprovalActions } from "../ui";
import { cardAnswers, type CardAnswers, type InlineCardHandlers } from "./cardAnswers";
import { CardFoot } from "./CardFoot";
import { CardName, type InlineCardText } from "./CardName";
import { CardPlace } from "./CardPlace";
import { cardText } from "./inlineCard.logic";
import { useInlineCardCopy } from "./inlineCardCopy";

export interface InlineCardLook {
  readonly unconfirmed?: boolean;
  /** 같은 이름의 카드는 접근성 이름과 검토 창 제목에 종류를 덧붙인다. */
  readonly distinguish?: "team" | "workflow" | undefined;
  /** One or two lines under the name. */
  readonly about?: string | undefined;
  /** What the agent runs on, whose logo stands before its model. */
  readonly driver?: ProviderDriverKind | null;
  /** The coding agent behind a driver that several share, by its id in Nabla's catalog. */
  readonly harness?: string | null;
  /** 저장 전에 고르는 값(모델 · 추론 강도 · 권한). 저장한 뒤에는 글로 남는다. */
  readonly controls?: ReactNode;
  /** What comes after the decision, such as a sign-in, in a few words beside it. */
  readonly next?: string | undefined;
  readonly details?: ReadonlyArray<InlineCardText> | undefined;
  /** 실행을 막은 이유와 바로잡는 동작. */
  readonly note?: string | undefined;
  readonly fix?: { readonly label: string; readonly onClick: () => void } | undefined;
  readonly disabled?: boolean | undefined;
  readonly warning?: string | undefined;
  /** 실패한 카드에 남는 까닭 한 줄. */
  readonly reason?: string | undefined;
  /** The person's other computer that the card saves on, by name. Nothing for this computer. */
  readonly computer?: string | undefined;
}

/**
 * A plan as one card: who or what it makes, what comes with it (`children`), and one line with the
 * decision. A `section` is one agent of a card that makes several; a `group` is that card, which
 * decides for all of them and has its own name on that line.
 */
export function NablaInlineCard({
  card,
  look = {},
  layout = "card",
  item,
  children,
  ...handlers
}: {
  readonly card: NablaCapabilityActionCard;
  readonly look?: InlineCardLook;
  readonly layout?: "card" | "section" | "group";
  readonly item?: string | undefined;
  readonly children?: ReactNode;
} & InlineCardHandlers) {
  const copy = useInlineCardCopy();
  const { action, kind, status } = card;
  const title = cardText(card.title, copy.hidden);
  const target = look.distinguish ? `${title} (${copy.structure[look.distinguish]})` : title;
  const pending = status === "pending";
  const note = pending && look.note ? cardText(look.note, copy.hidden) : undefined;
  const warning = action === "unsupported" ? undefined : look.warning;
  const hint = note ?? (pending ? warning : undefined);
  // 실패한 카드의 표시는 "Failed" 하나다. 까닭은 글로만 남긴다.
  const reason =
    status === "failed" && look.reason ? cardText(look.reason, copy.hidden) : undefined;
  const line = pending ? look.next : reason;
  const about = look.about ? cardText(look.about, "") : "";
  const agent =
    kind === "agent_create" && layout !== "group"
      ? {
          agentId: card.result?.agentId ?? card.id,
          name: card.title,
          driverKind: look.driver ?? null,
          harness: look.harness ?? null,
          profileIcon: card.icon,
          profileColor: card.color ?? null,
          profileHead: card.head ?? null,
          away: look.computer !== undefined,
        }
      : null;
  const name = (
    <CardName
      title={title}
      target={target}
      note={note}
      details={look.details}
      size={agent ? "agent" : layout === "group" ? "line" : "head"}
    />
  );
  const said = hint ? (
    <p className="flex min-w-0 items-start gap-1.5 px-2 text-xs text-muted-foreground">
      <CircleAlertIcon aria-hidden className="mt-0.5 size-3.5 shrink-0" />
      <span className="min-w-0 wrap-anywhere">{hint}</span>
    </p>
  ) : line ? (
    <p className="px-2 text-xs wrap-anywhere text-muted-foreground">{line}</p>
  ) : null;
  const saved = status === "succeeded";
  const place =
    look.computer === undefined || status === "declined" ? null : (
      <CardPlace className="px-2">
        {saved ? copy.on(look.computer) : copy.savesOn(look.computer)}
      </CardPlace>
    );
  const answers = (
    <Answers
      quiet={layout === "section"}
      {...cardAnswers({
        card,
        title: target,
        copy,
        unconfirmed: look.unconfirmed === true,
        distinguish: look.distinguish !== undefined,
        disabled: note !== undefined || look.disabled === true,
        fix: note === undefined ? undefined : look.fix,
        ...handlers,
      })}
    />
  );
  return (
    <div
      data-nabla-inline-card={kind}
      data-status={look.unconfirmed ? "unconfirmed" : status}
      data-action={action}
      data-item={item}
      role="group"
      aria-label={target}
      className={cn(
        "@container flex min-w-0 flex-col text-sm text-foreground",
        layout === "section" ? "pb-2" : "rounded-lg border border-border bg-card",
      )}
    >
      {layout === "group" ? null : (
        <div className="flex min-w-0 items-center gap-4 px-5 pt-5 pb-3">
          {agent ? <AgentFace agent={agent} size={56} harness={false} /> : null}
          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
            {name}
            {look.controls ? (
              <div className="-ml-1.5 flex min-w-0 flex-wrap items-center">
                <span className="ml-1.5 flex empty:hidden">
                  <HarnessMark agent={agent} size={16} />
                </span>
                {look.controls}
              </div>
            ) : null}
            {about ? (
              <p className="line-clamp-2 text-xs break-keep wrap-anywhere text-muted-foreground">
                {about}
              </p>
            ) : null}
          </div>
          {layout === "section" ? answers : null}
        </div>
      )}
      {children}
      {layout === "section" ? (
        said && <div className="px-3 pt-1 pb-1">{said}</div>
      ) : (
        <CardFoot answers={answers}>
          {layout === "group" ? <div className="flex min-w-0 pl-2">{name}</div> : null}
          {place}
          {said}
        </CardFoot>
      )}
    </div>
  );
}

export function Answers({
  state,
  buttons,
  dismiss,
  settled = false,
  quiet = false,
}: CardAnswers & {
  /** An agent of a card that decides for all of them shows no word while the person hasn't. */
  readonly quiet?: boolean;
}) {
  const [main, ...rest] = buttons;
  const spoken = state?.spoken === true || (quiet && state?.is === "waiting");
  return (
    <>
      {state ? (
        <span
          role="status"
          className="flex items-center gap-1.5 px-2 text-sm whitespace-nowrap text-muted-foreground"
        >
          {state.is === "working" ? (
            <Spinner aria-hidden size="sm" />
          ) : state.is === "done" ? (
            <CheckIcon aria-hidden className="size-4 text-success" />
          ) : state.is === "failed" ? (
            <CircleAlertIcon aria-hidden className="size-3.5 text-destructive-foreground" />
          ) : null}
          <span className={spoken ? "sr-only" : undefined}>{state.word}</span>
        </span>
      ) : null}
      {main || dismiss ? (
        <NablaApprovalActions
          // An Enter held on `Open again` must not go on to the decision that takes its place.
          key={settled ? "again" : "decision"}
          approve={main}
          reject={dismiss}
          settled={settled || state?.is === "done"}
        >
          {rest.map((button) => (
            <Button key={button.label} variant="ghost" onClick={button.onClick}>
              {button.label}
            </Button>
          ))}
        </NablaApprovalActions>
      ) : null}
    </>
  );
}

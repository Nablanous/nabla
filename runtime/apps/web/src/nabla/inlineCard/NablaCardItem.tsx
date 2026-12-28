import type { NablaCapabilityActionCard, NablaCapabilityActionKind } from "@nabla-engine/contracts";
import {
  BlocksIcon,
  BookOpenIcon,
  CheckIcon,
  CircleAlertIcon,
  type LucideIcon,
  PlugIcon,
  WrenchIcon,
  XIcon,
} from "lucide-react";
import type { ReactElement } from "react";

import { Button } from "../../components/ui/button";
import { Spinner } from "../../components/ui/spinner";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../../components/ui/tooltip";
import { cn } from "../../lib/utils";
import type { NablaApp } from "../connectApps/appConnections";
import { cardAnswers, type CardState, type InlineCardHandlers } from "./cardAnswers";
import { CardName, type InlineCardText } from "./CardName";
import { cardText } from "./inlineCard.logic";
import { useInlineCardCopy } from "./inlineCardCopy";

// 도구와 스킬은 끝없이 늘어나므로 저마다의 그림이 아니라 종류의 선 아이콘 하나다.
const KIND_ICON: Partial<Record<NablaCapabilityActionKind, LucideIcon>> = {
  skill_add: BookOpenIcon,
  tool_add: WrenchIcon,
  plugin_add: BlocksIcon,
  app_connect: PlugIcon,
};

export interface CardItemLook {
  /**
   * The part of the job it does, on a card whose rows start with one (`AgentParts`). `again` is the
   * step of the row above, whose line this one branches off.
   */
  readonly step?: { readonly label: string; readonly again: boolean } | undefined;
  /** Why it was picked, in a few words. Its description stands in where nobody said. */
  readonly reason?: string | undefined;
  /** What went wrong with it, in place of the reason. */
  readonly problem?: string | undefined;
  /** It is for the person's other computer, so a card too narrow for reasons says `problem` too. */
  readonly away?: boolean | undefined;
  /** An app's own icon, or an expert tool's own mark. The rest have the line icon of their kind. */
  readonly logo?: NablaApp["icon"] | null | undefined;
  /** An MCP server the person added themselves, which is no app Nabla knows. */
  readonly server?: boolean;
  /** Every use spends the person's credits, which the line says while the decision is theirs. */
  readonly paid?: boolean;
  /** The part goes with its agent's decision, so the card says once what they share. */
  readonly shared?: boolean;
  /** The person is choosing the parts, so every row keeps the place of the ones that can go. */
  readonly choosing?: boolean;
  readonly unconfirmed?: boolean;
  readonly disabled?: boolean | undefined;
  readonly details?: ReadonlyArray<InlineCardText> | undefined;
}

/**
 * A part of a plan on one line of `AgentParts`: a skill, a tool or an app. A line that is ready has
 * nothing to press but what leaves it out, which shows on the line the person points at.
 */
export function NablaCardItem({
  card,
  look = {},
  item,
  ...handlers
}: {
  readonly card: NablaCapabilityActionCard;
  readonly look?: CardItemLook;
  readonly item?: string | undefined;
} & InlineCardHandlers) {
  const copy = useInlineCardCopy();
  const { action, kind, status } = card;
  const { logo: Logo, problem, shared = false, step } = look;
  const title = cardText(card.title, copy.hidden);
  const about = card.subtitle ? cardText(card.subtitle, "") : "";
  const under = look.away ? problem : undefined;
  const { state, buttons, dismiss, keep } = cardAnswers({
    card,
    title,
    copy,
    unconfirmed: look.unconfirmed === true,
    disabled: look.disabled === true,
    ...handlers,
  });
  const Icon = look.server ? PlugIcon : (KIND_ICON[kind] ?? WrenchIcon);
  const off = state?.is === "cancelled" || state?.is === "unavailable";
  const quiet = state !== null && shared && silent(state, action);
  // 까닭은 고를 때 읽는 것이라, 줄이 제 상태를 말하면 그 자리를 내준다.
  const why = problem || (state === null || quiet ? look.reason || about : "");
  return (
    <div
      data-nabla-inline-card={kind}
      data-status={look.unconfirmed ? "unconfirmed" : status}
      data-action={action}
      data-item={item}
      role="group"
      aria-label={title}
      className={cn(
        "group/part relative col-span-full grid min-h-11 min-w-0 grid-cols-subgrid items-center rounded-md px-2 text-sm transition-colors",
        off ? "text-muted-foreground" : "text-foreground",
        keep && "hover:bg-accent/60",
      )}
    >
      {step ? <StepOf {...step} /> : null}
      <div className="flex min-w-0 items-center gap-2.5">
        <span
          aria-hidden
          className={cn(
            "flex size-6 shrink-0 items-center justify-center text-muted-foreground",
            off && "opacity-50",
          )}
        >
          {Logo ? <Logo size={22} variant="bare" /> : <Icon size={18} strokeWidth={1.75} />}
        </span>
        <div className="flex min-w-0 flex-1 flex-col">
          <CardName title={title} target={title} about={about} details={look.details} size="line" />
          {step?.label ? (
            <span className="truncate text-xs text-muted-foreground @[30rem]:hidden">
              {step.label}
            </span>
          ) : null}
          {under ? (
            <span
              className={cn(
                "text-xs text-muted-foreground",
                step ? "@[40rem]:hidden" : "@[30rem]:hidden",
              )}
            >
              {under}
            </span>
          ) : null}
        </div>
      </div>
      <span
        className={cn(
          "hidden min-w-0 text-muted-foreground",
          // 이름과 까닭은 줄 높이(44px) 안에서 두 줄까지 읽힌다.
          step ? "@[40rem]:line-clamp-2" : "@[30rem]:line-clamp-2",
        )}
      >
        {why}
      </span>
      <div className="flex shrink-0 items-center justify-end gap-0.5">
        {look.paid && state === null ? (
          <span className="pr-2 text-xs whitespace-nowrap text-muted-foreground">
            {copy.usesCredits}
          </span>
        ) : null}
        {state ? <PartState state={state} silent={quiet} /> : null}
        {buttons.map((button) => (
          <Button
            key={button.label}
            variant="ghost"
            size="sm"
            aria-label={button.name}
            disabled={button.disabled}
            onClick={button.onClick}
          >
            <span className="text-sm">{button.label}</span>
          </Button>
        ))}
        {dismiss ? (
          <Described text={dismiss.name}>
            <Button
              variant="ghost-muted"
              size="icon-sm"
              aria-label={dismiss.name}
              onClick={dismiss.onClick}
            >
              <XIcon aria-hidden className="size-3.5" />
            </Button>
          </Described>
        ) : null}
        {keep ? (
          // 빼는 단추와 다시 넣는 단추는 하나라, 키보드로 눌러도 초점이 그 줄에 남는다.
          <span
            className={cn(
              "flex transition-opacity",
              keep.kept &&
                "opacity-0 group-hover/part:opacity-100 has-focus-visible:opacity-100 pointer-coarse:opacity-100",
            )}
          >
            <Tooltip disabled={!keep.kept}>
              <TooltipTrigger
                render={
                  <Button
                    variant="ghost-muted"
                    size={keep.kept ? "icon-sm" : "sm"}
                    aria-label={keep.name}
                    onClick={keep.onClick}
                  />
                }
              >
                {keep.kept ? (
                  <XIcon aria-hidden className="size-3.5" />
                ) : (
                  <span className="text-sm">{copy.putBack}</span>
                )}
              </TooltipTrigger>
              <TooltipPopup>{keep.name}</TooltipPopup>
            </Tooltip>
          </span>
        ) : look.choosing ? (
          <span aria-hidden className="size-7" />
        ) : null}
      </div>
    </div>
  );
}

/** The step a row starts with, and the line from it to what does it. A row without one has neither. */
function StepOf({ label, again }: { readonly label: string; readonly again: boolean }) {
  if (!label) return <span className="hidden @[30rem]:block" />;
  return (
    <span className="relative hidden min-w-0 items-center gap-3 self-stretch text-muted-foreground @[30rem]:flex">
      <span className={again ? "sr-only" : "truncate"}>{label}</span>
      <span
        aria-hidden
        className={
          again
            ? "absolute right-0 bottom-1/2 h-11 w-6 rounded-bl-md border-b border-l border-input"
            : "h-px min-w-6 flex-1 bg-input"
        }
      />
    </span>
  );
}

const silent = ({ is }: CardState, action: NablaCapabilityActionCard["action"]) =>
  is === "cancelled" ||
  is === "unconfirmed" ||
  is === "done" ||
  // 앱만은 에이전트를 만든 뒤에 하나씩 연결되므로 제 상태를 보인다.
  (action !== "connect_app" && (is === "waiting" || is === "working"));

function PartState({ state, silent }: { readonly state: CardState; readonly silent: boolean }) {
  const hidden = silent || state.spoken === true;
  return (
    <span
      role="status"
      className={cn(
        "flex items-center gap-1.5 whitespace-nowrap text-muted-foreground",
        !hidden && "px-1 text-xs",
      )}
    >
      {state.is === "done" ? (
        <CheckIcon aria-hidden className="size-4" />
      ) : state.is === "failed" ? (
        <CircleAlertIcon aria-hidden className="size-3.5 text-destructive-foreground" />
      ) : state.is === "working" && !silent ? (
        <Spinner aria-hidden size="sm" />
      ) : null}
      <span className={hidden ? "sr-only" : undefined}>{state.word}</span>
    </span>
  );
}

function Described({
  text,
  children,
}: {
  readonly text: string | undefined;
  readonly children: ReactElement;
}) {
  if (!text) return children;
  return (
    <Tooltip>
      <TooltipTrigger render={children} />
      <TooltipPopup>{text}</TooltipPopup>
    </Tooltip>
  );
}

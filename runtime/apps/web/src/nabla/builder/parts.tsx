import {
  type NablaBuildItem,
  type NablaBuildToolName,
  ProviderDriverKind,
} from "@nabla-engine/contracts";
import { CheckIcon, ChevronRightIcon, CircleAlertIcon } from "lucide-react";
import { type ReactNode, useId } from "react";

import { Button } from "../../components/ui/button";
import { CheckboxMark } from "../../components/ui/checkbox";
import {
  Dialog,
  DialogHeader,
  DialogPanel,
  DialogPopup,
  DialogTitle,
  DialogTrigger,
} from "../../components/ui/dialog";
import { Menu, MenuPopup, MenuTrigger } from "../../components/ui/menu";
import { Spinner } from "../../components/ui/spinner";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../../components/ui/tooltip";
import { cn } from "../../lib/utils";
import { AgentFace } from "../AgentFace";
import type { AgentPicture } from "../native/host";
import type { NablaApp } from "../connectApps/appConnections";
import { CardFoot } from "../inlineCard/CardFoot";
import { CardPlace } from "../inlineCard/CardPlace";
import { type InlineCardCopy, useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import type { InlineCardLook } from "../inlineCard/NablaInlineCard";
import type { NablaComputer } from "../nablaComputers";
import { openInNabla } from "../nablaOpen";
import { NablaApprovalActions } from "../ui";
import type { AgentPlacementBlocked } from "./buildCard.logic";
import type { NablaBuilder } from "./builderHost";

// Each part holds one look and no build logic.

export function BuildFrame(props: {
  readonly tool: NablaBuildToolName;
  /** Names the card for a screen reader, where a button's own word could be another card's. */
  readonly label?: string;
  /** The line with the answers (`CardFoot`), where the card has any. */
  readonly foot?: ReactNode;
  /** Opens the card again (`BuildCardState.reopen`), which stands where the answers did. */
  readonly reopen?: (() => void) | undefined;
  /** Where it saves or runs, when that is the person's other computer. */
  readonly place?: string | null | undefined;
  readonly children: ReactNode;
}) {
  const copy = useInlineCardCopy();
  const foot = props.reopen ? (
    <CardFoot
      key="again"
      answers={
        <NablaApprovalActions settled approve={{ label: copy.reopen, onClick: props.reopen }} />
      }
    />
  ) : (
    props.foot
  );
  return (
    <div
      data-nabla-build={props.tool}
      {...(props.label === undefined ? {} : { role: "group", "aria-label": props.label })}
      className="@container flex min-w-0 flex-col rounded-lg border border-border bg-card"
    >
      <div className={cn("flex min-w-0 flex-col gap-3 p-5", foot && "pb-3")}>
        {props.children}
        {props.place ? <CardPlace>{props.place}</CardPlace> : null}
      </div>
      {foot}
    </div>
  );
}

/** Where a card's parts are saved: `made` are the saved ones, null while the person decides. */
export const placeOf = (
  copy: InlineCardCopy,
  { name }: NablaComputer,
  made: ReadonlySet<string> | null,
) => (made === null ? copy.savesOn(name) : made.size > 0 ? copy.on(name) : null);

/**
 * What an agent comes with, a line each (`NablaCardItem`), in the columns the card has room for: the
 * step of the job where the plan names them, the part, why it was picked, and what to press.
 */
export function AgentParts(props: { readonly steps?: boolean; readonly children: ReactNode }) {
  return (
    <div
      className={cn(
        "grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 px-3",
        props.steps
          ? "@[30rem]:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] @[40rem]:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)_minmax(0,1fr)_auto]"
          : "@[30rem]:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)_auto]",
      )}
    >
      {props.children}
    </div>
  );
}

const KINDS: ReadonlyArray<NablaBuildItem["kind"]> = [
  "skill",
  "tool",
  "plugin",
  "oss_program",
  "app",
];

/**
 * The parts in the order of the job, the ones that share a step together and those without one last.
 * A plan that names no steps has its skills first, then its tools, then its apps.
 */
export function inOrder<Item extends Pick<NablaBuildItem, "kind" | "step">>(
  items: ReadonlyArray<Item>,
): ReadonlyArray<Item> {
  const steps = items.flatMap(({ step }) => step ?? []);
  const place = ({ kind, step }: Item) =>
    steps.length === 0 ? KINDS.indexOf(kind) : step ? steps.indexOf(step) : steps.length;
  return items.toSorted((a, b) => place(a) - place(b));
}

/**
 * How a part reads on a card. An app has its own icon, and so has an MCP server or a program of an
 * app Nabla knows; an expert tool has its own mark; a server the person added themselves is a plug,
 * and the rest are line icons.
 */
export function partLook(
  part: Pick<NablaBuildItem, "id" | "title" | "kind">,
  {
    app,
    server,
    builder,
  }: {
    readonly app: Pick<NablaApp, "name" | "icon" | "paid"> | undefined;
    readonly server: boolean;
    readonly builder: NablaBuilder | null;
  },
) {
  const program = server || part.kind === "plugin" || part.kind === "oss_program";
  const known = app
    ? undefined
    : program
      ? builder?.knownApp?.(part.id, part.title)
      : builder?.knownTool?.(part.id, part.title);
  return {
    title: known?.name ?? part.title,
    look: { logo: (app ?? known)?.icon, server, paid: app?.paid === true },
  };
}

interface Choice {
  readonly value: string;
  readonly label: string;
  readonly description?: ReactNode;
  /** A rare word beside the label, such as `Recommended`. */
  readonly badge?: string | undefined;
}

/** A question the person answers by pressing a line, or by checking some of them. */
export function ChoiceList(props: {
  readonly question: string;
  readonly description?: string | undefined;
  readonly choices: ReadonlyArray<Choice>;
  readonly picked: ReadonlySet<string>;
  readonly multiple?: boolean;
  readonly selectedLabel?: string;
  /** Undefined while there is nothing to pick. */
  readonly onPick: ((value: string) => void) | undefined;
}) {
  const { onPick, multiple = false, selectedLabel = "Selected" } = props;
  const headingId = useId();
  const answered = onPick === undefined && props.picked.size > 0;
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <div className="flex min-w-0 flex-col gap-0.5">
        <p id={headingId} className="text-sm font-medium break-keep wrap-anywhere text-foreground">
          {props.question}
        </p>
        {props.description ? (
          <p className="text-xs break-keep wrap-anywhere text-muted-foreground">
            {props.description}
          </p>
        ) : null}
      </div>
      <div
        role="group"
        aria-labelledby={headingId}
        className="flex flex-col divide-y divide-border overflow-hidden rounded-lg border border-border"
      >
        {props.choices.map((choice) => {
          const selected = props.picked.has(choice.value);
          const marks = {
            "data-ask-choice": choice.value,
            "data-selected": selected ? "true" : "false",
          };
          const line = "group flex min-h-11 w-full min-w-0 items-center gap-3 px-3 py-2.5";
          const box = onPick && multiple;
          const body = (
            <>
              {box ? <CheckboxMark checked={selected} /> : null}
              <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="flex min-w-0 flex-wrap items-baseline gap-x-2 text-sm break-keep wrap-anywhere">
                  {choice.label}
                  {choice.badge ? (
                    <span className="text-xs text-muted-foreground">{choice.badge}</span>
                  ) : null}
                </span>
                {choice.description ? (
                  <span className="text-xs break-keep wrap-anywhere text-muted-foreground">
                    {choice.description}
                  </span>
                ) : null}
              </span>
              {box ? null : selected ? (
                <>
                  <CheckIcon aria-hidden className="size-4 shrink-0" />
                  {onPick ? null : <span className="sr-only">{selectedLabel}</span>}
                </>
              ) : onPick ? (
                <ChevronRightIcon
                  aria-hidden
                  className="size-3.5 shrink-0 text-muted-foreground opacity-60"
                />
              ) : null}
            </>
          );
          return onPick ? (
            <button
              key={choice.value}
              type="button"
              {...marks}
              data-state="open"
              aria-pressed={multiple ? selected : undefined}
              onClick={() => onPick(choice.value)}
              className={cn(
                line,
                "cursor-pointer text-left text-foreground transition-colors outline-none hover:bg-accent/60 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
                box && selected && "bg-accent/40",
              )}
            >
              {body}
            </button>
          ) : (
            <div
              key={choice.value}
              {...marks}
              data-state={answered ? "answered" : "closed"}
              className={cn(line, selected ? "text-foreground" : "text-muted-foreground")}
            >
              {body}
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** Something to pick on a line of its own: a press anywhere on it checks it. */
export function PickRow(props: {
  readonly checkFirst?: boolean;
  readonly name: string;
  readonly titleContent?: ReactNode;
  readonly icon: ReactNode;
  /** A line under the name. What can be pressed there stands above the row (`relative z-10`). */
  readonly sub?: ReactNode;
  /** A word or two beside the name, such as `Lead`. */
  readonly mark?: string | undefined;
  readonly picked: boolean;
  readonly onPick: (() => void) | undefined;
  readonly children?: ReactNode;
  readonly [mark: `data-${string}`]: string;
}) {
  const { name, titleContent, icon, sub, mark, picked, onPick, children, checkFirst, ...marks } =
    props;
  const checkbox = (
    <button
      type="button"
      role="checkbox"
      aria-checked={picked}
      aria-label={name}
      disabled={!onPick}
      onClick={onPick}
      className={cn(
        checkFirst ? "min-w-4.5 justify-center sm:min-w-4" : "order-last",
        "flex cursor-pointer outline-none after:absolute after:inset-0 after:rounded-md focus-visible:after:ring-2 focus-visible:after:ring-ring focus-visible:after:ring-inset disabled:cursor-default",
      )}
    >
      {onPick ? (
        <CheckboxMark checked={picked} />
      ) : picked ? (
        <CheckIcon aria-hidden className="size-4 shrink-0" />
      ) : null}
    </button>
  );
  return (
    <div
      {...marks}
      data-selected={picked ? "true" : "false"}
      className={cn(
        "relative flex min-h-11 min-w-0 items-center gap-3 rounded-md px-2 py-1 text-foreground transition-colors",
        onPick && "hover:bg-accent/60",
      )}
    >
      {checkFirst && checkbox}
      <span aria-hidden className="flex size-8 shrink-0 items-center justify-center">
        {icon}
      </span>
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="flex min-w-0 items-baseline gap-1.5 text-sm">
          {titleContent ?? (
            <span className={checkFirst ? "wrap-anywhere" : "truncate"}>{name}</span>
          )}
          {mark ? <span className="shrink-0 text-xs text-muted-foreground">{mark}</span> : null}
        </span>
        {typeof sub === "string" && sub !== "" ? (
          <span className="truncate text-xs text-muted-foreground">{sub}</span>
        ) : (
          sub
        )}
      </span>
      {!checkFirst && checkbox}
      {children}
    </div>
  );
}

/** On a card's last line, under the agent's name at its top, or under one in a list. */
export type ControlPlace = "foot" | "head" | "row";
const CONTROL: Record<ControlPlace, string> = {
  foot: "h-7 px-2 text-xs",
  head: "h-6 px-1.5 text-sm",
  row: "h-4 px-1 text-xs",
};
const PRESSABLE =
  "cursor-pointer transition-colors outline-none hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset data-popup-open:bg-accent data-popup-open:text-foreground";

export const controlLook = (place: ControlPlace, pressable = false) =>
  cn(
    "inline-flex min-w-0 max-w-52 items-center rounded-md text-muted-foreground",
    CONTROL[place],
    pressable && PRESSABLE,
  );

/** A word on a card that the person presses to change it. */
export function Control(props: {
  readonly label: ReactNode;
  readonly name: string;
  readonly place?: ControlPlace;
  /** What the person reads when they point at it. */
  readonly hint?: string;
  readonly menu: ReactNode;
}) {
  const { place = "foot" } = props;
  const label =
    typeof props.label === "string" ? <span className="truncate">{props.label}</span> : props.label;
  const hint = (
    <TooltipPopup side="top" className="max-w-72">
      {props.hint}
    </TooltipPopup>
  );
  if (!props.menu) {
    return (
      <Tooltip disabled={!props.hint}>
        <TooltipTrigger render={<span className={controlLook(place)} />}>{label}</TooltipTrigger>
        {hint}
      </Tooltip>
    );
  }
  return (
    <Menu>
      <Tooltip disabled={!props.hint}>
        <TooltipTrigger
          render={
            <MenuTrigger
              render={
                <button
                  type="button"
                  aria-label={props.name}
                  className={controlLook(place, true)}
                />
              }
            />
          }
        >
          {label}
        </TooltipTrigger>
        {hint}
      </Tooltip>
      <MenuPopup align="start" className="max-w-72">
        {props.menu}
      </MenuPopup>
    </Menu>
  );
}

/** An agent on a card, new, specialized or installed: Nabla draws a face or a logo for each. */
export function BuilderAgentIcon(props: {
  readonly picture?: AgentPicture | undefined;
  readonly agentId: string;
  readonly name: string;
  readonly driver?: string | null;
  readonly harness?: string | null | undefined;
  readonly profileIcon?: string | null | undefined;
  readonly profileColor?: string | null | undefined;
  readonly profileHead?: string | null | undefined;
  /** On the person's other computer, so its id says nothing about an agent of this one. */
  readonly away?: boolean;
  readonly size: number;
}) {
  return (
    <AgentFace
      agent={{
        agentId: props.agentId,
        picture: props.picture,
        name: props.name,
        driverKind: props.driver ? ProviderDriverKind.make(props.driver) : null,
        harness: props.harness ?? null,
        profileIcon: props.profileIcon ?? null,
        profileColor: props.profileColor ?? null,
        profileHead: props.profileHead ?? null,
        away: props.away === true,
      }}
      size={props.size}
    />
  );
}

/** One line that isn't an error, and what to press for it. */
export function Note(props: { readonly title: string; readonly children?: ReactNode }) {
  return (
    <div className="flex items-center gap-2 text-sm text-foreground">
      <CircleAlertIcon aria-hidden className="size-4 shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1">{props.title}</span>
      {props.children}
    </div>
  );
}

/** What the person approved is under way. */
export function Working({ word }: { readonly word: string }) {
  return (
    <span
      role="status"
      className="flex items-center gap-1.5 px-2 text-sm whitespace-nowrap text-muted-foreground"
    >
      <Spinner aria-hidden size="sm" />
      {word}
    </span>
  );
}

export interface BuildText {
  readonly title: string;
  readonly text: string;
  /** Code as it is written, for the person to read before it runs. */
  readonly code?: string;
}

/** Every text a card saves, for the person to read before they approve it. */
export function BuildTexts({ texts }: { readonly texts: ReadonlyArray<BuildText> }) {
  const { details } = useInlineCardCopy();
  return (
    <Dialog>
      <DialogTrigger render={<Button size="sm" variant="ghost-muted" className="-ml-1" />}>
        <span className="text-sm">{details}</span>
      </DialogTrigger>
      <DialogPopup>
        <DialogHeader>
          <DialogTitle>{details}</DialogTitle>
        </DialogHeader>
        <DialogPanel>
          {texts.map(({ title, text, code }) => (
            <section key={`${title}\n${text}`} className="flex flex-col gap-1">
              <h3 className="text-sm font-medium text-foreground">{title}</h3>
              <p className="text-sm wrap-anywhere whitespace-pre-wrap text-muted-foreground">
                {text}
              </p>
              {code === undefined ? null : (
                <pre className="max-h-96 overflow-auto rounded-md bg-muted/50 px-3 py-2 font-mono text-xs leading-5 text-foreground">
                  {code}
                </pre>
              )}
            </section>
          ))}
        </DialogPanel>
      </DialogPopup>
    </Dialog>
  );
}

/** Opens Nabla's window that signs an agent of the person's other computer in (Nabla D883). */
export const signInThere = (
  { environmentId }: NablaComputer,
  agentId: string,
  onSignedIn: (() => void) | undefined,
) => void openInNabla({ place: "agents", agentId, signIn: true, environmentId }, onSignedIn);

/**
 * Why a new agent can't run yet, and the press that puts it right: Nabla's window for a provider it
 * connects from here, else Agent Hub. A reason the person can't change has no press. On another
 * `computer` of the person's, Nabla can sign in to an account, and the rest is done there.
 */
export function blockedLook(
  copy: InlineCardCopy,
  builder: NablaBuilder | null,
  blocked: AgentPlacementBlocked,
  computer: NablaComputer | null,
): Pick<InlineCardLook, "note" | "fix"> {
  const { action, connect, reason, signIn } = blocked;
  if (action === undefined) return { note: copy.blocked(blocked) };
  if (computer !== null) {
    const note = copy.blockedThere(blocked, computer.name);
    if (signIn === undefined) return { note };
    return {
      note,
      fix: {
        label: copy.signIn,
        onClick: () => signInThere(computer, signIn, builder?.bases.retry),
      },
    };
  }
  const note = copy.blocked(blocked);
  const openHub = () => void openInNabla({ place: "agents" });
  const run = builder?.connect?.run;
  return {
    note,
    fix: {
      label:
        reason === "not_signed_in"
          ? copy.signIn
          : reason === "not_connected" || reason === "no_base"
            ? copy.connect
            : copy.openAgentHub,
      onClick:
        connect === undefined || run === undefined
          ? openHub
          : () => void run(connect.id).catch(openHub),
    },
  };
}
